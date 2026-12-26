"""Мини-игра «Змейка»: правила, хитбоксы, уровни, охрана, рация, кнопки."""
import ctypes
import math
import random
import unittest
from collections import deque
from unittest import mock

from shadowmoses import gdip, picker, snake, snakelevels, splash
from shadowmoses.snake import (COLS, DIVE, DOWN, GRACE, HEAL, HIDE, LATE, LEFT, LIVES, NOSE, NOTICE, OVER, PLAY, READY,
                               RIGHT, ROWS, SAFE, SEE, THICK, UP, WAYS, WIN, Beam, Camera, Game, Guard, SnakeScene)
from shadowmoses.snakelevels import LEVELS, WHOLE

DT = 1 / 60


def game(seed=1, best=0, level=0):
    """Игра уже идёт; охрана сама не приходит — только та, что поставит тест."""
    made = Game(best, random.Random(seed), level)
    made.start()
    made.ration, made.cameras, made.beams = (0, 0), [], []
    made._crate_at = made._guard_at = 1e9
    made.since = 9.0                       # уже разогналась
    return made


def lay(g, cells, way, grow=0):
    """Положить змейку по клеткам: голова первая и уже стоит в своей."""
    g.body, g.tail_from, g.way, g.progress, g._grow = deque(cells), cells[-1], way, 1.0, grow
    g._tail, g._arrived = set(cells[1:]), True


def go(g, seconds):
    for _ in range(int(seconds / DT)):
        g.step(DT)


def put(g, x, y, look, route=None):
    """Часовой, который стоит на месте и смотрит в одну сторону."""
    guard = Guard(route or [(x, y), (x + 1, y)])
    guard.age, guard.pause, guard.spin, guard.look = 9.0, 1e9, 0.0, look
    g.guards.append(guard)
    return guard


class CrawlTests(unittest.TestCase):
    def test_turns_only_sideways_and_remembers_a_quick_pair(self):
        g = game()
        g.turn(LEFT)     # назад нельзя
        g.turn(RIGHT)    # и так туда ползёт
        self.assertEqual(len(g._turns), 0)
        g.turn(UP)
        g.turn(LEFT)     # разворот в два быстрых нажатия
        go(g, 0.6)
        self.assertEqual((g.way, g.lives, len(g.body)), (LEFT, LIVES, 4))

    def test_ration_makes_it_longer(self):
        g = game()
        g.ration = (8, 12)
        go(g, 1.2)
        self.assertEqual((g.score, g.got, list(g.events)), (1, 1, ["eat"]))
        self.assertEqual(len(g.body), 5)
        self.assertNotIn(g.ration, g.blocks | set(g.body) | {None})

    def test_every_eighth_ration_heals(self):
        g = game(level=5)
        g.score, g.lives, g.ration = HEAL - 1, 1, (g.body[0][0] + 2, 12)
        go(g, 0.6)
        self.assertEqual((g.lives, "heal" in g.events), (2, True))
        g.score, g.lives, g.ration = HEAL * 2 - 1, LIVES, (g.body[0][0] + 2, 12)
        go(g, 0.6)
        self.assertEqual((g.score, g.lives), (HEAL * 2, LIVES))

    def test_wall_takes_a_life_and_turns_it_where_there_is_room(self):
        g = game()
        lay(g, [(COLS - 1, 5), (COLS - 2, 5), (COLS - 3, 5), (COLS - 4, 5)], RIGHT)
        go(g, GRACE + 0.1)
        self.assertEqual((g.lives, g.state, list(g.events)), (LIVES - 1, PLAY, ["crash"]))
        go(g, 0.3)
        self.assertEqual(g.way, DOWN)       # вниз свободных клеток больше, чем вверх

    def test_there_is_a_moment_to_turn_at_the_wall(self):
        g = game()
        lay(g, [(COLS - 1, 5), (COLS - 2, 5), (COLS - 3, 5), (COLS - 4, 5)], RIGHT)
        go(g, GRACE * 0.7)
        g.turn(UP)
        go(g, 0.4)
        self.assertEqual((g.lives, g.way), (LIVES, UP))

    def test_early_turn_waits_for_a_gap_but_not_for_long(self):
        g = game()
        lay(g, [(4, 8), (3, 8), (2, 8), (1, 8)], RIGHT)       # внизу ящик (5…7, 9)
        g.progress = 0.0
        go(g, 0.24)                                           # уже ползёт в клетку (5, 8)
        g.turn(DOWN)                                          # под ней ящик: ползёт прямо
        go(g, 0.25)
        self.assertEqual((g.way, g.lives), (RIGHT, LIVES))
        go(g, 1.0)                                            # ящик давно позади, а поворот уже забыт
        self.assertEqual((g.way, len(g._turns)), (RIGHT, 0))

    def test_a_knot_costs_the_tail(self):
        g = game()
        knot = [(1, 0), (2, 0), (3, 0), (3, 1), (2, 1), (1, 1), (0, 1), (0, 0)]
        lay(g, knot + [(x, 5) for x in range(6)], LEFT)       # впереди, снизу — она сама, сверху — стена
        g.ration = (20, 0)
        while "shed" not in g.events:
            g.step(DT)
            self.assertLess(g.time, 1.0)
        go(g, 0.1)
        self.assertEqual((g.lives, g.state, list(g.events)), (LIVES - 1, PLAY, ["crash", "shed"]))
        self.assertEqual((g.lost[-1], len(g.body)), ((0, 5), 8))     # отпало ровно столько, чтобы открылся выход
        self.assertEqual(g.way, LEFT)

    def test_three_misses_are_the_end_and_the_level_starts_over(self):
        g = game(best=3, level=1)
        self.assertEqual(g.score, 5)                          # пайки прошлого уровня
        g.score, g.got = 8, 3
        for _ in range(LIVES):
            g.safe = 0.0
            g._hurt("crash")
        self.assertEqual((g.state, g.record, g.best, g.events[-1]), (OVER, True, 8, "over"))
        g.start()
        self.assertEqual((g.state, g.level, g.score, g.got, g.lives, g.record), (PLAY, 1, 5, 0, LIVES, False))

    def test_new_record_is_said_once(self):
        g = game(best=2, level=5)
        g._old, g.score = 40, 39
        said = []
        while g.score < 43:
            g.ration = (g.body[0][0] + 2, g.body[0][1])
            go(g, 0.3)
            said += [g.score] * list(g.events).count("record")
            g.events.clear()
        self.assertEqual(said, [41])


