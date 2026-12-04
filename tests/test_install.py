import tempfile
import unittest
from pathlib import Path

from shadowmoses.install import autostart_command, keep_pth_local, ps_quote


class InstallTests(unittest.TestCase):
    def test_ps_quote_escapes_single_quotes(self):
        self.assertEqual(ps_quote(r"C:\Users\O'Brien\x.lnk"), r"'C:\Users\O''Brien\x.lnk'")

    def test_autostart_command_quotes_paths_with_spaces(self):
        command = autostart_command(Path(r"C:\Users\Иван Петров\AppData\Local\ShadowMoses"))
        self.assertEqual(
            command,
            r'"C:\Users\Иван Петров\AppData\Local\ShadowMoses\python\pythonw.exe" '
            r'"C:\Users\Иван Петров\AppData\Local\ShadowMoses\launcher.pyw"',
        )

    def test_local_python_does_not_point_to_ssd_app(self):
        with tempfile.TemporaryDirectory() as tmp:
            pth = Path(tmp) / "python312._pth"
            pth.write_text("python312.zip\n.\n..\\app\n\n#import site\n", encoding="utf-8")
            keep_pth_local(Path(tmp))
            self.assertEqual(pth.read_text(encoding="utf-8"), "python312.zip\n.\n\n#import site\n")


if __name__ == "__main__":
    unittest.main()
