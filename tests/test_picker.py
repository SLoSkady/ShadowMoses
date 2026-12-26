import unittest
from pathlib import Path

from shadowmoses import picker
from shadowmoses.console import Console, DiscInserted, OpenHome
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
        self.discs = []

    def launch(self, game, disc, **kwargs):
        self.launched.append(game.id)
        self.discs.append(disc.number)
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
                          choose=lambda title, items, **_boxes: asked.append((title, items)) or 1)
        console.handle(DiscInserted("G:", "GOW"))
        self.assertEqual(asked, [("God of War Collection", ["God of War", "God of War II"])])
        self.assertEqual(emus.emu.launched, ["gow2"])

    def test_back_launches_nothing(self):
        emus = FakeEmulators()
        console = Console(library_with_collection(), emus, choose=lambda title, items, **_boxes: None)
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


def library_with_bonus():
    return Library.from_dict({
        "games": [
            {"id": "mgs3", "title": "MGS3", "platform": "ps2", "discs": [{"label": "MGS3", "image": "a.iso"}]},
            {"id": "ds", "title": "Dark Souls", "platform": "pc", "command": "Games/PC/DS/ds.exe"},
            {"id": "ico", "title": "ICO", "platform": "ps2", "image": "ico.iso"},
            {"id": "mgs3s", "title": "MGS3 Subsistence", "platform": "ps2",
             "discs": [{"image": "1.iso", "title": "Игра"}, {"image": "2.iso"}]},
        ],
        "bonus": ["ds", "ico", "mgs3s"],
    }, Path("C:/ssd"))


class BonusLibraryTests(unittest.TestCase):
    def test_bonus_games_have_no_disc_label(self):
        lib = library_with_bonus()
        self.assertEqual([g.id for g in lib.bonus], ["ds", "ico", "mgs3s"])
        self.assertFalse(lib.knows(""))
        self.assertEqual(lib.game("ico").discs[0].image, Path("C:/ssd/ico.iso"))
        self.assertIsNone(lib.game("ds").discs[0].image)

    def test_unknown_bonus_game_is_an_error(self):
        with self.assertRaises(LibraryError):
            Library.from_dict({"games": [], "bonus": ["nope"]}, Path("C:/ssd"))

    def test_disc_game_still_needs_label(self):
        with self.assertRaises(LibraryError):
            Library.from_dict({"games": [{"id": "x", "platform": "ps2", "discs": [{"image": "a.iso"}]}]},
                              Path("C:/ssd"))


class HomeMenuTests(unittest.TestCase):
    def make(self, answers, drive=None, bios=True):
        emus = FakeEmulators()
        asked = []
        answers = iter(answers)

        def menu(title, items, **_boxes):
            asked.append((title, items))
            return next(answers)

        hidden = []
        console = Console(library_with_bonus(), emus, menu=menu, has_ps2_bios=lambda: bios,
                          discs_in_drives=lambda: [drive] if drive else [], hide_menu=lambda: hidden.append(1))
        return console, emus, asked, hidden

    def test_items_depend_on_drive_bonus_and_bios(self):
        console, *_ = self.make([], drive=("G:", "MGS3"))
        self.assertEqual([text for _c, text in console.home_items()],
                         ["Играть: MGS3", "Бонус", "Системное меню PS2", "Закрыть меню"])
        console, *_ = self.make([], bios=False)
        self.assertEqual([text for _c, text in console.home_items()], ["Бонус", "Закрыть меню"])

    def test_empty_bonus_shows_placeholder_and_goes_back(self):
        emus = FakeEmulators()
        asked, answers = [], iter([0, 0, None])
        console = Console(Library.from_dict({"games": []}, Path("C:/ssd")), emus,
                          menu=lambda title, items, **_boxes: asked.append((title, items)) or next(answers))
        self.assertEqual([text for _c, text in console.home_items()], ["Бонус", "Закрыть меню"])
        console.handle(OpenHome("RESET"))
        from shadowmoses.console import BONUS_EMPTY
        self.assertEqual(asked, [("", ["Бонус", "Закрыть меню"]), ("Бонус", [BONUS_EMPTY]),
                                 ("", ["Бонус", "Закрыть меню"])])
        self.assertEqual(emus.emu.launched, [])

    def test_bonus_game_is_launched(self):
        console, emus, asked, hidden = self.make([0, 1])
        console.handle(OpenHome("RESET"))
        self.assertEqual(asked[1], ("Бонус", ["Dark Souls", "ICO", "MGS3 Subsistence"]))
        self.assertEqual(emus.emu.launched, ["ico"])
        self.assertEqual(hidden, [1])

    def test_multi_disc_bonus_game_asks_for_disc(self):
        console, emus, asked, _ = self.make([0, 2, None, 2, 1])
        console.handle(OpenHome("RESET"))
        self.assertEqual(asked[2], ("MGS3 Subsistence", ["Игра", "Диск 2"]))
        self.assertEqual([title for title, _i in asked], ["", "Бонус", "MGS3 Subsistence", "Бонус",
                                                           "MGS3 Subsistence"])
        self.assertEqual(emus.emu.launched, ["mgs3s"])
        self.assertEqual(emus.emu.discs, [2])

    def test_unlabeled_disc_outside_bonus_is_an_error(self):
        with self.assertRaises(LibraryError):
            Library.from_dict({"games": [{"id": "x", "platform": "ps2",
                                          "discs": [{"image": "1.iso"}, {"image": "2.iso"}]}]}, Path("C:/ssd"))

    def test_back_from_bonus_returns_to_home(self):
        console, emus, asked, _ = self.make([0, None, None])
        console.handle(OpenHome("RESET"))
        self.assertEqual([title for title, _i in asked], ["", "Бонус", ""])
        self.assertEqual(emus.emu.launched, [])

    def test_system_menu_and_cancel(self):
        console, emus, _a, _h = self.make([1])
        console.handle(OpenHome("RESET"))
        self.assertEqual(emus.emu.launched, ["ps2_bios"])
        console, emus, _a, hidden = self.make([picker.CANCELLED])
        console.handle(OpenHome("RESET"))
        self.assertEqual((emus.emu.launched, hidden), ([], [1]))

    def test_play_disc_in_drive(self):
        console, emus, _a, _h = self.make([0], drive=("G:", "MGS3"))
        console.handle(OpenHome("RESET"))
        self.assertEqual(emus.emu.launched, ["mgs3"])


