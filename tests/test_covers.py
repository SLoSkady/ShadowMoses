"""Коробка игры справа в меню: какую показать, когда сменить и что в итоге на экране — без окон."""
import ctypes
import json
import struct
import tempfile
import time
import unittest
import zipfile
import zlib
from pathlib import Path

from shadowmoses import covers, gdip, splash
from shadowmoses.console import Console, DiscInserted, OpenHome
from shadowmoses.covers import COME, DISC_OUT, GO, REST, ROLL, Covers, DiscDecoder, Shelf
from shadowmoses.library import Library
from shadowmoses.splash import DibImage, Painter, Screen, Theme
from tests.test_console import FakeEmulators
from tests.test_intro import BLUE, RED, pixel

SPEC = {"unit": 1, "size": [40, 60], "anchor": [16, 30], "disc": [20, 22, 32, 16], "disc_anchor": [20, 30],
        "fps": 60, "frames": 12}


def png(width, height, color):
    """Картинка из четырёх чисел на точку; color(x, y) → (r, g, b, a)."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\0" + bytes(v for x in range(width) for v in color(x, y)) for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def solid(r, g, b):
    """Коробка: сплошной прямоугольник, а вокруг него — ничего."""
    return png(40, 60, lambda x, y: (r, g, b, 255) if 6 <= x < 26 and 10 <= y < 50 else (0, 0, 0, 0))


class Folder(unittest.TestCase):
    """Папка covers: зелёная коробка MGS3 с диском, жёлтая bonus без диска и битая broken."""

    def setUp(self):
        gdip.startup()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "covers"
        self.root.mkdir()
        (self.root / "covers.json").write_text(json.dumps(SPEC), encoding="utf-8")
        (self.root / "MGS3.png").write_bytes(solid(0, 200, 0))
        (self.root / "bonus.png").write_bytes(solid(220, 220, 0))
        (self.root / "broken.png").write_bytes(b"not a picture")
        # диск виден только в правой половине своей картинки
        (self.root / "disc.png").write_bytes(png(32, 16, lambda x, y: (255, 255, 255, 255 if x >= 16 else 0)))
        with zipfile.ZipFile(self.root / "MGS3.zip", "w") as z:
            for i in range(SPEC["frames"]):
                z.writestr(f"{i:03d}.jpg", RED if i < 6 else BLUE)

    def until(self, ready, what):
        deadline = time.monotonic() + 5
        while not ready():
            self.assertLess(time.monotonic(), deadline, what)
            time.sleep(0.005)


class ShelfTests(Folder):
    def test_finds_boxes_by_any_name(self):
        shelf = Shelf(self.root)
        self.assertEqual(set(shelf.boxes), {"mgs3", "bonus", "broken"})  # маска диска — не коробка
        self.assertEqual(set(shelf.discs), {"mgs3"})
        self.assertEqual(shelf.find(("Mgs3", "bonus")), "mgs3")
        self.assertEqual(shelf.find(("нет такой", "bonus")), "bonus")
        self.assertIsNone(shelf.find(()))

    def test_no_folder_means_no_boxes(self):
        self.assertEqual(Shelf(None).boxes, {})
        self.assertEqual(Shelf(self.root / "нет").boxes, {})

    def test_broken_layout_is_not_a_crash(self):
        for text in ("{", "[]", json.dumps({**SPEC, "size": [40]}), json.dumps({**SPEC, "unit": 0}),
                     json.dumps({**SPEC, "disc": [1, 2]}), json.dumps({k: v for k, v in SPEC.items() if k != "fps"})):
            (self.root / "covers.json").write_text(text, encoding="utf-8")
            with self.assertLogs(covers.log, "WARNING"):
                self.assertEqual(Shelf(self.root).boxes, {}, text)

    def test_without_the_mask_there_are_no_discs(self):
        (self.root / "disc.png").unlink()
        shelf = Shelf(self.root)
        self.assertEqual((len(shelf.boxes), shelf.discs), (3, {}))


class DiscTests(Folder):
    def make(self):
        return DiscDecoder(self.root / "MGS3.zip", self.root / "disc.png", 480, 60)

    def test_rolls_out_faster_then_turns_evenly(self):
        disc = self.make()
        disc.started = 100.0
        self.assertEqual([disc.index(t) for t in (90.0, 100.0)], [0, 0])
        frames = [disc.index(100 + k / 60 + 0.001) for k in range(200)]
        steps = [b - a for a, b in zip(frames, frames[1:])]
        self.assertGreater(steps[1], 2)                                    # выкатывается — крутится быстрее
        self.assertTrue(all(step in (0, 1, 2) for step in steps[round(DISC_OUT * 60) + 1:]))
        self.assertEqual(frames[120], int(120 + ROLL * 60))                # дальше — ровно по кадру
        self.assertEqual(disc.index(100 + (480 - ROLL * 60) / 60 + 0.001), 0)  # полный оборот — снова начало

    def test_prepares_the_frames_that_will_be_shown(self):
        disc = self.make()
        disc.started = splash.clock()
        frames = disc._upcoming(disc.index(splash.clock()))
        self.assertEqual(frames, sorted(set(frames)))
        self.assertEqual(len(frames), disc.SLOTS - 2)

    def test_mask_gives_the_frame_its_transparency(self):
        for size in ((32, 16), (64, 32), (24, 12)):
            image = DibImage(*size)
            self.addCleanup(image.close)
            disc = self.make()
            self.assertTrue(disc._unpack(0, image))
            splash.gdi32.GdiFlush()
            raw = ctypes.string_at(image.bits, size[0] * size[1] * 4)
            self.assertEqual(raw[7], 0)                    # снаружи диска — прозрачно
            b, g, r, a = raw[(size[0] - 2) * 4:(size[0] - 1) * 4]
            self.assertEqual(a, 255)                       # а на диске цвет прежний: кадр красный
            self.assertTrue(abs(r - 200) < 7 and abs(g - 30) < 7 and abs(b - 20) < 7, (size, r, g, b))
            disc._free()
        self.make()._free()  # не начинал работать — и закрывать нечего

    def test_missing_frames_are_an_error_for_the_decoder_only(self):
        (self.root / "MGS3.zip").write_bytes(b"not a zip")
        image = DibImage(32, 16)
        self.addCleanup(image.close)
        with self.assertRaises(Exception):
            self.make()._data(0)


class ChoiceTests(Folder):
    """Чья коробка нужна меню."""

    def setUp(self):
        super().setUp()
        self.covers = Covers(self.root)
        self.addCleanup(self.covers.close)
        self.covers.default = lambda: ("MGS3", "mgs3")

    def name(self, **state):
        return self.covers._name({"items": ["a", "b", "c"], "selected": 0, "player": False, "covers": None, **state})

    def test_rows_and_default(self):
        self.assertEqual(self.name(), "mgs3")                                        # главное меню — диск в приводе
        rows = [("bonus",), None, ()]
        self.assertEqual([self.name(covers=rows, selected=i) for i in range(3)], ["bonus", "mgs3", None])
        self.assertEqual(self.name(covers=[("bonus",)], selected=2), "mgs3")          # список вырос, пока открыт
        self.covers.default = tuple
        self.assertIsNone(self.name())                                               # привод пуст

    def test_nothing_on_loading_pages_and_player(self):
        self.assertIsNone(self.name(items=[]))
        self.assertIsNone(self.name(player=True))

    def test_failing_question_is_not_a_crash(self):
        self.covers.default = lambda: 1 / 0
        with self.assertLogs(covers.log, "ERROR"):
            self.assertIsNone(self.name())


class ShowTests(Folder):
    """Смена коробок по времени: часы ведём сами."""

    SIZE = (1280, 720)

    def setUp(self):
        super().setUp()
        self.discs = []
        self.covers = Covers(self.root)
        self.addCleanup(self.finish)
        self.screen = DibImage(*self.SIZE)
        self.addCleanup(self.screen.close)
        self.now = splash.clock()

    def finish(self):
        self.covers.close()
        for disc in self.discs:  # файл с кадрами закрывается не сразу, а папку сейчас удалят
            self.until(lambda: not any(t.is_alive() for t in disc._threads)
                       and (disc._zip is None or disc._zip.fp is None), "диск не закрылся")

    def draw(self, name, wait=0.0, k=1.0):
        self.now += wait
        ctypes.memset(self.screen.bits, 0, self.SIZE[0] * self.SIZE[1] * 4)
        state = {"items": ["x"], "selected": 0, "covers": [(name,) if name else ()]}
        self.covers.draw(self.screen.dc, *self.SIZE, state, self.now, k)
        self.discs += [box.disc for box in self.covers._shown if box.disc is not None and box.disc not in self.discs]
        return [box.key[0] for box in self.covers._shown]

    def load(self, *names):
        for name in names:
            key = (name, 40, 60)
            self.until(lambda: self.covers._image(key) is not None or key in self.covers._images, name)

    def spot(self, x, y, anchor=16):
        """Точка коробки на экране: x, y — на её картинке."""
        return pixel(self.screen, round(covers.LEFT + (1280 - covers.MARGIN - covers.LEFT) / 2) - anchor + x,
                     covers.CENTER_Y - 30 + y)

    def test_long_uptime(self):
        # часы идут от включения компьютера: на четвёртые сутки now - (now - 0.1) чуть меньше 0.1
        for uptime in (1.0, 100_000.3, 262_600.7, 3_000_000.9):
            self.covers.sleep()
            self.now = uptime
            self.draw("bonus")
            self.load("bonus")
            self.assertEqual(self.draw("bonus"), ["bonus"], uptime)

    def test_appears_and_goes(self):
        self.assertEqual(self.draw("bonus"), [])          # картинку ещё читает другой поток — меню не ждёт
        self.load("bonus")
        self.assertEqual(self.draw("bonus"), ["bonus"])
        self.assertEqual(self.draw("bonus", COME * 2), ["bonus"])
        self.assertEqual(self.spot(12, 30), (220, 220, 0))
        self.assertEqual(self.spot(2, 30), (0, 0, 0))     # вокруг коробки — фон меню
        self.draw("bonus", 0.01, k=0.5)                   # заставка простоя: гаснет вместе с меню
        self.assertAlmostEqual(self.spot(12, 30)[0], 110, delta=2)
        self.assertEqual(self.draw(None, 0.01), ["bonus"])
        self.draw(None, GO / 2)
        self.assertLess(self.spot(12, 30)[0], 200)
        self.assertEqual(self.draw(None, GO), [])
        self.assertEqual(self.spot(12, 30), (0, 0, 0))

    def test_fast_scrolling_does_not_flash_boxes(self):
        self.load("bonus", "mgs3")
        self.draw("bonus")
        self.draw("bonus", COME * 2)
        self.assertEqual(self.draw("mgs3", REST / 2), ["bonus"])
        self.assertEqual(self.draw("bonus", REST / 2), ["bonus"])   # проскочили и вернулись
        self.assertEqual(self.draw("mgs3", 0.01), ["bonus"])
        self.assertEqual(self.draw("mgs3", REST + 0.01), ["bonus", "mgs3"])  # новая проступает поверх прежней
        self.assertEqual(self.draw("mgs3", covers.OVERLAP + GO + 0.01), ["mgs3"])

    def test_broken_picture_leaves_an_empty_place(self):
        with self.assertLogs(covers.log, "WARNING"):
            self.assertEqual(self.draw("broken"), [])
            self.until(lambda: self.covers._done, "не прочитал")
            self.assertEqual(self.draw("broken", 1.0), [])
        self.assertEqual(self.covers._images[("broken", 40, 60)], None)
        self.assertEqual(self.draw("broken", 1.0), [])
        self.load("bonus")
        self.draw("bonus", 0.01)
        self.assertEqual(self.draw("bonus", 1.0), ["bonus"])        # остальные — как обычно
        self.assertEqual(self.draw("broken", 1.0), ["bonus"])
        self.assertEqual(self.draw("broken", GO + 0.01), [])

    def test_disc_rolls_out_from_behind_the_box(self):
        self.load("mgs3")
        self.now = splash.clock()
        self.assertEqual(self.draw("mgs3"), ["mgs3"])
        disc = self.covers._shown[0].disc
        self.until(lambda: len(disc._ready) >= 3, "кадры диска")
        while splash.clock() < disc.started + DISC_OUT + 0.1:       # диск живёт по настоящим часам
            self.now = splash.clock()
            self.draw("mgs3")
            time.sleep(0.01)
        red, green, blue = self.spot(20 + 28, 30, anchor=20)
        self.assertTrue(max(red, blue) > 180 and green < 60, (red, green, blue))
        self.assertEqual(self.spot(16, 30, anchor=20), (0, 200, 0))  # а сама коробка — поверх диска
        self.covers.sleep()                                          # окно спрятали
        self.assertEqual(self.covers._shown, [])
        self.until(lambda: not disc._slots, "диск не остановился")
        self.assertEqual(self.draw("mgs3", 0.01), ["mgs3"])          # меню открыли снова

    def test_memory_does_not_grow(self):
        for i in range(covers.KEEP + 4):
            (self.root / f"g{i}.png").write_bytes(solid(9, 9, 9))
        self.covers.shelf = Shelf(self.root)
        self.load(*[f"g{i}" for i in range(covers.KEEP + 4)])
        self.covers._image((f"g{covers.KEEP + 3}", 40, 60))
        self.assertLessEqual(len(self.covers._images), covers.KEEP + 1)
        self.assertIn((f"g{covers.KEEP + 3}", 40, 60), self.covers._images)

    def test_painter_puts_the_box_under_the_menu(self):
        painter = Painter(Theme(None))
        painter.status = lambda: {"time": "", "pads": []}
        painter.covers = self.covers
        self.load("bonus")
        screen = Screen({"title": "", "subtitle": "", "items": ["a"], "selected": 0, "hints": [], "note": "",
                         "player": False, "descriptions": None, "covers": [("bonus",)]}, splash.clock() - 9)
        painter.prepare(screen, *self.SIZE)
        self.addCleanup(screen.close)
        start = splash.clock()
        for now in (start, start + 1.0):
            ctypes.memset(self.screen.bits, 0, self.SIZE[0] * self.SIZE[1] * 4)
            painter.compose_fast(self.screen.dc, *self.SIZE, [screen], now, 1 / 60)
        self.assertEqual(self.spot(12, 30), (220, 220, 0))


class WhoseBoxTests(unittest.TestCase):
    """Что консоль говорит о коробках: диск в приводе, идущая игра, пункты меню про другие игры."""

    LIBRARY = Library.from_dict({
        "games": [
            {"id": "mgs1", "title": "MGS", "platform": "ps1",
             "discs": [{"label": "MGS1_DISC1", "image": "1.cue"}, {"label": "MGS1_DISC2", "image": "2.cue"}]},
            {"id": "gow1", "title": "God of War", "platform": "ps2", "discs": [{"label": "GOW1", "image": "a.iso"}]},
            {"id": "gow2", "title": "God of War II", "platform": "ps2", "discs": [{"label": "GOW2", "image": "b.iso"}]},
            {"id": "hk", "title": "Hollow Knight", "platform": "ps2", "image": "hk.iso", "note": "Подземелье"},
            {"id": "sub", "title": "Subsistence", "platform": "ps2",
             "discs": [{"image": "1.iso"}, {"image": "2.iso"}]},
            {"id": "book", "title": "Бэкстейдж", "platform": "doc", "document": "Bonus/story.json"},
        ],
        "collections": [{"label": "GOW", "title": "Collection", "games": ["gow1", "gow2"]}],
        "bonus": [{"title": "Доп игры", "games": ["hk", "sub"]}, "book"],
    }, Path("C:/ssd"))

    def make(self, drives=(), answers=()):
        self.shown = []
        answers = iter(answers)

        def menu(title, items, adjust=None, covers=None, **_other):
            self.shown.append((title, covers, self.console.describe(title, items)))
            return next(answers)

        self.console = Console(self.LIBRARY, FakeEmulators(), watch_process=lambda s: None, menu=menu,
                               discs_in_drives=lambda: list(drives))
        return self.console

    def test_box_of_the_disc_in_the_drive(self):
        self.assertEqual(self.make().cover(), ())
        self.assertEqual(self.make([("E:", "НЕЗНАКОМЫЙ")]).cover(), ())
        self.assertEqual(self.make([("E:", "gow ")]).cover(), ("GOW",))
        self.assertEqual(self.make([("E:", "MGS1_DISC2")]).cover(), ("MGS1_DISC2", "mgs1"))

    def test_running_game_wins(self):
        console = self.make([("E:", "MGS1_DISC1")], answers=[1])
        console.handle(DiscInserted("E:", "GOW"))          # из сборника выбрали вторую игру
        self.assertEqual(console.session.game.id, "gow2")
        self.assertEqual(console.cover(), ("GOW2", "gow2", "GOW"))

    def test_bonus_rows_have_their_own_boxes_and_notes(self):
        # Бонус → Доп игры → Subsistence → диск не выбрали → назад → назад → назад
        self.make(answers=[0, 0, 1, None, None, None, None]).handle(OpenHome("RESET"))
        titles = [title for title, _c, _d in self.shown]
        self.assertEqual(titles, ["", "Бонус", "Доп игры", "Subsistence", "Доп игры", "Бонус", ""])
        self.assertIsNone(self.shown[0][1])                       # главное меню — что в приводе
        self.assertEqual(self.shown[1][1], [None, None])          # папка и книжка — тоже
        self.assertEqual(self.shown[2][1:], ([("hk",), ("sub",)], ["Подземелье", ""]))
        self.assertEqual(self.shown[3][1], [("sub",), ("sub",)])
        self.assertEqual(self.shown[-1][2][0], "Дополнительный контент")  # подсказки игр за собой не остались


if __name__ == "__main__":
    unittest.main()
