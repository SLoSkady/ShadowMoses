"""Логика «консоли»: что делать, когда вставили диск, попросили выйти из игры и т. д.

Все события складываются в одну очередь и обрабатываются строго по одному,
поэтому два диска или две команды никогда не «перебьют» друг друга.
"""

from __future__ import annotations

import itertools
import json
import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Collection, Iterable

from .emulators import NORMAL_PORTS, Emulator, LaunchError, Ports
from . import awards as medals
from . import settings as prefs_menu
from . import trouble
from .library import BonusFolder, Disc, Game, Library, normalize_label
from .settings import Settings, SettingsStore
from .stats import StatsStore, duration

log = logging.getLogger(__name__)


# --- события ---------------------------------------------------------------

@dataclass(frozen=True)
class DiscInserted:
    drive: str
    label: str


@dataclass(frozen=True)
class DiscRemoved:
    drive: str
    label: str


@dataclass(frozen=True)
class ExitRequested:
    source: str  # «геймпад», «меню», «кнопка RESET»...


@dataclass(frozen=True)
class GameExited:
    session_id: int


@dataclass(frozen=True)
class SwapPorts:
    """Переставить геймпад в другой порт консоли (трюк с Психо Мантисом в MGS1)."""

    source: str


@dataclass(frozen=True)
class LaunchFromDrive:
    """Запустить диск, который уже лежит в приводе (пункт меню / двойной щелчок по значку).

    quiet — запуск после перезапуска программы (--resume): если игра уже идёт или диска нет,
    молча ничего не делаем.
    """

    quiet: bool = False


@dataclass(frozen=True)
class OpenHome:
    """Кнопка RESET (или SELECT + START): меню поверх игры или главное меню консоли."""

    source: str
    at: float = field(default_factory=time.perf_counter)  # когда нажали (точные часы: обычные шагают по ~15 мс)


# Игра-пустышка для пункта «Системное меню PS2»: PCSX2 без образа загружает BIOS
PS2_SYSTEM = Game(id="ps2_bios", title="Системное меню PS2", platform="ps2", discs=(Disc(label="", number=1),))

HOME_PLAY, HOME_BONUS, HOME_BIOS, HOME_SETTINGS, HOME_CLOSE = "play", "bonus", "bios", "settings", "close"
HOME_STATS, HOME_CONTROLS = "stats", "controls"
STATS_TITLE = "Статистика"
ABOUT_TITLE = "Об этой консоли"
CONTROLS_TITLE = "Управление"
CANCELLED_MENU = -1  # как picker.CANCELLED: меню закрыли снаружи (RESET)
SPLASH_GONE = 0.6  # за столько секунд после выхода игры другой поток точно уберёт её заставку загрузки
STATS_EMPTY = "Пока ничего не сыграно"
STATS_HINTS = [("назад", "circle"), ("обнулить", "triangle")]
STATS_SHOT_HINTS = [("назад", "circle"), ("обнулить", "triangle"), ("выбрать", "cross")]
# подсказки кнопок у строк статистики — свои у каждой (меняются вместе с выбором)
HINTS_SHOTS = [("назад", "circle"), ("удалить все", "triangle"), ("открыть", "cross")]
HINTS_SHOTS_EMPTY = [("назад", "circle"), ("открыть", "cross")]
HINTS_TOTAL = [("назад", "circle"), ("обнулить всё", "triangle"), ("подробнее", "cross")]
HINTS_GAME = [("назад", "circle"), ("обнулить", "triangle")]
HINTS_BACK = [("назад", "circle")]
HINTS_AWARDS = [("назад", "circle"), ("сбросить", "triangle"), ("открыть", "cross")]
HINTS_AWARDS_LIST = [("назад", "circle"), ("сбросить все", "triangle")]
AWARDS_TITLE = "Награды"
AWARDS_HELP = "За что их дают, видно в списке. Некоторые — тайные"
SHOTS_TITLE = "Снимки экрана"
CONFIRM_DELETE_SHOTS = "Да, удалить все снимки"
SHOTS_HELP = "Зажмите SELECT + R1 в игре на 2 секунды — снимок появится здесь"
TRIANGLE = 1000  # как picker.TRIANGLE: в статистике нажали △ на пункте
SECRET = 5000    # как picker.SECRET: в главном меню набрали код
INTROS_TITLE = "Заставки"
INTROS_HINTS = [("назад", "circle"), ("смотреть", "cross")]
GAMES_TITLE = "Тайные игры"
GAMES_HINTS = [("назад", "circle"), ("играть", "cross")]
INTRO_USUAL = "Обычная"
GAME_RESUME, GAME_EXIT = "resume", "exit"
CONFIRM_NO = "Нет, вернуться"
CONFIRM_EXIT = "Да, выйти из игры"
CONFIRM_CLOSE = "Да, закрыть меню"
CONFIRM_RESET = "Да, обнулить"
CONFIRM_AWARDS = "Да, начать собирать заново"
BONUS_EMPTY = "Скоро здесь появятся новые игры"


@dataclass(frozen=True)
class _Shutdown:
    pass


@dataclass
class Session:
    """Запущенная сейчас игра."""

    id: int
    game: Game
    boot_disc: Disc
    disc: Disc
    emulator: Emulator
    process: object
    ports: Ports = NORMAL_PORTS
    home: Ports = NORMAL_PORTS  # порты при запуске (по гнёздам на корпусе); перестановка возвращает к ним


Notify = Callable[[str, str, str], None]  # (заголовок, текст, уровень: info / warning / error)


