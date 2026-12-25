import tempfile
import unittest
from pathlib import Path

import os
import time

from shadowmoses.emulators import PS2_BIOS_SIZE, DryRunProcess, DuckStation, LaunchError, Pcsx2, bind_pads, upscale
from shadowmoses.inifile import IniFile
from shadowmoses.library import Library
from shadowmoses.paths import Layout


class EmulatorTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.layout = Layout(self.root)
        for name in ("PCSX2", "DuckStation"):
            bios = self.root / "Emulators" / name / "bios"
            bios.mkdir(parents=True)
            (bios / "readme.txt").write_text("не BIOS")
            (bios / "scph70004.bin").write_bytes(b"\0" * PS2_BIOS_SIZE)
        (self.root / "Emulators/PCSX2/pcsx2-qt.exe").write_bytes(b"")
        (self.root / "Emulators/DuckStation/duckstation-qt-x64-ReleaseLTCG.exe").write_bytes(b"")
        games = self.root / "Games"
        games.mkdir()
        for name in ("d1.cue", "d2.cue", "mgs2.iso"):
            (games / name).write_bytes(b"x")
        self.library = Library.from_dict({"games": [
            {"id": "mgs1", "title": "MGS", "platform": "ps1",
             "discs": [{"label": "MGS1_DISC1", "image": "Games/d1.cue"}, {"label": "MGS1_DISC2", "image": "Games/d2.cue"}]},
            {"id": "mgs2", "title": "MGS2", "platform": "ps2", "discs": [{"label": "MGS2", "image": "Games/mgs2.iso"}]},
            {"id": "gone", "title": "Gone", "platform": "ps2", "discs": [{"label": "GONE", "image": "Games/gone.iso"}]},
        ]}, self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_pcsx2_prepare_sets_bios_and_quiet_mode(self):
        ini = self.root / "Emulators/PCSX2/inis/PCSX2.ini"
        ini.parent.mkdir()
        ini.write_text("[UI]\nSettingsVersion = 1\nConfirmShutdown = true\n\n[Filenames]\nBIOS = \n", encoding="utf-8")
        Pcsx2(self.layout).prepare()
        text = ini.read_text(encoding="utf-8")
        self.assertIn("ConfirmShutdown = false", text)
        self.assertIn("SetupWizardIncomplete = false", text)
        self.assertIn("BIOS = scph70004.bin", text)
        self.assertIn("[AutoUpdater]\nCheckAtStartup = false", text)

    def test_pcsx2_new_settings_file_gets_version(self):
        Pcsx2(self.layout).prepare()
        text = (self.root / "Emulators/PCSX2/inis/PCSX2.ini").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("[UI]\nSettingsVersion = 1\n"))

    def test_duckstation_prepare(self):
        DuckStation(self.layout).prepare()
        text = (self.root / "Emulators/DuckStation/settings.ini").read_text(encoding="utf-8")
        for line in ("PathNTSCU = scph70004.bin", "PathPAL = scph70004.bin", "PatchFastBoot = true",
                     "SwitchToNextDisc = Keyboard/F13", "SaveStateOnExit = true"):
            self.assertIn(line, text)

    def test_gamepads_are_bound_and_keyboard_is_kept(self):
        ini = self.root / "Emulators/PCSX2/inis/PCSX2.ini"
        ini.parent.mkdir()
        ini.write_text("[Pad1]\nType = DualShock2\nCross = Keyboard/K\n\n[Pad2]\nType = None\n", encoding="utf-8")
        Pcsx2(self.layout).prepare()
        text = ini.read_text(encoding="utf-8")
        self.assertIn("Cross = Keyboard/K\nCross = SDL-0/FaceSouth\n", text)
        self.assertIn("[Pad2]\nType = DualShock2\n", text)
        self.assertIn("Cross = SDL-1/FaceSouth", text)
        self.assertIn("L2 = SDL-0/+LeftTrigger", text)
        self.assertIn("LUp = SDL-0/-LeftY", text)
        self.assertNotIn("Analog", text)
        before = ini.read_bytes()
        Pcsx2(self.layout).prepare()  # второй раз ничего не меняется
        self.assertEqual(ini.read_bytes(), before)

        DuckStation(self.layout).prepare()
        duck = (self.root / "Emulators/DuckStation/settings.ini").read_text(encoding="utf-8")
        for line in ("Type = AnalogController", "Cross = SDL-0/A", "Triangle = SDL-0/Y", "Select = SDL-0/Back",
                     "Cross = SDL-1/A", "LargeMotor = SDL-0/LargeMotor"):
            self.assertIn(line, duck)

    def test_empty_port_and_pad_in_port_two(self):
        path = self.root / "pad.ini"
        path.write_text("[Pad1]\nType = AnalogController\nCross = Keyboard/K\nCross = SDL-0/A\n", encoding="utf-8")
        ini = IniFile.load(path)
        bind_pads(ini, "AnalogController", {"Cross": "A"}, ports=(None, 0))
        ini.save()
        text = path.read_text(encoding="utf-8")
        self.assertIn("[Pad1]\nType = None\nCross = Keyboard/K\n", text)
        self.assertNotIn("SDL-0/A\n\n", text.split("[Pad2]")[0] + "\n")
        self.assertIn("[Pad2]\nType = AnalogController\nCross = SDL-0/A", text)

    def test_upscale_follows_screen_height(self):
        self.assertEqual(upscale(448, 6, screen=1080), 3)
        self.assertEqual(upscale(448, 6, screen=1440), 4)
        self.assertEqual(upscale(448, 6, screen=2160), 5)
        self.assertEqual(upscale(240, 8, screen=1080), 5)
        self.assertEqual(upscale(240, 8, screen=2160), 8)
        self.assertEqual(upscale(448, 6, screen=600), 2)

    def test_resume_from_saved_moment(self):
        duck = DuckStation(self.layout)
        game, disc1 = self.library.lookup("MGS1_DISC1")
        states = self.root / "Emulators/DuckStation/savestates"
        states.mkdir()
        old = states / "SLUS-00594_resume.sav"
        old.write_bytes(b"old")
        os.utime(old, (time.time() - 600, time.time() - 600))
        started = time.time()
        self.assertIsNone(duck.resume_state(since=started))
        fresh = states / "SLUS-00776_resume.sav"
        fresh.write_bytes(b"new")
        self.assertEqual(duck.resume_state(since=started), fresh)
        command = duck.command(game, disc1, state=fresh)
        self.assertEqual(command[1:5], ["-nogui", "-fullscreen", "-statefile", str(fresh)])
        self.assertEqual(command[5], "--")

    def test_playlist_starts_with_inserted_disc(self):
        game, disc2 = self.library.lookup("MGS1_DISC2")
        command = DuckStation(self.layout).command(game, disc2)
        self.assertEqual(command[1:4], ["-nogui", "-fullscreen", "--"])
        playlist = Path(command[-1])
        self.assertEqual(playlist, self.layout.runtime / "mgs1.m3u")
        lines = playlist.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines, [str(self.root / "Games/d2.cue"), str(self.root / "Games/d1.cue")])

    def test_pcsx2_command(self):
        game, disc = self.library.lookup("MGS2")
        command = Pcsx2(self.layout).command(game, disc)
        self.assertEqual(command[1:], ["-nogui", "-fullscreen", "--", str(self.root / "Games/mgs2.iso")])

    def test_pcsx2_resume_state(self):
        game, disc = self.library.lookup("MGS2")
        pcsx2 = Pcsx2(self.layout)
        states = self.root / "Emulators/PCSX2/sstates"
        states.mkdir()
        old = states / "SLUS-20554 (953B238D).resume.p2s"
        old.write_bytes(b"x")
        os.utime(old, (time.time() - 600, time.time() - 600))
        self.assertIsNone(pcsx2.resume_state(since=time.time()))
        old.write_bytes(b"y")
        self.assertEqual(pcsx2.resume_state(since=time.time() - 5), old)
        command = pcsx2.command(game, disc, state=old)
        self.assertEqual(command[1:5], ["-nogui", "-fullscreen", "-statefile", str(old)])
        self.assertEqual(command[5:], ["--", str(self.root / "Games/mgs2.iso")])

    def test_pcsx2_system_menu_boots_bios(self):
        from shadowmoses.console import PS2_SYSTEM
        pcsx2 = Pcsx2(self.layout)
        self.assertEqual(pcsx2.command(PS2_SYSTEM, PS2_SYSTEM.discs[0])[1:], ["-nogui", "-fullscreen", "-bios"])
        self.assertTrue(pcsx2.has_bios())
        (self.root / "Emulators/PCSX2/bios/scph70004.bin").unlink()
        self.assertFalse(pcsx2.has_bios())

    def test_dry_run_launch_and_stop(self):
        game, disc = self.library.lookup("MGS2")
        emulator = Pcsx2(self.layout, dry_run=True)
        process = emulator.launch(game, disc)
        self.assertIsInstance(process, DryRunProcess)
        self.assertIsNone(process.poll())
        emulator.stop(process)
        self.assertEqual(process.poll(), 0)

    def test_missing_image_is_reported(self):
        game, disc = self.library.lookup("GONE")
        with self.assertRaisesRegex(LaunchError, "образ"):
            Pcsx2(self.layout, dry_run=True).launch(game, disc)

    def test_missing_emulator_is_reported(self):
        (self.root / "Emulators/PCSX2/pcsx2-qt.exe").unlink()
        game, disc = self.library.lookup("MGS2")
        with self.assertRaisesRegex(LaunchError, "эмулятор"):
            Pcsx2(self.layout, dry_run=True).launch(game, disc)

    def test_disc_change_in_dry_run(self):
        game, disc1 = self.library.lookup("MGS1_DISC1")
        _, disc2 = self.library.lookup("MGS1_DISC2")
        emulator = DuckStation(self.layout, dry_run=True)
        process = emulator.launch(game, disc1)
        self.assertTrue(emulator.change_disc(process, game, disc1, disc1, disc2))


