"""Геймпады: следим за комбинациями (SELECT + START — меню поверх игры, как RESET; SELECT + L1 + R1 — порты;
SELECT + R1 — снимок экрана)."""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from dataclasses import dataclass
from ctypes import wintypes as wt
from typing import Callable

log = logging.getLogger(__name__)

BUTTON_START = 0x0010
BUTTON_BACK = 0x0020  # на геймпаде PS2 это SELECT
BUTTON_L1 = 0x0100
BUTTON_R1 = 0x0200
EXIT_COMBO = BUTTON_BACK | BUTTON_START
MENU_HOLD = 1.5  # SELECT + START, в игре и без неё: столько написано в напечатанных буклетах — не менять
SWAP_COMBO = BUTTON_BACK | BUTTON_L1 | BUTTON_R1  # переставить геймпад в другой порт
SHOT_COMBO = BUTTON_BACK | BUTTON_R1  # снимок экрана…
SHOT_EXCLUDE = BUTTON_L1 | BUTTON_START  # …но не когда это начало SELECT + L1 + R1 или SELECT + START
MAX_PADS = 4
# все кнопки, как они называются на странице «Управление» (controls.py)
BUTTONS = {"up": 0x0001, "down": 0x0002, "left": 0x0004, "right": 0x0008, "start": BUTTON_START, "select": BUTTON_BACK,
           "l3": 0x0040, "r3": 0x0080, "l1": BUTTON_L1, "r1": BUTTON_R1, "cross": 0x1000, "circle": 0x2000,
           "square": 0x4000, "triangle": 0x8000}
TRIGGER_ON = 40       # с такого нажатия (из 255) считаем, что L2 или R2 нажат
STICK_DEAD = 0.16     # стик никогда не стоит ровно посередине: мелкое отклонение — не движение


@dataclass(frozen=True)
class PadState:
    """Что делают с геймпадами прямо сейчас: зажатые кнопки и стики (−1…1, вверх и вправо — плюс)."""

    held: frozenset[str] = frozenset()
    left: tuple[float, float] = (0.0, 0.0)
    right: tuple[float, float] = (0.0, 0.0)


def _stick(x: int, y: int) -> tuple[float, float]:
    x, y = max(-1.0, x / 32767), max(-1.0, y / 32767)
    return (x, y) if x * x + y * y > STICK_DEAD ** 2 else (0.0, 0.0)


class XINPUT_GAMEPAD(ctypes.Structure):
    _fields_ = [
        ("wButtons", wt.WORD),
        ("bLeftTrigger", ctypes.c_ubyte),
        ("bRightTrigger", ctypes.c_ubyte),
        ("sThumbLX", ctypes.c_short),
        ("sThumbLY", ctypes.c_short),
        ("sThumbRX", ctypes.c_short),
        ("sThumbRY", ctypes.c_short),
    ]


class XINPUT_STATE(ctypes.Structure):
    _fields_ = [("dwPacketNumber", wt.DWORD), ("Gamepad", XINPUT_GAMEPAD)]


class XINPUT_VIBRATION(ctypes.Structure):
    _fields_ = [("wLeftMotorSpeed", wt.WORD), ("wRightMotorSpeed", wt.WORD)]


class XINPUT_BATTERY_INFORMATION(ctypes.Structure):
    _fields_ = [("BatteryType", ctypes.c_ubyte), ("BatteryLevel", ctypes.c_ubyte)]


BATTERY_TYPE_DISCONNECTED, BATTERY_TYPE_WIRED, BATTERY_TYPE_UNKNOWN = 0x00, 0x01, 0xFF


