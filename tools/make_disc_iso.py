"""Создать ISO-образы «дисков-ключей» для записи на CD-R или для проверки.

Примеры:
    py tools\\make_disc_iso.py MGS2 -o MGS2.iso
    py tools\\make_disc_iso.py --library "<SSD>\\System\\library.json" -o "<папка для образов>"
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shadowmoses.discimage import build_iso, readme_text, validate_label  # noqa: E402
from shadowmoses.library import Library  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="ISO-образы дисков для консоли Shadow Moses")
    parser.add_argument("label", nargs="?", help="метка одного диска, например MGS2")
    parser.add_argument("--title", default="", help="название игры для файла README на диске")
    parser.add_argument("--library", type=Path, help="создать образы для всех дисков из library.json")
    parser.add_argument("-o", "--output", type=Path, required=True, help="файл .iso или папка (с --library)")
    args = parser.parse_args()

    jobs: list[tuple[str, str, Path]] = []
    if args.library:
        library = Library.load(args.library, args.library.resolve().parents[1])
        args.output.mkdir(parents=True, exist_ok=True)
        for game in library.games:
            for disc in game.discs:
                title = f"{game.title} — диск {disc.number}" if game.multi_disc else game.title
                jobs.append((disc.label, title, args.output / f"{disc.label}.iso"))
    elif args.label:
        label = validate_label(args.label)
        jobs.append((label, args.title or label, args.output))
    else:
        parser.error("укажи метку диска или --library")

    for label, title, path in jobs:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(build_iso(label, {"README.TXT": readme_text(title, label)}))
        print(f"{path}  (метка {label})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
