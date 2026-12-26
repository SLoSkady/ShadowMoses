"""Дух консоли: о чём говорит и как проходит разговор."""
import random
import threading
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
        for part in ("5 дней", "2 ч", "02:10", "держите пять", spirit.STORIES[1][0][0], spirit.TIPS[1]):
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


class Stage:
    """Сцена и экран, на котором она живёт: play() — столько секунд подряд."""

    def __init__(self, test, lines, width=320, height=180, s=0.25):
        gdip.startup()
        self.image, self.size, self.now = splash.DibImage(width, height), (width, height, s), 0.0
        test.addCleanup(self.image.close)
        self.scene = SpiritScene(lines)

    def play(self, seconds, dt=0.05):
        with gdip.Graphics(self.image.dc) as g:
            for _ in range(round(seconds / dt)):
                self.now += dt
                self.scene.live(g, *self.size, self.now, dt, 1.0)

    def press(self, key="ok"):
        self.scene.keys.append(key)
        self.play(0.05)


class SceneTests(unittest.TestCase):
    def test_appears_speaks_and_leaves(self):
        lines = script(Facts(pads=1), random.Random(1))
        stage = Stage(self, lines)
        scene = stage.scene
        stage.play(0.5)
        self.assertEqual(len(scene.events), 0)           # ещё только появляется
        stage.play(2.5)
        for line in lines:
            self.assertIs(scene.talk.line, line)
            scene.energy = 0.7
            if not scene.talk.typed:
                stage.press()                            # допечатал
            self.assertTrue(scene.talk.typed)
            stage.play(0.4)
            stage.press()                                # следующая
        self.assertEqual(list(scene.events), lines)
        stage.play(3)
        self.assertTrue(scene.gone)

    def test_triangle_jumps_to_the_goodbye_and_then_out(self):
        lines = script(Facts(pads=1), random.Random(1))
        stage = Stage(self, lines)
        stage.play(2)
        stage.press("skip")
        self.assertEqual((stage.scene.talk.line, list(stage.scene.events)), (lines[-1], [lines[0], lines[-1]]))
        stage.play(1)
        self.assertFalse(stage.scene.gone)
        stage.press("skip")
        stage.play(1)
        self.assertTrue(stage.scene.gone)

    def test_waits_for_the_button(self):
        stage = Stage(self, script(Facts(), random.Random(1)))
        stage.play(30, 0.1)
        self.assertEqual(stage.scene.talk.index, 0)


class Window:
    hwnd = 1

    def __init__(self):
        self.played = []

    def play(self, name):
        self.played.append(name)


class Pad:
    def __init__(self):
        self.felt, self.levels = [], []

    def vibrate(self, seconds, power):
        self.felt.append(seconds)

    def rumble(self, level):
        self.levels.append(level)


class TalkTests(unittest.TestCase):
    def talk(self, facts, actions, pad=None):
        """Разговор, в котором нажимают actions(номер шага) → кнопка или None."""
        stage, window, met = Stage(self, script(facts, random.Random(1))), Window(), []

        def live(_splash, _xinput, page, tick):
            self.assertIs(page["scene"], stage.scene)
            for step in range(400):
                stage.play(0.1)
                if tick(actions(step), set()):
                    return None
            return picker.CANCELLED

        with mock.patch.object(spirit.time, "sleep"):
            result = spirit.talk(window, pad, facts, live, on_met=lambda: met.append(1), scene=stage.scene)
        return result, window.played, met, stage.scene

    def test_goes_through_every_line_then_says_goodbye(self):
        pad = Pad()
        result, played, met, scene = self.talk(Facts(pads=1), lambda step: "ok", pad)
        self.assertEqual((result, len(met), len(played)), (None, 1, len(scene.talk.lines)))
        self.assertTrue(all(name.startswith("spirit") or name == "hit" for name in played))
        self.assertEqual(played.count("hit"), sum(line.hit for line in scene.talk.lines))
        self.assertTrue(pad.felt)
        self.assertGreater(max(pad.levels), 0.5)          # рукопожатие
        self.assertEqual(pad.levels[-1], 0.0)

    def test_skipping_still_counts_as_a_meeting(self):
        result, _played, met, _scene = self.talk(Facts(), lambda step: "triangle" if step == 30 else "ok" if step > 40 else None)
        self.assertEqual((result, len(met)), (None, 1))

    def test_reset_stops_the_handshake(self):
        """RESET, пока Ди здоровается: мотор замолкает сразу, и рукопожатие его больше не включает."""
        stage, pad = Stage(self, script(Facts(pads=1), random.Random(1))), Pad()
        asleep, wake = threading.Event(), threading.Event()
        line = next(i for i, one in enumerate(stage.scene.talk.lines) if one.action == spirit.SHAKE)

        def live(_splash, _xinput, _page, tick):
            stage.scene.talk._go(line)
            stage.play(0.2)
            tick(None, set())
            self.assertTrue(asleep.wait(5))
            return picker.CANCELLED

        with mock.patch.object(spirit.time, "sleep", side_effect=lambda _s: (asleep.set(), wake.wait(5))):
            result = spirit.talk(Window(), pad, Facts(pads=1), live, scene=stage.scene)
            self.assertEqual((result, len(pad.levels), pad.levels[-1]), (picker.CANCELLED, 2, 0.0))
            wake.set()
            for thread in threading.enumerate():
                if thread.name == "spirit-hello":
                    thread.join(5)
        self.assertEqual(set(pad.levels[1:]), {0.0})

    def test_leaving_early_does_not_count(self):
        result, _played, met, _scene = self.talk(Facts(), lambda step: "back" if step == 30 else None)
        self.assertEqual((result, met), (None, []))


if __name__ == "__main__":
    unittest.main()
