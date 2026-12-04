"""Где лежат файлы консоли: корень SSD и служебные папки."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from . import winapi

# По этому файлу программа узнаёт «свой» SSD.
LIBRARY_RELATIVE = Path("System") / "library.json"
ROOT_ENV = "SHADOWMOSES_ROOT"


class RootNotFound(Exception):
    pass


@dataclass(frozen=True)
class Layout:
    """Раскладка папок на SSD."""

    root: Path

    @property
    def system(self) -> Path:
        return self.root / "System"

    @property
    def library_file(self) -> Path:
        return self.root / LIBRARY_RELATIVE

    @property
    def logs(self) -> Path:
        return self.system / "logs"

    @property
    def runtime(self) -> Path:
        """Временные файлы, которые программа создаёт сама (например, списки дисков)."""
        return self.system / "runtime"

    @property
    def emulators(self) -> Path:
        return self.root / "Emulators"


def is_root(path: Path) -> bool:
    try:
        return (path / LIBRARY_RELATIVE).is_file()
    except OSError:
        return False


def find_root(explicit: str | None = None, start: Path | None = None) -> Path:
    """Найти корень SSD.

    Порядок: параметр --root → переменная SHADOWMOSES_ROOT → папки выше программы →
    все обычные и съёмные диски (буква SSD на другом компьютере может быть любой).
    """
    for candidate, source in ((explicit, "--root"), (os.environ.get(ROOT_ENV), ROOT_ENV)):
        if candidate:
            path = Path(candidate).resolve()
            if is_root(path):
                return path
            raise RootNotFound(f"{source}: в папке {path} нет файла {LIBRARY_RELATIVE}")

    here = (start or Path(__file__)).resolve()
    for parent in (here, *here.parents):
        if is_root(parent):
            return parent

    for letter in winapi.drive_letters({winapi.DRIVE_FIXED, winapi.DRIVE_REMOVABLE}):
        path = Path(f"{letter}:\\")
        if is_root(path):
            return path

    raise RootNotFound(
        f"Не найден SSD консоли (папка с файлом {LIBRARY_RELATIVE}). Проверь, что SSD подключён."
    )
