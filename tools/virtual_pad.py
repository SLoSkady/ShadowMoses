r"""Виртуальный геймпад Xbox 360 для проверок без настоящего геймпада.

Нужен драйвер ViGEmBus (Nefarius Virtual Gamepad Emulation Bus). Для Windows и эмуляторов это
обычный геймпад XInput, такой же, как 8BitDo или Xbox. С ним можно проверить, что игры слушаются
кнопок и что работают комбинации SELECT + START и SELECT + L1 + R1.

    py tools\virtual_pad.py START            # подключить, нажать START, отключить
    py tools\virtual_pad.py BACK+START:2     # зажать SELECT + START на 2 секунды

Из своего кода: pad = VirtualPad(); pad.tap(START); pad.close().
Драйвер общается через DeviceIoControl; структуры такие же, как в ViGEmClient (ViGEmBusShared.h).
"""
import ctypes
import time
from ctypes import wintypes as wt

setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]


GUID_VIGEM = GUID(0x96E42B22, 0xF5E9, 0x42F8, (ctypes.c_ubyte * 8)(0xB0, 0x43, 0xED, 0x0F, 0x93, 0x2F, 0x01, 0x4F))


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("InterfaceClassGuid", GUID), ("Flags", wt.DWORD), ("Reserved", ctypes.c_size_t)]


DIGCF_PRESENT, DIGCF_DEVICEINTERFACE = 0x2, 0x10
GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
OPEN_EXISTING = 3
INVALID_HANDLE = ctypes.c_void_p(-1).value


def ctl(function, access):
    return (0x2A << 16) | (access << 14) | (function << 2)


BASE = 0x801
IOCTL_PLUGIN = ctl(BASE + 0x000, 2)
IOCTL_UNPLUG = ctl(BASE + 0x001, 2)
IOCTL_CHECK_VERSION = ctl(BASE + 0x002, 2)
IOCTL_WAIT_READY = ctl(BASE + 0x003, 2)
IOCTL_XUSB_SUBMIT = ctl(BASE + 0x201, 2)
IOCTL_XUSB_USER_INDEX = ctl(BASE + 0x206, 3)

A, B, X, Y = 0x1000, 0x2000, 0x4000, 0x8000
UP, DOWN, LEFT, RIGHT = 0x1, 0x2, 0x4, 0x8
START, BACK, L3, R3, LB, RB = 0x10, 0x20, 0x40, 0x80, 0x100, 0x200

setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wt.LPCWSTR, wt.HWND, wt.DWORD]
setupapi.SetupDiEnumDeviceInterfaces.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(GUID), wt.DWORD,
                                                 ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
                                                      ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
kernel32.CreateFileW.restype = ctypes.c_void_p
kernel32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.c_void_p]
kernel32.DeviceIoControl.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD,
                                     ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]


def bus_path() -> str:
    info = setupapi.SetupDiGetClassDevsW(ctypes.byref(GUID_VIGEM), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
    try:
        data = SP_DEVICE_INTERFACE_DATA()
        data.cbSize = ctypes.sizeof(data)
        if not setupapi.SetupDiEnumDeviceInterfaces(info, None, ctypes.byref(GUID_VIGEM), 0, ctypes.byref(data)):
            raise OSError("ViGEmBus не найден")
        need = wt.DWORD()
        setupapi.SetupDiGetDeviceInterfaceDetailW(info, ctypes.byref(data), None, 0, ctypes.byref(need), None)
        buf = ctypes.create_string_buffer(need.value)
        ctypes.cast(buf, ctypes.POINTER(wt.DWORD))[0] = 8  # cbSize для 64 бит
        if not setupapi.SetupDiGetDeviceInterfaceDetailW(info, ctypes.byref(data), buf, need, None, None):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.wstring_at(ctypes.addressof(buf) + 4)
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(info)


class VirtualPad:
    def __init__(self):
        self.handle = kernel32.CreateFileW(bus_path(), GENERIC_READ | GENERIC_WRITE, 3, None, OPEN_EXISTING, 0, None)
        if self.handle in (None, INVALID_HANDLE):
            raise ctypes.WinError(ctypes.get_last_error())
        self._io(IOCTL_CHECK_VERSION, (ctypes.c_ulong * 2)(8, 1))
        self.serial = None
        for serial in range(1, 17):
            plugin = (ctypes.c_ubyte * 16)()
            ctypes.memmove(plugin, (ctypes.c_ulong * 3)(16, serial, 0), 12)
            ctypes.memmove(ctypes.byref(plugin, 12), (ctypes.c_ushort * 2)(0x045E, 0x028E), 4)
            if self._io(IOCTL_PLUGIN, plugin, check=False):
                self.serial = serial
                break
        if self.serial is None:
            raise OSError("не удалось подключить виртуальный геймпад")
        self._io(IOCTL_WAIT_READY, (ctypes.c_ulong * 2)(8, self.serial))
        self.buttons = 0

    def _io(self, code, inbuf, outbuf=None, check=True) -> bool:
        done = wt.DWORD()
        ok = kernel32.DeviceIoControl(self.handle, code, inbuf, ctypes.sizeof(inbuf), outbuf,
                                      ctypes.sizeof(outbuf) if outbuf is not None else 0, ctypes.byref(done), None)
        if not ok and check:
            raise ctypes.WinError(ctypes.get_last_error())
        return bool(ok)

    def user_index(self) -> int:
        buf = (ctypes.c_ulong * 3)(12, self.serial, 0)
        self._io(IOCTL_XUSB_USER_INDEX, buf, buf)
        return buf[2]

    def send(self, buttons: int = 0, lt: int = 0, rt: int = 0, lx: int = 0, ly: int = 0) -> None:
        report = (ctypes.c_ubyte * 20)()
        ctypes.memmove(report, (ctypes.c_ulong * 2)(20, self.serial), 8)
        ctypes.memmove(ctypes.byref(report, 8), (ctypes.c_ushort * 1)(buttons), 2)
        report[10], report[11] = lt, rt
        ctypes.memmove(ctypes.byref(report, 12), (ctypes.c_short * 4)(lx, ly, 0, 0), 8)
        self._io(IOCTL_XUSB_SUBMIT, report)

    def tap(self, buttons: int, hold: float = 0.15, after: float = 0.4) -> None:
        self.send(buttons)
        time.sleep(hold)
        self.send(0)
        time.sleep(after)

    def hold(self, buttons: int, seconds: float) -> None:
        self.send(buttons)
        time.sleep(seconds)
        self.send(0)

    def close(self) -> None:
        if self.serial is not None:
            self._io(IOCTL_UNPLUG, (ctypes.c_ulong * 2)(8, self.serial), check=False)
            self.serial = None
        if self.handle:
            kernel32.CloseHandle(self.handle)
            self.handle = None


NAMES = {"A": A, "B": B, "X": X, "Y": Y, "UP": UP, "DOWN": DOWN, "LEFT": LEFT, "RIGHT": RIGHT,
         "START": START, "BACK": BACK, "L3": L3, "R3": R3, "LB": LB, "RB": RB}


def main(argv: list[str]) -> int:
    pad = VirtualPad()
    print(f"Виртуальный геймпад подключён, номер XInput: {pad.user_index()}")
    try:
        time.sleep(1.5)  # даём Windows и играм заметить новый геймпад
        for step in argv:
            names, _, seconds = step.partition(":")
            buttons = 0
            for name in names.upper().split("+"):
                buttons |= NAMES[name]
            pad.hold(buttons, float(seconds or 0.2))
            time.sleep(0.5)
    finally:
        pad.close()
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
