"""Мини-игра «Танчики»: третья тайная игра в «Бонусе», для одного и для двоих на одном экране.

«Вместе» — защитить базу, маленькую приставку, от вражеских танков: восемь уровней, потом новый круг, и враги злее.
«Дуэль» — друг против друга, до пяти побед. Кирпич разбивается половинками клетки, сталь — только самой сильной
пушкой, по воде не проехать, а в кустах не видно.

Game — правила без картинки (их проверяют тесты), TanksScene — картинка, play() — геймпады, звуки и вибрация.
Места и размеры на поле — в половинках клетки: (0, 0) — левый верхний угол поля, танк занимает 2 × 2.
"""

from __future__ import annotations

import heapq
import itertools
import logging
import math
import random
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Callable, Iterable

from . import gdip, picker
from .gdip import argb

log = logging.getLogger(__name__)

TITLE = "Танчики"
COLS, ROWS = 19, 13                # клеток
W, H = COLS * 2, ROWS * 2          # половинок
UP, RIGHT, DOWN, LEFT = 0, 1, 2, 3
WAYS = ((0, -1), (1, 0), (0, 1), (-1, 0))
EMPTY, BRICK, STEEL, WATER, BUSH, BASE = range(6)
BLOCKS = frozenset((BRICK, STEEL, WATER, BASE))   # сюда танку нельзя
STOPS = frozenset((BRICK, STEEL, BASE))           # здесь снаряд останавливается
SIGNS = {".": EMPTY, "#": BRICK, "S": STEEL, "~": WATER, "*": BUSH}

MENU, STAGE, PLAY, CLEAR, OVER, WIN, POINT, END = "menu", "stage", "play", "clear", "over", "win", "point", "end"
TEAM, DUEL = "team", "duel"
PART = 1 / 120             # правила шагают не крупнее: снаряд за такой шаг проходит меньше четверти половинки
EPS = 1e-6

SPEED = 5.6                # половинок в секунду: танк игрока
SLIDE = 9.0                # с такой скоростью прижимается к полуклетке при повороте
BODY = 0.1                 # броня нарисована на столько у́же места, которое занимает танк, — по ней и попадают
SHELL, FAST_SHELL = 15.0, 26.0
NOSE, WIDE = 0.25, 0.17    # половина длины и половина ширины снаряда
RELOAD = 0.26              # чаще игрок не стреляет, даже если держать кнопку
LIVES, LEAST = 3, 2        # танков в запасе; к новому уровню — не меньше двух
BORN = 1.0                 # столько появляется: ещё не едет, но место уже занял
SHIELD, HELMET = 3.0, 10.0  # защита после появления, защита от шлема
STUN = 2.0                 # попал свой: столько секунд не едет и не стреляет
BACK = 1.3                 # подбили — через столько следующий танк
CLOCK, DUEL_CLOCK = 8.0, 3.0
SHOVEL = 16.0
GIFT_STAYS, GIFT_BLINKS = 13.0, 4.0
STAR, HELM, SPADE, TIMER, BOMB, SPARE = "star", "helmet", "shovel", "clock", "grenade", "tank"
GIFTS = (STAR, HELM, SPADE, TIMER, BOMB, SPARE)
DUEL_GIFTS = (STAR, HELM, TIMER)
TITLE_TIME = 1.35          # «Уровень 1» — и поехали
AFTERMATH = 1.7            # бой кончился, а взрывы ещё догорают
ROUND = 1.9                # дуэль: столько видно, кто победил
WINS = 5
CROWD = ((3, 3), (4, 5))   # врагов сразу — против одного и против двоих: на первых двух уровнях и дальше
LONELY = 1.4               # против одного враги во столько раз реже стреляют и дольше целятся, а база дольше под щитом
BASE_HP, BASE_SAFE = 3, 3.0  # столько попаданий держит база; после каждого столько секунд её не пробить — успей помочь
NEW_SPOTS = ((0, 0), (18, 0), (36, 0))
HOMES = ((14, 24), (22, 24))
CORNERS = (((2, 12), RIGHT), ((34, 12), LEFT))
BASE_AT = (18, 24)
RING = ((17, 23), (18, 23), (19, 23), (20, 23), (17, 24), (20, 24), (17, 25), (20, 25))   # стенка вокруг базы


@dataclass(frozen=True)
class Kind:
    """Вид вражеского танка."""

    name: str
    speed: float                   # половинок в секунду
    shell: float
    hp: int
    reload: tuple[float, float]    # между выстрелами: от и до


PLAYER, PLAIN, QUICK, GUNNER, HEAVY = "и", "о", "б", "с", "т"
KINDS = {PLAIN: Kind("обычный", 3.8, 14.0, 1, (1.1, 2.3)), QUICK: Kind("быстрый", 7.0, 17.0, 1, (1.2, 2.4)),
         GUNNER: Kind("скорострельный", 4.6, 25.0, 1, (0.65, 1.4)), HEAVY: Kind("тяжёлый", 3.6, 17.0, 4, (1.0, 2.0))}
HARDER = {PLAIN: QUICK, QUICK: GUNNER, GUNNER: HEAVY, HEAVY: HEAVY}   # на втором круге


@dataclass(frozen=True)
class Level:
    name: str
    enemies: str                   # кто и в каком порядке, буквы — KINDS
    rows: tuple[str, ...]          # поле по клеткам, знаки — SIGNS


LEVELS = (
    Level("Двор", "оооооббооо", (
        "...................",
        ".##..##.....##..##.",
        ".##..##..#..##..##.",
        ".##..##..#..##..##.",
        ".........#.........",
        "..**..###.###..**..",
        "S.**...........**.S",
        "..**..###.###..**..",
        ".........#.........",
        ".##..##..#..##..##.",
        ".##..##.....##..##.",
        ".##.............##.",
        "...................")),
    Level("Река", "ооббоосообоо", (
        "...................",
        "..#..#.......#..#..",
        "..#..#.#####.#..#..",
        "..#..#...S...#..#..",
        "...................",
        ".##.***.....***.##.",
        "~~~.~~~~.~.~~~~.~~~",
        "~~~.~~~~.~.~~~~.~~~",
        "....##...#...##....",
        ".#..##.......##..#.",
        ".#.....##.##.....#.",
        ".##..#.......#..##.",
        ".....#.......#.....")),
    Level("Крепость", "ообсообтобсоо", (
        "...................",
        ".#.#.#.#...#.#.#.#.",
        ".#.#.#.#...#.#.#.#.",
        ".#.#.S.#...#.S.#.#.",
        ".#.#...........#.#.",
        ".......##.##.......",
        "##.SS..**.**..SS.##",
        ".......##.##.......",
        ".#.#...........#.#.",
        ".#.#.#.#...#.#.#.#.",
        ".#.#.#.#...#.#.#.#.",
        ".....#.......#.....",
        "...................")),
    Level("Лес", "обсобооттбсобо", (
        "....**.......**....",
        ".##****.....****##.",
        ".##****.###.****##.",
        "....**...S...**....",
        ".S.......#.......S.",
        "...##..**.**..##...",
        "**.##.*******.##.**",
        "**....**.S.**....**",
        "...##..**.**..##...",
        ".#....#.....#....#.",
        ".##.**.......**.##.",
        "....**.......**....",
        "...................")),
    Level("Каналы", "бсообтсообтбсоо", (
        "...................",
        ".##.~~..#.#..~~.##.",
        ".##.~~..#.#..~~.##.",
        "....~~.......~~....",
        ".S.....#####.....S.",
        "....~~...S...~~....",
        ".##.~~.*****.~~.##.",
        "....~~...S...~~....",
        ".S.....#####.....S.",
        "....~~.......~~....",
        ".##.~~.......~~.##.",
        ".##.............##.",
        "...................")),
    Level("Лабиринт", "сбтообсботсботсб", (
        "...................",
        ".####.##...##.####.",
        ".#.......#.......#.",
        ".#.##.##...##.##.#.",
        "...#.....S.....#...",
        ".#.#.###...###.#.#.",
        ".#...*.......*...#.",
        ".#.#.###...###.#.#.",
        "...#.....#.....#...",
        ".#.##.##...##.##.#.",
        ".#......###......#.",
        ".####.........####.",
        "...................")),
    Level("Завод", "тсббоссттобсстббсо", (
        "...................",
        ".S#.#S.......S#.#S.",
        ".##.##..S.S..##.##.",
        "........#.#........",
        ".##.##..#.#..##.##.",
        ".S#.#S.......S#.#S.",
        "......S#####S......",
        ".S#.#S.......S#.#S.",
        ".##.##..***..##.##.",
        "......#.***.#......",
        ".##.##..#S#..##.##.",
        ".S#.............#S.",
        "...................")),
    Level("Последний рубеж", "сббтссттбсттббссттст", (
        "...................",
        ".#S#...#...#...#S#.",
        ".#.#.~~#...#~~.#.#.",
        ".#.#.~~..S..~~.#.#.",
        ".....~~.....~~.....",
        ".##S....#.#....S##.",
        "....**#.....#**....",
        "S##.**#.S.S.#**.##S",
        "....**#.....#**....",
        ".##S....#.#....S##.",
        ".....~~..S..~~.....",
        ".#.#.~~.....~~.#.#.",
        ".#.#...........#.#.")),
)
ARENAS = (
    ("...................",
     ".##..#..###..#..##.",
     ".#...#...S...#...#.",
     ".....#.......#.....",
     "...##..**.**..##...",
     ".......**.**.......",
     "...S#....S....#S...",
     ".......**.**.......",
     "...##..**.**..##...",
     ".....#.......#.....",
     ".#...#...S...#...#.",
     ".##..#..###..#..##.",
     "..................."),
    ("........#.#........",
     "..##....#.#....##..",
     "..#......S......#..",
     ".....##.....##.....",
     ".##.....~~~.....##.",
     "....#...~~~...#....",
     "....S.........S....",
     "....#...~~~...#....",
     ".##.....~~~.....##.",
     ".....##.....##.....",
     "..#......S......#..",
     "..##....#.#....##..",
     "........#.#........"),
    ("...................",
     ".#.**.##...##.**.#.",
     ".#.**.........**.#.",
     ".#....S.***.S....#.",
     "...##...***...##...",
     "...................",
     "...#..##.S.##..#...",
     "...................",
     "...##...***...##...",
     ".#....S.***.S....#.",
     ".#.**.........**.#.",
     ".#.**.##...##.**.#.",
     "..................."),
)


@dataclass(eq=False)
class Tank:
    side: int                      # своих снаряд не подбивает; «Вместе»: 0 — игроки, 1 — враги; «Дуэль»: номер игрока
    kind: str
    x: float
    y: float
    way: int = UP
    who: int = -1                  # номер игрока, −1 — враг
    hp: int = 1
    tier: int = 0                  # звёзды: 1 — быстрый снаряд, 2 — два снаряда сразу, 3 — пробивает сталь
    gift: bool = False             # мигает, а подобьют — оставит бонус
    age: float = 0.0
    shield: float = 0.0
    stun: float = 0.0
    reload: float = 0.0
    shots: int = 0                 # его снарядов сейчас в полёте
    lane: float | None = None      # поперёк движения: к этой полуклетке прижимается после поворота
    moving: bool = False
    road: float = 0.0              # сколько проехал: по этому крутятся гусеницы
    recoil: float = 0.0            # 1 — только что выстрелил, 0 — ствол на месте
    flash: float = 0.0             # 1 — только что попали, но броня выдержала
    # о чём думает вражеский танк
    goal: str = "roam"
    goal_left: float = 0.0
    left: float = 0.0              # столько ещё ехать до клетки, где решит, куда дальше
    hold: float = 0.0              # столько стоит на месте: у самой базы или в тупике
    stuck: float = 0.0
    patience: float = 0.6          # упёрся в другой танк — столько ждёт
    avoid: int = -1                # туда только что не получилось
    seen: float = 0.0              # цель в прицеле столько секунд

    @property
    def born(self) -> bool:
        return self.age >= BORN

    def near(self, x: float, y: float, long: float, high: float) -> bool:
        """Задевает ли прямоугольник (левый верхний угол, ширина, высота) броню."""
        return (self.x + BODY < x + long and x < self.x + 2 - BODY
                and self.y + BODY < y + high and y < self.y + 2 - BODY)


@dataclass(eq=False)
class Shell:
    tank: Tank
    x: float                       # середина снаряда
    y: float
    way: int
    speed: float
    power: bool = False            # пробивает сталь
    age: float = 0.0

    def box(self) -> tuple[float, float, float, float]:
        long, high = (NOSE, WIDE) if WAYS[self.way][0] else (WIDE, NOSE)
        return self.x - long, self.y - high, 2 * long, 2 * high


@dataclass(eq=False)
class Gift:
    """Бонус лежит на поле."""

    kind: str
    x: float                       # левый верхний угол, занимает 2 × 2
    y: float
    left: float = GIFT_STAYS


@dataclass(eq=False)
class Player:
    n: int
    joined: bool = False
    lives: int = LIVES             # вместе с тем, что в бою
    tier: int = 0
    tank: Tank | None = None
    back: float = 0.0              # через столько секунд снова в бой
    kills: Counter = field(default_factory=Counter)   # на этом уровне: вид → сколько
    wins: int = 0
    way: int | None = None         # что сейчас жмут
    fire: bool = False
    ready: bool = True             # огонь — только если кнопку успели отпустить: ✕ из меню не стреляет


