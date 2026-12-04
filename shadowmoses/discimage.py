"""Создание маленького ISO-образа «диска-ключа» с нужной меткой (стандарт ISO 9660).

Такой образ можно записать на CD-R (правый щелчок → «Записать образ диска»)
или смонтировать в Windows, чтобы проверить программу без настоящего привода.
"""

from __future__ import annotations

import re
import struct
from datetime import datetime, timezone

SECTOR = 2048
MIN_SECTORS = 512  # 1 МБ: у CD есть минимальная длина дорожки, крошечный образ может не записаться

_D_CHARS = re.compile(r"^[A-Z0-9_]+$")
_FILE_NAME = re.compile(r"^[A-Z0-9_]{1,8}\.[A-Z0-9_]{0,3}$")


def _both16(value: int) -> bytes:
    return struct.pack("<H", value) + struct.pack(">H", value)


def _both32(value: int) -> bytes:
    return struct.pack("<I", value) + struct.pack(">I", value)


def _record_date(t: datetime) -> bytes:
    return bytes([t.year - 1900, t.month, t.day, t.hour, t.minute, t.second, 0])


def _volume_date(t: datetime) -> bytes:
    return t.strftime("%Y%m%d%H%M%S").encode("ascii") + b"00\x00"


_NO_DATE = b"0" * 16 + b"\x00"


def _pad(text: str, length: int) -> bytes:
    data = text.encode("ascii")
    if len(data) > length:
        raise ValueError(f"Слишком длинная строка: {text}")
    return data + b" " * (length - len(data))


def _dir_record(name: bytes, lba: int, size: int, is_dir: bool, when: datetime) -> bytes:
    record = (
        bytes([0, 0])
        + _both32(lba)
        + _both32(size)
        + _record_date(when)
        + bytes([2 if is_dir else 0, 0, 0])
        + _both16(1)
        + bytes([len(name)])
        + name
    )
    if len(name) % 2 == 0:
        record += b"\x00"
    return bytes([len(record)]) + record[1:]


def validate_label(label: str) -> str:
    label = label.strip().upper()
    if not label or len(label) > 32 or not _D_CHARS.match(label):
        raise ValueError(f"Метка «{label}»: только латинские буквы, цифры и _, не длиннее 32 символов")
    return label


def build_iso(label: str, files: dict[str, bytes], min_sectors: int = MIN_SECTORS) -> bytes:
    """Собрать образ: метка тома + несколько файлов в корне."""
    label = validate_label(label)
    when = datetime.now(timezone.utc).replace(microsecond=0)
    names = sorted(files)
    for name in names:
        if not _FILE_NAME.match(name):
            raise ValueError(f"Имя файла «{name}» должно быть в формате 8.3 заглавными буквами")

    root_lba = 20
    next_lba = root_lba + 1
    placed = []
    for name in names:
        data = files[name]
        placed.append((name, next_lba, data))
        next_lba += max(1, -(-len(data) // SECTOR))
    total = max(min_sectors, next_lba)

    root = _dir_record(b"\x00", root_lba, SECTOR, True, when) + _dir_record(b"\x01", root_lba, SECTOR, True, when)
    for name, lba, data in placed:
        root += _dir_record(f"{name};1".encode("ascii"), lba, len(data), False, when)
    if len(root) > SECTOR:
        raise ValueError("Слишком много файлов для одного сектора каталога")

    pvd = bytearray(SECTOR)
    pvd[0:8] = b"\x01CD001\x01\x00"
    pvd[8:40] = _pad("WIN32", 32)
    pvd[40:72] = _pad(label, 32)
    pvd[80:88] = _both32(total)
    pvd[120:124] = _both16(1)
    pvd[124:128] = _both16(1)
    pvd[128:132] = _both16(SECTOR)
    pvd[132:140] = _both32(10)
    pvd[140:144] = struct.pack("<I", 18)
    pvd[148:152] = struct.pack(">I", 19)
    pvd[156:190] = _dir_record(b"\x00", root_lba, SECTOR, True, when)
    pvd[190:318] = _pad(label, 128)
    pvd[318:446] = _pad("SLOSKADY", 128)
    pvd[446:574] = _pad("SHADOW MOSES", 128)
    pvd[574:702] = _pad("SHADOW MOSES CONSOLE", 128)
    pvd[702:813] = b" " * 111
    pvd[813:830] = _volume_date(when)
    pvd[830:847] = _volume_date(when)
    pvd[847:864] = _NO_DATE
    pvd[864:881] = _NO_DATE
    pvd[881] = 1

    terminator = bytearray(SECTOR)
    terminator[0:7] = b"\xffCD001\x01"

    path_l = bytes([1, 0]) + struct.pack("<I", root_lba) + struct.pack("<H", 1) + b"\x00\x00"
    path_m = bytes([1, 0]) + struct.pack(">I", root_lba) + struct.pack(">H", 1) + b"\x00\x00"

    image = bytearray(total * SECTOR)
    image[16 * SECTOR:17 * SECTOR] = pvd
    image[17 * SECTOR:18 * SECTOR] = terminator
    image[18 * SECTOR:18 * SECTOR + len(path_l)] = path_l
    image[19 * SECTOR:19 * SECTOR + len(path_m)] = path_m
    image[root_lba * SECTOR:root_lba * SECTOR + len(root)] = root
    for _name, lba, data in placed:
        image[lba * SECTOR:lba * SECTOR + len(data)] = data
    return bytes(image)


def read_label(image: bytes) -> str:
    """Метка тома из образа (для проверок)."""
    return image[16 * SECTOR + 40:16 * SECTOR + 72].decode("ascii").rstrip()


def readme_text(title: str, label: str) -> bytes:
    text = (
        f"Shadow Moses — диск «{title}»\r\n"
        f"Метка диска: {label}\r\n\r\n"
        "Просто вставь этот диск в лоток консоли — игра запустится сама.\r\n"
    )
    return "﻿".encode("utf-8") + text.encode("utf-8")
