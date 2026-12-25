"""Мини-игра «Змейка»: правила, часовые, честность складов, кнопки."""
import ctypes
import random
import unittest
from collections import deque
from unittest import mock

from shadowmoses import gdip, picker, snake, splash
from shadowmoses.snake import (COLS, DOWN, GRACE, GUARDS_AT, HEAL, HIDE, LEFT, LIVES, NOTICE, OVER, PLAY, READY, RIGHT, ROOMS,
                               ROWS, SAFE, SEE, START, UP, WAYS, Game, Guard, SnakeScene)

DT = 1 / 60


def game(seed=1, best=0, room=0):
    made = Game(best, random.Random(seed))
    made.room = room - 1
    made.state = OVER
    made.start()
    made.ration = (0, 0)
    made._crate_at = made._guard_at = 1e9  # часовые и коробки сами не появляются — только те, что поставит тест
    made.since = 9.0                       # уже разогналась
    return made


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
        self.assertEqual(g.way, LEFT)
        self.assertEqual((g.lives, len(g.body)), (LIVES, len(START)))

    def test_ration_makes_it_longer(self):
        g = game()
        g.ration = (8, 12)
        go(g, 1.2)
        self.assertEqual((g.score, list(g.events)), (1, ["eat"]))
        self.assertEqual(len(g.body), len(START) + 1)
        self.assertNotIn(g.ration, g.blocks | set(g.body) | {None})

    def test_every_eighth_ration_heals(self):
        g = game()
        g.score, g.lives, g.ration = HEAL - 1, 1, (7, 12)
        go(g, 0.6)
        self.assertEqual((g.lives, "heal" in g.events), (2, True))
        g.score, g.lives, g.ration = HEAL * 2 - 1, LIVES, (g.body[0][0] + 2, 12)
        go(g, 0.6)
        self.assertEqual((g.score, g.lives), (HEAL * 2, LIVES))

    def test_wall_takes_a_life_and_turns_it_where_there_is_room(self):
        g = game()
        g.body, g.tail_from = deque([(COLS - 1, 5), (COLS - 2, 5), (COLS - 3, 5), (COLS - 4, 5)]), (COLS - 4, 5)
        g._tail = set(list(g.body)[1:])
        go(g, GRACE + 0.1)
        self.assertEqual((g.lives, g.state, list(g.events)), (LIVES - 1, PLAY, ["crash"]))
        go(g, 0.3)
        self.assertEqual(g.way, DOWN)       # вниз свободных клеток больше, чем вверх

    def test_there_is_a_moment_to_turn_at_the_wall(self):
        g = game()
        g.body, g.tail_from = deque([(COLS - 1, 5), (COLS - 2, 5), (COLS - 3, 5), (COLS - 4, 5)]), (COLS - 4, 5)
        g._tail = set(list(g.body)[1:])
        go(g, GRACE * 0.7)
        g.turn(UP)
        go(g, 0.4)
        self.assertEqual((g.lives, g.way), (LIVES, UP))

    def test_early_turn_waits_for_a_gap_but_not_for_long(self):
        g = game()
        g.body = deque([(4, 8), (3, 8), (2, 8), (1, 8)])     # внизу ящик (5…7, 9)
        g._tail, g.progress = set(list(g.body)[1:]), 0.0
        go(g, 0.2)                                            # уже ползёт в клетку (5, 8)
        g.turn(DOWN)                                          # под ней ящик: ползёт прямо
        go(g, 0.25)
        self.assertEqual((g.way, g.lives), (RIGHT, LIVES))
        go(g, 1.0)                                            # ящик давно позади, а поворот уже забыт
        self.assertEqual((g.way, len(g._turns)), (RIGHT, 0))

    def test_nowhere_to_go_is_the_end(self):
        g = game(best=3)
        g.score = 5
        g.body = deque([(1, 0), (2, 0), (2, 1), (1, 1), (0, 1), (0, 2), (1, 2)])
        g._tail, g.way = set(list(g.body)[1:]) | {(0, 0)}, LEFT
        go(g, GRACE + 0.1)
        self.assertEqual((g.state, g.record, g.best, g.events[-1]), (OVER, True, 5, "over"))
        g.start()
        self.assertEqual((g.state, g.score, g.lives, g.room), (PLAY, 0, LIVES, 1))   # другой склад

    def test_three_misses_are_the_end(self):
        g = game()
        for _ in range(LIVES):
            g.safe = 0.0
            g._hurt("crash")
        self.assertEqual((g.state, g.events[-1]), (OVER, "over"))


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

    def test_the_one_who_noticed_leaves_and_another_comes(self):
        g = game()
        g.score, g._guard_at = GUARDS_AT[0], 0.0
        guard = put(g, 9, 12, 180.0)
        go(g, NOTICE + 0.2)
        self.assertIsNotNone(guard.gone)
        go(g, snake.LEAVE + 0.1)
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
        for seed in range(40):
            g = game(seed, room=seed % len(ROOMS))
            guard = g._new_guard()
            self.assertIsNotNone(guard)
            self.assertGreaterEqual(len(guard.route), 5)
            self.assertFalse(set(guard.route) & (g.blocks | g._tail))
            self.assertFalse(g.sees(guard, *g.head))


