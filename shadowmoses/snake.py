"""Мини-игра «Змейка»: вторая тайная игра в «Бонусе». Змейка в повязке собирает пайки, а их стерегут.

Уровней шесть (snakelevels.py): собрал норму — открылся люк, дополз до него — следующий. После шестого всё начинается
заново, только охраны больше. Часовые и камеры видят голову, а хвост принимают за кабель; лучи надо пересекать, пока они
погашены. Попалась, врезалась — минус треть здоровья; каждый восьмой паёк её возвращает. Завязалась узлом — ещё и хвост
отпадёт, как у ящерицы. Под коробкой змейку не видно. Проиграла — тот же уровень сначала. По рации говорит Ди (spirit.py),
слова рисует talk.py.

Game — правила без картинки (их проверяют тесты), SnakeScene — картинка, play() — кнопки, звуки и вибрация.
Места на поле считаем в клетках: (0, 0) — середина левой верхней клетки. Засчитывается то, что видно: паёк съеден, когда
его достал нос, а о своё тело змейка бьётся, только дотянувшись до нарисованного тела.
"""

from __future__ import annotations

import logging
import math
import random
from collections import deque
from dataclasses import dataclass
from typing import Callable

from . import box, gdip
from .gdip import argb
from .snakelevels import LEVELS, NOTES, SNAKE, Level, briefing, finale
from .spirit import HAPPY, NAME, WIDE, SpiritScene
from .talk import Talk, layout, mix, slam, write

log = logging.getLogger(__name__)

TITLE = "Змейка"
COLS, ROWS = 24, 14
UP, DOWN, LEFT, RIGHT = (0, -1), (0, 1), (-1, 0), (1, 0)
WAYS = {"up": UP, "down": DOWN, "left": LEFT, "right": RIGHT}
KEYS = {"ok": "ok", "triangle": "skip"}             # кнопки, кроме стрелок
CELL = 34.0                # клетка, в единицах экрана 1280 × 720: по ней пересчитаны размеры нарисованного
NOSE, THICK = 18.5 / CELL, 12.5 / CELL      # от середины головы до кончика носа; половина толщины тела
SLOW, FASTER, FAST = 6.0, 0.05, 10.0        # клеток в секунду: сначала, прибавка за паёк, предел
BITE = 0.30                # голова прошла столько пути до клетки с пайком — нос уже в банке
LATE = 0.30                # поворот нажали, когда голова прошла середину клетки не дальше, — повернёт там, где просили
GRACE = 0.18               # упёрлась — столько секунд ещё можно успеть повернуть
PATIENCE = 0.34            # нажатый поворот ждёт удобного места столько секунд
LIVES = 3
HEAL = 8                   # каждый восьмой паёк возвращает треть здоровья
SAFE = 2.2                 # после промаха столько секунд не страшно ничего
GUARD_SPEED = 1.25
PAUSE = 1.15               # на краю маршрута стоит и разворачивается
SEE, HALF = 4.6, 30.0      # часовой видит на столько клеток и столько градусов в каждую сторону
CAMERA_SEE, CAMERA_HALF = 6.4, 17.0         # камера — дальше, но уже
TOUCH = 0.75               # задела самого часового — заметит, куда бы ни смотрел
NOTICE = 0.45              # голову надо видеть столько секунд, чтобы заметить
ARRIVE, LEAVES = 1.2, 0.7  # часовой появляется, уходит
RELIEF = 4.0               # на смену ушедшему придёт другой через столько
CROWD = 5                  # часовых сразу — не больше
BEAM_WIDE = 0.42           # луч ловит голову с такого расстояния
BEAM_WARN = 0.6            # за столько секунд мигает, что загорится
HIDE = 8.0                 # под коробкой
CRATE_FIRST, CRATE_EVERY, CRATE_STAYS = 5.0, 17.0, 12.0
READY, PLAY, DIVE, OVER, WIN = "ready", "play", "dive", "over", "win"
RANKS = ((0, "Дождевой червь"), (5, "Ужик"), (12, "Полоз"), (20, "Кобра"), (35, "Удав"), (50, "Большой змей"),
         (80, "Живая легенда"))
COBRA, BIG = 20, 50        # за столько пайков — награды
TAPER, TAIL = 2.4, 30      # на стольких последних клетках хвост сужается; из стольких кружков он нарисован
ROUND = 0.5                # повороты скруглены на столько клеток в обе стороны


def rank(score: int) -> str:
    """Позывной по числу собранных пайков."""
    return [name for need, name in RANKS if score >= need][-1]


def lair(long: int) -> tuple[tuple[int, int], ...]:
    """Где змейка лежит перед стартом: голова первая и смотрит вправо, хвост свёрнут по нижней стене."""
    return tuple([(x, 12) for x in range(5, -1, -1)] + [(x, 13) for x in range(COLS)])[:long]


@dataclass
class Guard:
    """Часовой ходит по прямой туда и обратно, на краях разворачивается."""

    route: list[tuple[int, int]]
    at: float = 0.0            # где на маршруте: 0 — на первой клетке
    way: int = 1
    look: float = 0.0          # куда смотрит, градусы: 0 — вправо, 90 — вниз
    pause: float = 0.0         # ещё столько секунд стоит и разворачивается
    spin: float = 180.0
    age: float = 0.0
    notice: float = 0.0        # 0…1: заметил
    curious: bool = False      # видит коробку, которой тут не было
    gone: float | None = None  # поднял тревогу и уходит: столько секунд назад
    see, half, touch = SEE, HALF, TOUCH

    @property
    def place(self) -> tuple[float, float]:
        i = min(len(self.route) - 2, int(self.at))
        (x0, y0), (x1, y1), k = self.route[i], self.route[i + 1], self.at - i
        return x0 + (x1 - x0) * k, y0 + (y1 - y0) * k

    def heading(self) -> float:
        (x0, y0), (x1, y1) = self.route[0], self.route[-1]
        return math.degrees(math.atan2((y1 - y0) * self.way, (x1 - x0) * self.way)) % 360


@dataclass
class Camera:
    """Камера на стене: стоит на месте и водит взглядом туда-сюда, на краях задерживается."""

    x: float
    y: float
    middle: float
    sweep: float
    period: float
    look: float = 0.0
    notice: float = 0.0
    curious: bool = False
    alarm: float = 0.0         # только что подняла тревогу
    see, half, touch, gone, age = CAMERA_SEE, CAMERA_HALF, 0.0, None, 9.0

    @property
    def place(self) -> tuple[float, float]:
        return self.x, self.y

    def turn(self, time: float) -> None:
        self.look = (self.middle + self.sweep * max(-1.0, min(1.0, 1.25 * math.sin(math.tau * time / self.period)))) % 360


@dataclass
class Beam:
    """Красный луч между двумя стенами: то горит, то погашен."""

    x0: float
    y0: float
    x1: float
    y1: float
    on: float
    off: float
    shift: float

    def power(self, time: float) -> float:
        """1 — горит, 0 — погашен, между ними — сейчас загорится."""
        t = (time + self.shift) % (self.off + self.on)      # начинает с погашенного
        return 1.0 if t >= self.off else max(0.0, 1 - (self.off - t) / BEAM_WARN) * 0.9

    def far(self, x: float, y: float) -> float:
        """Сколько до луча от этой точки."""
        nx, ny = max(self.x0, min(self.x1, x)), max(self.y0, min(self.y1, y))
        return math.hypot(x - nx, y - ny)

    def cells(self) -> set[tuple[int, int]]:
        return {(x, y) for x in range(round(self.x0), round(self.x1) + 1)
                for y in range(math.ceil(self.y0), math.floor(self.y1) + 1)}


class Path:
    """Путь змейки: spots — голова, клетки тела, кончик хвоста. Расстояния — в клетках от головы, cell — сторона клетки."""

    def __init__(self, spots, first: float, cell: float = 1.0):
        self.spots = spots
        self.first = first                       # от головы до второй клетки: голова ещё в пути
        self.whole = len(spots) - 3              # целых клеток между второй и последней
        (x0, y0), (x1, y1) = spots[-2:]
        self.last = (abs(x1 - x0) + abs(y1 - y0)) / cell
        self.long = self.first + self.whole + self.last

    def _sharp(self, way: float) -> tuple[float, float]:
        rest = way - self.first
        if way <= 0:
            return self.spots[0]
        if rest < 0:
            i, k = 0, way / self.first
        elif rest < self.whole:
            i, k = 1 + int(rest), rest % 1.0
        else:
            i, k = len(self.spots) - 2, min(1.0, (rest - self.whole) / self.last) if self.last > 1e-6 else 1.0
        (x0, y0), (x1, y1) = self.spots[i], self.spots[i + 1]
        return x0 + (x1 - x0) * k, y0 + (y1 - y0) * k

    def at(self, way: float) -> tuple[float, float]:
        """Точка на расстоянии way; на поворотах путь скруглён: берём середину нескольких соседних точек."""
        a, b = self._sharp(way - ROUND), self._sharp(way + ROUND)
        if ROUND < way < self.long - ROUND and (abs(a[0] - b[0]) < 1e-3 or abs(a[1] - b[1]) < 1e-3):
            return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2          # прямой участок
        near = [a, self._sharp(way - ROUND / 2), self._sharp(way), self._sharp(way + ROUND / 2), b]
        return sum(p[0] for p in near) / 5, sum(p[1] for p in near) / 5

    def line(self, end: float) -> list[tuple[float, float]]:
        """Путь от головы до расстояния end: на прямых — без лишних точек."""
        points = [self.spots[0]]
        for i in range(1, len(self.spots) - 1):
            way = self.first + i - 1
            if way > end + ROUND:
                break
            (x0, y0), (x1, y1), (x2, y2) = self.spots[i - 1:i + 2]
            if abs((x1 - x0) * (y2 - y1) - (y1 - y0) * (x2 - x1)) > 1e-3:
                points += [self.at(way + ROUND * j / 4) for j in range(-4, 5) if 0 < way + ROUND * j / 4 < end]
        return points + [self.at(end)]


def girth(left: float) -> float:
    """Половина толщины хвоста (с контуром, в клетках), если до его кончика осталось left клеток."""
    return THICK if left >= TAPER else (9.0 * (1 - (1 - max(0.0, left) / TAPER) ** 1.25) + 3.5) / CELL


