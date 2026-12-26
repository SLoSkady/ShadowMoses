"""Плеер музыки для меню RESET (открывается на R2): треки из папки Music, плейлист, громкость.

Играет только пока открыто меню: меню закрылось — музыка плавно стихает и встаёт на паузу,
открылось снова — тот же трек продолжается с того же места. Если паузу поставили сами,
после закрытия и открытия меню музыка так и стоит на паузе.
Звук — через MCI Windows (mciSendString): WAV, MP3, WMA, M4A без сторонних библиотек.

Имя файла «Альбом — Название.wav» даёт подпись альбома; обложка — картинка рядом:
«Альбом — Название.jpg», иначе «Альбом.jpg», иначе cover.jpg / folder.jpg (JPG или PNG).
"""

from __future__ import annotations

import ctypes
import json
import logging
import queue
import random
import threading
from collections import deque
import time
from pathlib import Path
from typing import Callable

from . import spectrum

log = logging.getLogger(__name__)

EXTENSIONS = {".wav", ".mp3", ".wma", ".m4a"}
QUEUE_MAX = 10
SEEK_STEP = 10.0      # ←/→ в плеере — перемотка на столько секунд
SEEK_SHOW = 1.2       # столько секунд на карточке видно «+10 с»; перемотка подряд в это время — суммируется
RESTART_WINDOW = 3.0  # L1 в первые секунды трека — предыдущий трек, позже — этот трек сначала
HISTORY = 50
RECENT = 20  # случайный трек не повторяет столько последних
IMAGES = (".jpg", ".jpeg", ".png")
ALBUM_SEP = " — "
ALIAS = "shadowmoses_music"
MUSIC_LEVEL = 0.8   # музыка чуть тише звуков меню и игр
FADE = 0.6          # секунды: стихает при закрытии меню
SYNC = 0.02         # наши часы трека разошлись с настоящим местом сильнее — подправить (эквалайзер идёт в такт)


def album_of(path: Path) -> str:
    """Альбом из имени файла «Альбом — Название.wav» (или пусто)."""
    head, sep, _tail = path.stem.partition(ALBUM_SEP)
    return head.strip() if sep else ""


def title_of(path: Path) -> str:
    """Название трека из имени файла: «03 - Snake_Eater.wav» → «Snake Eater», «Игра — Тема.wav» → «Тема»."""
    name = path.stem
    if ALBUM_SEP in name:
        name = name.partition(ALBUM_SEP)[2]
    name = name.replace("_", " ").strip()
    head, sep, tail = name.partition(" - ")
    if sep and head.strip().isdigit():
        name = tail.strip()
    return name


def cover_of(path: Path) -> Path | None:
    album = album_of(path)
    for stem in (path.stem, album, "cover", "folder"):
        if not stem:
            continue
        for ext in IMAGES:
            candidate = path.with_name(stem + ext)
            if candidate.is_file():
                return candidate
    return None


