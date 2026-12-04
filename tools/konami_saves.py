"""Положить на карту памяти Metal Gear Solid (PS1) «сохранения» других игр Konami.

В MGS1 Психо Мантис «читает» карту памяти и комментирует, в какие игры Konami вы играли.
Ему достаточно найти на карте файл с кодом игры в имени (например BASLUS-00067... —
Castlevania: Symphony of the Night). Скрипт добавляет такие файлы-«реквизит»: с правильным
заголовком и значком, чтобы их было видно в меню карты памяти, но без данных игры.

    py tools\\konami_saves.py --card "<SSD>\\Emulators\\DuckStation\\memcards\\Metal Gear Solid (USA)_1.mcd"

Перед изменением рядом сохраняется копия карты (.bak). Эмулятор в это время должен быть закрыт.
Формат карты: https://psx-spx.consoledev.net/memorycardsandpocketstation/
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

CARD_SIZE = 128 * 1024
BLOCK = 8192
FRAME = 128
BLOCKS = 15  # блок 0 — оглавление, игровые блоки 1–15

STATE_FIRST = 0x51       # блок занят, начало файла
FREE_STATES = {0xA0, 0xA1, 0xA2, 0xA3}  # свободен или удалён

# Коды игр — из таблицы внутри самой MGS1 (американская версия, на ней основан русский перевод).
GAMES = {
    "sotn": ("BASLUS-00067DRAX00", "CASTLEVANIA SYMPHONY OF THE NIGHT", (0x7C1F, 0x2D6B)),
    "suikoden": ("BASLUS-00292SUIKO1", "SUIKODEN", (0x03FF, 0x1084)),
    "silenthill": ("BASLUS-00707SILENT", "SILENT HILL", (0x4A52, 0x0C63)),
}


def checksum(frame: bytes) -> int:
    value = 0
    for b in frame[:FRAME - 1]:
        value ^= b
    return value


def with_checksum(frame: bytearray) -> bytearray:
    frame[FRAME - 1] = checksum(frame)
    return frame


def blank_card() -> bytearray:
    """Пустая отформатированная карта, как после форматирования в меню PS1."""
    card = bytearray(CARD_SIZE)
    header = bytearray(FRAME)
    header[0:2] = b"MC"
    card[0:FRAME] = with_checksum(header)
    for i in range(1, 16):
        entry = bytearray(FRAME)
        entry[0] = 0xA0
        entry[8:10] = b"\xff\xff"
        card[i * FRAME:(i + 1) * FRAME] = with_checksum(entry)
    for i in range(16, 36):
        broken = bytearray(FRAME)
        broken[0:4] = b"\xff\xff\xff\xff"
        broken[8:10] = b"\xff\xff"
        card[i * FRAME:(i + 1) * FRAME] = with_checksum(broken)
    card[63 * FRAME:64 * FRAME] = card[0:FRAME]
    return card


def entry(card: bytes, block: int) -> bytes:
    return bytes(card[block * FRAME:(block + 1) * FRAME])


def file_names(card: bytes) -> list[str]:
    names = []
    for block in range(1, BLOCKS + 1):
        e = entry(card, block)
        if e[0] == STATE_FIRST:
            names.append(e[0x0A:0x1E].split(b"\0")[0].decode("ascii", "replace"))
    return names


def free_blocks(card: bytes) -> list[int]:
    return [b for b in range(1, BLOCKS + 1) if entry(card, b)[0] in FREE_STATES]


def icon(colors: tuple[int, int]) -> tuple[bytes, bytes]:
    """Значок 16×16: рамка цвета 1, внутри ромб цвета 2 (палитра RGB555 + картинка 4 бита на точку)."""
    palette = bytearray(32)
    for index, color in ((1, colors[0]), (2, colors[1])):
        palette[index * 2:index * 2 + 2] = color.to_bytes(2, "little")
    pixels = bytearray()
    for y in range(16):
        row = []
        for x in range(16):
            border = x in (0, 15) or y in (0, 15)
            diamond = abs(x - 7.5) + abs(y - 7.5) <= 5
            row.append(1 if border or diamond else 2)
        for x in range(0, 16, 2):
            pixels.append(row[x] | (row[x + 1] << 4))
    return bytes(palette), bytes(pixels)


def save_block(title: str, colors: tuple[int, int]) -> bytes:
    data = bytearray(BLOCK)
    data[0:2] = b"SC"
    data[2] = 0x11  # значок из одного кадра
    data[3] = 1     # файл занимает 1 блок
    encoded = title.encode("ascii")[:64]
    data[4:4 + len(encoded)] = encoded
    palette, pixels = icon(colors)
    data[0x60:0x80] = palette
    data[FRAME:FRAME * 2] = pixels
    return bytes(data)


def add_save(card: bytearray, name: str, title: str, colors: tuple[int, int]) -> bool:
    """Добавить файл, если его ещё нет. False — уже есть."""
    if name in file_names(card):
        return False
    free = free_blocks(card)
    if not free:
        raise SystemExit("На карте нет свободных блоков")
    block = free[0]
    e = bytearray(FRAME)
    e[0:4] = STATE_FIRST.to_bytes(4, "little")
    e[4:8] = BLOCK.to_bytes(4, "little")
    e[8:10] = b"\xff\xff"  # следующего блока нет
    e[0x0A:0x0A + len(name)] = name.encode("ascii")
    card[block * FRAME:(block + 1) * FRAME] = with_checksum(e)
    card[block * BLOCK:(block + 1) * BLOCK] = save_block(title, colors)
    return True


def check(card: bytes) -> None:
    if len(card) != CARD_SIZE or card[0:2] != b"MC":
        raise SystemExit("Это не карта памяти PS1 (нужен файл 128 КБ, начинается с «MC»)")
    for block in range(0, 16):
        if checksum(entry(card, block)) != card[block * FRAME + FRAME - 1]:
            raise SystemExit(f"Карта повреждена: неверная контрольная сумма в записи {block}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--card", required=True, help="файл карты памяти (.mcd), создаётся, если его нет")
    parser.add_argument("--games", default=",".join(GAMES), help=f"какие игры добавить: {', '.join(GAMES)}")
    args = parser.parse_args(argv)

    path = Path(args.card)
    if path.exists():
        card = bytearray(path.read_bytes())
        check(card)
        shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        card = blank_card()
    for key in args.games.split(","):
        name, title, colors = GAMES[key.strip()]
        print(("Добавлено: " if add_save(card, name, title, colors) else "Уже есть: ") + title)
    check(card)
    path.write_bytes(card)
    print("На карте:", ", ".join(file_names(card)), f"(свободно блоков: {len(free_blocks(card))})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
