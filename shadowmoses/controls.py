"""Страницы «Управление»: какие кнопки что делают и живой рисунок геймпада — нажатые кнопки на нём загораются.

Так страница заодно проверяет геймпад: жмёшь кнопку или двигаешь стик — видно, дошло ли до программы.
Есть и страница про клавиатуру и мышь: ими меню управляют, когда геймпада нет под рукой.
Рисунок целиком векторный: размеры — в миллиметрах настоящего геймпада, середина в точке (0, 0), вверх — плюс.
"""

from __future__ import annotations

import math

from . import gdip, reader
from .gdip import argb

LIGHT = ("Bahnschrift Light SemiCondensed", "Bahnschrift", "Segoe UI Light", "Segoe UI")
SEMILIGHT = ("Bahnschrift SemiLight SemiCondensed", "Bahnschrift", "Segoe UI Semilight", "Segoe UI")

SELECT, START = "select", "start"
# Страницы: (заголовок, [(кнопки, что они делают), …]). «+» — нажать вместе, «/» — одна или другая.
# Всё это проверено по коду: gamepad.py (комбинации), picker.py (меню и плеер).
PAGES = [
    ("В игре", [
        ((SELECT, "+", START), "Держать 1,5 секунды: пауза и меню поверх игры. То же делает RESET на консоли"),
        ((SELECT, "+", "r1"), "Держать 2 секунды: снимок экрана. Геймпад дрогнет, снимок — в «Статистике»"),
        ((SELECT, "+", "l1", "+", "r1"), "Держать 2 секунды: геймпад во второй порт, ещё раз — обратно. "
                                         "Только в играх PS1"),
    ]),
    ("В меню", [
        (("up", "/", "down"), "Выбрать пункт. Левый стик тоже работает"),
        (("cross",), "Открыть или подтвердить"),
        (("circle",), "Назад"),
        (("left", "/", "right"), "Изменить настройку, перелистнуть страницу"),
        (("triangle",), "В «Статистике»: обнулить или удалить"),
        (("r2",), "Плеер с музыкой"),
    ]),
    ("Музыка", [
        (("l1", "/", "r1"), "Предыдущий и следующий трек"),
        (("left", "/", "right"), "Перемотка. Держать — быстрее"),
        (("square",), "Пауза"),
        (("triangle",), "Добавить в «Мою очередь» или убрать"),
        ((SELECT,), "Перемешать"),
        (("l2",), "Повторять один трек"),
        (("r2",), "Закрыть плеер, музыка играет дальше"),
    ]),
]
KEYS_TITLE = "Клавиатура и мышь"
KEYS = [
    (("up", "/", "down"), "Выбрать пункт"),
    (("Enter",), "Открыть или подтвердить"),
    (("Esc",), "Назад"),
    (("left", "/", "right"), "Изменить настройку, перелистнуть страницу"),
    (("Del",), "В «Статистике»: обнулить или удалить"),
    (("M",), "Плеер. В нём пробел — пауза, Q и E — другой трек, Tab — в «Мою очередь»"),
]
HELP_TITLE = "Если что-то не так"
HELP = [
    ("Игра запустилась, но её не видно", "На клавиатуре: Alt + Tab и выбрать окно игры."),
    ("Игра зависла", "RESET, потом «Выйти из игры». Дальше — «Играть» в меню: она запустится заново."),
    ("Геймпад не отвечает", "Вынуть его из гнезда и вставить снова. На этих страницах видно, какие нажатия доходят."),
    ("Консоль сама отключается", "Воткнуть её кабели в другие разъёмы компьютера — надёжнее всего в те, что сзади."),
    ("Геймпада нет под рукой", "Подойдут клавиатура или мышь — см. прошлую страницу."),
]
CAPTION = "Нажмите любую кнопку — она загорится"
MOUSE_CAPTION = ("Сдвиньте мышь — появится курсор.", "Подсказки внизу экрана тоже нажимаются.")

