"""Кот: если в главном меню долго ничего не нажимать, по нижнему краю экрана проходит чёрный кот.

Посередине садится и смотрит на вас, потом идёт дальше. Нажали кнопку, пока он на экране, — замирает и убегает.
Рисуем его сами из плавных фигур; размеры — в своих единицах: лапы на высоте 0, вверх — минус, нос смотрит вправо.
"""

from __future__ import annotations

import logging
import math
import random
from typing import Callable

from .gdip import argb

log = logging.getLogger(__name__)

AFTER = 30.0          # столько секунд меню не трогают — и кот выходит
AGAIN = 75.0          # ушёл — следующий раз не раньше чем через столько
SPEED = 88.0          # идёт (единиц экрана 1280 × 720 в секунду)
RUN = 640.0           # убегает
SIT = 6.0             # сидит посередине
STARE = 0.55          # спугнули: замер и смотрит
TURN = 0.30           # садится или встаёт
SIZE = 0.92           # единиц экрана в единице кота
FLOOR = 7.0           # лапы — на столько выше нижнего края экрана
STEP = 34.0           # длина шага одной лапы
PRINT_LIFE = 3.2      # следы светятся столько секунд
WIDTH = 95.0          # столько кот занимает от середины в каждую сторону (с хвостом)

FUR = (9, 13, 27)
FUR_FAR = (6, 9, 20)      # дальние лапы
RIM = (126, 164, 232)     # свет по контуру: чёрный кот на тёмном фоне иначе не виден
EYE = (255, 214, 92)
NOSE = (228, 142, 150)
TRACE = (120, 176, 255)

AWAY, WALK, SITTING, STARING, RUNNING = "away", "walk", "sit", "stare", "run"


