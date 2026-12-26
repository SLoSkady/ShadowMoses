"""Мини-игра «Чтение диска»: открывается тайным кодом в «Бонусе».

Диск крутится, лазер стоит наверху и ходит по пяти дорожкам (↑/↓). Собираем данные, объезжаем царапины.
Привод разгоняется, как настоящий: ×1, ×2, ×4… до ×52. Весь диск — 700 МБ. Три ошибки чтения — и всё.

Game — правила без картинки (их проверяют тесты), DiscScene — картинка, play() — кнопки, звуки и вибрация.
Что задел лазер, решает то, что видно: размеры и место у правил и картинки общие (единицы — экрана 1280 × 720).
"""

from __future__ import annotations

import logging
import math
import random
from collections import deque
from dataclasses import dataclass
from typing import Callable

from . import gdip
from .gdip import argb

log = logging.getLogger(__name__)

TITLE = "Чтение диска"
TRACKS = 5                 # 0 — у самой середины, 4 — внешняя
GAP = 34.5                 # между дорожками
RADII = tuple(104.0 + GAP * i for i in range(TRACKS))
GLIDE = 26.0               # как быстро лазер переезжает на другую дорожку
RING, SPOT = 13.0, 5.0     # кольцо лазера: чем он читает; а царапина задевает его, только пройдя у самой середины
CRACK = 15.0               # трещина заходит за свои крайние дорожки на столько
NEAR = 12.0                # дальше от лазера, чем на столько градусов, задеть его нечем
FINE = 0.8                 # диск поворачиваем мелкими шагами (градусов): между кадрами ничего не проскочит
FULL = 700.0               # МБ на диске
SPEEDS = (1, 2, 4, 8, 12, 16, 24, 32, 40, 52)
TURN = (50, 58, 66, 74, 82, 90, 98, 106, 114, 122)           # градусов в секунду
WORTH = (0.25, 0.3, 0.4, 0.5, 0.6, 0.75, 0.9, 1.05, 1.2, 1.4)  # МБ в одной порции данных
LEVEL = 14.0               # секунд до следующей скорости
LIVES = 3
AHEAD = 235.0              # за столько градусов до лазера всё появляется на диске
BEHIND = 70.0              # столько ещё видно после него
SAFE = 1.6                 # секунды после царапины: лазер мигает, новые ошибки не считаются
GOLD_WORTH = 10.0
FIX_EVERY = 45.0           # раз в столько секунд попадается полировка — если есть что чинить
READY, PLAY, OVER, WIN = "ready", "play", "over", "win"
DATA, SCRATCH, GOLD, POLISH = "data", "scratch", "gold", "polish"
HALF = {DATA: 3.5, GOLD: 10.0, POLISH: 10.0}   # половина длины метки на дорожке


@dataclass
class Item:
    kind: str
    angle: float        # сколько градусов осталось до лазера; меньше нуля — уже прошло
    lo: int
    hi: int             # царапина задевает дорожки lo…hi, у остальных lo == hi
    taken: bool = False
    passed: bool = False
    shape: float = 0.0  # у царапин — свой рисунок
    crack: tuple = ()   # ломаная царапины: (радиус, на сколько градусов она здесь впереди). По ней и рисуем, и считаем удар

    def __post_init__(self) -> None:
        if self.kind == SCRATCH:
            inner, outer, n = RADII[self.lo] - CRACK, RADII[self.hi] + CRACK, 3 + 2 * (self.hi - self.lo + 1)
            radii = [inner + (outer - inner) * i / (n - 1) for i in range(n)]
            self.crack = tuple((r, math.sin(self.shape * 40 + i * 2.4) * 420 / r
                                + math.sin(self.shape * 9) * 6 * (i / (n - 1) - 0.5)) for i, r in enumerate(radii))

    def ahead(self, r: float) -> float:
        """Сколько до лазера, стоящего на радиусе r (меньше нуля — уже прошло мимо)."""
        bend = 0.0
        if self.crack:
            points = self.crack
            i = max(0, min(len(points) - 2, int((r - points[0][0]) / (points[1][0] - points[0][0]))))
            (r0, a0), (r1, a1) = points[i], points[i + 1]
            bend = a0 + (a1 - a0) * max(0.0, min(1.0, (r - r0) / (r1 - r0)))
        return math.radians(self.angle - bend) * r