if __name__ == "__main__":
    unittest.main()


class QuitConfirmationTests(unittest.TestCase):
    """Dead Space на «закрыть» спрашивает «Вы уверены?» — окно с геймпада не нажать, закрываем сами."""

    def wait(self, windows, alive=True):
        from unittest import mock
        from shadowmoses import emulators as em

        class Proc:
            pid = 42

            def poll(self):
                return None if alive else 0

        t = [0.0]
        emulator = em.Emulator.__new__(em.Emulator)
        emulator.name = "ПК"
        with mock.patch.object(em.winapi, "windows_of_process", lambda pid, visible_only=False: windows), \
                mock.patch.object(em.winapi, "class_name", lambda h: em.DIALOG_CLASS if h == 2 else "Game"), \
                mock.patch.object(em.winapi, "window_title", lambda h: "Dead Space"):
            result = emulator._wait_closed(Proc(), 10.0, {1}, sleep=lambda s: t.__setitem__(0, t[0] + s),
                                           clock=lambda: t[0])
        return result, t[0]

    def test_dialog_means_kill_at_once(self):
        result, waited = self.wait([1, 2])
        self.assertFalse(result)
        self.assertLess(waited, 1.0)

    def test_busy_memory_card_is_not_killed(self):
        """Карта памяти дописывается: закрываем вопрос, ждём и закрываем эмулятор снова."""
        from unittest import mock
        from shadowmoses import emulators as em
        t, posted, state = [0.0], [], {"dialog": True, "alive": True}

        class Proc:
            pid = 42

            def poll(self):
                return None if state["alive"] else 0

        def post_close(hwnd):
            posted.append((hwnd, t[0]))
            if hwnd == 2:
                state["dialog"] = False
            elif t[0] >= 3.0:          # карта дописана — теперь закрывается сразу
                state["alive"] = False
            else:                      # ещё занята — вопрос появляется снова
                state["dialog"] = True

        emulator = em.Emulator.__new__(em.Emulator)
        emulator.name = "DuckStation"
        with mock.patch.object(em.winapi, "windows_of_process",
                               lambda pid, visible_only=False: [1, 2] if state["dialog"] else [1]), \
                mock.patch.object(em.winapi, "class_name", lambda h: "QWindow"), \
                mock.patch.object(em.winapi, "window_title", lambda h: "ПРЕДУПРЕЖДЕНИЕ: Карта памяти занята" if h == 2 else "Game"), \
                mock.patch.object(em.winapi, "post_close", post_close):
            closed = emulator._wait_closed(Proc(), 10.0, {1}, sleep=lambda s: t.__setitem__(0, t[0] + s),
                                           clock=lambda: t[0])
        self.assertTrue(closed)
        self.assertEqual([h for h, _ in posted], [2, 1, 2, 1])

    def test_closed_by_itself(self):
        self.assertEqual(self.wait([1], alive=False), (True, 0.0))

    def test_no_answer_waits_until_timeout(self):
        result, waited = self.wait([1])
        self.assertFalse(result)
        self.assertGreaterEqual(waited, 10.0)