class Game:
    """Правила. step() — шаг времени; control() — что жмут игроки; go() — ✕ на экранах между боями."""

    def __init__(self, best: int = 0, rng: random.Random | None = None):
        self.best = int(best)      # танков за одну игру
        self._rng = rng or random.Random()
        self.mode = TEAM
        self.state, self.since = MENU, 0.0
        self.paused = False
        self.players = (Player(0), Player(1))
        self.events: deque[tuple] = deque()   # (что случилось, x, y, подробность) — для звуков, вибрации и искр
        self.changed: set[tuple[int, int]] = set()  # половинки, которые надо перерисовать
        self.fresh = 0             # поле расставили заново: перерисовать целиком (число растёт)
        self.level, self.circle = 0, 0
        self.total = 0             # танков за пройденные уровни
        self.round = 0
        self.winner = -1
        self._before = self.best   # рекорд, с которым начали
        self._load(LEVELS[0].rows, base=True)

    # --- поле -------------------------------------------------------------------

    def _load(self, rows: tuple[str, ...], base: bool) -> None:
        self.walls = bytearray(SIGNS[rows[y // 2][x // 2]] for y in range(H) for x in range(W))
        if base:
            for x, y in RING:
                self.walls[y * W + x] = BRICK
            for x, y in ((18, 24), (19, 24), (18, 25), (19, 25)):
                self.walls[y * W + x] = BASE
        self.base = BASE_HP if base else 0             # сколько попаданий ещё выдержит
        self.base_safe = 0.0
        self.tanks: list[Tank] = []
        self.shells: list[Shell] = []
        self.gift: Gift | None = None
        self.queue: list[tuple[str, bool]] = []       # кто ещё не выехал: (вид, с бонусом ли)
        self.clock = 0.0           # враги (в дуэли — соперник frozen) замерли
        self.frozen = -1           # в дуэли: чей танк замер
        self.steel_left = 0.0      # база за сталью
        self.over_in: float | None = None              # бой решён: через столько секунд — итоги
        self.why = ""
        self._spawn_in = 0.0
        self._spawned = 0
        self._gift_in = 7.0
        self._spot = 1
        self._maps: dict[str, tuple[float, list[float]]] = {}
        self._time = 0.0
        self.changed.clear()
        self.fresh += 1

    def wall(self, x: int, y: int) -> int:
        return self.walls[y * W + x] if 0 <= x < W and 0 <= y < H else STEEL

    def _build(self, x: int, y: int, what: int) -> None:
        if self.walls[y * W + x] != what:
            self.walls[y * W + x] = what
            self.changed.add((x, y))

    # --- начало, конец и то, что между боями -------------------------------------------

    @property
    def score(self) -> int:
        """Сколько танков подбили за эту игру, оба вместе."""
        return self.total + sum(sum(p.kills.values()) for p in self.players)

    @property
    def record(self) -> bool:
        return self.score > self._before

    @property
    def crew(self) -> list[Player]:
        return [p for p in self.players if p.joined]

    @property
    def two(self) -> bool:
        return self.players[0].joined and self.players[1].joined

    @property
    def enemies(self) -> list[Tank]:
        return [t for t in self.tanks if t.who < 0]

    def _set(self, state: str) -> None:
        self.state, self.since = state, 0.0
        self.paused = False
        if state == PLAY:
            for p in self.players:
                p.ready = True                                   # держит огонь с заставки — пусть сразу и стреляет
        elif state != POINT:
            self._let_go()

    def _let_go(self) -> None:
        """Кнопку, зажатую сейчас, выстрелом не считать: сначала пусть отпустят."""
        for p in self.players:
            p.ready = False

    def pause(self, on: bool) -> None:
        if on != self.paused and (not on or self.state in (STAGE, PLAY, POINT)):
            self.paused = on
            self._let_go()

    def begin(self, level: int = 0) -> None:
        """Начать игру выбранного вида с теми, кто уже нажал ✕."""
        self.level, self.circle, self.total, self.round = level, 0, 0, 0
        self._before = self.best
        for p in self.players:
            p.lives, p.tier, p.wins = LIVES, 0, 0
        self._stage()

    def go(self) -> bool:
        """✕ между боями: следующий уровень, ещё раз тот же, новый круг, новая дуэль."""
        if self.state == CLEAR:
            self.total = self.score
            self.level += 1
        elif self.state == WIN:
            self.total = self.score
            self.level, self.circle = 0, self.circle + 1
        elif self.state == OVER:
            for p in self.players:
                p.lives, p.tier = LIVES, 0
        elif self.state == END:
            self.begin()
            return True
        else:
            return False
        self._stage()
        return True

    def _stage(self) -> None:
        for p in self.players:
            p.kills, p.tank, p.back = Counter(), None, 0.0
        if self.mode == DUEL:
            self._load(ARENAS[self.round % len(ARENAS)], base=False)
            self.winner = -1
            for p, ((x, y), way) in zip(self.players, CORNERS):
                p.tank = Tank(p.n, PLAYER, x, y, way, p.n, age=BORN)
                self.tanks.append(p.tank)
        else:
            level = LEVELS[self.level]
            self._load(level.rows, base=True)
            kinds = [self._harder(kind) for kind in level.enemies]
            self.queue = [(kind, i % 4 == 3) for i, kind in enumerate(kinds)]
            for p in self.crew:
                p.lives = max(p.lives, LEAST)
                self._enter(p, BORN)
        self._set(STAGE)
        self.events.append(("go", W / 2, H / 2, None))

    def _harder(self, kind: str) -> str:
        for _ in range(self.circle):
            kind = HARDER[kind]
        return kind

    def join(self, n: int) -> bool:
        """Второй вступает в бой: в любой момент игры «Вместе»."""
        p = self.players[n]
        if p.joined:
            return False
        p.joined, p.lives, p.tier, p.ready = True, LIVES, 0, False
        if self.mode == TEAM and self.state in (STAGE, PLAY) and self.over_in is None:
            self._enter(p, 0.0)
        return True

    def _enter(self, p: Player, age: float) -> bool:
        """Танк игрока выезжает у базы; место занято — у соседнего выезда; оба заняты — ждём."""
        for x, y in (HOMES[p.n], HOMES[1 - p.n]):
            if self._empty(x, y):
                p.tank = Tank(0, PLAYER, x, y, UP, p.n, tier=p.tier, age=age, shield=SHIELD + BORN - age)
                self.tanks.append(p.tank)
                if age < BORN:
                    self.events.append(("enter", x + 1, y + 1, p.n))
                return True
        return False

    def _empty(self, x: float, y: float) -> bool:
        return not any(abs(t.x - x) < 2 and abs(t.y - y) < 2 for t in self.tanks)

    def control(self, n: int, way: int | None, fire: bool) -> None:
        p = self.players[n]
        p.way, p.fire = way, fire
        if not fire:
            p.ready = True

    # --- время --------------------------------------------------------------------------

    def step(self, dt: float) -> None:
        if self.paused:
            return
        self.since += dt
        if self.state == STAGE and self.since >= TITLE_TIME:
            self._set(PLAY)
        elif self.state == POINT and self.since >= ROUND:
            if max(p.wins for p in self.players) >= WINS:
                self._set(END)
                self.events.append((END, W / 2, H / 2, None))
            else:
                self.round += 1
                self._stage()
        elif self.state in (PLAY, POINT):
            parts = max(1, math.ceil(dt / PART - EPS))
            for _ in range(parts):
                self._part(dt / parts)

    def _part(self, dt: float) -> None:
        self._time += dt
        self.clock = max(0.0, self.clock - dt)
        self.base_safe = max(0.0, self.base_safe - dt)
        self._supply(dt)
        for tank in list(self.tanks):
            self._live(tank, dt)
        for shell in list(self.shells):
            if shell in self.shells:       # соседний снаряд мог его уже сбить
                self._fly(shell, dt)
        if self.over_in is not None and self.state == PLAY:
            self.over_in -= dt
            if self.over_in <= 0:
                self._finish()

    def _decide(self, why: str) -> None:
        """Бой решён: ещё немного догорают взрывы, потом итоги. Первое решение — окончательное."""
        if self.over_in is None:
            self.why, self.over_in = why, AFTERMATH
            if why == "clear":                                   # последний снаряд победу не отнимет
                for shell in [s for s in self.shells if s.tank.who < 0]:
                    self._gone(shell)

    def _finish(self) -> None:
        if self.why != "clear":
            state = OVER
        elif self.level == len(LEVELS) - 1:
            state = WIN
        else:
            state = CLEAR
        self.best = max(self.best, self.score)
        self._set(state)
        self.events.append((state, W / 2, H / 2, None))

    # --- кто и что появляется -------------------------------------------------------------

    def _supply(self, dt: float) -> None:
        for p in self.crew:
            if p.tank is None and self.mode == TEAM and self.over_in is None:
                p.back -= dt
                if p.lives > 0 and p.back <= 0:
                    self._enter(p, 0.0)
                elif p.lives <= 0:
                    self._borrow(p)
        if self.gift is not None:
            self.gift.left -= dt
            if self.gift.left <= 0:
                self.gift = None
        if self.steel_left > 0:
            self.steel_left -= dt
            if self.steel_left <= 0:
                self._ring(BRICK)
        if self.mode == DUEL:
            self._gift_in -= dt
            if self._gift_in <= 0 and self.gift is None and self.state == PLAY:
                self._gift_in = self._rng.uniform(8.0, 11.0)
                self._drop(DUEL_GIFTS)
            return
        self._spawn_in -= dt
        limit = CROWD[self.two][self.level > 1 or self.circle > 0] + (self.circle > 0)
        if self.queue and self._spawn_in <= 0 and len(self.enemies) < limit:
            self._spawn_in = 0.12
            for _ in NEW_SPOTS:                                  # по очереди: середина, правый угол, левый
                x, y = NEW_SPOTS[self._spot % 3]
                self._spot += 1
                if self._empty(x, y):
                    kind, gift = self.queue.pop(0)
                    self.tanks.append(Tank(1, kind, x, y, DOWN, hp=KINDS[kind].hp, gift=gift,
                                           reload=self._rng.uniform(0.5, 1.3), patience=self._rng.uniform(0.35, 0.8)))
                    self._spawned += 1                           # первые трое — сразу, остальные — с перерывами
                    pause = max(1.3, 3.0 - 0.22 * self.level - 0.4 * self.circle) + (not self.two)
                    self._spawn_in = 0.35 if self._spawned < 3 else pause
                    break

    def _borrow(self, p: Player) -> None:
        """Танки кончились, а у напарника есть запасной: ✕ — взять его себе."""
        mate = self.players[1 - p.n]
        if p.fire and p.ready and mate.joined and mate.lives > 1:
            mate.lives -= 1
            p.lives, p.back, p.ready = 1, 0.0, False
            self.events.append(("spare", *(v + 1 for v in HOMES[p.n]), p.n))

    def _ring(self, what: int) -> None:
        """Стенка вокруг базы: из стали или снова кирпичная. На танк её не ставим."""
        for x, y in RING:
            if not any(t.x < x + 1 and x < t.x + 2 and t.y < y + 1 and y < t.y + 2 for t in self.tanks):
                self._build(x, y, what)

    def _drop(self, kinds: tuple[str, ...]) -> None:
        """Бонус — туда, куда можно доехать, и не на танк."""
        start = (HOMES[0] if self.mode == TEAM else CORNERS[0][0])
        reached, line = {(start[0] // 2, start[1] // 2)}, [(start[0] // 2, start[1] // 2)]
        while line:
            x, y = line.pop()
            for dx, dy in WAYS:
                cell = (x + dx, y + dy)
                if cell not in reached and self._price(*cell) is not None:
                    reached.add(cell)
                    line.append(cell)
        busy = {(x // 2, y // 2) for x, y in RING} | {(BASE_AT[0] // 2, BASE_AT[1] // 2)} if self.mode == TEAM else set()
        spots = [(x, y) for x, y in sorted(reached - busy) if self._empty(x * 2, y * 2)]
        middle = [c for c in spots if 5 <= c[0] <= 13] if self.mode == DUEL else spots
        if middle or spots:
            x, y = self._rng.choice(middle or spots)
            self.gift = Gift(self._rng.choice(kinds), x * 2, y * 2)
            self.events.append(("gift", x * 2 + 1, y * 2 + 1, self.gift.kind))

    def _price(self, x: int, y: int) -> float | None:
        """Сколько стоит въехать в клетку: свободная — 1, кирпич надо ещё расстрелять, сквозь сталь и воду — никак."""
        if not (0 <= x < COLS and 0 <= y < ROWS):
            return None
        i = 2 * y * W + 2 * x
        four = (self.walls[i], self.walls[i + 1], self.walls[i + W], self.walls[i + W + 1])
        if STEEL in four or WATER in four:
            return None
        return 1.0 + 0.9 * four.count(BRICK)

    # --- танки --------------------------------------------------------------------------------

    def _live(self, tank: Tank, dt: float) -> None:
        tank.age += dt
        tank.moving = False
        tank.recoil = max(0.0, tank.recoil - dt * 7)
        tank.flash = max(0.0, tank.flash - dt * 4)
        if not tank.born:
            return
        tank.reload = max(0.0, tank.reload - dt)
        tank.shield = max(0.0, tank.shield - dt)
        if tank.stun > 0:
            tank.stun = max(0.0, tank.stun - dt)
            return
        if tank.who < 0:
            if self.clock <= 0:
                self._think(tank, dt)
            return
        if not self.base and self.mode == TEAM or self.clock > 0 and self.frozen == tank.who:
            return
        p = self.players[tank.who]
        if p.way is not None:
            self.drive(tank, p.way, SPEED * dt, SLIDE * dt)
        if p.fire and p.ready:
            self.shoot(tank)
        self._pick(tank)

    def drive(self, tank: Tank, way: int, far: float, slide: float = 0.0) -> float:
        """Поехать: сколько проехал вперёд. После поворота вбок танк на ходу прижимается к полуклетке, поэтому
        в проход попадает и тот, кто повернул чуть раньше или чуть позже."""
        flat = WAYS[way][0] != 0
        if way != tank.way:
            if flat != (WAYS[tank.way][0] != 0):
                tank.lane = self._lane(tank, way)
            tank.way = way
        if tank.lane is not None:
            side = tank.y if flat else tank.x
            aside = (DOWN if tank.lane > side else UP) if flat else (RIGHT if tank.lane > side else LEFT)
            gone = self._reach(tank, aside, min(slide or far, abs(tank.lane - side)))
            side += math.copysign(gone, tank.lane - side)
            if abs(tank.lane - side) < EPS:
                side, tank.lane = tank.lane, None
            if flat:
                tank.y = side
            else:
                tank.x = side
        gone = self._reach(tank, way, far)
        tank.x += WAYS[way][0] * gone
        tank.y += WAYS[way][1] * gone
        tank.road += gone
        tank.moving = gone > EPS
        return gone

    def _lane(self, tank: Tank, way: int) -> float | None:
        """К какой полуклетке прижаться: к ближней, а если там упрёшься сразу — к соседней, где открыто."""
        flat = WAYS[way][0] != 0
        side = tank.y if flat else tank.x
        low = math.floor(side + EPS)
        if side - low < 2 * EPS:
            return float(low)
        choice = sorted((float(low), low + 1.0), key=lambda v: abs(v - side))
        for lane in choice:
            old = tank.x, tank.y
            tank.x, tank.y = (tank.x, lane) if flat else (lane, tank.y)
            free = self._reach(tank, way, 0.6)
            tank.x, tank.y = old
            if free > 0.3:
                return lane
        return choice[0]

    def _reach(self, tank: Tank, way: int, far: float) -> float:
        """Сколько можно проехать в эту сторону: до стены, края поля или другого танка, но не дальше far."""
        dx, dy = WAYS[way]
        pos, side = (tank.x, tank.y) if dx else (tank.y, tank.x)
        ahead = dx or dy
        lanes = range(math.floor(side + EPS), math.ceil(side + 2 - EPS))
        walls = self.walls
        if ahead > 0:
            edge, end = pos + 2, W if dx else H
            cell = math.ceil(edge - EPS)
            while cell < edge + far - EPS:
                if cell >= end or any(walls[lane * W + cell if dx else cell * W + lane] in BLOCKS for lane in lanes):
                    far = max(0.0, cell - edge)
                    break
                cell += 1
        else:
            cell = math.floor(pos + EPS) - 1
            while cell + 1 > pos - far + EPS:
                if cell < 0 or any(walls[lane * W + cell if dx else cell * W + lane] in BLOCKS for lane in lanes):
                    far = max(0.0, pos - cell - 1)
                    break
                cell -= 1
        for other in self.tanks:
            if other is tank:
                continue
            there, beside = (other.x, other.y) if dx else (other.y, other.x)
            if abs(beside - side) < 2 - BODY and (there - pos) * ahead > 0:
                far = min(far, max(0.0, (there - pos) * ahead - 2))
        return far

    def shoot(self, tank: Tank) -> bool:
        most = 2 if tank.who >= 0 and tank.tier >= 2 else 1
        if tank.reload > 0 or tank.shots >= most:
            return False
        dx, dy = WAYS[tank.way]
        fast = tank.who >= 0 and tank.tier >= 1
        speed = KINDS[tank.kind].shell if tank.who < 0 else FAST_SHELL if fast else SHELL
        self.shells.append(Shell(tank, tank.x + 1 + dx * (1 - NOSE), tank.y + 1 + dy * (1 - NOSE), tank.way, speed,
                                 tank.who >= 0 and tank.tier >= 3))
        tank.shots += 1
        tank.recoil = 1.0
        if tank.who >= 0:
            tank.reload = RELOAD
        else:
            pause = self._rng.uniform(*KINDS[tank.kind].reload)
            tank.reload = pause * 0.88 ** self.circle * (1.0 if self.two else LONELY)
        self.events.append(("shot", tank.x + 1 + dx, tank.y + 1 + dy, tank))
        return True

    def _pick(self, tank: Tank) -> None:
        gift = self.gift
        if gift is None or not tank.near(gift.x + 0.2, gift.y + 0.2, 1.6, 1.6):
            return
        self.gift = None
        p = self.players[tank.who]
        self.events.append(("take", gift.x + 1, gift.y + 1, (gift.kind, tank.who)))
        if gift.kind == STAR:
            p.tier = tank.tier = min(3, tank.tier + 1)
        elif gift.kind == HELM:
            tank.shield = HELMET
        elif gift.kind == TIMER:
            self.clock, self.frozen = (CLOCK, -1) if self.mode == TEAM else (DUEL_CLOCK, 1 - tank.who)
        elif gift.kind == SPADE:
            self.steel_left = SHOVEL
            self._ring(STEEL)
        elif gift.kind == SPARE:
            p.lives += 1
        elif gift.kind == BOMB:
            for enemy in [t for t in self.enemies if t.born]:
                self._destroy(enemy, tank)

    # --- снаряды ----------------------------------------------------------------------------------

    def _gone(self, shell: Shell) -> None:
        if shell in self.shells:
            self.shells.remove(shell)
            shell.tank.shots -= 1

    def _fly(self, shell: Shell, dt: float) -> None:
        dx, dy = WAYS[shell.way]
        shell.age += dt
        shell.x += dx * shell.speed * dt
        shell.y += dy * shell.speed * dt
        nose_x, nose_y = shell.x + dx * NOSE, shell.y + dy * NOSE
        if not (0 <= nose_x < W and 0 <= nose_y < H):
            self.events.append(("steel", min(W, max(0, nose_x)), min(H, max(0, nose_y)), shell))
            self._gone(shell)
            return
        if dx:
            cells = {(int(nose_x), int(shell.y - WIDE)), (int(nose_x), int(shell.y + WIDE))}
        else:
            cells = {(int(shell.x - WIDE), int(nose_y)), (int(shell.x + WIDE), int(nose_y))}
        met = {self.wall(*cell) for cell in cells} & STOPS
        if met:
            self._strike(shell, nose_x, nose_y, BASE in met)
            return
        box = shell.box()
        for tank in self.tanks:
            if tank is shell.tank or not tank.born or tank.who < 0 and shell.tank.side == tank.side:
                continue                                         # враги друг в друга не попадают
            if tank.near(*box):
                self._hit(shell, tank)
                return
        for other in self.shells:
            if other.tank.side != shell.tank.side and _cross(box, other.box()):
                self.events.append(("clash", shell.x, shell.y, None))
                self._gone(other)
                self._gone(shell)
                return

    def _strike(self, shell: Shell, x: float, y: float, base: bool) -> None:
        """Снаряд упёрся в стену: выбивает две половинки поперёк своего пути, самый сильный — и следующие две."""
        dx, dy = WAYS[shell.way]
        self._gone(shell)
        if base:
            if shell.tank.side == 1 and self.base and self.over_in is None and self.base_safe <= 0:
                self.base, self.base_safe = self.base - 1, BASE_SAFE * (1.0 if self.two else LONELY)
                self.events.append(("base", x, y, self.base))
                if not self.base:
                    self._decide("base")
            else:
                self.events.append(("steel", x, y, shell))
            return
        broke = False
        middle = shell.y if dx else shell.x
        for lane in (math.floor(middle - 0.5), math.floor(middle + 0.5)):
            for deep in range(2 if shell.power else 1):
                cell = (int(x) + dx * deep, lane) if dx else (lane, int(y) + dy * deep)
                what = self.wall(*cell) if 0 <= cell[0] < W and 0 <= cell[1] < H else EMPTY
                if what == BRICK or what == STEEL and shell.power:
                    self._build(*cell, EMPTY)
                    broke = True
                    self.events.append(("dust", cell[0] + 0.5, cell[1] + 0.5, what))
        self.events.append(("brick" if broke else "steel", x, y, shell))

    def _hit(self, shell: Shell, tank: Tank) -> None:
        self._gone(shell)
        x, y = shell.x, shell.y
        if tank.shield > 0:
            self.events.append(("shield", x, y, tank))
        elif tank.side == shell.tank.side:                       # свой: застывает, но цел
            tank.stun = STUN
            self.events.append(("stun", x, y, tank))
        elif tank.hp > 1:
            tank.hp -= 1
            tank.flash = 1.0
            self.events.append(("armour", x, y, tank))
        else:
            self._destroy(tank, shell.tank)

    def _destroy(self, tank: Tank, by: Tank) -> None:
        self.tanks.remove(tank)
        x, y = tank.x + 1, tank.y + 1
        if tank.who < 0:
            self.events.append(("boom", x, y, tank))
            if by.who >= 0:
                self.players[by.who].kills[tank.kind] += 1
            if tank.gift:
                self._drop(GIFTS)
            if not self.queue and not self.enemies:
                self._decide("clear")
            return
        p = self.players[tank.who]
        p.tank, p.tier, p.back = None, 0, BACK
        self.events.append(("lost", x, y, tank))
        if self.mode == DUEL:
            if self.state == PLAY:
                self.winner = 1 - tank.who
                self.players[self.winner].wins += 1
                self._set(POINT)
                winner = self.players[self.winner].tank
                if winner is not None:
                    winner.shield = ROUND + 1                    # догоняющий снаряд победу не отнимет
            return
        p.lives -= 1
        if all(q.lives <= 0 for q in self.crew):
            self._decide("tanks")

    # --- голова вражеского танка -----------------------------------------------------------------------

    def _think(self, tank: Tank, dt: float) -> None:
        kind = KINDS[tank.kind]
        tank.goal_left -= dt
        if tank.goal_left <= 0:
            tank.goal_left = self._rng.uniform(3.0, 6.5)
            to_base = 0.08 + 0.022 * self.level + 0.08 * self.circle + (0.08 if tank.kind == QUICK else 0.0)
            to_base += min(0.20, self._time / 320)               # чем дольше бой, тем смелее
            to_base *= 1.0 if self.two else 0.5                  # одному не разорваться
            to_player = 0.30 + (0.15 if tank.kind == GUNNER else 0.0)
            tank.goal = self._rng.choices(("base", "player", "roam"),
                                          (to_base, to_player, max(0.12, 0.85 - to_base - to_player)))[0]
        tank.hold = max(0.0, tank.hold - dt)
        if tank.left <= EPS and tank.hold <= 0:
            self._choose(tank)
        if tank.left > EPS:
            want = min(kind.speed * (1 + 0.07 * min(3, self.circle)) * dt, tank.left)
            gone = self.drive(tank, tank.way, want)
            tank.left -= gone
            if gone < want - EPS:
                self._bump(tank, dt)
            else:
                tank.stuck = 0.0
        self._aim(tank, dt)

    def _bump(self, tank: Tank, dt: float) -> None:
        """Упёрся. Кирпич — расстреляет; чужой танк — подождёт немного и объедет или вернётся."""
        tank.stuck += dt
        brick = any(self.wall(x, y) == BRICK for x, y in self._front(tank))
        if tank.stuck < (4.0 if brick else tank.patience):
            return
        tank.stuck, tank.avoid = 0.0, tank.way
        gone = 2.0 - tank.left
        if gone > EPS:                                           # уже между клетками — назад, на прежнюю
            tank.way, tank.left, tank.lane = (tank.way + 2) % 4, gone, None
        else:
            tank.left = 0.0

    def _front(self, tank: Tank) -> list[tuple[int, int]]:
        """Две половинки прямо перед танком."""
        dx, dy = WAYS[tank.way]
        x, y = tank.x + (2 + EPS if dx > 0 else -1 if dx < 0 else 0), tank.y + (2 + EPS if dy > 0 else -1 if dy < 0 else 0)
        x, y = math.floor(x + EPS), math.floor(y + EPS)
        return [(x, y), (x, y + 1)] if dx else [(x, y), (x + 1, y)]

    def _choose(self, tank: Tank) -> None:
        """На клетке: куда дальше? Чаще — ближе к цели, иногда — куда глаза глядят."""
        x, y = round(tank.x / 2), round(tank.y / 2)
        tank.x, tank.y, tank.lane = 2.0 * x, 2.0 * y, None
        options = []
        for way, (dx, dy) in enumerate(WAYS):
            price = self._price(x + dx, y + dy)
            if (x + dx, y + dy) == (BASE_AT[0] // 2, BASE_AT[1] // 2) and tank.goal == "base":
                price = 1.0                                      # к самой базе — только чтобы стрелять в упор
            if price is not None:
                busy = any(t is not tank and abs(t.x - 2 * (x + dx)) < 2 and abs(t.y - 2 * (y + dy)) < 2 for t in self.tanks)
                options.append((way, price, busy))
        for keep in (lambda o: not o[2], lambda o: o[0] != tank.avoid, lambda o: o[0] != (tank.way + 2) % 4):
            options = [o for o in options if keep(o)] or options
        tank.avoid = -1
        if not options:
            tank.hold = 0.4
            return
        cost = self._map(tank)
        smart = min(0.90, 0.52 + 0.035 * self.level + 0.06 * self.circle)
        if cost is not None and self._rng.random() < smart:
            near = lambda o: cost[(y + WAYS[o[0]][1]) * COLS + x + WAYS[o[0]][0]] + o[1]  # noqa: E731
            way = min(options, key=lambda o: (near(o), self._rng.random()))[0]
        else:
            way = self._rng.choices([o[0] for o in options],
                                    [(1.7 if o[0] == tank.way else 1.0) / o[1] for o in options])[0]
        dx, dy = WAYS[way]
        if (x + dx, y + dy) == (BASE_AT[0] // 2, BASE_AT[1] // 2):
            tank.way, tank.hold = way, 1.2                       # встал у базы и смотрит на неё
            return
        tank.way, tank.left = way, 2.0

    def _map(self, tank: Tank) -> list[float] | None:
        """Сколько ехать до цели от каждой клетки. Считаем не каждый раз: до базы — раз в секунду, до игрока — чаще."""
        if tank.goal == "roam":
            return None
        if tank.goal == "base":
            key, goal, fresh = "base", (BASE_AT[0] // 2, BASE_AT[1] // 2), 1.0
        else:
            alive = [p.tank for p in self.crew if p.tank is not None]
            if not alive:
                return None
            prey = min(alive, key=lambda t: abs(t.x - tank.x) + abs(t.y - tank.y))
            key, goal, fresh = f"player{prey.who}", (round(prey.x / 2), round(prey.y / 2)), 0.5
        at, cost = self._maps.get(key, (-9.0, []))
        if self._time - at > fresh:
            cost = [math.inf] * (COLS * ROWS)
            cost[goal[1] * COLS + goal[0]] = 0.0
            line = [(0.0, *goal)]
            while line:
                far, x, y = heapq.heappop(line)
                if far > cost[y * COLS + x]:
                    continue
                for dx, dy in WAYS:
                    price = self._price(x + dx, y + dy)
                    if price is not None and far + price < cost[(y + dy) * COLS + x + dx]:
                        cost[(y + dy) * COLS + x + dx] = far + price
                        heapq.heappush(line, (far + price, x + dx, y + dy))
            self._maps[key] = self._time, cost
        return cost

    def _aim(self, tank: Tank, dt: float) -> None:
        """Стреляет по цели в прицеле (не сразу, а как человек — чуть погодя), по кирпичу на пути и иногда наугад."""
        if tank.shots:
            tank.seen = 0.0
            return
        if tank.reload > 0:
            return
        what = self._ahead(tank)
        if what == "prey":
            tank.seen += dt
            if tank.seen >= (0.16 if tank.kind == GUNNER else 0.26) * (1.0 if self.two else LONELY):
                self.shoot(tank)
        elif what == "brick" and tank.stuck > 0.1 or self._rng.random() < 0.8 * dt:
            self.shoot(tank)
        else:
            tank.seen = 0.0

    def _ahead(self, tank: Tank) -> str:
        """Что в прицеле: игрок или база — «prey», кирпич вплотную — «brick». Сквозь толстую стену не видно."""
        dx, dy = WAYS[tank.way]
        brick = any(self.wall(x, y) == BRICK for x, y in self._front(tank))
        x, y, far, thick = tank.x + 1 + dx, tank.y + 1 + dy, 0, 0
        while far < W and thick <= 2:
            cell = (math.floor(x + dx * 0.5), math.floor(y + dy * 0.5))
            pair = (cell, (cell[0] - (dy != 0), cell[1] - (dx != 0)))
            met = [self.wall(*c) for c in pair]
            if BASE in met:
                return "prey" if far <= 12 and tank.goal == "base" else ""
            if STEEL in met:
                break
            thick += BRICK in met
            for p in self.crew:
                if p.tank is not None and p.tank.near(x - 0.2 + min(0, dx), y - 0.2 + min(0, dy), 0.4 + abs(dx),
                                                      0.4 + abs(dy)):
                    return "prey"
            x, y, far = x + dx, y + dy, far + 1
        return "brick" if brick else ""


def _cross(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


# --- картинка -----------------------------------------------------------------------------------------------

LIGHT = ("Bahnschrift Light SemiCondensed", "Bahnschrift", "Segoe UI Light", "Segoe UI")
SEMILIGHT = ("Bahnschrift SemiLight SemiCondensed", "Bahnschrift", "Segoe UI Semilight", "Segoe UI")
BOLD = ("Bahnschrift SemiBold SemiCondensed", "Bahnschrift", "Segoe UI Semibold", "Segoe UI")
TEXT, SOFT, WHITE = (240, 246, 255), (200, 215, 240), (255, 255, 255)
MINT, WARM, RED, ICE = (112, 240, 200), (255, 208, 96), (255, 92, 74), (150, 224, 255)
HUES = (MINT, WARM)                # цвета первого и второго игрока
PAINT = {PLAIN: (176, 188, 212), QUICK: (104, 192, 255), GUNNER: (206, 142, 255), HEAVY: (240, 104, 80)}
GROUND = ((25, 30, 44), (28, 34, 49))      # клетки поля чуть разные — видно, где кончается одна и начинается другая
SHADE = (6, 9, 16)
LEAVES = ((26, 84, 54), (44, 122, 68), (84, 168, 88))
FIRE = ((255, 250, 220), (255, 214, 110), (255, 150, 62), (226, 84, 46))
CELL = 36.0                                # клетка, в единицах экрана 1280 × 720
UNIT = 18.0                                # половинка клетки: в таких единицах нарисованы танки и всё остальное
BOARD_X, FIELD_X, FIELD_Y, MARGIN = 80.0, 392.0, 100.0, 48.0
BURN = 1.5                                 # радиус подпалины, в половинках клетки
READ = 0.9                                 # итоги боя: столько ✕ не нажимается, чтобы их не проскочили, стреляя
TITLES = {STAR: "Пушка сильнее", HELM: "Защита", SPADE: "Стальная стена", TIMER: "Враги замерли", BOMB: "Граната",
          SPARE: "Запасной танк"}
HINTS_MENU = [("выйти", "circle"), ("игра", "lr"), ("начать", "cross")]
HINTS_LEVEL = [("выйти", "circle"), ("игра", "lr"), ("уровень", "ud"), ("начать", "cross")]
HINTS_PLAY = [("пауза", "circle"), ("ехать", "dpad"), ("огонь", "cross")]
HINTS_PAUSE = [("выйти", "circle"), ("дальше", "cross")]
HINTS_AGAIN = [("выйти", "circle"), ("ещё раз", "cross")]
HINTS_CIRCLE = [("выйти", "circle"), ("новый круг", "cross")]


def _mix(one: tuple, two: tuple, k: float) -> tuple:
    return tuple(round(x + (y - x) * k) for x, y in zip(one, two))


def _slam(t: float, long: float = 0.18, power: float = 1.3) -> float:
    """Размер того, что впечатывается в экран: влетает крупным и встаёт на место."""
    return 1.0 + power * (1 - min(1.0, max(0.0, t) / long)) ** 3


def tanks_word(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "танк"
    return "танка" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "танков"


def enemies_word(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "враг"
    return "врага" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "врагов"


class TanksScene:
    """Рисует игру и двигает её: шаг времени — вместе с кадром. Нажатия кладут в keys, что зажато — в inputs;
    что случилось — забирают из events (для звуков, вибрации и рекордов)."""

    failed = False
    typing = False                         # подсказки меню сейчас — клавиши, а не кнопки геймпада (ставит splash)
    _arts: dict[tuple, gdip.Image] = {}    # танки, кирпичи, вода… нарисованы по одному разу и общие для всех открытий
    _size: tuple = ()
    _drawn: tuple = ()                     # какое поле сейчас на картинке
    _place: tuple = (0, 0, 0.0)            # где на экране карточки первого экрана: середина, верх поля и масштаб
    _count = itertools.count()

    def __init__(self, game: Game, reached: int = 0):
        self.game = game
        self.reached = max(0, min(reached, len(LEVELS) - 1))   # до какого уровня уже доходили: с него и можно начать
        self.level = self.reached
        self.keys: deque[tuple] = deque()                      # ("ok" | "lost", игрок), ("side" | "up", ±1), ("pause",)
        self.inputs: list[tuple] = [(None, False), (None, False)]   # куда едет и стреляет ли
        self.pads = [True, True]                               # есть ли чем играть: геймпад игрока на месте
        self.events: deque[tuple] = deque()
        self.lost = -1                                         # чей геймпад отключился: из-за этого пауза
        self._t = 0.0
        self._stop = 0.0                                       # от большого взрыва время на миг замирает
        self._shake = self._white = 0.0
        self._bits: list[list] = []                            # искры и осколки
        self._fx: list[list] = []                              # [что, x, y, сколько секунд, сколько всего, подробность]
        self._scars: set[tuple[int, int]] = set()              # тут был кирпич: осталась крошка
        self._marks: list[tuple[float, float]] = []            # подпалины от взрывов, ещё не нарисованные
        self._burns: list[tuple[float, float]] = []            # уже нарисованные
        self._ticket = next(self._count)
        self._phase = -1
        self._missing = -1                                     # чей геймпад пропал между боями
        self._side = 0.0                                       # выбор игры: 0 — «Вместе», 1 — «Дуэль», плавно
        self._smoke = 0.0
        self._rng = random.Random()

    @property
    def hints(self) -> list:
        game = self.game
        if game.paused:
            return HINTS_PAUSE
        if game.state == MENU:
            return HINTS_LEVEL if self.reached and game.mode == TEAM else HINTS_MENU
        return {CLEAR: HINTS_PAUSE, OVER: HINTS_AGAIN, END: HINTS_AGAIN, WIN: HINTS_CIRCLE}.get(game.state, HINTS_PLAY)

    # --- время ------------------------------------------------------------------------------------------------

    def update(self, dt: float) -> None:
        game = self.game
        while self.keys:
            self._press(*self.keys.popleft())
        for n, (way, fire) in enumerate(self.inputs):
            game.control(n, way, fire)
        if self._missing >= 0 and game.state == STAGE:
            if not self.pads[self._missing]:
                self._press("lost", self._missing)
            self._missing = -1
        if self.lost >= 0 and not game.paused:
            self.lost = -1
        self._t += dt
        self._side += ((game.mode == DUEL) - self._side) * min(1.0, dt * 14)
        if game.paused:
            return
        self._shake = max(0.0, self._shake - dt * 2.6)
        self._white = max(0.0, self._white - dt * 3.0)
        for bit in self._bits:
            if bit[4] >= 0:
                bit[0] += bit[2] * dt
                bit[1] += bit[3] * dt
                if bit[5] < 1:                                 # искры тормозят, а конфетти падает ровно
                    bit[2] *= 1 - 3.2 * dt
                    bit[3] *= 1 - 3.2 * dt
            bit[4] += dt
        self._bits = [bit for bit in self._bits if bit[4] < bit[5]]
        for one in self._fx:
            one[3] += dt
        self._fx = [one for one in self._fx if one[3] < one[4]]
        if self._stop > 0:
            self._stop -= dt
        else:
            fresh, before = game.fresh, game.since
            game.step(dt)
            if game.fresh != fresh:
                self._clean()
            elif game.state == POINT and before < 0.35 <= game.since:
                self._tell("point")                            # слово впечатывается в экран
        while game.events:
            self._react(*game.events.popleft())
        if game.mode == TEAM and game.base < BASE_HP and game.state in (PLAY, OVER) and not game.paused:
            self._smoke -= dt
            if self._smoke <= 0:                               # подбитая база дымит
                self._smoke = 0.10 if not game.base else 0.22 * game.base
                x = BASE_AT[0] + 1 + self._rng.uniform(-0.5, 0.5)
                self._fx.append(["smoke", x, BASE_AT[1] + 0.8, 0.0, 1.1, self._rng.uniform(-0.4, 0.4)])

    def _clean(self) -> None:
        self._bits.clear()
        self._fx.clear()
        self._scars.clear()
        self._marks.clear()
        self._burns.clear()

    def _tell(self, name: str, detail=None) -> None:
        self.events.append((name, detail))

    def _press(self, key: str, value: int = 0) -> None:
        game = self.game
        if key == "lost":
            if game.players[value].joined and game.state in (STAGE, PLAY, POINT):
                game.pause(True)
                self.lost = value
                self._tell("pause")
            elif game.state != MENU:
                self._missing = value
        elif key == "pause":
            if game.state in (STAGE, PLAY, POINT) and not game.paused:
                game.pause(True)
                self._tell("pause")
        elif key == "side" and game.state == MENU:
            mode = DUEL if value > 0 else TEAM
            if mode != game.mode:
                game.mode = mode
                self._tell("move")
        elif key == "up" and game.state == MENU and game.mode == TEAM:
            level = max(0, min(self.reached, self.level + value))
            if level != self.level:
                self.level = level
                self._tell("move")
        elif key == "ok":
            self._ok(value)

    def _ok(self, n: int) -> None:
        """✕ игрока n: вступить, начать, дальше, ещё раз."""
        game, joined = self.game, self.game.players[n].joined
        if game.paused:
            game.pause(False)
            self._tell("resume")
        elif game.state == MENU:
            game.join(n)
            ready = game.two if game.mode == DUEL else joined or n == 0
            if ready:
                game.begin(self.level)
                self._clean()
            elif not joined:
                self._tell("join", n)
        elif not joined and game.mode == TEAM:
            game.join(n)
            self._tell("join", n)
        elif game.since > READ and game.go():
            self._clean()

    def _react(self, name: str, x: float, y: float, detail) -> None:
        """Удар в каждом событии: искры, волна, дрожь поля, остановка времени."""
        fx = self._fx
        if name == "shot":
            fx.append(["flash", x, y, 0.0, 0.08, detail])
        elif name in ("brick", "steel", "armour", "shield", "clash"):
            colour = {"brick": (232, 140, 88), "steel": (230, 238, 250), "armour": PAINT[HEAVY], "shield": ICE,
                      "clash": FIRE[1]}[name]
            self._burst(x, y, colour, 7 if name != "clash" else 12, 7.0)
            fx.append(["hit", x, y, 0.0, 0.16, colour])
            if name == "armour":
                self._shake = max(self._shake, 0.35)
        elif name == "dust":
            self._burst(x, y, (176, 96, 62) if detail == BRICK else (170, 184, 206), 4, 4.0, big=1.5)
            if detail == BRICK:
                self._scars.add((int(x), int(y)))
        elif name in ("boom", "lost"):
            colour = PAINT[detail.kind] if detail.who < 0 else HUES[detail.who]
            self._explode(x, y, colour, 1.0 if name == "boom" and detail.kind != HEAVY else 1.35)
            self._stop = max(self._stop, 0.045 if name == "boom" else 0.11)
        elif name == "base":
            self._burst(x, y, RED, 14, 9.0)
            fx.append(["ring", BASE_AT[0] + 1, BASE_AT[1] + 1, 0.0, 0.45, RED])
            self._shake = max(self._shake, 0.8)
            self._stop = max(self._stop, 0.07)
            if not detail:
                self._explode(BASE_AT[0] + 1, BASE_AT[1] + 1, (190, 200, 220), 2.1)
                self._stop, self._white = 0.20, 1.0
        elif name == "stun":
            self._burst(x, y, WARM, 10, 6.0)
        elif name == "gift":
            fx.append(["ring", x, y, 0.0, 0.5, TEXT])
        elif name == "take":
            kind, who = detail
            self._burst(x, y, HUES[who], 16, 8.0)
            fx.append(["ring", x, y, 0.0, 0.4, HUES[who]])
            title = "Соперник замер" if kind == TIMER and self.game.mode == DUEL else TITLES[kind]
            fx.append(["word", x, y, 0.0, 1.5, (title, HUES[who])])
            if kind == BOMB:
                self._white, self._shake = 0.8, 1.0
        elif name in (WIN, END):
            self._confetti()
        self._tell(name, detail)

    def _burst(self, x: float, y: float, colour: tuple, count: int, force: float, big: float = 1.0) -> None:
        rng = self._rng
        for _ in range(count):
            turn, way = rng.uniform(0, math.tau), rng.uniform(0.25, 1.0) * force
            self._bits.append([x, y, math.cos(turn) * way, math.sin(turn) * way, 0.0, rng.uniform(0.16, 0.42), colour,
                               rng.uniform(1.6, 3.4) * big])
        del self._bits[:-150]

    def _explode(self, x: float, y: float, colour: tuple, k: float) -> None:
        self._burst(x, y, colour, round(12 * k), 10.0 * k, 1.5)
        self._burst(x, y, FIRE[1], round(9 * k), 12.0 * k)
        rng = self._rng
        puffs = [(math.cos(i * 1.26 + rng.random()) * 0.72 * k, math.sin(i * 1.26 + rng.random()) * 0.72 * k,
                  rng.uniform(0.75, 1.1) * k) for i in range(5)]
        self._fx.append(["boom", x, y, 0.0, 0.62, (k, puffs)])
        self._marks.append((x, y))
        self._shake = max(self._shake, min(1.0, 0.55 * k))

    def _confetti(self) -> None:
        rng = self._rng
        for _ in range(140):
            self._bits.append([rng.uniform(0, W), 0.0, rng.uniform(-1.5, 1.5), rng.uniform(6, 13), -rng.uniform(0, 3.0),
                               rng.uniform(2.2, 4.0), rng.choice((*HUES, *PAINT.values(), WHITE)), rng.uniform(4, 8)])

    # --- кадр ---------------------------------------------------------------------------------------------------

    def field(self, width: int, s: float) -> tuple[int, int, int]:
        """Левый верхний угол поля и сторона половинки клетки — ровно в точках экрана, чтобы швов не было видно."""
        room = width / s - FIELD_X - MARGIN
        h = max(2, int(min(CELL, room / COLS) * s / 2 + EPS))
        return round((FIELD_X + room / 2) * s - h * COLS), round((FIELD_Y + CELL * ROWS / 2) * s - h * ROWS), h

    def live(self, g, width: int, height: int, s: float, now: float, dt: float, alpha: float) -> None:
        self.update(min(dt, 0.05))
        game = self.game
        fx, fy, h = self.field(width, s)
        if TanksScene._size != (h, round(s, 3)):               # другой экран: всё рисуем заново
            for image in self._arts.values():
                image.close()
            self._arts.clear()
            TanksScene._size = (h, round(s, 3))
        shake = 0.0 if game.paused else self._shake ** 2 * 7 * s
        x, y = fx + round(math.sin(self._t * 91) * shake), fy + round(math.cos(self._t * 78) * shake * 0.8)
        a = lambda rgb, k=1.0: argb(round(255 * max(0.0, min(1.0, k * alpha))), *rgb)  # noqa: E731
        u = h / UNIT
        self._ground(g, x, y, h, s, alpha)
        if game.state != MENU:
            self._battle(g, x, y, h, u, a, alpha)
        if self._white > 0.01:
            g.fill_rect(a(WHITE, self._white ** 2 * 0.7), x, y, W * h, H * h)
        self._board(g, s, now, a, alpha)
        w, high = W * h, H * h
        if game.state == MENU:
            self._choice(g, x, y, w, high, s, now, a, alpha)
        elif game.paused:
            self._pause(g, fx, fy, w, high, s, a)
        elif game.state in (CLEAR, OVER, WIN):
            self._results(g, fx, fy, w, high, s, a, alpha)
        elif game.state in (POINT, END):
            self._point(g, fx, fy, w, high, s, a)
        elif game.state == STAGE or game.state == PLAY and game.since < 0.3:
            self._title(g, fx, fy, w, high, s, a)
        if game.state in (WIN, END):
            self._sparks(g, x, y, h, u, a)

    @classmethod
    def _art(cls, key: tuple, width: int, height: int, paint: Callable) -> gdip.Image:
        """Готовая картинка: рисуем один раз, потом только показываем."""
        image = cls._arts.get(key)
        if image is None:
            image = gdip.Image.blank(width, height)
            with gdip.Graphics.on_image(image) as g:
                g.clear(0)
                paint(g)
            cls._arts[key] = image
        return image

    # --- поле: неподвижное --------------------------------------------------------------------------------------------

    def _ground(self, g, x: int, y: int, h: int, s: float, alpha: float) -> None:
        """Поле одной картинкой; кирпич разбили — перерисовываем только его и соседей. На первом экране оно тёмное."""
        game, pad = self.game, round(12 * s)
        plate = self._art(("поле",), W * h + 2 * pad, H * h + 2 * pad, lambda pg: None)
        dark = game.state == MENU
        key = (self._ticket, game.fresh, dark, *self._size)
        phase = 0 if dark else int(self._t * 3.4) % 4
        dirty = game.changed
        if TanksScene._drawn != key or dirty or self._marks or phase != self._phase:
            with gdip.Graphics.on_image(plate) as pg:
                if TanksScene._drawn != key:
                    dirty.clear()
                    pg.clear(0)
                    pg.rounded(pad - 6 * s, pad - 6 * s, W * h + 12 * s, H * h + 12 * s, 10 * s,
                               fill=argb(255, 12, 16, 26),
                               outline=argb(190, 108, 132, 176), width=1.8 * s)
                    self._lay(pg, pad, h, [(i, j) for j in range(H) for i in range(W)], phase)
                    if dark:
                        pg.fill_rect(argb(204, 8, 12, 22), pad, pad, W * h, H * h)
                elif dirty:
                    around = {(i + p, j + q) for i, j in dirty for p in (-1, 0, 1) for q in (-1, 0, 1)}
                    dirty.clear()
                    self._burnt(around)
                    self._lay(pg, pad, h, [(i, j) for i, j in sorted(around) if 0 <= i < W and 0 <= j < H], phase)
                elif phase != self._phase:
                    self._lay(pg, pad, h, [], phase)
                for mx, my in self._marks:                     # подпалина
                    pg.glow(argb(150, 4, 5, 9), pad + mx * h, pad + my * h, BURN * h)
                self._burns += self._marks
                self._marks.clear()
            TanksScene._drawn, self._phase = key, phase
        g.blit(plate, x - pad, y - pad, alpha)

    def _burnt(self, spots: set) -> None:
        """Подпалину, которую заденет перерисовка этих половинок, рисуем заново целиком, а то останется обрезок."""
        found = True
        while found:                                           # подпалины могут лежать внахлёст
            found = False
            for mark in list(self._burns):
                under = {(i, j) for i in range(math.floor(mark[0] - BURN), math.floor(mark[0] + BURN) + 1)
                         for j in range(math.floor(mark[1] - BURN), math.floor(mark[1] + BURN) + 1)}
                if under & spots:
                    self._burns.remove(mark)
                    self._marks.append(mark)
                    spots |= under
                    found = True

    def _lay(self, g, pad: int, h: int, spots: list, phase: int) -> None:
        """Нарисовать эти половинки на картинке поля; вода плещется — её клетки рисуем каждый раз, и последними."""
        wall, bushes = self.game.wall, set()
        for x, y in spots:
            what = wall(x, y)
            if what == WATER:
                continue
            tall = BRICK, STEEL
            shade = (x > 0 and wall(x - 1, y) in tall) + 2 * (y > 0 and wall(x, y - 1) in tall) \
                + 4 * (x > 0 and y > 0 and wall(x - 1, y - 1) in tall)
            tone = (x // 2 + y // 2) % 2
            grain = (x * 7 + y * 13 + x * y) % 5
            if what in tall:
                same = [wall(x + dx, y + dy) == what and 0 <= x + dx < W and 0 <= y + dy < H for dx, dy in WAYS]
                key = ("стена", what, *same, h)
                g.blit(self._art(key, h, h, lambda pg, w=what, e=same: _block(pg, h, w, e)), pad + x * h, pad + y * h)
            else:
                scar = (x, y) in self._scars
                key = ("земля", tone, shade, grain, scar)
                g.blit(self._art(key, h, h, lambda pg, t=tone, d=shade, r=grain, c=scar: _soil(pg, h, t, d, r, c)),
                       pad + x * h, pad + y * h)
                if what == BUSH:
                    bushes.add((x // 2, y // 2))
        for x, y in sorted(bushes):
            self._bush(g, x, y, pad, pad, h)
        for x, y in self._water():
            edge = tuple(self._cell(x + dx, y + dy) != WATER for dx, dy in WAYS)
            shade = self._cell(x, y - 1) in (BRICK, STEEL)
            key = ("вода", *edge, shade, phase)
            g.blit(self._art(key, 2 * h, 2 * h, lambda pg, e=edge, d=shade: _pond(pg, h, e, d, phase)),
                   pad + 2 * x * h, pad + 2 * y * h)

    def _cell(self, x: int, y: int) -> int:
        return self.game.wall(2 * x, 2 * y) if 0 <= x < COLS and 0 <= y < ROWS else EMPTY

    def _water(self) -> list[tuple[int, int]]:
        return [(x, y) for y in range(ROWS) for x in range(COLS) if self.game.walls[2 * y * W + 2 * x] == WATER]

    def _bush(self, g, x: int, y: int, left: int, top: int, h: int, alpha: float = 1.0) -> None:
        over, kind = round(h * 0.22), (x * 5 + y * 3) % 4
        size = 2 * h + 2 * over
        image = self._art(("куст", kind), size, size, lambda pg: _shrub(pg, size / 2, h / UNIT, kind))
        g.blit(image, left + 2 * x * h - over, top + 2 * y * h - over, alpha)

    # --- бой --------------------------------------------------------------------------------------------------------

    def _battle(self, g, x: int, y: int, h: int, u: float, a, alpha: float) -> None:
        game = self.game
        frozen = game.clock > 0
        if game.mode == TEAM:
            self._home(g, x, y, h, u, a, alpha)
        if game.gift is not None:
            gift = game.gift
            if gift.left > GIFT_BLINKS or math.sin(self._t * 17) > -0.35:
                self._present(g, x + (gift.x + 1) * h, y + (gift.y + 1) * h, u, gift.kind, a, alpha)
        cells = set()
        for tank in game.tanks:
            self._tank(g, x, y, h, u, tank, frozen and (tank.who < 0 if game.mode == TEAM else game.frozen == tank.who),
                       a, alpha)
            cells.update((i, j) for i in range(int(tank.x) // 2, int(tank.x + 3) // 2 + 1)
                         for j in range(int(tank.y) // 2, int(tank.y + 3) // 2 + 1))
        for shell in game.shells:
            self._shell(g, x, y, h, u, shell, alpha)
            cells.add((int(shell.x) // 2, int(shell.y) // 2))
        for i, j in cells:                                     # кусты растут поверх танков
            if self._cell(i, j) == BUSH:
                self._bush(g, i, j, x, y, h, alpha)
        for tank in game.tanks:                                # поверх кустов: щит, звёздочки и появление
            self._halo(g, x + (tank.x + 1) * h, y + (tank.y + 1) * h, u, tank, a)
        self._effects(g, x, y, h, u, a)
        if game.state not in (WIN, END):
            self._sparks(g, x, y, h, u, a)

    def _look(self, tank: Tank) -> tuple:
        """Как выглядит танк сейчас: вид, цвет, сила пушки или броня; с бонусом — мигает."""
        if tank.who >= 0:
            return PLAYER, tank.who, tank.tier, False
        return tank.kind, 0, tank.hp if tank.kind == HEAVY else 0, tank.gift and self._t * 3.4 % 1.0 < 0.5

    def _hull(self, look: tuple, way: int, phase: int, h: int) -> gdip.Image:
        size = 2 * h + 2 * (h // 2)
        return self._art(("корпус", *look, way, phase, h), size, size,
                         lambda pg: _tank_hull(pg, size / 2, h / UNIT, look, way, phase))

    def _gun(self, look: tuple, way: int, h: int) -> gdip.Image:
        size = 2 * h + 2 * (h // 2)
        return self._art(("пушка", *look, way, h), size, size, lambda pg: _tank_gun(pg, size / 2, h / UNIT, look, way))

    def _icon(self, g, look: tuple, way: int, cx: float, cy: float, h: int, alpha: float, phase: int = 0) -> None:
        """Танк целиком, середина — в точке (cx, cy); h — половина его стороны."""
        half = h + h // 2
        for image in (self._hull(look, way, phase, h), self._gun(look, way, h)):
            g.blit(image, round(cx - half), round(cy - half), alpha)

    def _tank(self, g, x: int, y: int, h: int, u: float, tank: Tank, frozen: bool, a, alpha: float) -> None:
        if not tank.born:
            return
        look, dx, dy = self._look(tank), *WAYS[tank.way]
        left, top = x + tank.x * h - h // 2, y + tank.y * h - h // 2
        if tank.stun > 0:                                      # застыл — дрожит и просвечивает
            alpha *= 0.55 + 0.35 * (self._t * 9 % 1.0 < 0.5)
        kick = tank.recoil ** 2
        body = kick * 1.6 * u
        hull = self._hull(look, tank.way, int(tank.road * 9) % 3, h)
        g.blit(hull, round(left - dx * body), round(top - dy * body), alpha)
        back = body + kick * 3.4 * u
        g.blit(self._gun(look, tank.way, h), round(left - dx * back), round(top - dy * back), alpha)
        cx, cy = x + (tank.x + 1) * h, y + (tank.y + 1) * h
        if tank.flash > 0:
            g.ellipse(a(WHITE, tank.flash * 0.75), cx, cy, 15 * u)
        if frozen:
            g.rounded(cx - 16.5 * u, cy - 16.5 * u, 33 * u, 33 * u, 6 * u, fill=a(ICE, 0.30), outline=a(ICE, 0.8),
                      width=1.6 * u)

    def _halo(self, g, cx: float, cy: float, u: float, tank: Tank, a) -> None:
        t = self._t
        if not tank.born:                                      # появляется: звезда крутится и сжимается
            part = tank.age / BORN
            colour = HUES[tank.who] if tank.who >= 0 else (255, 170, 150)
            size = (10 + 9 * abs(math.sin(part * math.pi * 3))) * u
            with g.at(cx, cy, size, turn=part * 270):
                g.polygon([(0, -1), (0.2, -0.2), (1, 0), (0.2, 0.2), (0, 1), (-0.2, 0.2), (-1, 0), (-0.2, -0.2)],
                          fill=a(colour, 0.95))
            g.ellipse(a(colour, 0.5 * (1 - part)), cx, cy, (6 + 24 * (1 - part)) * u, width=2 * u)
            return
        if tank.shield > 0 and (tank.shield > 1.0 or t * 8 % 1.0 < 0.6):
            for i in range(3):
                g.arc(a(ICE, 0.95), cx, cy, 22 * u, t * 260 + i * 120, 74, 2.6 * u)
            g.ellipse(a(ICE, 0.13), cx, cy, 21 * u)
        if tank.stun > 0:
            for i in range(3):
                turn = t * 5 + i * math.tau / 3
                g.ellipse(a(WARM), cx + math.cos(turn) * 17 * u, cy - 8 * u + math.sin(turn) * 6 * u, 2.6 * u)

    def _shell(self, g, x: int, y: int, h: int, u: float, shell: Shell, alpha: float) -> None:
        who, size = shell.tank.who, 2 * h
        colour = HUES[who] if who >= 0 else (255, 120, 96)
        image = self._art(("снаряд", who, shell.way, shell.power), size, size,
                          lambda pg: _bullet(pg, h, h / UNIT, shell.way, colour, shell.power))
        g.blit(image, round(x + shell.x * h - h), round(y + shell.y * h - h), alpha)

    def _home(self, g, x: int, y: int, h: int, u: float, a, alpha: float) -> None:
        """База: маленькая приставка. Лампочка — сколько ещё выдержит."""
        game, size = self.game, 3 * h
        image = self._art(("база", game.base, h), size, size, lambda pg: _console(pg, size / 2, u, game.base))
        g.blit(image, x + BASE_AT[0] * h - h // 2, y + BASE_AT[1] * h - h // 2, alpha)
        cx, cy = x + (BASE_AT[0] + 1) * h, y + (BASE_AT[1] + 1) * h
        if game.base:
            colour = (MINT, WARM, RED)[BASE_HP - game.base]
            g.glow(a(colour, 0.5 + 0.35 * math.sin(self._t * (3 + 5 * (BASE_HP - game.base)))), cx + 10 * u,
                   cy + 11.5 * u, 8 * u)
        if game.base_safe > 0 and game.base:
            k = min(1.0, game.base_safe / 0.5) * (0.65 + 0.35 * math.sin(self._t * 12))
            g.rounded(cx - 21 * u, cy - 21 * u, 42 * u, 42 * u, 9 * u, fill=a(ICE, 0.10 * k), outline=a(ICE, 0.9 * k),
                      width=2.4 * u)

    def _present(self, g, cx: float, cy: float, u: float, kind: str, a, alpha: float) -> None:
        beat = math.sin(self._t * 5)
        g.glow(a(WHITE, 0.34 + 0.12 * beat), cx, cy, 31 * u)
        side = round(40 * u)
        image = self._art(("бонус", kind), side, side, lambda pg: _bonus(pg, side / 2, u, kind))
        g.blit(image, round(cx - side / 2), round(cy - side / 2 + beat * 1.2 * u), alpha)

    # --- взрывы, искры, слова ---------------------------------------------------------------------------------------

    def _effects(self, g, x: int, y: int, h: int, u: float, a) -> None:
        for kind, ex, ey, age, life, detail in self._fx:
            cx, cy, k = x + ex * h, y + ey * h, age / life
            if kind == "flash":
                dx, dy = WAYS[detail.way]
                size = (9 + 5 * (1 - k)) * u
                cx, cy = cx + dx * 4 * u, cy + dy * 4 * u
                with g.at(cx, cy, size, turn=detail.way * 90):
                    g.polygon([(0, -1.5), (0.35, -0.35), (0.95, -0.2), (0.4, 0.3), (0, 0.5), (-0.4, 0.3), (-0.95, -0.2),
                               (-0.35, -0.35)],
                              fill=a(FIRE[0], 0.95 * (1 - k * 0.5)))
            elif kind == "hit":
                g.ellipse(a(WHITE, 0.9 * (1 - k)), cx, cy, (3 + 5 * k) * u)
                g.ellipse(a(detail, 0.8 * (1 - k)), cx, cy, (5 + 11 * k) * u, width=2.2 * u)
            elif kind == "ring":
                g.ellipse(a(detail, 0.9 * (1 - k)), cx, cy, (8 + 40 * math.sqrt(k)) * u, width=(4.5 - 3 * k) * u)
            elif kind == "smoke":
                g.ellipse(a((90, 96, 110), 0.42 * (1 - k)), cx + detail * 22 * k * u, cy - 26 * k * u, (4 + 7 * k) * u)
            elif kind == "boom":
                self._fireball(g, cx, cy, u, k, *detail, a)
            elif kind == "word":
                self._word(g, cx, cy, u, age, life, *detail, a)

    @staticmethod
    def _fireball(g, cx: float, cy: float, u: float, k: float, force: float, puffs: list, a) -> None:
        """Взрыв: вспышка, огненные клубы, дым и волна."""
        if k < 0.7:
            wave = k / 0.7
            g.ellipse(a(FIRE[0], 0.85 * (1 - wave) ** 1.5), cx, cy, (12 + 44 * math.sqrt(wave)) * u * force,
                      width=(6 - 4.5 * wave) * u)
        for px, py, size in puffs:
            grow = 0.62 + 0.70 * math.sqrt(k)
            sx, sy, r = cx + px * 18 * grow * u, cy + py * 18 * grow * u, 14.5 * size * grow * u
            if k > 0.35:
                g.ellipse(a((58, 54, 60), 0.62 * (1 - k) / 0.65), sx, sy - 7 * k * u, r * 1.12)
            if k < 0.72:
                hot = k / 0.72
                g.ellipse(a(_mix(FIRE[2], FIRE[3], hot), 0.95 * (1 - hot ** 3)), sx, sy, r)
                g.ellipse(a(_mix(FIRE[0], FIRE[1], hot), 0.95 * (1 - hot ** 2)), sx, sy, r * 0.62 * (1 - 0.6 * hot))
        if k < 0.16:
            g.ellipse(a(WHITE, 1 - k / 0.16), cx, cy, (17 + 60 * k) * u * force)

    @staticmethod
    def _word(g, cx: float, cy: float, u: float, age: float, life: float, text: str, colour: tuple, a) -> None:
        """Что за бонус взяли — всплывает над танком."""
        k, wide = min(1.0, (life - age) / 0.35), 260 * u
        size = 17 * u * _slam(age, 0.14, 0.8)
        y = cy - (24 + 14 * min(1.0, age * 1.6)) * u
        for dx, dy, rgb, deep in ((1.4, 1.4, SHADE, 0.9), (0, 0, _mix(colour, WHITE, 0.35), 1.0)):
            g.text(text, g.font(BOLD, size), a(rgb, k * deep), cx - wide / 2 + dx * u, y - 16 * u + dy * u, wide, 32 * u,
                   gdip.ALIGN_CENTER)

    def _sparks(self, g, x: int, y: int, h: int, u: float, a) -> None:
        right, bottom = W * h, H * h
        for bx, by, _vx, _vy, age, life, colour, size in self._bits:
            if age < 0:
                continue
            k = 1 - age / life
            side = max(1, round(size * u * (0.35 + 0.65 * k)))
            px, py = round(bx * h - side / 2), round(by * h - side / 2)
            if 0 <= px <= right - side and 0 <= py <= bottom - side:
                g.fill_rect(a(_mix(colour, WHITE, max(0.0, k * 2 - 1.2)), min(1.0, k * 1.8)), x + px, y + py, side, side)

    # --- табло ------------------------------------------------------------------------------------------------------

    def _board(self, g, s: float, now: float, a, alpha: float) -> None:
        game, x, w = self.game, BOARD_X * s, 306 * s
        head = TITLE
        if game.state != MENU:
            circle = f", круг {game.circle + 1}" if game.circle else ""
            head += " · дуэль" if game.mode == DUEL else f" · уровень {game.level + 1}{circle}"
        g.text(head, g.font(LIGHT, 28 * s), a(SOFT, 0.75), x, 148 * s, w + 12 * s, 46 * s)
        if game.state == MENU:
            self._about(g, x, w, s, a)
        elif game.mode == DUEL:
            self._duel_board(g, x, w, s, a, alpha)
        else:
            self._team_board(g, x, w, s, a, alpha)

    def _about(self, g, x, w, s, a) -> None:
        duel = self.game.mode == DUEL
        g.text("Дуэль" if duel else "Вместе", g.font(LIGHT, 60 * s), a(TEXT), x, 196 * s, w, 84 * s)
        lines = ("Вдвоём друг против друга,", f"до {WINS} побед.", "Кирпич можно пробить.") if duel else \
            ("Не дайте врагам разбить", "приставку. Можно играть", "одному, а можно вдвоём.")
        for i, line in enumerate(lines):
            g.text(line, g.font(LIGHT, 24 * s), a(SOFT, 0.92), x, (290 + i * 36) * s, w + 20 * s, 38 * s)
        if self.game.best and not duel:
            g.text(f"Рекорд: {self.game.best} {tanks_word(self.game.best)}", g.font(LIGHT, 28 * s), a(WARM, 0.95), x,
                   420 * s, w, 44 * s)

    def _number(self, g, x, y, w, s, text: str, word: str, a, colour: tuple = TEXT) -> None:
        big = g.font(SEMILIGHT, 104 * s)
        g.text(text, big, a(colour), x - 16 * s, y * s, w, 130 * s)
        g.text(word, g.font(LIGHT, 28 * s), a(SOFT, 0.8), x + g.measure(text, big) - 24 * s, (y + 57) * s, 170 * s,
               46 * s)

    def _team_board(self, g, x, w, s, a, alpha: float) -> None:
        game = self.game
        if game.state in (CLEAR, OVER, WIN):
            self._number(g, x, 192, w, s, str(game.score), tanks_word(game.score), a)
            k = min(1.0, game.since / 0.5)
            g.text("подбито за всю игру", g.font(LIGHT, 24 * s), a(SOFT, 0.75 * k), x, 312 * s, w, 36 * s)
            g.text("Новый рекорд!" if game.record else f"Рекорд: {game.best}", g.font(LIGHT, 34 * s), a(WARM, k), x,
                   352 * s, w, 50 * s)
            return
        left = len(game.queue) + len(game.enemies)
        self._number(g, x, 180, w, s, str(left), enemies_word(left), a)
        for n in (0, 1):
            self._player_row(g, n, x, (318 + 66 * n) * s, w, s, a, alpha)
        self._bar(g, x, 464 * s, s, "База", (MINT, WARM, RED, RED)[BASE_HP - game.base], game.base, BASE_HP, a)
        for on, word, left, whole in ((game.clock > 0, "Враги замерли", game.clock, CLOCK),
                                      (game.steel_left > 0, "Сталь вокруг базы", game.steel_left, SHOVEL)):
            if on:
                g.text(word, g.font(LIGHT, 24 * s), a(ICE), x, 516 * s, w, 34 * s)
                g.rounded(x, 554 * s, 238 * s, 6 * s, 3 * s, fill=a(ICE, 0.2))
                g.rounded(x, 554 * s, max(6.0, 238 * left / whole) * s, 6 * s, 3 * s, fill=a(ICE, 0.95))
                break

    def _bar(self, g, x, y, s, word: str, colour: tuple, full: int, whole: int, a) -> None:
        g.text(word, g.font(LIGHT, 26 * s), a(SOFT, 0.9), x, y, 100 * s, 36 * s)
        low = full == 1 and math.sin(self._t * 9) < -0.3
        for i in range(whole):
            left = x + (72 + i * 56) * s
            shape = [(left + 7 * s, y + 11 * s), (left + 56 * s, y + 11 * s), (left + 49 * s, y + 26 * s),
                     (left, y + 26 * s)]
            g.polygon(shape, fill=a(colour, 0.95 if i < full and not low else 0.14))

    def _player_row(self, g, n: int, x, y, w, s, a, alpha: float) -> None:
        """Строка игрока: танк, сколько в запасе, звёзды пушки и сколько подбил."""
        game, player, hue, h = self.game, self.game.players[n], HUES[n], self._size[0]
        look = (PLAYER, n, player.tank.tier if player.tank else player.tier, False)
        away = not player.joined or player.lives <= 0
        self._icon(g, look, RIGHT, x + 16 * s, y + 25 * s, h, alpha * (0.35 if away else 1.0))
        tx = x + 48 * s
        if not player.joined:
            glow = 0.62 + 0.38 * math.sin(self._t * 4)
            name = "Второй игрок" if n else "Первый игрок"
            g.text(name, g.font(LIGHT, 24 * s), a(SOFT, 0.75), tx, y - 4 * s, w, 32 * s)
            if not self.pads[n]:
                g.text("нет геймпада", g.font(LIGHT, 21 * s), a(SOFT, 0.45), tx, y + 24 * s, w, 30 * s)
                return
            wide = self._sign(g, n, tx + 9 * s, y + 39 * s, 8 * s, a, glow)
            g.text("— вступить в бой", g.font(LIGHT, 21 * s), a(hue, glow), tx + 22 * s + wide, y + 24 * s, w, 30 * s)
            return
        g.text(f"Игрок {n + 1}", g.font(LIGHT, 26 * s), a(hue), tx, y - 4 * s, 150 * s, 34 * s)
        total = sum(player.kills.values())
        g.text(str(total), g.font(SEMILIGHT, 34 * s), a(TEXT, 0.95 if total else 0.4),
               x + 172 * s, y - 10 * s, 74 * s, 44 * s, gdip.ALIGN_FAR)
        if player.lives <= 0:
            mate = game.players[1 - n]
            lend = mate.joined and mate.lives > 1
            word = "— взять запасной" if lend else "танки кончились"
            wide = 22 * s + self._sign(g, n, tx + 9 * s, y + 39 * s, 8 * s, a, 1.0) if lend else 0
            g.text(word, g.font(LIGHT, 21 * s), a(hue if lend else SOFT, 0.95), tx + wide, y + 24 * s, w, 30 * s)
            return
        shown = min(player.lives, 5)
        for i in range(shown):                                 # танки: сколько осталось вместе с этим
            self._icon(g, (PLAYER, n, 0, False), UP, tx + (12 + i * 22) * s, y + 39 * s, max(2, round(9 * s)), alpha)
        if player.lives > shown:
            g.text(f"+{player.lives - shown}", g.font(LIGHT, 20 * s), a(hue),
                   tx + shown * 22 * s, y + 25 * s, 40 * s, 28 * s)
        for i in range(look[2]):
            _star(g, x + (186 + i * 19) * s, y + 39 * s, 8 * s, a(WARM))

    def _sign(self, g, n: int, x, y, r, a, k: float) -> float:
        """Что нажать игроку n: кнопка ✕, а первому, если он с клавиатурой, — Enter. Возвращает, насколько знак шире ✕."""
        ink, faint = a((132, 178, 242), k), a((132, 178, 242), 0.9 * k)
        if self.typing and n == 0:
            font = g.font(SEMILIGHT, 1.9 * r)
            w = g.measure("Enter", font) + 1.1 * r
            g.rounded(x - r, y - 1.2 * r, w, 2.4 * r, 0.6 * r, outline=faint, width=0.2 * r)
            g.text("Enter", font, ink, x - r, y - 1.03 * r, w, 2.4 * r, gdip.ALIGN_CENTER)
            return w - 2 * r
        g.ellipse(faint, x, y, r, width=r * 0.2)
        for way in (-1, 1):
            g.line(ink, x - r * 0.42, y - r * 0.42 * way, x + r * 0.42, y + r * 0.42 * way, r * 0.26)
        return 0.0

    def _duel_board(self, g, x, w, s, a, alpha: float) -> None:
        game = self.game
        big, pause = g.font(SEMILIGHT, 104 * s), 0.0
        for text, colour in ((str(game.players[0].wins), HUES[0]), (":", SOFT), (str(game.players[1].wins), HUES[1])):
            g.text(text, big, a(colour), x + pause - 16 * s, 186 * s, 140 * s, 130 * s)
            pause += g.measure(text, big) - 22 * s
        for n, player in enumerate(game.players):
            y, h = (330 + 78 * n) * s, self._size[0]
            look = (PLAYER, n, player.tank.tier if player.tank else 0, False)
            self._icon(g, look, RIGHT, x + 16 * s, y + 25 * s, h, alpha)
            g.text(f"Игрок {n + 1}", g.font(LIGHT, 26 * s), a(HUES[n]), x + 48 * s, y - 4 * s, 150 * s, 34 * s)
            for i in range(WINS):
                g.ellipse(a(HUES[n], 0.95 if i < player.wins else 0.18), x + (57 + i * 23) * s, y + 40 * s, 7 * s)
            for i in range(look[2]):
                _star(g, x + (187 + i * 19) * s, y + 39 * s, 8 * s, a(WARM))
        if game.clock > 0:
            g.text(f"Игрок {game.frozen + 1} замер", g.font(LIGHT, 26 * s), a(ICE), x, 496 * s, w, 38 * s)

    # --- надписи поверх поля ----------------------------------------------------------------------------------------

    def _band(self, g, fx, fy, w, y, high, s, a, colour: tuple, k: float) -> None:
        """Тёмная полоса через всё поле с двумя линиями."""
        g.fill_rect(a((5, 8, 14), 0.88 * k), round(fx), round(y - high / 2), round(w), round(high))
        for side in (-1, 1):
            g.fill_rect(a(colour, 0.9 * k), round(fx), round(y + side * high / 2 - s), round(w), max(1, round(2 * s)))

    def _say(self, g, text: str, names, size: float, colour: int, cx: float, cy: float, w: float, k: float = 1.0) -> None:
        with g.at(cx, cy, k):
            g.text(text, g.font(names, size), colour, -w / 2, -size * 0.8, w, size * 1.6, gdip.ALIGN_CENTER)

    def _title(self, g, fx, fy, w, high, s, a) -> None:
        game = self.game
        t = game.since if game.state == STAGE else TITLE_TIME + game.since
        out = max(0.0, (t - TITLE_TIME) / 0.3)
        k, cy = min(1.0, t / 0.08) * (1 - out), fy + high * 0.45
        hue = HUES[game.level % 2] if game.mode == TEAM else TEXT
        self._band(g, fx, fy, w, cy, 136 * s * (1 - 0.6 * out), s, a, hue, k)
        if game.mode == DUEL:
            small, name = f"БОЙ {game.round + 1}", "ОГОНЬ!" if t > 0.9 else "К БОЮ!"
        else:
            small, name = f"УРОВЕНЬ {game.level + 1}", LEVELS[game.level].name.upper()
        self._say(g, small, SEMILIGHT, 28 * s, a(hue, k), fx + w / 2, cy - 38 * s, w)
        start = 0.9 if name == "ОГОНЬ!" else 0.08
        if t >= start:
            self._say(g, name, BOLD, 60 * s, a(TEXT, k), fx + w / 2, cy + 16 * s, w * 1.2, _slam(t - start))

    def _pause(self, g, fx, fy, w, high, s, a) -> None:
        g.fill_rect(a((5, 8, 14), 0.62), round(fx), round(fy), round(w), round(high))
        lost = self.lost
        cy = fy + high * 0.45
        self._band(g, fx, fy, w, cy + (5 * s if lost >= 0 else 0), (152 if lost >= 0 else 116) * s, s, a,
                   HUES[lost] if lost >= 0 else SOFT, 1.0)
        if lost < 0:
            self._say(g, "Пауза", SEMILIGHT, 64 * s, a(TEXT), fx + w / 2, cy, w)
            return
        back, hue = self.pads[lost], HUES[lost]
        self._say(g, "Геймпад снова на связи" if back else "Геймпад отключился", SEMILIGHT, 44 * s, a(TEXT), fx + w / 2,
                  cy - 24 * s, w)
        self._say(g,
                  "Нажмите ✕, чтобы продолжить" if back else f"Игрок {lost + 1}: проверьте провод или включите геймпад",
                  LIGHT, 26 * s, a(hue), fx + w / 2, cy + 34 * s, w)

    def _results(self, g, fx, fy, w, high, s, a, alpha: float) -> None:
        """Итоги боя: кто сколько подбил и кто лучший стрелок."""
        game, t = self.game, self.game.since
        g.fill_rect(a((5, 8, 14), 0.82 * min(1.0, t / 0.2)), round(fx), round(fy), round(w), round(high))
        good = game.state != OVER
        title = "ПОБЕДА!" if game.state == WIN else "УРОВЕНЬ ПРОЙДЕН" if good else \
            "ПРИСТАВКА РАЗБИТА" if game.why == "base" else "ТАНКИ КОНЧИЛИСЬ"
        cx = fx + w / 2
        self._say(g, title, BOLD, 50 * s, a(MINT if good else RED), cx, fy + 66 * s, w * 1.2, _slam(t))
        note = "Все уровни пройдены. На новом круге враги злее" if game.state == WIN else \
            LEVELS[game.level].name if good else "Попробуйте ещё раз — уровень тот же"
        self._say(g, note, LIGHT, 24 * s, a(SOFT, 0.9 * min(1.0, t / 0.4)), cx, fy + 112 * s, w)
        crew, h = game.crew, self._size[0]
        step, left = 108 * s, cx - 250 * s
        best = max((sum(p.kills.values()) for p in crew), default=0)
        for row, player in enumerate(crew):
            start, y = 0.35 + 0.55 * row, fy + (206 if len(crew) > 1 else 250) * s + row * step
            if t < start:
                continue
            self._icon(g, (PLAYER, player.n, 0, False), RIGHT, left + 24 * s, y, h, alpha)
            for i, kind in enumerate((PLAIN, QUICK, GUNNER, HEAVY)):
                ix, count = left + (92 + 92 * i) * s, player.kills[kind]
                shown = min(count, max(0, int((t - start - i * 0.10) * 14)))      # счёт набегает
                sight = (kind, 0, 4 if kind == HEAVY else 0, False)
                self._icon(g, sight, UP, ix + 8 * s, y, h, alpha * (1.0 if count else 0.3))
                g.text(str(shown), g.font(SEMILIGHT, 32 * s), a(TEXT, 0.95 if count else 0.35),
                       ix + 30 * s, y - 24 * s, 60 * s, 48 * s)
            total = sum(player.kills.values())
            if t > start + 0.5:
                g.text(str(total), g.font(BOLD, 52 * s), a(HUES[player.n]),
                       left + (92 + 4 * 92 - 12) * s, y - 38 * s, 96 * s, 76 * s, gdip.ALIGN_CENTER)
            if t > 1.5 and len(crew) > 1 and total == best and 2 * best != sum(sum(p.kills.values()) for p in crew):
                k = _slam(t - 1.5, 0.16, 1.2)
                with g.at(left + 92 * s, y + 40 * s, k):
                    _star(g, 0, 0, 10 * s, a(WARM))
                    g.text("лучший стрелок", g.font(LIGHT, 24 * s), a(WARM), 16 * s, -17 * s, 220 * s, 34 * s)

    def _point(self, g, fx, fy, w, high, s, a) -> None:
        game, t = self.game, self.game.since
        end, hue = game.state == END, HUES[game.winner]
        k = 1.0 if end else min(1.0, max(0.0, t - 0.35) / 0.1)
        if k <= 0:
            return
        cx, cy = fx + w / 2, fy + high * 0.45
        if end:
            g.fill_rect(a((5, 8, 14), 0.6 * min(1.0, t / 0.2)), round(fx), round(fy), round(w), round(high))
        self._band(g, fx, fy, w, cy, (176 if end else 128) * s, s, a, hue, k)
        if end:
            score = f"{game.players[0].wins} : {game.players[1].wins}"
            self._say(g, f"ПОБЕДИЛ ИГРОК {game.winner + 1}", BOLD, 56 * s, a(hue), cx, cy - 26 * s, w * 1.2, _slam(t))
            self._say(g, score, SEMILIGHT, 52 * s, a(TEXT), cx, cy + 40 * s, w)
        else:
            self._say(g, f"ОЧКО — ИГРОК {game.winner + 1}", BOLD, 50 * s, a(hue, k), cx, cy, w * 1.2, _slam(t - 0.35))

    # --- первый экран -----------------------------------------------------------------------------------------------

    def _choice(self, g, fx, fy, w, high, s, now, a, alpha: float) -> None:
        """Две карточки: «Вместе» и «Дуэль»."""
        game, unit = self.game, high / 468.0
        self._place = fx + w / 2, fy, unit
        for i, (title, note) in enumerate((("Вместе", "защитить приставку"), ("Дуэль", "друг против друга"))):
            chosen = 1 - abs(self._side - i)
            size = (0.93 + 0.07 * chosen) * unit
            with g.at(fx + w / 2 + (i * 2 - 1) * 158 * unit, fy + 176 * unit, size):
                hue = _mix((92, 112, 150), TEXT, chosen)
                g.rounded(-146, -150, 292, 300, 14, fill=a(_mix((14, 20, 34), (24, 36, 60), chosen), 0.96),
                          outline=a(hue, 0.45 + 0.55 * chosen), width=1.4 + 1.8 * chosen)
                g.text(title, g.font(SEMILIGHT, 42), a(TEXT, 0.55 + 0.45 * chosen), -146, 48, 292, 54, gdip.ALIGN_CENTER)
                g.text(note, g.font(LIGHT, 22), a(SOFT, 0.5 + 0.45 * chosen), -146, 96, 292, 32, gdip.ALIGN_CENTER)
            sketch = self._sketch_duel if i else self._sketch_team
            sketch(g, fx + w / 2 + (i * 2 - 1) * 158 * unit, fy + (176 - 48 * size / unit) * unit,
                   round(self._size[0] * 1.55), alpha * (0.45 + 0.55 * chosen), chosen)
        if self.reached and game.mode == TEAM:
            y, cx = fy + 348 * unit, fx + w / 2
            word, font = f"Уровень {self.level + 1}: {LEVELS[self.level].name}", g.font(LIGHT, 26 * unit)
            g.text(word, font, a(WARM), fx, y - 18 * unit, w, 36 * unit, gdip.ALIGN_CENTER)
            half = g.measure(word, font) / 2 + 14 * unit
            for way, shown in ((-1, self.level > 0), (1, self.level < self.reached)):
                bx, by = cx + way * half, y - way * (1.5 + 1.5 * math.sin(now * 4)) * unit
                g.curve([(bx - 6 * unit, by + 3 * way * unit), (bx, by - 3 * way * unit),
                         (bx + 6 * unit, by + 3 * way * unit)],
                        a(WARM, 0.95 if shown else 0.2), 2.8 * unit, tension=0)
        for n in (0, 1):
            self._ready(g, n, fx + w / 2 + (n * 2 - 1) * 158 * unit, fy + 412 * unit, unit, a, alpha)

    def card(self, x: float, y: float) -> int:
        """На какой карточке точка экрана (навели мышь): −1 — «Вместе», 1 — «Дуэль», 0 — мимо."""
        middle, top, unit = self._place
        side = 1 if x > middle else -1
        return side if abs(x - middle - side * 158 * unit) < 146 * unit and abs(y - top - 176 * unit) < 150 * unit else 0

    def _ready(self, g, n: int, cx, cy, unit, a, alpha: float) -> None:
        """Кто готов: танк игрока и что ему нажать."""
        player, hue, h = self.game.players[n], HUES[n], self._size[0]
        here = self.pads[n] or player.joined
        self._icon(g, (PLAYER, n, 0, False), RIGHT, cx - 112 * unit, cy, h,
                   alpha * (1.0 if player.joined else 0.75 if here else 0.3))
        left = cx - 84 * unit
        g.text(f"Игрок {n + 1}", g.font(LIGHT, 26 * unit), a(hue, 1.0 if here else 0.5), left, cy - 32 * unit,
               200 * unit, 34 * unit)
        if player.joined:
            word, cross = "готов!", False
        elif not here:
            word, cross = "нет геймпада", False
        else:
            word = "— готов" if self.game.mode == DUEL else "— начать" if n == 0 else "— вступить"
            cross = True
        beat = 0.8 + 0.2 * math.sin(self._t * 4 + n)
        wide = 26 * unit + self._sign(g, n, left + 12 * unit, cy + 14 * unit, 9 * unit, a, beat) if cross else 0
        g.text(word, g.font(LIGHT, 22 * unit), a(SOFT if not player.joined else TEXT,
                                                 0.95 if player.joined else beat if cross else 0.5),
               left + wide, cy - 2 * unit, 200 * unit, 32 * unit)

    def _sketch_team(self, g, cx, cy, h: int, k: float, live: float) -> None:
        """Картинка на карточке: приставка, два танка по бокам и враги сверху."""
        t, u, side = self._t * live, h / UNIT, 3 * h
        image = self._art(("база", BASE_HP, h), side, side, lambda pg: _console(pg, side / 2, u, BASE_HP))
        g.blit(image, round(cx - side / 2), round(cy + 24 * u - side / 2), k)
        for look, way, dx, dy in (((PLAYER, 0, 0, False), UP, -44, 24), ((PLAYER, 1, 0, False), UP, 44, 24),
                                  ((PLAIN, 0, 0, False), DOWN, -44, -24), ((HEAVY, 0, 4, False), DOWN, 44, -24)):
            self._icon(g, look, way, cx + dx * u, cy + dy * u, h, k, int(t * 7) % 3 if way == DOWN else 0)

    def _sketch_duel(self, g, cx, cy, h: int, k: float, live: float) -> None:
        """Два танка друг против друга, между ними — пробитая стена."""
        t, u = self._t * live, h / UNIT
        wall = [(x, y) for y in range(-3, 3) for x in (-1, 0) if (x, y) not in ((0, -1), (0, 0), (-1, -1))]
        for x, y in wall:
            edge = tuple((x + dx, y + dy) in wall for dx, dy in WAYS)
            g.blit(self._art(("стена", BRICK, *edge, h), h, h, lambda pg, e=edge: _block(pg, h, BRICK, e)),
                   round(cx) + x * h, round(cy) + y * h, k)
        for n, (way, dx) in enumerate(((RIGHT, -56), (LEFT, 56))):
            shift = (-9 + 7 * math.sin(t * 1.7 + n * 2.2)) * live
            self._icon(g, (PLAYER, n, 0, False), way, cx + dx * u, cy + shift * u, h, k, int(shift * 0.5) % 3)


def emblem(g, x: float, y: float, s: float, now: float, alpha: float) -> None:
    """Картинка для списка тайных игр: два танка едут рядом и стреляют по очереди. Середина — в точке (x, y)."""
    a = lambda rgb, k=1.0: argb(round(255 * max(0.0, min(1.0, k * alpha))), *rgb)  # noqa: E731
    u, side = 3.6 * s, round(180 * s)
    for n in (0, 1):
        look, beat = (PLAYER, n, 0, False), (now + 1.2 * n) % 2.4               # секунд после выстрела
        kick, phase = max(0.0, 1 - beat * 5) ** 2, int(now * 9) % 3
        cx, cy = x + (2 * n - 1) * 92 * s, y + (18 + 7 * math.sin(now * 1.3 + n * 2.1)) * s
        g.glow(a(HUES[n], 0.20 + 0.25 * kick), cx, cy, 150 * s)
        hull = TanksScene._art(("обложка", *look, phase, side), side, side,
                               lambda pg: _tank_hull(pg, side / 2, u, look, UP, phase))
        gun = TanksScene._art(("обложка", *look, side), side, side, lambda pg: _tank_gun(pg, side / 2, u, look, UP))
        for image, back in ((hull, 1.6), (gun, 5.0)):
            g.blit(image, round(cx - side / 2), round(cy - side / 2 + back * kick * u), alpha)
        if beat < 0.5:                                                          # снаряд улетает вверх и гаснет
            top, k = cy - (22 + 80 * beat) * u, 1 - beat / 0.5
            for i in range(3):
                g.rounded(cx - (2.6 - 0.5 * i) * u, top + 3.6 * i * u, (5.2 - i) * u, 4 * u, 1.6 * u,
                          fill=a(HUES[n], k * (0.5 - 0.15 * i)))
            g.rounded(cx - 2.6 * u, top - 4 * u, 5.2 * u, 8 * u, 2.5 * u, fill=a(FIRE[0], k))
        if kick > 0.02:
            g.glow(a(FIRE[1], kick), cx, cy - 19 * u, 46 * s)
    g.text("Можно вдвоём", g.font(LIGHT, 24 * s), a(SOFT, 0.9), x - 200 * s, y + 166 * s, 400 * s, 40 * s, gdip.ALIGN_CENTER)


# --- рисунки: каждый — один раз, в готовую картинку --------------------------------------------------------------------

def _soil(g, h: int, tone: int, shade: int, grain: int, scar: bool) -> None:
    """Земля: чуть зернистая; shade — тень от стены слева (1), сверху (2), наискосок (4)."""
    g.fill_rect(argb(255, *GROUND[tone]), 0, 0, h, h)
    dot = max(1, h // 14)
    for i in range(grain):
        g.fill_rect(argb(255, *_mix(GROUND[tone], (120, 140, 176), 0.16)), (i * 11 + grain * 5) * h // 60 % h,
                    (i * 23 + 7) * h // 60 % h, dot, dot)
    if scar:                                                   # кирпичная крошка
        for i, (x, y, size) in enumerate(((0.16, 0.30, 2.4), (0.62, 0.18, 1.8), (0.42, 0.64, 2.8), (0.80, 0.72, 2.0),
                                          (0.10, 0.82, 1.6))):
            side = max(1, round(size * h / UNIT))
            g.fill_rect(argb(255, *_mix(GROUND[tone], (188, 98, 62), 0.42 + 0.08 * (i % 3))), round(x * h), round(y * h),
                        side, side)
    deep = max(1, round(5 * h / UNIT))
    ink = argb(120, *SHADE)
    if shade & 1:
        g.fill_rect(ink, 0, 0 if shade & 6 else deep, deep, h if shade & 6 else h - deep)
    if shade & 2:
        left = deep if shade & 1 else 0 if shade & 4 else deep
        g.fill_rect(ink, left, 0, h - left, deep)
    elif shade == 4:
        g.fill_rect(ink, 0, 0, deep, deep)


def _block(g, h: int, what: int, same) -> None:
    """Половинка кирпича или стали; same — такая же ли стена сверху, справа, снизу, слева: где нет — край."""
    line = max(1, round(1.4 * h / UNIT))
    if what == BRICK:
        g.fill_rect(argb(255, 84, 42, 32), 0, 0, h, h)
        for row in range(2):
            top, high = row * h // 2, h // 2 - line
            for left, right in (((0, h - line),) if row == 0 else ((0, h // 2 - line), (h // 2, h))):
                tint = ((190, 100, 64), (178, 92, 58), (200, 108, 70))[(row + left) % 3]
                g.fill_rect(argb(255, *tint), left, top, right - left, high)
                g.fill_rect(argb(255, *_mix(tint, (255, 214, 170), 0.32)), left, top, right - left, line)
                g.fill_rect(argb(255, *_mix(tint, (40, 14, 10), 0.35)), left, top + high - line, right - left, line)
        dark, light = argb(255, 66, 30, 24), argb(255, 232, 150, 104)
    else:
        g.fill_rect(argb(255, 134, 148, 172), 0, 0, h, h)
        inner = max(2, round(4 * h / UNIT))
        g.fill_rect(argb(255, 232, 240, 250), 0, 0, h, line)
        g.fill_rect(argb(255, 232, 240, 250), 0, 0, line, h)
        g.fill_rect(argb(255, 66, 76, 96), 0, h - line, h, line)
        g.fill_rect(argb(255, 66, 76, 96), h - line, 0, line, h)
        g.fill_rect(argb(255, 186, 198, 218), inner, inner, h - 2 * inner, h - 2 * inner)
        g.fill_rect(argb(255, 210, 220, 236), inner, inner, h - 2 * inner, line)
        dark, light = argb(255, 40, 48, 64), argb(255, 244, 248, 255)
    up, right, down, left = same
    if not up:
        g.fill_rect(light, 0, 0, h, line)
    if not left:
        g.fill_rect(light, 0, 0, line, h)
    if not down:
        g.fill_rect(dark, 0, h - line, h, line)
    if not right:
        g.fill_rect(dark, h - line, 0, line, h)


def _pond(g, h: int, edge, shade: bool, phase: int) -> None:
    """Клетка воды: волны бегут; edge — где берег."""
    size, u = 2 * h, h / UNIT
    g.fill_rect(argb(255, 22, 74, 128), 0, 0, size, size)
    for i in range(3):
        y = (5 + i * 12) * u
        shift = (phase * 3 + i * 7) % 12
        for j in range(-1, 4):
            x = (j * 12 + shift) * u
            g.curve([(x, y), (x + 3 * u, y - 2.2 * u), (x + 6 * u, y)], argb(200 - 40 * (i % 2), 86, 164, 220), 1.7 * u)
    if shade:
        g.fill_rect(argb(110, *SHADE), 0, 0, size, round(5 * u))
    rim = max(1, round(2 * u))
    for on, box in zip(edge, ((0, 0, size, rim), (size - rim, 0, rim, size), (0, size - rim, size, rim),
                              (0, 0, rim, size))):
        if on:
            g.fill_rect(argb(255, 128, 196, 232) if box[1] or box[2] < size else argb(255, 12, 40, 74), *box)


def _shrub(g, c: float, u: float, kind: int) -> None:
    """Куст на клетку: листья чуть выходят за края, чтобы заросли были сплошными."""
    rng = random.Random(kind)
    for layer, (count, big) in enumerate(((13, 7.6), (15, 5.6), (13, 3.4))):
        for i in range(count):
            x, y = (i % 2 * 2 - 1) * 12.5, (i // 2 * 2 - 1) * 12.5        # первые четыре — по углам
            if i > 3:
                x, y = rng.uniform(-15.5, 15.5), rng.uniform(-15.5, 15.5)
            g.ellipse(argb(255, *LEAVES[layer]), c + (x - layer * 0.7) * u, c + (y - layer * 1.1) * u,
                      big * rng.uniform(0.8, 1.1) * u)


def _tank_hull(g, c: float, u: float, look: tuple, way: int, phase: int) -> None:
    """Корпус с гусеницами, смотрит вверх, потом повёрнут. Броня — от −16,2 до 16,2: ровно по ней и попадают."""
    kind, who, power, blink = look
    rgb = (255, 120, 190) if blink else HUES[who] if kind == PLAYER else PAINT[kind]
    edge, deep, light = _mix(rgb, (4, 6, 12), 0.74), _mix(rgb, (4, 6, 12), 0.42), _mix(rgb, WHITE, 0.42)
    g.rounded(c - 13.2 * u, c - 12.6 * u, 32.4 * u, 32.4 * u, 4 * u, fill=argb(105, *SHADE))
    with g.at(c, c, u, turn=way * 90):
        for side in (-1, 1):
            left = side * 12.5 - 3.7
            g.rounded(left, -16.2, 7.4, 32.4, 2.6, fill=argb(255, 34, 40, 54), outline=argb(255, 8, 11, 18), width=1.2)
            for i in range(6):
                y = -14.6 + (i * 5.4 - phase * 1.8) % 32.4
                if y < 15.4:
                    g.line(argb(255, 104, 116, 142), left + 1.1, y, left + 6.3, y, 1.7)
        body = {QUICK: [(-7.5, -9), (-4, -14.5), (4, -14.5), (7.5, -9), (8.6, 12.5), (-8.6, 12.5)],
                HEAVY: [(-10.6, -13.6), (10.6, -13.6), (12.4, -9), (12.4, 11), (10, 14.4), (-10, 14.4), (-12.4, 11),
                        (-12.4, -9)],
                }.get(kind, [(-9.4, -12.4), (9.4, -12.4), (9.4, 13.2), (-9.4, 13.2)])
        g.polygon(body, fill=argb(255, *rgb), outline=argb(255, *edge), width=1.8)
        g.polygon([(-6.6, 8), (6.6, 8), (6.6, 11.4), (-6.6, 11.4)], fill=argb(255, *deep))      # решётка мотора
        for x in (-3.4, 0, 3.4):
            g.line(argb(255, *edge), x, 8.2, x, 11.2, 1.1)
        g.line(argb(255, *light), -6.4, -10.4, 6.4, -10.4, 1.8)
        if kind == PLAYER:
            if power >= 3:                                     # самая сильная пушка: стальные накладки
                for side in (-1, 1):
                    g.rounded(side * 10.8 - 2.6, -9, 5.2, 17, 1.6, fill=argb(255, 214, 224, 240),
                              outline=argb(255, *edge), width=1.2)
        else:
            g.line(argb(255, 255, 70, 56), -3.8, -11.9, 3.8, -11.9, 2.2)                       # у врагов горят глаза
        if kind == HEAVY:
            for i, (x, y) in enumerate(((-9.4, -9.4), (9.4, -9.4), (-9.4, 9.4),
                                        (9.4, 9.4))):  # плиты: сколько ещё выдержит
                if i < power:
                    g.rounded(x - 4.4, y - 4.4, 8.8, 8.8, 2, fill=argb(255, 255, 206, 150), outline=argb(255, *edge),
                              width=1.4)
                else:
                    g.rounded(x - 4.0, y - 4.0, 8.0, 8.0, 2, fill=argb(255, *deep), outline=argb(255, *edge), width=1.0)
        if kind == GUNNER:
            for side in (-1, 1):
                g.rounded(side * 7.6 - 2, -3, 4, 10, 1.2, fill=argb(255, *deep), outline=argb(255, *edge), width=1.0)


def _tank_gun(g, c: float, u: float, look: tuple, way: int) -> None:
    """Башня со стволом: отдельно от корпуса, чтобы ствол откатывался."""
    kind, who, power, blink = look
    rgb = (255, 176, 220) if blink else _mix(HUES[who] if kind == PLAYER else PAINT[kind], WHITE, 0.16)
    edge, light = _mix(rgb, (4, 6, 12), 0.76), _mix(rgb, WHITE, 0.5)
    steel, black = argb(255, *_mix(rgb, (220, 228, 240), 0.45)), argb(255, *edge)
    with g.at(c, c, u, turn=way * 90):
        if kind == PLAYER and power >= 2:
            for x in (-3.3, 3.3):
                g.rounded(x - 2.1, -17, 4.2, 17, 1.2, fill=steel, outline=black, width=1.3)
        else:
            wide, top = {QUICK: (3.6, -14.6), GUNNER: (4.0, -17), HEAVY: (6.0, -16.4)}.get(kind, (4.6, -16.6))
            g.rounded(-wide / 2, top, wide, -top, 1.2, fill=steel, outline=black, width=1.3)
            if kind == GUNNER or kind == PLAYER and power == 1:                                # дульный тормоз
                g.rounded(-4.2, top, 8.4, 4.4, 1.2, fill=argb(255, *light), outline=black, width=1.3)
        if kind == GUNNER:
            g.polygon([(-7, -3), (0, -6.5), (7, -3), (7, 5), (0, 8), (-7, 5)], fill=argb(255, *rgb), outline=black,
                      width=1.6)
        elif kind == HEAVY or kind == PLAYER and power >= 3:
            g.rounded(-7.6, -6.4, 15.2, 14.4, 3.4, fill=argb(255, *rgb), outline=black, width=1.7)
        else:
            r = 5.8 if kind == QUICK else 7.2
            g.ellipse(argb(255, *rgb), 0, 0.8, r)
            g.ellipse(black, 0, 0.8, r, width=1.7)
        g.arc(argb(255, *light), 0, 0.8, 4.6 if kind == QUICK else 5.4, 200, 90, 1.5)
        if kind == PLAYER:                                     # люк: один кружок или два — чей это танк
            for x in ((0,) if who == 0 else (-2.5, 2.5)):
                g.ellipse(black, x, 1.6, 1.9)
        else:
            g.ellipse(black, 0, 1.6, 2.2)


def _bullet(g, h: int, u: float, way: int, colour: tuple, power: bool) -> None:
    """Снаряд: яркая часть — ровно то, чем он попадает; за ним — след."""
    long, wide = NOSE * UNIT, WIDE * UNIT
    with g.at(h, h, u, turn=way * 90):
        for i in range(4):
            g.rounded(-wide * (0.85 - i * 0.16), long - 1 + i * 2.8, wide * 2 * (0.85 - i * 0.16), 3.4, 1,
                      fill=argb(150 - i * 36, *colour))
        g.rounded(-wide - 0.9, -long - 0.9, 2 * wide + 1.8, 2 * long + 1.8, wide,
                  fill=argb(255, *_mix(colour, (6, 8, 14), 0.35)))
        g.rounded(-wide, -long, 2 * wide, 2 * long, wide * 0.9,
                  fill=argb(255, *(WHITE if power else _mix(colour, WHITE, 0.72))))


def _console(g, c: float, u: float, hp: int) -> None:
    """Приставка, которую защищают: серый корпус, круглая крышка диска, две кнопки. hp = 0 — разбита."""
    if hp <= 0:
        g.glow(argb(210, 4, 5, 9), c, c, 25 * u)
        with g.at(c, c, u):
            g.polygon([(-15, 2), (-9, -7), (-3, 1), (-6, 13), (-14, 13)], fill=argb(255, 74, 80, 94),
                      outline=argb(255, 14, 18, 28), width=1.6)
            g.polygon([(1, 4), (8, -4), (15, 3), (14, 13), (3, 14)], fill=argb(255, 86, 92, 108),
                      outline=argb(255, 14, 18, 28), width=1.6)
            g.arc(argb(255, 110, 118, 136), 1, -4, 8, 190, 130, 2.6)
            for x, y, x2, y2 in ((-3, 0, 2, 8), (4, -10, 7, -15), (-8, -9, -11, -14)):
                g.line(argb(255, 60, 66, 80), x, y, x2, y2, 2)
        return
    body = (206, 212, 224)
    g.rounded(c - 13.4 * u, c - 12.6 * u, 32.4 * u, 32.4 * u, 4 * u, fill=argb(105, *SHADE))
    with g.at(c, c, u):
        g.rounded(-16.2, -16.2, 32.4, 32.4, 4, fill=argb(255, *body), outline=argb(255, 60, 68, 86), width=1.8)
        g.line(argb(255, 250, 252, 255), -12.5, -14.2, 12.5, -14.2, 1.6)
        g.ellipse(argb(255, 176, 184, 200), 0, -3.4, 10.6)
        g.ellipse(argb(255, 90, 98, 118), 0, -3.4, 10.6, width=1.6)
        g.ellipse(argb(255, 206, 214, 228), 0, -3.4, 7.2, width=1.1)
        for turn, colour in enumerate(((112, 226, 170), (246, 112, 112), (132, 178, 242), (236, 140, 214))):   # на крышке
            angle = turn * math.pi / 2 - math.pi / 2
            g.ellipse(argb(255, *colour), math.cos(angle) * 3.4, -3.4 + math.sin(angle) * 3.4, 1.7)
        for x in (-10.5, -4.0):
            g.rounded(x - 2.4, 9.7, 4.8, 3.6, 1.2, fill=argb(255, 122, 132, 152))
        g.ellipse(argb(255, *((RED, WARM, MINT)[hp - 1])), 10, 11.5, 2.3)
        if hp < BASE_HP:                                       # трещины
            for crack in (((-14, -12), (-8, -8), (-10, -3), (-4, 1)), ((13, 4), (8, 1), (9, -4)))[:BASE_HP - hp]:
                g.curve(list(crack), argb(255, 40, 46, 60), 1.8, tension=0)


def _star(g, x: float, y: float, r: float, colour: int) -> None:
    points = []
    for i in range(10):
        angle, far = i * math.pi / 5 - math.pi / 2, r if i % 2 == 0 else r * 0.46
        points.append((x + math.cos(angle) * far, y + math.sin(angle) * far))
    g.polygon(points, fill=colour)


def _bonus(g, c: float, u: float, kind: str) -> None:
    """Бонус: значок на светлой плашке."""
    back, ink = {STAR: ((255, 206, 84), (96, 58, 8)), HELM: ((126, 214, 255), (14, 54, 84)),
                 SPADE: ((196, 206, 224), (40, 48, 66)), TIMER: ((206, 160, 255), (56, 26, 92)),
                 BOMB: ((255, 128, 104), (92, 20, 14)), SPARE: ((130, 240, 170), (10, 74, 48))}[kind]
    dark, pale = argb(255, *ink), argb(255, *_mix(back, WHITE, 0.82))
    with g.at(c, c, u):
        g.rounded(-14.5, -13, 32, 32, 6, fill=argb(110, *SHADE))
        g.rounded(-16, -16, 32, 32, 6, fill=argb(255, *back), outline=argb(255, 255, 255, 255), width=2.2)
        if kind == STAR:
            _star(g, 0, 0.8, 11.5, dark)
        elif kind == HELM:
            g.shape([(-10, 5), (-10, -14), (10, -14), (10, 5)], fill=dark)
            g.rounded(-12, 4, 24, 4.6, 2, fill=dark)
            g.arc(pale, 0, 1, 6.6, 200, 70, 2)
        elif kind == SPADE:
            g.line(dark, 0, -11, 0, 1, 3)
            g.line(dark, -4.5, -11, 4.5, -11, 3)
            g.shape([(-6.6, 0), (-7, 6), (-4, 10), (0, 12.5), (4, 10), (7, 6), (6.6, 0)], fill=dark)
        elif kind == TIMER:
            g.ellipse(dark, 0, 1.4, 9.6)
            g.ellipse(pale, 0, 1.4, 7)
            g.line(dark, 0, -11, 0, -7, 3.4)
            g.curve([(0, -3.4), (0, 1.4), (3.6, 3.4)], dark, 2.2, tension=0)
        elif kind == BOMB:
            g.ellipse(dark, 0, 3.2, 8.2)
            g.rounded(-3, -8.6, 6, 5.4, 1, fill=dark)
            g.curve([(2, -8), (7, -11), (10, -7)], dark, 2.2)
            g.ellipse(pale, -3, 1, 1.9)
        elif kind == SPARE:
            for side in (-1, 1):
                g.rounded(side * 8 - 2.4, -8, 4.8, 18, 1.4, fill=dark)
            g.rounded(-5, -4.6, 10, 12.6, 1.6, fill=dark)
            g.rounded(-1.8, -12, 3.6, 10, 1, fill=dark)


# --- игра с геймпадами -------------------------------------------------------------------------------------

FIRE_KEYS = 0x1000 | 0x4000        # ✕ и □
START, SELECT = 0x10, 0x20
DPAD = ((0x1, UP), (0x8, RIGHT), (0x2, DOWN), (0x4, LEFT))
STICK = 13000                      # стик отклонили дальше — едет
KEYS = (({0x26: UP, 0x27: RIGHT, 0x28: DOWN, 0x25: LEFT}, 0x0D),      # стрелки и Enter — первый игрок
        ({0x57: UP, 0x44: RIGHT, 0x53: DOWN, 0x41: LEFT}, 0x20))      # WASD и пробел — второй


class Hands:
    """Чем играет один игрок: его геймпад и его половина клавиатуры."""

    def __init__(self, n: int, keyboard: Callable[[int], bool]):
        self.n, self.keyboard = n, keyboard
        self.pad: int | None = None        # место XInput его геймпада
        self.way: int | None = None
        self.fire = self.start = False
        self._held: set[int] = set()
        self._stick: int | None = None

    def read(self, xinput) -> bool:
        """Прочитать кнопки. False — геймпад был и пропал."""
        ways, fire, start, here = set(), False, False, True
        if self.pad is not None:
            buttons = xinput.buttons(self.pad)
            if buttons is None:
                self.pad, self._stick, here = None, None, False
            else:
                ways = {way for bit, way in DPAD if buttons & bit}
                stick = self._lean(xinput.stick_x(self.pad), -xinput.stick_y(self.pad))
                if stick is not None and not ways:
                    ways.add(stick)
                fire = bool(buttons & FIRE_KEYS)
                start = bool(buttons & START) and not buttons & SELECT
        keys, shot = KEYS[self.n]
        ways.update(way for key, way in keys.items() if self.keyboard(key))
        self.fire, self.start = fire or bool(self.keyboard(shot)), start
        self._choose(ways)
        return here

    def _lean(self, x: int, y: int) -> int | None:
        """Куда наклонён стик. Наискосок — держится прежняя сторона, чтобы танк не дёргался туда-сюда."""
        if max(abs(x), abs(y)) < STICK:
            self._stick = None
        else:
            flat = abs(x) > abs(y)
            if self._stick is not None and min(abs(x), abs(y)) > 0.8 * max(abs(x), abs(y)):
                flat = self._stick in (LEFT, RIGHT)
            self._stick = (RIGHT if x > 0 else LEFT) if flat else (DOWN if y > 0 else UP)
        return self._stick

    def _choose(self, ways: set[int]) -> None:
        """Зажаты две стороны — едет в ту, которую нажали позже: так поворот не теряется, пока палец перекатывается."""
        new = ways - self._held
        if new:
            self.way = min(new, key=lambda way: way == self.way)
        elif self.way not in ways:
            self.way = min(ways) if ways else None
        self._held = ways


class Pads:
    """Чей геймпад где: первый по порядку — у первого игрока, следующий — у второго. Посреди игры геймпады не меняются
    местами: отключился — его место ждёт, пока он (или другой свободный) не появится."""

    EVERY = 0.7                            # новые геймпады ищем раз в столько секунд: опрос пустых мест небыстрый

    def __init__(self, xinput, order: Callable[[], Iterable[int | None]] | None, keyboard, clock: Callable[[], float]):
        self.xinput, self._clock = xinput, clock
        self._order = order or (xinput.connected if xinput is not None else lambda: ())
        self.hands = (Hands(0, keyboard), Hands(1, keyboard))
        self._look_at = -99.0
        self._present: list[int] | None = None

    def look(self, loose: bool) -> None:
        """Раздать геймпады; loose — игра ещё не началась, можно и пересадить."""
        if self.xinput is None or self._clock() - self._look_at < self.EVERY:
            return
        self._look_at, before, present = self._clock(), self._present, self.xinput.connected()
        self._present = present
        if loose and present != before:
            for one, pad in zip(self.hands, (*self._sorted(present), None, None)):
                one.pad = pad
        elif not loose:
            free = [i for i in present if all(one.pad != i for one in self.hands)]
            if free and any(one.pad is None for one in self.hands):
                free = self._sorted(free)
                for one in self.hands:
                    if one.pad is None and free:
                        one.pad = free.pop(0)

    def _sorted(self, pads: list[int]) -> list[int]:
        """По порядку игроков; order бывает небыстрым, поэтому спрашиваем его, только когда что-то сменилось."""
        order = [i for i in dict.fromkeys(self._order()) if i in pads]
        return order + [i for i in pads if i not in order]

    def read(self) -> list[int]:
        """Прочитать всех; у кого геймпад только что пропал — их номера."""
        return [one.n for one in self.hands if not one.read(self.xinput)]


# что звучит — (файл, громкость) — и как вздрагивает геймпад: (секунды, сила)
SOUNDS = {"brick": ("tank_brick", 0.7), "steel": ("tank_steel", 0.55), "armour": ("tank_armour", 0.9),
          "shield": ("tank_steel", 0.8), "clash": ("tank_steel", 0.6), "boom": ("tank_boom", 0.9),
          "lost": ("tank_lost", 1.0), "stun": ("tank_stun", 0.9), "gift": ("tank_gift", 0.8),
          "take": ("tank_take", 1.0), "join": ("tank_take", 0.9), "enter": ("tank_enter", 0.5),
          "go": ("tank_go", 0.9), "point": ("tank_point", 0.9), CLEAR: ("tank_clear", 1.0),
          OVER: ("tank_over", 1.0), WIN: ("tank_win", 1.0), END: ("tank_win", 1.0),
          "move": ("move", 1.0), "pause": ("tank_pause", 0.8), "resume": ("tank_pause", 0.8)}
SHAKES = {"lost": (0.5, 1.0), "stun": (0.3, 0.7), "shield": (0.1, 0.4), "take": (0.12, 0.5), "base": (0.3, 0.8)}
NAMES = ("tank_shot", "tank_shot2", "tank_base", "tank_fall",
         *dict.fromkeys(name for name, _gain in SOUNDS.values() if name != "move"))


def _sound_of(name: str, detail) -> tuple[str, float] | None:
    if name == "shot":
        return ("tank_shot", 0.75) if detail.who >= 0 else ("tank_shot2", 0.42)
    if name == "base":
        return ("tank_base", 1.0) if detail else ("tank_fall", 1.0)
    return SOUNDS.get(name)


def _whose(name: str, detail) -> list[int]:
    """Чьим геймпадам вздрогнуть: в чей танк попали, кто взял бонус; база — обоим."""
    if name == "base":
        return [0, 1]
    if name == "take":
        return [detail[1]]
    if name == "lost" or name in ("stun", "shield") and detail.who >= 0:
        return [detail.who]
    return []


def play(splash, xinput, live, best: int = 0, on_score: Callable[[int], None] = lambda n: None, level: int = 0,
         on_level: Callable[[int], None] = lambda n: None, on_end: Callable[[Game], None] = lambda game: None,
         order: Callable[[], Iterable[int | None]] | None = None, sound: Callable[..., None] | None = None,
         keyboard: Callable[[int], bool] | None = None, scene: TanksScene | None = None,
         clock: Callable[[], float] = time.monotonic) -> int | None:
    """Показать игру. live — picker.live. best — рекорд: сколько танков подбили за одну игру «Вместе», level — до какого
    уровня уже доходили (0…7).

    on_score(танков) зовётся после каждого боя «Вместе» и когда вышли посреди него, on_level(номер) — когда открылся
    новый уровень, on_end(игра) — после каждого боя: game.state — clear, over, win, а в дуэли end. order() — места XInput
    геймпадов по порядку игроков; без него — как подключены. sound(имя, громкость) — обычно Mixer.play; без него звуки
    по одному играет splash.play. None — вышли, CANCELLED — RESET."""
    scene = scene or TanksScene(Game(best), level)
    game = scene.game
    plain = getattr(splash, "play", lambda name: None)
    sound = sound or (lambda name, gain=1.0: plain(name))
    pads = Pads(xinput, order, keyboard or picker._keyboard, clock)
    state = {"shown": scene.hints, "level": scene.reached, "fire": [True, True], "start": [True, True], "held": set(),
             "told": 0, "mouse": None}
    mouse = getattr(splash, "mouse", None)
    page = {"kind": "scene", "scene": scene, "hints": scene.hints}

    def tell(cleared: bool) -> None:
        """Записать, сколько подбили, и открыть следующий уровень, если этот пройден."""
        if game.score != state["told"]:
            state["told"] = game.score
            on_score(game.score)
        if cleared and state["level"] <= game.level < len(LEVELS) - 1:
            state["level"] = scene.reached = game.level + 1
            on_level(state["level"])

    def happened(name: str, detail) -> None:
        heard = _sound_of(name, detail)
        if heard is not None:
            sound(*heard)
        shake = SHAKES.get(name)
        if shake is not None and xinput is not None:
            which = [pads.hands[n].pad for n in _whose(name, detail) if pads.hands[n].pad is not None]
            if which:
                xinput.vibrate(*shake, pads=which)
        if name in (CLEAR, OVER, WIN):
            tell(name == CLEAR)
        if name in (CLEAR, OVER, WIN, END):
            on_end(game)

    def tick(action: str | None, held: set[str]) -> bool:
        fighting = game.state in (STAGE, PLAY, POINT) and not game.paused
        pads.look(loose=game.state == MENU)
        for n in pads.read():
            scene.keys.append(("lost", n))
        for one in pads.hands:
            n = one.n
            scene.inputs[n] = one.way, one.fire
            scene.pads[n] = one.pad is not None
            if one.fire and not state["fire"][n] or one.start and not state["start"][n] and not fighting:
                scene.keys.append(("ok", n))
            elif one.start and not state["start"][n]:
                scene.keys.append(("pause",))
            state["fire"][n], state["start"][n] = one.fire, one.start
        at = mouse.at if mouse is not None and mouse.awake else None
        if at != state["mouse"]:
            state["mouse"] = at
            side = scene.card(*at) if at and game.state == MENU else 0
            if side:                                              # навели на карточку — выбрали её
                scene.keys.append(("side", side))
        if action == "ok" and "mouse" in held and not fighting:   # геймпады и клавиши уже прочитаны выше
            scene.keys.append(("ok", 0))
        if action == "back":
            if not fighting:
                return True
            scene.keys.append(("pause",))
        elif action in ("left", "right"):
            scene.keys.append(("side", 1 if action == "right" else -1))
        for name, step in (("up", 1), ("down", -1)):
            if name in held and name not in state["held"]:
                scene.keys.append(("up", step))
        state["held"] = set(held)
        while scene.events:
            happened(*scene.events.popleft())
        if scene.hints is not state["shown"]:
            state["shown"] = scene.hints
            splash.update_page({**page, "hints": state["shown"]}, "")
        return False

    log.info("Мини-игра «%s», рекорд %d, уровень %d", TITLE, best, scene.reached + 1)
    result = live(splash, xinput, page, tick)
    if game.mode == TEAM and game.state != MENU:          # закрыли посреди боя: подбитое засчитано, победа — тоже
        tell(game.over_in is not None and game.why == "clear")
    return result
