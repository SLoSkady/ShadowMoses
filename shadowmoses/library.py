"""Список игр: какая метка диска какую игру запускает (файл System/library.json)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

PLATFORMS = ("ps1", "ps2", "pc", "doc")  # doc — книжка в меню (reader.py), только для «Бонуса»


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
    title: str = ""            # подпись в меню выбора диска (для игр из «Бонуса»)


@dataclass(frozen=True)
class Game:
    id: str
    title: str
    platform: str
    discs: tuple[Disc, ...]
    command: str | None = None  # только для ПК-игр: ярлык, exe или ссылка steam://
    document: Path | None = None  # только для doc: JSON-файл книжки
    # "close": "kill" — закрывать сразу, без вежливой просьбы: игра в ответ на неё спрашивает «Вы уверены?»
    # окном Windows со звуком, которое с геймпада не нажать (Dead Space)
    force_close: bool = False
    note: str = ""  # строчка об игре под списком в «Бонусе»

    @property
    def multi_disc(self) -> bool:
        return len(self.discs) > 1


@dataclass(frozen=True)
class Collection:
    """Сборник: один диск — несколько игр, при вставке показывается меню выбора."""

    label: str
    title: str
    games: tuple[Game, ...]


@dataclass(frozen=True)
class BonusFolder:
    """Папка внутри «Бонуса» (например, «Доп игры»): в library.json — {"title": "...", "games": [id, ...]}."""

    title: str
    games: tuple[Game, ...]


class Library:
    def __init__(self, games: list[Game], collections: list[Collection] | None = None,
                 bonus: list[Game | BonusFolder] | None = None):
        self.games = games
        self.collections = list(collections or [])
        self.bonus = list(bonus or [])  # игры без диска: запускаются из раздела «Бонус» меню RESET
        self._by_label: dict[str, tuple[Game, Disc]] = {}
        for game in games:
            for disc in game.discs:
                if disc.label:
                    self._by_label[disc.label] = (game, disc)
        self._collections = {c.label: c for c in self.collections}

    def lookup(self, label: str) -> tuple[Game, Disc] | None:
        return self._by_label.get(normalize_label(label))

    def collection(self, label: str) -> Collection | None:
        return self._collections.get(normalize_label(label))

    def game(self, game_id: str) -> Game | None:
        return next((g for g in self.games if g.id == game_id), None)

    def knows(self, label: str) -> bool:
        """Диск консоли — обычный или сборник."""
        return self.lookup(label) is not None or self.collection(label) is not None

    def missing_files(self) -> list[Path]:
        images = [d.image for g in self.games for d in g.discs if d.image is not None and not d.image.is_file()]
        return images + [g.document for g in self.games if g.document is not None and not g.document.is_file()]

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
            document = None
            if platform == "doc":
                if not raw.get("document"):
                    raise LibraryError(f'{where}: для книжки нужно поле "document" (путь к JSON-файлу)')
                document = Path(raw["document"])
                if not document.is_absolute():
                    document = root / document
            raw_discs = raw.get("discs")
            if raw_discs is None and ("image" in raw or platform in ("pc", "doc")):
                # игра без диска (для раздела «Бонус»): образ, если есть, указан прямо у игры
                raw_discs = [{"label": "", "image": raw.get("image")}]
            elif not isinstance(raw_discs, list) or not raw_discs:
                raise LibraryError(f'{where}: нужен список "discs" хотя бы с одним диском')
            discs: list[Disc] = []
            for number, raw_disc in enumerate(raw_discs, start=1):
                label = normalize_label(str(raw_disc.get("label") or ""))
                if label and label in labels:
                    raise LibraryError(f'{where}: метка {label} уже занята игрой "{labels[label]}"')
                if label:
                    labels[label] = game_id
                image = raw_disc.get("image")
                if platform in ("ps1", "ps2") and not image:
                    raise LibraryError(f'{where}, диск {number}: нет поля "image" (путь к образу)')
                image_path = None
                if image:
                    image_path = Path(image)
                    if not image_path.is_absolute():
                        image_path = root / image_path
                discs.append(Disc(label=label, number=number, image=image_path,
                                  title=str(raw_disc.get("title") or "")))
            close = str(raw.get("close") or "").lower()
            if close not in ("", "kill"):
                raise LibraryError(f'{where}: "close" бывает только "kill" (закрывать сразу), а не "{close}"')
            games.append(Game(id=game_id, title=title, platform=platform, discs=tuple(discs), command=command,
                              document=document, force_close=close == "kill",
                              note=str(raw.get("note") or "")))
        by_id = {g.id: g for g in games}
        collections: list[Collection] = []
        raw_collections = data.get("collections", [])
        if not isinstance(raw_collections, list):
            raise LibraryError('"collections" должен быть списком')
        for n, raw in enumerate(raw_collections, start=1):
            where = f"сборник №{n}"
            if not isinstance(raw, dict):
                raise LibraryError(f"{where}: ожидается объект {{...}}")
            label = normalize_label(str(raw.get("label", "")))
            if not label:
                raise LibraryError(f'{where}: нет поля "label"')
            if label in labels:
                raise LibraryError(f'{where}: метка {label} уже занята игрой "{labels[label]}"')
            labels[label] = f"сборник {label}"
            ids_in = raw.get("games")
            if not isinstance(ids_in, list) or len(ids_in) < 2:
                raise LibraryError(f'{where} ({label}): в "games" нужны хотя бы две игры')
            missing = [i for i in ids_in if i not in by_id]
            if missing:
                raise LibraryError(f'{where} ({label}): нет игр с id {", ".join(map(str, missing))}')
            collections.append(Collection(label=label, title=str(raw.get("title") or label),
                                          games=tuple(by_id[i] for i in ids_in)))
        raw_bonus = data.get("bonus", [])
        if not isinstance(raw_bonus, list):
            raise LibraryError('"bonus" должен быть списком id игр')
        bonus: list[Game | BonusFolder] = []
        in_bonus: set[str] = set()
        for entry in raw_bonus:
            if isinstance(entry, dict):  # папка: {"title": "Доп игры", "games": [id, ...]}
                ids_in = entry.get("games")
                if not isinstance(ids_in, list) or not ids_in:
                    raise LibraryError(f'"bonus": в папке «{entry.get("title", "")}» нужен список "games"')
                missing = [i for i in ids_in if i not in by_id]
                if missing:
                    raise LibraryError(f'"bonus": нет игр с id {", ".join(map(str, missing))}')
                bonus.append(BonusFolder(str(entry.get("title") or "Игры"), tuple(by_id[i] for i in ids_in)))
                in_bonus.update(ids_in)
            elif entry in by_id:
                bonus.append(by_id[entry])
                in_bonus.add(entry)
            else:
                raise LibraryError(f'"bonus": нет игр с id {entry}')
        # диск без метки не вставишь в привод — такую игру можно запустить только из «Бонуса» или сборника
        reachable = in_bonus | {g.id for c in collections for g in c.games}
        for game in games:
            unlabeled = [d.number for d in game.discs if not d.label]
            if unlabeled and game.id not in reachable:
                raise LibraryError(f'игра "{game.id}", диск {unlabeled[0]}: нет поля "label" '
                                   f'(без метки игру можно запустить только из "bonus")')
        return cls(games, collections, bonus)
