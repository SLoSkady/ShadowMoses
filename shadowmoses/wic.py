"""Распаковка JPEG и PNG через WIC — он встроен в Windows, как и GDI+, — прямо в память картинки.

Зачем, если есть GDI+: тот не даёт двум потокам работать одновременно (внутри общая блокировка), и кадры
широкого экрана 3440×1440 он распаковывает не быстрее 46 в секунду, сколько потоков ни дай. У WIC потоки
друг друга не ждут: четыре потока на том же компьютере — 270 кадров в секунду. Заставке нужно ровных 60.
"""

from __future__ import annotations

import ctypes
import threading
import uuid
from ctypes import wintypes as wt

_P = ctypes.c_void_p
_UINT = ctypes.c_uint


class _GUID(ctypes.Structure):
    _fields_ = [("raw", ctypes.c_ubyte * 16)]

    def __init__(self, text: str):
        super().__init__()
        ctypes.memmove(self.raw, uuid.UUID(text).bytes_le, 16)


CLSID_FACTORY = _GUID("cacaf262-9370-4615-a13b-9f5539da4c0a")
IID_FACTORY = _GUID("ec5ec8a9-c395-4314-9c77-54d7a935ff70")
FORMAT_BGRA = _GUID("6fddc324-4e03-4bfe-b185-3d77768dc90f")   # 32 бита на точку, как у картинок в памяти (DIB)
FORMAT_PBGRA = _GUID("6fddc324-4e03-4bfe-b185-3d77768dc910")  # то же, цвет уже умножен на прозрачность


def _method(index: int, *args):
    """Метод COM-объекта по номеру в его таблице; ошибку Windows ctypes сам превращает в OSError."""
    return ctypes.WINFUNCTYPE(ctypes.HRESULT, *args)(index, f"WIC #{index}")


_release = ctypes.WINFUNCTYPE(ctypes.c_ulong)(2, "Release")
_from_stream = _method(4, _P, _P, wt.DWORD, ctypes.POINTER(_P))      # фабрика: поток байтов → распаковщик
_new_converter = _method(10, ctypes.POINTER(_P))                     # фабрика: преобразователь цвета
_get_frame = _method(13, _UINT, ctypes.POINTER(_P))                  # распаковщик: первый (единственный) кадр
_get_size = _method(3, ctypes.POINTER(_UINT), ctypes.POINTER(_UINT))
_copy_pixels = _method(7, _P, _UINT, _UINT, _P)
_convert = _method(8, _P, ctypes.POINTER(_GUID), ctypes.c_int, _P, ctypes.c_double, ctypes.c_int)
_new_scaler = _method(11, ctypes.POINTER(_P))                        # фабрика: растягивание
_scale = _method(8, _P, _UINT, _UINT, ctypes.c_int)
SMOOTH, FANT = 1, 3  # способы растягивания: линейный (увеличить) и с усреднением (уменьшить)


class _RECT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int), ("y", ctypes.c_int), ("width", ctypes.c_int), ("height", ctypes.c_int)]


class Picture:
    """Открытая картинка: размер известен сразу, точки распаковываются в read()."""

    def __init__(self, factory, data: bytes, premultiplied: bool = False):
        self._factory = factory
        self._refs: list[_P] = []
        try:
            shlwapi = _library("shlwapi")
            shlwapi.SHCreateMemStream.restype = _P
            shlwapi.SHCreateMemStream.argtypes = [ctypes.c_char_p, _UINT]
            stream = _P(shlwapi.SHCreateMemStream(data, len(data)))
            if not stream:
                raise OSError("нет памяти для кадра")
            self._refs.append(stream)
            decoder, self._frame = self._new(), self._new()
            _from_stream(factory, stream, None, 0, ctypes.byref(decoder))
            _get_frame(decoder, 0, ctypes.byref(self._frame))
            w, h = _UINT(), _UINT()
            _get_size(self._frame, ctypes.byref(w), ctypes.byref(h))
            self.width, self.height = w.value, h.value
            self._converter = self._new()
            _new_converter(factory, ctypes.byref(self._converter))
            layout = FORMAT_PBGRA if premultiplied else FORMAT_BGRA
            _convert(self._converter, self._frame, ctypes.byref(layout), 0, None, 0.0, 0)
        except BaseException:
            self.close()
            raise

    def _new(self) -> _P:
        ref = _P()
        self._refs.append(ref)
        return ref

    def read(self, bits: int, width: int, height: int) -> None:
        """Распаковать в память картинки (4 байта на точку, строки сверху вниз). Размер другой — заполнить её
        целиком, без полос: лишнее уходит за края. Растягивает тоже WIC: у GDI на это уходит вчетверо больше
        времени, и потоки ждут друг друга."""
        source, part = self._converter, None
        if (width, height) != (self.width, self.height):
            k = max(width / self.width, height / self.height)
            w, h = max(width, round(self.width * k)), max(height, round(self.height * k))
            source = self._new()
            _new_scaler(self._factory, ctypes.byref(source))
            _scale(source, self._converter, w, h, FANT if k < 1 else SMOOTH)
            part = ctypes.byref(_RECT((w - width) // 2, (h - height) // 2, width, height))
        stride = width * 4
        _copy_pixels(source, part, stride, stride * height, bits)

    def close(self) -> None:
        for ref in reversed(self._refs):
            if ref:
                _release(ref)
        self._refs = []

    def __enter__(self) -> "Picture":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


_libraries: dict[str, ctypes.WinDLL] = {}
_threads = threading.local()


def _library(name: str) -> ctypes.WinDLL:
    if name not in _libraries:
        _libraries[name] = ctypes.WinDLL(name)
    return _libraries[name]


def _factory() -> _P:
    """Своя фабрика у каждого потока (COM в потоке включается один раз)."""
    factory = getattr(_threads, "factory", None)
    if factory is None:
        ole32 = _library("ole32")
        ole32.CoInitializeEx(None, 0)
        factory = _P()
        result = ole32.CoCreateInstance(ctypes.byref(CLSID_FACTORY), None, 1, ctypes.byref(IID_FACTORY),
                                        ctypes.byref(factory))
        if result != 0:
            raise OSError(f"WIC недоступен (0x{result & 0xFFFFFFFF:08X})")
        _threads.factory = factory
    return factory


def open_image(data: bytes, premultiplied: bool = False) -> Picture:
    """Открыть JPEG или PNG из памяти. Не вышло — OSError. premultiplied — цвет сразу умножить
    на прозрачность: такие картинки понимает AlphaBlend."""
    return Picture(_factory(), data, premultiplied)


def close_thread() -> None:
    """Поток распаковки заканчивается — вернуть его фабрику и выключить COM."""
    factory = getattr(_threads, "factory", None)
    if factory is not None:
        _threads.factory = None
        _release(factory)
        _library("ole32").CoUninitialize()
