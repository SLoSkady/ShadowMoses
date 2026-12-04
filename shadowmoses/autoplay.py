"""Убираем окно «Автозапуск» Windows, когда вставляют диск консоли.

Перед тем как показать окно автозапуска, Проводник спрашивает программы, зарегистрированные
в «таблице запущенных объектов» Windows (IQueryCancelAutoPlay), не против ли они. Мы отвечаем
«против» только для своих дисков; для остальных (фильмы, флешки) автозапуск работает как обычно.

COM-объект собран вручную через ctypes. Регистрировать его нужно в потоке, где крутится цикл
сообщений окна (значок в трее): через этот цикл Windows и передаёт нам вопросы Проводника.
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes as wt
from typing import Callable

log = logging.getLogger(__name__)

ole32 = ctypes.WinDLL("ole32")

S_OK = 0
S_FALSE = 1  # для AllowAutoPlay: «не показывать автозапуск»
E_NOINTERFACE = ctypes.c_long(0x80004002).value
RPC_E_CHANGED_MODE = ctypes.c_long(0x80010106).value
COINIT_APARTMENTTHREADED = 0x2
ROTFLAGS_REGISTRATIONKEEPSALIVE = 0x1

HRESULT = ctypes.c_long


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, text: str) -> "GUID":
        guid = cls()
        hr = ole32.CLSIDFromString(text, ctypes.byref(guid))
        if hr != S_OK:
            raise OSError(f"CLSIDFromString({text}): {hr:#x}")
        return guid

    def __eq__(self, other) -> bool:
        return isinstance(other, GUID) and bytes(self) == bytes(other)


CLSID_QueryCancelAutoPlay = GUID.parse("{331F1768-05A9-4ddd-B86E-DAE34DDC998A}")
IID_IUnknown = GUID.parse("{00000000-0000-0000-C000-000000000046}")
IID_IQueryCancelAutoPlay = GUID.parse("{DDEFE873-6997-4e68-BE26-39B633ADBE12}")

ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wt.DWORD]
ole32.CoInitializeEx.restype = HRESULT
ole32.CoUninitialize.argtypes = []
ole32.CoUninitialize.restype = None
ole32.GetRunningObjectTable.argtypes = [wt.DWORD, ctypes.POINTER(ctypes.c_void_p)]
ole32.GetRunningObjectTable.restype = HRESULT
ole32.CreateClassMoniker.argtypes = [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
ole32.CreateClassMoniker.restype = HRESULT

# Методы нашего объекта: IUnknown (3 штуки) + AllowAutoPlay.
QUERY_INTERFACE = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
ADD_REF = ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p)
RELEASE = ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p)
ALLOW_AUTOPLAY = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, wt.LPCWSTR, wt.DWORD, wt.LPCWSTR, wt.DWORD)

# Методы чужих объектов (таблица запущенных объектов и моникер), по номеру в таблице методов.
_RELEASE = (2, ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p))
_ROT_REGISTER = (3, ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.POINTER(wt.DWORD)))
_ROT_REVOKE = (4, ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, wt.DWORD))


class _VTable(ctypes.Structure):
    _fields_ = [
        ("QueryInterface", QUERY_INTERFACE),
        ("AddRef", ADD_REF),
        ("Release", RELEASE),
        ("AllowAutoPlay", ALLOW_AUTOPLAY),
    ]


class _ComObject(ctypes.Structure):
    _fields_ = [("vtable", ctypes.POINTER(_VTable))]


def _call(interface: ctypes.c_void_p, method, *args):
    index, prototype = method
    vtable = ctypes.cast(interface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return prototype(vtable[index])(interface, *args)


ShouldCancel = Callable[[str, str], bool]  # (путь диска, метка) → не показывать автозапуск?


class AutoPlayBlocker:
    """Пока зарегистрирован, Проводник не показывает автозапуск для дисков, на которые укажет should_cancel."""

    def __init__(self, should_cancel: ShouldCancel):
        self._should_cancel = should_cancel
        # Функции и таблица методов должны жить, пока жив объект, — храним ссылки на них.
        self._vtable = _VTable(
            QUERY_INTERFACE(self._query_interface),
            ADD_REF(lambda this: 2),  # объект живёт, пока жива программа: счётчик ссылок не нужен
            RELEASE(lambda this: 1),
            ALLOW_AUTOPLAY(self._allow_autoplay),
        )
        self._object = _ComObject(ctypes.pointer(self._vtable))
        self._rot = ctypes.c_void_p()
        self._cookie = wt.DWORD()
        self._registered = False
        self._com_initialized = False

    @property
    def this(self) -> int:
        return ctypes.addressof(self._object)

    # --- методы COM-объекта ----------------------------------------------------

    def _query_interface(self, this, riid, ppv) -> int:
        iid = riid.contents
        if iid == IID_IUnknown or iid == IID_IQueryCancelAutoPlay:
            ppv[0] = this
            return S_OK
        ppv[0] = None
        return E_NOINTERFACE

    def _allow_autoplay(self, this, path, content_type, label, serial) -> int:
        try:
            cancel = self._should_cancel(path or "", label or "")
        except Exception:
            log.exception("Ошибка в проверке автозапуска")
            cancel = False
        log.info("Автозапуск Windows для %s «%s»: %s", path, label, "убираю" if cancel else "не мешаю")
        return S_FALSE if cancel else S_OK

    # --- регистрация -----------------------------------------------------------

    def start(self) -> bool:
        """Зарегистрироваться (вызывать в потоке с циклом сообщений). False — не вышло, работаем без этого."""
        hr = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
        if hr in (S_OK, S_FALSE):
            self._com_initialized = True
        elif hr != RPC_E_CHANGED_MODE:
            log.warning("Не удалось подготовить COM (%#x) — окно автозапуска Windows будет появляться", hr & 0xFFFFFFFF)
            return False
        moniker = ctypes.c_void_p()
        try:
            hr = ole32.GetRunningObjectTable(0, ctypes.byref(self._rot))
            if hr == S_OK:
                hr = ole32.CreateClassMoniker(ctypes.byref(CLSID_QueryCancelAutoPlay), ctypes.byref(moniker))
            if hr == S_OK:
                hr = _call(self._rot, _ROT_REGISTER, ROTFLAGS_REGISTRATIONKEEPSALIVE, self.this, moniker,
                           ctypes.byref(self._cookie))
        finally:
            if moniker:
                _call(moniker, _RELEASE)
        if hr != S_OK:
            log.warning("Не удалось отключить окно автозапуска Windows (%#x)", hr & 0xFFFFFFFF)
            self.stop()
            return False
        self._registered = True
        log.info("Окно автозапуска Windows для дисков консоли отключено")
        return True

    def stop(self) -> None:
        if self._registered:
            _call(self._rot, _ROT_REVOKE, self._cookie.value)
            self._registered = False
        if self._rot:
            _call(self._rot, _RELEASE)
            self._rot = ctypes.c_void_p()
        if self._com_initialized:
            ole32.CoUninitialize()
            self._com_initialized = False
