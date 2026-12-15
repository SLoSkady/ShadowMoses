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
    for vk, name in ((VK_UP, "up"), (VK_DOWN, "down"), (VK_LEFT, "left"), (VK_RIGHT, "right"),
                     (VK_RETURN, "ok"), (VK_ESCAPE, "back")):
        if keyboard(vk):
            held.add(name)
    return held


def _keyboard(vk: int) -> bool:
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)


class Menu:
    """Состояние меню без окна и без железа — чтобы было удобно тестировать."""

    def __init__(self, count: int, initial_held: set[str]):
        self.count = count
        self.selected = 0
        self._held = set(initial_held)  # то, что было зажато до открытия меню, не считается нажатием

    def feed(self, held: set[str]) -> str | None:
        """Новое состояние кнопок → 'ok' / 'back' / 'move' / 'left' / 'right' / None."""
        pressed = held - self._held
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
        if "left" in pressed:
            return "left"
        if "right" in pressed:
            return "right"
        return None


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


def choose(splash, xinput, title: str, items: list[str], timeout: float = 120.0,
           keyboard: Callable[[int], bool] = _keyboard, clock: Callable[[], float] = time.monotonic,
           sleep: Callable[[float], None] = time.sleep, hide: bool = True, sound: str | None = "open",
           adjust: Callable[[int, int], list[str]] | None = None) -> int | None:
    """Показать меню и дождаться выбора.

    Номер пункта; None — «назад» или никто ничего не выбрал; CANCELLED — меню закрыли снаружи.
    hide=False — окно не прячется (дальше откроется другое меню или заставка загрузки — без мигания);
    убрать его — забота вызывающего.
    adjust — меню настроек: ←/→ и ✕ меняют значение пункта (adjust(номер, -1 / +1 / 0 для ✕) → новые подписи),
    меню остаётся открытым до «назад».
    """
    if splash is None or not getattr(splash, "hwnd", None):
        log.info("Меню недоступно — выбираю первый пункт")
        return 0
    menu = Menu(len(items), read_controls(xinput, keyboard))
    _cancel.clear()
    _active.set()
    splash.show_menu(title, items, menu.selected, ADJUST_HINT if adjust else HINT)
    if sound:
        _play(splash, sound)
    log.info("Меню «%s»: %s", title or "главное", ", ".join(items))
    deadline = clock() + timeout
    try:
        while clock() < deadline:
            if _cancel.is_set():
                log.info("Меню закрыто снаружи")
                return CANCELLED
            action = menu.feed(read_controls(xinput, keyboard))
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
