"""Страница «Управление»: что на ней написано, влезает ли она и как загораются кнопки — без окон и геймпада."""
import ctypes
import unittest
from pathlib import Path

from shadowmoses import controls, gamepad, gdip, picker, reader, splash
from shadowmoses.console import CANCELLED_MENU, CONTROLS_TITLE, Console, DiscInserted, OpenHome
from shadowmoses.gamepad import PadState, XInput
from shadowmoses.splash import DibImage, Painter, Screen, Theme, scale
from tests.test_console import LIBRARY, FakeEmulators
from tests.test_intro import pixel
from tests.test_reader_music import FakeSplash, keys

BUTTONS = set(controls.SHOULDERS) | set(controls.ARROWS) | set(controls.FACE) | set(controls.SMALL)
SCREENS = ((1920, 1080), (3440, 1440), (2560, 1440), (1280, 720), (1366, 768), (1920, 1200), (1280, 1024))


class PagesTests(unittest.TestCase):
    def test_every_button_can_be_drawn_and_pressed(self):
        self.assertEqual(BUTTONS | {"l3", "r3"}, set(gamepad.BUTTONS) | {"l2", "r2"})
        for page in controls.pages():
            self.assertLessEqual(page["lit"] - {"+", "/"}, BUTTONS)
            if page.get("mouse"):
                continue
            for keys_, text in page.get("rows", ()):
                self.assertLessEqual(set(keys_) - {"+", "/"}, BUTTONS)
                self.assertTrue(text)

    def test_hold_times_match_the_program(self):
        rows = dict(controls.PAGES)["В игре"]
        self.assertIn(f"{gamepad.MENU_HOLD} секунды".replace(".", ","), rows[0][1])
        self.assertEqual([set(k) - {"+"} for k, _t in rows],
                         [{"select", "start"}, {"select", "r1"}, {"select", "l1", "r1"}])

    def test_keyboard_page_tells_the_truth(self):
        """Клавиши на странице — те же, что в подсказках внизу экрана, и делают то, что написано."""
        page = next(page for page in controls.pages() if page.get("mouse"))
        rows = {keys_[0]: text for keys_, text in page["rows"]}
        does = {"up": "up", "left": "left", "Enter": "ok", "Esc": "back", "Del": "triangle", "M": "r2"}
        self.assertEqual(set(rows), set(does))
        codes = {"up": picker.VK_UP, "left": picker.VK_LEFT, "Enter": picker.VK_RETURN, "Esc": picker.VK_ESCAPE,
                 "Del": picker.VK_DELETE, "M": picker.VK_M}
        for name, action in does.items():
            self.assertEqual(picker.read_controls(None, lambda vk: vk == codes[name]), {action})
        caps = splash.KEY_CAPS
        self.assertEqual([caps["cross"], caps["circle"], caps["triangle"], caps["r2"]], ["Enter", "Esc", "Del", "M"])
        for word in (caps["square"].lower(), *caps["l1r1"].split(), "Tab"):
            self.assertIn(word, rows["M"])

    def test_gamepad_stands_between_text_and_edges(self):
        for width, height in SCREENS:
            s = scale(width, height)
            cx, cy, k = controls.place(width, height, s)
            half = controls.PAD_WIDTH / 2 * k
            self.assertGreaterEqual(cx - half, reader.IMG_X * s, (width, height))
            self.assertLessEqual(cx + half, width - 80 * s)
            self.assertGreater(cy - controls.PAD_TOP * k, 110 * s)           # выше — часы и значки геймпадов
            self.assertLess(cy - controls.PAD_BOTTOM * k + 48 * s, height - 100 * s)  # ниже — подсказки кнопок

    def test_text_stays_in_its_place(self):
        gdip.startup()
        for width, height in ((1280, 720), (1920, 1080), (3440, 1440)):
            s = scale(width, height)
            image = DibImage(width, height)
            self.addCleanup(image.close)
            for page in controls.pages():
                ctypes.memset(image.bits, 0, width * height * 4)
                with gdip.Graphics(image.dc) as g:
                    controls.draw_page(g, width, height, s, page, controls.PadPicture())
                splash.gdi32.GdiFlush()
                rows = ctypes.string_at(image.bits, width * height * 4)

                def ink(top, bottom, left, right):
                    return any(any(rows[(y * width + round(left)) * 4:(y * width + round(right)) * 4])
                               for y in range(round(top), round(bottom)))
                self.assertTrue(ink(200 * s, 500 * s, 80 * s, 600 * s))
                self.assertFalse(ink(612 * s, height, 0, width), page["heading"])          # не лезет на подсказки
                gap = (reader.TEXT_X + reader.TEXT_W + 27) * s
                self.assertFalse(ink(0, height, gap, reader.IMG_X * s), page["heading"])  # и на геймпад