class Game:
    """Правила. step() — шаг времени, turn() — повернуть голову."""

    def __init__(self, best: int = 0, rng: random.Random | None = None, level: int = 0,
                 levels: tuple[Level, ...] = LEVELS):
        self.best = int(best)
        self.levels = levels
        self.circle = 0                               # прошла все уровни — новый круг, охраны больше
        self.lives = LIVES
        self._rng = rng or random.Random()
        self._old = self.best                         # рекорд до этой игры
        # для звуков, вибрации и рации: eat, heal, hide, alert, crash, shed (хвост отпал), beam, guard (новый часовой),
        # crate (первая коробка), open (люк открыт), dive (нырнула), clear (уровень пройден), win, over, record
        self.events: deque[str] = deque()
        self.lost: list[tuple[int, int]] = []         # где лежал хвост, который отпал
        self.open_level(level)

    @property
    def place(self) -> Level:
        return self.levels[self.level]

    def open_level(self, level: int) -> None:
        """Новый уровень: змейка у старта, рация — на связи. Счёт — всё, что собрано на прошлых."""
        self.level = max(0, min(level, len(self.levels) - 1))
        needs = [one.need for one in self.levels]
        self.base = self.score = self.circle * sum(needs) + sum(needs[:self.level])
        self._lay_out()
        self.state, self.since = READY, 0.0

    def _lay_out(self) -> None:
        self.blocks = {(x + i, y + j) for x, y, w, h in self.place.crates for i in range(w) for j in range(h)}
        self.body: deque[tuple[int, int]] = deque(lair(4 + 2 * min(5, self.level)))
        self.tail_from = self.body[-1]                # откуда уходит кончик хвоста
        self.way = RIGHT
        self.progress = 1.0                           # голова на пути в свою клетку: 0 — только вышла, 1 — на месте
        self.shift = (0.0, 0.0)                       # голова в стороне от пути: тянется к препятствию, срезает угол
        self.inside = 0.0                             # столько клеток тела уже ушло в люк
        self.got = 0                                  # пайков на этом уровне
        self.open = False                             # люк открыт
        self.time = 0.0
        self.since = 0.0                              # сколько длится нынешнее состояние
        self.safe = 0.0
        self.hidden = 0.0
        self.record = False
        self.guards: list[Guard] = []
        self.cameras = [Camera(*spec) for spec in self.place.cameras]
        self.beams = [Beam(*spec) for spec in self.place.beams]
        self.ration: tuple[int, int] | None = None
        self.crate: tuple[int, int] | None = None
        self.crate_left = 0.0
        self._crate_at = 0.0
        self._guard_at = 0.0
        self._told: set[str] = set()
        self._turns: deque[tuple[tuple[int, int], float]] = deque()
        self._grow = 0
        self._stuck = 0.0
        self._reach: float | None = None              # упёрлась: на столько голова ещё может вытянуться
        self._arrived = True
        self._tail = set(list(self.body)[1:])
        for camera in self.cameras:
            camera.turn(0.0)

    def start(self) -> None:
        """Вперёд: после рации; ещё раз — тот же уровень; после победы — новый круг."""
        if self.state == WIN:
            self.circle += 1
            self.lives = LIVES
            self.open_level(0)
            return
        if self.state == OVER:
            self.score, self.lives, self._old = self.base, LIVES, self.best
            self._lay_out()
        self.state, self.since = PLAY, 0.0
        self.ration = self._free_cell()

    def _finish(self) -> None:
        self.state, self.since = OVER, 0.0
        self._count()
        self.events.append("over")

    def _count(self) -> None:
        self.record = self.score > self._old
        self.best = max(self.best, self.score)

    # --- змейка -----------------------------------------------------------------

    def turn(self, way: tuple[int, int]) -> None:
        """Нажали стрелку. Повороты ждут своей клетки по очереди: быстрый разворот в два нажатия не теряется."""
        last = self._turns[-1][0] if self._turns else self.way
        if self.state != PLAY or way[0] * last[0] + way[1] * last[1] or len(self._turns) >= 3:  # только вбок
            return
        if self._turns or self.progress >= LATE or not self._turn_back(way):
            self._turns.append((way, self.time))

    def _turn_back(self, way: tuple[int, int]) -> bool:
        """Нажали чуть позже, чем голова прошла середину клетки: поворачивает всё равно в ней, а не в следующей."""
        x, y = self.body[1]
        cell = (x + way[0], y + way[1])
        if not self.free(cell):
            return False
        old = self.head
        self.body[0], self.way = cell, way
        new = self.head
        self.shift = (self.shift[0] + old[0] - new[0], self.shift[1] + old[1] - new[1])   # картинка не прыгнет, а съедет
        return True

    @property
    def speed(self) -> float:
        return min(FAST, SLOW + FASTER * self.score) * min(1.0, 0.3 + self.since / 1.8)

    @property
    def head(self) -> tuple[float, float]:
        (x0, y0), (x1, y1), k = self.body[1], self.body[0], min(1.0, self.progress)
        return x0 + (x1 - x0) * k + self.shift[0], y0 + (y1 - y0) * k + self.shift[1]

    def trace(self) -> list[tuple[float, float]]:
        """Вся змейка от головы до кончика хвоста."""
        (x0, y0), (x1, y1), k = self.tail_from, self.body[-1], min(1.0, self.progress)
        return [self.head, *list(self.body)[1:], (x0 + (x1 - x0) * k, y0 + (y1 - y0) * k)]

    def path(self) -> Path:
        return Path(self.trace(), min(1.0, self.progress))

    def free(self, cell: tuple[int, int]) -> bool:
        """Можно ли сюда ползти. Кончик хвоста не мешает: пока голова доползёт, его там уже не будет."""
        if not (0 <= cell[0] < COLS and 0 <= cell[1] < ROWS) or cell in self.blocks:
            return False
        return cell not in self._tail or (cell == self.body[-1] and not self._grow)

    def step(self, dt: float) -> None:
        self.since += dt
        if self.state == DIVE:
            self._dive(dt)
        if self.state != PLAY:
            return
        self.time += dt
        self.safe = max(0.0, self.safe - dt)
        self.hidden = max(0.0, self.hidden - dt)
        self._crawl(dt)
        for act in (self._watch, self._cross, self._supply):
            if self.state == PLAY:
                act(dt)

    def _crawl(self, dt: float) -> None:
        self.progress += self.speed * dt
        if not self._arrived and self.progress >= BITE:
            self._arrived = True
            self._take()
            if self.state != PLAY:
                return
        while self.progress >= 1.0:
            way = self._next_way()
            cell = (self.body[0][0] + way[0], self.body[0][1] + way[1])
            if not self.free(cell):
                self.progress = 1.0
                self._bump(way, dt)
                return
            self._stuck, self._reach = 0.0, None
            self.way = way
            self.tail_from = self.body[-1]
            self.body.appendleft(cell)
            if self._grow:
                self._grow -= 1
            else:
                self.body.pop()
            self._tail = set(list(self.body)[1:])
            self.progress -= 1.0
            self._arrived = False
        k = math.exp(-16 * dt)
        self.shift = (self.shift[0] * k, self.shift[1] * k)

    def _next_way(self) -> tuple[int, int]:
        """Поворот из очереди, если туда можно; если пока нельзя — недолго ждёт, а змейка ползёт прямо."""
        while self._turns and self.time - self._turns[0][1] > PATIENCE:
            self._turns.popleft()
        x, y = self.body[0]
        if self._turns:
            way = self._turns[0][0]
            if way[0] * self.way[0] + way[1] * self.way[1]:  # после остановки повернула сама — это уже не вбок
                self._turns.popleft()
                return self._next_way()
            if self.free((x + way[0], y + way[1])):
                self._turns.popleft()
                return way
        return self.way

    def _bump(self, way: tuple[int, int], dt: float) -> None:
        """Дальше нельзя. Голова тянется, пока нос не упрётся в то, что нарисовано, и только потом это промах."""
        if self._reach is None:
            self._reach = self._gap(way)
        lean = self.shift[0] * way[0] + self.shift[1] * way[1]
        if lean < self._reach:
            lean = min(self._reach, lean + self.speed * dt)
            self.shift = (way[0] * lean, way[1] * lean)
            return
        self._stuck += dt
        if self._stuck >= GRACE:
            self._crash()

    def _gap(self, way: tuple[int, int]) -> float:
        """Сколько голове ещё ползти до собственного тела: на поворотах и у кончика хвоста оно нарисовано
        не до края клетки."""
        x, y = self.body[0]
        if (x + way[0], y + way[1]) not in self._tail:
            return 0.0                                       # стена и ящик — во всю клетку: нос уже упёрся
        path, gap = Path(self.trace(), 1.0), 0.45
        for i in range(12, int(path.long * 10) + 1):
            px, py = path.at(i / 10)
            ahead, aside = (px - x) * way[0] + (py - y) * way[1], abs((px - x) * way[1] + (py - y) * way[0])
            r, aside = girth(path.long - i / 10), max(0.0, aside - 0.18)      # нос не острый
            if ahead > 0 and aside < r:
                gap = min(gap, ahead - math.sqrt(r * r - aside * aside) - NOSE)
        return max(0.0, gap)

    def _crash(self) -> None:
        """Врезалась: минус здоровье, и поворачивает сама — туда, где просторнее."""
        if self.safe <= 0:
            self._hurt("crash")
            if self.state != PLAY:
                return
        if not self._ways():                          # завязалась узлом: хвост отпадает, пока не откроется выход
            self._grow, self.lost = 0, []
            while len(self.body) > 2 and not self._ways():
                self.tail_from = self.body.pop()
                self.lost.append(self.tail_from)
                self._tail = set(list(self.body)[1:])
            self.events.append("shed")
        ways = self._ways()
        self._turns.clear()
        if ways and self.way not in ways:
            self._turns.append((max(ways, key=self._room_ahead), self.time))
        self._stuck = 0.0

    def _ways(self) -> list[tuple[int, int]]:
        """Куда отсюда можно ползти, кроме как назад."""
        x, y = self.body[0]
        back = -self.way[0], -self.way[1]
        return [way for way in WAYS.values() if way != back and self.free((x + way[0], y + way[1]))]

    def _room_ahead(self, way: tuple[int, int]) -> int:
        x, y, steps = *self.body[0], 0
        while self.free((x + way[0], y + way[1])):
            x, y, steps = x + way[0], y + way[1], steps + 1
        return steps

    def _hurt(self, event: str) -> None:
        self.lives -= 1
        self.safe = SAFE
        for eye in (*self.guards, *self.cameras):
            eye.notice = 0.0
        self.events.append(event)
        if self.lives <= 0:
            self._finish()

    def _take(self) -> None:
        """Нос добрался до новой клетки: что там лежит?"""
        cell = self.body[0]
        if cell == self.ration:
            self.score += 1
            self.got += 1
            self._grow += 1
            self.events.append("eat")
            if self.score % HEAL == 0 and self.lives < LIVES:
                self.lives += 1
                self.events.append("heal")
            if self._old and self.score == self._old + 1:
                self.events.append("record")
            self.ration = None
            if self.got < self.place.need:
                self.ration = self._free_cell()
            else:
                self.open = True
                self.events.append("open")
        if cell == self.crate:
            self.crate, self.hidden = None, HIDE
            self._crate_at = self.time + HIDE + CRATE_EVERY
            self.events.append("hide")
        if self.open and cell == self.place.hatch:
            self.state, self.since, self.hidden = DIVE, 0.0, 0.0
            self.events.append("dive")

    def _dive(self, dt: float) -> None:
        """Голова доползает до люка, а за ней втягивается всё тело."""
        k = math.exp(-16 * dt)
        self.shift = (self.shift[0] * k, self.shift[1] * k)
        if self.progress < 1.0:
            self.progress = min(1.0, self.progress + 8.0 * dt)
            return
        long = self.path().long
        self.inside += max(15.0, long / 0.75) * dt
        if self.inside < long:
            return
        self._count()
        if self.level + 1 < len(self.levels):
            self.lives = min(LIVES, self.lives + 1)
            self.open_level(self.level + 1)
            self.events.append("clear")
        else:
            self.state, self.since = WIN, 0.0
            self.events.append("win")

    # --- охрана -------------------------------------------------------------------

    def _watch(self, dt: float) -> None:
        x, y = self.head
        for camera in self.cameras:
            camera.turn(self.time)
            camera.alarm = max(0.0, camera.alarm - dt)
        for guard in self.guards:
            self._patrol(guard, dt)
        for eye in (*self.guards, *self.cameras):
            if eye.gone is not None or eye.age < ARRIVE:
                continue
            seen = self.sees(eye, x, y)
            eye.curious = seen and self.hidden > 0
            if not seen or self.hidden > 0 or self.safe > 0:
                eye.notice = max(0.0, eye.notice - dt / 0.5)
                continue
            gx, gy = eye.place
            eye.notice = 1.0 if math.hypot(x - gx, y - gy) < eye.touch else eye.notice + dt / NOTICE
            if eye.notice >= 1.0:
                if isinstance(eye, Guard):  # этот уходит с доклада, через несколько секунд придёт другой
                    eye.gone = 0.0
                    self._guard_at = self.time + RELIEF
                else:
                    eye.alarm = 1.0
                self._hurt("alert")
                eye.notice = 1.0 if eye.gone is not None else 0.0
                if self.state != PLAY:
                    return
        self.guards = [guard for guard in self.guards if guard.gone is None or guard.gone < LEAVES]

    def _patrol(self, guard: Guard, dt: float) -> None:
        guard.age += dt
        if guard.gone is not None:
            guard.gone += dt
            return
        if guard.pause > 0:
            part = min(dt, guard.pause)
            guard.look = (guard.look + guard.spin * part / PAUSE) % 360
            guard.pause -= part
            if guard.pause <= 1e-6:
                guard.pause, guard.way = 0.0, -guard.way
                guard.look = guard.heading()
            return
        last = len(guard.route) - 1
        ahead = guard.at + guard.way * GUARD_SPEED * dt
        next_cell = guard.route[max(0, min(last, round(ahead + guard.way * 0.7)))]
        if not 0 <= ahead <= last or next_cell in self._tail:  # край маршрута, или дорогу перегородил «кабель»
            guard.at = max(0.0, min(float(last), guard.at))
            guard.pause, guard.spin = PAUSE, self._rng.choice((180.0, -180.0))
        else:
            guard.at = ahead

    def sees(self, eye: Guard | Camera, x: float, y: float) -> bool:
        gx, gy = eye.place
        far = math.hypot(x - gx, y - gy)
        if far < eye.touch:
            return True
        if far > eye.see:
            return False
        aside = (math.degrees(math.atan2(y - gy, x - gx)) - eye.look + 180) % 360 - 180
        return abs(aside) <= eye.half and far - 0.3 <= self.ray(gx, gy, math.atan2(y - gy, x - gx), far)

    def ray(self, x: float, y: float, angle: float, far: float = SEE) -> float:
        """Сколько клеток видно в эту сторону: до ящика или до стены, но не дальше far."""
        dx, dy, way, step = math.cos(angle), math.sin(angle), 0.0, 0.25
        while way < far:  # дошли до преграды — шаг назад, и дальше вчетверо мельче
            px, py = x + dx * (way + step), y + dy * (way + step)
            if -0.5 <= px < COLS - 0.5 and -0.5 <= py < ROWS - 0.5 and (int(px + 0.5), int(py + 0.5)) not in self.blocks:
                way += step
            elif step > 0.05:
                step /= 4
            else:
                return way
        return far

    def _new_guard(self) -> Guard | None:
        """Новый часовой: подальше от головы, на свободной прямой, и сразу на змейку не смотрит. У люка не ходит."""
        hx, hy = self.head
        taken = {cell for guard in self.guards for cell in guard.route} | self.blocks | self._tail | {self.place.hatch}
        for _ in range(160):
            x, y = self._rng.randrange(COLS), self._rng.randrange(ROWS)
            dx, dy = self._rng.choice((RIGHT, DOWN))
            route: list[tuple[int, int]] = []
            while len(route) < 9 and 0 <= x < COLS and 0 <= y < ROWS and (x, y) not in taken:
                route.append((x, y))
                x, y = x + dx, y + dy
            if len(route) < 5 or min(math.hypot(cx - hx, cy - hy) for cx, cy in route) < 4.5:
                continue
            guard = Guard(route)
            guard.look = guard.heading()
            if not self.sees(guard, hx, hy):
                return guard
        return None

    def _cross(self, _dt: float) -> None:
        """Горящий луч ловит голову. От него и коробка не спасёт."""
        x, y = self.head
        if self.safe <= 0 and any(beam.power(self.time) >= 1 and beam.far(x, y) < BEAM_WIDE for beam in self.beams):
            self._hurt("beam")

    # --- что лежит на складе ----------------------------------------------------------

    def _supply(self, dt: float) -> None:
        on_duty = sum(guard.gone is None for guard in self.guards)
        wanted = min(CROWD, sum(self.got >= need for need in self.place.guards) + self.circle)
        if on_duty < wanted and self.time >= self._guard_at:
            self._guard_at = self.time + 0.5
            guard = self._new_guard()
            if guard is not None:
                self.guards.append(guard)
                if self._tell(f"guard{on_duty}"):
                    self.events.append("guard")
                if self._tell("first"):
                    self._crate_at = self.time + CRATE_FIRST
        if self.crate is not None:
            self.crate_left -= dt
            if self.crate_left <= 0:
                self.crate, self._crate_at = None, self.time + CRATE_EVERY
        elif "first" in self._told and self.hidden <= 0 and self.time >= self._crate_at and not self.open:
            self.crate, self.crate_left = self._free_cell(), CRATE_STAYS
            if self._tell("crate"):
                self.events.append("crate")

    def _tell(self, event: str) -> bool:
        """О таком Ди говорит только один раз за уровень."""
        fresh = event not in self._told
        self._told.add(event)
        return fresh

    def _free_cell(self) -> tuple[int, int] | None:
        """Свободная клетка: не под носом, не в тупике, не на люке и не под лучом, поначалу — и не у самой стены."""
        busy = self.blocks | set(self.body) | {self.ration, self.crate, self.place.hatch}
        for beam in self.beams:
            busy |= beam.cells()
        edge = 1 if self.level < 2 else 0
        cells = [(x, y) for x in range(edge, COLS - edge) for y in range(edge, ROWS - edge) if (x, y) not in busy]
        hx, hy = self.body[0]
        good = [(x, y) for x, y in cells if abs(x - hx) + abs(y - hy) >= 4
                and sum(self.free((x + dx, y + dy)) for dx, dy in WAYS.values()) >= 3]
        return self._rng.choice(good or cells) if good or cells else None


