import importlib.util
import tempfile
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location("konami_saves", Path(__file__).parents[1] / "tools" / "konami_saves.py")
k = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(k)


class KonamiSavesTests(unittest.TestCase):
    def test_blank_card_is_valid_and_empty(self):
        card = k.blank_card()
        k.check(card)
        self.assertEqual(k.file_names(card), [])
        self.assertEqual(len(k.free_blocks(card)), 15)

    def test_saves_are_added_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "memcards" / "card_1.mcd"
            k.main(["--card", str(path)])
            card = path.read_bytes()
            k.check(card)
            self.assertEqual(k.file_names(card), ["BASLUS-00067DRAX00", "BASLUS-00292SUIKO1", "BASLUS-00707SILENT"])
            self.assertEqual(card[k.BLOCK:k.BLOCK + 2], b"SC")
            self.assertEqual(card[k.BLOCK + 4:k.BLOCK + 15], b"CASTLEVANIA")
            k.main(["--card", str(path)])  # второй раз ничего не дублируется
            self.assertEqual(path.read_bytes(), card)
            self.assertTrue(path.with_suffix(".mcd.bak").is_file())

    def test_not_a_card_is_refused(self):
        with self.assertRaises(SystemExit):
            k.check(bytes(100))


if __name__ == "__main__":
    unittest.main()
