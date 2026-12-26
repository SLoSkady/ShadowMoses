"""Заставка и меню консоли в духе PS2: тёмно-синий фон с плывущими кубиками, меню с геймпада
и окошко «Загрузка» поверх того же фона. 60 кадров в секунду и плавные переходы.

Фон, логотип и звуки берутся из папки System/theme на SSD (её делает отдельный скрипт оформления):
  bg/*.jpg — кадры зацикленной анимации (ANIM_FPS кадров в секунду), logo.png — логотип,
  city/hd/*.jpg и city/wide/*.jpg — второй фон, «ночной город» (BG_FPS кадров в секунду; какой из двух показывать —
  «Настройки» → «Фон меню»), city/ends/<ИМЯ>/hd|wide/*.jpg — последние кадры заставок для этого фона,
  intro/*.jpg и intro.wav — заставка при включении (INTRO_FPS кадров в секунду), intro_wide/*.jpg — она же
  для ультрашироких экранов; её последние кадры — уже фон меню, начиная с первого кадра bg,
  intros/<ИМЯ>/hd/*.jpg, wide/*.jpg и intro.wav — свои заставки у игр: играет та, чей диск лежит в приводе
  (имя — id игры, метка диска или сборника, как у коробок),
  covers/ — коробки игр, которые стоят справа от списка (covers.py),
  player/ — плеер: коробки альбомов, диски и разобранный звук для эквалайзера (player_view.py),
  open.wav / move.wav / ok.wav / back.wav — звуки меню, award.wav — новая награда, spirit, discgame, snake и tanks.wav —
  фон пасхалок, остальные *.wav — их голоса (имена — в SOUND_FALLBACK; чего нет, вместо того — похожий звук меню),
  hall/*.wav — звуки меню с эхом («Настройки» → «Звуки меню»),
  intro.beat рядом с intro.wav — вибрация геймпада в такт заставке (BEAT_RATE байт в секунду). Ничего из этого
  не обязательно: без кадров фон — просто синий градиент, без звуков — тишина.

Как устроено:
  * поток «декодер» заранее распаковывает следующие кадры фона (JPEG) сразу в размер экрана;
  * поток «отрисовка» 60 раз в секунду (в такт с монитором, через DwmFlush) собирает кадр:
    фон + слой с текстом меню (рисуется один раз на экран меню) + то, что двигается
    (рамка выбранного пункта, точки «Загрузка») — и выводит его в окно;
  * смена экрана — плавная: старый слой гаснет, новый проявляется и чуть выезжает справа;
    окно появляется и исчезает тоже плавно.
Окно поверх всех, но не забирает фокус, а заставка загрузки ещё и пропускает щелчки мыши насквозь — игре оно не
мешает. В меню мышь работает (mouse.py): окно отдаёт ей движения и щелчки, а spot() говорит, что под курсором.
Заставка загрузки сама прячется через несколько секунд, даже если про неё забудут.
Окно создаётся в главном потоке (там крутится цикл сообщений значка в трее), а показывать
и прятать его можно из любого потока.
"""

from __future__ import annotations

import array
import ctypes
import io
import logging
import math
import threading
import time
import warnings
import wave
from collections import deque
from ctypes import wintypes as wt
from pathlib import Path
from typing import Iterable, NamedTuple

from . import APP_NAME, awards, controls, gdip, mouse, reader, waveout, wic, winapi
from .inputblock import BLOCK
from .gdip import argb
from .tray import WNDCLASSW

try:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # в Python 3.13 этого модуля уже нет — тогда считаем сами
        import audioop
except ImportError:
    audioop = None

log = logging.getLogger(__name__)
# Часы отрисовки. time.monotonic в Python 3.12 тикает раз в 15,6 мс — почти целый кадр: по нему движение
# в меню и заставке шло неровно, хотя кадров хватало.
clock = time.perf_counter
user32 = winapi.user32
gdi32 = winapi.gdi32
winmm = ctypes.WinDLL("winmm")
try:
    dwmapi = ctypes.WinDLL("dwmapi")
except OSError:  # pragma: no cover
    dwmapi = None

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
GWL_EXSTYLE = -20
WM_SETCURSOR, WM_MOUSEACTIVATE = 0x0020, 0x0021
MA_NOACTIVATE = 3
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_RBUTTONDOWN, WM_RBUTTONUP = 0x0200, 0x0201, 0x0202, 0x0204, 0x0205
WM_MOUSEWHEEL, WM_XBUTTONDOWN, WM_XBUTTONUP = 0x020A, 0x020B, 0x020C
IDC_ARROW = 32512
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
LWA_ALPHA = 0x2
HWND_TOPMOST = wt.HWND(-1)
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SW_HIDE = 0
SM_CXSCREEN, SM_CYSCREEN = 0, 1
WM_PAINT = 0x000F
WM_ERASEBKGND = 0x0014
WM_TIMER = 0x0113
WM_SPLASH_SHOW = winapi.WM_APP + 21
WM_SPLASH_HIDE = winapi.WM_APP + 22
WM_SPLASH_GONE = winapi.WM_APP + 23  # окно догасло — можно прятать
WM_SPLASH_CURSOR = winapi.WM_APP + 24  # взяли геймпад — курсор убрать
TIMER_AUTOHIDE, TIMER_CURSOR = 1, 2
SRCCOPY = 0x00CC0020
SND_ASYNC, SND_NODEFAULT, SND_MEMORY = 0x1, 0x2, 0x4

ANIM_FPS = 60          # кадров фона в секунду в файлах (так их делает скрипт оформления)
BG_FPS = 30            # сколько из них показывать: ровные 30 смотрятся плавнее, чем неровные 60
RENDER_FPS = 60        # меню, рамка выбора, переходы
INTRO_FPS = 60         # кадров заставки при включении в секунду
INTRO_TAIL = 0.20      # столько секунд в конце заставки — уже фон меню: само меню открываем в этот момент
INTRO_WARM = 0.80      # за сколько до конца заставки начать распаковывать фон меню
INTRO_DISSOLVE = 0.30  # заставку включили из меню: за столько секунд меню в ней растворяется
INTRO_SYNC = 0.25      # звук и картинка разошлись больше чем на столько — со звуком беда, за ним не тянемся
WIDE_ASPECT = 2.1      # с такого отношения сторон экран ультраширокий (21:9 — это 2,33 и 2,39)
FADE_IN = 0.30         # секунды: окно проявляется
FADE_OUT = 0.40        # окно гаснет (меню закрыли, игра запустилась)
CROSSFADE = 0.38       # смена экрана (меню → подменю, меню → загрузка)
QUICK_CUT = 0.15       # экран успел проявиться меньше чем на столько — при быстрой смене он не гаснет, а исчезает
CHROME_FADE = 0.25     # логотип, затемнение слева и строка состояния: появиться или погаснуть
SLIDE = 16             # на сколько точек (экрана 1280×720) новый экран выезжает справа (меньше — спокойнее)
SELECT_SPEED = 13.0    # как быстро рамка выбора догоняет пункт (больше — быстрее)

# Цвета (ARGB)
TEXT = argb(255, 240, 246, 255)
TEXT_DIM = argb(150, 240, 246, 255)
HINT_COLOR = argb(170, 200, 215, 240)
SELECT_FILL = argb(46, 120, 170, 255)
SELECT_LINE = argb(160, 190, 220, 255)
PANEL_FILL = argb(215, 10, 20, 48)
PANEL_LINE = argb(150, 190, 220, 255)
BG_TOP = argb(255, 3, 5, 14)
BG_BOTTOM = argb(255, 8, 22, 58)

LIGHT = ("Bahnschrift Light SemiCondensed", "Bahnschrift", "Segoe UI Light", "Segoe UI")
SEMILIGHT = ("Bahnschrift SemiLight SemiCondensed", "Bahnschrift", "Segoe UI Semilight", "Segoe UI")

INSERT_DISC = "Вставьте диск, чтобы начать игру"
SOUND_FALLBACK = {"shot": "ok", "secret": "ok", "award": "ok", "gold": "ok", "level": "open", "crack": "back",
                  "stop": "back", "bit": "move", "alert": "ok", "codec": "open", "eat": "move", "cardboard": "move",
                  "static": "back", "hit": "ok", "hatch": "open", "clear": "open", "zap": "back",
                  **{f"spirit{i}": "move" for i in range(1, 6)}, **{f"hiss{i}": "move" for i in range(1, 4)},
                  **{f"tank_{name}": like for like, names in (
                      ("ok", ("boom", "lost", "fall", "gift", "take", "point", "win")),
                      ("open", ("go", "clear", "enter")), ("back", ("over", "stun", "base")),
                      ("move", ("shot", "shot2", "brick", "steel", "armour", "pause"))) for name in names}}
UI_SOUND_GAIN = 0.5  # звуки меню и снимка — вдвое тише громкости игр (на полной они резали слух)
SOUND_GAIN = {"back": 0.55}  # «назад» — низкий долгий звон, на одной громкости с остальными он громче  # нет своего звука в теме (shot.wav) — играет этот"
PLAY_PREFIX = "Играть: "  # пункт главного меню, когда диск уже в приводе — тогда «Вставьте диск» не пишем
NO_SHOTS = "Снимков пока нет"
NO_SHOTS_HELP = "Зажмите SELECT + R1 в игре на 2 секунды — снимок появится здесь"
MENU_HINTS = [("назад", "circle"), ("выбрать", "cross")]
PAGE_HINTS = [("назад", "circle"), ("листать", "lr")]
PILLS = {"r2": ("R2", 34), "l1r1": ("L1  R1", 60)}
# Пользуются клавиатурой или мышью — вместо значков геймпада клавиши (какие — picker.read_controls)
KEY_CAPS = {"circle": "Esc", "cross": "Enter", "triangle": "Del", "square": "Пробел", "r2": "M", "l1r1": "Q  E",
            "dpad": "← ↑ ↓ →"}
TAB_WORDS = {"в очередь", "пропустить"}  # △ тут ничего не удаляет: подписана другой своей клавишей — Tab
HINT_PRESS = {"circle": "back", "cross": "ok", "triangle": "triangle", "square": "square", "r2": "r2"}
PRESS_SWEEP, PRESS_FADE = 0.16, 0.30  # ✕ на пункте: заливка пробегает по рамке, потом гаснет (как на PS5)
PRESS_RING = 0.38                     # значок нажатой кнопки внизу вспыхивает, от него расходится кольцо
PRESS_FILL = argb(110, 170, 210, 255)
SEEK_LABEL = 1.2   # сколько секунд видно «+10 с» после перемотки
SEEK_FLASH = 0.45  # бегунок вспыхивает
TOAST_TIME = 6.0
AWARD_TIME = 6.5   # столько видна плашка новой награды
TOAST_Y = 112      # плашки справа — под строкой с часами и геймпадами; вторая — ещё ниже
BEAT_RATE = 60     # вибрация заставки (файл .beat): столько значений в секунду
SAVER_FADE_IN, SAVER_FADE_OUT = 1.5, 0.5  # заставка простоя проявляется медленно, уходит быстро                                # секунд висит карточка «Сейчас играет»
PAGE_TEXT = 21                                  # размер текста книжки (в единицах 1280 × 720)
PAGE_TEXT_COLOR = argb(235, 232, 240, 255)
PAGE_DIM = argb(70, 0, 0, 0)                   # фон под страницей чуть темнее, чем под меню: легче читать
BACKDROP_WAIT = 2.0  # секунд ждём первый кадр фона; не читаются — меню откроется на простом градиенте
VISIBLE_ROWS, WHOLE_ROWS = 5, 6  # длинный список показывает по пять пунктов и листается; шесть ещё входят целиком

# Макет рисуется в «единицах» экрана 1280 × 720 и масштабируется под настоящий экран.
REF_W, REF_H = 1280, 720


def scale(width: int, height: int) -> float:
    return min(width / REF_W, height / REF_H)


def ease(t: float) -> float:
    """Плавное начало и конец движения (0 → 1), мягче обычного smoothstep."""
    t = min(1.0, max(0.0, t))
    return t * t * t * (t * (6 * t - 15) + 10)


def appeared(elapsed: float) -> float:
    """Насколько проявился новый экран через elapsed секунд после смены (как в Painter.plan)."""
    return ease((elapsed / CROSSFADE - 0.3) / 0.7)


def ease_out(t: float) -> float:
    """Быстрый старт и долгое мягкое торможение (выезд карточки)."""
    t = min(1.0, max(0.0, t))
    return 1 - (1 - t) ** 3


def scroll_first(count: int, selected: int, first: int | None = None) -> int:
    """Какой пункт длинного списка сейчас верхний. first — список держат на месте (выбирают мышью): он сдвинется,
    только если иначе выбранный пункт не виден."""
    if count <= WHOLE_ROWS:
        return 0
    if first is None:
        first = selected - VISIBLE_ROWS // 2
    else:
        first = min(max(first, selected - VISIBLE_ROWS + 1), selected)
    return min(max(0, first), count - VISIBLE_ROWS)