class SessionStore:
    """Файл с запущенной сейчас игрой.

    Если программа упадёт или её перезапустят, эмулятор останется работать. По этому файлу новая
    копия программы найдёт его и снова возьмёт под контроль (выход из игры, смена диска).
    """

    def __init__(self, path: Path, started: Callable[[int], int | None]):
        self._path = path
        self._started = started  # время запуска процесса по его номеру (winapi.process_started)

    def save(self, session: Session) -> None:
        pid = getattr(session.process, "pid", None)
        started = self._started(pid) if pid else None
        if started is None:
            self.clear()
            return
        record = {
            "pid": pid, "started": started, "game": session.game.id, "boot_disc": session.boot_disc.number,
            "disc": session.disc.number, "ports": list(session.ports), "home": list(session.home),
        }
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(record), encoding="utf-8")
        except OSError as e:
            log.warning("Не удалось записать %s: %s", self._path, e)

    def clear(self) -> None:
        try:
            self._path.unlink(missing_ok=True)
        except OSError as e:
            log.warning("Не удалось удалить %s: %s", self._path, e)

    def load(self) -> dict | None:
        try:
            record = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            log.warning("Не удалось прочитать %s: %s", self._path, e)
            return None
        required = {"pid": int, "started": int, "game": str, "boot_disc": int, "disc": int, "ports": list}
        if not isinstance(record, dict) or any(not isinstance(record.get(k), t) for k, t in required.items()):
            log.warning("Непонятная запись в %s: %r", self._path, record)
            return None
        return record


class SnapshotStore:
    """Где лежит последний сохранённый момент каждой игры (эмуляторы сохраняют его при закрытии).
    Файл System/runtime/snapshots.json: {id игры: {"state": путь, "disc": номер диска, "time": когда}}.
    Путь хранится от корня SSD: на другом компьютере буква диска может быть другой."""

    def __init__(self, path: Path | None, root: Path | None = None):
        self._path = path
        self._root = root
        self._data: dict = {}
        if path is not None and path.is_file():
            try:
                self._data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._data = {}

    def get(self, game_id: str) -> dict | None:
        item = self._data.get(game_id)
        if not item or not item.get("state"):
            return None
        state = self._resolve(item["state"])
        return {**item, "state": str(state)} if state.is_file() else None

    def _resolve(self, saved: str) -> Path:
        state = Path(saved)
        if self._root is None:
            return state
        if state.drive and not state.is_file():  # старая запись с буквой диска, которая с тех пор сменилась
            state = state.relative_to(state.anchor)
        return self._root / state  # полный путь при сложении остаётся как есть

    def put(self, game_id: str, state: Path, disc: int) -> None:
        if self._root is not None and state.is_relative_to(self._root):
            state = state.relative_to(self._root)
        self._data[game_id] = {"state": str(state), "disc": disc, "time": time.time()}
        if self._path is not None:
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                self._path.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError as e:
                log.warning("Не сохранить %s: %s", self._path, e)


def shots_note(count: int) -> str:
    """Хвост подсказки в статистике: « · 3 снимка»."""
    if not count:
        return ""
    n = count % 100
    word = "снимков" if 11 <= n <= 14 else {1: "снимок", 2: "снимка", 3: "снимка", 4: "снимка"}.get(count % 10, "снимков")
    return f" · {count} {word}"


def snapshot_label(when: float) -> str:
    t = time.localtime(when)
    today = time.localtime()
    day = "сегодня" if (t.tm_year, t.tm_yday) == (today.tm_year, today.tm_yday) else time.strftime("%d.%m", t)
    return f"Продолжить с места  · {day} {time.strftime('%H:%M', t)}"


