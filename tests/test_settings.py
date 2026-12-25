import tempfile
import unittest
from pathlib import Path

from shadowmoses import picker
from shadowmoses.console import Console, OpenHome
from shadowmoses.emulators import PS2_BIOS_SIZE, DuckStation, Pcsx2
from shadowmoses.library import Library
from shadowmoses.paths import Layout
from shadowmoses.settings import Settings, SettingsStore, menu_items, step


class SettingsTests(unittest.TestCase):
    def test_step_cycles_both_ways(self):
        s = Settings()
        step(s, 0, 1)
        self.assertEqual(s.volume, 100)  # громче некуда
        step(s, 0, -1)
        self.assertEqual(s.volume, 80)
        step(s, 0, 1)
        step(s, 0, 0)
        self.assertEqual(s.volume, 20)  # ✕ — по кругу
        step(s, 0, 0)
        step(s, 0, 1)
        step(s, 0, 1)
        step(s, 0, 1)
        step(s, 0, 1)
        step(s, 4, -1)
        self.assertEqual(s.screen, "stretch")  # 4:3 ← по кругу  # остальное по кругу и стрелками
        step(s, 4, 1)
        step(s, 1, -1)
        self.assertFalse(s.menu_sounds)
        step(s, 2, 1)
        self.assertEqual(menu_items(s)[:3], ["Громкость:  ‹ 100% ›", "Звуки меню:  ‹ выкл ›", "Фон меню:  ‹ кубики ›"])

    def test_only_what_the_theme_has_is_offered(self):
        s = Settings(menu_sounds="hall")
        hidden = {("backdrop", "city"), ("menu_sounds", "hall")}
        self.assertEqual([row.split(":")[0] for row in menu_items(s, hidden)],
                         ["Громкость", "Звуки меню", "Заставка при включении", "Экран", "Разрешение"])
        self.assertIn("как на PS2", menu_items(s, hidden)[1])  # сохранён звук с эхом, а его здесь нет — играет обычный
        step(s, 1, 1, hidden)
        self.assertIs(s.menu_sounds, False)
        step(s, 1, 1, hidden)
        self.assertIs(s.menu_sounds, True)
        step(s, 2, 0, hidden)
        self.assertEqual((s.intro, s.backdrop), (False, "city"))  # строки «Фон меню» нет — номера сдвинулись

    def test_store_round_trip_and_bad_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            store = SettingsStore(path)
            store.settings.screen = "stretch"
            store.settings.resolution = "1440"
            store.settings.menu_sounds, store.settings.backdrop = "hall", "cubes"
            store.save()
            self.assertEqual(SettingsStore(path).settings,
                             Settings(screen="stretch", resolution="1440", menu_sounds="hall", backdrop="cubes"))
            path.write_text('{"volume": 33, "screen": "wide", "backdrop": "sea", "menu_sounds": "x"}', encoding="utf-8")
            self.assertEqual(SettingsStore(path).settings, Settings(screen="wide"))
            path.write_text("{", encoding="utf-8")
            self.assertEqual(SettingsStore(path).settings, Settings())

    def test_screen_height(self):
        self.assertIsNone(Settings().screen_height())
        self.assertEqual(Settings(resolution="native").screen_height(), 0)
        self.assertEqual(Settings(resolution="2160").screen_height(), 2160)


class MenuSoundVolumeTests(unittest.TestCase):
    def test_scaled_wav(self):
        import array, io, wave
        from shadowmoses.splash import scaled_wav
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(22050)
            w.writeframes(array.array("h", [1000, -1000, 32767]).tobytes())
        data = buf.getvalue()
        self.assertIs(scaled_wav(data, 1.0), data)
        with wave.open(io.BytesIO(scaled_wav(data, 0.4))) as w:
            self.assertEqual(list(array.array("h", w.readframes(3))), [400, -400, 13106])
        self.assertEqual(scaled_wav(b"not a wav", 0.5), b"not a wav")


class EmulatorSettingsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.layout = Layout(Path(self._tmp.name))
        for name in ("PCSX2", "DuckStation"):
            bios = self.layout.emulators / name / "bios"
            bios.mkdir(parents=True)
            (bios / "scph70004.bin").write_bytes(b"\0" * PS2_BIOS_SIZE)

    def tearDown(self):
        self._tmp.cleanup()

    def values(self, emulator, prefs):
        emulator.prefs = lambda: prefs
        return {(section, key): value for section, key, value in emulator.extra_settings()}

    def test_pcsx2(self):
        v = self.values(Pcsx2(self.layout), Settings(volume=60, screen="wide", resolution="native"))
        self.assertEqual(v[("SPU2/Output", "StandardVolume")], 100)  # громкость — в микшере Windows
        self.assertEqual(v[("EmuCore/GS", "upscale_multiplier")], 1)
        self.assertTrue(v[("EmuCore", "EnableWideScreenPatches")])
        self.assertEqual(v[("EmuCore/GS", "AspectRatio")], "Auto 4:3/3:2")
        v = self.values(Pcsx2(self.layout), Settings(screen="stretch", resolution="1080"))
        self.assertFalse(v[("EmuCore", "EnableWideScreenPatches")])
        self.assertEqual(v[("EmuCore/GS", "AspectRatio")], "Stretch")
        self.assertEqual(v[("EmuCore/GS", "upscale_multiplier")], 3)

    def test_duckstation(self):
        v = self.values(DuckStation(self.layout), Settings(volume=40, screen="stretch", resolution="1440"))
        self.assertEqual(v[("Audio", "OutputVolume")], 100)
        self.assertEqual(v[("Display", "AspectRatio")], "Stretch To Fill")
        self.assertEqual(v[("GPU", "ResolutionScale")], 6)


class SettingsMenuTests(unittest.TestCase):
    def test_home_settings_changes_and_saves(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(Path(tmp) / "settings.json")
            asked, changed = [], []

            def menu(title, items, adjust=None, **_boxes):
                asked.append((title, items))
                if title == "Настройки":
                    adjust(0, -1)
                    asked.append(("после", adjust(1, -1)))
                    return None  # «назад»
                home_calls = sum(1 for t, _i in asked if t == "")
                return items.index("Настройки") if home_calls == 1 else None

            console = Console(Library.from_dict({"games": []}, Path("C:/ssd")), None, menu=menu,
                              settings=store, on_settings_changed=changed.append)
            console.handle(OpenHome("RESET"))
            self.assertEqual(asked[0][1], ["Бонус", "Настройки", "Закрыть меню"])
            self.assertEqual(asked[2], ("после", ["Громкость:  ‹ 80% ›", "Звуки меню:  ‹ выкл ›",
                                                  "Фон меню:  ‹ ночной город ›", "Заставка при включении:  ‹ вкл ›",
                                                  "Экран:  ‹ 4:3, как на PS2 ›", "Разрешение:  ‹ авто, под монитор ›",
                                                  "Об этой консоли"]))
            self.assertEqual(len(changed), 2)
            self.assertEqual(SettingsStore(store.path).settings, Settings(volume=80, menu_sounds=False))

    def test_picker_adjust_keeps_menu_open(self):
        class Splash:
            hwnd = 1
            updates = []

            def show_menu(self, *a):
                pass

            def select(self, i):
                pass

            def update_items(self, items):
                Splash.updates.append(items)

            def hide(self):
                pass

        presses = iter([{picker.VK_RIGHT}, set(), {picker.VK_LEFT}, set(), {picker.VK_RETURN}, set(),
                        {picker.VK_ESCAPE}])
        state = {"keys": set()}

        def sleep(_):
            state["keys"] = next(presses, set())

        calls = []

        def adjust(i, d):
            calls.append((i, d))
            return [f"x{len(calls)}"]

        result = picker.choose(Splash(), None, "Настройки", ["x"], keyboard=lambda vk: vk in state["keys"],
                               sleep=sleep, adjust=adjust, sound=None)
        self.assertIsNone(result)
        self.assertEqual(calls, [(0, 1), (0, -1), (0, 0)])
        self.assertEqual(Splash.updates, [["x1"], ["x2"], ["x3"]])


class AboutTests(unittest.TestCase):
    def test_about_opens_from_settings_and_returns(self):
        for hidden, row in (((), 6), ({("backdrop", "city")}, 5)):  # Настройки → «Об этой консоли» → назад → назад
            opened, answers = [], iter([1, row, None, None])
            console = Console(Library.from_dict({"games": []}, Path("C:/ssd")), None, settings=SettingsStore(None),
                              menu=lambda title, items, adjust=None, **_boxes: next(answers),
                              about=lambda: opened.append(1), settings_hidden=lambda: hidden)
            console.handle(OpenHome("RESET"))
            self.assertEqual(opened, [1])


if __name__ == "__main__":
    unittest.main()


class DescribeTests(unittest.TestCase):
    def test_home_and_settings_hints(self):
        console = Console(Library.from_dict({"games": []}, Path("C:/ssd")), None)
        texts = console.describe("", ["Играть: MGS2", "Бонус", "Настройки", "Закрыть меню", "Что-то своё"])
        self.assertEqual(texts[:2], ["Запустить игру", "Дополнительный контент"])
        self.assertIn("рабочий стол", texts[3])
        self.assertEqual(texts[4], "")                  # нет подсказки — пусто, строка не рисуется
        self.assertTrue(console.describe("Настройки", ["Громкость:  ‹ 80% ›"])[0])
