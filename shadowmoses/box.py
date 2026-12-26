"""Коробка: ещё один гость главного меню. По нижнему краю экрана крадётся картонная коробка, а под ней — ботинки.

Пройдёт немного, опустится на пол и осмотрится через прорезь. Нажали кнопку — «!»: коробка замирает (просто коробка!),
а через пару секунд убегает. Guests выпускает гостей по очереди: сначала коробка, в следующий раз — кот (cat.Cat).
Рисуем сами; размеры — в своих единицах: пол на высоте 0, вверх — минус.
"""

from __future__ import annotations

import logging
import math
import random
from typing import Callable

from .gdip import argb

log = logging.getLogger(__name__)

AFTER = 30.0            # столько секунд меню не трогают — и коробка выходит
AGAIN = 75.0            # ушла — следующий раз не раньше чем через столько
NEXT = 16.0             # а другой гость может выйти уже через столько
SPEED = 112.0           # крадётся (единиц экрана 1280 × 720 в секунду)
RUN = 460.0             # убегает
STEPS = (1.5, 2.6)      # крадётся без остановки столько секунд (от и до)
LOOKS = (1.1, 1.9)      # сидит на полу и осматривается
FREEZE = 2.2            # спугнули: прикидывается обычной коробкой
FREEZE_MAX = 5.0        # даже если всё это время жмут кнопки
SIGN = 1.25             # столько виден «!»
SIZE = 0.98             # единиц экрана в единице коробки
FLOOR = 7.0             # пол — на столько выше нижнего края экрана
LIFT = 21.0             # на ходу приподнята на столько
STRIDE, RUN_STRIDE = 60.0, 100.0  # путь за два шага: крадётся, бежит (в единицах коробки)
WIDTH = 78.0            # столько места занимает от середины в каждую сторону
DUST_LIFE = 0.7

CARD, CARD_TOP, CARD_DARK, CARD_EDGE = (198, 150, 96), (226, 184, 130), (142, 100, 58), (92, 62, 34)
TAPE, INK, RIM = (240, 220, 180), (104, 70, 38), (126, 164, 232)
BOOT, SOLE, TROUSERS = (58, 72, 100), (24, 32, 50), (84, 104, 136)
SKIN, CLOTH, WHITE, IRIS = (196, 150, 118), (44, 60, 72), (246, 246, 238), (52, 92, 128)
ALARM = (255, 86, 66)
LABEL = "ПРОСТО КОРОБКА"
FONT = ("Bahnschrift SemiBold SemiCondensed", "Bahnschrift", "Segoe UI Semibold", "Segoe UI")

AWAY, SNEAK, LOOK, FROZEN, RUNNING = "away", "sneak", "look", "frozen", "run"


