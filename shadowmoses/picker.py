"""Меню с геймпада: главное меню по кнопке RESET и выбор игры на дисках-сборниках.

Окно меню — та же заставка «кодек» (поверх всех, фокус не забирает). Управление читаем сами:
геймпады через XInput и клавиатуру через GetAsyncKeyState — так меню работает, даже если
активно какое-то другое окно. Мышь (mouse.py) приходит от самого окна меню.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from typing import Callable

from .inputblock import BLOCK
from .mouse import KEYS, LIST, PAGES, Act, Pointer

log = logging.getLogger(__name__)

DPAD_UP, DPAD_DOWN, DPAD_LEFT, DPAD_RIGHT = 0x0001, 0x0002, 0x0004, 0x0008
BUTTON_START, BUTTON_A, BUTTON_B = 0x0010, 0x1000, 0x2000  # A — это ✕ на геймпадах PlayStation, B — ○
BUTTON_X, BUTTON_Y = 0x4000, 0x8000  # X — □, Y — △
BUTTON_BACK, BUTTON_LB, BUTTON_RB = 0x0020, 0x0100, 0x0200  # SELECT, L1, R1
TRIGGER = 128                        # R2 нажат наполовину
VK_SPACE, VK_DELETE, VK_TAB, VK_M = 0x20, 0x2E, 0x09, 0x4D  # с клавиатуры: пробел — □, Delete и Tab — △, M — R2
VK_BACK = 0x08                       # Backspace — ○, как Esc
VK_Q, VK_E, VK_S, VK_R = 0x51, 0x45, 0x53, 0x52  # Q — L1, E — R1, S — SELECT, R — L2
VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN, VK_RETURN, VK_ESCAPE = 0x25, 0x26, 0x27, 0x28, 0x0D, 0x1B
STICK = 16000

HINT = "✕ / A / Enter — играть     ○ / B / Esc — назад"
ADJUST_HINT = "← / → — изменить     ○ / B / Esc — назад"


def read_controls(xinput, keyboard: Callable[[int], bool]) -> set[str]:
    """Что зажато прямо сейчас: up / down / left / right / ok / back."""
    held: set[str] = set()
    if xinput is not None:
        for index in range(4):
            buttons = xinput.buttons(index)
            if buttons is None:
                continue
            y = xinput.stick_y(index)
            x = xinput.stick_x(index) if hasattr(xinput, "stick_x") else 0
            if buttons & DPAD_LEFT or x < -STICK:
                held.add("left")
            if buttons & DPAD_RIGHT or x > STICK:
                held.add("right")
            if buttons & DPAD_UP or y > STICK:
                held.add("up")
            if buttons & DPAD_DOWN or y < -STICK:
                held.add("down")
            # START вместе с SELECT — это «RESET с геймпада»: пункт меню он не нажимает
            if buttons & BUTTON_A or (buttons & BUTTON_START and not buttons & BUTTON_BACK):
                held.add("ok")
            if buttons & BUTTON_B:
                held.add("back")
            if buttons & BUTTON_X:
                held.add("square")
            if buttons & BUTTON_Y:
                held.add("triangle")
            if hasattr(xinput, "right_trigger") and xinput.right_trigger(index) > TRIGGER:
                held.add("r2")
            if hasattr(xinput, "left_trigger") and xinput.left_trigger(index) > TRIGGER:
                held.add("l2")
            if buttons & BUTTON_LB:
                held.add("l1")
            if buttons & BUTTON_RB:
                held.add("r1")
            if buttons & BUTTON_BACK:
                held.add("select")
    for vk, name in ((VK_UP, "up"), (VK_DOWN, "down"), (VK_LEFT, "left"), (VK_RIGHT, "right"),
                     (VK_RETURN, "ok"), (VK_ESCAPE, "back"), (VK_BACK, "back"), (VK_SPACE, "square"),
                     (VK_DELETE, "triangle"), (VK_TAB, "triangle"),
                     (VK_M, "r2"), (VK_Q, "l1"), (VK_E, "r1"), (VK_S, "select"), (VK_R, "l2")):
        if keyboard(vk):
            held.add(name)
    return held


def _nobody(_vk: int) -> bool:
    return False


class Controls:
    """Геймпады, клавиатура и мышь одного открытого экрана. Следит, чем пользуются: от этого зависят подсказки внизу
    (значки кнопок геймпада или названия клавиш) и виден ли курсор."""

    def __init__(self, splash, xinput, keyboard: Callable[[int], bool], wheel: str = LIST):
        self._xinput, self._keyboard = xinput, keyboard
        self._show_keys = getattr(splash, "show_keys", None) or (lambda on: None)
        self.pointer = Pointer(splash, wheel)

    def held(self) -> set[str]:
        """Что зажато на геймпадах и клавиатуре."""
        pads, keys = read_controls(self._xinput, _nobody), read_controls(None, self._keyboard)
        if pads or keys:
            self.pointer.rest()
            self._show_keys(not pads)
        return pads | keys

    def mouse(self, selected: int | None = None) -> Act:
        """Что сделала мышь; selected — какой пункт выбран сейчас."""
        act = self.pointer.poll(selected)
        if act.stirred:
            self._show_keys(True)
        return act


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def _cursor() -> tuple[int, int]:
    pt = POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


IDLE = 120.0  # столько секунд без нажатий — и в меню включается заставка простоя


def _keyboard(vk: int) -> bool:
    if BLOCK.active:  # меню перехватывает клавиатуру — зажатые клавиши знает только перехват
        return BLOCK.is_down(vk)
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)


class Menu:
    """Состояние меню без окна и без железа — чтобы было удобно тестировать."""

    REPEAT_DELAY, REPEAT_EVERY = 0.40, 0.08  # зажатая ↑/↓ листает сама — по длинному списку треков

    def __init__(self, count: int, initial_held: set[str], clock: Callable[[], float] = time.monotonic,
                 side_repeat: tuple[float, float] | None = None):
        self.count = count
        self.selected = 0
        self._held = set(initial_held)  # то, что было зажато до открытия меню, не считается нажатием
        self._clock = clock
        self._repeat_at: float | None = None
        self._side_repeat = side_repeat  # (через сколько, как часто) повторять зажатые ←/→; None — не повторять
        self._side_at: float | None = None
        self._pointed = False

    def point(self, index: int) -> None:
        """Рамку перевела мышь (навели на пункт, крутанули колёсико): feed() скажет об этом «move»."""
        index = max(0, min(index, self.count - 1))
        if index != self.selected:
            self.selected, self._pointed = index, True

    def feed(self, held: set[str]) -> str | None:
        """Новое состояние кнопок → 'ok' / 'back' / 'move' / 'left' / 'right' / 'triangle' / 'square' / 'r2' / None."""
        pressed = held - self._held
        now = self._clock()
        arrows = held & {"up", "down"}
        if arrows & pressed:
            self._repeat_at = now + self.REPEAT_DELAY
        elif arrows and arrows <= self._held and self._repeat_at is not None and now >= self._repeat_at:
            pressed |= arrows  # держат стрелку — повторяем
            self._repeat_at = now + self.REPEAT_EVERY
        elif not arrows:
            self._repeat_at = None
        sides = held & {"left", "right"}
        if self._side_repeat is not None:
            delay, every = self._side_repeat
            if sides & pressed:
                self._side_at = now + delay
            elif sides and sides <= self._held and self._side_at is not None and now >= self._side_at:
                pressed |= sides  # держат ←/→ — перемотка ускоряется
                self._side_at = now + every
            elif not sides:
                self._side_at = None
        self._held = set(held)
        if "ok" in pressed:
            return "ok"
        if "back" in pressed:
            return "back"
        if self._pointed:
            self._pointed = False
            return "move"
        if "up" in pressed:
            self.selected = (self.selected - 1) % self.count
            return "move"
        if "down" in pressed:
            self.selected = (self.selected + 1) % self.count
            return "move"
        for name in ("left", "right", "triangle", "square", "r2", "l1", "r1", "l2", "select"):
            if name in pressed:
                return name
        return None

    def forget(self, held: set[str]) -> None:
        """То, что зажато сейчас, не считать новым нажатием (после возврата из другого экрана)."""
        self._held = set(held)
        self._pointed = False


class SecretCode:
    """Код Konami в главном меню: ↑ ↑ ↓ ↓ ← → ← → ○ ✕ (или ✕ ○) открывает тайный список. Без окна и железа."""

    ARROWS = ["up", "up", "down", "down", "left", "right", "left", "right"]

    def __init__(self, held: set[str]):
        self._held = set(held)
        self._keys: list[str] = []

    def feed(self, held: set[str]) -> str | None:
        """'open' — код набран; 'hold' — набрана почти вся последовательность и нажатие её продолжает:
        само по себе оно ничего не делает (иначе ○ закрыла бы меню, а ✕ выбрал бы пункт); None — обычное нажатие."""
        fresh, self._held = sorted(held - self._held), set(held)
        if not fresh:
            return None
        self._keys = (self._keys + fresh)[-10:]
        if self._keys[:8] == self.ARROWS and self._keys[8:] in (["back", "ok"], ["ok", "back"]):
            self._keys = []
            return "open"
        return "hold" if self._keys[-9:-1] == self.ARROWS and self._keys[-1] in ("back", "ok") else None


def wait_release(xinput, keyboard: Callable[[int], bool] = _keyboard, limit: float = 1.5,
                 sleep: Callable[[float], None] = time.sleep) -> None:
    """Подождать, пока отпустят все кнопки (не дольше limit): нажатие ✕ в меню не должно дойти до игры."""
    for _ in range(int(limit / 0.02)):
        if not read_controls(xinput, keyboard):
            return
        sleep(0.02)


CANCELLED = -1  # меню закрыли снаружи: кнопкой RESET или вставленным диском
TRIANGLE = 1000  # choose(triangle=True): нажали △ на пункте — вернётся TRIANGLE + номер пункта
SECRET = 5000    # choose(secret=True): набрали код (SecretCode)

_cancel = threading.Event()
_active = threading.Event()
_refresh = threading.Event()
_refresh_source: list = [None]  # что показать вместо пунктов открытого меню: () -> (пункты, подсказки)


def refresh_active(source) -> bool:
    """Пункты открытого меню изменились (вставили или вынули диск): перерисовать его на месте.
    source() -> (пункты, подсказки). False — меню не открыто."""
    if not _active.is_set():
        return False
    _refresh_source[0] = source
    _refresh.set()
    return True


def cancel_active() -> bool:
    """Закрыть открытое меню (из любого потока). True — меню было открыто."""
    if _active.is_set():
        _cancel.set()
        return True
    return False


def _play(splash, sound: str) -> None:
    play = getattr(splash, "play", None)
    if play is not None:
        play(sound)


PRESS_ICON = {"ok": "cross", "back": "circle", "triangle": "triangle", "square": "square", "left": "lr",
              "right": "lr", "r2": "r2", "l1": "l1r1", "r1": "l1r1"}
PRESS_HOLD = 0.12  # после ✕ меню чуть ждёт, чтобы успела пробежать заливка по рамке


def _press(splash, action: str | None) -> None:
    """Визуальный отклик на нажатие (если окно умеет): значок кнопки внизу вспыхивает."""
    kind = PRESS_ICON.get(action or "")
    press = getattr(splash, "press", None)
    if kind and press is not None:
        press(kind)


def _select(splash, index: int, still: bool) -> None:
    """Перевести рамку. still — навели мышью: длинный список остаётся на месте, иначе он уползал бы из-под курсора."""
    if still and getattr(splash, "mouse", None) is not None:
        splash.select(index, still=True)
    else:
        splash.select(index)


def _press_hold(splash) -> None:
    if getattr(splash, "press", None) is not None:
        time.sleep(PRESS_HOLD)


MENU_HINTS = [("назад", "circle"), ("выбрать", "cross")]
ADJUST_HINTS = [("назад", "circle"), ("изменить", "lr")]
MUSIC_HINT = ("музыка", "r2")


def choose(splash, xinput, title: str, items: list[str], timeout: float = 120.0,
           keyboard: Callable[[int], bool] = _keyboard, clock: Callable[[], float] = time.monotonic,
           sleep: Callable[[float], None] = time.sleep, hide: bool = True, sound: str | None = "open",
           adjust: Callable[[int, int], list[str]] | None = None,
           music: Callable[[], int | None] | None = None, busy: Callable[[], bool] = lambda: False,
           descriptions: list[str] | None = None, hints: list | None = None,
           cursor_pos: Callable[[], tuple[int, int]] = _cursor, triangle: bool = False,
           cross: bool = False, item_hints: list | None = None, covers: list | None = None,
           start: int = 0, secret: bool = False, medals: list | None = None) -> int | None:
    """Показать меню и дождаться выбора.

    Номер пункта; None — «назад» или никто ничего не выбрал; CANCELLED — меню закрыли снаружи.
    hide=False — окно не прячется (дальше откроется другое меню или заставка загрузки — без мигания);
    убрать его — забота вызывающего.
    adjust — меню настроек: ←/→ и ✕ меняют значение пункта (adjust(номер, -1 / +1 / 0 для ✕) → новые подписи),
    меню остаётся открытым до «назад».
    triangle — △ вместо ✕: ✕ ничего не делает, а △ возвращает TRIANGLE + номер пункта (обнулить в статистике).
    cross — вместе с triangle: ✕ всё же выбирает пункт (в статистике ✕ открывает снимки игры).
    item_hints — свои подсказки кнопок для каждого пункта (меняются вместе с выбором; вместо hints).
    ✕ и △, которых в подсказках пункта нет, на нём ничего не делают.
    covers — чья коробка стоит справа у каждого пункта (Splash.show_menu).
    medals — награда вместо коробки: у каждого пункта (awards.Award, получена ли), своя картинка или None.
    start — какой пункт выбран сначала; secret — ждать ещё и код (SecretCode): тогда вернётся SECRET.
    music — что открыть по R2 (плеер); после него меню возвращается. timeout отсчитывается от последнего
    нажатия, и пока busy() (например, играет музыка) меню само не закрывается.
    """
    if splash is None or not getattr(splash, "hwnd", None):
        log.info("Меню недоступно — выбираю первый пункт")
        return 0
    hands = Controls(splash, xinput, keyboard)
    menu = Menu(len(items), read_controls(xinput, keyboard))
    menu.selected = max(0, min(start, len(items) - 1))
    code = SecretCode(read_controls(xinput, keyboard)) if secret else None
    _cancel.clear()
    _refresh.clear()
    _active.set()
    extra = [MUSIC_HINT] if music else []
    hints = list(hints or (ADJUST_HINTS if adjust else MENU_HINTS)) + extra

    def hints_for(index: int) -> list:
        if item_hints and 0 <= index < len(item_hints):
            return list(item_hints[index]) + extra
        return hints

    def works(icon: str) -> bool:
        """Кнопка что-то делает на выбранном пункте. Иначе меню открывалось бы заново на каждое ✕ —
        будто бесконечно «проваливаешься» в пустую строку."""
        if item_hints and 0 <= menu.selected < len(item_hints):
            return any(kind == icon for _text, kind in item_hints[menu.selected])
        return True

    hints = hints_for(menu.selected)
    hint = ADJUST_HINT if adjust else HINT
    boxes = {"covers": covers} if covers else {}
    if medals:
        boxes["medals"] = medals
    splash.show_menu(title, items, menu.selected, hint, hints, "", False, descriptions, **boxes)
    if sound:
        _play(splash, sound)
    log.info("Меню «%s»: %s", title or "главное", ", ".join(items))
    deadline = clock() + timeout
    saver = hasattr(splash, "screensaver")  # есть заставка простоя — меню само не закрывается
    idle_since, cursor = clock(), cursor_pos() if saver else None
    idle_for = getattr(splash, "idle_for", None) if not title else None  # по главному меню гуляет кот (cat.py)
    try:
        while clock() < deadline or busy() or saver:
            if _cancel.is_set():
                log.info("Меню закрыто снаружи")
                return CANCELLED
            if idle_for is not None:
                idle_for(clock() - idle_since)
            if _refresh.is_set():
                _refresh.clear()
                source = _refresh_source[0]
                fresh, descriptions_new = source() if source else (items, descriptions)
                if fresh and fresh != items:
                    added = [i for i, text in enumerate(fresh) if text not in items]
                    current = items[menu.selected] if menu.selected < len(items) else None
                    # новый пункт (вставили диск) — рамка едет к нему; иначе остаётся на том же пункте
                    menu.selected = added[0] if added else (fresh.index(current) if current in fresh else 0)
                    items, descriptions = fresh, descriptions_new
                    menu.count = len(items)
                    log.info("Меню обновилось: %s", ", ".join(items))
                    splash.update_items(items, descriptions=descriptions)
                    splash.select(menu.selected)
                    if added:
                        _play(splash, "move")
            held = hands.held()
            step = code.feed(held) if code is not None else None
            if step is not None:
                menu.forget(held)
                deadline, idle_since = clock() + timeout, clock()
                if step == "open":
                    log.info("Набран секретный код")
                    _play(splash, "secret")
                    return SECRET
                sleep(0.04)
                continue
            before = menu.selected
            mouse = hands.mouse(menu.selected)
            if mouse.item is not None:
                menu.point(mouse.item)
            elif mouse.steps:
                menu.point(menu.selected + mouse.steps)
            action = menu.feed(held | {mouse.press} if mouse.press else held)
            dead = action in ("ok", "triangle") and not works(PRESS_ICON[action])
            if not dead:
                _press(splash, action)
            if saver:
                moved = cursor_pos()
                if action is not None or mouse.stirred or moved != cursor:
                    cursor, idle_since = moved, clock()
                    if splash.screensaver_on:
                        splash.screensaver(False)  # проснулись: это нажатие только будит меню
                        menu.selected = before
                        hands.pointer.forget()
                        sleep(0.04)
                        continue
                elif not splash.screensaver_on and clock() - idle_since > IDLE:
                    splash.screensaver(True)
            if action is not None or mouse.stirred:
                deadline = clock() + timeout
            if dead:  # на этом пункте кнопка ничего не делает
                sleep(0.04)
                continue
            if action == "r2" and music is not None:
                if idle_for is not None:
                    idle_for(None)
                if music() == CANCELLED:
                    return CANCELLED
                idle_since, deadline = clock(), clock() + timeout  # в плеере можно просидеть долго — это не простой
                splash.show_menu(title, items, menu.selected, hint, hints, "", False, descriptions, **boxes)  # обратно
                menu.forget(read_controls(xinput, keyboard))
                hands = Controls(splash, xinput, keyboard)
                continue
            if adjust is not None and action in ("ok", "left", "right"):
                new = adjust(menu.selected, {"left": -1, "right": 1, "ok": 0}[action])
                if new is None:  # пункт без значения (например, «Об этой консоли»): ✕ его открывает
                    if action == "ok":
                        log.info("Выбрано: %s", items[menu.selected])
                        _play(splash, "ok")
                        return menu.selected
                    continue
                items = new
                log.info("Настройка: %s", items[menu.selected])
                _play(splash, "move")
                splash.update_items(items)
                continue
            if triangle and action == "triangle":
                log.info("△ на пункте: %s", items[menu.selected])
                _play(splash, "ok")
                _press_hold(splash)
                return TRIANGLE + menu.selected
            if action == "ok" and (not triangle or cross):
                log.info("Выбрано: %s", items[menu.selected])
                _play(splash, "ok")
                _press_hold(splash)
                return menu.selected
            if action == "back":
                log.info("Меню закрыто без выбора")
                _play(splash, "back")
                return None
            if action == "move":
                _play(splash, "move")
                if item_hints and hasattr(splash, "update_hints"):
                    hints = hints_for(menu.selected)
                    splash.update_hints(hints)
                _select(splash, menu.selected, mouse.item is not None)
            sleep(0.04)
        log.info("Меню закрыто: никто ничего не выбрал")
        return None
    finally:
        if idle_for is not None:
            idle_for(None)
        _active.clear()
        _cancel.clear()
        _refresh.clear()
        if hide:
            splash.hide()


def watch(splash, xinput, play: Callable[[Callable[[], None]], bool], keyboard: Callable[[int], bool] = _keyboard,
          clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
          timeout: float = 30.0) -> int | None:
    """Посмотреть заставку (play(then) её запускает и зовёт then под конец); ○ или ✕ — прервать.
    None — дальше снова меню, CANCELLED — закрыли снаружи (RESET, вставили диск): окно гаснет."""
    done = threading.Event()
    hands = Controls(splash, xinput, keyboard)
    menu = Menu(1, read_controls(xinput, keyboard))
    _cancel.clear()
    _active.set()
    try:
        if not play(done.set):
            return None
        deadline = clock() + timeout
        while not done.is_set() and clock() < deadline:
            if _cancel.is_set():
                splash.hide()
                return CANCELLED
            mouse = hands.mouse()
            if menu.feed(hands.held()) in ("ok", "back") or mouse.press == "back" or mouse.side:
                return None
            sleep(0.04)
        return None
    finally:
        _active.clear()
        _cancel.clear()


def live(splash, xinput, page: dict, tick: Callable[[str | None, set[str]], bool],
         keyboard: Callable[[int], bool] = _keyboard, clock: Callable[[], float] = time.monotonic,
         sleep: Callable[[float], None] = time.sleep, timeout: float = 1800.0) -> int | None:
    """Живая страница (дух консоли, мини-игра): page["scene"] рисует себя сама, а сюда приходят кнопки.
    tick(действие, что зажато) зовётся около ста раз в секунду; True — страницу пора закрыть. Кнопку «нажала» мышь —
    среди зажатого есть ещё и "mouse".
    None — закрыли (или страница сломалась), CANCELLED — меню закрыли снаружи."""
    hands = Controls(splash, xinput, keyboard, wheel=KEYS)
    menu = Menu(1, read_controls(xinput, keyboard))
    splash.show_page(page, "")
    deadline = clock() + timeout
    _cancel.clear()
    _active.set()
    try:
        while clock() < deadline and not page["scene"].failed:
            if _cancel.is_set():
                return CANCELLED
            held, mouse = hands.held(), hands.mouse()
            if mouse.press or mouse.side:
                held |= {mouse.press or "ok", "mouse"}
            action = menu.feed(held)
            _press(splash, action)
            if action is not None or mouse.stirred:
                deadline = clock() + timeout
            if tick(action, held):
                _play(splash, "back")
                return None
            sleep(0.008)
        return None
    finally:
        _active.clear()
        _cancel.clear()


def read(splash, xinput, pages: list[dict], keyboard: Callable[[int], bool] = _keyboard,
         clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
         timeout: float = 1800.0, triangle: Callable[[int], list[dict] | int | None] | None = None,
         start: int = 0, position: list | None = None, ok_closes: bool = False) -> int | None:
    """Книжка (reader.py): ←/→ (и ✕) листают страницы, ○ — назад. None — назад, CANCELLED — закрыли снаружи.
    На страницах «Управление» (controls.py) ✕ не листает: там кнопки нажимают, чтобы увидеть, как они загорятся.
    triangle(номер страницы) — что делать по △ (удалить снимок в галерее): новый список страниц
    (пустой — книжка закрывается), None — ничего не поменялось, CANCELLED — меню закрыли.
    start — с какой страницы открыть; position — сюда (position[0]) пишется, на какой странице закрыли.
    ok_closes — одиночная страница-сообщение: ✕ её тоже закрывает."""
    if not pages:
        return None
    hands = Controls(splash, xinput, keyboard, wheel=PAGES)
    menu = Menu(1, read_controls(xinput, keyboard))
    index = max(0, min(start, len(pages) - 1))
    if position is not None:
        position[:] = [index]

    def show(direction: int) -> None:
        splash.show_page(pages[index], f"{index + 1} / {len(pages)}" if len(pages) > 1 else "", direction)

    def pad() -> bool:
        """Страница «Управление» показывает нажатые кнопки геймпада."""
        live = pages[index].get("kind") == "controls" and hasattr(splash, "show_pad") and hasattr(xinput, "everything")
        if live:
            splash.show_pad(xinput.everything())
        return live

    pad()
    show(1)
    deadline = clock() + timeout
    _cancel.clear()
    _active.set()  # книжка — тоже меню: RESET её закрывает (иначе нажатия копились бы в очереди)
    try:
        while clock() < deadline:
            if _cancel.is_set():
                return CANCELLED
            held, mouse = hands.held(), hands.mouse()
            if mouse.press or mouse.side:  # щёлкнули по странице — дальше, в левой трети — назад
                held |= {mouse.press or ("ok" if ok_closes else mouse.side)}
            action = menu.feed(held)
            _press(splash, action)
            if action is not None or mouse.stirred:
                deadline = clock() + timeout
            turn = action == "right" or (action == "ok" and pages[index].get("kind") != "controls")
            if turn and index < len(pages) - 1:
                index += 1
                _play(splash, "move")
                show(1)
            elif action == "left" and index > 0:
                index -= 1
                _play(splash, "move")
                show(-1)
            elif action == "back" or (action == "ok" and ok_closes):
                _play(splash, "back")
                return None
            elif action == "triangle" and triangle is not None:
                _play(splash, "ok")
                fresh = triangle(index)
                _active.set()  # вопрос «Удалить?» — отдельное меню, оно сняло этот флаг
                if fresh == CANCELLED:
                    return CANCELLED
                if fresh is not None:
                    if not fresh:
                        return None
                    pages = fresh
                    index = min(index, len(pages) - 1)
                    if position is not None:
                        position[:] = [index]
                menu.forget(read_controls(xinput, keyboard))
                hands = Controls(splash, xinput, keyboard, wheel=PAGES)
                show(1)
            if position is not None:
                position[:] = [index]
            sleep(0.016 if pad() else 0.04)
        return None
    finally:
        _active.clear()
        _cancel.clear()


def grid(splash, xinput, count: int, cols: int, show: Callable[[int], None], start: int = 0,
         keyboard: Callable[[int], bool] = _keyboard, clock: Callable[[], float] = time.monotonic,
         sleep: Callable[[float], None] = time.sleep, timeout: float = 1800.0):
    """Сетка превью (снимки экрана): стрелки ходят по сетке, show(номер) рисует её с выбранным.
    show(номер, True) — на снимок навели мышью: сетка при этом не прокручивается.
    → ("ok" | "square" | "triangle", номер) — что нажали и на чём; None — ○ назад; CANCELLED — закрыли снаружи.
    Пустая сетка (count = 0) тоже показывается (show(0) рисует «пока пусто») — из неё только назад."""
    # Menu листает ↑/↓ на ±1 по кругу; чтобы направление читалось однозначно, держим его «посередине»
    middle = 1 << 20
    hands = Controls(splash, xinput, keyboard)
    menu = Menu(2 * middle, read_controls(xinput, keyboard), side_repeat=(Menu.REPEAT_DELAY, Menu.REPEAT_EVERY))
    index = max(0, min(start, count - 1))
    show(index)
    deadline = clock() + timeout
    _cancel.clear()
    _active.set()
    try:
        while clock() < deadline:
            if _cancel.is_set():
                return CANCELLED
            menu.selected = middle
            held, mouse = hands.held(), hands.mouse(index)
            action = menu.feed(held | {mouse.press} if mouse.press else held)
            _press(splash, action)
            if action is not None or mouse.stirred:
                deadline = clock() + timeout
            moved = index
            if mouse.item is not None and action is None:
                index = max(0, min(mouse.item, count - 1))
                _play(splash, "move")
                show(index, True)
                moved = index
            elif mouse.steps and count:  # колёсико — по строкам, как ↑/↓
                rows = max(-(index // cols), min(mouse.steps, (count - 1) // cols - index // cols))
                moved = min(index + rows * cols, count - 1)
            elif action == "move":  # ↑/↓ — строка вверх/вниз
                if menu.selected > middle:
                    last_row = (count - 1) // cols
                    if index // cols < last_row:
                        moved = min(index + cols, count - 1)  # в неполную нижнюю строку — на последний снимок
                elif index - cols >= 0:
                    moved = index - cols
            elif action == "left" and index % cols > 0:
                moved = index - 1
            elif action == "right" and index % cols < cols - 1 and index + 1 < count:
                moved = index + 1
            elif action in ("ok", "square", "triangle") and count > 0:
                _play(splash, "ok")
                return action, index
            elif action == "back":
                _play(splash, "back")
                return None
            if moved != index:
                index = moved
                _play(splash, "move")
                show(index)
            sleep(0.04)
        return None
    finally:
        _active.clear()
        _cancel.clear()


ALBUM_HINTS = [("закрыть", "circle"), ("пауза", "square"), ("открыть", "cross"), ("трек", "l1r1"),
               ("± 10 с", "lr")]
TRACK_HINTS = [("назад", "circle"), ("пауза", "square"), ("в очередь", "triangle"), ("играть", "cross"),
               ("трек", "l1r1"), ("± 10 с", "lr")]
QUEUE_HINTS = [("назад", "circle"), ("пауза", "square"), ("убрать", "triangle"), ("играть", "cross"),
               ("трек", "l1r1"), ("± 10 с", "lr")]
EMPTY_MUSIC = "Положите музыку в папку Music на диске"
EMPTY_QUEUE = "Пусто: в альбоме △ добавляет трек"
QUEUE_TITLE = "Моя очередь"
CLOSE = "close"
SEEK_STEP = 10.0           # ←/→ в плеере: перемотка на 10 с
SEEK_REPEAT = (2.0, 0.2)   # зажатая ←/→: через 2 с — быстрая перемотка, 5 раз в секунду
VIEW_AFTER = 10.0          # музыка играет, а кнопки не трогают — плеер раскрывается на весь экран
VIEW_LEAVE = ("move", "ok", "triangle", "back")  # эти кнопки на весь экран только возвращают список


def player(splash, xinput, music, keyboard: Callable[[int], bool] = _keyboard,
           sleep: Callable[[float], None] = time.sleep) -> int | None:
    """Плеер (music.Music) поверх меню. Первый экран — «Моя очередь» (до 10 треков, как в Death Stranding)
    и альбомы; в альбоме — треки: ↑/↓ — выбор, ✕ — играть, △ — в очередь / из очереди, □ — пауза,
    ○ — назад, R2 — закрыть плеер. None — плеер закрыли, CANCELLED — меню закрыли снаружи."""
    from .music import QUEUE_MAX
    music.rescan()
    _play(splash, "open")
    albums = music.albums()
    if not albums:
        result = _tracks(splash, xinput, music, "Музыка", lambda: [], TRACK_HINTS, keyboard, sleep)
        return CANCELLED if result == CANCELLED else None
    playing_album = next((k for k, (_n, idx) in enumerate(albums) if music.current in idx), None)
    selected = 0 if playing_album is None else playing_album + 1

    def labels() -> list[str]:
        return [f"{QUEUE_TITLE}  · {len(music.queue_indices())} из {QUEUE_MAX}"] + \
               [f"{name}  · {len(idx)}" for name, idx in albums]

    while True:
        result = _player_menu(splash, xinput, music, "Музыка", labels, selected, ALBUM_HINTS, keyboard, sleep)
        if result in (None, CLOSE, CANCELLED):
            return CANCELLED if result == CANCELLED else None
        action, selected = result
        if action != "ok":
            continue
        if selected == 0:
            result = _tracks(splash, xinput, music, QUEUE_TITLE, music.queue_indices, QUEUE_HINTS, keyboard, sleep,
                             empty=EMPTY_QUEUE)
        else:
            name, indices = albums[selected - 1]
            result = _tracks(splash, xinput, music, name, lambda idx=indices: idx, TRACK_HINTS, keyboard, sleep)
        if result in (CLOSE, CANCELLED):
            return CANCELLED if result == CANCELLED else None
        _play(splash, "back")  # обратно к альбомам


def _tracks(splash, xinput, music, title, indices, hints, keyboard, sleep, empty: str = EMPTY_MUSIC):
    """Список треков (indices() — номера, список может меняться: очередь).
    None — назад, CLOSE — закрыть плеер, CANCELLED — меню закрыли снаружи."""
    titles = music.titles()

    def labels() -> list[str]:
        out = []
        for i in indices():
            marks = []
            place = music.queue_position(i)
            if place is not None and title != QUEUE_TITLE:
                marks.append(f"в очереди {place}")
            if i == music.current:
                marks.append("играет" if music.playing else "пауза" if music.paused else "")
            text = "  · ".join([titles[i]] + [m for m in marks if m])
            out.append(text)
        return out or [empty]

    current = indices()
    selected = current.index(music.current) if music.current in current else 0
    while True:
        result = _player_menu(splash, xinput, music, title, labels, selected, hints, keyboard, sleep)
        if result is None or result in (CLOSE, CANCELLED):
            return result
        action, selected = result
        current = indices()
        if not current:
            continue
        track = current[min(selected, len(current) - 1)]
        if action == "ok":
            music.play(track)
        elif action == "triangle":
            if music.toggle_queue(track):
                _play(splash, "move")
            else:
                _play(splash, "back")  # очередь полная
            if title == QUEUE_TITLE:
                selected = min(selected, max(0, len(indices()) - 1))


def _player_menu(splash, xinput, music, title, labels, selected, hints, keyboard, sleep,
                 clock: Callable[[], float] = time.monotonic):
    """Один экран плеера. Возвращает (действие, пункт) для ✕ и △; None — ○, CLOSE — R2, CANCELLED.
    Экран показывается заново, только если он сменился: после ✕ / △ подписи обновляются на месте.
    Музыка играет, а кнопки VIEW_AFTER секунд не трогают — список сменяет «Сейчас играет» на весь экран:
    пауза, трек и перемотка работают и там, остальные кнопки первым нажатием возвращают список."""
    view = getattr(splash, "player_view", None) or (lambda on: False)
    try:
        return _player_loop(splash, xinput, music, title, labels, selected, hints, keyboard, sleep, clock, view)
    finally:
        view(False)


def _player_loop(splash, xinput, music, title, labels, selected, hints, keyboard, sleep, clock, view):
    items = labels()
    hands = Controls(splash, xinput, keyboard)
    menu = Menu(len(items), read_controls(xinput, keyboard), side_repeat=SEEK_REPEAT)
    menu.selected = min(selected, len(items) - 1)
    state = getattr(splash, "_state", None) or {}
    if state.get("title") != title or not state.get("player"):
        splash.show_menu(title, items, menu.selected, "", hints, "", True)
    else:
        splash.update_items(items)  # тот же экран: подписи могли смениться (заиграл выбранный трек)
        _select(splash, menu.selected, True)
    touched, wide = clock(), False
    while True:
        if _cancel.is_set():
            return CANCELLED
        before = menu.selected
        held, mouse = hands.held(), hands.mouse(menu.selected)
        if mouse.item is not None or mouse.steps:
            menu.point(menu.selected + mouse.steps if mouse.item is None else mouse.item)
        action = menu.feed(held | {mouse.press} if mouse.press else held)
        if action is not None or mouse.stirred:
            touched = clock()
            if wide and (action in VIEW_LEAVE or mouse.stirred):
                menu.selected, wide = before, False
                view(False)
                hands.pointer.forget()
                sleep(0.04)
                continue
        elif not wide and music.playing and clock() - touched > VIEW_AFTER:
            wide = bool(view(True))
            touched = clock()
            hands.pointer.rest()  # список вернёт заметное движение мыши, а не толчок по столу
        _press(splash, action)
        if action == "back":
            _play(splash, "back")
            return None
        if action == "r2":
            _play(splash, "back")
            return CLOSE
        if action == "move":
            _play(splash, "move")
            _select(splash, menu.selected, mouse.item is not None)
        elif mouse.seek is not None:
            music.seek_to(mouse.seek)
        elif action == "square":
            music.toggle_pause()
        elif action in ("left", "right"):
            music.seek(SEEK_STEP if action == "right" else -SEEK_STEP)  # без звука: при удержании их много
        elif action == "r1":
            _play(splash, "move")
            music.next()
        elif action == "l1":
            _play(splash, "move")
            music.previous()
        elif action == "select":
            _play(splash, "move")
            music.toggle_shuffle()
        elif action == "l2":
            _play(splash, "move")
            music.toggle_repeat()
        elif action in ("ok", "triangle"):
            if action == "ok":
                _play(splash, "ok")
            return action, menu.selected
        fresh = labels()
        if fresh != items:  # трек сменился сам или после нажатия
            items = fresh
            menu.count = len(items)
            if menu.selected >= menu.count:
                menu.selected = menu.count - 1
                splash.select(menu.selected)
            splash.update_items(items)
        sleep(0.04)
