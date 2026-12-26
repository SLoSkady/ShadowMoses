"""Смеситель звуков для мини-игр: выстрел, взрыв и бонус слышны вместе.

Обычный splash.play (PlaySound) умеет только один звук за раз: новый обрывает прежний. Здесь — один поток и один
waveOut: каждые 20 мс поток складывает всё, что сейчас звучит, и отдаёт звуковой карте. Складывает audioop, он на С.
Нет audioop (в Python 3.13 его убрали) или звуковой карты — звуки по одному играет fallback, обычно splash.play.
"""

from __future__ import annotations

import ctypes
import io
import logging
import threading
import time
import warnings
import wave
from ctypes import wintypes as wt
from typing import Callable, Iterable

from .waveout import WAVE_MAPPER, WAVEFORMATEX, WAVEHDR, winmm

try:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # в Python 3.13 этого модуля уже нет
        import audioop
except ImportError:
    audioop = None

log = logging.getLogger(__name__)
kernel32 = ctypes.WinDLL("kernel32")
kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
kernel32.CreateEventW.restype = ctypes.c_void_p
kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, wt.DWORD]
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

RATE, FRAME = 44100, 4             # отсчётов в секунду, байт в одном: стерео по 16 бит
BLOCK = RATE // 50 * FRAME         # 20 мс звука
BUFFERS = 3                        # столько кусков ждут своей очереди в звуковой карте: 60 мс запаса
VOICES = 14                        # больше звуков сразу не складываем: самые старые замолкают
SAME = 0.03                        # тот же звук второй раз за столько секунд — это один звук, а не вдвое громче
CALLBACK_EVENT = 0x00050000
IN_QUEUE = 0x10


class Speaker:
    """Звуковая карта: write() отдаёт ей 20 мс звука, а когда все буферы заняты — ждёт, пока освободится один."""

    def __init__(self):
        self._event = kernel32.CreateEventW(None, False, False, None)
        fmt = WAVEFORMATEX(1, 2, RATE, RATE * FRAME, FRAME, 16, 0)
        self._handle = ctypes.c_void_p()
        code = winmm.waveOutOpen(ctypes.byref(self._handle), WAVE_MAPPER, ctypes.byref(fmt), self._event, None,
                                 CALLBACK_EVENT)
        if code != 0:
            kernel32.CloseHandle(self._event)
            raise OSError(f"нет звукового устройства (код {code})")
        self._data = [ctypes.create_string_buffer(BLOCK) for _ in range(BUFFERS)]
        self._heads = [WAVEHDR(ctypes.addressof(data), BLOCK) for data in self._data]
        for head in self._heads:
            winmm.waveOutPrepareHeader(self._handle, ctypes.byref(head), ctypes.sizeof(WAVEHDR))

    def _wait(self, ready: Callable[[], object], seconds: float) -> bool:
        end = time.monotonic() + seconds
        while not ready():
            if time.monotonic() > end:
                return False
            kernel32.WaitForSingleObject(self._event, 50)
        return True

    def write(self, block: bytes) -> None:
        free = lambda: next((i for i, head in enumerate(self._heads) if not head.flags & IN_QUEUE), None)  # noqa: E731
        if not self._wait(lambda: free() is not None, 1.0):
            raise OSError("звуковая карта не отвечает")
        i = free()
        ctypes.memmove(self._data[i], block, BLOCK)
        code = winmm.waveOutWrite(self._handle, ctypes.byref(self._heads[i]), ctypes.sizeof(WAVEHDR))
        if code != 0:
            raise OSError(f"звуковая карта отключилась (код {code})")

    def close(self) -> None:
        """Доиграть то, что уже отдано, и отпустить звуковую карту."""
        self._wait(lambda: not any(head.flags & IN_QUEUE for head in self._heads), 0.3)
        winmm.waveOutReset(self._handle)
        for head in self._heads:
            winmm.waveOutUnprepareHeader(self._handle, ctypes.byref(head), ctypes.sizeof(WAVEHDR))
        winmm.waveOutClose(self._handle)
        kernel32.CloseHandle(self._event)


def decode(data: bytes, gain: float) -> bytes:
    """WAV → сырой звук для смесителя: 44,1 кГц, стерео, 16 бит, уже нужной громкости."""
    with wave.open(io.BytesIO(data)) as w:
        channels, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
        pcm = w.readframes(w.getnframes())
    if width != 2 or channels not in (1, 2):
        raise ValueError(f"нужен 16-битный звук, моно или стерео, а здесь {width * 8} бит, каналов {channels}")
    if channels == 1:
        pcm = audioop.tostereo(pcm, 2, 1, 1)
    if rate != RATE:
        pcm = audioop.ratecv(pcm, 2, 2, rate, RATE, None)[0]
    return pcm if gain == 1.0 else audioop.mul(pcm, 2, gain)