class Cat:
    """Живёт в потоке отрисовки: каждый кадр — follow(), потом draw(). Снаружи меняется только idle."""

    def __init__(self, on_scared: Callable[[], None] = lambda: None, rng: random.Random | None = None):
        self.on_scared = on_scared
        self.idle: float | None = None   # сколько секунд не трогают главное меню; None — открыто не оно
        self.state = AWAY
        self.x = 0.0
        self.way = 1                     # 1 — идёт вправо, -1 — влево
        self.phase = 0.0                 # шаг: 1.0 — полный цикл лап
        self.time = 0.0                  # сколько длится нынешнее состояние
        self._rest = 0.0                 # до следующего выхода не меньше стольких секунд
        self._sat = False
        self._seen = 0.0
        self._prints: list[list[float]] = []
        self._rng = rng or random.Random()

    @property
    def visible(self) -> bool:
        return self.state != AWAY or bool(self._prints)

    def wait(self, seconds: float) -> None:
        """Не выходить ещё хотя бы столько секунд."""
        self._rest = max(self._rest, seconds)

    def _go(self, state: str) -> None:
        self.state, self.time = state, 0.0

    def follow(self, width: float, dt: float) -> None:
        """Шаг времени; width — ширина экрана в единицах 1280 × 720 (у широкого экрана она больше)."""
        self.time += dt
        self._rest = max(0.0, self._rest - dt)
        for mark in self._prints:
            mark[2] += dt
        self._prints = [m for m in self._prints if m[2] < PRINT_LIFE]
        idle, before = self.idle, self._seen
        self._seen = idle if idle is not None else 0.0
        if self.state == AWAY:
            if idle is not None and idle >= AFTER and self._rest <= 0:
                self.way = self._rng.choice((1, -1))
                self.x = -WIDTH if self.way > 0 else width + WIDTH
                self._sat = False
                self._go(WALK)
            return
        if idle is None:  # нажали ✕, ○ или R2 — открылось что-то другое: убегает сразу, не замирая
            if self.state in (WALK, SITTING):
                self.on_scared()
            if self.state != RUNNING:
                self._go(RUNNING)
        elif idle < before and self.state in (WALK, SITTING):  # нажали кнопку
            if WIDTH * 0.3 < self.x < width - WIDTH * 0.3:
                self._go(STARING)
                self.on_scared()
            else:
                self._go(RUNNING)
        if self.state == WALK:
            self._move(SPEED * min(1.0, 0.25 + self.time * 1.5), dt)
            if not self._sat and (self.x - width * 0.5) * self.way >= 0:
                self._sat = True
                self._go(SITTING)
        elif self.state == SITTING and self.time >= SIT:
            self._go(WALK)
        elif self.state == STARING and self.time >= STARE:
            self.way = 1 if self.x > width / 2 else -1  # к ближнему краю
            self._go(RUNNING)
        elif self.state == RUNNING:
            self._move(RUN * min(1.0, 0.35 + self.time * 4), dt)
        if self.x < -WIDTH * 1.05 or self.x > width + WIDTH * 1.05:
            self._rest = AGAIN
            self._go(AWAY)

    def vanish(self) -> None:
        """Окно меню спрятали: в следующий раз кот начнёт с чистого листа, а не продолжит бежать."""
        if self.visible:
            self._prints, self._rest, self._seen = [], AGAIN, 0.0
            self._go(AWAY)

    def _move(self, speed: float, dt: float) -> None:
        self.x += self.way * speed * dt
        before = self.phase
        stride = STEP * (2 if self.state == WALK else 4.4) * SIZE
        self.phase += speed * dt / stride
        if self.state == WALK and int(before * 2) != int(self.phase * 2):  # лапа встала — остаётся след
            self._prints.append([self.x + self.way * (18 if int(self.phase * 2) % 2 else -24), self.way, 0.0])

    # --- рисование ------------------------------------------------------------

    def draw(self, g, width: int, height: int, s: float, alpha: float = 1.0) -> None:
        if not self.visible or alpha <= 0.01:
            return
        ground = height - FLOOR * s
        for i, (x, way, age) in enumerate(self._prints):
            k = alpha * min(1.0, age / 0.25) * (1 - age / PRINT_LIFE) ** 1.5
            with g.at(x * s, ground + (1.5 if i % 2 else -1.5) * s, s * way * 0.9, s * 0.42, turn=0):
                _print(g, argb(round(170 * k), *TRACE))
        if self.state == AWAY:
            return
        kx = ky = SIZE * s
        sitting = self.state == SITTING or (self.state == STARING and self._sat and self.time < STARE)
        if self.state == SITTING:  # садится и встаёт: на миг приседает и меняет позу
            t = min(self.time, SIT - self.time)
            ky *= 1 - 0.16 * math.sin(math.pi * min(1.0, t / TURN))
            sitting = t > TURN / 2
        elif self.state == RUNNING:
            kx, ky = kx * 1.1, ky * (0.93 + 0.05 * math.sin(self.phase * 2 * math.pi))
        elif self.state == STARING:
            ky *= 1 + 0.10 * math.exp(-self.time * 9)
        for layer in (True, False):  # сначала светлый контур, потом сам кот: контур виден только снаружи
            with g.at(self.x * s, ground, kx * self.way, ky):
                if sitting:
                    self._sit(g, alpha, layer)
                else:
                    self._walk(g, alpha, layer)

    def _ink(self, alpha: float, rim: bool, far: bool = False) -> int:
        colour = RIM if rim else FUR_FAR if far else FUR
        return argb(round((150 if rim else 255) * alpha), *colour)

    def _walk(self, g, alpha: float, rim: bool) -> None:
        run = self.state == RUNNING
        still = self.state == STARING
        phase, more = self.phase * 2 * math.pi, 3.0 if rim else 0.0
        reach, lift = (31, 17) if run else (0, 0) if still else (15, 7)
        bob = (3.2 if run else 1.1) * math.sin(phase * 2) * (0 if still else 1)
        ink = self._ink(alpha, rim)
        # хвост: поднят и покачивается; на бегу вытянут назад, от испуга распушился
        sway = math.sin(phase * 0.5 + self.time) * 6
        if run:
            tail = [(-38, -36 + bob), (-58, -42), (-76, -40 + sway), (-94, -46 + sway)]
        else:
            tail = [(-38, -37 + bob), (-54, -41), (-65, -56), (-64 + sway * 0.4, -74), (-56 + sway, -88)]
        g.curve(tail, ink, (13 if still else 7.5) + more)
        # лапы: дальняя пара сдвинута на полшага, задние — на четверть
        for x0, shift, far in ((23, math.pi, True), (-29, math.pi * 1.5, True), (25, 0.0, False), (-31, math.pi / 2, False)):
            if run:
                shift = (0.0 if x0 > 0 else math.pi) + (0.5 if far else 0.0)
            swing = phase + shift
            foot = (x0 + reach * math.cos(swing) + (0 if still else 2), -max(0.0, -math.sin(swing)) * lift)
            back = x0 < 0
            knee = ((x0 + foot[0]) / 2 + (-6 if back else 4), -13 + foot[1] * 0.5)
            g.curve([(x0 + (-3 if back else 0), -29 + bob), knee, (foot[0], foot[1] - 3.6), (foot[0] + 4, foot[1] - 3.2)],
                    self._ink(alpha, rim, far), (13 if back else 11) + more, tension=0.35)
        body = [(35, -38 + bob), (24, -48 + bob), (4, -46 + bob * 0.6), (-16, -47 + bob * 0.8), (-32, -48 + bob),
                (-41, -39 + bob), (-39, -27 + bob), (-26, -22 + bob), (-6, -26 + bob), (12, -23 + bob), (28, -21 + bob)]
        g.curve([(24, -37 + bob), (38, -50 + bob * 0.7 + (4 if run else 0))], ink, 19 + more)  # шея
        g.blob(body, ink)
        if rim:
            g.curve(body, ink, more, closed=True)
        look = still or self.state == SITTING  # повернул морду к нам
        self._head(g, 43, -56 + bob * 0.7 + (6 if run else 0), alpha, rim, look, wide=still, size=0.9)

    def _sit(self, g, alpha: float, rim: bool) -> None:
        still = self.state == STARING
        more = 3.0 if rim else 0.0
        ink = self._ink(alpha, rim)
        sway = math.sin(self.time * 1.7)
        g.curve([(-14, -8), (-36, -4), (-52, -7 - 2 * sway), (-64, -16 - 7 * sway), (-60, -26 - 9 * sway)], ink,
                (12 if still else 7.5) + more)
        body = [(0, -60), (15, -50), (22, -30), (25, -10), (17, -1), (0, 0), (-17, -1), (-25, -10), (-22, -30),
                (-15, -50)]
        g.blob(body, ink)
        if rim:
            g.curve(body, ink, more, closed=True)
        for x in (-8, 8):
            g.ellipse(ink, x, -4.5, 6.2 + more / 2)
        if not rim:
            for x in (-8, 8):
                g.curve([(x * 0.9, -34), (x, -20), (x, -10)], argb(round(70 * alpha), *RIM), 1.4)
        breath = 0.6 * math.sin(self.time * 2.4)
        self._head(g, 0, -69 - breath, alpha, rim, True, wide=still)

    def _head(self, g, x: float, y: float, alpha: float, rim: bool, front: bool, wide: bool = False,
              size: float = 1.0) -> None:
        more = 1.5 if rim else 0.0
        ink = self._ink(alpha, rim)
        with g.at(x, y, size):
            tilt = 0.0 if wide else math.sin(self.time * 0.9) * 1.2
            for side in (-1, 1):  # уши
                ear = [(side * 15.5, -8), (side * (15.5 + tilt * 0.4), -25), (side * 3.5, -14)] if front else \
                    [(side * 7 - 6, -10), (side * 7 - 3, -25), (side * 7 + 6, -11)]
                g.polygon(ear, fill=ink, outline=ink, width=2.5 + 2 * more)
            face = [(0, -15.5), (13, -11.5), (17.5, 0), (12, 10.5), (0, 14), (-12, 10.5), (-17.5, 0), (-13, -11.5)]
            g.blob(face, ink)
            if rim:
                g.curve(face, ink, 2 * more, closed=True)
            if not front:
                g.ellipse(ink, 13, 5, 6.5 + more)  # мордочка сбоку
            if rim:
                return
            blink = self._blink()
            eyes = ((-7.5, -1.5), (7.5, -1.5)) if front else ((8.5, -2.5),)
            big = 5.6 if wide else 4.6
            for ex, ey in eyes:
                g.glow(argb(round(90 * alpha), *EYE), ex, ey, 11)
                with g.at(ex, ey, 1.0, 1.0 if wide else blink):
                    g.ellipse(argb(round(255 * alpha), *EYE), 0, 0, big)
                    with g.at(0, 0, 0.62 if wide else 0.34, 0.94):
                        g.ellipse(argb(round(255 * alpha), 14, 12, 10), 0, 0, big * 0.86)
                    g.ellipse(argb(round(220 * alpha), 255, 255, 255), -1.3, -1.6, 1.0)
            nose = (0, 5.2) if front else (19, 3)
            g.ellipse(argb(round(235 * alpha), *NOSE), *nose, 1.9)
            hair = argb(round(120 * alpha), *RIM)
            for side in ((-1, 1) if front else (1,)):
                for lean in (-2.6, 0.6, 3.6):
                    x0 = side * 7 if front else 14
                    g.line(hair, x0, 6 + lean * 0.4, x0 + side * 15, 5 + lean * 1.7, 0.8)

    def _blink(self) -> float:
        """Моргает раз в несколько секунд: насколько открыты глаза."""
        t = (self.time + self.phase) % 3.4
        return 1.0 if t > 0.22 else 0.12 + 0.88 * abs(t - 0.11) / 0.11


def _print(g, colour: int) -> None:
    """След лапы."""
    g.ellipse(colour, 0, 0, 3.4)
    for x, y in ((3.2, -4.6), (6.0, -1.6), (6.0, 1.8), (3.2, 4.6)):
        g.ellipse(colour, x, y, 1.5)