class Game:
    """Правила. step() — шаг времени, move() — лазер на дорожку внутрь (−1) или наружу (+1)."""

    def __init__(self, best: float = 0.0, rng: random.Random | None = None):
        self.best = best
        self._rng = rng or random.Random()
        self.state = READY
        self.events: deque[str] = deque()   # data, gold, polish, hit, level, over, win — для звуков и вибрации
        self._reset()

    def _reset(self) -> None:
        self.items: list[Item] = []
        self.score = 0.0
        self.lives = LIVES
        self.time = 0.0
        self.level = 0
        self.track = 2
        self.head = 2.0          # где лазер на самом деле: на новую дорожку он переезжает, а не прыгает
        self.spin = 0.0          # на сколько градусов диск уже повернулся
        self.safe = 0.0
        self.record = False
        self.since = 0.0         # сколько длится нынешнее состояние
        self._next = 95.0        # через сколько градусов после края начнётся следующий узор
        self._polish_at = FIX_EVERY
        self._free = 2           # дорожка, на которой закончился прошлый узор

    def start(self) -> None:
        self._reset()
        self.state = PLAY

    def move(self, way: int) -> bool:
        track = max(0, min(TRACKS - 1, self.track + way))
        if self.state != PLAY or track == self.track:
            return False
        self.track = track
        return True

    @property
    def radius(self) -> float:
        """На каком расстоянии от середины диска сейчас лазер."""
        return RADII[0] + GAP * self.head

    @property
    def speed(self) -> float:
        """Градусов в секунду сейчас. В начале диск раскручивается, после проигрыша — останавливается."""
        if self.state == READY:
            return 20.0
        if self.state in (OVER, WIN):
            return TURN[self.level] * max(0.0, 1 - self.since / 1.6) ** 2
        ramp = min(1.0, 0.35 + self.since / 1.4)
        return TURN[self.level] * ramp * (0.55 if self.safe > SAFE - 0.35 else 1.0)

    def step(self, dt: float) -> None:
        self.since += dt
        turn = self.speed * dt
        self.spin = (self.spin + turn) % 360.0
        parts = max(1, math.ceil(turn / FINE))
        for _ in range(parts):
            self.head += (self.track - self.head) * (1 - math.exp(-GLIDE * dt / parts))
            for item in self.items:
                item.angle -= turn / parts
                if item.angle < NEAR and not item.passed and self.state == PLAY:
                    self._read(item)
        self.items = [i for i in self.items if i.angle > -BEHIND]
        if self.state != PLAY:
            return
        self.time += dt
        self.safe = max(0.0, self.safe - dt)
        level = min(len(TURN) - 1, int(self.time / LEVEL))
        if level > self.level:
            self.level = level
            self.events.append("level")
        self._next -= turn
        if self._next <= 0:
            self._pattern()

    def _read(self, item: Item) -> None:
        """Лазер у этого места диска: достал до данных, задел царапину — или ещё нет, или уже поздно."""
        r = self.radius
        ahead = item.ahead(r)
        if item.kind == SCRATCH:
            if item.angle < -NEAR:
                item.passed = True
            if abs(ahead) > SPOT or not RADII[item.lo] - CRACK - 2 <= r <= RADII[item.hi] + CRACK + 2 or self.safe > 0:
                return
            item.taken = item.passed = True
            self.lives -= 1
            self.safe = SAFE
            self.events.append("hit")
            if self.lives <= 0:
                self._finish(OVER)
            return
        if ahead < -HALF[item.kind] - RING:  # уехало из-под кольца
            item.passed = True
        if item.passed or ahead > 4 or abs(r - RADII[item.lo]) > GAP / 2:
            return
        item.taken = item.passed = True
        self.events.append(item.kind)
        if item.kind == POLISH:
            self.lives = min(LIVES, self.lives + 1)
            return
        self.score = min(FULL, self.score + (GOLD_WORTH if item.kind == GOLD else WORTH[self.level]))
        if self.score >= FULL:
            self._finish(WIN)

    def _finish(self, state: str) -> None:
        self.state, self.since = state, 0.0
        self.record = self.score > self.best
        self.best = max(self.best, self.score)
        self.events.append("win" if state == WIN else "over")

    # --- что на диске ---------------------------------------------------------

    def _pattern(self) -> None:
        """Следующий узор: царапина и дорожка данных мимо неё. Пройти можно всегда: от свободной дорожки прошлого
        узора до свободной дорожки этого остаётся время и увидеть, и перейти."""
        rng, speed = self._rng, TURN[self.level]
        hard = min(1.0, self.time / 100)                       # от 0 до 1 за первые сто секунд
        start = AHEAD
        room = speed * (0.95 - 0.25 * hard)                    # столько градусов на переход
        wide = rng.choices((1, 2, 3, 4), (5 - 3 * hard, 4, 1 + 3 * hard, 2.2 * hard))[0]
        lo = rng.randint(0, TRACKS - wide)
        safe = [t for t in range(TRACKS) if not lo <= t < lo + wide]
        goal = min(safe, key=lambda t: (abs(t - self._free) + rng.random() * 2.2, t))
        steps = 5 + rng.randint(0, 3)
        gap = max(6.5, speed * 0.105)                          # между порциями данных
        for i in range(steps):                                 # данные ведут от прошлой дорожки к свободной
            k = min(1.0, i / max(1, steps - 3))
            track = round(self._free + (goal - self._free) * k)
            self.items.append(Item(DATA, start + room * 0.30 + i * gap, track, track))
        wall = start + max(room, room * 0.30 + (steps - 2) * gap)
        self.items.append(Item(SCRATCH, wall, lo, lo + wide - 1, shape=rng.random()))
        others = [t for t in safe if t != goal]
        if self.lives < LIVES and self.time >= self._polish_at and others:
            track = rng.choice(others)
            self.items.append(Item(POLISH, wall, track, track))
            self._polish_at = self.time + FIX_EVERY
        elif rng.random() < 0.16 + 0.10 * hard:                # золотой сектор — сразу за царапиной: успеть вернуться
            track = rng.randint(lo, lo + wide - 1)
            self.items.append(Item(GOLD, wall + speed * 0.55, track, track))
        self._free = goal
        self._next = wall - start + speed * 0.12