class Mci:
    """Тонкая обёртка над mciSendStringW: одна дорожка за раз.

    Дорожку видит только тот поток, который её открыл, — остальным Windows отвечает, что такой нет. А командуют
    музыкой разные потоки: меню, слежение за концом трека, затухание. Поэтому сами команды выполняет один свой
    поток, остальные отдают ему команду и ждут ответа."""

    def __init__(self):
        self._send = ctypes.windll.winmm.mciSendStringW
        self._jobs: queue.SimpleQueue = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def __call__(self, command: str) -> str:
        answer: queue.SimpleQueue = queue.SimpleQueue()
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._serve, name="mci", daemon=True)
                self._thread.start()
            self._jobs.put((command, answer))
        return answer.get()

    def _serve(self) -> None:
        while (job := self._jobs.get()) is not None:
            command, answer = job
            buf = ctypes.create_unicode_buffer(256)
            try:
                err = self._send(command, buf, len(buf), None)
                if err:
                    log.debug("MCI %s → ошибка %d", command, err)
            except Exception:
                log.exception("MCI %s", command)
            finally:
                answer.put(buf.value)

    def quit(self) -> None:
        """Программа закрывается: закрыть дорожку и отпустить поток."""
        with self._lock:
            thread, self._thread = self._thread, None
            if thread is not None:
                self._jobs.put((f"close {ALIAS}", queue.SimpleQueue()))
                self._jobs.put(None)
        if thread is not None:
            thread.join(1.0)

    def open(self, path: Path) -> bool:
        self(f"close {ALIAS}")
        self(f'open "{path}" type mpegvideo alias {ALIAS}')
        return self(f"status {ALIAS} mode") != ""

    def play(self) -> None:
        self(f"play {ALIAS}")

    def restart(self) -> None:
        self(f"play {ALIAS} from 0")

    def play_from(self, seconds: float) -> None:
        self(f"set {ALIAS} time format milliseconds")
        self(f"play {ALIAS} from {int(seconds * 1000)}")

    def seek(self, seconds: float) -> None:
        """Встать на место, не играя (для паузы)."""
        self(f"set {ALIAS} time format milliseconds")
        self(f"seek {ALIAS} to {int(seconds * 1000)}")

    def pause(self) -> None:
        self(f"pause {ALIAS}")

    def resume(self) -> None:
        self(f"resume {ALIAS}")

    def mode(self) -> str:
        return self(f"status {ALIAS} mode")

    def length(self) -> float:
        """Длина трека в секундах (0 — неизвестно)."""
        self(f"set {ALIAS} time format milliseconds")
        value = self(f"status {ALIAS} length")
        return int(value) / 1000 if value.isdigit() else 0.0

    def position(self) -> float | None:
        """На каком месте трек сейчас, в секундах (None — неизвестно)."""
        value = self(f"status {ALIAS} position")
        return int(value) / 1000 if value.isdigit() else None

    def volume(self, level: float) -> None:
        self(f"setaudio {ALIAS} volume to {round(max(0.0, min(1.0, level)) * 1000)}")

    def close(self) -> None:
        self(f"close {ALIAS}")


