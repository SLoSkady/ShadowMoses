"""Разговор: когда появляется каждое слово, ✕ и △, раскладка по строкам."""
import unittest
from dataclasses import dataclass

from shadowmoses import gdip, splash, talk
from shadowmoses.talk import Talk, beats, layout, slam, wrap

DT = 1 / 60


@dataclass
class Say:
    text: str
    hit: bool = False


def go(t, seconds):
    for _ in range(round(seconds / DT)):
        t.step(DT)


def fixed(text):
    """Моноширинный шрифт: 10 точек на букву."""
    return 10.0 * len(text)


class BeatTests(unittest.TestCase):
    def test_words_come_one_by_one_and_pause_after_stops(self):
        starts, end = beats("Раз, два. Три")
        self.assertEqual(starts[0], 0.0)
        self.assertAlmostEqual(starts[1], 5 / talk.CPS + talk.COMMA)
        self.assertAlmostEqual(starts[2] - starts[1], 5 / talk.CPS + talk.STOP)
        self.assertAlmostEqual(end - starts[2], 3 / talk.CPS)

    def test_a_long_line_does_not_drag(self):
        self.assertLess(beats("Только тихо: часовые замечают голову. Хвост они принимают за кабель.")[1], 3.2)


class TalkTests(unittest.TestCase):
    def test_goes_on_by_itself_but_waits_on_the_last_line(self):
        t = Talk([Say("Раз."), Say("Два."), Say("Три.")], wait=0.5)
        go(t, 0.4)
        self.assertEqual((t.started, t.speaking), (0, False))
        go(t, 0.3)
        self.assertEqual((t.started, t.index), (1, 0))
        go(t, 2 * (talk.HOLD + 0.3))
        self.assertEqual((t.started, t.index), (3, 2))
        go(t, 60)
        self.assertEqual((t.index, t.done), (2, False))

    def test_without_hold_waits_for_the_button(self):
        t = Talk([Say("Раз."), Say("Два.")], hold=None)
        go(t, 60)
        self.assertEqual(t.index, 0)

    def test_button_finishes_the_line_then_goes_on(self):
        t = Talk([Say("Довольно длинная фраза, её печатают долго."), Say("Два.")], wait=0.5)
        t.next()                                   # рация ещё звенит
        self.assertEqual((t.index, t.typed), (0, False))
        go(t, 0.7)
        t.next()
        self.assertEqual((t.index, t.typed, t.speaking), (0, True, False))
        self.assertTrue(all(t.t - start >= talk.SLAM - 1e-9 for start in t.starts))
        t.next()
        self.assertEqual((t.index, t.typed), (1, False))
        t.next()
        t.next()
        self.assertTrue(t.done)
        t.next()                                   # больше нечего
        self.assertEqual((t.index, t.started), (1, 1))

    def test_skip(self):
        t = Talk([Say("Раз."), Say("Два."), Say("Три.")])
        t.skip(to_last=True)
        self.assertEqual((t.index, t.done), (2, False))
        t.skip(to_last=True)
        self.assertEqual((t.index, t.done), (2, False))
        t.skip()
        self.assertTrue(t.done)


class LayoutTests(unittest.TestCase):
    def test_every_word_is_where_the_whole_line_has_it(self):
        text = "Консервы, Снейк. Собери пять штук, и откроется люк."
        rows = layout(text, fixed, 200)
        self.assertEqual(" ".join(row.text for row in rows), text)
        self.assertEqual([(row.text, row.wide) for row in rows], wrap(text, fixed, 200))
        for row in rows:
            self.assertLessEqual(row.wide, 200)
            for word, left, wide, end in row.words:
                self.assertEqual((left, wide), (fixed(row.text[:end - len(word)]), fixed(word)))
                self.assertEqual(row.text[end - len(word):end], word)

    def test_repeated_words_are_not_mixed_up(self):
        (row,), = [layout("за кабель за кабель", fixed, 900)]
        self.assertEqual([left for _word, left, _wide, _end in row.words], [0, 30, 100, 130])

    def test_slam_lands_exactly(self):
        self.assertAlmostEqual(slam(0.0, 0.2, 1.1), 2.1)
        self.assertGreater(slam(0.05, 0.2, 1.1), slam(0.1, 0.2, 1.1))
        self.assertLess(slam(0.26, 0.2, 1.1), 1.0)
        self.assertEqual(slam(1.0, 0.2, 1.1), 1.0)

    def test_draws_at_every_moment(self):
        gdip.startup()
        image = splash.DibImage(320, 180)
        self.addCleanup(image.close)
        text = "Это не красиво, это больно!"
        starts, end = beats(text)
        with gdip.Graphics(image.dc) as g:
            font = g.font(("Segoe UI",), 14)
            rows = layout(text, lambda part: g.measure(part, font), 150)
            for strong in (False, True):
                for i in range(int((end + 0.5) * 30)):
                    talk.write(g, rows, starts, i / 30, font, lambda rgb, k: gdip.argb(round(255 * k), *rgb), (255, 255, 255),
                               (255, 208, 96), 20, 20, 20, strong=strong, centre=strong)


if __name__ == "__main__":
    unittest.main()