class XInput:
    """Чтение геймпадов через XInput. Работает, даже когда окно игры активно, а мы в фоне."""

    def __init__(self, dll):
        self._get_state = dll.XInputGetState
        self._get_state.argtypes = [wt.DWORD, ctypes.POINTER(XINPUT_STATE)]
        self._get_state.restype = wt.DWORD
        self._set_state = getattr(dll, "XInputSetState", None)
        if self._set_state is not None:
            self._set_state.argtypes = [wt.DWORD, ctypes.POINTER(XINPUT_VIBRATION)]
            self._set_state.restype = wt.DWORD
        self._rumble_pads: list[int] = []
        self._rumble_at = float("-inf")
        self._shaking: dict[int, list[int]] = {}      # геймпад → силы коротких вибраций, которые сейчас идут
        self._shake_lock = threading.Lock()
        self._battery = getattr(dll, "XInputGetBatteryInformation", None)  # есть только в xinput1_4
        if self._battery is not None:
            self._battery.argtypes = [wt.DWORD, ctypes.c_ubyte, ctypes.POINTER(XINPUT_BATTERY_INFORMATION)]
            self._battery.restype = wt.DWORD

    @classmethod
    def load(cls) -> "XInput | None":
        for name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
            try:
                return cls(ctypes.WinDLL(name))
            except OSError:
                continue
        log.warning("XInput не найден — выход из игры с геймпада работать не будет")
        return None

    def stick_y(self, index: int) -> int:
        """Положение левого стика по вертикали (−32768…32767), 0 — если геймпада нет."""
        state = XINPUT_STATE()
        if self._get_state(index, ctypes.byref(state)) != 0:
            return 0
        return state.Gamepad.sThumbLY

    def stick_x(self, index: int) -> int:
        """Положение левого стика по горизонтали (−32768…32767), 0 — если геймпада нет."""
        state = XINPUT_STATE()
        if self._get_state(index, ctypes.byref(state)) != 0:
            return 0
        return state.Gamepad.sThumbLX

    def left_trigger(self, index: int) -> int:
        """Насколько нажат L2 (0…255), 0 — если геймпада нет."""
        state = XINPUT_STATE()
        if self._get_state(index, ctypes.byref(state)) != 0:
            return 0
        return state.Gamepad.bLeftTrigger

    def right_trigger(self, index: int) -> int:
        """Насколько нажат R2 (0…255), 0 — если геймпада нет."""
        state = XINPUT_STATE()
        if self._get_state(index, ctypes.byref(state)) != 0:
            return 0
        return state.Gamepad.bRightTrigger

    def buttons(self, index: int) -> int | None:
        """Нажатые кнопки геймпада или None, если геймпада с таким номером нет."""
        state = XINPUT_STATE()
        if self._get_state(index, ctypes.byref(state)) != 0:
            return None
        return state.Gamepad.wButtons

    def vibrate(self, seconds: float = 0.15, strength: float = 0.6, pads: list[int] | None = None) -> None:
        """Короткая вибрация (отклик «снимок сделан»): моторы включаются и через seconds выключаются.
        Идут сразу несколько — чувствуется самая сильная, а та, что кончилась раньше, остальных не обрывает."""
        if self._set_state is None:
            return
        pads = tuple(self.connected() if pads is None else pads)
        speed = int(max(0.0, min(1.0, strength)) * 65535)

        def run() -> None:
            self._shake(pads, speed, True)
            time.sleep(seconds)
            self._shake(pads, speed, False)

        threading.Thread(target=run, name="vibrate", daemon=True).start()

    def _shake(self, pads: tuple[int, ...], speed: int, on: bool) -> None:
        with self._shake_lock:
            for i in pads:
                active = self._shaking.setdefault(i, [])
                active.append(speed) if on else active.remove(speed)
                top = max(active, default=0)
                self._set_state(i, ctypes.byref(XINPUT_VIBRATION(top, top)))

    def rumble(self, level: float) -> None:
        """Сила вибрации прямо сейчас, 0…1 (0 — выключить), у всех подключённых геймпадов. Какие подключены,
        спрашиваем не чаще раза в две секунды: опрос пустых мест небыстрый, а зовут нас десятки раз в секунду."""
        if self._set_state is None:
            return
        now = time.monotonic()
        if now - self._rumble_at > 2.0:
            self._rumble_pads, self._rumble_at = self.connected(), now
        speed = int(max(0.0, min(1.0, level)) * 65535)
        for i in self._rumble_pads:
            self._set_state(i, ctypes.byref(XINPUT_VIBRATION(speed, speed)))

    def everything(self) -> PadState:
        """Все кнопки и стики сразу. Геймпадов несколько — вместе: неважно, на каком нажали."""
        held: set[str] = set()
        left = right = (0.0, 0.0)
        for index in range(MAX_PADS):
            state = XINPUT_STATE()
            if self._get_state(index, ctypes.byref(state)) != 0:
                continue
            pad = state.Gamepad
            held |= {name for name, bit in BUTTONS.items() if pad.wButtons & bit}
            held |= {name for name, way in (("l2", pad.bLeftTrigger), ("r2", pad.bRightTrigger)) if way > TRIGGER_ON}
            size = lambda stick: stick[0] ** 2 + stick[1] ** 2  # noqa: E731
            left = max(left, _stick(pad.sThumbLX, pad.sThumbLY), key=size)
            right = max(right, _stick(pad.sThumbRX, pad.sThumbRY), key=size)
        return PadState(frozenset(held), left, right)

    def connected(self) -> list[int]:
        """Номера подключённых геймпадов (0–3)."""
        return [i for i in range(MAX_PADS) if self.buttons(i) is not None]

    def battery(self, index: int) -> int | None:
        """Заряд беспроводного геймпада 0…3 (пусто, мало, средне, полно); None — проводной или неизвестно."""
        if self._battery is None:
            return None
        info = XINPUT_BATTERY_INFORMATION()
        if self._battery(index, 0, ctypes.byref(info)) != 0:
            return None
        if info.BatteryType in (BATTERY_TYPE_DISCONNECTED, BATTERY_TYPE_WIRED, BATTERY_TYPE_UNKNOWN):
            return None
        return int(info.BatteryLevel)