class RoomTests(unittest.TestCase):
    def test_no_dead_ends_and_the_start_is_clear(self):
        for i in range(len(ROOMS)):
            g = game(room=i)
            free = {(x, y) for x in range(COLS) for y in range(ROWS)} - g.blocks
            self.assertFalse({(x, y) for x in range(2, 20) for y in (11, 12, 13)} & g.blocks, i)
            reached, queue = {START[0]}, [START[0]]
            while queue:
                x, y = queue.pop()
                near = [(x + dx, y + dy) for dx, dy in WAYS.values() if (x + dx, y + dy) in free]
                self.assertGreaterEqual(len(near), 2, (i, x, y))
                queue += [cell for cell in near if cell not in reached]
                reached.update(near)
            self.assertEqual(reached, free, i)

    def test_rules_hold_whatever_the_player_does(self):
        for seed in range(12):
            rng = random.Random(seed)
            g = Game(0, random.Random(seed))
            g.room = seed % len(ROOMS) - 1
            g.state = OVER
            g.start()
            for frame in range(60 * 60):
                if rng.random() < 0.06:
                    g.turn(rng.choice(list(WAYS.values())))
                g.step(rng.choice((1 / 60, 1 / 60, 1 / 30, 0.05)))
                if g.state != PLAY:
                    break
                cells = list(g.body)
                self.assertEqual(len(cells), len(set(cells)))
                self.assertEqual(len(cells) + g._grow, len(START) + g.score)
                self.assertTrue(all(0 <= x < COLS and 0 <= y < ROWS and (x, y) not in g.blocks for x, y in cells))
                self.assertTrue(0 < g.lives <= LIVES)
                self.assertLessEqual(len(g.guards), len(GUARDS_AT) + 1)
                self.assertIsNotNone(g.ration)

    def test_ranks(self):
        self.assertEqual([snake.rank(n) for n in (0, 4, 5, 20, 50, 999)],
                         ["Дождевой червь", "Дождевой червь", "Ужик", "Кобра", "Большой змей", "Живая легенда"])
        self.assertEqual([snake._rations(n) for n in (1, 3, 5, 11, 21, 22)], ["паёк", "пайка", "пайков", "пайков", "паёк", "пайка"])