LINE = argb(170, 190, 215, 250)        # контуры
LINE_DIM = argb(105, 190, 215, 250)
BODY = argb(255, 13, 24, 54)
RELIEF = argb(255, 20, 35, 72)         # кнопки и основания стиков чуть светлее корпуса
LIT_LINE = argb(255, 232, 242, 255)    # кнопки, о которых говорит страница
LIT_FILL = argb(255, 44, 82, 158)
GLOW = argb(255, 150, 205, 255)        # нажатая сейчас
DARK = argb(255, 10, 20, 48)           # знак на ней
TEXT = argb(255, 240, 246, 255)
TEXT_SOFT = argb(235, 232, 240, 255)
HINT = argb(170, 200, 215, 240)
SIGNS = {"triangle": argb(235, 86, 214, 170), "circle": argb(235, 246, 108, 112),
         "cross": argb(235, 132, 178, 242), "square": argb(235, 236, 132, 214)}  # цвета, как на настоящем

# Правая половина контура (левая — её отражение): кривые Безье от середины верха до середины низа.
HALF = [(0, 28.5), (8, 28.5), (17, 28), (24, 28.5), (31, 29), (35, 39.5), (47, 39.5), (61, 39.5), (69.5, 30),
        (72, 17), (75, 3), (80, -14), (80.5, -30), (81, -42), (76, -50), (67.5, -50), (59, -50), (54.5, -43),
        (51, -34), (47.5, -25), (43, -19.5), (35, -18.5), (32, -22), (26.5, -24.5), (19.5, -24.5),
        (11, -24.5), (8, -17.5), (0, -17.5)]
PAD, SIGN = (-46.5, 13.5), (46.5, 13.5)  # середины крестовины и кнопок со знаками
STICKS = ((-19.5, -11.0), (19.5, -11.0))
STICK_BASE, STICK_CAP, STICK_WAY = 12.0, 8.8, 3.4
SHOULDERS = {"l1": (-47, 42.0, 30, 9.5), "l2": (-47, 53.0, 25, 9.5), "r1": (47, 42.0, 30, 9.5), "r2": (47, 53.0, 25, 9.5)}
ARROWS = {"up": (0, 1), "down": (0, -1), "left": (-1, 0), "right": (1, 0)}
FACE = {"triangle": (0, 1), "cross": (0, -1), "square": (-1, 0), "circle": (1, 0)}
FACE_WAY, FACE_R = 12.0, 5.9
SMALL = {SELECT: (-11.5, 14.0), START: (11.5, 14.0)}
PAD_WIDTH, PAD_TOP, PAD_BOTTOM = 162.0, 58.0, -50.0
# Мышь: правая половина контура, как HALF, и правая кнопка (левая — её отражение)
MOUSE_HALF = [(0, 50), (19, 50), (30, 37), (31, 17), (33, 2), (33, -12), (31, -23), (28, -42), (14, -50), (0, -50)]
MOUSE_BUTTON = [(0, 50), (19, 50), (30, 37), (31, 17), (31.4, 14), (31.7, 11), (31.9, 8), (20, 4), (8, 3), (0, 3),
                (0, 20), (0, 35), (0, 50)]


def pages() -> list[dict]:
    """Страницы для picker.read()."""
    out = [{"kind": "controls", "heading": heading, "rows": rows, "lit": {k for keys, _t in rows for k in keys}}
           for heading, rows in PAGES]
    out.append({"kind": "controls", "heading": KEYS_TITLE, "rows": KEYS, "lit": set(), "mouse": True})
    out.append({"kind": "controls", "heading": HELP_TITLE, "help": HELP, "lit": set()})
    return out


