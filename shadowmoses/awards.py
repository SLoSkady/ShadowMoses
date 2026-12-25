"""Награды: за что даются, какие уже получены и как выглядят медали.

Полученные лежат в файле System/awards.json; там же рекорды мини-игр и сколько раз заходили к духу консоли.
Новая награда всплывает в меню (Splash.award), список — в «Статистике». Тайные до получения показывают только намёк.
Медали рисуем сами: шестиугольник с гранями цвета награды и знак в середине.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from . import gdip
from .gdip import argb

log = logging.getLogger(__name__)

BRONZE, SILVER, GOLD, PLATINUM = "bronze", "silver", "gold", "platinum"
GRADES = {BRONZE: "Бронза", SILVER: "Серебро", GOLD: "Золото", PLATINUM: "Платина"}
HOUR = 3600.0
NIGHT = 5  # до этого часа — ночь («Полуночник»)


@dataclass(frozen=True)
class Award:
    id: str
    title: str
    text: str        # за что даётся
    grade: str
    icon: str
    hint: str = ""   # тайная награда: пока её нет, вместо названия — «? ? ?», а вместо text — этот намёк


AWARDS = (
    Award("first", "С почином", "Запустить любую игру", BRONZE, "play"),
    Award("music", "Меломан", "Включить музыку в плеере: R2 в меню", BRONZE, "note"),
    Award("shot", "Фотограф", "Сделать снимок экрана в игре: SELECT + R1", BRONZE, "camera"),
    Award("five", "Всего понемногу", "Поиграть в пять разных игр", BRONZE, "five"),
    Award("night", "Полуночник", "Открыть меню между полуночью и пятью утра", BRONZE, "moon"),
    Award("swap", "Рокировка", "Переставить геймпад во второй порт: SELECT + L1 + R1", BRONZE, "swap"),
    Award("disc2", "Продолжение следует", "Сменить диск посреди игры", SILVER, "discs"),
    Award("long", "Марафон", "Играть в одну игру три часа подряд", SILVER, "clock"),
    Award("ten", "Вошли во вкус", "Сыграть десять часов", SILVER, "hourglass"),
    Award("shelf", "Вся полка", "Запустить каждую игру, у которой есть свой диск", GOLD, "shelf"),
    Award("hundred", "Сотня", "Сыграть сто часов", GOLD, "hundred"),
    Award("code", "Дочитали до конца", "Набрать тайный код в главном меню", BRONZE, "key",
          hint="код — на карточке в коробке консоли"),
    Award("box", "Просто коробка", "Заметить коробку, которая крадётся по меню", BRONZE, "box",
          hint="не трогайте главное меню полминуты"),
    Award("cat", "Кис-кис", "Спугнуть кота, который гуляет по меню", BRONZE, "paw",
          hint="за первым гостем в меню придёт второй"),
    Award("spirit", "Очень приятно", "Познакомиться с духом консоли", SILVER, "eyes",
          hint="тот же код, но в «Статистике»"),
    Award("reader", "Луч света", "Прочитать 100 МБ в игре «Чтение диска»", SILVER, "beam",
          hint="тот же код, но в «Бонусе»"),
    Award("whole", "От корки до корки", "Прочитать весь диск, 700 МБ", GOLD, "disc",
          hint="дочитать диск до конца"),
    Award("snake", "Позывной «Кобра»", "Собрать 20 пайков в игре «Змейка»", SILVER, "snake",
          hint="там же, где «Чтение диска», есть вторая игра"),
    Award("bigsnake", "Большой змей", "Собрать 50 пайков за одну игру", GOLD, "crown",
          hint="для тех, кого не видят часовые"),
    Award("all", "Полный комплект", "Получить все остальные награды", PLATINUM, "star"),
)
BY_ID = {a.id: a for a in AWARDS}


class AwardStore:
    """Какие награды получены. earn() можно звать сколько угодно раз и из любого потока."""

    def __init__(self, path: Path | None, on_new: Callable[[Award], None] = lambda award: None,
                 clock: Callable[[], float] = time.time):
        self.path = path
        self.on_new = on_new
        self._clock = clock
        self._lock = threading.Lock()
        self.earned: dict[str, float] = {}
        self._numbers: dict[str, float] = {}
        # что уже было, когда награды сбросили: {"at": когда, "games": {игра: [секунды, запуски]}, "shots": снимков}
        self._before: dict = {}
        if path is not None and path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                self.earned = {k: float(v) for k, v in raw.get("earned", {}).items() if k in BY_ID}
                self._numbers = {str(k): float(v) for k, v in raw.get("numbers", {}).items()}
                before = raw.get("before")
                if before:
                    self._before = {"at": float(before["at"]), "shots": int(before["shots"]),
                                    "games": {str(k): [float(s), int(n)] for k, (s, n) in before["games"].items()}}
            except (OSError, ValueError, TypeError, AttributeError, KeyError) as e:
                log.warning("Награды: не прочитать %s: %s", path, e)

    def earn(self, award_id: str) -> bool:
        """Выдать награду; False — уже есть. За последнюю из обычных сразу даётся и «всё собрано»."""
        with self._lock:
            if award_id in self.earned or award_id not in BY_ID:
                return False
            new = [award_id]
            self.earned[award_id] = self._clock()
            if all(a.id in self.earned for a in AWARDS if a.id != "all"):
                self.earned["all"] = self._clock()
                new.append("all")
            self._save()
        for name in new:
            log.info("Награда: %s", BY_ID[name].title)
            self.on_new(BY_ID[name])
        return True

    def review(self, stats: Iterable[tuple[str, dict]] = (), disc_games: Iterable[str] = (), shots: int = 0,
               hour: int | None = None) -> None:
        """Выдать то, что видно по статистике: зовётся, когда открывают меню."""
        rows, shots = self._since_reset(dict(stats), shots)
        shelf = set(disc_games)
        total = sum(row.get("seconds", 0.0) for row in rows.values())
        started = {name for name, row in rows.items() if row.get("launches")}
        facts = {
            "first": bool(started),
            "five": sum(1 for row in rows.values() if row.get("seconds", 0.0) >= 60) >= 5,
            "ten": total >= 10 * HOUR,
            "hundred": total >= 100 * HOUR,
            "long": any(row.get("longest", 0.0) >= 3 * HOUR for row in rows.values()),
            "shelf": bool(shelf) and shelf <= started,
            "shot": shots > 0,
            "night": hour is not None and 0 <= hour < NIGHT and not self._reset_tonight(),
        }
        for name, done in facts.items():
            if done:
                self.earn(name)

    def _since_reset(self, rows: dict[str, dict], shots: int) -> tuple[dict[str, dict], int]:
        """Только то, что сделано после сброса: иначе за прежнее награды вернулись бы, едва откроешь меню."""
        with self._lock:
            games = self._before.get("games", {})
            # время игры обнулили, снимки удалили — вычитать больше нечего
            left = {name: rows.get(name, {}) for name in games}
            gone = [name for name, row in left.items()
                    if row.get("seconds", 0.0) < games[name][0] or row.get("launches", 0) < games[name][1]]
            for name in gone:
                del games[name]
            fewer = shots < self._before.get("shots", 0)
            if fewer:
                self._before["shots"] = 0
            if gone or fewer:
                self._save()
            fresh = {}
            for name, row in rows.items():
                seconds, launches = games.get(name, (0.0, 0))
                played = row.get("seconds", 0.0) - seconds
                fresh[name] = {"seconds": played, "launches": row.get("launches", 0) - launches,
                               "longest": min(row.get("longest", 0.0), played)}
            return fresh, shots - self._before.get("shots", 0)

    def _reset_tonight(self) -> bool:
        """Сбросили этой же ночью: за неё «Полуночник» уже был."""
        if not self._before:
            return False
        then, now = time.localtime(self._before["at"]), time.localtime(self._clock())
        return then.tm_hour < NIGHT and then[:3] == now[:3]

    @property
    def blank(self) -> bool:
        """Сбрасывать нечего: ни наград, ни рекордов."""
        return not self.earned and not self._numbers

    def count(self) -> tuple[int, int]:
        return len(self.earned), len(AWARDS)

    def rows(self) -> list[tuple[Award, float | None]]:
        return [(a, self.earned.get(a.id)) for a in AWARDS]

    def number(self, name: str) -> float:
        return self._numbers.get(name, 0.0)

    def set_number(self, name: str, value: float) -> None:
        with self._lock:
            self._numbers[name] = value
            self._save()

    def reset(self, stats: Iterable[tuple[str, dict]] = (), shots: int = 0) -> None:
        """Всё с начала: и награды, и рекорды мини-игр, и знакомство с духом. stats и shots — сколько сыграно и
        снято к этому времени: за это награды больше не дают, только за новое."""
        with self._lock:
            self.earned, self._numbers = {}, {}
            self._before = {"at": self._clock(), "shots": shots, "games": {
                name: [row.get("seconds", 0.0), row.get("launches", 0)] for name, row in stats}}
            self._save()

    def _save(self) -> None:
        if self.path is None:
            return
        temporary = self.path.with_suffix(".new")
        content = {"earned": self.earned, "numbers": self._numbers, **({"before": self._before} if self._before else {})}
        try:  # сначала рядом, потом на место: если вынуть кабель посреди записи, старый файл останется целым
            temporary.write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError as e:
            log.warning("Награды: не сохранить %s: %s", self.path, e)


# --- как награда называется в списке ------------------------------------------

SECRET_TITLE = "? ? ?"


def label(award: Award, when: float | None) -> str:
    return SECRET_TITLE if award.hint and when is None else award.title


def note(award: Award, when: float | None) -> str:
    if when is not None:
        return f"{award.text} · {time.strftime('%d.%m в %H:%M', time.localtime(when))}"
    return f"Тайная: {award.hint}" if award.hint else award.text


# --- медаль ---------------------------------------------------------------------

LIGHT = ("Bahnschrift Light SemiCondensed", "Bahnschrift", "Segoe UI Light", "Segoe UI")
SEMILIGHT = ("Bahnschrift SemiLight SemiCondensed", "Bahnschrift", "Segoe UI Semilight", "Segoe UI")
# цвет граней (светлая, средняя, тёмная), середина, знак
METALS = {
    BRONZE: ((246, 190, 146), (190, 118, 70), (98, 52, 26), (58, 30, 18), (255, 214, 180)),
    SILVER: ((244, 248, 255), (164, 178, 200), (76, 88, 112), (34, 42, 62), (240, 246, 255)),
    GOLD: ((255, 236, 164), (226, 170, 62), (128, 82, 16), (66, 40, 8), (255, 232, 160)),
    PLATINUM: ((236, 254, 255), (122, 206, 226), (34, 98, 138), (12, 44, 74), (222, 252, 255)),
    None: ((86, 100, 134), (52, 63, 94), (28, 36, 60), (17, 24, 44), (96, 112, 150)),  # ещё не получена
}
INNER = 0.76  # середина медали — такая часть её размера


def _corners(r: float) -> list[tuple[float, float]]:
    return [(r * math.sin(math.radians(60 * i)), -r * math.cos(math.radians(60 * i))) for i in range(6)]


def _mix(a, b, k: float) -> tuple[int, int, int]:
    return tuple(round(x + (y - x) * k) for x, y in zip(a, b))


def medal(g, x: float, y: float, r: float, award: Award, alpha: float = 1.0, earned: bool = True,
          turn: float = 0.0) -> None:
    """Медаль: середина в точке (x, y), r — от неё до угла; turn — на сколько градусов повёрнута вокруг
    вертикальной оси. Не полученная — тёмная, у тайной вместо знака вопрос."""
    light, base, dark, middle, ink = METALS[award.grade if earned else None]
    a = lambda rgb, k=1.0: argb(round(255 * alpha * k), *rgb)  # noqa: E731
    angle = math.radians(turn)
    squeeze, side = max(0.12, abs(math.cos(angle))), math.sin(angle)
    if alpha <= 0.004:
        return
    if abs(side) > 0.02:  # ребро: медаль толстая, сбоку видно её край
        with g.at(x - side * r * 0.13, y, r / 100 * squeeze, r / 100):
            g.polygon(_corners(100), fill=a(dark), outline=a(dark), width=6)
    with g.at(x, y, r / 100 * squeeze, r / 100):
        outer, inner = _corners(100), _corners(100 * INNER)
        g.polygon(outer, fill=a(base), outline=a(light, 0.9), width=5)
        for i in range(6):  # грани: свет слева сверху, при повороте блик переезжает на соседние
            facing = math.cos(math.radians(60 * i + 30 + 52) - angle * 1.6)
            colour = _mix(base, light, facing) if facing > 0 else _mix(base, dark, -facing * 0.8)
            j = (i + 1) % 6
            g.polygon([outer[i], outer[j], inner[j], inner[i]], fill=a(colour))
        g.polygon(inner, fill=a(middle), outline=a(dark), width=3)
        icon = award.icon if earned or not award.hint else "question"
        ICONS[icon](g, a(ink), a(middle))


def _play(g, c, _back):
    g.polygon([(-18, -31), (34, 0), (-18, 31)], fill=c, outline=c, width=8)


def _note(g, c, _back):
    g.ellipse(c, -20, 27, 12)
    g.ellipse(c, 25, 17, 12)
    g.line(c, -10, 27, -10, -26, 6)
    g.line(c, 35, 17, 35, -36, 6)
    g.polygon([(-12, -26), (37, -38), (37, -24), (-12, -12)], fill=c)


def _camera(g, c, back):
    g.rounded(-40, -20, 80, 50, 9, fill=c)
    g.rounded(-16, -33, 32, 20, 6, fill=c)
    g.ellipse(back, 0, 5, 17)
    g.ellipse(c, 0, 5, 10)
    g.ellipse(back, 29, -10, 4)


def _five(g, c, _back):
    for x, y in ((-24, -24), (24, -24), (0, 0), (-24, 24), (24, 24)):
        g.rounded(x - 10, y - 10, 20, 20, 5, fill=c)


def _moon(g, c, back):
    g.ellipse(c, -2, 0, 37)
    g.ellipse(back, 15, -9, 31)
    for x, y, r in ((26, -26, 4.5), (38, 4, 3), (16, 4, 3)):
        g.ellipse(c, x, y, r)


def _swap(g, c, _back):
    for way, y in ((1, -15), (-1, 15)):
        g.line(c, -32 * way, y, 24 * way, y, 8)
        g.polygon([(22 * way, y - 14), (40 * way, y), (22 * way, y + 14)], fill=c)


def _discs(g, c, back):
    g.ellipse(c, -15, -9, 28)
    g.ellipse(back, -15, -9, 8)
    g.ellipse(back, 15, 10, 33)
    g.ellipse(c, 15, 10, 28)
    g.ellipse(back, 15, 10, 8)


def _clock(g, c, _back):
    g.ellipse(c, 0, 2, 35, width=8)
    g.line(c, 0, 2, 0, -18, 7)
    g.line(c, 0, 2, 15, 10, 7)
    g.line(c, -9, -42, 9, -42, 8)


def _hourglass(g, c, back):
    g.polygon([(-25, -34), (25, -34), (0, 0)], fill=c, outline=c, width=5)
    g.polygon([(-25, 34), (25, 34), (0, 0)], fill=c, outline=c, width=5)
    g.polygon([(-14, -30), (14, -30), (7, -18), (-7, -18)], fill=back)
    for y in (-38, 38):
        g.line(c, -31, y, 31, y, 8)


def _shelf(g, c, _back):
    for x, top in ((-34, -26), (-16, -34), (2, -20)):
        g.rounded(x, top, 14, 26 - top, 3, fill=c)
    with g.at(27, 26, turn=16):
        g.rounded(-7, -50, 14, 49, 3, fill=c)
    g.line(c, -42, 32, 44, 32, 7)


def _hundred(g, c, _back):
    g.text("100", g.font(SEMILIGHT, 62), c, -80, -37, 160, 90, gdip.ALIGN_CENTER)


def _key(g, c, back):
    g.ellipse(c, -18, -14, 20)
    g.ellipse(back, -18, -14, 8)
    g.line(c, -4, 0, 32, 34, 9)
    g.line(c, 16, 18, 27, 8, 8)
    g.line(c, 27, 29, 37, 19, 8)


def _paw(g, c, _back):
    g.blob([(0, 0), (20, 14), (24, 30), (10, 34), (0, 30), (-10, 34), (-24, 30), (-20, 14)], c)
    for x, y, r in ((-31, -3, 9.5), (-13, -23, 10.5), (13, -23, 10.5), (31, -3, 9.5)):
        g.ellipse(c, x, y, r)


def _eyes(g, c, _back):
    for x in (-17, 17):
        g.rounded(x - 8, -21, 16, 42, 8, fill=c)


def _beam(g, c, back):
    g.arc(c, 0, 46, 46, 200, 140, 6)
    g.arc(c, 0, 46, 30, 200, 140, 6)
    g.polygon([(-7, -44), (7, -44), (2, 6), (-2, 6)], fill=c)
    g.ellipse(back, 0, 8, 10)
    g.ellipse(c, 0, 8, 6)


def _disc(g, c, back):
    g.ellipse(c, 0, 0, 40)
    g.ellipse(back, 0, 0, 11)
    g.ellipse(c, 0, 0, 5)
    for start in (205, 25):
        for r in (20, 28):
            g.arc(back, 0, 0, r, start, 45, 3.5)


def _box(g, c, back):
    g.polygon([(-38, -12), (38, -12), (29, -28), (-29, -28)], fill=c)
    g.rounded(-38, -8, 76, 40, 3, fill=c)
    g.rounded(-18, 2, 36, 13, 6, fill=back)
    for x in (-8, 8):
        g.ellipse(c, x, 8.5, 3.6)


def _snake(g, c, back):
    g.curve([(-36, 28), (-12, 32), (4, 20), (-8, 6), (-24, -4), (-14, -20), (8, -22), (22, -16)], c, 13)
    g.ellipse(c, 24, -16, 11)
    g.ellipse(back, 27, -19, 3)
    g.line(c, 34, -14, 44, -12, 3)


def _crown(g, c, back):
    g.polygon([(-34, 20), (-38, -20), (-18, -2), (0, -30), (18, -2), (38, -20), (34, 20)], fill=c, outline=c, width=5)
    g.line(c, -34, 33, 34, 33, 7)
    for x in (-18, 0, 18):
        g.ellipse(back, x, 11, 4)


def _star(g, c, _back):
    points = []
    for i in range(10):
        r = 42 if i % 2 == 0 else 18
        points.append((r * math.sin(math.pi * i / 5), -r * math.cos(math.pi * i / 5) + 2))
    g.polygon(points, fill=c, outline=c, width=5)


def _question(g, c, _back):
    g.text("?", g.font(SEMILIGHT, 84), c, -60, -50, 120, 118, gdip.ALIGN_CENTER)


ICONS = {"play": _play, "note": _note, "camera": _camera, "five": _five, "moon": _moon, "swap": _swap, "discs": _discs,
         "clock": _clock, "hourglass": _hourglass, "shelf": _shelf, "hundred": _hundred, "key": _key, "paw": _paw,
         "eyes": _eyes, "beam": _beam, "disc": _disc, "box": _box, "snake": _snake, "crown": _crown, "star": _star,
         "question": _question}
