"""Логика «консоли»: что делать, когда вставили диск, попросили выйти из игры и т. д.

Все события складываются в одну очередь и обрабатываются строго по одному,
поэтому два диска или две команды никогда не «перебьют» друг друга.
"""

from __future__ import annotations

import itertools
import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable

from .emulators import NORMAL_PORTS, Emulator, LaunchError, Ports
from .library import Disc, Game, Library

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
    """Запустить диск, который уже лежит в приводе (пункт меню / двойной щелчок по значку)."""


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


Notify = Callable[[str, str, str], None]  # (заголовок, текст, уровень: info / warning / error)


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
    ):
        self._library = library
        self._emulators = emulators
        self._discs_in_drives = discs_in_drives
        self.notify: Notify = notify or (lambda title, text, level="info": None)
        self._watch_process = watch_process or self._start_exit_waiter
        self._pads = pads  # номера подключённых геймпадов (XInput)
        self._choose = choose  # меню выбора игры для дисков-сборников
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
            self._on_launch_from_drive()
        elif isinstance(event, SwapPorts):
            self._on_swap_ports(event)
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
        choice = self._choose(collection.title, [g.title for g in collection.games])
        if choice is None:
            return
        game = collection.games[choice]
        self._play(game, game.discs[0])

    def _on_exit_requested(self, event: ExitRequested) -> None:
        if self._session is None:
            return
        log.info("Выход из игры (%s)", event.source)
        self._stop_session()

    def _on_game_exited(self, event: GameExited) -> None:
        session = self._session
        if session is not None and session.id == event.session_id:
            log.info("Игра закрыта: %s", session.game.title)
            self._session = None

    def _on_launch_from_drive(self) -> None:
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

    def next_ports(self, current: Ports) -> Ports:
        """Куда переставить геймпады: обычный порядок ↔ «геймпад во 2-м порту»."""
        if current != NORMAL_PORTS:
            return NORMAL_PORTS
        pads = sorted(self._pads()) or [0]
        if len(pads) == 1:
            return (None, pads[0])  # один геймпад: порт 1 пустой, геймпад во 2-м
        return (pads[1], pads[0])  # два геймпада меняются местами

    def _on_swap_ports(self, event: SwapPorts) -> None:
        session = self._session
        if session is None:
            return
        emulator = session.emulator
        if not emulator.supports_port_swap:
            log.info("Перестановка геймпада (%s): в %s не поддерживается", event.source, emulator.name)
            return
        ports = self.next_ports(session.ports)
        log.info("Переставляю геймпад (%s): порты %s -> %s", event.source, session.ports, ports)
        port = 2 if ports != NORMAL_PORTS else 1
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
        self._session = Session(
            next(self._ids), session.game, session.disc, session.disc, emulator, process, ports
        )
        self._watch_process(self._session)
        self.notify(session.game.title, note, "info")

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
                self.notify(game.title, f"Диск {disc.number}", "info")
                return
            log.warning("Сменить диск на ходу не вышло — перезапускаю игру с диска %d", disc.number)

        if self._session is not None:
            self._stop_session()

        emulator = self._emulators.for_game(game)
        try:
            process = emulator.launch(game, disc)
        except (LaunchError, OSError) as e:
            log.error("Не удалось запустить %s: %s", game.title, e)
            self.notify("Не удалось запустить игру", str(e), "error")
            return

        title = f"{game.title} — диск {disc.number}" if game.multi_disc else game.title
        self.notify(title, "Загрузка…", "info")
        if process is None:
            return  # ПК-игру запустил Steam/ярлык — следить за ней не можем
        self._session = Session(next(self._ids), game, disc, disc, emulator, process)
        self._watch_process(self._session)

    def _stop_session(self) -> None:
        session = self._session
        if session is None:
            return
        log.info("Закрываю %s", session.game.title)
        try:
            session.emulator.stop(session.process)
        finally:
            self._session = None

    def _start_exit_waiter(self, session: Session) -> None:
        def wait() -> None:
            try:
                session.process.wait()
            finally:
                self.post(GameExited(session.id))

        threading.Thread(target=wait, name=f"wait-{session.game.id}", daemon=True).start()
