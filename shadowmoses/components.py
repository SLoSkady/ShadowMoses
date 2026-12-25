"""Компоненты Windows, без которых часть игр не запустится на чистом компьютере, — проверка и установка.

Что нужно (по таблицам импорта, манифестам и классам COM в exe игр и эмуляторов):
- Visual C++ 2015–2022 x64 не старше 14.29 — MGS4, PCSX2, DuckStation (у эмуляторов своя копия лежит рядом с exe);
- DirectX 9.0c June 2010, 32-битный: библиотеки d3dx9_43, d3dx9_38, xinput1_3 и звук XAudio 2.1 и 2.7,
  XACT 3.1 и 3.7 — Metal Gear Rising, Dead Space, Dead Space 2;
- запись в реестре с языком — Dead Space 2 (обычно её создаёт установщик игры, а у нас игра просто лежит на SSD).
Остальное (d3d11, d3dcompiler_47, xinput1_4, UCRT) уже есть в Windows 10/11.

    python -m shadowmoses.components                    — проверить и показать, чего не хватает
    python -m shadowmoses.components install            — поставить недостающее (Windows спросит разрешение)
    python -m shadowmoses.components install --force    — поставить всё заново, даже если уже стоит

Установщики — официальные, от Microsoft, лежат в System\\redist на SSD, интернет не нужен: vc_redist.x64.exe,
vc_redist.x86.exe и папка directx (распакованный DirectX End-User Runtime June 2010).

Запасной комплект — System\\redist\\dx9: те же 32-битные библиотеки DirectX 9 отдельными файлами. Если кнопку
не нажали или DirectX почему-то не встал, 32-битная ПК-игра на время запуска получает их оттуда (lend, take_back).
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
import sys
import time
import winreg
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import winapi
from .paths import Layout, RootNotFound, find_root

log = logging.getLogger(__name__)

WINDIR = Path(os.environ.get("SystemRoot", r"C:\Windows"))
SYS64 = WINDIR / "System32"      # программа консоли 64-битная — System32 здесь настоящий
SYS32 = WINDIR / "SysWOW64"      # 32-битные библиотеки (Rising, Dead Space)

# Звук DirectX 9 игры находят не по имени файла, а по номеру класса COM в реестре: номер → библиотека.
SOUND = {
    "{5a508685-a254-4fba-9b82-9a24b00306af}": "XAudio2_7.dll",      # Rising, Dead Space 2
    "{6a93130e-1d53-41d1-a9cf-e758800bb179}": "XAudio2_7.dll",      # эхо
    "{cac1105f-619b-4d04-831a-44e1cbf12d57}": "XAudio2_7.dll",      # уровень громкости
    "{bcc782bc-6492-4c22-8c35-f5d72fe73c6e}": "xactengine3_7.dll",
    "{e21a7345-eb21-468e-be50-804db97cf708}": "XAudio2_1.dll",      # Dead Space
    "{f4769300-b949-4df9-b333-00d33932e9a6}": "XAudio2_1.dll",
    "{c1e3f122-a2ea-442c-854f-20d98f8357a1}": "XAudio2_1.dll",
    "{962f5027-99be-4692-a468-85802cf8de61}": "xactengine3_1.dll",
}


@dataclass(frozen=True)
class Component:
    name: str
    files: tuple[Path, ...]
    games: str
    version: tuple[int, ...] = ()    # библиотеки не старше этой версии
    classes: tuple[str, ...] = ()    # 32-битные классы COM, которые должны быть в реестре


VC64 = Component("Visual C++ 2015–2022 (x64)",
                 (SYS64 / "msvcp140.dll", SYS64 / "vcruntime140.dll", SYS64 / "vcruntime140_1.dll",
                  SYS64 / "msvcp140_1.dll", SYS64 / "msvcp140_2.dll", SYS64 / "msvcp140_atomic_wait.dll"),
                 "Metal Gear Solid 4", version=(14, 29))
VC86 = Component("Visual C++ 2015–2022 (x86)", (SYS32 / "msvcp140.dll", SYS32 / "vcruntime140.dll"),
                 "на всякий случай", version=(14, 29))
DIRECTX = Component("DirectX 9 (June 2010)",
                    (SYS32 / "d3dx9_43.dll", SYS32 / "d3dx9_38.dll", SYS32 / "xinput1_3.dll"),
                    "Metal Gear Rising, Dead Space, Dead Space 2", classes=tuple(SOUND))
COMPONENTS = (VC64, DIRECTX)     # без чего игры не запустятся
EXTRA = (VC86,)                  # играм консоли не нужно, но ставим за компанию


@dataclass(frozen=True)
class RegistryValue:
    """Значение, которое игра ждёт в реестре (32-битная ветка HKLM)."""

    key: str
    value_name: str
    value: str
    games: str

    @property
    def name(self) -> str:
        return "запись в реестре"


REGISTRY = (
    RegistryValue(r"SOFTWARE\EA Games\Dead Space 2", "Locale", "ru_RU", "язык Dead Space 2"),
)


# --- проверка -----------------------------------------------------------------

def class_file(clsid: str, hive=winreg.HKEY_LOCAL_MACHINE) -> Path | None:
    """Какой библиотеке Windows поручила 32-битный класс COM. None — класс не записан."""
    try:
        with winreg.OpenKey(hive, rf"SOFTWARE\Classes\CLSID\{clsid}\InProcServer32", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_32KEY) as key:
            path = Path(os.path.expandvars(str(winreg.QueryValueEx(key, "")[0])))
    except OSError:
        return None
    return SYS32 / path.name if path.parent == SYS64 else path  # 32-битный установщик зовёт SysWOW64 System32


def lacks(component: Component, exists: Callable[[Path], bool] = Path.is_file,
          version: Callable[[Path], tuple] = winapi.file_version,
          handler: Callable[[str], Path | None] = class_file) -> list[str]:
    """Чего именно не хватает компоненту — словами. Пусто — всё на месте."""
    out = []
    for f in component.files:
        if f.parent == SYS32 and not SYS32.is_dir():
            continue  # 32-битная Windows
        if not exists(f):
            out.append(f"нет {f.name}")
        elif component.version and version(f)[:len(component.version)] < component.version:
            out.append(f"{f.name} старой версии {'.'.join(map(str, version(f)[:2]))}")
    lost = set()
    for clsid in component.classes:
        path = handler(clsid)
        if path is None or not exists(path):
            lost.add(SOUND.get(clsid, clsid))
    return out + [f"не подключён звук {name}" for name in sorted(lost)]


def missing(components=COMPONENTS, **look) -> list[Component]:
    """Каких компонентов не хватает в Windows."""
    return [c for c in components if lacks(c, **look)]


def missing_registry(values=REGISTRY, hive=winreg.HKEY_LOCAL_MACHINE) -> list[RegistryValue]:
    out = []
    for v in values:
        try:
            with winreg.OpenKey(hive, v.key, 0, winreg.KEY_READ | winreg.KEY_WOW64_32KEY) as key:
                winreg.QueryValueEx(key, v.value_name)
        except OSError:
            out.append(v)
    return out


def describe(lacking: list[Component | RegistryValue]) -> str:
    return "; ".join(f"{c.name} — {c.games}" for c in lacking)


# --- запасной комплект DirectX 9 ------------------------------------------------

def is_32bit(exe: Path) -> bool:
    with open(exe, "rb") as f:
        head = f.read(4096)
    pe = int.from_bytes(head[60:64], "little")
    return head[pe:pe + 6] == b"PE\0\0\x4c\x01"


def lend(system: Path, exe: Path, hive=winreg.HKEY_CURRENT_USER, **look) -> dict[str, str] | None:
    """Окружение для ПК-игры, если DirectX 9 в Windows не стоит: библиотеки возьмутся из System\\redist\\dx9.

    None — вмешиваться не нужно: DirectX стоит, игра 64-битная или запасного комплекта нет.
    Папка комплекта дописывается в конец PATH (там Windows ищет библиотеки в последнюю очередь), а звук на время
    игры записывается в реестр текущего пользователя — прав администратора для этого не нужно.
    """
    kit = system / "redist" / "dx9"
    if not kit.is_dir() or not is_32bit(exe):
        return None
    lost = lacks(DIRECTX, **look)
    if not lost:
        return None
    for clsid, dll in SOUND.items():
        if not (kit / dll).is_file():
            continue
        with winreg.CreateKeyEx(hive, rf"Software\Classes\CLSID\{clsid}\InProcServer32", 0,
                                winreg.KEY_WRITE | winreg.KEY_WOW64_32KEY) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(kit / dll))
            winreg.SetValueEx(key, "ThreadingModel", 0, winreg.REG_SZ, "Both")
    log.warning("DirectX 9 в Windows не хватает (%s) — %s берёт запасной комплект из %s", ", ".join(lost), exe.name, kit)
    return {**os.environ, "PATH": f"{os.environ.get('PATH', '')};{kit}"}


def take_back(hive=winreg.HKEY_CURRENT_USER) -> int:
    """Убрать из реестра записи запасного комплекта: после игры и при старте программы. Чужие записи не трогаем."""
    count = 0
    for clsid, dll in SOUND.items():
        path = class_file(clsid, hive)
        if path is None or [p.lower() for p in path.parts[-3:]] != ["redist", "dx9", dll.lower()]:
            continue
        for key in (rf"Software\Classes\CLSID\{clsid}\InProcServer32", rf"Software\Classes\CLSID\{clsid}"):
            winreg.DeleteKeyEx(hive, key, winreg.KEY_WOW64_32KEY)
        count += 1
    return count


# --- установка ------------------------------------------------------------------

DONE, RESTART = "готово", "готово, но нужна перезагрузка"
VC_GOOD = {0: DONE, 1638: "уже стоит версия новее", 3010: RESTART, 1641: RESTART}
DX_GOOD = {0: DONE, 1: RESTART}
BUSY = 1618
WHY = {  # что значат остальные коды выхода установщиков Microsoft
    2: "нет файла установщика", 5: "не хватило прав администратора", 112: "на диске C: нет места",
    1602: "установку отменили", 1603: "ошибка установщика Windows", BUSY: "Windows занята другой установкой",
    1625: "запрещено политикой Windows", 1925: "не хватило прав администратора",
    -1: "не подходит к этой версии Windows", -2: "не нашлись файлы DirectX", -5: "не скопировались файлы",
    -6: "на диске C: нет места", -9: "внутренняя ошибка установщика DirectX", -11: "незнакомая версия Windows",
    -14: "уже стоит версия новее", -15: "не хватило прав администратора",
    -20: "файлы DirectX заняты другой программой", -21: "Windows не доверяет подписи файлов DirectX",
}
LIMIT = 900.0       # больше 15 минут установщик не ждём
SMART_APP = r"SYSTEM\CurrentControlSet\Control\CI\Policy"
GREEN, YELLOW, RED = 10, 14, 12


@dataclass(frozen=True)
class Step:
    title: str
    component: Component
    command: tuple[str, ...]         # файл в папке redist и его параметры
    good: dict[int, str]             # коды выхода, при которых всё хорошо


STEPS = (
    Step("Visual C++ для 64-битных игр", VC64, ("vc_redist.x64.exe", "/install", "/quiet", "/norestart"), VC_GOOD),
    Step("Visual C++ для 32-битных игр", VC86, ("vc_redist.x86.exe", "/install", "/quiet", "/norestart"), VC_GOOD),
    Step("DirectX 9", DIRECTX, (r"directx\DXSETUP.exe", "/silent"), DX_GOOD),
)

_journal: Path | None = None


def note(text: str, end: str = "\n") -> None:
    """Только в журнал (System\\logs\\components.log)."""
    if _journal is not None:
        try:
            with open(_journal, "a", encoding="utf-8") as f:
                f.write(text + end)
        except OSError:
            pass


def say(text: str = "", end: str = "\n", color: int | None = None) -> None:
    """В окно и в журнал."""
    if color is not None:
        winapi.console_color(color)
    print(text, end=end, flush=True)
    if color is not None:
        winapi.console_color()
    note(text, end)


def open_journal(folder: Path) -> None:
    global _journal
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "components.log"
        if path.is_file() and path.stat().st_size > 200_000:
            path.unlink()
        _journal = path
    except OSError:
        _journal = None
    note(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')}  {platform.platform()}  "
         f"администратор: {'да' if winapi.is_admin() else 'нет'}")


def plain_code(code: int) -> int:
    """Код выхода в привычном виде: 4294967287 → -9, 0x80070666 → 1638."""
    if code & 0xFFFF0000 == 0x80070000:
        return code & 0xFFFF
    return code - 2 ** 32 if code >= 2 ** 31 else code


def run(command: list[str], limit: float = LIMIT, tick: float = 3.0) -> int | None:
    """Запустить установщик и дождаться его, печатая точки. None — не закончил за limit секунд."""
    process = subprocess.Popen(command, cwd=str(Path(command[0]).parent), stdin=subprocess.DEVNULL)
    start = time.monotonic()
    while True:
        try:
            return plain_code(process.wait(tick))
        except subprocess.TimeoutExpired:
            if time.monotonic() - start >= limit:
                return None
            say(".", end="")


def install_step(step: Step, redist: Path, retries: int = 10, pause: float = 15.0) -> str:
    """Поставить один компонент. Возвращает, чем кончилось: DONE, RESTART, другое «хорошо» или «» — не вышло."""
    setup = redist / step.command[0]
    if not setup.is_file():
        say(f"не вышло: нет файла {setup}", color=RED)
        return ""
    start = time.monotonic()
    for attempt in range(retries + 1):
        try:
            code = run([str(setup), *step.command[1:]])
        except OSError as e:
            say(f" не вышло: {e}", color=RED)
            return ""
        if code != BUSY or attempt == retries:
            break
        if attempt == 0:
            say(" Windows занята другой установкой, жду", end="")
        time.sleep(pause)
    took = f"{time.monotonic() - start:.0f} с"
    if code in step.good:
        say(f" {step.good[code]} ({took})")
        return step.good[code]
    if code is None:
        say(f" не вышло: установщик не ответил за {LIMIT / 60:.0f} минут", color=RED)
    else:
        say(f" не вышло: {WHY.get(code, 'установщик сообщил об ошибке')} (код {code}, {took})", color=RED)
    return ""


def write_registry(values=REGISTRY, hive=winreg.HKEY_LOCAL_MACHINE) -> None:
    """Добавить недостающие записи. Уже существующие не трогаем: игра могла быть установлена по-настоящему."""
    for v in missing_registry(values, hive):
        say(f"  Запись в реестре: {v.games} … ", end="")
        try:
            with winreg.CreateKeyEx(hive, v.key, 0, winreg.KEY_WRITE | winreg.KEY_WOW64_32KEY) as key:
                winreg.SetValueEx(key, v.value_name, 0, winreg.REG_SZ, v.value)
            say(DONE)
        except OSError as e:
            say(f"не вышло: {e}", color=RED)


def directx_log(lines: int = 25) -> str:
    """Конец журнала самого DirectX — пригодится, если он не встал."""
    for path in (WINDIR / "Logs" / "DirectX.log", WINDIR / "DirectX.log"):
        try:
            return "\n".join(path.read_text(encoding="mbcs", errors="replace").splitlines()[-lines:])
        except OSError:
            continue
    return ""


def install(redist: Path, force: bool = False) -> bool:
    """Поставить всё, чего не хватает, из папки redist и проверить результат. True — всего хватает."""
    say("  Ставлю официальные библиотеки Microsoft с накопителя консоли, интернет не нужен.")
    say("  Обычно это 1–3 минуты. Окно само не закроется — дождитесь надписи «Готово».\n")
    if shutil.disk_usage(WINDIR.anchor).free < 1 << 30:
        say(f"  На диске {WINDIR.anchor[:2]} меньше 1 ГБ свободного места — его может не хватить.\n", color=YELLOW)
    results = []
    for number, step in enumerate(STEPS, 1):
        before = lacks(step.component)
        say(f"  [{number}/{len(STEPS)}] {step.title} … ", end="")
        if not before and not force:
            say("уже стоит")
            continue
        results.append(install_step(step, redist))
        after = lacks(step.component)
        note(f"        было: {', '.join(before) or 'всё есть'}; стало: {', '.join(after) or 'всё есть'}")
        if step.component is DIRECTX and after:
            note(directx_log())
    write_registry()
    return report(restart=RESTART in results, kit=(redist / "dx9").is_dir())


def report(restart: bool = False, kit: bool = False) -> bool:
    """Проверить и сказать человеческим языком, чем всё кончилось."""
    say("\n  Проверка:")
    lost = {c: lacks(c) for c in COMPONENTS}
    for c, what in lost.items():
        say(f"    {'НЕТ ' if what else 'есть'}  {c.name} — {c.games}{': ' + ', '.join(what) if what else ''}",
            color=RED if what else None)
    values = missing_registry()
    for v in REGISTRY:
        say(f"    {'НЕТ ' if v in values else 'есть'}  Запись в реестре — {v.games}", color=RED if v in values else None)
    fine = not values and not any(lost.values())
    say()
    if fine and restart:
        say("  ГОТОВО. Windows просит перезагрузку: перезагрузите компьютер — и можно играть.", color=YELLOW)
    elif fine:
        say("  ГОТОВО. Всё на месте, игры запустятся.", color=GREEN)
    elif restart:
        say("  ПОЧТИ ГОТОВО. Перезагрузите компьютер и запустите эту кнопку ещё раз — она всё перепроверит.", color=YELLOW)
    else:
        say("  ВСТАЛО НЕ ВСЁ. Перезагрузите компьютер и запустите эту кнопку ещё раз.", color=RED)
        if lost[DIRECTX] and kit:
            say("  Играть можно и сейчас: недостающее игры возьмут из запасного комплекта на накопителе.")
        if _journal is not None:
            say(f"  Подробности: {_journal}")
    if smart_app_control():
        say("\n  ВНИМАНИЕ: в этой Windows 11 включено «Интеллектуальное управление приложениями» — оно может не дать\n"
            "  запуститься играм и эмуляторам. Если так и вышло, выключите его: «Безопасность Windows» →\n"
            "  «Управление приложениями и браузером» → «Интеллектуальное управление приложениями».", color=YELLOW)
    return fine


def smart_app_control() -> bool:
    """Включён ли в Windows 11 Smart App Control: он молча блокирует программы без известной подписи."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, SMART_APP) as key:
            return winreg.QueryValueEx(key, "VerifiedAndReputablePolicyState")[0] == 1
    except OSError:
        return False


