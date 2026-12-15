"""Плеер музыки для меню RESET (открывается на R2): треки из папки Music, плейлист, громкость.

Играет только пока открыто меню: меню закрылось — музыка плавно стихает, открылось снова —
плейлист продолжается со следующего трека (если перед этим музыка играла).
Звук — через MCI Windows (mciSendString): WAV, MP3, WMA, M4A без сторонних библиотек.
"""

from __future__ import annotations

import ctypes
import json
import logging
import threading
import time
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

EXTENSIONS = {".wav", ".mp3", ".wma", ".m4a"}
ALIAS = "shadowmoses_music"
MUSIC_LEVEL = 0.8   # музыка чуть тише звуков меню и игр
FADE = 0.6          # секунды: стихает при закрытии меню


def title_of(path: Path) -> str:
    """Название трека из имени файла: «03 - Snake_Eater.wav» → «Snake Eater»."""
    name = path.stem.replace("_", " ").strip()
    head, sep, tail = name.partition(" - ")
    if sep and head.strip().isdigit():
        name = tail.strip()
    return name


class Mci:
    """Тонкая обёртка над mciSendStringW: одна дорожка за раз."""

    def __init__(self):
        self._send = ctypes.windll.winmm.mciSendStringW
        self._lock = threading.Lock()

    def __call__(self, command: str) -> str:
        buf = ctypes.create_unicode_buffer(256)
        with self._lock:
            err = self._send(command, buf, len(buf), None)
        if err:
            log.debug("MCI %s → ошибка %d", command, err)
        return buf.value

    def open(self, path: Path) -> bool:
        self(f"close {ALIAS}")
        self(f'open "{path}" type mpegvideo alias {ALIAS}')
        return self(f"status {ALIAS} mode") != ""

    def play(self) -> None:
        self(f"play {ALIAS}")

    def pause(self) -> None:
        self(f"pause {ALIAS}")

    def resume(self) -> None:
        self(f"resume {ALIAS}")

    def mode(self) -> str:
        return self(f"status {ALIAS} mode")

    def volume(self, level: float) -> None:
        self(f"setaudio {ALIAS} volume to {round(max(0.0, min(1.0, level)) * 1000)}")

    def close(self) -> None:
        self(f"close {ALIAS}")


