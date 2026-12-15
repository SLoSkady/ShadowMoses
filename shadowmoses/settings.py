"""Настройки из меню RESET: громкость, звуки меню, формат экрана, разрешение (файл System/settings.json)."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, fields
from pathlib import Path

log = logging.getLogger(__name__)

# Каждая настройка — список (значение, подпись). ←/→ — соседнее значение, ✕ — следующее по кругу.
VOLUMES = [(v, f"{v}%") for v in (20, 40, 60, 80, 100)]
MENU_SOUNDS = [(True, "вкл"), (False, "выкл")]
SCREENS = [
    ("4:3", "4:3, как на PS2"),
    ("wide", "16:9, где игра умеет"),  # патчи широкого экрана PCSX2; без патча — как было, 4:3
    ("stretch", "растянуть на весь экран"),
]
RESOLUTIONS = [
    ("auto", "авто, под монитор"),
    ("native", "как на PS2"),
    ("720", "720p"),
    ("1080", "1080p"),
    ("1440", "1440p"),
    ("2160", "4K"),
]


@dataclass
class Settings:
    volume: int = 100
    menu_sounds: bool = True
    screen: str = "4:3"
    resolution: str = "auto"
    intro: bool = True        # заставка при включении консоли

    def screen_height(self) -> int | None:
        """Под какую высоту поднимать разрешение: None — под монитор, 0 — родное разрешение консоли."""
        if self.resolution == "auto":
            return None
        if self.resolution == "native":
            return 0
        return int(self.resolution)


# (поле, подпись в меню, варианты, по кругу ли ←/→)
ITEMS = [
    ("volume", "Громкость", VOLUMES, False),  # у громкости ← тише и → громче упираются в край
    ("menu_sounds", "Звуки меню", MENU_SOUNDS, True),
    ("screen", "Экран", SCREENS, True),
    ("resolution", "Разрешение", RESOLUTIONS, True),
    ("intro", "Заставка при включении", MENU_SOUNDS, True),
]


def menu_items(settings: Settings) -> list[str]:
    result = []
    for name, caption, choices, _wrap in ITEMS:
        value = getattr(settings, name)
        text = next((t for v, t in choices if v == value), str(value))
        result.append(f"{caption}:  ‹ {text} ›")  # стрелки — значение листается ←/→
    return result


def step(settings: Settings, index: int, direction: int) -> None:
    """Сдвинуть index-ю настройку: -1 / +1 — ←/→, 0 — ✕ (следующее значение, всегда по кругу)."""
    name, _caption, choices, wrap = ITEMS[index]
    values = [v for v, _t in choices]
    current = getattr(settings, name)
    i = values.index(current) if current in values else 0
    if direction == 0:
        i = (i + 1) % len(values)
    elif wrap:
        i = (i + direction) % len(values)
    else:
        i = max(0, min(len(values) - 1, i + direction))
    setattr(settings, name, values[i])


class SettingsStore:
    def __init__(self, path: Path | None):
        self.path = path
        self.settings = self._load()

    def _load(self) -> Settings:
        if self.path is None or not self.path.is_file():
            return Settings()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as e:
            log.warning("Не прочитать %s (%s) — настройки по умолчанию", self.path, e)
            return Settings()
        settings = Settings()
        for f in fields(Settings):
            choices = {name: c for name, _cap, c, _wrap in ITEMS}[f.name]
            if f.name in raw and raw[f.name] in [v for v, _t in choices]:
                setattr(settings, f.name, raw[f.name])
        return settings

    def save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.write_text(json.dumps(asdict(self.settings), ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as e:
            log.warning("Не сохранить настройки: %s", e)
