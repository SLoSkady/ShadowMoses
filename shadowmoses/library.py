"""Список игр: какая метка диска какую игру запускает (файл System/library.json)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

PLATFORMS = ("ps1", "ps2", "pc")


class LibraryError(Exception):
    """Ошибка в library.json — текст сразу понятен человеку."""


def normalize_label(label: str) -> str:
    """Метки сравниваем без учёта регистра и пробелов по краям: ' mgs2 ' == 'MGS2'."""
    return re.sub(r"\s+", "_", label.strip()).upper()


@dataclass(frozen=True)
class Disc:
    label: str
    number: int               # 1, 2, ... (для «Диск 2»)
    image: Path | None = None  # образ на SSD (у ПК-игр его нет)


@dataclass(frozen=True)
class Game:
    id: str
    title: str
    platform: str
    discs: tuple[Disc, ...]
    command: str | None = None  # только для ПК-игр: ярлык, exe или ссылка steam://

    @property
    def multi_disc(self) -> bool:
        return len(self.discs) > 1


class Library:
    def __init__(self, games: list[Game]):
        self.games = games
        self._by_label: dict[str, tuple[Game, Disc]] = {}
        for game in games:
            for disc in game.discs:
                self._by_label[disc.label] = (game, disc)

    def lookup(self, label: str) -> tuple[Game, Disc] | None:
        return self._by_label.get(normalize_label(label))

    def missing_files(self) -> list[Path]:
        return [d.image for g in self.games for d in g.discs if d.image is not None and not d.image.is_file()]

    @classmethod
    def load(cls, path: Path, root: Path) -> "Library":
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            raise LibraryError(f"Нет файла со списком игр: {path}") from None
        except json.JSONDecodeError as e:
            raise LibraryError(f"Ошибка в {path.name}, строка {e.lineno}: {e.msg}") from None
        return cls.from_dict(data, root)

    @classmethod
    def from_dict(cls, data: dict, root: Path) -> "Library":
        if not isinstance(data, dict) or not isinstance(data.get("games"), list):
            raise LibraryError('В library.json должен быть список "games"')
        games: list[Game] = []
        ids: set[str] = set()
        labels: dict[str, str] = {}
        for n, raw in enumerate(data["games"], start=1):
            where = f"игра №{n}"
            if not isinstance(raw, dict):
                raise LibraryError(f"{where}: ожидается объект {{...}}")
            game_id = str(raw.get("id", "")).strip()
            if not game_id:
                raise LibraryError(f'{where}: нет поля "id"')
            where = f'игра "{game_id}"'
            if game_id in ids:
                raise LibraryError(f"{where}: такой id уже есть")
            ids.add(game_id)
            title = str(raw.get("title") or game_id)
            platform = str(raw.get("platform", "")).lower()
            if platform not in PLATFORMS:
                raise LibraryError(f'{where}: "platform" должен быть одним из {", ".join(PLATFORMS)}')
            command = raw.get("command")
            if platform == "pc" and not command:
                raise LibraryError(f'{where}: для ПК-игры нужно поле "command" (ярлык, exe или steam://...)')
            raw_discs = raw.get("discs")
            if not isinstance(raw_discs, list) or not raw_discs:
                raise LibraryError(f'{where}: нужен список "discs" хотя бы с одним диском')
            discs: list[Disc] = []
            for number, raw_disc in enumerate(raw_discs, start=1):
                label = normalize_label(str(raw_disc.get("label", "")))
                if not label:
                    raise LibraryError(f'{where}, диск {number}: нет поля "label"')
                if label in labels:
                    raise LibraryError(f'{where}: метка {label} уже занята игрой "{labels[label]}"')
                labels[label] = game_id
                image = raw_disc.get("image")
                if platform != "pc" and not image:
                    raise LibraryError(f'{where}, диск {number}: нет поля "image" (путь к образу)')
                image_path = None
                if image:
                    image_path = Path(image)
                    if not image_path.is_absolute():
                        image_path = root / image_path
                discs.append(Disc(label=label, number=number, image=image_path))
            games.append(Game(id=game_id, title=title, platform=platform, discs=tuple(discs), command=command))
        return cls(games)
