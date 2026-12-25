"""Коробка игры справа в меню: лицо с корешком, отражение в полу и диск, который медленно вращается.

Картинки — в папке System/theme/covers (их делает отдельный скрипт оформления; нет папки — нет и коробок):
  <имя>.png   — коробка с прозрачностью, у всех игр одного размера и на одном месте;
  <имя>.zip   — диск: кадры 000.jpg, 001.jpg… (без сжатия) — один оборот на чёрном фоне, причём только та
                часть, что выглядывает из-за коробки. Нет zip — коробка без диска (игра живёт на SSD);
  disc.png    — прозрачность диска, одна на все кадры (сами точки белые);
  covers.json — разметка: unit (сколько точек картинки в единице экрана 1280 × 720), size (размер картинок),
                anchor (середина коробки), disc (где на картинке диск: x, y, ширина, высота),
                disc_anchor (середина коробки вместе с диском), fps и frames (сколько кадров в обороте).
Имя — id игры из library.json или метка диска: у сборника одна коробка на все его игры.

Как устроено: что за игра на экране, решает меню; картинки читает и распаковывает отдельный поток,
а поток отрисовки только накладывает готовое средствами GDI, поэтому меню от коробок не подтормаживает.
"""

from __future__ import annotations

import json
import logging
import math
import queue
import threading
import zipfile
from collections import deque
from pathlib import Path
from typing import Callable, Iterable

from . import wic
from .splash import RENDER_FPS, DibImage, FrameDecoder, alpha_blend, clock, ease, ease_out, gdi32, scale

log = logging.getLogger(__name__)

LEFT, MARGIN = 760, 80   # между списком пунктов и правым полем экрана — здесь коробка стоит посередине
CENTER_Y = 333           # середина коробки по высоте (всё — в единицах экрана 1280 × 720)
REST = 0.10              # секунды: столько выбор должен постоять на пункте, прежде чем коробка сменится
COME, GO = 0.45, 0.25    # коробка проявляется и гаснет
OVERLAP = 0.18           # прежняя коробка начинает гаснуть, когда новая уже проступила поверх неё
SLIDE, SLIDE_TIME = 26, 0.60          # появляясь на пустом месте, коробка подъезжает справа
DISC_WAIT, DISC_OUT = 0.40, 0.90      # потом из-за неё выкатывается диск
ROLL = 1.03              # выкатываясь, он проворачивается дальше обычного — на столько секунд вращения
KEEP = 8                 # столько распакованных коробок держим в памяти
SRCAND = 0x008800C6


class Shelf:
    """Что лежит в папке covers: чьи коробки есть и какие у них размеры."""

    def __init__(self, folder: Path | None):
        self.boxes: dict[str, Path] = {}  # имя (без учёта регистра) → картинка коробки
        self.discs: dict[str, Path] = {}  # имя → кадры диска
        if folder is None or not (folder / "covers.json").is_file():
            return
        try:
            spec = json.loads((folder / "covers.json").read_text(encoding="utf-8-sig"))
            self.unit, self.fps, self.frames = float(spec["unit"]), float(spec["fps"]), int(spec["frames"])
            (self.width, self.height), self.anchor = map(float, spec["size"]), tuple(map(float, spec["anchor"]))
            self.disc, self.disc_anchor = tuple(map(float, spec["disc"])), tuple(map(float, spec["disc_anchor"]))
            if min(self.unit, self.fps, self.frames, self.width, self.height) <= 0 or \
                    (len(self.anchor), len(self.disc), len(self.disc_anchor)) != (2, 4, 2):
                raise ValueError("размеры не подходят")
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("Коробки игр: не понять %s: %s", folder / "covers.json", e)
            return
        self.mask = folder / "disc.png"
        self.boxes = {p.stem.lower(): p for p in folder.glob("*.png") if p != self.mask}
        if self.mask.is_file():
            self.discs = {p.stem.lower(): p for p in folder.glob("*.zip")}
        log.info("Коробки игр: %d, с дисками %d", len(self.boxes), len(self.discs))

    def find(self, names: Iterable[str]) -> str | None:
        """Первая коробка из подходящих имён (id игры, метка диска…); None — такой картинки нет."""
        return next((n.lower() for n in names if n.lower() in self.boxes), None)


