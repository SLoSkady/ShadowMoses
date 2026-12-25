import tempfile
import unittest
from pathlib import Path

from shadowmoses.splash import VISIBLE_ROWS, WHOLE_ROWS, Theme, loading_panel, menu_rows, scale


class SplashLayoutTests(unittest.TestCase):
    def test_rows_fit_on_screen(self):
        for width, height in ((1920, 1080), (1280, 720), (1366, 768), (1280, 1024), (3840, 2160)):
            for count in (1, 4, VISIBLE_ROWS, WHOLE_ROWS):
                rows = menu_rows(width, height, count, 0)
                self.assertEqual([i for i, _r in rows], list(range(count)))
                for _i, (left, top, right, bottom) in rows:
                    self.assertTrue(0 <= left < right <= width and 0 <= top < bottom <= height * 0.87)

    def test_home_list_stays_above_item_hint(self):
        from shadowmoses.splash import home_desc_y
        for width, height in ((1920, 1080), (3440, 1440), (1280, 720), (1280, 1024)):
            s = scale(width, height)
            for count in (3, 4, 5, 6, 8):
                rows = menu_rows(width, height, count, 0, home=True)
                self.assertLess(rows[-1][1][3], home_desc_y(width, height), (width, count))
                self.assertGreater(rows[0][1][1], 150 * s)  # и не залезает на логотип

    def test_insert_disc_line_only_without_a_disc(self):
        from shadowmoses.splash import Painter
        home = {"title": "", "items": ["Бонус", "Статистика", "Настройки", "Закрыть меню"]}
        with_disc = {"title": "", "items": ["Играть: MGS2", "Бонус", "Статистика", "Настройки", "Закрыть меню"]}
        self.assertTrue(Painter._is_home(home))
        self.assertFalse(Painter._is_home(with_disc))       # диск вставлен — «Вставьте диск» не пишется
        self.assertFalse(Painter._is_home({"title": "Бонус", "items": ["a"]}))
        self.assertTrue(Painter._is_home({"title": "Игра", "items": ["a"], "note": "строка"}))

    def test_fast_switch_fades_from_reached_opacity(self):
        from shadowmoses.splash import CROSSFADE, Painter, Screen
        now = 100.0
        gone_old, half, new = Screen({}, 0), Screen({}, 0), Screen({}, now)
        gone_old.peak, half.peak = 0.0, 0.5
        plan = Painter.plan([gone_old, half, new], now + 0.05 * CROSSFADE, 1.0)
        shown = {id(sc): alpha for sc, alpha, _dx in plan}
        self.assertNotIn(id(gone_old), shown)       # недоушедший экран не мелькает
        self.assertLessEqual(shown[id(half)], 0.5)  # прежний гаснет с той яркости, до которой дошёл

    def test_long_list_scrolls_to_keep_selection_visible(self):
        for selected in range(12):
            shown = [i for i, _r in menu_rows(1920, 1080, 12, selected)]
            self.assertEqual(len(shown), VISIBLE_ROWS)
            self.assertIn(selected, shown)
        self.assertEqual([i for i, _r in menu_rows(1920, 1080, 12, 11)][-1], 11)

    def test_rows_and_arrows_do_not_touch_the_neighbours(self):
        # «Настройки» — шесть пунктов: видны все. Длиннее — под списком стрелка, и она не лезет на подсказку
        for width, height in ((1920, 1080), (3440, 1440), (1280, 720), (1366, 768), (1280, 1024)):
            s = scale(width, height)
            self.assertEqual(len(menu_rows(width, height, WHOLE_ROWS, 5)), WHOLE_ROWS)
            for count in (WHOLE_ROWS, 12):
                rows = [r for _i, r in menu_rows(width, height, count, 0)]
                arrow = 20 * s if count > WHOLE_ROWS else 0
                self.assertLess(rows[-1][3] + arrow, height - 90 * s + 1, (width, count))
                self.assertGreater(rows[0][1] - arrow, 195 * s, (width, count))   # выше — заголовок меню
                for above, below in zip(rows, rows[1:]):
                    self.assertGreater(below[1], above[3])  # рамки не перекрываются

    def test_loading_panel_is_centered(self):
        left, top, right, bottom = loading_panel(1920, 1080)
        self.assertAlmostEqual((left + right) / 2, 960, delta=1)
        self.assertAlmostEqual((top + bottom) / 2, 540, delta=1)


