import ctypes
import math
import random
import unittest
from collections import deque

from shadowmoses import gdip, picker, splash, tanks
from shadowmoses.tanks import (BASE, BASE_HP, BORN, BRICK, BUSH, CLEAR, COLS, DOWN, DUEL, EMPTY, END, H, HEAVY, HOMES,
                               LEFT, LEVELS, MENU, OVER, PLAIN, PLAY, POINT, RIGHT, ROWS, STAGE, STEEL, TEAM, UP, W, WATER,
                               WAYS, WIN, WINS, Game, Gift, Shell, Tank, TanksScene)

STEPS = (1 / 60, 1 / 30, 0.05)


def field(mode=TEAM, crew=1, seed=1) -> Game:
    """Пустое поле: стены ставит сам тест, врагов нет."""
    game = Game(0, random.Random(seed))
    game.mode = mode
    for n in range(2 if mode == DUEL else crew):
        game.join(n)
    game.begin()
    game.walls = bytearray(W * H)
    if mode == TEAM:
        for x, y in ((18, 24), (19, 24), (18, 25), (19, 25)):
            game.walls[y * W + x] = BASE
    game.queue.clear()
    game.state, game.since = PLAY, 0.0
    game._gift_in = 1e9
    for p in game.players:
        p.ready = True
        if p.tank is not None:
            p.tank.shield = 0.0
    game.events.clear()
    return game


def put(game: Game, what: int, *spots) -> None:
    for x, y in spots:
        game.walls[y * W + x] = what


def enemy(game: Game, x: float, y: float, kind=PLAIN, way=DOWN, **more) -> Tank:
    """Враг, который ни о чём не думает."""
    tank = Tank(1, kind, x, y, way, hp=tanks.KINDS[kind].hp, age=BORN, **more)
    tank.stun = 1e9
    game.tanks.append(tank)
    return tank


def run(game: Game, seconds: float, dt: float = 1 / 60) -> None:
    for _ in range(round(seconds / dt)):
        game.step(dt)


def names(game: Game) -> list[str]:
    return [event[0] for event in game.events]


