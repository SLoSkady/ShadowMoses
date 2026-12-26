import tempfile
import unittest
from pathlib import Path

from shadowmoses import gdip, gamepad
from shadowmoses.gamepad import SHOT_COMBO, SHOT_EXCLUDE, SWAP_COMBO, BUTTON_BACK, BUTTON_R1, BUTTON_START, ComboWatcher
from shadowmoses.screenshot import Frame, Shots, folder_name, is_black, is_blank, save_png


def frame(w=64, h=48, color=(40, 120, 200)):
    b, g, r = color[2], color[1], color[0]
    return Frame(w, h, bytes([b, g, r, 0]) * (w * h))


class ShotsTests(unittest.TestCase):
    def test_folder_name_strips_forbidden_characters(self):
        self.assertEqual(folder_name('Metal Gear: "Solid"?'), "Metal Gear Solid")
        self.assertEqual(folder_name("..."), "Игра")

    def test_blank_detection(self):
        # сплошной белый кадр (так GDI «видит» Rising в полноэкранном режиме) — не снимок
        self.assertTrue(is_blank(frame(color=(255, 255, 255))))
        self.assertTrue(is_blank(frame(color=(0, 0, 0))))
        mixed = bytearray(frame().pixels)
        mixed[-4:-1] = b"\x00\x00\x00"
        self.assertFalse(is_blank(Frame(64, 48, bytes(mixed))))

    def test_black_detection(self):
        self.assertTrue(is_black(frame(color=(0, 0, 0))))
        self.assertFalse(is_black(frame()))

    def test_take_list_and_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = [1_700_000_000.0]
            shots = Shots(Path(tmp), clock=lambda: t[0])
            saved = []

            def fake_save(fr, path):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"png")
                saved.append(path)
                return True

            a = shots.take("MGS2", grab=frame, save=fake_save)
            b = shots.take("MGS2", grab=frame, save=fake_save)  # та же секунда — другое имя
            shots.take("Tekken 5", grab=frame, save=fake_save)
            self.assertNotEqual(a, b)
            self.assertEqual(shots.count("MGS2"), 2)
            self.assertEqual(shots.count(None), 3)
            self.assertEqual(shots.count("Нет такой"), 0)
            for shot in shots.list("Tekken 5"):
                self.assertTrue(shots.delete(shot))
            self.assertFalse((Path(tmp) / "Tekken 5").exists())  # пустая папка убрана
            self.assertIsNone(shots.take("MGS2", grab=lambda: None, save=fake_save))
            self.assertEqual(shots.delete_all(), 2)
            self.assertEqual(shots.count(), 0)

    @unittest.skipUnless(gdip.startup(), "нет GDI+")
    def test_save_png_writes_a_real_png(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a" / "shot.png"
            self.assertTrue(save_png(frame(), path))
            data = path.read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
            image = gdip.Image.load(path)
            try:
                self.assertEqual(image.size(), (64, 48))
            finally:
                image.close()


class ShotComboTests(unittest.TestCase):
    def watcher(self, buttons, fired):
        clock = [0.0]
        w = ComboWatcher(lambda i: buttons[0] if i == 0 else None, is_active=lambda: True,
                         on_combo=lambda: fired.append(clock[0]), hold=2.0, combo=SHOT_COMBO,
                         exclude=SHOT_EXCLUDE, clock=lambda: clock[0])
        return w, clock

    def test_select_r1_held_two_seconds(self):
        buttons, fired = [BUTTON_BACK | BUTTON_R1], []
        w, clock = self.watcher(buttons, fired)
        for t in (0.0, 1.0, 1.9):
            clock[0] = t
            w.poll_once()
        self.assertEqual(fired, [])
        clock[0] = 2.0
        w.poll_once()
        clock[0] = 3.0
        w.poll_once()  # держат дальше — второй снимок не делается
        self.assertEqual(fired, [2.0])

    def test_not_part_of_port_swap_or_menu(self):
        for extra in (SWAP_COMBO, BUTTON_BACK | BUTTON_R1 | BUTTON_START):
            buttons, fired = [extra], []
            w, clock = self.watcher(buttons, fired)
            for t in (0.0, 2.5, 5.0):
                clock[0] = t
                w.poll_once()
            self.assertEqual(fired, [], hex(extra))


if __name__ == "__main__":
    unittest.main()


class GridTests(unittest.TestCase):
    def run_grid(self, count, presses, start=0):
        from shadowmoses import picker
        from tests.test_reader_music import keys
        shown = []
        keyboard, sleep = keys(presses)
        result = picker.grid(None, None, count, 4, shown.append, start=start, keyboard=keyboard, sleep=sleep)
        return result, shown

    def test_arrows_move_over_grid(self):
        from shadowmoses import picker
        # 10 снимков, 4 в ряд: → → ↓ (на 6) ↓ (последняя неполная строка: 6+4=10 нет → на 9) ← ↑ ✕
        result, shown = self.run_grid(10, [{picker.VK_RIGHT}, {picker.VK_RIGHT}, {picker.VK_DOWN}, {picker.VK_DOWN},
                                           {picker.VK_LEFT}, {picker.VK_UP}, {picker.VK_RETURN}])
        self.assertEqual(shown, [0, 1, 2, 6, 9, 8, 4])
        self.assertEqual(result, ("ok", 4))

    def test_edges_and_two_items(self):
        from shadowmoses import picker
        result, shown = self.run_grid(2, [{picker.VK_UP}, {picker.VK_LEFT}, {picker.VK_RIGHT}, {picker.VK_RIGHT},
                                          {picker.VK_DOWN}, {picker.VK_DELETE}])
        self.assertEqual(shown, [0, 1])            # вверх/влево у края и вправо за последний — на месте
        self.assertEqual(result, ("triangle", 1))

    def test_square_and_back(self):
        from shadowmoses import picker
        self.assertEqual(self.run_grid(5, [{picker.VK_SPACE}], start=3)[0], ("square", 3))
        self.assertIsNone(self.run_grid(5, [{picker.VK_ESCAPE}])[0])
        # пустая сетка открывается («Снимков пока нет»): ✕ / △ / □ ничего не делают, ○ — назад
        result, shown = self.run_grid(0, [{picker.VK_RETURN}, {picker.VK_DELETE}, {picker.VK_SPACE}, {picker.VK_ESCAPE}])
        self.assertIsNone(result)
        self.assertEqual(shown, [0])


class ThumbTests(unittest.TestCase):
    @unittest.skipUnless(gdip.startup(), "нет GDI+")
    def test_thumb_is_made_once_and_hidden_folder_is_not_a_game(self):
        with tempfile.TemporaryDirectory() as tmp:
            shots = Shots(Path(tmp))
            path = shots.take("MGS2", grab=lambda: frame(1920, 1080))
            self.assertIsNotNone(path)
            shot = shots.list()[0]
            thumb = shots.thumb_path(shot)
            self.assertTrue(thumb.is_file())       # превью сделано сразу при снимке
            image = gdip.Image.load(thumb)
            try:
                self.assertEqual(image.size(), (480, 270))
            finally:
                image.close()
            self.assertEqual([s.game for s in shots.list()], ["MGS2"])  # «.превью» — не игра
            made = []
            self.assertEqual(shots.thumb(shot, make=lambda a, b: made.append(1) or True), thumb)
            self.assertEqual(made, [])               # готовое превью не переделывается
            shots.delete(shot)
            self.assertFalse(thumb.exists())