class Music:
    def __init__(self, folder: Path, state_file: Path | None = None, volume: Callable[[], float] = lambda: 1.0,
                 device=None, poll: float = 0.3, sound: Path | None = None):
        self.folder = folder
        self._sound_folder = sound   # разобранный заранее звук треков — для эквалайзера (spectrum.py)
        self._sound: spectrum.Spectrum | None = None
        self.state_file = state_file
        self._volume = volume
        self._mci = device or Mci()
        self._poll = poll
        self._lock = threading.RLock()
        self.tracks: list[Path] = []
        self.queue: list[str] = []  # своя очередь: имена файлов
        self._queue_done = False    # очередь доиграла — дальше случайные треки
        self._recent: deque = deque(maxlen=RECENT)
        self._rng = random.Random()
        self.shuffle = True       # после очереди — случайные треки (выкл — по порядку)
        self.repeat_one = False   # повторять текущий трек
        self._history: list[int] = []  # что играло, по порядку — для «предыдущего»
        self._resume_from: float | None = None  # перемотали на паузе — продолжить с этого места
        self._seek_at = 0.0       # когда последний раз перематывали (для «+10 с» на карточке)
        self._seek_total = 0.0    # сколько намотали подряд
        self.current: int | None = None
        self.playing = False   # дорожка открыта и не на паузе
        self.paused = False
        self._resume_wanted = False  # музыка играла, когда меню закрыли
        self._last: str | None = None
        self._generation = 0  # растёт с каждым новым треком: затухание не тронет уже следующий
        self._clock = time.perf_counter  # те же часы, что у отрисовки меню (splash.clock)
        self._started = 0.0      # когда трек начал играть (с поправкой на паузы)
        self._paused_at = 0.0
        self._length = 0.0
        self._held = False       # на паузе, потому что закрыли меню (а не нажали паузу)
        self._announce = 0.0     # когда показать карточку «Сейчас играет» (новый трек или снова открыли меню)
        self._cover: tuple[Path, Path | None] | None = None  # трек и его обложка: на диск за ней — один раз
        self._card: dict | None = None                       # последний ответ now_playing()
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

    def albums(self) -> list[tuple[str, list[int]]]:
        """Альбомы по порядку: (название, номера треков). Треки без альбома — в «Другое»."""
        groups: dict[str, list[int]] = {}
        for i, path in enumerate(self.tracks):
            groups.setdefault(album_of(path) or "Другое", []).append(i)
        return list(groups.items())

    # --- своя очередь (как плейлист в Death Stranding): до QUEUE_MAX треков ---

    def queue_indices(self) -> list[int]:
        """Номера треков очереди по порядку (файлы, которых больше нет, пропускаются)."""
        where = {p.name: i for i, p in enumerate(self.tracks)}
        return [where[name] for name in self.queue if name in where]

    def queue_position(self, index: int) -> int | None:
        """Место трека в очереди (1, 2, …) или None."""
        name = self.tracks[index].name
        return self.queue.index(name) + 1 if name in self.queue else None

    def toggle_queue(self, index: int) -> bool:
        """Добавить трек в очередь или убрать из неё. False — очередь уже полная."""
        with self._lock:
            name = self.tracks[index].name
            if name in self.queue:
                self.queue.remove(name)
            elif len(self.queue) >= QUEUE_MAX:
                return False
            else:
                self.queue.append(name)
            self._queue_done = False
            self._save_state()
            return True

    def _next_index(self, after: int | None) -> int | None:
        """Следующий трек: сначала своя очередь по порядку, когда она доиграла (или её нет) — случайный."""
        queue = self.queue_indices()
        if queue and not self._queue_done:
            if after not in queue:
                return queue[0]
            pos = queue.index(after)
            if pos + 1 < len(queue):
                return queue[pos + 1]
            self._queue_done = True  # очередь доиграла — дальше случайные (или по порядку)
        if not self.shuffle and self.tracks:
            return 0 if after is None else (after + 1) % len(self.tracks)
        return self._random_index(after)

    def _random_index(self, after: int | None) -> int | None:
        """Случайный трек, но не тот же и не из недавно сыгранных."""
        if not self.tracks:
            return None
        names = [p.name for p in self.tracks]
        fresh = [i for i, n in enumerate(names) if i != after and n not in self._recent]
        others = [i for i in range(len(names)) if i != after]
        return self._rng.choice(fresh or others or [0])

    # --- воспроизведение ----------------------------------------------------

    def restart(self) -> None:
        """Текущий трек сначала."""
        with self._lock:
            if self.current is None:
                return
            self._mci.volume(self._volume() * MUSIC_LEVEL)
            self._mci.restart()
            self._resume_from = None
            self.playing, self.paused, self._held = True, False, False
            self._started = self._clock()
            self._generation += 1

    def seek(self, delta: float) -> None:
        """Перемотка на delta секунд. Назад ближе к началу, чем на шаг, — трек сначала;
        вперёд за конец трека — следующий трек."""
        with self._lock:
            if self.current is None:
                return
            now = self._paused_at if self.paused else self._clock()
            elapsed = max(0.0, now - self._started)
            target = elapsed + delta
            if target < 0 or (delta < 0 and elapsed < abs(delta)):
                target = 0.0
            if self._length and target >= self._length - 0.5:
                if self.paused:
                    target = max(0.0, self._length - 1.0)
                else:
                    self.next()
                    return
            moved = target - elapsed
            if self.paused:
                self._mci.seek(target)
                self._resume_from = target
            else:
                self._mci.play_from(target)
                now = self._clock()  # перемотка сама занимает до 0,1 с: звук пошёл только сейчас
            self._started = now - target
            self._generation += 1
            clock = self._clock()
            self._seek_total = (self._seek_total if clock - self._seek_at < SEEK_SHOW else 0.0) + moved
            self._seek_at = clock

    def seek_to(self, part: float) -> None:
        """Щёлкнули мышью по бегунку: встать на эту часть трека (0 … 1)."""
        with self._lock:
            if self.current is not None and self._length:
                now = self._paused_at if self.paused else self._clock()
                self.seek(part * self._length - max(0.0, now - self._started))

    def previous(self) -> None:
        """Как на плеере: если трек играет дольше пары секунд — сначала; иначе — предыдущий."""
        with self._lock:
            if self.current is None:
                return
            now = self._paused_at if self.paused else self._clock()
            if now - self._started > RESTART_WINDOW:
                self.restart()
                return
            if len(self._history) >= 2:
                self._history.pop()                  # текущий
                self._play(self._history.pop(), remember=True)
            else:
                self._play((self.current - 1) % len(self.tracks))

    def toggle_shuffle(self) -> None:
        with self._lock:
            self.shuffle = not self.shuffle
            self._save_state()

    def toggle_repeat(self) -> None:
        with self._lock:
            self.repeat_one = not self.repeat_one
            self._save_state()

    def _advance(self) -> None:
        """Трек доиграл сам: повтор или следующий."""
        if self.repeat_one and self.current is not None:
            self.restart()
        else:
            self.next()

    def play(self, index: int) -> bool:
        """Включить трек (выбрали в плеере): очередь после него играет заново."""
        with self._lock:
            self._queue_done = False
            return self._play(index)

    def _play(self, index: int, remember: bool = True) -> bool:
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
            self._sound = spectrum.load(self._sound_folder, self.tracks[index])
            self._length = self._mci.length() if hasattr(self._mci, "length") else 0.0
            if self._sound is not None:  # у MP3 с переменным битрейтом Windows ошибается с длиной в разы
                self._length = self._sound.seconds
            self._started = self._announce = self._clock()
            self._held = False
            self._resume_from = None
            self._last = self.tracks[index].name
            self._recent.append(self._last)
            if remember:
                self._history = (self._history + [index])[-HISTORY:]
            self._save_state()
            log.info("Музыка: %s", title_of(self.tracks[index]))
            self._ensure_thread()
            return True

    def coming(self) -> int | None:
        """Какой трек будет следующим, если это уже известно (при случайном порядке — нет)."""
        if self.current is None or self.repeat_one:
            return self.current
        queue = self.queue_indices()
        if queue and not self._queue_done:
            if self.current not in queue:
                return queue[0]
            place = queue.index(self.current) + 1
            if place < len(queue):
                return queue[place]
        return None if self.shuffle else (self.current + 1) % len(self.tracks)

    def next(self) -> None:
        with self._lock:
            i = self._next_index(self.current)
            if i is None:
                self.stop()
            else:
                self._play(i)

    def toggle_pause(self) -> None:
        with self._lock:
            self._generation += 1  # остановить затухание, если оно идёт
            self._held = False
            if self.current is None:
                self.next()
            elif self.paused:
                self._mci.volume(self._volume() * MUSIC_LEVEL)
                if self._resume_from is not None:  # на паузе перематывали: MCI после seek стоит — играем с места
                    self._mci.play_from(self._resume_from)
                    self._resume_from = None
                else:
                    self._mci.resume()
                self.playing, self.paused = True, False
                self._started += self._clock() - self._paused_at
            elif self.playing:
                self._mci.pause()
                self.playing, self.paused = False, True
                self._paused_at = self._clock()
                self._mci.volume(self._volume() * MUSIC_LEVEL)  # если пауза пришлась на затухание

    def stop(self) -> None:
        with self._lock:
            self._mci.close()
            self.playing = self.paused = False
            self.current = None
            self._generation += 1

    def _fade_out(self, generation: int, fade: float) -> None:
        """Плавно убавить и поставить на паузу — если за это время ничего не нажали и меню не открыли."""
        start = self._volume() * MUSIC_LEVEL
        steps = 12
        for k in range(steps - 1, -1, -1):
            time.sleep(fade / steps)
            with self._lock:
                if self._generation != generation:
                    return
                self._mci.volume(start * k / steps)
        with self._lock:
            if self._generation == generation and self.playing:
                self._mci.pause()
                self.playing, self.paused, self._held = False, True, True
                self._paused_at = self._clock()

    def apply_volume(self) -> None:
        with self._lock:
            if self.current is not None:
                self._mci.volume(self._volume() * MUSIC_LEVEL)

    def now_playing(self) -> dict | None:
        """Для карточки «Сейчас играет»: название, альбом, обложка, прогресс, разобранный звук.
        Меню спрашивает каждый кадр и ждать не должно: пока трек открывается или перематывается
        (до 0,2 с), ответ прежний — иначе в это время замирал бы весь экран."""
        if self._lock.acquire(blocking=False):
            try:
                self._card = self._describe()
            finally:
                self._lock.release()
        return self._card

    def _describe(self) -> dict | None:
        if self.current is None:
            return None
        track = self.tracks[self.current]
        if self._cover is None or self._cover[0] != track:
            self._cover = track, cover_of(track)
        now = self._paused_at if self.paused else self._clock()
        elapsed = max(0.0, now - self._started)
        if self._length:
            elapsed = min(elapsed, self._length)
        after = self.coming()
        return {"title": title_of(track), "album": album_of(track), "cover": self._cover[1],
                "elapsed": elapsed, "length": self._length, "paused": self.paused,
                "announce": self._announce, "shuffle": self.shuffle, "repeat_one": self.repeat_one,
                "seek_at": self._seek_at, "seek_total": self._seek_total,
                "sound": self._sound, "next": title_of(self.tracks[after]) if after is not None else ""}

    def label(self) -> str:
        if self.current is None:
            return ""
        state = "Пауза" if self.paused else "Сейчас играет"
        return f"{state}: {title_of(self.tracks[self.current])}"

    # --- меню открылось / закрылось ------------------------------------------

    def on_menu_open(self) -> None:
        """Меню открыли: продолжить трек, который стих при закрытии меню (с того же места)."""
        with self._lock:
            self._generation += 1  # затухание ещё идёт — отменяем
            normal = self._volume() * MUSIC_LEVEL
            if self.current is not None:
                if self.playing:                       # не успело стихнуть
                    self._mci.volume(normal)
                elif self.paused and self._held:       # стихло при закрытии меню
                    self._mci.volume(normal)
                    self._mci.resume()
                    self.playing, self.paused, self._held = True, False, False
                    self._started += self._clock() - self._paused_at
                    self._announce = self._clock()
                return                                 # пауза, которую поставили сами, — остаётся
            if self._resume_wanted:                    # программу перезапускали — тот же трек сначала
                self.rescan()
                last = next((i for i, p in enumerate(self.tracks) if p.name == self._last), None)
                i = last if last is not None else self._next_index(last)
                if i is not None:
                    self.play(i)

    def on_menu_close(self) -> None:
        with self._lock:
            self._resume_wanted = self.playing
            self._save_state()
            if self.playing:
                # стихает в фоне: закрытие меню (и запуск игры) не ждёт
                threading.Thread(target=self._fade_out, args=(self._generation, FADE), name="music-fade",
                                 daemon=True).start()

    # --- следим, когда трек доиграл -----------------------------------------

    def _ensure_thread(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._watch, name="music", daemon=True)
            self._thread.start()

    def _watch(self) -> None:
        while not self._stop.wait(self._poll):
            with self._lock:
                if self.playing and self._mci.mode() == "stopped":
                    self._advance()
                elif self.playing:
                    self._sync()

    def _sync(self) -> None:
        """Подправить часы трека по настоящему месту: звук начинает идти чуть позже команды."""
        position = getattr(self._mci, "position", None)
        real = position() if position is not None else None
        if not real:
            return  # ещё не заиграл
        off = self._clock() - self._started - real
        if abs(off) > SYNC:
            self._started += off if abs(off) > 0.25 else off * 0.6

    def close(self) -> None:
        self._stop.set()
        getattr(self._mci, "quit", self._mci.close)()

    # --- сохранение -----------------------------------------------------------

    def _load_state(self) -> None:
        if self.state_file is None or not self.state_file.is_file():
            return
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
            self.queue = [str(n) for n in raw.get("queue", [])][:QUEUE_MAX]
            self._resume_wanted = bool(raw.get("on", False))
            self._last = raw.get("last")
            self.shuffle = bool(raw.get("shuffle", True))
            self.repeat_one = bool(raw.get("repeat_one", False))
        except (OSError, ValueError, AttributeError) as e:
            log.warning("Не прочитать %s: %s", self.state_file, e)

    def _save_state(self) -> None:
        if self.state_file is None:
            return
        try:
            self.state_file.write_text(json.dumps({"queue": self.queue, "on": self._resume_wanted,
                                                   "last": self._last, "shuffle": self.shuffle,
                                                   "repeat_one": self.repeat_one}, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
        except OSError as e:
            log.warning("Не сохранить %s: %s", self.state_file, e)
