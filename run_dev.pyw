"""Запуск программы прямо из папки проекта (для проверки на этом компьютере).

Путь к SSD берётся из файла dev_root.txt рядом (одна строка). Если файла нет — программа ищет SSD сама.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from shadowmoses.app import main  # noqa: E402

root_file = HERE / "dev_root.txt"
args = ["--root", root_file.read_text(encoding="utf-8-sig").strip()] if root_file.is_file() else []
raise SystemExit(main(args + sys.argv[1:]))
