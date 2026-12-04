import unittest

from shadowmoses.winapi import tick_diff


class TickTests(unittest.TestCase):
    def test_simple(self):
        self.assertEqual(tick_diff(1500, 1000), 500)
        self.assertEqual(tick_diff(1000, 1500), -500)

    def test_counter_wraparound(self):
        self.assertEqual(tick_diff(100, 0xFFFFFF00), 356)
        self.assertEqual(tick_diff(0xFFFFFF00, 100), -356)


if __name__ == "__main__":
    unittest.main()
