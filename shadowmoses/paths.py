"""Где лежат файлы консоли: корень SSD и служебные папки."""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import winapi

log = logging.getLogger(__name__)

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
    def pad_sockets(self) -> Path:
        """Какое гнездо на корпусе — игрок 1, какое — игрок 2 (padsetup.py)."""
        return self.system / "pad_sockets.json"

    @property
    def runtime(self) -> Path:
        """Временные файлы, которые программа создаёт сама (например, списки дисков)."""
        return self.system / "runtime"

    @property
    def music(self) -> Path:
        """Музыка для плеера в меню (R2): WAV / MP3 / WMA / M4A."""
        return self.root / "Music"

    @property
    def theme(self) -> Path:
        """Оформление меню: кадры фона (bg/*.jpg), логотип (logo.png), звуки (*.wav). Необязательно."""
        return self.system / "theme"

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
    # abspath, а не resolve: resolve «разворачивает» подключённые как диск папки (subst) в исходный путь,
    # и программа перестала бы замечать, что такой «диск» отключили.
    for candidate, source in ((explicit, "--root"), (os.environ.get(ROOT_ENV), ROOT_ENV)):
        if candidate:
            path = Path(os.path.abspath(candidate))
            if is_root(path):
                return path
            raise RootNotFound(f"{source}: в папке {path} нет файла {LIBRARY_RELATIVE}")

    here = Path(os.path.abspath(start or __file__))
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


class RootMonitor(threading.Thread):
    """Следит, что SSD на месте. Если файл-метка пропал и не вернулся за grace секунд — вызывает on_lost."""

    def __init__(
        self,
        marker: Path,
        on_lost: Callable[[], None],
        interval: float = 3.0,
        grace: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        super().__init__(name="RootMonitor", daemon=True)
        self._marker = marker
        self._on_lost = on_lost
        self._interval = interval
        self._grace = grace
        self._clock = clock
        self._missing_since: float | None = None
        self._wake = threading.Event()
        self._stopping = threading.Event()

    def wake(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._stopping.set()
        self._wake.set()

    def check_once(self) -> bool:
        """True, если SSD точно пропал (короткие сбои при переподключении USB не считаются)."""
        try:
            present = self._marker.is_file()
        except OSError:
            present = False
        if present:
            self._missing_since = None
            return False
        now = self._clock()
        if self._missing_since is None:
            self._missing_since = now
            return False
        return now - self._missing_since >= self._grace

    def run(self) -> None:
        while not self._stopping.is_set():
            self._wake.wait(self._interval)
            if self._stopping.is_set():
                return
            self._wake.clear()
            if self.check_once():
                log.warning("SSD консоли пропал: %s", self._marker)
                self._on_lost()
                return
