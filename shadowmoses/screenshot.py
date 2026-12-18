"""Снимки экрана: SELECT + R1 (2 с) во время игры — кадр сохраняется в PNG на SSD, папка на каждую игру.

Захват монитора, на котором игра, по очереди, пока не выйдет настоящая картинка:
1. DXGI Desktop Duplication (Direct3D 11) — так снимают экран программы записи; видит и игры
   в эксклюзивном полноэкранном режиме (Rising), где GDI отдаёт сплошной белый или чёрный кадр;
2. обычный GDI (BitBlt) — копия рабочего стола;
3. PrintWindow с PW_RENDERFULLCONTENT — картинка самого окна игры.
Сплошной кадр одного цвета считается неудачей. Сохранение — через GDI+ (есть в любой Windows).
"""

from __future__ import annotations

import ctypes
import logging
import re
import time
from ctypes import wintypes as wt
from dataclasses import dataclass
from pathlib import Path

from . import gdip

log = logging.getLogger(__name__)

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

SRCCOPY, CAPTUREBLT = 0x00CC0020, 0x40000000
PW_RENDERFULLCONTENT = 0x2
MONITOR_DEFAULTTOPRIMARY = 1
DIB_RGB_COLORS = 0
PIXEL_RGB32 = 0x00022009  # PixelFormat32bppRGB: старший байт не альфа — картинка непрозрачная
PNG_CLSID = "{557CF406-1A04-11D3-9A73-0000F81EF32E}"
JPEG_CLSID = "{557CF401-1A04-11D3-9A73-0000F81EF32E}"
THUMB_FOLDER = ".превью"  # маленькие копии для сетки в меню (скрытая папка внутри «Снимков»)
THUMB_WIDTH = 480
FILE_ATTRIBUTE_HIDDEN = 0x2
DPI_PER_MONITOR_V2 = ctypes.c_void_p(-4)
EXT = ".png"
SHOTS_FOLDER = "Снимки"  # в корне SSD, рядом с Music
GALLERY_HINTS = [("назад", "circle"), ("удалить", "triangle"), ("листать", "lr")]
GRID_HINTS = [("назад", "circle"), ("удалить", "triangle"), ("папка", "square"), ("открыть", "cross")]
GRID_COLS, GRID_ROWS = 4, 3


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]


def _guid(text: str) -> GUID:
    g = GUID()
    ctypes.oledll.ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(g))
    return g


H = ctypes.c_void_p
user32.GetDC.restype = H
user32.GetDC.argtypes = [wt.HWND]
user32.ReleaseDC.argtypes = [wt.HWND, H]
user32.GetForegroundWindow.restype = wt.HWND
user32.MonitorFromWindow.restype = H
user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
user32.GetMonitorInfoW.argtypes = [H, ctypes.POINTER(MONITORINFO)]
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.PrintWindow.argtypes = [wt.HWND, H, wt.UINT]
user32.IsWindow.argtypes = [wt.HWND]
gdi32.CreateCompatibleDC.restype = H
gdi32.CreateCompatibleDC.argtypes = [H]
gdi32.CreateCompatibleBitmap.restype = H
gdi32.CreateCompatibleBitmap.argtypes = [H, ctypes.c_int, ctypes.c_int]
gdi32.SelectObject.restype = H
gdi32.SelectObject.argtypes = [H, H]
gdi32.BitBlt.argtypes = [H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, H, ctypes.c_int, ctypes.c_int,
                         wt.DWORD]
gdi32.GetDIBits.argtypes = [H, H, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]
gdi32.DeleteObject.argtypes = [H]
gdi32.DeleteDC.argtypes = [H]
try:
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
except AttributeError:  # pragma: no cover — Windows старше 10 (1607)
    pass


@dataclass
class Frame:
    width: int
    height: int
    pixels: bytes  # BGRX, строки сверху вниз


def _copy(src_dc, x: int, y: int, w: int, h: int, hwnd=None) -> Frame | None:
    """Скопировать прямоугольник экрана (или окно через PrintWindow, если hwnd) в память."""
    mem = gdi32.CreateCompatibleDC(src_dc)
    bmp = gdi32.CreateCompatibleBitmap(src_dc, w, h)
    if not mem or not bmp:
        if bmp:
            gdi32.DeleteObject(bmp)
        if mem:
            gdi32.DeleteDC(mem)
        return None
    old = gdi32.SelectObject(mem, bmp)
    try:
        ok = (user32.PrintWindow(hwnd, mem, PW_RENDERFULLCONTENT) if hwnd
              else gdi32.BitBlt(mem, 0, 0, w, h, src_dc, x, y, SRCCOPY | CAPTUREBLT))
        if not ok:
            return None
        info = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0)
        buf = ctypes.create_string_buffer(w * h * 4)
        gdi32.SelectObject(mem, old)
        old = None
        if gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(info), DIB_RGB_COLORS) != h:
            return None
        return Frame(w, h, buf.raw)
    finally:
        if old is not None:
            gdi32.SelectObject(mem, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)


