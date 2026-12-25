"""Гнёзда геймпадов на корпусе: левое — игрок 1, правое — игрок 2, как на настоящей консоли.

Windows раздаёт геймпадам места XInput (0–3) в порядке подключения, а не по гнёздам. Какое место
у геймпада в каком гнезде, узнаём у драйвера Xbox 360 (XUSB): он сообщает «лампочку игрока»
(она и есть место XInput) и где геймпад в дереве USB. Гнездо записано как путь внутри хаба
консоли, например «USB(1)#USB(4)»: он не меняется, в какой бы порт компьютера ни воткнули хаб.

Настройка лежит в System\\pad_sockets.json, её записывает «Настроить гнёзда геймпадов.cmd».
"""

from __future__ import annotations

import ctypes
import json
import logging
import re
import time
import uuid
from ctypes import wintypes as wt
from dataclasses import asdict, dataclass
from pathlib import Path

log = logging.getLogger(__name__)

Ports = tuple[int | None, int | None]  # как emulators.Ports: место XInput для порта 1 и порта 2
MAX_PADS = 4


@dataclass(frozen=True)
class Sockets:
    """Настройка гнёзд: какой хаб и какие пути внутри него у левого и правого гнезда."""

    hub: str      # «VID_214B&PID_7260» — хаб внутри корпуса
    player1: str  # путь левого гнезда внутри хаба, например «USB(1)#USB(4)»
    player2: str

    @classmethod
    def load(cls, path: Path) -> Sockets | None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return cls(hub=str(raw["hub"]), player1=str(raw["player1"]), player2=str(raw["player2"]))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("Не удалось прочитать %s: %s", path, e)
            return None

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


@dataclass(frozen=True)
class Pad:
    """Геймпад Xbox 360 (XUSB), который видит Windows."""

    slot: int | None                        # место XInput 0–3 (None — драйвер не сказал)
    location: str                           # путь в дереве USB, «PCIROOT(0)#…#USB(7)#USB(1)#USB(4)»
    ancestors: tuple[tuple[str, str], ...]  # (ИД устройства, путь) родителей: хабы и т. д., от ближнего


def led_to_slot(led: int) -> int | None:
    """«Лампочка игрока» XUSB → место XInput. 2–5: мигает, потом горит 1–4; 6–9: горит 1–4."""
    if 2 <= led <= 5:
        return led - 2
    if 6 <= led <= 9:
        return led - 6
    return None


def vid_pid(device_id: str) -> str | None:
    match = re.search(r"VID_[0-9A-F]{4}&PID_[0-9A-F]{4}", device_id.upper())
    return match.group(0) if match else None


def port_of(pad: Pad) -> str:
    """Путь разъёма USB, в который воткнут геймпад.

    Составной геймпад (например, 8BitDo) для Windows — часть большого устройства, и к пути дописан
    номер этой части: «…#USB(4)#USBMI(0)». Разъём — всё, что до него.
    """
    return re.sub(r"(#USBMI\(\d+\))+$", "", pad.location, flags=re.IGNORECASE)


def socket_of(pad: Pad, hub: str) -> str | None:
    """Путь гнезда внутри хаба консоли или None, если геймпад воткнут не в этот хаб.

    Хаб может состоять из нескольких микросхем с одинаковым VID/PID, вложенных друг в друга, —
    отсчитываем от самой верхней.
    """
    top = None
    for device_id, location in pad.ancestors:
        if vid_pid(device_id) == hub.upper():
            top = location
        elif top is not None:
            break
    port = port_of(pad)
    if not top or not port.startswith(top + "#"):
        return None
    return port[len(top) + 1:]


def hub_of(pad: Pad) -> str | None:
    """VID/PID хаба, в который воткнут геймпад (для настройки гнёзд)."""
    port = port_of(pad)
    for device_id, location in pad.ancestors:
        if location != port:  # у составного геймпада ближайший родитель — он сам целиком, а не хаб
            return vid_pid(device_id)
    return None


def socket_slots(sockets: Sockets | None, pads: list[Pad]) -> dict[int, int]:
    """Игрок (1, 2) → место XInput геймпада, который воткнут в его гнездо."""
    if sockets is None:
        return {}
    found = {}
    for pad in pads:
        where = socket_of(pad, sockets.hub)
        for player, path in ((1, sockets.player1), (2, sockets.player2)):
            if where == path and pad.slot is not None:
                found[player] = pad.slot
    return found