class HitboxTests(unittest.TestCase):
    """Засчитывается то, что нарисовано."""

    def test_ration_is_eaten_when_the_nose_is_in_it(self):
        g = game()
        g.ration = (8, 12)
        while "eat" not in g.events:
            g.step(DT)
        nose = g.head[0] + NOSE
        self.assertGreater(nose, 8 - 9 / snake.CELL)          # банка нарисована на 9 единиц в каждую сторону
        self.assertLess(nose, 8 + 9 / snake.CELL)

    def test_late_turn_happens_where_it_was_asked(self):
        for part, cell in ((0.5 * LATE, 9), (LATE + 0.2, 10)):  # чуть опоздал — та же клетка, сильно — следующая
            g = game()
            lay(g, [(9, 7), (8, 7), (7, 7), (6, 7)], RIGHT)
            while not (g.body[0] == (10, 7) and g.progress >= part):
                g.step(DT / 4)
            before = g.head
            g.turn(UP)
            self.assertAlmostEqual(math.dist(before, g.head), 0.0)      # на картинке ничего не прыгнуло
            last = before
            for _ in range(40):
                g.step(DT)
                self.assertLess(math.dist(last, g.head), 0.35)
                last = g.head
            self.assertEqual((g.way, g.body[0][0]), (UP, cell))
            self.assertAlmostEqual(g.head[0], cell, places=2)

    def test_late_turn_does_not_go_into_a_wall(self):
        g = game()
        lay(g, [(4, 8), (3, 8), (2, 8), (1, 8)], RIGHT)
        g.body[0], g.progress = (5, 8), 1.0
        while not (g.body[0] == (6, 8) and g.progress > 0.02):
            g.step(DT / 4)
        g.turn(DOWN)                                          # под (5, 8) и (6, 8) — ящик
        self.assertEqual((g.way, len(g._turns)), (RIGHT, 1))

    def gap(self, g, way):
        """Сколько от носа до нарисованного тела впереди, в клетках."""
        path, (hx, hy), near = g.path(), g.head, 9.0
        for i in range(12, int(path.long * 20)):
            x, y = path.at(i / 20)
            ahead, aside = (x - hx) * way[0] + (y - hy) * way[1], abs((x - hx) * way[1] + (y - hy) * way[0])
            r = snake.girth(path.long - i / 20)
            if ahead > 0 and aside < r:
                near = min(near, ahead - math.sqrt(r * r - aside * aside) - NOSE)
        return near

    def test_bumps_into_itself_only_when_it_touches_what_is_drawn(self):
        """Змейка упирается в своё тело: в середину, в угол, в тонкий хвост. Удар — когда нос уже там."""
        middle = [(5, 6), (4, 6), (3, 6), (3, 7), (4, 7), (5, 7), (6, 7), (6, 6), (6, 5), (6, 4), (5, 4), (4, 4), (3, 4)]
        corner = [(5, 6), (4, 6), (3, 6), (3, 7), (4, 7), (5, 7), (6, 7), (6, 6), (7, 6), (8, 6), (9, 6), (10, 6), (11, 6)]
        thin = [(5, 6), (4, 6), (3, 6), (3, 7), (4, 7), (5, 7), (6, 7), (6, 6), (6, 5)]
        for name, cells in (("середина", middle), ("угол", corner), ("хвост", thin)):
            g = game()
            g.blocks = set()
            lay(g, cells, RIGHT, grow=9)
            while "crash" not in g.events:
                g.step(DT)
                self.assertLess(g.time, 1.0, name)
            self.assertLess(self.gap(g, RIGHT), 0.12, name)

    def test_walls_stop_it_at_once(self):
        g = game()
        lay(g, [(4, 3), (3, 3), (2, 3), (1, 3)], RIGHT)       # впереди ящик (5…7, 3…4), он во всю клетку
        go(g, GRACE * 0.8)
        self.assertEqual((g.head, g.lives), ((4.0, 3.0), LIVES))
        go(g, GRACE * 0.5)
        self.assertEqual(g.lives, LIVES - 1)

    def test_crawls_beside_itself_without_harm(self):
        g = game()
        g.blocks = set()
        lay(g, [(x, 5) for x in range(9, 0, -1)], RIGHT)
        g.turn(DOWN)
        g.turn(LEFT)
        go(g, 1.0)
        self.assertEqual((g.way, g.lives), (LEFT, LIVES))
        self.assertLess(2 * THICK, 1.0)                       # соседние клетки: тела не касаются