class DiscDecoder(FrameDecoder):
    """Кадры вращающегося диска: распаковка наперёд, как у фона, — и прозрачность, которой у JPEG не бывает."""

    SLOTS = 6
    WORKERS = 1

    def __init__(self, path: Path, mask: Path, frames: int, fps: float):
        super().__init__([Path(f"{i:03d}.jpg") for i in range(frames)], fps)
        self._path, self._mask_path = path, mask
        self._zip: zipfile.ZipFile | None = None
        self._mask: DibImage | None = None

    def index(self, now: float) -> int:
        t = max(0.0, now - self.started)
        return int((t + ROLL * ease_out(t / DISC_OUT)) * self.fps) % len(self.frames)

    def _upcoming(self, current: int) -> list[int]:
        # пока диск выкатывается, он крутится быстрее и часть кадров пропускает: берём те, что покажут
        now = clock()
        return list(dict.fromkeys(self.index(now + k / RENDER_FPS) for k in range(self.SLOTS - 2)))

    def _data(self, target: int) -> bytes:
        if self._zip is None:
            self._zip = zipfile.ZipFile(self._path)
        return self._zip.read(self.frames[target].name)

    def _unpack(self, target: int, image: DibImage) -> bool:
        if self._mask is None:
            mask = DibImage(*image.size())
            try:
                with wic.open_image(self._mask_path.read_bytes()) as png:
                    png.read(mask.bits, *mask.size())
            except OSError:
                mask.close()
                raise
            self._mask = mask
        if not super()._unpack(target, image):
            return False
        # у точек маски цвет белый, а прозрачность — как у диска: «И» цвет кадра не трогает
        gdi32.BitBlt(image.dc, 0, 0, *image.size(), self._mask.dc, 0, 0, SRCAND)
        gdi32.GdiFlush()
        return True

    def _free(self) -> None:
        super()._free()
        if self._mask is not None:
            self._mask.close()
        if self._zip is not None:
            self._zip.close()


class Box:
    """Коробка на экране: когда появилась, когда начала гаснуть, что с её диском."""

    def __init__(self, key: tuple[str, int, int], image: DibImage, disc: DiscDecoder | None, now: float,
                 slide: float = 0.0):
        self.key, self.image, self.disc = key, image, disc
        self.since = now
        self.slide = slide  # откуда подъезжает; сменяя другую, стоит на месте: меняется только обложка
        self.gone: float | None = None

    def alpha(self, now: float) -> float:
        k = ease((now - self.since) / COME)
        return k if self.gone is None else k * (1 - ease((now - self.gone) / GO))

    def close(self) -> None:
        if self.disc is not None:
            self.disc.stop(free=True)
            self.disc = None