class Box:
    """Живёт в потоке отрисовки: каждый кадр — follow(), потом draw(). Снаружи меняется только idle."""

    def __init__(self, on_spotted: Callable[[], None] = lambda: None, rng: random.Random | None = None):
        self.on_spotted = on_spotted
        self.idle: float | None = None   # сколько секунд не трогают главное меню; None — открыто не оно
        self.state = AWAY
        self.x = 0.0
        self.way = 1                     # 1 — крадётся вправо, -1 — влево
        self.phase = 0.0                 # шаг: 1.0 — оба ботинка переступили
        self.time = 0.0                  # сколько длится нынешнее состояние
        self.lift = 0.0                  # 0 — стоит на полу, 1 — приподнята
        self.sign: float | None = None   # сколько секунд горит «!»
        self._thud = 0.0                 # только что опустилась: сплющилась от удара
        self._until = 0.0                # когда кончится эта перебежка или остановка
        self._frozen = 0.0
        self._rest = 0.0
        self._seen = 0.0
        self._dust: list[list[float]] = []
        self._rng = rng or random.Random()

    @property
    def visible(self) -> bool:
        return self.state != AWAY or bool(self._dust)

    def wait(self, seconds: float) -> None:
        """Не выходить ещё хотя бы столько секунд."""
        self._rest = max(self._rest, seconds)

    def _go(self, state: str, span: tuple[float, float] | None = None) -> None:
        self.state, self.time = state, 0.0
        self._until = self._rng.uniform(*span) if span else 0.0

    def follow(self, width: float, dt: float) -> None:
        """Шаг времени; width — ширина экрана в единицах 1280 × 720 (у широкого экрана она больше)."""
        self.time += dt
        self._rest = max(0.0, self._rest - dt)
        self._thud = max(0.0, self._thud - dt * 5)
        for puff in self._dust:
            puff[0] += puff[2] * dt
            puff[3] += dt
        self._dust = [p for p in self._dust if p[3] < DUST_LIFE]
        if self.sign is not None:
            self.sign = self.sign + dt if self.sign + dt < SIGN else None
        idle, before = self.idle, self._seen
        self._seen = idle if idle is not None else 0.0
        if self.state == AWAY:
            if idle is not None and idle >= AFTER and self._rest <= 0:
                self.way = self._rng.choice((1, -1))
                self.x = -WIDTH if self.way > 0 else width + WIDTH
                self.lift, self._frozen = 1.0, 0.0
                self._go(SNEAK, (STEPS[1], STEPS[1] + 0.5))  # первый раз останавливается, только когда вышла целиком
            return
        calm = self.state in (SNEAK, LOOK)
        if idle is None:  # открылось что-то другое: убегает сразу
            if calm:
                self._alarm()
            if self.state != RUNNING:
                self._go(RUNNING)
        elif idle < before:  # нажали кнопку
            if calm and WIDTH * 0.2 < self.x < width - WIDTH * 0.2:
                self._alarm()
                self._go(FROZEN)
            elif calm:
                self._go(RUNNING)
            elif self.state == FROZEN and self._frozen < FREEZE_MAX - FREEZE:
                self.time = 0.0  # всё ещё жмут — ещё не время высовываться
        if self.state == SNEAK:
            self._raise(dt, up=True)
            if self.lift > 0.7:
                self._move(SPEED * min(1.0, 0.4 + self.time * 2), dt)
            if self.time >= self._until and WIDTH < self.x < width - WIDTH:
                self._go(LOOK, LOOKS)
        elif self.state == LOOK:
            self._raise(dt, up=False)
            if self.time >= self._until:
                self._go(SNEAK, STEPS)
        elif self.state == FROZEN:
            self._frozen += dt
            self._raise(dt, up=False)
            if self.time >= FREEZE:
                self.way = 1 if self.x > width / 2 else -1  # к ближнему краю
                self._go(RUNNING)
        elif self.state == RUNNING:
            self._raise(dt, up=True)
            if self.lift > 0.5:
                self._move(RUN * min(1.0, 0.3 + self.time * 2.5), dt)
        if self.x < -WIDTH * 1.05 or self.x > width + WIDTH * 1.05:
            self._rest = AGAIN
            self._go(AWAY)

    def vanish(self) -> None:
        """Окно меню спрятали: в следующий раз коробка начнёт с чистого листа, а не продолжит бежать."""
        if self.visible:
            self._dust, self.sign, self._rest, self._seen = [], None, AGAIN, 0.0
            self._go(AWAY)

    def _alarm(self) -> None:
        self.sign = 0.0
        self.on_spotted()

    def _raise(self, dt: float, up: bool) -> None:
        before = self.lift
        self.lift = min(1.0, self.lift + dt * 5.5) if up else max(0.0, self.lift - dt * 8)
        if before > 0 and self.lift == 0:  # встала на пол
            self._thud = 1.0
            for side in (-1, 1):
                for _ in range(4):
                    self._puff(self.x + side * self._rng.uniform(38, 58), side * self._rng.uniform(14, 52), 5.5)

    def _move(self, speed: float, dt: float) -> None:
        self.x += self.way * speed * dt
        before = self.phase
        self.phase += speed * dt / ((STRIDE if self.state == SNEAK else RUN_STRIDE) * SIZE)
        if self.state == RUNNING and int(before * 2) != int(self.phase * 2):
            self._puff(self.x - self.way * 44, -self.way * self._rng.uniform(20, 60), 8.0)

    def _puff(self, x: float, speed: float, size: float) -> None:
        self._dust.append([x, self._rng.uniform(1, 7), speed, 0.0, size * self._rng.uniform(0.7, 1.3)])

    # --- рисование ------------------------------------------------------------

    def draw(self, g, width: int, height: int, s: float, alpha: float = 1.0) -> None:
        if not self.visible or alpha <= 0.01:
            return
        ground = height - FLOOR * s
        for x, y, _speed, age, size in self._dust:
            k = age / DUST_LIFE
            g.ellipse(argb(round(70 * alpha * (1 - k) ** 1.4), 176, 196, 232), x * s, ground - (y + 9 * k) * s,
                      size * (0.6 + 1.1 * k) * s)
        if self.state == AWAY:
            return
        up = LIFT * (1 - (1 - self.lift) ** 2)
        moving = self.state in (SNEAK, RUNNING) and self.lift > 0.7
        step = self.phase * math.tau
        sway = (math.sin(step * 2) * (2.6 if self.state == RUNNING else 1.5)) if moving else 0.0
        lean = self.way * ((5.0 if self.state == RUNNING else 1.6) + math.sin(step) * 1.4) if moving else 0.0
        flat = 1 - 0.10 * math.sin(math.pi * self._thud) if self._thud else 1.0
        with g.at(self.x * s, ground, SIZE * s):
            if up > 1:
                with g.at(0, 0, 1.0, 0.09):
                    g.ellipse(argb(round(110 * alpha), 0, 2, 12), 0, 0, 58)
                for shift in (0.5, 0.0):  # дальний ботинок, потом ближний
                    self._boot(g, self.phase + shift, up, alpha, far=shift > 0, moving=moving)
            with g.at(0, -up - sway, 2 - flat, flat, turn=lean):
                self._card(g, alpha)
            if self.sign is not None:
                grow = 1 + 0.55 * math.exp(-self.sign * 11) * math.cos(self.sign * 26)
                fade = min(1.0, self.sign / 0.05, (SIGN - self.sign) / 0.25)
                exclaim(g, 0, -up - 104, 1.12 * grow, argb(round(255 * alpha * fade), *ALARM))

    def _boot(self, g, phase: float, up: float, alpha: float, far: bool, moving: bool) -> None:
        """Нога из-под коробки: штанина и ботинок носком туда, куда идёт."""
        run, w = self.state == RUNNING, self.way
        ahead, y, tilt = 11 if far else -11, 0.0, 0.0
        if moving:
            ahead, y, tilt = foot(phase, RUN_STRIDE if run else STRIDE, 10 if run else 7)
        x = w * (ahead + 2)
        ink = lambda rgb, k=1.0: argb(round(255 * alpha), *(round(c * k * (0.7 if far else 1.0)) for c in rgb))  # noqa: E731
        g.line(ink(TROUSERS), x * 0.6, -up - 8, x - w * 3, y - 11, 15)
        with g.at(x, y - 2, w, 1.0, turn=0):
            with g.at(0, 0, turn=tilt * (22 if run else 14)):
                g.shape([(-12, -12), (-12, -15), (3, -16), (4, -12), (8, -9), (19, -10), (19, -1), (14, 0), (-8, 0), (-12, -1)],
                        fill=ink(BOOT), outline=ink(RIM, 0.62), width=1.2)
                g.line(ink(SOLE), -12, 0.2, 18, 0.2, 3.6)

    def _card(self, g, alpha: float) -> None:
        """Сама коробка; низ — на высоте 0."""
        a = lambda rgb, k=1.0: argb(round(255 * alpha * k), *rgb)  # noqa: E731
        front = [(-56, -70), (56, -70), (56, 0), (-56, 0)]
        lid = [(-56, -70), (56, -70), (45, -87), (-45, -87)]
        g.polygon(front, fill=a(CARD), outline=a(CARD_EDGE), width=2.4)
        g.polygon([(-56, -26), (56, -26), (56, 0), (-56, 0)], fill=a(CARD_DARK, 0.28))
        g.polygon([(40, -70), (56, -70), (56, 0), (48, 0)], fill=a(CARD_DARK, 0.22))
        g.polygon(lid, fill=a(CARD_TOP), outline=a(CARD_EDGE), width=2.4)
        g.line(a(CARD_EDGE, 0.55), -50.5, -78.5, 50.5, -78.5, 1.6)                  # стык створок
        g.polygon([(-7, -87), (7, -87), (8.5, -70), (-8.5, -70)], fill=a(TAPE, 0.75))   # скотч
        g.polygon([(-8.5, -70), (8.5, -70), (8.5, -59), (5, -61), (1, -58), (-4, -61), (-8.5, -59)], fill=a(TAPE, 0.62))
        g.line(a(RIM, 0.55), -45, -87.6, 45, -87.6, 1.6)                               # свет меню по верхнему краю
        for x in (36.5, 46.5):                                                        # «верх»: две стрелки
            g.line(a(INK, 0.85), x, -12, x, -26, 2.6)
            g.polygon([(x - 4.2, -22), (x + 4.2, -22), (x, -29)], fill=a(INK, 0.85))
        g.line(a(INK, 0.85), 31.5, -8.2, 51.5, -8.2, 2.2)
        g.text(LABEL, g.font(FONT, 10.4), a(INK, 0.9), -53, -20.5, 88, 16)
        self._slit(g, a)

    def _slit(self, g, a) -> None:
        """Прорезь для рук, а в ней — глаза: смотрят, куда идёт, на остановке — по сторонам."""
        g.rounded(-25, -54, 50, 19, 8, fill=a((26, 17, 12)), outline=a(CARD_EDGE), width=1.6)
        hide = 0.0
        if self.state == FROZEN:  # испугался — и спрятался; под конец выглядывает
            hide = min(1.0, max(0.0, (self.time - 0.32) / 0.12)) - min(1.0, max(0.0, (self.time - FREEZE + 0.5) / 0.2))
        if hide > 0.97:
            return
        look = self.way * 0.75 if self.state in (SNEAK, RUNNING) else 0.0 if self.state == FROZEN else math.sin(self.time * 3.6)
        wide = self.state == FROZEN and self.time < 0.4
        with g.at(look * 3, -44.5, 1.0, 1.0 - hide):
            g.rounded(-19, -8, 38, 16, 7, fill=a(SKIN))
            g.polygon([(-19, -8), (19, -8), (19, -3.2), (-19, -3.2)], fill=a(CLOTH))   # повязка
            blink = 1.0 if wide or (self.time + self.phase) % 2.9 > 0.16 else 0.15
            for side in (-1, 1):
                x = side * 8.2
                with g.at(x, 2.6, 1.0, (0.95 if wide else 0.72) * blink):
                    g.ellipse(a(WHITE), 0, 0, 5.2)
                    g.ellipse(a(IRIS), look * 2.1, 0, 2.7)
                    g.ellipse(a((10, 12, 18)), look * 2.1, 0, 1.3)
                if not wide:  # хмурые брови прямо под повязкой
                    g.line(a((70, 46, 34)), x - side * 5, -0.4, x + side * 5.5, -2.0, 1.9)