class Mixer:
    """play() только ставит звук в очередь — читает, складывает и ждёт звуковую карту отдельный поток.

    load(имя) → WAV или None (такого звука нет: тишина); volume — общая громкость, 0…1; names — прочитать заранее,
    чтобы первый выстрел не опоздал; fallback(имя) — кто играет, если смешивать нечем или не на чем."""

    def __init__(self, load: Callable[[str], bytes | None], volume: float = 1.0,
                 fallback: Callable[[str], None] | None = None, names: Iterable[str] = (),
                 speaker: Callable[[], Speaker] = Speaker):
        self._load, self._volume, self._fallback = load, max(0.0, min(1.0, volume)), fallback or (lambda name: None)
        self._names, self._speaker = tuple(names), speaker
        self._ready: dict[tuple[str, float], bytes] = {}   # уже прочитанные звуки: (имя, громкость) → звук
        self._queue: list[tuple[str, float]] = []
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._closed = False
        self._broken = audioop is None
        self._thread: threading.Thread | None = None
        if not self._broken:
            self._thread = threading.Thread(target=self._run, name="mixer", daemon=True)
            self._thread.start()

    def __enter__(self) -> Mixer:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def play(self, name: str, gain: float = 1.0) -> None:
        if self._closed:
            return
        now = time.monotonic()
        if now - self._last.get(name, -1.0) < SAME:
            return
        self._last[name] = now
        with self._lock:
            if not self._broken:
                self._queue.append((name, round(gain, 2)))
                self._wake.set()
                return
        self._fallback(name)

    def close(self) -> None:
        """Замолчать. Возвращается сразу: последние звуки гаснут уже без нас."""
        self._closed = True
        self._wake.set()

    # --- поток ------------------------------------------------------------------

    def _run(self) -> None:
        speaker, voices = None, []                         # voices: [звук, сколько байт уже сыграно]
        try:
            for name in self._names:
                self._sound(name, 1.0)
            while not self._closed:
                with self._lock:
                    fresh, self._queue = self._queue, []
                    self._wake.clear()
                voices += [[pcm, 0] for pcm in (self._sound(*one) for one in fresh) if pcm]
                del voices[:-VOICES]
                if not voices:                             # тихо: звуковую карту не тревожим, спим до следующего звука
                    if not self._closed:                   # закрыли прямо сейчас — будить уже некому
                        self._wake.wait()
                    continue
                if speaker is None:
                    try:
                        speaker = self._speaker()
                    except OSError as e:
                        log.info("Смеситель: %s", e)
                        self._give_up(fresh)
                        return
                speaker.write(mix(voices))
            for k in (0.7, 0.4, 0.15):                     # закрывают посреди взрыва: гаснем, а не щёлкаем
                if speaker is not None and voices:
                    speaker.write(audioop.mul(mix(voices), 2, k))
        except Exception:
            log.exception("Смеситель звуков")
            self._give_up([])
        finally:
            if speaker is not None:
                speaker.close()

    def _give_up(self, waiting: list[tuple[str, float]]) -> None:
        """Дальше звуки играет fallback — и те, что уже ждали."""
        with self._lock:
            self._broken, waiting, self._queue = True, waiting + self._queue, []
        for name, _gain in waiting[-1:]:
            self._fallback(name)

    def _sound(self, name: str, gain: float) -> bytes:
        key = (name, gain)
        if key not in self._ready:
            pcm = b""
            try:
                data = self._load(name)
                pcm = decode(data, self._volume * gain) if data else b""
            except Exception as e:                         # испорченный файл — просто тишина вместо этого звука
                log.warning("Смеситель: звук %s: %s", name, e)
            self._ready[key] = pcm
        return self._ready[key]


def mix(voices: list[list]) -> bytes:
    """Следующие 20 мс: сумма всех звуков. Те, что кончились, убирает из voices."""
    out = bytes(BLOCK)
    for voice in voices:
        part = voice[0][voice[1]:voice[1] + BLOCK]
        voice[1] += BLOCK
        out = audioop.add(out, part if len(part) == BLOCK else part.ljust(BLOCK, b"\0"), 2)
    voices[:] = [voice for voice in voices if voice[1] < len(voice[0])]
    return out
