"""Тонкая обёртка над GDI+ (gdiplus.dll есть в любой Windows): сглаженные фигуры, полупрозрачность,
текст и картинки JPEG/PNG. Нужна заставке и меню — обычный GDI так не умеет.
"""

from __future__ import annotations

import ctypes
import logging
import threading
from contextlib import contextmanager
from ctypes import wintypes as wt

log = logging.getLogger(__name__)

try:
    gdiplus = ctypes.WinDLL("gdiplus")
except OSError:  # pragma: no cover — без GDI+ Windows не бывает, но на всякий случай
    gdiplus = None

SMOOTHING_NONE, SMOOTHING_ANTIALIAS = 3, 4
WRAP_FLIP = 3
LINE_JOIN_ROUND = 2
LINE_CAP_FLAT, LINE_CAP_ROUND = 0, 2
TEXT_ANTIALIAS_GRIDFIT = 3
TEXT_ANTIALIAS = 4
INTERPOLATION_BILINEAR = 3
INTERPOLATION_NEAREST = 5
INTERPOLATION_HQ_BICUBIC = 7
PIXEL_OFFSET_HALF = 4
UNIT_PIXEL = 2
ALIGN_NEAR, ALIGN_CENTER, ALIGN_FAR = 0, 1, 2
STRING_NOWRAP = 0x1000
FONT_REGULAR, FONT_BOLD = 0, 1


class StartupInput(ctypes.Structure):
    _fields_ = [("GdiplusVersion", ctypes.c_uint32), ("DebugEventCallback", ctypes.c_void_p),
                ("SuppressBackgroundThread", wt.BOOL), ("SuppressExternalCodecs", wt.BOOL)]


class RectF(ctypes.Structure):
    _fields_ = [("X", ctypes.c_float), ("Y", ctypes.c_float), ("Width", ctypes.c_float), ("Height", ctypes.c_float)]


class Point(ctypes.Structure):
    _fields_ = [("X", ctypes.c_int), ("Y", ctypes.c_int)]


class PointF(ctypes.Structure):
    _fields_ = [("X", ctypes.c_float), ("Y", ctypes.c_float)]


def argb(a: int, r: int, g: int, b: int) -> int:
    return ((a & 255) << 24) | ((r & 255) << 16) | ((g & 255) << 8) | (b & 255)


_token = ctypes.c_size_t(0)


def startup() -> bool:
    """Включить GDI+ один раз на всю программу. False — недоступен."""
    if gdiplus is None:
        return False
    if _token.value:
        return True
    status = gdiplus.GdiplusStartup(ctypes.byref(_token), ctypes.byref(StartupInput(1, None, False, False)), None)
    if status != 0:
        log.warning("GDI+ не запустился (код %d)", status)
        return False
    return True


def _new(fn, *args) -> ctypes.c_void_p:
    out = ctypes.c_void_p()
    status = fn(*args, ctypes.byref(out))
    if status != 0:
        raise OSError(f"GDI+ {fn.__name__}: код {status}")
    return out


_local = threading.local()


def _font_cache() -> dict:
    """Шрифты по потокам: у каждого потока свои (объекты GDI+ не стоит делить между потоками)."""
    if not hasattr(_local, "cache"):
        _local.cache = {"fonts": {}, "families": {}}
    return _local.cache


class ColorMatrix(ctypes.Structure):
    _fields_ = [("m", ctypes.c_float * 25)]


PIXEL_PARGB = 0x000E200B  # 32 бита, прозрачность уже умножена — самый быстрый формат для GDI+
COMPOSITING_OVER, COMPOSITING_COPY = 0, 1


