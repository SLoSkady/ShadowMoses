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

    def show_menu(self, title, items, selected, hint="", hints=None, note="", player=False, descriptions=None):
        self._state = {"title": title, "player": player}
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

    def test_back_and_triangle_work_with_start_and_position(self):
        # просмотр снимка из сетки: открыт с нужного, помнит, где остановились; ○ и △ работают
        splash = FakeSplash()
        where, asked = [], []
        keyboard, sleep = keys([{picker.VK_LEFT}, {picker.VK_DELETE}, {picker.VK_ESCAPE}])
        result = picker.read(splash, None, [{"kind": "photo"}] * 3, keyboard=keyboard, sleep=sleep, start=2,
                             position=where, triangle=lambda i: asked.append(i))
        self.assertIsNone(result)
        self.assertEqual(asked, [1])
        self.assertEqual(where, [1])

    def test_triangle_deletes_page_and_last_one_closes(self):
        splash = FakeSplash()
        pages = [{"kind": "photo", "n": 1}, {"kind": "photo", "n": 2}]
        asked = []

        def delete(index):
            asked.append(index)
            del pages[index]
            return list(pages)

        keyboard, sleep = keys([{picker.VK_RIGHT}, {picker.VK_DELETE}, {picker.VK_DELETE}])
        result = picker.read(splash, None, list(pages), keyboard=keyboard, sleep=sleep, triangle=delete)
        self.assertIsNone(result)                      # удалили последний снимок — галерея закрылась
        self.assertEqual(asked, [1, 0])                # второй снимок, потом оставшийся первый
        self.assertEqual(splash.pages, [("1 / 2", 1), ("2 / 2", 1), ("", 1)])


