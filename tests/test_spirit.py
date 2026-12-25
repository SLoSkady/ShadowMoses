"""Дух консоли: о чём говорит и как проходит разговор."""
import random
import unittest
from unittest import mock

from shadowmoses import gdip, picker, spirit, splash
from shadowmoses.spirit import Facts, SpiritScene, script


def words(facts, seed=1):
    return " ".join(line.text for line in script(facts, random.Random(seed)))


class ScriptTests(unittest.TestCase):
    def test_first_meeting_knows_the_owner_and_the_game(self):
        text = words(Facts(owner="Хозяин", total=5 * 3600, favourite="Tekken 5", shots=2, pads=1))
        for part in ("Меня нашли", "Хозяин", "5 ч", "Tekken 5", "2 снимка", "✕", "Бонус"):
            self.assertIn(part, text)

    def test_nothing_known_yet(self):
        text = words(Facts())
        self.assertIn("Пусто", text)
        self.assertNotIn("«»", text)
        self.assertNotIn("нажмите ✕", text)  # геймпада нет — здороваться нечем
        self.assertIn("геймпада я не вижу", text)

    def test_next_meetings(self):
        facts = Facts(owner="Хозяин", visits=2, total=9 * 3600, before=7 * 3600, away=5 * 86400, favourite="Tekken 5", pads=1,
                      hour=2, clock="02:10")
        text = words(facts)
        for part in ("5 дней", "2 ч", "02:10", "держите пять"):
            self.assertIn(part, text)
        self.assertIn("ничего нового", words(Facts(visits=1, total=100, before=100)))

    def test_every_line_fits_and_names_agree(self):
        self.assertEqual([spirit.plural(n, "день", "дня", "дней") for n in (1, 3, 5, 11, 12, 21, 104, 111)],
                         ["1 день", "3 дня", "5 дней", "11 дней", "12 дней", "21 день", "104 дня", "111 дней"])
        for visits in range(12):
            for hour in (2, 7, 15):
                for line in script(Facts("Дядя с очень длинным именем", visits, 1e6, 5e5, 9e6, "Metal Gear Solid 4: Guns of the "
                                         "Patriots", 121, 2, hour, "02:10"), random.Random(visits)):
                    self.assertTrue(0 < len(line.text) < 160, line.text)


class SceneTests(unittest.TestCase):
    def test_appears_speaks_and_leaves(self):
        gdip.startup()
        image = splash.DibImage(320, 180)
        self.addCleanup(image.close)
        scene, now = SpiritScene(), 0.0
        lines = script(Facts(pads=1), random.Random(1))
        with gdip.Graphics(image.dc) as g:
            def run(seconds):
                nonlocal now
                for _ in range(int(seconds * 20)):
                    now += 0.05
                    scene.live(g, 320, 180, 0.25, now, 0.05, 1.0)
            run(3)
            self.assertTrue(scene.ready)
            for line in lines:
                scene.say(line)
                run(0.2)
                scene.energy = 0.7
                scene.finish_line()
                self.assertTrue(scene.typed)
            scene.leave()
            run(3)
        self.assertTrue(scene.gone)


class Window:
    hwnd = 1

    def __init__(self):
        self.played = []

    def play(self, name):
        self.played.append(name)


class TalkTests(unittest.TestCase):
    def test_goes_through_every_line_then_says_goodbye(self):
        scene = mock.Mock(ready=True, typed=False, gone=False, _left_at=None)
        scene.finish_line.side_effect = lambda: setattr(scene, "typed", True)
        scene.say.side_effect = lambda line: setattr(scene, "typed", False)
        scene.leave.side_effect = lambda: setattr(scene, "gone", True)
        window, met, facts = Window(), [], Facts()

        def live(_splash, _xinput, page, tick):
            self.assertIs(page["scene"], scene)
            for _ in range(200):
                if tick("ok", set()):
                    return None
            raise AssertionError("разговор не кончился")

        self.assertIsNone(spirit.talk(window, None, facts, live, on_met=lambda: met.append(1), scene=scene))
        self.assertEqual((scene.say.call_count, len(met)), (len(script(facts)), 1))
        self.assertTrue(all(name.startswith("spirit") for name in window.played))

    def test_leaving_early_does_not_count(self):
        scene, met = mock.Mock(ready=True, typed=True, gone=False, _left_at=None), []
        scene.leave.side_effect = lambda: setattr(scene, "gone", True)

        def live(_splash, _xinput, _page, tick):
            for action in (None, "ok", "back", None):
                if tick(action, set()):
                    return None
            return picker.CANCELLED

        self.assertIsNone(spirit.talk(Window(), None, Facts(), live, on_met=lambda: met.append(1), scene=scene))
        self.assertEqual(met, [])


if __name__ == "__main__":
    unittest.main()
