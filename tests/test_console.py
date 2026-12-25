import tempfile
import json
import unittest
from pathlib import Path

from shadowmoses.console import (
    Console, DiscInserted, DiscRemoved, ExitRequested, GameExited, LaunchFromDrive, Session, SessionStore, SwapPorts,
)
from shadowmoses.emulators import LaunchError
from shadowmoses.library import Library

LIBRARY = Library.from_dict({"games": [
    {"id": "mgs1", "title": "Metal Gear Solid", "platform": "ps1",
     "discs": [{"label": "MGS1_DISC1", "image": "d1.cue"}, {"label": "MGS1_DISC2", "image": "d2.cue"}]},
    {"id": "mgs2", "title": "Metal Gear Solid 2", "platform": "ps2", "discs": [{"label": "MGS2", "image": "mgs2.iso"}]},
    {"id": "tekken5", "title": "Tekken 5", "platform": "ps2", "discs": [{"label": "TEKKEN5", "image": "t5.iso"}]},
    {"id": "mgs4", "title": "MGS4", "platform": "pc", "command": "steam://x", "discs": [{"label": "MGS4"}]},
]}, Path("X:/"))


class FakeProcess:
    pid = 1

    def __init__(self):
        self.returncode = None

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


class FakeEmulator:
    name = "Fake"

    def __init__(self, supports_disc_change=False, untracked=False):
        self.supports_disc_change = supports_disc_change
        self.supports_port_swap = supports_disc_change  # как у DuckStation
        self.untracked = untracked
        self.state = "resume.sav"
        self.launch_args = []
        self.splashes = []
        self.change_ok = True
        self.fail_with = None
        self.launched = []
        self.stopped = []
        self.changes = []

    def show_splash(self, title, note=""):
        self.splashes.append((title, note))

    def launch(self, game, disc, ports=(0, 1), state=None, note=""):
        if self.fail_with:
            raise self.fail_with
        self.launched.append((game.id, disc.number))
        self.launch_args.append((ports, state))
        return None if self.untracked else FakeProcess()

    def stop(self, process):
        self.stopped.append(process)
        process.returncode = 0

    def resume_state(self, since):
        return self.state

    def change_disc(self, process, game, boot, current, target):
        self.changes.append((boot.number, current.number, target.number))
        return self.change_ok


