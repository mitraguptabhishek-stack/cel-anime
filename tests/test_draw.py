import pathlib
import unittest

from cel.draw import CelError, render

DEMO = pathlib.Path(__file__).parent.parent / "examples" / "brushes.cel"


class TestDraw(unittest.TestCase):
    def test_same_input_same_pixels(self):
        text = DEMO.read_text()
        self.assertEqual(render(text).tobytes(), render(text).tobytes())

    def test_errors_name_the_line(self):
        with self.assertRaisesRegex(CelError, "line 2"):
            render("canvas 10 10\nblob 1,1 2,2")

    def test_shade_needs_fill(self):
        with self.assertRaisesRegex(CelError, "needs a fill"):
            render("canvas 10 10\nshade 1,1 5,1 5,5")

    def test_cli_creates_missing_parent_dir(self):
        import tempfile
        from cel.__main__ import main
        with tempfile.TemporaryDirectory() as tmp:
            scene = pathlib.Path(tmp) / "s.cel"
            scene.write_text("canvas 20 20 #ffffff\ngpen 2,10 18,10", encoding="utf-8")
            out = pathlib.Path(tmp) / "nested" / "dir" / "out.png"
            rc = main(["draw", str(scene), str(out)])
            self.assertEqual(rc, 0)
            self.assertTrue(out.exists())
            self.assertGreater(out.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
