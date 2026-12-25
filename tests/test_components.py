import contextlib
import ctypes
import io
import os
import subprocess
import sys
import tempfile
import unittest
import winreg
from pathlib import Path
from unittest import mock

from shadowmoses import components as c

HKCU = winreg.HKEY_CURRENT_USER
NEW = (14, 51, 0, 0)


def quiet(action, *args, **kwargs):
    """Выполнить и вернуть (результат, что напечаталось)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = action(*args, **kwargs)
    return result, out.getvalue()


def look(gone=(), versions=None, lost=()):
    """Подставная Windows: всё на месте, кроме перечисленного."""
    return dict(exists=lambda p: p.name not in gone, version=lambda p: (versions or {}).get(p.name, NEW),
                handler=lambda clsid: None if c.SOUND[clsid] in lost else c.SYS32 / c.SOUND[clsid])


class CheckTests(unittest.TestCase):
    def test_missing_reports_whole_component(self):
        self.assertEqual(c.missing(**look()), [])
        lacking = c.missing(**look(gone=["d3dx9_43.dll"]))
        self.assertEqual([x.name for x in lacking], ["DirectX 9 (June 2010)"])
        self.assertIn("Rising", c.describe(lacking))

    def test_old_visual_cpp_is_not_enough(self):
        old = look(versions={"msvcp140.dll": (14, 0, 24215, 1)})
        self.assertEqual(c.missing(**old), [c.VC64])
        self.assertEqual(c.lacks(c.VC64, **old), ["msvcp140.dll старой версии 14.0"])
        self.assertEqual(c.missing(**look(versions={"msvcp140.dll": (14, 29, 30133, 0)})), [])

    def test_directx_needs_sound_too(self):
        self.assertEqual(c.lacks(c.DIRECTX, **look(lost=["XAudio2_1.dll"])), ["не подключён звук XAudio2_1.dll"])
        # класс записан, а самой библиотеки нет — звука тоже не будет
        self.assertEqual(c.lacks(c.DIRECTX, **look(gone=["xactengine3_7.dll"])), ["не подключён звук xactengine3_7.dll"])

    def test_this_pc_has_everything(self):
        # на компьютере разработки всё стоит — проверка не должна ложно ругаться
        self.assertEqual({x.name: c.lacks(x) for x in c.COMPONENTS + c.EXTRA}, {x.name: [] for x in c.COMPONENTS + c.EXTRA})

    def test_smart_app_control_warning(self):
        for on, seen in ((True, True), (False, False)):
            with mock.patch.object(c, "smart_app_control", return_value=on):
                self.assertEqual("Интеллектуальное управление" in quiet(c.report)[1], seen)


class CodeTests(unittest.TestCase):
    def test_exit_codes_in_plain_form(self):
        self.assertEqual([c.plain_code(x) for x in (0, 1, 3010, 4294967287, 0x80070666, 0x80070642)],
                         [0, 1, 3010, -9, 1638, 1602])

    def test_run_waits_and_reports_code(self):
        self.assertEqual(c.run([sys.executable, "-c", "raise SystemExit(3010)"]), 3010)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = c.run([sys.executable, "-c", "import time; time.sleep(0.5)"], tick=0.1)
        self.assertEqual(code, 0)
        self.assertIn(".", out.getvalue())

    def test_run_gives_up_on_hung_installer(self):
        started = []
        real = subprocess.Popen

        def popen(*args, **kwargs):
            started.append(real(*args, **kwargs))
            return started[-1]

        with mock.patch.object(c.subprocess, "Popen", popen), contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNone(c.run([sys.executable, "-c", "import time; time.sleep(30)"], limit=0.2, tick=0.1))
        started[0].kill()
        started[0].wait(5)


class StepTests(unittest.TestCase):
    """Шаг установки: вместо установщика Microsoft — готовые коды выхода."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.redist = Path(folder.name)
        (self.redist / "setup.exe").write_bytes(b"")
        self.step = c.Step("DirectX 9", c.DIRECTX, ("setup.exe", "/silent"), c.DX_GOOD)

    def go(self, *codes):
        with mock.patch.object(c, "run", side_effect=codes) as run, mock.patch.object(c.time, "sleep"):
            result, text = quiet(c.install_step, self.step, self.redist)
        self.assertEqual(run.call_count, len(codes))
        return result, text

    def test_good_codes(self):
        self.assertEqual(self.go(0)[0], c.DONE)
        self.assertEqual(self.go(1)[0], c.RESTART)

    def test_waits_while_windows_installs_something_else(self):
        result, text = self.go(1618, 1618, 0)
        self.assertEqual(result, c.DONE)
        self.assertEqual(text.count("занята другой установкой"), 1)

    def test_bad_codes_are_explained(self):
        result, text = self.go(-9)
        self.assertEqual(result, "")
        self.assertIn("внутренняя ошибка установщика DirectX (код -9", text)
        self.assertIn("код 77", self.go(77)[1])
        self.assertIn("не ответил", self.go(None)[1])

    def test_missing_installer(self):
        (self.redist / "setup.exe").unlink()
        self.assertIn("нет файла", self.go()[1])


