"""Мышь в меню: курсор и щелчки, что под курсором, и каждый экран целиком — с настоящим окном, но без Windows под ним."""
import time
import unittest
from unittest import mock

from shadowmoses import gdip, mouse, picker, player_view, splash, tanks
from shadowmoses.console import HINTS_AWARDS, HINTS_GAME, HINTS_SHOTS
from shadowmoses.mouse import Act, Mouse, Pointer, Spot
from shadowmoses.picker import ALBUM_HINTS, QUEUE_HINTS, TRACK_HINTS
from shadowmoses.screenshot import GRID_HINTS
from shadowmoses.splash import Painter, Splash, Theme, grid_cells, menu_rows, scale, scroll_first
from shadowmoses.tanks import HINTS_LEVEL, HINTS_PLAY

SCREENS = ((1920, 1080), (3440, 1440), (2560, 1440), (1280, 720), (1366, 768), (1920, 1200), (1280, 1024))


def nothing(_vk):
    return False


class MouseTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.mouse = Mouse(clock=lambda: self.now)
        self.mouse.place(500, 500)

    def click(self, x, y, button="left"):
        self.mouse.pressed(button, x, y)
        return self.mouse.released(button, x, y)

    def test_wakes_only_after_a_real_move(self):
        self.assertFalse(self.mouse.moved(500, 500))       # Windows напомнила о мыши — её никто не трогал
        self.assertFalse(self.mouse.moved(503, 502))       # толкнули стол
        self.assertFalse(self.mouse.stirred())
        self.assertTrue(self.mouse.moved(509, 502))
        self.assertTrue(self.mouse.stirred())
        self.assertFalse(self.mouse.stirred())

    def test_cursor_hides_when_the_mouse_is_left_alone(self):
        self.mouse.moved(600, 500)
        self.assertTrue(self.mouse.visible)
        self.now += mouse.REST
        self.assertFalse(self.mouse.visible)
        self.assertFalse(self.mouse.moved(600, 500))
        self.assertTrue(self.mouse.moved(601, 500))        # ещё не спит: курсор возвращается сразу
        self.assertTrue(self.mouse.visible)

    def test_first_click_of_a_sleeping_mouse_only_wakes_it(self):
        self.assertTrue(self.click(500, 500))
        self.assertIsNone(self.mouse.next())
        self.assertTrue(self.mouse.stirred())
        self.click(500, 500)
        self.assertEqual(self.mouse.next().kind, mouse.CLICK)

    def test_right_and_side_buttons_go_back_even_asleep(self):
        for button in ("right", "side"):
            self.click(500, 500, button)
            self.assertEqual(self.mouse.next().kind, mouse.BACK)
        self.assertFalse(self.mouse.visible)

    def test_not_a_click(self):
        self.mouse.moved(600, 500)
        self.mouse.released("left", 600, 500)              # нажали ещё не над меню
        self.mouse.pressed("left", 600, 500)
        self.mouse.released("left", 700, 500)              # потащили
        self.assertIsNone(self.mouse.next())

    def test_wheel_by_parts_and_back(self):
        self.mouse.wheel(-40)
        self.mouse.wheel(-40)
        self.assertIsNone(self.mouse.next())
        self.mouse.wheel(-40)                              # тачпад: одно деление набралось из трёх частей
        self.assertEqual(self.mouse.next().steps, 1)
        self.mouse.wheel(-100)
        self.mouse.wheel(120)                              # в другую сторону — прежний остаток забыт
        self.assertEqual(self.mouse.next().steps, -1)
        for _ in range(5):
            self.mouse.wheel(-120)
        self.assertEqual(self.mouse.next().steps, 5)       # крутанули быстро — одним событием
        self.assertIsNone(self.mouse.next())

    def test_gamepad_sends_it_to_sleep(self):
        gone = []
        self.mouse.on_rest = lambda: gone.append(1)
        self.mouse.rest()                                  # и так спит
        self.mouse.moved(600, 500)
        self.click(600, 500)
        self.mouse.rest()
        self.mouse.rest()
        self.assertEqual(gone, [1])
        self.assertIsNone(self.mouse.next())
        self.assertFalse(self.mouse.stirred())
        self.assertFalse(self.mouse.moved(603, 500))       # снова будить — заметным движением, от нового места
        self.assertTrue(self.mouse.moved(610, 500))

    def test_flood_does_not_pile_up(self):
        self.mouse.moved(600, 500)
        for _ in range(500):
            self.click(600, 500)
        self.assertLessEqual(len(self.mouse._events), 32)


