"""Мышь в меню консоли: навёл — рамка на пункте, щёлкнул — ✕, правая кнопка — ○, колёсико листает.

Окно меню (splash.py) отдаёт сюда движения и щелчки из своего цикла сообщений (главный поток), а открытый экран
(picker.py, другой поток) забирает их вместе с кнопками геймпада. Щелчок становится нажатием той же кнопки на один
опрос, поэтому от мыши работает всё, что умеет геймпад, — и подсказки кнопок внизу экрана тоже нажимаются.

Курсор виден, только пока мышь в деле: взяли геймпад — он исчезает, и меню снова как на консоли. Чтобы мышь
проснулась, её надо сдвинуть заметно: от толчка по столу ничего не случится.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Callable, NamedTuple

log = logging.getLogger(__name__)

WAKE = 8            # на столько точек надо сдвинуть мышь, чтобы она проснулась
REST = 3.0          # столько секунд мышь не двигают — курсор исчезает
GUARD = 0.35        # экран только что открылся — щелчки не считаются: в него попал бы второй щелчок двойного
SLIP = 24           # нажали и отпустили дальше чем в стольких точках друг от друга — это не щелчок
NOTCH = 120         # одно деление колёсика (у тачпадов оно приходит по частям)
PAGE_PAUSE = 0.25   # книжка: за один взмах колёсиком — одна страница
FAST = 4            # живая страница: столько делений колёсика запоминаем, остальные лишние

CLICK, BACK, WHEEL = "click", "back", "wheel"
ITEM, HINT, MORE, SEEK, EMPTY = "item", "hint", "more", "seek", "empty"
LIST, KEYS, PAGES = "list", "keys", "pages"   # что делает колёсико: ходит по списку, жмёт ↑/↓, листает страницы


class Event(NamedTuple):
    kind: str            # CLICK, BACK (правая кнопка или «назад» сбоку) или WHEEL
    x: int = 0
    y: int = 0
    at: float = 0.0
    steps: int = 0       # колёсико: на сколько делений, вниз — плюс


class Spot(NamedTuple):
    """Что под курсором (Splash.spot)."""

    kind: str            # ITEM — пункт списка или снимок в сетке, HINT — подсказка кнопки, MORE — стрелка «есть ещё»,
    index: int           # SEEK — бегунок плеера, EMPTY — ничего (press: "left" — левая треть экрана, иначе "right")
    press: str | None    # какую кнопку нажимает щелчок (имена — как в picker.read_controls)
    part: float = 0.0    # бегунок: в какой части трека щёлкнули, 0 … 1


class Act(NamedTuple):
    """Что сделала мышь с прошлого опроса."""

    press: str | None = None   # «нажала» кнопку
    item: int | None = None    # навели на другой пункт
    steps: int = 0             # колёсико по списку
    side: str | None = None    # щёлкнули мимо всего: "left" — в левой трети экрана, иначе "right"
    seek: float | None = None  # щёлкнули по бегунку плеера: на эту часть трека
    stirred: bool = False      # мышь вообще трогали


NOTHING = Act()


class Mouse:
    """Мышь глазами окна меню. moved / pressed / released / wheel зовёт главный поток, остальное — поток меню."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self.on_rest: Callable[[], None] = lambda: None  # курсор пора убрать (зовётся из потока меню)
        self.at = (0, 0)
        self.awake = False
        self._lay = (0, 0)          # где мышь лежала, пока спала
        self._moved_at = 0.0
        self._fresh = False         # двигали с прошлого опроса
        self._down: dict[str, tuple[int, int]] = {}
        self._turned = 0            # накопленный поворот колёсика
        self._events: deque[Event] = deque(maxlen=32)

    @property
    def visible(self) -> bool:
        return self.awake and self._clock() - self._moved_at < REST

    # --- окно меню (главный поток) ---------------------------------------------

    def place(self, x: int, y: int) -> None:
        """Окно открылось или закрылось: мышь лежит здесь и спит, всё прежнее забыто."""
        with self._lock:
            self.at = self._lay = (x, y)
            self.awake = self._fresh = False
            self._turned = 0
            self._down.clear()
            self._events.clear()

    def moved(self, x: int, y: int) -> bool:
        """True — курсор должен быть виден. Windows шлёт движение и тогда, когда мышь стоит (под ней появилось
        окно), — такое не считается."""
        with self._lock:
            if (x, y) == self.at:
                return self.visible
            self.at = (x, y)
            if not self.awake and max(abs(x - self._lay[0]), abs(y - self._lay[1])) < WAKE:
                return False
            self._stir()
            return True

    def _stir(self) -> None:
        self.awake = self._fresh = True
        self._moved_at = self._clock()

    def pressed(self, button: str, x: int, y: int) -> None:
        with self._lock:
            self._down[button] = (x, y)

    def released(self, button: str, x: int, y: int) -> bool:
        """Кнопку отпустили: это щелчок, если нажали её здесь же. True — курсор должен быть виден."""
        with self._lock:
            start = self._down.pop(button, None)
            if start is None or max(abs(x - start[0]), abs(y - start[1])) > SLIP:
                return self.visible
            if button != "left":
                self._events.append(Event(BACK, x, y, self._clock()))
                return self.visible
            if self.awake:
                self._events.append(Event(CLICK, x, y, self._clock()))
            self.at = (x, y)
            self._stir()  # спавшую мышь первый щелчок только будит: куда попадёт курсор, ещё не видно
            return True

    def wheel(self, delta: int) -> None:
        """delta — как в WM_MOUSEWHEEL: от себя (вверх) — плюс."""
        with self._lock:
            if delta * self._turned < 0:
                self._turned = 0  # крутанули в другую сторону
            self._turned += delta
            notches = int(self._turned / NOTCH)
            if not notches:
                return
            self._turned -= notches * NOTCH
            if self._events and self._events[-1].kind == WHEEL:
                last = self._events.pop()
                self._events.append(last._replace(steps=last.steps - notches))
            else:
                self._events.append(Event(WHEEL, *self.at, self._clock(), -notches))

    # --- открытый экран (поток меню) --------------------------------------------

    def forget(self) -> None:
        """Всё, что накопилось, — не для этого экрана."""
        with self._lock:
            self._events.clear()
            self._fresh = False

    def stirred(self) -> bool:
        """Двигали ли мышь с прошлого вопроса."""
        with self._lock:
            fresh, self._fresh = self._fresh, False
            return fresh

    def next(self) -> Event | None:
        with self._lock:
            return self._events.popleft() if self._events else None

    def again(self, event: Event) -> None:
        """Вернуть событие в начало очереди: доделаем в следующий опрос."""
        with self._lock:
            self._events.appendleft(event)

    def rest(self) -> None:
        """Взяли геймпад или клавиатуру: курсор исчезает, а мышь засыпает там, где лежит."""
        with self._lock:
            was, self.awake, self._fresh = self.awake, False, False
            self._lay = self.at
            if was:
                self._events.clear()
        if was:
            self.on_rest()


