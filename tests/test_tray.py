import ctypes
import threading
import time
import unittest

from shadowmoses import winapi
from shadowmoses.tray import TrayWindow
from tests import console_is_open


class HotkeyTests(unittest.TestCase):
    def make(self, hotkeys):
        return TrayWindow("test", None, lambda: None, lambda: [], lambda c: None, hotkeys=hotkeys)

    def test_wm_hotkey_calls_action(self):
        hits = []
        tray = self.make({winapi.VK_F23: lambda: hits.append(1)})
        tray._hotkey_ids = {1: lambda: hits.append(1)}
        self.assertEqual(tray._window_proc(None, winapi.WM_HOTKEY, 1, 0), 0)
        self.assertEqual(hits, [1])

    def test_unknown_hotkey_is_ignored(self):
        tray = self.make({})
        self.assertEqual(tray._window_proc(None, winapi.WM_HOTKEY, 7, 0), 0)

    def test_real_f23_press_reaches_action(self):
        """Настоящее нажатие F23 (так кнопку RESET «нажимает» плата RP2040) доходит до программы."""
        if console_is_open():
            self.skipTest("открыта программа консоли: нажатие досталось бы ей")
        hits = []
        tray = self.make({winapi.VK_F23: lambda: hits.append(1)})

        def press():
            time.sleep(0.5)
            user32 = ctypes.windll.user32
            user32.keybd_event(winapi.VK_F23, 0, 0, 0)
            user32.keybd_event(winapi.VK_F23, 0, 2, 0)  # KEYEVENTF_KEYUP
            time.sleep(0.4)
            tray.close()

        threading.Thread(target=press, daemon=True).start()
        tray.run()
        self.assertEqual(hits, [1])


if __name__ == "__main__":
    unittest.main()
