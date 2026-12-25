import subprocess
import sys
import unittest
import uuid

from shadowmoses import winapi
from shadowmoses.winapi import AttachedProcess, process_started, tick_diff


class TickTests(unittest.TestCase):
    def test_simple(self):
        self.assertEqual(tick_diff(1500, 1000), 500)
        self.assertEqual(tick_diff(1000, 1500), -500)

    def test_counter_wraparound(self):
        self.assertEqual(tick_diff(100, 0xFFFFFF00), 356)
        self.assertEqual(tick_diff(0xFFFFFF00, 100), -356)


class RealPixelsTests(unittest.TestCase):
    def test_windows_does_not_stretch_our_picture(self):
        # в отдельном процессе: вернуть настройку назад Windows не разрешает
        code = ("import ctypes; from shadowmoses import winapi; winapi.use_real_pixels(); a = ctypes.c_int(-1);"
                " ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(a)); u = winapi.user32;"
                " print(a.value, u.GetSystemMetrics(1) == winapi.screen_height())")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.stdout.strip(), "2 True", out.stderr)


def stop(process):
    process.kill()
    process.wait(5)
    if process.stdout:
        process.stdout.close()


class AttachedProcessTests(unittest.TestCase):
    def setUp(self):
        self.child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(stop, self.child)

    def test_attach_wait_and_kill(self):
        started = process_started(self.child.pid)
        self.assertIsNotNone(started)
        process = AttachedProcess.open(self.child.pid, started)
        self.assertIsNotNone(process)
        self.addCleanup(process.close)
        self.assertIsNone(process.poll())
        with self.assertRaises(subprocess.TimeoutExpired):
            process.wait(0.1)
        process.kill()
        self.assertIsNotNone(process.wait(5))
        self.assertIsNotNone(process.poll())

    def test_other_process_with_same_pid_is_not_attached(self):
        started = process_started(self.child.pid)
        self.assertIsNone(AttachedProcess.open(self.child.pid, started + 1))

    def test_finished_process_is_not_attached(self):
        started = process_started(self.child.pid)
        self.child.kill()
        self.child.wait(5)
        self.assertIsNone(AttachedProcess.open(self.child.pid, started))


class NamedObjectTests(unittest.TestCase):
    def test_missing_event_and_mutex(self):
        name = f"Local\\ShadowMosesTest.{uuid.uuid4()}"
        self.assertIsNone(winapi.set_named_event(name))
        self.assertTrue(winapi.wait_mutex_free(name, 0.1))

    def test_mutex_held_by_other_process_is_waited_for(self):
        name = f"Local\\ShadowMosesTest.{uuid.uuid4()}"
        code = ("import ctypes, sys, time; k = ctypes.WinDLL('kernel32');"
                f" k.CreateMutexW(None, True, {name!r}); print('ok', flush=True); time.sleep(1.5)")
        holder = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        self.addCleanup(stop, holder)
        self.assertEqual(holder.stdout.readline().strip(), "ok")
        self.assertFalse(winapi.wait_mutex_free(name, 0.2))
        self.assertTrue(winapi.wait_mutex_free(name, 10))  # процесс вышел — мьютекс брошен


if __name__ == "__main__":
    unittest.main()