class PadPicture:
    """Рисунок геймпада: неподвижная часть — в слой страницы, нажатые кнопки и стики — в каждый кадр."""

    FADE = 0.22  # отпущенная кнопка гаснет не сразу: короткое нажатие тоже видно

    def __init__(self):
        self.light: dict[str, float] = {}
        self.sticks = [[0.0, 0.0], [0.0, 0.0]]

    def follow(self, state, dt: float) -> None:
        """state — gamepad.PadState (или None): зажатые кнопки и положение стиков."""
        held = state.held if state is not None else ()
        for name in list(self.light):
            self.light[name] = max(0.0, self.light[name] - dt / self.FADE)
        for name in held:
            self.light[name] = 1.0
        k = 1 - math.exp(-28 * dt)
        for stick, target in zip(self.sticks, (state.left, state.right) if state is not None else ((0, 0), (0, 0))):
            stick[0] += (target[0] - stick[0]) * k
            stick[1] += (target[1] - stick[1]) * k

    # --- неподвижное ----------------------------------------------------------

    def base(self, g, cx: float, cy: float, k: float, lit: set[str], logo=None) -> None:
        """Нарисовать геймпад: середина в точке (cx, cy), k точек экрана в миллиметре, lit — выделенные кнопки."""
        at = lambda x, y: (cx + x * k, cy - y * k)  # noqa: E731
        pen = max(1.2, 0.62 * k)
        for name, (x, y, w, h) in sorted(SHOULDERS.items(), reverse=True):  # L2 и R2 — позади L1 и R1
            on = name in lit
            px, py = at(x - w / 2, y + h / 2)
            g.rounded(px, py, w * k, h * k, 3.2 * k, fill=LIT_FILL if on else RELIEF,
                      outline=LIT_LINE if on else LINE, width=pen)
            g.text(name.upper(), g.font(SEMILIGHT, 5.6 * k), LIT_LINE if on else LINE, px, py + 0.4 * k, w * k,
                   h * k, gdip.ALIGN_CENTER)
        right = [at(x, y) for x, y in HALF]
        left = [at(-x, y) for x, y in reversed(HALF)]
        g.shape(right + left[1:], fill=BODY, outline=LINE, width=pen * 1.25)
        for x, y in (PAD, SIGN):
            g.ellipse(LINE_DIM, *at(x, y), 20.5 * k, width=pen * 0.7)
        for name, (dx, dy) in ARROWS.items():
            self._arrow(g, at, k, name, LIT_FILL if name in lit else RELIEF, LIT_LINE if name in lit else LINE, pen)
        for name in FACE:
            on = name in lit
            x, y = self._face(name)
            g.ellipse(LIT_FILL if on else RELIEF, *at(x, y), FACE_R * k)
            g.ellipse(LIT_LINE if on else LINE_DIM, *at(x, y), FACE_R * k, width=pen)
            sign(g, name, *at(x, y), 2.9 * k, SIGNS[name], max(1.2, 0.8 * k))
        for name, (x, y) in SMALL.items():
            on = name in lit
            self._small(g, at, k, name, LIT_FILL if on else RELIEF, LIT_LINE if on else LINE, pen)
            px, py = at(x - 12, y + 9.2)
            g.text(name.upper(), g.font(SEMILIGHT, 4.3 * k), LIT_LINE if on else HINT, px, py, 24 * k, 6 * k,
                   gdip.ALIGN_CENTER)
        if logo is not None:
            lw, lh = logo.size()
            w = 24 * k
            px, py = at(-12, 5.5)
            g.image(logo, round(px), round(py), round(w), round(lh * w / lw))
        for x, y in STICKS:
            g.ellipse(RELIEF, *at(x, y), STICK_BASE * k)
            g.ellipse(LINE, *at(x, y), STICK_BASE * k, width=pen)

    @staticmethod
    def _face(name: str) -> tuple[float, float]:
        dx, dy = FACE[name]
        return SIGN[0] + dx * FACE_WAY, SIGN[1] + dy * FACE_WAY

    @staticmethod
    def _arrow(g, at, k: float, name: str, fill: int, line: int | None, pen: float) -> None:
        """Кнопка крестовины: пятиугольник остриём к середине."""
        dx, dy = ARROWS[name]
        far, near, tip, half = 15.5, 7.2, 2.6, 4.6
        points = []
        for along, side in ((far, -half), (far, half), (near, half), (tip, 0), (near, -half)):
            points.append(at(PAD[0] + dx * along - dy * side, PAD[1] + dy * along + dx * side))
        g.polygon(points, fill=fill, outline=line, width=pen)

    @staticmethod
    def _small(g, at, k: float, name: str, fill: int, line: int | None, pen: float) -> None:
        x, y = SMALL[name]
        if name == SELECT:
            px, py = at(x - 3.6, y + 1.9)
            g.rounded(px, py, 7.2 * k, 3.8 * k, 1.0 * k, fill=fill, outline=line, width=pen)
        else:
            g.polygon([at(x - 3.2, y + 2.7), at(x + 3.8, y), at(x - 3.2, y - 2.7)], fill=fill, outline=line, width=pen)

    # --- живое ------------------------------------------------------------------

    def live(self, g, cx: float, cy: float, k: float, alpha: float) -> None:
        """Стики и свет нажатых кнопок поверх неподвижного рисунка."""
        at = lambda x, y: (cx + x * k, cy - y * k)  # noqa: E731
        a = lambda color, part=1.0: (color & 0x00FFFFFF) | (round((color >> 24) * alpha * part) << 24)  # noqa: E731
        pen = max(1.2, 0.62 * k)
        for (x, y), (mx, my), name in zip(STICKS, self.sticks, ("l3", "r3")):
            px, py = at(x + mx * STICK_WAY, y + my * STICK_WAY)
            moved = min(1.0, math.hypot(mx, my))
            on = max(self.light.get(name, 0.0), moved * 0.55 if moved > 0.25 else 0.0)
            g.ellipse(a(RELIEF), px, py, STICK_CAP * k)
            if on:
                g.ellipse(a(GLOW, 0.75 * on), px, py, STICK_CAP * k)
            g.ellipse(a(LINE), px, py, STICK_CAP * k, width=pen)
            g.ellipse(a(LINE_DIM), px, py, STICK_CAP * 0.68 * k, width=pen * 0.8)
        for name, power in self.light.items():
            if power <= 0.0 or name in ("l3", "r3"):
                continue
            fill = a(GLOW, 0.8 * power)
            if name in SHOULDERS:
                x, y, w, h = SHOULDERS[name]
                for part, wide in ((0.10, 3.2), (0.14, 1.6)):
                    g.rounded(*at(x - w / 2 - wide, y + h / 2 + wide), (w + 2 * wide) * k, (h + 2 * wide) * k,
                              (3.2 + wide) * k, fill=a(GLOW, part * power))
                g.rounded(*at(x - w / 2, y + h / 2), w * k, h * k, 3.2 * k, fill=fill)
                px, py = at(x - w / 2, y + h / 2)
                g.text(name.upper(), g.font(SEMILIGHT, 5.6 * k), a(DARK, power), px, py + 0.4 * k, w * k, h * k,
                       gdip.ALIGN_CENTER)
            elif name in FACE:
                px, py = at(*self._face(name))
                self._halo(g, px, py, 10 * k, a, power)
                g.ellipse(fill, px, py, FACE_R * k)
                sign(g, name, px, py, 2.9 * k, a(DARK, power), max(1.2, 0.95 * k))
            elif name in ARROWS:
                dx, dy = ARROWS[name]
                self._halo(g, *at(PAD[0] + dx * 10, PAD[1] + dy * 10), 10 * k, a, power)
                self._arrow(g, at, k, name, fill, None, pen)
            elif name in SMALL:
                self._halo(g, *at(*SMALL[name]), 8 * k, a, power)
                self._small(g, at, k, name, fill, None, pen)

    @staticmethod
    def _halo(g, x: float, y: float, r: float, a, power: float) -> None:
        for part, size in ((0.10, 1.0), (0.12, 0.78)):
            g.ellipse(a(GLOW, part * power), x, y, r * size)


