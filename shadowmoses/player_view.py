"""Плеер во всей красе: коробка альбома с диском, эквалайзер под звук трека и вид «Сейчас играет».

Картинки и разобранный звук — в папке System/theme/player (их делает отдельный скрипт оформления):
  albums/ — коробки альбомов и кадры дисков, устроены как theme/covers (см. covers.py). Имя — название альбома
            маленькими буквами через «_» (metal_gear_solid_4), any — для музыки без своей обложки;
            в covers.json ещё accent — цвет альбома, а в albums/glow — свет за коробкой: glow — где он
            относительно картинки, solid — место, которое коробка закрывает целиком (там его не рисуем);
  sound/  — эквалайзер каждого трека (spectrum.py).
Нет папки — работает прежняя карточка плеера (splash.Painter._player_card). На ней же меню остаётся до
перезапуска, если здесь случилась ошибка: плеер не должен мешать играть.

Два вида: рядом со списком треков и на весь экран (его включает picker.py, когда кнопки не трогают).
Рисование — в два приёма: back() накладывает готовые картинки через GDI, ещё под списком,
front() поверх пишет текст через GDI+.
"""

from __future__ import annotations

import json
import logging
import math
import re
from pathlib import Path

from . import gdip, mouse, wic
from .covers import DISC_OUT, ROLL, Covers, DiscDecoder
from .gdip import argb
from .splash import (AC_SRC_ALPHA, AC_SRC_OVER, BLENDFUNCTION, HINT_COLOR, LIGHT, REF_W, SEEK_FLASH, SEEK_LABEL,
                     SEMILIGHT, TEXT, DibImage, _mul_alpha, alpha_blend, clock, ease, ease_out, gdi32,
                     msimg32, scale)

log = logging.getLogger(__name__)

SHOW = 0.38                  # секунды: плеер проявляется и гаснет (вместе со списком)
VIEW = 0.95                  # переход от списка к виду на весь экран и обратно
BLUE = argb(255, 111, 168, 255)
COLUMNS = 64                 # столбиков на экран: в середине басы, к краям — верха
LOW, HIGH = 118, 204         # самый высокий столбик рядом со списком и на весь экран (в единицах 1280 × 720)
SHADE = (618, 74, 0.72)      # тёмная полоса под подсказками кнопок: верх, высота, плотность в середине
SHADE_W, SHADE_FADE = 1056, 116   # её длина от правого края экрана; столько слева она сходит на нет
SETTLE = 0.45                # за столько секунд столбики ложатся на паузе и встают после неё
CARD_W = 380                 # ширина колонки справа от списка
SIDE_ZOOM, SIDE_Y = 0.64, 243   # коробка рядом со списком: размер (от полного) и середина по высоте
WIDE_X, WIDE_Y = 372, 312       # она же на весь экран
WIDE_TEXT, WIDE_W = 706, 494    # колонка текста на весь экран
WAVE_Y, WAVE_H, CHIPS_Y = 470, 44, 566  # в этой колонке: форма трека и режимы под ней
# режимы: что включают, какой кнопкой (picker.read_controls), как она подписана на геймпаде и на клавиатуре
CHIPS = (("shuffle", "select", ("SELECT", 66), ("S", 26), "вперемешку"),
         ("repeat_one", "l2", ("L2", 34), ("R", 26), "повтор трека"))


def album_key(album: str) -> str:
    """«Metal Gear Solid 4» → metal_gear_solid_4: так называются картинки альбома."""
    return re.sub(r"[\W_]+", "_", album.lower()).strip("_")


def color_of(text: str) -> int:
    """#RRGGBB → цвет."""
    value = int(text.lstrip("#"), 16)
    return argb(255, value >> 16 & 255, value >> 8 & 255, value & 255)


def lighter(color: int, k: float) -> int:
    parts = [color >> shift & 255 for shift in (16, 8, 0)]
    return argb(color >> 24 & 255, *(round(v + (255 - v) * k) for v in parts))


def faded(color: int, alpha: float) -> int:
    return color & 0xFFFFFF | round(255 * alpha) << 24


