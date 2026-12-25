"""Тесты: python -m unittest из папки проекта."""
import ctypes

from shadowmoses import winapi


def console_is_open() -> bool:
    """Программа консоли сейчас запущена: кнопка RESET (F23) за ней. Нажимать F23 нельзя — на экран выскочит её меню."""
    if not winapi.user32.RegisterHotKey(None, 1, 0, winapi.VK_F23):
        return True
    ctypes.windll.user32.UnregisterHotKey(None, 1)
    return False
