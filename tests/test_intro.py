"""Заставка при включении: кадры, часы, звук и переход в меню — без окон и без звука."""
import base64
import ctypes
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from shadowmoses import gdip, splash, wic
from shadowmoses.splash import DibImage, FrameDecoder, IntroDecoder, Painter, Screen, Splash, Theme

# одноцветные картинки 32×16: красная (200, 30, 20) и синяя (20, 40, 210)
RED = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAMCAgMCAgMDAwMEAwMEBQgFBQQEBQoHBwYIDAoMDAsKCwsNDhIQDQ4RDgsLEBYQERMU"
    "FRUVDA8XGBYUGBIUFRT/2wBDAQMEBAUEBQkFBQkUDQsNFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQU"
    "FBQUFBQUFBT/wAARCAAQACADAREAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAj/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QA"
    "FgEBAQEAAAAAAAAAAAAAAAAAAAcI/8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAwDAQACEQMRAD8An9JG5QAAAAAAH//Z"
)
BLUE = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAMCAgMCAgMDAwMEAwMEBQgFBQQEBQoHBwYIDAoMDAsKCwsNDhIQDQ4RDgsLEBYQERMU"
    "FRUVDA8XGBYUGBIUFRT/2wBDAQMEBAUEBQkFBQkUDQsNFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQU"
    "FBQUFBQUFBT/wAARCAAQACADAREAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAj/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QA"
    "FgEBAQEAAAAAAAAAAAAAAAAAAAcI/8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAwDAQACEQMRAD8AjdutPwAAAAAAH//Z"
)


def pixel(image: DibImage, x: int, y: int) -> tuple[int, int, int]:
    splash.gdi32.GdiFlush()
    raw = (ctypes.c_ubyte * 4).from_address(image.bits + (y * image.width + x) * 4)
    return raw[2], raw[1], raw[0]