# --- DXGI Desktop Duplication ----------------------------------------------------------------------

class DXGI_OUTPUT_DESC(ctypes.Structure):
    _fields_ = [("DeviceName", wt.WCHAR * 32), ("DesktopCoordinates", wt.RECT), ("AttachedToDesktop", wt.BOOL),
                ("Rotation", ctypes.c_uint), ("Monitor", ctypes.c_void_p)]


class DXGI_OUTDUPL_FRAME_INFO(ctypes.Structure):
    _fields_ = [("LastPresentTime", ctypes.c_longlong), ("LastMouseUpdateTime", ctypes.c_longlong),
                ("AccumulatedFrames", ctypes.c_uint), ("RectsCoalesced", wt.BOOL),
                ("ProtectedContentMaskedOut", wt.BOOL), ("PointerPosition", ctypes.c_byte * 12),
                ("TotalMetadataBufferSize", ctypes.c_uint), ("PointerShapeBufferSize", ctypes.c_uint)]


class D3D11_TEXTURE2D_DESC(ctypes.Structure):
    _fields_ = [("Width", ctypes.c_uint), ("Height", ctypes.c_uint), ("MipLevels", ctypes.c_uint),
                ("ArraySize", ctypes.c_uint), ("Format", ctypes.c_uint), ("SampleCount", ctypes.c_uint),
                ("SampleQuality", ctypes.c_uint), ("Usage", ctypes.c_uint), ("BindFlags", ctypes.c_uint),
                ("CPUAccessFlags", ctypes.c_uint), ("MiscFlags", ctypes.c_uint)]


class D3D11_MAPPED_SUBRESOURCE(ctypes.Structure):
    _fields_ = [("pData", ctypes.c_void_p), ("RowPitch", ctypes.c_uint), ("DepthPitch", ctypes.c_uint)]


IID_IDXGIDevice = "{54EC77FA-1377-44E6-8C32-88FD5F44C84C}"
IID_IDXGIOutput1 = "{00CDDEA8-939B-4B83-A340-A685226666CC}"
IID_ID3D11Texture2D = "{6F15AAF2-D208-4E89-9AB4-489535D34F9C}"
DXGI_FORMAT_B8G8R8A8_UNORM = 87
# все раскладки «синий, зелёный, красный, байт» — та же память, что у GDI (X — байт не используется; SRGB — те же
# байты, иначе только толкуются цвета); Rising отдаёт 88 (B8G8R8X8)
BGRA_FORMATS = {87, 88, 91, 93}
D3D11_USAGE_STAGING, D3D11_CPU_ACCESS_READ, D3D11_MAP_READ = 3, 0x20000, 1
DXGI_ERROR_WAIT_TIMEOUT = 0x887A0027
HR = ctypes.HRESULT


def _vcall(obj, index: int, restype, *args):
    """Вызов метода COM-объекта по номеру в таблице (vtable)."""
    vtbl = ctypes.cast(ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *[type(a) if not isinstance(a, ctypes._Pointer)
                                                            and not isinstance(a, ctypes.Array)
                                                            else ctypes.c_void_p for a in args])
    fn = proto(vtbl[index])
    return fn(obj, *[ctypes.cast(a, ctypes.c_void_p) if isinstance(a, (ctypes._Pointer, ctypes.Array)) else a
                     for a in args])


def _release(obj) -> None:
    if obj:
        _vcall(obj, 2, ctypes.c_ulong)


def _query(obj, iid: str) -> ctypes.c_void_p:
    out = ctypes.c_void_p()
    guid = _guid(iid)
    _vcall(obj, 0, HR, ctypes.pointer(guid), ctypes.pointer(out))
    return out


