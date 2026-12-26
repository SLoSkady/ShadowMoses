"""Мелочи вокруг пасхалок: живая страница, простой меню, вибрация в такт заставке."""
import array
import io
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from shadowmoses import discgame, gamepad, gdip, picker, spirit, splash, tanks, waveout
from shadowmoses.splash import Painter, Screen, Splash, Theme


KEYS = {"up": picker.VK_UP, "ok": picker.VK_RETURN, "back": picker.VK_ESCAPE, "r2": picker.VK_M}


class Window:
    hwnd = 1
    screensaver_on = False

    def __init__(self):
        self.idle, self.pages, self.sounds, self.saver = [], [], [], []

    def show_menu(self, *a, **k):
        pass

    def show_page(self, page, pos):
        self.pages.append(page)

    def screensaver(self, on):
        self.saver.append(on)

    def idle_for(self, seconds):
        self.idle.append(seconds)

    def play(self, name):
        self.sounds.append(name)

    def select(self, i):
        pass

    def hide(self):
        pass


class Hands:
    """Клавиши по шагам: каждый sleep — следующий шаг; время идёт на столько же."""

    def __init__(self, *steps):
        self.steps, self.i, self.now = steps, 0, 0.0

    def keyboard(self, vk):
        names = self.steps[min(self.i, len(self.steps) - 1)].split()
        return any(vk == code for name, code in KEYS.items() if name in names)

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.i, self.now = self.i + 1, self.now + seconds
        if self.i > 500:
            raise AssertionError("не закрылось")


class LivePageTests(unittest.TestCase):
    def live(self, hands, tick, scene=None):
        window = Window()
        page = {"kind": "scene", "scene": scene or SimpleNamespace(failed=False)}
        result = picker.live(window, None, page, tick, hands.keyboard, hands.clock, hands.sleep)
        self.assertEqual((window.pages, picker._active.is_set()), ([page], False))
        return result

    def test_passes_buttons_until_the_page_closes(self):
        seen = []

        def tick(action, held):
            seen.append((action, sorted(held)))
            return action == "back"

        self.assertIsNone(self.live(Hands("", "ok", "", "up", "up", "", "back"), tick))
        self.assertEqual([a for a, _h in seen if a], ["ok", "move", "back"])
        self.assertIn((None, ["up"]), seen)  # зажатую кнопку тоже видно

    def test_button_held_from_the_menu_does_not_count(self):
        actions = []
        self.live(Hands("ok", "ok", "", "back"), lambda a, h: actions.append(a) or a == "back")
        self.assertNotIn("ok", actions)

    def test_reset_and_breakage_close_it(self):
        self.assertEqual(self.live(Hands(""), lambda a, h: picker.cancel_active() and False), picker.CANCELLED)
        scene = SimpleNamespace(failed=False)
        self.assertIsNone(self.live(Hands(""), lambda a, h: setattr(scene, "failed", True), scene))

    def test_nobody_there(self):
        hands = Hands("")
        with mock.patch.object(hands, "sleep", lambda s: setattr(hands, "now", hands.now + 60)):
            self.assertIsNone(self.live(hands, lambda a, h: None))


class IdleTests(unittest.TestCase):
    def test_home_menu_reports_how_long_it_is_idle(self):
        window, hands = Window(), Hands("", "", "", "ok")
        picker.choose(window, None, "", ["а"], keyboard=hands.keyboard, clock=hands.clock, sleep=hands.sleep,
                      cursor_pos=lambda: (0, 0))
        self.assertIsNone(window.idle[-1])
        self.assertEqual(window.idle[:-1], sorted(window.idle[:-1]))
        self.assertGreater(window.idle[-2], 0)
        window = Window()
        hands = Hands("", "ok")
        picker.choose(window, None, "Бонус", ["а"], keyboard=hands.keyboard, clock=hands.clock, sleep=hands.sleep,
                      cursor_pos=lambda: (0, 0))
        self.assertEqual(window.idle, [])  # в других меню кот не гуляет

    def test_long_visit_to_the_player_is_not_idleness(self):
        window, hands = Window(), Hands("", "r2", "", "", "", "back")

        def player():
            hands.now += picker.IDLE * 3
            return None

        picker.choose(window, None, "", ["а"], keyboard=hands.keyboard, clock=hands.clock, sleep=hands.sleep,
                      cursor_pos=lambda: (0, 0), music=player)
        self.assertEqual(window.saver, [])
        self.assertLess(max(x for x in window.idle if x is not None), 5)