class CancelTests(unittest.TestCase):
    def test_cancel_closes_open_menu(self):
        class Splash:
            hwnd = 1

            def show_menu(self, *a):
                pass

            def select(self, i):
                pass

            def hide(self):
                pass

        self.assertFalse(picker.cancel_active())  # меню не открыто — нечего закрывать
        calls = {"n": 0}

        def sleep(_):
            calls["n"] += 1
            if calls["n"] == 3:
                self.assertTrue(picker.cancel_active())

        result = picker.choose(Splash(), None, "", ["a", "b"], keyboard=lambda vk: False, sleep=sleep)
        self.assertEqual(result, picker.CANCELLED)
        self.assertFalse(picker.cancel_active())


if __name__ == "__main__":
    unittest.main()


class SideRepeatTests(unittest.TestCase):
    def test_held_left_right_repeats_after_delay_only_when_asked(self):
        now = [0.0]
        menu = picker.Menu(3, set(), clock=lambda: now[0], side_repeat=(2.0, 0.2))
        self.assertEqual(menu.feed({"right"}), "right")
        now[0] = 1.0
        self.assertIsNone(menu.feed({"right"}))       # держим меньше 2 с — ничего
        now[0] = 2.05
        self.assertEqual(menu.feed({"right"}), "right")
        now[0] = 2.15
        self.assertIsNone(menu.feed({"right"}))
        now[0] = 2.3
        self.assertEqual(menu.feed({"right"}), "right")
        plain = picker.Menu(3, set(), clock=lambda: now[0])
        plain.feed({"left"})
        now[0] = 10.0
        self.assertIsNone(plain.feed({"left"}))       # в обычных меню ←/→ не повторяются


class LiveRefreshTests(unittest.TestCase):
    def test_inserted_disc_appears_in_open_menu(self):
        import threading

        class Splash:
            hwnd = 1

            def __init__(self):
                self.updates, self.selected = [], []

            def show_menu(self, *a):
                pass

            def update_items(self, items, note=None, descriptions=None):
                self.updates.append((items, descriptions))

            def select(self, i):
                self.selected.append(i)

            def hide(self):
                pass

        splash = Splash()
        state = {"keys": set(), "step": 0}

        def sleep(_):
            state["step"] += 1
            if state["step"] == 5:
                picker.refresh_active(lambda: (["Играть: MGS2", "Бонус", "Закрыть меню"],
                                               ["Запустить игру", "", ""]))
            state["keys"] = {picker.VK_RETURN} if state["step"] == 10 else set()

        result = picker.choose(splash, None, "", ["Бонус", "Закрыть меню"], keyboard=lambda vk: vk in state["keys"],
                               sleep=sleep, sound=None)
        self.assertEqual(result, 0)                                    # выбран новый пункт «Играть»
        self.assertEqual(splash.updates, [(["Играть: MGS2", "Бонус", "Закрыть меню"], ["Запустить игру", "", ""])])
        self.assertEqual(splash.selected[-1], 0)
        self.assertFalse(picker.refresh_active(lambda: ([], [])))      # меню закрыто — обновлять нечего


