"""Плеер с диском и эквалайзером: разобранный звук, вид на весь экран, пауза — и простая карточка, если он сломался."""
import ctypes
import json
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from shadowmoses import gdip, picker, splash
from shadowmoses.covers import COME, DISC_OUT
from shadowmoses.music import Mci, Music
from shadowmoses.player_view import (SETTLE, SHOW, SIDE_Y, VIEW, WIDE_X, WIDE_Y, Platter, PlayerView, album_key,
                                     color_of)
from shadowmoses.spectrum import HEADER, Spectrum, load
from shadowmoses.splash import DibImage, Painter, Screen, Theme
from tests.test_covers import SPEC, png, solid
from tests.test_intro import BLUE, RED, pixel
from tests.test_reader_music import FakeMci, FakeSplash

SIZE = (1280, 720)


def eq(frames, size=0, fps=10, shape=b"\x10\x80\xff\x40"):
    """Разобранный звук из кадров: каждый — уровни полос, байтами."""
    return (HEADER.pack(b"SMEQ", 1, fps, len(frames[0]), len(shape), len(frames), size) + shape
            + b"".join(map(bytes, frames)))


class SpectrumTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.track = self.folder / "Альбом — Тема.wav"
        self.track.write_bytes(b"12345")

    def put(self, data):
        (self.folder / "Альбом — Тема.wav.eq").write_bytes(data)
        return load(self.folder, self.track)

    def test_levels_between_frames_and_after_the_end(self):
        sound = self.put(eq([[0, 255], [255, 0]], size=5))
        self.assertEqual(sound.seconds, 0.2)
        self.assertEqual(sound.levels(0), [0, 1])
        self.assertEqual([round(v, 2) for v in sound.levels(0.05)], [0.5, 0.5])
        self.assertEqual(sound.levels(99), [1, 0])     # трек уже кончился — последний кадр
        self.assertEqual(sound.levels(-1), [0, 1])

    def test_peaks_hang_above_and_fall(self):
        sound = Spectrum(eq([[255]] + [[0]] * 40))
        tops = [sound.peaks(t / 10, sound.levels(t / 10))[0] for t in range(1, 40)]
        self.assertGreater(tops[0], 0.9)               # столбик упал, верхушка ещё держится
        self.assertEqual(tops, sorted(tops, reverse=True))
        self.assertEqual(tops[-1], 0)

    def test_other_or_broken_file_is_ignored(self):
        self.assertIsNone(load(None, self.track))
        self.assertIsNone(load(self.folder, self.track))                 # не разобран
        good = eq([[1, 2]], size=5)
        self.assertIsNotNone(self.put(good))
        self.assertIsNone(self.put(eq([[1, 2]], size=6)))                # музыку заменили
        for bad in (b"", good[:-1], good[:10], b"XXXX" + good[4:], good[:4] + b"\x09" + good[5:],
                    good[:5] + b"\x00" + good[6:]):
            self.assertIsNone(self.put(bad))

    def test_shape_is_visible_everywhere(self):
        for raw in (b"\x00" * 8, b"\xff" * 8, bytes(range(200, 208)), b"\x00\xff" * 4):
            shape = Spectrum(eq([[0]], shape=raw)).shape
            self.assertTrue(all(0.05 <= v <= 1 for v in shape), (raw, shape))


class Machine(FakeMci):
    """Проигрыватель Windows: длину MP3 с переменным битрейтом он называет неверно."""
    at = None

    def position(self):
        return self.at


class MusicTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for name in ("А — 1.wav", "А — 2.wav", "Б — 3.wav"):
            (self.folder / name).write_bytes(b"12345")
        (self.folder / "А — 1.wav.eq").write_bytes(eq([[9]] * 300, size=5))
        self.mci = Machine()
        self.music = Music(self.folder, None, device=self.mci, poll=60, sound=self.folder)
        self.time = 100.0
        self.music._clock = lambda: self.time

    def test_true_length_comes_from_the_analysed_sound(self):
        self.music.play(0)
        self.assertEqual(self.music.now_playing()["length"], 30.0)      # Windows сказала 180
        self.assertEqual(self.music.now_playing()["sound"].frames, 300)
        self.music.play(1)
        self.assertEqual(self.music.now_playing()["length"], 180.0)
        self.assertIsNone(self.music.now_playing()["sound"])

    def test_picture_never_waits_for_the_music(self):
        self.music.play(0)
        self.music.now_playing()
        taken, done = threading.Event(), threading.Event()

        def opening():
            with self.music._lock:
                taken.set()
                done.wait(5)
        busy = threading.Thread(target=opening)
        busy.start()
        taken.wait(5)
        try:
            answer = []
            asking = threading.Thread(target=lambda: answer.append(self.music.now_playing()))
            asking.start()
            asking.join(1)
            self.assertEqual([card["title"] for card in answer], ["1"])
        finally:
            done.set()
            busy.join()

    def test_what_comes_next(self):
        m = self.music
        m.play(0)
        self.assertEqual(m.now_playing()["next"], "")                   # вперемешку — ещё неизвестно
        m.toggle_shuffle()
        self.assertEqual(m.now_playing()["next"], "2")
        m.toggle_queue(2)
        self.assertEqual(m.now_playing()["next"], "3")
        m.next()
        self.assertEqual((m.now_playing()["title"], m.now_playing()["next"]), ("3", "1"))   # очередь доиграет
        m.toggle_repeat()
        self.assertEqual(m.now_playing()["next"], "3")

    def test_clock_follows_the_real_sound(self):
        m = self.music
        m.play(1)
        self.time += 10
        m._sync()
        self.assertEqual(m.now_playing()["elapsed"], 10)                # место неизвестно — свои часы
        self.mci.at = 9.99
        m._sync()
        self.assertEqual(m.now_playing()["elapsed"], 10)                # разница незаметна
        self.mci.at = 9.9
        for _ in range(4):
            m._sync()
        self.assertAlmostEqual(m.now_playing()["elapsed"], 9.9, delta=0.02)
        self.mci.at = 5.0
        m._sync()
        self.assertAlmostEqual(m.now_playing()["elapsed"], 5.0)


class OneThreadTests(unittest.TestCase):
    """Windows показывает дорожку только потоку, который её открыл, а управляют музыкой разные потоки."""

    def setUp(self):
        self.owner, self.state, self.log = None, "stopped", []

        def send(command, buf, _size, _window):
            verb, me = command.split()[0], threading.get_ident()
            if verb == "open":
                self.owner, self.state = me, "stopped"
            elif self.owner != me:
                return 263                                              # «такой дорожки нет»
            elif verb in ("play", "resume"):
                self.state = "playing"
            elif verb == "pause":
                self.state = "paused"
            elif verb == "close":
                self.owner = None
            elif command.endswith(" mode"):
                buf.value = self.state
            self.log.append(command)
            return 0
        self.mci = Mci()
        self.mci._send = send
        self.addCleanup(self.mci.quit)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name in ("1.wav", "2.wav"):
            (Path(folder.name) / name).write_bytes(b"")
        self.music = Music(Path(folder.name), None, device=self.mci, poll=0.01)
        self.addCleanup(self.music._stop.set)

    def wait(self, ready, what):
        deadline = time.monotonic() + 5
        while not ready():
            self.assertLess(time.monotonic(), deadline, what)
            time.sleep(0.005)

    def test_next_track_starts_when_one_ends(self):
        self.music.shuffle = False
        self.music.play(0)
        self.state = "stopped"                                          # трек доиграл
        self.wait(lambda: self.music.current == 1 and self.state == "playing", "следующий не включился")
        self.music.repeat_one = True
        self.state = "stopped"
        self.wait(lambda: self.state == "playing", "повтор не сработал")
        self.assertEqual(self.music.current, 1)

    def test_music_stops_when_the_menu_closes_and_goes_on_later(self):
        self.music.play(0)
        self.music.on_menu_close()
        self.wait(lambda: self.state == "paused" and self.music.paused, "музыка играет поверх игры")
        self.assertIn("setaudio shadowmoses_music volume to 0", self.log)
        self.music.on_menu_open()
        self.assertEqual((self.state, self.music.playing), ("playing", True))

    def test_quit_closes_the_track_and_the_thread(self):
        self.music.play(0)
        thread = self.mci._thread
        self.music.close()
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.log[-1], "close shadowmoses_music")
        self.mci.quit()                                                 # второй раз — ничего