def capture_dxgi(monitor, timeout_ms: int = 100, tries: int = 12) -> Frame | None:
    """Кадр монитора через DXGI Desktop Duplication. None — не вышло (нет D3D11, другой формат и т. п.)."""
    try:
        d3d11 = ctypes.WinDLL("d3d11")
    except OSError:
        return None
    device, context = ctypes.c_void_p(), ctypes.c_void_p()
    level = ctypes.c_uint()
    objs: list = []
    try:
        # D3D11CreateDevice(adapter, HARDWARE, ..., SDK_VERSION 7, &device, &level, &context)
        hr = d3d11.D3D11CreateDevice(None, 1, None, 0, None, 0, 7, ctypes.byref(device), ctypes.byref(level),
                                     ctypes.byref(context))
        if hr != 0 or not device:
            return None
        objs += [context, device]
        dxgi_device = _query(device, IID_IDXGIDevice)
        objs.append(dxgi_device)
        adapter = ctypes.c_void_p()
        _vcall(dxgi_device, 7, HR, ctypes.pointer(adapter))           # IDXGIDevice::GetAdapter
        if not adapter:
            return None
        objs.append(adapter)
        output = None
        for i in range(16):
            out = ctypes.c_void_p()
            try:
                _vcall(adapter, 7, HR, ctypes.c_uint(i), ctypes.pointer(out))  # IDXGIAdapter::EnumOutputs
            except OSError:
                break
            if not out:
                break
            desc = DXGI_OUTPUT_DESC()
            _vcall(out, 7, HR, ctypes.pointer(desc))                   # IDXGIOutput::GetDesc
            if desc.Monitor == monitor or (output is None and monitor is None):
                output = out
                break
            _release(out)
        if output is None:
            return None
        objs.append(output)
        output1 = _query(output, IID_IDXGIOutput1)
        objs.append(output1)
        dupl = ctypes.c_void_p()
        _vcall(output1, 22, HR, device, ctypes.pointer(dupl))          # IDXGIOutput1::DuplicateOutput
        if not dupl:
            return None
        objs.append(dupl)
        info = DXGI_OUTDUPL_FRAME_INFO()
        resource = ctypes.c_void_p()
        # первый кадр после начала захвата обычно пустой (LastPresentTime = 0: картинки ещё нет) —
        # отпускаем его и ждём кадр, который игра действительно нарисовала (до tries × timeout_ms)
        got = False
        for _ in range(tries):
            try:
                _vcall(dupl, 8, HR, ctypes.c_uint(timeout_ms), ctypes.pointer(info), ctypes.pointer(resource))
            except OSError as e:
                if (e.winerror or 0) & 0xFFFFFFFF == DXGI_ERROR_WAIT_TIMEOUT:
                    continue
                raise
            if info.LastPresentTime and resource:
                got = True
                break
            _vcall(dupl, 14, HR)  # ReleaseFrame: этот кадр без картинки
            _release(resource)
            resource = ctypes.c_void_p()
        if not got:
            log.info("Снимок через DXGI: игра не прислала ни одного кадра")
            return None
        try:
            texture = _query(resource, IID_ID3D11Texture2D)
            objs.append(texture)
            desc = D3D11_TEXTURE2D_DESC()
            _vcall(texture, 10, None, ctypes.pointer(desc))             # ID3D11Texture2D::GetDesc
            if desc.Format not in BGRA_FORMATS:
                log.info("Снимок через DXGI: формат кадра %d — беру обычный способ", desc.Format)
                return None
            stage_desc = D3D11_TEXTURE2D_DESC(desc.Width, desc.Height, 1, 1, desc.Format, 1, 0,
                                              D3D11_USAGE_STAGING, 0, D3D11_CPU_ACCESS_READ, 0)
            staging = ctypes.c_void_p()
            _vcall(device, 5, HR, ctypes.pointer(stage_desc), ctypes.c_void_p(), ctypes.pointer(staging))
            objs.append(staging)                                        # ↑ ID3D11Device::CreateTexture2D
            _vcall(context, 47, None, staging, texture)                 # ID3D11DeviceContext::CopyResource
            mapped = D3D11_MAPPED_SUBRESOURCE()
            _vcall(context, 14, HR, staging, ctypes.c_uint(0), ctypes.c_uint(D3D11_MAP_READ), ctypes.c_uint(0),
                   ctypes.pointer(mapped))                              # ID3D11DeviceContext::Map
            try:
                w, h, pitch = desc.Width, desc.Height, mapped.RowPitch
                raw = ctypes.string_at(mapped.pData, pitch * h)
            finally:
                _vcall(context, 15, None, staging, ctypes.c_uint(0))    # ID3D11DeviceContext::Unmap
            row = w * 4
            pixels = raw if pitch == row else b"".join(raw[y * pitch:y * pitch + row] for y in range(h))
            return Frame(w, h, pixels)
        finally:
            _vcall(dupl, 14, HR)                                        # IDXGIOutputDuplication::ReleaseFrame
            _release(resource)
    except OSError as e:
        log.info("Снимок через DXGI не вышел: %s", e)
        return None
    finally:
        for obj in reversed(objs):
            try:
                _release(obj)
            except OSError:
                pass