class GuardTests(unittest.TestCase):
    def test_sees_ahead_but_not_behind_nor_through_crates(self):
        g = game()
        guard = put(g, 10, 12, 0.0)
        self.assertTrue(g.sees(guard, 13, 12))
        self.assertTrue(g.sees(guard, 13, 13))
        self.assertFalse(g.sees(guard, 7, 12))
        self.assertFalse(g.sees(guard, 10 + SEE + 0.5, 12))
        self.assertFalse(g.sees(guard, 12, 9))
        wall = put(g, 4, 4, 0.0)                    # сразу справа — ящик (5…7, 3…4)
        self.assertFalse(g.sees(wall, 8, 4))
        self.assertLess(g.ray(4, 4, 0.0), 0.6)
        self.assertAlmostEqual(g.ray(10, 12, 0.0), SEE)

    def test_only_the_head_is_noticed_and_not_at_once(self):
        g = game()
        put(g, 3, 9, 90.0)                          # смотрит вниз, прямо на хвост
        go(g, 0.2)
        self.assertEqual(g.lives, LIVES)
        g = game()
        put(g, 9, 12, 180.0)                        # смотрит в лицо
        go(g, NOTICE * 0.5)
        self.assertEqual(g.lives, LIVES)
        go(g, NOTICE * 0.7)
        self.assertEqual((g.lives, list(g.events)), (LIVES - 1, ["alert"]))
        self.assertGreater(g.safe, SAFE - 0.5)

    def test_touching_a_guard_is_noticed_from_behind_too(self):
        g = game()
        guard = put(g, 8, 12, 0.0)                  # стоит спиной
        go(g, 0.2)
        self.assertEqual(g.lives, LIVES)
        while "alert" not in g.events:
            g.step(DT)
            self.assertLess(g.time, 0.6)
        self.assertLess(math.dist(g.head, guard.place), snake.TOUCH)
        self.assertGreater(math.dist(g.head, guard.place), snake.TOUCH - 0.2)

    def test_the_one_who_noticed_leaves_and_another_comes(self):
        g = game()
        g.got, g._guard_at = LEVELS[0].guards[0], 0.0
        guard = put(g, 9, 12, 180.0)
        go(g, NOTICE + 0.2)
        self.assertIsNotNone(guard.gone)
        go(g, snake.LEAVES + 0.1)
        self.assertEqual(g.guards, [])
        g.turn(UP)
        for _ in range(int((snake.RELIEF + 1) / DT)):
            g.safe = 1.0
            g.step(DT)
        self.assertEqual(len(g.guards), 1)
        self.assertIsNot(g.guards[0], guard)

    def test_nobody_notices_the_box(self):
        g = game()
        g.crate, g.crate_left = (6, 12), 9.0
        guard = put(g, 10, 12, 180.0)
        go(g, 0.3)
        self.assertEqual((list(g.events), g.crate), (["hide"], None))
        self.assertGreater(g.hidden, HIDE - 1)
        go(g, 0.4)
        self.assertEqual((g.lives, guard.curious, guard.notice), (LIVES, True, 0.0))

    def test_walks_there_and_back_and_the_tail_stops_him(self):
        g = game()
        guard = Guard([(10, y) for y in range(0, 6)])
        guard.look, guard.age = guard.heading(), 9.0
        self.assertEqual(guard.look, 90.0)
        for _ in range(int(5.2 / DT)):
            g._patrol(guard, DT)
        self.assertEqual((round(guard.at), guard.way, round(guard.look)), (5, -1, 270))
        g._tail = {(10, 3)}
        for _ in range(int(2.0 / DT)):
            g._patrol(guard, DT)
        self.assertGreater(guard.at, 3.2)           # до хвоста не дошёл — развернулся

    def test_a_new_guard_starts_far_away_and_looks_elsewhere(self):
        for seed in range(42):
            g = game(seed, level=seed % len(LEVELS))
            guard = g._new_guard()
            self.assertIsNotNone(guard)
            self.assertGreaterEqual(len(guard.route), 5)
            self.assertFalse(set(guard.route) & (g.blocks | g._tail | {g.place.hatch}))
            self.assertFalse(g.sees(guard, *g.head))


class TrapTests(unittest.TestCase):
    """Камеры и лучи."""

    def test_camera_sweeps_and_sees_only_where_it_looks(self):
        g = game()
        camera = Camera(11.5, -0.45, 90.0, 56.0, 7.0)
        looks = []
        for i in range(700):
            camera.turn(i / 100)
            looks.append(camera.look)
        self.assertEqual((round(min(looks)), round(max(looks))), (34, 146))
        camera.look = 90.0
        self.assertTrue(g.sees(camera, 11.5, 3))
        self.assertFalse(g.sees(camera, 14.5, 3))
        self.assertFalse(g.sees(camera, 11.5, 9))           # за ящиком (11…12, 6…7)
        g.blocks = set()
        self.assertFalse(g.sees(camera, 11.5, 7))           # слишком далеко

    def test_camera_raises_the_alarm_and_stays(self):
        g = game()
        camera = Camera(23.45, 12.0, 180.0, 0.0, 7.0)
        g.cameras = [camera]
        lay(g, [(14, 12), (13, 12), (12, 12), (11, 12)], RIGHT)
        go(g, 1.2)
        self.assertEqual((g.lives, list(g.events)), (LIVES - 1, ["alert"]))
        self.assertEqual((g.cameras, camera.notice), ([camera], 0.0))
        self.assertGreater(camera.alarm, 0)

    def test_beam_warns_then_burns_then_rests(self):
        beam = Beam(7, 3.5, 7, 6.5, 1.8, 2.4, 0.0)
        self.assertEqual([beam.power(t) for t in (0.0, 1.7, 2.4, 4.1, 4.2)], [0.0, 0.0, 1.0, 1.0, 0.0])
        self.assertTrue(0 < beam.power(2.1) < 1)
        self.assertEqual(beam.cells(), {(7, 4), (7, 5), (7, 6)})
        self.assertAlmostEqual(beam.far(8.5, 5), 1.5)

    def test_burning_beam_takes_a_life_even_under_the_box(self):
        for on, off, hidden, lives in ((9, 0.001, 0, LIVES - 1), (9, 0.001, 9, LIVES - 1), (0.001, 99, 0, LIVES)):
            g = game()
            g.beams, g.hidden = [Beam(8, 10.5, 8, 13.5, on, off, 0.0)], hidden
            go(g, 0.8)
            self.assertEqual(g.lives, lives)
            self.assertEqual(list(g.events), ["beam"] if lives < LIVES else [])

    def test_nothing_lies_under_a_beam_or_on_the_hatch(self):
        for level in range(len(LEVELS)):
            g = game(level=level)
            g.beams = [Beam(*spec) for spec in LEVELS[level].beams]
            under = {cell for beam in g.beams for cell in beam.cells()} | {LEVELS[level].hatch}
            for _ in range(300):
                self.assertNotIn(g._free_cell(), under)


