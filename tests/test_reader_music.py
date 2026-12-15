import json
import tempfile
import unittest
from pathlib import Path

from shadowmoses import picker, reader
from shadowmoses.console import Console, OpenHome
from shadowmoses.library import Library, LibraryError
from shadowmoses.music import Music, title_of


class PaginateTests(unittest.TestCase):
    def test_chapters_images_and_overflow(self):
        doc = {"title": "T", "subtitle": "S", "numbers": [["1", "кнопка"]], "blocks": [
            {"h": "Глава 1"}, {"p": "a"}, {"p": "b"},
            {"img": [["1.jpg", "1"], ["2.jpg", "2"], ["3.jpg", "3"], ["4.jpg", "4"]]},
            {"h": "Глава 2"}, {"p": "long1"}, {"p": "long2"},
        ]}
        heights = {"a": 50, "b": 50, "long1": 300, "long2": 300}
        pages = reader.paginate(doc, heights.get)
        self.assertEqual([p["kind"] for p in pages], ["cover", "text", "text", "text", "text", "numbers"])
        self.assertEqual(pages[1]["paras"], ["a", "b"])
        self.assertEqual(len(pages[1]["images"]), 3)              # не больше трёх на странице
        self.assertEqual((pages[2]["heading"], pages[2]["cont"], len(pages[2]["images"])), ("Глава 1", True, 1))
        self.assertEqual((pages[3]["heading"], pages[3]["paras"]), ("Глава 2", ["long1"]))
        self.assertEqual((pages[4]["cont"], pages[4]["paras"]), (True, ["long2"]))  # не влезло — дальше

    def test_load_resolves_image_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "story.json"
            path.write_text(json.dumps({"blocks": [{"img": [["img/a.jpg", "A"]]}]}), encoding="utf-8")
            doc = reader.load(path)
            self.assertEqual(doc["blocks"][0]["img"][0][0], str(Path(tmp) / "img/a.jpg"))
            path.write_text("{", encoding="utf-8")
            with self.assertRaises(reader.ReaderError):
                reader.load(path)


class FakeSplash:
    hwnd = 1

    def __init__(self):
        self.pages, self.menus, self.updates = [], [], []

    def show_page(self, page, pos, direction):
        self.pages.append((pos, direction))

    def show_menu(self, title, items, selected, hint="", hints=None, note=""):
        self.menus.append((title, list(items), selected, note))

    def update_items(self, items, note=None):
        self.updates.append((list(items), note))

    def select(self, i):
        pass

    def hide(self):
        pass


def keys(presses):
    """Нажатия по очереди: между ними — отпускание."""
    seq = iter([k for p in presses for k in (p, set())])
    state = {"keys": set()}

    def sleep(_):
        state["keys"] = next(seq, set())
        if state["keys"] == {"STOP"}:
            raise StopIteration

    return (lambda vk: vk in state["keys"]), sleep


class ReadTests(unittest.TestCase):
    def test_flip_pages_and_back(self):
        splash = FakeSplash()
        keyboard, sleep = keys([{picker.VK_RIGHT}, {picker.VK_RIGHT}, {picker.VK_RIGHT}, {picker.VK_LEFT},
                                {picker.VK_ESCAPE}])
        result = picker.read(splash, None, [{"kind": "cover"}, {"kind": "text"}, {"kind": "text"}],
                             keyboard=keyboard, sleep=sleep)
        self.assertIsNone(result)
        self.assertEqual(splash.pages, [("1 / 3", 1), ("2 / 3", 1), ("3 / 3", 1), ("2 / 3", -1)])


class FakeMci:
    def __init__(self):
        self.log, self.state = [], "stopped"

    def open(self, path):
        self.log.append(("open", path.name))
        return True

    def play(self):
        self.state = "playing"

    def pause(self):
        self.state = "paused"

    def resume(self):
        self.state = "playing"

    def mode(self):
        return self.state

    def volume(self, level):
        self.log.append(("volume", round(level, 2)))

    def close(self):
        self.state = "stopped"


class MusicTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name) / "Music"
        self.folder.mkdir()
        for name in ("01 - Snake_Eater.wav", "Calling_To_The_Night.mp3", "Sneaking.wav", "notes.txt"):
            (self.folder / name).write_bytes(b"")
        self.state = Path(self._tmp.name) / "music.json"
        self.mci = FakeMci()

    def tearDown(self):
        self._tmp.cleanup()

    def music(self):
        return Music(self.folder, self.state, volume=lambda: 0.5, device=self.mci, poll=60)

    def test_titles(self):
        self.assertEqual(title_of(Path("03 - Snake_Eater.wav")), "Snake Eater")
        self.assertEqual(self.music().titles(), ["Snake Eater", "Calling To The Night", "Sneaking"])

    def test_playlist_skips_removed_and_saves(self):
        m = self.music()
        m.toggle_removed(1)
        m.play(0)
        self.assertIn(("volume", 0.4), self.mci.log)  # громкость из настроек × уровень музыки
        m.next()
        self.assertEqual(m.current, 2)                # «Calling…» убран — пропускаем
        m.next()
        self.assertEqual(m.current, 0)                # по кругу
        self.assertEqual(Music(self.folder, self.state, device=FakeMci()).removed, {"Calling_To_The_Night.mp3"})

    def test_pause_and_menu_close_open(self):
        m = self.music()
        m.play(1)
        m.toggle_pause()
        self.assertTrue(m.paused)
        m.toggle_pause()
        self.assertTrue(m.playing)
        m.on_menu_close()
        m.stop()  # фон стихания в тесте не ждём
        m.on_menu_open()                              # играла — продолжаем со следующего
        self.assertEqual((m.current, m.playing), (2, True))
        m.toggle_pause()
        m.on_menu_close()
        m.stop()
        m.on_menu_open()                              # была на паузе — молчим
        self.assertIsNone(m.current)

    def test_player_screen(self):
        m = self.music()
        splash = FakeSplash()
        keyboard, sleep = keys([{picker.VK_DOWN}, {picker.VK_RETURN}, {picker.VK_BACK}, {picker.VK_ESCAPE}])
        self.assertIsNone(picker.player(splash, None, m, keyboard=keyboard, sleep=sleep))
        self.assertEqual(splash.menus[0][0], "Музыка")
        # ✕ на втором треке — играет; △ — убран, и сразу играет следующий
        self.assertIn("Calling To The Night  · играет", splash.updates[0][0])
        self.assertEqual(splash.updates[-1][0][1], "Calling To The Night  · убран")
        self.assertEqual(m.current, 2)


class DocLibraryTests(unittest.TestCase):
    def test_doc_needs_document_and_opens_reader(self):
        with self.assertRaises(LibraryError):
            Library.from_dict({"games": [{"id": "b", "platform": "doc"}], "bonus": ["b"]}, Path("C:/ssd"))
        lib = Library.from_dict({"games": [{"id": "b", "title": "Бэкстейдж", "platform": "doc",
                                            "document": "Bonus/b/story.json"}], "bonus": ["b"]}, Path("C:/ssd"))
        self.assertEqual(lib.bonus[0].document, Path("C:/ssd/Bonus/b/story.json"))
        opened, answers = [], iter([0, 0, None, None])
        console = Console(lib, None, menu=lambda title, items, adjust=None: next(answers),
                          read=lambda game: opened.append(game.id))
        console.handle(OpenHome("RESET"))
        self.assertEqual(opened, ["b"])


if __name__ == "__main__":
    unittest.main()
