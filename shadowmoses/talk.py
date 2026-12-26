"""Как говорят Ди (spirit.py) и рация в «Змейке» (snake.py): слово за словом, и каждое впечатывается в строку.

Talk — очередь фраз: ✕ допечатывает фразу, потом — следующая; skip() — сразу к концу. Фраза — любой предмет с полем text;
если у него есть hit = True, это сильная фраза: она бьёт с размаху. layout() и write() раскладывают и рисуют слова.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

CPS = 32.0                   # букв в секунду
STOP, COMMA = 0.22, 0.10     # пауза после конца предложения и после запятой
POP, SLAM = 0.16, 0.20       # столько впечатывается обычное слово и слово сильной фразы
HOLD = 2.4                   # фраза сказана — через столько секунд следующая начнётся сама


def beats(text: str) -> tuple[list[float], float]:
    """Когда появляется каждое слово (секунды от начала фразы) и когда фраза сказана целиком."""
    starts, t, end = [], 0.0, 0.0
    for word in text.split():
        starts.append(t)
        end = t + len(word) / CPS
        t = end + 1 / CPS + (STOP if word[-1] in ".!?…" else COMMA if word[-1] in ",:;—" else 0.0)
    return starts, end


class Talk:
    """Разговор. Время идёт в step(); wait — столько секунд до первого слова (рация ещё открывается)."""

    def __init__(self, lines: list, wait: float = 0.0, hold: float | None = HOLD):
        self.lines = list(lines)
        self.hold = hold              # None — следующая фраза только по кнопке
        self.index = 0
        self.t = -wait                # секунда нынешней фразы
        self.done = False             # сказано всё, или разговор пропустили
        self.started = 0              # сколько фраз уже началось: по этому числу звучат голоса
        self.starts, self.end = beats(self.line.text)

    @property
    def line(self):
        return self.lines[self.index]

    @property
    def last(self) -> bool:
        return self.index == len(self.lines) - 1

    @property
    def typed(self) -> bool:
        """Фраза уже на экране целиком."""
        return self.t >= self.end + POP

    @property
    def speaking(self) -> bool:
        return not self.done and 0 <= self.t < self.end

    def step(self, dt: float) -> None:
        if self.done:
            return
        self.t += dt
        if self.t >= 0:
            self.started = max(self.started, self.index + 1)
        if self.hold is not None and not self.last and self.t >= self.end + self.hold:
            self._go(self.index + 1)

    def _go(self, index: int) -> None:
        self.index, self.t = index, 0.0
        self.starts, self.end = beats(self.line.text)

    def next(self) -> None:
        """✕: допечатать фразу; она уже вся на экране — следующая; была последней — разговор окончен."""
        if self.done or self.t < 0:
            return
        if not self.typed:
            self.t = self.end + POP
            self.starts = [min(start, self.t - SLAM) for start in self.starts]
        elif self.last:
            self.done = True
        else:
            self._go(self.index + 1)

    def skip(self, to_last: bool = False) -> None:
        """Пропустить разговор; to_last — но последнюю фразу всё-таки услышать."""
        if to_last and not self.last:
            self._go(len(self.lines) - 1)
        elif not to_last:
            self.done = True


# --- слова на экране ----------------------------------------------------------------

@dataclass(frozen=True)
class Row:
    text: str
    wide: float
    words: tuple       # слово, отступ от начала строки, ширина, где оно кончается в строке


def wrap(text: str, measure: Callable[[str], float], width: float) -> list[tuple[str, float]]:
    """Строки и их ширина: переносы считаем по целой фразе, чтобы слова не прыгали, пока она печатается."""
    lines, line = [], ""
    for word in text.split():
        test = f"{line} {word}".strip()
        if line and measure(test) > width:
            lines.append(line)
            line = word
        else:
            line = test
    return [(part, measure(part)) for part in lines + [line] if part]


def layout(text: str, measure: Callable[[str], float], width: float) -> list[Row]:
    """То же, но с местом каждого слова: пока слово впечатывается, оно рисуется отдельно от строки."""
    rows = []
    for line, wide in wrap(text, measure, width):
        words, end = [], 0
        for word in line.split():
            end = line.index(word, end) + len(word)
            size = measure(word)
            words.append((word, measure(line[:end]) - size, size, end))
        rows.append(Row(line, wide, tuple(words)))
    return rows


def mix(a: tuple, b: tuple, k: float) -> tuple:
    """Цвет между a (k = 0) и b (k = 1)."""
    k = min(1.0, max(0.0, k))
    return tuple(round(p + (q - p) * k) for p, q in zip(a, b))


def slam(age: float, long: float, power: float) -> float:
    """Размер того, что впечатывается: влетает крупным, чуть проседает и встаёт на место (1.0)."""
    k = age / long
    if k >= 1.6 or k < 0:
        return 1.0 if k >= 0 else 1.0 + power
    return 1.0 + power * (1 - k) ** 3 if k < 1 else 1.0 - 0.10 * min(1.0, power) * math.sin(math.pi * (k - 1) / 0.6)


def write(g, rows: list[Row], starts: list[float], t: float, font, paint: Callable[[tuple, float], int], colour: tuple,
          hot: tuple, x: float, y: float, leading: float, centre: bool = False, strong: bool = False) -> None:
    """Фраза на секунде t. paint(цвет, 0…1) — цвет GDI+; новое слово вспыхивает цветом hot и садится в строку.
    x — левый край, а если centre — середина строк."""
    long, power, i = (SLAM, 1.15, 0) if strong else (POP, 0.42, 0)
    settled = long * 1.6 if strong else long
    with g.even_text():
        for n, row in enumerate(rows):
            left, top = (x - row.wide / 2 if centre else x), y + n * leading
            ready, fresh = 0, []
            for word, shift, wide, end in row.words:
                age = t - starts[i]
                i += 1
                if age < 0:
                    break
                if age >= settled:
                    ready = end
                else:
                    fresh.append((word, left + shift + wide / 2, wide, age))
            if ready:
                g.text(row.text[:ready], font, paint(colour, 1.0), left, top, row.wide + leading, leading)
            for word, middle, wide, age in fresh:
                with g.at(middle, top + leading / 2, slam(age, long, power)):
                    g.text(word, font, paint(mix(hot, colour, age / long - 0.25), min(1.0, 0.35 + age / long)),
                           -wide / 2, -leading / 2, wide + leading, leading)
