"""Дух консоли — Ди. Живёт в «Статистике»: появляется, если набрать там тайный код.

script() собирает разговор из того, что консоль знает на самом деле (сколько сыграно, любимая игра, который час),
SpiritScene рисует самого Ди и его слова (как они впечатываются — в talk.py), talk() ведёт разговор: ✕ — дальше,
△ — сразу к прощанию, ○ — уйти.
"""

from __future__ import annotations

import logging
import math
import random
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

from . import gdip
from .gdip import argb
from .stats import duration
from .talk import Talk, layout, write

log = logging.getLogger(__name__)

NAME = "Ди"
UNKNOWN = "? ? ?"
COME, GO = 1.5, 0.8  # появляется, исчезает
DAY = 86400.0
CALM, WIDE, HAPPY, SLY = "calm", "wide", "happy", "sly"  # какие у Ди глаза
SHAKE = "shake"
# рукопожатие: (сила вибрации, секунды)
HELLO = [(0.35, 0.12), (0.0, 0.12), (0.6, 0.16), (0.0, 0.55), (0.45, 0.12), (0.0, 0.12), (0.8, 0.18), (0.0, 0.5),
         (0.25, 0.15), (0.45, 0.15), (0.7, 0.15), (1.0, 0.5), (0.5, 0.15), (0.2, 0.15)]
FIVE = [(1.0, 0.16), (0.0, 0.12), (0.5, 0.3)]
HINTS_TALK = [("уйти", "circle"), ("пропустить", "triangle"), ("дальше", "cross")]
KEYS = {"ok": "ok", "triangle": "skip"}
TIPS = (
    "В плеере можно перемешать музыку: нажмите SELECT.",
    "Включите консоль, когда диск уже внутри, и заставка будет другой.",
    "SELECT и R1 вместе, две секунды посреди игры, и готов снимок экрана.",
    "Диск можно вставить прямо при открытом меню. Пункт «Играть» появится сам.",
    "Не трогайте плеер десять секунд, и он раскроется на весь экран.",
    "Оставьте главное меню в покое на полминуты и посмотрите вниз.",
    "Игры PS1 и PS2 я запоминаю на том самом месте, где вы вышли.",
    "Громкость в «Настройках» меняется сразу, даже посреди игры.",
)
STORIES = (          # в каждую встречу — своя
    (("Знаете, какой длины дорожка на компакт-диске? Больше пяти километров!", WIDE),
     ("Я однажды прошёл её пешком. Устал, зато послушал всю музыку.", HAPPY)),
    (("По меню иногда ходит коробка. Сама.", WIDE), ("Я спросил, кто внутри. Говорит: никого.", SLY)),
    (("А знаете, что лазер диска не касается? Совсем!", WIDE),
     ("Только светит и смотрит на отблески. Очень вежливый.", HAPPY)),
    (("Ночью я прибираюсь в памяти. Вчера нашёл забытое сохранение.", CALM),
     ("Сдул пыль и поставил на место. Вдруг вернётесь?", HAPPY)),
    (("Видели кота? Он приходит, когда меню никто не трогает.", SLY),
     ("Он не мой. Он вообще ничей. Но блюдце я ему ставлю.", HAPPY)),
    (("Мне снилось, что я калькулятор.", WIDE), ("Проснулся, проверил кнопки. Нет, всё ещё консоль. Уф!", HAPPY)),
)


@dataclass(frozen=True)
class Line:
    text: str
    mood: str = CALM
    action: str = ""
    named: bool = True   # Ди уже представился
    hit: bool = False    # сильная фраза: впечатывается с размаху


@dataclass
class Facts:
    """Что Ди знает о хозяине."""

    owner: str = ""
    visits: int = 0            # сколько раз уже заходили
    total: float = 0.0         # сыграно секунд
    before: float = 0.0        # сколько было в прошлый раз
    away: float = 0.0          # сколько секунд не играли и не заходили
    favourite: str = ""
    shots: int = 0
    pads: int = 0
    hour: int = 15
    clock: str = ""
    knows_games: bool = False  # тайные игры в «Бонусе» уже нашли


def plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} {one}"
    return f"{n} {few}" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else f"{n} {many}"


def script(facts: Facts, rng: random.Random | None = None) -> list[Line]:
    """О чём Ди говорит в этот раз."""
    return _again(facts, rng or random.Random()) if facts.visits else _first(facts)


def _first(f: Facts) -> list[Line]:
    out = [Line("Ой!", WIDE, named=False, hit=True),
           Line("Меня нашли… Я думал, этот код уже никто не помнит.", WIDE, named=False),
           Line(f"Ну, давайте знакомиться. Я {NAME}. Живу здесь, между приводом и памятью."),
           Line(f"А вы {f.owner}. Узнаю по тому, как вы жмёте на кнопки." if f.owner else
                "А вы здесь главный. Это видно по тому, как вы жмёте на кнопки.", HAPPY),
           Line("Когда вы включаете консоль, это я бегу зажигать огоньки. Пока ни разу не опоздал!", HAPPY)]
    if f.total < 60:
        out.append(Line("Загляну в вашу статистику… Пусто! Значит, всё самое интересное впереди.", WIDE))
    else:
        out.append(Line(f"Загляну в вашу статистику… Сыграно {duration(f.total)}. "
                        + ("Вы только начали!" if f.total < 3600 else "Неплохо!"), WIDE))
        if f.favourite:
            out.append(Line(f"Чаще всего здесь звучит «{f.favourite}». Я её уже наизусть знаю.", SLY))
    if f.shots:
        out.append(Line(f"И ещё {plural(f.shots, 'снимок', 'снимка', 'снимков')} экрана. Красиво, я иногда "
                        "пересматриваю.", HAPPY))
    out += _hour(f)
    if f.pads:
        out += [Line("Рук у меня нет, но здороваться я умею. Возьмите геймпад покрепче и нажмите ✕.", SLY),
                Line("Чувствуете? Это я!", HAPPY, SHAKE, hit=True)]
    else:
        out.append(Line("Рук у меня нет, а геймпада я не вижу. Поздороваемся в другой раз.", SLY))
    if not f.knows_games:
        out += [Line("И ещё одно. Идите ближе…", SLY),
                Line("В «Бонусе» тот же код открывает мои любимые игры. Только никому!", SLY)]
    out.append(Line("Заходите ещё. Дорогу вы теперь знаете.", HAPPY))
    return out