# --- картинка -------------------------------------------------------------------

LIGHT = ("Bahnschrift Light SemiCondensed", "Bahnschrift", "Segoe UI Light", "Segoe UI")
SEMILIGHT = ("Bahnschrift SemiLight SemiCondensed", "Bahnschrift", "Segoe UI Semilight", "Segoe UI")
TEXT, SOFT, HINT = (240, 246, 255), (200, 215, 240), (150, 172, 214)
BLUE, WARM, RED, GREEN, LASER = (126, 204, 255), (255, 208, 96), (255, 104, 92), (132, 244, 178), (255, 255, 255)
RADIUS = 268.0
CENTER_Y = 344.0
LEFT = 80.0
HINTS_START = [("выйти", "circle"), ("начать", "cross")]
HINTS_PLAY = [("выйти", "circle"), ("дорожка", "ud")]
HINTS_AGAIN = [("выйти", "circle"), ("ещё раз", "cross")]


class DiscScene:
    """Рисует игру и двигает её: шаг времени — вместе с кадром, поэтому движение ровное."""

    failed = False
    # неподвижная часть диска нарисована один раз и общая для всех открытий игры: (радиус в точках, картинка)
    _plate: tuple[int, gdip.Image | None] = (0, None)

    def __init__(self, game: Game):
        self.game = game
        self.way = 0                       # нажатия ↑/↓ с прошлого кадра
        self._sparks: list[list] = []
        self._shake = 0.0
        self._pop = 0.0                    # цифра подпрыгивает
        self._seen: set[int] = set()

    def center(self, width: int, s: float) -> tuple[float, float]:
        return width - (LEFT + RADIUS + 60) * s if width / s > 1100 else width - (RADIUS + 20) * s, CENTER_Y * s

    def live(self, g, width: int, height: int, s: float, now: float, dt: float, alpha: float) -> None:
        game = self.game
        while self.way:
            step = 1 if self.way > 0 else -1
            self.way -= step
            game.move(step)
        game.step(min(dt, 0.05))
        self._shake = max(0.0, self._shake - dt * 2.6)
        self._pop = max(0.0, self._pop - dt * 5)
        cx, cy = self.center(width, s)
        cx += math.sin(now * 90) * 9 * s * self._shake ** 2
        cy += math.cos(now * 77) * 7 * s * self._shake ** 2
        a = lambda rgb, k=1.0: argb(round(255 * max(0.0, min(1.0, k * alpha))), *rgb)  # noqa: E731
        self._disc(g, cx, cy, s, alpha, a)
        self._items(g, cx, cy, s, a)
        self._laser(g, cx, cy, s, now, a)
        self._fly(g, s, dt, a)
        self._board(g, width, s, a)

    # --- диск -------------------------------------------------------------------

    def _disc(self, g, cx, cy, s, alpha, a) -> None:
        r = round((RADIUS + 14) * s)
        if self._plate[0] != r:
            image = gdip.Image.blank(2 * r, 2 * r)
            with gdip.Graphics.on_image(image) as pg:
                pg.clear(0)
                _plate(pg, r, s)
            if self._plate[1] is not None:
                self._plate[1].close()
            DiscScene._plate = (r, image)
        g.blit(self._plate[1], round(cx) - r, round(cy) - r, alpha)
        for i in range(36):  # риски по краю: по ним видно, что диск крутится
            g.arc(a(BLUE, 0.55 if i % 9 == 0 else 0.22), cx, cy, (RADIUS - 6) * s, i * 10 + self.game.spin, 1.1, 7 * s, False)
        for i in range(3):
            g.arc(a(BLUE, 0.4), cx, cy, 66 * s, i * 120 + self.game.spin, 62, 2.4 * s)
        g.ellipse(a(WARM if self.game.lives == 1 and self.game.state == PLAY else BLUE, 0.16), cx, cy,
                  RADII[self.game.track] * s, width=22 * s)

    def _items(self, g, cx, cy, s, a) -> None:
        for item in self.game.items:
            k = min(1.0, (AHEAD - item.angle) / 22) if item.angle > 0 else 1 + item.angle / BEHIND
            if k <= 0.01:
                continue
            at = -90.0 - item.angle
            if item.taken and id(item) not in self._seen:
                self._seen.add(id(item))
                self._burst(cx, cy, s, item)
            if item.kind == SCRATCH:
                self._scratch(g, cx, cy, s, item, at, k * (0.35 if item.taken else 1.0), a)
                continue
            if item.taken:
                continue
            r = RADII[item.lo] * s
            colour = {DATA: BLUE, GOLD: WARM, POLISH: GREEN}[item.kind]
            sweep = math.degrees(2 * HALF[item.kind] / RADII[item.lo])
            g.arc(a(colour, 0.24 * k), cx, cy, r, at - sweep / 2, sweep, (17 if item.kind == DATA else 25) * s)
            g.arc(a(colour, k), cx, cy, r, at - sweep / 2, sweep, (8 if item.kind == DATA else 13) * s)
            if item.kind != DATA:
                self._sign(g, cx, cy, r, at, s, item.kind, a, k)

    @staticmethod
    def _sign(g, cx, cy, r, at, s, kind, a, k) -> None:
        x, y = cx + r * math.cos(math.radians(at)), cy + r * math.sin(math.radians(at))
        ink = a((24, 20, 34), 0.85 * k)
        if kind == POLISH:  # плюс
            with g.at(x, y, s, turn=at + 90):
                g.line(ink, -4.5, 0, 4.5, 0, 2.6)
                g.line(ink, 0, -4.5, 0, 4.5, 2.6)
        else:
            g.ellipse(ink, x, y, 3.4 * s)

    @staticmethod
    def _scratch(g, cx, cy, s, item: Item, at: float, k: float, a) -> None:
        """Царапина поперёк дорожек: ломаная трещина с мягким красным светом."""
        points = [(cx + r * s * math.cos(math.radians(at + bend)), cy + r * s * math.sin(math.radians(at + bend)))
                  for r, bend in item.crack]
        g.curve(points, a(RED, 0.20 * k), 21 * s, tension=0)
        g.curve(points, a(RED, k), 5.2 * s, tension=0)
        g.curve(points, a((255, 226, 214), 0.9 * k), 1.8 * s, tension=0)

    # --- лазер --------------------------------------------------------------------

    def _laser(self, g, cx, cy, s, now, a) -> None:
        game = self.game
        y = cy - game.radius * s
        blink = game.safe > 0 and game.state == PLAY and math.sin(now * 38) < -0.2
        power = 0.25 if blink else 1.0
        g.line(a(HINT, 0.45), cx, cy - 84 * s, cx, cy - (RADIUS + 20) * s, 2 * s)          # рельс
        g.rounded(cx - 24 * s, cy - (RADIUS + 34) * s, 48 * s, 16 * s, 6 * s, fill=a((30, 44, 84)), outline=a(HINT, 0.8),
                  width=1.6 * s)
        if game.state in (OVER, WIN):
            power *= max(0.0, 1 - game.since / 0.8)
        if power <= 0.02:
            return
        g.polygon([(cx - 10 * s, cy - (RADIUS + 18) * s), (cx + 10 * s, cy - (RADIUS + 18) * s), (cx + 2 * s, y),
                   (cx - 2 * s, y)], fill=a(LASER, 0.20 * power))
        g.glow(a(LASER, 0.62 * power), cx, y, 27 * s)
        g.ellipse(a(LASER, power), cx, y, (6.4 + math.sin(now * 21) * 0.6) * s)
        g.ellipse(a(LASER, 0.75 * power), cx, y, RING * s, width=2.2 * s)

    def _burst(self, cx, cy, s, item: Item) -> None:
        """Искры в том месте, где лазер что-то прочитал."""
        x, y = cx, cy - self.game.radius * s
        if item.kind == SCRATCH:
            self._shake, colour, count, force = 1.0, RED, 26, 330
        else:
            self._pop = 1.0
            colour, count, force = (BLUE, 4, 130) if item.kind == DATA else (WARM if item.kind == GOLD else GREEN, 18, 230)
        rng = random.Random(len(self._seen) * 7919)
        for _ in range(count):
            turn = rng.uniform(-math.pi, 0.4)
            way = force * rng.uniform(0.3, 1.0) * s
            self._sparks.append([x, y, math.cos(turn) * way, math.sin(turn) * way, rng.uniform(0.25, 0.6), 0.0, colour,
                                 rng.uniform(1.4, 3.4)])
        del self._sparks[:-120]

    def _fly(self, g, s, dt, a) -> None:
        for p in self._sparks:
            p[0] += p[2] * dt
            p[1] += p[3] * dt
            p[3] += 420 * s * dt
            p[5] += dt
            if p[5] < p[4]:
                g.ellipse(a(p[6], 1 - p[5] / p[4]), p[0], p[1], p[7] * s)
        self._sparks = [p for p in self._sparks if p[5] < p[4]]

    # --- табло ----------------------------------------------------------------------

    def _board(self, g, width, s, a) -> None:
        game = self.game
        x, w = LEFT * s, 430 * s
        g.text(TITLE, g.font(LIGHT, 30 * s), a(SOFT, 0.7), x, 150 * s, w, 50 * s)
        if game.state == READY:
            self._words(g, s, a, x, "Лазер готов", ["Диск крутится, лазер читает.", "↑ и ↓ — перейти на другую дорожку.",
                                                    "Собирайте данные, избегайте царапин.",
                                                    "Весь диск — 700 МБ. Осилите?"])
            if game.best:
                g.text(f"Рекорд: {int(game.best)} МБ", g.font(LIGHT, 26 * s), a(WARM, 0.95), x, 500 * s, w, 40 * s)
            return
        big = 104 + 9 * self._pop
        text = str(int(game.score))
        font = g.font(SEMILIGHT, big * s)
        g.text(text, font, a(TEXT), x - 6 * s, 196 * s, w, 130 * s)
        g.text("МБ", g.font(LIGHT, 34 * s), a(SOFT, 0.8), x + g.measure(text, g.font(SEMILIGHT, 104 * s)) - 12 * s, 250 * s,
               90 * s, 50 * s)
        bar, y = 360 * s, 338 * s
        g.rounded(x, y, bar, 8 * s, 4 * s, fill=a(HINT, 0.25))
        part = bar * game.score / FULL
        if part > 8 * s:
            g.rounded(x, y, part, 8 * s, 4 * s, fill=a(BLUE, 0.95))
        if game.best > 0:
            mark = x + bar * min(1.0, game.best / FULL)
            g.line(a(WARM, 0.95), mark, y - 6 * s, mark, y + 14 * s, 2.4 * s)
        if game.state == PLAY:
            g.text(f"Скорость ×{SPEEDS[game.level]}", g.font(LIGHT, 32 * s), a(TEXT, 0.92), x, 372 * s, w, 46 * s)
            for i in range(LIVES):
                self._life(g, x + (19 + i * 48) * s, 448 * s, s, i < game.lives, a)
            return
        k = min(1.0, max(0.0, game.since - 0.5) / 0.5)
        faded = lambda rgb, part=1.0: a(rgb, part * k)  # noqa: E731
        title = "Диск прочитан целиком!" if game.state == WIN else "Диск не читается"
        lines = ["Новый рекорд!"] if game.record else [f"Рекорд: {int(game.best)} МБ"]
        g.text(title, g.font(LIGHT, 42 * s), faded(GREEN if game.state == WIN else RED), x, 374 * s, w + 60 * s, 60 * s)
        g.text(lines[0], g.font(LIGHT, 28 * s), faded(WARM), x, 432 * s, w, 44 * s)

    @staticmethod
    def _words(g, s, a, x, title, lines) -> None:
        g.text(title, g.font(LIGHT, 52 * s), a(TEXT), x, 212 * s, 460 * s, 70 * s)
        for i, line in enumerate(lines):
            g.text(line, g.font(LIGHT, 25 * s), a(SOFT, 0.92), x, (304 + i * 42) * s, 480 * s, 40 * s)

    @staticmethod
    def _life(g, x, y, s, whole: bool, a) -> None:
        colour = BLUE if whole else HINT
        g.ellipse(a(colour, 0.9 if whole else 0.35), x, y, 15 * s, width=(8 if whole else 2) * s)
        if not whole:
            g.line(a(RED, 0.8), x - 9 * s, y - 9 * s, x + 9 * s, y + 9 * s, 2.4 * s)


