"""Запуск игр: PCSX2 для PS2, DuckStation для PS1, ярлыки и exe для ПК-игр."""

from __future__ import annotations

import logging
import math
import os
import subprocess
import threading
import time
from pathlib import Path

from . import components, winapi
from .inifile import IniFile
from .library import Disc, Game
from .paths import Layout
from .settings import Settings

log = logging.getLogger(__name__)

PS2_BIOS_SIZE = 4 * 1024 * 1024

Setting = tuple[str, str, object]  # (секция, ключ, значение)

# Привязка геймпадов: кнопка контроллера PlayStation в эмуляторе → кнопка геймпада в SDL.
# Названия взяты из исходников эмуляторов: PCSX2 зовёт крестик FaceSouth, DuckStation — A.
# Кнопку Analog не привязываем: случайное нажатие выключало бы стики в игре.
_PAD_COMMON = {
    "Up": "DPadUp", "Right": "DPadRight", "Down": "DPadDown", "Left": "DPadLeft",
    "Select": "Back", "Start": "Start",
    "L1": "LeftShoulder", "R1": "RightShoulder", "L2": "+LeftTrigger", "R2": "+RightTrigger",
    "L3": "LeftStick", "R3": "RightStick",
    "LUp": "-LeftY", "LDown": "+LeftY", "LLeft": "-LeftX", "LRight": "+LeftX",
    "RUp": "-RightY", "RDown": "+RightY", "RLeft": "-RightX", "RRight": "+RightX",
    "LargeMotor": "LargeMotor", "SmallMotor": "SmallMotor",  # вибрация
}
PCSX2_PAD = {**_PAD_COMMON, "Cross": "FaceSouth", "Circle": "FaceEast", "Square": "FaceWest", "Triangle": "FaceNorth"}
DUCKSTATION_PAD = {**_PAD_COMMON, "Cross": "A", "Circle": "B", "Square": "X", "Triangle": "Y"}

# Какой геймпад в каком порту: номер геймпада SDL для порта 1, для порта 2. None — порт пустой.
Ports = tuple[int | None, int | None]
NORMAL_PORTS: Ports = (0, 1)  # игрок 1 = первый геймпад, игрок 2 = второй


def bind_pads(ini: IniFile, pad_type: str, mapping: dict[str, str], ports: Ports = NORMAL_PORTS) -> None:
    """Подключить геймпады к портам консоли. Привязки клавиатуры остаются как были."""
    for player, device in enumerate(ports, start=1):
        section = f"Pad{player}"
        ini.set(section, "Type", pad_type if device is not None else "None")
        for control, button in mapping.items():
            values = [v for v in ini.get_list(section, control) if not v.startswith("SDL-")]
            if device is not None:
                values.append(f"SDL-{device}/{button}")
            ini.set_list(section, control, values)


def upscale(native_lines: int, limit: int, screen: int | None = None) -> int:
    """Во сколько раз поднять внутреннее разрешение, чтобы картинка была не ниже экрана.
    screen: высота, под которую поднимать; None — под монитор, 0 — родное разрешение консоли."""
    if screen == 0:
        return 1
    screen = screen or winapi.screen_height() or 1080
    return max(2, min(limit, math.ceil(screen / native_lines)))


class LaunchError(Exception):
    """Понятное человеку сообщение о том, почему игра не запустилась."""


class DryRunProcess:
    """Подставной «процесс» для режима проверки (--dry-run): ничего не запускает, просто ждёт остановки."""

    _next_pid = 900_000

    def __init__(self, args):
        self.args = args
        self.pid = DryRunProcess._next_pid
        DryRunProcess._next_pid += 1
        self.returncode = None
        self._done = threading.Event()

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if not self._done.wait(timeout):
            raise subprocess.TimeoutExpired(self.args, timeout)
        return self.returncode

    def terminate(self):
        if self.returncode is None:
            self.returncode = 0
        self._done.set()

    kill = terminate