# --- кнопка «Установить компоненты для игр.cmd» -----------------------------------

def wait_enter(text: str = "\n  Нажмите Enter, чтобы закрыть окно. ") -> None:
    try:
        input(text)
    except (EOFError, KeyboardInterrupt):
        pass


def ask_permission(arguments: list[str]) -> None:
    """Открыть второе окно — с правами администратора. Это окно ждёт только, чтобы оно точно открылось."""
    say("  Сейчас Windows спросит разрешение для программы «Python» — нажмите «Да».")
    try:
        process = winapi.run_as_admin(sys.executable, ["-m", "shadowmoses.components", *arguments, "--elevated"],
                                      os.getcwd())
    except OSError as e:
        if e.winerror == winapi.ERROR_CANCELLED:
            say("\n  Разрешение не дали, поэтому ничего не поставлено.\n"
                "  Запустите кнопку ещё раз и в окне Windows нажмите «Да».", color=YELLOW)
        else:
            say(f"\n  Windows не дала запустить установку: {e}", color=RED)
        wait_enter()
        return
    say("  Установка идёт в новом окне.")
    code = winapi.wait_process(process, 5.0)
    winapi.close_handle(process)
    if code:  # новое окно закрылось само, не дойдя до «Нажмите Enter»
        say(f"\n  Новое окно сразу закрылось (код {plain_code(code)}). Попробуйте ещё раз: правой кнопкой по файлу →\n"
            "  «Запуск от имени администратора».", color=RED)
        wait_enter()


