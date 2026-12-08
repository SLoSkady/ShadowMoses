"""Собрать переносную версию на SSD: Python, программа, файлы запуска, библиотеки Visual C++.

    py tools\\deploy.py --ssd "<папка SSD>" [--python-zip <python-3.12.8-embed-amd64.zip>]

1. Кладёт официальный «встраиваемый» Python с python.org в System\\python (проверяет подпись файлов).
2. Копирует программу в System\\app\\shadowmoses.
3. Создаёт в корне SSD «Запустить консоль.cmd», «Установить автозапуск.cmd», «Удалить автозапуск.cmd»
   и «Настроить гнёзда геймпадов.cmd».
4. Кладёт рядом с эмуляторами библиотеки Visual C++ (если их там ещё нет).
5. Проверяет список игр.

Перед копированием останавливает запускатель и программу (иначе запускатель перезапустит её
посреди копирования, на полуобновлённых файлах). Если на этом компьютере стоит автозапуск,
после копирования обновляет запускатель и запускает его снова.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from shadowmoses import install  # noqa: E402
from shadowmoses.library import Library, LibraryError  # noqa: E402
from shadowmoses.paths import Layout  # noqa: E402

PYTHON_VERSION = "3.12.8"
EMBED_URL = f"https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-embed-amd64.zip"
SIGNED_FILES = ("python.exe", "pythonw.exe", "python312.dll")
SIGNER = "Python Software Foundation"
# ..\app — папка с программой; import site выключен, как в обычном встраиваемом Python
PTH_TEXT = "python312.zip\n.\n..\\app\n\n# Uncomment to run site.main() automatically\n#import site\n"
VC_RUNTIME = ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll")
LAUNCHERS = {
    "Запустить консоль.cmd": "-m shadowmoses",
    "Установить автозапуск.cmd": "-m shadowmoses.install install",
    "Удалить автозапуск.cmd": "-m shadowmoses.install uninstall",
    "Настроить гнёзда геймпадов.cmd": "-m shadowmoses.padsetup",
}


def python_version(python_dir: Path) -> str | None:
    exe = python_dir / "python.exe"
    if not exe.is_file():
        return None
    result = subprocess.run([str(exe), "-c", "import sys; print(sys.version.split()[0])"],
                            capture_output=True, text=True, check=False)
    return result.stdout.strip() or None


def signature(path: Path) -> str:
    """«Статус|Владелец сертификата» цифровой подписи файла."""
    literal = "'" + str(path).replace("'", "''") + "'"
    script = f"$s = Get-AuthenticodeSignature -LiteralPath {literal}; \"$($s.Status)|$($s.SignerCertificate.Subject)\""
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, text=True, check=False)
    return result.stdout.strip()


def ensure_python(system: Path, zip_path: Path | None) -> None:
    target = system / "python"
    if python_version(target) == PYTHON_VERSION:
        print(f"Python {PYTHON_VERSION} уже лежит на SSD")
    else:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            if zip_path is None:
                zip_path = tmp_dir / "python-embed.zip"
                print(f"Скачиваю {EMBED_URL}")
                request = urllib.request.Request(EMBED_URL, headers={"User-Agent": "ShadowMoses-deploy"})
                with urllib.request.urlopen(request, timeout=120) as response, open(zip_path, "wb") as out:
                    shutil.copyfileobj(response, out)
            unpacked = tmp_dir / "python"
            with zipfile.ZipFile(zip_path) as archive:
                archive.extractall(unpacked)
            for name in SIGNED_FILES:
                signed = signature(unpacked / name)
                if not signed.startswith("Valid|") or SIGNER not in signed:
                    raise SystemExit(f"Подпись {name} не прошла проверку ({signed}) — файл не ставлю")
            print(f"Подписи {', '.join(SIGNED_FILES)} в порядке ({SIGNER})")
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(unpacked, target)
        print(f"Python {PYTHON_VERSION} положен в {target}")
    (target / "python312._pth").write_text(PTH_TEXT, encoding="utf-8")


def copy_app(system: Path) -> None:
    target = system / "app" / "shadowmoses"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(REPO / "shadowmoses", target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    print(f"Программа скопирована в {target}")


def write_launchers(root: Path) -> None:
    for name, arguments in LAUNCHERS.items():
        line = f'@start "" "%~dp0System\\python\\pythonw.exe" {arguments}\r\n'
        (root / name).write_bytes(line.encode("ascii"))
        print(f"Создан {root / name}")


def copy_vc_runtime(root: Path) -> None:
    system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    emulators = root / "Emulators"
    folders = sorted(p for p in emulators.iterdir() if p.is_dir()) if emulators.is_dir() else []
    for folder in folders:
        if not any(folder.glob("*.exe")):
            continue
        for dll in VC_RUNTIME:
            if not (folder / dll).exists():
                shutil.copy2(system32 / dll, folder / dll)
                print(f"Скопирован {dll} → {folder.name}")


def check_library(root: Path) -> None:
    try:
        library = Library.load(Layout(root).library_file, root)
    except LibraryError as e:
        print(f"Ошибка в library.json: {e}")
        return
    missing = library.missing_files()
    print(f"Игр в списке: {len(library.games)}, не хватает образов: {len(missing)}")
    for path in missing:
        print(f"  нет файла: {path}")


def restart_autostart() -> None:
    """Автозапуск стоит на этом компьютере — положить новый запускатель и запустить его."""
    folder = install.install_dir()
    if install.get_autostart() is None or not (folder / "python" / "pythonw.exe").is_file():
        return
    shutil.copy2(install.LAUNCHER_SOURCE, folder / "launcher.pyw")
    subprocess.Popen([str(folder / "python" / "pythonw.exe"), str(folder / "launcher.pyw")], cwd=str(folder),
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP, close_fds=True)
    print(f"Запускатель обновлён и запущен: {folder}")


def main() -> int:
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Переносная версия Shadow Moses на SSD")
    parser.add_argument("--ssd", type=Path, required=True, help="корень SSD (папка, где лежит System)")
    parser.add_argument("--python-zip", type=Path, help="уже скачанный python-*-embed-amd64.zip")
    args = parser.parse_args()

    root = args.ssd.resolve()
    layout = Layout(root)
    if not layout.library_file.is_file():
        print(f"Нет {layout.library_file}: сначала создай список игр (пример — library.example.json)")
        return 1
    install.stop_running()
    ensure_python(layout.system, args.python_zip)
    copy_app(layout.system)
    write_launchers(root)
    copy_vc_runtime(root)
    check_library(root)
    restart_autostart()
    print("Готово")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
