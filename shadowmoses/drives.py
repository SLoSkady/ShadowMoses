"""Сторож приводов: замечает, что диск вставили или вынули, и читает его метку."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import winapi

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DiscInfo:
    drive: str   # "E:"
    label: str   # метка диска, например "MGS2"
    serial: int  # серийный номер тома (у каждой записанной болванки свой)


def scan_optical_drives() -> dict[str, DiscInfo]:
    """Все CD/DVD-приводы, в которых сейчас есть читаемый диск."""
    found: dict[str, DiscInfo] = {}
    for letter in winapi.drive_letters({winapi.DRIVE_CDROM}):
        info = winapi.volume_info(letter)
        if info is not None:
            label, serial = info
            found[f"{letter}:"] = DiscInfo(f"{letter}:", label, serial)
    return found


class LastDisc:
    """Какой диск лежал в приводе в последний раз (файл на SSD).

    Когда консоль только включили, диск раскручивается до 15 секунд, и всё это время его метку не узнать.
    А заставку по его игре хочется начать сразу — тогда верим памяти."""

    def __init__(self, path: Path | None):
        self._path = path

    def get(self) -> str:
        try:
            return self._path.read_text(encoding="utf-8").strip() if self._path is not None else ""
        except (OSError, ValueError):
            return ""

    def put(self, label: str) -> None:
        if self._path is None or label == self.get():
            return
        try:
            self._path.write_text(label, encoding="utf-8")
        except OSError as e:
            log.warning("Не записать, какой диск в приводе: %s", e)


def diff(old: dict[str, DiscInfo], new: dict[str, DiscInfo]) -> tuple[list[DiscInfo], list[DiscInfo]]:
    """Что вынули и что вставили между двумя проверками."""
    removed = [disc for drive, disc in old.items() if new.get(drive) != disc]
    inserted = [disc for drive, disc in new.items() if old.get(drive) != disc]
    return removed, inserted


class DriveWatcher(threading.Thread):
    """Проверяет приводы, когда Windows сообщает об изменениях, и на всякий случай раз в пару секунд.

    Диски, которые уже лежали в приводе при запуске программы, игру не запускают:
    иначе игра стартовала бы при каждом включении компьютера.
    """

    def __init__(
        self,
        on_insert: Callable[[DiscInfo], None],
        on_remove: Callable[[DiscInfo], None],
        poll_interval: float = 2.0,
        scanner: Callable[[], dict[str, DiscInfo]] = scan_optical_drives,
        removal_recheck: float = 0.7,
    ):
        super().__init__(name="DriveWatcher", daemon=True)
        self._on_insert = on_insert
        self._on_remove = on_remove
        self._poll_interval = poll_interval
        self._scanner = scanner
        self._removal_recheck = removal_recheck
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._lock = threading.Lock()
        self._current: dict[str, DiscInfo] = {}
        self.ready = threading.Event()

    def wake(self) -> None:
        """Windows сообщила об изменении устройств — проверить приводы сейчас."""
        self._wake.set()

    def stop(self) -> None:
        self._stopping.set()
        self._wake.set()

    def snapshot(self) -> list[DiscInfo]:
        with self._lock:
            return list(self._current.values())

    def _scan(self) -> dict[str, DiscInfo]:
        try:
            return self._scanner()
        except Exception:
            log.exception("Не удалось опросить приводы")
            with self._lock:
                return dict(self._current)

    def prime(self) -> None:
        """Первая проверка: запоминаем, что уже лежит в приводах, но игр не запускаем."""
        initial = self._scan()
        with self._lock:
            self._current = initial
        if initial:
            log.info("Уже в приводах при запуске: %s", ", ".join(f"{d.drive} {d.label}" for d in initial.values()))
        self.ready.set()

    def run(self) -> None:
        self.prime()
        while not self._stopping.is_set():
            self._wake.wait(self._poll_interval)
            if self._stopping.is_set():
                break
            self._wake.clear()
            self.check_once()

    def check_once(self) -> None:
        new = self._scan()
        with self._lock:
            old = dict(self._current)
        removed, inserted = diff(old, new)
        if removed and self._removal_recheck:
            # Пропавший диск перепроверяем: короткий сбой чтения не должен считаться «вынули».
            time.sleep(self._removal_recheck)
            new = self._scan()
            removed, inserted = diff(old, new)
        with self._lock:
            self._current = new
        for disc in removed:
            log.info("Диск вынут: %s %s", disc.drive, disc.label)
            self._on_remove(disc)
        for disc in inserted:
            log.info("Диск вставлен: %s %s", disc.drive, disc.label)
            self._on_insert(disc)