class ComboWatcher(threading.Thread):
    """Если на любом геймпаде зажаты SELECT + START (combo) дольше hold секунд — вызываем on_combo.
    exclude — кнопки, которые не должны быть нажаты вместе с combo (иначе это другая комбинация)."""

    def __init__(
        self,
        read_buttons: Callable[[int], int | None] | None,
        is_active: Callable[[], bool],
        on_combo: Callable[[], None],
        hold: float = MENU_HOLD,
        combo: int = EXIT_COMBO,
        clock: Callable[[], float] = time.monotonic,
        exclude: int = 0,
    ):
        super().__init__(name="ComboWatcher", daemon=True)
        self._read = read_buttons
        self._is_active = is_active
        self._on_combo = on_combo
        self._hold = hold
        self._combo = combo
        self._exclude = exclude
        self._clock = clock
        self._stopping = threading.Event()
        self._held_since: float | None = None
        self._fired = False
        self._missing_until = [0.0] * MAX_PADS

    def stop(self) -> None:
        self._stopping.set()

    def poll_once(self) -> None:
        """Одна проверка геймпадов (вынесено отдельно, чтобы было удобно тестировать)."""
        if not self._is_active():
            self._held_since = None
            self._fired = False
            return
        now = self._clock()
        pressed = False
        for index in range(MAX_PADS):
            if now < self._missing_until[index]:
                continue  # отсутствующие геймпады опрашиваем редко: так советует Microsoft
            buttons = self._read(index)
            if buttons is None:
                self._missing_until[index] = now + 2.0
                continue
            if buttons & self._combo == self._combo and not buttons & self._exclude:
                pressed = True
        if not pressed:
            self._held_since = None
            self._fired = False
            return
        if self._held_since is None:
            self._held_since = now
        if not self._fired and now - self._held_since >= self._hold:
            self._fired = True
            log.info("Комбинация на геймпаде: %#06x", self._combo)
            self._on_combo()

    def run(self) -> None:
        if self._read is None:
            return
        while not self._stopping.is_set():
            try:
                self.poll_once()
            except Exception:
                log.exception("Ошибка опроса геймпадов")
            self._stopping.wait(0.05 if self._is_active() else 0.5)
