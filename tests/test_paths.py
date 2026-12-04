import tempfile
import unittest
from pathlib import Path

from shadowmoses.paths import RootMonitor, find_root


class FindRootTests(unittest.TestCase):
    def test_walks_up_from_program_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "System").mkdir()
            (root / "System" / "library.json").write_text("{}")
            start = root / "System" / "app" / "shadowmoses" / "paths.py"
            self.assertEqual(find_root(start=start), Path(tmp))
            self.assertEqual(find_root(explicit=str(root / "System" / "..")), Path(tmp))


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class RootMonitorTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.marker = Path(self._tmp.name) / "library.json"
        self.marker.write_text("{}")
        self.clock = Clock()
        self.monitor = RootMonitor(self.marker, on_lost=lambda: None, grace=2.0, clock=self.clock)

    def tearDown(self):
        self._tmp.cleanup()

    def test_present_is_fine(self):
        self.assertFalse(self.monitor.check_once())

    def test_lost_after_grace_period(self):
        self.marker.unlink()
        self.assertFalse(self.monitor.check_once())  # первый промах — ещё не повод
        self.clock.now += 1.0
        self.assertFalse(self.monitor.check_once())
        self.clock.now += 1.5
        self.assertTrue(self.monitor.check_once())

    def test_short_glitch_is_forgiven(self):
        self.marker.unlink()
        self.assertFalse(self.monitor.check_once())
        self.marker.write_text("{}")
        self.clock.now += 5.0
        self.assertFalse(self.monitor.check_once())
        self.marker.unlink()
        self.clock.now += 1.0
        self.assertFalse(self.monitor.check_once())  # отсчёт начался заново


if __name__ == "__main__":
    unittest.main()
