"""Меню с геймпада: главное меню по кнопке RESET и выбор игры на дисках-сборниках.

Окно меню — та же заставка «кодек» (поверх всех, фокус не забирает). Управление читаем сами:
геймпады через XInput и клавиатуру через GetAsyncKeyState — так меню работает, даже если
активно какое-то другое окно.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from typing import Callable

log = logging.getLogger(__name__)

DPAD_UP, DPAD_DOWN, DPAD_LEFT, DPAD_RIGHT = 0x0001, 0x0002, 0x0004, 0x0008
BUTTON_START, BUTTON_A, BUTTON_B = 0x0010, 0x1000, 0x2000  # A — это ✕ на геймпадах PlayStation, B — ○
BUTTON_X, BUTTON_Y = 0x4000, 0x8000  # X — □, Y — △
TRIGGER = 128                        # R2 нажат наполовину
VK_SPACE, VK_BACK, VK_M = 0x20, 0x08, 0x4D  # с клавиатуры: пробел — □, Backspace — △, M — R2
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
            if buttons & (BUTTON_A | BUTTON_START):
                held.add("ok")
            if buttons & BUTTON_B:
                held.add("back")
            if buttons & BUTTON_X:
                held.add("square")
            if buttons & BUTTON_Y:
                held.add("triangle")
            if hasattr(xinput, "right_trigger") and xinput.right_trigger(index) > TRIGGER:
                held.add("r2")
    for vk, name in ((VK_UP, "up"), (VK_DOWN, "down"), (VK_LEFT, "left"), (VK_RIGHT, "right"),
                     (VK_RETURN, "ok"), (VK_ESCAPE, "back"), (VK_SPACE, "square"), (VK_BACK, "triangle"),
                     (VK_M, "r2")):
        if keyboard(vk):
            held.add(name)
    return held


def _keyboard(vk: int) -> bool:
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)


class Menu:
    """Состояние меню без окна и без железа — чтобы было удобно тестировать."""

    REPEAT_DELAY, REPEAT_EVERY = 0.40, 0.08  # зажатая ↑/↓ листает сама — по длинному списку треков

    def __init__(self, count: int, initial_held: set[str], clock: Callable[[], float] = time.monotonic):
        self.count = count
        self.selected = 0
        self._held = set(initial_held)  # то, что было зажато до открытия меню, не считается нажатием
        self._clock = clock
        self._repeat_at: float | None = None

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
        self._held = set(held)
        if "ok" in pressed:
            return "ok"
        if "back" in pressed:
            return "back"
        if "up" in pressed:
            self.selected = (self.selected - 1) % self.count
            return "move"
        if "down" in pressed:
            self.selected = (self.selected + 1) % self.count
            return "move"
        for name in ("left", "right", "triangle", "square", "r2"):
            if name in pressed:
                return name
        return None

    def forget(self, held: set[str]) -> None:
        """То, что зажато сейчас, не считать новым нажатием (после возврата из другого экрана)."""
        self._held = set(held)


CANCELLED = -1  # меню закрыли снаружи: кнопкой RESET или вставленным диском

_cancel = threading.Event()
_active = threading.Event()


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


MENU_HINTS = [("назад", "circle"), ("выбрать", "cross")]
ADJUST_HINTS = [("назад", "circle"), ("изменить", "lr")]
MUSIC_HINT = ("музыка", "r2")


def choose(splash, xinput, title: str, items: list[str], timeout: float = 120.0,
           keyboard: Callable[[int], bool] = _keyboard, clock: Callable[[], float] = time.monotonic,
           sleep: Callable[[float], None] = time.sleep, hide: bool = True, sound: str | None = "open",
           adjust: Callable[[int, int], list[str]] | None = None,
           music: Callable[[], int | None] | None = None, busy: Callable[[], bool] = lambda: False) -> int | None:
    """Показать меню и дождаться выбора.

    Номер пункта; None — «назад» или никто ничего не выбрал; CANCELLED — меню закрыли снаружи.
    hide=False — окно не прячется (дальше откроется другое меню или заставка загрузки — без мигания);
    убрать его — забота вызывающего.
    adjust — меню настроек: ←/→ и ✕ меняют значение пункта (adjust(номер, -1 / +1 / 0 для ✕) → новые подписи),
    меню остаётся открытым до «назад».
    music — что открыть по R2 (плеер); после него меню возвращается. timeout отсчитывается от последнего
    нажатия, и пока busy() (например, играет музыка) меню само не закрывается.
    """
    if splash is None or not getattr(splash, "hwnd", None):
        log.info("Меню недоступно — выбираю первый пункт")
        return 0
    menu = Menu(len(items), read_controls(xinput, keyboard))
    _cancel.clear()
    _active.set()
    hints = list(ADJUST_HINTS if adjust else MENU_HINTS) + ([MUSIC_HINT] if music else [])
    hint = ADJUST_HINT if adjust else HINT
    splash.show_menu(title, items, menu.selected, hint, hints)
    if sound:
        _play(splash, sound)
    log.info("Меню «%s»: %s", title or "главное", ", ".join(items))
    deadline = clock() + timeout
    try:
        while clock() < deadline or busy():
            if _cancel.is_set():
                log.info("Меню закрыто снаружи")
                return CANCELLED
            action = menu.feed(read_controls(xinput, keyboard))
            if action is not None:
                deadline = clock() + timeout
            if action == "r2" and music is not None:
                if music() == CANCELLED:
                    return CANCELLED
                splash.show_menu(title, items, menu.selected, hint, hints)  # обратно в меню
                menu.forget(read_controls(xinput, keyboard))
                continue
            if adjust is not None and action in ("ok", "left", "right"):
                items = adjust(menu.selected, {"left": -1, "right": 1, "ok": 0}[action])
                log.info("Настройка: %s", items[menu.selected])
                _play(splash, "move")
                splash.update_items(items)
                continue
            if action == "ok":
                log.info("Выбрано: %s", items[menu.selected])
                _play(splash, "ok")
                return menu.selected
            if action == "back":
                log.info("Меню закрыто без выбора")
                _play(splash, "back")
                return None
            if action == "move":
                _play(splash, "move")
                splash.select(menu.selected)
            sleep(0.04)
        log.info("Меню закрыто: никто ничего не выбрал")
        return None
    finally:
        _active.clear()
        _cancel.clear()
        if hide:
            splash.hide()


def read(splash, xinput, pages: list[dict], keyboard: Callable[[int], bool] = _keyboard,
         clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
         timeout: float = 1800.0) -> int | None:
    """Книжка (reader.py): ←/→ (и ✕) листают страницы, ○ — назад. None — назад, CANCELLED — закрыли снаружи."""
    if not pages:
        return None
    menu = Menu(1, read_controls(xinput, keyboard))
    index = 0

    def show(direction: int) -> None:
        splash.show_page(pages[index], f"{index + 1} / {len(pages)}", direction)

    show(1)
    deadline = clock() + timeout
    while clock() < deadline:
        if _cancel.is_set():
            return CANCELLED
        action = menu.feed(read_controls(xinput, keyboard))
        if action is not None:
            deadline = clock() + timeout
        if action in ("right", "ok") and index < len(pages) - 1:
            index += 1
            _play(splash, "move")
            show(1)
        elif action == "left" and index > 0:
            index -= 1
            _play(splash, "move")
            show(-1)
        elif action == "back":
            _play(splash, "back")
            return None
        sleep(0.04)
    return None


PLAYER_HINTS = [("закрыть", "circle"), ("пауза", "square"), ("убрать / вернуть", "triangle"), ("играть", "cross")]


def player(splash, xinput, music, keyboard: Callable[[int], bool] = _keyboard,
           sleep: Callable[[float], None] = time.sleep) -> int | None:
    """Плеер (music.Music) поверх меню: ↑/↓ — трек, ✕ — играть, △ — убрать из плейлиста / вернуть,
    □ — пауза, ○ или R2 — обратно. CANCELLED — меню закрыли снаружи."""
    music.rescan()

    def labels() -> list[str]:
        out = []
        for i, name in enumerate(music.titles()):
            mark = "  · играет" if i == music.current and music.playing else \
                "  · пауза" if i == music.current and music.paused else ""
            out.append(name + ("  · убран" if not music.in_playlist(i) else mark))
        return out or ["Положите музыку в папку Music на диске"]

    items = labels()
    menu = Menu(len(items), read_controls(xinput, keyboard))
    menu.selected = music.current or 0
    splash.show_menu("Музыка", items, menu.selected, "", PLAYER_HINTS, music.label())
    _play(splash, "open")
    note = music.label()
    while True:
        if _cancel.is_set():
            return CANCELLED
        action = menu.feed(read_controls(xinput, keyboard))
        has_tracks = bool(music.tracks)
        if action in ("back", "r2"):
            _play(splash, "back")
            return None
        if action == "move":
            _play(splash, "move")
            splash.select(menu.selected)
        elif has_tracks and action == "ok":
            if not music.in_playlist(menu.selected):
                music.toggle_removed(menu.selected)  # выбрал убранный трек — значит, он снова нужен
            music.play(menu.selected)
        elif has_tracks and action == "triangle":
            _play(splash, "move")
            music.toggle_removed(menu.selected)
            if menu.selected == music.current and not music.in_playlist(menu.selected):
                music.next()  # убрали то, что играет, — сразу следующий
        elif has_tracks and action == "square":
            music.toggle_pause()
        fresh, fresh_note = labels(), music.label()
        if fresh != items or fresh_note != note:  # трек сменился сам или после нажатия
            items, note = fresh, fresh_note
            splash.update_items(items, note)
        sleep(0.04)
