import unittest
from pathlib import Path

from shadowmoses import components as c


class ComponentsTests(unittest.TestCase):
    def test_missing_reports_whole_component(self):
        present = {f for comp in c.COMPONENTS for f in comp.files}
        self.assertEqual(c.missing(exists=lambda p: p in present), [])
        gone = c.SYS32 / "d3dx9_43.dll"
        lacking = c.missing(exists=lambda p: p in present and p != gone)
        self.assertEqual([x.name for x in lacking], ["DirectX 9 (June 2010)"])
        self.assertIn("Rising", c.describe(lacking))

    def test_this_pc_has_everything(self):
        # на компьютере разработки всё стоит — проверка не должна ложно ругаться
        self.assertEqual(c.missing(), [])

    def test_install_without_redist_folder_reports(self):
        import io
        from contextlib import redirect_stdout
        out = io.StringIO()
        with redirect_stdout(out):
            c.install(Path("Z:/нет/такой/папки"))
        self.assertIn("нет: vc_redist.x64.exe", out.getvalue())
        self.assertIn("Проверка:", out.getvalue())


if __name__ == "__main__":
    unittest.main()
