"""Shadow Moses — запускатель. Копируется на компьютер и стартует вместе с Windows.

Ждёт, пока подключат SSD консоли (ищет на всех дисках System\\library.json), и запускает
программу прямо с него. Если SSD отключили — снова ждёт. Если программа закрылась или упала —
запускает её снова (после частых неудачных запусков — с нарастающей паузой). Остановить
запускатель можно только событием Windows «ShadowMoses.Stop»: его взводят установка, удаление
и обновление программы. Файл не зависит от остальной программы и работает без SSD.
"""

import ctypes
import logging
import string
import subprocess
import sys
import threading
import time
from ctypes import wintypes as wt
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path

MARKER = Path("System") / "library.json"
PYTHONW = Path("System") / "python" / "pythonw.exe"
LOG_FILE = Path("System") / "logs" / "shadowmoses.log"

# Коды выхода программы (такие же в app.py)
EXIT_CONFIG_ERROR = (2, 3)  # SSD не найден / ошибка в списке игр: сразу перезапускать бесполезно
EXIT_SSD_LOST = 10          # SSD пропал — ждём его снова
EXIT_ALREADY_RUNNING = 11   # программа уже работает (запущена вручную) — ждём, пока её закроют
EXIT_RESTART = 12           # пункт меню «Перезапустить программу»

STOP_EVENT = "Local\\ShadowMoses.Stop"
LAUNCHER_MUTEX = "Local\\ShadowMoses.Launcher"
APP_MUTEX = "Local\\ShadowMoses.Console"

POLL_SECONDS = 5
RESTART_DELAY = 3.0
QUICK_EXIT_SECONDS = 10.0            # вышла быстрее — считаем, что программа не смогла запуститься
BACKOFF = (3.0, 30.0, 120.0, 300.0)  # паузы после 1-го, 2-го, 3-го и следующих неудачных запусков подряд
WARN_AFTER_FAILURES = 3

DRIVE_REMOVABLE, DRIVE_FIXED = 2, 3
ERROR_ALREADY_EXISTS = 183
SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0, WAIT_ABANDONED, WAIT_TIMEOUT = 0, 0x80, 0x102
INFINITE = 0xFFFFFFFF
MB_ICONWARNING, MB_SETFOREGROUND = 0x30, 0x10000


@dataclass(frozen=True)
class Step:
    """Что делать после того, как программа завершилась."""

    action: str  # "restart" — запустить снова, "wait_ssd" — ждать SSD, "wait_app" — ждать чужую копию, "exit"
    delay: float = 0.0
    failures: int = 0     # сколько неудачных запусков подряд
    resume: bool = False  # передать программе --resume: запустить диск, который лежит в приводе
    warn: bool = False    # показать человеку сообщение «программа не запускается»


def next_step(code: int | None, ran: float, stop_requested: bool, failures: int) -> Step:
    """Решить, что делать дальше, по коду выхода, времени работы программы и событию остановки."""
    if stop_requested:
        return Step("exit")
    if code == EXIT_SSD_LOST:
        return Step("wait_ssd", RESTART_DELAY)
    if code == EXIT_ALREADY_RUNNING:
        return Step("wait_app")
    if code == EXIT_RESTART:
        return Step("restart", 1.0)  # человек сам попросил перезапуск — игру из привода не запускаем
    if code in EXIT_CONFIG_ERROR or ran < QUICK_EXIT_SECONDS:
        failures += 1
        delay = BACKOFF[min(failures, len(BACKOFF)) - 1]
        return Step("restart", delay, failures, resume=True, warn=failures == WARN_AFTER_FAILURES)
    return Step("restart", RESTART_DELAY, 0, resume=True)  # проработала долго: упала или закрыли случайно


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.GetLogicalDrives.argtypes = []
kernel32.GetLogicalDrives.restype = wt.DWORD
kernel32.GetDriveTypeW.argtypes = [wt.LPCWSTR]
kernel32.GetDriveTypeW.restype = wt.UINT
kernel32.SetErrorMode.argtypes = [wt.UINT]
kernel32.SetErrorMode.restype = wt.UINT
kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
kernel32.CreateMutexW.restype = wt.HANDLE
kernel32.OpenMutexW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
kernel32.OpenMutexW.restype = wt.HANDLE
kernel32.ReleaseMutex.argtypes = [wt.HANDLE]
kernel32.CreateEventW.argtypes = [wt.LPVOID, wt.BOOL, wt.BOOL, wt.LPCWSTR]
kernel32.CreateEventW.restype = wt.HANDLE
kernel32.ResetEvent.argtypes = [wt.HANDLE]
kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
kernel32.WaitForSingleObject.restype = wt.DWORD
kernel32.WaitForMultipleObjects.argtypes = [wt.DWORD, ctypes.POINTER(wt.HANDLE), wt.BOOL, wt.DWORD]
kernel32.WaitForMultipleObjects.restype = wt.DWORD
kernel32.CloseHandle.argtypes = [wt.HANDLE]

log = logging.getLogger("launcher")