def _plate(g, r: int, s: float) -> None:
    """Неподвижная часть диска: свет на нём стоит на месте, даже когда он крутится."""
    w = argb
    big = RADIUS * s
    g.glow(w(70, 70, 140, 255), r, r, r)
    g.ellipse(w(242, 12, 20, 44), r, r, big)
    for start, colour in ((-64, (120, 200, 255)), (-52, (170, 160, 255)), (-40, (255, 170, 210)), (116, (120, 230, 220)),
                          (128, (150, 180, 255)), (140, (220, 170, 255))):
        for i in range(9):  # радужные отсветы, как на настоящем диске
            g.arc(w(13, *colour), r, r, (90 + i * 20) * s, start - 9 + i * 0.5, 24, 20.5 * s, False)
    for i in range(TRACKS):
        g.ellipse(w(46, 126, 176, 255), r, r, RADII[i] * s, width=1.4 * s)
    g.ellipse(w(170, 130, 180, 255), r, r, big, width=2.2 * s)
    g.ellipse(w(90, 130, 180, 255), r, r, 84 * s, width=1.6 * s)
    g.ellipse(w(255, 7, 12, 28), r, r, 50 * s)
    g.ellipse(w(170, 130, 180, 255), r, r, 50 * s, width=2 * s)
    g.ellipse(w(255, 3, 5, 14), r, r, 22 * s)
    g.ellipse(w(140, 130, 180, 255), r, r, 22 * s, width=1.6 * s)


