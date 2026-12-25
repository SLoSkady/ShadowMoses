"""Мини-игра «Змейка»: вторая тайная игра в «Бонусе». Змейка в повязке собирает пайки на складе, а склад стерегут.

Часовые видят только голову: хвост они принимают за кабель. Попалась им на глаза, врезалась в стену, в ящик или
в саму себя — минус треть здоровья; каждый восьмой паёк её возвращает. Под коробкой змейку не замечают.
По рации говорит Ди (spirit.py).

Game — правила без картинки (их проверяют тесты), SnakeScene — картинка, play() — кнопки, звуки и вибрация.
Места на поле считаем в клетках: (0, 0) — середина левой верхней клетки.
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
from .spirit import HAPPY, NAME, SLY, WIDE, SpiritScene, wrap

log = logging.getLogger(__name__)

TITLE = "Змейка"
COLS, ROWS = 24, 14
UP, DOWN, LEFT, RIGHT = (0, -1), (0, 1), (-1, 0), (1, 0)
WAYS = {"up": UP, "down": DOWN, "left": LEFT, "right": RIGHT}
# склады — ящики: (столбец, строка, ширина, высота). Нижние строки свободны: оттуда змейка стартует
ROOMS = (
    ((5, 3, 3, 2), (16, 3, 3, 2), (11, 6, 2, 2), (5, 9, 3, 2), (16, 9, 3, 2)),
    ((4, 4, 7, 1), (13, 4, 7, 1), (4, 9, 7, 1), (13, 9, 7, 1)),
    ((3, 3, 1, 5), (20, 3, 1, 5), (8, 4, 3, 1), (13, 4, 3, 1), (10, 8, 4, 2)),
    ((6, 2, 1, 4), (17, 2, 1, 4), (10, 4, 4, 1), (6, 8, 1, 3), (17, 8, 1, 3), (10, 9, 4, 1)),
)
START = ((5, 12), (4, 12), (3, 12), (2, 12))   # голова первая, ползёт вправо
SLOW, FASTER, FAST = 6.0, 0.09, 10.4           # клеток в секунду: сначала, прибавка за паёк, предел
GRACE = 0.18               # упёрлась — столько секунд ещё можно успеть повернуть
PATIENCE = 0.34            # нажатый поворот ждёт удобного места столько секунд
LIVES = 3
HEAL = 8                   # каждый восьмой паёк возвращает треть здоровья
SAFE = 2.2                 # после промаха столько секунд не страшно ничего
GUARDS_AT = (3, 9, 18, 30)  # после стольких пайков приходит ещё один часовой
GUARD_SPEED = 1.25
PAUSE = 1.15               # на краю маршрута стоит и разворачивается
SEE, HALF = 4.6, 30.0      # видит на столько клеток и столько градусов в каждую сторону
NOTICE = 0.45              # голову надо видеть столько секунд, чтобы заметить
ARRIVE, LEAVE = 1.2, 0.7   # часовой появляется, уходит
RELIEF = 4.0               # на смену ушедшему придёт другой через столько
HIDE = 8.0                 # под коробкой
CRATE_FIRST, CRATE_EVERY, CRATE_STAYS = 5.0, 17.0, 12.0
READY, PLAY, OVER = "ready", "play", "over"
RANKS = ((0, "Дождевой червь"), (5, "Ужик"), (12, "Полоз"), (20, "Кобра"), (35, "Удав"), (50, "Большой змей"),
         (80, "Живая легенда"))
COBRA, BIG = 20, 50        # за столько пайков — награды


def rank(score: int) -> str:
    """Позывной по числу собранных пайков."""
    return [name for need, name in RANKS if score >= need][-1]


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

    @property
    def place(self) -> tuple[float, float]:
        i = min(len(self.route) - 2, int(self.at))
        (x0, y0), (x1, y1), k = self.route[i], self.route[i + 1], self.at - i
        return x0 + (x1 - x0) * k, y0 + (y1 - y0) * k

    def heading(self) -> float:
        (x0, y0), (x1, y1) = self.route[0], self.route[-1]
        return math.degrees(math.atan2((y1 - y0) * self.way, (x1 - x0) * self.way)) % 360


class Game:
    """Правила. step() — шаг времени, turn() — повернуть голову."""

    def __init__(self, best: int = 0, rng: random.Random | None = None):
        self.best = int(best)
        self._rng = rng or random.Random()
        self.room = len(ROOMS) - 1
        self.state = READY
        # для звуков, вибрации и рации: eat, heal, hide, alert, crash, over, guard (первый часовой), crate (первая коробка)
        self.events: deque[str] = deque()
        self._reset()

    def _reset(self) -> None:
        self.room = (self.room + 1) % len(ROOMS)      # каждый раз другой склад
        self.blocks = {(x + i, y + j) for x, y, w, h in ROOMS[self.room] for i in range(w) for j in range(h)}
        self.body: deque[tuple[int, int]] = deque(START)
        self.tail_from = START[-1]                    # откуда уходит кончик хвоста
        self.way = RIGHT
        self.progress = 1.0                           # голова на пути в свою клетку: 0 — только вышла, 1 — на месте
        self.score = 0
        self.lives = LIVES
        self.time = 0.0
        self.since = 0.0                              # сколько длится нынешнее состояние
        self.safe = 0.0
        self.hidden = 0.0
        self.record = False
        self.guards: list[Guard] = []
        self.ration: tuple[int, int] | None = None
        self.crate: tuple[int, int] | None = None
        self.crate_left = 0.0
        self._crate_at = 0.0
        self._guard_at = 0.0
        self._told: set[str] = set()
        self._turns: deque[tuple[tuple[int, int], float]] = deque()
        self._grow = 0
        self._stuck = 0.0
        self._arrived = True
        self._tail = set(START[1:])

    def start(self) -> None:
        if self.state == OVER:
            self._reset()
        self.state, self.since = PLAY, 0.0
        self.ration = self._free_cell()

    def _finish(self) -> None:
        self.state, self.since = OVER, 0.0
        self.record = self.score > self.best
        self.best = max(self.best, self.score)
        self.events.append("over")

    # --- змейка -----------------------------------------------------------------

    def turn(self, way: tuple[int, int]) -> None:
        """Нажали стрелку. Повороты ждут своей клетки по очереди: быстрый разворот в два нажатия не теряется."""
        last = self._turns[-1][0] if self._turns else self.way
        if self.state == PLAY and way[0] * last[0] + way[1] * last[1] == 0 and len(self._turns) < 3:  # только вбок
            self._turns.append((way, self.time))

    @property
    def speed(self) -> float:
        return min(FAST, SLOW + FASTER * self.score) * min(1.0, 0.4 + self.since / 1.5)

    @property
    def head(self) -> tuple[float, float]:
        (x0, y0), (x1, y1), k = self.body[1], self.body[0], min(1.0, self.progress)
        return x0 + (x1 - x0) * k, y0 + (y1 - y0) * k

    def trace(self) -> list[tuple[float, float]]:
        """Вся змейка от головы до кончика хвоста."""
        (x0, y0), (x1, y1), k = self.tail_from, self.body[-1], min(1.0, self.progress)
        return [self.head, *list(self.body)[1:], (x0 + (x1 - x0) * k, y0 + (y1 - y0) * k)]

    def free(self, cell: tuple[int, int]) -> bool:
        """Можно ли сюда ползти. Кончик хвоста не мешает: пока голова доползёт, его там уже не будет."""
        if not (0 <= cell[0] < COLS and 0 <= cell[1] < ROWS) or cell in self.blocks:
            return False
        return cell not in self._tail or (cell == self.body[-1] and not self._grow)

    def step(self, dt: float) -> None:
        self.since += dt
        if self.state != PLAY:
            return
        self.time += dt
        self.safe = max(0.0, self.safe - dt)
        self.hidden = max(0.0, self.hidden - dt)
        self._crawl(dt)
        if self.state == PLAY:
            self._watch(dt)
        if self.state == PLAY:
            self._supply(dt)

    def _crawl(self, dt: float) -> None:
        self.progress += self.speed * dt
        if not self._arrived and self.progress >= 0.55:
            self._arrived = True
            self._take()
        while self.progress >= 1.0:
            way = self._next_way()
            cell = (self.body[0][0] + way[0], self.body[0][1] + way[1])
            if not self.free(cell):
                self.progress = 1.0
                self._stuck += dt
                if self._stuck >= GRACE:
                    self._crash()
                return
            self._stuck = 0.0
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

    def _crash(self) -> None:
        """Врезалась: минус здоровье, и поворачивает сама — туда, где просторнее. Некуда — конец."""
        if self.safe <= 0:
            self._hurt("crash")
            if self.state != PLAY:
                return
        x, y = self.body[0]
        sides = [w for w in WAYS.values() if w[0] * self.way[0] + w[1] * self.way[1] == 0 and self.free((x + w[0], y + w[1]))]
        if not sides:
            self._finish()
            return
        self._turns.clear()
        self._turns.append((max(sides, key=self._room_ahead), self.time))
        self._stuck = 0.0

    def _room_ahead(self, way: tuple[int, int]) -> int:
        x, y, steps = *self.body[0], 0
        while self.free((x + way[0], y + way[1])):
            x, y, steps = x + way[0], y + way[1], steps + 1
        return steps

    def _hurt(self, event: str) -> None:
        self.lives -= 1
        self.safe = SAFE
        for guard in self.guards:
            guard.notice = 0.0
        self.events.append(event)
        if self.lives <= 0:
            self._finish()

    def _take(self) -> None:
        """Голова доползла до своей клетки: что там лежит?"""
        if self.body[0] == self.ration:
            self.score += 1
            self._grow += 1
            self.events.append("eat")
            if self.score % HEAL == 0 and self.lives < LIVES:
                self.lives += 1
                self.events.append("heal")
            self.ration = None
            self.ration = self._free_cell()
        if self.body[0] == self.crate:
            self.crate, self.hidden = None, HIDE
            self._crate_at = self.time + HIDE + CRATE_EVERY
            self.events.append("hide")

    # --- часовые ------------------------------------------------------------------

    def _watch(self, dt: float) -> None:
        x, y = self.head
        for guard in self.guards:
            self._patrol(guard, dt)
            if guard.gone is not None or guard.age < ARRIVE:
                continue
            seen = self.sees(guard, x, y)
            guard.curious = seen and self.hidden > 0
            if not seen or self.hidden > 0 or self.safe > 0:
                guard.notice = max(0.0, guard.notice - dt / 0.5)
                continue
            gx, gy = guard.place
            guard.notice = 1.0 if math.hypot(x - gx, y - gy) < 0.8 else guard.notice + dt / NOTICE
            if guard.notice >= 1.0:  # тревога: этот уходит с доклада, через несколько секунд придёт другой
                guard.gone = 0.0
                self._guard_at = self.time + RELIEF
                self._hurt("alert")
                guard.notice = 1.0
                if self.state != PLAY:
                    return
        self.guards = [guard for guard in self.guards if guard.gone is None or guard.gone < LEAVE]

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

    def sees(self, guard: Guard, x: float, y: float) -> bool:
        gx, gy = guard.place
        far = math.hypot(x - gx, y - gy)
        if far > SEE:
            return False
        if far > 0.6:
            aside = (math.degrees(math.atan2(y - gy, x - gx)) - guard.look + 180) % 360 - 180
            if abs(aside) > HALF:
                return False
        return far - 0.3 <= self.ray(gx, gy, math.atan2(y - gy, x - gx), far)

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
        """Новый часовой: подальше от головы, на свободной прямой, и сразу на змейку не смотрит."""
        hx, hy = self.head
        taken = {cell for guard in self.guards for cell in guard.route}
        for _ in range(120):
            x, y = self._rng.randrange(COLS), self._rng.randrange(ROWS)
            dx, dy = self._rng.choice((RIGHT, DOWN))
            route: list[tuple[int, int]] = []
            while len(route) < 9 and 0 <= x < COLS and 0 <= y < ROWS and (x, y) not in self.blocks | taken | self._tail:
                route.append((x, y))
                x, y = x + dx, y + dy
            if len(route) < 5 or min(math.hypot(cx - hx, cy - hy) for cx, cy in route) < 4.5:
                continue
            guard = Guard(route)
            guard.look = guard.heading()
            if not self.sees(guard, hx, hy):
                return guard
        return None

    # --- что лежит на складе ----------------------------------------------------------

    def _supply(self, dt: float) -> None:
        on_duty = sum(guard.gone is None for guard in self.guards)
        if on_duty < sum(self.score >= need for need in GUARDS_AT) and self.time >= self._guard_at:
            self._guard_at = self.time + 0.5
            guard = self._new_guard()
            if guard is not None:
                self.guards.append(guard)
                if self._tell("guard"):
                    self._crate_at = self.time + CRATE_FIRST
        if self.crate is not None:
            self.crate_left -= dt
            if self.crate_left <= 0:
                self.crate, self._crate_at = None, self.time + CRATE_EVERY
        elif "guard" in self._told and self.hidden <= 0 and self.time >= self._crate_at:
            self.crate, self.crate_left = self._free_cell(), CRATE_STAYS
            self._tell("crate")

    def _tell(self, event: str) -> bool:
        """Событие, о котором Ди говорит только один раз за игру."""
        if event in self._told:
            return False
        self._told.add(event)
        self.events.append(event)
        return True

    def _free_cell(self) -> tuple[int, int] | None:
        """Свободная клетка: не под носом, не в тупике, поначалу — и не у самой стены."""
        busy = self.blocks | set(self.body) | {self.ration, self.crate}
        edge = 1 if self.score < 10 else 0
        cells = [(x, y) for x in range(edge, COLS - edge) for y in range(edge, ROWS - edge) if (x, y) not in busy]
        hx, hy = self.body[0]
        good = [(x, y) for x, y in cells if abs(x - hx) + abs(y - hy) >= 4
                and sum(self.free((x + dx, y + dy)) for dx, dy in WAYS.values()) >= 3]
        return self._rng.choice(good or cells) if good or cells else None


# --- картинка -------------------------------------------------------------------

LIGHT = ("Bahnschrift Light SemiCondensed", "Bahnschrift", "Segoe UI Light", "Segoe UI")
SEMILIGHT = ("Bahnschrift SemiLight SemiCondensed", "Bahnschrift", "Segoe UI Semilight", "Segoe UI")
TEXT, SOFT, HINT = (240, 246, 255), (200, 215, 240), (150, 172, 214)
MINT, WARM, RED, PALE = (112, 240, 200), (255, 208, 96), (255, 92, 74), (150, 236, 255)
SKIN, SKIN_EDGE, SKIN_LIGHT, SKIN_DARK = (84, 178, 104), (14, 48, 40), (176, 236, 160), (36, 112, 74)
CLOTH, CLOTH_EDGE = (62, 80, 120), (18, 26, 46)
UNIFORM, HELMET, HELMET_LIGHT, GUN = (122, 58, 56), (232, 116, 88), (255, 190, 160), (26, 30, 40)
CARD, CARD_DARK, CARD_EDGE, TAPE = (206, 158, 102), (150, 106, 62), (74, 50, 28), (244, 226, 188)
FLOOR_BACK, LINE = (5, 21, 27), (92, 214, 190)
SHADE, SHADE_K = (2, 8, 12), 0.66        # темнота на поле, пока говорит рация
BOARD_X, FIELD_X, FIELD_Y, CELL, MARGIN = 80.0, 392.0, 100.0, 34.0, 48.0
FREQUENCY = "140.85"
HINTS_START = [("выйти", "circle"), ("начать", "cross")]
HINTS_PLAY = [("выйти", "circle"), ("повернуть", "dpad")]
HINTS_AGAIN = [("выйти", "circle"), ("ещё раз", "cross")]
CPS, HOLD = 32.0, 1.5      # рация: букв в секунду, пауза между фразами
NOTE = 3.2                 # подсказка Ди под полем
TAPER, TAIL = 2.4, 30      # на стольких последних клетках хвост сужается; из стольких кружков он нарисован
ROUND = 0.5                # повороты скруглены на столько клеток в обе стороны
SCREAM = ("Снейк?", "Снейк?!", "СНЕЕЕЙК!")
NOTES = {"guard": ("Часовой! Голову ему не показывай.",), "crate": ("Коробка! Забирайся, в ней тебя не заметят.",),
         "alert": ("Тебя заметили! Уползай!", "Он тебя видел! Прячься!", "Тревога! Не стой на месте!"),
         "crash": ("Ай! Смотри, куда ползёшь.", "Стена крепче, чем кажется."),
         "heal": ("Подкрепился — и как новенький.", "Паёк пошёл на пользу!"),
         "hide": ("Замри… Хотя нет, ползи. Ты просто коробка.",), "record": ("Это новый рекорд! Не останавливайся.",),
         COBRA: ("Двадцать! Теперь твой позывной — Кобра.",), BIG: ("Пятьдесят… Большой змей. Легенды не врали.",)}


def briefing(best: int) -> list[str]:
    """Что Ди говорит по рации перед операцией."""
    if best:
        return [f"Снейк, ты снова в строю! Твой рекорд — {best}. Сможешь больше?",
                "Напоминаю: голову часовым не показывай, а коробка — лучший друг."]
    return ["Снейк, это Ди. Слышно меня?", "На складе лежат пайки. Собери, сколько сможешь.",
            "Часовые замечают только голову: хвост они принимают за кабель.",
            "Увидишь коробку — забирайся. Удачи, Снейк."]


class SnakeScene:
    """Рисует игру и двигает её: шаг времени — вместе с кадром, поэтому движение ровное."""

    failed = False
    # неподвижное нарисовано один раз и общее для всех открытий: поле, оно же в темноте, рация → (для чего, картинка)
    _plates: dict[str, tuple[object, gdip.Image]] = {}

    def __init__(self, game: Game):
        self.game = game
        self.presses: deque[tuple[int, int]] = deque()
        self.lines = briefing(game.best)
        self.spoken = 0                    # сколько фраз уже началось — по этому числу звучит голос Ди
        self.note, self._note_at = "", -99.0
        self._line_at = 0.0
        self._t = 0.0
        self._angle = 0.0
        self._flash = 0.0
        self._pop = 0.0
        self._bits: list[list] = []
        self._di = SpiritScene()
        self._wrapped: dict = {}

    def say(self, text: str) -> None:
        self.note, self._note_at = text, self._t

    def place(self, width: int, s: float) -> tuple[float, float, float]:
        """Левый верхний угол поля и сторона клетки, в точках экрана."""
        room = width / s - FIELD_X - MARGIN
        cell = min(CELL, room / COLS)
        return (FIELD_X + (room - cell * COLS) / 2) * s, (FIELD_Y + (CELL - cell) * ROWS / 2) * s, cell * s

    def live(self, g, width: int, height: int, s: float, now: float, dt: float, alpha: float) -> None:
        game = self.game
        self._t += dt
        while self.presses:
            game.turn(self.presses.popleft())
        score, lives = game.score, game.lives
        game.step(min(dt, 0.05))
        self._flash = 1.0 if game.lives < lives else max(0.0, self._flash - dt * 1.9)
        self._pop = max(0.0, self._pop - dt * 5)
        fx, fy, c = self.place(width, s)
        if game.score > score:
            self._pop = 1.0
            self._burst(*game.head, WARM)
        shake = self._flash ** 2 * 7 * s
        fx, fy = fx + math.sin(now * 91) * shake, fy + math.cos(now * 78) * shake * 0.7
        a = lambda rgb, k=1.0: argb(round(255 * max(0.0, min(1.0, k * alpha))), *rgb)  # noqa: E731
        radio = self._radio_in()
        dark = radio >= 1.0       # под рацией темно; рисовать сразу тёмными красками вдвое быстрее, чем темнить сверху
        below = (lambda rgb, k=1.0: a(_dark(rgb), k)) if dark else a
        self._field(g, fx, fy, c, s, alpha, dark)
        self._things(g, fx, fy, c, now, below)
        for guard in game.guards:
            self._cone(g, fx, fy, c, guard, below)
        self._snake(g, fx, fy, c, now, dt, below)
        for guard in game.guards:
            self._guard(g, fx, fy, c, guard, below)
        self._sweep(g, fx, fy, c, s, now, below)
        self._board(g, width, s, now, a)
        if game.state == PLAY:
            self._caption(g, fx, fy, c, s, a, alpha)
        elif radio > 0:
            self._radio(g, fx, fy, c, s, now, a, alpha, radio)

    def _radio_in(self) -> float:
        """Насколько уже проступила рация: 0 — её нет, 1 — видна целиком."""
        if self.game.state == PLAY:
            return 0.0
        return min(1.0, max(0.0, self.game.since - 0.35 if self.game.state == OVER else self._t) / 0.25)

    def _ready(self, name: str, key: tuple, width: int, height: int, paint: Callable) -> gdip.Image:
        """Готовая картинка; для другого экрана или склада рисуем её заново."""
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

    def _field(self, g, fx, fy, c, s, alpha, dark: bool) -> None:
        room, pad = self.game.room, round(14 * s)

        def paint(pg) -> None:
            _floor(pg, pad, c, s, ROOMS[room])
            if dark:
                pg.rounded(pad, pad, c * COLS, c * ROWS, 10 * s, fill=argb(round(255 * SHADE_K), *SHADE))

        plate = self._ready("поле в темноте" if dark else "поле", (round(c, 2), round(s, 3), room),
                            round(c * COLS) + 2 * pad, round(c * ROWS) + 2 * pad, paint)
        g.blit(plate, round(fx) - pad, round(fy) - pad, alpha)

    @staticmethod
    def _sweep(g, fx, fy, c, s, now, a) -> None:
        """Луч радара проходит по полю слева направо."""
        w, h, wide = c * COLS, c * ROWS, round(76 * s)
        at = (now * 0.16 % 1.4) * w - wide
        if 0 <= at < w - wide:
            g.gradient_rect(round(fx + at), round(fy + 2 * s), wide, round(h - 4 * s), a(LINE, 0.0), a(LINE, 0.15))

    def _things(self, g, fx, fy, c, now, a) -> None:
        game, k = self.game, c / CELL
        for x, y, vx, vy, age, life, colour in self._bits:
            g.ellipse(a(colour, 1 - age / life), fx + (x + 0.5) * c, fy + (y + 0.5) * c, 2.6 * k)
        if game.ration is not None and game.state != READY:
            x, y = fx + (game.ration[0] + 0.5) * c, fy + (game.ration[1] + 0.5) * c + math.sin(now * 3.2) * 1.6 * k
            g.glow(a(WARM, 0.40 + 0.12 * math.sin(now * 5)), x, y, 25 * k)
            _ration(g, x, y, k, a)
        if game.crate is not None:
            x, y = fx + (game.crate[0] + 0.5) * c, fy + (game.crate[1] + 0.5) * c
            if game.crate_left > 3 or math.sin(now * 16) > -0.4:
                g.glow(a(TAPE, 0.42 + 0.14 * math.sin(now * 6)), x, y, 27 * k)
                with g.at(x, y, k * 0.82, turn=math.sin(now * 2.2) * 5):
                    _carton(g, a, eyes=False)

    def _burst(self, x: float, y: float, colour) -> None:
        rng = random.Random(self.game.score * 31 + self.game.lives)
        for _ in range(12):
            turn, way = rng.uniform(0, math.tau), rng.uniform(1.2, 4.2)
            self._bits.append([x, y, math.cos(turn) * way, math.sin(turn) * way, 0.0, rng.uniform(0.25, 0.55), colour])
        del self._bits[:-60]

    def _fly(self, dt: float) -> None:
        for bit in self._bits:
            bit[0] += bit[2] * dt
            bit[1] += bit[3] * dt
            bit[4] += dt
        self._bits = [bit for bit in self._bits if bit[4] < bit[5]]

    # --- змейка -------------------------------------------------------------------

    def _snake(self, g, fx, fy, c, now, dt, a) -> None:
        game, k = self.game, c / CELL
        self._fly(dt)
        cells = game.trace()
        spots = [(fx + (x + 0.5) * c, fy + (y + 0.5) * c) for x, y in cells]
        blink = game.safe > 0 and game.state == PLAY and math.sin(now * 32) < -0.1
        ink = (lambda rgb: a(tuple(round(v * 0.38 + f * 0.62) for v, f in zip(rgb, FLOOR_BACK)))) if blink else a
        path = _Path(spots, min(1.0, game.progress), c)
        tail = [path.at(path.long - TAPER * (1 - i / TAIL)) for i in range(TAIL + 1)]
        trunk = path.line(path.long - TAPER)
        for colour, more in ((SKIN_EDGE, 2.5), (SKIN, 0.0)):
            for i, (x, y) in enumerate(tail):                                    # хвост плавно сходит на нет
                g.ellipse(ink(colour), x, y, (9.0 * (1 - (i / TAIL) ** 1.25) + 1.0 + more) * k)
            g.curve(trunk, ink(colour), (20 + 2 * more) * k, tension=0)
        for i in range(int((path.long - 1.9) * 2)):                              # узор едет вместе со змейкой
            x, y = path.at(0.9 + i * 0.5)
            g.ellipse(ink(SKIN_DARK if i % 2 else SKIN_LIGHT), x, y, (4.6 if i % 2 else 2.0) * k)
        goal = math.degrees(math.atan2(game.way[1], game.way[0]))
        self._angle += ((goal - self._angle + 180) % 360 - 180) * (1 - math.exp(-22 * dt))
        with g.at(*spots[0], k, turn=self._angle):
            if game.hidden > 0:
                if game.hidden > 2 or math.sin(now * 18) > -0.5:
                    with g.at(0, 0, 1.12, turn=math.sin(now * 9) * 4):
                        _carton(g, a, eyes=True)
                    return
            _head(g, ink, now)

    # --- часовые ------------------------------------------------------------------

    def _cone(self, g, fx, fy, c, guard: Guard, a) -> None:
        """Что видит часовой: ящики заслоняют. Чем ближе к тревоге, тем краснее."""
        power = min(1.0, guard.age / ARRIVE) * (1 - (guard.gone or 0.0) / LEAVE)
        if power <= 0.02:
            return
        if self.game.hidden > 0:
            power *= 0.45
        x, y = guard.place
        px, py, rays = fx + (x + 0.5) * c, fy + (y + 0.5) * c, 18
        angles = [math.radians(guard.look - HALF + 2 * HALF * i / rays) for i in range(rays + 1)]
        far = [self.game.ray(x, y, angle) for angle in angles]
        hot = min(1.0, guard.notice * 1.4)
        colour = tuple(round(p + (q - p) * hot) for p, q in zip(PALE, RED))
        for part, light in ((1.0, 0.15), (0.72, 0.10), (0.42, 0.12)):  # к часовому — ярче
            g.polygon([(px, py)] + [(px + math.cos(angle) * way * part * c, py + math.sin(angle) * way * part * c)
                                    for angle, way in zip(angles, far)], fill=a(colour, light * power * (1 + hot)))
        edge = [(px + math.cos(angle) * way * c, py + math.sin(angle) * way * c) for angle, way in zip(angles, far)]
        g.curve(edge, a(colour, 0.45 * power), 1.6 * c / CELL, tension=0)

    def _guard(self, g, fx, fy, c, guard: Guard, a) -> None:
        power = min(1.0, guard.age / ARRIVE) * (1 - (guard.gone or 0.0) / LEAVE)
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
        if guard.gone is not None or guard.notice > 0.3:
            box.exclaim(g, px, py - 17 * k, 0.72 * k, a(box.ALARM, power if guard.gone is not None else guard.notice))
        elif guard.curious:
            g.text("?", g.font(SEMILIGHT, 34 * k), a(WARM, power), px - 30 * k, py - 52 * k, 60 * k, 40 * k, gdip.ALIGN_CENTER)

    # --- табло ----------------------------------------------------------------------

    def _board(self, g, width, s, now, a) -> None:
        game = self.game
        x, w = BOARD_X * s, 306 * s
        g.text(TITLE, g.font(LIGHT, 30 * s), a(SOFT, 0.7), x, 150 * s, w, 50 * s)
        if game.state == READY:
            g.text("Тихая операция", g.font(LIGHT, 44 * s), a(TEXT), x, 212 * s, w + 6 * s, 70 * s)
            for i, line in enumerate(("Собирайте пайки и не", "попадайтесь на глаза.", "Стрелка — поворот.")):
                g.text(line, g.font(LIGHT, 23 * s), a(SOFT, 0.92), x, (302 + i * 36 + (i == 2) * 10) * s, w + 6 * s, 38 * s)
            if game.best:
                g.text(f"Рекорд: {game.best}", g.font(LIGHT, 28 * s), a(WARM, 0.95), x, 440 * s, w, 44 * s)
            return
        text = str(game.score)
        font = g.font(SEMILIGHT, (104 + 9 * self._pop) * s)
        g.text(text, font, a(TEXT), x - 6 * s, 196 * s, w, 130 * s)
        g.text(_rations(game.score), g.font(LIGHT, 28 * s), a(SOFT, 0.8),
               x + g.measure(text, g.font(SEMILIGHT, 104 * s)) - 14 * s, 253 * s, 150 * s, 46 * s)
        if game.state == OVER:
            k = min(1.0, max(0.0, game.since - 0.3) / 0.5)
            g.text("Позывной", g.font(LIGHT, 24 * s), a(SOFT, 0.75 * k), x, 350 * s, w, 36 * s)
            g.text(rank(game.score), g.font(LIGHT, 40 * s), a(MINT, k), x, 378 * s, w + 20 * s, 56 * s)
            g.text("Новый рекорд!" if game.record else f"Рекорд: {game.best}", g.font(LIGHT, 28 * s), a(WARM, k),
                   x, 440 * s, w, 44 * s)
            return
        low = game.lives == 1
        g.text("LIFE", g.font(SEMILIGHT, 24 * s), a(RED if low else MINT, 0.95), x, 340 * s, 90 * s, 34 * s)
        for i in range(LIVES):
            left = x + i * 82 * s
            bar = [(left + 8 * s, 380 * s), (left + 82 * s, 380 * s), (left + 74 * s, 396 * s), (left, 396 * s)]
            on = i < game.lives and not (low and math.sin(now * 9) < -0.3)
            g.polygon(bar, fill=a(RED if low else MINT, 0.92 if on else 0.13))
        if game.hidden > 0:
            g.text("Под коробкой", g.font(LIGHT, 28 * s), a(TAPE), x, 418 * s, w, 44 * s)
            g.rounded(x, 466 * s, 238 * s, 7 * s, 3.5 * s, fill=a(TAPE, 0.2))
            g.rounded(x, 466 * s, max(7.0, 238 * game.hidden / HIDE) * s, 7 * s, 3.5 * s, fill=a(TAPE, 0.95))
        elif any(guard.gone is not None for guard in game.guards) or game.safe > SAFE - 1.4 and self._flash > 0:
            g.text("ТРЕВОГА", g.font(SEMILIGHT, 34 * s), a(RED, 0.65 + 0.35 * math.sin(now * 20)), x, 416 * s, w, 48 * s)
        elif game.guards:
            count = len(game.guards)
            g.text(f"Часовых: {count}", g.font(LIGHT, 28 * s), a(TEXT, 0.85), x, 418 * s, w, 44 * s)

    # --- рация ----------------------------------------------------------------------

    def _caption(self, g, fx, fy, c, s, a, alpha) -> None:
        """Подсказка Ди под полем."""
        t = self._t - self._note_at
        if not self.note or t > NOTE:
            return
        k = min(1.0, t / 0.2, (NOTE - t) / 0.4)
        y = fy + c * ROWS + 30 * s
        self._di.portrait(g, fx + 18 * s, y, 0.19 * s, self._t, alpha * k)
        g.text(self.note[:int(t * CPS * 1.6) + 1], g.font(LIGHT, 25 * s), a(TEXT, k),
               fx + 44 * s, y - 20 * s, c * COLS - 50 * s, 40 * s)

    def _radio(self, g, fx, fy, c, s, now, a, alpha, k: float) -> None:
        """Рация посреди поля: перед операцией — напутствие, после — известно что. k — насколько проступила."""
        over = self.game.state == OVER
        since = self.game.since if over else self._t
        fw, fh = c * COLS, c * ROWS
        faded = lambda rgb, part=1.0: a(rgb, part * k)  # noqa: E731
        if k < 1:                                               # потом темнота — уже в красках самого поля
            g.rounded(fx, fy, fw, fh, 10 * s, fill=faded(SHADE, SHADE_K))
        w, h, pad = min(fw - 24 * s, 640 * s), 306 * s, round(4 * s)
        x, y = round(fx + (fw - w) / 2), round(fy + (fh - h) / 2)
        panel = self._ready("рация", (round(w), round(s, 3)), round(w) + 2 * pad, round(h) + 2 * pad,
                            lambda pg: _panel(pg, pad, w, h, s))
        g.blit(panel, x - pad, y - pad, alpha * k)
        t = since - 0.7
        talk = self._speech(t) if not over else None
        loud = talk is not None and talk[2] or over and t > 0 and (t % 0.85) < 0.55 and t < 2.7
        px, pw, ph = x + 20 * s, 140 * s, 156 * s
        mood = WIDE if over else SLY if len(self.lines) == 2 else HAPPY if self.spoken in (0, len(self.lines)) else WIDE
        self._di.portrait(g, px + pw / 2, y + 100 * s, 0.56 * s, self._t, alpha * k, mood)
        self._who(g, x + w - 20 * s - pw, y + 20 * s, pw, ph, s, now, faded, lost=over)
        cx = x + w / 2
        g.text("ЧАСТОТА", g.font(SEMILIGHT, 17 * s), faded(MINT, 0.6), cx - 100 * s, y + 24 * s, 200 * s, 26 * s, gdip.ALIGN_CENTER)
        g.text(FREQUENCY, g.font(SEMILIGHT, 62 * s), faded(MINT), cx - 130 * s, y + 42 * s, 260 * s, 80 * s, gdip.ALIGN_CENTER)
        for i in range(11):                                     # голос: столбики громкости
            size = 5 + (22 * abs(math.sin(now * (7 + i * 1.7) + i * i)) * (1 - abs(i - 5) / 7) if loud else 0)
            g.rounded(cx + (i - 5) * 15 * s - 4 * s, y + (146 - size) * s, 8 * s, 2 * size * s, 4 * s,
                      fill=faded(MINT, 0.9 if loud else 0.35))
        if over:
            self._scream(g, cx, y + 196 * s, w, s, now, t, faded)
            return
        if talk is None:
            return
        g.text(NAME, g.font(SEMILIGHT, 21 * s), faded(WARM), x + 24 * s, y + 188 * s, 100 * s, 30 * s)
        left = talk[1]
        for i, (line, _wide) in enumerate(self._lines_of(g, talk[0], 27 * s, w - 52 * s)):
            if left > 0:
                g.text(line[:left], g.font(LIGHT, 27 * s), faded(TEXT), x + 24 * s, y + (216 + i * 36) * s, w - 20 * s, 40 * s)
            left -= len(line) + 1

    def _speech(self, t: float) -> tuple[str, int, bool] | None:
        """Какая фраза сейчас, сколько её букв видно и звучит ли голос."""
        for i, line in enumerate(self.lines):
            if t < 0:
                return None
            long = len(line) / CPS
            if t < long + HOLD or i == len(self.lines) - 1:
                self.spoken = max(self.spoken, i + 1)
                return line, int(t * CPS), t < long
            t -= long + HOLD
        return None

    def _lines_of(self, g, text: str, size: float, width: float) -> list[tuple[str, float]]:
        key = (text, round(size, 1), round(width))
        if key not in self._wrapped:
            font = g.font(LIGHT, size)
            self._wrapped[key] = wrap(text, lambda part: g.measure(part, font), width)
        return self._wrapped[key]

    @staticmethod
    def _scream(g, cx, y, w, s, now, t, faded) -> None:
        """«Снейк? Снейк?! СНЕЕЕЙК!» — по слову, каждое громче."""
        sizes, gap = (32 * s, 38 * s, 54 * s), 18 * s
        wide = [g.measure(word, g.font(SEMILIGHT, size)) for word, size in zip(SCREAM, sizes)]
        x = cx - (sum(wide) + gap * 2) / 2
        for i, (word, size, long) in enumerate(zip(SCREAM, sizes, wide)):
            k = min(1.0, max(0.0, t - i * 0.85) / 0.08)
            if k > 0:
                jolt = math.sin(now * 70) * 3 * s * max(0.0, 1 - (t - i * 0.85) / 0.7) * (i + 1) / 3
                g.text(word, g.font(SEMILIGHT, size), faded(RED if i == 2 else TEXT, k), x + jolt, y, long + 30 * s, 84 * s)
            x += long + gap

    @staticmethod
    def _who(g, x, y, w, h, s, now, a, lost: bool) -> None:
        """Портрет справа: сама змейка, а когда связь пропала — помехи."""
        if not lost:
            with g.at(x + w / 2, y + h / 2, s):
                _portrait(g, a, now)
            return
        rng = random.Random(int(now * 18))
        for _ in range(26):
            top = y + rng.uniform(6, 150) * s
            left = x + rng.uniform(4, 90) * s
            right = min(x + w - 4 * s, left + rng.uniform(8, 80) * s)
            g.line(a(MINT, rng.uniform(0.08, 0.5)), left, top, right, top, rng.uniform(1, 4) * s)
        g.text("НЕТ СВЯЗИ", g.font(SEMILIGHT, 22 * s), a(RED, 0.95), x, y + h / 2 - 20 * s, w, 40 * s, gdip.ALIGN_CENTER)


def _dark(rgb: tuple) -> tuple:
    """Краска, какой она видна сквозь темноту под рацией."""
    return tuple(round(v * (1 - SHADE_K) + d * SHADE_K) for v, d in zip(rgb, SHADE))


def _panel(g, pad: int, w: float, h: float, s: float) -> None:
    """Рация без лиц и слов: рамка и два окошка."""
    g.rounded(pad, pad, w, h, 12 * s, fill=argb(245, 7, 27, 30), outline=argb(191, *LINE), width=1.8 * s)
    for left in (20 * s, w - 160 * s):
        g.rounded(pad + left, pad + 20 * s, 140 * s, 156 * s, 6 * s, fill=argb(230, 10, 48, 48),
                  outline=argb(153, *LINE), width=1.6 * s)


def _rations(n: int) -> str:
    """пайков / паёк / пайка — по-русски."""
    if n % 10 == 1 and n % 100 != 11:
        return "паёк"
    return "пайка" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "пайков"


class _Path:
    """Путь змейки: spots — голова, клетки тела, кончик хвоста (точки экрана). Расстояния — в клетках от головы."""

    def __init__(self, spots, first: float, c: float):
        self.spots = spots
        self.first = first                       # от головы до второй клетки: голова ещё в пути
        self.whole = len(spots) - 3              # целых клеток между второй и последней
        (x0, y0), (x1, y1) = spots[-2:]
        self.last = (abs(x1 - x0) + abs(y1 - y0)) / c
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


def _floor(g, pad: int, c: float, s: float, room) -> None:
    """Пол склада с сеткой, рамка и ящики — то, что не движется."""
    w, h = c * COLS, c * ROWS
    g.rounded(pad - 6 * s, pad - 6 * s, w + 12 * s, h + 12 * s, 12 * s,
              fill=argb(232, *FLOOR_BACK), outline=argb(150, *LINE), width=1.8 * s)
    for i in range(1, COLS):
        g.line(argb(48 if i % 4 == 0 else 24, *LINE), pad + i * c, pad, pad + i * c, pad + h, 1.0 * s)
    for i in range(1, ROWS):
        g.line(argb(48 if i % 4 == 0 else 24, *LINE), pad, pad + i * c, pad + w, pad + i * c, 1.0 * s)
    g.rounded(pad, pad, w, h, 6 * s, outline=argb(110, *LINE), width=1.4 * s)
    for sx, sy in ((0, 0), (1, 0), (0, 1), (1, 1)):   # уголки, как в видоискателе
        x, y = pad + sx * w + (7 if sx else -7) * s, pad + sy * h + (7 if sy else -7) * s
        dx, dy = (-1 if sx else 1) * 26 * s, (-1 if sy else 1) * 26 * s
        g.curve([(x + dx, y), (x, y), (x, y + dy)], argb(235, *MINT), 3.2 * s, tension=0)
    for x, y, bw, bh in room:
        left, top, wide, high, rise = pad + x * c + 2 * s, pad + y * c + 2 * s, bw * c - 4 * s, bh * c - 4 * s, 8 * s
        g.rounded(left + 5 * s, top + 7 * s, wide, high, 4 * s, fill=argb(120, 0, 4, 8))                    # тень
        g.rounded(left, top, wide, high, 4 * s, fill=argb(255, 14, 62, 64), outline=argb(255, 40, 124, 116), width=1.6 * s)
        g.rounded(left, top - rise / 2, wide, high - rise / 2, 4 * s, fill=argb(255, 27, 98, 96), outline=argb(255, 104, 226, 202),
                  width=1.8 * s)
        for i in range(bw):
            for j in range(bh):                       # крышки: крест на каждом ящике
                cx, cy, r = left + (i + 0.5) * wide / bw, top - rise / 2 + (j + 0.5) * (high - rise / 2) / bh, c * 0.27
                for way in (-1, 1):
                    g.line(argb(74, 150, 244, 222), cx - r, cy - r * way * 0.8, cx + r, cy + r * way * 0.8, 1.6 * s)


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


def _head(g, a, now: float) -> None:
    """Голова змейки сверху, нос смотрит вправо: повязка с двумя концами и язык."""
    if now * 0.55 % 1.0 < 0.15:
        g.line(a(RED), 15, 0, 24, 0, 1.8)
        g.line(a(RED), 24, 0, 28, -3, 1.5)
        g.line(a(RED), 24, 0, 28, 3, 1.5)
    skull = [(-13, 0), (-11, -9.5), (0, -13), (10, -10.5), (17, -5), (18.5, 0), (17, 5), (10, 10.5), (0, 13), (-11, 9.5)]
    g.blob(skull, a(SKIN))
    g.curve(skull, a(SKIN_EDGE), 2.4, closed=True)
    for side in (-1, 1):                               # концы повязки развеваются
        wave = math.sin(now * 11 + side) * 3.2
        g.curve([(-8, side * 3), (-18, side * 6 + wave * 0.5), (-28, side * 8 + wave)], a(CLOTH_EDGE), 6.4)
        g.curve([(-8, side * 3), (-18, side * 6 + wave * 0.5), (-28, side * 8 + wave)], a(CLOTH), 4.2)
    g.polygon([(-9.5, -11.4), (-3, -13.4), (-3, 13.4), (-9.5, 11.4)], fill=a(CLOTH), outline=a(CLOTH_EDGE), width=1.2)
    for side in (-1, 1):
        g.ellipse(a((250, 252, 240)), 5.6, side * 6.6, 4.2)
        g.ellipse(a((14, 20, 26)), 7.2, side * 6.4, 2.2)
        g.line(a(SKIN_EDGE), 0.8, side * 9.2, 9.6, side * 10.2, 2.2)   # хмурый взгляд
        g.ellipse(a(SKIN_EDGE), 15.4, side * 2.2, 0.9)


def _portrait(g, a, now: float) -> None:
    """Змейка анфас, для рации: кобра с раскрытым капюшоном, повязка узлом сбоку, усталый взгляд и щетина."""
    sway = math.sin(now * 1.3) * 1.6
    hood = [(-20, 74), (-34, 44), (-52, 12), (-47, -18), (-26, -38), (0, -44), (26, -38), (47, -18), (52, 12), (34, 44), (20, 74)]
    g.blob(hood, a(SKIN_DARK), tension=0.35)
    g.curve(hood, a(SKIN_EDGE), 3, closed=True, tension=0.35)
    g.blob([(-13, 74), (-19, 40), (-27, 8), (0, -10), (27, 8), (19, 40), (13, 74)], a(SKIN_LIGHT, 0.9), tension=0.3)
    for i in range(7):                                                           # чешуйки на груди
        y = 20 + i * 8
        half = 24 - i * 1.7
        g.curve([(-half, y - 2), (0, y + 2.5), (half, y - 2)], a(SKIN_DARK, 0.75), 1.6)
    with g.at(sway, 0):
        for drop in (0, 10):                                                     # концы повязки
            wave = math.sin(now * 3 + drop) * 3
            tie = [(27, -36), (40, -33 + drop * 0.7 + wave * 0.5), (52, -22 + drop + wave)]
            g.curve(tie, a(CLOTH_EDGE), 9)
            g.curve(tie, a(CLOTH), 6.4)
        if now * 0.45 % 1.0 < 0.55:                                              # раздвоенный язык
            flick = 4 * math.sin(now * 17)
            g.line(a(RED), 0, 12, 0, 25, 2.6)
            g.line(a(RED), 0, 25, -5 + flick * 0.4, 33, 2.0)
            g.line(a(RED), 0, 25, 5 + flick * 0.4, 33, 2.0)
        face = [(0, -54), (22, -49), (33, -32), (30, -12), (17, 8), (0, 15), (-17, 8), (-30, -12), (-33, -32), (-22, -49)]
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
        g.curve([(-15, 3), (-5, 7), (5, 7), (15, 3)], a(SKIN_EDGE), 2.2)


# --- игра с геймпадом --------------------------------------------------------------

SOUNDS = {"eat": "eat", "heal": "gold", "hide": "cardboard", "alert": "alert", "crash": "crack", "over": "static",
          "guard": None, "crate": None}
SHAKES = {"alert": (0.35, 0.9), "crash": (0.18, 0.7), "over": (0.5, 1.0), "hide": (0.06, 0.4)}


def play(splash, xinput, live, best: int = 0, on_score: Callable[[int], None] = lambda n: None,
         scene: SnakeScene | None = None) -> int | None:
    """Показать игру. live — picker.live; on_score(пайки) зовётся после каждой попытки. None — вышли, CANCELLED — RESET."""
    scene = scene or SnakeScene(Game(best))
    game = scene.game
    rng = random.Random()
    state = {"held": set(), "shown": HINTS_START, "spoken": 0, "opened": False, "best": game.best}
    page = {"kind": "scene", "scene": scene, "hints": HINTS_START}
    sound = getattr(splash, "play", lambda name: None)

    def hints(new: list) -> None:
        if state["shown"] is not new:
            state["shown"] = new
            splash.update_page({**page, "hints": new}, "")

    def happened(event: str) -> None:
        if SOUNDS.get(event):
            sound(SOUNDS[event])
        if event in SHAKES and xinput is not None:
            xinput.vibrate(*SHAKES[event])
        if event == "over":
            on_score(game.score)
            hints(HINTS_AGAIN)
        elif event != "eat":
            scene.say(rng.choice(NOTES[event]))
        elif game.score in NOTES:
            scene.say(NOTES[game.score][0])
        elif state["best"] and game.score == state["best"] + 1:
            scene.say(NOTES["record"][0])

    def tick(action: str | None, held: set[str]) -> bool:
        if not state["opened"]:
            state["opened"] = True
            sound("codec")
        if action == "back":
            if game.state == PLAY and game.score:  # бросили посреди операции: рекорд всё равно засчитан
                on_score(game.score)
            return True
        if action == "ok" and (game.state == READY or game.state == OVER and game.since > 0.9):
            state["best"] = game.best
            game.start()
            hints(HINTS_PLAY)
        for name, way in WAYS.items():
            if name in held and name not in state["held"]:
                scene.presses.append(way)
        state["held"] = set(held)
        if game.state == READY and scene.spoken > state["spoken"]:
            state["spoken"] = scene.spoken
            sound(f"spirit{1 + scene.spoken * 2 % 5}")
        while game.events:
            happened(game.events.popleft())
        return False

    log.info("Мини-игра «%s», рекорд %d", TITLE, best)
    result = live(splash, xinput, page, tick)
    if result is not None and game.state == PLAY and game.score:  # RESET или диск посреди операции — рекорд тоже засчитан
        on_score(game.score)
    return result