class IdleTests(unittest.TestCase):
    """Кнопки не трогают — плеер раскрывается на весь экран."""

    class Splash(FakeSplash):
        def __init__(self):
            super().__init__()
            self.views, self.rows = [], []

        def player_view(self, on):
            self.views.append(on)
            return True

        def select(self, i):
            self.rows.append(i)

    class Player:
        playing, paused = True, False

        def toggle_pause(self):
            self.playing, self.paused = not self.playing, not self.paused

    def run_menu(self, presses, music=None, splash=None):
        """presses: секунда → клавиша; шаг — секунда."""
        now, screen, music = [0.0], splash or self.Splash(), music or self.Player()

        def sleep(_):
            now[0] += 1
        keyboard = lambda vk: presses.get(now[0]) == vk  # noqa: E731
        result = picker._player_menu(screen, None, music, "Музыка", lambda: ["a", "b", "c"], 0, [], keyboard, sleep,
                                     clock=lambda: now[0])
        return result, screen, music

    def test_first_press_only_brings_the_list_back(self):
        result, screen, _music = self.run_menu({14: picker.VK_DOWN, 16: picker.VK_DOWN, 18: picker.VK_RETURN})
        self.assertEqual(screen.views, [True, False, False])
        self.assertEqual(screen.rows, [1])                              # выбор сдвинуло только второе нажатие
        self.assertEqual(result, ("ok", 1))

    def test_pause_works_without_the_list(self):
        result, screen, music = self.run_menu({14: picker.VK_SPACE, 16: picker.VK_ESCAPE, 18: picker.VK_ESCAPE})
        self.assertTrue(music.paused)
        self.assertEqual(screen.views, [True, False, False])
        self.assertIsNone(result)

    def test_silence_and_plain_card_keep_the_list(self):
        music = self.Player()
        music.playing = False
        self.assertEqual(self.run_menu({40: picker.VK_ESCAPE}, music)[1].views, [False])
        plain = FakeSplash()                                            # окно без большого плеера
        self.assertIsNone(self.run_menu({40: picker.VK_ESCAPE}, splash=plain)[0])


class PlatterTests(unittest.TestCase):
    def test_disc_slows_down_and_goes_on_from_the_same_place(self):
        disc = Platter.__new__(Platter)
        disc.fps, disc.frames, disc.started = 60, list(range(360)), 0.0
        disc._turning = (0.0, 0.0, 1.0, 1.0)
        step = lambda a, b: (disc.index(b) - disc.index(a)) % 360  # noqa: E731
        self.assertEqual(step(2, 3), 60)
        disc.spin(False, 3.0)
        before = disc.index(3.0)
        self.assertLess((disc.index(3.02) - before) % 360, 3)           # без рывка
        self.assertGreater(step(3.0, 3.4), 8)                           # ещё катится
        self.assertEqual(step(8, 60), 0)                                # встал
        disc.spin(False, 30.0)                                          # повторная просьба ничего не меняет
        stopped = disc.index(60)
        disc.spin(True, 60.0)
        self.assertLess((disc.index(60.05) - stopped) % 360, 3)
        self.assertEqual(step(70, 71), 60)