def find_ssd():
    """Корень SSD консоли или None, если он не подключён."""
    mask = kernel32.GetLogicalDrives()
    for i, letter in enumerate(string.ascii_uppercase):
        root = f"{letter}:\\"
        if not mask & (1 << i) or kernel32.GetDriveTypeW(root) not in (DRIVE_REMOVABLE, DRIVE_FIXED):
            continue
        try:
            if (Path(root) / MARKER).is_file() and (Path(root) / PYTHONW).is_file():
                return Path(root)
        except OSError:
            continue
    return None


def wait_any(handles: list, seconds: float | None) -> int | None:
    """Ждать, пока сработает один из объектов. Номер сработавшего или None, если время вышло."""
    array = (wt.HANDLE * len(handles))(*handles)
    timeout = INFINITE if seconds is None else int(seconds * 1000)
    result = kernel32.WaitForMultipleObjects(len(handles), array, False, timeout)
    if result == WAIT_TIMEOUT:
        return None
    if WAIT_ABANDONED <= result < WAIT_ABANDONED + len(handles):
        return result - WAIT_ABANDONED
    return result - WAIT_OBJECT_0


def stop_requested(stop_event, seconds: float = 0) -> bool:
    """Пауза на seconds секунд; True, если попросили остановиться."""
    return kernel32.WaitForSingleObject(stop_event, int(seconds * 1000)) == WAIT_OBJECT_0


def wait_other_copy(stop_event) -> None:
    """Программа уже работает не из-под запускателя — ждём, пока её закроют."""
    mutex = kernel32.OpenMutexW(SYNCHRONIZE, False, APP_MUTEX)
    if not mutex:
        return
    try:
        log.info("Программа уже запущена отдельно — жду, пока её закроют")
        if wait_any([stop_event, mutex], None) == 1:
            kernel32.ReleaseMutex(mutex)
    finally:
        kernel32.CloseHandle(mutex)


def warn_user(ssd: Path) -> None:
    text = ("Shadow Moses не запускается. Попробую ещё раз через несколько минут.\n\n"
            f"Подробности в журнале:\n{ssd / LOG_FILE}")
    flags = MB_ICONWARNING | MB_SETFOREGROUND
    threading.Thread(target=lambda: ctypes.windll.user32.MessageBoxW(None, text, "Shadow Moses", flags),
                     daemon=True).start()


def run_program(ssd: Path, resume: bool, stop_event) -> tuple[int | None, float]:
    """Запустить программу и ждать, пока она закроется или попросят остановиться."""
    args = [str(ssd / PYTHONW), "-m", "shadowmoses", "--launcher"] + (["--resume"] if resume else [])
    log.info("Запускаю программу с %s%s", ssd, " (--resume)" if resume else "")
    started = time.monotonic()
    try:
        process = subprocess.Popen(args, cwd=str(ssd))
    except OSError as e:
        log.error("Не удалось запустить программу: %s", e)
        return None, 0.0
    # Закрывает программу тот, кто взвёл событие (через её окно); запускатель только ждёт.
    wait_any([int(process._handle), stop_event], None)  # noqa: SLF001 — у Popen это дескриптор процесса
    try:
        code = process.wait(timeout=30)
    except subprocess.TimeoutExpired:
        log.warning("Просили остановиться, но программа не закрылась за 30 с")
        code = None
    return code, time.monotonic() - started


def main() -> int:
    kernel32.SetErrorMode(0x8001)  # без окон «вставьте диск» при опросе пустых картридеров
    handler = RotatingFileHandler(Path(__file__).with_name("launcher.log"), maxBytes=200_000, backupCount=1,
                                  encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)

    # Владеем мьютексом до выхода: по нему установка узнаёт, что запускатель закрылся
    mutex = kernel32.CreateMutexW(None, True, LAUNCHER_MUTEX)  # noqa: F841
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        return 0
    stop_event = kernel32.CreateEventW(None, True, False, STOP_EVENT)
    kernel32.ResetEvent(stop_event)  # могло остаться взведённым, если его ещё кто-то держит открытым

    log.info("Запускатель стартовал, жду SSD консоли")
    waiting_logged = False
    failures = 0
    resume = False
    while True:
        ssd = find_ssd()
        if ssd is None:
            if not waiting_logged:
                log.info("SSD не подключён — проверяю каждые %d с", POLL_SECONDS)
                waiting_logged = True
            if stop_requested(stop_event, POLL_SECONDS):
                break
            continue
        waiting_logged = False
        code, ran = run_program(ssd, resume, stop_event)
        log.info("Программа завершилась с кодом %s через %.0f с", code, ran)
        step = next_step(code, ran, stop_requested(stop_event), failures)
        if step.action == "exit":
            break
        if step.action == "wait_app":
            wait_other_copy(stop_event)
        failures, resume = step.failures, step.resume
        if step.warn:
            warn_user(ssd)
        if step.delay > RESTART_DELAY:
            log.warning("Неудачных запусков подряд: %d — следующая попытка через %.0f с", failures, step.delay)
        if stop_requested(stop_event, step.delay):
            break
    log.info("Запускатель остановлен")
    return 0


if __name__ == "__main__":
    sys.exit(main())
