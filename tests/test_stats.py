import tempfile
import unittest
from pathlib import Path

from shadowmoses.console import Console, DiscInserted, ExitRequested, OpenHome
from shadowmoses.library import Library
from shadowmoses.stats import StatsStore, duration


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class StatsStoreTests(unittest.TestCase):
    def test_counts_time_without_pauses_and_saves(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stats.json"
            clock = Clock()
            stats = StatsStore(path, clock=clock)
            stats.start("mgs3", "MGS3")
            clock.t += 600
            stats.pause()
            clock.t += 300                      # меню поверх игры — не считается
            stats.resume()
            clock.t += 60
            stats.stop()
            again = StatsStore(path, clock=clock)
            (game_id, entry), = again.items()
            self.assertEqual((game_id, round(entry["seconds"]), entry["launches"]), ("mgs3", 660, 1))
            again.reset("mgs3")
            self.assertEqual(again.items(), [])

    def test_reset_running_game_keeps_counting(self):
        clock = Clock()
        stats = StatsStore(None, clock=clock)
        stats.start("a", "A")
        clock.t += 100
        stats.reset("a")
        clock.t += 50
        self.assertEqual(round(stats.items()[0][1]["seconds"]), 50)

    def test_duration(self):
        self.assertEqual(duration(30), "меньше минуты")
        self.assertEqual(duration(35 * 60), "35 мин")
        self.assertEqual(duration(14 * 3600 + 20 * 60), "14 ч 20 мин")
        self.assertEqual(duration(2 * 3600), "2 ч")


class StatsMenuTests(unittest.TestCase):
    def test_menu_lists_games_and_resets_with_confirmation(self):
        from tests.test_console import FakeEmulators
        lib = Library.from_dict({"games": [
            {"id": "mgs2", "title": "MGS2", "platform": "ps2", "discs": [{"label": "MGS2", "image": "a.iso"}]},
        ]}, Path("C:/ssd"))
        clock = Clock()
        stats = StatsStore(None, clock=clock)
        asked = []
        answers = []

        def menu(title, items, adjust=None, hints=None, triangle=False, cross=False, item_hints=None, **_boxes):
            asked.append((title, items, console.describe(title, items)))
            return answers.pop(0)

        console = Console(lib, FakeEmulators(), watch_process=lambda s: None, menu=menu, stats=stats)
        console.handle(DiscInserted("E:", "MGS2"))
        clock.t += 3 * 3600
        console.handle(ExitRequested("тест"))
        self.assertEqual(console.home_items()[1][1], "Статистика")
        # главное меню → Статистика → ✕ на MGS2 (ничего) → △ на MGS2 → «Нет» → △ → «Да, обнулить» → назад → закрыть
        # (строка 0 — «Снимки экрана», 1 — «Всего», 2 — MGS2)
        answers[:] = [1, 2, 1002, 0, 1002, 1, None, None]
        console.handle(OpenHome("RESET"))
        stats_screen = asked[1]
        self.assertEqual(stats_screen[1], ["Снимки экрана", "Всего  · 3 ч", "MGS2  · 3 ч"])
        self.assertTrue(stats_screen[2][2].startswith("Запусков: 1"))
        self.assertEqual(asked[2][0], "Статистика")       # ✕ — ничего не обнулило
        self.assertEqual(asked[3][0], "Обнулить «MGS2»?")
        self.assertEqual(asked[-2][1], ["Снимки экрана", "Пока ничего не сыграно"])

    def test_screenshots_entry_opens_gallery(self):
        from tests.test_console import FakeEmulators
        lib = Library.from_dict({"games": [
            {"id": "mgs2", "title": "MGS2", "platform": "ps2", "discs": [{"label": "MGS2", "image": "a.iso"}]},
        ]}, Path("C:/ssd"))
        stats = StatsStore(None, clock=Clock())
        asked, opened, answers = [], [], []
        count = {"n": 0}

        def menu(title, items, adjust=None, hints=None, triangle=False, cross=False, item_hints=None, **_boxes):
            asked.append((title, items, console.describe(title, items), cross))
            hinted.append(item_hints)
            return answers.pop(0)

        hinted = []

        console = Console(lib, FakeEmulators(), watch_process=lambda s: None, menu=menu, stats=stats,
                          gallery=lambda: opened.append(1), shot_count=lambda title: count["n"])
        # снимков нет: ✕ всё равно открывает вкладку (там «Снимков пока нет»), △ ничего не делает
        answers[:] = [1, 0, 1000, None, None]
        console.handle(OpenHome("RESET"))
        self.assertEqual(opened, [1])
        self.assertEqual(asked[1][1][0], "Снимки экрана")
        self.assertIn("SELECT + R1", asked[1][2][0])
        # три снимка: строка с числом, ✕ открывает сетку
        count["n"] = 3
        asked.clear()
        hinted.clear()
        answers[:] = [1, 0, None, None]
        console.handle(OpenHome("RESET"))
        self.assertEqual(opened, [1, 1])
        self.assertEqual(asked[1][1][0], "Снимки экрана  · 3")
        self.assertTrue(asked[1][2][0].startswith("3 снимка"))
        self.assertTrue(asked[1][3])
        # подсказки кнопок — свои у каждой строки: у снимков «удалить все», у «Пока ничего не сыграно» — только назад
        self.assertIn(("удалить все", "triangle"), hinted[1][0])
        self.assertEqual(hinted[1][1], [("назад", "circle")])

    def test_total_row_opens_totals(self):
        from tests.test_console import FakeEmulators
        lib = Library.from_dict({"games": [
            {"id": "mgs2", "title": "MGS2", "platform": "ps2", "discs": [{"label": "MGS2", "image": "a.iso"}]},
        ]}, Path("C:/ssd"))
        clock = Clock()
        stats = StatsStore(None, clock=clock)
        opened, answers, hinted = [], [], []

        def menu(title, items, **kw):
            hinted.append(kw.get("item_hints"))
            return answers.pop(0)

        console = Console(lib, FakeEmulators(), watch_process=lambda s: None, stats=stats,
                          menu=menu, totals=lambda: opened.append("totals"))
        console.handle(DiscInserted("E:", "MGS2"))
        clock.t += 600
        console.handle(ExitRequested("тест"))
        answers[:] = [1, 1, None, None]  # главное → Статистика → ✕ на «Всего» → назад → закрыть
        console.handle(OpenHome("RESET"))
        self.assertEqual(opened, ["totals"])
        per_item = hinted[1]                                   # снимки, «Всего», MGS2
        self.assertIn(("подробнее", "cross"), per_item[1])
        self.assertIn(("обнулить всё", "triangle"), per_item[1])
        self.assertIn(("обнулить", "triangle"), per_item[2])
        self.assertFalse(any(icon == "cross" for _w, icon in per_item[2]))  # ✕ на игре ничего не делает

    def test_triangle_on_screenshots_deletes_all_after_confirmation(self):
        from tests.test_console import FakeEmulators
        lib = Library.from_dict({"games": [
            {"id": "mgs2", "title": "MGS2", "platform": "ps2", "discs": [{"label": "MGS2", "image": "a.iso"}]},
        ]}, Path("C:/ssd"))
        asked, deleted, answers = [], [], []
        count = {"n": 3}

        def menu(title, items, **kw):
            asked.append(title)
            return answers.pop(0)

        def delete():
            deleted.append(1)
            count["n"] = 0

        console = Console(lib, FakeEmulators(), watch_process=lambda s: None, menu=menu,
                          stats=StatsStore(None, clock=Clock()), shot_count=lambda title: count["n"],
                          delete_shots=delete)
        # главное → Статистика → △ на «Снимках» → «Нет» → △ → «Да» → назад → закрыть
        answers[:] = [1, 1000, 0, 1000, 1, None, None]
        console.handle(OpenHome("RESET"))
        self.assertEqual(asked.count("Удалить все снимки?"), 2)
        self.assertEqual(deleted, [1])                  # удалены только после «Да»

    def test_shots_note_plural(self):
        from shadowmoses.console import shots_note
        self.assertEqual(shots_note(0), "")
        self.assertEqual(shots_note(1), " · 1 снимок")
        self.assertEqual(shots_note(3), " · 3 снимка")
        self.assertEqual(shots_note(5), " · 5 снимков")
        self.assertEqual(shots_note(12), " · 12 снимков")
        self.assertEqual(shots_note(21), " · 21 снимок")


if __name__ == "__main__":
    unittest.main()
