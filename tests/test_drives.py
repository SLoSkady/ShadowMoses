import unittest

from shadowmoses.drives import DiscInfo, DriveWatcher, diff

MGS2 = DiscInfo("E:", "MGS2", 1)
TEKKEN = DiscInfo("E:", "TEKKEN5", 2)


class FakeScanner:
    def __init__(self, *states):
        self.states = list(states)

    def __call__(self):
        return dict(self.states.pop(0)) if len(self.states) > 1 else dict(self.states[0])


def watcher(*states):
    events = []
    w = DriveWatcher(
        on_insert=lambda d: events.append(("in", d.label)),
        on_remove=lambda d: events.append(("out", d.label)),
        scanner=FakeScanner(*states),
        removal_recheck=0.001,
    )
    w.prime()
    return w, events


class DriveTests(unittest.TestCase):
    def test_diff(self):
        removed, inserted = diff({"E:": MGS2}, {"E:": TEKKEN})
        self.assertEqual((removed, inserted), ([MGS2], [TEKKEN]))
        self.assertEqual(diff({"E:": MGS2}, {"E:": MGS2}), ([], []))

    def test_disc_present_at_start_does_not_start_game(self):
        w, events = watcher({"E:": MGS2}, {"E:": MGS2})
        w.check_once()
        self.assertEqual(events, [])
        self.assertEqual(w.snapshot(), [MGS2])

    def test_insert_then_remove(self):
        w, events = watcher({}, {"E:": MGS2}, {}, {})
        w.check_once()
        w.check_once()
        self.assertEqual(events, [("in", "MGS2"), ("out", "MGS2")])

    def test_short_read_glitch_is_not_a_removal(self):
        w, events = watcher({"E:": MGS2}, {}, {"E:": MGS2})
        w.check_once()
        self.assertEqual(events, [])

    def test_swapped_disc(self):
        w, events = watcher({"E:": MGS2}, {"E:": TEKKEN}, {"E:": TEKKEN})
        w.check_once()
        self.assertEqual(events, [("out", "MGS2"), ("in", "TEKKEN5")])


if __name__ == "__main__":
    unittest.main()