class InstallTests(unittest.TestCase):
    def install(self, before, after, results=(), force=False, values=()):
        """before / after — чего не хватает до и после; results — чем кончились шаги установки."""
        state = {"now": before}
        steps = iter(results)

        def step(step, redist):
            state["now"] = after
            return next(steps)

        with mock.patch.object(c, "lacks", lambda x, **_: state["now"].get(x, [])), \
                mock.patch.object(c, "install_step", side_effect=step) as run, \
                mock.patch.object(c, "write_registry"), \
                mock.patch.object(c, "missing_registry", return_value=list(values)), \
                mock.patch.object(c, "smart_app_control", return_value=False):
            result, text = quiet(c.install, Path("Z:/нет/такой/папки"), force)
        return result, text, [call.args[0].component for call in run.call_args_list]

    def test_installs_only_what_is_missing(self):
        self.assertEqual(self.install({}, {})[2], [])
        result, text, done = self.install({c.DIRECTX: ["нет d3dx9_43.dll"]}, {}, [c.DONE])
        self.assertEqual((result, done), (True, [c.DIRECTX]))
        self.assertIn("ГОТОВО. Всё на месте", text)
        self.assertEqual(text.count("уже стоит"), 2)

    def test_force_installs_everything(self):
        self.assertEqual(self.install({}, {}, [c.DONE] * 3, force=True)[2], [c.VC64, c.VC86, c.DIRECTX])

    def test_restart_is_mentioned(self):
        self.assertIn("ГОТОВО. Windows просит перезагрузку", self.install({c.VC64: ["нет"]}, {}, [c.RESTART])[1])
        text = self.install({c.VC64: ["нет"]}, {c.VC64: ["нет"]}, [c.RESTART])[1]
        self.assertIn("ПОЧТИ ГОТОВО", text)

    def test_failure_is_honest(self):
        lost = {c.DIRECTX: ["нет d3dx9_43.dll"]}
        result, text, _ = self.install(lost, lost, [""])
        self.assertFalse(result)
        self.assertIn("ВСТАЛО НЕ ВСЁ", text)
        self.assertIn("НЕТ   DirectX 9 (June 2010) — Metal Gear Rising, Dead Space, Dead Space 2: нет d3dx9_43.dll", text)
        self.assertNotIn("игры запустятся", text)


class ButtonTests(unittest.TestCase):
    """Кнопка целиком, без настоящих окон: права администратора и установка подставные."""

    def press(self, *arguments, admin=False, missing=(c.DIRECTX,), launch=None):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(c, "find_root", return_value=Path(folder)), \
                mock.patch.object(c, "missing", return_value=list(missing)), \
                mock.patch.object(c, "missing_registry", return_value=[]), \
                mock.patch.object(c, "report", return_value=True), \
                mock.patch.object(c, "install") as install, \
                mock.patch.object(c.winapi, "prepare_console"), \
                mock.patch.object(c.winapi, "is_admin", return_value=admin), \
                mock.patch.object(c.winapi, "run_as_admin", side_effect=launch, return_value=1) as run, \
                mock.patch.object(c.winapi, "wait_process", return_value=None), \
                mock.patch.object(c.winapi, "close_handle"), \
                mock.patch.object(c, "wait_enter") as enter:
            self.addCleanup(setattr, c, "_journal", None)
            code, text = quiet(c.main, ["install", *arguments])
        self.assertEqual(code, 0)
        return text, run, install, enter

    def test_everything_is_there(self):
        text, run, install, enter = self.press(missing=())
        self.assertIn("ничего не нужно", text)
        self.assertEqual((run.called, install.called, enter.called), (False, False, True))

    def test_asks_permission_once(self):
        text, run, install, enter = self.press()
        self.assertEqual(run.call_args.args[1], ["-m", "shadowmoses.components", "install", "--elevated"])
        self.assertEqual((install.called, enter.called), (False, False))  # дальше работает новое окно
        text, run, install, enter = self.press("--elevated")
        self.assertIn("не дала прав", text)
        self.assertEqual((run.called, install.called, enter.called), (False, False, True))

    def test_refused_permission_is_explained(self):
        text, _, install, enter = self.press(launch=ctypes.WinError(1223))
        self.assertIn("нажмите «Да»", text)
        self.assertEqual((install.called, enter.called), (False, True))

    def test_installs_as_admin(self):
        text, run, install, enter = self.press("--elevated", admin=True)
        self.assertEqual(install.call_args.args[1], False)
        self.assertEqual(install.call_args.args[0].parts[-2:], ("System", "redist"))
        self.assertEqual((run.called, enter.called), (False, True))
        self.assertTrue(self.press("--force", admin=True, missing=())[2].call_args.args[1])

    def test_window_stays_after_unexpected_error(self):
        with mock.patch.object(c, "find_root", side_effect=RuntimeError("бум")), \
                mock.patch.object(c.winapi, "prepare_console"), mock.patch.object(c, "wait_enter") as enter:
            code, text = quiet(c.main, ["install"])
        self.assertEqual((code, enter.called), (0, True))
        self.assertIn("бум", text)