class PageDimTests(unittest.TestCase):
    """Фон под страницами книжки чуть темнее, чем под меню, и при листании не моргает."""

    SIZE = (320, 180)

    def setUp(self):
        from shadowmoses import gdip, splash
        gdip.startup()
        self.splash = splash
        self.painter = splash.Painter(Theme(None))
        self.painter.status = lambda: {"time": "", "pads": []}
        self.image = splash.DibImage(*self.SIZE)
        self.addCleanup(self.image.close)
        self.now = 1000.0

    def screen(self, kind=None):
        state = {"title": "", "subtitle": "", "items": [] if kind else ["a"], "selected": 0, "hints": [("a", "circle")],
                 "page": {"kind": kind} if kind else None, "pos": "", "descriptions": None}
        screen = self.splash.Screen(state, self.now)
        self.painter.prepare(screen, *self.SIZE)
        self.addCleanup(screen.close)
        return screen

    def play(self, screens, frames=26):
        """Яркость пустого места справа, кадр за кадром."""
        import ctypes
        out = []
        for _ in range(frames):
            ctypes.memset(self.image.bits, 200, self.SIZE[0] * self.SIZE[1] * 4)
            self.painter.compose_fast(self.image.dc, *self.SIZE, screens, self.now, 1 / 60)
            self.splash.gdi32.GdiFlush()
            out.append(ctypes.string_at(self.image.bits + (90 * self.SIZE[0] + 300) * 4, 1)[0])
            self.now += 1 / 60
        return out

    def test_only_book_pages_are_dimmed(self):
        kinds = {kind: self.splash.Screen({"page": {"kind": kind}}, 0).is_dimmed
                 for kind in ("text", "cover", "numbers", "grid", "photo", "controls", "scene")}
        self.assertEqual(kinds, {"text": True, "cover": True, "numbers": True, "grid": True,
                                 "photo": False, "controls": False, "scene": False})
        self.assertTrue(self.splash.Screen({"page": {"kind": "scene"}}, 0).is_alive)
        self.assertFalse(self.splash.Screen({"page": {"kind": "text"}}, 0).is_alive)
        self.assertFalse(self.screen().is_dimmed)

    def test_live_page_leaves_the_background_as_it_is(self):
        """Под духом и играми нет ни затемнения, ни тени списка, а в меню тень возвращается плавно."""
        import ctypes

        class Scene:
            failed = False

            def live(self, *args):
                pass

        def left():
            return ctypes.string_at(self.image.bits + (90 * self.SIZE[0] + 2) * 4, 1)[0]

        menu, page = self.screen(), self.screen("scene")
        page.state["page"]["scene"] = Scene()
        self.play([menu], 3)
        shaded = left()
        self.assertLess(shaded, 120)
        page.since = self.now
        self.assertEqual(self.play([menu, page], 40)[-1], 200)
        self.assertEqual(left(), 200)
        again, seen = self.screen(), []
        again.since = self.now
        for _ in range(40):
            self.play([page, again], 1)
            seen.append(left())
        self.assertEqual(seen, sorted(seen, reverse=True))
        self.assertGreater(seen[0], 150)
        self.assertEqual(seen[-1], shaded)

    def test_background_is_steady_while_pages_are_turned(self):
        first = self.screen("text")
        dark = round(200 * (1 - 70 / 255))
        for level in self.play([first], 3):
            self.assertAlmostEqual(level, dark, delta=1)     # открыли сразу страницей
        for level in self.play([first, self.screen("text")]):
            self.assertAlmostEqual(level, dark, delta=1)     # листаем: фон не светлеет ни на миг

    def test_goes_dark_and_back_smoothly(self):
        menu = self.screen()
        self.assertEqual(self.play([menu], 2), [200, 200])
        page = self.screen("text")
        down = self.play([menu, page])
        self.assertEqual(down, sorted(down, reverse=True))
        self.assertAlmostEqual(down[-1], 200 * (1 - 70 / 255), delta=1)
        up = self.play([page, self.screen()])
        self.assertEqual(up, sorted(up))
        self.assertEqual(up[-1], 200)
        self.assertLess(max(abs(a - b) for a, b in zip(down, down[1:])), 8)


class ThemeTests(unittest.TestCase):
    def test_missing_folder_means_plain_background(self):
        theme = Theme(Path("Z:/нет/такой/папки"))
        self.assertEqual(theme.frames, [])
        self.assertIsNone(theme.logo)
        self.assertIsNone(theme.sound("ok"))
        self.assertIsNone(Theme(None).sound("ok"))

    def test_frames_sorted_and_sounds_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bg").mkdir()
            for name in ("002.jpg", "000.jpg", "001.jpg", "notes.txt"):
                (root / "bg" / name).write_bytes(b"")
            (root / "ok.wav").write_bytes(b"")
            theme = Theme(root)
            self.assertEqual([p.name for p in theme.frames], ["000.jpg", "001.jpg", "002.jpg"])
            self.assertEqual(theme.sound("ok"), root / "ok.wav")
            self.assertIsNone(theme.sound("move"))


if __name__ == "__main__":
    unittest.main()
