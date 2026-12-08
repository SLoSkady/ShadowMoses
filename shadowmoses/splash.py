"""Заставка «кодек»: пока эмулятор запускается или перезапускается, экран закрыт чёрным окном
с зелёной частотой 140.85, как у кодека в Metal Gear Solid, и названием игры.

Окно поверх всех, но не забирает фокус и пропускает щелчки мыши насквозь, поэтому игре не мешает.
Даже если про него забудут, оно само прячется через несколько секунд.
Окно создаётся в главном потоке (там крутится цикл сообщений значка в трее), а показывать
и прятать его можно из любого потока: команды передаются сообщениями.
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes as wt

from . import winapi
from .tray import WNDCLASSW

log = logging.getLogger(__name__)
user32 = winapi.user32
gdi32 = winapi.gdi32

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
LWA_ALPHA = 0x2
HWND_TOPMOST = wt.HWND(-1)
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SW_HIDE = 0
SM_CXSCREEN, SM_CYSCREEN = 0, 1
WM_PAINT = 0x000F
WM_ERASEBKGND = 0x0014
WM_TIMER = 0x0113
WM_SPLASH_SHOW = winapi.WM_APP + 21
WM_SPLASH_HIDE = winapi.WM_APP + 22
TIMER_AUTOHIDE = 1
DT_CENTER, DT_SINGLELINE, DT_VCENTER = 0x1, 0x20, 0x4
TRANSPARENT = 1
FW_BOLD = 700

BLACK = 0x000000
GREEN = 0x7ADC5A      # COLORREF = 0x00BBGGRR: светло-зелёный, как экран кодека
DIM_GREEN = 0x1E3A16  # погасшие сегменты цифр


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", wt.HDC), ("fErase", wt.BOOL), ("rcPaint", wt.RECT),
        ("fRestore", wt.BOOL), ("fIncUpdate", wt.BOOL), ("rgbReserved", ctypes.c_byte * 32),
    ]


user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.SetWindowPos.restype = wt.BOOL
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.SetLayeredWindowAttributes.argtypes = [wt.HWND, wt.COLORREF, wt.BYTE, wt.DWORD]
user32.SetLayeredWindowAttributes.restype = wt.BOOL
user32.InvalidateRect.argtypes = [wt.HWND, ctypes.c_void_p, wt.BOOL]
user32.InvalidateRect.restype = wt.BOOL
user32.BeginPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.BeginPaint.restype = wt.HDC
user32.EndPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.EndPaint.restype = wt.BOOL
user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetClientRect.restype = wt.BOOL
user32.FillRect.argtypes = [wt.HDC, ctypes.POINTER(wt.RECT), wt.HBRUSH]
user32.FillRect.restype = ctypes.c_int
user32.DrawTextW.argtypes = [wt.HDC, wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(wt.RECT), wt.UINT]
user32.DrawTextW.restype = ctypes.c_int
user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
user32.SetTimer.restype = ctypes.c_size_t
user32.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
user32.KillTimer.restype = wt.BOOL
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
gdi32.CreateSolidBrush.argtypes = [wt.COLORREF]
gdi32.CreateSolidBrush.restype = wt.HBRUSH
gdi32.DeleteObject.argtypes = [wt.HANDLE]
gdi32.DeleteObject.restype = wt.BOOL
gdi32.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wt.DWORD] * 8 + [wt.LPCWSTR]
gdi32.CreateFontW.restype = wt.HFONT
gdi32.SelectObject.argtypes = [wt.HDC, wt.HANDLE]
gdi32.SelectObject.restype = wt.HANDLE
gdi32.SetTextColor.argtypes = [wt.HDC, wt.COLORREF]
gdi32.SetTextColor.restype = wt.COLORREF
gdi32.SetBkMode.argtypes = [wt.HDC, ctypes.c_int]
gdi32.SetBkMode.restype = ctypes.c_int

# Семисегментные цифры: какие сегменты горят (a — верх, дальше по часовой, g — середина).
SEGMENTS = {
    "0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc",
    "5": "afgcd", "6": "afgedc", "7": "abc", "8": "abcdefg", "9": "abcdfg",
}


def segment_rects(x: int, y: int, w: int, h: int, t: int) -> dict[str, tuple[int, int, int, int]]:
    """Прямоугольники семи сегментов цифры шириной w и высотой h, толщина сегмента t."""
    mid = y + h // 2
    return {
        "a": (x + t, y, x + w - t, y + t),
        "b": (x + w - t, y + t, x + w, mid),
        "c": (x + w - t, mid, x + w, y + h - t),
        "d": (x + t, y + h - t, x + w - t, y + h),
        "e": (x, mid, x + t, y + h - t),
        "f": (x, y + t, x + t, mid),
        "g": (x + t, mid - t // 2, x + w - t, mid + t // 2 + t % 2),
    }


def codec_layout(width: int, height: int, frequency: str = "140.85") -> list[tuple[tuple[int, int, int, int], bool]]:
    """Все прямоугольники экрана кодека: (прямоугольник, горит ли). Отдельно — чтобы проверять в тестах."""
    h = height // 5
    w = h // 2
    t = max(4, h // 9)
    gap = w // 3
    dot = t
    total = sum(dot + gap if ch == "." else w + gap for ch in frequency) - gap
    x = (width - total) // 2
    y = height // 2 - h // 2 - height // 12
    rects = []
    for ch in frequency:
        if ch == ".":
            rects.append(((x, y + h - dot, x + dot, y + h), True))
            x += dot + gap
            continue
        lit = SEGMENTS[ch]
        for name, rect in segment_rects(x, y, w, h, t).items():
            rects.append((rect, name in lit))
        x += w + gap
    # «Уровень сигнала» слева от цифр, как полоски на кодеке.
    bars = 10
    bar_w = max(4, w // 5)
    left = (width - total) // 2 - gap - bars * (bar_w + bar_w // 2)
    for i in range(bars):
        bh = h * (i + 1) // bars
        bx = left + i * (bar_w + bar_w // 2)
        rects.append(((bx, y + h - bh, bx + bar_w, y + h), True))
    return rects


class Splash:
    CLASS_NAME = "ShadowMosesSplash"

    def __init__(self, autohide: float = 20.0):
        self.hwnd = None
        self._title = ""
        self._subtitle = ""
        self._items: list[str] = []  # непустой — показываем меню выбора игры вместо кодека
        self._selected = 0
        self._autohide_ms = int(autohide * 1000)
        self._wndproc = winapi.WNDPROC(self._window_proc)

    def create(self) -> bool:
        """Создать окно (в главном потоке, до цикла сообщений). False — не вышло, работаем без заставки."""
        hinstance = winapi.kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinstance
        wc.lpszClassName = self.CLASS_NAME
        user32.RegisterClassW(ctypes.byref(wc))
        self.hwnd = user32.CreateWindowExW(
            WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED | WS_EX_TRANSPARENT,
            self.CLASS_NAME, "Shadow Moses", WS_POPUP, 0, 0, 1, 1, None, None, hinstance, None,
        )
        if not self.hwnd:
            log.warning("Не удалось создать заставку: ошибка %d", ctypes.get_last_error())
            return False
        user32.SetLayeredWindowAttributes(self.hwnd, 0, 255, LWA_ALPHA)
        return True

    # --- можно вызывать из любого потока -----------------------------------

    def show(self, title: str, subtitle: str = "Загрузка…") -> None:
        if self.hwnd:
            self._title, self._subtitle = title, subtitle
            self._items = []
            user32.PostMessageW(self.hwnd, WM_SPLASH_SHOW, 0, 0)

    def show_menu(self, title: str, items: list[str], selected: int, hint: str) -> None:
        """Меню выбора игры сборника в том же стиле. Пока оно открыто, окно само не прячется."""
        if self.hwnd:
            self._title, self._subtitle = title, hint
            self._items, self._selected = list(items), selected
            user32.PostMessageW(self.hwnd, WM_SPLASH_SHOW, 1, 0)

    def select(self, selected: int) -> None:
        if self.hwnd and self._items:
            self._selected = selected
            user32.InvalidateRect(self.hwnd, None, False)

    def hide(self) -> None:
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_SPLASH_HIDE, 0, 0)

    def destroy(self) -> None:
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
            self.hwnd = None

    # --- окно ----------------------------------------------------------------

    def _window_proc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_SPLASH_SHOW:
                width, height = user32.GetSystemMetrics(SM_CXSCREEN), user32.GetSystemMetrics(SM_CYSCREEN)
                user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, width, height, SWP_NOACTIVATE | SWP_SHOWWINDOW)
                user32.InvalidateRect(hwnd, None, True)
                if wparam:  # меню: прячет его тот, кто открыл, а не таймер
                    user32.KillTimer(hwnd, TIMER_AUTOHIDE)
                else:
                    user32.SetTimer(hwnd, TIMER_AUTOHIDE, self._autohide_ms, None)
                return 0
            if msg in (WM_SPLASH_HIDE, WM_TIMER):
                user32.KillTimer(hwnd, TIMER_AUTOHIDE)
                user32.ShowWindow(hwnd, SW_HIDE)
                return 0
            if msg == WM_ERASEBKGND:
                return 1  # фон рисуем сами в WM_PAINT — без мигания
            if msg == WM_PAINT:
                self._paint(hwnd)
                return 0
        except Exception:
            log.exception("Ошибка заставки")
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _paint(self, hwnd) -> None:
        if self._items:
            self._paint_menu(hwnd)
            return
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        try:
            client = wt.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(client))
            width, height = client.right, client.bottom
            brushes = {color: gdi32.CreateSolidBrush(color) for color in (BLACK, GREEN, DIM_GREEN)}
            try:
                user32.FillRect(hdc, ctypes.byref(client), brushes[BLACK])
                for (left, top, right, bottom), lit in codec_layout(width, height):
                    rect = wt.RECT(left, top, right, bottom)
                    user32.FillRect(hdc, ctypes.byref(rect), brushes[GREEN if lit else DIM_GREEN])
            finally:
                for brush in brushes.values():
                    gdi32.DeleteObject(brush)
            gdi32.SetBkMode(hdc, TRANSPARENT)
            gdi32.SetTextColor(hdc, GREEN)
            for text, size, top in (
                (self._title.upper(), height // 16, height * 64 // 100),
                (self._subtitle, height // 30, height * 76 // 100),
            ):
                font = gdi32.CreateFontW(size, 0, 0, 0, FW_BOLD, 0, 0, 0, 1, 0, 0, 4, 0, "Consolas")
                old = gdi32.SelectObject(hdc, font)
                rect = wt.RECT(0, top, width, top + size * 2)
                user32.DrawTextW(hdc, text, -1, ctypes.byref(rect), DT_CENTER | DT_SINGLELINE | DT_VCENTER)
                gdi32.SelectObject(hdc, old)
                gdi32.DeleteObject(font)
        finally:
            user32.EndPaint(hwnd, ctypes.byref(ps))

    def _paint_menu(self, hwnd) -> None:
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        try:
            client = wt.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(client))
            width, height = client.right, client.bottom
            brushes = {color: gdi32.CreateSolidBrush(color) for color in (BLACK, GREEN, DIM_GREEN)}
            try:
                user32.FillRect(hdc, ctypes.byref(client), brushes[BLACK])
                for (left, top, right, bottom), highlight in menu_layout(width, height, len(self._items),
                                                                         self._selected):
                    frame = brushes[GREEN if highlight else DIM_GREEN]
                    t = max(2, height // 300)
                    for r in ((left, top, right, top + t), (left, bottom - t, right, bottom),
                              (left, top, left + t, bottom), (right - t, top, right, bottom)):
                        user32.FillRect(hdc, ctypes.byref(wt.RECT(*r)), frame)
            finally:
                for brush in brushes.values():
                    gdi32.DeleteObject(brush)
            gdi32.SetBkMode(hdc, TRANSPARENT)
            rows = menu_layout(width, height, len(self._items), self._selected)
            texts = [(self._title.upper(), height // 16, (0, height * 12 // 100, width, height * 24 // 100), GREEN)]
            for i, ((left, top, right, bottom), highlight) in enumerate(rows):
                label = ("▶  " if highlight else "") + self._items[i]
                texts.append((label, (bottom - top) * 45 // 100, (left, top, right, bottom),
                              GREEN if highlight else DIM_GREEN_TEXT))
            texts.append((self._subtitle, height // 34, (0, height * 86 // 100, width, height * 94 // 100), DIM_GREEN_TEXT))
            for text, size, (left, top, right, bottom), color in texts:
                gdi32.SetTextColor(hdc, color)
                font = gdi32.CreateFontW(size, 0, 0, 0, FW_BOLD, 0, 0, 0, 1, 0, 0, 4, 0, "Consolas")
                old = gdi32.SelectObject(hdc, font)
                rect = wt.RECT(left, top, right, bottom)
                user32.DrawTextW(hdc, text, -1, ctypes.byref(rect), DT_CENTER | DT_SINGLELINE | DT_VCENTER)
                gdi32.SelectObject(hdc, old)
                gdi32.DeleteObject(font)
        finally:
            user32.EndPaint(hwnd, ctypes.byref(ps))


DIM_GREEN_TEXT = 0x4E8F3E  # неактивные пункты меню и подсказка


def menu_layout(width: int, height: int, count: int, selected: int) -> list[tuple[tuple[int, int, int, int], bool]]:
    """Рамки пунктов меню: (прямоугольник, выбран ли). Отдельно — чтобы проверять в тестах."""
    row_h = height // 9
    gap = row_h // 4
    w = width * 6 // 10
    total = count * row_h + (count - 1) * gap
    top = (height - total) // 2 + height // 20
    left = (width - w) // 2
    return [((left, top + i * (row_h + gap), left + w, top + i * (row_h + gap) + row_h), i == selected)
            for i in range(count)]