def sign(g, name: str, x: float, y: float, r: float, color: int, pen: float) -> None:
    """Знак кнопки: △ ○ ✕ □ (рисуем сами — не во всех шрифтах они есть)."""
    if name == "circle":
        g.ellipse(color, x, y, r, width=pen)
    elif name == "cross":
        d = r * 0.86
        g.line(color, x - d, y - d, x + d, y + d, pen)
        g.line(color, x - d, y + d, x + d, y - d, pen)
    elif name == "square":
        d = r * 0.86
        g.polygon([(x - d, y - d), (x + d, y - d), (x + d, y + d), (x - d, y + d)], outline=color, width=pen)
    elif name == "triangle":
        g.polygon([(x, y - r * 1.08), (x + r * 1.04, y + r * 0.72), (x - r * 1.04, y + r * 0.72)], outline=color,
                  width=pen)
    else:  # стрелка крестовины
        dx, dy = ARROWS[name]
        tip = (x + dx * r * 0.8, y - dy * r * 0.8)
        for side in (-1, 1):
            g.line(color, *tip, x - dx * r * 0.35 - dy * side * r * 0.85, y + dy * r * 0.35 - dx * side * r * 0.85, pen)


def place(width: int, height: int, s: float) -> tuple[float, float, float]:
    """Где на странице геймпад: середина и сколько точек экрана в миллиметре."""
    left, right = reader.IMG_X * s, width - 80 * s
    k = min(reader.IMG_W * s, right - left) / PAD_WIDTH * 0.97
    return (left + right) / 2, 356 * s + (PAD_TOP + PAD_BOTTOM) / 2 * k, k


