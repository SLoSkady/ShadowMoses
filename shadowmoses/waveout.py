"""Звук из памяти с часами: можно спросить, какая секунда сейчас слышна.

Обычный PlaySound этого не умеет, а у заставки удар на экране и удар в колонках должны совпасть.
Звук начинает играть не сразу (у каждой звуковой карты своя задержка), поэтому картинка идёт по его часам.
"""

from __future__ import annotations

import ctypes
import io
import logging
import threading
import wave
from ctypes import wintypes as wt

log = logging.getLogger(__name__)
winmm = ctypes.WinDLL("winmm")

WAVE_MAPPER = 0xFFFFFFFF
TIME_BYTES = 4
LOOP = 0x4 | 0x8          # WHDR_BEGINLOOP | WHDR_ENDLOOP: один и тот же кусок по кругу


class WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("tag", wt.WORD), ("channels", wt.WORD), ("rate", wt.DWORD), ("bytes_per_second", wt.DWORD),
                ("block", wt.WORD), ("bits", wt.WORD), ("extra", wt.WORD)]


class WAVEHDR(ctypes.Structure):
    _fields_ = [("data", ctypes.c_void_p), ("length", wt.DWORD), ("recorded", wt.DWORD), ("user", ctypes.c_void_p),
                ("flags", wt.DWORD), ("loops", wt.DWORD), ("next", ctypes.c_void_p), ("reserved", ctypes.c_void_p)]


class MMTIME(ctypes.Structure):
    _fields_ = [("type", wt.UINT), ("value", wt.DWORD), ("rest", wt.DWORD)]


winmm.waveOutOpen.argtypes = [ctypes.POINTER(ctypes.c_void_p), wt.UINT, ctypes.POINTER(WAVEFORMATEX),
                              ctypes.c_void_p, ctypes.c_void_p, wt.DWORD]
for _name in ("waveOutPrepareHeader", "waveOutUnprepareHeader", "waveOutWrite"):
    getattr(winmm, _name).argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wt.UINT]
winmm.waveOutGetPosition.argtypes = [ctypes.c_void_p, ctypes.POINTER(MMTIME), wt.UINT]
winmm.waveOutReset.argtypes = [ctypes.c_void_p]
winmm.waveOutClose.argtypes = [ctypes.c_void_p]


class WaveOut:
    """Один звук (WAV, 16-битный PCM) на звуковой карте по умолчанию. loop — играть по кругу, пока не остановят."""

    def __init__(self, data: bytes, loop: bool = False):
        self._loop = loop
        with wave.open(io.BytesIO(data)) as w:
            self.rate, self.channels, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
            pcm = w.readframes(w.getnframes())
        if width != 2:
            raise ValueError("нужен 16-битный звук")
        self._block = self.channels * width
        self.length = len(pcm) / self._block / self.rate
        self._pcm = ctypes.create_string_buffer(pcm, len(pcm))
        self._header = WAVEHDR(ctypes.addressof(self._pcm), len(pcm))
        self._handle: ctypes.c_void_p | None = None
        self._lock = threading.Lock()

    def start(self) -> bool:
        """Начать играть. False — звуковой карты нет или она занята."""
        fmt = WAVEFORMATEX(1, self.channels, self.rate, self.rate * self._block, self._block, 16, 0)
        handle = ctypes.c_void_p()
        code = winmm.waveOutOpen(ctypes.byref(handle), WAVE_MAPPER, ctypes.byref(fmt), None, None, 0)
        if code != 0:
            log.info("Звук заставки: нет звукового устройства (код %d)", code)
            return False
        size = ctypes.sizeof(WAVEHDR)
        ready = winmm.waveOutPrepareHeader(handle, ctypes.byref(self._header), size) == 0
        if ready and self._loop:
            self._header.flags |= LOOP
            self._header.loops = 0xFFFFFFFF
        if not ready or winmm.waveOutWrite(handle, ctypes.byref(self._header), size) != 0:
            winmm.waveOutReset(handle)
            winmm.waveOutClose(handle)
            return False
        self._handle = handle
        return True

    def position(self) -> float | None:
        """Сколько секунд уже прозвучало; None — звук не играет."""
        with self._lock:
            if self._handle is None:
                return None
            t = MMTIME(TIME_BYTES)
            if winmm.waveOutGetPosition(self._handle, ctypes.byref(t), ctypes.sizeof(MMTIME)) != 0 \
                    or t.type != TIME_BYTES:
                return None
            return t.value / self._block / self.rate

    def stop(self) -> None:
        """Замолчать и освободить звуковую карту."""
        with self._lock:
            handle, self._handle = self._handle, None
        if handle is not None:
            winmm.waveOutReset(handle)
            winmm.waveOutUnprepareHeader(handle, ctypes.byref(self._header), ctypes.sizeof(WAVEHDR))
            winmm.waveOutClose(handle)