class SceneInMenuTests(unittest.TestCase):
    def setUp(self):
        gdip.startup()
        self.image = splash.DibImage(640, 360)
        self.addCleanup(self.image.close)
        self.painter = Painter(Theme(None))

    def draw(self, screens, frames=3, now=50.0):
        for i in range(frames):
            self.painter.compose_fast(self.image.dc, 640, 360, screens, now + i / 30, 1 / 30)

    def test_scene_draws_itself_every_frame(self):
        calls = []
        scene = SimpleNamespace(failed=False, live=lambda *a: calls.append(a))
        self.draw([Screen({"page": {"kind": "scene", "scene": scene, "hints": [("дорожка", "ud"), ("выйти", "circle")]},
                           "items": []}, 0.0)])
        self.assertEqual((len(calls), calls[0][1:4]), (3, (640, 360, splash.scale(640, 360))))

    def test_broken_scene_is_closed_not_the_menu(self):
        scene = SimpleNamespace(failed=False, live=mock.Mock(side_effect=ValueError("ой")))
        with self.assertLogs("shadowmoses.splash", "ERROR") as logs:
            self.draw([Screen({"page": {"kind": "scene", "scene": scene}, "items": []}, 0.0)])
        self.assertEqual((scene.failed, scene.live.call_count, len(logs.output)), (True, 1, 1))

    def test_medal_follows_the_selected_award(self):
        from shadowmoses.awards import AWARDS
        state = {"items": ["а", "б"], "selected": 0, "title": "Награды", "medals": [(AWARDS[0], True), None], "covers": [(), ()]}
        with mock.patch.object(splash.awards, "medal") as medal:
            self.draw([Screen(state, 0.0)])
            self.assertEqual({call.args[4] for call in medal.call_args_list}, {AWARDS[0]})
            medal.reset_mock()
            self.draw([Screen({**state, "selected": 1}, 0.0)])
            medal.assert_not_called()

    def test_a_game_without_a_medal_shows_its_own_picture(self):
        calls = []
        state = {"items": ["а", "б"], "selected": 0, "title": "Тайные игры", "covers": [(), ()],
                 "medals": [lambda *a: calls.append(a[1:]), tanks.emblem]}
        self.draw([Screen(state, 0.0)])
        self.assertEqual([len(a) for a in calls], [5] * 3)          # x, y, масштаб, время, проявленность
        self.draw([Screen({**state, "selected": 1}, 0.0)], frames=60)
        self.assertEqual(len(calls), 3)

    def test_a_broken_picture_does_not_stop_the_list(self):
        broken = mock.Mock(side_effect=ValueError("ой"))
        screen = Screen({"items": ["а", "б"], "selected": 0, "title": "Тайные игры", "covers": [(), ()],
                         "medals": [broken, None]}, 0.0)
        with self.assertLogs("shadowmoses.splash", "ERROR") as logs:
            self.draw([screen], frames=5)
        self.assertEqual((broken.call_count, len(logs.output)), (1, 1))


class PictureTests(unittest.TestCase):
    def test_opening_again_draws_nothing_new(self):
        """Готовые картинки общие для всех открытий: сколько ни заходи, память не растёт."""
        gdip.startup()
        image = splash.DibImage(320, 180)
        self.addCleanup(image.close)
        blank, made = gdip.Image.blank, []
        with mock.patch.object(gdip.Image, "blank", side_effect=lambda w, h: made.append((w, h)) or blank(w, h)), \
                gdip.Graphics(image.dc) as g:
            for _ in range(3):
                for scene in (discgame.DiscScene(discgame.Game()), spirit.SpiritScene()):
                    for i in range(100):
                        scene.live(g, 320, 180, 0.25, i / 30, 1 / 30, 1.0)
        self.assertLessEqual(len(made), 2)