# --- игра с геймпадом --------------------------------------------------------------

SOUNDS = {"data": "bit", "gold": "gold", "polish": "gold", "hit": "crack", "level": "level", "over": "stop", "win": "award"}
REPEAT_DELAY, REPEAT_EVERY = 0.20, 0.085   # зажатая ↑/↓ ведёт лазер дальше


def play(splash, xinput, live, best: float = 0.0, on_score: Callable[[float], None] = lambda mb: None,
         clock: Callable[[], float] | None = None, scene: DiscScene | None = None) -> int | None:
    """Показать игру. live — picker.live; on_score(МБ) зовётся после каждой попытки и когда вышли посреди неё.
    None — вышли, CANCELLED — RESET."""
    import time
    clock = clock or time.monotonic
    scene = scene or DiscScene(Game(best))
    game = scene.game
    state = {"held": 0, "at": 0.0, "shown": HINTS_START, "told": 0.0}
    page = {"kind": "scene", "scene": scene, "hints": HINTS_START}

    def hints(new: list) -> None:
        if state["shown"] is not new:
            state["shown"] = new
            splash.update_page({**page, "hints": new}, "")

    def tell() -> None:
        if game.score != state["told"]:
            state["told"] = game.score
            on_score(game.score)

    def tick(action: str | None, held: set[str]) -> bool:
        if action == "back":
            return True
        if action == "ok" and (game.state == READY or game.state in (OVER, WIN) and game.since > 0.7):
            game.start()
            hints(HINTS_PLAY)
        way = ("up" in held) - ("down" in held)
        now = clock()
        if way != state["held"]:
            state["held"], state["at"] = way, now + REPEAT_DELAY
            scene.way += way
        elif way and now >= state["at"]:
            state["at"] = now + REPEAT_EVERY
            scene.way += way
        played = False
        while game.events:
            event = game.events.popleft()
            if event in ("hit", "over") and xinput is not None:
                xinput.vibrate(0.35 if event == "over" else 0.18, 0.8)
            if not played and hasattr(splash, "play"):  # за один раз слышен один звук — самый первый
                splash.play(SOUNDS[event])
                played = event not in ("data",)
            if event in ("over", "win"):
                tell()
                hints(HINTS_AGAIN)
        return False

    log.info("Мини-игра «%s», рекорд %d МБ", TITLE, best)
    result = live(splash, xinput, page, tick)
    if game.score:            # закрыли посреди чтения: прочитанное тоже засчитано
        tell()
    return result
