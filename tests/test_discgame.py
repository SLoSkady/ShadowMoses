"""Мини-игра «Чтение диска»: правила, честность, кнопки."""
import random
import unittest

from shadowmoses import discgame, gdip, picker, splash
from shadowmoses.discgame import (AHEAD, CRACK, DATA, FULL, GAP, GOLD, HALF, LIVES, OVER, PLAY, POLISH, RADII, READY, RING,
                                  SCRATCH, SPOT, TRACKS, TURN, WIN, DiscScene, Game, Item)


def game(seed=1, best=0.0):
    made = Game(best, random.Random(seed))
    made.start()
    made._next = 1e9  # узоры сами не появляются — только то, что положит тест
    return made


class RulesTests(unittest.TestCase):
    def test_reads_only_its_own_track(self):
        g = game()
        g.items = [Item(DATA, 1.0, 2, 2), Item(DATA, 1.0, 3, 3), Item(GOLD, 1.0, 2, 2)]
        g.step(0.2)
        self.assertEqual((round(g.score, 2), list(g.events)), (10.25, ["data", "gold"]))

    def test_scratch_takes_a_life_once(self):
        g = game()
        g.items = [Item(SCRATCH, 1.0, 1, 3), Item(SCRATCH, 5.0, 0, 2)]
        g.step(0.3)
        self.assertEqual((g.lives, list(g.events)), (LIVES - 1, ["hit"]))  # вторая подряд — пока лазер мигает, не в счёт
        g.safe, g.items = 0.0, [Item(SCRATCH, 1.0, 3, 4)]
        g.step(0.2)
        self.assertEqual(g.lives, LIVES - 1)

    def test_three_mistakes_end_the_game_and_keep_the_record(self):
        g = game(best=40.0)
        g.score = 55.0
        for _ in range(LIVES):
            g.safe = 0.0
            g.items = [Item(SCRATCH, 3.5, 0, 4)]
            g.step(0.2)
        self.assertEqual((g.state, g.record, g.best, g.events[-1]), (OVER, True, 55.0, "over"))
        self.assertFalse(g.move(1))
        g.start()
        self.assertEqual((g.state, g.score, g.lives, g.best), (PLAY, 0.0, LIVES, 55.0))

    def test_only_what_is_seen_counts(self):
        """Игрок дёргает лазер как попало, кадры разной длины. Засчитано ровно то, чего лазер коснулся на картинке."""
        test, rng, count = self, random.Random(4), {DATA: 0, SCRATCH: 0, GOLD: 0, POLISH: 0}

        class Watched(Game):
            def _read(self, item):
                super()._read(item)
                r = self.radius
                along, across = item.ahead(r), max(RADII[item.lo] - r, r - RADII[item.hi], 0.0)
                if item.taken:                       # на картинке кольцо лазера в этот миг касается метки
                    count[item.kind] += 1
                    test.assertLessEqual(abs(along), SPOT if item.kind == SCRATCH else HALF[item.kind] + RING)
                    test.assertLessEqual(across, CRACK + 2 if item.kind == SCRATCH else GAP / 2)
                elif across < 9:                     # а если прошла под самой серединой, то засчитана обязательно
                    test.assertGreater(abs(along), SPOT if item.kind == SCRATCH else 4.0 - 1e-6)

        for seed in range(6):
            g = Watched(0, random.Random(seed))
            g.start()
            for _ in range(60 * 30):
                if rng.random() < 0.05:
                    g.move(rng.choice((1, -1)))
                g.lives, g.safe = LIVES, 0.0
                g.step(rng.choice((1 / 60, 1 / 60, 1 / 30, 0.05)))
        self.assertGreater(min(count[DATA], count[SCRATCH]), 60, count)

    def test_late_but_still_touching_is_read(self):
        """Метка уже под кольцом, а лазер только подъезжает к её дорожке: успел коснуться — прочитал."""
        for late, taken in ((HALF[DATA] + RING - 4, True), (HALF[DATA] + RING + 3, False)):
            g = game()
            g.since = 9.0
            angle = -late / RADII[3] * 57.3
            g.items = [Item(DATA, angle, 3, 3)]
            g.track = 3
            g.head = 2.45
            g.step(1 / 240)
            g.step(1 / 240)
            self.assertEqual(g.items[0].taken, taken, late)

    def test_the_laser_glides_and_reads_only_where_it_is(self):
        g = game()
        g.items = [Item(DATA, 0.5, 4, 4)]
        g.track = 4                                  # нажали два раза подряд: лазер ещё едет
        g.step(1 / 60)
        self.assertLess(g.head, 3.4)
        self.assertEqual(g.score, 0)
        for _ in range(8):
            g.step(1 / 60)
        self.assertAlmostEqual(g.head, 4, delta=0.1)

    def test_whole_disc_is_a_win(self):
        g = game()
        g.score = FULL - 0.1
        g.items = [Item(DATA, 0.5, 2, 2)]
        g.step(0.05)
        self.assertEqual((g.state, g.score, g.events[-1]), (WIN, FULL, "win"))

    def test_polish_gives_a_life_back(self):
        g = game()
        g.lives = 1
        for _ in range(4):
            g.items = [Item(POLISH, 0.5, 2, 2)]
            g.step(0.05)
        self.assertEqual(g.lives, LIVES)

    def test_laser_stays_on_the_disc(self):
        g = game()
        for way in (1, -1):
            for _ in range(TRACKS + 3):
                g.move(way)
            self.assertEqual(g.track, TRACKS - 1 if way > 0 else 0)
        self.assertFalse(Game().move(1))  # ещё не начали

    def test_speeds_up(self):
        g = game()
        for _ in range(40 * 20):
            g.step(0.05)
        self.assertEqual((g.level, g.events.count("level")), (2, 2))
        self.assertGreater(g.speed, TURN[0])

    def test_always_possible_to_pass(self):
        """Между соседними царапинами всегда хватает времени перейти на свободную дорожку, и свободная есть всегда."""
        for seed in range(25):
            g, walls, turned = Game(0, random.Random(seed)), [], 0.0
            g.start()
            while g.time < 160:
                old = {id(i) for i in g.items}
                turned += g.speed * 0.05
                g.step(0.05)
                g.lives = LIVES
                g.state = PLAY
                walls += [(turned + i.angle, i, g.level) for i in g.items if i.kind == SCRATCH and id(i) not in old]
                self.assertTrue(all(i.angle <= AHEAD * 2.2 for i in g.items))
            self.assertGreater(len(walls), 60)
            for (a, first, _l), (b, second, level) in zip(walls, walls[1:]):
                free = [t for t in range(TRACKS) if not second.lo <= t <= second.hi]
                self.assertTrue(free)
                far = max(min(abs(t - f) for f in free) for t in range(TRACKS) if not first.lo <= t <= first.hi)
                self.assertGreater(b - a, 0)
                self.assertGreaterEqual((b - a) / TURN[level], far * 0.15, f"узор {seed}")


