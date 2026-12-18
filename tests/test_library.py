import tempfile
import unittest
from pathlib import Path

from shadowmoses.library import Library, LibraryError, normalize_label

ROOT = Path("X:/SSD")
REPO = Path(__file__).resolve().parents[1]


def make(games):
    return Library.from_dict({"games": games}, ROOT)


def ps2(game_id, label, image="Games/PS2/x.iso"):
    return {"id": game_id, "title": game_id, "platform": "ps2", "discs": [{"label": label, "image": image}]}


class LibraryTests(unittest.TestCase):
    def test_normalize_label(self):
        self.assertEqual(normalize_label(" mgs2 "), "MGS2")
        self.assertEqual(normalize_label("Mgs 1  disc"), "MGS_1_DISC")

    def test_lookup_ignores_case_and_resolves_image(self):
        library = make([ps2("mgs2", "MGS2", "Games/PS2/mgs2.iso")])
        game, disc = library.lookup("mgs2")
        self.assertEqual(game.id, "mgs2")
        self.assertEqual(disc.image, ROOT / "Games/PS2/mgs2.iso")
        self.assertEqual(disc.number, 1)
        self.assertIsNone(library.lookup("TEKKEN5"))

    def test_multi_disc_numbers(self):
        library = make([{
            "id": "mgs1", "title": "MGS", "platform": "ps1",
            "discs": [{"label": "MGS1_DISC1", "image": "a.cue"}, {"label": "MGS1_DISC2", "image": "b.cue"}],
        }])
        game, disc = library.lookup("MGS1_DISC2")
        self.assertTrue(game.multi_disc)
        self.assertEqual(disc.number, 2)

    def test_duplicate_label_is_error(self):
        with self.assertRaisesRegex(LibraryError, "уже занята"):
            make([ps2("a", "SAME"), ps2("b", "same")])

    def test_duplicate_id_is_error(self):
        with self.assertRaisesRegex(LibraryError, "id уже есть"):
            make([ps2("a", "ONE"), ps2("a", "TWO")])

    def test_unknown_platform_is_error(self):
        with self.assertRaisesRegex(LibraryError, "platform"):
            make([{"id": "x", "platform": "sega", "discs": [{"label": "X", "image": "x"}]}])

    def test_pc_game_needs_command(self):
        with self.assertRaisesRegex(LibraryError, "command"):
            make([{"id": "mgs4", "platform": "pc", "discs": [{"label": "MGS4"}]}])
        library = make([{"id": "mgs4", "platform": "pc", "command": "steam://rungameid/1", "discs": [{"label": "MGS4"}]}])
        self.assertIsNone(library.lookup("MGS4")[1].image)

    def test_console_game_needs_image(self):
        with self.assertRaisesRegex(LibraryError, "image"):
            make([{"id": "x", "platform": "ps2", "discs": [{"label": "X"}]}])

    def test_json_error_reports_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "library.json"
            path.write_text('{\n  "games": [\n    {"id": }\n  ]\n}', encoding="utf-8")
            with self.assertRaisesRegex(LibraryError, "строка 3"):
                Library.load(path, Path(tmp))

    def test_missing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "here.iso").write_bytes(b"x")
            library = Library.from_dict({"games": [ps2("a", "A", "here.iso"), ps2("b", "B", "gone.iso")]}, root)
            self.assertEqual(library.missing_files(), [root / "gone.iso"])

    def test_example_library_is_valid(self):
        library = Library.load(REPO / "library.example.json", ROOT)
        self.assertTrue(library.games)


if __name__ == "__main__":
    unittest.main()


class ForceCloseTests(unittest.TestCase):
    def test_close_kill_option(self):
        lib = Library.from_dict({"games": [
            {"id": "ds", "title": "Dead Space", "platform": "pc", "command": "ds.exe", "close": "kill"},
            {"id": "hk", "title": "Hollow Knight", "platform": "pc", "command": "hk.exe"},
        ], "bonus": ["ds", "hk"]}, Path("C:/ssd"))
        self.assertTrue(lib.game("ds").force_close)
        self.assertFalse(lib.game("hk").force_close)
        with self.assertRaises(LibraryError):
            Library.from_dict({"games": [{"id": "x", "title": "X", "platform": "pc", "command": "x.exe",
                                          "close": "nicely"}]}, Path("C:/ssd"))
