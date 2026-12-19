"""Компоненты Windows, без которых часть игр не запустится на чистом компьютере, — проверка и установка.

Что нужно (по таблицам импорта exe игр и эмуляторов):
- Visual C++ 2015–2022 x64 — MGS4, PCSX2, DuckStation (у эмуляторов часть библиотек лежит рядом, но не все);
- DirectX 9.0c June 2010 (32-битные d3dx9_43, d3dx9_38, xinput1_3) — Rising, Dead Space, Dead Space 2.
Остальное (d3d11, d3dcompiler_47, xinput1_4, UCRT) уже есть в Windows 10/11.

    python -m shadowmoses.components           — проверить и показать, чего не хватает
    python -m shadowmoses.components install   — поставить из System\\redist (нужны права администратора)

Установщики — официальные, от Microsoft, лежат в System\\redist на SSD:
vc_redist.x64.exe, vc_redist.x86.exe, dx_jun2010.exe.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

WINDIR = Path(os.environ.get("SystemRoot", r"C:\Windows"))
SYS64 = WINDIR / "System32"      # программа консоли 64-битная — System32 здесь настоящий
SYS32 = WINDIR / "SysWOW64"      # 32-битные библиотеки (Rising, Dead Space)


@dataclass(frozen=True)
class Component:
    name: str
    files: tuple[Path, ...]
    games: str


COMPONENTS = (
    Component("Visual C++ 2015–2022 (x64)",
              (SYS64 / "msvcp140.dll", SYS64 / "vcruntime140_1.dll", SYS64 / "msvcp140_1.dll",
               SYS64 / "msvcp140_2.dll", SYS64 / "msvcp140_atomic_wait.dll"),
              "MGS4, эмуляторы PS1 и PS2"),
    Component("DirectX 9 (June 2010)",
              (SYS32 / "d3dx9_43.dll", SYS32 / "d3dx9_38.dll", SYS32 / "xinput1_3.dll"),
              "Metal Gear Rising, Dead Space, Dead Space 2"),
)

# коды выхода установщиков Microsoft, которые означают «всё в порядке»
OK_CODES = {0: "установлено", 1638: "уже стоит версия новее", 3010: "установлено, нужна перезагрузка",
            1641: "установлено, нужна перезагрузка"}


def missing(components=COMPONENTS, exists=Path.is_file) -> list[Component]:
    """Каких компонентов не хватает (на 32-битной Windows без SysWOW64 32-битные пути не проверяем)."""
    out = []
    for c in components:
        files = [f for f in c.files if not (f.parent == SYS32 and not SYS32.is_dir())]
        if any(not exists(f) for f in files):
            out.append(c)
    return out


def describe(lacking: list[Component]) -> str:
    return "; ".join(f"{c.name} — {c.games}" for c in lacking)


def run(cmd: list[str], what: str) -> bool:
    print(f"  {what}…", flush=True)
    try:
        code = subprocess.run(cmd, check=False).returncode
    except OSError as e:
        print(f"    ✘ не запустился: {e}")
        return False
    if code in OK_CODES:
        print(f"    ✔ {OK_CODES[code]}")
        return True
    print(f"    ✘ ошибка, код {code}")
    return False


def install(redist: Path) -> bool:
    """Поставить всё из папки redist и проверить, что библиотеки появились. True — всего хватает."""
    print("Установка компонентов для игр (официальные установщики Microsoft)\n")
    files = {"vc64": redist / "vc_redist.x64.exe", "vc86": redist / "vc_redist.x86.exe",
             "dx": redist / "dx_jun2010.exe"}
    lost = [p.name for p in files.values() if not p.is_file()]
    if lost:
        print(f"✘ В {redist} нет: {', '.join(lost)}")
    if files["vc64"].is_file():
        run([str(files["vc64"]), "/install", "/quiet", "/norestart"], "[1/3] Visual C++ x64")
    if files["vc86"].is_file():
        run([str(files["vc86"]), "/install", "/quiet", "/norestart"], "[2/3] Visual C++ x86")
    if files["dx"].is_file():
        temp = Path(tempfile.mkdtemp(prefix="dx_jun2010_"))
        try:
            # dx_jun2010.exe — самораспаковывающийся архив: /Q без вопросов, /T: куда распаковать
            run([str(files["dx"]), "/Q", f"/T:{temp}"], "[3/3] DirectX 9 — распаковка")
            setup = temp / "DXSETUP.exe"
            if setup.is_file():
                run([str(setup), "/silent"], "[3/3] DirectX 9 — установка (минута-две)")
            else:
                print("    ✘ DXSETUP.exe не распаковался")
        finally:
            shutil.rmtree(temp, ignore_errors=True)
    return report()


def report() -> bool:
    print("\nПроверка:")
    lacking = missing()
    for c in COMPONENTS:
        print(f"  {'✘ НЕ ХВАТАЕТ' if c in lacking else '✔ есть'}  {c.name}  ({c.games})")
    if lacking:
        print("\nЧего-то не хватает. Запустите установку ещё раз; если не помогло — перезагрузите компьютер.")
    else:
        print("\nВсё на месте — игры запустятся.")
    return not lacking


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass
    if argv and argv[0] == "install":
        redist = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parents[2] / "redist"
        return 0 if install(redist) else 1
    return 0 if report() else 1


if __name__ == "__main__":
    sys.exit(main())