class Graphics:
    """Рисование на HDC (или в картинку — Graphics.on_image). Использовать через with."""

    def __init__(self, hdc=None, _handle=None):
        self.g = _handle if _handle is not None else _new(gdiplus.GdipCreateFromHDC, wt.HDC(hdc))
        gdiplus.GdipSetSmoothingMode(self.g, SMOOTHING_ANTIALIAS)
        gdiplus.GdipSetTextRenderingHint(self.g, TEXT_ANTIALIAS_GRIDFIT)
        gdiplus.GdipSetInterpolationMode(self.g, INTERPOLATION_BILINEAR)
        # шрифты живут дольше одного Graphics: создавать их заново на каждом кадре дорого
        cache = _font_cache()
        self._fonts, self._families = cache["fonts"], cache["families"]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        gdiplus.GdipDeleteGraphics(self.g)

    @classmethod
    def on_image(cls, image: "Image") -> "Graphics":
        return cls(_handle=_new(gdiplus.GdipGetImageGraphicsContext, image.handle))

    def clear(self, color: int = 0) -> None:
        gdiplus.GdipGraphicsClear(self.g, ctypes.c_uint32(color))

    def copy_mode(self, on: bool) -> None:
        """Режим «заменить пиксели» вместо «смешать» — для непрозрачного фона быстрее."""
        gdiplus.GdipSetCompositingMode(self.g, COMPOSITING_COPY if on else COMPOSITING_OVER)

    # --- картинки -----------------------------------------------------------

    def blit(self, image: "Image", x: int = 0, y: int = 0, alpha: float = 1.0) -> None:
        """Картинка 1:1 в точку (x, y); alpha < 1 — полупрозрачно (для плавных переходов)."""
        if alpha >= 0.999:
            gdiplus.GdipDrawImageI(self.g, image.handle, x, y)
            return
        if alpha <= 0.001:
            return
        w, h = image.size()
        cm = ColorMatrix()
        for i in range(5):
            cm.m[i * 6] = 1.0
        cm.m[18] = alpha  # строка 4, столбец 4: множитель прозрачности
        attr = _new(gdiplus.GdipCreateImageAttributes)
        try:
            gdiplus.GdipSetImageAttributesColorMatrix(attr, 0, True, ctypes.byref(cm), None, 0)
            gdiplus.GdipDrawImageRectRectI(self.g, image.handle, x, y, w, h, 0, 0, w, h, UNIT_PIXEL, attr, None, None)
        finally:
            gdiplus.GdipDisposeImageAttributes(attr)

    def image(self, image: "Image", x: int, y: int, w: int, h: int, fast: bool = False) -> None:
        """fast — без сглаживания при растяжении: в разы быстрее, для мягкого фона разницы не видно.
        Иначе — бикубическое сглаживание: при сильном уменьшении (логотип, обложки) края не «лесенкой»."""
        mode = INTERPOLATION_NEAREST if fast else INTERPOLATION_HQ_BICUBIC
        gdiplus.GdipSetInterpolationMode(self.g, mode)
        if not fast:
            gdiplus.GdipSetPixelOffsetMode(self.g, PIXEL_OFFSET_HALF)
        gdiplus.GdipDrawImageRectI(self.g, image.handle, x, y, w, h)
        gdiplus.GdipSetInterpolationMode(self.g, INTERPOLATION_BILINEAR)
        if not fast:
            gdiplus.GdipSetPixelOffsetMode(self.g, 0)

    # --- фигуры -------------------------------------------------------------

    def _rectangle(self, brush, x: int, y: int, w: int, h: int) -> None:
        """Залить прямоугольник ровно по точкам экрана: со сглаживанием GDI+ размазывает его края на полточки
        (у левого и верхнего края экрана оставалась бы светлая кромка)."""
        try:
            gdiplus.GdipSetSmoothingMode(self.g, SMOOTHING_NONE)
            gdiplus.GdipFillRectangleI(self.g, brush, x, y, w, h)
            gdiplus.GdipSetSmoothingMode(self.g, SMOOTHING_ANTIALIAS)
        finally:
            gdiplus.GdipDeleteBrush(brush)

    def fill_rect(self, color: int, x: int, y: int, w: int, h: int) -> None:
        self._rectangle(_new(gdiplus.GdipCreateSolidFill, ctypes.c_uint32(color)), x, y, w, h)

    def gradient_rect(self, x: int, y: int, w: int, h: int, color1: int, color2: int, horizontal=True) -> None:
        # за своими краями градиент идёт обратно, а не начинается заново: иначе на границе (на экране
        # шириной 3440 — точно) выходила тонкая вертикальная полоска
        p1, p2 = Point(x, y), (Point(x + w, y) if horizontal else Point(x, y + h))
        self._rectangle(_new(gdiplus.GdipCreateLineBrushI, ctypes.byref(p1), ctypes.byref(p2),
                             ctypes.c_uint32(color1), ctypes.c_uint32(color2), WRAP_FLIP), x, y, w, h)

    def _rounded_path(self, x: float, y: float, w: float, h: float, r: float):
        path = _new(gdiplus.GdipCreatePath, 0)
        d = ctypes.c_float(2 * r)
        f = ctypes.c_float
        gdiplus.GdipAddPathArc(path, f(x), f(y), d, d, f(180), f(90))
        gdiplus.GdipAddPathArc(path, f(x + w - 2 * r), f(y), d, d, f(270), f(90))
        gdiplus.GdipAddPathArc(path, f(x + w - 2 * r), f(y + h - 2 * r), d, d, f(0), f(90))
        gdiplus.GdipAddPathArc(path, f(x), f(y + h - 2 * r), d, d, f(90), f(90))
        gdiplus.GdipClosePathFigure(path)
        return path

    def rounded(self, x, y, w, h, r, fill: int | None = None, outline: int | None = None, width: float = 1.0) -> None:
        path = self._rounded_path(x, y, w, h, r)
        try:
            if fill is not None:
                brush = _new(gdiplus.GdipCreateSolidFill, ctypes.c_uint32(fill))
                gdiplus.GdipFillPath(self.g, brush, path)
                gdiplus.GdipDeleteBrush(brush)
            if outline is not None:
                pen = _new(gdiplus.GdipCreatePen1, ctypes.c_uint32(outline), ctypes.c_float(width), UNIT_PIXEL)
                gdiplus.GdipDrawPath(self.g, pen, path)
                gdiplus.GdipDeletePen(pen)
        finally:
            gdiplus.GdipDeletePath(path)

    def shape(self, points, fill: int | None = None, outline: int | None = None, width: float = 1.0) -> None:
        """Плавная замкнутая фигура из кривых Безье: начало и по три точки на каждую кривую."""
        self._figure(gdiplus.GdipAddPathBeziers, points, fill, outline, width)

    def polygon(self, points, fill: int | None = None, outline: int | None = None, width: float = 1.0) -> None:
        """Многоугольник; углы контура скруглены."""
        self._figure(gdiplus.GdipAddPathPolygon, points, fill, outline, width)

    def _figure(self, add, points, fill, outline, width) -> None:
        path = _new(gdiplus.GdipCreatePath, 0)
        try:
            add(path, (PointF * len(points))(*(PointF(x, y) for x, y in points)), len(points))
            gdiplus.GdipClosePathFigure(path)
            if fill is not None:
                brush = _new(gdiplus.GdipCreateSolidFill, ctypes.c_uint32(fill))
                gdiplus.GdipFillPath(self.g, brush, path)
                gdiplus.GdipDeleteBrush(brush)
            if outline is not None:
                pen = _new(gdiplus.GdipCreatePen1, ctypes.c_uint32(outline), ctypes.c_float(width), UNIT_PIXEL)
                gdiplus.GdipSetPenLineJoin(pen, LINE_JOIN_ROUND)
                gdiplus.GdipDrawPath(self.g, pen, path)
                gdiplus.GdipDeletePen(pen)
        finally:
            gdiplus.GdipDeletePath(path)

    def ellipse(self, color: int, cx: float, cy: float, r: float, width: float = 0.0) -> None:
        """Круг: width = 0 — залитый, иначе — контур такой толщины."""
        f = ctypes.c_float
        if width:
            pen = _new(gdiplus.GdipCreatePen1, ctypes.c_uint32(color), f(width), UNIT_PIXEL)
            gdiplus.GdipDrawEllipse(self.g, pen, f(cx - r), f(cy - r), f(2 * r), f(2 * r))
            gdiplus.GdipDeletePen(pen)
        else:
            brush = _new(gdiplus.GdipCreateSolidFill, ctypes.c_uint32(color))
            gdiplus.GdipFillEllipse(self.g, brush, f(cx - r), f(cy - r), f(2 * r), f(2 * r))
            gdiplus.GdipDeleteBrush(brush)

    def line(self, color: int, x1, y1, x2, y2, width: float = 1.0) -> None:
        f = ctypes.c_float
        pen = _new(gdiplus.GdipCreatePen1, ctypes.c_uint32(color), f(width), UNIT_PIXEL)
        try:
            gdiplus.GdipDrawLine(self.g, pen, f(x1), f(y1), f(x2), f(y2))
        finally:
            gdiplus.GdipDeletePen(pen)

    @staticmethod
    def _pen(color: int, width: float, round_ends: bool):
        pen = _new(gdiplus.GdipCreatePen1, ctypes.c_uint32(color), ctypes.c_float(width), UNIT_PIXEL)
        gdiplus.GdipSetPenLineJoin(pen, LINE_JOIN_ROUND)
        if round_ends:
            gdiplus.GdipSetPenLineCap197819(pen, LINE_CAP_ROUND, LINE_CAP_ROUND, 0)
        return pen

    def curve(self, points, color: int, width: float = 1.0, closed: bool = False, tension: float = 0.5) -> None:
        """Плавная линия через точки — одним вызовом, концы скруглены. tension = 0 — ломаная."""
        pen = self._pen(color, width, not closed)
        try:
            draw = gdiplus.GdipDrawClosedCurve2 if closed else gdiplus.GdipDrawCurve2
            draw(self.g, pen, (PointF * len(points))(*(PointF(x, y) for x, y in points)), len(points),
                 ctypes.c_float(tension))
        finally:
            gdiplus.GdipDeletePen(pen)

    def blob(self, points, color: int, tension: float = 0.5) -> None:
        """Залитая фигура с плавным краем через точки."""
        brush = _new(gdiplus.GdipCreateSolidFill, ctypes.c_uint32(color))
        try:
            gdiplus.GdipFillClosedCurve2(self.g, brush, (PointF * len(points))(*(PointF(x, y) for x, y in points)),
                                         len(points), ctypes.c_float(tension), 0)
        finally:
            gdiplus.GdipDeleteBrush(brush)

    def arc(self, color: int, cx: float, cy: float, r: float, start: float, sweep: float, width: float,
            round_ends: bool = True) -> None:
        """Дуга окружности: от угла start (градусы, 0 — вправо, дальше по часовой стрелке) длиной sweep."""
        pen, f = self._pen(color, width, round_ends), ctypes.c_float
        try:
            gdiplus.GdipDrawArc(self.g, pen, f(cx - r), f(cy - r), f(2 * r), f(2 * r), f(start), f(sweep))
        finally:
            gdiplus.GdipDeletePen(pen)

    def glow(self, color: int, cx: float, cy: float, r: float) -> None:
        """Мягкое пятно света: в середине цвет color, к краю круга сходит на нет."""
        f = ctypes.c_float
        path = _new(gdiplus.GdipCreatePath, 0)
        try:
            gdiplus.GdipAddPathEllipse(path, f(cx - r), f(cy - r), f(2 * r), f(2 * r))
            brush = _new(gdiplus.GdipCreatePathGradientFromPath, path)
            try:
                gdiplus.GdipSetPathGradientCenterColor(brush, ctypes.c_uint32(color))
                edge, count = (ctypes.c_uint32 * 1)(color & 0x00FFFFFF), ctypes.c_int(1)
                gdiplus.GdipSetPathGradientSurroundColorsWithCount(brush, edge, ctypes.byref(count))
                gdiplus.GdipSetPathGradientSigmaBlend(brush, f(1.0), f(1.0))
                gdiplus.GdipFillPath(self.g, brush, path)
            finally:
                gdiplus.GdipDeleteBrush(brush)
        finally:
            gdiplus.GdipDeletePath(path)

    @contextmanager
    def at(self, x: float, y: float, kx: float = 1.0, ky: float | None = None, turn: float = 0.0):
        """Рисовать в своих координатах: начало — в точке (x, y), единица — kx (по высоте ky) точек экрана,
        всё повёрнуто на turn градусов по часовой стрелке. Можно вкладывать одно в другое."""
        f, state = ctypes.c_float, ctypes.c_uint(0)
        gdiplus.GdipSaveGraphics(self.g, ctypes.byref(state))
        try:
            gdiplus.GdipTranslateWorldTransform(self.g, f(x), f(y), 0)
            if turn:
                gdiplus.GdipRotateWorldTransform(self.g, f(turn), 0)
            gdiplus.GdipScaleWorldTransform(self.g, f(kx), f(kx if ky is None else ky), 0)
            yield self
        finally:
            gdiplus.GdipRestoreGraphics(self.g, state)

    # --- текст --------------------------------------------------------------

    def _family(self, names: tuple[str, ...]):
        if names not in self._families:
            family = None
            for name in names:
                out = ctypes.c_void_p()
                if gdiplus.GdipCreateFontFamilyFromName(ctypes.c_wchar_p(name), None, ctypes.byref(out)) == 0:
                    family = out
                    break
            self._families[names] = family
        return self._families[names]

    def font(self, names: tuple[str, ...], size: float, style: int = FONT_REGULAR):
        key = (names, round(size, 1), style)
        if key not in self._fonts:
            family = self._family(names)
            if family is None:
                family = self._family(("Segoe UI", "Arial"))
            self._fonts[key] = _new(gdiplus.GdipCreateFont, family, ctypes.c_float(size), style, UNIT_PIXEL)
        return self._fonts[key]

    def text(self, text: str, font, color: int, x: float, y: float, w: float, h: float,
             align: int = ALIGN_NEAR, valign: int = ALIGN_CENTER) -> None:
        fmt = _new(gdiplus.GdipCreateStringFormat, STRING_NOWRAP, 0)
        brush = _new(gdiplus.GdipCreateSolidFill, ctypes.c_uint32(color))
        try:
            gdiplus.GdipSetStringFormatAlign(fmt, align)
            gdiplus.GdipSetStringFormatLineAlign(fmt, valign)
            gdiplus.GdipSetStringFormatTrimming(fmt, 3)  # длинное — с «…» на конце
            rect = RectF(x, y, w, h)
            gdiplus.GdipDrawString(self.g, ctypes.c_wchar_p(text), -1, font, ctypes.byref(rect), fmt, brush)
        finally:
            gdiplus.GdipDeleteBrush(brush)
            gdiplus.GdipDeleteStringFormat(fmt)

    @contextmanager
    def even_text(self):
        """Буквы стоят ровно там, где их намерила measure(), без подгонки к точкам экрана: для слов, которые
        рисуют по одному."""
        gdiplus.GdipSetTextRenderingHint(self.g, TEXT_ANTIALIAS)
        try:
            yield
        finally:
            gdiplus.GdipSetTextRenderingHint(self.g, TEXT_ANTIALIAS_GRIDFIT)

    def paragraph(self, text: str, font, color: int, x: float, y: float, w: float, h: float,
                  align: int = ALIGN_NEAR) -> None:
        """Текст с переносом строк в прямоугольнике (сверху вниз)."""
        fmt = _new(gdiplus.GdipCreateStringFormat, 0, 0)
        brush = _new(gdiplus.GdipCreateSolidFill, ctypes.c_uint32(color))
        try:
            gdiplus.GdipSetStringFormatAlign(fmt, align)
            gdiplus.GdipSetStringFormatLineAlign(fmt, ALIGN_NEAR)
            rect = RectF(x, y, w, h)
            gdiplus.GdipDrawString(self.g, ctypes.c_wchar_p(text), -1, font, ctypes.byref(rect), fmt, brush)
        finally:
            gdiplus.GdipDeleteBrush(brush)
            gdiplus.GdipDeleteStringFormat(fmt)

    def paragraph_height(self, text: str, font, width: float) -> float:
        """Высота текста с переносом строк при ширине width."""
        fmt = _new(gdiplus.GdipCreateStringFormat, 0, 0)
        try:
            layout, box = RectF(0, 0, width, 100000), RectF()
            gdiplus.GdipMeasureString(self.g, ctypes.c_wchar_p(text), -1, font, ctypes.byref(layout), fmt,
                                      ctypes.byref(box), None, None)
            return box.Height
        finally:
            gdiplus.GdipDeleteStringFormat(fmt)

    def measure(self, text: str, font) -> float:
        """Ширина строки в пикселях."""
        fmt = _new(gdiplus.GdipCreateStringFormat, STRING_NOWRAP, 0)
        try:
            layout, box = RectF(0, 0, 10000, 1000), RectF()
            gdiplus.GdipMeasureString(self.g, ctypes.c_wchar_p(text), -1, font, ctypes.byref(layout), fmt,
                                      ctypes.byref(box), None, None)
            return box.Width
        finally:
            gdiplus.GdipDeleteStringFormat(fmt)


