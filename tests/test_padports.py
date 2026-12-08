import tempfile
import unittest
from pathlib import Path

from shadowmoses.padports import Pad, PadPorts, Sockets, home_ports, hub_of, led_to_slot, socket_of, socket_slots

HUB = "VID_214B&PID_7260"
ROOT = "PCIROOT(0)#PCI(1400)#USBROOT(0)"


def pad(slot, *ports, hub_port="USB(7)"):
    """Геймпад в хабе консоли: хаб воткнут в hub_port компьютера, внутри хаба путь ports."""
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
    return Pad(slot=slot, location=f"{location}#{ports[-1]}", ancestors=tuple(ancestors))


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

    def test_pad_plugged_into_pc_has_no_socket(self):
        direct = Pad(slot=0, location=f"{ROOT}#USB(3)", ancestors=(("USB\\ROOT_HUB30\\4&1&0&0", ROOT),))
        self.assertIsNone(socket_of(direct, HUB))

    def test_socket_slots(self):
        pads = [pad(1, "USB(1)", "USB(4)"), pad(0, "USB(4)"), pad(2, "USB(2)")]
        self.assertEqual(socket_slots(SOCKETS, pads), {1: 1, 2: 0})
        self.assertEqual(socket_slots(None, pads), {})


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
