import tempfile
import unittest
from pathlib import Path

from shadowmoses.inifile import IniFile

SAMPLE = "[UI]\nConfirmShutdown = true\nTheme = dark\n\n[Filenames]\nBIOS = \n\n[Pad1]\nType = DualShock2\n"


class IniFileTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "test.ini"
        self.path.write_text(SAMPLE, encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def text(self):
        return self.path.read_text(encoding="utf-8")

    def test_get(self):
        ini = IniFile.load(self.path)
        self.assertEqual(ini.get("UI", "Theme"), "dark")
        self.assertEqual(ini.get("Filenames", "BIOS"), "")
        self.assertIsNone(ini.get("UI", "Missing"))
        self.assertIsNone(ini.get("Nope", "Theme"))

    def test_replace_value_keeps_everything_else(self):
        ini = IniFile.load(self.path)
        self.assertTrue(ini.set("UI", "ConfirmShutdown", False))
        self.assertTrue(ini.save())
        self.assertEqual(self.text(), SAMPLE.replace("ConfirmShutdown = true", "ConfirmShutdown = false"))

    def test_empty_value_is_replaced(self):
        ini = IniFile.load(self.path)
        ini.set("Filenames", "BIOS", "scph.bin")
        ini.save()
        self.assertIn("[Filenames]\nBIOS = scph.bin\n\n[Pad1]", self.text())

    def test_new_key_goes_after_last_key_of_section(self):
        ini = IniFile.load(self.path)
        ini.set("UI", "StartFullscreen", True)
        ini.save()
        self.assertIn("Theme = dark\nStartFullscreen = true\n\n[Filenames]", self.text())

    def test_new_section_is_appended(self):
        ini = IniFile.load(self.path)
        ini.set("AutoUpdater", "CheckAtStartup", False)
        ini.save()
        self.assertTrue(self.text().endswith("Type = DualShock2\n\n[AutoUpdater]\nCheckAtStartup = false\n"))

    def test_same_value_does_not_rewrite_file(self):
        ini = IniFile.load(self.path)
        self.assertFalse(ini.set("UI", "Theme", "dark"))
        self.assertFalse(ini.save())

    def test_windows_line_endings_are_kept(self):
        self.path.write_bytes(SAMPLE.replace("\n", "\r\n").encode("utf-8"))
        ini = IniFile.load(self.path)
        ini.set("UI", "Theme", "light")
        ini.save()
        data = self.path.read_bytes()
        self.assertIn(b"Theme = light\r\n", data)
        self.assertNotIn(b"\n\n", data.replace(b"\r\n", b"#"))

    def test_lists(self):
        self.path.write_text("[Pad1]\nType = X\nCross = Keyboard/K\nCross = SDL-0/A\nUp = Keyboard/Up\n", encoding="utf-8")
        ini = IniFile.load(self.path)
        self.assertEqual(ini.get_list("Pad1", "Cross"), ["Keyboard/K", "SDL-0/A"])
        self.assertFalse(ini.set_list("Pad1", "Cross", ["Keyboard/K", "SDL-0/A"]))
        self.assertTrue(ini.set_list("Pad1", "Cross", ["SDL-0/FaceSouth"]))
        self.assertTrue(ini.set_list("Pad1", "Square", ["Keyboard/J", "SDL-0/X"]))
        self.assertTrue(ini.set_list("Pad2", "Cross", ["SDL-1/A"]))
        ini.save()
        self.assertEqual(
            self.text(),
            "[Pad1]\nType = X\nCross = SDL-0/FaceSouth\nUp = Keyboard/Up\nSquare = Keyboard/J\nSquare = SDL-0/X\n"
            "\n[Pad2]\nCross = SDL-1/A\n",
        )

    def test_missing_file_is_created(self):
        path = Path(self._tmp.name) / "sub" / "new.ini"
        ini = IniFile.load(path)
        ini.set("Main", "A", 1)
        ini.save()
        self.assertEqual(path.read_text(encoding="utf-8"), "[Main]\nA = 1\n")


if __name__ == "__main__":
    unittest.main()