class VibrationTests(unittest.TestCase):
    def test_a_shorter_one_does_not_cut_a_longer_one(self):
        """Удар о стену (коротко) и конец игры (долго) начинаются вместе: мотор работает, пока не кончится долгая."""
        sent, started = [], time.monotonic()
        dll = SimpleNamespace(
            XInputGetState=mock.Mock(), XInputGetBatteryInformation=None,
            XInputSetState=mock.Mock(side_effect=lambda i, ref: sent.append((time.monotonic() - started, i, ref._obj.wLeftMotorSpeed))))
        pad = gamepad.XInput(dll)
        pad.vibrate(0.05, 0.5, [0, 1])
        pad.vibrate(0.25, 1.0, [0])
        for thread in threading.enumerate():
            if thread.name == "vibrate":
                thread.join(5)
        first = [(at, speed) for at, i, speed in sent if i == 0]
        self.assertEqual([speed for _at, speed in first][-2:], [65535, 0])
        self.assertGreater(first[-1][0], 0.24)
        self.assertEqual([speed for _at, i, speed in sent if i == 1], [32767, 0])
        self.assertEqual(sum(speed == 0 for _at, speed in first), 1)


class RumbleTests(unittest.TestCase):
    def test_all_connected_pads_at_the_given_strength(self):
        pad = gamepad.XInput.__new__(gamepad.XInput)
        sent = []
        pad._set_state = lambda i, ref: sent.append((i, ref._obj.wLeftMotorSpeed, ref._obj.wRightMotorSpeed))
        pad._rumble_pads, pad._rumble_at = [], float("-inf")
        asked = []
        pad.connected = lambda: asked.append(1) or [0, 2]
        for level in (0.5, 7.0, -1.0):
            pad.rumble(level)
        self.assertEqual(sent, [(0, 32767, 32767), (2, 32767, 32767), (0, 65535, 65535), (2, 65535, 65535), (0, 0, 0), (2, 0, 0)])
        self.assertEqual(len(asked), 1)  # пустые места опрашиваем редко
        pad._set_state = None
        pad.rumble(1.0)

    def window(self):
        window = Splash.__new__(Splash)
        window.felt = []
        window.rumble = window.felt.append
        return window

    def beat(self, data):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "intro.beat"
        if data is not None:
            path.write_bytes(data)
        return path

    def test_follows_the_intro_and_always_stops(self):
        window = self.window()
        window._intro = SimpleNamespace(started=splash.clock())
        window._rumble_along(window._intro, self.beat(bytes([0] * 4 + [255] * 6 + [51] * 6)))
        self.assertEqual(window.felt, [1.0, 0.2, 0.0])

    def test_interrupted_intro_stops_the_motors(self):
        window = self.window()
        intro = window._intro = SimpleNamespace(started=splash.clock())
        threading.Timer(0.15, lambda: setattr(window, "_intro", None)).start()
        started = time.monotonic()
        window._rumble_along(intro, self.beat(b"\xff" * 600))
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(window.felt, [1.0, 0.0])

    def test_no_file_or_a_broken_pad(self):
        window = self.window()
        window._intro = SimpleNamespace(started=splash.clock())
        window._rumble_along(window._intro, self.beat(None))
        self.assertEqual(window.felt, [])
        window.rumble = mock.Mock(side_effect=[OSError, None])
        with self.assertLogs("shadowmoses.splash", "ERROR"):
            window._rumble_along(window._intro, self.beat(b"\xff" * 60))


class LoopTests(unittest.TestCase):
    def test_background_sound_goes_round(self):
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setparams((2, 2, 44100, 0, "NONE", ""))
            w.writeframes(bytes(400))
        for loop, flags, loops in ((True, waveout.LOOP, 0xFFFFFFFF), (False, 0, 0)):
            sound, written = waveout.WaveOut(out.getvalue(), loop=loop), []
            device = mock.Mock(waveOutOpen=lambda *a: 0, waveOutPrepareHeader=lambda *a: 0,
                               waveOutWrite=lambda _h, header, _n: written.append(header._obj) or 0)
            with mock.patch.object(waveout, "winmm", device):
                self.assertTrue(sound.start())
                self.assertEqual((written[0].flags, written[0].loops), (flags, loops))
                sound.stop()

    def test_volume_is_the_same_without_the_fast_way(self):
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setparams((1, 2, 44100, 0, "NONE", ""))
            w.writeframes(array.array("h", range(-32768, 32767, 97)).tobytes())
        fast = splash.scaled_wav(out.getvalue(), 0.35)
        with mock.patch.object(splash, "audioop", None):
            slow = splash.scaled_wav(out.getvalue(), 0.35)
        a, b = (array.array("h", wave.open(io.BytesIO(x)).readframes(10 ** 6)) for x in (fast, slow))
        self.assertEqual(len(a), len(b))
        self.assertLessEqual(max(abs(x - y) for x, y in zip(a, b)), 1)


if __name__ == "__main__":
    unittest.main()
