"""Награды: выдача, сохранение, список в «Статистике», плашка в меню."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from shadowmoses import awards, gdip, splash
from shadowmoses.awards import AWARDS, BY_ID, AwardStore
from shadowmoses.console import AWARDS_TITLE, CANCELLED_MENU, GAMES_TITLE, SECRET, TRIANGLE, Console, OpenHome
from shadowmoses.library import Library
from shadowmoses.stats import StatsStore

HOUR = 3600.0


class StoreTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "awards.json"
        self.new = []

    def store(self):
        return AwardStore(self.path, on_new=lambda a: self.new.append(a.id), clock=lambda: 1000.0)

    def test_given_once_and_kept(self):
        store = self.store()
        self.assertTrue(store.earn("shot"))
        self.assertFalse(store.earn("shot"))
        self.assertFalse(store.earn("нет такой"))
        store.set_number("disc", 120.5)
        again = self.store()
        self.assertEqual((self.new, again.earned, again.number("disc"), again.count()),
                         (["shot"], {"shot": 1000.0}, 120.5, (1, len(AWARDS))))
        self.assertFalse(again.earn("shot"))

    def test_last_one_gives_the_platinum(self):
        store = self.store()
        ordinary = [a.id for a in AWARDS if a.id != "all"]
        for name in ordinary[:-1]:
            store.earn(name)
        self.assertNotIn("all", store.earned)
        store.earn(ordinary[-1])
        self.assertEqual(self.new[-2:], [ordinary[-1], "all"])
        self.assertEqual(store.count(), (len(AWARDS), len(AWARDS)))

    def test_reset_starts_from_scratch(self):
        store = self.store()
        store.earn("cat")
        store.set_number("visits", 3)
        store.reset()
        self.assertEqual((store.count()[0], store.number("visits")), (0, 0.0))
        self.assertEqual(self.store().count()[0], 0)
        self.assertTrue(store.earn("cat"))

    def test_reset_awards_do_not_come_back_by_themselves(self):
        """Прежние часы, запуски и снимки после сброса не считаются — только новые."""
        store = self.store()
        rows = [(str(i), {"seconds": 3 * HOUR, "launches": 2, "longest": 3 * HOUR}) for i in range(5)]
        store.review(rows, ["0", "1"], 3, None)
        self.assertEqual(set(store.earned), {"first", "five", "ten", "long", "shelf", "shot"})
        store.reset(rows, 3)
        self.assertTrue(store.blank)
        for again in (store, self.store()):  # и после перезапуска консоли тоже
            again.review(rows, ["0", "1"], 3, None)
            self.assertEqual(again.earned, {})
        more = [(name, {**row, "seconds": row["seconds"] + 120, "launches": 3}) for name, row in rows]
        again.review(more, ["0", "1"], 4, None)
        self.assertEqual(set(again.earned), {"first", "five", "shelf", "shot"})
        long = [(name, {**row, "seconds": row["seconds"] + 3 * HOUR}) for name, row in rows]
        again.review(long, [], 4, None)
        self.assertEqual(set(again.earned), {"first", "five", "shelf", "shot", "ten", "long"})

    def test_after_the_reset_the_statistics_may_be_cleared_too(self):
        store = self.store()
        store.reset([("a", {"seconds": 0.0, "launches": 1}), ("b", {"seconds": 900.0, "launches": 4})], 5)
        store.review([], ["a"], 0, None)
        self.assertEqual(store.earned, {})
        store = self.store()  # запомнилось, что вычитать больше нечего
        store.review([("a", {"seconds": 5.0, "launches": 1}), ("b", {"seconds": 1000.0, "launches": 5})], ["a"], 6, None)
        self.assertEqual(set(store.earned), {"first", "shelf", "shot"})

    def test_night_owl_waits_for_another_night(self):
        now = [0.0]
        for at, times in (((1, 35), {0.1: False, 3.0: False, 12.0: False, 24.0: True}), ((23, 50), {0.05: False, 0.5: True})):
            for later, given in times.items():
                now[0] = begin = time.mktime((2026, 12, 26, *at, 0, 0, 0, -1))
                store = AwardStore(None, clock=lambda: now[0])
                store.earn("night")
                store.reset()
                now[0] = begin + later * HOUR
                store.review(hour=time.localtime(now[0]).tm_hour)
                self.assertEqual("night" in store.earned, given, (at, later))

    def test_broken_or_foreign_file_is_not_a_problem(self):
        for text in ("{", "[]", "", '{"earned": 5}', '{"earned": {"shot": "вчера"}}', '{"before": {"at": 5}}',
                     '{"before": {"at": 5, "shots": 1, "games": {"a": 7}}}', '{"before": [1]}'):
            self.path.write_text(text, encoding="utf-8")
            with self.assertLogs("shadowmoses.awards", "WARNING"):
                store = self.store()
            self.assertEqual(store.count()[0], 0)
            store.review([("a", {"seconds": 5.0, "launches": 1})])
            self.assertEqual(set(store.earned), {"first"})
        self.path.write_text(json.dumps({"earned": {"shot": 5, "убрали": 7}, "numbers": {"disc": 9}}), encoding="utf-8")
        self.assertEqual(self.store().earned, {"shot": 5.0})

    def test_cannot_write_still_works(self):
        store = AwardStore(self.path.parent / "нет папки" / "awards.json", on_new=lambda a: self.new.append(a.id))
        with self.assertLogs("shadowmoses.awards", "WARNING"):
            self.assertTrue(store.earn("cat"))
        self.assertEqual(self.new, ["cat"])

    def test_review_reads_the_statistics(self):
        store = self.store()
        store.review([], ["a"], 0, 12)
        self.assertEqual(self.new, [])
        rows = [(str(i), {"seconds": 2 * HOUR, "launches": 1, "longest": HOUR}) for i in range(5)]
        store.review(rows[:4] + [("4", {"seconds": 30.0, "launches": 1})], ["0", "9"], 0, 23)
        self.assertEqual(self.new, ["first"])  # в пятую игру поиграли полминуты, диск «9» ещё не запускали
        store.review(rows, ["0", "4"], 2, 4)
        self.assertEqual(set(self.new), {"first", "five", "ten", "shelf", "shot", "night"})
        store.review([("0", {"seconds": 100 * HOUR, "launches": 9, "longest": 3 * HOUR})], [], 0, None)
        self.assertEqual(set(self.new[6:]), {"hundred", "long"})

    def test_labels_hide_the_secret_ones(self):
        for award in AWARDS:
            self.assertEqual("?" in awards.label(award, None), bool(award.hint), award.id)
            self.assertEqual(awards.label(award, 5.0), award.title)
            self.assertTrue(awards.note(award, None) and awards.note(award, 5.0))
        self.assertEqual(len({a.id for a in AWARDS}), len(AWARDS))


class LongestTests(unittest.TestCase):
    def test_longest_run_breaks_on_a_pause_only_when_the_game_restarts(self):
        now = [1000.0]
        stats = StatsStore(None, clock=lambda: now[0])

        def run(*parts):
            stats.start("a", "A")
            for seconds in parts:
                now[0] += seconds
                stats.pause()
                now[0] += 500
                stats.resume()
            stats.stop()

        run(100, 50)
        run(120)
        self.assertEqual(round(stats.items()[0][1]["longest"]), 150)
        run(400)
        self.assertEqual(round(stats.items()[0][1]["longest"]), 400)


def console(answers, store=None, spirit=None, mini_games=None, events=None, **more):
    library = Library.from_dict({"games": [
        {"id": "a", "title": "A", "platform": "ps2", "discs": [{"label": "A", "image": "a.iso"}]}], "bonus": ["a"]}, Path("X:/"))
    asked, answers = [], iter(answers)

    def menu(title, items, **extra):
        asked.append((title, list(items), extra))
        return next(answers)

    made = Console(library, None, menu=menu, awards=store, spirit=spirit, mini_games=mini_games,
                   on_event=(events if events is not None else []).append, **{"stats": StatsStore(None), **more})
    return made, asked


class MenuTests(unittest.TestCase):
    def test_list_shows_every_award_and_goes_back(self):
        store = AwardStore(None)
        store.earn("cat")
        made, asked = console([1, None, None], store)
        self.assertFalse(made._stats_menu())
        self.assertEqual(asked[0][1][:3], ["Снимки экрана", f"{AWARDS_TITLE}  · 1 из {len(AWARDS)}", "Пока ничего не сыграно"])
        title, items, extra = asked[1]
        self.assertEqual((title, len(items), items.count("? ? ?")), (AWARDS_TITLE, len(AWARDS), 7))
        self.assertEqual([len(extra[k]) for k in ("covers", "medals", "notes", "item_hints")], [len(AWARDS)] * 4)
        self.assertEqual([a.id for a, got in extra["medals"] if got], ["cat"])
        for name in ("covers", "item_hints"):  # у каждой строки «Статистики» — своя коробка и свои подсказки
            self.assertEqual(len(asked[0][2][name]), len(asked[0][1]))

    def test_reset_asks_first(self):
        store = AwardStore(None)
        store.earn("cat")
        made, asked = console([TRIANGLE + 1, 0, TRIANGLE + 1, 1, None], store)
        self.assertFalse(made._stats_menu())
        self.assertEqual((asked[1][0], asked[1][2]["covers"]), ("Сбросить награды?", [(), ()]))  # коробки игры рядом нет
        self.assertIn("1 из", asked[2][1][1])     # «Нет» — всё на месте
        self.assertIn("0 из", asked[4][1][1])

    def test_reset_right_in_the_list(self):
        store = AwardStore(None)
        store.earn("cat")
        stats = StatsStore(None)
        stats.start("a", "A")
        stats.stop()
        made, asked = console([1, TRIANGLE + 5, 0, TRIANGLE + 5, 1, None, None], store, stats=stats)
        self.assertFalse(made._stats_menu())
        self.assertEqual([a[0] for a in asked], ["Статистика", AWARDS_TITLE, "Сбросить награды?", AWARDS_TITLE,
                                                 "Сбросить награды?", AWARDS_TITLE, "Статистика"])
        lists = [asked[i][2] for i in (1, 3, 5)]
        self.assertEqual([a["start"] for a in lists], [0, 5, 0])   # передумали — рамка осталась, где была
        self.assertEqual(["triangle" in dict(map(reversed, a["item_hints"][7])) for a in lists], [True, True, False])
        self.assertEqual([sum(got for _a, got in a["medals"]) for a in lists], [1, 1, 0])
        self.assertIn("0 из", asked[6][1][1])
        self.assertNotIn("triangle", dict(map(reversed, asked[6][2]["item_hints"][1])))  # сбрасывать больше нечего
        store.review(stats.items(), ["a"])   # игру запускали до сброса — «С почином» за неё не возвращается
        self.assertEqual(store.earned, {})

    def test_closed_from_outside_anywhere(self):
        for answers in ([1, CANCELLED_MENU], [TRIANGLE + 1, CANCELLED_MENU], [1, TRIANGLE + 2, CANCELLED_MENU], [CANCELLED_MENU]):
            made, _asked = console(answers, AwardStore(None))
            self.assertTrue(made._stats_menu())

    def test_rows_below_the_awards_still_work(self):
        stats = StatsStore(None)
        stats.start("a", "A")
        stats.stop()
        made, asked = console([3, TRIANGLE + 3, 1, None], AwardStore(None), stats=stats)
        self.assertFalse(made._stats_menu())
        self.assertEqual([a[0] for a in asked], ["Статистика", "Статистика", "Обнулить «A»?", "Статистика"])
        self.assertEqual(stats.items(), [])

    def test_code_calls_the_spirit_and_the_games(self):
        called, events = [], []
        games = lambda: [(name, "", (BY_ID["snake"], False), lambda name=name: called.append(name)) for name in "аб"]  # noqa: E731
        made, asked = console([SECRET, None], spirit=lambda: called.append("spirit"))
        self.assertFalse(made._stats_menu())
        self.assertTrue(asked[0][2]["secret"])
        made, asked = console([SECRET, 1, 0, None, None], mini_games=games)
        self.assertFalse(made._bonus_menu())
        self.assertTrue(asked[0][2]["secret"])
        self.assertEqual([a[0] for a in asked], ["Бонус", GAMES_TITLE, GAMES_TITLE, GAMES_TITLE, "Бонус"])
        self.assertEqual([a[2]["start"] for a in asked[1:4]], [0, 1, 0])   # после игры рамка — на ней же
        self.assertEqual(called, ["spirit", "б", "а"])
        made, _asked = console([SECRET, CANCELLED_MENU], mini_games=games)  # RESET в списке игр
        self.assertTrue(made._bonus_menu())
        broken_off = [("а", "", (BY_ID["snake"], False), lambda: CANCELLED_MENU)]
        for what, run, answers, value in (("spirit", "_stats_menu", [SECRET], lambda: CANCELLED_MENU),
                                          ("mini_games", "_bonus_menu", [SECRET, 0], lambda: broken_off)):  # RESET посреди них
            made, _asked = console(answers, **{what: value})
            self.assertTrue(getattr(made, run)())
            made, asked = console([None])  # без них код ничего не открывает
            self.assertFalse(getattr(made, run)())
            self.assertNotIn("secret", asked[0][2])
        made, _asked = console([SECRET, None, None], events=events, intros=lambda: ("a",), watch_intro=lambda n: None)
        made.handle(OpenHome("RESET"))
        self.assertEqual(events, ["code"])


class ToastTests(unittest.TestCase):
    """Плашка — на настоящем Painter, но без окна."""

    def setUp(self):
        gdip.startup()
        self.now = 100.0
        self.painter = splash.Painter(splash.Theme(None))
        self.image = splash.DibImage(320, 180)
        self.addCleanup(self.image.close)
        self.shown = []
        self.painter.on_award = lambda: self.shown.append(1)

    def frames(self, state, seconds, music=None):
        screen = splash.Screen(state, self.now)
        with gdip.Graphics(self.image.dc) as g:
            for _ in range(int(seconds * 30)):
                self.now += 1 / 30
                self.painter._extras(g, 320, 180, 0.25, self.now, 1 / 30, screen, music)

    def test_waits_for_an_ordinary_menu_and_goes_one_by_one(self):
        self.painter.awards.extend([BY_ID["cat"], BY_ID["whole"]])
        scene = {"kind": "scene", "scene": None}
        for state in ({"items": [], "title": "Загрузка"}, {"page": scene}):  # загрузка игры, разговор с духом
            self.frames(state, 2)
        self.assertEqual((len(self.painter.awards), self.painter._award_now), (2, None))
        self.frames({"items": ["а"]}, 2)
        self.assertEqual((len(self.painter.awards), self.painter._award_now[0].id), (1, "cat"))
        self.frames({"items": ["а"]}, splash.AWARD_TIME)
        self.assertEqual(self.painter._award_now[0].id, "whole")
        self.frames({"items": ["а"]}, splash.AWARD_TIME + 1)
        self.assertEqual((len(self.painter.awards), self.painter._award_now), (0, None))

    def test_makes_room_for_now_playing(self):
        self.painter.awards.append(BY_ID["cat"])
        self.frames({"items": ["а"]}, 1, {"announce": self.now})
        self.assertGreater(self.painter._award_y, splash.TOAST_Y + 100)

    def test_error_does_not_break_the_menu(self):
        self.painter.awards.append(BY_ID["cat"])
        self.painter.cat = mock.Mock()
        self.painter.cat.follow.side_effect = ZeroDivisionError
        with self.assertLogs("shadowmoses.splash", "ERROR"):
            self.frames({"items": ["а"]}, 1)
        self.assertIsNone(self.painter.cat)

    def test_every_medal_draws(self):
        with gdip.Graphics(self.image.dc) as g:
            for i, award in enumerate(AWARDS):
                for earned in (True, False):
                    awards.medal(g, 90, 90, 60, award, 1.0, earned, i * 40)


if __name__ == "__main__":
    unittest.main()