def _again(f: Facts, rng: random.Random) -> list[Line]:
    hello = ["О, это снова вы!", "Тише… А, это вы. Напугали.", "Заходите, у меня прибрано."]
    if f.owner:
        hello.append(f"{f.owner}! Рад гостям.")
    out = [Line(rng.choice(hello), rng.choice((WIDE, HAPPY)), hit=True)]
    days = int(f.away // DAY)
    if days >= 3:
        out.append(Line(f"Вас не было {plural(days, 'день', 'дня', 'дней')}. Диски скучали.", CALM))
    played = f.total - f.before
    if played >= 60:
        out.append(Line(f"С прошлого раза вы сыграли {duration(played)}." +
                        (f" И снова «{f.favourite}»!" if f.favourite else ""), SLY))
    elif days < 3:
        out.append(Line("С прошлого раза ничего нового. Просто поболтать? Это я люблю.", HAPPY))
    out += _hour(f)
    out += [Line(text, mood) for text, mood in STORIES[(f.visits - 1) % len(STORIES)]]
    out.append(Line("И вот вам полезное. " + TIPS[(f.visits - 1) % len(TIPS)]))
    if f.pads:
        out.append(Line("Ну, держите пять!", HAPPY, SHAKE, hit=True))
    out.append(Line(rng.choice(["Приятной игры!", "Я никуда не денусь. Мне и некуда.", "До встречи!"]), HAPPY))
    return out


def _hour(f: Facts) -> list[Line]:
    if 0 <= f.hour < 5:
        return [Line(f"Кстати, уже {f.clock}. Я-то не сплю никогда, а вы?", SLY)]
    if 5 <= f.hour < 9:
        return [Line(f"Сейчас {f.clock}. Кто рано встаёт, у того консоль свободна.", SLY)]
    return []


# --- картинка -------------------------------------------------------------------

LIGHT = ("Bahnschrift Light SemiCondensed", "Bahnschrift", "Segoe UI Light", "Segoe UI")
SEMILIGHT = ("Bahnschrift SemiLight SemiCondensed", "Bahnschrift", "Segoe UI Semilight", "Segoe UI")
BOLD = ("Bahnschrift SemiBold SemiCondensed", "Bahnschrift", "Segoe UI Semibold", "Segoe UI")
GOLD, CREAM, MINT = (255, 190, 92), (255, 244, 214), (142, 244, 208)
PUPIL = (30, 26, 48)
CENTER_Y, TEXT_Y, TEXT_W = 292.0, 494.0, 860.0
SPOKEN, STRONG = (36.0, 46.0), (62.0, 74.0)      # размер букв и строки: обычная фраза, сильная
HALO = 236.0
SPARKS = 44


def _bump(x: float) -> float:
    """0…1 с лёгким перелётом — появление с пружинкой."""
    x = min(1.0, max(0.0, x))
    return 1 + 2.2 * (x - 1) ** 3 + 1.2 * (x - 1) ** 2


class SpiritScene:
    """Рисует себя сам (Painter зовёт live() каждый кадр). Кнопки кладут в keys, их разбирает поток отрисовки; что Ди начал
    говорить — забирают из events. Снаружи меняют ещё energy и зовут leave()."""

    failed = False
    # сияние нарисовано один раз и общее для всех встреч: (радиус в точках, картинка)
    _halo: tuple[int, gdip.Image | None] = (0, None)

    def __init__(self, lines: list[Line] | None = None, seed: int = 7):
        rng = random.Random(seed)
        self.talk = Talk(lines, wait=COME * 0.75, hold=None) if lines else None
        self.keys: deque[str] = deque()        # "ok", "skip"
        self.events: deque[Line] = deque()     # фразы, которые начались
        self._begun = 0
        self._sparks = [(rng.uniform(96, 220), rng.uniform(0, math.tau), rng.uniform(0.12, 0.5) * rng.choice((1, -1)),
                         rng.uniform(0.35, 1.0), rng.uniform(1.1, 2.7), rng.uniform(0, math.tau)) for _ in range(SPARKS)]
        self.energy = 0.0           # сила вибрации сейчас: Ди вздрагивает вместе с геймпадом
        self._glow = 0.0
        self._kick = 0.0            # удар от сильной фразы
        self._t = 0.0               # часы сцены
        self._left_at: float | None = None
        self._rows: tuple[object, list] = (None, [])

    # --- разговор -------------------------------------------------------------

    def _speak(self, dt: float) -> None:
        """Кнопки и время разговора."""
        talk = self.talk
        if talk is None or self._left_at is not None:
            return
        while self.keys:
            if self.keys.popleft() == "ok":
                talk.next()
            else:                   # △: сразу к прощанию, а на нём — уходит
                talk.skip(to_last=not talk.last)
        talk.step(dt)
        if talk.started > self._begun:
            self._begun = talk.started
            self._kick = 1.0 if talk.line.hit else 0.35
            self.events.append(talk.line)
        if talk.done:
            self.leave()

    def leave(self) -> None:
        if self._left_at is None:
            self._left_at = self._t

    @property
    def gone(self) -> bool:
        return self._left_at is not None and self._t - self._left_at >= GO

    # --- кадр -----------------------------------------------------------------

    def live(self, g, width: int, height: int, s: float, now: float, dt: float, alpha: float) -> None:
        self._t += dt
        t = self._t
        self._speak(min(dt, 0.05))
        self._glow += (self.energy - self._glow) * (1 - math.exp(-18 * dt))
        self._kick = max(0.0, self._kick - dt * 2.8)
        size = _bump(t / COME)
        if self._left_at is not None:
            size *= 1 - min(1.0, (t - self._left_at) / GO) ** 2
        punch = 1 + 0.20 * self._kick ** 2
        line = self.talk.line if self._begun else Line("", named=False)
        jolt = self._glow * 5 + self._kick ** 2 * 4
        x = width / 2 + (math.sin(t * 0.55) * 10 + math.sin(t * 71) * jolt) * s
        y = (CENTER_Y + math.sin(t * 0.9) * 9 + math.cos(t * 83) * jolt) * s
        if self._kick > 0.4 and self._left_at is None:   # лучи от удара
            for i in range(20):
                turn, far = i * math.tau / 20 + 0.1, (150 + 190 * (1 - self._kick)) * s
                ray, (cx, cy) = argb(round(150 * (self._kick - 0.4) * alpha), *CREAM), (math.cos(turn), math.sin(turn))
                g.line(ray, x + cx * far, y + cy * far, x + cx * (far + 60 * s), y + cy * (far + 60 * s), 3 * s)
        if size > 0.01:
            self._body(g, x, y, s * size, t, alpha, line.mood, punch)
        flash = max(0.0, 1 - abs(t - COME * 0.42) / 0.35) if self._left_at is None else 0.0
        if flash > 0.01:  # вспышка, из которой он появляется
            g.glow(argb(round(230 * flash * alpha), 255, 250, 230), x, y, 150 * s * (0.4 + flash))
        fade = alpha if self._left_at is None else alpha * max(0.0, 1 - (t - self._left_at) / 0.3)
        self._words(g, width, s, line, fade)

    def portrait(self, g, x: float, y: float, k: float, t: float, alpha: float, mood: str = CALM,
                 punch: float = 1.0) -> None:
        """Ди отдельно от разговора: он же держит связь по рации в «Змейке» (snake.py)."""
        self._t = max(self._t, COME + 1)  # он здесь уже давно: ореол готовый, а не рисуется каждый кадр заново
        self._body(g, x, y, k, t, alpha, mood, punch)

    def _halo_image(self, r: int) -> gdip.Image:
        if self._halo[0] != r:
            image = gdip.Image.blank(2 * r, 2 * r)
            with gdip.Graphics.on_image(image) as g:
                g.clear(0)
                g.glow(argb(118, *GOLD), r, r, r)
                g.glow(argb(70, 255, 226, 160), r, r, r * 0.55)
            if self._halo[1] is not None:
                self._halo[1].close()
            SpiritScene._halo = (r, image)
        return self._halo[1]

    def _body(self, g, x: float, y: float, k: float, t: float, alpha: float, mood: str, punch: float = 1.0) -> None:
        """punch — во столько раз Ди сейчас крупнее от удара; сияние вокруг него остаётся прежним."""
        a = lambda rgb, part: argb(round(255 * max(0.0, min(1.0, part * alpha))), *rgb)  # noqa: E731
        r = max(8, round(HALO * k))
        if self._t > COME and self._left_at is None:
            g.blit(self._halo_image(r), round(x - r), round(y - r), alpha)
        else:  # растёт или гаснет: размер каждый кадр новый — рисуем на месте
            g.glow(a(GOLD, 0.46), x, y, r)
        k *= punch
        rings = [(142, 0.36, 0.30, 0.42, GOLD), (126, -0.5, -0.62, -0.55, MINT), (158, 0.22, 1.18, 0.30, CREAM)]
        self._rings(g, x, y, k, t, a, rings, front=False)
        for wide, power, speed in ((1.34, 0.16, 1.1), (1.15, 0.34, 1.5), (1.0, 1.0, 2.0)):
            points = []
            for i in range(14):
                turn = math.tau * i / 14
                lick = max(0.0, -math.sin(turn)) ** 3  # сверху — язычок, как у огонька
                r0 = 62 * wide * (1 + 0.045 * math.sin(turn * 3 + t * speed) + 0.035 * math.sin(turn * 2 - t * 1.3)
                                  + lick * (0.26 + 0.07 * math.sin(t * 2.6)) + self._glow * 0.10)
                points.append((x + math.cos(turn) * r0 * k, y + math.sin(turn) * r0 * 0.97 * k))
            g.blob(points, a(CREAM if wide == 1.0 else GOLD, power))
        g.glow(a((255, 255, 255), 0.75), x - 14 * k, y - 22 * k, 44 * k)
        self._eyes(g, x, y + 2 * k, k, t, a, mood)
        self._rings(g, x, y, k, t, a, rings, front=True)
        for far, start, speed, light, size, shift in self._sparks:
            turn = start + t * speed
            twinkle = 0.45 + 0.55 * math.sin(t * 2.2 + shift)
            if twinkle > 0.08:
                g.ellipse(a(MINT if shift > 4.4 else CREAM, light * twinkle), x + math.cos(turn) * far * k * 1.08,
                          y + math.sin(turn) * far * k * 0.72, size * k)

    @staticmethod
    def _rings(g, x, y, k, t, a, rings, front: bool) -> None:
        """Ленты вокруг Ди: дальняя половина — за ним, ближняя — перед ним."""
        for r, flat, lean, speed, colour in rings:
            turn = t * speed
            points = []
            for i in range(15):
                angle = math.pi * i / 14 + (0 if front else math.pi)
                px, py = math.cos(angle) * r, math.sin(angle) * r * abs(flat) * (1 + 0.12 * math.sin(turn * 2))
                tilt = lean + 0.16 * math.sin(turn)
                points.append((x + (px * math.cos(tilt) - py * math.sin(tilt)) * k,
                               y + (px * math.sin(tilt) + py * math.cos(tilt)) * k))
            g.curve(points, a(colour, 0.62 if front else 0.26), (2.6 if front else 1.8) * k)
            bead = turn * 1.9 % math.tau
            if (bead < math.pi) == front:  # огонёк бежит по ленте
                px, py = math.cos(bead) * r, math.sin(bead) * r * abs(flat) * (1 + 0.12 * math.sin(turn * 2))
                tilt = lean + 0.16 * math.sin(turn)
                bx, by = x + (px * math.cos(tilt) - py * math.sin(tilt)) * k, y + (px * math.sin(tilt) + py * math.cos(tilt)) * k
                g.ellipse(a(colour, 0.35), bx, by, 7 * k)
                g.ellipse(a((255, 255, 255), 0.95), bx, by, 3.4 * k)

    def _eyes(self, g, x: float, y: float, k: float, t: float, a, mood: str) -> None:
        blink = t % 3.7
        open_ = 1.0 if blink > 0.2 or mood == HAPPY else 0.1 + 0.9 * abs(blink - 0.1) / 0.1
        dx, dy = 5 * math.sin(t * 0.7) * math.sin(t * 0.31), 2.5 * math.sin(t * 0.53)
        ink = a(PUPIL, 1.0)
        for side in (-1, 1):
            ex, ey = x + (side * 20 + dx) * k, y + dy * k
            if mood == HAPPY:
                g.arc(ink, ex, ey + 5 * k, 9.5 * k, 200, 140, 5.4 * k)
                continue
            w, h = (17, 32) if mood == WIDE else (13, 27)
            h *= open_
            if mood == SLY and open_ > 0.6:  # прищур: глаз срезан сверху наискось, к переносице ниже
                r = w / 2 * k
                bottom = [(ex + r * math.cos(i * math.pi / 8), ey + 7 * k + r * math.sin(i * math.pi / 8)) for i in range(9)]
                g.polygon([(ex - r, ey - (5 - 2.5 * side) * k), (ex + r, ey - (5 + 2.5 * side) * k), *bottom], fill=ink)
                g.ellipse(a((255, 255, 255), 0.95), ex - 2.2 * k, ey + 1.5 * k, 2.4 * k)
                continue
            g.rounded(ex - w / 2 * k, ey - h / 2 * k, w * k, max(4.0 * k, h * k), min(w, max(4.0, h)) / 2 * k, fill=ink)
            if open_ > 0.6:
                g.ellipse(a((255, 255, 255), 0.95), ex - 2.4 * k, ey - h * 0.24 * k, 2.7 * k)
        if mood in (HAPPY, WIDE):
            for side in (-1, 1):
                g.glow(a((255, 140, 110), 0.34), x + (side * 36 + dx) * k, y + (17 + dy) * k, 13 * k)

    # --- слова ------------------------------------------------------------------

    def _words(self, g, width: int, s: float, line: Line, alpha: float) -> None:
        if not line.text or alpha <= 0.01:
            return
        strong = line.hit and len(line.text) <= 28
        size, leading = STRONG if strong else SPOKEN
        font = g.font(BOLD if strong else LIGHT, size * s)
        key = (line.text, round(size * s, 1))
        if self._rows[0] != key:
            self._rows = (key, layout(line.text, lambda text: g.measure(text, font), TEXT_W * s))
        a = lambda rgb, part: argb(round(255 * part * alpha), *rgb)  # noqa: E731
        g.text(NAME if line.named else UNKNOWN, g.font(SEMILIGHT, 23 * s), a(GOLD, 0.92), 0, (TEXT_Y - 44) * s, width, 34 * s,
               gdip.ALIGN_CENTER)
        jolt = math.sin(self._t * 90) * self._kick ** 2 * 6 * s if line.hit else 0.0
        write(g, self._rows[1], self.talk.starts, self.talk.t, font, a, (244, 248, 255), GOLD, width / 2 + jolt, TEXT_Y * s,
              leading * s, centre=True, strong=line.hit)
        if self.talk.typed and self._t * 1.6 % 1.0 < 0.6:        # можно дальше
            x, y = width / 2, (TEXT_Y + 14) * s + len(self._rows[1]) * leading * s
            g.polygon([(x - 8 * s, y - 5 * s), (x + 8 * s, y - 5 * s), (x, y + 6 * s)], fill=a(GOLD, 0.85))


# --- разговор ---------------------------------------------------------------------

def talk(splash, xinput, facts: Facts, live, on_met: Callable[[], None] = lambda: None,
         scene: SpiritScene | None = None) -> int | None:
    """Показать Ди и провести разговор. live — picker.live. None — попрощались или ушли, CANCELLED — закрыли RESET."""
    scene = scene or SpiritScene(script(facts))
    sound = getattr(splash, "play", lambda name: None)
    rng = random.Random()
    met, closed = threading.Event(), threading.Event()

    def shake() -> None:
        try:
            for level, seconds in FIVE if facts.visits else HELLO:
                if closed.is_set() or scene._left_at is not None or scene.talk.line.action != SHAKE:
                    break                          # уже говорит другое, прощается или меню закрыли
                scene.energy = level
                xinput.rumble(level)
                time.sleep(seconds)
        except Exception:
            log.exception("Рукопожатие")
        finally:
            scene.energy = 0.0
            xinput.rumble(0.0)

    def said(line: Line) -> None:
        sound("hit" if line.hit else f"spirit{rng.randint(1, 5)}")
        if xinput is None:
            return
        if line.action == SHAKE and hasattr(xinput, "rumble"):
            threading.Thread(target=shake, name="spirit-hello", daemon=True).start()
        elif line.hit and hasattr(xinput, "vibrate"):
            xinput.vibrate(0.12, 0.6)

    def tick(action: str | None, _held) -> bool:
        if scene.gone:
            return True
        if action == "back":
            scene.leave()
        elif action in KEYS:
            scene.keys.append(KEYS[action])
        while scene.events:
            said(scene.events.popleft())
        if scene.talk.last and scene.talk.started == len(scene.talk.lines) and not met.is_set():
            met.set()
            on_met()
        return False

    log.info("Ди вышел поболтать (встреча %d)", facts.visits + 1)
    try:
        return live(splash, xinput, {"kind": "scene", "scene": scene, "hints": HINTS_TALK}, tick)
    finally:
        closed.set()
        if xinput is not None and hasattr(xinput, "rumble"):
            xinput.rumble(0.0)                     # RESET посреди рукопожатия: мотор замолкает сразу