class Clip(unittest.TestCase):
    """Папка с короткой «заставкой»: первая половина кадров красная, вторая синяя."""

    COUNT = 24

    def setUp(self):
        gdip.startup()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "intro").mkdir()
        self.frames = []
        for i in range(self.COUNT):
            path = self.root / "intro" / f"{i:03d}.jpg"
            path.write_bytes(RED if i < self.COUNT // 2 else BLUE)
            self.frames.append(path)

    def assertColor(self, got, want):
        self.assertTrue(all(abs(a - b) <= 6 for a, b in zip(got, want)), (got, want))


class UnpackTests(Clip):
    def unpack(self, size):
        decoder = FrameDecoder(self.frames)
        image = DibImage(*size)
        self.addCleanup(image.close)
        self.assertTrue(decoder._unpack(0, image))
        return pixel(image, 0, 0), pixel(image, size[0] - 1, size[1] - 1)

    def test_same_size_and_bigger_screen(self):
        for size in ((32, 16), (100, 90), (344, 144)):  # свой размер; почти квадрат; ультраширокий
            for got in self.unpack(size):
                self.assertColor(got, (200, 30, 20))

    def test_gdiplus_takes_over_when_wic_fails(self):
        with mock.patch.object(wic, "open_image", side_effect=OSError("нет WIC")), self.assertLogs(splash.log):
            for size in ((32, 16), (100, 90)):
                for got in self.unpack(size):
                    self.assertColor(got, (200, 30, 20))

    def test_broken_file_is_an_error_not_a_crash(self):
        with self.assertRaises(OSError):
            wic.open_image(b"not a jpeg")


class IntroDecoderTests(Clip):
    def test_goes_once_and_stops_on_the_last_frame(self):
        intro = IntroDecoder(self.frames, fps=60)
        self.assertEqual(intro.index(splash.clock()), 0)  # ещё не началась
        intro.started = 100.0
        self.assertEqual([intro.index(100 + k / 60 + 0.001) for k in (-5, 0, 7, 23, 60)], [0, 0, 7, 23, 23])
        self.assertAlmostEqual(intro.end, 100 + self.COUNT / 60)
        self.assertEqual(intro._upcoming(20), [20, 21, 22, 23])  # к началу не возвращается

    def test_plays_forward_in_time_and_gives_memory_back(self):
        intro = IntroDecoder(self.frames, fps=60)
        intro.start()
        intro.activate(True, (32, 16))
        deadline = splash.clock() + 5
        while not intro.warmed() and splash.clock() < deadline:
            time.sleep(0.005)
        self.assertTrue(intro.warmed())
        intro.started = splash.clock()
        shown, colors = [], []
        while splash.clock() < intro.end + 0.05:
            image = intro.get(splash.clock())
            self.assertIsNotNone(image)
            shown.append(intro._shown)
            colors.append(pixel(image, 5, 5))
            intro.release()
            time.sleep(0.004)
        self.assertEqual(shown, sorted(shown))
        self.assertGreater(len(set(shown)), self.COUNT // 2)
        self.assertColor(colors[0], (200, 30, 20))
        self.assertColor(colors[-1], (20, 40, 210))
        intro.stop(free=True)
        deadline = splash.clock() + 5
        while intro._slots and splash.clock() < deadline:
            time.sleep(0.01)
        self.assertEqual(intro._slots, [])
        self.assertIsNone(intro.get(splash.clock()))

    def test_missing_file_does_not_stop_the_rest(self):
        intro = IntroDecoder([self.frames[0], self.root / "нет.jpg", self.frames[2]], fps=60)
        with self.assertLogs(splash.log):
            intro._read_files()
        self.assertEqual(sorted(intro._files), [0, 2])


class ThemeTests(Clip):
    def test_wide_screen_gets_its_own_frames(self):
        theme = Theme(self.root)
        self.assertEqual(theme.intro_for(3440, 1440), theme.intro)  # своих нет — обычные
        (self.root / "intro_wide").mkdir()
        (self.root / "intro_wide" / "000.jpg").write_bytes(BLUE)
        theme = Theme(self.root)
        self.assertEqual(theme.intro_for(3440, 1440), theme.intro_wide)
        self.assertEqual(theme.intro_for(2560, 1080), theme.intro_wide)
        for size in ((1920, 1080), (2560, 1440), (1920, 1200), (1280, 1024)):
            self.assertEqual(theme.intro_for(*size), theme.intro)
        self.assertEqual(Theme(None).intro_for(1920, 1080), [])


class SoundClockTests(Clip):
    class Sound:
        length = 10.0

        def __init__(self, start):
            self.start, self.stopped = start, threading.Event()

        def position(self):
            return max(0.0, self.now - self.start)

        def stop(self):
            self.stopped.set()

    def follow(self, lag, seconds):
        """Звук начал играть на lag позже, чем картинка; через seconds — насколько они расходятся."""
        window = Splash(None)
        intro = IntroDecoder(self.frames)
        intro.started = 100.0
        window._intro_sound = sound = self.Sound(100.0 + lag)
        for k in range(1, round(seconds * 60)):
            sound.now = 100.0 + k / 60
            window._follow_sound(intro, sound.now)
        return window, sound, intro.started - sound.start

    def test_picture_catches_up_with_the_sound(self):
        for lag in (0.12, 0.03, -0.05):
            window, sound, apart = self.follow(lag, 0.9)  # щелчок на 0,95 с должен уже совпасть
            self.assertLess(abs(apart), 0.004, lag)
            self.assertIs(window._intro_sound, sound)

    def test_dead_sound_does_not_hold_the_picture(self):
        with self.assertLogs(splash.log):
            window, sound, _apart = self.follow(1.0, 2.0)
        self.assertIsNone(window._intro_sound)
        self.assertTrue(sound.stopped.wait(2))


class LayerTests(unittest.TestCase):
    def test_empty_places_are_skipped_but_the_picture_is_the_same(self):
        gdip.startup()
        size = 700, 400
        painter = Painter(Theme(None))
        menu = Screen({"items": ["Один", "Два"], "title": "Меню", "note": "строка"}, 0)
        painter.prepare(menu, *size)
        pictures = []
        for layer in (painter.chrome(*size), menu.layer):
            self.assertTrue(layer.parts)
            for parts in (layer.parts, None):  # как в программе и целиком
                canvas = DibImage(*size)
                ctypes.memset(canvas.bits, 90, size[0] * size[1] * 4)
                layer.parts = parts
                splash.alpha_blend(canvas.dc, 13, 0, layer, 0.7)
                splash.gdi32.GdiFlush()
                pictures.append(ctypes.string_at(canvas.bits, size[0] * size[1] * 4))
                canvas.close()
        self.assertEqual(pictures[0], pictures[1])
        self.assertEqual(pictures[2], pictures[3])
        self.assertNotEqual(pictures[0], pictures[2])
        painter.prepare(menu, *size)
        menu.close()

    def test_empty_layer_draws_nothing(self):
        gdip.startup()
        empty, canvas = DibImage(64, 40), DibImage(64, 40)
        ctypes.memset(empty.bits, 0, 64 * 40 * 4)
        ctypes.memset(canvas.bits, 90, 64 * 40 * 4)
        empty.trim()
        self.assertEqual(empty.parts, [])
        splash.alpha_blend(canvas.dc, 0, 0, empty, 1.0)
        splash.gdi32.GdiFlush()
        self.assertEqual(ctypes.string_at(canvas.bits, 64 * 40 * 4), b"\x5a" * (64 * 40 * 4))
        empty.close()
        canvas.close()


class ChromeTests(unittest.TestCase):
    """Логотип, затемнение слева и часы: общие для всех меню."""

    def setUp(self):
        self.painter = Painter(Theme(None))
        self.menu, self.loading = Screen({"items": ["a"]}, 0), Screen({"items": []}, 0)

    def level(self, screen, seconds):
        for _ in range(round(seconds * 60)):
            self.painter._follow_chrome(screen, 1 / 60)
        return self.painter.chrome_k, self.painter.status_k

    def test_stays_between_menus_and_fades_for_loading(self):
        self.assertEqual(self.level(self.menu, 1 / 60), (1.0, 1.0))    # окно открылось сразу с меню
        self.assertEqual(self.level(Screen({"items": ["b"]}, 0), 0.1), (1.0, 1.0))  # другое меню — не мигает
        k, _status = self.level(self.loading, 0.1)
        self.assertTrue(0 < k < 1)
        self.assertEqual(self.level(self.loading, 0.3), (0.0, 0.0))

    def test_after_the_intro_logo_stays_and_clock_fades_in(self):
        self.painter.chrome_k, self.painter.status_k = 1.0, 0.0  # так оставляет заставка
        k, status = self.level(self.menu, 0.1)
        self.assertEqual(k, 1.0)
        self.assertTrue(0 < status < 1)


if __name__ == "__main__":
    unittest.main()
