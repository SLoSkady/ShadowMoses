import unittest

from shadowmoses.gamepad import BUTTON_BACK, BUTTON_START, ComboWatcher

COMBO = BUTTON_BACK | BUTTON_START


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class ComboTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.pads = {0: 0}  # подключён один геймпад, номер 0
        self.reads = []
        self.active = True
        self.fired = 0

        def read(index):
            self.reads.append(index)
            return self.pads.get(index)

        self.watcher = ComboWatcher(read, lambda: self.active, self.on_combo, hold=1.5, clock=self.clock)

    def on_combo(self):
        self.fired += 1

    def step(self, seconds, buttons=None):
        if buttons is not None:
            self.pads[0] = buttons
        self.clock.now += seconds
        self.watcher.poll_once()

    def test_fires_once_after_hold(self):
        self.step(0, COMBO)
        self.step(1.0)
        self.assertEqual(self.fired, 0)
        self.step(0.6)
        self.assertEqual(self.fired, 1)
        self.step(2.0)
        self.assertEqual(self.fired, 1)

    def test_release_rearms(self):
        self.step(0, COMBO)
        self.step(2.0)
        self.step(0.1, 0)
        self.step(0.1, COMBO)
        self.step(2.0)
        self.assertEqual(self.fired, 2)

    def test_only_start_is_not_enough(self):
        self.step(0, BUTTON_START)
        self.step(3.0)
        self.assertEqual(self.fired, 0)

    def test_ignored_when_no_game_running(self):
        self.active = False
        self.step(0, COMBO)
        self.step(3.0)
        self.assertEqual(self.fired, 0)
        self.assertEqual(self.reads, [])

    def test_missing_pads_are_polled_rarely(self):
        self.step(0, 0)
        self.reads.clear()
        self.step(0.05)
        self.assertEqual(self.reads, [0])  # слоты 1–3 пустые: повторно спросим через 2 секунды
        self.reads.clear()
        self.step(2.1)
        self.assertEqual(sorted(self.reads), [0, 1, 2, 3])


if __name__ == "__main__":
    unittest.main()