def find_bios(folder: Path) -> str:
    """Имя файла BIOS PS2 (ровно 4 МБ) в папке bios эмулятора."""
    if folder.is_dir():
        for path in sorted(folder.iterdir()):
            if path.is_file() and path.stat().st_size == PS2_BIOS_SIZE:
                return path.name
    raise LaunchError(f"Не найден BIOS (файл 4 МБ) в папке {folder}")


DIALOG_CLASS = "#32770"  # стандартное окно-вопрос Windows (MessageBox)
# окно эмулятора «карта памяти ещё записывается»; язык зависит от языка Windows
CARD_BUSY_TITLES = ("memory card busy", "карта памяти занята")
CARD_BUSY_PAUSE = 2.0    # сколько ждать перед новой попыткой закрыть
CARD_BUSY_EXTRA = 15.0   # на сколько дольше ждать закрытия, если карта занята


class Emulator:
    """Общая часть: проверка файлов, настройка ini, запуск, вывод окна вперёд, закрытие."""

    name = "?"
    supports_disc_change = False
    supports_port_swap = False  # можно ли переставить геймпад в другой порт посреди игры
    supports_pause = False      # можно ли поставить игру на паузу (RESET в игре — меню поверх неё)
    supports_snapshot = False   # сохраняет ли момент игры при закрытии («Продолжить с места»)
    PAUSE_HOTKEY = "Keyboard/F14"
    settings: list[Setting] = []      # что принудительно ставим в настройках эмулятора
    new_ini_settings: list[Setting] = []  # что нужно, если файла настроек ещё нет

    def __init__(self, layout: Layout, dry_run: bool = False):
        self.layout = layout
        self.dry_run = dry_run
        self.splash = None  # заставка загрузки на время запуска (splash.Splash), если есть
        self.prefs = lambda: Settings()  # настройки из меню RESET (громкость, экран, разрешение)

    def show_splash(self, title: str, note: str = "Загрузка…") -> None:
        if self.splash is not None and not self.dry_run:
            self.splash.show(title, note)

    def hide_splash(self) -> None:
        """Убрать заставку загрузки — но не меню, если его уже открыли кнопкой RESET поверх игры."""
        if self.splash is None:
            return
        hide_loading = getattr(self.splash, "hide_loading", None)
        if hide_loading is not None:
            hide_loading()
        else:
            self.splash.hide()

    def _menu_open(self) -> bool:
        return bool(getattr(self.splash, "showing_menu", False))

    @property
    def folder(self) -> Path:
        raise NotImplementedError

    def exe(self) -> Path:
        raise NotImplementedError

    def ini_path(self) -> Path | None:
        return None

    def extra_settings(self) -> list[Setting]:
        return []

    def command(self, game: Game, disc: Disc, state: Path | None = None) -> list[str]:
        raise NotImplementedError

    def resume_state(self, since: float) -> Path | None:
        """Сохранение момента игры, которое эмулятор сделал при закрытии (не раньше since)."""
        return None

    def change_disc(self, process, game: Game, boot: Disc, current: Disc, target: Disc) -> bool:
        return False

    def toggle_pause(self, process) -> bool:
        """Пауза / продолжить: служебная клавиша эмулятора. False — окно игры не нашлось."""
        if not self.supports_pause:
            return False
        if self.dry_run:
            return True
        hwnd = self.main_window(process)
        if hwnd is None:
            return False
        if not winapi.force_foreground(hwnd):
            log.warning("Окно %s не стало активным — пауза может не сработать", self.name)
        winapi.press_key(winapi.VK_F14)
        return True

    def configure_pads(self, ini: IniFile, ports: Ports) -> None:
        """Привязать геймпады (у каждого эмулятора свои названия кнопок)."""

    def prepare(self, ports: Ports = NORMAL_PORTS) -> None:
        """Выставить нужные настройки эмулятора (каждый раз перед запуском — вдруг кто-то поменял)."""
        path = self.ini_path()
        if path is None:
            return
        is_new = not path.is_file()
        ini = IniFile.load(path)
        for section, key, value in [*(self.new_ini_settings if is_new else []), *self.settings, *self.extra_settings()]:
            ini.set(section, key, value)
        self.configure_pads(ini, ports)
        if ini.save():
            log.info("Обновлены настройки %s: %s", self.name, path)

    def launch(self, game: Game, disc: Disc, ports: Ports = NORMAL_PORTS, state: Path | None = None,
               note: str = "Загрузка…"):
        """Запустить игру; state — продолжить с сохранённого момента, note — подпись на заставке."""
        exe = self.exe()
        if not exe.is_file():
            raise LaunchError(f"Не найден эмулятор {self.name}: {exe}")
        if disc.image is not None and not disc.image.is_file():
            raise LaunchError(f"Не найден образ игры: {disc.image}")
        self.prepare(ports)
        cmd = self.command(game, disc, state)
        log.info("Запуск %s: %s", self.name, subprocess.list2cmdline(cmd))
        if self.dry_run:
            return DryRunProcess(cmd)
        self.show_splash(game.title, note)
        try:
            process = subprocess.Popen(cmd, cwd=str(exe.parent))
        except OSError:
            self.hide_splash()
            raise
        threading.Thread(target=self._bring_to_front, args=(process,), name=f"{self.name}-front", daemon=True).start()
        return process

    def main_window(self, process, timeout: float = 0.0):
        """Самое большое видимое окно процесса (окно игры); ждём его появления до timeout секунд."""
        deadline = time.monotonic() + timeout
        while True:
            hwnds = winapi.windows_of_process(process.pid, visible_only=True)
            if hwnds:
                return max(hwnds, key=winapi.window_area)
            if time.monotonic() >= deadline or process.poll() is not None:
                return None
            time.sleep(0.2)

    def _bring_to_front(self, process, limit: float = 30.0, settle: float = 5.0, reveal: float = 1.5) -> None:
        try:
            self._hold_front(process, limit, settle, reveal)
        finally:
            self.hide_splash()

    def _hold_front(self, process, limit: float, settle: float, reveal: float) -> None:
        """Вывести окно игры вперёд и подержать, пока оно не простоит активным settle секунд.

        При запуске эмулятор может пересоздать окно (переход на весь экран), и Windows
        иногда отдаёт фокус предыдущей программе — тогда возвращаем окно игры.
        Но если человек сам переключился (Alt+Tab, щелчок мышью), больше не вмешиваемся.
        """
        start = time.monotonic()
        held_since = None
        gained_tick = None  # когда окно игры стало активным (в тиках Windows)
        while process.poll() is None and time.monotonic() - start < limit:
            if self._menu_open():
                log.info("Открыто меню поверх %s — окно игры больше не вывожу вперёд", self.name)
                return
            hwnd = self.main_window(process)
            if hwnd:
                _fg, fg_pid, fg_title = winapi.foreground_window()
                if fg_pid == process.pid:
                    if gained_tick is None:
                        gained_tick = winapi.tick_count()
                    held_since = held_since or time.monotonic()
                    if time.monotonic() - held_since >= reveal:
                        self.hide_splash()  # окно игры уже на весь экран — заставку можно убрать
                    if time.monotonic() - held_since >= settle:
                        log.info("Окно %s впереди (через %.1f с после запуска)", self.name, time.monotonic() - start)
                        return
                else:
                    if gained_tick is not None and winapi.tick_diff(winapi.last_input_tick(), gained_tick) > 500:
                        log.info("Человек переключился на «%s» — не мешаю", fg_title)
                        return
                    held_since = None
                    gained_tick = None
                    ok = winapi.force_foreground(hwnd)
                    log.info("Вывожу %s вперёд (было активно: «%s»): %s",
                             self.name, fg_title, "получилось" if ok else "не вышло")
            time.sleep(0.3)
        if process.poll() is None:
            log.warning("Не удалось удержать окно %s впереди", self.name)

    def _wait_closed(self, process, timeout: float, before: set[int], sleep=time.sleep,
                     clock=time.monotonic) -> bool:
        """Ждать, пока игра закроется сама. False — пора закрывать принудительно: не успела за timeout
        или в ответ спросила «Вы уверены?» (Dead Space) — такое окно с геймпада не нажать."""
        deadline = clock() + timeout
        card_busy = False
        while clock() < deadline:
            if process.poll() is not None:
                return True
            fresh = [h for h in winapi.windows_of_process(process.pid, visible_only=True) if h not in before]
            busy = [h for h in fresh if any(s in winapi.window_title(h).lower() for s in CARD_BUSY_TITLES)]
            if busy:
                # Игра только что писала на карту памяти, эмулятор переспрашивает. Убить его сейчас — потерять
                # сохранение: отвечаем «нет», даём карте дописаться и закрываем снова.
                if not card_busy:
                    log.info("%s дописывает карту памяти — подожду и закрою снова", self.name)
                    card_busy = True
                    deadline += CARD_BUSY_EXTRA
                for hwnd in busy:
                    winapi.post_close(hwnd)
                sleep(CARD_BUSY_PAUSE)
                for hwnd in winapi.windows_of_process(process.pid, visible_only=True):
                    winapi.post_close(hwnd)
                sleep(0.5)
                continue
            asked = [h for h in fresh if winapi.class_name(h) == DIALOG_CLASS]
            if asked:
                log.info("%s спросил подтверждение выхода («%s») — закрываю сам", self.name,
                         winapi.window_title(asked[0]))
                return False
            sleep(0.2)
        log.warning("%s не закрылся за %s с — завершаю принудительно", self.name, timeout)
        return False

    def stop(self, process, timeout: float = 10.0, force: bool = False) -> None:
        """Закрыть игру: сначала вежливо (как крестиком), если не вышло — принудительно.
        force — сразу принудительно (игра на вежливую просьбу отвечает окном «Вы уверены?»)."""
        if process.poll() is not None:
            return
        if isinstance(process, DryRunProcess):
            process.terminate()
            return
        if force:
            log.info("%s: закрываю сразу, без вопроса «Вы уверены?»", self.name)
            process.kill()
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                log.error("Не удалось завершить %s (pid %s)", self.name, process.pid)
            return
        hwnds = winapi.windows_of_process(process.pid, visible_only=True)
        if not hwnds:
            hwnds = [h for h in winapi.windows_of_process(process.pid) if "QWindow" in winapi.class_name(h)]
        before = set(winapi.windows_of_process(process.pid))
        for hwnd in hwnds:
            winapi.post_close(hwnd)
        if self._wait_closed(process, timeout, before):
            log.info("%s закрыт", self.name)
            return
        process.kill()
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            log.error("Не удалось завершить %s (pid %s)", self.name, process.pid)


