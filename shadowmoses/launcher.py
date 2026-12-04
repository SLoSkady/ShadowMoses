"""Shadow Moses — запускатель. Копируется на компьютер и стартует вместе с Windows.

Ждёт, пока подключат SSD консоли (ищет на всех дисках System\\library.json), и запускает
программу прямо с него. Если SSD отключили — снова ждёт. Файл не зависит от остальной
программы и работает, даже когда SSD не подключён.
"""

import ctypes
import logging
import string
import subprocess
import sys
import time
from ctypes import wintypes as wt
from logging.handlers import RotatingFileHandler
from pathlib import Path

MARKER = Path("System") / "library.json"
PYTHONW = Path("System") / "python" / "pythonw.exe"
EXIT_SSD_LOST = 10  # такой код возвращает программа, когда SSD пропал
POLL_SECONDS = 5
DRIVE_REMOVABLE, DRIVE_FIXED = 2, 3
ERROR_ALREADY_EXISTS = 183

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.GetLogicalDrives.argtypes = []
kernel32.GetLogicalDrives.restype = wt.DWORD
kernel32.GetDriveTypeW.argtypes = [wt.LPCWSTR]
kernel32.GetDriveTypeW.restype = wt.UINT
kernel32.SetErrorMode.argtypes = [wt.UINT]
kernel32.SetErrorMode.restype = wt.UINT
kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
kernel32.CreateMutexW.restype = wt.HANDLE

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


def main() -> int:
    kernel32.SetErrorMode(0x8001)  # без окон «вставьте диск» при опросе пустых картридеров
    handler = RotatingFileHandler(Path(__file__).with_name("launcher.log"), maxBytes=200_000, backupCount=1,
                                  encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)

    mutex = kernel32.CreateMutexW(None, False, "Local\\ShadowMoses.Launcher")  # noqa: F841 — держим до выхода
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        return 0

    log.info("Запускатель стартовал, жду SSD консоли")
    waiting_logged = False
    while True:
        ssd = find_ssd()
        if ssd is None:
            if not waiting_logged:
                log.info("SSD не подключён — проверяю каждые %d с", POLL_SECONDS)
                waiting_logged = True
            time.sleep(POLL_SECONDS)
            continue
        waiting_logged = False
        log.info("SSD найден: %s — запускаю программу", ssd)
        code = subprocess.call([str(ssd / PYTHONW), "-m", "shadowmoses"], cwd=str(ssd))
        log.info("Программа завершилась с кодом %s", code)
        if code != EXIT_SSD_LOST:
            return code
        time.sleep(3)


if __name__ == "__main__":
    sys.exit(main())