def home_ports(by_socket: dict[int, int], present: list[int]) -> Ports:
    """Какой геймпад в каком порту консоли, если никто ничего не переставлял.

    Геймпад из левого гнезда — игрок 1, из правого — игрок 2. Пустой порт получает геймпад,
    воткнутый мимо гнёзд (например, прямо в компьютер), а если такого нет — место, которое
    Windows отдаст следующему подключённому геймпаду: так геймпад можно подключить посреди игры.
    Без настройки гнёзд получается обычный порядок (0, 1).
    """
    ports: list[int | None] = [by_socket.get(1), by_socket.get(2)]
    taken = {slot for slot in ports if slot is not None}
    spare = [slot for slot in sorted(present) if slot not in taken]
    spare += [slot for slot in range(MAX_PADS) if slot not in taken and slot not in spare]
    for i, slot in enumerate(ports):
        if slot is None:
            ports[i] = spare.pop(0)
    return ports[0], ports[1]


# --- Windows: геймпады XUSB ------------------------------------------------------

class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]


class _SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("InterfaceClassGuid", _GUID), ("Flags", wt.DWORD),
                ("Reserved", ctypes.c_size_t)]


class _SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("ClassGuid", _GUID), ("DevInst", wt.DWORD), ("Reserved", ctypes.c_size_t)]


_XUSB_GUID = _GUID()
ctypes.memmove(ctypes.byref(_XUSB_GUID), uuid.UUID("EC87F1E3-C13B-4100-B5F7-8B84D54260CB").bytes_le, 16)
_DIGCF_PRESENT, _DIGCF_DEVICEINTERFACE = 0x2, 0x10
_CM_DRP_LOCATION_PATHS = 0x24
_IOCTL_XUSB_GET_LED_STATE = 0x8000E008
_GENERIC_READ_WRITE = 0xC0000000
_FILE_SHARE_READ_WRITE = 0x3
_OPEN_EXISTING = 3
_INVALID_HANDLE = ctypes.c_void_p(-1).value

_setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
_cfgmgr = ctypes.WinDLL("cfgmgr32")
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(_GUID), wt.LPCWSTR, wt.HWND, wt.DWORD]
_setupapi.SetupDiGetClassDevsW.restype = wt.HANDLE
_setupapi.SetupDiEnumDeviceInterfaces.argtypes = [wt.HANDLE, wt.LPVOID, ctypes.POINTER(_GUID), wt.DWORD, wt.LPVOID]
_setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [wt.HANDLE, wt.LPVOID, wt.LPVOID, wt.DWORD,
                                                       ctypes.POINTER(wt.DWORD), wt.LPVOID]
_setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wt.HANDLE]
_cfgmgr.CM_Get_Device_IDW.argtypes = [wt.DWORD, wt.LPWSTR, wt.ULONG, wt.ULONG]
_cfgmgr.CM_Get_Parent.argtypes = [ctypes.POINTER(wt.DWORD), wt.DWORD, wt.ULONG]
_cfgmgr.CM_Get_DevNode_Registry_PropertyW.argtypes = [wt.DWORD, wt.ULONG, wt.LPVOID, wt.LPVOID,
                                                      ctypes.POINTER(wt.ULONG), wt.ULONG]
_kernel32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE]
_kernel32.CreateFileW.restype = wt.HANDLE
_kernel32.DeviceIoControl.argtypes = [wt.HANDLE, wt.DWORD, wt.LPVOID, wt.DWORD, wt.LPVOID, wt.DWORD,
                                      ctypes.POINTER(wt.DWORD), wt.LPVOID]
_kernel32.CloseHandle.argtypes = [wt.HANDLE]


def _device_id(devinst: int) -> str:
    buf = ctypes.create_unicode_buffer(512)
    return buf.value if _cfgmgr.CM_Get_Device_IDW(devinst, buf, 512, 0) == 0 else ""


def _location(devinst: int) -> str:
    """Первый из путей устройства (LocationPaths), вида «PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(7)»."""
    buf = ctypes.create_unicode_buffer(2048)
    size = wt.ULONG(ctypes.sizeof(buf))
    if _cfgmgr.CM_Get_DevNode_Registry_PropertyW(devinst, _CM_DRP_LOCATION_PATHS, None, buf, ctypes.byref(size), 0):
        return ""
    return buf.value  # строки разделены нулём — buf.value берёт первую