class Console:
    def __init__(
        self,
        library: Library,
        emulators,
        discs_in_drives: Callable[[], list[tuple[str, str]]] = lambda: [],
        notify: Notify | None = None,
        watch_process: Callable[[Session], None] | None = None,
        pads: Callable[[], list[int]] = lambda: [0],
        choose: Callable[[str, list[str]], int | None] = lambda title, items: 0,
        store: SessionStore | None = None,
        home_ports: Callable[[], Ports] = lambda: NORMAL_PORTS,
        menu: Callable[..., int | None] | None = None,  # (title, items, adjust=None)
        has_ps2_bios: Callable[[], bool] = lambda: False,
        hide_menu: Callable[[], None] = lambda: None,
        settings: SettingsStore | None = None,
        on_settings_changed: Callable[[Settings], None] = lambda s: None,
        settings_hidden: Callable[[], Collection[tuple]] = lambda: (),
        read: Callable[[Game], int | None] = lambda game: None,
        leave_menu: Callable[[], None] | None = None,
        wait_release: Callable[[], None] = lambda: None,
        on_game_closed: Callable[[], None] = lambda: None,
        snapshots: SnapshotStore | None = None,
        on_game_started: Callable[[Session], None] = lambda session: None,
        stats: StatsStore | None = None,
        about: Callable[[], int | None] = lambda: None,
        gallery: Callable[[], int | None] = lambda: None,
        totals: Callable[[], int | None] = lambda: None,
        controls: Callable[[], int | None] | None = None,
        shot_count: Callable[[str | None], int] = lambda title: 0,
        delete_shots: Callable[[], None] = lambda: None,
        trouble_page: Callable[[str, list[str]], None] = lambda title, lines: None,
        intros: Callable[[], Iterable[str]] = lambda: (),
        watch_intro: Callable[[str], int | None] = lambda name: None,
        awards: "medals.AwardStore | None" = None,
        spirit: Callable[[], int | None] | None = None,
        mini_games: Callable[[], list[tuple]] | None = None,
        on_event: Callable[[str], None] = lambda name: None,
    ):
        self._library = library
        self._emulators = emulators
        self._discs_in_drives = discs_in_drives
        self.notify: Notify = notify or (lambda title, text, level="info": None)
        self._watch_process = watch_process or self._start_exit_waiter
        self._pads = pads  # номера подключённых геймпадов (XInput)
        self._choose = choose  # меню выбора игры для дисков-сборников
        self._menu = menu or choose  # то же меню, но окно не прячется после выбора (главное меню RESET)
        self._has_ps2_bios = has_ps2_bios
        self._hide_menu = hide_menu  # убрать меню, если его не сменила заставка загрузки
        self._settings = settings  # раздел «Настройки» меню RESET (None — раздела нет)
        self._on_settings_changed = on_settings_changed
        self._settings_hidden = settings_hidden  # каких вариантов настроек на этой консоли нет: {(поле, значение)}
        self._read = read  # книжка из «Бонуса» (бэкстейдж): None — назад, CANCELLED — меню закрыли
        self._leave_menu = leave_menu or hide_menu  # убрать меню, возвращаясь в игру (музыка играет дальше)
        self._wait_release = wait_release  # дождаться, пока отпустят кнопки, — чтобы ✕ не дошёл до игры
        self._on_game_closed = on_game_closed  # игра закрылась сама или из меню значка в трее (не из меню консоли)
        self._snapshots = snapshots  # «Продолжить с места»: момент, сохранённый эмулятором при закрытии
        self._on_game_started = on_game_started  # игра запустилась: например, выставить ей громкость
        self._menu_closed_at = float("-inf")  # когда закрылось меню, открытое кнопкой RESET
        self.home_open = False  # сейчас на экране главный список меню (не подменю и не игра)
        self._stats = stats  # сколько сыграно в каждую игру
        self._about = about  # страница «Об этой консоли»: None — назад, CANCELLED — меню закрыли
        self._gallery = gallery  # «Снимки экрана» (сетка превью): None — назад, CANCELLED — меню закрыли
        self._shot_count = shot_count  # сколько снимков у игры (None — всего)
        self._delete_shots = delete_shots  # △ на «Снимках экрана»: удалить все (после подтверждения)
        self._trouble_page = trouble_page  # страница «Игра не запустилась»: что случилось и что делать
        self._intros = intros  # у каких игр есть своя заставка (имена); пусто — тайного списка нет
        self._watch_intro = watch_intro  # показать заставку с таким именем: None — дальше меню, CANCELLED — закрыли
        self._awards = awards  # награды: строка в «Статистике» (None — строки нет)
        self._spirit = spirit  # дух консоли: тайный код в «Статистике»; None — назад, CANCELLED — меню закрыли
        # мини-игры: тайный код в «Бонусе» → [(название, подсказка, (медаль, получена ли), как запустить)]
        self._mini_games = mini_games
        self._on_event = on_event  # за это бывают награды: "code", "swap", "disc2"
        self._launched: tuple[int, float] = (0, 0.0)  # id последней запущенной сессии и когда она запустилась
        self._controls = controls  # страницы «Управление» (None — пункта нет): None — назад, CANCELLED — меню закрыли
        self._totals = totals  # «Всего»: итоги в цифрах — None — назад, CANCELLED — меню закрыли
        self._stat_session: int | None = None  # id сессии, время которой сейчас считается
        self._adopting = False  # игру подхватили после перезапуска программы — это не новый запуск
        self._extra_desc: dict[str, str] = {}  # подсказки к пунктам, которые собираются на ходу (статистика)
        self._store = store
        self._home_ports = home_ports  # какой геймпад в каком порту — по гнёздам на корпусе (padports.py)
        self._queue: queue.Queue = queue.Queue()
        self._session: Session | None = None
        self._ids = itertools.count(1)
        self._thread: threading.Thread | None = None

    # --- для других частей программы -------------------------------------

    @property
    def session(self) -> Session | None:
        return self._session

    @property
    def is_running(self) -> bool:
        return self._session is not None

    def post(self, event) -> None:
        self._queue.put(event)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="Console", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self.post(_Shutdown())
        if self._thread:
            self._thread.join(timeout)

    def adopt(self, record: dict, attach: Callable[[int, int], object | None]) -> bool:
        """Взять под контроль игру, которую запустила прошлая копия программы (запись из SessionStore).

        Вызывается до start(). attach(pid, время запуска) — открыть процесс, если он ещё жив.
        """
        game = self._library.game(record["game"])
        process = attach(record["pid"], record["started"]) if game else None
        if game is None or process is None:
            if self._store:
                self._store.clear()
            return False
        by_number = {d.number: d for d in game.discs}
        boot = by_number.get(record["boot_disc"], game.discs[0])
        disc = by_number.get(record["disc"], boot)
        ports = tuple(record["ports"]) if len(record["ports"]) == 2 else NORMAL_PORTS
        home = record.get("home")
        home = tuple(home) if isinstance(home, list) and len(home) == 2 else ports
        emulator = self._emulators.for_game(game)
        log.info("Игра %s уже идёт (%s, pid %s) — беру её под контроль", game.title, emulator.name, record["pid"])
        self._adopting = True
        try:
            self._set_session(Session(next(self._ids), game, boot, disc, emulator, process, ports, home))
        finally:
            self._adopting = False
        self._watch_process(self._session)
        self._on_game_started(self._session)
        return True

    def cover(self) -> tuple[str, ...]:
        """Чья коробка стоит в меню справа, если пункт не про какую-то другую игру: та, в которую играют,
        иначе та, что в приводе. Это возможные имена картинки (covers.py), первое подходящее."""
        session = self._session  # спрашивает поток отрисовки, а игра может закрыться в любой миг
        if session is not None:
            return self._cover_of(session.game, session.disc)
        return next(filter(None, (self.names_of(label) for _drive, label in self._discs_in_drives())), ())

    def names_of(self, label: str) -> tuple[str, ...]:
        """Возможные имена коробки и заставки для диска с такой меткой; пусто — диск не наш."""
        if self._library.collection(label):
            return (normalize_label(label),)
        found = self._library.lookup(label)
        return self._cover_of(*found) if found else ()

    def _cover_of(self, game: Game, disc: Disc | None = None) -> tuple[str, ...]:
        """Диск (второй диск игры — своя наклейка), сама игра или сборник: коробка у него одна на все игры."""
        return ((disc.label,) if disc is not None and disc.label else ()) + (game.id,) + \
            tuple(c.label for c in self._library.collections if game in c.games)

    def known_disc(self) -> tuple[str, Game, Disc] | None:
        """Диск консоли, который сейчас лежит в каком-нибудь приводе."""
        for drive, label in self._discs_in_drives():
            found = self._library.lookup(label)
            if found:
                return drive, found[0], found[1]
        return None

    # --- обработка событий --------------------------------------------------

    def _loop(self) -> None:
        while True:
            event = self._queue.get()
            if isinstance(event, _Shutdown):
                return
            try:
                self.handle(event)
            except Exception:
                log.exception("Ошибка при обработке %s", event)

    def handle(self, event) -> None:
        if isinstance(event, DiscInserted):
            self._on_disc_inserted(event)
        elif isinstance(event, DiscRemoved):
            pass  # вынули диск — игра продолжает работать с SSD, как будто ничего не было
        elif isinstance(event, ExitRequested):
            self._on_exit_requested(event)
        elif isinstance(event, GameExited):
            self._on_game_exited(event)
        elif isinstance(event, LaunchFromDrive):
            self._on_launch_from_drive(event.quiet)
        elif isinstance(event, SwapPorts):
            self._on_swap_ports(event)
        elif isinstance(event, OpenHome):
            self._on_open_home(event)
        else:
            log.warning("Неизвестное событие: %r", event)

    def _on_disc_inserted(self, event: DiscInserted) -> None:
        if self._library.collection(event.label):
            self._play_collection(event.label)
            return
        found = self._library.lookup(event.label)
        if not found:
            log.info("Диск %s (%s) не из нашей библиотеки — ничего не делаем", event.label, event.drive)
            return
        game, disc = found
        self._play(game, disc)

    def _play_collection(self, label: str) -> None:
        """Диск-сборник: спросить, в какую из игр играть, и запустить её."""
        collection = self._library.collection(label)
        if self._session is not None:
            self._stop_session()  # меню рисуется поверх всего — сначала закрываем текущую игру
        try:
            choice = self._menu(collection.title, [g.title for g in collection.games])
            if choice is None or choice < 0:
                return
            game = collection.games[choice]
            self._play(game, game.discs[0])  # заставка загрузки плавно сменит меню
        finally:
            self._hide_menu()

    def _on_exit_requested(self, event: ExitRequested) -> None:
        if self._session is None:
            return
        log.info("Выход из игры (%s)", event.source)
        self._stop_session()
        self._on_game_closed()

    def describe(self, title: str, items: list[str]) -> list[str]:
        """Короткие подсказки к пунктам меню: строка над «Вставьте диск», меняется вместе с выбором."""
        in_game = self._session is not None
        snapshots = in_game and getattr(self._session.emulator, "supports_snapshot", False)
        exact = {
            "Бонус": "Дополнительный контент",
            "Настройки": "Громкость, фон меню, заставка при включении, экран",
            "Закрыть меню": "Вернуться на рабочий стол. Меню снова откроется по кнопке RESET",
            "Выйти из игры": ("Закрыть игру. В следующий раз можно будет продолжить с этого места" if snapshots
                              else "Закрыть игру. Несохранённый прогресс пропадёт"),
            "Начать заново": "Запустить игру с самого начала. Сохранения на карте памяти останутся",
            "Доп игры": "Игры, которым не досталось своего диска",
            CONFIRM_EXIT: ("Игра закроется. В следующий раз можно будет продолжить с этого места" if snapshots
                           else "Игра закроется. Несохранённый прогресс пропадёт"),
            CONFIRM_CLOSE: "Открыть снова: RESET или зажать SELECT + START",
            CONFIRM_RESET: "Время и число запусков начнут считаться заново",
            CONFIRM_DELETE_SHOTS: "Все снимки экрана пропадут насовсем",
            CONFIRM_AWARDS: "Пропадут все награды и рекорды мини-игр. Время в играх останется",
            STATS_TITLE: "Сколько времени сыграно в каждую игру",
            ABOUT_TITLE: "Модель, версия программы и что есть на консоли",
            CONTROLS_TITLE: "Какие кнопки что делают. Там же проверка геймпада",
        }
        prefixes = [
            ("Играть: ", "Запустить игру"),
            ("Продолжить: ", "Вернуться в игру с того же места"),
            ("Продолжить с места", "Игра откроется с того момента, где её закрыли"),
            ("Бэкстейдж", "Как создавалась PlayStation D"),
            ("Громкость:", "Громкость игр, музыки и звуков меню"),
            ("Звуки меню:", "Звуки при листании и выборе в меню"),
            ("Фон меню:", "Что видно за списком. Сменится сразу"),
            ("Экран:", "Формат картинки. Сменится после перезапуска игры"),
            ("Разрешение:", "Чёткость картинки. Сменится после перезапуска игры"),
            ("Заставка при включении:", "У каждой игры своя: играет та, чей диск лежит в приводе" if self._intros()
             else "Ролик, который играет, когда подключаешь консоль"),
        ]
        out = []
        for item in items:
            text = self._extra_desc.get(item) or exact.get(item, "")
            if not text:
                text = next((d for start, d in prefixes if item.startswith(start)), "")
            out.append(text)
        return out

    def home_items(self) -> list[tuple[str, str]]:
        """Пункты главного меню: (код, подпись)."""
        items = []
        title = self._title_in_drive()
        if title:
            items.append((HOME_PLAY, f"Играть: {title}"))
        items.append((HOME_BONUS, "Бонус"))  # всегда: сюда добавляются игры, которым не досталось диска
        if self._stats is not None:
            items.append((HOME_STATS, STATS_TITLE))
        if self._controls is not None:
            items.append((HOME_CONTROLS, CONTROLS_TITLE))
        if self._has_ps2_bios():
            items.append((HOME_BIOS, "Системное меню PS2"))
        if self._settings is not None:
            items.append((HOME_SETTINGS, "Настройки"))
        items.append((HOME_CLOSE, "Закрыть меню"))
        return items

    def _title_in_drive(self) -> str | None:
        for _drive, label in self._discs_in_drives():
            collection = self._library.collection(label)
            if collection:
                return collection.title
        found = self.known_disc()
        return found[1].title if found else None

    def _on_open_home(self, event: OpenHome) -> None:
        if event.at < self._menu_closed_at:
            # нажали, пока меню было на экране (оно этим нажатием и закрылось) — второй раз не открываем
            log.info("Повторное нажатие (%s) пропущено: меню уже закрыто", event.source)
            return
        try:
            self._open_home(event)
        finally:
            self._menu_closed_at = time.perf_counter()

    def _open_home(self, event: OpenHome) -> None:
        session = self._session
        if session is not None and getattr(session.emulator, "supports_pause", False) and self._alive(session):
            self._game_menu(session, event.source)
            return
        if self._session is not None:
            log.info("Выход из игры (%s)", event.source)
            self._stop_session()
        log.info("Главное меню (%s)", event.source)
        try:
            self._home_loop()
        finally:
            self._hide_menu()

    def _home_loop(self) -> None:
        while True:
            items = self.home_items()
            self.home_open = True  # пока открыт главный список, вставленный диск обновляет его на месте
            try:
                choice = self._menu("", [text for _code, text in items], **({"secret": True} if self._intros() else {}))
            finally:
                self.home_open = False
            if choice is None or choice < 0:
                return
            if choice == SECRET:
                self._on_event("code")
                if self._intros_menu():
                    return
                continue
            items = self.home_items()  # список мог обновиться, пока меню было открыто (вставили диск)
            if choice >= len(items):
                continue
            code = items[choice][0]
            if code == HOME_PLAY:
                self._on_launch_from_drive()
                return
            if code == HOME_BIOS:
                self._play(PS2_SYSTEM, PS2_SYSTEM.discs[0])
                return
            if code == HOME_BONUS:
                if self._bonus_menu():
                    return
                continue  # «назад» из бонуса — снова главное меню
            if code == HOME_SETTINGS:
                if self._settings_menu():
                    return
                continue
            if code == HOME_STATS:
                if self._stats_menu():
                    return
                continue
            if code == HOME_CONTROLS:
                if self._controls() == CANCELLED_MENU:
                    return
                continue
            if code == HOME_CLOSE and self._confirm("Закрыть меню?", CONFIRM_CLOSE) == "no":
                continue  # передумали — снова главное меню
            return

    def intro_rows(self) -> list[tuple[str, str]]:
        """Заставки для тайного списка: (имя, подпись) — обычная и по играм, в порядке библиотеки."""
        place = {game.id: i for i, game in enumerate(self._library.games)}
        rows = []
        for name in self._intros():
            collection = self._library.collection(name)
            game = collection.games[0] if collection else self._library.game(name.lower())
            rows.append((place[game.id] if game else len(place), name, (collection or game).title if game else name))
        return [("", INTRO_USUAL)] + [(name, title) for _place, name, title in sorted(rows)]

    def _intros_menu(self) -> bool:
        """Тайный список (код в главном меню, picker.SecretCode): посмотреть любую заставку.
        True — меню закрыли снаружи."""
        rows = self.intro_rows()
        choice = 0
        while True:
            self._extra_desc = {title: "Играет, если включить консоль с этим диском внутри" if name
                                else "Играет, если включить консоль без диска" for name, title in rows}
            try:
                choice = self._menu(INTROS_TITLE, [title for _name, title in rows], hints=INTROS_HINTS, start=choice,
                                    covers=[(name,) if name else () for name, _title in rows])
            finally:
                self._extra_desc = {}
            if choice is None:
                return False
            if choice < 0 or self._watch_intro(rows[choice][0]) == CANCELLED_MENU:
                return True

    def _stats_menu(self) -> bool:
        """«Статистика»: первым — «Снимки экрана» (✕ — сетка превью), потом «Награды», дальше время по играм,
        △ на игре — обнулить (с подтверждением). Тайный код — дух консоли. True — меню закрыли снаружи."""
        while True:
            rows = self._stats.items()
            shots = self._shot_count(None)
            # (id игры или None для «Всего», подпись, подсказка); первая строка — снимки экрана
            entries: list[tuple[str | None, str, str]] = [
                (SHOTS_TITLE, f"{SHOTS_TITLE}  · {shots}" if shots else SHOTS_TITLE,
                 f"{shots_note(shots)[3:].capitalize()} · ✕ — открыть, △ — удалить все" if shots else SHOTS_HELP)]
            if self._awards is not None:
                got, total = self._awards.count()
                entries.append((AWARDS_TITLE, f"{AWARDS_TITLE}  · {got} из {total}", AWARDS_HELP))
            first_game = len(entries)
            if rows:
                entries.append((None, f"Всего  · {duration(sum(v.get('seconds', 0) for _k, v in rows))}",
                                "Итоги в цифрах: время, запуски, любимая игра"))
            for game_id, entry in rows:
                game = self._library.game(game_id)
                title = game.title if game else entry.get("title") or game_id
                last = time.strftime("%d.%m в %H:%M", time.localtime(entry.get("last", 0))) if entry.get("last") else "—"
                launches = entry.get("launches", 0)
                entries.append((game_id, f"{title}  · {duration(entry.get('seconds', 0))}",
                                f"Запусков: {launches} · последний раз: {last}"))
            texts = [e[1] for e in entries]
            per_item = [HINTS_SHOTS if shots else HINTS_SHOTS_EMPTY]
            if self._awards is not None:
                per_item.append(HINTS_SHOTS_EMPTY if self._awards.blank else HINTS_AWARDS)
            games = {entry_id: self._library.game(entry_id) for entry_id, _entry in rows}
            covers = [None] * (first_game + 1) + [self._cover_of(games[entry_id]) if games[entry_id] else () for entry_id in games]
            if rows:
                per_item += [HINTS_TOTAL] + [HINTS_GAME] * len(rows)
            else:
                texts.append(STATS_EMPTY)
                per_item.append(HINTS_BACK)
            self._extra_desc = {e[1]: e[2] for e in entries}
            try:
                choice = self._menu(STATS_TITLE, texts, hints=STATS_SHOT_HINTS, triangle=True, cross=True,
                                    item_hints=per_item, covers=covers, **({"secret": True} if self._spirit else {}))
            finally:
                self._extra_desc = {}
            if choice is None:
                return False
            if choice < 0:
                return True
            if choice == SECRET:
                if self._spirit() == CANCELLED_MENU:
                    return True
                continue
            if choice < TRIANGLE:
                if choice == 0 and self._gallery() == CANCELLED_MENU:  # и пустая: там «Снимков пока нет»
                    return True
                if 0 < choice < first_game and self._awards_menu():
                    return True
                if choice == first_game and rows and self._totals() == CANCELLED_MENU:
                    return True
                continue  # ✕ на игре ничего не делает — обнуляет только △ (с подтверждением)
            if choice - TRIANGLE == 0:  # △ на «Снимках экрана» — удалить все снимки
                if not shots:
                    continue
                answer = self._confirm("Удалить все снимки?", CONFIRM_DELETE_SHOTS)
                if answer == "cancel":
                    return True
                if answer == "yes":
                    self._delete_shots()
                    log.info("Все снимки экрана удалены")
                continue
            if choice - TRIANGLE < first_game:  # △ на «Наградах» — собирать с начала
                if self._reset_awards() == "cancel":
                    return True
                continue
            if choice - TRIANGLE >= len(entries):
                continue  # △ на «Пока ничего не сыграно» — нечего обнулять
            game_id, text = entries[choice - TRIANGLE][:2]
            name = text.split("  · ")[0]
            question = "Обнулить всю статистику?" if game_id is None else f"Обнулить «{name}»?"
            answer = self._confirm(question, CONFIRM_RESET, covers[choice - TRIANGLE])
            if answer == "cancel":
                return True
            if answer == "yes":
                self._stats.reset(game_id)
                log.info("Статистика обнулена: %s", name)

    def _awards_menu(self) -> bool:
        """«Награды»: какие есть и за что, справа — медаль выбранной; △ — собирать с начала.
        True — меню закрыли снаружи."""
        start = 0
        while True:
            rows = self._awards.rows()
            hints = HINTS_BACK if self._awards.blank else HINTS_AWARDS_LIST
            choice = self._menu(AWARDS_TITLE, [medals.label(award, when) for award, when in rows], hints=hints,
                                item_hints=[hints] * len(rows), covers=[()] * len(rows), triangle=True, start=start,
                                medals=[(award, when is not None) for award, when in rows],
                                notes=[medals.note(award, when) for award, when in rows])
            if choice is None or choice < TRIANGLE:
                return choice is not None and choice < 0
            answer = self._reset_awards()
            if answer == "cancel":
                return True
            start = 0 if answer == "yes" else choice - TRIANGLE  # передумали — рамка там же, где была

    def _reset_awards(self) -> str:
        """Спросить и начать собирать награды заново. Ответ — как у _confirm."""
        answer = self._confirm("Сбросить награды?", CONFIRM_AWARDS, ())  # не про игру: коробки рядом нет
        if answer == "yes":
            self._awards.reset(self._stats.items(), self._shot_count(None))
            log.info("Награды сброшены")
        return answer

    def _confirm(self, title: str, yes: str, cover: tuple[str, ...] | None = None) -> str:
        """Подтверждение: «Нет» стоит первым — случайное ✕ ничего не сделает. cover — вопрос про эту игру.
        "yes" / "no" (○ или «Нет») / "cancel" (меню закрыли снаружи — RESET)."""
        choice = self._menu(title, [CONFIRM_NO, yes], **({} if cover is None else {"covers": [cover, cover]}))
        if choice is not None and choice < 0:
            return "cancel"
        return "yes" if choice == 1 else "no"

    def _settings_menu(self) -> bool:
        """Раздел «Настройки»: ←/→ меняют значение, сразу сохраняется. True — меню закрыли снаружи."""
        store = self._settings
        hidden = self._settings_hidden()
        about = len(prefs_menu.offered(hidden))  # последний пункт — «Об этой консоли», у него нет значения

        def items() -> list[str]:
            return prefs_menu.menu_items(store.settings, hidden) + [ABOUT_TITLE]

        def adjust(index: int, direction: int) -> list[str] | None:
            if index >= about:
                return None
            prefs_menu.step(store.settings, index, direction, hidden)
            store.save()
            self._on_settings_changed(store.settings)
            return items()

        while True:
            choice = self._menu("Настройки", items(), adjust=adjust)
            if choice == about:
                if self._about() == CANCELLED_MENU:
                    return True
                continue  # из «Об этой консоли» — обратно в настройки
            return choice is not None and choice < 0

    def _bonus_menu(self, title: str = "Бонус", entries: list | None = None) -> bool:
        """Раздел «Бонус» (и папки внутри него). True — меню больше не нужно (игра запущена или меню
        закрыли), False — «назад» на уровень выше."""
        secret = {"secret": True} if entries is None and self._mini_games is not None else {}  # тайный код — мини-игры
        entries = list(self._library.bonus if entries is None else entries)
        while True:
            covers = [self._cover_of(e) if isinstance(e, Game) and e.platform != "doc" else None for e in entries]
            self._extra_desc = {e.title: e.note for e in entries if isinstance(e, Game) and e.note}
            try:
                pick = self._menu(title, [e.title for e in entries] or [BONUS_EMPTY], covers=covers, **secret)
            finally:
                self._extra_desc = {}
            if pick == SECRET:
                if self._games_menu():
                    return True
                continue
            if pick is None or not entries:
                return pick is not None and pick < 0
            if pick < 0:
                return True
            entry = entries[pick]
            if isinstance(entry, BonusFolder):
                if self._bonus_menu(entry.title, list(entry.games)):
                    return True
                continue  # «назад» из папки — снова этот список
            if entry.platform == "doc":
                result = self._read(entry)
                if result is not None and result < 0:
                    return True
                continue  # дочитал или «назад» — снова список
            disc = self._pick_disc(entry)
            if disc is None:
                continue  # «назад» из выбора диска — снова список
            if disc is not False:
                self._play(entry, disc)
            return True

    def _games_menu(self) -> bool:
        """Тайный список мини-игр (код в «Бонусе»); справа — медаль, которую даёт игра. True — меню закрыли снаружи."""
        choice = 0
        while True:
            titles, notes, prizes, runs = zip(*self._mini_games())
            choice = self._menu(GAMES_TITLE, list(titles), hints=GAMES_HINTS, start=choice, covers=[()] * len(titles),
                                medals=list(prizes), notes=list(notes))
            if choice is None:
                return False
            if choice < 0 or runs[choice]() == CANCELLED_MENU:
                return True

    def _pick_disc(self, game: Game) -> Disc | None | bool:
        """Игра из «Бонуса» на нескольких дисках: спросить, какой запустить.
        None — «назад», False — меню закрыли совсем."""
        if not game.multi_disc:
            return game.discs[0]
        choice = self._menu(game.title, [d.title or f"Диск {d.number}" for d in game.discs],
                            covers=[self._cover_of(game, d) for d in game.discs])
        if choice is None:
            return None
        if choice < 0:
            return False
        return game.discs[choice]

    def _on_game_exited(self, event: GameExited) -> None:
        session = self._session
        if session is not None and session.id == event.session_id:
            poll = getattr(session.process, "poll", None)
            code = poll() if poll is not None else None
            log.info("Игра закрыта: %s (код %s)", session.game.title, code)
            self._set_session(None)
            self._remember_snapshot(session, time.time() - 30)
            self._on_game_closed()
            launched_id, at = self._launched
            lines = trouble.closed_at_once(code, time.monotonic() - at) if session.id == launched_id else []
            if lines:
                log.error("%s: %s", session.game.title, lines[0])
                self.notify("Не удалось запустить игру", lines[0], "error")
                time.sleep(SPLASH_GONE)
                self._trouble_page(trouble.TITLE, lines)

    @staticmethod
    def _alive(session: Session) -> bool:
        poll = getattr(session.process, "poll", None)
        return poll is None or poll() is None

    def game_menu_items(self, session: Session) -> list[tuple[str, str]]:
        items = [(GAME_RESUME, f"Продолжить: {session.game.title}")]
        if self._controls is not None:
            items.append((HOME_CONTROLS, CONTROLS_TITLE))
        if self._settings is not None:
            items.append((HOME_SETTINGS, "Настройки"))
        items.append((GAME_EXIT, "Выйти из игры"))  # внизу: дальше всего от «Продолжить»
        return items

    def _game_menu(self, session: Session, source: str) -> None:
        """RESET во время игры PS1/PS2: пауза и меню поверх игры, как кнопка PS на PS5.
        Игра закрывается только через «Выйти из игры» или другим диском; случайный RESET — обратно в игру."""
        log.info("Пауза и меню поверх игры (%s)", source)
        paused = session.emulator.toggle_pause(session.process)
        if self._stats is not None:
            self._stats.pause()  # пока открыто меню, время игры не идёт
        leave = True
        try:
            while True:
                items = self.game_menu_items(session)
                choice = self._menu(session.game.title, [text for _code, text in items])
                code = items[choice][0] if choice is not None and choice >= 0 else GAME_RESUME
                if code == HOME_SETTINGS:
                    if self._settings_menu():
                        break  # меню закрыли (RESET) — обратно в игру
                    continue
                if code == HOME_CONTROLS:
                    if self._controls() == CANCELLED_MENU:
                        break
                    continue
                if code == GAME_EXIT:
                    answer = self._confirm("Выйти из игры?", CONFIRM_EXIT)
                    if answer == "no":
                        continue
                    if answer == "cancel":
                        break  # RESET на вопросе — обратно в игру
                    leave = False
                    log.info("Выход из игры (меню)")
                    self._stop_session()
                    self._home_loop()
                    return
                break
        finally:
            if leave:
                self._leave_menu()
                self._wait_release()
                if paused and self._session is session and self._alive(session):
                    session.emulator.toggle_pause(session.process)
                if self._stats is not None and self._session is session:
                    self._stats.resume()
            else:
                self._hide_menu()

    def _on_launch_from_drive(self, quiet: bool = False) -> None:
        if quiet:
            if self._session is not None:
                log.info("После перезапуска: игра уже идёт, диск из привода не запускаю")
                return
            if not any(self._library.collection(label) for _d, label in self._discs_in_drives()) \
                    and self.known_disc() is None:
                return
            log.info("После перезапуска: запускаю диск, который лежит в приводе")
        for _drive, label in self._discs_in_drives():
            if self._library.collection(label):
                self._play_collection(label)
                return
        found = self.known_disc()
        if found is None:
            self.notify("Shadow Moses", "В приводе нет диска консоли", "warning")
            return
        _drive, game, disc = found
        self._play(game, disc)

    def next_ports(self, current: Ports, home: Ports = NORMAL_PORTS) -> Ports:
        """Куда переставить геймпады: обычный порядок (home) ↔ «геймпад во 2-м порту»."""
        if current != home:
            return home
        pads = sorted(self._pads()) or [0]
        if len(pads) == 1:
            return (None, pads[0])  # один геймпад: порт 1 пустой, геймпад во 2-м
        return (home[1], home[0])  # два геймпада меняются местами

    def _on_swap_ports(self, event: SwapPorts) -> None:
        session = self._session
        if session is None:
            return
        emulator = session.emulator
        if not emulator.supports_port_swap:
            log.info("Перестановка геймпада (%s): в %s не поддерживается", event.source, emulator.name)
            return
        ports = self.next_ports(session.ports, session.home)
        log.info("Переставляю геймпад (%s): порты %s -> %s", event.source, session.ports, ports)
        port = 2 if ports != session.home else 1
        note = f"Геймпад в порту {port}"
        emulator.show_splash(session.game.title, note)  # закрываем экран, пока эмулятор перезапускается
        started = time.time()
        self._stop_session()  # эмулятор при закрытии запоминает момент игры
        state = emulator.resume_state(since=started)
        if state is None:
            log.warning("Эмулятор не сохранил момент игры — игра начнётся заново")
        try:
            process = emulator.launch(session.game, session.disc, ports=ports, state=state, note=note)
        except (LaunchError, OSError) as e:
            log.error("Не удалось перезапустить %s: %s", session.game.title, e)
            self.notify("Не удалось перезапустить игру", str(e), "error")
            return
        self._set_session(Session(
            next(self._ids), session.game, session.disc, session.disc, emulator, process, ports, session.home
        ))
        self._watch_process(self._session)
        self._on_game_started(self._session)
        self.notify(session.game.title, note, "info")
        self._on_event("swap")

    # --- запуск и остановка --------------------------------------------------

    def _play(self, game: Game, disc: Disc) -> None:
        session = self._session
        if session is not None and session.game.id == game.id:
            if disc.number == session.disc.number:
                log.info("%s уже запущена", game.title)
                return
            if session.emulator.supports_disc_change and session.emulator.change_disc(
                session.process, game, session.boot_disc, session.disc, disc
            ):
                session.disc = disc
                self._set_session(session)
                self.notify(game.title, f"Диск {disc.number}", "info")
                self._on_event("disc2")
                return
            log.warning("Сменить диск на ходу не вышло — перезапускаю игру с диска %d", disc.number)

        asked = self._snapshots is not None and self._snapshots.get(game.id) is not None
        try:
            self._launch(game, disc)
        finally:
            if asked:
                self._hide_menu()  # меню «Продолжить с места» сменилось заставкой загрузки (или запуск не удался)

    def _launch(self, game: Game, disc: Disc) -> None:
        state = None
        snapshot = self._ask_snapshot(game)
        if snapshot is False:
            return  # передумали запускать
        if snapshot is not None:
            state = Path(snapshot["state"])
            disc = next((d for d in game.discs if d.number == snapshot.get("disc")), disc)

        if self._session is not None:
            self._stop_session()

        emulator = self._emulators.for_game(game)
        home = self._home_ports() if game.platform != "pc" else NORMAL_PORTS
        try:
            process = emulator.launch(game, disc, ports=home, state=state,
                                      **({"note": "Продолжаем с места"} if state else {}))
        except (LaunchError, OSError) as e:
            log.error("Не удалось запустить %s: %s", game.title, e)
            self.notify("Не удалось запустить игру", str(e), "error")
            self._trouble_page(trouble.TITLE, trouble.not_started(e))
            return

        title = f"{game.title} — диск {disc.number}" if game.multi_disc else game.title
        self.notify(title, "Загрузка…", "info")
        if process is None:
            return  # ПК-игру запустил Steam/ярлык — следить за ней не можем
        self._set_session(Session(next(self._ids), game, disc, disc, emulator, process, home, home))
        self._launched = (self._session.id, time.monotonic())
        self._watch_process(self._session)
        self._on_game_started(self._session)

    def _ask_snapshot(self, game: Game):
        """Есть сохранённый момент игры — спросить, продолжить ли с него.
        dict — продолжить, None — начать заново (или снимка нет), False — передумали."""
        if self._snapshots is None or not getattr(self._emulators.for_game(game), "supports_snapshot", False):
            return None
        snapshot = self._snapshots.get(game.id)
        if snapshot is None:
            return None
        cover = self._cover_of(game, next((d for d in game.discs if d.number == snapshot.get("disc")), None))
        choice = self._menu(game.title, [snapshot_label(snapshot["time"]), "Начать заново"], covers=[cover, cover])
        if choice is None or choice < 0:
            return False
        return snapshot if choice == 0 else None

    def _remember_snapshot(self, session: Session, since: float) -> None:
        emulator = session.emulator
        if self._snapshots is None or not getattr(emulator, "supports_snapshot", False):
            return
        if not any(d.image for d in session.game.discs):
            return  # системное меню PS2 — не игра
        state = emulator.resume_state(since=since)
        if state is not None:
            log.info("Момент игры сохранён: %s", state)
            self._snapshots.put(session.game.id, state, session.disc.number)

    def _stop_session(self) -> None:
        session = self._session
        if session is None:
            return
        log.info("Закрываю %s", session.game.title)
        started = time.time()
        try:
            if session.game.force_close:
                session.emulator.stop(session.process, force=True)
            else:
                session.emulator.stop(session.process)
        finally:
            self._set_session(None)
        self._remember_snapshot(session, started)

    def _set_session(self, session: Session | None) -> None:
        """Запомнить текущую игру — в памяти и в файле (на случай перезапуска программы)."""
        self._session = session
        self._count_time(session)
        if self._store is None:
            return
        if session is None:
            self._store.clear()
        else:
            self._store.save(session)

    def _count_time(self, session: Session | None) -> None:
        """Статистика: новая игра — начать отсчёт, игры нет — остановить."""
        if self._stats is None:
            return
        if session is None:
            if self._stat_session is not None:
                self._stats.stop()
                self._stat_session = None
            return
        if session.id == self._stat_session or session.game.id == PS2_SYSTEM.id:
            return
        self._stats.start(session.game.id, session.game.title, launch=not self._adopting)
        self._stat_session = session.id

    def _start_exit_waiter(self, session: Session) -> None:
        def wait() -> None:
            try:
                session.process.wait()
            finally:
                self.post(GameExited(session.id))

        threading.Thread(target=wait, name=f"wait-{session.game.id}", daemon=True).start()