class Pcsx2(Emulator):
    name = "PCSX2"
    supports_pause = True
    supports_snapshot = True
    new_ini_settings = [("UI", "SettingsVersion", 1)]
    settings = [
        ("UI", "SetupWizardIncomplete", False),  # не показывать мастер первого запуска
        ("UI", "ConfirmShutdown", False),        # не спрашивать «точно выйти?»
        ("UI", "StartFullscreen", True),
        ("UI", "HideMouseCursor", True),
        ("UI", "PauseOnFocusLoss", False),
        ("UI", "InhibitScreensaver", True),
        ("AutoUpdater", "CheckAtStartup", False),  # без окон «вышло обновление»
        # Точность смешивания цветов: High. Её советует база игр PCSX2 для MGS2, MGS3, Tekken 5 —
        # иначе в игре всплывает предупреждение, а блики и полупрозрачность хуже. 0 мин. … 5 макс.
        ("EmuCore/GS", "accurate_blending_unit", 3),
        ("Hotkeys", "TogglePause", Emulator.PAUSE_HOTKEY),  # этой клавишей программа ставит паузу (RESET)
        # при закрытии запоминать момент игры: потом можно «Продолжить с места» (sstates/*.resume.p2s)
        ("EmuCore", "SaveStateOnShutdown", True),
    ]

    @property
    def folder(self) -> Path:
        return self.layout.emulators / "PCSX2"

    def exe(self) -> Path:
        return self.folder / "pcsx2-qt.exe"

    def ini_path(self) -> Path:
        return self.folder / "inis" / "PCSX2.ini"

    def extra_settings(self) -> list[Setting]:
        prefs = self.prefs()
        return [
            ("Filenames", "BIOS", find_bios(self.folder / "bios")),
            ("EmuCore/GS", "upscale_multiplier", upscale(448, limit=6, screen=prefs.screen_height())),  # ~448 строк
            ("SPU2/Output", "StandardVolume", 100),  # громкость — в микшере Windows (console: game_volume)
            # «широкий»: патчи широкого экрана из PCSX2 (и наши для русских версий в patches\) сами
            # переключают картинку в 16:9; у игр без патча остаётся 4:3
            ("EmuCore", "EnableWideScreenPatches", prefs.screen == "wide"),
            ("EmuCore/GS", "AspectRatio", "Stretch" if prefs.screen == "stretch" else "Auto 4:3/3:2"),
        ]

    def configure_pads(self, ini: IniFile, ports: Ports) -> None:
        bind_pads(ini, "DualShock2", PCSX2_PAD, ports)

    def command(self, game: Game, disc: Disc, state: Path | None = None) -> list[str]:
        # -nogui: только окно игры, без главного окна; когда игру закрывают, PCSX2 сам выходит.
        if disc.image is None:
            return [str(self.exe()), "-nogui", "-fullscreen", "-bios"]  # системное меню PS2 (BIOS)
        resume = ["-statefile", str(state)] if state is not None else []
        return [str(self.exe()), "-nogui", "-fullscreen", *resume, "--", str(disc.image)]

    def resume_state(self, since: float) -> Path | None:
        folder = self.folder / "sstates"
        found = [p for p in folder.glob("*.resume.p2s") if p.stat().st_mtime >= since - 2] if folder.is_dir() else []
        return max(found, key=lambda p: p.stat().st_mtime) if found else None

    def has_bios(self) -> bool:
        try:
            find_bios(self.folder / "bios")
            return True
        except LaunchError:
            return False


