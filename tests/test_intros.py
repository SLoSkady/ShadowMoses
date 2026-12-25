"""Заставки у каждой игры своя: выбор по диску в приводе, тайный список по коду, память о последнем диске."""
import base64
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from shadowmoses import picker, splash
from shadowmoses.console import INTRO_USUAL, INTROS_TITLE, Console, OpenHome
from shadowmoses.drives import LastDisc
from shadowmoses.library import Library
from shadowmoses.splash import FrameDecoder, IntroDecoder, Splash, Theme

LIBRARY = Library.from_dict({
    "games": [
        {"id": "mgs1", "title": "Metal Gear Solid", "platform": "ps1",
         "discs": [{"label": "MGS1_DISC1", "image": "1.cue"}, {"label": "MGS1_DISC2", "image": "2.cue"}]},
        {"id": "tekken5", "title": "Tekken 5", "platform": "ps2", "discs": [{"label": "TEKKEN5", "image": "t.iso"}]},
        {"id": "gow1", "title": "God of War", "platform": "ps2", "discs": [{"label": "GOW1", "image": "a.iso"}]},
        {"id": "gow2", "title": "God of War II", "platform": "ps2", "discs": [{"label": "GOW2", "image": "b.iso"}]},
    ],
    "collections": [{"label": "GOW", "title": "God of War Collection", "games": ["gow1", "gow2"]}],
}, Path("X:/"))
DOT = base64.b64decode(  # серая точка JPEG
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAP//////////////////////////////////////////////////////////////////////////"
    "////////////wAALCAABAAEBAREA/8QAFAABAAAAAAAAAAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AVN//2Q==")


