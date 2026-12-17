import tempfile
import unittest
from pathlib import Path

from shadowmoses import gdip, gamepad
from shadowmoses.gamepad import SHOT_COMBO, SHOT_EXCLUDE, SWAP_COMBO, BUTTON_BACK, BUTTON_R1, BUTTON_START, ComboWatcher
from shadowmoses.screenshot import Frame, Shots, folder_name, is_black, save_png


def frame(w=64, h=48, color=(40, 120, 200)):
    b, g, r = color[2], color[1], color[0]
    return Frame(w, h, bytes([b, g, r, 0]) * (w * h))


class ShotsTests(unittest.TestCase):
    def test_folder_name_strips_forbidden_characters(self):
        self.assertEqual(folder_name('Metal Gear: "Solid"?'), "Metal Gear Solid")
        self.assertEqual(folder_name("..."), "Игра")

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
                self.assertTrue(Shots.delete(shot))
            self.assertFalse((Path(tmp) / "Tekken 5").exists())  # пустая папка убрана
            self.assertIsNone(shots.take("MGS2", grab=lambda: None, save=fake_save))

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