class ResetWhileReadingTests(unittest.TestCase):
    def test_reset_closes_book_and_stale_presses_are_dropped(self):
        import threading, time as _time
        splash = FakeSplash()
        result = {}
        done = threading.Event()

        def reading():
            result["r"] = picker.read(splash, None, [{"kind": "cover"}, {"kind": "text"}], keyboard=lambda vk: False,
                                      sleep=lambda _: _time.sleep(0.01))
            done.set()

        threading.Thread(target=reading, daemon=True).start()
        _time.sleep(0.1)
        self.assertTrue(picker.cancel_active())            # RESET в книжке её закрывает
        self.assertTrue(done.wait(2))
        self.assertEqual(result["r"], picker.CANCELLED)
        # нажатие, сделанное, пока меню было открыто, после его закрытия меню снова не открывает
        asked = []
        console = Console(Library.from_dict({"games": []}, Path("C:/ssd")), None,
                          menu=lambda title, items, adjust=None, **_boxes: asked.append(title) or None)
        stale = OpenHome("RESET")
        console.handle(OpenHome("RESET"))                   # меню открылось и закрылось
        console.handle(stale)                               # нажато раньше, чем меню закрылось
        self.assertEqual(asked, [""])
        console.handle(OpenHome("RESET"))                   # новое нажатие — снова меню
        self.assertEqual(asked, ["", ""])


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

    def restart(self):
        self.log.append(("restart",))
        self.state = "playing"

    def play_from(self, seconds):
        self.log.append(("from", round(seconds, 1)))
        self.state = "playing"

    def seek(self, seconds):
        self.log.append(("seek", round(seconds, 1)))
        self.state = "stopped"

    def length(self):
        return 180.0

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

    def test_queue_then_random_and_saves(self):
        m = self.music()
        m.play(0)
        self.assertIn(("volume", 0.4), self.mci.log)  # громкость из настроек × уровень музыки
        m.next()
        self.assertNotEqual(m.current, 0)             # без очереди — случайный, но не тот же
        self.assertTrue(m.toggle_queue(2))
        self.assertTrue(m.toggle_queue(0))
        m.play(1)
        m.next()
        self.assertEqual(m.current, 2)                # дальше — своя очередь по порядку
        m.next()
        self.assertEqual(m.current, 0)
        m.next()
        self.assertNotEqual(m.current, 0)             # очередь доиграла — случайный
        self.assertEqual(m.queue_position(0), 2)
        again = Music(self.folder, self.state, device=FakeMci())
        self.assertEqual(again.queue, ["Sneaking.wav", "01 - Snake_Eater.wav"])

    def test_random_avoids_recent(self):
        m = self.music()
        for i in (0, 1):
            m.play(i)
        m.next()
        self.assertEqual(m.current, 2)                # 0 и 1 играли недавно

    def test_previous_restart_and_modes(self):
        m = self.music()
        clock = [100.0]
        m._clock = lambda: clock[0]
        m.shuffle = False
        m.play(0)
        m.next()
        self.assertEqual(m.current, 1)               # перемешивание выкл — по порядку
        clock[0] += 10
        m.previous()                                  # играет 10 с — этот трек сначала
        self.assertEqual((m.current, self.mci.log[-1]), (1, ("restart",)))
        m.previous()                                  # сразу ещё раз — предыдущий трек
        self.assertEqual(m.current, 0)
        m.toggle_repeat()
        m._advance()                                  # трек доиграл, повтор вкл — тот же сначала
        self.assertEqual(m.current, 0)
        m.next()                                      # R1 всё равно листает дальше
        self.assertEqual(m.current, 1)
        m.toggle_shuffle()
        again = Music(self.folder, self.state, device=FakeMci())
        self.assertEqual((again.shuffle, again.repeat_one), (True, True))
        self.assertTrue(m.now_playing()["repeat_one"])

    def test_seek(self):
        m = self.music()
        clock = [100.0]
        m._clock = lambda: clock[0]
        m.play(0)
        clock[0] += 6
        m.seek(-10)                                   # меньше 10 с от начала — сначала
        self.assertEqual(self.mci.log[-1], ("from", 0.0))
        clock[0] += 30
        m.seek(10)
        self.assertEqual(self.mci.log[-1], ("from", 40.0))
        self.assertAlmostEqual(m.now_playing()["elapsed"], 40.0)
        m.seek(-10)
        self.assertEqual(self.mci.log[-1], ("from", 30.0))
        m.toggle_pause()
        m.seek(10)                                    # на паузе — встаём на место, не играя
        self.assertEqual((self.mci.log[-1], m.paused), (("seek", 40.0), True))
        m.toggle_pause()                              # и продолжаем с него
        self.assertEqual((self.mci.log[-1], m.playing), (("from", 40.0), True))
        clock[0] += 135                               # 175 с из 180
        m.seek(10)                                    # за концом — следующий трек
        self.assertNotEqual(m.current, 0)

    def test_queue_limit(self):
        from shadowmoses.music import QUEUE_MAX
        m = self.music()
        m.queue = [f"x{i}.wav" for i in range(QUEUE_MAX)]
        self.assertFalse(m.toggle_queue(0))
        self.assertEqual(len(m.queue), QUEUE_MAX)

    def test_pause_and_menu_close_open(self):
        m = self.music()
        m.play(1)
        m.toggle_pause()
        self.assertTrue(m.paused)
        m.toggle_pause()
        self.assertTrue(m.playing)
        m.on_menu_close()
        m._fade_out(m._generation, 0)                 # затухание (в программе — в фоне)
        self.assertEqual((m.current, m.paused, self.mci.state), (1, True, "paused"))
        m.on_menu_open()                              # тот же трек с того же места
        self.assertEqual((m.current, m.playing, self.mci.state), (1, True, "playing"))
        m.toggle_pause()                              # сами поставили паузу
        m.on_menu_close()
        m.on_menu_open()
        self.assertEqual((m.current, m.paused), (1, True))  # так и стоит на паузе

    def test_menu_reopened_while_fading(self):
        m = self.music()
        m.play(0)
        m.on_menu_close()
        generation = m._generation
        m.on_menu_open()                              # открыли, пока стихало
        m._fade_out(generation, 0)                    # старое затухание ничего не делает
        self.assertTrue(m.playing)

    def test_after_restart_same_track(self):
        m = self.music()
        m.play(2)
        m.on_menu_close()
        again = Music(self.folder, self.state, device=FakeMci(), poll=60)
        again.on_menu_open()
        self.assertEqual(again.current, 2)

    def test_player_albums_and_queue(self):
        m = self.music()
        splash = FakeSplash()
        V = picker
        keyboard, sleep = keys([{V.VK_DOWN}, {V.VK_RETURN},                  # альбом «Другое»
                                {V.VK_DOWN}, {V.VK_RETURN}, {V.VK_DELETE},      # играть Calling, в очередь
                                {V.VK_DOWN}, {V.VK_DELETE}, {V.VK_ESCAPE},      # Sneaking в очередь, назад
                                {V.VK_UP}, {V.VK_RETURN}, {V.VK_DELETE},        # «Моя очередь»: убрать первый
                                {V.VK_ESCAPE}, {V.VK_ESCAPE}])
        self.assertIsNone(picker.player(splash, None, m, keyboard=keyboard, sleep=sleep))
        titles = [t for t, *_ in splash.menus]
        self.assertEqual(titles, ["Музыка", "Другое", "Музыка", "Моя очередь", "Музыка"])
        self.assertEqual(splash.menus[0][1], ["Моя очередь  · 0 из 10", "Другое  · 3"])
        self.assertEqual(m.current, 1)
        self.assertEqual(m.queue, ["Sneaking.wav"])
        self.assertTrue(any("Calling To The Night  · в очереди 1  · играет" in items for items, _n in splash.updates))