class FakeEmulators:
    def __init__(self):
        self.by_platform = {"ps1": FakeEmulator(True), "ps2": FakeEmulator(), "pc": FakeEmulator(untracked=True)}

    def for_game(self, game):
        return self.by_platform[game.platform]


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.emulators = FakeEmulators()
        self.ps1 = self.emulators.by_platform["ps1"]
        self.ps2 = self.emulators.by_platform["ps2"]
        self.notes = []
        self.watched = []
        self.discs = []
        self.pads = [0]
        self.console = Console(
            LIBRARY, self.emulators,
            discs_in_drives=lambda: self.discs,
            notify=lambda title, text, level="info": self.notes.append((title, text, level)),
            watch_process=self.watched.append,
            pads=lambda: self.pads,
        )

    def insert(self, label, drive="E:"):
        self.console.handle(DiscInserted(drive, label))

    def test_known_disc_starts_game(self):
        self.insert("MGS2")
        self.assertEqual(self.ps2.launched, [("mgs2", 1)])
        self.assertEqual(self.console.session.game.id, "mgs2")
        self.assertEqual(len(self.watched), 1)
        self.assertEqual(self.notes[-1][0], "Metal Gear Solid 2")

    def test_label_is_case_insensitive(self):
        self.insert("mgs2")
        self.assertEqual(self.ps2.launched, [("mgs2", 1)])

    def test_unknown_disc_is_ignored(self):
        self.insert("WINDOWS_10")
        self.assertIsNone(self.console.session)
        self.assertEqual(self.notes, [])

    def test_same_disc_again_does_not_restart(self):
        self.insert("MGS2")
        self.insert("MGS2", drive="F:")
        self.assertEqual(self.ps2.launched, [("mgs2", 1)])
        self.assertEqual(self.ps2.stopped, [])

    def test_other_game_closes_current_first(self):
        self.insert("MGS2")
        first = self.console.session.process
        self.insert("TEKKEN5")
        self.assertEqual(self.ps2.stopped, [first])
        self.assertEqual(self.ps2.launched, [("mgs2", 1), ("tekken5", 1)])
        self.assertEqual(self.console.session.game.id, "tekken5")

    def test_second_disc_is_swapped_without_restart(self):
        self.insert("MGS1_DISC1")
        self.insert("MGS1_DISC2")
        self.assertEqual(self.ps1.launched, [("mgs1", 1)])
        self.assertEqual(self.ps1.changes, [(1, 1, 2)])
        self.assertEqual(self.console.session.disc.number, 2)
        self.insert("MGS1_DISC1")
        self.assertEqual(self.ps1.changes, [(1, 1, 2), (1, 2, 1)])

    def test_failed_disc_swap_restarts_from_new_disc(self):
        self.insert("MGS1_DISC1")
        self.ps1.change_ok = False
        self.insert("MGS1_DISC2")
        self.assertEqual(len(self.ps1.stopped), 1)
        self.assertEqual(self.ps1.launched, [("mgs1", 1), ("mgs1", 2)])
        self.assertEqual(self.console.session.boot_disc.number, 2)

    def test_exit_request_closes_game(self):
        self.insert("MGS2")
        process = self.console.session.process
        self.console.handle(ExitRequested("test"))
        self.assertEqual(self.ps2.stopped, [process])
        self.assertIsNone(self.console.session)

    def test_exit_request_without_game_does_nothing(self):
        self.console.handle(ExitRequested("test"))
        self.assertEqual(self.ps2.stopped, [])

    def test_only_current_game_exit_clears_session(self):
        self.insert("MGS2")
        old_id = self.console.session.id
        self.insert("TEKKEN5")
        self.console.handle(GameExited(old_id))  # запоздалое сообщение о старой игре
        self.assertEqual(self.console.session.game.id, "tekken5")
        self.console.handle(GameExited(self.console.session.id))
        self.assertIsNone(self.console.session)

    def test_removing_disc_keeps_game_running(self):
        self.insert("MGS2")
        self.console.handle(DiscRemoved("E:", "MGS2"))
        self.assertEqual(self.console.session.game.id, "mgs2")

    def test_launch_error_is_reported(self):
        self.ps2.fail_with = LaunchError("Не найден образ игры")
        self.insert("MGS2")
        self.assertIsNone(self.console.session)
        self.assertEqual(self.notes[-1][2], "error")

    def test_pc_game_is_not_tracked(self):
        self.insert("MGS4")
        self.assertEqual(self.emulators.by_platform["pc"].launched, [("mgs4", 1)])
        self.assertIsNone(self.console.session)

    def test_launch_from_drive(self):
        self.discs = [("D:", "SOME_DVD"), ("E:", "TEKKEN5")]
        self.console.handle(LaunchFromDrive())
        self.assertEqual(self.ps2.launched, [("tekken5", 1)])

    def test_launch_from_drive_without_disc_warns(self):
        self.console.handle(LaunchFromDrive())
        self.assertEqual(self.notes[-1][2], "warning")


