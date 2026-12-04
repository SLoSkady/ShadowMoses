"""Аккуратная правка ini-файлов эмуляторов: меняем только нужные строки, остальное не трогаем."""

from __future__ import annotations

import os
import re
from pathlib import Path

_SECTION = re.compile(r"^\s*\[(?P<name>[^\]]+)\]\s*$")
_KEY = re.compile(r"^\s*(?P<key>[^=;#\[\s][^=]*?)\s*=(?P<value>.*)$")


class IniFile:
    def __init__(self, path: Path, text: str = ""):
        self.path = path
        self._newline = "\r\n" if "\r\n" in text else "\n"
        self._lines = text.splitlines()
        self._changed = False

    @classmethod
    def load(cls, path: Path) -> "IniFile":
        # read_bytes, а не read_text: read_text превращает \r\n в \n, и мы бы потеряли стиль переносов файла
        text = path.read_bytes().decode("utf-8-sig") if path.is_file() else ""
        return cls(path, text)

    @property
    def changed(self) -> bool:
        return self._changed

    def _section_range(self, section: str) -> tuple[int, int] | None:
        start = None
        for i, line in enumerate(self._lines):
            match = _SECTION.match(line)
            if match:
                if start is not None:
                    return start, i
                if match.group("name").strip() == section:
                    start = i + 1
        return (start, len(self._lines)) if start is not None else None

    def get(self, section: str, key: str) -> str | None:
        found = self._section_range(section)
        if found is None:
            return None
        for i in range(*found):
            match = _KEY.match(self._lines[i])
            if match and match.group("key").strip() == key:
                return match.group("value").strip()
        return None

    def set(self, section: str, key: str, value: object) -> bool:
        """Записать значение. Возвращает True, если что-то изменилось."""
        if isinstance(value, bool):
            value = "true" if value else "false"
        value = str(value)
        new_line = f"{key} = {value}"
        found = self._section_range(section)
        if found is None:
            if self._lines and self._lines[-1].strip():
                self._lines.append("")
            self._lines += [f"[{section}]", new_line]
            self._changed = True
            return True
        start, end = found
        last_content = start - 1
        for i in range(start, end):
            line = self._lines[i]
            match = _KEY.match(line)
            if match and match.group("key").strip() == key:
                if match.group("value").strip() == value:
                    return False
                self._lines[i] = new_line
                self._changed = True
                return True
            if line.strip():
                last_content = i
        self._lines.insert(last_content + 1, new_line)
        self._changed = True
        return True

    def save(self) -> bool:
        """Сохранить, только если были изменения. Пишем через временный файл, чтобы не испортить настройки."""
        if not self._changed:
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(self._newline.join(self._lines) + self._newline, encoding="utf-8", newline="")
        os.replace(tmp, self.path)
        self._changed = False
        return True