def piece(dc, x: int, y: int, w: int, h: int, src: DibImage, left: int, top: int, alpha: float) -> None:
    """Наложить кусок картинки."""
    a = round(255 * min(1.0, alpha))
    if a > 0 and w > 0 and h > 0:
        msimg32.AlphaBlend(dc, x, y, w, h, src.dc, left, top, w, h, BLENDFUNCTION(AC_SRC_OVER, 0, a, AC_SRC_ALPHA))


# --- коробка альбома -----------------------------------------------------------

class Platter(DiscDecoder):
    """Диск, который на паузе плавно останавливается, а потом так же раскручивается."""

    INERTIA = 0.45

    def __init__(self, *args):
        super().__init__(*args)
        self._turning = (0.0, 0.0, 1.0, 1.0)  # с какого момента; отставание к нему; скорость тогда; скорость, к которой идёт

    def spin(self, on: bool, now: float) -> None:
        target = 1.0 if on else 0.0
        if target != self._turning[3]:
            self._turning = (now, self.lag(now), self.speed(now), target)

    def speed(self, now: float) -> float:
        since, _lag, before, target = self._turning
        return target + (before - target) * math.exp(-max(0.0, now - since) / self.INERTIA)

    def lag(self, now: float) -> float:
        """На сколько секунд вращения диск отстал, пока стоял."""
        since, lag, before, target = self._turning
        t = max(0.0, now - since)
        return lag + (1 - target) * t - (before - target) * self.INERTIA * (1 - math.exp(-t / self.INERTIA))

    def index(self, now: float) -> int:
        t = max(0.0, now - self.started)
        return int((t + ROLL * ease_out(t / DISC_OUT) - self.lag(now)) * self.fps) % len(self.frames)


class CaseImage(DibImage):
    """Коробка и свет за ней."""

    glow: DibImage | None = None

    def close(self) -> None:
        if self.glow is not None:
            self.glow.close()
            self.glow = None
        super().close()


class Cases(Covers):
    """Коробки альбомов: те же, что у игр, но стоят, где скажут, и диск крутится, только пока играет музыка."""

    IMAGE, DISC = CaseImage, Platter

    def __init__(self, folder: Path, zoom: float):
        super().__init__(folder)
        self.zoom = zoom
        self._at = (0.0, 0.0)
        self.accents: dict[str, int] = {}
        self.glow = self.solid = None  # свет за коробкой и место, где его не видно: [x, y, ширина, высота], [x, y, x, y]
        try:
            raw = json.loads((folder / "covers.json").read_text(encoding="utf-8-sig"))
            self.accents = {str(name).lower(): color_of(value) for name, value in raw.get("accent", {}).items()}
            if "glow" in raw and "solid" in raw:
                self.glow, self.solid = [int(v) for v in raw["glow"][:4]], [int(v) for v in raw["solid"][:4]]
        except (OSError, ValueError, TypeError, AttributeError) as e:
            log.warning("Цвета альбомов: %s", e)

    def show(self, dc, s: float, x: float, y: float, name: str | None, spinning: bool, now: float, k: float,
             light: float) -> None:
        """Коробка name серединой в точке (x, y); light — яркость света за ней."""
        self._at = (x, y)
        z = s * self.zoom / self.shelf.unit if self.shelf.boxes else 0
        self._follow((name, round(self.shelf.width * z), round(self.shelf.height * z)) if name else None, now)
        for box in self._shown:
            if box.disc is not None:
                box.disc.spin(spinning, now)
            alpha = k * box.alpha(now)
            if alpha > 0.001:
                if box.image.glow is not None:
                    # диск ещё не выехал — его место светиться не должно
                    ready = 1.0 if box.disc is None else ease((now - box.disc.started) / DISC_OUT)
                    left, top = self._corner(0, s, box, now)
                    size = box.key[1] / self.shelf.width
                    alpha_blend(dc, left + round(self.glow[0] * size), top + round(self.glow[1] * size),
                                box.image.glow, alpha * light * ready)
                self._paint(dc, 0, s, box, now, alpha)

    def _middle(self, width: int, s: float) -> tuple[float, float]:
        return self._at

    def _load(self, name: str, width: int, height: int) -> DibImage | None:
        image = super()._load(name, width, height)
        path = self.shelf.boxes[name].parent / "glow" / f"{name}.png"
        if image is not None and self.glow is not None and path.is_file():
            k = width / self.shelf.width
            w, h = round(self.glow[2] * k), round(self.glow[3] * k)
            glow = DibImage(w, h)
            try:
                with wic.open_image(path.read_bytes(), premultiplied=True) as png:
                    png.read(glow.bits, w, h)
                left, top = (math.ceil((self.solid[i] - self.glow[i]) * k) + 1 for i in (0, 1))
                right, bottom = (math.floor((self.solid[i + 2] - self.glow[i]) * k) - 1 for i in (0, 1))
                if 0 < left < right < w and 0 < top < bottom < h:  # за самой коробкой свет не виден — не рисуем
                    glow.parts = [(0, 0, w, top), (0, top, left, bottom), (right, top, w, bottom), (0, bottom, w, h)]
                image.glow = glow
            except Exception as e:
                log.warning("Свет %s: %s", name, e)
                glow.close()
        return image


