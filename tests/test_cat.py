"""Кот в главном меню."""
import random
import unittest

from shadowmoses import cat, gdip, splash
from shadowmoses.cat import AFTER, AGAIN, AWAY, RUNNING, SITTING, STARING, WALK, Cat


class CatTests(unittest.TestCase):
    def setUp(self):
        self.scared = []
        self.cat = Cat(on_scared=lambda: self.scared.append(1), rng=random.Random(1))
        self.states = []

    def go(self, seconds, idle="grows", fps=30):
        for _ in range(int(seconds * fps)):
            if idle == "grows":
                self.cat.idle = (self.cat.idle or 0.0) + 1 / fps
            else:
                self.cat.idle = idle
            self.cat.follow(1280, 1 / fps)
            if not self.states or self.states[-1] != self.cat.state:
                self.states.append(self.cat.state)

    def test_crosses_the_screen_and_sits_in_the_middle(self):
        self.go(AFTER - 1)
        self.assertEqual(self.states, [AWAY])
        self.go(40)
        self.assertEqual(self.states, [AWAY, WALK, SITTING, WALK, AWAY])
        self.go(AGAIN - 30)
        self.assertEqual(self.states[-1], AWAY)  # сразу ещё раз не выходит
        self.go(40)
        self.assertEqual(self.states.count(SITTING), 2)  # а попозже — выходит
        self.assertEqual(self.scared, [])

    def test_a_button_scares_him_away(self):
        self.go(AFTER + 4)
        self.assertEqual(self.cat.state, WALK)
        self.go(0.1, idle=0.0)
        self.assertEqual((self.cat.state, len(self.scared)), (STARING, 1))
        self.go(3)
        self.assertEqual((self.states[-2:], len(self.scared)), ([RUNNING, AWAY], 1))

    def test_leaving_the_menu_scares_him_too(self):
        self.go(AFTER + 4)
        self.go(0.1, idle=None)
        self.assertEqual((self.cat.state, len(self.scared)), (RUNNING, 1))
        self.go(3, idle=None)
        self.assertEqual((self.cat.state, len(self.scared)), (AWAY, 1))

    def test_never_outside_the_home_menu(self):
        self.go(300, idle=None)
        self.assertEqual(self.states, [AWAY])

    def test_vanishes_with_the_window(self):
        self.go(AFTER + 6)
        self.assertTrue(self.cat.visible)
        self.cat.vanish()
        self.assertFalse(self.cat.visible)
        self.cat.vanish()

    def test_draws_in_every_pose(self):
        gdip.startup()
        image = splash.DibImage(320, 180)
        self.addCleanup(image.close)
        with gdip.Graphics(image.dc) as g:
            self.cat.draw(g, 320, 180, 0.25)
            for state in (WALK, SITTING, STARING, RUNNING):
                for t in (0.0, 0.2, 3.0, 5.9):
                    self.cat.state, self.cat.time, self.cat.x = state, t, 600.0
                    self.cat._sat = t > 1
                    self.cat._prints = [[500.0, 1, 0.5], [530.0, -1, 3.1]]
                    self.cat.draw(g, 320, 180, 0.25, 0.7)


if __name__ == "__main__":
    unittest.main()