def grid_cells(width: int, height: int, count: int, selected: int, cols: int, rows: int,
               first: int | None = None) -> tuple[int, list[tuple[int, tuple[float, float, float, float]]]]:
    """Сетка снимков: какая строка сейчас верхняя и видимые клетки — (номер, (x, y, ширина, высота)).
    first — сетку держат на месте, как и список в scroll_first."""
    s = scale(width, height)
    gap, top, bottom = 20 * s, 118 * s, 590 * s
    cell_h = (bottom - top - (rows - 1) * gap) / rows
    cell_w = cell_h * 16 / 9
    left = 80 * s + max(0.0, (width - 160 * s - (cols * cell_w + (cols - 1) * gap)) / 2)
    row, total = selected // cols, (count + cols - 1) // cols
    first = row - (rows - 2) if first is None else min(max(first, row - rows + 1), row)
    first = min(max(0, first), max(0, total - rows))
    return first, [(n, (left + n % cols * (cell_w + gap), top + (n // cols - first) * (cell_h + gap), cell_w, cell_h))
                   for n in range(first * cols, min(count, (first + rows) * cols))]


class Hint(NamedTuple):
    """Подсказка кнопки внизу экрана: значок от left до right, за ним слово."""

    word: str
    kind: str
    cap: str | None    # надпись на «таблетке» (R2, Enter); None — значок рисованный
    left: float
    right: float
    cx: float          # середина значка
    word_x: float
    word_w: float
    y: float


HOME_DESC_GAP = 132  # главное меню: подсказка к пункту на столько выше низа экрана (над «Вставьте диск»)


def home_desc_y(width: int, height: int) -> float:
    """Где в главном меню строка подсказки к пункту (в точках экрана)."""
    return height - HOME_DESC_GAP * scale(width, height)


def menu_rows(width: int, height: int, count: int, selected: int, home: bool = False,
              first: int | None = None) -> list[tuple[int, tuple[int, int, int, int]]]:
    """Видимые пункты меню: (номер пункта, прямоугольник рамки). Отдельно — чтобы проверять в тестах.

    Шесть пунктов стоят чуть плотнее, а больше не помещается: список прокручивается так, чтобы выбранный был
    виден, и под ним остаётся место для стрелки «есть ещё».
    home — главное меню: подсказка к пункту стоит выше, над «Вставьте диск», и длинный список
    (появился пункт «Играть») поднимается, чтобы нижний пункт не наезжал на неё.
    first — см. scroll_first.
    """
    s = scale(width, height)
    first = scroll_first(count, selected, first)
    rows = []
    shown = count if count <= WHOLE_ROWS else VISIBLE_ROWS
    # ниже нижнего пункта (в единицах 1280 × 720) — подсказка, а в длинном списке ещё и стрелка
    floor = (home_desc_y(width, height) if home else height - 90 * s) / s - 12 - (18 if count > shown else 0)
    gap = 78 if count <= VISIBLE_ROWS else 74 if count > shown else min(78, (floor - 54 - (172 if home else 215)) / 5)
    top = round(min(250, floor - 54 - (shown - 1) * gap) * s)
    step = round(gap * s)
    left, right = round(70 * s), round(760 * s)
    for n, i in enumerate(range(first, min(count, first + shown))):
        y = top + n * step
        rows.append((i, (left, y - round(10 * s), right, y + round(54 * s))))
    return rows


def loading_panel(width: int, height: int) -> tuple[int, int, int, int]:
    s = scale(width, height)
    w, h = round(640 * s), round(220 * s)
    x, y = (width - w) // 2, (height - h) // 2
    return x, y, x + w, y + h


def scaled_wav(data: bytes, volume: float) -> bytes:
    """WAV тише в volume раз (16-битный PCM; другой формат и ошибки — как есть)."""
    if volume >= 0.999:
        return data
    try:
        with wave.open(io.BytesIO(data)) as w:
            params = w.getparams()
            frames = w.readframes(w.getnframes())
    except (wave.Error, EOFError):
        return data
    if params.sampwidth != 2:
        return data
    if audioop is not None:  # на С: длинный звук — за миллисекунды, и отрисовка меню в это время не ждёт
        frames = audioop.mul(frames, 2, volume)
    else:
        frames = array.array("h", (int(v * volume) for v in array.array("h", frames))).tobytes()
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams(params)
        w.writeframes(frames)
    return out.getvalue()


class Theme:
    """Файлы оформления из System/theme."""

    def __init__(self, folder: Path | None):
        self.folder = folder
        self.frames: list[Path] = []
        self.intro: list[Path] = []       # заставка при включении: intro/*.jpg (INTRO_FPS) + intro.wav
        self.intro_wide: list[Path] = []  # она же для ультрашироких экранов
        self.intros: dict[str, Path] = {}  # заставки игр: имя (без учёта регистра) → папка
        self.city: dict[str, list[Path]] = {}  # второй фон: "hd" и "wide" → кадры (BG_FPS в секунду)
        self.backdrop = "city"  # какой фон выбран: "city" или "cubes" (папка bg); нет выбранного — будет другой
        self.hall = False       # звуки меню с эхом (папка hall)
        self.logo = None
        if folder is not None and folder.is_dir():
            self.frames = sorted((folder / "bg").glob("*.jpg"))
            self.city = {part: whole_clip(folder / "city" / part) for part in ("hd", "wide")}
            self.intro = sorted((folder / "intro").glob("*.jpg"))
            self.intro_wide = sorted((folder / "intro_wide").glob("*.jpg"))
            if (folder / "intros").is_dir():
                self.intros = {p.name.lower(): p for p in sorted((folder / "intros").iterdir()) if p.is_dir()}
            logo = folder / "logo.png"
            if logo.is_file():
                self.logo = logo
        log.info("Оформление: кадров фона %d, ночной город %d + %d, логотип %s", len(self.frames),
                 len(self.city.get("hd", ())), len(self.city.get("wide", ())), "есть" if self.logo else "нет")

    @property
    def has_city(self) -> bool:
        return any(self.city.values())

    @property
    def has_hall(self) -> bool:
        return self.folder is not None and (self.folder / "hall").is_dir()

    def _parts(self, width: int, height: int) -> tuple[str, str]:
        """Какие кадры брать для такого экрана: сначала свои, а нет их — другие."""
        return ("wide", "hd") if self._is_wide(width, height) else ("hd", "wide")

    def backdrop_frames(self, width: int, height: int) -> list[Path]:
        """Кадры фона меню для такого экрана, BG_FPS в секунду."""
        city = next((self.city[part] for part in self._parts(width, height) if self.city.get(part)), [])
        cubes = self.frames[::ANIM_FPS // BG_FPS]
        return (city or cubes) if self.backdrop == "city" else (cubes or city)

    def _ending(self, frames: list[Path], name: str, part: str) -> list[Path]:
        """Последние кадры заставки — уже фон меню, поэтому у ночного города они свои: city/ends/<name>/<part>."""
        if self.backdrop != "city" or not self.has_city:
            return frames
        ends = sorted((self.folder / "city" / "ends" / name / part).glob("*.jpg"))
        start = len(frames) - len(ends)
        if not ends or [p.name for p in frames[start:]] != [p.name for p in ends]:
            log.warning("Заставка %s (%s): нет конца для ночного города", name, part)
            return frames
        return frames[:start] + ends

    def intro_for(self, width: int, height: int) -> list[Path]:
        """Кадры заставки для такого экрана: на ультрашироком обычные пришлось бы обрезать сверху и снизу."""
        wide = self._is_wide(width, height)
        return (self.intro_wide or self.intro) if wide else (self.intro or self.intro_wide)

    @staticmethod
    def _is_wide(width: int, height: int) -> bool:
        return height > 0 and width / height >= WIDE_ASPECT

    def intro_clip(self, width: int, height: int, names: Iterable[str] = ()) -> tuple[list[Path], Path | None]:
        """Кадры и звук заставки. names — чья она: метка диска, id игры, сборник (подходит первое, что нашлось).
        Своей нет или она скопировалась не вся — играет обычная."""
        game = next((self.intros[n.lower()] for n in names if n.lower() in self.intros), None)
        if game is not None:
            for part in self._parts(width, height):
                frames = whole_clip(game / part)
                if frames:
                    sound = game / "intro.wav"
                    return self._ending(frames, game.name, part), sound if sound.is_file() else None
            log.warning("Заставка %s неполная — играет обычная", game.name)
        frames = self.intro_for(width, height)
        if frames:
            frames = self._ending(frames, "intro", "wide" if frames is self.intro_wide else "hd")
        return frames, self.sound("intro")

    def sound(self, name: str) -> Path | None:
        if self.folder is None:
            return None
        places = (self.folder / "hall", self.folder) if self.hall else (self.folder,)
        return next((path for place in places if (path := place / f"{name}.wav").is_file()), None)


def whole_clip(folder: Path) -> list[Path]:
    """Кадры из папки (000.jpg, 001.jpg…) или пусто, если скопировались не все."""
    frames = sorted(folder.glob("*.jpg"))
    return frames if frames and frames[-1].stem == f"{len(frames) - 1:03d}" else []


# --- WinAPI ---------------------------------------------------------------

class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", wt.HDC), ("fErase", wt.BOOL), ("rcPaint", wt.RECT),
        ("fRestore", wt.BOOL), ("fIncUpdate", wt.BOOL), ("rgbReserved", ctypes.c_byte * 32),
    ]


user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.SetWindowPos.restype = wt.BOOL
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.SetLayeredWindowAttributes.argtypes = [wt.HWND, wt.COLORREF, wt.BYTE, wt.DWORD]
user32.SetLayeredWindowAttributes.restype = wt.BOOL
user32.BeginPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.BeginPaint.restype = wt.HDC
user32.EndPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.EndPaint.restype = wt.BOOL
user32.GetDC.argtypes = [wt.HWND]
user32.GetDC.restype = wt.HDC
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
user32.SetTimer.restype = ctypes.c_size_t
user32.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
user32.KillTimer.restype = wt.BOOL
user32.SetCursor.argtypes = [wt.HANDLE]
user32.SetCursor.restype = wt.HANDLE
user32.LoadCursorW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
user32.LoadCursorW.restype = wt.HANDLE
user32.ClipCursor.argtypes = [ctypes.c_void_p]
user32.ClipCursor.restype = wt.BOOL
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
HALFTONE = 4
gdi32.StretchBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HDC,
                             ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.DWORD]
gdi32.SetStretchBltMode.argtypes = [wt.HDC, ctypes.c_int]
gdi32.SetBrushOrgEx.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
gdi32.SelectObject.argtypes = [wt.HDC, wt.HANDLE]
gdi32.SelectObject.restype = wt.HANDLE
gdi32.DeleteObject.argtypes = [wt.HANDLE]
gdi32.DeleteObject.restype = wt.BOOL
gdi32.DeleteDC.argtypes = [wt.HDC]
gdi32.DeleteDC.restype = wt.BOOL
gdi32.BitBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HDC,
                         ctypes.c_int, ctypes.c_int, wt.DWORD]
gdi32.BitBlt.restype = wt.BOOL
winmm.PlaySoundW.argtypes = [ctypes.c_void_p, wt.HMODULE, wt.DWORD]  # звук из памяти (SND_MEMORY)
winmm.PlaySoundW.restype = wt.BOOL
if dwmapi is not None:
    dwmapi.DwmFlush.restype = ctypes.c_long


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


gdi32.CreateDIBSection.argtypes = [wt.HDC, ctypes.POINTER(BITMAPINFOHEADER), wt.UINT,
                                   ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
gdi32.CreateDIBSection.restype = wt.HBITMAP


def dib_section(dc, width: int, height: int, bits_out: ctypes.c_void_p | None = None):
    header = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = bits_out if bits_out is not None else ctypes.c_void_p()
    return gdi32.CreateDIBSection(dc, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)


msimg32 = ctypes.WinDLL("msimg32")


class DibImage:
    """Картинка в памяти, доступная сразу двум способам рисования.

    GDI+ рисует в неё как в обычную картинку (gp), а GDI копирует её на экран (dc) — BitBlt / AlphaBlend.
    Зачем: GDI+ не даёт двум потокам рисовать одновременно, а копирование через GDI такой блокировки
    не имеет — поток отрисовки не ждёт, пока поток распаковки допишет следующий кадр.
    """

    def __init__(self, width: int, height: int):
        self.width, self.height = width, height
        self.dc = gdi32.CreateCompatibleDC(None)
        bits = ctypes.c_void_p()
        self.bitmap = dib_section(self.dc, width, height, bits)
        self.bits = bits.value  # память картинки: сюда же распаковывает WIC
        self.parts: list[tuple[int, int, int, int]] | None = None  # непустые места (trim); None — вся картинка
        self._old = gdi32.SelectObject(self.dc, self.bitmap)
        self.gp = gdip.Image.over_memory(width, height, width * 4, bits.value)

    def size(self) -> tuple[int, int]:
        return self.width, self.height

    def trim(self, band: int = 24) -> None:
        """Запомнить, где в картинке что-то нарисовано. Слой меню почти весь прозрачный, а на широком экране
        это 5 миллионов точек: если накладывать и пустоту, меню не успевает за 60 кадрами в секунду."""
        gdi32.GdiFlush()
        stride = self.width * 4
        parts: list[tuple[int, int, int, int]] = []
        for top in range(0, self.height, band):
            bottom = min(self.height, top + band)
            left, right = self.width, 0
            for y in range(top, bottom):
                line = ctypes.string_at(self.bits + y * stride, stride)
                end = len(line.rstrip(b"\0"))
                if end:
                    right = max(right, (end + 3) // 4)
                    left = min(left, (stride - len(line.lstrip(b"\0"))) // 4)
            if not right:
                continue
            if parts and parts[-1][3] == top and abs(parts[-1][0] - left) + abs(parts[-1][2] - right) < 200:
                last = parts.pop()  # соседние полосы почти одной ширины — одним куском
                left, top, right = min(left, last[0]), last[1], max(right, last[2])
            parts.append((left, top, right, bottom))
        self.parts = parts

    def close(self) -> None:
        if self.gp is not None:
            self.gp.close()
            self.gp = None
            gdi32.SelectObject(self.dc, self._old)
            gdi32.DeleteObject(self.bitmap)
            gdi32.DeleteDC(self.dc)


def alpha_blend(dst_dc, x: int, y: int, src: DibImage, alpha: float) -> None:
    """Наложить картинку с прозрачностью (её собственной и общей alpha) — средствами GDI."""
    a = round(255 * max(0.0, min(1.0, alpha)))
    if a:
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, a, AC_SRC_ALPHA)
        parts = [(0, 0, src.width, src.height)] if src.parts is None else src.parts
        for left, top, right, bottom in parts:
            w, h = right - left, bottom - top
            msimg32.AlphaBlend(dst_dc, x + left, y + top, w, h, src.dc, left, top, w, h, blend)


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


POINT, SIZE = wt.POINT, wt.SIZE
AC_SRC_OVER = 0
AC_SRC_ALPHA = 1
ULW_ALPHA = 0x2
user32.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, ctypes.POINTER(wt.POINT), ctypes.POINTER(wt.SIZE), wt.HDC,
                                       ctypes.POINTER(wt.POINT), wt.COLORREF, ctypes.POINTER(BLENDFUNCTION), wt.DWORD]
user32.UpdateLayeredWindow.restype = wt.BOOL
msimg32.AlphaBlend.argtypes = [wt.HDC] + [ctypes.c_int] * 4 + [wt.HDC] + [ctypes.c_int] * 4 + [BLENDFUNCTION]
msimg32.AlphaBlend.restype = wt.BOOL


def wait_vsync(fallback: float = 1 / 60) -> None:
    """Дождаться следующего обновления экрана; если не вышло — просто подождать 1/60 с."""
    if dwmapi is None or dwmapi.DwmFlush() != 0:
        time.sleep(fallback)


# --- кадры фона -------------------------------------------------------------

class FrameDecoder:
    """Распаковывает кадры фона заранее, в нескольких потоках, сразу в размер экрана.

    Готовые картинки лежат в ячейках по кругу. get() отдаёт самый свежий готовый кадр, но никогда
    не кадр раньше уже показанного: если распаковка не успевает, кадр просто повторится —
    фон может на миг замереть, но не дёрнется назад.
    """

    SLOTS = 8
    WORKERS = 2

    def __init__(self, frames: list[Path], fps: float = ANIM_FPS, pick=None):
        """pick(размер) → кадры для экрана такого размера: их столько же, только картинка другой ширины."""
        self.frames = frames
        self.fps = fps
        self._pick = pick
        self.started = clock()
        self.since = self.started  # когда кадры понадобились
        self._lock = threading.Lock()
        self._size = (0, 0)
        self._slots: list[gdip.Image] = []
        self._ready: dict[int, int] = {}    # номер кадра → ячейка
        self._working: dict[int, int] = {}  # кадр, который сейчас распаковывается → ячейка
        self._busy: int | None = None       # ячейка, которую сейчас рисует отрисовка
        self._shown: int | None = None      # последний показанный кадр
        self._wake = threading.Event()
        self._active = False
        self._stop = False
        self._threads: list[threading.Thread] = []
        self._local = threading.local()
        self._wic_errors = 0

    def index(self, now: float) -> int:
        return math.floor((now - self.started) * self.fps) % len(self.frames)

    def _ahead(self, a: int, b: int) -> int:
        """Насколько кадр b впереди кадра a по кругу (0 … n-1)."""
        return (b - a) % len(self.frames)

    def start(self) -> None:
        if self.frames and not self._threads:
            for k in range(self.WORKERS):
                thread = threading.Thread(target=self._run, name=f"splash-decoder-{k}", daemon=True)
                thread.start()
                self._threads.append(thread)

    def stop(self, free: bool = False) -> None:
        """free — вернуть и память: кадры ультраширокого экрана занимают больше 200 МБ."""
        self._stop = True
        self._wake.set()
        if free:
            threading.Thread(target=self._free, name="decoder-free", daemon=True).start()

    def _free(self) -> None:
        for thread in self._threads:
            thread.join(3.0)
            if thread.is_alive():
                return  # поток ещё пишет в ячейку — не трогаем
        for _ in range(200):
            with self._lock:
                self._ready.clear()
                if self._busy is None:  # отрисовка закончила копировать последний кадр
                    slots, self._slots = self._slots, []
                    break
            time.sleep(0.01)
        else:
            return
        for image in slots:
            image.close()

    @property
    def active(self) -> bool:
        return self._active

    def activate(self, on: bool, size: tuple[int, int] = (0, 0)) -> None:
        with self._lock:
            if on and not self._active:
                self.since = clock()
            self._active = on
            if on and size != self._size:
                self._size = size
                if self._pick is not None:
                    self.frames = self._pick(size)
                self._ready.clear()
                self._shown = None
        if on:
            self._wake.set()

    def restart(self, started: float, size: tuple[int, int]) -> None:
        """В момент started начать с первого кадра, а распаковывать его — уже сейчас."""
        with self._lock:
            self.started = started
            self._ready.clear()
            self._shown = None  # иначе первый кадр сочли бы «раньше уже показанного»
        self.activate(True, size)

    def get(self, now: float) -> gdip.Image | None:
        """Кадр для момента now. Вернуть через release()."""
        want = self.index(now)
        n = len(self.frames)
        with self._lock:
            best = None
            for frame in self._ready:
                behind = self._ahead(frame, want)  # насколько кадр отстаёт от нужного
                if behind >= n // 2:
                    continue  # это кадр «из будущего»
                if self._shown is not None and self._ahead(self._shown, frame) >= n // 2:
                    continue  # раньше уже показанного — назад не идём
                if best is None or behind < best[0]:
                    best = (behind, frame)
            if best is None and self._shown in self._ready:
                best = (0, self._shown)  # новых кадров нет — повторяем последний
            if best is None and self._ready:
                best = (0, min(self._ready, key=lambda f: self._ahead(want, f)))  # самое начало: любой ближайший
            if best is None:
                return None
            self._shown = best[1]
            self._busy = self._ready[best[1]]
            return self._slots[self._busy]

    def release(self) -> None:
        with self._lock:
            self._busy = None

    def _run(self) -> None:
        while not self._stop:
            with self._lock:
                active, size = self._active, self._size
            if not active or size == (0, 0):
                self._wake.wait(0.5)
                self._wake.clear()
                continue
            try:
                if not self._decode_one(size):
                    time.sleep(0.25 / self.fps)
            except Exception:
                log.exception("Декодер фона")
                time.sleep(0.5)
        raw = getattr(self._local, "raw", None)
        if raw is not None:
            raw.close()
        wic.close_thread()

    def _upcoming(self, current: int) -> list[int]:
        """Какие кадры держать наготове, когда на экране кадр current."""
        return [(current + k) % len(self.frames) for k in range(self.SLOTS - 2)]

    def _data(self, target: int) -> bytes:
        return self.frames[target].read_bytes()

    def _claim(self, size: tuple[int, int]) -> tuple[int, int] | None:
        """Выбрать кадр, который распаковать следующим, и свободную ячейку для него."""
        with self._lock:
            if len(self._slots) != self.SLOTS or self._slots[0].size() != size:
                if self._working:
                    return None  # другой поток ещё пишет в старые ячейки
                for image in self._slots:
                    image.close()
                self._slots = [DibImage(*size) for _ in range(self.SLOTS)]
                self._ready.clear()
                self._shown = None
            n = len(self.frames)
            current = self.index(clock())
            target = next((f for f in self._upcoming(current)
                           if f not in self._ready and f not in self._working), None)
            if target is None:
                return None
            # ячейку освобождаем от самого старого кадра, не трогая рисуемый и показанный
            keep = {self._busy, self._ready.get(self._shown)} | set(self._working.values())
            used = set(self._ready.values())
            free = [s for s in range(self.SLOTS) if s not in used and s not in keep]
            if not free:
                # самый старый кадр = дальше всех позади нужного (кадры «из будущего» — в последнюю очередь)
                old = sorted((f for f, s in self._ready.items() if s not in keep),
                             key=lambda f: self._ahead(f, current) if self._ahead(f, current) < n // 2 else -1,
                             reverse=True)
                if not old:
                    return None
                free = [self._ready.pop(old[0])]
            slot = free[0]
            self._working[target] = slot
            return target, slot

    def _raw_buffer(self, w: int, h: int) -> "DibImage":
        """Кадр в исходном размере — свой у каждого потока распаковки."""
        raw = getattr(self._local, "raw", None)
        if raw is None or raw.size() != (w, h):
            if raw is not None:
                raw.close()
            raw = self._local.raw = DibImage(w, h)
        return raw

    def _decode_one(self, size: tuple[int, int]) -> bool:
        claim = self._claim(size)
        if claim is None:
            return False
        target, slot = claim
        try:
            if not self._unpack(target, self._slots[slot]):
                return False
            with self._lock:
                self._ready[target] = slot
            return True
        finally:
            with self._lock:
                self._working.pop(target, None)

    def _unpack(self, target: int, image: DibImage) -> bool:
        """Распаковать кадр в ячейку. WIC — потоки не ждут ни друг друга, ни отрисовку меню; не вышло — GDI+."""
        if self._wic_errors < 3:
            try:
                with wic.open_image(self._data(target)) as jpeg:
                    jpeg.read(image.bits, *image.size())
                self._wic_errors = 0
                return True
            except OSError as exc:
                self._wic_errors += 1
                log.warning("Кадр %s: WIC не распаковал (%s), пробую GDI+", self.frames[target].name, exc)
        source = gdip.Image.load(self.frames[target])
        if source is None:
            return False
        try:
            iw, ih = source.size()
            raw = image if (iw, ih) == image.size() else self._raw_buffer(iw, ih)
            with gdip.Graphics.on_image(raw.gp) as g:
                g.copy_mode(True)
                g.image(source, 0, 0, iw, ih, fast=True)  # 1:1 — просто копия
            if raw is not image:
                self._cover(raw, image)
        finally:
            source.close()
        return True

    @staticmethod
    def _cover(raw: DibImage, image: DibImage) -> None:
        """Заполнить экран другого размера без полос (лишнее уходит за края). Растягиваем со сглаживанием
        через GDI: без него рёбра кубиков дрожат, а сглаживание GDI+ втрое медленнее."""
        iw, ih = raw.size()
        w, h = image.size()
        k = max(w / iw, h / ih)
        dw, dh = round(iw * k), round(ih * k)
        gdi32.SetStretchBltMode(image.dc, HALFTONE)
        gdi32.SetBrushOrgEx(image.dc, 0, 0, None)
        gdi32.StretchBlt(image.dc, (w - dw) // 2, (h - dh) // 2, dw, dh, raw.dc, 0, 0, iw, ih, SRCCOPY)


class IntroDecoder(FrameDecoder):
    """Кадры заставки при включении: идут один раз, по 60 в секунду.

    Файлы читает в память отдельный поток, на несколько секунд вперёд: накопитель на USB 2.0 отдаёт их
    с небольшим запасом, и если в этот миг его займёт кто-то ещё, картинка не должна дёрнуться.
    """

    SLOTS = 12
    WORKERS = 4
    READ_AHEAD = 240  # кадров в памяти наперёд — четыре секунды

    def __init__(self, frames: list[Path], fps: float = INTRO_FPS):
        super().__init__(frames, fps)
        self.started = math.inf  # пока не началась — ждём на первом кадре
        self._files: dict[int, bytes] = {}
        self._read = 0  # сколько файлов уже прочитано

    @property
    def end(self) -> float:
        """Когда заставка кончится."""
        return self.started + len(self.frames) / self.fps

    def index(self, now: float) -> int:
        if now <= self.started:
            return 0
        return min(len(self.frames) - 1, int((now - self.started) * self.fps))

    def start(self) -> None:
        if self.frames and not self._threads:
            super().start()
            thread = threading.Thread(target=self._read_files, name="intro-files", daemon=True)
            thread.start()
            self._threads.append(thread)

    def warmed(self) -> bool:
        """Хватает ли запаса, чтобы начать: распакованы первые кадры и прочитана хотя бы секунда вперёд."""
        n = len(self.frames)
        return len(self._ready) >= min(n, self.SLOTS - 2) and self._read >= min(n, round(self.fps))

    def _upcoming(self, current: int) -> list[int]:
        return list(range(current, min(len(self.frames), current + self.SLOTS - 2)))

    def _read_files(self) -> None:
        for k, path in enumerate(self.frames):
            while not self._stop and k > self.index(clock()) + self.READ_AHEAD:
                time.sleep(0.02)
            if self._stop:
                return
            if k >= self.index(clock()):  # иначе не успели: этот кадр уже не покажут
                try:
                    self._files[k] = path.read_bytes()
                except OSError as exc:
                    log.warning("Кадр заставки %s не прочитан: %s", path.name, exc)
            self._read = k + 1

    def _data(self, target: int) -> bytes:
        for old in list(self._files):
            if old < target - self.SLOTS:
                self._files.pop(old, None)  # пропущенные кадры больше не нужны
        return self._files.pop(target, None) or super()._data(target)

    def _free(self) -> None:
        super()._free()
        self._files.clear()


# --- слои -------------------------------------------------------------------

class Screen:
    """Один экран (меню или «Загрузка»): неподвижный слой + то, что двигается."""

    def __init__(self, state: dict, since: float):
        self.state = state
        self.since = since              # когда экран появился — для перехода
        self.peak = 1.0                 # до какой яркости успел проявиться, прежде чем его сменили (гаснет с неё)
        self.layer: DibImage | None = None
        self.size = (0, 0)
        self.highlight_y: float | None = None  # где сейчас рамка выбора (плавно едет к пункту)
        self.desc_sel: int | None = None        # к какому пункту сейчас показана подсказка
        self.desc_since = 0.0
        self.lock = threading.Lock()  # слой могут рисовать два потока: заранее и при отрисовке

    @property
    def is_menu(self) -> bool:
        return bool(self.state.get("items"))

    @property
    def is_page(self) -> bool:
        return bool(self.state.get("page"))

    @property
    def is_dimmed(self) -> bool:
        """Фон под страницей книжки чуть темнее, чем под меню. У снимка экрана затемнение своё, вместе с ним,
        а «Управление» выглядит как меню."""
        return self.is_page and not self.is_alive and self.state["page"].get("kind") not in ("photo", "controls")

    @property
    def is_alive(self) -> bool:
        """Страница рисует себя сама (дух консоли, мини-игра). Ей дорого время: на широком экране темнить фон —
        это полкадра, поэтому под ней нет никакой тени, даже той, что под списком меню."""
        return self.is_page and self.state["page"].get("kind") == "scene"

    def close(self) -> None:
        if self.layer is not None:
            self.layer.close()
            self.layer = None


class Painter:
    """Собирает кадр: фон + слои экранов + движущиеся части. Работает с любым HDC."""

    def __init__(self, theme: Theme):
        self.theme = theme
        self._logo = None
        self._started = clock()
        self._fit_cache: dict[tuple, float] = {}
        self._chrome: dict[bool | str, DibImage] = {}  # общий слой: под меню и под страницами книжки (темнее)
        self._chrome_lock = threading.Lock()
        self.music = lambda: None  # → music.Music.now_playing(): что играет (для карточек)
        self.status = lambda: None  # → {"time": "21:40", "pads": [(игрок, заряд 0…3 или None)]}
        self.saver_k = 0.0  # заставка простоя: 0 — нет, 1 — полностью (меню погасло)
        self.chrome_k: float | None = None  # логотип и затемнение: 0 — нет, 1 — видны; None — окно открывается
        self.status_k = 0.0                 # то же для строки состояния (часы, геймпады)
        self.dim_k = 0.0                    # затемнение под страницей книжки: 0 — меню, 1 — страница
        self.bare_k = 0.0                   # живая страница: 1 — от общего слоя остался один логотип
        self.pressed: tuple[str, float] | None = None  # (значок кнопки, когда нажата) — для вспышки отклика
        self.covers = None  # → covers.Covers: коробка игры справа от списка
        self.player = None  # → player_view.PlayerView: плеер с диском и эквалайзером; None — простая карточка
        self.pad = None     # → gamepad.PadState: что нажато сейчас — для страницы «Управление»
        self._pad_picture = controls.PadPicture()
        self._covers: dict[tuple, object] = {}
        self.cat = None                # → cat.Cat или box.Guests: гуляет по главному меню, когда его долго не трогают
        self.awards: deque = deque()   # награды, которые ещё не показали (awards.Award)
        self.on_award = lambda: None   # плашка награды выехала — звук
        self._award_now: tuple | None = None
        self._award_y = float(TOAST_Y)
        self.keys = False              # подсказки кнопок: True — клавиши, False — значки геймпада
        self.hover: int | None = None  # на чём курсор мыши (номер в _buttons_at)
        self._hover_at, self._hover_k = 0, 0.0

    def _fit(self, g, text: str, names, size: float, max_width: float):
        """Шрифт, которым текст влезает в ширину: уменьшаем до 60 %, дальше — «…» на конце."""
        key = (text, names, round(size, 1), round(max_width))
        if key not in self._fit_cache:
            chosen = size
            for k in (1.0, 0.9, 0.8, 0.7, 0.6):
                chosen = size * k
                if g.measure(text, g.font(names, chosen)) <= max_width:
                    break
            self._fit_cache[key] = chosen
        return g.font(names, self._fit_cache[key])

    def _logo_image(self):
        if self._logo is None and self.theme.logo is not None:
            self._logo = gdip.Image.load(self.theme.logo) or False
        return self._logo or None

    # --- целиком (для проверок без окна и для запасного режима) --------------

    def paint(self, hdc, width: int, height: int, state: dict, now: float | None = None) -> None:
        """Нарисовать один экран целиком, без переходов (картинки для проверки)."""
        now = clock() if now is None else now
        screen = Screen(state, since=now - 10)
        with gdip.Graphics(hdc) as g:
            self.background(g, width, height, None)
            self.compose(g, width, height, [screen], now)
        screen.close()

    def background(self, g, width, height, frame: gdip.Image | None) -> None:
        if frame is not None:
            g.copy_mode(True)
            g.blit(frame)
            g.copy_mode(False)
            return
        frames = self.theme.backdrop_frames(width, height)
        image = gdip.Image.load(frames[int((clock() - self._started) * BG_FPS) % len(frames)]) if frames else None
        if image is None:
            g.gradient_rect(0, 0, width, height, BG_TOP, BG_BOTTOM, horizontal=False)
            return
        try:
            iw, ih = image.size()
            k = max(width / iw, height / ih)
            w, h = round(iw * k), round(ih * k)
            g.image(image, (width - w) // 2, (height - h) // 2, w, h, fast=True)
        finally:
            image.close()

    @staticmethod
    def plan(screens: list[Screen], now: float, s: float) -> list[tuple[Screen, float, int]]:
        """Как рисовать экраны сейчас: (экран, прозрачность, сдвиг). Новый проявляется, старые гаснут."""
        newest = screens[-1]
        way = newest.state.get("dir", 1)  # 1 — новый экран выезжает справа, -1 — слева (листаем назад)
        p = min(1.0, max(0.0, (now - newest.since) / CROSSFADE))
        # по очереди, а не одновременно: старый текст успевает погаснуть, прежде чем проступит новый,
        # иначе два списка на миг накладываются друг на друга
        gone = ease(p / 0.5)
        come = ease((p - 0.3) / 0.7)
        out = []
        for screen in screens:
            if screen is newest:
                alpha, dx = come, round(way * SLIDE * s * (1 - come))
            else:
                alpha, dx = (1 - gone) * screen.peak, round(-way * SLIDE * s * 0.5 * gone)
            if alpha > 0.001:
                out.append((screen, alpha, dx))
        return out

    def compose(self, g, width: int, height: int, screens: list[Screen], now: float, dt: float = 1.0) -> None:
        """Слои экранов поверх фона — целиком через GDI+ (для картинок-проверок)."""
        plan = self.plan(screens, now, scale(width, height))
        g.blit(self.chrome(width, height, bare=screens[-1].is_alive).gp, 0, 0, self.chrome_alpha(plan))
        dim = min(1.0, sum(alpha for screen, alpha, _dx in plan if screen.is_dimmed))
        if dim > 0.001:
            g.fill_rect(_mul_alpha(PAGE_DIM, dim), 0, 0, width, height)
        for screen, alpha, dx in plan:
            with screen.lock:
                self._ensure_layer(screen, width, height)
                g.blit(screen.layer.gp, dx, 0, alpha)
            self._live(g, width, height, screen, now, alpha, dx, dt)

    def compose_fast(self, dc, width: int, height: int, screens: list[Screen], now: float, dt: float) -> None:
        """То же для окна: слои накладываются через GDI (без блокировки GDI+), сверху — мелкие подвижные части."""
        saver = self.saver_k
        playing = self._now_playing()
        listed = self._follow_player(screens[-1], playing, dt)  # плеер на весь экран — его список гаснет
        plan = [(sc, a * (1 - saver) * (listed if sc.state.get("player") else 1.0), dx)
                for sc, a, dx in self.plan(screens, now, scale(width, height))]
        plan = [item for item in plan if item[1] > 0.001]
        self._follow_chrome(screens[-1], dt)
        chrome = ease(self.chrome_k or 0.0) * (1 - saver)
        if chrome > 0.001:
            # затемнение страниц — в одном слое с общим: накладывать на широкий экран два слоя целиком долго
            dim = ease(self.dim_k)
            # плеер на весь экран и живая страница: списка нет, и затемнять под него незачем — только логотип
            bare = max(ease(self.bare_k), self.player.wide_k if self.player is not None else 0.0)
            if bare < 0.999:
                alpha_blend(dc, 0, 0, self.chrome(width, height, dimmed=dim > 0.999), chrome * (1 - bare))
            if bare > 0.001:
                alpha_blend(dc, 0, 0, self.chrome(width, height, bare=True), chrome)
            if 0.001 < dim <= 0.999:  # страница только открывается или закрывается
                with gdip.Graphics(dc) as g:
                    g.fill_rect(_mul_alpha(PAGE_DIM, dim * chrome), 0, 0, width, height)
        if self.covers is not None:
            self.covers.draw(dc, width, height, screens[-1].state, now, 1 - saver)
        self._player_part("back", dc, width, height, playing, now, 1 - saver)
        for screen, alpha, dx in plan:
            with screen.lock:
                self._ensure_layer(screen, width, height)
                alpha_blend(dc, dx, 0, screen.layer, alpha)
        with gdip.Graphics(dc) as g:
            for screen, alpha, dx in plan:
                self._live(g, width, height, screen, now, alpha, dx, dt)
                if screen is screens[-1]:
                    self._hovered(g, width, height, scale(width, height), screen, alpha, dx, dt)
            self._status_bar(g, width, scale(width, height), ease(self.status_k) * (1 - saver))
            self._player_part("front", g, width, height, playing, now, 1 - saver)
            if plan:
                self._music(g, width, height, plan, now, playing)
            if saver > 0.001:
                self._screensaver(g, width, height, now, saver)
            self._extras(g, width, height, scale(width, height), now, dt, screens[-1], playing)

    def _screensaver(self, g, width, height, now, k) -> None:
        """Заставка простоя: меню погасло, по экрану медленно плывут логотип и часы (ничего не выжигается)."""
        s = scale(width, height)
        g.fill_rect(_mul_alpha(argb(90, 0, 0, 0), k), 0, 0, width, height)
        t = now - self._started
        cx = width / 2 + width * 0.28 * math.sin(t / 23.0)
        cy = height / 2 + height * 0.22 * math.sin(t / 17.0 + 1.3)
        logo = self._logo_image()
        if logo is not None:
            lw, lh = logo.size()
            h = round(44 * s)
            w = round(lw * h / lh)
            g.blit(self._saver_logo(logo, w, h), round(cx - w / 2), round(cy - h / 2 - 22 * s), k * 0.9)
        else:
            g.text(APP_NAME, g.font(SEMILIGHT, 44 * s), _mul_alpha(TEXT, k * 0.9), cx - 300 * s, cy - 50 * s,
                   600 * s, 60 * s, gdip.ALIGN_CENTER)
        info = None
        try:
            info = self.status()
        except Exception:
            pass
        clock = (info or {}).get("time") or time.strftime("%H:%M")
        g.text(clock, g.font(LIGHT, 34 * s), _mul_alpha(HINT_COLOR, k), cx - 150 * s, cy + 18 * s, 300 * s, 50 * s,
               gdip.ALIGN_CENTER)

    def _saver_logo(self, logo, w: int, h: int):
        """Логотип в размере для заставки — один раз, со сглаживанием."""
        key = (w, h)
        if getattr(self, "_saver_cache", (None, None))[0] != key:
            img = gdip.Image.blank(w, h)
            with gdip.Graphics.on_image(img) as cg:
                cg.image(logo, 0, 0, w, h)
            self._saver_cache = (key, img)
        return self._saver_cache[1]

    def compose_music(self, g, width, height, screens, now) -> None:
        """Только карточки музыки (для картинок-проверок)."""
        self._music(g, width, height, self.plan(screens, now, scale(width, height)), now, self._now_playing())

    # --- музыка: карточка в плеере и выезжающая «Сейчас играет» ---------------

    def _now_playing(self) -> dict | None:
        try:
            return self.music()
        except Exception:
            return None

    def _follow_player(self, newest: Screen, info: dict | None, dt: float) -> float:
        """Новый плеер шагает к тому, что на экране; возвращает, насколько виден его список."""
        if self.player is None:
            return 1.0
        self.player.follow(bool(newest.state.get("player")) and info is not None,
                           info is not None and not info.get("paused"), dt)
        return self.player.list_k

    def has_pads(self) -> bool:
        """Подключён ли хоть один геймпад (не знаем — считаем, что да)."""
        try:
            info = self.status()
        except Exception:
            return True
        return bool(info["pads"]) if info and "pads" in info else True

    def _player_part(self, part: str, *args) -> None:
        """Новый плеер рисует себя сам. Ошибка в нём меню не мешает: до перезапуска остаётся простая карточка."""
        if self.player is None:
            return
        try:
            getattr(self.player, part)(*args)
        except Exception:
            log.exception("Плеер: дальше — простая карточка")
            broken, self.player = self.player, None
            broken.close()

    def _music(self, g, width, height, plan, now, info: dict | None) -> None:
        if not info:
            return
        s = scale(width, height)
        if self.player is None:
            in_player = [(alpha, dx) for screen, alpha, dx in plan if screen.state.get("player")]
            for alpha, dx in in_player:
                self._player_card(g, s, info, alpha, dx)
            shown = min(1.0, sum(alpha for alpha, _dx in in_player))
        else:
            shown = self.player.k
        t = now - info.get("announce", 0.0)
        if 0 <= t < TOAST_TIME:
            # выезд и отъезд — только по времени; открыли плеер — плашка гаснет на месте, а не дёргается вбок
            slide = ease_out(t / 0.7) * (1 - ease((t - (TOAST_TIME - 0.6)) / 0.6))
            self._toast(g, width, s, info, slide, slide * (1 - shown))

    def _status_bar(self, g, width, s, alpha) -> None:
        """Вверху справа, напротив логотипа: геймпады (номер игрока, у беспроводного — заряд) и часы."""
        if alpha <= 0.01:
            return
        try:
            info = self.status()
        except Exception:
            return
        if not info:
            return
        a = lambda color: _mul_alpha(color, alpha)  # noqa: E731
        y = 77 * s  # середина строки логотипа
        x = width - 80 * s
        font = g.font(LIGHT, 28 * s)
        clock = info.get("time", "")
        if clock:
            w = g.measure(clock, font)
            g.text(clock, font, a(TEXT), x - w, y - 20 * s, w + 4 * s, 40 * s)
            x -= w + 28 * s
        small = g.font(SEMILIGHT, 17 * s)
        pen = max(1.5, 2 * s)
        for player, battery in reversed(info.get("pads", [])):
            if battery is not None:  # заряд: три полоски, пустые — тусклые
                for k in range(3):
                    bx = x - (3 - k) * 7 * s
                    color = TEXT if battery > k else argb(70, 200, 215, 240)
                    if battery == 0 and k == 0:
                        color = argb(230, 255, 120, 110)  # почти сел — красная полоска
                    g.fill_rect(a(color), round(bx), round(y - 7 * s), max(2, round(4 * s)), round(14 * s))
                x -= 3 * 7 * s + 6 * s
            bw = 40 * s
            g.rounded(x - bw, y - 11 * s, bw, 22 * s, 10 * s, outline=a(HINT_COLOR), width=pen)
            g.text(f"P{player}", small, a(HINT_COLOR), x - bw, y - 11 * s + 1.6 * s, bw, 22 * s, gdip.ALIGN_CENTER)
            x -= bw + 14 * s

    def _cover(self, path, size: int):
        key = (str(path), size)
        if key not in self._covers:
            image = gdip.Image.load(path) if path else None
            scaled = None
            if image is not None:
                scaled = gdip.Image.blank(size, size)
                with gdip.Graphics.on_image(scaled) as cg:
                    iw, ih = image.size()
                    side = min(iw, ih)
                    k = size / side
                    cg.image(image, round(-(iw - side) / 2 * k), round(-(ih - side) / 2 * k), round(iw * k),
                             round(ih * k))
                image.close()
            if len(self._covers) > 8:
                for old in self._covers.values():
                    if old is not None:
                        old.close()
                self._covers.clear()
            self._covers[key] = scaled
        return self._covers[key]

    @staticmethod
    def _clock_text(seconds: float) -> str:
        seconds = max(0, int(seconds))
        return f"{seconds // 60}:{seconds % 60:02d}"

    def _progress(self, g, a, x, y, w, h, info, knob: float = 0.0, pulse: float = 0.0) -> None:
        """Полоса прогресса; knob — радиус бегунка (0 — без него), pulse 0…1 — бегунок вспыхивает при перемотке."""
        part = info["elapsed"] / info["length"] if info.get("length") else 0.0
        g.rounded(x, y, w, h, h / 2, fill=a(argb(60, 220, 230, 255)))
        if part > 0:
            g.rounded(x, y, max(h, w * part), h, h / 2, fill=a(TEXT))
        if knob:
            cx, cy = x + w * min(1.0, part), y + h / 2
            if pulse > 0:
                g.ellipse(a(_mul_alpha(argb(110, 170, 205, 255), pulse)), cx, cy, knob * (1.6 + 0.9 * (1 - pulse)))
            g.ellipse(a(TEXT), cx, cy, knob * (1 + 0.35 * pulse))

    def _player_card(self, g, s, info, alpha, dx) -> None:
        """Справа в плеере: большая обложка, название, альбом, прогресс и время."""
        a = lambda color: _mul_alpha(color, alpha)  # noqa: E731
        x, y, size = round(820 * s) + dx, round(128 * s), round(260 * s)
        cover = self._cover(info.get("cover"), size)
        if cover is not None:
            g.blit(cover, x, y, alpha)
        else:
            g.rounded(x, y, size, size, 8 * s, fill=a(PANEL_FILL), outline=a(PANEL_LINE), width=max(1.0, 2 * s))
        g.rounded(x, y, size, size, 6 * s, outline=a(argb(90, 190, 220, 255)), width=max(1.0, 1.5 * s))
        if info.get("paused"):  # значок паузы поверх обложки
            g.rounded(x + size / 2 - 40 * s, y + size / 2 - 40 * s, 80 * s, 80 * s, 40 * s, fill=a(argb(150, 0, 0, 0)))
            for bx in (-14, 6):
                g.fill_rect(a(TEXT), round(x + size / 2 + bx * s), round(y + size / 2 - 18 * s), round(8 * s),
                            round(36 * s))
        w = 380 * s
        ty = y + size + 18 * s
        g.text(info["title"], self._fit(g, info["title"], SEMILIGHT, 30 * s, w), a(TEXT), x, ty, w, 40 * s)
        g.text(info.get("album", ""), g.font(LIGHT, 22 * s), a(HINT_COLOR), x, ty + 40 * s, w, 30 * s)
        now = clock()
        since = now - info.get("seek_at", 0.0)
        pulse = max(0.0, 1 - since / SEEK_FLASH) if info.get("seek_total") else 0.0
        self._progress(g, a, x, ty + 84 * s, w, max(3.0, 5 * s), info, knob=6 * s, pulse=pulse)
        small = g.font(LIGHT, 19 * s)
        shown = since < SEEK_LABEL and info.get("seek_total")
        if shown:  # «+10 с» / «−30 с» над бегунком, гаснет через секунду
            total = round(info["seek_total"])
            label = f"{'+' if total >= 0 else '−'}{abs(total)} с"
            k = 1 - ease((since - (SEEK_LABEL - 0.35)) / 0.35)
            g.text(label, g.font(SEMILIGHT, 21 * s), a(_mul_alpha(TEXT, k)), x + w / 2 - 60 * s, ty + 93 * s,
                   120 * s, 30 * s, gdip.ALIGN_CENTER)  # между «прошло» и «всего»
        g.text(self._clock_text(info["elapsed"]), small, a(HINT_COLOR), x, ty + 94 * s, 120 * s, 28 * s)
        if info.get("length"):
            g.text(self._clock_text(info["length"]), small, a(HINT_COLOR), x + w - 120 * s, ty + 94 * s, 120 * s,
                   28 * s, gdip.ALIGN_FAR)
        if "shuffle" in info:  # режимы и кнопки, которыми их переключать
            on = lambda flag: a(TEXT) if flag else a(HINT_COLOR)  # noqa: E731
            g.text(f"Перемешать: {'вкл' if info['shuffle'] else 'выкл'}  · SELECT", small, on(info["shuffle"]),
                   x, ty + 128 * s, w, 26 * s)
            g.text(f"Повтор трека: {'вкл' if info['repeat_one'] else 'выкл'}  · L2", small,
                   on(info["repeat_one"]), x, ty + 154 * s, w, 26 * s)

    def _toast(self, g, width, s, info, slide, k) -> None:
        """«Сейчас играет»: выезжает справа сверху, как плеер в Death Stranding 2, и уезжает обратно."""
        if k <= 0.01:
            return
        a = lambda color: _mul_alpha(color, k)  # noqa: E731
        w, h = 400 * s, 100 * s
        x = round(width - (w + 40 * s) * slide)  # выезжает из-за правого края (целые точки — без дрожи)
        y = 112 * s  # под строкой с часами и геймпадами
        g.rounded(x, y, w, h, 12 * s, fill=a(PANEL_FILL), outline=a(PANEL_LINE), width=max(1.0, 1.5 * s))
        size = round(76 * s)
        cover = self._cover(info.get("cover"), size)
        if cover is not None:
            g.blit(cover, round(x + 12 * s), round(y + 12 * s), k)
        tx, tw = x + 12 * s + size + 16 * s, w - size - 52 * s
        g.text("Пауза" if info.get("paused") else "Сейчас играет", g.font(LIGHT, 16 * s), a(HINT_COLOR), tx, y + 10 * s,
               tw, 22 * s)
        sound = info.get("sound")
        if sound is not None and not info.get("paused"):  # крошечный эквалайзер в углу плашки
            levels = sound.levels(info["elapsed"])
            for i in range(5):
                part = levels[i * len(levels) // 5:(i + 1) * len(levels) // 5]
                bar = max(2, round(15 * s * sum(part) / len(part)))
                g.fill_rect(a(TEXT), round(x + w - (40 - i * 6) * s), round(y + 28 * s) - bar, max(2, round(3.5 * s)), bar)
        g.text(info["title"], self._fit(g, info["title"], SEMILIGHT, 24 * s, tw), a(TEXT), tx, y + 30 * s, tw, 32 * s)
        g.text(info.get("album", ""), g.font(LIGHT, 16 * s), a(HINT_COLOR), tx, y + 60 * s, tw, 22 * s)
        self._progress(g, a, tx, y + h - 14 * s, tw, max(2.0, 3 * s), info)

    # --- неподвижный слой ----------------------------------------------------

    def prepare(self, screen: Screen, width: int, height: int) -> None:
        """Нарисовать неподвижный слой заранее (в потоке, который меняет экран), чтобы переход не дёргался."""
        if screen.is_dimmed:
            self.chrome(width, height, dimmed=True)
        if screen.is_alive or screen.state.get("player") and self.player is not None:
            self.chrome(width, height, bare=True)
        with screen.lock:
            self._ensure_layer(screen, width, height)

    def _ensure_layer(self, screen: Screen, width: int, height: int) -> None:
        if screen.layer is not None and screen.size == (width, height) and \
                screen.layer_key == self._layer_key(screen.state):
            return
        screen.close()
        screen.layer = DibImage(width, height)
        screen.size = (width, height)
        screen.layer_key = self._layer_key(screen.state)
        with gdip.Graphics.on_image(screen.layer.gp) as g:
            g.clear(0)
            if screen.state.get("intro"):
                pass  # заставка рисуется целиком кадрами, своих слоёв у неё нет
            elif screen.is_menu:
                self._menu_layer(g, width, height, screen.state)
            elif screen.is_page:
                self._page_layer(g, width, height, screen.state)
            else:
                self._loading_layer(g, width, height, screen.state)
        screen.layer.trim()

    def _layer_key(self, state: dict):
        # неподвижный слой меню зависит от прокрутки, но не от выбранного пункта
        items = tuple(state.get("items") or ())
        page = id(state.get("page")) if state.get("page") else None
        return (state.get("title"), state.get("subtitle"), items,
                scroll_first(len(items), state.get("selected", 0), state.get("first")),
                tuple(map(tuple, state.get("hints") or ())), page, state.get("pos"), state.get("note"), self.keys)

    def _chrome_layer(self, g, width, height, bare: bool = False) -> None:
        """Общее для всех меню и неподвижное при переходах: затемнение слева и логотип."""
        s = scale(width, height)
        if not bare:  # затемнение слева, чтобы пункты читались поверх кубиков
            g.gradient_rect(0, 0, round(width * 0.64), height, argb(150, 2, 6, 18), argb(0, 2, 6, 18))
        logo = self._logo_image()
        if logo is not None:
            lw, lh = logo.size()
            h = round(34 * s)
            g.image(logo, round(80 * s), round(60 * s), round(lw * h / lh), h)
        else:
            g.text(APP_NAME, g.font(SEMILIGHT, 36 * s), TEXT, 80 * s, 50 * s, 600 * s, 50 * s)

    def chrome(self, width: int, height: int, dimmed: bool = False, bare: bool = False) -> DibImage:
        """Общий слой. dimmed — ещё и с затемнением страниц, bare — один логотип."""
        key = "bare" if bare else dimmed
        with self._chrome_lock:
            layer = self._chrome.get(key)
            if layer is None or layer.size() != (width, height):
                if layer is not None:
                    layer.close()
                layer = self._chrome[key] = DibImage(width, height)
                with gdip.Graphics.on_image(layer.gp) as g:
                    g.clear(0)
                    self._chrome_layer(g, width, height, bare)
                    if dimmed:
                        g.fill_rect(PAGE_DIM, 0, 0, width, height)
                layer.trim()
            return layer

    def _follow_chrome(self, newest: Screen, dt: float) -> None:
        """Логотип, затемнение и часы стоят на месте, пока одно меню сменяет другое; гаснут в «Загрузке».

        Считать их видимость по самим меню нельзя: старое успевает погаснуть раньше, чем проступит новое,
        и логотип мигал бы при каждом переходе."""
        if newest.state.get("intro"):
            return  # заставка только что кончилась, меню появится в следующем кадре
        target = 1.0 if newest.is_menu or newest.is_page else 0.0
        dim, bare = float(newest.is_dimmed), float(newest.is_alive)
        if self.chrome_k is None:
            self.chrome_k = self.status_k = target  # окно только открывается: оно проявится целиком
            self.dim_k, self.bare_k = dim, bare
            return
        way = dt / CROSSFADE
        self.dim_k = min(dim, self.dim_k + way) if dim else max(dim, self.dim_k - way)
        self.bare_k = min(bare, self.bare_k + way) if bare else max(bare, self.bare_k - way)
        step = dt / CHROME_FADE
        self.chrome_k = min(target, self.chrome_k + step) if target else max(target, self.chrome_k - step)
        self.status_k = min(target, self.status_k + step) if target else max(target, self.status_k - step)

    @staticmethod
    def chrome_alpha(plan) -> float:
        """Общий слой на картинке-проверке: есть меню — есть и он."""
        return min(1.0, sum(alpha for screen, alpha, _dx in plan if screen.is_menu or screen.is_page))

    @staticmethod
    def _is_home(state) -> bool:
        """Есть строка внизу слева («Вставьте диск» в главном меню или note): подсказка к пункту — над ней.
        Диск уже вставлен (есть «Играть: …») — «Вставьте диск» не нужна, подсказка встаёт в нижнюю строку."""
        if state.get("note"):
            return True
        return not state.get("title") and not any(str(i).startswith(PLAY_PREFIX) for i in state.get("items") or ())

    def _rows(self, width: int, height: int, state: dict) -> list[tuple[int, tuple[int, int, int, int]]]:
        """Видимые пункты этого меню (menu_rows)."""
        return menu_rows(width, height, len(state["items"]), state.get("selected", 0), home=self._is_home(state),
                         first=state.get("first"))

    @staticmethod
    def _hints_of(state: dict) -> list:
        """Подсказки кнопок этого экрана: [(слово, значок)]."""
        page = state.get("page") or {}
        return state.get("hints") or page.get("hints") or (PAGE_HINTS if page else MENU_HINTS)

    def _menu_layer(self, g, width, height, state) -> None:
        s = scale(width, height)
        title = state.get("title") or ""
        if title:
            g.text(title, g.font(LIGHT, 30 * s), HINT_COLOR, 80 * s, 150 * s, width - 160 * s, 50 * s)
        items, rows = state["items"], self._rows(width, height, state)
        for i, (left, top, right, bottom) in rows:
            box = right - left - 40 * s
            g.text(items[i], self._fit(g, items[i], LIGHT, 40 * s, box), TEXT_DIM, left + 30 * s, top, box, bottom - top)
        if len(items) > VISIBLE_ROWS:  # стрелки «есть ещё» над и под списком
            arrow = max(1.5, 2 * s)
            cx = (rows[0][1][0] + rows[0][1][2]) / 2
            if rows[0][0] > 0:
                y = rows[0][1][1] - 14 * s
                g.line(HINT_COLOR, cx - 12 * s, y + 6 * s, cx, y - 6 * s, arrow)
                g.line(HINT_COLOR, cx, y - 6 * s, cx + 12 * s, y + 6 * s, arrow)
            if rows[-1][0] < len(items) - 1:
                y = rows[-1][1][3] + 14 * s
                g.line(HINT_COLOR, cx - 12 * s, y - 6 * s, cx, y + 6 * s, arrow)
                g.line(HINT_COLOR, cx, y + 6 * s, cx + 12 * s, y - 6 * s, arrow)
        if state.get("note"):
            g.text(state["note"], g.font(LIGHT, 26 * s), HINT_COLOR, 80 * s, height - 90 * s, width * 0.6, 50 * s)
        elif self._is_home(state):
            g.text(INSERT_DISC, g.font(LIGHT, 26 * s), HINT_COLOR, 80 * s, height - 90 * s, width * 0.6, 50 * s)
        self._buttons(g, width, height, s, self._hints_of(state))

    def _hint_boxes(self, g, width, height, s, hints) -> list[Hint]:
        """Где стоят подсказки кнопок: справа налево, в порядке hints."""
        font, small = g.font(LIGHT, 26 * s), g.font(SEMILIGHT, 17 * s)
        y, x, icon = height - 65 * s, width - 80 * s, 9 * s
        out = []
        for word, kind in hints:
            w = g.measure(word, font)
            right, cap = x - w - 10 * s, None
            if self.keys and kind in KEY_CAPS:
                cap = "Tab" if kind == "triangle" and word in TAB_WORDS else KEY_CAPS[kind]
                wide = max(26 * s, g.measure(cap, small) + 10 * s)
            elif kind in PILLS:
                cap, wide = PILLS[kind][0], PILLS[kind][1] * s
            else:
                wide = 3.2 * icon if kind == "lr" else 2 * icon
            left = right - wide
            cx = (left + right) / 2 if cap else right - (2 * icon if kind == "lr" else icon)
            out.append(Hint(word, kind, cap, left, right, cx, x - w, w, y))
            x = left - 36 * s
        return out

    def _buttons(self, g, width, height, s, hints) -> None:
        """Подсказки кнопок справа внизу: [(слово, значок)], справа налево. Значки рисуем сами —
        не во всех шрифтах они есть: cross ✕, circle ○, triangle △, square □, lr ‹ ›, ud ︿ ﹀, dpad — крестовина,
        r2 «R2». Пользуются клавиатурой или мышью — вместо них клавиши (KEY_CAPS)."""
        font, small = g.font(LIGHT, 26 * s), g.font(SEMILIGHT, 17 * s)
        icon = 9 * s
        pen = max(1.5, 2 * s)
        for one in self._hint_boxes(g, width, height, s, hints):
            kind, cx, y = one.kind, one.cx, one.y
            g.text(one.word, font, HINT_COLOR, one.word_x, y - 25 * s, one.word_w + 4 * s, 50 * s)
            if one.cap is not None:  # кнопка-«таблетка» с подписью: R2, L1 R1, Enter
                bw = one.right - one.left
                g.rounded(one.left, y - 11 * s, bw, 22 * s, 6 * s, outline=HINT_COLOR, width=pen)
                # GDI+ ставит по центру всю строку (с местом под хвосты букв), а у «R2» хвостов нет —
                # без сдвига надпись сидит выше середины рамки
                g.text(one.cap, small, HINT_COLOR, one.left, y - 11 * s + 1.6 * s, bw, 22 * s, gdip.ALIGN_CENTER)
            elif kind == "circle":
                g.ellipse(HINT_COLOR, cx, y, icon, width=pen)
            elif kind == "triangle":
                top, base = y - icon, y + icon * 0.75
                g.line(HINT_COLOR, cx, top, cx - icon, base, pen)
                g.line(HINT_COLOR, cx - icon, base, cx + icon, base, pen)
                g.line(HINT_COLOR, cx + icon, base, cx, top, pen)
            elif kind == "square":
                g.rounded(cx - icon * 0.85, y - icon * 0.85, icon * 1.7, icon * 1.7, 1.5 * s, outline=HINT_COLOR,
                          width=pen)
            elif kind == "lr":
                for sx in (-1, 1):
                    tip = cx + sx * icon * 1.4
                    g.line(HINT_COLOR, tip - sx * icon * 0.7, y - icon * 0.8, tip, y, pen)
                    g.line(HINT_COLOR, tip, y, tip - sx * icon * 0.7, y + icon * 0.8, pen)
            elif kind == "ud":
                for sy in (-1, 1):
                    tip = y + sy * icon * 1.35
                    g.line(HINT_COLOR, cx - icon * 0.8, tip - sy * icon * 0.7, cx, tip, pen)
                    g.line(HINT_COLOR, cx, tip, cx + icon * 0.8, tip - sy * icon * 0.7, pen)
            elif kind == "dpad":
                far, arm = icon * 1.1, icon * 0.4
                g.polygon([(cx + px, y + py) for px, py in (
                    (-arm, -far), (arm, -far), (arm, -arm), (far, -arm), (far, arm), (arm, arm),
                    (arm, far), (-arm, far), (-arm, arm), (-far, arm), (-far, -arm), (-arm, -arm))],
                    outline=HINT_COLOR, width=pen)
            else:
                g.line(HINT_COLOR, cx - icon, y - icon, cx + icon, y + icon, pen)
                g.line(HINT_COLOR, cx - icon, y + icon, cx + icon, y - icon, pen)

    # --- мышь -------------------------------------------------------------------

    def spot(self, state: dict, width: int, height: int, x: float, y: float) -> mouse.Spot:
        """Что на этом экране в точке (x, y) и какую кнопку там нажимает щелчок мыши."""
        nothing = mouse.Spot(mouse.EMPTY, 0, "left" if x < width / 3 else "right")
        items, page = state.get("items"), state.get("page")
        if state.get("intro") or not items and not page:
            return nothing
        s = scale(width, height)
        image = gdip.Image.blank(4, 4)  # только чтобы измерить слова
        try:
            with gdip.Graphics.on_image(image) as g:
                for i, (left, top, right, bottom, press) in enumerate(self._buttons_at(g, width, height, s, state)):
                    if left <= x <= right and top <= y <= bottom:
                        return mouse.Spot(mouse.HINT, i, press if isinstance(press, str) else self._hint_press(press, x, y))
                if items:
                    found = self._item_spot(g, state, width, height, s, x, y)
                    if found is None and state.get("player") and self.player is not None:
                        found = self.player.spot(width, s, x, y)
                    return found or nothing
        finally:
            image.close()
        if page.get("kind") == "grid" and page.get("thumbs"):
            for i, (left, top, w, h) in self._cells(width, height, page)[1]:
                if left <= x <= left + w and top <= y <= top + h:
                    return mouse.Spot(mouse.ITEM, i, "ok")
        return nothing

    def _buttons_at(self, g, width, height, s, state) -> list[tuple]:
        """Всё, что нажимается мышью, кроме самих пунктов: (левый край, верх, правый край, низ, что нажмёт —
        имя кнопки или подсказка, у которой это решает _hint_press)."""
        out = [(one.left - 12 * s, one.y - 21 * s, one.word_x + one.word_w + 12 * s, one.y + 21 * s, one)
               for one in self._hint_boxes(g, width, height, s, self._hints_of(state))]
        if state.get("player") and self.player is not None:
            out += self.player.buttons(g, width, s)
        return out

    def _item_spot(self, g, state, width, height, s, x, y) -> mouse.Spot | None:
        items, rows = state["items"], self._rows(width, height, state)
        for i, (left, top, right, bottom) in rows:
            if left <= x <= right and top <= y <= bottom:
                return mouse.Spot(mouse.ITEM, i, self._row_press(g, items[i], left, right, s, x))
        left, top, right, _bottom = rows[0][1]
        if abs(x - (left + right) / 2) <= 60 * s:  # стрелки «есть ещё» над и под списком
            if rows[0][0] > 0 and top - 34 * s <= y < top:
                return mouse.Spot(mouse.MORE, 0, "up")
            if rows[-1][0] < len(items) - 1 and rows[-1][1][3] < y <= rows[-1][1][3] + 34 * s:
                return mouse.Spot(mouse.MORE, 1, "down")
        return None

    def _row_press(self, g, text: str, left: float, right: float, s: float, x: float) -> str:
        """Щелчок по «‹» или «›» у настройки меняет её в эту сторону, по остальной строке — то же, что ✕."""
        if "‹" not in text or "›" not in text:
            return "ok"
        font = self._fit(g, text, LIGHT, 40 * s, right - left - 40 * s)
        start, arrow = left + 30 * s, g.measure("›", font)
        for sign, way in (("‹", "left"), ("›", "right")):
            edge = start + g.measure(text[:text.rindex(sign) + 1], font)
            if edge - arrow - 14 * s <= x <= edge + 14 * s:
                return way
        return "ok"

    @staticmethod
    def _hint_press(one: Hint, x: float, y: float) -> str | None:
        """Какую кнопку нажимает щелчок по подсказке. У парных (‹ ›, L1 R1) важно, по какой половине."""
        if one.kind == "lr":
            return "left" if x < one.cx else "right"
        if one.kind == "l1r1":
            return "l1" if x < one.cx else "r1"
        if one.kind == "ud":
            return "up" if y < one.y else "down"
        return HINT_PRESS.get(one.kind)

    @staticmethod
    def _cells(width: int, height: int, page: dict):
        return grid_cells(width, height, len(page["thumbs"]), page.get("selected", 0), page.get("cols", 4),
                          page.get("rows", 3), page.get("first"))

    def _hovered(self, g, width, height, s, screen, alpha, dx, dt) -> None:
        """Кнопка под курсором — в рамке: видно, что её можно нажать."""
        at = self.hover
        if at is not None:
            self._hover_at = at
        self._hover_k += ((at is not None) - self._hover_k) * (1 - math.exp(-16 * dt))
        if self._hover_k < 0.02 or not screen.is_menu and not screen.is_page:
            return
        buttons, k = self._buttons_at(g, width, height, s, screen.state), self._hover_k * alpha
        if self._hover_at < len(buttons):
            left, top, right, bottom, _press = buttons[self._hover_at]
            g.rounded(left + dx, top, right - left, bottom - top, 10 * s, fill=_mul_alpha(SELECT_FILL, k),
                      outline=_mul_alpha(SELECT_LINE, k), width=max(1.0, 1.5 * s))

    def _press_feedback(self, g, width, height, s, screen, now, alpha, dx) -> None:
        """Отклик на нажатие: значок кнопки внизу вспыхивает и от него расходится кольцо; на ✕ / △ / □
        в меню по рамке выбранного пункта ещё пробегает заливка."""
        if self.pressed is None:
            return
        kind, at = self.pressed
        t = now - at
        if t < 0 or t > max(PRESS_RING, PRESS_SWEEP + PRESS_FADE):
            return
        state = screen.state
        hints = self._hint_boxes(g, width, height, s, self._hints_of(state)) if t < PRESS_RING else []
        one = next((hint for hint in hints if hint.kind == kind), None)
        if one is not None:
            p = t / PRESS_RING
            glow, ring = _mul_alpha(argb(150, 190, 220, 255), (1 - p) ** 2 * alpha), argb(200, 200, 230, 255)
            ring, pen, wide = _mul_alpha(ring, (1 - p) * alpha), max(1.0, 2 * s), (one.right - one.left) / 2
            if one.cap is not None and wide > 15 * s:  # длинная клавиша: вспыхивает вся
                g.rounded(one.left + dx, one.y - 11 * s, 2 * wide, 22 * s, 6 * s, fill=glow)
                far = 10 * ease_out(p) * s
                g.rounded(one.left - far + dx, one.y - 11 * s - far, 2 * (wide + far), 22 * s + 2 * far, 6 * s + far,
                          outline=ring, width=pen)
            else:
                g.ellipse(glow, one.cx + dx, one.y, 15 * s)
                g.ellipse(ring, one.cx + dx, one.y, (14 + 16 * ease_out(p)) * s, width=pen)
        if screen.is_menu and kind in ("cross", "triangle", "square"):
            row = dict(self._rows(width, height, state)).get(state.get("selected", 0))
            if row is None:
                return
            left, top, right, bottom = row
            fill = ease_out(min(1.0, t / PRESS_SWEEP))
            fade = 1 - ease(max(0.0, t - PRESS_SWEEP) / PRESS_FADE)
            if fade <= 0.01:
                return
            w = max(20 * s, (right - left) * fill)
            g.rounded(left + dx, screen.highlight_y if screen.highlight_y is not None else top, w, bottom - top,
                      10 * s, fill=_mul_alpha(PRESS_FILL, fade * alpha))

    def _description(self, g, width, height, s, screen, now, alpha, dx) -> None:
        """Подсказка к выбранному пункту — над «Вставьте диск» (или внизу, если этой строки нет)."""
        state = screen.state
        texts, selected = state.get("descriptions") or [], state.get("selected", 0)
        if selected >= len(texts) or not texts[selected]:
            screen.desc_sel = None
            return
        if screen.desc_sel != selected:
            screen.desc_sel, screen.desc_since = selected, now
        k = ease((now - screen.desc_since) / DESC_FADE) * alpha
        if self._is_home(state):
            # главное меню: над строкой «Вставьте диск» (список поднят так, чтобы не наезжать, см. menu_rows)
            y, w = home_desc_y(width, height), width * 0.58
        else:
            # подменю: в нижней строке, но не дальше начала подсказок кнопок справа
            y = height - 90 * s
            left_of_hints = self._hint_boxes(g, width, height, s, self._hints_of(state))[-1].left - 36 * s
            w = min(width * 0.58, left_of_hints - 80 * s - 40 * s)
        text = texts[selected]
        g.text(text, self._fit(g, text, LIGHT, 26 * s, w), _mul_alpha(DESC_COLOR, k), 80 * s + dx, y, w, 50 * s)

    def _page_layer(self, g, width, height, state) -> None:
        """Страница книжки (reader.py): глава слева, картинки справа, номер страницы внизу."""
        s = scale(width, height)
        page = state["page"]
        kind = page.get("kind")
        if kind == "cover":
            g.text(page.get("title", ""), g.font(SEMILIGHT, 72 * s), TEXT, 80 * s, 250 * s, width - 160 * s, 90 * s)
            g.text(page.get("subtitle", ""), g.font(LIGHT, 32 * s), HINT_COLOR, 84 * s, 345 * s, width - 160 * s,
                   50 * s)
        elif kind == "photo":
            self._photo(g, width, height, s, page)
        elif kind == "grid":
            self._grid(g, width, height, s, page)
        elif kind == "controls":
            controls.draw_page(g, width, height, s, page, self._pad_picture, self._logo_image())
        elif kind == "scene":
            pass  # живая страница рисует себя сама, каждый кадр (_scene)
        elif kind == "numbers":
            g.text(page.get("title", ""), g.font(LIGHT, 40 * s), TEXT, reader.TEXT_X * s, reader.HEAD_Y * s,
                   width, reader.HEAD_H * s)
            items = page.get("items", [])
            cols = 3
            for i, (value, label) in enumerate(items):
                cx = (reader.TEXT_X + (i % cols) * 360) * s
                cy = (230 + (i // cols) * 170) * s
                g.text(value, self._fit(g, value, SEMILIGHT, 76 * s, 330 * s), TEXT, cx, cy, 340 * s, 90 * s)
                g.paragraph(label, g.font(LIGHT, 24 * s), HINT_COLOR, cx + 4 * s, cy + 92 * s, 300 * s, 70 * s)
        else:
            head_color = HINT_COLOR if page.get("cont") else TEXT
            g.text(page.get("heading", ""), self._fit(g, page.get("heading", ""), LIGHT, 40 * s, reader.TEXT_W * s),
                   head_color, reader.TEXT_X * s, reader.HEAD_Y * s, reader.TEXT_W * s, reader.HEAD_H * s)
            font = g.font(LIGHT, PAGE_TEXT * s)
            y = reader.TEXT_TOP * s
            for text in page.get("paras", []):
                h = g.paragraph_height(text, font, reader.TEXT_W * s)
                g.paragraph(text, font, PAGE_TEXT_COLOR, reader.TEXT_X * s, y, reader.TEXT_W * s, h + 4 * s)
                y += h + reader.PARA_GAP * s
            self._page_images(g, s, page.get("images", []))
        if state.get("pos"):
            g.text(state["pos"], g.font(LIGHT, 26 * s), HINT_COLOR, 80 * s, height - 90 * s, 300 * s, 50 * s)
        self._buttons(g, width, height, s, self._hints_of(state))

    def _photo(self, g, width, height, s, page) -> None:
        """Снимок экрана из галереи: почти на весь экран (по центру, с сохранением пропорций), подпись под ним."""
        top, bottom = 104 * s, height - 150 * s
        left, right = 80 * s, width - 80 * s
        g.fill_rect(PAGE_DIM, 0, 0, width, height)
        g.fill_rect(argb(150, 0, 0, 0), 0, 0, width, height)
        image = gdip.Image.load(page.get("path", ""))
        h = 0.0
        if image is not None:
            try:
                iw, ih = image.size()
                k = min((right - left) / iw, (bottom - top) / ih)
                w, h = iw * k, ih * k
                x, y = left + (right - left - w) / 2, top + (bottom - top - h) / 2
                g.image(image, round(x), round(y), round(w), round(h))
                g.rounded(x, y, w, h, 3 * s, outline=argb(90, 190, 220, 255), width=max(1.0, 1.5 * s))
            finally:
                image.close()
        else:
            g.text("Снимок не открылся", g.font(LIGHT, 30 * s), HINT_COLOR, left, (top + bottom) / 2 - 20 * s,
                   right - left, 50 * s, gdip.ALIGN_CENTER)
        caption_y = top + (bottom - top + h) / 2 + 10 * s if h else bottom + 10 * s
        g.text(page.get("caption", ""), g.font(LIGHT, 24 * s), TEXT, left, caption_y, right - left, 36 * s,
               gdip.ALIGN_CENTER)

    def _grid(self, g, width, height, s, page) -> None:
        """Сетка превью снимков: cols × rows клеток 16:9, выбранная — в рамке, подпись выбранного под сеткой.
        Длинная сетка прокручивается по строкам так, чтобы выбранная строка была видна."""
        thumbs, selected = page.get("thumbs", []), page.get("selected", 0)
        cols, rows = page.get("cols", 4), page.get("rows", 3)
        if not thumbs:
            g.text(NO_SHOTS, g.font(SEMILIGHT, 44 * s), TEXT, 80 * s, height / 2 - 60 * s, width - 160 * s, 60 * s,
                   gdip.ALIGN_CENTER)
            g.text(NO_SHOTS_HELP, g.font(LIGHT, 26 * s), HINT_COLOR, 80 * s, height / 2 + 10 * s, width - 160 * s,
                   44 * s, gdip.ALIGN_CENTER)
            return
        first, cells = self._cells(width, height, page)
        total_rows = (len(thumbs) + cols - 1) // cols
        if first > 0 or first + rows < total_rows:  # стрелки «есть ещё» справа от сетки
            cx = cells[0][1][0] + cols * cells[0][1][2] + (cols - 1) * 20 * s + 30 * s
            arrow = max(1.5, 2 * s)
            for show, y, d in ((first > 0, 130 * s, -1), (first + rows < total_rows, 578 * s, 1)):
                if show:
                    g.line(HINT_COLOR, cx - 12 * s, y - 6 * d * s, cx, y + 6 * d * s, arrow)
                    g.line(HINT_COLOR, cx, y + 6 * d * s, cx + 12 * s, y - 6 * d * s, arrow)
        for n, (x, y, cell_w, cell_h) in cells:
            g.rounded(x, y, cell_w, cell_h, 6 * s, fill=argb(120, 0, 0, 0))
            image = gdip.Image.load(thumbs[n]) if thumbs[n] else None
            if image is not None:
                try:
                    iw, ih = image.size()
                    k = min(cell_w / iw, cell_h / ih)
                    w, h = iw * k, ih * k
                    g.image(image, round(x + (cell_w - w) / 2), round(y + (cell_h - h) / 2), round(w), round(h))
                finally:
                    image.close()
            if n == selected:
                g.rounded(x - 5 * s, y - 5 * s, cell_w + 10 * s, cell_h + 10 * s, 9 * s,
                          outline=SELECT_LINE, width=max(2.0, 3 * s))
            else:
                g.rounded(x, y, cell_w, cell_h, 6 * s, outline=argb(60, 190, 220, 255), width=max(1.0, 1 * s))
        g.text(page.get("caption", ""), self._fit(g, page.get("caption", ""), LIGHT, 26 * s, width * 0.5), TEXT,
               80 * s, 606 * s, width * 0.5, 40 * s)

    def _page_images(self, g, s, images) -> None:
        if not images:
            return
        caption_h, gap = 30 * s, 16 * s
        top, bottom = reader.IMG_TOP * s, reader.IMG_BOTTOM * s
        n = len(images)
        box_h = (bottom - top - n * caption_h - (n - 1) * gap) / n
        box_w = reader.IMG_W * s
        y = top
        for path, caption in images:
            image = gdip.Image.load(path)
            if image is not None:
                try:
                    iw, ih = image.size()
                    k = min(box_w / iw, box_h / ih)
                    w, h = iw * k, ih * k
                    x = reader.IMG_X * s + (box_w - w) / 2
                    top_y = y + (box_h - h) / 2
                    g.image(image, round(x), round(top_y), round(w), round(h))
                    g.rounded(x, top_y, w, h, 3 * s, outline=argb(90, 190, 220, 255), width=max(1.0, 1.5 * s))
                    left = reader.IMG_X * s
                    g.text(caption, g.font(LIGHT, 20 * s), HINT_COLOR, left, top_y + h + 4 * s, box_w,
                           caption_h, gdip.ALIGN_CENTER)
                finally:
                    image.close()
            y += box_h + caption_h + gap

    def _loading_layer(self, g, width, height, state) -> None:
        s = scale(width, height)
        g.fill_rect(argb(90, 0, 0, 0), 0, 0, width, height)
        left, top, right, bottom = loading_panel(width, height)
        g.rounded(left, top, right - left, bottom - top, 14 * s, fill=PANEL_FILL, outline=PANEL_LINE,
                  width=max(1.0, 2 * s))
        title = state.get("title", "")
        box = right - left - 60 * s
        g.text(title, self._fit(g, title, LIGHT, 46 * s, box), TEXT, left + 30 * s, top + 30 * s,
               box, 70 * s, gdip.ALIGN_CENTER)
        note = state.get("subtitle") or ""
        loading = not note or note.startswith("Загрузка")
        g.text("Загрузка" if loading else note, g.font(LIGHT, 26 * s), HINT_COLOR, left + 30 * s, top + 110 * s,
               right - left - 60 * s, 40 * s, gdip.ALIGN_CENTER)

    # --- движущиеся части ---------------------------------------------------

    def _live(self, g, width, height, screen: Screen, now: float, alpha: float, dx: int, dt: float) -> None:
        s = scale(width, height)
        a = lambda color: (color & 0x00FFFFFF) | (round(((color >> 24) & 255) * alpha) << 24)  # noqa: E731
        state = screen.state
        if screen.is_menu:
            items, selected = state["items"], state.get("selected", 0)
            row = dict(self._rows(width, height, state)).get(selected)
            if row is None:
                return
            left, top, right, bottom = row
            # рамка плавно доезжает до выбранного пункта
            if screen.highlight_y is None:
                screen.highlight_y = top
            screen.highlight_y += (top - screen.highlight_y) * (1 - math.exp(-SELECT_SPEED * dt))
            if abs(screen.highlight_y - top) < 0.5:
                screen.highlight_y = top
            y = screen.highlight_y
            g.rounded(left + dx, y, right - left, bottom - top, 10 * s, fill=a(SELECT_FILL), outline=a(SELECT_LINE),
                      width=max(1.0, 2 * s))
            box = right - left - 40 * s
            # яркий текст выбранного пункта — поверх тусклого из слоя; проявляется по мере подъезда рамки
            near = max(0.0, 1 - abs(y - top) / max(1.0, bottom - top))
            self._press_feedback(g, width, height, s, screen, now, alpha, dx)  # заливка — под текстом
            g.text(items[selected], self._fit(g, items[selected], LIGHT, 40 * s, box), a(_mul_alpha(TEXT, near)),
                   left + 30 * s + dx, top, box, bottom - top)
            self._description(g, width, height, s, screen, now, alpha, dx)
            self._medal(g, width, s, screen, now, alpha)
            return
        if screen.is_page:
            if state["page"].get("kind") == "controls" and not state["page"].get("mouse"):
                self._pad_picture.follow(self.pad, dt)
                cx, cy, k = controls.place(width, height, s)
                self._pad_picture.live(g, cx + dx, cy, k, alpha)
            elif state["page"].get("kind") == "scene":
                self._scene(g, width, height, s, state["page"]["scene"], now, dt, alpha)
            self._press_feedback(g, width, height, s, screen, now, alpha, dx)
            return
        if state.get("intro"):
            return  # у заставки ничего своего поверх фона нет
        note = state.get("subtitle") or ""
        if not note or note.startswith("Загрузка"):
            left, top, right, bottom = loading_panel(width, height)
            t = now - self._started
            for i in range(3):
                # мягкая волна по трём точкам
                k = 0.5 + 0.5 * math.cos(2 * math.pi * (t * 1.2 - i / 3))
                g.ellipse(a(argb(round(80 + 175 * k), 170, 205, 255)), width / 2 + (i - 1) * 24 * s + dx,
                          top + 170 * s, 5 * s)


    def _scene(self, g, width, height, s, scene, now, dt, alpha) -> None:
        """Живая страница: дух консоли, мини-игра. Ошибка в ней меню не мешает: picker.live() её закроет."""
        if scene.failed:
            return
        try:
            scene.typing = self.keys
            scene.live(g, width, height, s, now, dt, alpha)
        except Exception:
            log.exception("Живая страница сломалась")
            scene.failed = True

    def _medal(self, g, width, s, screen: Screen, now, alpha) -> None:
        """Список наград: справа, на месте коробки, — медаль выбранной. Сменилась — разворачивается лицом.
        Вместо медали бывает своя картинка: функция (g, x, y, s, now, alpha)."""
        rows, selected = screen.state.get("medals") or [], screen.state.get("selected", 0)
        if selected >= len(rows) or rows[selected] is None:
            return
        t = now - screen.desc_since if screen.desc_sel == selected else 10.0
        k = ease(t / 0.25) * alpha
        x, y = (760 * s + width - 80 * s) / 2, 330 * s
        if callable(rows[selected]):
            try:
                rows[selected](g, x, y, s, now, k)
            except Exception:
                log.exception("Картинка пункта: дальше список без неё")
                screen.state["medals"] = [None if i == selected else row for i, row in enumerate(rows)]
            return
        award, earned = rows[selected]
        turn = -80 * (1 - ease_out(t / 0.7)) + 24 * math.sin(now * 0.9)
        awards.medal(g, x, y, 150 * s, award, k, earned, turn)
        g.text(awards.GRADES[award.grade] if earned else "Ещё не получена", g.font(LIGHT, 24 * s),
               _mul_alpha(HINT_COLOR, k), x - 200 * s, y + 166 * s, 400 * s, 40 * s, gdip.ALIGN_CENTER)

    def _award(self, g, width, s, now, dt, newest: Screen, music: dict | None) -> None:
        """Новая награда выезжает справа. Ждёт, пока на экране обычное меню: ни загрузке, ни разговору с духом,
        ни мини-игре она не мешает."""
        toast = music is not None and 0 <= now - music.get("announce", 0.0) < TOAST_TIME  # «Сейчас играет»
        level = TOAST_Y + (112 if toast else 0)
        if self._award_now is None:
            calm = newest.is_menu or newest.is_page and newest.state["page"].get("kind") != "scene"
            if not self.awards or not calm or now - newest.since < CROSSFADE:
                return
            self._award_now, self._award_y = (self.awards.popleft(), now), level
            threading.Thread(target=self.on_award, name="award", daemon=True).start()
        award, since = self._award_now
        t = now - since
        if t >= AWARD_TIME:
            self._award_now = None
            return
        self._award_y += (level - self._award_y) * (1 - math.exp(-9 * dt))
        k = ease_out(t / 0.7) * (1 - ease((t - (AWARD_TIME - 0.6)) / 0.6))
        if k <= 0.01:
            return
        a = lambda color: _mul_alpha(color, k)  # noqa: E731
        w, h = 430 * s, 100 * s
        x, y = round(width - (w + 40 * s) * k), round(self._award_y * s)
        g.rounded(x, y, w, h, 12 * s, fill=a(PANEL_FILL), outline=a(PANEL_LINE), width=max(1.0, 1.5 * s))
        mx, my = x + 56 * s, y + h / 2
        shine = max(0.0, 1 - abs(t - 0.75) / 0.6)
        if shine > 0.01:
            g.glow(a(argb(round(200 * shine), *awards.METALS[award.grade][0])), mx, my, 74 * s)
        awards.medal(g, mx, my, 39 * s, award, k, True, 360 * (1 - ease_out((t - 0.15) / 1.3)) + 16 * math.sin(now * 1.4))
        tx, tw = x + 108 * s, w - 124 * s
        g.text(f"Награда  · {awards.GRADES[award.grade].lower()}", g.font(LIGHT, 16 * s), a(HINT_COLOR), tx, y + 10 * s, tw, 22 * s)
        g.text(award.title, self._fit(g, award.title, SEMILIGHT, 26 * s, tw), a(TEXT), tx - 2 * s, y + 31 * s, tw, 34 * s)
        g.text(award.text, self._fit(g, award.text, LIGHT, 17 * s, tw), a(HINT_COLOR), tx, y + 65 * s, tw, 24 * s)

    def _extras(self, g, width, height, s, now, dt, newest: Screen, music: dict | None) -> None:
        """Кот и награды — поверх всего. Сломается — меню останется, просто без них."""
        try:
            if self.cat is not None:
                self.cat.follow(width / s, dt)
                self.cat.draw(g, width, height, s)
            self._award(g, width, s, now, dt, newest, music)
        except Exception:
            log.exception("Кот и награды: до перезапуска обойдёмся без них")
            self.cat, self._award_now = None, None
            self.awards.clear()


DESC_FADE = 0.3   # подсказка к пункту проявляется при смене выбора
DESC_COLOR = argb(215, 225, 235, 255)


def _mul_alpha(color: int, k: float) -> int:
    return (color & 0x00FFFFFF) | (round(((color >> 24) & 255) * k) << 24)


Screen.layer_key = None  # заполняется при первой отрисовке


def _cursor() -> tuple[int, int]:
    point = wt.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    return point.x, point.y


class Splash:
    CLASS_NAME = "ShadowMosesSplash"

    def __init__(self, theme_folder: Path | None = None, autohide: float = 20.0):
        self.hwnd = None
        self._state: dict = {"title": "", "subtitle": "", "items": [], "selected": 0}
        self._autohide_ms = int(autohide * 1000)
        self._wndproc = winapi.WNDPROC(self._window_proc)
        self.theme = Theme(theme_folder)
        self.muted = False  # звуки меню выключены в настройках
        self._intro: IntroDecoder | None = None  # идёт заставка при включении
        self._intro_sound: waveout.WaveOut | None = None
        self._intro_hiding = False  # заставка подошла к концу: меню уже позвали
        self._intro_over: float | None = None  # заставку включили из меню в этот момент: оно в ней растворяется
        self._intro_then = None
        self._shown = False  # в окне уже есть картинка (пока новой нет, остаётся прежняя)
        self._blocking = False  # мышь и клавиатура сейчас перехватываются
        self._saver_on = False   # заставка простоя
        self._saver_since = 0.0
        self.volume = 1.0   # громкость звуков меню — та же, что у игр (0…1)
        self._sounds: dict = {}
        self.rumble = None  # → gamepad.XInput.rumble: геймпад вздрагивает в такт заставке
        self._painter = Painter(self.theme)
        self._painter.on_award = self._award_shown
        from .covers import Covers  # не наверху файла: covers сам берёт отсюда рисование и распаковку
        self._covers = self._painter.covers = Covers(theme_folder / "covers" if theme_folder else None)
        if theme_folder is not None and (theme_folder / "player" / "albums" / "covers.json").is_file():
            try:
                from .player_view import PlayerView
                self._painter.player = PlayerView(self._painter, theme_folder / "player")
            except Exception:
                log.exception("Плеер: остаётся простая карточка")
        self._decoder = self._backdrop_decoder()
        self._lock = threading.Lock()
        self._screens: list[Screen] = []
        self._visible = False
        self._shown_at = 0.0
        self._fading_out_at: float | None = None
        self._wake = threading.Event()
        self._stop = False
        self._render_thread: threading.Thread | None = None
        self._size = (0, 0)
        self._alpha = 0  # текущая прозрачность окна (0–255)
        self.mouse = mouse.Mouse()
        self.mouse.on_rest = lambda: self.hwnd and user32.PostMessageW(self.hwnd, WM_SPLASH_CURSOR, 0, 0)
        self._arrow = user32.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))

    def _backdrop_decoder(self) -> FrameDecoder:
        # фон — 30 кадров/с (у кубиков — каждый второй из 60): ровно и без рывков, а меню и переходы — 60 кадров/с
        return FrameDecoder(self.theme.backdrop_frames(0, 0), fps=BG_FPS,
                            pick=lambda size: self.theme.backdrop_frames(*size))

    def set_backdrop(self, name: str) -> None:
        """Другой фон меню («Настройки» → «Фон меню»): "city" или "cubes". Меню открыто — сменится сразу."""
        if name == self.theme.backdrop:
            return
        self.theme.backdrop = name
        new = self._backdrop_decoder()
        if self.hwnd:
            new.start()
        with self._lock:
            old, self._decoder = self._decoder, new
        if old.active:
            new.activate(True, self._size)
        old.stop(free=True)
        log.info("Фон меню: %s", name)

    def create(self) -> bool:
        """Создать окно (в главном потоке, до цикла сообщений). False — не вышло, работаем без заставки."""
        if not gdip.startup():
            return False
        hinstance = winapi.kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinstance
        wc.lpszClassName = self.CLASS_NAME
        user32.RegisterClassW(ctypes.byref(wc))
        self.hwnd = user32.CreateWindowExW(
            WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED | WS_EX_TRANSPARENT,
            self.CLASS_NAME, "Shadow Moses", WS_POPUP, 0, 0, 1, 1, None, None, hinstance, None,
        )
        if not self.hwnd:
            log.warning("Не удалось создать заставку: ошибка %d", ctypes.get_last_error())
            return False
        # Содержимое окна задаём только через UpdateLayeredWindow (SetLayeredWindowAttributes его бы отключил):
        # до первого готового кадра окно пустое и невидимое — ничего не мелькает.
        self._decoder.start()
        self._render_thread = threading.Thread(target=self._render_loop, name="splash-render", daemon=True)
        self._render_thread.start()
        return True

    # --- можно вызывать из любого потока -----------------------------------

    def play_intro(self, wait: float = 4.0, then=None, names: Iterable[str] = ()) -> bool:
        """Заставка при включении консоли (кадры theme/intro, звук theme/intro.wav). Вызывать не из
        главного потока: сначала ждёт, пока распакуются первые кадры. False — заставки нет.
        then() — что сделать, когда заставка доиграла (например, открыть меню); без него окно гаснет.
        names — чью заставку: имена игры или её диска (Theme.intro_clip); своей нет — играет обычная."""
        size = user32.GetSystemMetrics(SM_CXSCREEN), user32.GetSystemMetrics(SM_CYSCREEN)
        frames, wave_file = self.theme.intro_clip(*size, names)
        if not self.hwnd or not frames:
            return False
        intro = IntroDecoder(frames)
        intro.start()
        intro.activate(True, size)
        sound = None if self.muted else self._intro_wave(wave_file)
        # шрифты, логотип и слой меню — заранее: первый текст рисуется до полусекунды, а в конце заставки
        # меню должно появиться сразу
        warm = Screen({"items": [APP_NAME], "title": APP_NAME, "note": APP_NAME}, 0.0)
        try:
            self._painter.chrome(*size)
            self._painter.prepare(warm, *size)
        except Exception:
            log.exception("Слой меню")
        warm.close()
        deadline = clock() + wait
        while clock() < deadline and not intro.warmed():
            time.sleep(0.02)
        log.info("Заставка при включении: %s, %d кадров", frames[0].parent.relative_to(self.theme.folder).as_posix(),
                 len(frames))
        self._set_state({"title": "", "subtitle": "", "items": [], "selected": 0, "intro": True})
        if sound is not None and not sound.start():
            sound = None
        with self._lock:
            self._intro_sound = sound
            intro.started = clock() + 0.02  # дальше картинка подстроится под часы звука
            self._intro = intro
            self._intro_hiding = False
            self._intro_then = then
            self._intro_over = clock() if self._visible else None
        self._decoder.activate(False)  # фон меню заставка включит сама, под конец
        user32.PostMessageW(self.hwnd, WM_SPLASH_SHOW, 1, 0)
        if self.rumble is not None and wave_file is not None:
            threading.Thread(target=self._rumble_along, args=(intro, wave_file.with_suffix(".beat")), name="intro-beat",
                             daemon=True).start()
        return True

    def _rumble_along(self, intro: IntroDecoder, beat: Path) -> None:
        """Геймпад вздрагивает вместе с ударами заставки. Файл .beat рядом со звуком — сила вибрации (0…255),
        BEAT_RATE значений в секунду; нет его — заставка без вибрации."""
        if not beat.is_file():
            return
        last = 0
        try:
            levels = beat.read_bytes()
            while self._intro is intro and (i := int((clock() - intro.started) * BEAT_RATE)) < len(levels):
                level = levels[i] if i >= 0 else 0
                if level != last:
                    self.rumble(level / 255)
                    last = level
                time.sleep(0.008)
        except Exception:
            log.exception("Вибрация заставки")
        finally:
            if last:
                self.rumble(0.0)

    def _intro_wave(self, path: Path | None) -> "waveout.WaveOut | None":
        if path is None:
            return None
        try:
            return waveout.WaveOut(scaled_wav(path.read_bytes(), self.volume))
        except Exception:
            log.exception("Звук заставки")
            return None

    def _follow_sound(self, intro: IntroDecoder, now: float) -> None:
        """Подвести картинку к часам звука: удар на экране и удар в колонках — в один миг."""
        sound = self._intro_sound
        position = sound.position() if sound is not None else None
        if not position or position > sound.length - 0.5:
            return  # ещё не зазвучал или уже кончается
        error = now - position - intro.started
        if abs(error) > INTRO_SYNC:
            self._intro_sound = None  # звуковая карта замолчала или отключилась — досмотрим без неё
            threading.Thread(target=sound.stop, name="intro-sound", daemon=True).start()
            log.warning("Звук заставки сбился на %.0f мс", error * 1000)
        else:
            intro.started += error * (0.2 if position < 0.8 else 0.03)

    def _block_input(self, on: bool) -> None:
        """Меню, книжка, заставка: мышь и клавиатура не уходят в окна под ними. Загрузка игры — пропускает."""
        if on == self._blocking:
            return
        self._blocking = on
        style = user32.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
        style = style & ~WS_EX_TRANSPARENT if on else style | WS_EX_TRANSPARENT
        user32.SetWindowLongW(self.hwnd, GWL_EXSTYLE, style)
        self.mouse.place(*_cursor())
        if on:
            user32.ClipCursor(None)  # игра под меню могла запереть курсор у себя в окне
            BLOCK.start()
        else:
            BLOCK.stop()

    def _stop_intro(self) -> None:
        with self._lock:
            intro, self._intro = self._intro, None
            sound, self._intro_sound = self._intro_sound, None
            finished, visible = self._intro_hiding, self._visible
        if intro is None:
            return
        intro.stop(free=True)
        # конец заставки — уже фон меню с логотипом: он остаётся на месте, часы и пункты проступают поверх
        self._painter.chrome_k = 1.0 if finished else 0.0
        self._painter.status_k = 0.0
        if visible:
            self._decoder.activate(True, self._size)
        if sound is not None:
            def quiet() -> None:
                if finished:
                    time.sleep(max(0.0, sound.length - (sound.position() or sound.length)))  # последний звон — дозвучит
                sound.stop()
            threading.Thread(target=quiet, name="intro-sound", daemon=True).start()

    def show(self, title: str, subtitle: str = "Загрузка…") -> None:
        if self.hwnd:
            self._set_state({"title": title, "subtitle": subtitle, "items": [], "selected": 0})
            user32.PostMessageW(self.hwnd, WM_SPLASH_SHOW, 0, 0)

    def show_menu(self, title: str, items: list[str], selected: int, hint: str = "",
                  hints: list | None = None, note: str = "", player: bool = False,
                  descriptions: list[str] | None = None, covers: list | None = None,
                  medals: list | None = None) -> None:
        """Меню (главное по RESET или выбор игры сборника). Пока оно открыто, окно само не прячется.
        hints — подсказки кнопок внизу справа [(слово, значок)], note — строка внизу слева,
        covers — чья коробка справа у каждого пункта: имена картинок; None у пункта — как в set_covers().
        medals — вместо коробки награда: у каждого пункта (awards.Award, получена ли), своя картинка или None."""
        if self.hwnd:
            self._set_state({"title": title, "subtitle": hint, "items": list(items), "selected": selected,
                             "hints": hints, "note": note, "player": player, "descriptions": descriptions,
                             "covers": covers, "medals": medals})
            user32.PostMessageW(self.hwnd, WM_SPLASH_SHOW, 1, 0)

    def show_page(self, page: dict, pos: str, direction: int = 1) -> None:
        """Страница книжки (reader.py); direction -1 — листаем назад, страница выезжает слева."""
        if self.hwnd:
            self._set_state({"title": "", "subtitle": "", "items": [], "selected": 0, "page": page, "pos": pos,
                             "dir": direction})
            user32.PostMessageW(self.hwnd, WM_SPLASH_SHOW, 1, 0)

    def update_hints(self, hints: list) -> None:
        """Сменить подсказки кнопок открытого меню на месте (у пунктов статистики они разные)."""
        self._update(hints=list(hints))

    def update_page(self, page: dict, pos: str) -> None:
        """Сменить страницу на месте, без перехода (сетка снимков: рамка выбора переехала).
        page["still"] — снимок выбрали мышью: сетка остаётся на месте."""
        if not self.hwnd:
            return
        before = self._state.get("page")
        if page.get("still") and before and before.get("thumbs"):
            page = {**page, "first": self._painter._cells(*self._size, before)[0]}
        with self._lock:
            screen = self._screens[-1] if self._screens and self._screens[-1].is_page else None
            if screen is not None:
                self._state = {**self._state, "page": page, "pos": pos}
                screen.state = self._state
        if screen is None:
            self.show_page(page, pos)
            return
        if self._size != (0, 0):
            self._painter.prepare(screen, *self._size)

    def show_pad(self, state) -> None:
        """Что сейчас нажато на геймпадах (gamepad.PadState) — загорится на странице «Управление»."""
        self._painter.pad = state

    def set_status(self, status) -> None:
        """status() → часы и геймпады для строки состояния вверху справа."""
        self._painter.status = status

    def player_view(self, on: bool) -> bool:
        """Плеер на весь экран («Сейчас играет») вместо списка треков. False — такого вида нет."""
        player = self._painter.player
        if player is None:
            return False
        player.on = on
        return True

    def award(self, award) -> None:
        """Показать новую награду: сразу, если открыто меню, иначе — когда его откроют."""
        self._painter.awards.append(award)

    def _award_shown(self) -> None:
        """Плашка награды выехала (зовётся в отдельном потоке): звук и короткий толчок геймпада."""
        self.play("award")
        if self.rumble is not None:
            try:
                self.rumble(0.4)
                time.sleep(0.12)
            finally:
                self.rumble(0.0)

    def set_cat(self, cat) -> None:
        """Кто выходит погулять по главному меню, когда его не трогают: кот (cat.Cat) или гости по очереди (box.Guests)."""
        self._painter.cat = cat

    def idle_for(self, seconds: float | None) -> None:
        """Сколько секунд не трогают главное меню (None — открыто не оно): по этому числу живёт кот."""
        if self._painter.cat is not None:
            self._painter.cat.idle = seconds

    def set_covers(self, default) -> None:
        """default() → чья коробка стоит справа на пунктах не про игру: диск в приводе или идущая игра."""
        self._covers.default = default

    def set_music(self, now_playing) -> None:
        """now_playing() → что играет (music.Music.now_playing): для карточек плеера и «Сейчас играет»."""
        self._painter.music = now_playing

    def paginate(self, doc: dict) -> list[dict]:
        """Разложить книжку по страницам, измеряя текст тем же шрифтом, каким он будет нарисован."""
        image = gdip.Image.blank(4, 4)
        try:
            with gdip.Graphics.on_image(image) as g:
                font = g.font(LIGHT, PAGE_TEXT)
                return reader.paginate(doc, lambda text: g.paragraph_height(text, font, reader.TEXT_W))
        finally:
            image.close()

    def select(self, selected: int, still: bool = False) -> None:
        """Перевести рамку на другой пункт. still — длинный список остаётся на месте (навели мышью)."""
        state = self._state
        first = scroll_first(len(state["items"]), state["selected"], state.get("first")) if still else None
        self._update(selected=selected, first=first)

    # --- мышь (mouse.Pointer) ---

    def spot(self, x: int, y: int) -> mouse.Spot | None:
        """Что под курсором на открытом экране. None — ничего не открыто или идёт заставка простоя."""
        if not self._visible or self._saver_on or self._size == (0, 0):
            return None
        return self._painter.spot(self._state, *self._size, x, y)

    def hover(self, index: int | None) -> None:
        """Курсор на кнопке с таким номером (None — ни на одной)."""
        self._painter.hover = index

    def show_keys(self, on: bool) -> None:
        """Подсказки внизу: True — клавиши (взяли клавиатуру или мышь), False — кнопки геймпада."""
        if self._painter.keys == on:
            return
        self._painter.keys = on
        with self._lock:
            screen = self._screens[-1] if self._screens and self._visible else None
        if screen is not None and (screen.is_menu or screen.is_page) and self._size != (0, 0):
            self._painter.prepare(screen, *self._size)

    def update_items(self, items: list[str], note: str | None = None, descriptions: list[str] | None = None) -> None:
        """Сменить подписи пунктов (и строку внизу, подсказки) на месте — без перехода между экранами."""
        changes = {"items": list(items)}
        if note is not None:
            changes["note"] = note
        if descriptions is not None:
            changes["descriptions"] = list(descriptions)
        self._update(**changes)

    def _update(self, **changes) -> None:
        if self.hwnd and self._state["items"]:
            with self._lock:
                self._state = {**self._state, **changes}
                screen = self._screens[-1] if self._screens and self._screens[-1].is_menu else None
                if screen is not None:
                    screen.state = self._state
            if screen is not None and self._size != (0, 0):
                self._painter.prepare(screen, *self._size)  # при прокрутке длинного списка слой меняется

    def hide(self) -> None:
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_SPLASH_HIDE, 0, 0)

    def screensaver(self, on: bool) -> None:
        """Заставка простоя поверх меню: включить (меню плавно гаснет) или убрать (меню возвращается)."""
        with self._lock:
            if self._saver_on != on:
                self._saver_on, self._saver_since = on, clock()
        log.info("Заставка простоя %s", "включена" if on else "убрана")

    @property
    def screensaver_on(self) -> bool:
        return self._saver_on

    def hide_loading(self) -> None:
        """Спрятать окно, только если в нём заставка загрузки (а не меню, книжка или заставка при включении)."""
        if self.hwnd and not self.showing_menu and not self._state.get("intro"):
            self.hide()

    @property
    def showing_menu(self) -> bool:
        """Сейчас открыто меню (а не заставка загрузки и не пустое окно)."""
        return bool(self._state["items"] or self._state.get("page"))

    def hide_menu(self) -> None:
        """Спрятать окно, только если в нём всё ещё меню (а не заставка загрузки, которая его сменила)."""
        if self.showing_menu:
            self._state = {**self._state, "items": [], "page": None}
            self.hide()

    def press(self, kind: str) -> None:
        """Нажали кнопку (значок: cross / circle / triangle / square / lr / r2) — вспышка отклика."""
        self._painter.pressed = (kind, clock())

    def play(self, name: str) -> None:
        if self.muted:
            return
        sound = self._sound(name, self.volume * UI_SOUND_GAIN * SOUND_GAIN.get(name, 1.0))
        if sound is not None:
            winmm.PlaySoundW(ctypes.addressof(sound), None, SND_ASYNC | SND_NODEFAULT | SND_MEMORY)

    def _sound(self, name: str, volume: float):
        """Звук с нужной громкостью — уже в памяти. Буферы не освобождаем: звук играет асинхронно
        из этой памяти, а вариантов всего несколько (4 звука × 5 громкостей)."""
        key = (name, self.theme.hall, round(volume * 100))
        if key not in self._sounds:
            data = self.sound_data(name)
            if data is None:
                return None
            data = scaled_wav(data, volume)
            self._sounds[key] = ctypes.create_string_buffer(data, len(data))
        return self._sounds[key]

    def sound_data(self, name: str) -> bytes | None:
        """Звук из оформления как есть; своего нет — похожий."""
        path = self.theme.sound(name) or self.theme.sound(SOUND_FALLBACK.get(name, name))
        return path.read_bytes() if path is not None else None

    def destroy(self) -> None:
        self._stop = True
        self._wake.set()
        self._decoder.stop()
        if self._intro is not None and self.rumble is not None:
            self._intro = None  # закрыли посреди заставки: геймпад не должен остаться гудеть
            time.sleep(0.05)
            self.rumble(0.0)
        if self._render_thread is not None:
            self._render_thread.join(1.0)
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
            self.hwnd = None

    def _set_state(self, state: dict) -> None:
        if not self._visible or self._state.get("intro"):  # меню только открывается: чьи подсказки в нём показать
            self._painter.keys = not self._painter.has_pads()
        screen = Screen(state, since=0.0)
        size = self._size if self._size != (0, 0) else \
            (user32.GetSystemMetrics(SM_CXSCREEN), user32.GetSystemMetrics(SM_CYSCREEN))
        try:
            self._painter.prepare(screen, *size)  # ~50 мс текста — здесь, а не посреди анимации
        except Exception:
            log.exception("Слой заставки")
        if not state.get("intro"):
            self._stop_intro()  # меню или загрузка игры — заставка уступает место, когда новый экран уже готов
        with self._lock:
            self._state = state
            now = clock()
            if self._visible and self._fading_out_at is None and self._screens:
                # быстрые нажатия: на экране только уходящий и новый, без «стопки» полупрозрачных меню
                for old in self._screens[:-1]:
                    old.peak = 0.0  # недоушедшие — сразу прочь (слой закроет поток отрисовки)
                prev = self._screens[-1]
                prev.peak = appeared(now - prev.since) * prev.peak if prev.since else prev.peak
                screen.since = now
                if prev.peak < QUICK_CUT:
                    prev.peak = 0.0
                    screen.since = now - 0.3 * CROSSFADE  # прежний едва проступил — новый без паузы
                self._screens.append(screen)  # плавный переход со старого экрана
            else:
                for old in self._screens:
                    old.close()
                self._painter.chrome_k = None
                screen.since = now - CROSSFADE
                self._screens = [screen]  # окно появится целиком с этим экраном

    # --- окно (главный поток) ---------------------------------------------------

    def _window_proc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_SPLASH_SHOW:
                if wparam:  # меню: прячет его тот, кто открыл, а не таймер
                    user32.KillTimer(hwnd, TIMER_AUTOHIDE)
                else:
                    user32.SetTimer(hwnd, TIMER_AUTOHIDE, self._autohide_ms, None)
                with self._lock:
                    self._fading_out_at = None
                    visible = self._visible
                if visible:
                    self._block_input(bool(wparam))  # меню ↔ загрузка игры в уже открытом окне
                    return 0
                with self._lock:
                    self._visible = True
                    self._shown = False
                    self._shown_at = clock()
                    intro = self._intro
                self._block_input(bool(wparam))
                width, height = user32.GetSystemMetrics(SM_CXSCREEN), user32.GetSystemMetrics(SM_CYSCREEN)
                self._size = (width, height)
                if intro is None:  # фон меню во время заставки не нужен — его включит сама заставка под конец
                    self._decoder.activate(True, self._size)
                self._alpha = -1
                user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, width, height, SWP_NOACTIVATE | SWP_SHOWWINDOW)
                self._wake.set()
                return 0
            if msg == WM_SPLASH_CURSOR or msg == WM_TIMER and wparam == TIMER_CURSOR:
                self._cursor_gone(hwnd)
                return 0
            if msg in (WM_SPLASH_HIDE, WM_TIMER):
                user32.KillTimer(hwnd, TIMER_AUTOHIDE)
                with self._lock:
                    if self._visible and self._fading_out_at is None:
                        self._fading_out_at = clock()
                return 0
            if msg == WM_SPLASH_GONE:
                with self._lock:
                    if self._fading_out_at is None:
                        return 0  # пока гасло, окно попросили показать снова
                    self._visible = False
                    self._fading_out_at = None
                    for screen in self._screens[:-1]:
                        screen.close()
                    self._screens = self._screens[-1:]
                user32.ShowWindow(hwnd, SW_HIDE)
                self._block_input(False)
                self._saver_on = False
                self._painter.saver_k = 0.0
                self._stop_intro()
                self._decoder.activate(False)
                return 0
            if msg == WM_ERASEBKGND:
                return 1  # фон рисует поток отрисовки — без мигания
            if msg == WM_MOUSEACTIVATE:
                return MA_NOACTIVATE  # щелчок достаётся меню, но окно не активирует
            if msg == WM_SETCURSOR:
                user32.SetCursor(self._arrow if self._cursor_wanted() else None)  # без мыши курсора нет — как на консоли
                return 1
            if WM_MOUSEMOVE <= msg <= WM_XBUTTONUP:
                return self._mouse_message(hwnd, msg, wparam, lparam)
            if msg == WM_PAINT:
                ps = PAINTSTRUCT()
                user32.BeginPaint(hwnd, ctypes.byref(ps))
                user32.EndPaint(hwnd, ctypes.byref(ps))
                self._wake.set()
                return 0
        except Exception:
            log.exception("Ошибка заставки")
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _mouse_message(self, hwnd, msg, wparam, lparam) -> int:
        """Мышь над меню: всё, что с ней делают, забирает mouse.Mouse. Дальше — в окна под меню — не уходит ничего."""
        x, y = ctypes.c_short(lparam & 0xFFFF).value, ctypes.c_short(lparam >> 16 & 0xFFFF).value
        high = ctypes.c_short(wparam >> 16 & 0xFFFF).value
        shown = False
        if msg == WM_MOUSEMOVE:
            shown = self.mouse.moved(x, y)
        elif msg in (WM_LBUTTONDOWN, WM_RBUTTONDOWN):
            self.mouse.pressed("left" if msg == WM_LBUTTONDOWN else "right", x, y)
        elif msg in (WM_LBUTTONUP, WM_RBUTTONUP):
            shown = self.mouse.released("left" if msg == WM_LBUTTONUP else "right", x, y)
        elif msg == WM_MOUSEWHEEL:
            self.mouse.wheel(high)
        elif msg in (WM_XBUTTONDOWN, WM_XBUTTONUP):
            if high == 1:  # боковая кнопка «назад»
                (self.mouse.pressed if msg == WM_XBUTTONDOWN else self.mouse.released)("side", x, y)
            return 1
        if shown and self._cursor_wanted():
            user32.SetCursor(self._arrow)
            user32.SetTimer(hwnd, TIMER_CURSOR, 250, None)  # мышь положат — курсор надо будет убрать
        return 0

    def _cursor_wanted(self) -> bool:
        return self._blocking and self.mouse.visible and not self._saver_on and not self._state.get("intro")

    def _cursor_gone(self, hwnd) -> None:
        """Мышь отложили — курсор исчезает (если он над меню, а не на втором мониторе)."""
        if self._cursor_wanted():
            return
        user32.KillTimer(hwnd, TIMER_CURSOR)
        x, y = _cursor()
        if self._blocking and 0 <= x < self._size[0] and 0 <= y < self._size[1]:
            user32.SetCursor(None)

    # --- поток отрисовки ------------------------------------------------------

    def _render_loop(self) -> None:
        buffer = None  # (dc, bitmap, old, w, h)
        last = clock()
        period = 1 / RENDER_FPS
        next_at = last
        try:
            while not self._stop:
                with self._lock:
                    visible = self._visible
                if not visible:
                    self._covers.sleep()
                    self._painter._player_part("sleep")
                    if self._painter.cat is not None:
                        self._painter.cat.vanish()
                    self._wake.wait(0.5)
                    self._wake.clear()
                    last = next_at = clock()
                    continue
                now = clock()
                dt, last = min(0.1, now - last), now
                try:
                    buffer = self._render_frame(buffer, now, dt)
                except Exception:
                    log.exception("Ошибка отрисовки заставки")
                    time.sleep(0.2)
                # Ровный шаг 1/60 с по часам. Ждать такта монитора (DwmFlush) хуже: кадр, который
                # рисовался чуть дольше 16 мс, пропускал целый такт и показывался вдвое дольше.
                next_at += period
                intro = self._intro
                if intro is not None and intro.started < now:
                    # кадр заставки берём ровно с середины его срока: тогда мелкие опоздания не дают
                    # ни повторов, ни пропусков (иначе полёт камеры заметно подёргивается)
                    next_at -= ((next_at - intro.started) * intro.fps % 1.0 - 0.5) * period * 0.2
                pause = next_at - clock()
                if pause > 0:
                    time.sleep(pause)
                elif pause < -period:
                    next_at = clock()  # сильно отстали — не догоняем, начинаем шаг заново
        finally:
            self._covers.close()
            self._painter._player_part("close")
            if buffer is not None:
                dc, bitmap, old, _w, _h = buffer
                gdi32.SelectObject(dc, old)
                gdi32.DeleteObject(bitmap)
                gdi32.DeleteDC(dc)

    def _render_frame(self, buffer, now: float, dt: float):
        width, height = self._size
        if width <= 1 or height <= 1:
            return buffer
        hdc = user32.GetDC(None)  # экран — только чтобы создать совместимый DC
        try:
            if buffer is None or buffer[3:] != (width, height):
                if buffer is not None:
                    dc, bitmap, old, _w, _h = buffer
                    gdi32.SelectObject(dc, old)
                    gdi32.DeleteObject(bitmap)
                    gdi32.DeleteDC(dc)
                dc = gdi32.CreateCompatibleDC(hdc)
                bitmap = dib_section(dc, width, height)  # 32-битный DIB: GDI+ рисует в него в разы быстрее
                buffer = (dc, bitmap, gdi32.SelectObject(dc, bitmap), width, height)
            mem = buffer[0]
            with self._lock:
                # закончившиеся переходы: старые экраны больше не нужны
                newest = self._screens[-1]
                if len(self._screens) > 1 and now - newest.since >= CROSSFADE:
                    for screen in self._screens[:-1]:
                        screen.close()
                    self._screens = [newest]
                screens = list(self._screens)
                fading_out_at, shown_at = self._fading_out_at, self._shown_at
            with self._lock:
                intro, hiding = self._intro, self._intro_hiding
            if intro is not None:
                self._covers.sleep()  # после заставки коробка игры проявится заново, а не выскочит разом
                self._intro_frame(intro, hiding, mem, width, height, now, fading_out_at, shown_at)
                return buffer
            decoder = self._decoder  # фон могут сменить в настройках посреди кадра
            frame = decoder.get(now) if decoder.frames else None
            if frame is None and decoder.frames and now - decoder.since < BACKDROP_WAIT:
                # кадров фона ещё нет (окно только открылось): ничего не рисуем и не проявляем окно,
                # иначе мелькнул бы пустой градиент
                with self._lock:
                    if self._fading_out_at is None and not self._shown:
                        self._shown_at = now
                return buffer
            try:
                if frame is not None:
                    gdi32.BitBlt(mem, 0, 0, width, height, frame.dc, 0, 0, SRCCOPY)  # фон — простым копированием
                else:
                    with gdip.Graphics(mem) as g:
                        g.gradient_rect(0, 0, width, height, BG_TOP, BG_BOTTOM, horizontal=False)
            finally:
                if frame is not None:
                    decoder.release()
            with self._lock:
                on, since = self._saver_on, self._saver_since
            if on:
                self._painter.saver_k = ease((now - since) / SAVER_FADE_IN)
            else:
                self._painter.saver_k = min(self._painter.saver_k, 1 - ease((now - since) / SAVER_FADE_OUT))
            self._painter.compose_fast(mem, width, height, screens, now, dt)
            self._present(mem, width, height, now, fading_out_at, shown_at)
            return buffer
        finally:
            user32.ReleaseDC(None, hdc)

    def _intro_frame(self, intro: IntroDecoder, hiding: bool, mem, width, height, now, fading_out_at, shown_at) -> None:
        """Кадр заставки — целиком вместо фона и меню. Её последние кадры — уже фон меню с логотипом, поэтому
        меню открываем чуть раньше конца: оно проступает поверх той же самой картинки, стыка не видно."""
        self._follow_sound(intro, now)
        end, decoder = intro.end, self._decoder
        if now >= end - INTRO_WARM and not decoder.active:
            decoder.restart(end, (width, height))  # фон меню пойдёт с первого кадра, едва кончится заставка
        with self._lock:
            then = self._intro_then
            closing = not hiding and now >= end - (INTRO_TAIL if then is not None else 0.0)
            if closing:
                self._intro_hiding, self._intro_then = True, None
        if closing and then is not None:
            threading.Thread(target=then, name="intro-then", daemon=True).start()
        elif closing:
            user32.PostMessageW(self.hwnd, WM_SPLASH_HIDE, 0, 0)
        if now >= end and fading_out_at is None:
            # заставка кончилась, а меню ещё собирается: фон живёт дальше, логотип на месте
            frame = decoder.get(now)
            if frame is not None:
                gdi32.BitBlt(mem, 0, 0, width, height, frame.dc, 0, 0, SRCCOPY)
                decoder.release()
                alpha_blend(mem, 0, 0, self._painter.chrome(width, height), 1.0)
                self._present(mem, width, height, now, fading_out_at, shown_at)
                return
        frame = intro.get(now)
        if frame is None:
            return
        try:
            over = self._intro_over
            if over is not None and now - over < INTRO_DISSOLVE:  # в mem ещё последняя картинка меню
                alpha = round(255 * ease((now - over) / INTRO_DISSOLVE))
                msimg32.AlphaBlend(mem, 0, 0, width, height, frame.dc, 0, 0, width, height,
                                   BLENDFUNCTION(AC_SRC_OVER, 0, alpha, 0))
                self._present(mem, width, height, now, fading_out_at, shown_at)
            else:
                self._present(frame.dc, width, height, now, fading_out_at, shown_at)  # сразу в окно, без копии
        finally:
            intro.release()

    def _present(self, mem, width, height, now, fading_out_at, shown_at) -> None:
        # прозрачность окна: плавно появиться / погаснуть
        if fading_out_at is not None:
            k = 1 - ease((now - fading_out_at) / FADE_OUT)
            if k <= 0:
                user32.PostMessageW(self.hwnd, WM_SPLASH_GONE, 0, 0)
        else:
            k = ease((now - shown_at) / FADE_IN)
        alpha = round(255 * max(0.0, k))
        # Готовый кадр целиком и сразу — вместе с прозрачностью. Windows подменяет картинку окна
        # за один раз, поэтому недорисованный кадр на экран не попадает (никакого мигания).
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, alpha, 0)
        ok = user32.UpdateLayeredWindow(self.hwnd, None, ctypes.byref(POINT(0, 0)),
                                        ctypes.byref(SIZE(width, height)), mem, ctypes.byref(POINT(0, 0)),
                                        0, ctypes.byref(blend), ULW_ALPHA)
        if not ok and self._alpha != -2:
            self._alpha = -2
            log.warning("UpdateLayeredWindow не сработал: ошибка %d", ctypes.get_last_error())
        self._shown = bool(ok) and alpha > 0
