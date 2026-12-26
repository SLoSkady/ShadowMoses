"""Коробка в главном меню и очередь гостей."""
import random
import unittest

from shadowmoses import box, cat, gdip, picker, splash
from shadowmoses.box import AFTER, AWAY, FREEZE, FREEZE_MAX, FROZEN, LOOK, RUNNING, SNEAK, Box, Guests

FPS = 30


class BoxTests(unittest.TestCase):
    def setUp(self):
        self.spotted = []
        self.box = Box(on_spotted=lambda: self.spotted.append(1), rng=random.Random(1))
        self.states = []

    def go(self, seconds, idle="grows", width=1280):
        for _ in range(int(seconds * FPS)):
            self.box.idle = (self.box.idle or 0.0) + 1 / FPS if idle == "grows" else idle
            self.box.follow(width, 1 / FPS)
            if not self.states or self.states[-1] != self.box.state:
                self.states.append(self.box.state)

    def test_sneaks_stops_to_look_and_leaves_unnoticed(self):
        self.go(AFTER - 1)
        self.assertEqual(self.states, [AWAY])
        self.go(35)
        self.assertEqual((self.states[1], self.states[-1], self.spotted), (SNEAK, AWAY, []))
        self.assertGreaterEqual(self.states.count(LOOK), 3)
        self.assertNotIn(RUNNING, self.states)

    def test_a_button_turns_it_into_an_ordinary_box(self):
        self.go(AFTER + 5)
        self.go(0.1, idle=0.0)
        self.assertEqual((self.box.state, len(self.spotted), self.box.sign is not None), (FROZEN, 1, True))
        x = self.box.x
        self.go(FREEZE - 0.3)
        self.assertEqual((self.box.state, self.box.x, self.box.lift), (FROZEN, x, 0.0))  # стоит на полу и не шевелится
        self.go(4)
        self.assertEqual((self.states[-2:], len(self.spotted)), ([RUNNING, AWAY], 1))

    def test_keeps_still_while_buttons_are_pressed_but_not_forever(self):
        self.go(AFTER + 5)
        for _ in range(int((FREEZE_MAX - 0.4) / 0.5)):
            self.go(0.25)
            self.go(0.25, idle=0.0)
        self.assertEqual(self.box.state, FROZEN)
        for _ in range(8):
            self.go(0.25)
            self.go(0.25, idle=0.0)
        self.assertIn(RUNNING, self.states)
        self.assertEqual(len(self.spotted), 1)

    def test_leaving_the_menu_makes_it_run(self):
        self.go(AFTER + 5)
        self.go(0.1, idle=None)
        self.assertEqual((self.box.state, len(self.spotted)), (RUNNING, 1))
        self.go(4, idle=None)
        self.assertEqual(self.box.state, AWAY)

    def test_vanish_forgets_everything(self):
        self.go(AFTER + 5)
        self.go(0.1, idle=0.0)
        self.box.vanish()
        self.assertEqual((self.box.visible, self.box.state, self.box.sign), (False, AWAY, None))
        self.go(AFTER + 1)
        self.assertEqual(self.box.state, AWAY)  # сразу ещё раз не выходит

    def test_a_boot_on_the_floor_stays_where_it_is(self):
        """И вправо, и влево: пока ступня на полу, коробка едет над ней, а не ступня по полу; в воздухе она уходит вперёд."""
        for state, stride, speed in ((SNEAK, box.STRIDE, box.SPEED), (RUNNING, box.RUN_STRIDE, box.RUN)):
            for way in (1, -1):
                b = Box()
                b.state, b.way, b.x, b.phase = state, way, 640.0, 0.02
                places = []
                while b.phase < 0.98:
                    ahead, up, _tilt = box.foot(b.phase, stride, 7)
                    places.append((b.x + way * ahead * box.SIZE, up))
                    b._move(speed, 1 / 240)
                standing = [x for x, up in places if up == 0]
                flying = [x * way for x, up in places if up < 0]
                self.assertLess(max(standing) - min(standing), 0.01, (state, way))
                self.assertGreater(flying[-1] - flying[0], stride * 0.9 * box.SIZE)
                self.assertEqual(flying, sorted(flying), (state, way))

    def test_draws_in_every_state(self):
        gdip.startup()
        image = splash.DibImage(320, 180)
        self.addCleanup(image.close)
        with gdip.Graphics(image.dc) as g:
            for state in (SNEAK, LOOK, FROZEN, RUNNING):
                for way in (1, -1):
                    for moment in (0.0, 0.2, 1.0, 2.0):
                        b = Box()
                        b.state, b.way, b.time, b.x, b.sign, b._thud = state, way, moment, 640.0, moment / 2, 1 - moment / 2
                        b.lift, b.phase = 0.0 if state in (LOOK, FROZEN) else 1.0, moment
                        b._puff(600, 10, 5)
                        b.draw(g, 320, 180, 0.25)


class GuestsTests(unittest.TestCase):
    def setUp(self):
        self.box, self.cat = Box(rng=random.Random(2)), cat.Cat(rng=random.Random(2))
        self.guests = Guests(self.box, self.cat)
        self.out = []

    def go(self, seconds, idle="grows", width=1280):
        for _ in range(int(seconds * FPS)):
            self.guests.idle = (self.guests.idle or 0.0) + 1 / FPS if idle == "grows" else idle
            self.guests.follow(width, 1 / FPS)
            here = [name for name, guest in (("box", self.box), ("cat", self.cat)) if guest.state != "away"]
            self.assertLessEqual(len(here), 1)
            if here and here != self.out[-1:]:
                self.out += here

    def test_both_come_before_the_screensaver_even_on_a_wide_screen(self):
        for width in (1280, 1720):
            self.setUp()
            self.go(119, width=width)
            self.assertEqual((self.out, self.box.state, self.cat.state), (["box", "cat"], "away", "away"), width)

    def test_the_menu_closed_the_next_guest_is_another_one(self):
        self.go(AFTER + 4)
        self.guests.vanish()
        self.assertFalse(self.box.visible)
        self.guests.vanish()  # окно спрятано, зовётся снова и снова — очередь не меняется
        self.assertIs(self.guests.now, self.cat)
        self.go(0.1, idle=0.0)
        self.go(AFTER + 3)
        self.assertEqual(self.out, ["box", "cat"])

    def test_works_as_the_menu_visitor(self):
        """Painter зовёт гостей так же, как одного кота."""
        gdip.startup()
        painter, image = splash.Painter(splash.Theme(None)), splash.DibImage(320, 180)
        self.addCleanup(image.close)
        painter.cat, self.guests.idle = self.guests, AFTER + 1
        screen = splash.Screen({"items": ["а"]}, 100.0)
        with gdip.Graphics(image.dc) as g:
            for i in range(60):
                painter._extras(g, 320, 180, 0.25, 100 + i / 30, 1 / 30, screen, None)
        self.assertIs(painter.cat, self.guests)
        self.assertEqual(self.box.state, SNEAK)

    def test_the_menu_waits_longer_than_the_guests_need(self):
        self.assertEqual(picker.choose.__defaults__[0], 120.0)  # по этому времени рассчитан выход обоих


if __name__ == "__main__":
    unittest.main()
