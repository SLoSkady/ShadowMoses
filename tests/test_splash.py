import tempfile
import unittest
from pathlib import Path

from shadowmoses.splash import VISIBLE_ROWS, Theme, loading_panel, menu_rows


class SplashLayoutTests(unittest.TestCase):
    def test_rows_fit_on_screen(self):
        for width, height in ((1920, 1080), (1280, 720), (1366, 768), (1280, 1024), (3840, 2160)):
            for count in (1, 4, VISIBLE_ROWS):
                rows = menu_rows(width, height, count, 0)
                self.assertEqual([i for i, _r in rows], list(range(count)))
                for _i, (left, top, right, bottom) in rows:
                    self.assertTrue(0 <= left < right <= width and 0 <= top < bottom <= height * 0.87)

    def test_home_list_stays_above_item_hint(self):
        from shadowmoses.splash import home_desc_y, scale
        for width, height in ((1920, 1080), (3440, 1440), (1280, 720), (1280, 1024)):
            s = scale(width, height)
            for count in (3, 4, 5, 8):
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

    def test_loading_panel_is_centered(self):
        left, top, right, bottom = loading_panel(1920, 1080)
        self.assertAlmostEqual((left + right) / 2, 960, delta=1)
        self.assertAlmostEqual((top + bottom) / 2, 540, delta=1)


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