# --- картинка -------------------------------------------------------------------

LIGHT = ("Bahnschrift Light SemiCondensed", "Bahnschrift", "Segoe UI Light", "Segoe UI")
SEMILIGHT = ("Bahnschrift SemiLight SemiCondensed", "Bahnschrift", "Segoe UI Semilight", "Segoe UI")
BOLD = ("Bahnschrift SemiBold SemiCondensed", "Bahnschrift", "Segoe UI Semibold", "Segoe UI")
TEXT, SOFT, HINT = (240, 246, 255), (200, 215, 240), (150, 172, 214)
MINT, WARM, RED, PALE, WHITE = (112, 240, 200), (255, 208, 96), (255, 92, 74), (150, 236, 255), (255, 255, 255)
SKIN, SKIN_EDGE, SKIN_LIGHT, SKIN_DARK = (84, 178, 104), (14, 48, 40), (176, 236, 160), (36, 112, 74)
CLOTH, CLOTH_EDGE = (62, 80, 120), (18, 26, 46)
UNIFORM, HELMET, HELMET_LIGHT, GUN = (122, 58, 56), (232, 116, 88), (255, 190, 160), (26, 30, 40)
CARD, CARD_DARK, CARD_EDGE, TAPE = (206, 158, 102), (150, 106, 62), (74, 50, 28), (244, 226, 188)
FLOOR_BACK, LINE, PANEL = (5, 21, 27), (92, 214, 190), (7, 27, 30)
SHADE, SHADE_K = (2, 8, 12), 0.66        # темнота на поле, пока говорит рация
BOARD_X, FIELD_X, FIELD_Y, MARGIN = 80.0, 392.0, 100.0, 48.0
FREQUENCY = "140.85"
HINTS_TALK = [("выйти", "circle"), ("пропустить", "triangle"), ("дальше", "cross")]
HINTS_CHOOSE = [("выйти", "circle"), ("уровень", "lr"), ("пропустить", "triangle"), ("дальше", "cross")]
HINTS_PLAY = [("выйти", "circle"), ("повернуть", "dpad")]
HINTS_AGAIN = [("выйти", "circle"), ("ещё раз", "cross")]
RINGING = 0.85             # вызов по рации звенит, потом — первое слово
OPENS, CLOSES = 0.20, 0.14                  # рация раскрывается, схлопывается
NOTE = 3.2                 # подсказка Ди под полем
RANK_TIME = 1.8            # новый позывной дочитывают: другая подсказка подождёт столько секунд
URGENT = ("alert", "beam", "crash", "shed")   # а эти не ждут
CARD_TIME = 1.55           # название уровня в начале игры
# конец: змейка рассыпалась, рация, слова — под удары в звуке death.wav из папки оформления
# (там они на 2.35, 2.95 и 3.92; звук начинается с опозданием в 0.05, зато время в игре на FREEZE замирает)
FREEZE, BREAK, CALL_BACK, SCREAMS, REST = 0.13, 1.25, 1.55, (2.27, 2.87, 3.84), 4.7
SCREAM = ("Снейк?", "Снейк?!", "СНЕЕЕЙК!")