def button(arguments: list[str]) -> None:
    """Всё, что происходит после двойного щелчка по кнопке. Окно в любом случае ждёт Enter."""
    winapi.prepare_console("Shadow Moses — компоненты для игр")
    say("\n  Shadow Moses — компоненты Windows для игр\n")
    layout = Layout(find_root())
    redist = next((Path(a) for a in arguments if not a.startswith("-")), layout.system / "redist")
    force, elevated = "--force" in arguments, "--elevated" in arguments
    if not force and not missing(COMPONENTS + EXTRA) and not missing_registry():
        say("  Всё уже стоит, ставить ничего не нужно.")
        report()
        wait_enter()
        return
    if not winapi.is_admin():
        if elevated:  # второй раз не спрашиваем, иначе окна открывались бы без конца
            say("  Windows не дала прав администратора, без них поставить ничего нельзя.", color=RED)
            wait_enter()
            return
        ask_permission(["install", *arguments])
        return
    once = winapi.SingleInstance("Local\\ShadowMosesComponents")
    if once.already_running:
        say("  Установка уже идёт в другом окне — дождитесь её.", color=YELLOW)
    else:
        open_journal(layout.logs)
        install(redist, force)
        note(f"закончено {time.strftime('%H:%M:%S')}")
    once.release()
    wait_enter()


def main(argv: list[str] | None = None) -> int:
    """0 — всё показано, окно можно закрывать; иначе «Установить компоненты для игр.cmd» оставит его открытым."""
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        if not sys.stdout.isatty():
            sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass
    if "install" not in argv:
        return 0 if report() else 1
    argv.remove("install")
    try:
        button(argv)
    except RootNotFound as e:
        say(f"  {e}", color=RED)
        wait_enter()
    except Exception as e:  # noqa: BLE001 — окно не должно пропасть вместе с ошибкой
        import traceback
        note(traceback.format_exc())
        say(f"\n  Что-то пошло не так: {type(e).__name__}: {e}\n  Сфотографируйте это окно.", color=RED)
        wait_enter()
    return 0


if __name__ == "__main__":
    sys.exit(main())