class SwapPortsTests(ConsoleTests.__base__):
    """Трюк с Психо Мантисом: геймпад переставляют во 2-й порт посреди игры."""

    setUp = ConsoleTests.setUp

    def test_single_pad_moves_to_port_two_and_back(self):
        self.console.handle(DiscInserted("E:", "MGS1_DISC1"))
        first = self.console.session
        self.console.handle(SwapPorts("тест"))
        self.assertEqual(self.ps1.stopped, [first.process])
        self.assertEqual(self.ps1.launched, [("mgs1", 1), ("mgs1", 1)])
        self.assertEqual(self.ps1.launch_args[-1], ((None, 0), "resume.sav"))
        self.assertEqual(self.console.session.ports, (None, 0))
        self.assertNotEqual(self.console.session.id, first.id)
        self.assertEqual(self.notes[-1][1], "Геймпад в порту 2")
        self.assertEqual(self.ps1.splashes, [("Metal Gear Solid", "Геймпад в порту 2")])
        self.console.handle(GameExited(first.id))  # старый процесс закрылся — игра продолжается
        self.assertIsNotNone(self.console.session)
        self.console.handle(SwapPorts("тест"))
        self.assertEqual(self.ps1.launch_args[-1][0], (0, 1))
        self.assertEqual(self.notes[-1][1], "Геймпад в порту 1")

    def test_two_pads_trade_places(self):
        self.pads = [0, 1]
        self.console.handle(DiscInserted("E:", "MGS1_DISC1"))
        self.console.handle(SwapPorts("тест"))
        self.assertEqual(self.console.session.ports, (1, 0))

    def test_restart_continues_from_current_disc(self):
        self.console.handle(DiscInserted("E:", "MGS1_DISC1"))
        self.console.handle(DiscInserted("E:", "MGS1_DISC2"))
        self.console.handle(SwapPorts("тест"))
        self.assertEqual(self.ps1.launched[-1], ("mgs1", 2))
        self.assertEqual(self.console.session.boot_disc.number, 2)

    def test_without_saved_moment_game_starts_over(self):
        self.ps1.state = None
        self.console.handle(DiscInserted("E:", "MGS1_DISC1"))
        self.console.handle(SwapPorts("тест"))
        self.assertEqual(self.ps1.launch_args[-1], ((None, 0), None))

    def test_ps2_games_are_left_alone(self):
        self.console.handle(DiscInserted("E:", "MGS2"))
        self.console.handle(SwapPorts("тест"))
        self.assertEqual(self.ps2.launched, [("mgs2", 1)])
        self.assertEqual(self.ps2.stopped, [])

    def test_nothing_running(self):
        self.console.handle(SwapPorts("тест"))
        self.assertEqual(self.ps1.launched, [])


class HomePortsTests(ConsoleTests.__base__):
    """Гнёзда на корпусе: правое гнездо — игрок 2, даже если его геймпад подключили первым."""

    def setUp(self):
        ConsoleTests.setUp(self)
        self.pads = [0, 1]
        self.console = Console(
            LIBRARY, self.emulators,
            watch_process=self.watched.append,
            pads=lambda: self.pads,
            home_ports=lambda: (1, 0),
        )

    def test_game_starts_with_ports_from_sockets(self):
        self.console.handle(DiscInserted("E:", "MGS2"))
        self.assertEqual(self.ps2.launch_args, [((1, 0), None)])
        self.assertEqual((self.console.session.ports, self.console.session.home), ((1, 0), (1, 0)))

    def test_swap_trades_places_and_returns_home(self):
        self.console.handle(DiscInserted("E:", "MGS1_DISC1"))
        self.console.handle(SwapPorts("тест"))
        self.assertEqual(self.console.session.ports, (0, 1))
        self.console.handle(SwapPorts("тест"))
        self.assertEqual(self.console.session.ports, (1, 0))

    def test_pc_games_ignore_sockets(self):
        self.console.handle(DiscInserted("E:", "MGS4"))
        self.assertEqual(self.emulators.by_platform["pc"].launch_args, [((0, 1), None)])



class MemoryStore:
    """SessionStore без файла: просто запоминает, что сохранили."""

    def __init__(self):
        self.saved = []
        self.cleared = 0

    def save(self, session):
        self.saved.append((session.game.id, session.disc.number))

    def clear(self):
        self.cleared += 1


