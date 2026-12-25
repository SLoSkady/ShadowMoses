"""Разобранный заранее звук трека: столбики эквалайзера по кадрам и форма всего трека.

Файлы «<имя трека с расширением>.eq» делает отдельный скрипт оформления (на консоли считать спектр нечем:
звук играет сама Windows). Внутри: «SMEQ», версия, кадров в секунду, полос, точек формы, число кадров
и размер исходного файла; дальше форма трека и кадры подряд — по байту на полосу, от басов к верхам.
Нет файла или музыку заменили другой с тем же именем — трек просто играет без своего эквалайзера.
"""

from __future__ import annotations

import logging
import struct
from pathlib import Path

log = logging.getLogger(__name__)

HEADER = struct.Struct("<4sBBBBII")
MAGIC, VERSION = b"SMEQ", 1
PEAK_LOOK = 24        # на столько кадров назад смотрим, откуда падают верхушки
PEAK_FALL = 0.0011    # как быстро они падают (доля высоты на кадр в квадрате)


class Spectrum:
    """Эквалайзер одного трека. Уровни — от 0 до 1."""

    def __init__(self, data: bytes):
        magic, version, self.fps, self.bands, points, self.frames, self.source_size = HEADER.unpack_from(data)
        if magic != MAGIC or version != VERSION or not (self.fps and self.bands and points and self.frames):
            raise ValueError("не похоже на разобранный звук")
        start = HEADER.size + points
        if len(data) < start + self.frames * self.bands:
            raise ValueError("файл обрезан")
        self.seconds = self.frames / self.fps  # длина трека
        self.shape = self._stretched(data[HEADER.size:start])
        self._levels = memoryview(data)[start:start + self.frames * self.bands]

    @staticmethod
    def _stretched(raw: bytes) -> list[float]:
        """Форма трека для показа: громкие с начала до конца треки — не сплошной брусок, видны припев и затишья."""
        values = sorted(raw)
        top = values[-1] or 1
        low = min(values[len(values) // 12], top * 0.62)
        return [max(0.05, 0.16 + 0.84 * (v - low) / (top - low)) if v > low else max(0.05, 0.16 * v / low) if low else 0.05
                for v in raw]

    def _frame(self, index: int) -> memoryview:
        index = min(max(index, 0), self.frames - 1)
        return self._levels[index * self.bands:(index + 1) * self.bands]

    def levels(self, seconds: float) -> list[float]:
        """Высота столбиков в этот момент трека (между кадрами — плавно)."""
        at = max(0.0, seconds) * self.fps
        k = at - int(at)
        a, b = self._frame(int(at)), self._frame(int(at) + 1)
        return [(x + (y - x) * k) / 255 for x, y in zip(a, b)]

    def peaks(self, seconds: float, levels: list[float]) -> list[float]:
        """Верхушки: взлетают вместе со столбиком, замирают и медленно падают. Считаются по самому треку,
        а не копятся, поэтому после перемотки сразу стоят там, где надо."""
        at = max(0.0, seconds) * self.fps
        tops = list(levels)
        for back in range(1, PEAK_LOOK + 1):
            index = int(at) - back
            if index < 0:
                break
            fall = PEAK_FALL * (at - index) ** 2
            for i, v in enumerate(self._frame(index)):
                v = v / 255 - fall
                if v > tops[i]:
                    tops[i] = v
        return tops


def load(folder: Path | None, track: Path) -> Spectrum | None:
    """Разобранный звук этого трека; None — его нет или он от другого файла."""
    if folder is None:
        return None
    path = folder / f"{track.name}.eq"
    try:
        found = Spectrum(path.read_bytes())
        if found.source_size != track.stat().st_size:
            log.info("Эквалайзер %s — от другого файла", path.name)
            return None
        return found
    except FileNotFoundError:
        return None
    except (OSError, ValueError, struct.error) as e:
        log.warning("Эквалайзер %s: %s", path.name, e)
        return None
