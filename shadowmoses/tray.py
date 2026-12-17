"""Невидимое окно и значок в трее.

Через окно Windows сообщает о вставке и извлечении дисков (WM_DEVICECHANGE),
а значок даёт меню и всплывающие уведомления.
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes as wt
from pathlib import Path
from typing import Callable, Optional, Sequence

from . import winapi
from .winapi import kernel32, shell32, user32

log = logging.getLogger(__name__)

NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 0x1, 0x2, 0x4, 0x10
NIIF_INFO, NIIF_WARNING, NIIF_ERROR, NIIF_NOSOUND = 0x1, 0x2, 0x3, 0x10
MF_STRING, MF_GRAYED, MF_SEPARATOR = 0x0, 0x1, 0x800
TPM_RIGHTBUTTON, TPM_NONOTIFY, TPM_RETURNCMD = 0x2, 0x80, 0x100
IMAGE_ICON, LR_LOADFROMFILE, LR_DEFAULTSIZE = 1, 0x10, 0x40
IDI_APPLICATION = 32512
ERROR_CLASS_ALREADY_EXISTS = 1410
WM_TRAY = winapi.WM_APP + 1


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", wt.BYTE * 8)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", wt.HICON),
        ("szTip", wt.WCHAR * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", wt.WCHAR * 256),
        ("uVersion", wt.UINT),
        ("szInfoTitle", wt.WCHAR * 64),
        ("dwInfoFlags", wt.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", wt.HICON),
    ]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", winapi.WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = winapi.LRESULT
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wt.ATOM
user32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
]
user32.CreateWindowExW.restype = wt.HWND
user32.DestroyWindow.argtypes = [wt.HWND]
user32.DestroyWindow.restype = wt.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = wt.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.TranslateMessage.restype = wt.BOOL
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.restype = winapi.LRESULT
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.PostQuitMessage.restype = None
user32.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
user32.RegisterWindowMessageW.restype = wt.UINT
user32.CreatePopupMenu.argtypes = []
user32.CreatePopupMenu.restype = wt.HMENU
user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
user32.AppendMenuW.restype = wt.BOOL
user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, ctypes.c_void_p]
user32.TrackPopupMenu.restype = ctypes.c_int
user32.DestroyMenu.argtypes = [wt.HMENU]
user32.DestroyMenu.restype = wt.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.GetCursorPos.restype = wt.BOOL
user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.LoadImageW.restype = wt.HANDLE
user32.LoadIconW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
user32.LoadIconW.restype = wt.HICON
shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wt.BOOL

MenuItem = Optional[tuple[int, str, bool]]  # (код, текст, доступен) или None = разделитель

_LEVEL_FLAGS = {"info": NIIF_INFO | NIIF_NOSOUND, "warning": NIIF_WARNING, "error": NIIF_ERROR}


class TrayWindow:
    CLASS_NAME = "ShadowMosesTrayWindow"

    def __init__(
        self,
        tooltip: str,
        icon_path: Path | None,
        on_device_change: Callable[[], None],
        build_menu: Callable[[], Sequence[MenuItem]],
        on_command: Callable[[int], None],
        on_double_click: Callable[[], None] | None = None,
        hotkeys: dict[int, Callable[[], None]] | None = None,
    ):
        self._tooltip = tooltip[:127]
        self._icon_path = icon_path
        self._on_device_change = on_device_change
        self._build_menu = build_menu
        self._on_command = on_command
        self._on_double_click = on_double_click
        # Глобальные клавиши (код клавиши → действие): работают, даже когда игра на весь экран.
        # Так программа слышит кнопку RESET на консоли — плата RP2040 «нажимает» клавишу F23.
        self._hotkeys = dict(hotkeys or {})
        self._hotkey_ids: dict[int, Callable[[], None]] = {}
        self.hwnd = None
        self._hicon = None
        self._wndproc = winapi.WNDPROC(self._window_proc)  # держим ссылку, иначе Python её удалит
        self._taskbar_created = 0

    # --- запуск и остановка -------------------------------------------------

    def run(self) -> None:
        """Создать окно и значок и крутить цикл сообщений Windows до выхода."""
        instance = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = instance
        wc.lpszClassName = self.CLASS_NAME
        if not user32.RegisterClassW(ctypes.byref(wc)) and ctypes.get_last_error() != ERROR_CLASS_ALREADY_EXISTS:
            raise ctypes.WinError(ctypes.get_last_error())
        # Обычное (не message-only) окно: только такие получают сообщения о дисках. Его никто не показывает.
        self.hwnd = user32.CreateWindowExW(0, self.CLASS_NAME, "Shadow Moses", 0, 0, 0, 0, 0, None, None, instance, None)
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        self._taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self._hicon = self._load_icon()
        self._add_icon()
        self._register_hotkeys()
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def close(self) -> None:
        """Можно вызывать из любого потока."""
        if self.hwnd:
            user32.PostMessageW(self.hwnd, winapi.WM_CLOSE, 0, 0)

    # --- уведомления ----------------------------------------------------------

    def notify(self, title: str, text: str, level: str = "info") -> None:
        if not self.hwnd:
            return
        nid = self._nid(NIF_INFO)
        nid.szInfoTitle = title[:63]
        nid.szInfo = text[:255]
        nid.dwInfoFlags = _LEVEL_FLAGS.get(level, NIIF_INFO)
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    # --- внутреннее -----------------------------------------------------------

    def _nid(self, flags: int) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = flags
        return nid

    def _load_icon(self):
        if self._icon_path and self._icon_path.is_file():
            handle = user32.LoadImageW(None, str(self._icon_path), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
            if handle:
                return handle
            log.warning("Не удалось загрузить значок %s", self._icon_path)
        return user32.LoadIconW(None, IDI_APPLICATION)

    def _add_icon(self) -> None:
        nid = self._nid(NIF_MESSAGE | NIF_ICON | NIF_TIP)
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self._hicon
        nid.szTip = self._tooltip
        if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
            log.warning("Не удалось добавить значок в трей")

    def _remove_icon(self) -> None:
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid(0)))

    def _show_menu(self) -> None:
        menu = user32.CreatePopupMenu()
        try:
            for item in self._build_menu():
                if item is None:
                    user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
                else:
                    command, text, enabled = item
                    user32.AppendMenuW(menu, MF_STRING | (0 if enabled else MF_GRAYED), command, text)
            point = wt.POINT()
            user32.GetCursorPos(ctypes.byref(point))
            user32.SetForegroundWindow(self.hwnd)  # без этого меню не закрывается щелчком мимо
            command = user32.TrackPopupMenu(
                menu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY, point.x, point.y, 0, self.hwnd, None
            )
            user32.PostMessageW(self.hwnd, winapi.WM_NULL, 0, 0)
        finally:
            user32.DestroyMenu(menu)
        if command:
            self._on_command(command)

    def _register_hotkeys(self) -> None:
        # Каждая клавиша — со всеми сочетаниями Alt / Ctrl / Shift / Win: если Windows считает, что какая-то
        # из них зажата (её отпускание кто-то проглотил), RESET всё равно сработает
        number = 0
        for vk, action in self._hotkeys.items():
            for mods in range(16):
                number += 1
                if user32.RegisterHotKey(self.hwnd, number, winapi.MOD_NOREPEAT | mods, vk):
                    self._hotkey_ids[number] = action
                elif mods == 0:
                    log.warning("Клавиша %#04x уже занята другой программой — кнопка на консоли не сработает", vk)

    def _unregister_hotkeys(self) -> None:
        for number in self._hotkey_ids:
            user32.UnregisterHotKey(self.hwnd, number)
        self._hotkey_ids.clear()

    def _window_proc(self, hwnd, message, wparam, lparam):
        try:
            if message == winapi.WM_HOTKEY:
                action = self._hotkey_ids.get(wparam)
                if action:
                    action()
                return 0
            elif message == winapi.WM_DEVICECHANGE:
                self._on_device_change()
            elif message == WM_TRAY:
                event = lparam & 0xFFFF
                if event in (winapi.WM_RBUTTONUP, winapi.WM_CONTEXTMENU):
                    self._show_menu()
                elif event == winapi.WM_LBUTTONDBLCLK and self._on_double_click:
                    self._on_double_click()
                return 0
            elif message == self._taskbar_created and message:
                self._add_icon()  # Проводник перезапустился — значок нужно вернуть
                return 0
            elif message == winapi.WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            elif message == winapi.WM_DESTROY:
                self._unregister_hotkeys()
                self._remove_icon()
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            log.exception("Ошибка в обработчике окна")
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)