def is_blank(frame: Frame) -> bool:
    """Кадр одного цвета (сплошной белый или чёрный) — значит, игру этим способом не видно."""
    px = frame.pixels
    total = frame.width * frame.height
    step = max(1, total // 4000)
    first = px[0:3]
    return all(px[i * 4:i * 4 + 3] == first for i in range(0, total, step))


def is_black(frame: Frame, threshold: int = 12) -> bool:
    """Кадр почти целиком чёрный (игра рисует мимо рабочего стола). Смотрим ~4000 точек по сетке."""
    px = frame.pixels
    total = frame.width * frame.height
    step = max(1, total // 4000)
    for i in range(0, total, step):
        o = i * 4
        if px[o] > threshold or px[o + 1] > threshold or px[o + 2] > threshold:
            return False
    return True


def capture(hwnd=None) -> Frame | None:
    """Кадр монитора, на котором окно hwnd (по умолчанию — активное окно, то есть игра)."""
    prev = None
    try:
        prev = user32.SetThreadDpiAwarenessContext(DPI_PER_MONITOR_V2)  # настоящие пиксели, без масштабирования
    except AttributeError:
        pass
    try:
        hwnd = hwnd or user32.GetForegroundWindow()
        monitor = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTOPRIMARY)
        info = MONITORINFO(ctypes.sizeof(MONITORINFO))
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return None
        frame = capture_dxgi(monitor)
        if frame is not None and not is_blank(frame):
            return frame
        if frame is not None:
            log.info("Снимок через DXGI: кадр %d × %d одного цвета %s", frame.width, frame.height,
                     tuple(frame.pixels[2::-1][:3]))
        r = info.rcMonitor
        screen = user32.GetDC(None)
        try:
            frame = _copy(screen, r.left, r.top, r.right - r.left, r.bottom - r.top)
        finally:
            user32.ReleaseDC(None, screen)
        if frame is not None and not is_black(frame) and not is_blank(frame):
            log.info("Снимок: DXGI не сработал, взял копию рабочего стола (GDI)")
            return frame
        if hwnd and user32.IsWindow(hwnd):
            rect = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            w, h = rect.right - rect.left, rect.bottom - rect.top
            if w > 0 and h > 0:
                dc = user32.GetDC(hwnd)
                try:
                    alt = _copy(dc, 0, 0, w, h, hwnd=hwnd)
                finally:
                    user32.ReleaseDC(hwnd, dc)
                if alt is not None and not is_black(alt) and not is_blank(alt):
                    log.info("Снимок: экран чёрный, взял картинку окна игры (PrintWindow)")
                    return alt
        log.warning("Снимок: ни один способ не дал картинку (кадр пустой) — не сохраняю")
        return None
    finally:
        if prev:
            user32.SetThreadDpiAwarenessContext(prev)


def save_png(frame: Frame, path: Path) -> bool:
    if not gdip.startup():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = ctypes.create_string_buffer(frame.pixels, len(frame.pixels))
    bmp = ctypes.c_void_p()
    status = gdip.gdiplus.GdipCreateBitmapFromScan0(frame.width, frame.height, frame.width * 4, PIXEL_RGB32,
                                                    ctypes.cast(buf, ctypes.c_void_p), ctypes.byref(bmp))
    if status != 0:
        log.warning("Снимок: GDI+ не создал картинку (код %d)", status)
        return False
    try:
        clsid = _guid(PNG_CLSID)
        status = gdip.gdiplus.GdipSaveImageToFile(bmp, ctypes.c_wchar_p(str(path)), ctypes.byref(clsid), None)
        if status != 0:
            log.warning("Снимок: не сохранился %s (код GDI+ %d)", path, status)
            return False
        return True
    finally:
        gdip.gdiplus.GdipDisposeImage(bmp)


def make_thumb(src: Path, dst: Path, width: int = THUMB_WIDTH) -> bool:
    """Уменьшенная копия снимка (JPEG) — для сетки превью."""
    if not gdip.startup():
        return False
    image = gdip.Image.load(src)
    if image is None:
        return False
    try:
        iw, ih = image.size()
        if not iw or not ih:
            return False
        w = min(width, iw)
        h = max(1, round(ih * w / iw))
        thumb = gdip.Image.blank(w, h)
        try:
            with gdip.Graphics.on_image(thumb) as g:
                g.image(image, 0, 0, w, h)
            dst.parent.mkdir(parents=True, exist_ok=True)
            status = gdip.gdiplus.GdipSaveImageToFile(thumb.handle, ctypes.c_wchar_p(str(dst)),
                                                      ctypes.byref(_guid(JPEG_CLSID)), None)
            return status == 0
        finally:
            thumb.close()
    finally:
        image.close()


# --- где лежат снимки -------------------------------------------------------------------------------

def folder_name(title: str) -> str:
    """Имя папки игры: название без символов, которые Windows не разрешает в именах."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", title).strip().rstrip(".")
    return name or "Игра"


@dataclass
class Shot:
    path: Path
    game: str      # название игры (имя папки)
    taken: float   # когда снят (время изменения файла)


class Shots:
    """Папка «Снимки» на SSD: <Снимки>/<Игра>/<дата время>.png."""

    def __init__(self, root: Path, clock=time.time):
        self.root = Path(root)
        self._clock = clock

    def new_path(self, title: str) -> Path:
        stamp = time.strftime("%Y-%m-%d %H-%M-%S", time.localtime(self._clock()))
        folder = self.root / folder_name(title)
        path = folder / f"{stamp}{EXT}"
        n = 2
        while path.exists():
            path = folder / f"{stamp} ({n}){EXT}"
            n += 1
        return path

    def take(self, title: str, grab=capture, save=save_png) -> Path | None:
        frame = grab()
        if frame is None:
            log.warning("Снимок не получился: экран не скопировался")
            return None
        path = self.new_path(title)
        if not save(frame, path):
            return None
        log.info("Снимок: %s (%d × %d)", path, frame.width, frame.height)
        if save is save_png:  # превью — сразу, чтобы сетка в меню открывалась быстро
            try:
                self.thumb(Shot(path, path.parent.name, path.stat().st_mtime))
            except OSError:
                pass
        return path

    def list(self, title: str | None = None) -> list[Shot]:
        """Снимки одной игры (или всех, если title=None) — новые первыми."""
        if not self.root.is_dir():
            return []
        folders = ([self.root / folder_name(title)] if title else
                   [p for p in self.root.iterdir() if p.is_dir() and not p.name.startswith(".")])
        shots = []
        for folder in folders:
            if not folder.is_dir():
                continue
            for path in folder.glob(f"*{EXT}"):
                try:
                    shots.append(Shot(path, folder.name, path.stat().st_mtime))
                except OSError:
                    continue
        shots.sort(key=lambda s: s.taken, reverse=True)
        return shots

    def count(self, title: str | None = None) -> int:
        return len(self.list(title))

    def delete_all(self) -> int:
        """Удалить все снимки (и превью). → сколько удалено."""
        shots = self.list()
        return sum(1 for shot in shots if self.delete(shot))

    def thumb_path(self, shot: Shot) -> Path:
        return self.root / THUMB_FOLDER / shot.path.parent.name / (shot.path.stem + ".jpg")

    def thumb(self, shot: Shot, make=make_thumb) -> Path | None:
        """Превью снимка: готовое или сделанное сейчас (для старых снимков). None — не получилось."""
        path = self.thumb_path(shot)
        try:
            if path.is_file() and path.stat().st_mtime >= shot.taken:
                return path
        except OSError:
            pass
        folder = self.root / THUMB_FOLDER
        fresh = not folder.exists()
        if not make(shot.path, path):
            return None
        if fresh:
            try:
                ctypes.windll.kernel32.SetFileAttributesW(str(folder), FILE_ATTRIBUTE_HIDDEN)
            except (AttributeError, OSError):
                pass
        return path

    def delete(self, shot: Shot) -> bool:
        try:
            shot.path.unlink()
        except OSError as e:
            log.warning("Не удалить снимок %s: %s", shot.path, e)
            return False
        thumb = self.thumb_path(shot)
        try:
            thumb.unlink()
        except OSError:
            pass
        for folder in (shot.path.parent, thumb.parent):
            try:
                folder.rmdir()  # папка опустела — убираем (rmdir не тронет непустую)
            except OSError:
                pass
        return True