class Covers:
    """Показывает коробку игры, о которой сейчас меню. Всё, кроме default и close, зовёт поток отрисовки."""

    IMAGE, DISC = DibImage, DiscDecoder  # у плеера свои: коробка со светом и диск, который умеет вставать на паузу

    def __init__(self, folder: Path | None):
        self.shelf = Shelf(folder)
        self.default: Callable[[], Iterable[str]] = tuple  # чья коробка на пунктах не про игру: что в приводе
        self._wanted: tuple[str, int, int] | None = None
        self._wanted_at = 0.0
        self._shown: list[Box] = []  # последняя — нынешняя (gone is None), до неё — гаснущие
        self._images: dict[tuple[str, int, int], DibImage | None] = {}  # None — картинка не открылась
        self._asked: set[tuple[str, int, int]] = set()
        self._jobs: queue.SimpleQueue = queue.SimpleQueue()
        self._done: deque = deque()
        self._thread: threading.Thread | None = None

    def draw(self, dc, width: int, height: int, state: dict, now: float, k: float = 1.0) -> None:
        """Наложить на кадр коробку для меню state; k — общая прозрачность (гаснет в заставке простоя)."""
        if not self.shelf.boxes:
            return
        s = scale(width, height)
        name = self._name(state)
        size = round(self.shelf.width * s / self.shelf.unit), round(self.shelf.height * s / self.shelf.unit)
        self._follow(None if name is None else (name, *size), now)
        for box in self._shown:
            alpha = k * box.alpha(now)
            if alpha > 0.001:
                self._paint(dc, width, s, box, now, alpha)

    def sleep(self) -> None:
        """Окно спрятано: диск больше не крутим, а в следующий раз коробка появится заново."""
        for box in self._shown:
            box.close()
        self._shown, self._wanted = [], None

    def close(self) -> None:
        self.sleep()
        self._jobs.put(None)

    # --- какая коробка нужна ------------------------------------------------

    def _name(self, state: dict) -> str | None:
        if not state.get("items") or state.get("player"):
            return None  # загрузка игры, страница или плеер (у него справа своя карточка)
        rows, selected = state.get("covers") or [], state.get("selected", 0)
        names = rows[selected] if selected < len(rows) else None
        try:
            return self.shelf.find(self.default() if names is None else names)
        except Exception:
            log.exception("Какая коробка нужна")
            return None

    def _follow(self, want: tuple[str, int, int] | None, now: float) -> None:
        """Сменить коробку, если меню теперь про другую игру."""
        while self._shown and self._shown[0].gone is not None and now >= self._shown[0].gone + GO:
            self._shown.pop(0).close()
        current = self._shown[-1] if self._shown and self._shown[-1].gone is None else None
        if want != self._wanted:
            self._wanted = want
            self._wanted_at = now if current is not None else -math.inf  # показывать ещё нечего — не ждём
        if want == (current.key if current else None):
            return
        if want is None or (want in self._images and self._images[want] is None):
            if current is not None:
                current.gone = now
            return
        if now - self._wanted_at < REST or (current is not None and now < current.since + COME):
            return  # список листают быстро: коробки не мелькают, а нынешняя сперва доедет до места
        image = self._image(want)
        if image is None:
            return  # ещё читается
        if current is not None:
            current.gone = now + OVERLAP
        self._shown.append(Box(want, image, self._disc(want, now), now, 0.0 if self._shown else SLIDE))

    def _disc(self, key: tuple[str, int, int], now: float) -> DiscDecoder | None:
        shelf, path = self.shelf, self.shelf.discs.get(key[0])
        if path is None:
            return None
        disc = self.DISC(path, shelf.mask, shelf.frames, shelf.fps)
        disc.started = now + DISC_WAIT
        k = key[1] / shelf.width
        disc.activate(True, (max(1, round(shelf.disc[2] * k)), max(1, round(shelf.disc[3] * k))))
        disc.start()
        return disc

    # --- картинки -----------------------------------------------------------

    def _image(self, key: tuple[str, int, int]) -> DibImage | None:
        """Распакованная коробка; None — её ещё читает другой поток (или она не открылась)."""
        while self._done:
            done, image = self._done.popleft()
            self._asked.discard(done)
            self._images[done] = image
        if key in self._images:
            self._images[key] = self._images.pop(key)  # недавно нужные — в конце
            used = {box.key for box in self._shown} | {key}
            for old in [k for k in self._images if k not in used][:max(0, len(self._images) - KEEP)]:
                image = self._images.pop(old)
                if image is not None:
                    image.close()
            return self._images[key]
        if key not in self._asked:
            self._asked.add(key)
            self._jobs.put(key)
            if self._thread is None:
                self._thread = threading.Thread(target=self._load_all, name="covers", daemon=True)
                self._thread.start()
        return None

    def _load_all(self) -> None:
        # Поток живёт, пока живы его картинки: Windows закрывает их, когда заканчивается поток, который их создал.
        while (key := self._jobs.get()) is not None:
            self._done.append((key, self._load(*key)))

    def _load(self, name: str, width: int, height: int) -> DibImage | None:
        image = self.IMAGE(width, height)
        try:
            with wic.open_image(self.shelf.boxes[name].read_bytes(), premultiplied=True) as png:
                png.read(image.bits, width, height)
            image.trim()
            return image
        except Exception as e:
            log.warning("Коробка %s не открылась: %s", name, e)
            image.close()
            return None

    # --- рисование ------------------------------------------------------------

    def _middle(self, width: int, s: float) -> tuple[float, float]:
        """Где на экране стоит коробка (её середина)."""
        return (LEFT * s + width - MARGIN * s) / 2, CENTER_Y * s

    def _corner(self, width: int, s: float, box: Box, now: float) -> tuple[int, int]:
        """Левый верхний угол картинки: новая коробка ещё подъезжает к своему месту."""
        shelf = self.shelf
        k = box.key[1] / shelf.width
        ax, ay = shelf.disc_anchor if box.disc is not None else shelf.anchor
        middle, level = self._middle(width, s)
        return (round(middle - ax * k + box.slide * s * (1 - ease_out((now - box.since) / SLIDE_TIME))),
                round(level - ay * k))

    def _paint(self, dc, width: int, s: float, box: Box, now: float, alpha: float) -> None:
        shelf = self.shelf
        k = box.key[1] / shelf.width
        x, y = self._corner(width, s, box, now)
        if box.disc is not None:
            self._paint_disc(dc, box.disc, x + round(shelf.disc[0] * k), y + round(shelf.disc[1] * k), now, alpha)
        alpha_blend(dc, x, y, box.image, alpha)  # коробка — поверх: диск выезжает из-за неё

    @staticmethod
    def _paint_disc(dc, disc: DiscDecoder, x: int, y: int, now: float, alpha: float) -> None:
        frame = disc.get(now)
        if frame is None:
            disc.started = max(disc.started, now + 1 / RENDER_FPS)  # кадров ещё нет — диск подождёт
            return
        try:
            if now > disc.started:
                hidden = round((1 - ease_out((now - disc.started) / DISC_OUT)) * frame.width)
                alpha_blend(dc, x - hidden, y, frame, alpha)
        finally:
            disc.release()
