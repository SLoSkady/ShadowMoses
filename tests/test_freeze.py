import subprocess
import sys
import time
import unittest

from shadowmoses import freeze
from shadowmoses.emulators import PcLauncher
from shadowmoses.paths import Layout


class FreezeTests(unittest.TestCase):
    def test_freeze_and_thaw_process_tree(self):
        # процесс, который каждые 50 мс дописывает счётчик: в заморозке счёт стоит
        code = "import time,sys\nn=0\nwhile n<200:\n    n+=1; print(n, flush=True); time.sleep(0.05)"
        proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        try:
            time.sleep(0.5)
            self.assertIn(proc.pid, freeze.process_tree(proc.pid))
            launcher = PcLauncher(Layout(sys.prefix))
            self.assertTrue(launcher.toggle_pause(proc))        # заморозили
            time.sleep(0.6)
            self.assertIsNone(proc.poll())
            launcher.toggle_pause(proc)                         # продолжили
            launcher.stop(proc, timeout=1)                      # закрывается и после заморозки
            self.assertIsNotNone(proc.poll())
        finally:
            if proc.poll() is None:
                proc.kill()

    def test_exclusive_fullscreen_game_is_minimized_and_restored(self):
        from unittest import mock
        from shadowmoses import winapi
        code = "import time\ntime.sleep(5)"
        proc = subprocess.Popen([sys.executable, "-c", code])
        try:
            launcher = PcLauncher(Layout(sys.prefix))
            calls = []
            with mock.patch.object(winapi, "exclusive_fullscreen", return_value=True), \
                    mock.patch.object(launcher, "main_window", return_value=1234), \
                    mock.patch.object(winapi, "minimize", side_effect=lambda h: calls.append(("min", h)) or True), \
                    mock.patch.object(winapi, "restore", side_effect=lambda h: calls.append(("restore", h))), \
                    mock.patch.object(winapi, "force_foreground", return_value=True):
                self.assertTrue(launcher.toggle_pause(proc))   # свернули, потом заморозили
                launcher.toggle_pause(proc)                    # разморозили, развернули
            self.assertEqual(calls, [("min", 1234), ("restore", 1234)])
        finally:
            proc.kill()

    def test_dead_or_untracked_game_cannot_pause(self):
        launcher = PcLauncher(Layout(sys.prefix))
        self.assertFalse(launcher.toggle_pause(None))


if __name__ == "__main__":
    unittest.main()