class DuckStation(Emulator):
    name = "DuckStation"
    supports_disc_change = True
    supports_port_swap = True
    supports_pause = True
    supports_snapshot = True
    DISC_HOTKEY = "Keyboard/F13"
    settings = [
        ("Main", "SetupWizardIncomplete", False),
        ("Main", "ConfirmPowerOff", False),
        ("Main", "StartFullscreen", True),
        ("Main", "HideCursorInFullscreen", True),
        ("Main", "PauseOnFocusLoss", False),
        # При закрытии эмулятор запоминает момент игры: так геймпад можно переставить
        # во 2-й порт (трюк с Психо Мантисом) — игра перезапустится с того же места.
        ("Main", "SaveStateOnExit", True),
        ("Main", "LoadDevicesFromSaveStates", False),  # порты берём из настроек, а не из сохранения
        ("Main", "InhibitScreensaver", True),
        ("AutoUpdater", "CheckAtStartup", False),
        ("BIOS", "PatchFastBoot", True),
        ("Logging", "LogToFile", True),
        ("Hotkeys", "SwitchToNextDisc", DISC_HOTKEY),  # этой клавишей программа меняет диск
        ("Hotkeys", "TogglePause", Emulator.PAUSE_HOTKEY),  # этой — ставит паузу (RESET)
    ]

    @property
    def folder(self) -> Path:
        return self.layout.emulators / "DuckStation"

    def exe(self) -> Path:
        found = sorted(self.folder.glob("duckstation-qt*.exe")) if self.folder.is_dir() else []
        return found[0] if found else self.folder / "duckstation-qt-x64-ReleaseLTCG.exe"

    def ini_path(self) -> Path:
        return self.folder / "settings.ini"

    def extra_settings(self) -> list[Setting]:
        bios = find_bios(self.folder / "bios")
        prefs = self.prefs()
        return [
            ("BIOS", "PathNTSCU", bios), ("BIOS", "PathNTSCJ", bios), ("BIOS", "PathPAL", bios),
            ("GPU", "ResolutionScale", upscale(240, limit=8, screen=prefs.screen_height())),  # ~240 строк
            ("Audio", "OutputVolume", 100),  # громкость — в микшере Windows
            ("Display", "AspectRatio", "Stretch To Fill" if prefs.screen == "stretch" else "Auto (Game Native)"),
        ]

    def configure_pads(self, ini: IniFile, ports: Ports) -> None:
        bind_pads(ini, "AnalogController", DUCKSTATION_PAD, ports)

    def resume_state(self, since: float) -> Path | None:
        folder = self.folder / "savestates"
        found = [p for p in folder.glob("*_resume.sav") if p.stat().st_mtime >= since - 2] if folder.is_dir() else []
        return max(found, key=lambda p: p.stat().st_mtime) if found else None

    @staticmethod
    def playlist_order(game: Game, boot: Disc) -> list[Disc]:
        """Порядок дисков в списке: сначала тот, с которого запустились, дальше по кругу."""
        i = game.discs.index(boot)
        return list(game.discs[i:] + game.discs[:i])

    def _write_playlist(self, game: Game, boot: Disc) -> Path:
        self.layout.runtime.mkdir(parents=True, exist_ok=True)
        path = self.layout.runtime / f"{game.id}.m3u"
        lines = [str(d.image) for d in self.playlist_order(game, boot)]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def command(self, game: Game, disc: Disc, state: Path | None = None) -> list[str]:
        target = self._write_playlist(game, disc) if game.multi_disc else disc.image
        resume = ["-statefile", str(state)] if state else []
        return [str(self.exe()), "-nogui", "-fullscreen", *resume, "--", str(target)]

    def change_disc(self, process, game: Game, boot: Disc, current: Disc, target: Disc) -> bool:
        order = self.playlist_order(game, boot)
        steps = (order.index(target) - order.index(current)) % len(order)
        if steps == 0:
            return True
        log.info("Смена диска в %s: %d -> %d", game.title, current.number, target.number)
        if self.dry_run:
            return True
        hwnd = self.main_window(process)
        if hwnd is None:
            return False
        for _ in range(steps):
            if not winapi.force_foreground(hwnd):
                log.warning("Окно DuckStation не стало активным — команда смены диска может не дойти")
            winapi.press_key(winapi.VK_F13)
            time.sleep(0.5)
        return True