def _ancestors(devinst: int, depth: int = 8) -> tuple[tuple[str, str], ...]:
    found = []
    node = devinst
    for _ in range(depth):
        parent = wt.DWORD()
        if _cfgmgr.CM_Get_Parent(ctypes.byref(parent), node, 0) != 0:
            break
        node = parent.value
        found.append((_device_id(node), _location(node)))
    return tuple(found)


def _led(path: str) -> int | None:
    handle = _kernel32.CreateFileW(path, _GENERIC_READ_WRITE, _FILE_SHARE_READ_WRITE, None, _OPEN_EXISTING, 0, None)
    if not handle or handle == _INVALID_HANDLE:
        return None
    try:
        request = (ctypes.c_ubyte * 3)(0x01, 0x01, 0x00)  # версия протокола XUSB 1.1, геймпад №0 на устройстве
        reply = (ctypes.c_ubyte * 3)()
        got = wt.DWORD()
        if not _kernel32.DeviceIoControl(handle, _IOCTL_XUSB_GET_LED_STATE, request, 3, reply, 3,
                                         ctypes.byref(got), None) or got.value < 3:
            return None
        return reply[2]
    finally:
        _kernel32.CloseHandle(handle)


def xusb_pads() -> list[Pad]:
    """Все подключённые геймпады Xbox 360 с их местом XInput и путём в дереве USB."""
    info = _setupapi.SetupDiGetClassDevsW(ctypes.byref(_XUSB_GUID), None, None,
                                          _DIGCF_PRESENT | _DIGCF_DEVICEINTERFACE)
    if not info or info == _INVALID_HANDLE:
        return []
    pads = []
    try:
        index = 0
        while True:
            iface = _SP_DEVICE_INTERFACE_DATA(cbSize=ctypes.sizeof(_SP_DEVICE_INTERFACE_DATA))
            if not _setupapi.SetupDiEnumDeviceInterfaces(info, None, ctypes.byref(_XUSB_GUID), index,
                                                         ctypes.byref(iface)):
                break
            index += 1
            size = wt.DWORD()
            _setupapi.SetupDiGetDeviceInterfaceDetailW(info, ctypes.byref(iface), None, 0, ctypes.byref(size), None)
            detail = ctypes.create_string_buffer(max(size.value, 16))
            ctypes.cast(detail, ctypes.POINTER(wt.DWORD))[0] = 8  # cbSize структуры SP_DEVICE_INTERFACE_DETAIL_DATA_W
            devinfo = _SP_DEVINFO_DATA(cbSize=ctypes.sizeof(_SP_DEVINFO_DATA))
            if not _setupapi.SetupDiGetDeviceInterfaceDetailW(info, ctypes.byref(iface), detail, size, None,
                                                              ctypes.byref(devinfo)):
                continue
            path = ctypes.wstring_at(ctypes.addressof(detail) + 4)
            led = _led(path)
            pads.append(Pad(slot=led_to_slot(led) if led is not None else None,
                            location=_location(devinfo.DevInst), ancestors=_ancestors(devinfo.DevInst)))
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(info)
    return pads


class PadPorts:
    """Расстановка геймпадов по портам консоли перед запуском игры."""

    def __init__(self, settings_file: Path, present=lambda: [0], pads=xusb_pads):
        self._file = settings_file
        self._present = present  # места XInput подключённых геймпадов
        self._pads = pads
        self._logged = None  # что записали в журнал в прошлый раз — повторы не пишем

    def home(self) -> Ports:
        sockets = Sockets.load(self._file)
        try:
            found = socket_slots(sockets, self._pads()) if sockets else {}
        except OSError as e:
            log.warning("Не удалось узнать гнёзда геймпадов: %s", e)
            found = {}
        ports = home_ports(found, self._present())
        if sockets is not None and (ports, tuple(found)) != self._logged:
            self._logged = (ports, tuple(found))
            where = {1: "левое гнездо", 2: "правое гнездо"}
            log.info("Геймпады: игрок 1 — №%s%s, игрок 2 — №%s%s",
                     ports[0], f" ({where[1]})" if 1 in found else "",
                     ports[1], f" ({where[2]})" if 2 in found else "")
        return ports


def wait_for_press(xinput, timeout: float) -> int | None:
    """Место XInput геймпада, на котором нажали кнопку (кнопки, зажатые заранее, не считаются)."""
    held = {i: xinput.buttons(i) or 0 for i in range(MAX_PADS)}
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for i in range(MAX_PADS):
            buttons = xinput.buttons(i)
            if buttons is None:
                held[i] = 0
            elif buttons & ~held[i]:
                return i
            else:
                held[i] = buttons
        time.sleep(0.05)
    return None