class Music:
    def __init__(self, folder: Path, state_file: Path | None = None, volume: Callable[[], float] = lambda: 1.0,
                 device=None, poll: float = 0.3):
        self.folder = folder
        self.state_file = state_file
        self._volume = volume
        self._mci = device or Mci()
        self._poll = poll
        self._lock = threading.RLock()
        self.tracks: list[Path] = []
        self.removed: set[str] = set()
        self.current: int | None = None
        self.playing = False   # дорожка открыта и не на паузе
        self.paused = False
        self._resume_wanted = False  # музыка играла, когда меню закрыли
        self._last: str | None = None
        self._generation = 0  # растёт с каждым новым треком: затухание не тронет уже следующий
        self._load_state()
        self.rescan()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # --- плейлист -----------------------------------------------------------

    def rescan(self) -> None:
        with self._lock:
            found = sorted((p for p in self.folder.glob("*") if p.suffix.lower() in EXTENSIONS),
                           key=lambda p: p.name.lower()) if self.folder.is_dir() else []
            playing = self.tracks[self.current] if self.current is not None else None
            self.tracks = found
            self.current = found.index(playing) if playing in found else None

    def titles(self) -> list[str]:
        return [title_of(p) for p in self.tracks]

    def in_playlist(self, index: int) -> bool:
        return self.tracks[index].name not in self.removed

    def toggle_removed(self, index: int) -> None:
        """Убрать трек из плейлиста или вернуть его (файл не трогаем)."""
        with self._lock:
            name = self.tracks[index].name
            if name in self.removed:
                self.removed.discard(name)
            else:
                self.removed.add(name)
            self._save_state()

    def _next_index(self, after: int | None) -> int | None:
        n = len(self.tracks)
        start = -1 if after is None else after
        for k in range(1, n + 1):
            i = (start + k) % n
            if self.in_playlist(i):
                return i
        return None

    # --- воспроизведение ----------------------------------------------------

    def play(self, index: int) -> bool:
        with self._lock:
            if not (0 <= index < len(self.tracks)):
                return False
            if not self._mci.open(self.tracks[index]):
                log.warning("Не открыть трек %s", self.tracks[index])
                return False
            self._mci.volume(self._volume() * MUSIC_LEVEL)
            self._mci.play()
            self.current, self.playing, self.paused = index, True, False
            self._generation += 1
            self._last = self.tracks[index].name
            self._save_state()
            log.info("Музыка: %s", title_of(self.tracks[index]))
            self._ensure_thread()
            return True

    def next(self) -> None:
        with self._lock:
            i = self._next_index(self.current)
            if i is None:
                self.stop()
            else:
                self.play(i)

    def toggle_pause(self) -> None:
        with self._lock:
            if self.current is None:
                self.next()
            elif self.paused:
                self._mci.resume()
                self.playing, self.paused = True, False
            elif self.playing:
                self._mci.pause()
                self.playing, self.paused = False, True

    def stop(self) -> None:
        with self._lock:
            self._mci.close()
            self.playing = self.paused = False
            self.current = None
            self._generation += 1

    def _fade_out(self, generation: int, fade: float) -> None:
        """Плавно убавить и остановить — если за это время не включили другой трек."""
        start = self._volume() * MUSIC_LEVEL
        steps = 12
        for k in range(steps - 1, -1, -1):
            time.sleep(fade / steps)
            with self._lock:
                if self._generation != generation:
                    return
                self._mci.volume(start * k / steps)
        with self._lock:
            if self._generation == generation:
                self.stop()

    def apply_volume(self) -> None:
        with self._lock:
            if self.current is not None:
                self._mci.volume(self._volume() * MUSIC_LEVEL)

    def label(self) -> str:
        if self.current is None:
            return ""
        state = "Пауза" if self.paused else "Сейчас играет"
        return f"{state}: {title_of(self.tracks[self.current])}"

    # --- меню открылось / закрылось ------------------------------------------

    def on_menu_open(self) -> None:
        """Музыка играла в прошлый раз — продолжить со следующего трека."""
        with self._lock:
            if self._resume_wanted and self.current is None:
                self.rescan()
                last = next((i for i, p in enumerate(self.tracks) if p.name == self._last), None)
                i = self._next_index(last)
                if i is not None:
                    self.play(i)

    def on_menu_close(self) -> None:
        with self._lock:
            self._resume_wanted = self.playing
            self._save_state()
            if self.current is not None and self.playing:
                # стихает в фоне: закрытие меню (и запуск игры) не ждёт
                threading.Thread(target=self._fade_out, args=(self._generation, FADE), name="music-fade",
                                 daemon=True).start()
            elif self.current is not None:
                self.stop()

    # --- следим, когда трек доиграл -----------------------------------------

    def _ensure_thread(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._watch, name="music", daemon=True)
            self._thread.start()

    def _watch(self) -> None:
        while not self._stop.wait(self._poll):
            with self._lock:
                if self.playing and self._mci.mode() == "stopped":
                    self.next()

    def close(self) -> None:
        self._stop.set()
        self._mci.close()

    # --- сохранение -----------------------------------------------------------

    def _load_state(self) -> None:
        if self.state_file is None or not self.state_file.is_file():
            return
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
            self.removed = set(raw.get("removed", []))
            self._resume_wanted = bool(raw.get("on", False))
            self._last = raw.get("last")
        except (OSError, ValueError, AttributeError) as e:
            log.warning("Не прочитать %s: %s", self.state_file, e)

    def _save_state(self) -> None:
        if self.state_file is None:
            return
        try:
            self.state_file.write_text(json.dumps({"removed": sorted(self.removed), "on": self._resume_wanted,
                                                   "last": self._last}, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
        except OSError as e:
            log.warning("Не сохранить %s: %s", self.state_file, e)
