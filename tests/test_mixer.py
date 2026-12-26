"""Смеситель звуков: складывает, не хрипит, не мешает, а без звуковой карты отдаёт звуки обратно."""
import io
import struct
import threading
import time
import unittest
import wave
from unittest import mock

from shadowmoses import mixer
from shadowmoses.mixer import RATE, VOICES, Mixer, decode, mix


def wav(value=1000, seconds=0.1, rate=RATE, channels=2, width=2):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((channels, width, rate, 0, "NONE", ""))
        w.writeframes(int(seconds * rate) * channels * (struct.pack("<h", value) if width == 2 else b"\x90" * width))
    return out.getvalue()


def samples(block):
    return struct.unpack(f"<{len(block) // 2}h", block)


class Card:
    """Звуковая карта понарошку: помнит, что ей отдали."""

    def __init__(self, made, wait=0.002):
        self.blocks, self.closed, self._wait = [], False, wait
        made.append(self)

    def write(self, block):
        self.blocks.append(block)
        time.sleep(self._wait)

    def close(self):
        self.closed = True


def till(test, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.002)
    return False


@unittest.skipIf(mixer.audioop is None, "в этом Python нет audioop")
class MixTests(unittest.TestCase):
    def test_adds_sounds_and_drops_the_finished_ones(self):
        voices = [[decode(wav(1000, 0.02), 1.0), 0], [decode(wav(300, 0.05), 1.0), 0]]
        self.assertEqual(set(samples(mix(voices))), {1300})
        self.assertEqual(len(voices), 1)
        self.assertEqual(set(samples(mix(voices))), {300})
        last = samples(mix(voices))                              # осталась половина куска, дальше — тишина
        self.assertEqual((last[0], last[-1], voices), (300, 0, []))

    def test_too_loud_is_cut_and_not_turned_over(self):
        voices = [[decode(wav(30000, 0.02), 1.0), 0] for _ in range(3)]
        self.assertEqual(set(samples(mix(voices))), {32767})

    def test_any_rate_mono_or_stereo(self):
        for rate in (22050, 44100, 48000):
            for channels in (1, 2):
                pcm = decode(wav(800, 0.5, rate, channels), 0.5)
                self.assertAlmostEqual(len(pcm) / 4 / RATE, 0.5, 2)
                middle = samples(pcm)[len(pcm) // 4]
                self.assertAlmostEqual(middle, 400, delta=2)

    def test_eight_bits_are_refused(self):
        with self.assertRaises(ValueError):
            decode(wav(width=1), 1.0)


@unittest.skipIf(mixer.audioop is None, "в этом Python нет audioop")
class MixerTests(unittest.TestCase):
    def setUp(self):
        self.cards, self.other, self.files = [], [], {"a": wav(1000, 0.2), "b": wav(500, 0.2)}

    def make(self, **more):
        made = Mixer(self.files.get, fallback=self.other.append, speaker=lambda: Card(self.cards), **more)
        self.addCleanup(made.close)
        return made

    def test_two_sounds_are_heard_together(self):
        m = self.make(volume=0.5)
        m.play("a")
        m.play("b", 0.5)
        self.assertTrue(till(lambda: self.cards and any(set(samples(b)) == {625} for b in self.cards[0].blocks)))
        self.assertTrue(till(lambda: len(self.cards[0].blocks) >= 10))
        time.sleep(0.05)
        self.assertLess(len(self.cards[0].blocks), 13)           # кончились — и звуковую карту больше не тревожат
        self.assertEqual((len(self.cards), self.other), (1, []))

    def test_the_same_sound_at_once_is_not_twice_as_loud(self):
        m = self.make()
        m.play("a")
        m.play("a")
        self.assertTrue(till(lambda: self.cards and len(self.cards[0].blocks) >= 5))
        self.assertEqual({samples(b)[0] for b in self.cards[0].blocks}, {1000})

    def test_missing_and_broken_files_are_silent(self):
        self.files["bad"] = b"not a wav"
        m = self.make(names=("a", "bad", "none"))
        for name in ("none", "bad", "b"):
            m.play(name)
        with self.assertNoLogs("shadowmoses.mixer", "ERROR"):
            self.assertTrue(till(lambda: self.cards and self.cards[0].blocks))
        self.assertEqual((samples(self.cards[0].blocks[0])[0], self.other), (500, []))

    def test_only_so_many_at_once(self):
        self.files = {str(i): wav(100, 1.0) for i in range(VOICES + 6)}
        m = self.make()
        for name in self.files:
            m.play(name)
        self.assertTrue(till(lambda: self.cards and len(self.cards[0].blocks) > 20))
        self.assertEqual(max(max(samples(b)) for b in self.cards[0].blocks), 100 * VOICES)

    def test_close_fades_out_and_ends_the_thread(self):
        self.files["a"] = wav(10000, 5.0)
        m = self.make()
        m.play("a")
        self.assertTrue(till(lambda: self.cards and len(self.cards[0].blocks) > 5))
        m.close()
        m.close()
        self.assertTrue(till(lambda: self.cards[0].closed))
        m._thread.join(1.0)
        self.assertFalse(m._thread.is_alive())
        self.assertEqual([samples(b)[0] for b in self.cards[0].blocks[-3:]], [7000, 4000, 1500])
        count = len(self.cards[0].blocks)
        m.play("b")
        time.sleep(0.05)
        self.assertEqual((len(self.cards[0].blocks), self.other), (count, []))

    def test_quiet_mixer_ends_too(self):
        m = self.make()
        m.close()
        m._thread.join(1.0)
        self.assertEqual((m._thread.is_alive(), self.cards), (False, []))

    def test_no_sound_card_gives_the_sounds_back(self):
        def nothing():
            raise OSError("нет звукового устройства")

        m = Mixer(self.files.get, fallback=self.other.append, speaker=nothing)
        self.addCleanup(m.close)
        m.play("a")
        self.assertTrue(till(lambda: self.other == ["a"]))
        m.play("b")
        self.assertEqual(self.other, ["a", "b"])

    def test_the_card_vanished_midway(self):
        class Torn(Card):
            def write(self, block):
                super().write(block)
                if len(self.blocks) == 3:
                    raise OSError("звуковая карта отключилась")

        m = Mixer(self.files.get, fallback=self.other.append, speaker=lambda: Torn(self.cards))
        self.addCleanup(m.close)
        with self.assertLogs("shadowmoses.mixer", "ERROR"):
            m.play("a")
            self.assertTrue(till(lambda: m._broken))
            m._thread.join(1.0)
        self.assertTrue(self.cards[0].closed)
        m.play("b")
        self.assertEqual(self.other, ["b"])

    def test_played_from_several_threads(self):
        self.files = {f"{i}": wav(1, 0.05) for i in range(8)}
        m = self.make()
        threads = [threading.Thread(target=lambda n=n: [m.play(str((n + i) % 8)) or time.sleep(0.001) for i in range(60)])
                   for n in range(4)]
        for one in threads:
            one.start()
        for one in threads:
            one.join()
        self.assertTrue(m._thread.is_alive())
        self.assertFalse(m._broken)


class NoAudioopTests(unittest.TestCase):
    def test_gives_the_sounds_back(self):
        other = []
        with mock.patch.object(mixer, "audioop", None):
            with Mixer(lambda name: self.fail("незачем читать"), fallback=other.append) as m:
                m.play("a")
                m.play("b", 0.3)
        m.play("c")
        self.assertEqual(other, ["a", "b"])


if __name__ == "__main__":
    unittest.main()