def draw_page(g, width: int, height: int, s: float, page: dict, picture: PadPicture, logo=None) -> None:
    """Неподвижная часть страницы: слева кнопки и что они делают, справа геймпад."""
    x, right = reader.TEXT_X * s, (reader.TEXT_X + reader.TEXT_W + 25) * s
    g.text(page["heading"], g.font(LIGHT, 40 * s), TEXT, x, reader.HEAD_Y * s, reader.TEXT_W * s, reader.HEAD_H * s)
    if page.get("help"):
        _help(g, s, x, page["help"])
    else:
        _rows(g, s, x, right, page["rows"], caps=bool(page.get("mouse")))
    cx, cy, k = place(width, height, s)
    if page.get("mouse"):
        _mouse(g, s, cx, 330 * s)
        return
    picture.base(g, cx, cy, k, page.get("lit") or set(), logo)
    g.text(CAPTION, g.font(LIGHT, 20 * s), HINT, cx - 300 * s, cy - PAD_BOTTOM * k + 16 * s, 600 * s, 32 * s,
           gdip.ALIGN_CENTER)


def _mouse(g, s: float, cx: float, cy: float) -> None:
    """Мышь и что делают её кнопки: слова — сбоку и сверху, от них к кнопкам идут тонкие линии."""
    k, pen = 2.05 * s, max(1.2, 1.7 * s)
    at = lambda x, y: (cx + x * k, cy - y * k)  # noqa: E731
    g.shape([at(x, y) for x, y in MOUSE_HALF] + [at(-x, y) for x, y in reversed(MOUSE_HALF)][1:], fill=BODY,
            outline=LINE, width=pen * 1.25)
    for side in (-1, 1):
        g.shape([at(side * x, y) for x, y in MOUSE_BUTTON], fill=LIT_FILL, outline=LIT_LINE, width=pen)
    g.rounded(*at(-4.5, 39), 9 * k, 20 * k, 4.5 * k, fill=BODY, outline=LIT_LINE, width=pen)
    big, small = g.font(SEMILIGHT, 25 * s), g.font(LIGHT, 19 * s)
    for word, note, dot, end, x, y, align in (
            ("Выбрать", "левая кнопка", (-17, 25), (-44, 25), -46, 25, gdip.ALIGN_FAR),
            ("Назад", "правая кнопка", (17, 25), (44, 25), 46, 25, gdip.ALIGN_NEAR),
            ("Листать", "колёсико", (0, 34), (0, 60), 0, 76, gdip.ALIGN_CENTER)):
        g.line(LINE, *at(*dot), *at(*end), max(1.0, 1.3 * s))
        g.ellipse(LIT_LINE, *at(*dot), 3.2 * s)
        px, py = at(x, y)
        left = px - {gdip.ALIGN_FAR: 200, gdip.ALIGN_NEAR: 0, gdip.ALIGN_CENTER: 100}[align] * s
        g.text(word, big, TEXT, left, py - 25 * s, 200 * s, 30 * s, align)
        g.text(note, small, HINT, left, py + 3 * s, 200 * s, 24 * s, align)
    for i, line in enumerate(MOUSE_CAPTION):
        g.text(line, g.font(LIGHT, 20 * s), HINT, cx - 300 * s, cy + 56 * k + i * 27 * s, 600 * s, 32 * s,
               gdip.ALIGN_CENTER)