class PictureTests(unittest.TestCase):
    def setUp(self):
        gdip.startup()

    def test_released_button_fades(self):
        picture = controls.PadPicture()
        picture.follow(PadState(frozenset({"cross"})), 1 / 60)
        self.assertEqual(picture.light["cross"], 1.0)
        picture.follow(PadState(), picture.FADE / 2)
        self.assertAlmostEqual(picture.light["cross"], 0.5)
        picture.follow(None, 1.0)
        self.assertEqual(picture.light["cross"], 0.0)

    def test_stick_follows_and_returns(self):
        picture = controls.PadPicture()
        for _ in range(60):
            picture.follow(PadState(left=(1.0, -0.5)), 1 / 60)
        self.assertAlmostEqual(picture.sticks[0][0], 1.0, 2)
        self.assertAlmostEqual(picture.sticks[0][1], -0.5, 2)
        self.assertEqual(picture.sticks[1], [0.0, 0.0])
        for _ in range(60):
            picture.follow(None, 1 / 60)
        self.assertAlmostEqual(picture.sticks[0][0], 0.0, 2)

    def test_pressed_buttons_light_up_on_the_page(self):
        width, height = 1280, 720
        painter = Painter(Theme(None))
        painter.status = lambda: {"time": "", "pads": []}
        image = DibImage(width, height)
        self.addCleanup(image.close)
        screen = Screen({"title": "", "subtitle": "", "items": [], "selected": 0, "page": controls.pages()[1],
                         "pos": "2 / 5"}, splash.clock() - 9)
        painter.prepare(screen, width, height)
        self.addCleanup(screen.close)
        cx, cy, k = controls.place(width, height, 1.0)
        spots = {name: controls.PadPicture._face(name) for name in controls.FACE}
        spots |= {name: (controls.PAD[0] + 11 * dx, controls.PAD[1] + 11 * dy)
                  for name, (dx, dy) in controls.ARROWS.items()}
        spots |= {name: (x - w / 2 + 3, y) for name, (x, y, w, _h) in controls.SHOULDERS.items()}
        spots |= controls.SMALL

        def bright(held):
            painter.pad = PadState(frozenset(held))
            painter._pad_picture = controls.PadPicture()
            ctypes.memset(image.bits, 0, width * height * 4)
            painter.compose_fast(image.dc, width, height, [screen], splash.clock(), 1 / 60)
            out = {}
            for name, (x, y) in spots.items():
                # знак кнопки — посередине, поэтому берём точку рядом с ним
                dx, dy = (4.6, 0) if name in controls.FACE else (0, 0)
                out[name] = sum(pixel(image, round(cx + (x + dx) * k), round(cy - (y + dy) * k)))
            return out

        idle = bright(())
        for name in spots:
            lit = bright({name})
            self.assertGreater(lit[name], idle[name] + 150, name)
            for other in spots:
                if other != name:
                    self.assertLess(abs(lit[other] - idle[other]), 90, (name, other))


class XInputTests(unittest.TestCase):
    """Кнопки читаются сразу со всех геймпадов: неважно, на каком нажали."""

    def make(self, pads):
        class Function:
            def __init__(self, call=lambda *a: 0):
                self.call = call

            def __call__(self, *args):
                return self.call(*args)

        def get_state(index, ref):
            if index not in pads:
                return 1167  # ERROR_DEVICE_NOT_CONNECTED
            for name, value in pads[index].items():
                setattr(ref._obj.Gamepad, name, value)
            return 0

        class Dll:
            XInputGetState = Function(get_state)

        return XInput(Dll())

    def test_nothing_connected(self):
        self.assertEqual(self.make({}).everything(), PadState())

    def test_buttons_triggers_and_sticks_of_all_pads(self):
        state = self.make({
            0: {"wButtons": 0x1000 | 0x0020, "bLeftTrigger": 255, "sThumbLX": 900},      # ✕, SELECT, L2; стик чуть сбит
            2: {"wButtons": 0x0200, "bRightTrigger": 10, "sThumbLX": -32768, "sThumbRY": 32767},  # R1; R2 едва тронут
        }).everything()
        self.assertEqual(state.held, {"cross", "select", "l2", "r1"})
        self.assertEqual(state.left, (-1.0, 0.0))
        self.assertEqual(state.right, (0.0, 1.0))


