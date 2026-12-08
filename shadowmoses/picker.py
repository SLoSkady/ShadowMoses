"""Меню выбора игры для дисков-сборников (God of War, Mortal Kombat, Tenchu).

Окно меню — та же заставка «кодек» (поверх всех, фокус не забирает). Управление читаем сами:
геймпады через XInput и клавиатуру через GetAsyncKeyState — так меню работает, даже если
активно какое-то другое окно.
"""

from __future__ import annotations

import ctypes
import logging
import time
from typing import Callable

log = logging.getLogger(__name__)

DPAD_UP, DPAD_DOWN = 0x0001, 0x0002
BUTTON_START, BUTTON_A, BUTTON_B = 0x0010, 0x1000, 0x2000  # A — это ✕ на геймпадах PlayStation, B — ○
VK_UP, VK_DOWN, VK_RETURN, VK_ESCAPE = 0x26, 0x28, 0x0D, 0x1B
STICK = 16000

HINT = "✕ / A / Enter — играть     ○ / B / Esc — назад"


def read_controls(xinput, keyboard: Callable[[int], bool]) -> set[str]:
    """Что зажато прямо сейчас: up / down / ok / back."""
    held: set[str] = set()
    if xinput is not None:
        for index in range(4):
            buttons = xinput.buttons(index)
            if buttons is None:
                continue
            y = xinput.stick_y(index)
            if buttons & DPAD_UP or y > STICK:
                held.add("up")
            if buttons & DPAD_DOWN or y < -STICK:
                held.add("down")
            if buttons & (BUTTON_A | BUTTON_START):
                held.add("ok")
            if buttons & BUTTON_B:
                held.add("back")
    for vk, name in ((VK_UP, "up"), (VK_DOWN, "down"), (VK_RETURN, "ok"), (VK_ESCAPE, "back")):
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
        """Новое состояние кнопок → 'ok' / 'back' / 'move' / None."""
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
        return None


def choose(splash, xinput, title: str, items: list[str], timeout: float = 120.0,
           keyboard: Callable[[int], bool] = _keyboard, clock: Callable[[], float] = time.monotonic,
           sleep: Callable[[float], None] = time.sleep) -> int | None:
    """Показать меню и дождаться выбора. Номер игры или None (назад / никто не выбрал)."""
    if splash is None or not getattr(splash, "hwnd", None):
        log.info("Меню недоступно — запускаю первую игру сборника")
        return 0
    menu = Menu(len(items), read_controls(xinput, keyboard))
    splash.show_menu(title, items, menu.selected, HINT)
    log.info("Меню сборника «%s»: %s", title, ", ".join(items))
    deadline = clock() + timeout
    try:
        while clock() < deadline:
            action = menu.feed(read_controls(xinput, keyboard))
            if action == "ok":
                log.info("Выбрано: %s", items[menu.selected])
                return menu.selected
            if action == "back":
                log.info("Меню закрыто без выбора")
                return None
            if action == "move":
                splash.select(menu.selected)
            sleep(0.04)
        log.info("Меню закрыто: никто ничего не выбрал")
        return None
    finally:
        splash.hide()