class LevelTests(unittest.TestCase):
    def test_ranks_and_awards_match_the_levels(self):
        total = 0
        for level, (need, _name) in zip(LEVELS[:3], snake.RANKS[1:]):
            total += level.need
            self.assertEqual(total, need)                     # уровень позади — новый позывной
        self.assertEqual((total, WHOLE), (snake.COBRA, snake.BIG))

    def test_maps_have_no_dead_ends_and_the_start_is_clear(self):
        for i, level in enumerate(LEVELS):
            g = game(level=i)
            free = {(x, y) for x in range(COLS) for y in range(ROWS)} - g.blocks
            self.assertFalse({(x, y) for x in range(COLS) for y in (11, 12, 13)} & g.blocks, level.name)
            self.assertLessEqual(set(g.body), free)
            self.assertIn(level.hatch, free)
            for spec in level.beams:
                self.assertLessEqual(Beam(*spec).cells(), free)
            self.assertLessEqual(max(level.guards), level.need)
            reached, queue = {g.body[0]}, [g.body[0]]
            while queue:
                x, y = queue.pop()
                near = [(x + dx, y + dy) for dx, dy in WAYS.values() if (x + dx, y + dy) in free]
                self.assertGreaterEqual(len(near), 2, (level.name, x, y))
                queue += [cell for cell in near if cell not in reached]
                reached.update(near)
            self.assertEqual(reached, free, level.name)

    def eat_all(self, g):
        while not g.open:
            lay(g, [(6, 12), (5, 12), (4, 12), (3, 12)], RIGHT)
            g.ration = (7, 12)
            go(g, 0.2)

    def dive(self, g):
        x, y = g.place.hatch
        lay(g, [(x - 1, y), (x - 2, y), (x - 3, y), (x - 4, y)], RIGHT)
        while g.state == PLAY:
            g.step(DT)
        while g.state == DIVE:
            g.step(DT)

    def test_quota_opens_the_hatch_and_the_hatch_leads_on(self):
        g = game()
        g.lives = 1
        x, y = g.place.hatch
        lay(g, [(x - 1, y), (x - 2, y), (x - 3, y), (x - 4, y)], RIGHT)
        go(g, 0.3)
        self.assertEqual(g.state, PLAY)                       # пока закрыт — просто пол
        self.eat_all(g)
        self.assertEqual((g.got, g.ration, "open" in g.events), (LEVELS[0].need, None, True))
        go(g, 0.5)
        self.assertIsNone(g.ration)
        self.dive(g)
        self.assertEqual((g.state, g.level, g.score, g.lives, g.best), (READY, 1, 5, 2, 5))
        self.assertEqual(list(g.events)[-2:], ["dive", "clear"])
        self.assertEqual((len(g.body), g.got, g.open), (6, 0, False))

    def test_the_last_hatch_wins_and_the_second_circle_is_harder(self):
        g = game(level=5)
        self.eat_all(g)
        self.dive(g)
        self.assertEqual((g.state, g.score, g.events[-1], g.record), (WIN, WHOLE, "win", True))
        g.start()
        self.assertEqual((g.state, g.circle, g.level, g.score), (READY, 1, 0, WHOLE))
        g.start()
        go(g, 0.1)
        self.assertEqual(len(g.guards), 1)                    # на первом круге в начале нет никого

    def test_rules_hold_whatever_the_player_does(self):
        for seed in range(12):
            rng = random.Random(seed)
            g = Game(0, random.Random(seed), seed % len(LEVELS))
            g.circle = seed % 2
            g.start()
            start = len(g.body)
            for _frame in range(60 * 60):
                if rng.random() < 0.06:
                    g.turn(rng.choice(list(WAYS.values())))
                g.step(rng.choice((1 / 60, 1 / 60, 1 / 30, 0.05)))
                if g.state != PLAY:
                    break
                cells = list(g.body)
                self.assertEqual(len(cells), len(set(cells)))
                if g.lost:                                    # хвост отпадал: стала короче
                    self.assertLess(len(cells) + g._grow, start + g.got)
                else:
                    self.assertEqual(len(cells) + g._grow, start + g.got)
                self.assertTrue(all(0 <= x < COLS and 0 <= y < ROWS and (x, y) not in g.blocks for x, y in cells))
                self.assertTrue(0 < g.lives <= LIVES)
                self.assertLessEqual(len(g.guards), snake.CROWD + 1)
                self.assertEqual(g.ration is None, g.open)
                self.assertLess(math.hypot(*g.shift), 1.0)

    def test_ranks(self):
        self.assertEqual([snake.rank(n) for n in (0, 4, 5, 20, 50, 999)],
                         ["Дождевой червь", "Дождевой червь", "Ужик", "Кобра", "Большой змей", "Живая легенда"])
        self.assertEqual([snake._rations(n) for n in (1, 3, 5, 11, 21, 22)], ["паёк", "пайка", "пайков", "пайков", "паёк", "пайка"])