class Folder(unittest.TestCase):
    """Папка оформления: обычная заставка (3 кадра) и заставки игр."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.clip("intro", 3)
        (self.root / "intro.wav").write_bytes(b"usual")

    def clip(self, name, count, sound=False):
        (self.root / name).mkdir(parents=True)
        for i in range(count):
            (self.root / name / f"{i:03d}.jpg").write_bytes(DOT)
        if sound:
            (self.root / name).parent.joinpath("intro.wav").write_bytes(b"own")


class ClipTests(Folder):
    def test_disc_label_game_id_or_collection_finds_the_clip(self):
        self.clip("intros/MGS1/hd", 4, sound=True)
        self.clip("intros/GOW/hd", 5, sound=True)
        theme = Theme(self.root)
        console = Console(LIBRARY, None)
        for label, folder, count in (("MGS1_DISC1", "MGS1", 4), ("mgs1_disc2", "MGS1", 4), ("GOW", "GOW", 5)):
            frames, sound = theme.intro_clip(1920, 1080, console.names_of(label))
            self.assertEqual((len(frames), frames[0].parent.parent.name), (count, folder), label)
            self.assertEqual(sound, self.root / "intros" / folder / "intro.wav")
        for label in ("TEKKEN5", "WINDOWS", ""):  # своей заставки нет; диск не наш; диска нет — обычная
            frames, sound = theme.intro_clip(1920, 1080, console.names_of(label))
            self.assertEqual((frames, sound), (theme.intro, self.root / "intro.wav"), label)

    def test_wide_screen_gets_wide_frames_or_the_ordinary_ones(self):
        self.clip("intros/MGS1/hd", 2)
        self.clip("intros/MGS1/wide", 3)
        self.clip("intros/GOW/hd", 2)
        theme = Theme(self.root)
        self.assertEqual(len(theme.intro_clip(3440, 1440, ["mgs1"])[0]), 3)
        self.assertEqual(len(theme.intro_clip(1920, 1080, ["mgs1"])[0]), 2)
        frames, sound = theme.intro_clip(3440, 1440, ["gow"])
        self.assertEqual((frames[0].parent.name, sound), ("hd", None))  # чужой звук не подставляем

    def test_half_copied_clip_is_not_played(self):
        self.clip("intros/MGS1/hd", 6)
        (self.root / "intros/MGS1/hd/003.jpg").unlink()
        (self.root / "intros/EMPTY").mkdir()
        theme = Theme(self.root)
        for name in ("MGS1", "EMPTY"):
            with self.assertLogs(splash.log):
                self.assertEqual(theme.intro_clip(1920, 1080, [name])[0], theme.intro)
        self.assertEqual(Theme(None).intro_clip(1920, 1080, ["mgs1"]), ([], None))


class SeamTests(Folder):
    def test_menu_background_starts_over_after_a_clip_opened_from_the_menu(self):
        self.clip("bg", 40)
        decoder = FrameDecoder(sorted((self.root / "bg").glob("*.jpg")), fps=30)
        now = splash.clock()
        decoder.started = now - 25 / 30  # меню уже показывало 25-й кадр фона
        decoder._slots = [object()] * decoder.SLOTS
        decoder._ready = {24: 0, 25: 1}
        self.assertIs(decoder.get(now), decoder._slots[1])
        decoder.release()
        decoder.restart(now + 1, (32, 16))
        self.assertTrue(decoder.active)
        self.assertEqual((decoder._ready, decoder._shown), ({}, None))
        first = object()
        decoder._slots = [first] * decoder.SLOTS
        decoder._ready = {0: 0, 1: 1}
        self.assertIs(decoder.get(now + 1.001), first)
        self.assertEqual(decoder._shown, 0)  # первый кадр фона, а не «раньше уже показанного»

    def test_intro_from_the_menu_puts_the_background_to_sleep(self):
        self.clip("intros/MGS1/hd", 6)
        window = Splash(self.root)
        self.addCleanup(window._covers.close)
        window.hwnd, window.muted, window._visible = 1, True, True
        window._decoder.activate(True, (32, 16))
        posted = []
        with mock.patch.object(splash.user32, "PostMessageW", side_effect=lambda *a: posted.append(a[1])), \
                mock.patch.object(window._painter, "prepare"), mock.patch.object(window._painter, "chrome"):
            self.assertTrue(window.play_intro(wait=0.05, names=["mgs1"]))
        intro = window._intro
        self.addCleanup(intro.stop)
        self.assertIsInstance(intro, IntroDecoder)
        self.assertEqual(len(intro.frames), 6)
        self.assertFalse(window._decoder.active)
        self.assertIsNotNone(window._intro_over)  # меню растворится в первых кадрах
        self.assertIn(splash.WM_SPLASH_SHOW, posted)


class Window:
    """Окно меню без окна: запоминает, что показали."""

    hwnd = 1

    def __init__(self):
        self.shown, self.sounds, self.hidden = [], [], 0

    def show_menu(self, title, items, selected, *_rest, **_boxes):
        self.shown.append((title, selected))

    def select(self, _i):
        pass

    def play(self, name):
        self.sounds.append(name)

    def hide(self):
        self.hidden += 1


KEYS = {"up": picker.VK_UP, "down": picker.VK_DOWN, "left": picker.VK_LEFT, "right": picker.VK_RIGHT,
        "ok": picker.VK_RETURN, "back": picker.VK_ESCAPE, "square": picker.VK_SPACE}
ARROWS = "up up down down left right left right"


def pressing(names):
    """(keyboard, sleep): кнопки нажимаются и отпускаются по одной."""
    steps = [set()] + [s for name in names.split() for s in ({KEYS[name]}, set())]
    state = {"i": 0}

    def sleep(_seconds):
        state["i"] += 1
        if state["i"] > len(steps) + 5:
            raise AssertionError("меню не закрылось")

    return (lambda vk: vk in steps[min(state["i"], len(steps) - 1)]), sleep


class CodeTests(unittest.TestCase):
    def choose(self, keys, secret=True):
        window = Window()
        keyboard, sleep = pressing(keys)
        result = picker.choose(window, None, "", ["а", "б", "в"], keyboard=keyboard, sleep=sleep, secret=secret)
        return result, window

    def test_code_opens_the_secret(self):
        for tail in ("back ok", "ok back"):
            result, window = self.choose(f"{ARROWS} {tail}")
            self.assertEqual(result, picker.SECRET)
            self.assertEqual(window.sounds[-1], "secret")
        self.assertEqual(self.choose(f"down {ARROWS} back ok")[0], picker.SECRET)  # лишнее до кода не мешает

    def test_wrong_code_is_ordinary_buttons(self):
        self.assertIsNone(self.choose("up down back")[0])
        self.assertEqual(self.choose("down ok")[0], 1)
        self.assertIsNone(self.choose(f"{ARROWS} back back")[0])       # первая ○ — от кода, вторая закрывает меню
        self.assertEqual(self.choose(f"{ARROWS} square ok")[0], 0)     # сбились — ✕ снова выбирает пункт
        self.assertIsNone(self.choose(f"{ARROWS} back ok", secret=False)[0])  # в других меню кода нет

    def test_buttons_held_before_do_not_count(self):
        code = picker.SecretCode({"up"})
        self.assertIsNone(code.feed({"up"}))
        self.assertEqual(code._keys, [])


class WatchTests(unittest.TestCase):
    def test_plays_to_the_end(self):
        window, started = Window(), []

        def play(then):
            started.append(1)
            threading.Timer(0.05, then).start()
            return True

        self.assertIsNone(picker.watch(window, None, play, keyboard=lambda vk: False))
        self.assertEqual((started, window.hidden, picker._active.is_set()), ([1], 0, False))

    def test_button_stops_it_and_reset_closes_everything(self):
        for name in ("back", "ok"):
            keyboard, sleep = pressing(f"up {name}")
            self.assertIsNone(picker.watch(Window(), None, lambda then: True, keyboard=keyboard, sleep=sleep))
        window = Window()
        result = picker.watch(window, None, lambda then: True, keyboard=lambda vk: False,
                              sleep=lambda s: picker.cancel_active())
        self.assertEqual((result, window.hidden), (picker.CANCELLED, 1))
        self.assertIsNone(picker.watch(window, None, lambda then: False))  # заставки нет — сразу обратно

    def test_does_not_hang_if_the_end_never_comes(self):
        ticks = iter(range(100))
        self.assertIsNone(picker.watch(Window(), None, lambda then: True, keyboard=lambda vk: False,
                                       clock=lambda: next(ticks), sleep=lambda s: None))


class SecretMenuTests(unittest.TestCase):
    def make(self, answers, watched_result=None, intros=("gow", "mgs1", "zzz")):
        self.asked, self.watched, self.hidden = [], [], []
        answers = iter(answers)

        def menu(title, items, **extra):
            self.asked.append((title, list(items), extra))
            return next(answers)

        def watch(name):
            self.watched.append(name)
            return watched_result

        return Console(LIBRARY, None, menu=menu, intros=lambda: intros, watch_intro=watch,
                       hide_menu=lambda: self.hidden.append(1))

    def test_list_plays_clips_and_goes_back(self):
        console = self.make([picker.SECRET, 2, 0, None, None])
        console.handle(OpenHome("RESET"))
        titles = [INTRO_USUAL, "Metal Gear Solid", "God of War Collection", "zzz"]
        self.assertEqual([(t, i) for t, i, _e in self.asked[1:4]], [(INTROS_TITLE, titles)] * 3)
        self.assertEqual([e["start"] for _t, _i, e in self.asked[1:4]], [0, 2, 0])  # рамка там же, где была
        self.assertEqual(self.asked[1][2]["covers"], [(), ("mgs1",), ("gow",), ("zzz",)])
        self.assertEqual(self.watched, ["gow", ""])
        self.assertEqual(self.asked[4][0], "")  # ○ из списка — снова главное меню
        self.assertEqual((self.asked[0][2], self.hidden), ({"secret": True}, [1]))

    def test_reset_during_a_clip_closes_the_menu(self):
        console = self.make([picker.SECRET, 1], watched_result=picker.CANCELLED)
        console.handle(OpenHome("RESET"))
        self.assertEqual((self.watched, len(self.asked), self.hidden), (["mgs1"], 2, [1]))
        console = self.make([picker.SECRET, picker.CANCELLED])
        console.handle(OpenHome("RESET"))
        self.assertEqual((self.watched, len(self.asked)), ([], 2))

    def test_no_clips_no_secret(self):
        console = self.make([None], intros=())
        console.handle(OpenHome("RESET"))
        self.assertEqual(self.asked[0][2], {})


class LastDiscTests(unittest.TestCase):
    def test_remembers_and_survives_trouble(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "last_disc.txt"
            memory = LastDisc(path)
            self.assertEqual(memory.get(), "")
            memory.put("MGS3")
            self.assertEqual(LastDisc(path).get(), "MGS3")
            before = path.stat().st_mtime_ns
            time.sleep(0.02)
            memory.put("MGS3")  # то же самое — файл не трогаем
            self.assertEqual(path.stat().st_mtime_ns, before)
            memory.put("")
            self.assertEqual(memory.get(), "")
            path.write_bytes(b"\xff\xfe\xff")
            self.assertEqual(memory.get(), "")
            lost = LastDisc(Path(folder) / "нет такой папки" / "x.txt")  # накопитель отключили
            with self.assertLogs("shadowmoses.drives"):
                lost.put("MGS3")
        LastDisc(None).put("MGS3")
        self.assertEqual(LastDisc(None).get(), "")


if __name__ == "__main__":
    unittest.main()