class SceneTests(unittest.TestCase):
    def test_draws_every_state(self):
        gdip.startup()
        image = splash.DibImage(320, 180)
        self.addCleanup(image.close)
        scene = DiscScene(Game(30.0, random.Random(3)))
        with gdip.Graphics(image.dc) as g:
            def run(frames):
                for i in range(frames):
                    scene.live(g, 320, 180, 0.25, i / 30, 1 / 30, 1.0)
            run(5)
            scene.game.start()
            scene.game.items = [Item(kind, 5.0 * i, i, i) for i, kind in enumerate((DATA, GOLD, POLISH, SCRATCH))]
            scene.way = 9
            run(200)
            self.assertEqual((scene.way, scene.game.track), (0, TRACKS - 1))
            for state in (OVER, WIN):
                scene.game.state, scene.game.since = state, 0.0
                run(40)


class Window:
    hwnd = 1

    def __init__(self):
        self.pages, self.played = [], []

    def update_page(self, page, pos):
        self.pages.append(page["hints"])

    def play(self, name):
        self.played.append(name)


class PlayTests(unittest.TestCase):
    def play(self, script, best=0.0):
        """script(сцена, tick) — что делает игрок; возвращает окно и записанные результаты."""
        window, scores, now = Window(), [], [0.0]
        scene = DiscScene(Game(best, random.Random(1)))

        def live(_splash, _xinput, page, tick):
            self.assertIs(page["scene"], scene)
            return script(scene, tick, now)

        discgame.play(window, None, live, best, on_score=scores.append, clock=lambda: now[0], scene=scene)
        return window, scores

    def test_start_steer_lose_again(self):
        def script(scene, tick, now):
            self.assertFalse(tick("move", {"up"}))
            self.assertEqual(scene.game.state, READY)
            scene.way = 0
            tick(None, set())
            tick("ok", set())
            self.assertEqual(scene.game.state, PLAY)
            tick("move", {"up"})
            self.assertEqual(scene.way, 1)
            now[0] += 0.1
            tick(None, {"up"})
            self.assertEqual(scene.way, 1)          # держим недолго — один шаг
            now[0] += 0.2
            tick(None, {"up"})
            self.assertEqual(scene.way, 2)          # держим дальше — лазер едет сам
            scene.game.score = 12.0
            scene.game._finish(OVER)
            tick(None, set())
            tick("ok", set())
            self.assertEqual(scene.game.state, OVER)  # случайное ✕ сразу после конца игру не начинает
            scene.game.since = 1.0
            tick("ok", set())
            self.assertEqual(scene.game.state, PLAY)
            self.assertTrue(tick("back", set()))

        window, scores = self.play(script)
        self.assertEqual(scores, [12.0])
        self.assertEqual(window.pages, [discgame.HINTS_PLAY, discgame.HINTS_AGAIN, discgame.HINTS_PLAY])
        self.assertIn("stop", window.played)

    def test_closing_at_the_very_moment_keeps_the_score(self):
        def script(scene, tick, _now):
            tick("ok", set())
            scene.game.score = 21.0
            scene.game._finish(OVER)                 # меню закрыли раньше, чем разобрали это событие
            return picker.CANCELLED

        self.assertEqual(self.play(script)[1], [21.0])
        self.assertEqual(self.play(lambda *_: picker.CANCELLED)[1], [])

    def test_leaving_in_the_middle_keeps_the_score(self):
        def script(scene, tick, _now):
            tick("ok", set())
            scene.game.score = 33.0
            self.assertTrue(tick("back", set()))

        self.assertEqual(self.play(script)[1], [33.0])

    def test_reset_in_the_middle_keeps_the_score_too(self):
        def script(scene, tick, _now):
            tick("ok", set())
            scene.game.score = 21.0
            tick(None, set())
            return -1

        self.assertEqual(self.play(script)[1], [21.0])

    def test_every_event_has_a_sound(self):
        for event in ("data", "gold", "polish", "hit", "level", "over", "win"):
            name = discgame.SOUNDS[event]
            self.assertTrue(name in ("move", "ok", "back", "open") or name in splash.SOUND_FALLBACK, name)


if __name__ == "__main__":
    unittest.main()
