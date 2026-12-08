import unittest
from pathlib import Path

from shadowmoses import picker
from shadowmoses.console import Console, DiscInserted
from shadowmoses.library import Library, LibraryError


def library_with_collection(**extra):
    data = {
        "games": [
            {"id": "gow1", "title": "God of War", "platform": "ps2",
             "discs": [{"label": "GOW1", "image": "a.iso"}]},
            {"id": "gow2", "title": "God of War II", "platform": "ps2",
             "discs": [{"label": "GOW2", "image": "b.iso"}]},
        ],
        "collections": [{"label": "GOW", "title": "God of War Collection", "games": ["gow1", "gow2"]}],
    }
    data.update(extra)
    return Library.from_dict(data, Path("C:/ssd"))


class CollectionLibraryTests(unittest.TestCase):
    def test_collection_found_by_label(self):
        lib = library_with_collection()
        c = lib.collection(" gow ")
        self.assertEqual([g.id for g in c.games], ["gow1", "gow2"])
        self.assertTrue(lib.knows("GOW"))
        self.assertFalse(lib.knows("TEKKEN5"))

    def test_unknown_game_in_collection_is_an_error(self):
        with self.assertRaises(LibraryError):
            library_with_collection(collections=[{"label": "X", "games": ["gow1", "nope"]}])

    def test_collection_label_cannot_reuse_disc_label(self):
        with self.assertRaises(LibraryError):
            library_with_collection(collections=[{"label": "GOW1", "games": ["gow1", "gow2"]}])


class FakeEmulator:
    name = "Fake"
    supports_disc_change = False
    supports_port_swap = False

    def __init__(self):
        self.launched = []

    def launch(self, game, disc, **kwargs):
        self.launched.append(game.id)
        return None  # как ПК-игра: следить не нужно


class FakeEmulators:
    def __init__(self):
        self.emu = FakeEmulator()

    def for_game(self, game):
        return self.emu


class CollectionConsoleTests(unittest.TestCase):
    def test_choice_launches_selected_game(self):
        emus = FakeEmulators()
        asked = []
        console = Console(library_with_collection(), emus,
                          choose=lambda title, items: asked.append((title, items)) or 1)
        console.handle(DiscInserted("G:", "GOW"))
        self.assertEqual(asked, [("God of War Collection", ["God of War", "God of War II"])])
        self.assertEqual(emus.emu.launched, ["gow2"])

    def test_back_launches_nothing(self):
        emus = FakeEmulators()
        console = Console(library_with_collection(), emus, choose=lambda title, items: None)
        console.handle(DiscInserted("G:", "GOW"))
        self.assertEqual(emus.emu.launched, [])


class MenuTests(unittest.TestCase):
    def test_buttons_held_before_opening_are_ignored(self):
        menu = picker.Menu(2, {"ok"})
        self.assertIsNone(menu.feed({"ok"}))
        self.assertIsNone(menu.feed(set()))
        self.assertEqual(menu.feed({"ok"}), "ok")

    def test_moves_wrap_around(self):
        menu = picker.Menu(3, set())
        self.assertEqual(menu.feed({"up"}), "move")
        self.assertEqual(menu.selected, 2)
        menu.feed(set())
        menu.feed({"down"})
        self.assertEqual(menu.selected, 0)

    def test_choose_with_fake_window_and_keys(self):
        class Splash:
            hwnd = 1
            shown = hidden = 0

            def show_menu(self, *a):
                Splash.shown += 1

            def select(self, i):
                pass

            def hide(self):
                Splash.hidden += 1

        presses = iter([set(), {picker.VK_DOWN}, set(), {picker.VK_RETURN}])
        state = {"keys": set()}

        def sleep(_):
            state["keys"] = next(presses, set())

        result = picker.choose(Splash(), None, "T", ["a", "b"], keyboard=lambda vk: vk in state["keys"],
                               sleep=sleep)
        self.assertEqual(result, 1)
        self.assertEqual((Splash.shown, Splash.hidden), (1, 1))


if __name__ == "__main__":
    unittest.main()