class PcLauncher(Emulator):
    """ПК-игры: запуск ярлыка, exe или ссылки steam://."""

    name = "ПК"
    supports_pause = True  # пауза — «заморозка» процесса игры со звуком (freeze.py)

    def __init__(self, layout: Layout, dry_run: bool = False):
        super().__init__(layout, dry_run)
        self._freezer = None
        self._minimized = None  # окно игры, свёрнутое на время паузы

    def toggle_pause(self, process) -> bool:
        """Заморозить игру или разморозить её. Только для exe, который мы запустили сами."""
        if process is None or self.dry_run or process.poll() is not None:
            return False
        from .freeze import Freezer
        if self._freezer is None:
            self._freezer = Freezer()
        if self._freezer.frozen:
            self._freezer.thaw()
            if self._minimized is not None:  # игру сворачивали — разворачиваем обратно на весь экран
                hwnd, self._minimized = self._minimized, None
                winapi.restore(hwnd)
                time.sleep(0.2)
                winapi.force_foreground(hwnd)
            return True
        # Эксклюзивный полноэкранный режим (например, Metal Gear Rising): поверх такой игры меню не видно —
        # сначала сворачиваем её, как при Alt+Tab, и только потом замораживаем.
        if winapi.exclusive_fullscreen():
            hwnd = self.main_window(process)
            if hwnd and winapi.minimize(hwnd):
                log.info("%s в эксклюзивном полноэкранном режиме — свернул перед паузой", self.name)
                self._minimized = hwnd
        return self._freezer.freeze(process.pid)

    def thaw(self) -> None:
        """Разморозить, если заморожено (перед закрытием игры и при выходе из программы)."""
        if self._freezer is not None and self._freezer.frozen:
            self._freezer.thaw()
        self._minimized = None

    def stop(self, process, timeout: float = 10.0, force: bool = False) -> None:
        self.thaw()  # замороженная игра не закроется сама
        super().stop(process, timeout, force)

    def launch(self, game: Game, disc: Disc, ports: Ports = NORMAL_PORTS, state: Path | None = None,
               note: str = ""):
        command = os.path.expandvars(game.command or "")
        log.info("Запуск ПК-игры %s: %s", game.title, command)
        if self.dry_run:
            return DryRunProcess([command])
        if "://" in command:
            os.startfile(command)
            return None  # игру запускает Steam — следить за ней не можем
        path = Path(command)
        if not path.is_absolute():
            path = self.layout.root / path
        if not path.exists():
            raise LaunchError(f"Не найден ярлык или файл игры: {path}")
        if path.suffix.lower() == ".exe":
            self.show_splash(game.title, "Загрузка…")
            env = self._spare_directx(path)
            try:
                process = subprocess.Popen([str(path)], cwd=str(path.parent), env=env)
            except OSError:
                self.hide_splash()
                self.prepare()
                raise
            if env is not None:
                threading.Thread(target=self._return_directx, args=(process,), name="dx9-kit", daemon=True).start()
            threading.Thread(target=self._bring_to_front, args=(process,), daemon=True).start()
            return process
        os.startfile(str(path))
        return None

    def prepare(self, ports: Ports = NORMAL_PORTS) -> None:
        """Убрать следы запасного комплекта DirectX 9: они остаются, если консоль отключили посреди игры."""
        try:
            components.take_back()
        except OSError as e:
            log.warning("Записи запасного комплекта DirectX 9 не убрались: %s", e)

    def _spare_directx(self, exe: Path) -> dict[str, str] | None:
        """Окружение с запасным комплектом DirectX 9, если его не поставили в Windows (None — не нужно)."""
        try:
            return components.lend(self.layout.system, exe)
        except Exception:
            log.exception("Запасной комплект DirectX 9")
            return None

    def _return_directx(self, process) -> None:
        process.wait()
        self.prepare()


class Emulators:
    """Какой программой запускать игру каждой платформы."""

    def __init__(self, layout: Layout, dry_run: bool = False):
        self._by_platform: dict[str, Emulator] = {
            "ps2": Pcsx2(layout, dry_run),
            "ps1": DuckStation(layout, dry_run),
            "pc": PcLauncher(layout, dry_run),
        }

    def for_game(self, game: Game) -> Emulator:
        return self._by_platform[game.platform]

    def use_settings(self, prefs) -> None:
        """prefs() → текущие Settings: читаются при каждом запуске игры."""
        for emulator in self._by_platform.values():
            emulator.prefs = prefs

    def use_splash(self, splash) -> None:
        for emulator in self._by_platform.values():
            emulator.splash = splash

    def thaw_all(self) -> None:
        """Выход из программы: ни одна игра не должна остаться замороженной."""
        for emulator in self._by_platform.values():
            thaw = getattr(emulator, "thaw", None)
            if thaw is not None:
                thaw()

    def prepare_all(self) -> None:
        for emulator in self._by_platform.values():
            try:
                emulator.prepare()
            except LaunchError as e:
                log.warning("%s", e)