class PointerTests(unittest.TestCase):
    """Что щелчок значит на экране, где под курсором то, что мы скажем."""

    def setUp(self):
        self.ahead = 10.0                                  # щелчки — намного позже открытия экрана
        self.mouse = Mouse(clock=lambda: time.monotonic() + self.ahead)
        self.under, self.hovered = Spot(mouse.EMPTY, 0, "right"), []
        self.spot = lambda x, y: self.under
        self.hover = self.hovered.append
        self.pointer = Pointer(self)

    def click(self):
        self.mouse.pressed("left", 100, 100)
        self.mouse.released("left", 100, 100)

    def test_second_click_of_a_double_one_does_not_reach_the_new_screen(self):
        self.ahead = 0.0
        self.mouse.moved(100, 100)
        self.under = Spot(mouse.ITEM, 0, "ok")
        self.click()
        self.assertEqual(self.pointer.poll(0), Act(stirred=True))
        self.ahead = 10.0
        self.click()
        self.assertEqual(self.pointer.poll(0).press, "ok")

    def test_what_was_done_before_the_screen_opened_is_forgotten(self):
        self.mouse.moved(100, 100)
        self.click()
        self.mouse.wheel(-120)
        self.assertEqual(Pointer(self).poll(0), mouse.NOTHING)

    def test_press_lasts_one_poll(self):
        self.mouse.moved(100, 100)
        self.under = Spot(mouse.HINT, 1, "triangle")
        self.click()
        self.click()
        presses = [self.pointer.poll(0).press for _ in range(4)]
        self.assertEqual(presses, ["triangle", None, "triangle", None])  # между нажатиями кнопку «отпустили»

    def test_hover(self):
        self.under = Spot(mouse.ITEM, 3, "ok")
        self.mouse.moved(100, 100)
        self.assertEqual(self.pointer.poll(1).item, 3)
        self.mouse.moved(101, 100)
        self.assertEqual(self.pointer.poll(3), Act(stirred=True))        # рамка уже там
        self.under = Spot(mouse.HINT, 2, "back")
        self.mouse.moved(102, 100)
        self.assertEqual(self.pointer.poll(3), Act(stirred=True))
        self.assertEqual(self.hovered[-1], 2)
        self.pointer.rest()
        self.assertIsNone(self.hovered[-1])

    def test_books_turn_one_page_per_swing(self):
        self.pointer = Pointer(self, mouse.PAGES)
        presses = []
        for _ in range(4):
            self.mouse.wheel(-120)
            presses.append(self.pointer.poll().press)
        self.assertEqual(presses, ["right", None, None, None])

    def test_live_page_gets_several_presses(self):
        self.pointer = Pointer(self, mouse.KEYS)
        for _ in range(9):
            self.mouse.wheel(120)
        self.assertEqual([self.pointer.poll().press for _ in range(10)], ["up", None] * mouse.FAST + [None, None])

    def test_broken_mouse_is_switched_off(self):
        def broken(_x, _y):
            raise OSError("GDI+")
        self.pointer._spot = broken
        self.mouse.moved(100, 100)
        with self.assertLogs("shadowmoses.mouse", "ERROR") as logs:
            for _ in range(5):
                self.click()
                self.assertEqual(self.pointer.poll(0), mouse.NOTHING)
        self.assertEqual(len(logs.records), 1)
        self.pointer.rest()
        self.pointer.forget()

    def test_window_without_a_mouse(self):
        pointer = Pointer(object())
        self.assertEqual(pointer.poll(0), mouse.NOTHING)
        pointer.rest()