class ViewTests(unittest.TestCase):
    def setUp(self):
        gdip.startup()
        folder = tempfile.TemporaryDirectory()
        self.root = Path(folder.name)

        def cleanup():
            for _ in range(200):  # поток распаковки дисков ещё закрывает свой архив
                try:
                    return folder.cleanup()
                except PermissionError:
                    time.sleep(0.02)
            folder.cleanup()
        self.addCleanup(cleanup)
        albums = self.root / "albums"
        (albums / "glow").mkdir(parents=True)
        spec = {**SPEC, "unit": 0.25, "accent": {"my_album": "#00FF00", "any": "#0000FF"}, "glow": [-4, -4, 60, 68],
                "solid": [8, 12, 24, 48]}
        (albums / "covers.json").write_text(json.dumps(spec), encoding="utf-8")
        (albums / "disc.png").write_bytes(png(32, 16, lambda x, y: (255, 255, 255, 255 if x >= 16 else 0)))
        for name in ("my_album", "any"):
            (albums / f"{name}.png").write_bytes(solid(200, 0, 0))
            (albums / "glow" / f"{name}.png").write_bytes(png(15, 17, lambda x, y: (0, 255, 0, 128)))
        with zipfile.ZipFile(albums / "my_album.zip", "w") as z:
            for i in range(SPEC["frames"]):
                z.writestr(f"{i:03d}.jpg", RED if i < 6 else BLUE)
        self.painter = Painter(Theme(None))
        self.painter.status = lambda: {"time": "", "pads": []}
        self.player = self.painter.player = PlayerView(self.painter, self.root)
        self.info = {"title": "Тема", "album": "My  Album!", "cover": None, "elapsed": 1.0, "length": 4.0,
                     "paused": False, "announce": -99.0, "shuffle": True, "repeat_one": False, "seek_at": 0.0,
                     "seek_total": 0.0, "sound": Spectrum(eq([[255, 128]] * 40)), "next": ""}
        self.painter.music = lambda: self.info
        self.state = {"title": "Музыка", "subtitle": "", "items": ["a", "b"], "selected": 0, "hints": [], "note": "",
                      "player": True, "descriptions": None}
        self.screen = DibImage(*SIZE)
        self.now = splash.clock()
        self.menu = self.open(self.state)

        def close():
            if self.painter.player is not None:
                self.painter.player.close()
            self.screen.close()
        self.addCleanup(close)

    def open(self, state):
        menu = Screen(state, self.now - 9)
        self.painter.prepare(menu, *SIZE)
        self.addCleanup(menu.close)
        return menu

    def run_for(self, seconds, step=1 / 20):
        for _ in range(round(seconds / step)):
            self.now += step
            ctypes.memset(self.screen.bits, 0, SIZE[0] * SIZE[1] * 4)
            self.painter.compose_fast(self.screen.dc, *SIZE, [self.menu], self.now, step)
            time.sleep(0.001)   # картинки распаковывает другой поток
        splash.gdi32.GdiFlush()

    def spot(self, x, y):
        return pixel(self.screen, round(x), round(y))[:3]

    def red(self, x, y):
        r, g, b = self.spot(x, y)
        return r > 150 and g < 60 and b < 60

    def test_album_names(self):
        self.assertEqual(album_key("Metal Gear Solid 4"), "metal_gear_solid_4")
        self.assertEqual(album_key("Другое"), "другое")
        self.assertEqual(color_of("#0A0B0C") & 0xFFFFFF, 0x0A0B0C)

    def test_list_then_whole_screen_and_back(self):
        self.run_for(SHOW + COME + DISC_OUT + 0.6)
        column = self.player._card_x(SIZE[0], 1) + 190
        self.assertTrue(self.red(column - 10, SIDE_Y))                  # коробка справа от списка
        self.assertFalse(self.red(WIDE_X - 10, WIDE_Y))
        self.assertGreater(self.spot(SIZE[0] / 2 + 6, SIZE[1] - 20)[1], 40)      # столбик басов — цвета альбома
        self.player.on = True
        self.run_for(VIEW + COME + 0.6)
        self.assertTrue(self.red(WIDE_X - 10, WIDE_Y))                  # теперь она слева и крупнее, списка нет
        self.assertFalse(self.red(column - 10, SIDE_Y))
        self.assertEqual(self.player.list_k, 0)
        self.player.on = False
        self.run_for(VIEW + COME + 0.6)
        self.assertTrue(self.red(column - 10, SIDE_Y))
        self.assertEqual(self.player.list_k, 1)

    def test_other_menu_hides_the_player(self):
        self.run_for(1.5)
        self.assertEqual(self.player.k, 1)
        self.menu = self.open({**self.state, "player": False})
        self.run_for(SHOW + 0.2)
        self.assertEqual(self.player.k, 0)
        self.assertEqual(self.player.side._shown, [])

    def test_hidden_window_forgets_the_whole_screen_view(self):
        self.player.on = True
        self.run_for(2)
        self.painter._player_part("sleep")
        self.assertEqual((self.player.k, self.player.view), (0, 0))

    def test_every_kind_of_track(self):
        """Пауза, трек без разобранного звука, без длины, без альбома, с длинным названием — рисуется всё."""
        for change in ({"paused": True}, {"sound": None}, {"sound": None, "length": 0.0}, {"album": ""},
                       {"title": "Очень длинное название трека " * 6}, {"repeat_one": True}, {"next": "Следующий"},
                       {"seek_at": self.now, "seek_total": -20.0}, {"elapsed": 4.0}, {"title": "", "album": "?"}):
            self.info = {**self.info, **change}
            for on in (False, True):
                self.player.on = on
                self.run_for(VIEW + 0.2)
                self.assertIsNotNone(self.painter.player, change)
        self.info = None
        self.run_for(0.5)
        self.assertIsNotNone(self.painter.player)

    def test_new_album_comes_in_without_a_jump(self):
        self.run_for(2)
        alphas, paint = [], self.player.side._paint

        def spy(dc, width, s, box, now, alpha):
            if box.key[0] == "any":
                alphas.append(alpha)
            paint(dc, width, s, box, now, alpha)
        self.player.side._paint = spy
        self.info = {**self.info, "album": "Без коробки"}
        self.run_for(2.5, step=1 / 60)
        self.assertEqual(alphas[-1], 1)
        self.assertLessEqual(max(alphas), 1)
        self.assertLess(max(abs(b - a) for a, b in zip(alphas, alphas[1:])), 0.2)

    def test_light_waits_for_the_disc(self):
        """Пока диск не выехал, его место не светится: иначе рядом с коробкой висел бы цветной полукруг."""
        lights, show = [], splash.alpha_blend

        def spy(dc, x, y, image, alpha):
            box = self.player.side._shown[-1] if self.player.side._shown else None
            if box is not None and image is box.image.glow:
                lights.append((self.now - box.disc.started, alpha))
            show(dc, x, y, image, alpha)
        with mock.patch("shadowmoses.player_view.alpha_blend", spy):
            self.run_for(2.5)
        self.assertEqual([alpha for t, alpha in lights if t <= 0 and alpha > 0], [])
        self.assertGreater(lights[-1][1], 0.7)                          # а потом горит в такт басам

    def test_bars_lie_down_on_pause(self):
        self.run_for(1.5)
        self.info["paused"] = True
        self.run_for(SETTLE + 0.1)
        self.assertEqual(self.player.energy, 0)
        self.assertLess(max(self.spot(SIZE[0] / 2 + 6, SIZE[1] - 60)), 40)

    def test_broken_player_becomes_the_plain_card(self):
        for part in ("back", "front"):
            with self.subTest(part):
                self.painter.player = PlayerView(self.painter, self.root)
                cards = []
                self.painter._player_card = lambda g, s, info, alpha, dx: cards.append(info["title"])
                self.painter.player.follow(True, True, 9)

                def fail(*_args):
                    raise RuntimeError("проверка")
                setattr(self.painter.player, part, fail)
                with self.assertLogs("shadowmoses.splash", "ERROR"):
                    self.run_for(0.1)
                self.assertIsNone(self.painter.player)
                self.run_for(0.2)
                self.assertEqual(set(cards), {"Тема"})


if __name__ == "__main__":
    unittest.main()
