import tempfile
import unittest
from pathlib import Path
from unittest import mock

from shadowmoses import padsetup
from shadowmoses.padports import Pad, PadPorts, Sockets, home_ports, hub_of, led_to_slot, socket_of, socket_slots

HUB = "VID_214B&PID_7260"
ROOT = "PCIROOT(0)#PCI(1400)#USBROOT(0)"


def pad(slot, *ports, hub_port="USB(7)", composite=False):
    """Геймпад в хабе консоли: хаб воткнут в hub_port компьютера, внутри хаба путь ports.

    composite — составное устройство, как 8BitDo (VID_2DC8&PID_310A, часть MI_00): путь снят с настоящего.
    """
    top = f"{ROOT}#{hub_port}"
    ancestors = []
    location = top
    chips = [top]
    for part in ports[:-1]:  # вложенные микросхемы хаба
        location = f"{location}#{part}"
        chips.append(location)
    for chip in reversed(chips):
        ancestors.append((f"USB\\{HUB}\\5&X&0&7", chip))
    ancestors.append(("USB\\ROOT_HUB30\\4&1&0&0", ROOT))
    port = f"{location}#{ports[-1]}"
    if composite:
        return Pad(slot=slot, location=f"{port}#USBMI(0)",
                   ancestors=(("USB\\VID_2DC8&PID_310A\\ACEC9EA4DB", port), *ancestors))
    return Pad(slot=slot, location=port, ancestors=tuple(ancestors))


SOCKETS = Sockets(hub=HUB, player1="USB(1)#USB(4)", player2="USB(4)")


class SocketTests(unittest.TestCase):
    def test_led_to_slot(self):
        self.assertEqual([led_to_slot(v) for v in (0, 1, 2, 5, 6, 7, 9, 10)], [None, None, 0, 3, 0, 1, 3, None])

    def test_socket_path_is_relative_to_topmost_hub_chip(self):
        self.assertEqual(socket_of(pad(0, "USB(1)", "USB(4)"), HUB), "USB(1)#USB(4)")
        self.assertEqual(socket_of(pad(1, "USB(4)"), HUB), "USB(4)")
        self.assertEqual(hub_of(pad(1, "USB(4)")), HUB)

    def test_same_socket_on_any_pc_port(self):
        self.assertEqual(socket_of(pad(0, "USB(1)", "USB(4)", hub_port="USB(2)#USB(3)"), HUB), "USB(1)#USB(4)")

    def test_composite_pad_is_found_in_its_socket(self):
        for ports in (("USB(1)", "USB(4)"), ("USB(4)",)):
            both = pad(0, *ports), pad(0, *ports, composite=True)
            self.assertEqual({socket_of(p, HUB) for p in both}, {"#".join(ports)})
            self.assertEqual({hub_of(p) for p in both}, {HUB})
        mixed = [pad(0, "USB(1)", "USB(4)"), pad(1, "USB(4)", composite=True)]
        self.assertEqual(socket_slots(SOCKETS, mixed), {1: 0, 2: 1})

    def test_composite_pad_plugged_into_pc_has_no_socket(self):
        port = f"{ROOT}#USB(3)"
        direct = Pad(slot=0, location=f"{port}#USBMI(0)",
                     ancestors=(("USB\\VID_2DC8&PID_310A\\ACEC9EA4DB", port), ("USB\\ROOT_HUB30\\4&1&0&0", ROOT)))
        self.assertIsNone(socket_of(direct, HUB))
        self.assertIsNone(hub_of(direct))

    def test_pad_plugged_into_pc_has_no_socket(self):
        direct = Pad(slot=0, location=f"{ROOT}#USB(3)", ancestors=(("USB\\ROOT_HUB30\\4&1&0&0", ROOT),))
        self.assertIsNone(socket_of(direct, HUB))

    def test_socket_slots(self):
        pads = [pad(1, "USB(1)", "USB(4)"), pad(0, "USB(4)"), pad(2, "USB(2)")]
        self.assertEqual(socket_slots(SOCKETS, pads), {1: 1, 2: 0})
        self.assertEqual(socket_slots(None, pads), {})


class SetupTests(unittest.TestCase):
    """«Настроить гнёзда геймпадов»: нажали на левом, потом на правом."""

    def run_setup(self, left, right):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(padsetup.winapi, "message_box"), \
                mock.patch.object(padsetup, "wait_for_press", side_effect=[left.slot, right.slot]), \
                mock.patch.object(padsetup, "xusb_pads", side_effect=[[left], [right]]):
            path = Path(tmp) / "pad_sockets.json"
            padsetup.configure(None, path)
            return Sockets.load(path)

    def test_any_kind_of_pad(self):
        for a in (False, True):
            for b in (False, True):
                got = self.run_setup(pad(0, "USB(1)", "USB(4)", composite=a), pad(1, "USB(4)", composite=b))
                self.assertEqual(got, SOCKETS)

    def test_one_pad_moved_from_left_to_right(self):
        got = self.run_setup(pad(0, "USB(1)", "USB(4)", composite=True), pad(0, "USB(4)", composite=True))
        self.assertEqual(got, SOCKETS)

    def test_same_socket_twice_is_refused(self):
        with self.assertRaises(padsetup.SetupError):
            self.run_setup(pad(0, "USB(4)", composite=True), pad(0, "USB(4)", composite=True))


class HomePortsTests(unittest.TestCase):
    def test_without_settings_order_is_normal(self):
        self.assertEqual(home_ports({}, [0, 1]), (0, 1))
        self.assertEqual(home_ports({}, []), (0, 1))

    def test_sockets_decide_players(self):
        self.assertEqual(home_ports({1: 1, 2: 0}, [0, 1]), (1, 0))

    def test_only_right_socket_used(self):
        # левое гнездо пусто: порт 1 ждёт место, которое Windows отдаст следующему геймпаду
        self.assertEqual(home_ports({2: 0}, [0]), (1, 0))

    def test_pad_outside_sockets_fills_empty_port(self):
        self.assertEqual(home_ports({1: 1}, [0, 1]), (1, 0))
        self.assertEqual(home_ports({}, [2, 3]), (2, 3))


class PadPortsTests(unittest.TestCase):
    def test_reads_settings_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pad_sockets.json"
            pads = [pad(1, "USB(1)", "USB(4)"), pad(0, "USB(4)")]
            ports = PadPorts(path, present=lambda: [0, 1], pads=lambda: pads)
            self.assertEqual(ports.home(), (0, 1))  # настройки ещё нет
            SOCKETS.save(path)
            self.assertEqual(Sockets.load(path), SOCKETS)
            self.assertEqual(ports.home(), (1, 0))

    def test_broken_settings_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pad_sockets.json"
            path.write_text("{oops", encoding="utf-8")
            with self.assertLogs("shadowmoses.padports", "WARNING"):
                self.assertIsNone(Sockets.load(path))


if __name__ == "__main__":
    unittest.main()