class WordTests(unittest.TestCase):
    def test_every_briefing_fits_the_radio(self):
        gdip.startup()
        image = splash.DibImage(64, 64)
        self.addCleanup(image.close)
        talks = [snakelevels.briefing(level, circle, best) for level in range(len(LEVELS)) for circle in (0, 1) for best in (0, 7)]
        scene = SnakeScene(Game())
        with gdip.Graphics(image.dc) as g:
            for line in [line for one in [*talks, snakelevels.finale(0), snakelevels.finale(1)] for line in one]:
                rows, starts = scene._laid(g, line.text, snake.LIGHT, 29, 616)
                self.assertLessEqual(len(rows), 3, line.text)
                self.assertEqual(sum(len(row.words) for row in rows), len(starts))
                self.assertLess(starts[-1], 4.2, line.text)
            for line in [line for lines in snakelevels.NOTES.values() for line in lines]:
                self.assertEqual(len(scene._laid(g, line, snake.LIGHT, 25, 700)[0]), 1, line)
        for talk in talks:
            self.assertTrue(2 <= len(talk) <= 9)

    def test_every_event_has_a_place(self):
        """Что бы ни случилось в правилах — у события есть звук, вибрация или слова."""
        for event in ("eat", "heal", "hide", "alert", "crash", "shed", "beam", "guard", "crate", "open", "dive", "record"):
            self.assertTrue(event in snake.SOUNDS or event in snakelevels.NOTES, event)
        self.assertLessEqual(set(snake.SHAKES), set(snake.SOUNDS) | {"over", "scream0", "scream1", "scream2"})