class Image:
    """Картинка из файла (JPEG/PNG). None-безопасно: load() возвращает None, если файла нет."""

    def __init__(self, handle):
        self.handle = handle

    @classmethod
    def blank(cls, width: int, height: int) -> "Image":
        """Пустая прозрачная картинка в памяти (32 бита PARGB)."""
        return cls(_new(gdiplus.GdipCreateBitmapFromScan0, width, height, 0, PIXEL_PARGB, None))

    @classmethod
    def over_memory(cls, width: int, height: int, stride: int, bits: int) -> "Image":
        """Картинка GDI+ поверх чужой памяти (например, DIB-секции GDI), 32 бита PARGB."""
        return cls(_new(gdiplus.GdipCreateBitmapFromScan0, width, height, stride, PIXEL_PARGB, ctypes.c_void_p(bits)))

    @classmethod
    def load(cls, path) -> "Image | None":
        out = ctypes.c_void_p()
        if gdiplus.GdipLoadImageFromFile(ctypes.c_wchar_p(str(path)), ctypes.byref(out)) != 0:
            return None
        return cls(out)

    def size(self) -> tuple[int, int]:
        w, h = ctypes.c_uint(), ctypes.c_uint()
        gdiplus.GdipGetImageWidth(self.handle, ctypes.byref(w))
        gdiplus.GdipGetImageHeight(self.handle, ctypes.byref(h))
        return w.value, h.value

    def close(self) -> None:
        if self.handle:
            gdiplus.GdipDisposeImage(self.handle)
            self.handle = None