# --- плеер ------------------------------------------------------------------

class PlayerView:
    def __init__(self, painter, folder: Path):
        self.painter = painter
        self.side, self.wide = Cases(folder / "albums", SIDE_ZOOM), Cases(folder / "albums", 1.0)
        self.accents = self.side.accents
        self.on = False       # просят вид на весь экран
        self.k = 0.0          # плеер виден (0 … 1)
        self.view = 0.0       # 0 — список, 1 — весь экран
        self.energy = 0.0     # столбики: 0 — лежат (пауза), 1 — в полный рост
        self._columns: dict[tuple, DibImage] = {}
        self._shade: DibImage | None = None
        self._waves: dict[tuple, DibImage] = {}

    # --- что видно ------------------------------------------------------------

    def follow(self, shown: bool, playing: bool, dt: float) -> None:
        """Шагнуть к тому, что просят: плеер открыт или закрыт, список или весь экран, играет или пауза."""
        def step(value: float, target: bool, time: float) -> float:
            return min(1.0, value + dt / time) if target else max(0.0, value - dt / time)
        self.k = step(self.k, shown, SHOW)
        self.view = step(self.view, self.on and shown, VIEW)
        if self.k == 0.0:
            self.view = 0.0
        self.energy = step(self.energy, playing, SETTLE)

    @property
    def list_k(self) -> float:
        """Насколько виден список с карточкой: на весь экран он гаснет первым."""
        return 1 - ease(self.view / 0.45)

    @property
    def wide_k(self) -> float:
        return ease((self.view - 0.40) / 0.60)

    def sleep(self) -> None:
        """Окно спрятано: в следующий раз плеер проявится заново, а не догорит поверх другого меню."""
        self.k = self.view = 0.0
        self._rest()

    def _rest(self) -> None:
        self.side.sleep()
        self.wide.sleep()

    def close(self) -> None:
        self.side.close()
        self.wide.close()

    # --- под списком: свет, эквалайзер, коробка, форма трека -----------------------

    def _case(self, info: dict) -> str | None:
        """Чья коробка: альбома, а если у музыки нет даже своей обложки — общая. None — обложка есть, коробки нет."""
        shelf = self.side.shelf
        return shelf.find([album_key(info.get("album") or "")]) or (None if info.get("cover") else shelf.find(["any"]))

    def _accent(self, info: dict) -> int:
        return self.accents.get(album_key(info.get("album") or ""), self.accents.get("any", BLUE))

    def _card_x(self, width: int, s: float) -> float:
        """Левый край колонки справа от списка: на обычном экране — как у прежней карточки, на широком — в середине
        свободного места."""
        return (760 * s + width - 80 * s) / 2 - (CARD_W / 2 - 30) * s

    def back(self, dc, width: int, height: int, info: dict | None, now: float, k: float) -> None:
        shown = ease(self.k) * k
        if info is None or shown <= 0.001:
            self._rest()
            return
        s = scale(width, height)
        levels, tops = self._levels(info, now)
        bass = sum(levels[:5]) / len(levels[:5])
        color = self._accent(info)
        side, wide = shown * self.list_k, shown * self.wide_k
        name = self._case(info)
        self._equalizer(dc, width, height, s, levels, tops, color, shown)
        if side > 0.001:  # столбики за подсказками кнопок гаснут, чтобы надписи читались
            shade = self._shade_image(min(width, round(SHADE_W * s)), round(SHADE[1] * s), round(SHADE_FADE * s))
            alpha_blend(dc, width - shade.width, height - round((720 - SHADE[0]) * s), shade, side)  # подсказки — от низа
        x, spinning = self._card_x(width, s) + round(16 * s * (1 - ease(self.k))), not info.get("paused")
        # коробка следующего вида готовится, пока гаснет прежний: к своему появлению она уже распакована
        if side > 0.001 or not self.on:
            self.side.show(dc, s, x + CARD_W / 2 * s, SIDE_Y * s, name, spinning, now, side, 0.22 + 0.78 * bass)
            self._wave(dc, round(x), round(470 * s), round(CARD_W * s), round(44 * s), s, info, color, side)
        else:
            self.side.sleep()
        if wide > 0.001 or self.on:
            left = (width - REF_W * s) / 2
            self.wide.show(dc, s, left + WIDE_X * s, WIDE_Y * s, name, spinning, now, wide, 0.22 + 0.78 * bass)
            self._wave(dc, round(left + WIDE_TEXT * s), round(self._wide_wave_y * s), round(WIDE_W * s), round(66 * s),
                       s, info, color, wide)
        else:
            self.wide.sleep()

    def _shade_image(self, w: int, h: int, fade: int) -> DibImage:
        if self._shade is None or (self._shade.width, self._shade.height) != (w, h):
            if self._shade is not None:
                self._shade.close()
            self._shade = DibImage(w, h)
            edge, step = round(h * 0.30), max(1, fade // 24)
            with gdip.Graphics.on_image(self._shade.gp) as g:
                g.clear(0)
                for x in [*range(0, fade, step), fade]:  # слева полоса проступает постепенно: полосками шириной step
                    k, part = (ease(x / fade), min(step, fade - x)) if x < fade else (1.0, w - fade)
                    full, none = argb(round(255 * SHADE[2] * k), 5, 12, 38), argb(0, 5, 12, 38)
                    g.gradient_rect(x, 0, part, edge, none, full, horizontal=False)
                    g.fill_rect(full, x, edge, part, h - 2 * edge)
                    g.gradient_rect(x, h - edge, part, edge, full, none, horizontal=False)
            gdi32.GdiFlush()
        return self._shade

    _wide_wave_y = 372.0  # форма трека на весь экран — под названием и альбомом

    def _levels(self, info: dict, now: float) -> tuple[list[float], list[float]]:
        sound = info.get("sound")
        k = ease(self.energy)
        if sound is not None:
            levels = sound.levels(info["elapsed"])
            return [v * k for v in levels], [v * k for v in sound.peaks(info["elapsed"], levels)]
        # звук этого трека не разобран: спокойная волна, под музыку она не подделывается
        levels = [k * (0.13 + 0.06 * math.sin(now * 1.3 + i * 0.42) + 0.04 * math.sin(now * 0.7 - i * 0.77))
                  for i in range(COLUMNS // 2)]
        return levels, levels

    def _column(self, w: int, h: int, color: int) -> DibImage:
        """Столбик во всю высоту: сверху яркий, книзу тает — подсказки кнопок под ним остаются читаемыми."""
        key = (w, h, color)
        if key not in self._columns:
            while len(self._columns) > 6:
                self._columns.pop(next(iter(self._columns))).close()
            image = self._columns[key] = DibImage(w, h)
            with gdip.Graphics.on_image(image.gp) as g:
                g.clear(0)
                knee = max(1, round(h * 0.30))
                g.gradient_rect(0, 0, w, knee, faded(lighter(color, 0.45), 0.92), faded(color, 0.62), horizontal=False)
                g.gradient_rect(0, knee, w, h - knee, faded(color, 0.62), faded(color, 0.05), horizontal=False)
            gdi32.GdiFlush()
        return self._columns[key]

    def _equalizer(self, dc, width, height, s, levels, tops, color, alpha) -> None:
        """Столбики по низу всего экрана: в середине басы, к краям — верха, половины зеркальны."""
        view = ease(self.view)
        full = round((LOW + (HIGH - LOW) * view) * s)
        step = width / COLUMNS
        w = max(2, round(step * 0.64))
        column = self._column(w, round(HIGH * s), color)
        cap = max(2, round(2 * s))
        strength = alpha * (0.55 + 0.40 * view)
        half = COLUMNS // 2
        for i in range(half):
            band = min(len(levels) - 1, i * len(levels) // half)
            h = max(cap, round(full * min(1.0, levels[band])))
            top = height - round(full * min(1.0, tops[band])) - 2 * cap
            for n in (half + i, half - 1 - i):
                x = round(n * step + (step - w) / 2)
                piece(dc, x, height - h, w, h, column, 0, 0, strength)
                if top < height - h - 2 * cap:  # верхушка отстала от столбика и падает
                    piece(dc, x, top, w, cap, column, 0, 0, strength)

    def _wave(self, dc, x: int, y: int, w: int, h: int, s: float, info: dict, color: int, alpha: float) -> None:
        """Форма трека вместо полосы прогресса: сыгранное яркое, остальное тусклое."""
        sound = info.get("sound")
        if sound is None or not info.get("length"):
            return
        cut = round(w * min(1.0, info["elapsed"] / info["length"]))
        for played, left, right in ((True, 0, cut), (False, cut, w)):
            piece(dc, x + left, y, right - left, h, self._wave_image(sound, w, h, s, color, played), left, 0, alpha)

    def _wave_image(self, sound, w: int, h: int, s: float, color: int, played: bool) -> DibImage:
        key = (id(sound), w, h, played)
        if key not in self._waves:
            while len(self._waves) >= 4:
                self._waves.pop(next(iter(self._waves))).close()
            image = self._waves[key] = DibImage(w, h)
            bar, step = max(2, round(2.6 * s)), max(3, round(4.2 * s))
            count = w // step
            fill = lighter(color, 0.35) if played else argb(74, 215, 228, 255)
            with gdip.Graphics.on_image(image.gp) as g:
                g.clear(0)
                for i in range(count):
                    a, b = i * len(sound.shape) // count, max(1, (i + 1) * len(sound.shape) // count)
                    part = sound.shape[a:max(b, a + 1)]
                    size = max(bar, round(h * sum(part) / len(part)))
                    g.fill_rect(fill, i * step, (h - size) // 2, bar, size)
            image.sound = sound  # пока жива картинка, id звука не достанется другому треку
            gdi32.GdiFlush()
        return self._waves[key]

    # --- поверх: текст ---------------------------------------------------------

    def front(self, g, width: int, height: int, info: dict | None, now: float, k: float) -> None:
        shown = ease(self.k) * k
        if info is None or shown <= 0.001:
            return
        s = scale(width, height)
        side, wide = shown * self.list_k, shown * self.wide_k
        if side > 0.01:
            self._side_text(g, s, self._card_x(width, s) + round(16 * s * (1 - ease(self.k))), info, now, side)
        if wide > 0.01:
            self._wide_text(g, s, (width - REF_W * s) / 2 + WIDE_TEXT * s, info, now, wide)

    def _side_text(self, g, s, x, info, now, alpha) -> None:
        a = lambda color: _mul_alpha(color, alpha)  # noqa: E731
        w = CARD_W * s
        if self._case(info) is None:  # у альбома есть обложка, но нет коробки (свою музыку добавили сами)
            self._flat_cover(g, s, round(x + 65 * s), round((SIDE_Y - 125) * s), round(250 * s), info, alpha)
        elif info.get("paused"):
            self._pause(g, s, x + 143 * s, SIDE_Y * s, alpha)
        self._line(g, info["title"], SEMILIGHT, 30 * s, a(TEXT), x, 388 * s, w, 40 * s)
        self._line(g, info.get("album", ""), LIGHT, 22 * s, a(HINT_COLOR), x, 427 * s, w, 30 * s)
        self._timeline(g, s, x, WAVE_Y * s, w, WAVE_H * s, info, alpha)
        for key, _press, button, label, left, bw, _right in self._chips(g, s, x):
            self._chip(g, s, left, CHIPS_Y * s, button, bw, label, bool(info.get(key)), info, alpha)

    def _chips(self, g, s, x) -> list[tuple]:
        """Режимы слева направо: (что включает, какой кнопкой, её подпись, слово, левый край, ширина кнопки, правый край)."""
        out = []
        for key, press, pad, keyboard, label in CHIPS:
            button, bw = keyboard if self.painter.keys else pad
            right = x + (bw + 8) * s + g.measure(label, g.font(LIGHT, 20 * s))
            out.append((key, press, button, label, x, bw * s, right))
            x = right + 24 * s
        return out

    # --- мышь -------------------------------------------------------------------

    def buttons(self, g, width: int, s: float) -> list[tuple[float, float, float, float, str]]:
        """Режимы, которые можно нажать мышью: (левый край, верх, правый край, низ, какую кнопку это нажмёт)."""
        if self.k < 0.5 or self.on:
            return []
        return [(left - 10 * s, (CHIPS_Y - 20) * s, right + 10 * s, (CHIPS_Y + 20) * s, press)
                for _key, press, _button, _label, left, _bw, right in self._chips(g, s, self._card_x(width, s))]

    def spot(self, width: int, s: float, x: float, y: float) -> mouse.Spot | None:
        """Щёлкнули по форме трека — на какое место в нём."""
        part = (x - self._card_x(width, s)) / (CARD_W * s)
        if self.k < 0.5 or self.on or not 0 <= part <= 1 or not (WAVE_Y - 8) * s <= y <= (WAVE_Y + WAVE_H + 8) * s:
            return None
        return mouse.Spot(mouse.SEEK, 0, None, part)

    def _wide_text(self, g, s, x, info, now, alpha) -> None:
        a = lambda color: _mul_alpha(color, alpha)  # noqa: E731
        w, title = WIDE_W * s, info["title"]
        if self._case(info) is None:
            self._flat_cover(g, s, round(x - (WIDE_TEXT - 170) * s), round((WIDE_Y - 190) * s), round(380 * s), info, alpha)
        elif info.get("paused"):
            self._pause(g, s, x - (WIDE_TEXT - 298) * s, WIDE_Y * s, alpha)
        # новый трек: название проступает, а не подменяется рывком
        fresh = ease((now - info.get("announce", 0.0)) / 0.6)
        two = g.measure(title, g.font(SEMILIGHT, 46 * s)) > w  # длинное — помельче и в две строки
        top = (190 if two else 222) * s
        self._line(g, "ПАУЗА" if info.get("paused") else "СЕЙЧАС ИГРАЕТ", SEMILIGHT, 18 * s,
                   a(lighter(self._accent(info), 0.25)), x, top, w, 28 * s)
        if two:
            g.paragraph(title, g.font(SEMILIGHT, 38 * s), a(_mul_alpha(TEXT, fresh)), x - 38 / 6 * s, top + 30 * s,
                        w + 38 / 6 * s, 98 * s)
        else:
            self._line(g, title, SEMILIGHT, 46 * s, a(_mul_alpha(TEXT, fresh)), x, top + 28 * s, w, 60 * s)
        self._line(g, info.get("album", ""), LIGHT, 25 * s, a(_mul_alpha(HINT_COLOR, fresh)), x, 322 * s, w, 34 * s)
        self._timeline(g, s, x, self._wide_wave_y * s, w, 66 * s, info, alpha)
        after = "повтор этого трека" if info.get("repeat_one") else info.get("next") or "случайный трек"
        self._line(g, f"Дальше: {after}", LIGHT, 20 * s, a(HINT_COLOR), x, 484 * s, w, 28 * s)

    def _line(self, g, text: str, names, size: float, color: int, x: float, y: float, w: float, h: float) -> None:
        """Строка, которая влезает в ширину и начинается ровно от x: у GDI+ перед первой буквой зазор
        в шестую долю размера, и строки разного размера стояли бы вразнобой."""
        gap = size / 6
        g.text(text, self.painter._fit(g, text, names, size, w), color, x - gap, y, w + gap, h)

    def _timeline(self, g, s, x, y, w, h, info, alpha) -> None:
        """Бегунок на форме трека, время под ней и «+10 с» при перемотке."""
        a = lambda color: _mul_alpha(color, alpha)  # noqa: E731
        since = clock() - info.get("seek_at", 0.0)
        seeking = bool(info.get("seek_total"))
        pulse = max(0.0, 1 - since / SEEK_FLASH) if seeking else 0.0
        if info.get("sound") is None or not info.get("length"):
            self.painter._progress(g, a, x, y + h / 2, w, max(3.0, 5 * s), info, knob=6 * s, pulse=pulse)
        else:
            cx = x + w * min(1.0, info["elapsed"] / info["length"])
            if pulse > 0:
                g.ellipse(a(_mul_alpha(argb(110, 170, 205, 255), pulse)), cx, y + h / 2, 13 * s * (1.6 - 0.6 * pulse))
            g.fill_rect(a(TEXT), round(cx - 1 * s), round(y - 3 * s), max(2, round(2 * s)), round(h + 6 * s))
        small, gap = g.font(LIGHT, 19 * s), 19 / 6 * s
        under = y + h + 5 * s
        g.text(self.painter._clock_text(info["elapsed"]), small, a(HINT_COLOR), x - gap, under, 120 * s, 28 * s)
        if info.get("length"):
            g.text(self.painter._clock_text(info["length"]), small, a(HINT_COLOR), x + w + gap - 120 * s, under,
                   120 * s, 28 * s, gdip.ALIGN_FAR)
        if seeking and since < SEEK_LABEL:
            total = round(info["seek_total"])
            fade = 1 - ease((since - (SEEK_LABEL - 0.35)) / 0.35)
            g.text(f"{'+' if total >= 0 else '−'}{abs(total)} с", g.font(SEMILIGHT, 21 * s), a(_mul_alpha(TEXT, fade)),
                   x + w / 2 - 60 * s, under, 120 * s, 28 * s, gdip.ALIGN_CENTER)

    def _chip(self, g, s, x, y, button, bw, label, on, info, alpha) -> None:
        """Режим и кнопка, которой он переключается: включён — горит цветом альбома."""
        a = lambda color: _mul_alpha(color, alpha)  # noqa: E731
        accent = lighter(self._accent(info), 0.30)
        g.rounded(x, y - 11 * s, bw, 22 * s, 6 * s, fill=a(accent) if on else None,
                  outline=a(accent if on else HINT_COLOR), width=max(1.5, 2 * s))
        g.text(button, g.font(SEMILIGHT, 16 * s), a(argb(255, 6, 14, 34) if on else HINT_COLOR), x, y - 11 * s + 1.6 * s,
               bw, 22 * s, gdip.ALIGN_CENTER)
        g.text(label, g.font(LIGHT, 20 * s), a(TEXT if on else HINT_COLOR), x + bw + 8 * s, y - 15 * s, 200 * s, 30 * s)

    def _pause(self, g, s, cx, cy, alpha) -> None:
        a = lambda color: _mul_alpha(color, alpha * (1 - ease(self.energy)))  # noqa: E731
        g.ellipse(a(argb(165, 0, 0, 0)), cx, cy, 40 * s)
        for side in (-14, 6):
            g.fill_rect(a(TEXT), round(cx + side * s), round(cy - 18 * s), round(8 * s), round(36 * s))

    def _flat_cover(self, g, s, x, y, size, info, alpha) -> None:
        cover = self.painter._cover(info.get("cover"), size)
        if cover is not None:
            g.blit(cover, x, y, alpha)
        g.rounded(x, y, size, size, 6 * s, outline=_mul_alpha(argb(90, 190, 220, 255), alpha), width=max(1.0, 1.5 * s))
        if info.get("paused"):
            self._pause(g, s, x + size / 2, y + size / 2, alpha)
