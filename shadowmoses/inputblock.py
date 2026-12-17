"""Пока открыто меню консоли, клавиатура не должна попадать в окно под ним.

Окно меню фокус не забирает (игра под ним остаётся активной), поэтому без перехвата Enter в меню
одновременно «нажимался» бы и на рабочем столе. Низкоуровневый перехват клавиатуры (WH_KEYBOARD_LL)
включается только на время меню и сам запоминает, что зажато: меню читает клавиши отсюда.

Не перехватываются только RESET (F23 — её ловит горячая клавиша программы) и клавиши, которые нажимает
сама программа (служебные F13/F14 для эмуляторов). Alt+Tab, Alt+F4 (закрыл бы игру под меню мимо
«Выйти из игры») и клавиша Windows в меню не работают — как на консоли. Выйти из меню: Esc, ○ или RESET;
Ctrl+Alt+Del Windows перехватить не даёт. Если программа зависнет, Windows сама снимет перехват.
"""

from __future__ import annotations

import ctypes
import logging
import threading
from ctypes import wintypes as wt

log = logging.getLogger(__name__)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
WM_QUIT = 0x0012
LLKHF_INJECTED, LLKHF_ALTDOWN = 0x10, 0x20
VK_LWIN, VK_RWIN, VK_F23 = 0x5B, 0x5C, 0x86
PASS_THROUGH = {VK_F23}


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wt.HHOOK]
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
kernel32.GetModuleHandleW.restype = wt.HMODULE


def should_block(vk: int, flags: int) -> bool:
    """Глотать ли клавишу (отдельно — чтобы проверять в тестах)."""
    if flags & LLKHF_INJECTED:
        return False      # нажала сама программа (F13/F14 для эмулятора) или другая программа
    return vk not in PASS_THROUGH


def release_blocked(vk: int, down: set[int]) -> bool:
    """Глотать ли отпускание: только если нажатие этой клавиши тоже проглотили мы."""
    return vk in down


class KeyboardBlock:
    """Перехват клавиатуры на время меню. start()/stop() можно звать из любого потока."""

    def __init__(self):
        self._lock = threading.Lock()
        self._down: set[int] = set()
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._proc = HOOKPROC(self._hook)  # держим ссылку: иначе сборщик мусора уберёт колбэк

    @property
    def active(self) -> bool:
        return self._thread is not None

    def is_down(self, vk: int) -> bool:
        with self._lock:
            return vk in self._down

    def start(self) -> None:
        if self._thread is not None:
            return
        ready = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(ready,), name="keyboard-block", daemon=True)
        self._thread.start()
        ready.wait(1.0)

    def stop(self) -> None:
        thread = self._thread
        if thread is None:
            return
        user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        thread.join(1.0)
        self._thread = None
        with self._lock:
            self._down.clear()

    def _run(self, ready: threading.Event) -> None:
        self._thread_id = kernel32.GetCurrentThreadId()
        hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, kernel32.GetModuleHandleW(None), 0)
        ready.set()
        if not hook:
            log.warning("Не удалось перехватить клавиатуру: ошибка %d", ctypes.get_last_error())
            return
        try:
            msg = wt.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            user32.UnhookWindowsHookEx(hook)

    def _hook(self, code: int, wparam: int, lparam: int) -> int:
        if code == 0:
            info = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            if should_block(info.vkCode, info.flags):
                with self._lock:
                    if wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                        self._down.add(info.vkCode)
                    elif wparam in (WM_KEYUP, WM_SYSKEYUP):
                        if not release_blocked(info.vkCode, self._down):
                            # нажали ещё до меню (например, Alt) — отпускание пропускаем, иначе Windows
                            # считала бы клавишу зажатой и RESET (F23) приходил бы как Alt + F23
                            return user32.CallNextHookEx(None, code, wparam, lparam)
                        self._down.discard(info.vkCode)
                return 1  # клавиша не дойдёт до окна под меню
        return user32.CallNextHookEx(None, code, wparam, lparam)


BLOCK = KeyboardBlock()
