"""Музыка живой страницы: фон по кругу и звук вместо него."""
import threading
import time
import unittest

from shadowmoses.waveout import Background


class Out:
    """Вместо звуковой карты: помнит, что играло."""

    log: list = []
    works = True

    def __init__(self, data, loop=False):
        self.name = (data.decode(), loop)

    def start(self):
        Out.log.append(("играет", *self.name))
        return Out.works

    def stop(self):
        Out.log.append(("стоп", self.name[0]))


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        Out.log, Out.works = [], True
        self.read = []

    def open(self, name="snake", others=("death",), missing=()):
        def load(one):
            self.read.append(one)
            return None if one in missing else one.encode()

        background = Background(load, name, others, Out)
        self.addCleanup(background.close)
        return background

    def wait(self, ready):
        end = time.monotonic() + 3
        while not ready():
            self.assertLess(time.monotonic(), end, Out.log)
            time.sleep(0.005)

    def test_another_sound_replaces_the_loop_and_the_loop_comes_back(self):
        background = self.open()
        self.wait(lambda: self.read == ["snake", "death"])            # прочитан заранее
        background.play("death")
        background.play(None)
        background.close()
        background._thread.join(3)
        self.assertEqual(Out.log, [("играет", "snake", True), ("стоп", "snake"), ("играет", "death", False), ("стоп", "death"),
                                   ("играет", "snake", True), ("стоп", "snake")][:len(Out.log)])
        self.assertEqual(Out.log[-1][0], "стоп")
        self.assertEqual(self.read, ["snake", "death"])               # каждый — один раз

    def test_missing_sounds_are_silence(self):
        background = self.open(missing=("snake", "death"))
        background.play("death")
        self.wait(lambda: len(self.read) == 2)
        background.close()
        background._thread.join(3)
        self.assertEqual((Out.log, background._thread.is_alive()), ([], False))

    def test_no_sound_card(self):
        Out.works = False
        background = self.open()
        background.play("death")
        self.wait(lambda: len(Out.log) == 2)
        background.close()
        background._thread.join(3)
        self.assertEqual([what for what, *_ in Out.log], ["играет", "играет"])       # останавливать нечего

    def test_closing_at_once_plays_nothing_afterwards(self):
        gate = threading.Event()

        def slow(one):                                                # накопитель ещё просыпается, а страницу уже закрыли
            gate.wait(3)
            return one.encode()

        background = Background(slow, "snake", (), Out)
        background.close()
        gate.set()
        background._thread.join(3)
        self.assertEqual((Out.log, background._thread.is_alive()), ([], False))


if __name__ == "__main__":
    unittest.main()
