"""Книжка в меню: текст с картинками (JSON-файл), разложенный по страницам и листаемый ←/→.

Формат файла:
    {"title": "...", "subtitle": "...",
     "blocks": [{"h": "Глава"}, {"p": "Абзац"}, {"img": [["картинка.jpg", "подпись"], ...]}],
     "numbers": [["11", "дисков"], ...]}          # необязательно: последняя страница «в цифрах»
Пути картинок — относительно файла.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

# Макет страницы в единицах экрана 1280 × 720 (как и всё меню, см. splash.scale).
TEXT_X, TEXT_W = 80, 560            # колонка текста
HEAD_Y, HEAD_H = 118, 64            # заголовок главы
TEXT_TOP, TEXT_BOTTOM = HEAD_Y + HEAD_H, 600
PARA_GAP = 14
IMG_X, IMG_W = 690, 510             # картинки справа
IMG_TOP, IMG_BOTTOM = 110, 610
MAX_IMAGES = 3


class ReaderError(Exception):
    pass


def load(path: Path) -> dict:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ReaderError(f"Нет файла: {path}") from None
    except json.JSONDecodeError as e:
        raise ReaderError(f"Ошибка в {Path(path).name}, строка {e.lineno}: {e.msg}") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("blocks"), list):
        raise ReaderError(f'В {Path(path).name} нет списка "blocks"')
    base = Path(path).parent
    for block in doc["blocks"]:
        if "img" in block:
            block["img"] = [[str(base / name), caption] for name, caption in block["img"]]
    return doc


def paginate(doc: dict, para_height: Callable[[str], float]) -> list[dict]:
    """Разложить книжку по страницам. para_height(text) — высота абзаца в колонке (в единицах 1280 × 720)."""
    pages: list[dict] = [{"kind": "cover", "title": doc.get("title", ""), "subtitle": doc.get("subtitle", "")}]
    heading = ""
    page: dict | None = None
    used = 0.0

    def new(cont: bool) -> dict:
        nonlocal page, used
        flush()
        page = {"kind": "text", "heading": heading, "cont": cont, "paras": [], "images": []}
        used = 0.0
        return page

    def flush() -> None:
        nonlocal page
        if page is not None and (page["paras"] or page["images"]):
            pages.append(page)
        page = None

    for block in doc["blocks"]:
        if "h" in block:
            heading = str(block["h"])
            new(cont=False)
        elif "p" in block:
            text = str(block["p"])
            height = para_height(text)
            if page is None:
                new(cont=True)
            if page["paras"] and used + PARA_GAP + height > TEXT_BOTTOM - TEXT_TOP:
                new(cont=True)
            used += (PARA_GAP if page["paras"] else 0) + height
            page["paras"].append(text)
        elif "img" in block:
            images = list(block["img"])
            while images:
                if page is None or page["images"]:
                    new(cont=True)
                page["images"] = images[:MAX_IMAGES]
                images = images[MAX_IMAGES:]
    flush()
    if doc.get("numbers"):
        pages.append({"kind": "numbers", "title": "В цифрах", "items": [list(x) for x in doc["numbers"]]})
    return pages
