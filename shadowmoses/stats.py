"""Статистика: сколько времени сыграно в каждую игру (файл System/stats.json).

Время идёт, пока игра запущена; пока поверх неё открыто меню (игра на паузе) — не идёт.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)


def duration(seconds: float) -> str:
    """14 ч 20 мин / 35 мин / меньше минуты."""
    minutes = int(seconds // 60)
    if minutes < 1:
        return "меньше минуты"
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f"{minutes} мин"
    return f"{hours} ч {minutes} мин" if minutes else f"{hours} ч"


class StatsStore:
    def __init__(self, path: Path | None, clock: Callable[[], float] = time.time):
        self.path = path
        self._clock = clock
        self._lock = threading.Lock()
        self._data: dict[str, dict] = {}
        self._running: str | None = None   # какая игра сейчас считается
        self._since: float | None = None   # с какого момента (None — на паузе)
        self._row = 0.0                    # сколько идёт эта игра подряд, без пауз
        if path is not None and path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                self._data = {k: v for k, v in raw.items() if isinstance(v, dict)}
            except (OSError, ValueError) as e:
                log.warning("Не прочитать %s: %s", path, e)

    # --- учёт ----------------------------------------------------------------

    def start(self, game_id: str, title: str, launch: bool = True) -> None:
        with self._lock:
            self._flush()
            entry = self._data.setdefault(game_id, {"seconds": 0.0, "launches": 0, "last": 0.0})
            entry["title"] = title
            if launch:
                entry["launches"] = entry.get("launches", 0) + 1
            entry["last"] = self._clock()
            self._running, self._since, self._row = game_id, self._clock(), 0.0
            self._save()

    def pause(self) -> None:
        with self._lock:
            self._flush()
            self._since = None
            self._save()

    def resume(self) -> None:
        with self._lock:
            if self._running is not None and self._since is None:
                self._since = self._clock()

    def stop(self) -> None:
        with self._lock:
            self._flush()
            self._running = self._since = None
            self._save()

    def _flush(self) -> None:
        """Добавить идущее время к игре (под замком)."""
        if self._running is not None and self._since is not None:
            now = self._clock()
            entry = self._data.get(self._running)
            if entry is not None:
                entry["seconds"] = entry.get("seconds", 0.0) + max(0.0, now - self._since)
                self._row += max(0.0, now - self._since)
                entry["longest"] = max(entry.get("longest", 0.0), self._row)
                entry["last"] = now
            self._since = now

    # --- просмотр и обнуление ------------------------------------------------

    def items(self) -> list[tuple[str, dict]]:
        """(id игры, запись) — больше всего сыграно сверху; с учётом идущей сейчас игры."""
        with self._lock:
            self._flush()
            rows = [(k, dict(v)) for k, v in self._data.items() if v.get("seconds", 0) >= 1 or v.get("launches")]
        return sorted(rows, key=lambda kv: -kv[1].get("seconds", 0))

    def total(self) -> float:
        return sum(v.get("seconds", 0.0) for _k, v in self.items())

    def reset(self, game_id: str | None = None) -> None:
        """Обнулить одну игру (или всё, если game_id не указан)."""
        with self._lock:
            running = self._data.get(self._running) if self._running else None
            if game_id is None:
                self._data = {}
            else:
                self._data.pop(game_id, None)
            if running is not None and self._running not in self._data:
                # обнулили игру, которая сейчас идёт: считаем её дальше с нуля
                self._data[self._running] = {"seconds": 0.0, "launches": 0, "last": self._clock(),
                                             "title": running.get("title", "")}
                self._since = self._clock() if self._since is not None else None
            self._save()

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as e:
            log.warning("Не сохранить статистику: %s", e)