class SnakeScene:
    """Рисует игру и двигает её: шаг времени — вместе с кадром, поэтому движение ровное. Кнопки кладут в keys, их разбирает
    поток отрисовки; что случилось — забирают из events (для звуков, вибрации и рекордов)."""

    failed = False
    # неподвижное нарисовано один раз и общее для всех открытий: поле, оно же в темноте, рация → (для чего, картинка)
    _plates: dict[str, tuple[object, gdip.Image]] = {}

    def __init__(self, game: Game, reached: int = 0):
        self.game = game
        self.reached = min(max(reached, game.level), len(game.levels) - 1)   # докуда доходили: оттуда и можно начать
        self.keys: deque = deque()                # стрелка (dx, dy), "ok", "skip"
        self.events: deque[str] = deque()
        self.talk: Talk | None = None
        self.choosing = self.reached > 0          # пока не начали, ←/→ меняют уровень
        self.note, self._note_at = "", -99.0
        self._later, self._rank_until = "", -99.0     # подсказка, которая ждёт, пока дочитают новый позывной
        self._t = 0.0
        self._radio = 0.0                         # рация: 0 — её нет, 1 — раскрыта
        self._lit = -99.0                         # с какой секунды она раскрыта
        self._kick = 0.0                          # удар: сильная фраза, крик
        self._voices = 0
        self._title_at = -99.0
        self._stop = 0.0                          # от удара время на миг замирает
        self._angle = self._flash = self._shake = self._white = self._pop = self._gate = 0.0
        self._bits: list[list] = []
        self._rings: list[list] = []
        self._dead: Path | None = None
        self._left_cloth: list[float] | None = None
        self._di = SpiritScene()
        self._rows: dict = {}
        self._rng = random.Random()
        self._call()

    # --- время ------------------------------------------------------------------

    @property
    def hints(self) -> list:
        if self.game.state in (READY, WIN):
            return HINTS_CHOOSE if self.choosing else HINTS_TALK
        return HINTS_AGAIN if self.game.state == OVER else HINTS_PLAY

    def say(self, text: str) -> None:
        self.note, self._note_at = text, self._t

    def _call(self) -> None:
        """Вызов по рации: перед уровнем — задание, после последнего — поздравление."""
        game = self.game
        lines = finale(game.circle) if game.state == WIN else briefing(game.level, game.circle, game.best, game.levels)
        self.talk, self._voices = Talk(lines, wait=RINGING), 0
        self.events.append("codec")

    def _press(self, key) -> None:
        game, talk = self.game, self.talk
        if talk is not None:
            if key == "ok":
                talk.next()
            elif key == "skip":
                talk.skip()
            elif self.choosing and key in (LEFT, RIGHT) and 0 <= game.level + key[0] <= self.reached:
                game.open_level(game.level + key[0])
                self._call()
        elif key == "ok":
            if game.state == OVER and game.since > 0.9:
                self._go()
        elif key != "skip":
            game.turn(key)

    def _go(self) -> None:
        """На поле. После победы — новый круг, и снова рация."""
        won = self.game.state == WIN
        self.game.start()
        self.talk, self.choosing, self._dead, self._left_cloth, self.note, self._later = None, False, None, None, "", ""
        self._angle = self._gate = 0.0
        if won:
            self._call()
        else:
            self._title_at, self._kick = self._t, 0.0
            self.events.append("go")

    def update(self, dt: float) -> None:
        """Шаг без картинки: кнопки, правила, разговор, тряска."""
        game = self.game
        self._t += dt
        while self.keys:
            self._press(self.keys.popleft())
        if self.talk is not None:
            self._listen(dt)
        if self._stop > 0:
            self._stop -= dt
        else:
            before = game.since if game.state == OVER else -1.0
            game.step(dt)
            if before >= 0:
                self._scream(before, game.since)
        while game.events:
            event = game.events.popleft()
            self._react(event)
            self.events.append(event)
        if self._later and self._t >= self._rank_until:
            self.say(self._later)
            self._later = ""
        on = game.state in (READY, WIN) or game.state == OVER and game.since > CALL_BACK
        was, self._radio = self._radio, min(1.0, self._radio + dt / OPENS) if on else max(0.0, self._radio - dt / CLOSES)
        if self._radio >= 1 > was:
            self._lit = self._t
        self._kick = max(0.0, self._kick - dt * 3.2)
        self._flash = max(0.0, self._flash - dt * 1.9)
        self._shake = max(0.0, self._shake - dt * 2.4)
        self._white = max(0.0, self._white - dt * 4.5)
        self._pop = max(0.0, self._pop - dt * 5)
        self._gate = min(1.0, self._gate + dt * 3.5) if game.open else 0.0
        for bit in self._bits:
            bit[0] += bit[2] * dt
            bit[1] += bit[3] * dt
            bit[4] += dt
        self._bits = [bit for bit in self._bits if bit[4] < bit[5]]
        for ring in self._rings:
            ring[2] += dt
        self._rings = [ring for ring in self._rings if ring[2] < ring[3]]

    def _listen(self, dt: float) -> None:
        self.talk.step(dt)
        if self.talk.started > self._voices:
            self._voices, line = self.talk.started, self.talk.line
            self._kick = 1.0 if line.hit else 0.45
            self.events.append("hit" if line.hit else "di" if line.who == NAME else "ssnake")
        if self.talk.done:
            self._go()

    def _scream(self, before: float, now: float) -> None:
        """Крики по рации: каждый — на своём ударе, каждый сильнее."""
        for i, at in enumerate(SCREAMS):
            if before < at <= now:
                self._kick = (0.55, 0.75, 1.25)[i]
                self.events.append(f"scream{i}")

    def _react(self, event: str) -> None:
        """Что видно, когда что-то случилось, и что об этом скажет Ди."""
        game = self.game
        x, y = game.head
        if event in NOTES:
            lines = NOTES[event]
            text = lines[min(len(game.guards), len(lines)) - 1] if event == "guard" else self._rng.choice(lines)
            if event in URGENT or self._t >= self._rank_until:
                self.say(text)
            else:
                self._later = text
        elif event == "eat" and any(need == game.score for need, _name in RANKS[1:]):
            self.say(f"Новый позывной: {rank(game.score)}!")
            self._rank_until = self._t + RANK_TIME
        if event == "eat":
            self._pop = 1.0
            self._burst(x, y, WARM, 13)
            self._rings.append([x, y, 0.0, 0.35, WARM, 1.2])
        elif event in ("heal", "hide"):
            self._burst(x, y, MINT if event == "heal" else TAPE, 16)
            self._rings.append([x, y, 0.0, 0.5, MINT if event == "heal" else TAPE, 1.9])
        elif event in ("alert", "crash", "beam"):
            self._flash = self._shake = 1.0
            self._stop = 0.07
            self._burst(x, y, RED, 18)
            self._rings.append([x, y, 0.0, 0.45, RED, 2.4])
        elif event == "over":
            self._stop, self._white, self._shake, self.note, self._later = FREEZE, 1.0, 1.4, "", ""
            self._dead = Path(game.trace(), min(1.0, game.progress))
            self._rings.append([x, y, 0.0, 0.7, WHITE, 5.0])
        elif event == "shed":
            for lx, ly in game.lost:
                self._burst(lx, ly, SKIN, 5, 2.5)
        elif event == "open":
            hx, hy = game.place.hatch
            self._shake = 0.35
            self._burst(hx, hy, MINT, 22)
            self._rings += [[hx, hy, -0.16 * i, 0.8, MINT, 4.0] for i in range(3)]
        elif event == "dive":
            self._later = ""
            self._rings.append([*game.place.hatch, 0.0, 0.7, MINT, 3.0])
        elif event in ("clear", "win"):
            self._white, self._bits, self._rings, self.note = 1.0, [], [], ""
            self.reached = max(self.reached, game.level)
            self._call()

    def _burst(self, x: float, y: float, colour, count: int, force: float = 4.2) -> None:
        rng = self._rng
        for _ in range(count):
            turn, way = rng.uniform(0, math.tau), rng.uniform(0.3, 1.0) * force
            self._bits.append([x, y, math.cos(turn) * way, math.sin(turn) * way, 0.0, rng.uniform(0.25, 0.6), colour])
        del self._bits[:-90]

    # --- кадр -------------------------------------------------------------------

    def field(self, width: int, s: float) -> tuple[float, float, float]:
        """Левый верхний угол поля и сторона клетки, в точках экрана."""
        room = width / s - FIELD_X - MARGIN
        cell = min(CELL, room / COLS)
        return (FIELD_X + (room - cell * COLS) / 2) * s, (FIELD_Y + (CELL - cell) * ROWS / 2) * s, cell * s

    def live(self, g, width: int, height: int, s: float, now: float, dt: float, alpha: float) -> None:
        self.update(min(dt, 0.05))
        game = self.game
        fx, fy, c = self.field(width, s)
        shake = (self._shake ** 2 * 9 + self._kick ** 2 * 3) * s
        fx, fy = fx + math.sin(now * 91) * shake, fy + math.cos(now * 78) * shake * 0.7
        a = lambda rgb, k=1.0: argb(round(255 * max(0.0, min(1.0, k * alpha))), *rgb)  # noqa: E731
        dark = self._radio >= 1.0   # под рацией темно; рисовать сразу тёмными красками вдвое быстрее, чем темнить сверху
        below = (lambda rgb, k=1.0: a(_dark(rgb), k)) if dark else a
        self._floor(g, fx, fy, c, s, alpha, dark)
        self._things(g, fx, fy, c, now, below)
        for eye in (*game.guards, *game.cameras):
            self._cone(g, fx, fy, c, eye, below)
        self._snake(g, fx, fy, c, now, dt, below)
        for beam in game.beams:
            self._beam(g, fx, fy, c, beam, now, below)
        for guard in game.guards:
            self._guard(g, fx, fy, c, guard, below)
        for camera in game.cameras:
            self._camera(g, fx, fy, c, camera, now, below)
        self._waves(g, fx, fy, c, below)
        if self._white > 0.01:
            g.rounded(fx, fy, c * COLS, c * ROWS, 10 * s, fill=a(WHITE, self._white ** 2 * 0.62))
        self._board(g, s, now, a)
        if self._radio > 0:
            self._panel(g, fx, fy, c, s, now, a, alpha)
        else:
            self._title(g, fx, fy, c, s, a)
            self._caption(g, fx, fy, c, s, a, alpha)

    def _ready(self, name: str, key: tuple, width: int, height: int, paint: Callable) -> gdip.Image:
        """Готовая картинка; для другого экрана или уровня рисуем её заново."""
        old = self._plates.get(name)
        if old is None or old[0] != key:
            image = gdip.Image.blank(width, height)
            with gdip.Graphics.on_image(image) as g:
                g.clear(0)
                paint(g)
            self._plates[name] = key, image
            if old is not None:
                old[1].close()
        return self._plates[name][1]

    # --- поле -------------------------------------------------------------------

    def _floor(self, g, fx, fy, c, s, alpha, dark: bool) -> None:
        place, pad = self.game.place, round(14 * s)

        def paint(pg) -> None:
            _warehouse(pg, pad, c, s, place)
            if dark:
                pg.rounded(pad, pad, c * COLS, c * ROWS, 10 * s, fill=argb(round(255 * SHADE_K), *SHADE))

        plate = self._ready("поле в темноте" if dark else "поле", (round(c, 2), round(s, 3), place.name),
                            round(c * COLS) + 2 * pad, round(c * ROWS) + 2 * pad, paint)
        g.blit(plate, round(fx) - pad, round(fy) - pad, alpha)

    def _things(self, g, fx, fy, c, now, a) -> None:
        game, k = self.game, c / CELL
        _hatch(g, fx + (game.place.hatch[0] + 0.5) * c, fy + (game.place.hatch[1] + 0.5) * c, k, self._gate, now, a,
               game.place.hue)
        if game.ration is not None and game.state != READY:
            x, y = fx + (game.ration[0] + 0.5) * c, fy + (game.ration[1] + 0.5) * c + math.sin(now * 3.2) * 1.6 * k
            g.glow(a(WARM, 0.40 + 0.12 * math.sin(now * 5)), x, y, 25 * k)
            _ration(g, x, y, k, a)
        if game.crate is not None and (game.crate_left > 3 or math.sin(now * 16) > -0.4):
            x, y = fx + (game.crate[0] + 0.5) * c, fy + (game.crate[1] + 0.5) * c
            g.glow(a(TAPE, 0.42 + 0.14 * math.sin(now * 6)), x, y, 27 * k)
            with g.at(x, y, k * 0.82, turn=math.sin(now * 2.2) * 5):
                _carton(g, a, eyes=False)

    def _waves(self, g, fx, fy, c, a) -> None:
        """Искры и расходящиеся кольца."""
        k = c / CELL
        for x, y, _vx, _vy, age, life, colour in self._bits:
            g.ellipse(a(colour, 1 - age / life), fx + (x + 0.5) * c, fy + (y + 0.5) * c, 2.8 * k)
        for x, y, age, life, colour, size in self._rings:
            if age > 0:
                part = age / life
                g.ellipse(a(colour, 0.9 * (1 - part) ** 1.5), fx + (x + 0.5) * c, fy + (y + 0.5) * c,
                          (0.4 + size * (1 - (1 - part) ** 3)) * c, width=(5 * (1 - part) + 0.8) * k)

    # --- змейка -------------------------------------------------------------------

    def _snake(self, g, fx, fy, c, now, dt, a) -> None:
        game, k = self.game, c / CELL
        on_screen = lambda cells: [(fx + (x + 0.5) * c, fy + (y + 0.5) * c) for x, y in cells]  # noqa: E731
        if game.state == WIN:
            return
        if game.state == OVER and self._dead is not None:
            self._fall_apart(g, on_screen, fx, fy, c, k, now, dt, a)
            return
        blink = game.safe > 0 and game.state == PLAY and math.sin(now * 32) < -0.1
        ink = (lambda rgb, part=1.0: a(mix(FLOOR_BACK, rgb, 0.38), part)) if blink else a
        path = Path(on_screen(game.trace()), min(1.0, game.progress), c)
        self._body(g, path, path.long - game.inside, game.inside, k, ink)
        if game.state == DIVE and game.progress >= 1.0:
            x, y = on_screen([game.place.hatch])[0]
            g.glow(a((0, 8, 6), 0.95), x, y, 17 * k)         # уходит в темноту люка
            return
        goal = math.degrees(math.atan2(game.way[1], game.way[0]))
        self._angle += ((goal - self._angle + 180) % 360 - 180) * (1 - math.exp(-22 * dt))
        size = 1.0 if game.state != DIVE else 1.15 - 0.4 * game.progress
        with g.at(*path.spots[0], k * size, turn=self._angle):
            if game.hidden > 0:
                if game.hidden > 2 or math.sin(now * 18) > -0.5:
                    with g.at(0, 0, 1.12, turn=math.sin(now * 9) * 4):
                        _carton(g, a, eyes=True)
                    return
            _head(g, ink, now)

    @staticmethod
    def _body(g, path: Path, long: float, shift: float, k: float, ink) -> None:
        """Тело длиной long; shift — на столько клеток оно уже втянулось в люк: узор едет вместе со змейкой."""
        if long < 0.15:
            return
        taper = min(TAPER, long)
        tail = [path.at(long - taper * (1 - i / TAIL)) for i in range(TAIL + 1)]
        trunk = path.line(long - taper)
        for colour, more in ((SKIN_EDGE, 3.5), (SKIN, 1.0)):
            for i, (x, y) in enumerate(tail):                                    # хвост плавно сходит на нет
                g.ellipse(ink(colour), x, y, (9.0 * (1 - (i / TAIL) ** 1.25) + more) * k)
            g.curve(trunk, ink(colour), (18 + 2 * more) * k, tension=0)
        first = 0.9 - shift
        for i in range(max(0, math.ceil((0.2 - first) * 2)), int((long - first - 1.0) * 2) + 1):
            x, y = path.at(first + i * 0.5)
            g.ellipse(ink(SKIN_DARK if i % 2 else SKIN_LIGHT), x, y, (4.6 if i % 2 else 2.0) * k)

    def _fall_apart(self, g, on_screen, fx, fy, c, k, now, dt, a) -> None:
        """Конец: змейка вспыхивает и рассыпается от хвоста к голове, а повязка медленно падает на пол."""
        t, path = self.game.since, self._dead
        part = min(1.0, max(0.0, t - 0.10) / (BREAK - 0.10)) ** 1.6
        left = path.long * (1 - part)
        head = path.spots[0]
        if t < BREAK:
            white = max(0.0, 1 - t / 0.16) if self._stop <= 0 else 1.0
            pale = (lambda rgb, p=1.0: a(tuple(round(v + (255 - v) * white) for v in rgb), p))
            self._body(g, Path(on_screen(path.spots), path.first, c), left, 0.0, k, pale)
            if part > 0 and left > 0.3:
                x, y = path.at(left)
                self._burst(x, y, SKIN_LIGHT if int(t * 60) % 2 else SKIN, 2, 3.0)
            hx, hy = on_screen([head])[0]
            tremble = 2.2 * k * min(1.0, t / 0.4)
            with g.at(hx + math.sin(now * 97) * tremble, hy + math.cos(now * 83) * tremble,
                      k * (1 + 0.30 * white + 0.10 * part), turn=self._angle + math.sin(now * 46) * 14 * part):
                _head(g, pale, now, dead=True)
            return
        if self._left_cloth is None:
            self._left_cloth = [t]
            self._shake = 0.8
            self._burst(*head, SKIN_LIGHT, 26, 6.5)
            self._burst(*head, WHITE, 12, 3.5)
            self._rings.append([*head, 0.0, 0.6, SKIN_LIGHT, 3.2])
        fall = min(1.0, (t - self._left_cloth[0]) / 1.1)
        x, y = fx + (head[0] + 0.5) * c, fy + (head[1] + 0.5) * c
        with g.at(x + math.sin(fall * 9) * (1 - fall) * 14 * k, y - math.sin(fall * math.pi) * 20 * k,
                  k * (1.15 - 0.15 * fall), turn=math.sin(fall * 7) * 50 * (1 - fall) - 18):
            _bandana(g, a, now if fall < 1 else 0.0)

    # --- охрана ---------------------------------------------------------------------

    def _power(self, eye) -> float:
        return min(1.0, eye.age / ARRIVE) * (1 - (eye.gone or 0.0) / LEAVES)

    def _cone(self, g, fx, fy, c, eye, a) -> None:
        """Что видит часовой или камера: ящики заслоняют. Чем ближе к тревоге, тем краснее."""
        power = self._power(eye)
        if power <= 0.02:
            return
        if self.game.hidden > 0:
            power *= 0.45
        x, y = eye.place
        px, py, rays = fx + (x + 0.5) * c, fy + (y + 0.5) * c, 18
        angles = [math.radians(eye.look - eye.half + 2 * eye.half * i / rays) for i in range(rays + 1)]
        far = [self.game.ray(x, y, angle, eye.see) for angle in angles]
        camera = isinstance(eye, Camera)
        hot = 1.0 if camera and eye.alarm > 0 else min(1.0, eye.notice * 1.4)
        colour = tuple(round(p + (q - p) * hot) for p, q in zip(WARM if camera else PALE, RED))
        for part, light in ((1.0, 0.15), (0.72, 0.10), (0.42, 0.12)):  # к часовому — ярче
            g.polygon([(px, py)] + [(px + math.cos(angle) * way * part * c, py + math.sin(angle) * way * part * c)
                                    for angle, way in zip(angles, far)], fill=a(colour, light * power * (1 + hot)))
        edge = [(px + math.cos(angle) * way * c, py + math.sin(angle) * way * c) for angle, way in zip(angles, far)]
        g.curve(edge, a(colour, 0.45 * power), 1.6 * c / CELL, tension=0)

    def _guard(self, g, fx, fy, c, guard: Guard, a) -> None:
        power = self._power(guard)
        if power <= 0.02:
            return
        k = c / CELL
        x, y = guard.place
        px, py = fx + (x + 0.5) * c, fy + (y + 0.5) * c
        step = math.sin(guard.at * 9) * (0 if guard.pause else 2.2)
        with g.at(px, py, k * (1.25 - 0.25 * power), turn=guard.look):
            with g.at(-2, 0, 0.5, 1.0):
                g.ellipse(a(CLOTH_EDGE, power), 0, step * 0.4, 14.2)
                g.ellipse(a(UNIFORM, power), 0, step * 0.4, 12.6)
            g.line(a(CLOTH_EDGE, power), 0, 9, 11, 5, 5.4)
            g.line(a(GUN, power), 3, 5.5, 22, 4.2, 4.0)
            g.ellipse(a(CLOTH_EDGE, power), 0, 0, 9.8)
            g.ellipse(a(HELMET, power), 0, 0, 8.4)
            g.ellipse(a(HELMET_LIGHT, 0.8 * power), -2.2, -2.8, 2.8)
            g.arc(a(GUN, power), 0, 0, 7.4, -42, 84, 3.2, False)
        self._sign(g, px, py - 17 * k, k, guard, a, power)

    @staticmethod
    def _sign(g, x, y, k, eye, a, power) -> None:
        """«!» или «?» над тем, кто заметил."""
        if eye.gone is not None or eye.notice > 0.3:
            box.exclaim(g, x, y, 0.72 * k, a(box.ALARM, power if eye.gone is not None else eye.notice))
        elif eye.curious:
            g.text("?", g.font(SEMILIGHT, 34 * k), a(WARM, power), x - 30 * k, y - 35 * k, 60 * k, 40 * k, gdip.ALIGN_CENTER)

    def _camera(self, g, fx, fy, c, camera: Camera, now, a) -> None:
        k = c / CELL
        px, py = fx + (camera.x + 0.5) * c, fy + (camera.y + 0.5) * c
        g.ellipse(a((18, 24, 34)), px, py, 8 * k)
        with g.at(px, py, k, turn=camera.look):
            g.rounded(-9, -6.5, 20, 13, 3, fill=a((92, 104, 124)), outline=a((16, 22, 32)), width=2)
            g.polygon([(11, -4.5), (17, -7), (17, 7), (11, 4.5)], fill=a((40, 48, 64)), outline=a((16, 22, 32)), width=1.4)
            g.ellipse(a(RED, 1.0 if camera.alarm > 0 or now * 1.4 % 1.0 < 0.5 else 0.25), -4, 0, 2.4)
        inward = math.radians(camera.middle)
        self._sign(g, px + math.cos(inward) * 26 * k, py + (math.sin(inward) * 26 + 18) * k, k, camera, a, 1.0)

    def _beam(self, g, fx, fy, c, beam: Beam, now, a) -> None:
        k, power = c / CELL, beam.power(self.game.time)
        x0, y0 = fx + (beam.x0 + 0.5) * c, fy + (beam.y0 + 0.5) * c
        x1, y1 = fx + (beam.x1 + 0.5) * c, fy + (beam.y1 + 0.5) * c
        if power > 0:
            light = 0.86 + 0.14 * math.sin(now * 41) if power >= 1 else power * 0.5 * (math.sin(now * 50) > 0)
            for colour, part, wide in ((RED, 0.18, 17), (RED, 0.55, 6), ((255, 226, 214), 0.95, 2)):
                g.line(a(colour, part * light), x0, y0, x1, y1, (wide if power >= 1 else 2) * k)
        for x, y in ((x0, y0), (x1, y1)):
            g.rounded(x - 7 * k, y - 5 * k, 14 * k, 10 * k, 3 * k, fill=a((58, 46, 58)), outline=a((14, 12, 20)),
                      width=1.6 * k)
            g.ellipse(a(RED if power > 0 else (110, 70, 74)), x, y, 2.6 * k)

    # --- табло ----------------------------------------------------------------------

    def _board(self, g, s, now, a) -> None:
        game = self.game
        x, w = BOARD_X * s, 306 * s
        hue = game.place.hue
        g.text(f"{TITLE} · уровень {game.level + 1}", g.font(LIGHT, 28 * s), a(SOFT, 0.75), x, 148 * s, w + 6 * s, 46 * s)
        if game.state == READY:
            self._invite(g, x, w, s, now, a)
            return
        text = str(game.score)
        g.text(text, g.font(SEMILIGHT, (104 + 9 * self._pop) * s), a(TEXT), x - 6 * s, 192 * s, w, 130 * s)
        g.text(_rations(game.score), g.font(LIGHT, 28 * s), a(SOFT, 0.8),
               x + g.measure(text, g.font(SEMILIGHT, 104 * s)) - 14 * s, 249 * s, 150 * s, 46 * s)
        if game.state in (OVER, WIN):
            k = min(1.0, max(0.0, game.since - (REST if game.state == OVER else 0.4)) / 0.5)
            g.text("Позывной", g.font(LIGHT, 24 * s), a(SOFT, 0.75 * k), x, 350 * s, w, 36 * s)
            g.text(rank(game.score), g.font(LIGHT, 40 * s), a(MINT, k), x, 378 * s, w + 20 * s, 56 * s)
            g.text("Новый рекорд!" if game.record else f"Рекорд: {game.best}", g.font(LIGHT, 28 * s), a(WARM, k),
                   x, 440 * s, w, 44 * s)
            return
        need, step = game.place.need, min(24.0, 246 / game.place.need) * s      # сколько пайков до люка
        for i in range(need):
            g.rounded(x + i * step, 326 * s, step - 6 * s, 16 * s, 3 * s, fill=a(WARM if i < game.got else hue,
                                                                                 0.95 if i < game.got else 0.22))
        low = game.lives == 1
        g.text("LIFE", g.font(SEMILIGHT, 24 * s), a(RED if low else MINT, 0.95), x, 356 * s, 90 * s, 34 * s)
        for i in range(LIVES):
            left = x + i * 82 * s
            bar = [(left + 8 * s, 394 * s), (left + 82 * s, 394 * s), (left + 74 * s, 410 * s), (left, 410 * s)]
            on = i < game.lives and not (low and math.sin(now * 9) < -0.3)
            g.polygon(bar, fill=a(RED if low else MINT, 0.92 if on else 0.13))
        if game.hidden > 0:
            g.text("Под коробкой", g.font(LIGHT, 28 * s), a(TAPE), x, 428 * s, w, 44 * s)
            g.rounded(x, 476 * s, 238 * s, 7 * s, 3.5 * s, fill=a(TAPE, 0.2))
            g.rounded(x, 476 * s, max(7.0, 238 * game.hidden / HIDE) * s, 7 * s, 3.5 * s, fill=a(TAPE, 0.95))
        elif any(guard.gone is not None for guard in game.guards) or game.safe > SAFE - 1.4 and self._flash > 0:
            g.text("ТРЕВОГА", g.font(SEMILIGHT, 34 * s), a(RED, 0.65 + 0.35 * math.sin(now * 20)), x, 426 * s, w, 48 * s)
        elif game.open:
            g.text("Люк открыт!", g.font(LIGHT, 32 * s), a(MINT, 0.72 + 0.28 * math.sin(now * 7)), x, 426 * s, w, 46 * s)
        elif game.guards:
            g.text(f"Часовых: {len(game.guards)}", g.font(LIGHT, 28 * s), a(TEXT, 0.85), x, 428 * s, w, 44 * s)

    def _invite(self, g, x, w, s, now, a) -> None:
        """Табло, пока говорит рация: какой уровень и что на нём делать."""
        game = self.game
        g.text(game.place.name, g.font(LIGHT, 50 * s), a(TEXT), x, 200 * s, w + 10 * s, 72 * s)
        if self.choosing:
            for way, shown in ((-1, game.level > 0), (1, game.level < self.reached)):
                nudge = (0.5 + 0.5 * math.sin(now * 4)) * 3 * way
                cx = x + (12 + nudge if way < 0 else 72 + nudge) * s
                g.curve([(cx - 5 * way * s, 284 * s), (cx + 5 * way * s, 294 * s), (cx - 5 * way * s, 304 * s)],
                        a(WARM, 0.95 if shown else 0.2), 3.2 * s, tension=0)
            g.text(f"{game.level + 1} из {len(game.levels)}", g.font(LIGHT, 24 * s), a(WARM, 0.95), x + 92 * s, 276 * s, w,
                   36 * s)
        top = 326 if self.choosing else 286
        need = game.place.need
        for i, line in enumerate((f"Соберите {need} {_rations(need)}", "и не попадайтесь на глаза.", "Стрелка — поворот.")):
            g.text(line, g.font(LIGHT, 23 * s), a(SOFT, 0.92), x, (top + i * 36 + (i == 2) * 10) * s, w + 6 * s, 38 * s)
        if game.best:
            g.text(f"Рекорд: {game.best}", g.font(LIGHT, 28 * s), a(WARM, 0.95), x, 456 * s, w, 44 * s)

    def _title(self, g, fx, fy, c, s, a) -> None:
        """Название уровня впечатывается в поле, когда игра начинается."""
        t = self._t - self._title_at
        if t >= CARD_TIME or self.game.state != PLAY:
            return
        fw, fh, out = c * COLS, c * ROWS, max(0.0, (t - 1.15) / (CARD_TIME - 1.15))
        k, hue, cx, cy = min(1.0, t / 0.09) * (1 - out) ** 2, self.game.place.hue, fx + fw / 2, fy + fh * 0.42
        band = 132 * s * (1 - 0.7 * out)
        g.fill_rect(a((2, 8, 12), 0.86 * k), round(fx), round(cy - band / 2), round(fw), round(band))
        reach = fw / 2 * (1 - (1 - min(1.0, t / 0.35)) ** 3)
        for side in (-1, 1):
            g.line(a(hue, 0.9 * k), cx - reach, cy + side * band / 2, cx + reach, cy + side * band / 2, 2.4 * s)
        for text, names, size, dy, start in ((f"УРОВЕНЬ {self.game.level + 1}", SEMILIGHT, 30, -36, 0.10),
                                             (self.game.place.name.upper(), BOLD, 62, 14, 0.0)):
            if t >= start:
                with g.at(cx + (t - 0.6) * 10 * s, cy + dy * s, slam(t - start, 0.20, 1.5)):
                    font, high = g.font(names, size * s), size * 1.5 * s
                    g.text(text, font, a(hue if size < 40 else TEXT, k), -fw / 2, -high / 2, fw, high, gdip.ALIGN_CENTER)

    # --- рация ----------------------------------------------------------------------

    def _caption(self, g, fx, fy, c, s, a, alpha) -> None:
        """Подсказка Ди под полем."""
        t = self._t - self._note_at
        if not self.note or t > NOTE:
            return
        k = min(1.0, t / 0.12, (NOTE - t) / 0.4)
        y = fy + c * ROWS + 30 * s
        self._di.portrait(g, fx + 18 * s, y, 0.19 * s, self._t, alpha * k, punch=slam(t, 0.16, 0.7))
        rows, starts = self._laid(g, self.note, LIGHT, 25 * s, c * COLS)
        write(g, rows[:1], [start * 0.6 for start in starts], t, g.font(LIGHT, 25 * s), lambda rgb, p: a(rgb, p * k),
              TEXT, WARM, fx + 44 * s, y - 20 * s, 40 * s)

    def _laid(self, g, text: str, names, size: float, width: float) -> tuple[list, list[float]]:
        key = (text, round(size, 1), round(width))
        if key not in self._rows:
            font = g.font(names, size)
            self._rows[key] = layout(text, lambda part: g.measure(part, font), width), Talk([_Text(text)]).starts
        return self._rows[key]

    def _panel(self, g, fx, fy, c, s, now, a, alpha) -> None:
        """Рация посреди поля: перед уровнем — задание, после конца — известно что."""
        game, k = self.game, self._radio
        fw, fh = c * COLS, c * ROWS
        w, h, pad = min(fw - 24 * s, 664 * s), 330 * s, round(4 * s)
        plate = self._ready("рация", (round(w), round(s, 3)), round(w) + 2 * pad, round(h) + 2 * pad,
                            lambda pg: _radio_plate(pg, pad, w, h, s))
        if k < 1:                                               # раскрывается из светлой полоски, в неё же и схлопывается
            g.rounded(fx, fy, fw, fh, 10 * s, fill=a(SHADE, SHADE_K * k))
            tall = max(6 * s, h * k ** 2)
            g.rounded(fx + (fw - w) / 2, fy + (fh - tall) / 2, w, tall, min(12 * s, tall / 2),
                      fill=a(mix(PALE, PANEL, k * 1.6)), outline=a(mix(WHITE, LINE, k)), width=(1.8 + 4 * (1 - k)) * s)
            return
        jolt = self._kick ** 2 * 10 * s
        x = round(fx + (fw - w) / 2 + math.sin(now * 88) * jolt)
        y = round(fy + (fh - h) / 2 + math.cos(now * 73) * jolt * 0.7)
        g.blit(plate, x - pad, y - pad, alpha)
        over, talk, t = game.state == OVER, self.talk, self._t - self._lit
        speaker = "" if over or talk is None or talk.t < 0 else talk.line.who
        self._faces(g, x, y, w, s, now, a, alpha, speaker, over, t)
        cx = x + w / 2
        ringing = not over and talk is not None and talk.t < 0
        g.text("ВЫЗОВ" if ringing else "ЧАСТОТА", g.font(SEMILIGHT, 17 * s), a(MINT, 0.6 + 0.4 * ringing), cx - 100 * s,
               y + 24 * s, 200 * s, 26 * s, gdip.ALIGN_CENTER)
        if not ringing or now * 5 % 1.0 < 0.62:
            g.text(FREQUENCY, g.font(SEMILIGHT, 62 * s), a(MINT), cx - 130 * s, y + 42 * s, 260 * s, 80 * s,
                   gdip.ALIGN_CENTER)
        loud = talk is not None and talk.speaking or over and self._kick > 0.12
        for i in range(11):                                     # голос: столбики громкости
            size = 5 + (24 * abs(math.sin(now * (7 + i * 1.7) + i * i)) * (1 - abs(i - 5) / 7) * (1 + 0.5 * self._kick)
                        if loud else 0)
            g.rounded(cx + (i - 5) * 15 * s - 4 * s, y + (146 - size) * s, 8 * s, 2 * size * s, 4 * s,
                      fill=a(RED if over else MINT, 0.9 if loud else 0.35))
        if over:
            self._cries(g, cx, y + 190 * s, w, s, now, a)
        elif talk is not None and talk.t >= 0:
            self._phrase(g, talk, x, y, w, s, now, a)

    def _phrase(self, g, talk: Talk, x, y, w, s, now, a) -> None:
        """Кто говорит и что: слова впечатываются по одному."""
        line, short = talk.line, talk.line.hit and len(talk.line.text) <= 20
        colour = WARM if line.who == NAME else MINT
        g.text(line.who, g.font(SEMILIGHT, 22 * s), a(colour), x + 24 * s, y + 184 * s, 160 * s, 30 * s)
        size, leading = (50, 62) if short else (29, 38)
        rows, _ = self._laid(g, line.text, BOLD if short else LIGHT, size * s, w - 48 * s)
        write(g, rows, talk.starts, talk.t, g.font(BOLD if short else LIGHT, size * s), a, TEXT, colour, x + 24 * s,
              y + (216 if short else 212) * s, leading * s, strong=line.hit)
        if talk.typed and now * 1.6 % 1.0 < 0.6:                # можно дальше
            px, py = x + w - 34 * s, y + 304 * s
            g.polygon([(px - 8 * s, py - 5 * s), (px + 8 * s, py - 5 * s), (px, py + 6 * s)], fill=a(colour, 0.9))

    def _faces(self, g, x, y, w, s, now, a, alpha, speaker: str, over: bool, t: float) -> None:
        """Два окошка: слева Ди, справа Снейк. Кто говорит, тот ближе; сильная фраза бьёт из его окошка."""
        pw, ph, top = 140 * s, 156 * s, y + 20 * s
        for name, left in ((NAME, x + 20 * s), (SNAKE, x + w - 20 * s - pw)):
            cx, cy = left + pw / 2, top + ph / 2
            if over and name == SNAKE or t < 0.16:
                _noise(g, left, top, pw, ph, s, now, a)
                if over and name == SNAKE:
                    g.text("НЕТ СВЯЗИ", g.font(SEMILIGHT, 22 * s), a(RED, 0.65 + 0.35 * math.sin(now * 9)), left,
                           cy - 20 * s, pw, 40 * s, gdip.ALIGN_CENTER)
                continue
            talks = speaker == name or over
            punch = self._kick if talks else 0.0
            if punch > 0.5:                                     # лучи от удара
                for i in range(16):
                    turn = i * math.tau / 16 + 0.2
                    r0, r1 = 54 * s, (60 + 30 * punch) * s
                    ex = max(left, min(left + pw, cx + math.cos(turn) * r1))
                    ey = max(top, min(top + ph, cy + math.sin(turn) * r1))
                    g.line(a(WHITE, punch - 0.45), cx + math.cos(turn) * r0, cy + math.sin(turn) * r0, ex, ey, 3 * s)
            size = 1 + 0.17 * punch + (0.04 if talks else 0.0)
            if name == NAME:
                mood = WIDE if over else self.talk.line.mood if speaker == NAME and self.talk is not None else HAPPY
                self._di.portrait(g, cx, cy + 2 * s, 0.56 * s, self._t, alpha, mood, size)
            else:
                with g.at(cx, cy, s * size):
                    _portrait(g, a, now, talks and self.talk is not None and self.talk.speaking)
            if speaker and not talks:                           # слушает — в тени
                g.rounded(left, top, pw, ph, 6 * s, fill=a(SHADE, 0.45))
            elif talks and not over or punch:
                g.rounded(left, top, pw, ph, 6 * s, outline=a(WHITE if punch > 0.5 else WARM if name == NAME else MINT,
                                                              0.55 + 0.45 * punch), width=(2 + 3 * punch) * s)

    def _cries(self, g, cx, y, w, s, now, a) -> None:
        """«Снейк? Снейк?! СНЕЕЕЙК!» — каждое слово на своём ударе; последнее — во всю рацию."""
        t = self.game.since
        big = t - SCREAMS[2]
        if big < 0:
            sizes, gap = (38 * s, 48 * s), 30 * s
            wide = [g.measure(word, g.font(SEMILIGHT, size)) for word, size in zip(SCREAM, sizes)]
            x = cx - (sum(wide) + gap) / 2
            for word, size, long, at in zip(SCREAM, sizes, wide, SCREAMS):
                if t >= at:
                    with g.at(x + long / 2, y + 46 * s, slam(t - at, 0.18, 1.1)):
                        g.text(word, g.font(SEMILIGHT, size), a(TEXT), -long / 2, -45 * s, long + 30 * s, 90 * s)
                x += long + gap
            return
        tremble = 5 * s * max(0.0, 1 - big / 1.6)
        font = g.font(BOLD, 86 * s)
        with g.at(cx + math.sin(now * 81) * tremble, y + 46 * s + math.cos(now * 67) * tremble * 0.6,
                  slam(big, 0.22, 1.7)):
            g.text(SCREAM[2], font, a(RED), -w / 2, -60 * s, w, 120 * s, gdip.ALIGN_CENTER)
        k = min(1.0, max(0.0, t - REST) / 0.4)
        g.text("О П Е Р А Ц И Я   П Р О В А Л Е Н А", g.font(SEMILIGHT, 19 * s), a(SOFT, 0.8 * k), cx - w / 2, y + 96 * s, w,
               30 * s, gdip.ALIGN_CENTER)