class RestartTests(ConsoleTests.__base__):
    """Программу перезапустили: игра осталась от прошлой копии, диск лежит в приводе."""

    def setUp(self):
        ConsoleTests.setUp(self)
        self.store = MemoryStore()
        self.console = Console(
            LIBRARY, self.emulators,
            discs_in_drives=lambda: self.discs,
            notify=lambda title, text, level="info": self.notes.append((title, text, level)),
            watch_process=self.watched.append,
            store=self.store,
        )

    def record(self, **changes):
        return {"pid": 42, "started": 7, "game": "mgs1", "boot_disc": 1, "disc": 2, "ports": [None, 0], **changes}

    def test_running_game_is_adopted(self):
        attached = []
        process = FakeProcess()
        ok = self.console.adopt(self.record(), lambda pid, started: attached.append((pid, started)) or process)
        self.assertTrue(ok)
        self.assertEqual(attached, [(42, 7)])
        session = self.console.session
        self.assertIs(session.process, process)
        self.assertIs(session.emulator, self.ps1)
        self.assertEqual((session.boot_disc.number, session.disc.number, session.ports), (1, 2, (None, 0)))
        self.assertEqual(self.watched, [session])
        self.assertEqual(self.ps1.launched, [])

    def test_adopted_game_can_be_closed(self):
        self.console.adopt(self.record(), lambda pid, started: FakeProcess())
        process = self.console.session.process
        self.console.handle(ExitRequested("кнопка RESET"))
        self.assertEqual(self.ps1.stopped, [process])
        self.assertIsNone(self.console.session)

    def test_finished_game_is_forgotten(self):
        self.assertFalse(self.console.adopt(self.record(), lambda pid, started: None))
        self.assertIsNone(self.console.session)
        self.assertEqual(self.store.cleared, 1)

    def test_unknown_game_is_forgotten(self):
        self.assertFalse(self.console.adopt(self.record(game="deleted"), lambda pid, started: FakeProcess()))
        self.assertEqual(self.store.cleared, 1)

    def test_store_follows_the_session(self):
        self.console.handle(DiscInserted("E:", "MGS1_DISC1"))
        self.console.handle(DiscInserted("E:", "MGS1_DISC2"))
        self.assertEqual(self.store.saved, [("mgs1", 1), ("mgs1", 2)])
        self.console.handle(GameExited(self.console.session.id))
        self.assertEqual(self.store.cleared, 1)
        self.console.handle(DiscInserted("E:", "MGS2"))
        self.console.handle(ExitRequested("меню"))
        self.assertEqual(self.store.cleared, 2)

    def test_resume_launches_disc_from_drive(self):
        self.discs = [("E:", "TEKKEN5")]
        self.console.handle(LaunchFromDrive(quiet=True))
        self.assertEqual(self.ps2.launched, [("tekken5", 1)])

    def test_resume_without_disc_is_silent(self):
        self.console.handle(LaunchFromDrive(quiet=True))
        self.assertEqual(self.notes, [])

    def test_resume_does_not_start_second_copy(self):
        self.discs = [("E:", "MGS1_DISC2")]
        self.console.adopt(self.record(), lambda pid, started: FakeProcess())
        self.console.handle(LaunchFromDrive(quiet=True))
        self.assertEqual(self.ps1.launched, [])
        self.assertEqual(self.ps1.changes, [])


class SessionStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "runtime" / "session.json"
        self.store = SessionStore(self.path, started=lambda pid: 1234 if pid == 1 else None)

    def session(self, pid=1):
        process = FakeProcess()
        process.pid = pid
        game = LIBRARY.game("mgs1")
        return Session(5, game, game.discs[0], game.discs[1], FakeEmulator(), process, (None, 0))

    def test_round_trip(self):
        self.store.save(self.session())
        self.assertEqual(self.store.load(), {
            "pid": 1, "started": 1234, "game": "mgs1", "boot_disc": 1, "disc": 2, "ports": [None, 0], "home": [0, 1],
        })
        self.store.clear()
        self.assertIsNone(self.store.load())
        self.store.clear()  # второй раз — без ошибки

    def test_process_already_gone_is_not_saved(self):
        self.store.save(self.session(pid=99))
        self.assertFalse(self.path.exists())

    def test_broken_file_is_ignored(self):
        self.path.parent.mkdir(parents=True)
        for text in ("{not json", '{"pid": "1"}', "[]"):
            self.path.write_text(text, encoding="utf-8")
            with self.assertLogs("shadowmoses.console", "WARNING"):
                self.assertIsNone(self.store.load())