class HomeOpenTests(unittest.TestCase):
    def test_choice_maps_to_items_after_live_refresh(self):
        emus = FakeEmulators()
        drives = []
        seen = []

        def menu(title, items, adjust=None, **_boxes):
            seen.append(console.home_open)
            if not drives:
                drives.append(("E:", "MGS3"))  # пока меню открыто, вставили диск — меню обновилось на месте
                return 0                         # человек выбрал верхний пункт — это уже «Играть: MGS3»
            return None

        console = Console(library_with_bonus(), emus, menu=menu, discs_in_drives=lambda: drives)
        console.handle(OpenHome("RESET"))
        self.assertEqual(seen, [True])
        self.assertEqual(emus.emu.launched, ["mgs3"])
        self.assertFalse(console.home_open)


class ScreensaverTests(unittest.TestCase):
    def test_idle_turns_saver_on_and_first_press_only_wakes(self):
        class Splash:
            hwnd = 1
            screensaver_on = False
            calls = []

            def show_menu(self, *a):
                pass

            def select(self, i):
                pass

            def hide(self):
                pass

            def screensaver(self, on):
                Splash.calls.append(on)
                Splash.screensaver_on = on

        now = [0.0]
        state = {"keys": set(), "step": 0}

        def sleep(_):
            now[0] += 10.0  # каждый шаг — 10 с: за 13 шагов наступает простой
            state["step"] += 1
            state["keys"] = {picker.VK_RETURN} if state["step"] in (14, 16) else set()

        result = picker.choose(Splash(), None, "", ["a", "b"], keyboard=lambda vk: vk in state["keys"],
                               clock=lambda: now[0], sleep=sleep, sound=None, cursor_pos=lambda: (5, 5))
        self.assertEqual(Splash.calls, [True, False])  # включилась от простоя, первое ✕ её убрало
        self.assertEqual(result, 0)                      # и только второе ✕ выбрало пункт


class TriangleTests(unittest.TestCase):
    def test_cross_ignored_triangle_returns_offset(self):
        class Splash:
            hwnd = 1

            def show_menu(self, *a):
                pass

            def select(self, i):
                pass

            def hide(self):
                pass

        presses = iter([{picker.VK_DOWN}, set(), {picker.VK_RETURN}, set(), {picker.VK_DELETE}])
        state = {"keys": set()}

        def sleep(_):
            state["keys"] = next(presses, set())

        result = picker.choose(Splash(), None, "Статистика", ["a", "b"], keyboard=lambda vk: vk in state["keys"],
                               sleep=sleep, sound=None, triangle=True)
        self.assertEqual(result, picker.TRIANGLE + 1)   # ✕ пропущен, △ на втором пункте

    def test_buttons_without_a_hint_do_nothing_on_that_row(self):
        """«Пока ничего не сыграно»: у строки только «назад» — ✕ и △ не открывают меню заново."""
        pressed = []

        class Splash:
            hwnd = 1

            def show_menu(self, *a):
                pass

            def select(self, i):
                pass

            def hide(self):
                pass

            def press(self, kind):
                pressed.append(kind)

        presses = iter([{picker.VK_DOWN}, set(), {picker.VK_RETURN}, set(), {picker.VK_DELETE}, set(),
                        {picker.VK_ESCAPE}])
        state = {"keys": set()}

        def sleep(_):
            state["keys"] = next(presses, set())

        rows = [[("назад", "circle"), ("удалить все", "triangle"), ("открыть", "cross")], [("назад", "circle")]]
        result = picker.choose(Splash(), None, "Статистика", ["a", "b"], keyboard=lambda vk: vk in state["keys"],
                               sleep=sleep, sound=None, triangle=True, cross=True, item_hints=rows)
        self.assertIsNone(result)                # ни ✕, ни △ меню не закрыли — только ○
        self.assertEqual(pressed, ["circle"])    # и строка не вспыхивала, будто что-то открылось


class ControlsTests(unittest.TestCase):
    def test_start_with_select_is_reset_not_ok(self):
        class Pad:
            pressed = 0

            def buttons(self, index):
                return self.pressed if index == 0 else None

            def stick_y(self, index):
                return 0

        pad = Pad()
        for buttons, expected in ((picker.BUTTON_START, {"ok"}), (picker.BUTTON_A, {"ok"}),
                                  (picker.BUTTON_START | picker.BUTTON_BACK, {"select"})):
            pad.pressed = buttons
            self.assertEqual(picker.read_controls(pad, lambda vk: False), expected)
