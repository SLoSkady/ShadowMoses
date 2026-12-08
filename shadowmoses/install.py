"""Установка и удаление автозапуска на компьютере.

Запускается с SSD:  System\\python\\pythonw.exe -m shadowmoses.install install | uninstall [--quiet]

Что делает установка:
- копирует Python с SSD в %LOCALAPPDATA%\\ShadowMoses (нужен запускателю, когда SSD ещё не подключён);
- кладёт туда запускатель (launcher.pyw), который ждёт SSD и запускает программу с него;
- добавляет запускатель в автозагрузку Windows (только для этого пользователя, без прав администратора);
- создаёт ярлык «Shadow Moses» в меню «Пуск» и сразу запускает запускатель.
"""

from __future__ import annotations

import argparse
import logging
import os
import shutil
import subprocess
import time
import winreg
from ctypes import wintypes as wt
from pathlib import Path

from . import APP_NAME, winapi
from .launcher import LAUNCHER_MUTEX, STOP_EVENT
from .paths import Layout, RootNotFound, find_root
from .tray import TrayWindow

log = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "ShadowMoses"
LAUNCHER_SOURCE = Path(__file__).with_name("launcher.py")
ICON_SOURCE = Path(__file__).with_name("assets") / "console.ico"

winapi.user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
winapi.user32.FindWindowW.restype = wt.HWND


def install_dir() -> Path:
    return Path(os.environ["LOCALAPPDATA"]) / "ShadowMoses"


def shortcut_path() -> Path:
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / f"{APP_NAME}.lnk"


def autostart_command(folder: Path) -> str:
    return f'"{folder / "python" / "pythonw.exe"}" "{folder / "launcher.pyw"}"'


def stop_running(timeout: float = 10.0) -> None:
    """Остановить запускатель и закрыть программу.

    Сначала взводим событие «стоп» — иначе запускатель сразу запустит закрытую программу снова.
    Потом закрываем программу через её невидимое окно и ждём, пока выйдет и запускатель.
    """
    event = winapi.set_named_event(STOP_EVENT)  # None — запускатель не работает (или старой версии)
    try:
        hwnd = winapi.user32.FindWindowW(TrayWindow.CLASS_NAME, None)
        if hwnd:
            log.info("Закрываю работающую программу")
            winapi.post_close(hwnd)
            deadline = time.monotonic() + timeout
            while winapi.user32.FindWindowW(TrayWindow.CLASS_NAME, None) and time.monotonic() < deadline:
                time.sleep(0.2)
        if not winapi.wait_mutex_free(LAUNCHER_MUTEX, timeout):
            log.warning("Запускатель не остановился за %s с", timeout)
    finally:
        winapi.close_handle(event)  # пока событие кто-то держит открытым, оно остаётся взведённым


def _retry(action, attempts: int = 20, delay: float = 0.5):
    """Файлы могут быть ещё заняты процессом, который только что закрылся, — пробуем несколько раз."""
    for attempt in range(attempts):
        try:
            return action()
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay)


def keep_pth_local(python_dir: Path) -> None:
    """Python на компьютере нужен только запускателю: убираем из его путей папку программы с SSD."""
    for pth in python_dir.glob("python*._pth"):
        lines = [line for line in pth.read_text(encoding="utf-8").splitlines() if line.strip() != r"..\app"]
        pth.write_text("\n".join(lines) + "\n", encoding="utf-8")


def set_autostart(command: str | None) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if command:
            winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, RUN_VALUE)
            except FileNotFoundError:
                pass


def get_autostart() -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, RUN_VALUE)[0]
    except FileNotFoundError:
        return None


def ps_quote(text: str) -> str:
    """Строка в одинарных кавычках для PowerShell."""
    return "'" + text.replace("'", "''") + "'"


def make_shortcut(link: Path, target: Path, arguments: str, workdir: Path, icon: Path) -> None:
    script = (
        f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut({ps_quote(str(link))}); "
        f"$s.TargetPath = {ps_quote(str(target))}; $s.Arguments = {ps_quote(arguments)}; "
        f"$s.WorkingDirectory = {ps_quote(str(workdir))}; $s.IconLocation = {ps_quote(str(icon))}; "
        f"$s.Description = {ps_quote(APP_NAME)}; $s.Save()"
    )
    link.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                   check=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)


def install(ssd: Path) -> None:
    folder = install_dir()
    log.info("Установка в %s (SSD: %s)", folder, ssd)
    stop_running()
    source_python = Layout(ssd).system / "python"
    if not (source_python / "pythonw.exe").is_file():
        raise FileNotFoundError(f"На SSD нет Python: {source_python}")
    folder.mkdir(parents=True, exist_ok=True)
    target_python = folder / "python"
    if target_python.exists():
        _retry(lambda: shutil.rmtree(target_python))
    shutil.copytree(source_python, target_python, ignore=shutil.ignore_patterns("__pycache__"))
    keep_pth_local(target_python)
    shutil.copy2(LAUNCHER_SOURCE, folder / "launcher.pyw")
    shutil.copy2(ICON_SOURCE, folder / "console.ico")

    set_autostart(autostart_command(folder))
    try:
        make_shortcut(shortcut_path(), folder / "python" / "pythonw.exe", f'"{folder / "launcher.pyw"}"',
                      folder, folder / "console.ico")
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("Не удалось создать ярлык в меню «Пуск»: %s", e)

    subprocess.Popen([str(folder / "python" / "pythonw.exe"), str(folder / "launcher.pyw")], cwd=str(folder),
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP, close_fds=True)
    log.info("Готово: автозапуск включён, запускатель запущен")


def uninstall() -> None:
    folder = install_dir()
    log.info("Удаление из %s", folder)
    stop_running()
    set_autostart(None)
    shortcut_path().unlink(missing_ok=True)
    if folder.exists():
        _retry(lambda: shutil.rmtree(folder))
    log.info("Готово: автозапуск убран")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="shadowmoses.install")
    parser.add_argument("action", choices=("install", "uninstall"))
    parser.add_argument("--quiet", action="store_true", help="без окон с сообщениями (для проверок)")
    args = parser.parse_args(argv)
    winapi.set_quiet_error_mode()

    try:
        ssd = find_root(start=Path(__file__))
    except RootNotFound as e:
        ssd = None
        if args.action == "install":
            if not args.quiet:
                winapi.message_box(str(e), error=True)
            return 2
    if ssd is not None:
        Layout(ssd).logs.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(filename=str(Layout(ssd).logs / "install.log"), level=logging.INFO, encoding="utf-8",
                            format="%(asctime)s %(levelname)-7s %(message)s")

    try:
        if args.action == "install":
            install(ssd)
            text = ("Готово! Консоль будет запускаться вместе с Windows.\n\n"
                    "Значок с красным «!» появится в трее рядом с часами. "
                    "Вставь диск — и игра запустится сама.")
        else:
            uninstall()
            text = "Автозапуск убран, программа удалена с компьютера. На SSD всё осталось."
    except Exception as e:  # noqa: BLE001 — человеку нужно понятное сообщение, подробности в журнале
        log.exception("Ошибка")
        if not args.quiet:
            winapi.message_box(f"Не получилось: {e}", error=True)
        return 1
    if not args.quiet:
        winapi.message_box(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