class PathTests(unittest.TestCase):
    def test_length_does_not_change_on_the_way(self):
        g = game()
        for _ in range(100):
            g.step(DT)
            path = g.path()
            self.assertAlmostEqual(path.long, len(g.body) - 1 + g._grow)
            self.assertAlmostEqual(path.at(-1)[0], g.head[0])
        g.ration = (g.body[0][0] + 1, 12)                     # съела — вытягивается, хвост ждёт на месте
        lengths = []
        for _ in range(40):
            g.step(DT)
            lengths.append(g.path().long)
        self.assertTrue(all(b >= a - 1e-6 for a, b in zip(lengths, lengths[1:])))
        self.assertEqual((g.score, g.lives), (1, LIVES))
        self.assertAlmostEqual(lengths[-1] - lengths[0], 1.0)

    def test_moves_smoothly_around_corners(self):
        g = game(3)
        last, long = None, 0
        for frame in range(900):
            if frame % 25 == 24:
                g.turn((UP, LEFT, DOWN, RIGHT)[frame // 25 % 4])
            g.safe = 1.0
            g.step(DT)
            path = g.path()
            points = [path.at(path.long * i / 12) for i in range(13)]
            if last is not None and g.state == PLAY and len(g.body) == long:
                for (x0, y0), (x1, y1) in zip(last, points):
                    self.assertLess(abs(x1 - x0) + abs(y1 - y0), 0.45)
            last, long = points, len(g.body)

    def test_rounded_corner_stays_inside_the_cell(self):
        g = game()
        g.body, g.tail_from, g.progress = deque([(5, 3), (5, 4), (5, 5), (4, 5), (3, 5)]), (2, 5), 0.5
        line = g.path().line(3.4)
        self.assertEqual(line[0], tuple(g.head))
        self.assertGreater(len(line), 6)
        for x, y in line:
            self.assertTrue(abs(x - 5) < 0.5 and y <= 5 or abs(y - 5) < 0.5 and x <= 5)
        self.assertNotIn((5, 5), line)

    def test_tail_is_drawn_as_thick_as_the_rules_think(self):
        self.assertEqual(snake.girth(snake.TAPER), THICK)
        self.assertAlmostEqual(snake.girth(0) * snake.CELL, 3.5)
        self.assertTrue(all(snake.girth(i / 10) <= snake.girth(i / 10 + 0.1) for i in range(40)))


def scene(best=0, level=0, reached=0, seed=3):
    return SnakeScene(Game(best, random.Random(seed), level), reached)


def wait(sc, seconds, dt=DT):
    for _ in range(round(seconds / dt)):
        sc.update(dt)


class RadioTests(unittest.TestCase):
    """Разговор и всё, что вокруг игры: сцена без картинки."""

    def test_talk_ends_only_by_the_button(self):
        sc = scene()
        wait(sc, 60, 0.05)
        self.assertTrue(sc.talk.last)
        self.assertEqual(sc.game.state, READY)
        said = [event for event in sc.events if event in ("di", "ssnake", "hit")]
        self.assertEqual(len(said), len(sc.talk.lines))
        self.assertEqual((sc.events[0], said.count("hit")), ("codec", sum(line.hit for line in sc.talk.lines)))
        sc.keys.append("ok")
        wait(sc, 0.05)
        self.assertEqual((sc.game.state, sc.talk, sc.events[-1], sc.hints), (PLAY, None, "go", snake.HINTS_PLAY))

    def test_button_goes_line_by_line_and_triangle_skips(self):
        sc = scene()
        wait(sc, 1.0)
        for _ in range(2 * len(sc.talk.lines) - 1):
            sc.keys.append("ok")
            wait(sc, DT)
            self.assertEqual(sc.game.state, READY)
        sc.keys.append("ok")
        wait(sc, DT)
        self.assertEqual(sc.game.state, PLAY)
        sc = scene()
        sc.keys.append("skip")                                # даже пока звенит вызов
        wait(sc, DT)
        self.assertEqual(sc.game.state, PLAY)
        sc.keys.append("skip")                                # в игре △ ничего не делает
        wait(sc, DT)
        self.assertEqual(sc.game.state, PLAY)

    def test_choosing_a_level(self):
        sc = scene(12, 2, 2)
        self.assertEqual((sc.hints, sc.game.level), (snake.HINTS_CHOOSE, 2))
        for key, level in ((RIGHT, 2), (LEFT, 1), (LEFT, 0), (LEFT, 0), (UP, 0), (RIGHT, 1)):   # дальше открытых нельзя
            sc.keys.append(key)
            wait(sc, DT)
            self.assertEqual(sc.game.level, level)
        self.assertEqual((sc.game.score, sc.talk.lines[0]), (5, LEVELS[1].talk[0]))
        sc.keys.append("skip")
        wait(sc, DT)
        self.assertEqual((sc.game.state, sc.hints), (PLAY, snake.HINTS_PLAY))
        sc.keys.append(UP)
        wait(sc, DT)
        self.assertEqual((sc.game.level, sc.game.way), (1, UP))             # стрелки снова поворачивают
        self.assertEqual(scene().hints, snake.HINTS_TALK)                   # выбирать ещё не из чего

    def test_death_cries_on_time_and_waits_for_the_button(self):
        sc = scene()
        sc.keys.append("skip")
        wait(sc, 0.5)
        sc.game.lives = 1
        sc.game._hurt("crash")
        wait(sc, snake.FREEZE + 0.3)
        self.assertLess(sc.game.since, 0.35)                  # на миг всё замирает
        sc.keys.append("ok")
        wait(sc, DT)
        self.assertEqual(sc.game.state, OVER)                 # слишком рано: не нажали бы случайно
        cries = []
        while sc.game.since < 6:
            sc.events.clear()
            sc.update(DT)
            cries += [(event, round(sc.game.since, 1)) for event in sc.events]
        self.assertEqual(cries, [(f"scream{i}", round(at, 1)) for i, at in enumerate(snake.SCREAMS)])
        self.assertEqual((sc.hints, sc.note, sc._radio), (snake.HINTS_AGAIN, "", 1.0))
        sc.keys.append("ok")
        wait(sc, 1.0)
        self.assertEqual((sc.game.state, sc._radio), (PLAY, 0.0))           # без разговоров — сразу в бой

    def test_next_level_calls_again_and_the_finale_starts_a_circle(self):
        sc = scene(0, 5, 5)
        sc.keys.append("skip")
        wait(sc, DT)
        sc.game.state, sc.game.since = WIN, 0.0
        sc.game.events.append("win")
        wait(sc, DT)
        self.assertEqual(sc.talk.lines, list(snakelevels.FINALE))
        sc.keys.append("skip")
        wait(sc, DT)
        self.assertEqual((sc.game.state, sc.game.circle, sc.game.level, sc.choosing), (READY, 1, 0, False))
        self.assertEqual(len(sc.talk.lines), 2)
        sc.keys.append("skip")
        wait(sc, DT)
        self.assertEqual(sc.game.state, PLAY)
        sc.game.open_level(5)
        sc.game.score += sc.game.place.need
        sc.game.state = WIN
        sc.game.events.append("win")
        wait(sc, DT)
        self.assertIn(snake.rank(sc.game.score).lower(), " ".join(line.text for line in sc.talk.lines).lower())   # второй круг

    def test_di_comments(self):
        sc = scene()
        sc.keys.append("skip")
        wait(sc, DT)
        sc.game.guards.append(Guard([(1, 1), (2, 1)]))
        for event, note in (("guard", snakelevels.NOTES["guard"][0]), ("crate", snakelevels.NOTES["crate"][0])):
            sc.game.events.append(event)
            wait(sc, DT)
            self.assertEqual(sc.note, note)
        sc.game.score = 5
        sc.game.events.append("eat")
        wait(sc, DT)
        self.assertEqual(sc.note, "Новый позывной: Ужик!")

    def test_a_new_rank_is_read_to_the_end(self):
        """Пятый паёк — последний на уровне: сразу за позывным открывается люк, и подсказка о нём ждёт своей очереди."""
        def open_with_a_rank():
            sc = scene()
            sc.keys.append("skip")
            wait(sc, DT)
            sc.game.score, sc.game.lives, sc.game._guard_at = 5, 3, 99.0
            sc.game.events.extend(["eat", "heal", "open"])
            wait(sc, 1.0)
            self.assertEqual(sc.note, "Новый позывной: Ужик!")
            return sc

        sc = open_with_a_rank()
        wait(sc, 1.2)
        self.assertIn(sc.note, snakelevels.NOTES["open"])
        sc = open_with_a_rank()
        sc.game.events.append("alert")
        wait(sc, DT)
        self.assertIn(sc.note, snakelevels.NOTES["alert"])         # тревога не ждёт
        sc = open_with_a_rank()
        sc.game.events.append("dive")                              # уже в люке — подсказывать про него поздно
        wait(sc, 1.2)
        self.assertEqual(sc.note, "Новый позывной: Ужик!")

    def test_a_spoiled_level_number_is_not_trusted(self):
        sc = SnakeScene(Game(0, random.Random(1), 99), 99)
        self.assertEqual((sc.game.level, sc.reached), (5, 5))
        talk = sc.talk
        sc.keys.append(RIGHT)
        wait(sc, DT)
        self.assertIs(sc.talk, talk)


class SceneTests(unittest.TestCase):
    def setUp(self):
        gdip.startup()

    def test_draws_every_moment_on_any_screen(self):
        for level, width in enumerate((320, 430, 240, 320, 320, 320)):
            height, whole = 180, level in (0, 3, 5)
            image = splash.DibImage(width, height)
            with gdip.Graphics(image.dc) as g:
                sc = scene(7 * (level % 2), level, 5)
                one = sc.game

                def show(seconds, dt=1 / 15):
                    for i in range(round(seconds / dt)):
                        sc.live(g, width, height, 0.25, sc._t, dt, 1.0)

                show(2)                                      # рация перед операцией
                for _ in range(6 * whole):
                    sc.keys.append("ok")
                    show(0.3)
                sc.keys.append("skip")
                show(0.1)
                self.assertEqual(one.state, PLAY)
                one.guards = [one._new_guard() for _ in range(2)]
                one.crate, one.crate_left = (9, 1), 2.0
                show(1.5)
                one.hidden, one.guards[0].curious, one.safe = 1.5, True, 0.0
                sc.live(g, width, height, 0.25, 2.0, 1 / 30, 0.5)
                one.hidden, one.lives, one.state = 0.0, 2, PLAY
                one._hurt("alert")
                one.guards[0].gone = 0.2
                show(0.3)
                one.open, one.lives, one.state = True, 1, PLAY
                show(0.5)
                one.state, one.since = DIVE, 0.0             # уползает в люк — и дальше
                show(0.3)
                one.state, one.lives, one.safe = PLAY, 1, 0.0
                one._hurt("alert")
                self.assertEqual(one.state, OVER)
                if not whole:
                    continue
                show(6.5)                                    # «Снейк? Снейк?! СНЕЕЕЙК!»
                self.assertGreater(one.since, snake.SCREAMS[2])
                one.state, one.since = WIN, 0.0
                one.events.append("win")
                show(3)
            image.close()

    def test_darkness_under_the_radio_looks_the_same_both_ways(self):
        """Пока рация раскрывается, поле темнят сверху, потом рисуют сразу тёмным: на глаз — без скачка."""
        shots = []
        for radio in (0.9999, 1.0):
            image = splash.DibImage(640, 360)
            self.addCleanup(image.close)
            sc = scene(7)
            sc.keys.append("skip")
            sc.update(DT)
            sc.game.guards = [sc.game._new_guard() for _ in range(2)]
            for guard in sc.game.guards:
                guard.age = 9.0
            sc.game.state, sc.game.since, sc._radio, sc._kick, sc._title_at = OVER, snake.CALL_BACK + 0.1, radio, 0.0, -9.0
            sc._t = sc._lit = 5.0
            with gdip.Graphics(image.dc) as g:
                g.clear(gdip.argb(255, 10, 30, 90))
                sc.live(g, 640, 360, 0.5, 1.0, 0.0, 1.0)
            splash.gdi32.GdiFlush()
            shots.append(ctypes.string_at(image.bits, 640 * 360 * 4))
        # поле целиком, кроме самой рации посередине: там голос уже шевелит столбики
        fx, fy, c = sc.field(640, 0.5)
        rows = [y for y in range(round(fy), round(fy + c * ROWS), 3) if abs(y - fy - c * ROWS / 2) > 90]
        strips = [b"".join(shot[(y * 640 + round(fx)) * 4:(y * 640 + 620) * 4] for y in rows) for shot in shots]
        self.assertLessEqual(max(abs(p - q) for p, q in zip(*strips)), 8)

    def test_ready_pictures_are_shared_by_all_openings(self):
        image = splash.DibImage(320, 180)
        self.addCleanup(image.close)

        def visit():
            sc = scene()
            with gdip.Graphics(image.dc) as g:
                for i in range(40):
                    sc.live(g, 320, 180, 0.25, i / 30, 1 / 30, 1.0)
                sc.keys.append("skip")
                for i in range(20):
                    sc.live(g, 320, 180, 0.25, 2.0, 1 / 30, 1.0)
            return dict(SnakeScene._plates), sc._di._halo

        first = visit()
        self.assertEqual(set(first[0]), {"поле", "поле в темноте", "рация"})
        with mock.patch.object(gdip.Image, "blank", side_effect=AssertionError("рисует заново")):
            self.assertEqual(visit(), first)

    def test_field_fits_the_screen(self):
        sc = scene()
        for width, s in ((1920, 1.5), (3440, 2.0), (2560, 1.5), (1024, 1.0), (1280, 1.0)):
            fx, fy, c = sc.field(width, s)
            self.assertGreaterEqual(fx, 380 * s)
            self.assertLessEqual(fx + c * COLS, width - 30 * s)
            self.assertLessEqual(fy + c * ROWS, 600 * s)


class Splash:
    def __init__(self):
        self.sounds, self.pages = [], []

    def play(self, name):
        self.sounds.append(name)

    def update_page(self, page, _hint):
        self.pages.append(page["hints"])


class Pad:
    def __init__(self):
        self.felt = []

    def vibrate(self, seconds, power):
        self.felt.append(seconds)


class PlayTests(unittest.TestCase):
    def play(self, steps, best=0, level=0):
        """steps(scene, press) — что происходит, пока игра открыта; press(кнопка, секунды после неё) → закрыла ли страницу."""
        show, pad, scores, levels, tunes = Splash(), Pad(), [], [], []
        sc = scene(best, level, level)

        def live(_splash, _xinput, page, tick):
            self.assertIs(page["scene"], sc)

            def press(action=None, seconds=0.1, held=()):
                closed = tick(action, set(held) | ({action} if action else set()))
                wait(sc, seconds)
                return tick(None, set(held)) or closed

            result = steps(sc, press)
            return None if result is True else result     # как настоящая picker.live: tick сказал «всё» — это None

        result = snake.play(show, pad, live, best, scores.append, level, levels.append, sc, tune=tunes.append)
        return result, show, pad, scores, levels, tunes

    def test_from_the_briefing_to_the_second_try(self):
        def steps(sc, press):
            self.assertFalse(press(None, 1.0))
            self.assertFalse(press("triangle"))
            self.assertEqual(sc.game.state, PLAY)
            press("up", held={"up"})
            press(None, held={"up"})                     # держат ту же стрелку — второй раз не считается
            self.assertLessEqual(len(sc.game._turns), 1)
            sc.game.score, sc.game.got = 4, 4
            sc.game.events.extend(["eat", "guard", "alert"])
            press()
            sc.game._finish()
            press(None, 0.5)
            self.assertFalse(press("ok"))                # слишком рано: Ди ещё кричит
            self.assertEqual(sc.game.state, OVER)
            press(None, 5.0)
            press("ok")
            self.assertEqual((sc.game.state, sc.game.best), (PLAY, 4))
            return press("back")

        result, show, pad, scores, levels, tunes = self.play(steps)
        self.assertIsNone(result)
        self.assertEqual([name for name in show.sounds if not name.startswith("spirit")],
                         ["codec", "hit", "eat", "alert", "hit"])
        self.assertEqual(show.pages, [snake.HINTS_PLAY, snake.HINTS_AGAIN, snake.HINTS_PLAY])
        self.assertEqual((scores, levels, tunes), ([4], [], ["death", None]))      # вторую попытку бросили без пайков
        self.assertEqual(len(pad.felt), 2 + 1 + 1 + 3)   # начало (дважды), тревога, конец, три крика

    def test_a_new_level_is_remembered(self):
        def steps(sc, press):
            press("triangle")
            game = sc.game
            game.got, game.open, game.score, game.state = 7, True, 12, DIVE
            press(None, 2.0)
            self.assertEqual((game.level, game.state), (2, READY))
            return press("back")

        _result, show, _pad, scores, levels, _tunes = self.play(steps, best=5, level=1)
        self.assertEqual((scores, levels), ([12], [2]))
        self.assertEqual(show.pages, [snake.HINTS_PLAY, snake.HINTS_TALK])

    def test_leaving_midway_keeps_the_record(self):
        def steps(sc, press):
            press("triangle")
            sc.game.score = sc.game.got = 4
            return press("back")

        self.assertEqual(self.play(steps, best=3)[3], [4])

    def test_reset_midway_keeps_the_record_too(self):
        def steps(sc, press, score=4):
            press("triangle")
            sc.game.score = sc.game.got = score
            press()
            return picker.CANCELLED

        result, _show, _pad, scores, *_ = self.play(steps, best=3)
        self.assertEqual((result, scores), (picker.CANCELLED, [4]))
        self.assertEqual(self.play(lambda sc, press: steps(sc, press, 0))[3], [])   # ничего не собрали — и записывать нечего

    def test_leaving_from_the_hatch_opens_the_next_level(self):
        for how in ("back", None):
            for level, opened in ((1, [2]), (5, [])):
                def steps(sc, press):
                    press("triangle")
                    game = sc.game
                    game.got = game.place.need
                    game.score, game.open, game.state, game.since = game.base + game.got, True, DIVE, 0.0
                    return press("back", DT) if how else picker.CANCELLED

                _result, _show, _pad, scores, levels, _tunes = self.play(steps, level=level)
                self.assertEqual((scores, levels), ([sum(one.need for one in LEVELS[:level + 1])], opened))

    def test_closing_at_the_very_moment_loses_nothing(self):
        """Игра только что кончилась или открылся уровень, а меню уже закрыли: разобрать событие не успели."""
        def died(sc, press):
            press("triangle")
            sc.game.score = sc.game.got = 4
            sc.game._finish()
            return picker.CANCELLED

        def passed(sc, press):
            press("triangle")
            sc.game.open_level(1)
            sc.game.events.append("clear")
            return picker.CANCELLED

        def won(sc, press):
            press("triangle")
            sc.game.score, sc.game.got, sc.game.state = 50, 9, WIN
            return picker.CANCELLED

        self.assertEqual(self.play(died)[3:5], ([4], []))
        self.assertEqual(self.play(passed)[3:5], ([5], [1]))
        self.assertEqual(self.play(won, level=5)[3:5], ([50], []))

    def test_the_result_is_told_once(self):
        def steps(sc, press):
            press("triangle")
            sc.game.score = sc.game.got = 4
            sc.game._finish()
            press(None, 1.0)
            return press("back")

        self.assertEqual(self.play(steps)[3], [4])

    def test_opens_as_a_live_page(self):
        """Настоящая живая страница: одна кнопка «назад» — и выход."""
        class Show(Splash):
            def show_page(self, page, _hint):
                self.pages.append(page["kind"])

        class Buttons(Pad):
            presses = 0

            def buttons(self, index):
                if index:
                    return None
                self.presses += 1
                return picker.BUTTON_B if self.presses > 5 else 0

            def stick_y(self, _index):
                return 0

            stick_x = right_trigger = left_trigger = stick_y

        now = [0.0]
        result = snake.play(Show(), Buttons(), lambda *a: picker.live(
            *a, keyboard=lambda _k: False, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)))
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
