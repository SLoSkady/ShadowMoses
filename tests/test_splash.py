import unittest

from shadowmoses.splash import codec_layout, segment_rects


class SplashLayoutTests(unittest.TestCase):
    def test_digits_fit_on_screen_and_are_centered(self):
        for width, height in ((1920, 1080), (1280, 720), (3840, 2160)):
            rects = codec_layout(width, height)
            for (left, top, right, bottom), _lit in rects:
                self.assertTrue(0 <= left < right <= width and 0 <= top < bottom <= height, (width, height))
            digits = [r for r, lit in rects[:-10]]
            middle = (min(r[0] for r in digits) + max(r[2] for r in digits)) / 2
            self.assertAlmostEqual(middle, width / 2, delta=width * 0.02)

    def test_eight_lights_all_segments_and_one_only_two(self):
        rects = codec_layout(1920, 1080, frequency="81")
        eight, one = rects[:7], rects[7:14]
        self.assertTrue(all(lit for _r, lit in eight))
        self.assertEqual(sum(lit for _r, lit in one), 2)

    def test_segments_do_not_overlap(self):
        parts = list(segment_rects(0, 0, 60, 120, 12).values())
        for i, a in enumerate(parts):
            for b in parts[i + 1:]:
                overlap = min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])
                self.assertFalse(overlap, (a, b))


if __name__ == "__main__":
    unittest.main()