class GeometryTests(unittest.TestCase):
    """Щелчок попадает ровно туда, где это нарисовано."""

    def setUp(self):
        gdip.startup()
        self.painter = Painter(Theme(None))

    def state(self, count, selected=0, **more):
        return {"title": "Список", "subtitle": "", "items": [f"Пункт {i}" for i in range(count)], "selected": selected,
                "hints": None, "note": "", "player": False, "descriptions": None, **more}

    def boxes(self, width, height, hints):
        image = gdip.Image.blank(4, 4)
        try:
            with gdip.Graphics.on_image(image) as g:
                return self.painter._hint_boxes(g, width, height, scale(width, height), hints)
        finally:
            image.close()

    def test_every_row_and_nothing_between(self):
        for width, height in SCREENS:
            for count in (1, 5, 6, 30):
                state = self.state(count, count // 2)
                for i, (left, top, right, bottom) in menu_rows(width, height, count, count // 2):
                    middle = (left + right) / 2, (top + bottom) / 2
                    self.assertEqual(self.painter.spot(state, width, height, *middle), Spot(mouse.ITEM, i, "ok"))
                    self.assertEqual(self.painter.spot(state, width, height, right + 20, middle[1]).kind, mouse.EMPTY)

    def test_arrows_above_and_below_a_long_list(self):
        width, height = 1920, 1080
        rows = menu_rows(width, height, 30, 15)
        x = (rows[0][1][0] + rows[0][1][2]) / 2
        above, below = rows[0][1][1] - 20, rows[-1][1][3] + 20
        spot = lambda count, selected, y: self.painter.spot(self.state(count, selected), width, height, x, y)  # noqa: E731
        self.assertEqual((spot(30, 15, above).press, spot(30, 15, below).press), ("up", "down"))
        self.assertEqual(spot(30, 0, above).kind, mouse.EMPTY)              # начало списка — стрелки нет
        self.assertEqual(spot(30, 29, below).kind, mouse.EMPTY)
        self.assertEqual(spot(5, 2, menu_rows(width, height, 5, 2)[-1][1][3] + 20).kind, mouse.EMPTY)   # весь виден

    def test_every_hint_in_both_looks(self):
        expected = {"circle": "back", "cross": "ok", "triangle": "triangle", "square": "square", "r2": "r2"}
        for keys in (False, True):
            self.painter.keys = keys
            for width, height in SCREENS:
                for hints in (TRACK_HINTS, GRID_HINTS, HINTS_LEVEL, HINTS_PLAY, picker.MENU_HINTS + [picker.MUSIC_HINT]):
                    state = self.state(3, hints=hints)
                    for i, one in enumerate(self.boxes(width, height, hints)):
                        for x in (one.left + 1, one.word_x + one.word_w - 1):
                            spot = self.painter.spot(state, width, height, x, one.y)
                            self.assertEqual((spot.kind, spot.index), (mouse.HINT, i))
                            if one.kind in expected:
                                self.assertEqual(spot.press, expected[one.kind])

    def test_halves_of_double_hints(self):
        width, height = 1920, 1080
        for keys in (False, True):
            self.painter.keys = keys
            state = self.state(3, hints=TRACK_HINTS)
            boxes = {one.kind: one for one in self.boxes(width, height, TRACK_HINTS)}
            press = lambda x, y: self.painter.spot(state, width, height, x, y).press  # noqa: E731
            for kind, first, second in (("lr", "left", "right"), ("l1r1", "l1", "r1")):
                one = boxes[kind]
                self.assertEqual((press(one.left + 2, one.y), press(one.right - 2, one.y)), (first, second))
            state["hints"] = HINTS_LEVEL
            one = {one.kind: one for one in self.boxes(width, height, HINTS_LEVEL)}["ud"]
            self.assertEqual((press(one.cx, one.y - 8), press(one.cx, one.y + 8)), ("up", "down"))

    def test_hint_rows_fit_and_do_not_touch(self):
        for keys in (False, True):
            self.painter.keys = keys
            for width, height in SCREENS:
                s = scale(width, height)
                for hints in (ALBUM_HINTS, TRACK_HINTS, QUEUE_HINTS, GRID_HINTS, HINTS_AWARDS, HINTS_SHOTS, HINTS_LEVEL):
                    boxes = self.boxes(width, height, hints)
                    self.assertGreater(boxes[-1].left, 150 * s, (width, height, keys))   # левее — «4 / 12» у сетки снимков
                    for right, left in zip(boxes, boxes[1:]):
                        self.assertGreater(right.left, left.word_x + left.word_w + 20 * s)

    def test_caps_say_what_the_key_does(self):
        self.painter.keys = True
        cap = lambda hints: [one.cap for one in self.boxes(1920, 1080, hints)]  # noqa: E731
        self.assertEqual(cap(TRACK_HINTS), ["Esc", "Пробел", "Tab", "Enter", "Q  E", None])
        self.assertEqual(cap(HINTS_GAME), ["Esc", "Del"])
        codes = {"Esc": picker.VK_ESCAPE, "Enter": picker.VK_RETURN, "Del": picker.VK_DELETE, "Пробел": picker.VK_SPACE,
                 "M": picker.VK_M, "Tab": picker.VK_TAB}
        for kind, name in {**splash.KEY_CAPS, "tab": "Tab"}.items():
            if name in codes:
                does = picker.read_controls(None, lambda vk: vk == codes[name])
                self.assertEqual(does, {splash.HINT_PRESS.get(kind, "triangle")})
        self.assertEqual(picker.read_controls(None, lambda vk: vk == picker.VK_BACK), {"back"})

    def test_arrows_of_a_setting(self):
        width, height = 1920, 1080
        text = "Громкость:  ‹ 40 % ›"
        state = self.state(3, items=[text, "Об этой консоли", "x"])
        rows = dict(menu_rows(width, height, 3, 0))
        left, top, right, bottom = rows[0]
        y, step = (top + bottom) / 2, 4
        presses = [self.painter.spot(state, width, height, x, y).press for x in range(left, right, step)]
        order = [p for i, p in enumerate(presses) if i == 0 or p != presses[i - 1]]
        self.assertEqual(order, ["ok", "left", "ok", "right", "ok"])
        self.assertGreater(presses.count("left") * step, 40)                 # в стрелку легко попасть
        self.assertEqual({self.painter.spot(state, width, height, x, rows[1][1] + 9).press
                          for x in range(left, right, 40)}, {"ok"})

    def test_list_stays_put_under_the_cursor(self):
        self.assertEqual([scroll_first(30, i) for i in (0, 10, 29)], [0, 8, 25])
        self.assertEqual([scroll_first(30, i, 8) for i in (8, 10, 12)], [8, 8, 8])
        self.assertEqual((scroll_first(30, 13, 8), scroll_first(30, 7, 8)), (9, 7))   # всё равно должен быть виден
        self.assertEqual((scroll_first(30, 3, 99), scroll_first(6, 5, 3), scroll_first(4, 0, 9)), (3, 0, 0))
        for first in range(0, 26):
            for i in range(30):
                self.assertIn(i, [n for n, _r in menu_rows(1920, 1080, 30, i, first=first)])

    def test_grid(self):
        for width, height in SCREENS:
            for count, selected in ((1, 0), (7, 6), (60, 31)):
                page = {"kind": "grid", "thumbs": [""] * count, "selected": selected, "cols": 4, "rows": 3,
                        "hints": GRID_HINTS}
                state = {"title": "", "items": [], "selected": 0, "page": page}
                _first, cells = grid_cells(width, height, count, selected, 4, 3)
                self.assertIn(selected, [n for n, _c in cells])
                for n, (x, y, w, h) in cells:
                    self.assertEqual(self.painter.spot(state, width, height, x + w / 2, y + h / 2),
                                     Spot(mouse.ITEM, n, "ok"))
        self.assertEqual(grid_cells(1920, 1080, 60, 31, 4, 3)[0], 6)
        self.assertEqual([grid_cells(1920, 1080, 60, i, 4, 3, first=6)[0] for i in (24, 31, 35, 36)], [6, 6, 6, 7])

    def test_empty_grid_and_other_pages(self):
        for page in ({"kind": "grid", "thumbs": [], "selected": 0}, {"kind": "text", "heading": "А", "paras": []}):
            state = {"title": "", "items": [], "selected": 0, "page": page}
            sides = [self.painter.spot(state, 1280, 720, x, 300).press for x in (100, 500, 1200)]
            self.assertEqual(sides, ["left", "right", "right"])
        self.assertEqual(self.painter.spot({"intro": True, "items": []}, 1280, 720, 5, 5).kind, mouse.EMPTY)

    def test_player_buttons_and_track(self):
        self.painter.player = view = player_view.PlayerView(self.painter, player_view.Path("нет такой папки"))
        width, height, s = 1920, 1080, 1.5
        state = self.state(3, player=True, hints=TRACK_HINTS)
        x = view._card_x(width, s)
        track = lambda part: self.painter.spot(state, width, height, x + 380 * s * part, 492 * s)  # noqa: E731
        self.assertEqual(track(0.5).kind, mouse.EMPTY)                       # ничего не играет — карточки нет
        view.k = 1.0
        self.assertEqual((track(0.25).kind, round(track(0.25).part, 2)), (mouse.SEEK, 0.25))
        self.assertEqual((track(-0.02).kind, track(1.02).kind), (mouse.EMPTY, mouse.EMPTY))
        for keys in (False, True):
            self.painter.keys = keys
            presses = {self.painter.spot(state, width, height, x + dx, 566 * s).press for dx in range(0, 420, 5)}
            self.assertLessEqual({"select", "l2"}, presses)
        view.on = True                                                      # на весь экран: карточки тоже нет
        self.assertEqual(track(0.25).kind, mouse.EMPTY)


class Bench:
    """Настоящее окно меню (без Windows под ним) и мышь: шаги выполняются по одному, между опросами."""

    SIZE = 1280, 720

    def __init__(self, test, pads=True):
        gdip.startup()
        for name in ("PostMessageW", "SetCursor", "SetTimer", "KillTimer"):
            patch = mock.patch.object(splash.user32, name)
            patch.start()
            test.addCleanup(patch.stop)
        self.window = window = Splash(None)
        window.hwnd, window._visible, window._size, window._blocking = 1, True, self.SIZE, True
        window.mouse._clock = lambda: time.monotonic() + 10            # щелчки — намного позже открытия экрана
        window.set_status(lambda: {"time": "", "pads": [(1, None)] if pads else []})
        self.told, self.keys = [], set()
        window.play = self.told.append
        self.steps = iter(())

    def sleep(self, _seconds):
        self.keys = set()
        step = next(self.steps, self.right)
        for one in step if isinstance(step, tuple) else (step,):
            one()

    def keyboard(self, vk):
        return vk in self.keys

    def message(self, msg, x=0, y=0, high=0):
        lparam = (round(y) & 0xFFFF) << 16 | round(x) & 0xFFFF
        self.window._window_proc(1, msg, (high & 0xFFFF) << 16, lparam)

    # --- шаги ---

    def wait(self):
        pass

    def at(self, x, y):
        return lambda: self.message(splash.WM_MOUSEMOVE, x, y)

    def click(self, x, y):
        def do():
            self.message(splash.WM_MOUSEMOVE, x, y)
            self.message(splash.WM_LBUTTONDOWN, x, y)
            self.message(splash.WM_LBUTTONUP, x, y)
        return do

    def right(self):
        self.message(splash.WM_RBUTTONDOWN, 5, 5)
        self.message(splash.WM_RBUTTONUP, 5, 5)

    def wheel(self, delta):
        return lambda: self.message(splash.WM_MOUSEWHEEL, high=delta)

    def key(self, vk):
        return lambda: self.keys.add(vk)

    def row(self, i, dx=0.5):
        """Где сейчас на экране пункт i: шаг, который щёлкает по нему, узнаёт это в последний момент."""
        def do():
            left, top, right, bottom = dict(self.window._painter._rows(*self.SIZE, self.window._state))[i]
            self.click(left + (right - left) * dx, (top + bottom) / 2)()
        return do

    def hint(self, kind):
        def do():
            painter, s = self.window._painter, scale(*self.SIZE)
            image = gdip.Image.blank(4, 4)
            with gdip.Graphics.on_image(image) as g:
                boxes = painter._hint_boxes(g, *self.SIZE, s, painter._hints_of(self.window._state))
            image.close()
            one = next(one for one in boxes if one.kind == kind)
            self.click(one.word_x + 5, one.y)()
        return do

    def run(self, call, *steps, **more):
        self.steps = iter(steps)
        return call(self.window, None, keyboard=self.keyboard, sleep=self.sleep, **more)


class ScreenTests(unittest.TestCase):
    def setUp(self):
        self.bench = self.make()

    def make(self, **more):
        return Bench(self, **more)

    def choose(self, items, *steps, **more):
        return self.bench.run(lambda *a, **k: picker.choose(*a[:2], more.pop("title", "Меню"), items, **k), *steps,
                              hide=False, cursor_pos=lambda: self.bench.window.mouse.at, **more)

    # --- списки ---

    def test_click_opens_the_row_under_the_cursor(self):
        for i in range(6):
            self.assertEqual(self.choose(list("абвгде"), self.bench.row(i), *[self.bench.wait] * 4), i)

    def test_hover_moves_the_frame_and_shows_keys(self):
        seen, painter = [], self.bench.window._painter
        look = lambda: seen.append((self.bench.window._state["selected"], painter.keys))  # noqa: E731
        left, top, right, bottom = dict(menu_rows(1280, 720, 5, 0))[3]
        steps = (look, self.bench.at((left + right) / 2, (top + bottom) / 2), look, self.bench.key(picker.VK_UP), look,
                 self.bench.wait, look)
        self.assertIsNone(self.choose(list("абвгд"), *steps))
        self.assertEqual(seen, [(0, False), (3, True), (2, True), (2, True)])
        self.assertEqual(self.bench.told, ["open", "move", "move", "back"])

    def test_right_button_and_hint_go_back(self):
        self.assertIsNone(self.choose(["а", "б"], self.bench.right))
        self.assertIsNone(self.choose(["а", "б"], self.bench.hint("circle"), *[self.bench.wait] * 3, self.bench.row(1),
                                      *[self.bench.wait] * 3))
        self.assertEqual(self.choose(["а", "б"], self.bench.hint("cross"), *[self.bench.wait] * 3), 0)

    def test_wheel_stops_at_the_ends(self):
        chosen = self.choose(list("абвгдежз"), self.bench.wheel(-360), self.bench.wait, self.bench.key(picker.VK_RETURN))
        self.assertEqual(chosen, 3)
        chosen = self.choose(list("абвгдежз"), self.bench.wheel(-1200), self.bench.wait, self.bench.key(picker.VK_RETURN))
        self.assertEqual(chosen, 7)
        chosen = self.choose(list("абвгдежз"), self.bench.wheel(1200), self.bench.wait, self.bench.key(picker.VK_RETURN))
        self.assertEqual(chosen, 0)

    def test_long_list_does_not_run_away(self):
        items = [str(i) for i in range(30)]
        firsts = []

        def look():
            firsts.append(self.bench.window._painter._rows(1280, 720, self.bench.window._state)[0][0])
        left, _top, right, bottom = menu_rows(1280, 720, 30, 10)[-1][1]
        spots = [self.bench.at((left + right) / 2 + i, bottom - 5) for i in range(3)]
        steps = [step for spot in spots for step in (spot, look)] + [self.bench.key(picker.VK_DOWN), look]
        self.assertIsNone(self.choose(items, *steps, start=10))
        self.assertEqual(firsts, [8, 8, 8, 11])     # навели на нижний пункт (12) — список стоит; стрелка — снова едет

    def test_settings(self):
        asked, items = [], ["Громкость:  ‹ 40 % ›", "Экран:  ‹ весь ›", "О консоли"]

        def adjust(index, direction):
            asked.append((index, direction))
            return items if index < 2 else None
        font = lambda text: self.measure(text)  # noqa: E731
        left = dict(menu_rows(1280, 720, 3, 0))[0][0] + 30
        steps = []
        for x in (left + font("Громкость:  ‹") - 4, left + font("Громкость:  ‹ 40 % ›") - 4, left + 40):
            top, bottom = dict(menu_rows(1280, 720, 3, 0))[0][1::2]
            steps += [self.bench.click(x, (top + bottom) / 2), self.bench.wait, self.bench.wait]
        result = self.choose(items, *steps, self.bench.row(2), *[self.bench.wait] * 4, adjust=adjust)
        self.assertEqual(asked, [(0, -1), (0, 1), (0, 0), (2, 0)])
        self.assertEqual(result, 2)

    def measure(self, text):
        image = gdip.Image.blank(4, 4)
        try:
            with gdip.Graphics.on_image(image) as g:
                return g.measure(text, g.font(splash.LIGHT, 40))
        finally:
            image.close()

    def test_click_on_a_dead_row_does_nothing(self):
        rows = [[("назад", "circle"), ("обнулить", "triangle")], [("назад", "circle"), ("открыть", "cross")]]
        wait = [self.bench.wait] * 3
        self.assertIsNone(self.choose(["а", "б"], self.bench.row(0), *wait, triangle=True, cross=True, item_hints=rows))
        self.assertEqual(self.choose(["а", "б"], self.bench.hint("triangle"), *wait, triangle=True, cross=True,
                                     item_hints=rows), picker.TRIANGLE)

    def test_screensaver_wakes_and_the_click_is_not_a_choice(self):
        now = [0.0]

        def later():
            now[0] += picker.IDLE + 1
        seen = []
        steps = (later, self.bench.wait, lambda: seen.append(self.bench.window.screensaver_on), self.bench.row(1),
                 self.bench.wait, lambda: seen.append(self.bench.window.screensaver_on), *[self.bench.wait] * 3)
        self.assertIsNone(self.choose(["а", "б"], *steps, clock=lambda: now[0]))
        self.assertEqual(seen, [True, False])
        self.assertEqual(self.bench.window._state["selected"], 0)

    # --- книжки, снимки, живые страницы ---

    def test_book(self):
        pages = [{"kind": "text", "heading": str(i), "cont": False, "paras": [], "images": []} for i in range(4)]
        seen, bench = [], self.bench
        look = lambda: seen.append(bench.window._state["pos"])  # noqa: E731
        wait = (bench.wait, bench.wait, look)
        steps = (bench.click(900, 300), *wait, bench.click(500, 300), *wait, bench.click(100, 300), *wait,
                 bench.wheel(-120), *wait, bench.hint("lr"), *wait)
        self.assertIsNone(bench.run(lambda s, x, **k: picker.read(s, x, pages, **k), *steps))
        self.assertEqual(seen, ["2 / 4", "3 / 4", "2 / 4", "3 / 4", "4 / 4"])

    def test_message_closes_with_a_click(self):
        page = {"kind": "text", "heading": "Игра не запустилась", "cont": False, "paras": [], "images": []}
        asked = []
        bench = self.bench
        bench.run(lambda s, x, **k: picker.read(s, x, [page], ok_closes=True, **k), bench.click(900, 300), bench.wait,
                  bench.wait, lambda: asked.append("ещё открыто"), bench.right)
        self.assertEqual(asked, [])

    def test_grid(self):
        shown, bench = [], self.bench

        def show(i, still=False):
            shown.append((i, still))
            page = {"kind": "grid", "thumbs": [""] * 40, "selected": i, "cols": 4, "rows": 3, "hints": GRID_HINTS,
                    "still": still}
            (bench.window.show_page if len(shown) == 1 else bench.window.update_page)(page, "")

        def cell(n):
            def do():
                page = bench.window._state["page"]
                x, y, w, h = dict(bench.window._painter._cells(*bench.SIZE, page)[1])[n]
                bench.click(x + w / 2, y + h / 2)()
            return do
        call = lambda s, x, **k: picker.grid(s, x, 40, 4, show, start=17, **k)  # noqa: E731
        self.assertEqual(bench.run(call, bench.wheel(-120), bench.wait, cell(26), *[bench.wait] * 4), ("ok", 26))
        self.assertEqual(shown, [(17, False), (21, False), (26, True)])      # 26 — в нижнем ряду, сетка не сдвинулась
        self.assertEqual(bench.window._painter._cells(*bench.SIZE, bench.window._state["page"])[0], 4)
        self.assertEqual(bench.run(call, bench.hint("triangle"), *[bench.wait] * 3), ("triangle", 17))
        shown.clear()
        bench.run(call, bench.wheel(-1200), bench.wheel(1200))
        self.assertEqual(shown, [(17, False), (37, False), (1, False)])

    def test_live_page(self):
        got, bench = [], self.bench
        page = {"kind": "scene", "scene": mock.Mock(failed=False), "hints": [("выйти", "circle"), ("дальше", "cross"),
                                                                             ("пропустить", "triangle")]}

        def tick(action, held):
            if action or held:
                got.append((action, sorted(held)))
            return action == "back"
        steps = (bench.click(600, 300), bench.wait, bench.wait, bench.hint("triangle"), bench.wait, bench.wait,
                 bench.wheel(-120), bench.wait, bench.wait)
        bench.run(lambda s, x, **k: picker.live(s, x, page, tick, **k), *steps)
        self.assertEqual(got, [("ok", ["mouse", "ok"]), ("triangle", ["mouse", "triangle"]), ("move", ["down", "mouse"]),
                               ("back", ["back", "mouse"])])

    def test_cards_of_the_tank_game(self):
        bench, seen = self.bench, []
        scene = tanks.TanksScene(tanks.Game(0))
        image = splash.DibImage(*bench.SIZE)
        self.addCleanup(image.close)

        def frame():
            with gdip.Graphics(image.dc) as g:
                bench.window._painter._scene(g, *bench.SIZE, scale(*bench.SIZE), scene, 1.0, 1 / 60, 1.0)

        def look():
            frame()
            seen.append((scene.game.state, scene.game.mode, scene.typing))

        def on(side, step):
            def do():
                middle, top, unit = scene._place
                step(middle + side * 158 * unit, top + 60 * unit)()
            return do
        steps = [frame, look]
        for side, step in ((1, bench.at), (-1, bench.at), (1, bench.at), (0, bench.at), (-1, bench.click)):
            steps += [on(side, step), bench.wait, bench.wait, look]
        bench.run(lambda s, x, **k: tanks.play(s, x, lambda *a: picker.live(*a, **k), keyboard=k["keyboard"], scene=scene),
                  *steps, picker._cancel.set)
        self.assertFalse(scene.failed)
        self.assertEqual(seen, [(tanks.MENU, tanks.TEAM, False), (tanks.MENU, tanks.DUEL, True), (tanks.MENU, tanks.TEAM, True),
                                (tanks.MENU, tanks.DUEL, True), (tanks.MENU, tanks.DUEL, True),   # между карточками — прежняя
                                (tanks.STAGE, tanks.TEAM, True)])

    def test_intro_stops_with_any_button(self):
        for step in (self.bench.click(600, 300), self.bench.right):
            told = []
            bench = self.bench
            bench.window.mouse.moved(300, 300)
            bench.window.mouse.moved(400, 300)
            bench.run(lambda s, x, **k: picker.watch(s, x, lambda then: True, **k), step, bench.wait,
                      lambda: told.append("ещё идёт"), bench.wait)
            self.assertEqual(told, [])

    # --- плеер ---

    def player(self, *steps, clock=None):
        class Music:
            playing, paused, log = True, False, []

            def __getattr__(self, name):
                return lambda *args: self.log.append((name, *args))
        music, bench = Music(), self.bench
        music.log = []
        painter = bench.window._painter
        painter.player = player_view.PlayerView(painter, player_view.Path("нет такой папки"))
        painter.player.k = 1.0
        bench.steps = iter(steps)
        result = picker._player_menu(bench.window, None, music, "Музыка", lambda: [str(i) for i in range(30)], 10, TRACK_HINTS,
                                     bench.keyboard, bench.sleep, **({"clock": clock} if clock else {}))
        return result, music.log

    def test_player_track_and_modes(self):
        bench, x = self.bench, 760 + (1280 - 80 - 760) / 2 - 160
        wait = [bench.wait] * 2
        steps = [bench.click(x + 95, 492), *wait, bench.click(x + 10, 566), *wait, bench.hint("square"), *wait]
        result, log = self.player(*steps)
        self.assertIsNone(result)
        self.assertEqual([(name, *[round(a, 2) for a in args]) for name, *args in log],
                         [("seek_to", 0.25), ("toggle_shuffle",), ("toggle_pause",)])

    def test_player_list_stays_after_a_click(self):
        self.assertEqual(self.player(self.bench.row(12), *[self.bench.wait] * 4)[0], ("ok", 12))
        firsts = []
        look = lambda: firsts.append(self.bench.window._painter._rows(1280, 720, self.bench.window._state)[0][0])  # noqa
        self.bench.window._state["selected"] = 12
        self.player(look)       # тот же экран открывается снова (после ✕): список там же
        self.assertEqual(firsts, [8])

    def test_full_screen_player_ignores_a_nudge(self):
        now, bench, views = [0.0], self.bench, []
        bench.window.player_view = lambda on: views.append(on) or True

        def later():
            now[0] += picker.VIEW_AFTER + 1
        steps = [bench.at(400, 300), later, bench.wait, bench.at(403, 300), bench.wait, lambda: views.append("всё ещё"),
                 bench.at(440, 330), bench.wait, bench.wait, lambda: views.append("список")]
        self.assertIsNone(self.player(*steps, clock=lambda: now[0])[0])
        self.assertEqual(views, [True, "всё ещё", False, "список", False])

    # --- подсказки и курсор ---

    def test_hints_follow_the_device(self):
        for pads, first in ((True, False), (False, True)):
            window = self.make(pads=pads).window
            window._visible = False
            window.show_menu("Меню", ["а"], 0)
            self.assertEqual(window._painter.keys, first)      # меню открылось: нет геймпада — сразу клавиши
            window._visible = True
            window._painter.keys = not first
            window.show_menu("Меню", ["а"], 0)
            self.assertEqual(window._painter.keys, not first)  # уже открыто — как у прежнего экрана

    def test_gamepad_hides_the_cursor_and_returns_its_icons(self):
        class Pad:
            now = 0

            def buttons(self, index):
                return self.now if index == 0 else None

            def stick_y(self, _index):
                return 0
        pad, bench = Pad(), self.bench
        hands = picker.Controls(bench.window, pad, nothing)
        bench.at(300, 300)()
        hands.mouse(0)
        self.assertTrue(bench.window._painter.keys and bench.window._cursor_wanted())
        pad.now = picker.DPAD_DOWN
        self.assertEqual(hands.held(), {"down"})
        self.assertFalse(bench.window._painter.keys or bench.window._cursor_wanted())
        splash.user32.PostMessageW.assert_called_with(1, splash.WM_SPLASH_CURSOR, 0, 0)

    def test_cursor_only_over_an_open_menu(self):
        bench, window = self.bench, self.bench.window
        arrow = mock.call(window._arrow)
        self.assertNotIn(arrow, splash.user32.SetCursor.mock_calls)
        bench.at(300, 300)()
        self.assertIn(arrow, splash.user32.SetCursor.mock_calls)
        for change in ({"_saver_on": True}, {"_state": {"intro": True}}, {"_blocking": False}):
            with mock.patch.multiple(window, **change):
                self.assertFalse(window._cursor_wanted(), change)
        self.assertTrue(window._cursor_wanted())
        window._window_proc(1, splash.WM_SETCURSOR, 0, 0)
        self.assertEqual(splash.user32.SetCursor.mock_calls[-1], arrow)
        window.mouse.rest()
        window._window_proc(1, splash.WM_SETCURSOR, 0, 0)
        self.assertEqual(splash.user32.SetCursor.mock_calls[-1], mock.call(None))

    def test_window_keeps_every_click_to_itself(self):
        """Ни одно сообщение мыши не уходит дальше — иначе правая кнопка открыла бы меню рабочего стола."""
        window = self.bench.window
        with mock.patch.object(splash.user32, "DefWindowProcW") as further:
            self.assertEqual(window._window_proc(1, splash.WM_MOUSEACTIVATE, 0, 0), splash.MA_NOACTIVATE)
            for msg in range(splash.WM_MOUSEMOVE, splash.WM_XBUTTONUP + 1):
                window._window_proc(1, msg, 1 << 16, 0)
            further.assert_not_called()


if __name__ == "__main__":
    unittest.main()
