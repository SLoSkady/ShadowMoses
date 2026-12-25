"""Нужные функции Windows через ctypes, без сторонних библиотек."""

from __future__ import annotations

import ctypes
import string
import subprocess
import time
from ctypes import wintypes as wt

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

# Сообщения окон
WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_CONTEXTMENU = 0x007B
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_DEVICECHANGE = 0x0219
WM_HOTKEY = 0x0312
MOD_NOREPEAT = 0x4000
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN = 0x1, 0x2, 0x4, 0x8
VK_F23 = 0x86  # кнопка RESET на консоли: плата RP2040 нажимает эту клавишу
WM_APP = 0x8000

# Типы дисков (GetDriveType)
DRIVE_REMOVABLE = 2
DRIVE_FIXED = 3
DRIVE_CDROM = 5

SEM_FAILCRITICALERRORS = 0x0001
SEM_NOOPENFILEERRORBOX = 0x8000
ERROR_ALREADY_EXISTS = 183

SW_RESTORE = 9
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
MAPVK_VK_TO_VSC = 0
VK_MENU = 0x12  # Alt
VK_F13 = 0x7C   # клавиши F13 нет на обычных клавиатурах — удобно для служебных команд
VK_F14 = 0x7D   # пауза эмулятора (меню RESET поверх игры)

DESKTOPVERTRES = 117  # GetDeviceCaps: настоящая высота экрана
DPI_PER_MONITOR_V2 = ctypes.c_void_p(-4)

MB_ICONERROR = 0x10
MB_ICONINFORMATION = 0x40
MB_SETFOREGROUND = 0x10000


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


kernel32.GetLogicalDrives.argtypes = []
kernel32.GetLogicalDrives.restype = wt.DWORD
kernel32.GetDriveTypeW.argtypes = [wt.LPCWSTR]
kernel32.GetDriveTypeW.restype = wt.UINT
kernel32.GetVolumeInformationW.argtypes = [
    wt.LPCWSTR, wt.LPWSTR, wt.DWORD,
    ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD),
    wt.LPWSTR, wt.DWORD,
]
kernel32.GetVolumeInformationW.restype = wt.BOOL
kernel32.SetErrorMode.argtypes = [wt.UINT]
kernel32.SetErrorMode.restype = wt.UINT
kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
kernel32.CreateMutexW.restype = wt.HANDLE
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wt.DWORD
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE

user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
user32.EnumWindows.restype = wt.BOOL
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsWindowVisible.restype = wt.BOOL
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostMessageW.restype = wt.BOOL
user32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
user32.RegisterHotKey.restype = wt.BOOL
user32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wt.BOOL
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wt.HWND
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
user32.BringWindowToTop.argtypes = [wt.HWND]
user32.BringWindowToTop.restype = wt.BOOL
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.ShowWindow.restype = wt.BOOL
user32.IsIconic.argtypes = [wt.HWND]
user32.IsIconic.restype = wt.BOOL
user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
user32.AttachThreadInput.restype = wt.BOOL
user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT
user32.MapVirtualKeyW.argtypes = [wt.UINT, wt.UINT]
user32.MapVirtualKeyW.restype = wt.UINT
user32.MessageBoxW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT]
user32.MessageBoxW.restype = ctypes.c_int
user32.GetDC.argtypes = [wt.HWND]
user32.GetDC.restype = wt.HDC
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.ReleaseDC.restype = ctypes.c_int
gdi32.GetDeviceCaps.argtypes = [wt.HDC, ctypes.c_int]
gdi32.GetDeviceCaps.restype = ctypes.c_int


def screen_height() -> int:
    """Высота основного экрана в настоящих пикселях (масштаб Windows 125–150 % не мешает); 0 — не узнали."""
    hdc = user32.GetDC(None)
    if not hdc:
        return 0
    try:
        return gdi32.GetDeviceCaps(hdc, DESKTOPVERTRES)
    finally:
        user32.ReleaseDC(None, hdc)


