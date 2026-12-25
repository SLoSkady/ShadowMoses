"""Рисование через GDI+: края прямоугольников и плавные фигуры."""
import ctypes
import unittest

from shadowmoses import gdip, splash
from shadowmoses.gdip import argb
from shadowmoses.splash import DibImage


class GdipTests(unittest.TestCase):
    def setUp(self):
        gdip.startup()

    def canvas(self, width, height):
        image = DibImage(width, height)
        self.addCleanup(image.close)
        return image

    def alpha(self, image, y=1):
        splash.gdi32.GdiFlush()
        return ctypes.string_at(image.bits + y * image.width * 4, image.width * 4)[3::4]

    def test_shade_covers_its_place_exactly(self):
        # затемнение под списком: на ширине 3440 за его краем оставалась тонкая вертикальная полоска,
        # а у левого края экрана — светлая кромка
        for width in (1280, 1366, 1600, 1920, 2560, 3440, 3840):
            image, edge = self.canvas(width, 3), round(width * 0.64)
            with gdip.Graphics.on_image(image.gp) as g:
                g.gradient_rect(0, 0, edge, 3, argb(150, 2, 6, 18), argb(0, 2, 6, 18))
            row = self.alpha(image)
            self.assertGreaterEqual(row[0], 149, width)
            self.assertTrue(all(a >= b for a, b in zip(row, row[1:])), width)  # только убывает
            self.assertFalse(any(row[edge:]), width)

    def test_fill_is_even_up_to_the_edges(self):
        image = self.canvas(20, 3)
        with gdip.Graphics.on_image(image.gp) as g:
            g.fill_rect(argb(200, 10, 20, 30), 0, 0, 12, 3)
        self.assertEqual(self.alpha(image, 0), bytes([200] * 12 + [0] * 8))

    def test_shapes_are_filled_inside_only(self):
        square = [(10, 10), (30, 10), (30, 30), (10, 30)]
        # тот же квадрат кривыми: у каждой стороны опорные точки лежат на ней самой
        curves = [(10, 10), (17, 10), (23, 10), (30, 10), (30, 17), (30, 23), (30, 30), (23, 30), (17, 30), (10, 30),
                  (10, 23), (10, 17), (10, 10)]
        for name, points in (("polygon", square), ("shape", curves)):
            image = self.canvas(40, 40)
            with gdip.Graphics.on_image(image.gp) as g:
                getattr(g, name)(points, fill=argb(255, 0, 0, 255), outline=argb(255, 255, 255, 255), width=2)
            middle = self.alpha(image, 20)
            self.assertEqual((middle[5], middle[20], middle[35]), (0, 255, 0), name)
            self.assertFalse(any(self.alpha(image, 5)), name)


if __name__ == "__main__":
    unittest.main()