class PathTests(unittest.TestCase):
    """Путь, по которому рисуется змейка (клетка — одна точка экрана)."""

    @staticmethod
    def path(g):
        return snake._Path(g.trace(), min(1.0, g.progress), 1.0)

    def test_length_does_not_change_on_the_way(self):
        g = game()
        for _ in range(100):
            g.step(DT)
            path = self.path(g)
            self.assertAlmostEqual(path.long, len(g.body) - 1 + g._grow)
            self.assertAlmostEqual(path.at(-1)[0], g.head[0])
        g.ration = (g.body[0][0] + 1, 12)                     # съела — вытягивается, хвост ждёт на месте
        lengths = []
        for _ in range(40):
            g.step(DT)
            lengths.append(self.path(g).long)
        self.assertTrue(all(b >= a - 1e-6 for a, b in zip(lengths, lengths[1:])))
        self.assertEqual((g.score, g.lives), (1, LIVES))
        self.assertAlmostEqual(lengths[-1] - lengths[0], 1.0)

    def test_moves_smoothly_around_corners(self):
        g = game(3)
        g.score, last = 0, None
        for frame in range(900):
            if frame % 25 == 24:
                g.turn((UP, LEFT, DOWN, RIGHT)[frame // 25 % 4])
            g.safe = 1.0
            g.step(DT)
            path = self.path(g)
            points = [path.at(path.long * i / 12) for i in range(13)]
            if last is not None and g.state == PLAY and len(g.body) == long:
                for (x0, y0), (x1, y1) in zip(last, points):
                    self.assertLess(abs(x1 - x0) + abs(y1 - y0), 0.45)
            last, long = points, len(g.body)

    def test_rounded_corner_stays_inside_the_cell(self):
        g = game()
        g.body, g.tail_from, g.progress = deque([(5, 3), (5, 4), (5, 5), (4, 5), (3, 5)]), (2, 5), 0.5
        line = self.path(g).line(3.4)
        self.assertEqual(line[0], tuple(g.head))
        self.assertGreater(len(line), 6)
        for x, y in line:
            self.assertTrue(abs(x - 5) < 0.5 and y <= 5 or abs(y - 5) < 0.5 and x <= 5)
        self.assertNotIn((5, 5), line)


class SceneTests(unittest.TestCase):
    def setUp(self):
        gdip.startup()

    def test_draws_every_moment_on_any_screen(self):
        for width, height in ((320, 180), (430, 180), (240, 180)):
            image = splash.DibImage(width, height)
            with gdip.Graphics(image.dc) as g:
                for best in (0, 7):
                    scene = SnakeScene(Game(best, random.Random(3)))
                    one = scene.game
                    for i in range(90):                      # рация перед операцией
                        scene.live(g, width, height, 0.25, i / 6, 1 / 6, 1.0)
                    self.assertEqual(scene.spoken, len(scene.lines))
                    one.start()
                    one.guards = [one._new_guard() for _ in range(2)]
                    one.crate, one.crate_left = (9, 1), 2.0
                    scene.say("Часовой!")
                    for i in range(40):
                        scene.live(g, width, height, 0.25, i / 30, 1 / 30, 1.0)
                    one.hidden, one.guards[0].curious = 1.5, True
                    scene.live(g, width, height, 0.25, 2.0, 1 / 30, 0.5)
                    one.hidden = 0.0
                    one._hurt("alert")
                    one.guards[0].gone = 0.2
                    scene.live(g, width, height, 0.25, 2.1, 1 / 30, 1.0)
                    one.lives = 1
                    scene.live(g, width, height, 0.25, 2.2, 1 / 30, 1.0)
                    one._hurt("alert")
                    self.assertEqual(one.state, OVER)
                    for i in range(60):                      # «Снейк? Снейк?! СНЕЕЕЙК!»
                        scene.live(g, width, height, 0.25, 3 + i / 15, 1 / 15, 1.0)
            image.close()

    def test_darkness_under_the_radio_looks_the_same_both_ways(self):
        """Пока рация проступает, поле темнят сверху, потом рисуют сразу тёмным: на глаз — без скачка."""
        shots = []
        for since in (0.5999, 0.7):
            image = splash.DibImage(640, 360)
            self.addCleanup(image.close)
            scene = SnakeScene(Game(7, random.Random(3)))
            scene.game.start()
            scene.game.guards = [scene.game._new_guard() for _ in range(2)]
            for guard in scene.game.guards:
                guard.age = 9.0
            scene.game.state, scene.game.since = OVER, since
            with gdip.Graphics(image.dc) as g:
                g.clear(gdip.argb(255, 10, 30, 90))
                scene.live(g, 640, 360, 0.5, 1.0, 0.0, 1.0)
            splash.gdi32.GdiFlush()
            shots.append(ctypes.string_at(image.bits, 640 * 360 * 4))
        self.assertEqual(scene._radio_in(), 1.0)
        # поле целиком, кроме самой рации посередине: там голос уже шевелит столбики
        fx, fy, c = scene.place(640, 0.5)
        rows = [y for y in range(round(fy), round(fy + c * ROWS), 3) if abs(y - fy - c * ROWS / 2) > 80]
        strips = [b"".join(shot[(y * 640 + round(fx)) * 4:(y * 640 + 620) * 4] for y in rows) for shot in shots]
        self.assertLessEqual(max(abs(p - q) for p, q in zip(*strips)), 6)

    def test_ready_pictures_are_shared_by_all_openings(self):
        image = splash.DibImage(320, 180)
        self.addCleanup(image.close)

        def visit():
            scene = SnakeScene(Game(0, random.Random(3)))
            with gdip.Graphics(image.dc) as g:
                for i in range(40):
                    scene.live(g, 320, 180, 0.25, i / 30, 1 / 30, 1.0)
                scene.game.start()
                scene.live(g, 320, 180, 0.25, 2.0, 1 / 30, 1.0)
            return dict(SnakeScene._plates), scene._di._halo

        first = visit()
        self.assertEqual(set(first[0]), {"поле", "поле в темноте", "рация"})
        with mock.patch.object(gdip.Image, "blank", side_effect=AssertionError("рисует заново")):
            self.assertEqual(visit(), first)

    def test_field_fits_the_screen(self):
        scene = SnakeScene(Game())
        for width, s in ((1920, 1.5), (3440, 2.0), (2560, 1.5), (1024, 1.0), (1280, 1.0)):
            fx, fy, c = scene.place(width, s)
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
    def play(self, steps, best=0):
        """steps(scene, tick) — что происходит, пока игра открыта."""
        show, pad, scores = Splash(), Pad(), []
        scene = SnakeScene(Game(best, random.Random(5)))

        def live(_splash, _xinput, page, tick):
            self.assertIs(page["scene"], scene)
            result = steps(scene, tick)
            return None if result is True else result     # как настоящая picker.live: tick сказал «всё» — это None

        result = snake.play(show, pad, live, best, scores.append, scene)
        return result, show, pad, scores

    def test_from_the_briefing_to_the_second_try(self):
        def steps(scene, tick):
            self.assertFalse(tick(None, set()))
            scene.spoken = 1
            self.assertFalse(tick(None, set()))
            self.assertFalse(tick("ok", {"ok"}))
            self.assertEqual(scene.game.state, PLAY)
            tick("up", {"up"})
            tick(None, {"up"})                           # держат ту же стрелку — второй раз не считается
            tick("left", {"up", "left"})
            self.assertEqual(list(scene.presses), [UP, LEFT])
            scene.game.score = 4
            scene.game.events.extend(["eat", "guard", "alert"])
            scene.game._finish()
            tick(None, set())
            self.assertFalse(tick("ok", {"ok"}))         # слишком рано: Ди ещё кричит
            self.assertEqual(scene.game.state, OVER)
            scene.game.since = 1.0
            tick("ok", {"ok"})
            self.assertEqual((scene.game.state, scene.game.best), (PLAY, 4))
            return tick("back", {"back"})

        result, show, pad, scores = self.play(steps)
        self.assertIsNone(result)
        self.assertEqual(show.sounds, ["codec", "spirit3", "eat", "alert", "static"])
        self.assertEqual(show.pages, [snake.HINTS_PLAY, snake.HINTS_AGAIN, snake.HINTS_PLAY])
        self.assertEqual((scores, len(pad.felt)), ([4], 2))    # вторую попытку бросили без пайков

    def test_leaving_midway_keeps_the_record(self):
        def steps(scene, tick):
            tick("ok", {"ok"})
            scene.game.score = 9
            return tick("back", {"back"})

        self.assertEqual(self.play(steps, best=5)[3], [9])

    def test_reset_midway_keeps_the_record_too(self):
        def steps(scene, tick, score=9):
            tick("ok", {"ok"})
            scene.game.score = score
            tick(None, set())
            return picker.CANCELLED

        result, _show, _pad, scores = self.play(steps, best=5)
        self.assertEqual((result, scores), (picker.CANCELLED, [9]))
        self.assertEqual(self.play(lambda scene, tick: steps(scene, tick, 0))[3], [])   # ничего не собрали — и записывать нечего

    def test_new_record_and_milestones_are_announced_once(self):
        def steps(scene, tick):
            tick("ok", {"ok"})
            said = []
            for score in range(1, 25):
                scene.game.score = score
                scene.game.events.append("eat")
                scene.note = ""
                tick(None, set())
                if scene.note:
                    said.append((score, scene.note))
            self.assertEqual([n for n, _text in said], [6, snake.COBRA])
            return True

        self.play(steps, best=5)

    def test_every_event_has_words_or_silence(self):
        for event in ("guard", "crate", "alert", "crash", "hide", "heal"):
            self.assertTrue(snake.NOTES[event])
        self.assertEqual(set(snake.SOUNDS), {"eat", "heal", "hide", "alert", "crash", "over", "guard", "crate"})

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

    def test_ready_until_the_button(self):
        self.assertEqual(Game().state, READY)


if __name__ == "__main__":
    unittest.main()