def use_real_pixels() -> None:
    """Работать в настоящих точках экрана. Вызывать до первого окна.

    Без этого при масштабе Windows 125 % и больше система говорит программе, что экран меньше, чем он есть,
    а готовую картинку растягивает сама: заставка и меню получаются мутными."""
    try:
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        if user32.SetProcessDpiAwarenessContext(DPI_PER_MONITOR_V2):
            return
    except AttributeError:
        pass  # Windows старше 10-й
    user32.SetProcessDPIAware()


def set_quiet_error_mode() -> None:
    """Не показывать системные окна «Вставьте диск в устройство», когда опрашиваем пустой привод."""
    kernel32.SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOOPENFILEERRORBOX)


def drive_letters(types: set[int]) -> list[str]:
    """Буквы дисков нужных типов, например {DRIVE_CDROM} → ['E', 'H']."""
    mask = kernel32.GetLogicalDrives()
    letters = []
    for i, letter in enumerate(string.ascii_uppercase):
        if mask & (1 << i) and kernel32.GetDriveTypeW(f"{letter}:\\") in types:
            letters.append(letter)
    return letters


def volume_info(letter: str) -> tuple[str, int] | None:
    """(метка, серийный номер) диска в приводе или None, если диска нет или он ещё раскручивается."""
    label = ctypes.create_unicode_buffer(261)
    fs_name = ctypes.create_unicode_buffer(261)
    serial = wt.DWORD(0)
    ok = kernel32.GetVolumeInformationW(
        f"{letter}:\\", label, len(label), ctypes.byref(serial), None, None, fs_name, len(fs_name)
    )
    if not ok:
        return None
    return label.value, serial.value


def windows_of_process(pid: int, visible_only: bool = False) -> list[int]:
    """Окна верхнего уровня, которые принадлежат процессу."""
    found: list[int] = []

    def callback(hwnd, _lparam):
        owner = wt.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and (not visible_only or user32.IsWindowVisible(hwnd)):
            found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    return found


user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowRect.restype = wt.BOOL


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
user32.GetLastInputInfo.restype = wt.BOOL
kernel32.GetTickCount.argtypes = []
kernel32.GetTickCount.restype = wt.DWORD


def tick_count() -> int:
    """Миллисекунды с запуска Windows (в тех же единицах, что и last_input_tick)."""
    return kernel32.GetTickCount()


def last_input_tick() -> int:
    """Когда человек последний раз нажимал клавишу или двигал мышь (геймпад сюда не входит)."""
    info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    user32.GetLastInputInfo(ctypes.byref(info))
    return info.dwTime


def tick_diff(later: int, earlier: int) -> int:
    """Разница тиков с учётом того, что счётчик раз в 49 дней обнуляется."""
    diff = (later - earlier) & 0xFFFFFFFF
    return diff - 0x100000000 if diff >= 0x80000000 else diff


def window_area(hwnd) -> int:
    rect = wt.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return 0
    return max(0, rect.right - rect.left) * max(0, rect.bottom - rect.top)


def foreground_window() -> tuple[int, int, str]:
    """(окно, pid процесса, заголовок) активного сейчас окна."""
    hwnd = user32.GetForegroundWindow() or 0
    pid = wt.DWORD(0)
    if hwnd:
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return hwnd, pid.value, window_title(hwnd) if hwnd else ""


def class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, len(buf))
    return buf.value


def window_title(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, len(buf))
    return buf.value


def post_close(hwnd) -> bool:
    """Вежливо попросить окно закрыться (как нажатие на крестик)."""
    return bool(user32.PostMessageW(hwnd, WM_CLOSE, 0, 0))


def _key(vk: int, up: bool) -> INPUT:
    item = INPUT()
    item.type = INPUT_KEYBOARD
    item.u.ki = KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC), KEYEVENTF_KEYUP if up else 0, 0, 0)
    return item


def _send(*items: INPUT) -> int:
    array = (INPUT * len(items))(*items)
    return user32.SendInput(len(items), array, ctypes.sizeof(INPUT))


def press_key(vk: int, hold: float = 0.08) -> None:
    """Нажать и отпустить клавишу. Нажатие получит активное окно."""
    _send(_key(vk, up=False))
    time.sleep(hold)
    _send(_key(vk, up=True))


