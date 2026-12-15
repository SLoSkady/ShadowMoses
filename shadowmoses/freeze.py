"""Пауза ПК-игр: «заморозить» процесс игры (и его дочерние) и выключить его звук в микшере Windows.
Здесь же — громкость игры в микшере (set_volume): так она меняется сразу, даже посреди игры.

У ПК-игр нет клавиши паузы, которую можно нажать за них. Поэтому, пока открыто меню RESET,
все потоки игры приостановлены (NtSuspendProcess), а её звук выключен — иначе застрявший
кусочек звука может «жужжать». «Продолжить» — всё обратно, игра идёт с того же кадра.
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes as wt

log = logging.getLogger(__name__)

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")
ole32 = ctypes.WinDLL("ole32")

PROCESS_SUSPEND_RESUME = 0x0800
TH32CS_SNAPPROCESS = 0x2


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.CloseHandle.argtypes = [wt.HANDLE]
ntdll.NtSuspendProcess.argtypes = [wt.HANDLE]
ntdll.NtResumeProcess.argtypes = [wt.HANDLE]


def process_tree(pid: int) -> list[int]:
    """Процесс и все его потомки (игра могла запустить себя ещё раз дочерним процессом)."""
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    parents: dict[int, int] = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            parents[entry.th32ProcessID] = entry.th32ParentProcessID
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    tree, grown = [pid], True
    while grown:
        grown = False
        for child, parent in parents.items():
            if parent in tree and child not in tree and child != parent:
                tree.append(child)
                grown = True
    return tree


def _each(pids, fn) -> int:
    done = 0
    for pid in pids:
        handle = kernel32.OpenProcess(PROCESS_SUSPEND_RESUME, False, pid)
        if not handle:
            continue
        try:
            if fn(handle) == 0:
                done += 1
        finally:
            kernel32.CloseHandle(handle)
    return done


# --- звук игры в микшере Windows (Core Audio, COM без сторонних библиотек) ---------------

class GUID(ctypes.Structure):
    _fields_ = [("a", wt.DWORD), ("b", wt.WORD), ("c", wt.WORD), ("d", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, text: str) -> "GUID":
        h = text.replace("-", "")
        return cls(int(h[:8], 16), int(h[8:12], 16), int(h[12:16], 16),
                   (ctypes.c_ubyte * 8)(*bytes.fromhex(h[16:])))


CLSID_MMDeviceEnumerator = GUID.parse("BCDE0395-E52F-467C-8E3D-C4579291692E")
IID_IMMDeviceEnumerator = GUID.parse("A95664D2-9614-4F35-A746-DE8DB63617E6")
IID_IAudioSessionManager2 = GUID.parse("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F")
IID_IAudioSessionControl2 = GUID.parse("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D")
IID_ISimpleAudioVolume = GUID.parse("87CE5498-68D6-44E5-9215-6DA47EF883D8")
CLSCTX_ALL = 0x17
E_RENDER, DEVICE_STATE_ACTIVE = 0, 1


def _call(obj, index, *args, restype=ctypes.HRESULT, argtypes=()):
    """Вызов метода COM-объекта по номеру в таблице методов."""
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[index])
    return fn(obj, *args)


def _release(obj) -> None:
    if obj:
        _call(obj, 2, restype=wt.ULONG)


def _sessions():
    """(pid, ISimpleAudioVolume) всех звуковых сессий на всех устройствах вывода."""
    out = []
    ole32.CoInitializeEx(None, 0)  # COINIT_MULTITHREADED; повторный вызов в том же потоке безвреден
    enum = ctypes.c_void_p()
    if ole32.CoCreateInstance(ctypes.byref(CLSID_MMDeviceEnumerator), None, CLSCTX_ALL,
                              ctypes.byref(IID_IMMDeviceEnumerator), ctypes.byref(enum)) != 0:
        return out
    try:
        devices = ctypes.c_void_p()
        _call(enum, 3, E_RENDER, DEVICE_STATE_ACTIVE, ctypes.byref(devices),
              argtypes=(ctypes.c_int, wt.DWORD, ctypes.POINTER(ctypes.c_void_p)))
        count = wt.UINT()
        _call(devices, 3, ctypes.byref(count), argtypes=(ctypes.POINTER(wt.UINT),))
        for i in range(count.value):
            device, manager, sessions = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
            try:
                _call(devices, 4, i, ctypes.byref(device), argtypes=(wt.UINT, ctypes.POINTER(ctypes.c_void_p)))
                _call(device, 3, ctypes.byref(IID_IAudioSessionManager2), CLSCTX_ALL, None, ctypes.byref(manager),
                      argtypes=(ctypes.POINTER(GUID), wt.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)))
                _call(manager, 5, ctypes.byref(sessions), argtypes=(ctypes.POINTER(ctypes.c_void_p),))
                n = ctypes.c_int()
                _call(sessions, 3, ctypes.byref(n), argtypes=(ctypes.POINTER(ctypes.c_int),))
                for k in range(n.value):
                    control, control2, volume = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
                    try:
                        _call(sessions, 4, k, ctypes.byref(control), argtypes=(ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)))
                        _call(control, 0, ctypes.byref(IID_IAudioSessionControl2), ctypes.byref(control2),
                              argtypes=(ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)))
                        pid = wt.DWORD()
                        _call(control2, 14, ctypes.byref(pid), argtypes=(ctypes.POINTER(wt.DWORD),))
                        _call(control, 0, ctypes.byref(IID_ISimpleAudioVolume), ctypes.byref(volume),
                              argtypes=(ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)))
                        out.append((pid.value, volume))
                        volume = ctypes.c_void_p()  # отдали наружу — не освобождаем здесь
                    except OSError:
                        pass
                    finally:
                        _release(control)
                        _release(control2)
                        _release(volume)
            except OSError:
                pass
            finally:
                _release(sessions)
                _release(manager)
                _release(device)
        _release(devices)
    finally:
        _release(enum)
    return out


def set_mute(pids: list[int], mute: bool) -> list[int]:
    """Выключить (или включить) звук этих процессов. Возвращает pid, у которых звук изменили."""
    changed = []
    for pid, volume in _sessions():
        try:
            if pid in pids:
                current = wt.BOOL()
                _call(volume, 6, ctypes.byref(current), argtypes=(ctypes.POINTER(wt.BOOL),))
                if bool(current.value) != mute:
                    _call(volume, 5, mute, None, argtypes=(wt.BOOL, ctypes.c_void_p))
                    changed.append(pid)
        except OSError as e:
            log.debug("Звук процесса %s: %s", pid, e)
        finally:
            _release(volume)
    return changed


def set_volume(pids: list[int], level: float) -> int:
    """Громкость звука этих процессов в микшере Windows (0…1). Возвращает, скольким сессиям её поставили
    (0 — игра ещё не начала играть звук: сессии появляются с первым звуком)."""
    level = max(0.0, min(1.0, level))
    done = 0
    for pid, volume in _sessions():
        try:
            if pid in pids:
                _call(volume, 3, ctypes.c_float(level), None, argtypes=(ctypes.c_float, ctypes.c_void_p))
                done += 1
        except OSError as e:
            log.debug("Громкость процесса %s: %s", pid, e)
        finally:
            _release(volume)
    return done


class Freezer:
    """Заморозить и разморозить одну игру (процесс и потомков), со звуком."""

    def __init__(self):
        self._frozen: list[int] = []
        self._muted: list[int] = []

    @property
    def frozen(self) -> bool:
        return bool(self._frozen)

    def freeze(self, pid: int) -> bool:
        pids = process_tree(pid)
        try:
            self._muted = set_mute(pids, True)
        except OSError as e:
            log.warning("Не удалось выключить звук игры: %s", e)
            self._muted = []
        done = _each(pids, ntdll.NtSuspendProcess)
        self._frozen = pids if done else []
        log.info("Игра заморожена: %s (процессов: %d, звук выключен у %d)", pid, done, len(self._muted))
        return bool(done)

    def thaw(self) -> None:
        if self._frozen:
            _each(self._frozen, ntdll.NtResumeProcess)
            log.info("Игра продолжается: %s", self._frozen[0])
        if self._muted:
            try:
                set_mute(self._muted, False)
            except OSError as e:
                log.warning("Не удалось включить звук игры: %s", e)
        self._frozen, self._muted = [], []