def foot(phase: float, stride: float, high: float) -> tuple[float, float, float]:
    """Где ступня: насколько впереди, высота (вверх — минус), наклон носка (плюс — вниз). phase: 1.0 — полный шаг.

    Первую половину ступня стоит на полу и отъезжает назад ровно с той скоростью, с какой тело едет вперёд, — для
    пола она неподвижна. Вторую половину она в воздухе и переносится вперёд."""
    phase %= 1.0
    reach = stride / 4
    if phase < 0.5:
        return reach * (1 - 4 * phase), 0.0, 0.0
    k = 2 * phase - 1
    return -reach * math.cos(math.pi * k), -math.sin(math.pi * k) * high, math.sin(math.tau * k)


def exclaim(g, x: float, y: float, k: float, colour: int) -> None:
    """Восклицательный знак: низ точки — в (x, y), высота — около 40 единиц."""
    with g.at(x, y, k):
        g.glow((colour & 0x00FFFFFF) | (((colour >> 24) // 3) << 24), 0, -20, 38)
        g.polygon([(-5.6, -39), (5.6, -39), (2.9, -13), (-2.9, -13)], fill=colour, outline=colour, width=3)
        g.ellipse(colour, 0, -4.6, 4.8)


class Guests:
    """Гости выходят по очереди: пришёл один, ушёл — в следующий раз выйдет другой. Для меню это один кот."""

    def __init__(self, *guests):
        self.guests = guests
        self.turn = 0
        self.idle: float | None = None

    @property
    def now(self):
        return self.guests[self.turn]

    def follow(self, width: float, dt: float) -> None:
        guest = self.now
        was = guest.state
        for other in self.guests:
            other.idle = self.idle if other is guest else None  # остальные дома: у них разве что тают следы
            other.follow(width, dt)
        if was != AWAY and guest.state == AWAY:
            self._pass_on()

    def _pass_on(self) -> None:
        self.turn = (self.turn + 1) % len(self.guests)
        self.now.wait(NEXT)

    def vanish(self) -> None:
        out = self.now.state != AWAY
        for guest in self.guests:
            guest.vanish()
        if out:
            self._pass_on()

    def draw(self, g, width: int, height: int, s: float, alpha: float = 1.0) -> None:
        for guest in self.guests:
            guest.draw(g, width, height, s, alpha)