@dataclass(frozen=True)
class _Text:
    text: str


def _dark(rgb: tuple) -> tuple:
    """Краска, какой она видна сквозь темноту под рацией."""
    return tuple(round(v * (1 - SHADE_K) + d * SHADE_K) for v, d in zip(rgb, SHADE))


def _tint(hue: tuple, k: float, base: tuple = (4, 14, 20)) -> tuple:
    """Оттенок уровня: k — насколько ярче тёмного base."""
    return tuple(round(b + (h - b) * k) for h, b in zip(hue, base))


def _radio_plate(g, pad: int, w: float, h: float, s: float) -> None:
    """Рация без лиц и слов: рамка, два окошка, строчки старого экрана."""
    g.rounded(pad, pad, w, h, 12 * s, fill=argb(247, *PANEL), outline=argb(191, *LINE), width=1.8 * s)
    for left in (20 * s, w - 160 * s):
        g.rounded(pad + left, pad + 20 * s, 140 * s, 156 * s, 6 * s, fill=argb(230, 10, 48, 48),
                  outline=argb(153, *LINE), width=1.6 * s)
    for i in range(int(h / (5 * s)) - 3):
        g.line(argb(15, *LINE), pad + 8 * s, pad + (10 + i * 5) * s, pad + w - 8 * s, pad + (10 + i * 5) * s, 1.0)