class SnapshotDriveLetterTests(unittest.TestCase):
    """SSD на другом компьютере получает другую букву — сохранённый момент должен найтись."""

    def setUp(self):
        from shadowmoses.console import SnapshotStore
        self.store_class = SnapshotStore
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.old, self.new = Path(self._tmp.name) / "old", Path(self._tmp.name) / "new"
        for root in (self.old, self.new):
            (root / "sstates").mkdir(parents=True)
            (root / "sstates" / "game.p2s").write_bytes(b"x")

    def test_saved_on_one_root_found_on_another(self):
        self.store_class(self.old / "s.json", self.old).put("g", self.old / "sstates" / "game.p2s", 2)
        (self.new / "s.json").write_bytes((self.old / "s.json").read_bytes())
        item = self.store_class(self.new / "s.json", self.new).get("g")
        self.assertEqual((Path(item["state"]), item["disc"]), (self.new / "sstates" / "game.p2s", 2))

    def test_old_record_with_drive_letter(self):
        (self.new / "s.json").write_text(json.dumps({"g": {"state": "Q:\\sstates\\game.p2s", "disc": 1, "time": 0}}),
                                         encoding="utf-8")
        item = self.store_class(self.new / "s.json", self.new).get("g")
        self.assertEqual(Path(item["state"]), self.new / "sstates" / "game.p2s")


if __name__ == "__main__":
    unittest.main()


class GameMenuTests(unittest.TestCase):
    """RESET во время игры PS1/PS2: пауза и меню поверх игры."""

    def make(self, answers):
        from shadowmoses.console import OpenHome
        self.OpenHome = OpenHome
        self.emulators = FakeEmulators()
        self.ps2 = self.emulators.by_platform["ps2"]
        self.ps2.supports_pause = True
        self.ps2.pauses = []
        self.ps2.toggle_pause = lambda process: self.ps2.pauses.append(process) or True
        self.asked, self.log = [], []
        answers = iter(answers)

        def menu(title, items, adjust=None, **_boxes):
            self.asked.append((title, items))
            return next(answers)

        self.console = Console(LIBRARY, self.emulators, watch_process=lambda s: None, menu=menu,
                               hide_menu=lambda: self.log.append("hide"),
                               leave_menu=lambda: self.log.append("leave"),
                               wait_release=lambda: self.log.append("release"),
                               on_game_closed=lambda: self.log.append("closed"))
        self.console.handle(DiscInserted("E:", "MGS2"))
        return self.console.session

    def test_resume_unpauses_and_keeps_game(self):
        session = self.make([0])
        self.console.handle(self.OpenHome("RESET"))
        self.assertEqual(self.asked[0], ("Metal Gear Solid 2", ["Продолжить: Metal Gear Solid 2", "Выйти из игры"]))
        self.assertEqual(len(self.ps2.pauses), 2)        # пауза и снова игра
        self.assertIs(self.console.session, session)
        self.assertEqual(self.log, ["leave", "release"])  # музыка не останавливается, ✕ не доходит до игры
        self.assertEqual(self.ps2.stopped, [])

    def test_accidental_reset_or_back_returns_to_game(self):
        from shadowmoses.picker import CANCELLED
        for answer in (CANCELLED, None):
            session = self.make([answer])
            self.console.handle(self.OpenHome("RESET"))
            self.assertIs(self.console.session, session)
            self.assertEqual(self.ps2.stopped, [])

    def test_exit_closes_game_and_opens_home(self):
        self.make([1, 1, None])                          # «Выйти из игры» → «Да» → главное меню закрыли
        self.console.handle(self.OpenHome("RESET"))
        self.assertEqual(self.asked[1], ("Выйти из игры?", ["Нет, вернуться", "Да, выйти из игры"]))
        self.assertIsNone(self.console.session)
        self.assertEqual(len(self.ps2.stopped), 1)
        self.assertEqual(len(self.ps2.pauses), 1)        # снимать с паузы нечего — игра закрыта
        self.assertEqual(self.asked[2][0], "")           # дальше — обычное главное меню
        self.assertEqual(self.log, ["hide"])

    def test_exit_needs_confirmation(self):
        from shadowmoses.picker import CANCELLED
        session = self.make([1, 0, 1, None, 0])          # «Выйти» → «Нет» → «Выйти» → ○ → «Продолжить»
        self.console.handle(self.OpenHome("RESET"))
        self.assertIs(self.console.session, session)     # игра жива
        self.assertEqual([t for t, _i in self.asked], ["Metal Gear Solid 2", "Выйти из игры?",
                                                       "Metal Gear Solid 2", "Выйти из игры?",
                                                       "Metal Gear Solid 2"])
        session = self.make([1, CANCELLED])              # RESET на вопросе — обратно в игру
        self.console.handle(self.OpenHome("RESET"))
        self.assertIs(self.console.session, session)
        self.assertEqual(len(self.ps2.pauses), 2)

    def test_untracked_pc_game_reset_opens_home(self):
        self.make([None])
        self.console.handle(DiscInserted("E:", "MGS4"))
        self.console.handle(self.OpenHome("RESET"))
        self.assertEqual(self.asked[0][0], "")           # игру запустил Steam/ярлык — паузы нет, главное меню

    def test_game_closed_by_itself_notifies(self):
        session = self.make([])
        self.console.handle(GameExited(session.id))
        self.assertEqual(self.log, ["closed"])