class DocLibraryTests(unittest.TestCase):
    def test_doc_needs_document_and_opens_reader(self):
        with self.assertRaises(LibraryError):
            Library.from_dict({"games": [{"id": "b", "platform": "doc"}], "bonus": ["b"]}, Path("C:/ssd"))
        lib = Library.from_dict({"games": [{"id": "b", "title": "Бэкстейдж", "platform": "doc",
                                            "document": "Bonus/b/story.json"}], "bonus": ["b"]}, Path("C:/ssd"))
        self.assertEqual(lib.bonus[0].document, Path("C:/ssd/Bonus/b/story.json"))
        opened, answers = [], iter([0, 0, None, None])
        console = Console(lib, None, menu=lambda title, items, adjust=None, **_boxes: next(answers),
                          read=lambda game: opened.append(game.id))
        console.handle(OpenHome("RESET"))
        self.assertEqual(opened, ["b"])


class BonusFolderTests(unittest.TestCase):
    def test_folder_opens_its_games_and_back_returns(self):
        lib = Library.from_dict({"games": [
            {"id": "hk", "title": "Hollow Knight", "platform": "pc", "command": "hk.exe"},
            {"id": "b", "title": "Бэкстейдж", "platform": "doc", "document": "b.json"},
        ], "bonus": [{"title": "Доп игры", "games": ["hk"]}, "b"]}, Path("C:/ssd"))
        self.assertEqual([e.title for e in lib.bonus], ["Доп игры", "Бэкстейдж"])
        asked, answers = [], iter([0, 0, None, None, None])   # Бонус → Доп игры → назад → назад → закрыть
        console = Console(lib, None, menu=lambda title, items, adjust=None, **_boxes: asked.append((title, items))
                          or next(answers))
        console.handle(OpenHome("RESET"))
        self.assertEqual([t for t, _i in asked], ["", "Бонус", "Доп игры", "Бонус", ""])
        self.assertEqual(asked[2][1], ["Hollow Knight"])

    def test_folder_needs_known_games(self):
        with self.assertRaises(LibraryError):
            Library.from_dict({"games": [], "bonus": [{"title": "X", "games": ["nope"]}]}, Path("C:/ssd"))


if __name__ == "__main__":
    unittest.main()