class Pointer:
    """Мышь на одном открытом экране: что под курсором и что значит щелчок. Нет у окна мыши (или она сломалась) —
    экран работает без неё, как раньше."""

    def __init__(self, splash, wheel: str = LIST, clock: Callable[[], float] = time.monotonic):
        self._mouse: Mouse | None = getattr(splash, "mouse", None)
        self._spot = getattr(splash, "spot", None)
        self._hover = getattr(splash, "hover", None) or (lambda index: None)
        self._wheel, self._clock = wheel, clock
        self._since = clock()
        self._pressed = False       # в прошлый опрос вернули нажатие — в этот кнопку «отпустили»
        self._paged_at = -PAGE_PAUSE
        if self._mouse is not None:
            self._mouse.forget()
            self._hover(None)

    def rest(self) -> None:
        if self._mouse is not None and self._mouse.awake:
            self._mouse.rest()
            self._hover(None)

    def forget(self) -> None:
        if self._mouse is not None:
            self._mouse.forget()

    def poll(self, selected: int | None = None) -> Act:
        """selected — какой пункт выбран сейчас: щелчок по другому сначала переводит на него рамку."""
        if self._mouse is None:
            return NOTHING
        try:
            return self._read(selected)
        except Exception:
            log.exception("Мышь: дальше меню без неё")
            self._mouse = None
            return NOTHING

    def _read(self, selected: int | None) -> Act:
        event = None if self._pressed else self._mouse.next()
        self._pressed = False
        moved = self._mouse.stirred()
        if event is None:
            if not moved:
                return NOTHING
            spot = self._spot(*self._mouse.at)
            self._hover(spot.index if spot is not None and spot.kind == HINT else None)
            other = spot is not None and spot.kind == ITEM and spot.index != selected
            return Act(item=spot.index if other else None, stirred=True)
        if event.kind == WHEEL:
            return self._turn(event)
        if event.kind == BACK:
            return self._press("back")
        if event.at < self._since + GUARD:
            return Act(stirred=True)
        spot = self._spot(event.x, event.y)
        if spot is None:
            return Act(stirred=True)
        if spot.kind == EMPTY:
            self._pressed = True
            return Act(side=spot.press, stirred=True)
        if spot.kind == SEEK:
            return Act(seek=spot.part, stirred=True)
        if spot.kind == ITEM and spot.index != selected:
            self._mouse.again(event)
            return Act(item=spot.index, stirred=True)
        return self._press(spot.press)

    def _press(self, name: str | None) -> Act:
        self._pressed = name is not None
        return Act(press=name, stirred=True)

    def _turn(self, event: Event) -> Act:
        if self._wheel == LIST:
            return Act(steps=event.steps, stirred=True)
        down = event.steps > 0
        if self._wheel == KEYS:
            left = min(abs(event.steps), FAST) - 1
            if left:
                self._mouse.again(event._replace(steps=left if down else -left))
            return self._press("down" if down else "up")
        now = self._clock()
        if now - self._paged_at < PAGE_PAUSE:
            return Act(stirred=True)
        self._paged_at = now
        return self._press("right" if down else "left")