def _rations(n: int) -> str:
    """пайков / паёк / пайка — по-русски."""
    if n % 10 == 1 and n % 100 != 11:
        return "паёк"
    return "пайка" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "пайков"


def _noise(g, x, y, w, h, s, now, a) -> None:
    """Помехи в окошке рации."""
    rng = random.Random(int(now * 18))
    for _ in range(24):
        top, left = y + rng.uniform(6, h / s - 6) * s, x + rng.uniform(4, 90) * s
        right = min(x + w - 4 * s, left + rng.uniform(8, 80) * s)
        g.line(a(MINT, rng.uniform(0.08, 0.5)), left, top, right, top, rng.uniform(1, 4) * s)


def _warehouse(g, pad: int, c: float, s: float, place: Level) -> None:
    """Пол с сеткой, рамка и ящики — то, что не движется. Всё — оттенки одного цвета, у каждого уровня своего."""
    w, h, hue = c * COLS, c * ROWS, place.hue
    g.rounded(pad - 6 * s, pad - 6 * s, w + 12 * s, h + 12 * s, 12 * s, fill=argb(236, *_tint(hue, 0.055)),
              outline=argb(150, *hue), width=1.8 * s)
    for i in range(1, COLS):
        g.line(argb(46 if i % 4 == 0 else 22, *hue), pad + i * c, pad, pad + i * c, pad + h, 1.0 * s)
    for i in range(1, ROWS):
        g.line(argb(46 if i % 4 == 0 else 22, *hue), pad, pad + i * c, pad + w, pad + i * c, 1.0 * s)
    g.rounded(pad, pad, w, h, 6 * s, outline=argb(110, *hue), width=1.4 * s)
    for sx, sy in ((0, 0), (1, 0), (0, 1), (1, 1)):   # уголки, как в видоискателе
        x, y = pad + sx * w + (7 if sx else -7) * s, pad + sy * h + (7 if sy else -7) * s
        dx, dy = (-1 if sx else 1) * 26 * s, (-1 if sy else 1) * 26 * s
        g.curve([(x + dx, y), (x, y), (x, y + dy)], argb(235, *_tint(hue, 1.0)), 3.2 * s, tension=0)
    for x, y, bw, bh in place.crates:
        left, top, wide, high, rise = pad + x * c + 2 * s, pad + y * c + 2 * s, bw * c - 4 * s, bh * c - 4 * s, 7 * s
        g.rounded(left + 5 * s, top + 6 * s, wide, high, 4 * s, fill=argb(120, 0, 4, 8))                    # тень
        g.rounded(left, top, wide, high, 4 * s, fill=argb(255, *_tint(hue, 0.20)), outline=argb(255, *_tint(hue, 0.50)),
                  width=1.6 * s)
        g.rounded(left, top, wide, high - rise, 4 * s, fill=argb(255, *_tint(hue, 0.36)), outline=argb(255, *hue),
                  width=1.8 * s)
        for i in range(bw):
            for j in range(bh):                       # крышки: крест на каждом ящике
                cx, cy, r = left + (i + 0.5) * wide / bw, top + (j + 0.5) * (high - rise) / bh, c * 0.26
                for way in (-1, 1):
                    g.line(argb(80, *hue), cx - r, cy - r * way * 0.8, cx + r, cy + r * way * 0.8, 1.6 * s)


