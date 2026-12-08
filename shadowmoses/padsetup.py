"""Настроить гнёзда геймпадов: какое гнездо на корпусе — игрок 1, какое — игрок 2.

Запускается с SSD:  System\\python\\pythonw.exe -m shadowmoses.padsetup
(«Настроить гнёзда геймпадов.cmd»). Делать один раз после сборки корпуса: нажать кнопку на
геймпаде в левом гнезде, потом — в правом. Результат — System\\pad_sockets.json.
"""

from __future__ import annotations

import logging
from pathlib import Path

from . import winapi
from .gamepad import XInput
from .padports import Sockets, hub_of, socket_of, wait_for_press, xusb_pads
from .paths import Layout, RootNotFound, find_root

log = logging.getLogger(__name__)

PRESS_SECONDS = 20


class SetupError(Exception):
    """Понятное человеку сообщение, почему настроить не вышло."""


def ask_socket(xinput: XInput, player: int, side: str) -> tuple[str, str]:
    """Попросить нажать кнопку на геймпаде в гнезде; вернуть (хаб, путь гнезда)."""
    winapi.message_box(
        f"Игрок {player}: {side} гнездо.\n\n"
        f"Нажмите OK, а потом в течение {PRESS_SECONDS} секунд нажмите любую кнопку на геймпаде, "
        f"который воткнут в {side} гнездо."
    )
    slot = wait_for_press(xinput, PRESS_SECONDS)
    if slot is None:
        raise SetupError(f"Не дождался нажатия на геймпаде ({side} гнездо).")
    pad = next((p for p in xusb_pads() if p.slot == slot), None)
    if pad is None:
        raise SetupError("Не нашёл этот геймпад среди геймпадов Xbox 360. "
                         "Windows должна показывать его как «Контроллер Xbox 360 для Windows».")
    hub = hub_of(pad)
    where = socket_of(pad, hub) if hub else None
    if not hub or not where:
        raise SetupError("Этот геймпад воткнут не в хаб, а прямо в компьютер. Гнёзда на корпусе должны идти в хаб.")
    log.info("%s гнездо: хаб %s, путь %s (место XInput %d)", side.capitalize(), hub, where, slot)
    return hub, where


def configure(xinput: XInput, target: Path) -> Sockets:
    hub1, left = ask_socket(xinput, 1, "левое")
    hub2, right = ask_socket(xinput, 2, "правое")
    if hub1 != hub2:
        raise SetupError("Геймпады воткнуты в разные хабы — оба гнезда должны идти в хаб консоли.")
    if left == right:
        raise SetupError("Оба раза нажали на одном и том же геймпаде (или он в том же гнезде). Попробуйте ещё раз.")
    sockets = Sockets(hub=hub1, player1=left, player2=right)
    sockets.save(target)
    return sockets


def main() -> int:
    winapi.set_quiet_error_mode()
    try:
        root = find_root(start=Path(__file__))
    except RootNotFound as e:
        winapi.message_box(str(e), error=True)
        return 2
    layout = Layout(root)
    layout.logs.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=str(layout.logs / "padsetup.log"), level=logging.INFO, encoding="utf-8",
                        format="%(asctime)s %(levelname)-7s %(message)s")
    xinput = XInput.load()
    if xinput is None:
        winapi.message_box("В Windows нет XInput — геймпады не прочитать.", error=True)
        return 1
    try:
        sockets = configure(xinput, layout.pad_sockets)
    except SetupError as e:
        log.warning("%s", e)
        winapi.message_box(f"Не получилось: {e}", error=True)
        return 1
    except Exception as e:  # noqa: BLE001 — человеку нужно понятное сообщение, подробности в журнале
        log.exception("Ошибка")
        winapi.message_box(f"Не получилось: {e}", error=True)
        return 1
    winapi.message_box("Готово! Левое гнездо — игрок 1, правое — игрок 2.\n\n"
                       f"(Хаб {sockets.hub}: {sockets.player1} и {sockets.player2}.) "
                       "Действует со следующего запуска игры.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