class Fields(unittest.TestCase):
    def test_levels_have_the_right_size(self):
        self.assertEqual(8, len(LEVELS))
        for rows in [level.rows for level in LEVELS] + list(tanks.ARENAS):
            self.assertEqual([COLS] * ROWS, [len(row) for row in rows])
        for level in LEVELS:
            self.assertTrue(10 <= len(level.enemies) <= 20 and set(level.enemies) <= set(tanks.KINDS), level.name)
            self.assertLess(len(level.name), 18)

    def test_every_way_is_open(self):
        """Туда, откуда выезжают враги и игроки, ничего не поставлено, и до базы можно добраться, даже не пробивая сталь."""
        for number, level in enumerate(LEVELS):
            game = Game()
            game.join(0)
            game.begin(number)
            for x, y in tanks.NEW_SPOTS + HOMES:
                self.assertEqual({EMPTY}, {game.wall(x + i, y + j) for i in (0, 1) for j in (0, 1)}, level.name)
            for start in tanks.NEW_SPOTS:
                self.assertIn((9, 11), self._reach(game, (start[0] // 2, start[1] // 2)), level.name)

    def test_duel_fields_are_fair(self):
        for rows in tanks.ARENAS:
            self.assertEqual([row[::-1] for row in rows], list(rows))         # слева и справа одинаково
        for i in range(len(tanks.ARENAS)):
            game = field(DUEL)
            game.round = i
            game._stage()
            for (x, y), _way in tanks.CORNERS:
                self.assertEqual({EMPTY}, {game.wall(x + a, y + b) for a in (0, 1) for b in (0, 1)})
            self.assertIn((17, 6), self._reach(game, (1, 6)))

    @staticmethod
    def _reach(game: Game, start: tuple[int, int]) -> set:
        seen, line = {start}, [start]
        while line:
            x, y = line.pop()
            for dx, dy in WAYS:
                if (x + dx, y + dy) not in seen and game._price(x + dx, y + dy) is not None:
                    seen.add((x + dx, y + dy))
                    line.append((x + dx, y + dy))
        return seen


class Driving(unittest.TestCase):
    def test_drives_at_its_speed_whatever_the_frame(self):
        for dt in STEPS:
            game = field()
            tank = game.players[0].tank
            tank.x, tank.y = 0.0, 4.0
            game.control(0, RIGHT, False)
            run(game, 1.0, dt)
            self.assertAlmostEqual(tanks.SPEED, tank.x, delta=0.3)
            self.assertEqual(4.0, tank.y)

    def test_stops_exactly_at_the_wall(self):
        for what in (BRICK, STEEL, WATER):
            game = field()
            tank = game.players[0].tank
            tank.x, tank.y = 0.0, 4.0
            put(game, what, (9, 5))                      # достаточно одной половинки на пути
            game.control(0, RIGHT, False)
            run(game, 2.0)
            self.assertAlmostEqual(7.0, tank.x)
            self.assertEqual(4.0, tank.y)

    def test_bushes_do_not_stop(self):
        game = field()
        tank = game.players[0].tank
        tank.x, tank.y = 0.0, 4.0
        put(game, BUSH, (6, 4), (6, 5))
        game.control(0, RIGHT, False)
        run(game, 2.0)
        self.assertGreater(tank.x, 9)

    def test_field_edges(self):
        for way, spot in ((UP, (8.0, 0.0)), (LEFT, (0.0, 8.0)), (RIGHT, (W - 2.0, 8.0)), (DOWN, (8.0, H - 2.0))):
            game = field()
            tank = game.players[0].tank
            tank.x, tank.y = 8.0, 8.0
            game.control(0, way, False)
            run(game, 8.0)
            self.assertAlmostEqual(0.0, math.dist(spot, (tank.x, tank.y)))

    def test_turn_fits_into_the_gap(self):
        """Повернул чуть раньше или чуть позже прохода — всё равно в него попадает."""
        for off in (-0.45, -0.2, 0.2, 0.45):
            for dt in STEPS:
                game = field()
                tank = game.players[0].tank
                put(game, STEEL, *((x, y) for x in range(W) for y in (6, 7) if x not in (12, 13)))
                tank.x, tank.y, tank.way = 12.0 + off, 8.0, RIGHT
                game.control(0, UP, False)
                run(game, 1.2, dt)
                self.assertEqual(12.0, tank.x)
                self.assertLess(tank.y, 4.5, (off, dt))

    def test_turn_back_does_not_shift(self):
        game = field()
        tank = game.players[0].tank
        tank.x, tank.y, tank.way = 10.3, 8.0, RIGHT
        game.control(0, LEFT, False)
        run(game, 0.1)
        self.assertEqual(8.0, tank.y)
        self.assertLess(tank.x, 10.3)

    def test_tanks_do_not_pass_through_each_other(self):
        for dt in STEPS:
            game = field()
            tank = game.players[0].tank
            tank.x, tank.y = 0.0, 4.0
            other = enemy(game, 8.0, 5.5)
            game.control(0, RIGHT, False)
            run(game, 3.0, dt)
            self.assertAlmostEqual(6.0, tank.x, delta=0.001)
            self.assertEqual((8.0, 5.5), (other.x, other.y))


class Shooting(unittest.TestCase):
    def shot(self, game: Game, x: float, y: float, way: int, who: Tank, power=False, speed=tanks.SHELL) -> Shell:
        shell = Shell(who, x, y, way, speed, power)
        who.shots += 1
        game.shells.append(shell)
        return shell

    def test_one_shell_at_a_time(self):
        game = field()
        game.players[0].tank.y = 12.0
        game.control(0, None, True)
        run(game, 0.2)
        self.assertEqual(1, len(game.shells))
        run(game, 2.0)
        self.assertGreaterEqual(names(game).count("shot"), 2)        # держать кнопку — стреляет сам

    def test_two_shells_with_two_stars(self):
        game = field()
        game.players[0].tank.tier = 2
        game.control(0, None, True)
        run(game, 0.5)
        self.assertEqual(2, len(game.shells))

    def test_button_that_ends_the_pause_does_not_shoot(self):
        game = field()
        game.pause(True)
        run(game, 1.0)
        self.assertEqual(0.0, game.since)
        game.pause(False)
        game.control(0, None, True)
        run(game, 0.5)
        self.assertEqual([], game.shells)
        game.control(0, None, False)
        game.control(0, None, True)
        run(game, 0.1)
        self.assertEqual(1, len(game.shells))

    def test_brick_breaks_by_halves(self):
        for dt in STEPS:
            game = field()
            put(game, BRICK, *((x, y) for x in range(8, 14) for y in (10, 11, 12, 13)))
            self.shot(game, 4.0, 12.0, RIGHT, game.players[0].tank)
            run(game, 1.0, dt)
            gone = [(x, y) for x in range(8, 14) for y in (10, 11, 12, 13) if game.wall(x, y) == EMPTY]
            self.assertEqual([(8, 11), (8, 12)], gone)
            self.assertEqual({(8, 11), (8, 12)}, game.changed)

    def test_steel_needs_the_best_gun(self):
        for power, left in ((False, STEEL), (True, EMPTY)):
            game = field()
            put(game, STEEL, (8, 11), (8, 12))
            self.shot(game, 4.0, 12.0, RIGHT, game.players[0].tank, power)
            run(game, 1.0)
            self.assertEqual(left, game.wall(8, 11))
            self.assertEqual([], game.shells)

    def test_water_and_bushes_let_shells_through(self):
        game = field()
        put(game, WATER, (8, 11), (8, 12))
        put(game, BUSH, (9, 11), (9, 12))
        shell = self.shot(game, 4.0, 12.0, RIGHT, game.players[0].tank)
        run(game, 0.5)
        self.assertGreater(shell.x, 10)

    def test_hit_is_exactly_what_is_seen(self):
        """Снаряд задел нарисованную броню хоть краем — попал; прошёл рядом — нет. При любом шаге времени."""
        for dt in STEPS:
            for speed in (tanks.SHELL, tanks.FAST_SHELL):
                for off in (-1.3, -1.08, -1.05, -0.9, 0.0, 0.9, 1.05, 1.08, 1.3):
                    game = field()
                    target = enemy(game, 20.0, 8.0)
                    self.shot(game, 12.0, 9.0 + off, RIGHT, game.players[0].tank, speed=speed)
                    run(game, 1.0, dt)
                    seen = abs(off) < 1 - tanks.BODY + tanks.WIDE
                    self.assertEqual(seen, target not in game.tanks, (off, dt, speed))

    def test_every_shell_meets_the_other(self):
        for dt in STEPS:
            game = field()
            foe = enemy(game, 30.0, 8.0)
            self.shot(game, 4.0, 9.0, RIGHT, game.players[0].tank, speed=tanks.FAST_SHELL)
            self.shot(game, 25.0, 9.0, LEFT, foe, speed=tanks.FAST_SHELL)
            run(game, 1.0, dt)
            self.assertIn("clash", names(game))
            self.assertIn(foe, game.tanks)
            self.assertEqual((0, 0), (foe.shots, game.players[0].tank.shots))

    def test_heavy_takes_four(self):
        game = field()
        foe = enemy(game, 20.0, 8.0, HEAVY)
        for left in (3, 2, 1):
            self.shot(game, 16.0, 9.0, RIGHT, game.players[0].tank)
            run(game, 0.5)
            self.assertEqual(left, foe.hp)
        self.shot(game, 16.0, 9.0, RIGHT, game.players[0].tank)
        run(game, 0.5)
        self.assertNotIn(foe, game.tanks)
        self.assertEqual(1, game.players[0].kills[HEAVY])

    def test_friend_freezes_but_lives(self):
        game = field(crew=2)
        one, two = (p.tank for p in game.players)
        two.x, two.y = 20.0, 8.0
        self.shot(game, 16.0, 9.0, RIGHT, one)
        run(game, 0.5)
        self.assertGreater(two.stun, 1.0)
        self.assertEqual(3, game.players[1].lives)
        game.control(1, RIGHT, True)
        run(game, 0.5)
        self.assertEqual(20.0, two.x)
        run(game, 2.0)
        self.assertGreater(two.x, 21.0)

    def test_enemies_do_not_hit_each_other(self):
        game = field()
        one, two = enemy(game, 4.0, 8.0), enemy(game, 12.0, 8.0)
        self.shot(game, 8.0, 9.0, RIGHT, one)
        run(game, 1.0)
        self.assertIn(two, game.tanks)

    def test_shield_saves(self):
        game = field()
        foe, tank = enemy(game, 4.0, 8.0), game.players[0].tank
        tank.x, tank.y, tank.shield = 12.0, 8.0, 1.0
        self.shot(game, 8.0, 9.0, RIGHT, foe)
        run(game, 0.5)
        self.assertIs(tank, game.players[0].tank)
        self.assertIn("shield", names(game))

    def test_newborn_cannot_be_hit(self):
        game = field()
        foe = enemy(game, 12.0, 8.0)
        foe.age = 0.0
        self.shot(game, 4.0, 9.0, RIGHT, game.players[0].tank)
        run(game, 0.8)
        self.assertIn(foe, game.tanks)


class Battle(unittest.TestCase):
    def test_base_falls_after_three_hits_with_pauses(self):
        game = field()
        foe = enemy(game, 18.0, 16.0)
        shots = 0
        while game.base and shots < 60:
            game.shells.append(Shell(foe, 19.0, 21.0, DOWN, 15.0))
            foe.shots += 1
            shots += 1
            run(game, 0.5)
        self.assertGreater(shots * 0.5, 2 * tanks.BASE_SAFE)             # успеть помочь есть время
        self.assertEqual([2, 1, 0], [event[3] for event in game.events if event[0] == "base"])
        run(game, 2.0)
        self.assertEqual((OVER, "base"), (game.state, game.why))

    def test_own_shell_does_not_hurt_the_base(self):
        game = field()
        game.shells.append(Shell(game.players[0].tank, 19.0, 21.0, DOWN, 15.0))
        game.players[0].tank.shots += 1
        run(game, 1.0)
        self.assertEqual(BASE_HP, game.base)

    def test_lost_tanks_end_the_game(self):
        game = field()
        for lives in (2, 1, 0):
            tank = game.players[0].tank
            tank.shield = 0.0
            game._destroy(tank, enemy(game, 0.0, 0.0))
            game.tanks = [t for t in game.tanks if t.who >= 0]
            self.assertEqual(lives, game.players[0].lives)
            run(game, 2.5)
        self.assertEqual((OVER, "tanks"), (game.state, game.why))
        self.assertFalse(game.players[0].tank)
        self.assertTrue(game.go())                                       # ✕ — тот же уровень ещё раз
        self.assertEqual((STAGE, 0, 3), (game.state, game.level, game.players[0].lives))

    def test_level_is_cleared(self):
        game = field()
        foe = enemy(game, 4.0, 8.0)
        game._destroy(foe, game.players[0].tank)
        run(game, 2.0)
        self.assertEqual((CLEAR, 1, 1), (game.state, game.score, game.best))
        self.assertTrue(game.record)
        game.go()
        self.assertEqual((STAGE, 1, 1), (game.state, game.level, game.score))

    def test_last_level_opens_a_harder_circle(self):
        game = field()
        game.level = len(LEVELS) - 1
        game._destroy(enemy(game, 4.0, 8.0), game.players[0].tank)
        run(game, 2.0)
        self.assertEqual(WIN, game.state)
        game.go()
        self.assertEqual((0, 1), (game.level, game.circle))
        self.assertNotIn(PLAIN, [kind for kind, _gift in game.queue])
        for _ in range(4):                                               # злее некуда — но не ломается
            game.circle += 1
            game._stage()
        self.assertEqual({HEAVY}, {kind for kind, _gift in game.queue})

    def test_second_player_joins_in_the_middle(self):
        game = field()
        self.assertTrue(game.join(1))
        self.assertFalse(game.join(1))
        run(game, 0.1)
        self.assertEqual(HOMES[1], (game.players[1].tank.x, game.players[1].tank.y))
        self.assertTrue(game.two)

    def test_does_not_appear_on_a_head(self):
        game = field()
        game.tanks[0].x, game.tanks[0].y = 18.0, 0.0                     # игрок стоит на выезде врагов
        enemy(game, 0.0, 0.0)
        game.queue = [(PLAIN, False)] * 2
        run(game, 1.0)
        self.assertEqual({(0.0, 0.0), (36, 0)}, {(t.x, t.y) for t in game.enemies})

    def test_borrows_a_spare_tank(self):
        game = field(crew=2)
        one, two = game.players
        one.lives, one.tank = 0, None
        game.tanks = [two.tank]
        run(game, 1.0)
        self.assertIsNone(one.tank)
        game.control(0, None, True)
        run(game, 0.1)
        self.assertEqual((1, 2), (one.lives, two.lives))
        self.assertIsNotNone(one.tank)

    def test_gifts(self):
        for kind in tanks.GIFTS:
            game = field()
            tank, foe = game.players[0].tank, enemy(game, 4.0, 4.0)
            game.gift = Gift(kind, tank.x, tank.y)
            run(game, 0.1)
            self.assertIsNone(game.gift)
            if kind == tanks.STAR:
                self.assertEqual(1, tank.tier)
            elif kind == tanks.HELM:
                self.assertGreater(tank.shield, 9)
            elif kind == tanks.SPADE:
                self.assertEqual({STEEL}, {game.wall(x, y) for x, y in tanks.RING if (x, y) not in ((17, 24), (17, 25))})
                run(game, tanks.SHOVEL)
                self.assertNotIn(STEEL, game.walls)
            elif kind == tanks.TIMER:
                self.assertGreater(game.clock, 7)
            elif kind == tanks.BOMB:
                self.assertNotIn(foe, game.tanks)
            elif kind == tanks.SPARE:
                self.assertEqual(4, game.players[0].lives)

    def test_ring_never_covers_a_tank(self):
        game = field()
        tank = game.players[0].tank
        tank.x, tank.y = 17.0, 22.0
        game._ring(STEEL)
        self.assertEqual({EMPTY}, {game.wall(x, y) for x in (17, 18) for y in (22, 23)})
        self.assertEqual(STEEL, game.wall(20, 24))

    def test_gift_lies_where_a_tank_can_get(self):
        for number in range(len(LEVELS)):
            for seed in range(12):
                game = Game(0, random.Random(seed))
                game.join(0)
                game.begin(number)
                game._drop(tanks.GIFTS)
                x, y = int(game.gift.x), int(game.gift.y)
                walls = {game.wall(x + i, y + j) for i in (0, 1) for j in (0, 1)}
                self.assertFalse(walls & {STEEL, WATER, BASE}, LEVELS[number].name)


class Duel(unittest.TestCase):
    def test_up_to_five(self):
        game = field(DUEL)
        for n in range(WINS):
            loser, winner = game.players[1].tank, game.players[0].tank
            game._destroy(loser, winner)
            self.assertEqual((POINT, n + 1), (game.state, game.players[0].wins))
            game._destroy(winner, loser)                                 # догнал последний снаряд — счёт прежний
            self.assertEqual([n + 1, 0], [p.wins for p in game.players])
            run(game, 2.0)
            if n < WINS - 1:
                self.assertEqual(STAGE, game.state)
                run(game, 1.5)
                self.assertEqual(PLAY, game.state)
        self.assertEqual((END, 0), (game.state, game.winner))
        self.assertEqual(END, game.events[-1][0])
        game.go()
        self.assertEqual([0, 0], [p.wins for p in game.players])

    def test_clock_freezes_the_rival(self):
        game = field(DUEL)
        one, two = (p.tank for p in game.players)
        put(game, STEEL, (20, 11), (20, 12), (20, 13))
        game.gift = Gift(tanks.TIMER, one.x, one.y)
        game.control(1, UP, False)
        run(game, 0.1)
        at = two.y
        run(game, 1.0)
        self.assertEqual(at, two.y)
        run(game, 3.0)
        self.assertLess(two.y, at)

    def test_no_enemies_and_no_base(self):
        game = field(DUEL)
        run(game, 5.0)
        self.assertEqual([], game.enemies)
        self.assertNotIn(BASE, game.walls)


class Fights(unittest.TestCase):
    """Настоящие уровни; за игроков — случайные кнопки."""

    def test_nothing_breaks(self):
        for seed in range(8):
            rng, dt = random.Random(seed), STEPS[seed % 3]
            game = Game(0, random.Random(seed))
            game.join(0)
            if seed % 2:
                game.join(1)
            game.begin(seed)
            way, left = [None, None], 0.0
            for _ in range(round(25 / dt)):
                left -= dt
                if left <= 0:
                    left, way = 0.4, [rng.choice((UP, RIGHT, DOWN, LEFT, None)) for _ in range(2)]
                for n in range(2):
                    game.control(n, way[n], rng.random() < 0.8)
                game.step(dt)
                self.check(game)
                if game.state not in (STAGE, PLAY):
                    break

    def check(self, game: Game) -> None:
        for i, tank in enumerate(game.tanks):
            self.assertTrue(-1e-6 <= tank.x <= W - 2 + 1e-6 and -1e-6 <= tank.y <= H - 2 + 1e-6)
            cells = [game.wall(x, y) for x in range(math.floor(tank.x + 1e-4), math.ceil(tank.x + 2 - 1e-4))
                     for y in range(math.floor(tank.y + 1e-4), math.ceil(tank.y + 2 - 1e-4))]
            self.assertFalse(set(cells) & tanks.BLOCKS)
            self.assertEqual(tank.shots, sum(shell.tank is tank for shell in game.shells))
            for other in game.tanks[:i]:
                self.assertTrue(abs(other.x - tank.x) > 1.85 or abs(other.y - tank.y) > 1.85)


class Picture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gdip.startup()

    def draw(self, scene: TanksScene, width=320, height=180, s=0.25, alpha=1.0, dt=1 / 60) -> None:
        image = splash.DibImage(width, height)
        try:
            with gdip.Graphics(image.dc) as g:
                g.clear(gdip.argb(255, 10, 24, 62))
                scene.live(g, width, height, s, 1.0, dt, alpha)
        finally:
            image.close()

    def test_every_state_is_drawn(self):
        for width, height, s in ((320, 180, 0.25), (430, 180, 0.25), (240, 180, 0.25)):
            for mode, state in ((TEAM, MENU), (DUEL, MENU), (TEAM, STAGE), (TEAM, PLAY), (TEAM, CLEAR), (TEAM, OVER),
                                (TEAM, WIN), (DUEL, STAGE), (DUEL, PLAY), (DUEL, POINT), (DUEL, END)):
                scene = TanksScene(field(mode, crew=2), 4)
                game = scene.game
                enemy(game, 4.0, 4.0, HEAVY, gift=True)
                for kind in tanks.GIFTS:
                    game.gift = Gift(kind, 8.0, 8.0)
                    self.draw(scene, width, height, s)
                game.state, game.since = state, 1.4
                game.players[0].kills[PLAIN] = 3
                for alpha in (1.0, 0.4):
                    self.draw(scene, width, height, s, alpha)

    def test_every_event_is_drawn(self):
        scene = TanksScene(field(crew=2))
        game = scene.game
        shot = enemy(game, 4.0, 4.0)
        for event in (("shot", 5, 5, shot), ("brick", 5, 5, None), ("steel", 5, 5, None), ("armour", 5, 5, shot),
                      ("dust", 5, 5, BRICK), ("shield", 5, 5, shot), ("clash", 5, 5, None), ("boom", 5, 5, shot),
                      ("lost", 5, 5, game.players[0].tank),
                      ("base", 19, 24, 2), ("base", 19, 24, 0), ("stun", 5, 5, shot), ("gift", 5, 5, tanks.STAR),
                      ("take", 5, 5, (tanks.BOMB, 1)), ("enter", 5, 5, 0), (WIN, 5, 5, None)):
            game.events.append(event)
            for _ in range(3):
                self.draw(scene)
        self.assertEqual("shot", scene.events[0][0])

    def test_broken_brick_is_redrawn(self):
        scene = TanksScene(field())
        game = scene.game
        self.draw(scene)
        put(game, BRICK, (4, 4))
        game.changed.add((4, 4))
        self.draw(scene)
        self.assertEqual(set(), game.changed)

    def ground(self, *steps) -> bytes:
        """Поле после взрывов ("boom", x, y) и разбитых кирпичей ("brick", x, y), точка в точку."""
        scene = TanksScene(field())
        game = scene.game
        put(game, BRICK, *[(x, y) for x in range(8, 12) for y in range(8, 12)])
        image = splash.DibImage(320, 180)
        self.addCleanup(image.close)
        self.draw(scene)                                       # поле нарисовано до первого события
        for what, x, y in steps:
            if what == "boom":
                scene._marks.append((x, y))
            else:
                game.walls[y * W + x] = EMPTY
                game.changed.add((x, y))
            self.draw(scene)
        with gdip.Graphics(image.dc) as g:
            g.clear(0)
            scene._ground(g, 90, 10, 6, 0.25, 1.0)
        splash.gdi32.GdiFlush()
        return ctypes.string_at(image.bits, 320 * 180 * 4)

    def test_scorch_mark_stays_round_when_the_brick_under_it_breaks(self):
        first, second = ("boom", 8.6, 8.4), ("boom", 10.4, 9.0)
        whole = self.ground(("brick", 8, 8), ("brick", 9, 8), first, second)
        self.assertNotEqual(self.ground(("brick", 8, 8), ("brick", 9, 8)), whole)
        self.assertEqual(self.ground(first, second, ("brick", 8, 8), ("brick", 9, 8)), whole)
        self.assertEqual(self.ground(first, ("brick", 8, 8), second, ("brick", 9, 8)), whole)

    def test_field_is_whole_pixels_and_on_the_screen(self):
        scene = TanksScene(Game())
        for width, height, s in ((1920, 1080, 1.5), (3440, 1440, 2.0), (1280, 720, 1.0), (1366, 768, 768 / 720),
                                 (1024, 768, 768 / 720)):
            x, y, half = scene.field(width, s)
            self.assertTrue(all(isinstance(v, int) for v in (x, y, half)))
            self.assertGreater(x, tanks.FIELD_X * s - 1)
            self.assertLess(x + W * half, width)
            self.assertLess(y + H * half, 600 * s)

    def test_big_boom_stops_time_for_a_moment(self):
        scene = TanksScene(field())
        game = scene.game
        game.events.append(("lost", 5, 5, game.players[0].tank))
        scene.update(1 / 60)
        since = game.since
        scene.update(1 / 60)
        self.assertEqual(since, game.since)
        for _ in range(12):
            scene.update(1 / 60)
        self.assertGreater(game.since, since)


class Pad:
    """Геймпады понарошку: номер → (кнопки, стик x, стик y)."""

    def __init__(self, *present: int):
        self.now = {i: (0, 0, 0) for i in present}
        self.shaken: list = []

    def buttons(self, i):
        return self.now[i][0] if i in self.now else None

    def stick_x(self, i):
        return self.now[i][1]

    def stick_y(self, i):
        return self.now[i][2]

    def connected(self):
        return sorted(self.now)

    def vibrate(self, seconds, strength, pads=None):
        self.shaken.append(tuple(pads))


class Window:
    def __init__(self):
        self.pages, self.sounds = [], []

    def show_page(self, page, _counter="", _direction=1):
        self.pages.append(page)

    def update_page(self, page, _counter=""):
        self.pages.append(page)

    def play(self, name):
        self.sounds.append(name)

    @property
    def hints(self):
        return self.pages[-1]["hints"]


CROSS, CIRCLE, START, SELECT = 0x1000, 0x2000, 0x10, 0x20


class Playing(unittest.TestCase):
    """play() с настоящей живой страницей picker.live; кадры — вместо пауз между опросами."""

    def go(self, script, pad=None, game=None, keys=(), end=None, **more):
        """script — что сделать на каждом кадре: функции от (сцена, геймпады, окно); None — просто кадр."""
        pad, window = pad or Pad(0), Window()
        scene = more.pop("scene", None) or TanksScene(game or Game(0, random.Random(1)), more.get("level", 0))
        self.time, todo, keyboard = 0.0, deque(script), set(keys)

        def sleep(_seconds):
            self.time += 1 / 60
            scene.update(1 / 60)
            if todo:
                step = todo.popleft()
                if step is not None:
                    step(scene, pad, window)
            else:
                pad.now = {i: (0, 0, 0) for i in pad.now}
                if end is not None:
                    end()
                elif self.time % 0.2 < 0.1:                              # сценарий кончился — выходим по ○
                    for i in pad.now:
                        pad.now[i] = (CIRCLE, 0, 0)
                    if not pad.now:
                        picker._cancel.set()

        def live(splash_, xinput, page, tick):
            return picker.live(splash_, xinput, page, tick, keyboard=keyboard.__contains__, clock=lambda: self.time,
                               sleep=sleep)

        self.keyboard = keyboard
        result = tanks.play(window, pad, live, keyboard=keyboard.__contains__, scene=scene, clock=lambda: self.time,
                            **more)
        return result, scene, window

    @staticmethod
    def press(pad_index, buttons, frames=4):
        def down(_scene, pad, _window):
            pad.now[pad_index] = (buttons, 0, 0)

        def up(_scene, pad, _window):
            pad.now[pad_index] = (0, 0, 0)
        return [down] + [None] * frames + [up] + [None] * 3

    def see(self, check):
        return [lambda scene, pad, window: check(scene, pad, window)]

    def test_one_player_starts_with_one_press(self):
        def check(scene, _pad, window):
            self.assertEqual((STAGE, True, False), (scene.game.state, *(p.joined for p in scene.game.players)))
            self.assertIs(tanks.HINTS_PLAY, window.hints)
            self.assertIn("tank_go", window.sounds)
        result, _scene, _window = self.go([None] * 3 + self.press(0, CROSS) + self.see(check))
        self.assertIsNone(result)

    def test_second_joins_from_his_own_pad(self):
        def check(scene, _pad, _window):
            self.assertTrue(scene.game.two)
        self.go([None] * 3 + self.press(0, CROSS) + [None] * 100 + self.press(1, CROSS) + self.see(check), Pad(0, 1))

    def test_duel_waits_for_both(self):
        def alone(scene, _pad, _window):
            self.assertEqual((MENU, DUEL), (scene.game.state, scene.game.mode))

        def both(scene, _pad, _window):
            self.assertEqual((STAGE, DUEL), (scene.game.state, scene.game.mode))
        self.go([None] * 3 + self.press(0, 0x8) + self.press(0, CROSS) + self.see(alone) + self.press(1, CROSS)
                + self.see(both), Pad(0, 1))

    def test_level_is_chosen_and_opened(self):
        opened, scores, ended = [], [], []

        def check(scene, _pad, _window):
            self.assertEqual(2, scene.game.level)
            scene.game.queue.clear()
            scene.game.state = PLAY
            foe = enemy(scene.game, 4.0, 4.0)
            scene.game._destroy(foe, scene.game.players[0].tank)
        self.go([None] * 3 + self.press(0, 0x2) + self.press(0, CROSS) + self.see(check) + [None] * 130, level=3,
                on_level=opened.append, on_score=scores.append, on_end=lambda game: ended.append(game.state))
        self.assertEqual(([], [1], [CLEAR]), (opened, scores, ended))    # этот уровень уже был открыт

    def test_new_level_is_told(self):
        opened = []

        def check(scene, _pad, _window):
            scene.game.queue.clear()
            scene.game.state = PLAY
            scene.game._destroy(enemy(scene.game, 4.0, 4.0), scene.game.players[0].tank)
        self.go([None] * 3 + self.press(0, CROSS) + self.see(check) + [None] * 130, on_level=opened.append)
        self.assertEqual([1], opened)

    def test_circle_pauses_first(self):
        def paused(scene, _pad, window):
            self.assertTrue(scene.game.paused)
            self.assertIs(tanks.HINTS_PAUSE, window.hints)

        def again(scene, _pad, _window):
            self.assertFalse(scene.game.paused)
        result, scene, _window = self.go([None] * 3 + self.press(0, CROSS) + self.press(0, CIRCLE) + self.see(paused)
                                         + self.press(0, CROSS) + self.see(again) + self.press(0, START)
                                         + self.see(paused) + self.press(0, START) + self.see(again)
                                         + self.press(0, CIRCLE) + self.press(0, CIRCLE))
        self.assertIsNone(result)
        self.assertTrue(scene.game.paused)                               # вышли из паузы, не из боя

    def test_select_and_start_is_not_a_pause(self):
        def check(scene, _pad, _window):
            self.assertFalse(scene.game.paused)
        self.go([None] * 3 + self.press(0, CROSS) + self.press(0, START | SELECT) + self.see(check))

    def test_lost_pad_pauses_and_comes_back(self):
        def out(_scene, pad, _window):
            del pad.now[0]

        def paused(scene, _pad, _window):
            self.assertEqual((True, 0, False), (scene.game.paused, scene.lost, scene.pads[0]))

        def back(_scene, pad, _window):
            pad.now[0] = (0, 0, 0)

        def here(scene, _pad, _window):
            self.assertTrue(scene.pads[0])
            self.assertTrue(scene.game.paused)

        def going(scene, _pad, _window):
            self.assertFalse(scene.game.paused)
        self.go([None] * 3 + self.press(0,
                                        CROSS) + [None] * 100 + [out] + [None] * 5 + self.see(paused) + [None] * 60 + [back]
                + [None] * 60 + self.see(here) + self.press(0, CROSS) + self.see(going))

    def test_pad_lost_between_the_fights(self):
        def over(scene, _pad, _window):
            scene.game.why, scene.game.state, scene.game.since = "tanks", OVER, 5.0

        def out(_scene, pad, _window):
            del pad.now[0]

        def check(scene, _pad, _window):
            self.assertEqual((STAGE, True, 0), (scene.game.state, scene.game.paused, scene.lost))
        self.go([None] * 3 + self.press(0, CROSS) + self.press(1, CROSS) + [over, None, out] + [None] * 5
                + self.press(1, CROSS) + self.see(check), Pad(0, 1))

    def test_pads_do_not_swap_when_one_is_lost(self):
        def out(_scene, pad, _window):
            del pad.now[0]
            pad.now[1] = (0, 30000, 0)

        def check(scene, _pad, _window):
            self.assertEqual([(None, False), (RIGHT, False)], scene.inputs)
        self.go([None] * 3 + self.press(0, CROSS) + self.press(1, CROSS) + [out] + [None] * 100 + self.see(check),
                Pad(0, 1))

    def test_order_of_pads(self):
        def check(scene, _pad, _window):
            self.assertEqual([False, True], [p.joined for p in scene.game.players])
        self.go([None] * 3 + self.press(0, CROSS) + self.see(check), Pad(0, 2), order=lambda: (2, 0, None))

    def test_keyboard_for_two(self):
        def one(_scene, _pad, _window):
            self.keyboard.add(0x0D)

        def off(_scene, _pad, _window):
            self.keyboard.clear()

        def two(_scene, _pad, _window):
            self.keyboard.update((0x20, 0x44, 0x26))

        def check(scene, _pad, _window):
            self.assertTrue(scene.game.two)
            self.assertEqual([(UP, False), (RIGHT, True)], scene.inputs)
        self.go([None] * 3 + [one] + [None] * 3 + [off] + [None] * 3 + [two] + [None] * 5 + self.see(check) + [off],
                Pad(), end=picker._cancel.set)

    def test_reset_in_the_middle_counts_the_score(self):
        scores = []

        def check(scene, _pad, _window):
            scene.game.players[0].kills[PLAIN] = 4
            picker._cancel.set()
        result, _scene, _window = self.go([None] * 3 + self.press(0, CROSS) + self.see(check), on_score=scores.append)
        self.assertEqual((picker.CANCELLED, [4]), (result, scores))

    def test_closing_right_after_the_last_shot_keeps_the_victory(self):
        """Последний враг подбит, взрывы ещё догорают, а меню закрыли: уровень всё равно пройден."""
        for level, expected in ((0, [1]), (7, [])):
            scores, opened = [], []

            def check(scene, _pad, _window):
                game = scene.game
                game.queue.clear()
                game.state = PLAY
                del game.tanks[1:]
                game._destroy(enemy(game, 4.0, 4.0), game.players[0].tank)
                picker._cancel.set()
            self.go([None] * 3 + self.press(0, CROSS) + self.see(check), level=level, on_score=scores.append,
                    on_level=opened.append)
            self.assertEqual(([1], expected), (scores, opened))

    def test_broken_scene_returns_to_the_menu(self):
        def check(scene, _pad, _window):
            scene.failed = True
        self.assertIsNone(self.go([None] * 3 + self.see(check))[0])

    def test_hit_player_feels_it(self):
        pad = Pad(0, 1)

        def check(scene, _pad, _window):
            scene.game.events.append(("lost", 5, 5, scene.game.players[1].tank))
        self.go([None] * 3 + self.press(1, CROSS) + self.press(0, CROSS) + self.see(check) + [None] * 5, pad)
        self.assertEqual([(1,)], pad.shaken)

    def test_mixer_gets_the_volume(self):
        heard = []

        def check(scene, _pad, _window):
            scene.game.events.append(("shot", 5, 5, scene.game.players[0].tank))
        self.go([None] * 3 + self.press(0, CROSS) + self.see(check) + [None] * 5, sound=lambda name,
                gain=1.0: heard.append((name, gain)))
        self.assertIn(("tank_shot", 0.75), heard)


class Fingers(unittest.TestCase):
    def hands(self, pad):
        one = tanks.Hands(0, lambda vk: False)
        one.pad = 0
        return one

    def test_last_pressed_wins(self):
        pad = Pad(0)
        one = self.hands(pad)
        for buttons, way in ((0x8, RIGHT), (0x8 | 0x1, UP), (0x1, UP), (0x1 | 0x4, LEFT), (0x1, UP), (0, None)):
            pad.now[0] = (buttons, 0, 0)
            self.assertTrue(one.read(pad))
            self.assertEqual(way, one.way, buttons)

    def test_stick_does_not_flicker_on_the_diagonal(self):
        pad = Pad(0)
        one = self.hands(pad)
        for x, y, way in ((30000, 0, RIGHT), (21000, 22000, RIGHT), (22000, 21000, RIGHT), (9000, 30000, UP),
                          (21000, 20500, UP),
                          (0, -30000, DOWN), (-30000, 2000, LEFT), (3000, 3000, None)):
            pad.now[0] = (0, x, y)
            one.read(pad)
            self.assertEqual(way, one.way, (x, y))


class Words(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(["танков", "танк", "танка", "танков", "танков", "танк", "танка"],
                         [tanks.tanks_word(n) for n in (0, 1, 3, 5, 11, 21, 104)])
        self.assertEqual(["враг", "врага", "врагов"], [tanks.enemies_word(n) for n in (1, 2, 12)])

    def test_every_sound_has_a_name(self):
        for name in ("brick", "steel", "boom", "lost", CLEAR, OVER, WIN, END, "go", "take"):
            self.assertIn(tanks._sound_of(name, None)[0], tanks.NAMES)


if __name__ == "__main__":
    unittest.main()