class ReadTests(unittest.TestCase):
    class Pad:
        """Геймпад, на котором нажимают по очереди."""

        def __init__(self, presses):
            self.queue, self.now = [b for p in presses for b in (p, 0)], 0

        def buttons(self, index):
            return self.now if index == 0 else None

        def stick_y(self, index):
            return 0

        def everything(self):
            return PadState(frozenset({name for name, bit in gamepad.BUTTONS.items() if self.now & bit}))

        def sleep(self, _seconds):
            self.now = self.queue.pop(0) if self.queue else picker.BUTTON_B

    class Splash(FakeSplash):
        def __init__(self):
            super().__init__()
            self.pads = []

        def show_pad(self, state):
            self.pads.append(set(state.held))

    def test_presses_are_shown_and_cross_does_not_turn_the_page(self):
        pad, window = self.Pad([picker.BUTTON_A, picker.DPAD_RIGHT, picker.BUTTON_A, picker.DPAD_LEFT]), self.Splash()
        self.assertIsNone(picker.read(window, pad, controls.pages(), keyboard=lambda vk: False, sleep=pad.sleep))
        self.assertEqual(window.pages, [("1 / 5", 1), ("2 / 5", 1), ("1 / 5", -1)])
        for name in ("cross", "right", "left"):
            self.assertIn({name}, window.pads)

    def test_other_books_do_not_ask_for_the_pad(self):
        pad, window = self.Pad([picker.BUTTON_A]), self.Splash()
        picker.read(window, pad, [{"kind": "text"}, {"kind": "text"}], keyboard=lambda vk: False, sleep=pad.sleep)
        self.assertEqual(window.pages, [("1 / 2", 1), ("2 / 2", 1)])  # здесь ✕ листает, как и раньше
        self.assertEqual(window.pads, [])

    def test_keyboard_without_a_gamepad(self):
        keyboard, sleep = keys([{picker.VK_RIGHT}, {picker.VK_ESCAPE}])
        window = self.Splash()
        self.assertIsNone(picker.read(window, None, controls.pages(), keyboard=keyboard, sleep=sleep))
        self.assertEqual(window.pages, [("1 / 5", 1), ("2 / 5", 1)])


class MenuItemTests(unittest.TestCase):
    def make(self, answers, controls=None):
        self.emulators, self.asked = FakeEmulators(), []
        ps2 = self.emulators.by_platform["ps2"]
        ps2.supports_pause, ps2.pauses = True, []
        ps2.toggle_pause = lambda process: ps2.pauses.append(process) or True
        self.pauses = ps2.pauses
        answers = iter(answers)

        def menu(title, items, adjust=None, **_boxes):
            self.asked.append((title, items))
            return next(answers)

        return Console(LIBRARY, self.emulators, watch_process=lambda s: None, menu=menu, controls=controls)

    def test_home_item_opens_pages_and_returns(self):
        opened = []
        console = self.make([1, None], controls=lambda: opened.append(1))
        console.handle(OpenHome("RESET"))
        self.assertEqual(self.asked, [("", ["Бонус", CONTROLS_TITLE, "Закрыть меню"])] * 2)
        self.assertEqual(opened, [1])
        self.assertTrue(all(console.describe("", self.asked[0][1])))

    def test_reset_on_the_page_closes_the_whole_menu(self):
        console = self.make([1], controls=lambda: CANCELLED_MENU)
        console.handle(OpenHome("RESET"))
        self.assertEqual(len(self.asked), 1)

    def test_no_item_without_pages(self):
        console = self.make([None])
        console.handle(OpenHome("RESET"))
        self.assertEqual(self.asked, [("", ["Бонус", "Закрыть меню"])])

    def test_pause_menu_item(self):
        for answer, menus in ((None, 2), (CANCELLED_MENU, 1)):  # назад — снова меню паузы, RESET — сразу в игру
            console = self.make([1, 0], controls=lambda answer=answer: answer)
            console.handle(DiscInserted("E:", "MGS2"))
            console.handle(OpenHome("RESET"))
            self.assertEqual(self.asked, [("Metal Gear Solid 2", ["Продолжить: Metal Gear Solid 2", CONTROLS_TITLE,
                                                                  "Выйти из игры"])] * menus)
            self.assertIsNotNone(console.session)
            self.assertEqual(len(self.pauses), 2)  # пауза и снова игра


if __name__ == "__main__":
    unittest.main()