def force_foreground(hwnd) -> bool:
    """Вывести окно на передний план.

    Windows не даёт фоновой программе забирать фокус, поэтому используем два известных
    обходных пути: «прицепиться» к активному окну и, если не вышло, коротко «нажать» Alt.
    """
    if not hwnd:
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    foreground = user32.GetForegroundWindow()
    if foreground == hwnd:
        return True
    my_thread = kernel32.GetCurrentThreadId()
    fg_thread = user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
    attached = bool(fg_thread and fg_thread != my_thread and user32.AttachThreadInput(my_thread, fg_thread, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(my_thread, fg_thread, False)
    if user32.GetForegroundWindow() == hwnd:
        return True
    _send(_key(VK_MENU, up=False))
    user32.SetForegroundWindow(hwnd)
    _send(_key(VK_MENU, up=True))
    return user32.GetForegroundWindow() == hwnd


def message_box(text: str, title: str = "Shadow Moses", error: bool = False) -> None:
    flags = (MB_ICONERROR if error else MB_ICONINFORMATION) | MB_SETFOREGROUND
    user32.MessageBoxW(None, text, title, flags)


# --- права администратора, версии файлов, окно консоли ----------------------------

ERROR_CANCELLED = 1223  # в запросе прав администратора нажали «Нет»
SEE_MASK_NOCLOSEPROCESS = 0x00000040
SEE_MASK_FLAG_NO_UI = 0x00000400
SW_SHOWNORMAL = 1
STD_INPUT_HANDLE, STD_OUTPUT_HANDLE = -10, -11
ENABLE_QUICK_EDIT_MODE, ENABLE_EXTENDED_FLAGS = 0x0040, 0x0080


class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD), ("fMask", wt.ULONG), ("hwnd", wt.HWND), ("lpVerb", wt.LPCWSTR),
        ("lpFile", wt.LPCWSTR), ("lpParameters", wt.LPCWSTR), ("lpDirectory", wt.LPCWSTR), ("nShow", ctypes.c_int),
        ("hInstApp", wt.HINSTANCE), ("lpIDList", ctypes.c_void_p), ("lpClass", wt.LPCWSTR), ("hkeyClass", wt.HKEY),
        ("dwHotKey", wt.DWORD), ("hIcon", wt.HANDLE), ("hProcess", wt.HANDLE),
    ]


shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
shell32.ShellExecuteExW.restype = wt.BOOL
shell32.IsUserAnAdmin.argtypes = []
shell32.IsUserAnAdmin.restype = wt.BOOL
kernel32.GetStdHandle.argtypes = [wt.DWORD]
kernel32.GetStdHandle.restype = wt.HANDLE
kernel32.GetConsoleMode.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
kernel32.GetConsoleMode.restype = wt.BOOL
kernel32.SetConsoleMode.argtypes = [wt.HANDLE, wt.DWORD]
kernel32.SetConsoleMode.restype = wt.BOOL
kernel32.SetConsoleTitleW.argtypes = [wt.LPCWSTR]
kernel32.SetConsoleTitleW.restype = wt.BOOL
kernel32.SetConsoleTextAttribute.argtypes = [wt.HANDLE, wt.WORD]
kernel32.SetConsoleTextAttribute.restype = wt.BOOL


def is_admin() -> bool:
    return bool(shell32.IsUserAnAdmin())


def run_as_admin(exe: str, arguments: list[str], folder: str | None = None) -> int:
    """Запустить программу с правами администратора (Windows спросит разрешение). Возвращает дескриптор процесса.

    OSError с winerror 1223 — человек нажал «Нет».
    """
    info = SHELLEXECUTEINFOW(
        cbSize=ctypes.sizeof(SHELLEXECUTEINFOW), fMask=SEE_MASK_NOCLOSEPROCESS | SEE_MASK_FLAG_NO_UI, lpVerb="runas",
        lpFile=exe, lpParameters=subprocess.list2cmdline(arguments), lpDirectory=folder, nShow=SW_SHOWNORMAL)
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    return info.hProcess