def _help(g, s: float, x: float, items) -> None:
    title, body = g.font(SEMILIGHT, 23 * s), g.font(LIGHT, 21 * s)
    y = (reader.TEXT_TOP + 10) * s
    for question, answer in items:
        g.text(question, title, TEXT, x, y, reader.TEXT_W * s, 30 * s)
        h = g.paragraph_height(answer, body, reader.TEXT_W * s)
        g.paragraph(answer, body, HINT, x, y + 31 * s, reader.TEXT_W * s, h + 4 * s)
        y += 31 * s + h + 13 * s


def _rows(g, s: float, x: float, right: float, rows, caps: bool = False) -> None:
    """Строки «кнопки — что делают»: у всех строк текст начинается с одного места. caps — это клавиши."""
    keys_w = max(_keys(g, s, x, 0, keys, draw=False) for keys, _text in rows) - x
    text_x = x + keys_w + 24 * s
    font = g.font(LIGHT, 22 * s)
    heights = [max(34 * s, g.paragraph_height(text, font, right - text_x)) for _keys_, text in rows]
    room = (reader.TEXT_BOTTOM - reader.TEXT_TOP - 14) * s
    gap = min(26 * s, max(8 * s, (room - sum(heights)) / max(1, len(rows) - 1)))
    y = (reader.TEXT_TOP + 14) * s
    for (keys, text), h in zip(rows, heights):
        _keys(g, s, x, y + 17 * s, keys, caps=caps)
        one = g.paragraph_height("А", font, 500 * s)
        g.paragraph(text, font, TEXT_SOFT, text_x, y + 17 * s - one / 2, right - text_x, h + 4 * s)
        y += h + gap


def _keys(g, s: float, x: float, cy: float, keys, draw: bool = True, caps: bool = False) -> float:
    """Ряд кнопок-«таблеток», как в подсказках меню. Возвращает, где он кончается."""
    font, pen, h = g.font(SEMILIGHT, 19 * s), max(1.5, 1.8 * s), 32 * s
    for key in keys:
        if key in "+/":
            w = (24 if key == "+" else 38) * s
            if draw:
                g.text(key if key == "+" else "или", g.font(LIGHT, (22 if key == "+" else 17) * s), HINT, x, cy - h / 2,
                       w, h, gdip.ALIGN_CENTER)
            x += w
            continue
        word = "" if key in FACE or key in ARROWS else key.upper() if key in SHOULDERS or key in SMALL else key
        w = max(38 * s, g.measure(word, font) + 14 * s) if word else h
        if draw and word:
            g.rounded(x, cy - h / 2, w, h, 9 * s, fill=LIT_FILL, outline=LIT_LINE, width=pen)
            g.text(word, font, TEXT, x, cy - h / 2 + 1.5 * s, w, h, gdip.ALIGN_CENTER)
        elif draw:
            if caps:
                g.rounded(x, cy - h / 2, w, h, 9 * s, fill=LIT_FILL, outline=LIT_LINE, width=pen)
            else:
                g.ellipse(LIT_FILL, x + w / 2, cy, h / 2)
                g.ellipse(LIT_LINE, x + w / 2, cy, h / 2, width=pen)
            sign(g, key, x + w / 2, cy, 7.4 * s, SIGNS.get(key, TEXT), max(1.6, 2.2 * s))
        x += w
    return x