if gdiplus is not None:
    for _name in ("GdipCreateFromHDC", "GdipCreateSolidFill", "GdipCreateLineBrushI", "GdipCreatePath",
                  "GdipCreatePen1", "GdipCreateFont", "GdipCreateStringFormat", "GdipLoadImageFromFile",
                  "GdipCreateFontFamilyFromName", "GdipGetImageGraphicsContext", "GdipCreateBitmapFromScan0",
                  "GdipCreateImageAttributes"):
        getattr(gdiplus, _name).restype = ctypes.c_int
    gdiplus.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(StartupInput), ctypes.c_void_p]
    gdiplus.GdipCreateFromHDC.argtypes = [wt.HDC, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipCreateSolidFill.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipCreateLineBrushI.argtypes = [ctypes.POINTER(Point), ctypes.POINTER(Point), ctypes.c_uint32,
                                             ctypes.c_uint32, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipCreatePath.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipCreatePen1.argtypes = [ctypes.c_uint32, ctypes.c_float, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipCreateFont.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_int, ctypes.c_int,
                                       ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipCreateStringFormat.argtypes = [ctypes.c_int, ctypes.c_ushort, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipCreateFontFamilyFromName.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipLoadImageFromFile.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipAddPathArc.argtypes = [ctypes.c_void_p] + [ctypes.c_float] * 6
    for _name in ("GdipAddPathBeziers", "GdipAddPathPolygon"):
        getattr(gdiplus, _name).argtypes = [ctypes.c_void_p, ctypes.POINTER(PointF), ctypes.c_int]
    gdiplus.GdipSetPenLineJoin.argtypes = [ctypes.c_void_p, ctypes.c_int]
    gdiplus.GdipSetPenLineCap197819.argtypes = [ctypes.c_void_p] + [ctypes.c_int] * 3
    for _name in ("GdipDrawCurve2", "GdipDrawClosedCurve2"):
        getattr(gdiplus, _name).argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(PointF), ctypes.c_int,
                                            ctypes.c_float]
    gdiplus.GdipFillClosedCurve2.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(PointF), ctypes.c_int,
                                             ctypes.c_float, ctypes.c_int]
    gdiplus.GdipDrawArc.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_float] * 6
    gdiplus.GdipAddPathEllipse.argtypes = [ctypes.c_void_p] + [ctypes.c_float] * 4
    gdiplus.GdipCreatePathGradientFromPath.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipSetPathGradientCenterColor.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    gdiplus.GdipSetPathGradientSurroundColorsWithCount.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32),
                                                                   ctypes.POINTER(ctypes.c_int)]
    gdiplus.GdipSetPathGradientSigmaBlend.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_float]
    gdiplus.GdipSaveGraphics.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
    gdiplus.GdipRestoreGraphics.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    gdiplus.GdipTranslateWorldTransform.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_int]
    gdiplus.GdipScaleWorldTransform.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_int]
    gdiplus.GdipRotateWorldTransform.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_int]
    gdiplus.GdipFillEllipse.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_float] * 4
    gdiplus.GdipDrawEllipse.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_float] * 4
    gdiplus.GdipDrawLine.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_float] * 4
    gdiplus.GdipDrawString.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p,
                                       ctypes.POINTER(RectF), ctypes.c_void_p, ctypes.c_void_p]
    gdiplus.GdipMeasureString.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p,
                                          ctypes.POINTER(RectF), ctypes.c_void_p, ctypes.POINTER(RectF),
                                          ctypes.c_void_p, ctypes.c_void_p]
    for _name in ("GdipDeleteGraphics", "GdipDeleteBrush", "GdipDeletePen", "GdipDeletePath", "GdipDeleteFont",
                  "GdipDeleteFontFamily", "GdipDeleteStringFormat", "GdipDisposeImage", "GdipClosePathFigure"):
        getattr(gdiplus, _name).argtypes = [ctypes.c_void_p]
    for _name in ("GdipSetSmoothingMode", "GdipSetTextRenderingHint", "GdipSetInterpolationMode",
                  "GdipSetStringFormatAlign", "GdipSetStringFormatLineAlign", "GdipSetStringFormatTrimming"):
        getattr(gdiplus, _name).argtypes = [ctypes.c_void_p, ctypes.c_int]
    gdiplus.GdipDrawImageRectI.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 4
    gdiplus.GdipDrawImageI.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    gdiplus.GdipDrawImageRectRectI.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 9 + \
        [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    gdiplus.GdipGetImageGraphicsContext.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipCreateBitmapFromScan0.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                                  ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipCreateImageAttributes.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipSetImageAttributesColorMatrix.argtypes = [ctypes.c_void_p, ctypes.c_int, wt.BOOL,
                                                          ctypes.POINTER(ColorMatrix), ctypes.c_void_p, ctypes.c_int]
    gdiplus.GdipDisposeImageAttributes.argtypes = [ctypes.c_void_p]
    gdiplus.GdipGraphicsClear.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    gdiplus.GdipSetCompositingMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
    gdiplus.GdipFillRectangleI.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 4
    gdiplus.GdipFillPath.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    gdiplus.GdipDrawPath.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    gdiplus.GdipGetImageWidth.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
    gdiplus.GdipGetImageHeight.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