def wait_process(handle: int, timeout: float) -> int | None:
    """Код выхода процесса по дескриптору из run_as_admin; None — за timeout секунд не закончился."""
    code = wt.DWORD()
    if kernel32.WaitForSingleObject(handle, int(timeout * 1000)) != 0 or \
            not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
        return None
    return code.value


def file_version(path) -> tuple[int, int, int, int]:
    """Версия exe или dll, например (14, 51, 36247, 0). Нет файла или версии — нули."""
    version = ctypes.WinDLL("version")
    size = version.GetFileVersionInfoSizeW(ctypes.c_wchar_p(str(path)), None)
    if not size:
        return 0, 0, 0, 0
    data = ctypes.create_string_buffer(size)
    fixed, length = ctypes.POINTER(wt.DWORD)(), wt.UINT()
    if not version.GetFileVersionInfoW(ctypes.c_wchar_p(str(path)), 0, size, data) or not version.VerQueryValueW(
            data, ctypes.c_wchar_p("\\"), ctypes.byref(fixed), ctypes.byref(length)):
        return 0, 0, 0, 0
    high, low = fixed[2], fixed[3]  # VS_FIXEDFILEINFO: dwFileVersionMS, dwFileVersionLS
    return high >> 16, high & 0xFFFF, low >> 16, low & 0xFFFF


def prepare_console(title: str) -> None:
    """Окно с текстом: дать ему имя и отключить выделение мышью.

    Обычно щелчок по такому окну начинает выделение, и программа замирает на первой же строке, пока не нажмут Esc, —
    со стороны это выглядит как зависшая установка.
    """
    kernel32.SetConsoleTitleW(title)
    handle, mode = kernel32.GetStdHandle(STD_INPUT_HANDLE & 0xFFFFFFFF), wt.DWORD()
    if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        kernel32.SetConsoleMode(handle, mode.value & ~ENABLE_QUICK_EDIT_MODE | ENABLE_EXTENDED_FLAGS)


def console_color(color: int = 7) -> None:
    """Цвет следующих строк в окне с текстом: 10 зелёный, 14 жёлтый, 12 красный, 7 обычный."""
    kernel32.SetConsoleTextAttribute(kernel32.GetStdHandle(STD_OUTPUT_HANDLE & 0xFFFFFFFF), color)


class SingleInstance:
    """Не даёт запустить программу второй раз (иначе две копии будут запускать игры одновременно)."""

    def __init__(self, name: str):
        # Мьютексом владеем: тогда запускатель может ждать его освобождения (то есть выхода программы)
        self._handle = kernel32.CreateMutexW(None, True, name)
        self.already_running = ctypes.get_last_error() == ERROR_ALREADY_EXISTS

    def release(self) -> None:
        if self._handle:
            if not self.already_running:
                kernel32.ReleaseMutex(self._handle)
            kernel32.CloseHandle(self._handle)
            self._handle = None


# --- чужие процессы и события -------------------------------------------------

SYNCHRONIZE = 0x00100000
PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
EVENT_MODIFY_STATE = 0x0002
STILL_ACTIVE = 259
WAIT_OBJECT_0 = 0
WAIT_ABANDONED = 0x80
WAIT_TIMEOUT = 0x102
INFINITE = 0xFFFFFFFF

kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(wt.FILETIME)] * 4
kernel32.GetProcessTimes.restype = wt.BOOL
kernel32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
kernel32.GetExitCodeProcess.restype = wt.BOOL
kernel32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
kernel32.TerminateProcess.restype = wt.BOOL
kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
kernel32.WaitForSingleObject.restype = wt.DWORD
kernel32.OpenEventW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
kernel32.OpenEventW.restype = wt.HANDLE
kernel32.SetEvent.argtypes = [wt.HANDLE]
kernel32.SetEvent.restype = wt.BOOL
kernel32.OpenMutexW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
kernel32.OpenMutexW.restype = wt.HANDLE
kernel32.ReleaseMutex.argtypes = [wt.HANDLE]
kernel32.ReleaseMutex.restype = wt.BOOL


def _creation_time(handle) -> int:
    times = [wt.FILETIME() for _ in range(4)]
    if not kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
        return 0
    return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime


def process_started(pid: int) -> int | None:
    """Время запуска процесса (по нему отличаем «тот самый» процесс от нового с тем же номером)."""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        return _creation_time(handle) or None
    finally:
        kernel32.CloseHandle(handle)


class AttachedProcess:
    """Уже работающий процесс, запущенный не нами (или прошлой копией программы).

    Умеет то же, что нужно от subprocess.Popen: pid, poll(), wait(), kill(), returncode.
    """

    def __init__(self, pid: int, handle):
        self.pid = pid
        self._handle = handle
        self.returncode = None

    @classmethod
    def open(cls, pid: int, started: int) -> AttachedProcess | None:
        """Открыть процесс, если он ещё жив и это тот же процесс (совпадает время запуска)."""
        handle = kernel32.OpenProcess(SYNCHRONIZE | PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION,
                                      False, pid)
        if not handle:
            return None
        process = cls(pid, handle)
        if _creation_time(handle) != started or process.poll() is not None:
            process.close()
            return None
        return process

    def poll(self):
        if self.returncode is None and self._handle:
            code = wt.DWORD()
            if kernel32.GetExitCodeProcess(self._handle, ctypes.byref(code)) and code.value != STILL_ACTIVE:
                self.returncode = code.value
        return self.returncode

    def wait(self, timeout: float | None = None):
        ms = INFINITE if timeout is None else int(timeout * 1000)
        if self._handle and kernel32.WaitForSingleObject(self._handle, ms) == WAIT_TIMEOUT:
            raise subprocess.TimeoutExpired(f"pid {self.pid}", timeout)
        return self.poll()

    def kill(self) -> None:
        if self._handle and self.poll() is None:
            kernel32.TerminateProcess(self._handle, 1)

    terminate = kill

    def close(self) -> None:
        if self._handle:
            kernel32.CloseHandle(self._handle)
            self._handle = None


def set_named_event(name: str) -> int | None:
    """Взвести именованное событие. Возвращает дескриптор (его нужно закрыть) или None, если события нет."""
    handle = kernel32.OpenEventW(EVENT_MODIFY_STATE | SYNCHRONIZE, False, name)
    if not handle:
        return None
    kernel32.SetEvent(handle)
    return handle


def wait_mutex_free(name: str, timeout: float) -> bool:
    """Дождаться, пока именованный мьютекс освободят (программа, которая его держит, закроется)."""
    handle = kernel32.OpenMutexW(SYNCHRONIZE, False, name)
    if not handle:
        return True  # такого мьютекса нет — никто его не держит
    try:
        result = kernel32.WaitForSingleObject(handle, int(timeout * 1000))
        if result in (WAIT_OBJECT_0, WAIT_ABANDONED):
            kernel32.ReleaseMutex(handle)
            return True
        return False
    finally:
        kernel32.CloseHandle(handle)


def close_handle(handle) -> None:
    if handle:
        kernel32.CloseHandle(handle)


QUNS_RUNNING_D3D_FULL_SCREEN = 3


def exclusive_fullscreen() -> bool:
    """На экране игра в эксклюзивном полноэкранном режиме (Direct3D): поверх неё окна не видны."""
    state = ctypes.c_int(0)
    try:
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
            return False
    except (OSError, AttributeError):
        return False
    return state.value == QUNS_RUNNING_D3D_FULL_SCREEN


SW_MINIMIZE, SW_RESTORE = 6, 9
user32.ShowWindowAsync.argtypes = [wt.HWND, ctypes.c_int]
user32.ShowWindowAsync.restype = wt.BOOL


def minimize(hwnd, wait: float = 2.0) -> bool:
    """Свернуть окно (как Alt+Tab из полноэкранной игры) и дождаться, пока оно свернётся."""
    user32.ShowWindowAsync(hwnd, SW_MINIMIZE)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if user32.IsIconic(hwnd):
            time.sleep(0.3)  # экран успевает вернуться в разрешение рабочего стола
            return True
        time.sleep(0.05)
    return bool(user32.IsIconic(hwnd))


def restore(hwnd) -> None:
    user32.ShowWindowAsync(hwnd, SW_RESTORE)