def _hatch(g, x: float, y: float, k: float, open_: float, now: float, a, hue: tuple) -> None:
    """Люк в полу: пока закрыт — крышка с вентилем, открылся — из него бьёт свет."""
    if open_ > 0:
        g.glow(a(MINT, (0.50 + 0.16 * math.sin(now * 6)) * open_), x, y, 46 * k)
    with g.at(x, y, k):
        g.rounded(-15, -15, 30, 30, 5, fill=a(_tint(hue, 0.16)), outline=a(MINT if open_ else hue, 0.55 + 0.45 * open_),
                  width=2)
        if open_ < 1:
            with g.at(0, 0, 1 - 0.3 * open_, turn=open_ * 200):
                g.ellipse(a(hue, 0.42 * (1 - open_)), 0, 0, 7, width=2)
                for i in range(3):
                    turn = i * math.tau / 3
                    g.line(a(hue, 0.42 * (1 - open_)), 0, 0, math.cos(turn) * 7, math.sin(turn) * 7, 2)
        if open_ > 0:
            half = 11.5 * min(1.0, open_ * 1.2)
            g.rounded(-half, -half, 2 * half, 2 * half, 4, fill=a((0, 14, 12), open_))
            for i in range(3):                        # уголки бегут внутрь: сюда
                part = (now * 0.9 + i / 3) % 1.0
                r = 25 - 13 * part
                for side in (-1, 1):
                    light = math.sin(math.pi * part) * open_ * 0.9
                    g.curve([(side * r, -5), (side * (r - 5), 0), (side * r, 5)], a(MINT, light), 2.4, tension=0)
                    g.curve([(-5, side * r), (0, side * (r - 5)), (5, side * r)], a(MINT, light), 2.4, tension=0)


def _ration(g, x: float, y: float, k: float, a) -> None:
    """Паёк: консервная банка с этикеткой."""
    with g.at(x, y, k):
        g.rounded(-9, -10.5, 18, 21, 4, fill=a((132, 146, 84)), outline=a((40, 46, 24)), width=1.6)
        g.rounded(-9, -4.5, 18, 9.5, 1, fill=a((244, 234, 200)))
        g.line(a((196, 72, 58)), -5, 0.2, 5, 0.2, 2.6)
        g.line(a((206, 218, 150)), -6.4, -8, 6.4, -8, 1.6)