class RegistryTests(unittest.TestCase):
    """Проверяем на временном ключе в HKCU: права администратора не нужны, настоящие записи не трогаем."""

    KEY = r"Software\ShadowMosesTest"

    def setUp(self):
        self.value = c.RegistryValue(self.KEY, "Locale", "ru_RU", "тест")
        self.addCleanup(self.remove)
        self.remove()

    def remove(self):
        try:
            winreg.DeleteKeyEx(HKCU, self.KEY, winreg.KEY_WOW64_32KEY)
        except FileNotFoundError:
            pass

    def read(self):
        with winreg.OpenKey(HKCU, self.KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_32KEY) as key:
            return winreg.QueryValueEx(key, "Locale")[0]

    def test_adds_missing_and_keeps_existing(self):
        self.assertEqual(c.missing_registry([self.value], HKCU), [self.value])
        self.assertIn("запись в реестре", c.describe([self.value]))
        quiet(c.write_registry, [self.value], HKCU)
        self.assertEqual((self.read(), c.missing_registry([self.value], HKCU)), ("ru_RU", []))
        quiet(c.write_registry, [c.RegistryValue(self.KEY, "Locale", "en_US", "тест")], HKCU)
        self.assertEqual(self.read(), "ru_RU")


class SpareKitTests(unittest.TestCase):
    """Запасной комплект DirectX 9: выдуманный класс COM, чтобы не задеть настоящий звук."""

    CLSID = "{5d0a5e55-0000-4000-8000-00534d544553}"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.system = Path(folder.name) / "Моя консоль" / "System"
        self.kit = self.system / "redist" / "dx9"
        self.kit.mkdir(parents=True)
        (self.kit / "sound_test.dll").write_bytes(b"")
        self.game = self.system / "game.exe"
        self.game.write_bytes(self.exe(b"\x4c\x01"))
        patch = mock.patch.dict(c.SOUND, {self.CLSID: "sound_test.dll"}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(c.take_back)

    @staticmethod
    def exe(machine):
        return b"MZ".ljust(60, b"\0") + (64).to_bytes(4, "little") + b"PE\0\0" + machine + bytes(64)

    def lend(self, lost=("нет d3dx9_43.dll",)):
        with mock.patch.object(c, "lacks", return_value=list(lost)), self.assertLogs(c.log, "WARNING") if lost else \
                contextlib.nullcontext():
            return c.lend(self.system, self.game)

    def test_nothing_happens_when_directx_is_installed(self):
        self.assertIsNone(self.lend(lost=()))
        self.assertIsNone(c.class_file(self.CLSID, HKCU))

    def test_game_gets_the_kit_for_a_while(self):
        env = self.lend()
        self.assertEqual(env["PATH"], f"{os.environ['PATH']};{self.kit}")
        self.assertEqual(c.class_file(self.CLSID, HKCU), self.kit / "sound_test.dll")
        self.assertEqual(c.take_back(), 1)
        self.assertIsNone(c.class_file(self.CLSID, HKCU))
        self.assertEqual(c.take_back(), 0)

    def test_foreign_registration_is_kept(self):
        self.lend()
        with winreg.OpenKey(HKCU, rf"Software\Classes\CLSID\{self.CLSID}\InProcServer32", 0,
                            winreg.KEY_WRITE | winreg.KEY_WOW64_32KEY) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, r"C:\Windows\SysWOW64\sound_test.dll")
        self.assertEqual(c.take_back(), 0)
        self.assertIsNotNone(c.class_file(self.CLSID, HKCU))
        with winreg.OpenKey(HKCU, rf"Software\Classes\CLSID\{self.CLSID}\InProcServer32", 0,
                            winreg.KEY_WRITE | winreg.KEY_WOW64_32KEY) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(self.kit / "sound_test.dll"))  # чтобы убралось само

    def test_64bit_game_and_absent_kit(self):
        self.game.write_bytes(self.exe(b"\x64\x86"))
        with mock.patch.object(c, "lacks", return_value=["нет d3dx9_43.dll"]):
            self.assertIsNone(c.lend(self.system, self.game))
            self.game.write_bytes(self.exe(b"\x4c\x01"))
            self.assertIsNone(c.lend(self.system.parent, self.game))


if __name__ == "__main__":
    unittest.main()