class SnapshotTests(unittest.TestCase):
    """«Продолжить с места»: эмулятор сохраняет момент при закрытии, при запуске — спрашиваем."""

    def setUp(self):
        from shadowmoses.console import SnapshotStore
        self._tmp = tempfile.TemporaryDirectory()
        self.state = Path(self._tmp.name) / "SLUS-20554 (953B238D).resume.p2s"
        self.emulators = FakeEmulators()
        self.ps2 = self.emulators.by_platform["ps2"]
        self.ps2.supports_snapshot = True
        self.ps2.resume_state = lambda since: self.state if self.state.exists() else None
        self.store = SnapshotStore(Path(self._tmp.name) / "snapshots.json")
        self.answers, self.asked, self.hidden = [], [], []
        self.console = Console(LIBRARY, self.emulators, watch_process=lambda s: None, snapshots=self.store,
                               menu=lambda title, items, adjust=None, **_boxes: self.asked.append((title, items))
                               or self.answers.pop(0), hide_menu=lambda: self.hidden.append(1))

    def tearDown(self):
        self._tmp.cleanup()

    def play_and_close(self):
        self.console.handle(DiscInserted("E:", "MGS2"))
        self.state.write_bytes(b"state")  # эмулятор сохранил момент при закрытии
        self.console.handle(ExitRequested("SELECT + START"))

    def test_first_launch_does_not_ask(self):
        self.console.handle(DiscInserted("E:", "MGS2"))
        self.assertEqual(self.asked, [])
        self.assertEqual(self.ps2.launch_args[-1][1], None)

    def test_continue_from_snapshot(self):
        self.play_and_close()
        self.assertEqual(self.store.get("mgs2")["state"], str(self.state))
        self.answers = [0]
        self.console.handle(DiscInserted("E:", "MGS2"))
        self.assertEqual(self.asked[0][1][1], "Начать заново")
        self.assertTrue(self.asked[0][1][0].startswith("Продолжить с места"))
        self.assertEqual(self.ps2.launch_args[-1][1], self.state)
        self.assertEqual(self.hidden, [1])

    def test_start_over_or_back(self):
        self.play_and_close()
        self.answers = [1]
        self.console.handle(DiscInserted("E:", "MGS2"))
        self.assertIsNone(self.ps2.launch_args[-1][1])
        launched = len(self.ps2.launched)
        self.console.handle(ExitRequested("SELECT + START"))
        self.answers = [None]                             # «назад» — не запускаем
        self.console.handle(DiscInserted("E:", "MGS2"))
        self.assertEqual(len(self.ps2.launched), launched)

    def test_switching_games_saves_moment(self):
        self.console.handle(DiscInserted("E:", "MGS2"))
        self.state.write_bytes(b"state")
        self.console.handle(DiscInserted("E:", "TEKKEN5"))  # другой диск — MGS2 закрывается
        self.assertIsNotNone(self.store.get("mgs2"))
