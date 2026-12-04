"""Рисует значок программы (красный «!» как в MGS) и сохраняет shadowmoses/assets/console.ico."""

from __future__ import annotations

import struct
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "shadowmoses" / "assets" / "console.ico"

BACKGROUND = (24, 28, 24, 255)
BORDER = (60, 150, 70, 255)
MARK = (225, 35, 40, 255)


def draw(size: int) -> list[list[tuple[int, int, int, int]]]:
    s = size / 32
    pixels = [[(0, 0, 0, 0)] * size for _ in range(size)]
    radius = 5 * s
    for y in range(size):
        for x in range(size):
            # скруглённый квадрат
            cx = min(max(x + 0.5, radius), size - radius)
            cy = min(max(y + 0.5, radius), size - radius)
            dist = ((x + 0.5 - cx) ** 2 + (y + 0.5 - cy) ** 2) ** 0.5
            if dist <= radius:
                edge = dist > radius - 1.5 * s or x < 1.5 * s or y < 1.5 * s or x >= size - 1.5 * s or y >= size - 1.5 * s
                pixels[y][x] = BORDER if edge else BACKGROUND
    # восклицательный знак
    left, right = round(13 * s), round(19 * s)
    for y in range(round(5 * s), round(20 * s)):
        taper = round((y - 5 * s) / (15 * s) * 1.5 * s)
        for x in range(left + taper, right - taper):
            pixels[y][x] = MARK
    for y in range(round(23 * s), round(28 * s)):
        for x in range(left, right):
            pixels[y][x] = MARK
    return pixels


def bmp_entry(size: int) -> bytes:
    pixels = draw(size)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    rows = b"".join(
        bytes(c for (r, g, b, a) in pixels[y] for c in (b, g, r, a)) for y in range(size - 1, -1, -1)
    )
    mask_row = ((size + 31) // 32) * 4
    return header + rows + b"\x00" * mask_row * size


def main() -> None:
    sizes = [16, 24, 32, 48]
    images = [bmp_entry(s) for s in sizes]
    offset = 6 + 16 * len(sizes)
    out = struct.pack("<HHH", 0, 1, len(sizes))
    for size, data in zip(sizes, images):
        out += struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(out + b"".join(images))
    print(OUT)


if __name__ == "__main__":
    main()
