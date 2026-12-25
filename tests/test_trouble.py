import ctypes
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from shadowmoses import components, console, picker, trouble
from shadowmoses.console import Console, DiscInserted, GameExited
from shadowmoses.emulators import LaunchError, PcLauncher
from shadowmoses.library import Library
from shadowmoses.paths import Layout

LIBRARY = Library.from_dict({"games": [{"id": "rising", "title": "Metal Gear Rising", "platform": "pc", "discs": [{"label": "RISING"}],
                                        "command": "Games/rising.exe"}]}, Path("X:/"))


class ExplainTests(unittest.TestCase):
    def test_missing_library(self):
        self.assertEqual(trouble.not_started(ctypes.WinError(14001)), trouble.LIBRARIES)  # манифест Dead Space
        self.assertEqual(trouble.closed_at_once(0xC0000135, 0.2), trouble.LIBRARIES)
        self.assertEqual(trouble.closed_at_once(-1073741515, 0.2), trouble.LIBRARIES)     # тот же код со знаком
        self.assertIn("Установить компоненты для игр", " ".join(trouble.LIBRARIES))

    def test_blocked_or_deleted_file(self):
        self.assertIn("антивирус", " ".join(trouble.not_started(ctypes.WinError(225))))
        lines = trouble.not_started(LaunchError("Не найден ярлык или файл игры: X"))
        self.assertEqual(lines[0], "Не найден ярлык или файл игры: X.")
        self.assertIn("антивирус", " ".join(lines))

    def test_other_errors(self):
        self.assertEqual(trouble.not_started(ctypes.WinError(740))[1], trouble.RETRY)
        self.assertIn("0xC0000005", trouble.closed_at_once(0xC0000005, 3.0)[0])

    def test_normal_exit_is_silent(self):
        for code, seconds in ((0, 1.0), (None, 1.0), (1, 5.0), (0xC0000005, 600.0), (259, 2.0)):
            self.assertEqual(trouble.closed_at_once(code, seconds), [], code)


class FakePc:
    supports_disc_change = supports_pause = supports_port_swap = supports_snapshot = False

    def __init__(self):
        self.fail_with, self.process = None, mock.Mock(pid=1)

    def launch(self, *args, **kwargs):
        if self.fail_with:
            raise self.fail_with
        return self.process


class ConsoleTroubleTests(unittest.TestCase):
    def setUp(self):
        self.pc, self.pages, self.notes = FakePc(), [], []
        self.console = Console(LIBRARY, mock.Mock(for_game=lambda game: self.pc),
                               notify=lambda title, text, level="info": self.notes.append((title, level)),
                               watch_process=lambda session: None,
                               trouble_page=lambda title, lines: self.pages.append((title, lines)))
        patch = mock.patch.object(console, "SPLASH_GONE", 0)
        patch.start()
        self.addCleanup(patch.stop)

    def play(self, code=None):
        self.console.handle(DiscInserted("E:", "RISING"))
        if self.console.session is not None:
            self.pc.process.poll.return_value = code
            self.console.handle(GameExited(self.console.session.id))
        return self.pages

    def test_windows_refused_to_start(self):
        self.pc.fail_with = ctypes.WinError(14001)
        self.assertEqual(self.play(), [(trouble.TITLE, trouble.LIBRARIES)])
        self.assertEqual(self.notes, [("Не удалось запустить игру", "error")])

    def test_died_without_library(self):
        self.assertEqual(self.play(0xC0000135), [(trouble.TITLE, trouble.LIBRARIES)])
        self.assertIsNone(self.console.session)

    def test_normal_exit(self):
        self.assertEqual(self.play(0), [])

    def test_late_crash_is_not_a_failed_start(self):
        self.console.handle(DiscInserted("E:", "RISING"))
        self.pc.process.poll.return_value = 0xC0000005
        with mock.patch.object(console.time, "monotonic", return_value=time.monotonic() + 3600):
            self.console.handle(GameExited(self.console.session.id))
        self.assertEqual(self.pages, [])


class SpareDirectxTests(unittest.TestCase):
    """Запуск ПК-игры: без DirectX 9 она получает запасной комплект, а после выхода он убирается из реестра."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        (Path(folder.name) / "Games").mkdir()
        (Path(folder.name) / "Games" / "rising.exe").write_bytes(b"MZ")
        self.launcher = PcLauncher(Layout(Path(folder.name)))
        self.game = Library.from_dict({"games": [{"id": "rising", "title": "Rising", "platform": "pc", "discs": [{"label": "R"}],
                                                  "command": "Games/rising.exe"}]}, Path(folder.name)).games[0]

    def launch(self, lent):
        finished = threading.Event()
        process = mock.Mock(pid=1, wait=lambda: finished.wait(5), poll=lambda: 0)
        with mock.patch.object(components, "lend", side_effect=lent), \
                mock.patch.object(components, "take_back") as back, \
                mock.patch.object(subprocess, "Popen", return_value=process) as popen:
            self.launcher.launch(self.game, self.game.discs[0])
            before = back.call_count
            finished.set()
            for thread in threading.enumerate():
                if thread.name == "dx9-kit":
                    thread.join(5)
            return popen.call_args.kwargs["env"], before, back.call_count

    def test_directx_is_installed(self):
        self.assertEqual(self.launch([None]), (None, 0, 0))

    def test_spare_kit_until_the_game_closes(self):
        self.assertEqual(self.launch([{"PATH": "kit"}]), ({"PATH": "kit"}, 0, 1))

    def test_broken_kit_does_not_stop_the_game(self):
        with self.assertLogs("shadowmoses.emulators", "ERROR"):
            self.assertEqual(self.launch(RuntimeError("бум")), (None, 0, 0))


class MessagePageTests(unittest.TestCase):
    def test_cross_closes_single_message(self):
        class Pad:
            held = 0

            def buttons(self, index):
                return self.held if index == 0 else None

            def stick_y(self, index):
                return 0

        pad, ticks = Pad(), []

        def sleep(_seconds):
            ticks.append(1)
            pad.held = picker.BUTTON_A if len(ticks) == 3 else 0

        for closes, enough in ((True, 5), (False, 20)):
            pad.held = 0
            ticks.clear()
            clock = iter(range(1000))
            picker.read(mock.Mock(), pad, [{"kind": "text"}], keyboard=lambda vk: False, sleep=sleep,
                        clock=lambda: next(clock), timeout=40.0, ok_closes=closes)
            self.assertEqual(len(ticks) <= enough, closes, len(ticks))


if __name__ == "__main__":
    unittest.main()