def _carton(g, a, eyes: bool) -> None:
    """Коробка сверху; eyes — под ней кто-то есть (смотрит вправо)."""
    g.rounded(-15, -15, 30, 30, 3, fill=a(CARD), outline=a(CARD_EDGE), width=2)
    g.line(a(CARD_DARK), -14, 0, 14, 0, 1.6)
    g.polygon([(-14, -3.4), (14, -3.4), (14, 3.4), (-14, 3.4)], fill=a(TAPE, 0.62))
    g.polygon([(-15, 9), (15, 9), (15, 15), (-15, 15)], fill=a(CARD_DARK, 0.4))
    if eyes:
        g.rounded(8, -9.5, 7.5, 19, 3, fill=a((24, 16, 10)))
        for side in (-1, 1):
            g.ellipse(a((250, 250, 240)), 11.8, side * 4.4, 2.6)
            g.ellipse(a((16, 20, 28)), 12.7, side * 4.4, 1.3)


def _head(g, a, now: float, dead: bool = False) -> None:
    """Голова змейки сверху, нос смотрит вправо: повязка с двумя концами и язык. dead — глаза крестиками."""
    if dead or now * 0.55 % 1.0 < 0.15:
        g.line(a(RED), 15, 0, 24, 0, 1.8)
        g.line(a(RED), 24, 0, 28, -3, 1.5)
        g.line(a(RED), 24, 0, 28, 3, 1.5)
    skull = [(-13, 0), (-11, -9.5), (0, -13), (10, -10.5), (17, -5), (18.5, 0), (17, 5), (10, 10.5), (0, 13), (-11, 9.5)]
    g.blob(skull, a(SKIN))
    g.curve(skull, a(SKIN_EDGE), 2.4, closed=True)
    _bandana(g, a, now)
    for side in (-1, 1):
        g.ellipse(a((250, 252, 240)), 5.6, side * 6.6, 4.2)
        if dead:
            for way in (-1, 1):
                g.line(a((14, 20, 26)), 3.4, side * 6.6 - way * 2.2, 7.8, side * 6.6 + way * 2.2, 1.7)
        else:
            g.ellipse(a((14, 20, 26)), 7.2, side * 6.4, 2.2)
            g.line(a(SKIN_EDGE), 0.8, side * 9.2, 9.6, side * 10.2, 2.2)   # хмурый взгляд
        g.ellipse(a(SKIN_EDGE), 15.4, side * 2.2, 0.9)


def _bandana(g, a, now: float) -> None:
    """Повязка сверху: два её конца развеваются (now = 0 — лежит на полу)."""
    for side in (-1, 1):
        wave = math.sin(now * 11 + side) * 3.2
        for colour, wide in ((CLOTH_EDGE, 6.4), (CLOTH, 4.2)):
            g.curve([(-8, side * 3), (-18, side * 6 + wave * 0.5), (-28, side * 8 + wave)], a(colour), wide)
    g.polygon([(-9.5, -11.4), (-3, -13.4), (-3, 13.4), (-9.5, 11.4)], fill=a(CLOTH), outline=a(CLOTH_EDGE), width=1.2)


def _portrait(g, a, now: float, talks: bool = False) -> None:
    """Змейка анфас, для рации: кобра с раскрытым капюшоном, повязка узлом сбоку, усталый взгляд и щетина."""
    sway = math.sin(now * 1.3) * 1.6
    hood = [(-20, 74), (-34, 44), (-52, 12), (-47, -18), (-26, -38), (0, -44),
            (26, -38), (47, -18), (52, 12), (34, 44), (20, 74)]
    g.blob(hood, a(SKIN_DARK), tension=0.35)
    g.curve(hood, a(SKIN_EDGE), 3, closed=True, tension=0.35)
    g.blob([(-13, 74), (-19, 40), (-27, 8), (0, -10), (27, 8), (19, 40), (13, 74)], a(SKIN_LIGHT, 0.9), tension=0.3)
    for i in range(7):                                                           # чешуйки на груди
        y = 20 + i * 8
        half = 24 - i * 1.7
        g.curve([(-half, y - 2), (0, y + 2.5), (half, y - 2)], a(SKIN_DARK, 0.75), 1.6)
    mouth = 5.5 * abs(math.sin(now * 13)) * (0.6 + 0.4 * math.sin(now * 7.3)) if talks else 0.0
    with g.at(sway, -mouth * 0.35):
        for drop in (0, 10):                                                     # концы повязки
            wave = math.sin(now * 3 + drop) * 3
            tie = [(27, -36), (40, -33 + drop * 0.7 + wave * 0.5), (52, -22 + drop + wave)]
            g.curve(tie, a(CLOTH_EDGE), 9)
            g.curve(tie, a(CLOTH), 6.4)
        if talks or now * 0.45 % 1.0 < 0.55:                                     # раздвоенный язык
            flick = 4 * math.sin(now * 17)
            g.line(a(RED), 0, 12, 0, 25, 2.6)
            g.line(a(RED), 0, 25, -5 + flick * 0.4, 33, 2.0)
            g.line(a(RED), 0, 25, 5 + flick * 0.4, 33, 2.0)
        face = [(0, -54), (22, -49), (33, -32), (30, -12), (17, 8), (0, 15 + mouth),
                (-17, 8), (-30, -12), (-33, -32), (-22, -49)]
        g.blob(face, a(SKIN))
        g.curve(face, a(SKIN_EDGE), 2.8, closed=True)
        for i in range(20):                                                      # щетина
            turn = i * 2.4
            g.ellipse(a(SKIN_EDGE, 0.55), math.cos(turn) * (4 + i * 0.6), 4 + math.sin(turn) * (1.5 + i * 0.28), 0.9)
        g.polygon([(-32, -39), (-25, -47), (25, -47), (32, -39), (33.5, -28), (-33.5, -28)],
                  fill=a(CLOTH), outline=a(CLOTH_EDGE), width=2)
        g.line(a((130, 152, 200), 0.8), -27, -42.5, 27, -42.5, 1.6)
        blink = 0.12 if now % 3.9 < 0.14 else 1.0
        look = math.sin(now * 0.8) * 1.8
        for side in (-1, 1):
            with g.at(side * 15.5, -17, 1.0, 0.74 * blink):
                g.ellipse(a((250, 252, 240)), 0, 0, 9.6)
                g.ellipse(a((226, 180, 58)), look, 0, 6.6)
                with g.at(look, 0, 0.34, 1.0):
                    g.ellipse(a((12, 14, 18)), 0, 0, 6.2)
            g.polygon([(side * 4, -21), (side * 28, -29), (side * 28, -23), (side * 5, -16.5)], fill=a(SKIN_DARK))
            g.ellipse(a(SKIN_EDGE), side * 3.8, -3, 1.5)
        if mouth > 0.8:                                                          # говорит
            g.blob([(-13, 3), (0, 5), (13, 3), (7, 5 + mouth * 1.5), (0, 6 + mouth * 1.9), (-7, 5 + mouth * 1.5)],
                   a((40, 14, 20)))
        g.curve([(-15, 3), (-5, 7 - mouth * 0.4), (5, 7 - mouth * 0.4), (15, 3)], a(SKIN_EDGE), 2.2)


# --- игра с геймпадом --------------------------------------------------------------

# что звучит (несколько имён — каждый раз любое) и как вздрагивает геймпад: (секунды, сила)
SOUNDS = {"codec": "codec", "di": ("spirit1", "spirit2", "spirit3", "spirit4", "spirit5"),
          "ssnake": ("hiss1", "hiss2", "hiss3"), "hit": "hit", "go": "hit", "eat": "eat", "heal": "gold",
          "hide": "cardboard", "alert": "alert", "crash": "crack", "beam": "zap", "open": "hatch", "dive": "clear"}
DEATH = "death"            # этот звук — вместо фоновой музыки, пока Ди кричит
SHAKES = {"hit": (0.14, 0.7), "go": (0.12, 0.6), "alert": (0.35, 0.9), "crash": (0.18, 0.7), "beam": (0.35, 1.0),
          "over": (0.6, 1.0), "hide": (0.06, 0.4), "open": (0.2, 0.5),
          "scream0": (0.10, 0.4), "scream1": (0.16, 0.6), "scream2": (0.7, 1.0)}
NAMES = tuple(dict.fromkeys(name for one in SOUNDS.values() for name in ((one,) if isinstance(one, str) else one)))
ENDS = {"over", "clear", "win"}           # попытка или уровень кончились: пора записать счёт


def play(splash, xinput, live, best: int = 0, on_score: Callable[[int], None] = lambda n: None, level: int = 0,
         on_level: Callable[[int], None] = lambda n: None, scene: SnakeScene | None = None,
         sound: Callable[[str], None] | None = None, tune: Callable[[str | None], None] = lambda name: None) -> int | None:
    """Показать игру. live — picker.live; level — до какого уровня уже доходили. on_score(пайки) зовётся после каждого уровня,
    каждой попытки и когда вышли посреди неё, on_level(номер) — когда открылся новый. sound(имя) — звук игры, tune(имя) —
    сыграть вместо фоновой музыки, tune(None) — вернуть её. None — вышли, CANCELLED — RESET."""
    scene = scene or SnakeScene(Game(best, level=level), level)
    game = scene.game
    rng = random.Random()
    sound = sound or getattr(splash, "play", lambda name: None)
    state = {"held": set(), "shown": scene.hints, "level": scene.reached, "dead": False, "told": -1}
    page = {"kind": "scene", "scene": scene, "hints": scene.hints}

    def tell(level: int, ended: bool) -> None:
        """Записать счёт, если попытка кончилась, и уровень, если он новый."""
        if ended and game.score != state["told"]:
            state["told"] = game.score
            on_score(game.score)
        if level > state["level"]:
            state["level"] = level
            on_level(level)

    def happened(event: str) -> None:
        if event == "over" or event == "go" and state["dead"]:
            state["dead"] = event == "over"
            tune(DEATH if event == "over" else None)
        name = SOUNDS.get(event)
        if name:
            sound(name if isinstance(name, str) else rng.choice(name))
        if event in SHAKES and xinput is not None:
            xinput.vibrate(*SHAKES[event])
        tell(scene.reached, event in ENDS)

    def leave() -> None:
        """Закрыли посреди операции: собранное засчитано, а если уже ныряли в люк — то и уровень. Что случилось в этот самый
        миг, tick разобрать не успел: оно ещё в событиях."""
        late = {*scene.events, *game.events}
        tell(min(game.level + (game.state == DIVE), len(game.levels) - 1), bool(game.got or late & ENDS))

    def tick(action: str | None, held: set[str]) -> bool:
        if action == "back":
            return True
        if action in KEYS:
            scene.keys.append(KEYS[action])
        for name, way in WAYS.items():
            if name in held and name not in state["held"]:
                scene.keys.append(way)
        state["held"] = set(held)
        while scene.events:
            happened(scene.events.popleft())
        if scene.hints is not state["shown"]:
            state["shown"] = scene.hints
            splash.update_page({**page, "hints": state["shown"]}, "")
        return False

    log.info("Мини-игра «%s», рекорд %d, уровень %d", TITLE, best, scene.reached + 1)
    result = live(splash, xinput, page, tick)
    leave()
    return result
