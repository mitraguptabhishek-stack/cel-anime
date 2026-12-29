# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Abhishek Vilas
import pathlib
import unittest

from cel.brushes import ENGINES, PRESETS, parse_brush_line
from cel.draw import CelError, render
from cel.engines import eval_curve

DEMO = pathlib.Path(__file__).parent.parent / "examples" / "brush_engines.cel"


class TestBrushes(unittest.TestCase):
    def test_twelve_presets_all_engines_covered(self):
        self.assertEqual(len(PRESETS), 12)
        engines_used = {spec.engine for spec in PRESETS.values()}
        self.assertEqual(engines_used, set(ENGINES))

    def test_define_and_derive_brush(self):
        reg = dict(PRESETS)
        spec = parse_brush_line("brush hero from=gpen size=22 color=#ff0055 scatter=0.2", reg, 3)
        self.assertEqual(spec.name, "hero")
        self.assertEqual(spec.engine, "stamp")
        self.assertEqual(spec.size, 22.0)
        self.assertEqual(spec.color, "#ff0055")
        self.assertIn("hero", reg)

    def test_pressure_curves(self):
        self.assertAlmostEqual(eval_curve("linear", 0.5), 0.5)
        self.assertAlmostEqual(eval_curve("flat", 0.2), 1.0)
        self.assertGreater(eval_curve("soft", 0.5), 0.5)
        self.assertLess(eval_curve("hard", 0.5), 0.5)
        self.assertAlmostEqual(eval_curve("pow:2", 0.5), 0.25)
        self.assertAlmostEqual(eval_curve("0:0,0.5:0.2,1:1", 0.5), 0.2)
        self.assertAlmostEqual(eval_curve("0:0,0.5:0.2,1:1", 0.75), 0.6)

    def test_all_four_engines_modify_canvas(self):
        blank = render("canvas 120 80 #ffffff").tobytes()
        for preset in ("gpen", "smear", "oil", "splatter"):
            src = f"canvas 120 80 #ffffff\n{preset} 15,40,0.5 60,30,1 105,50,0.5"
            out = render(src).tobytes()
            self.assertNotEqual(out, blank, f"preset {preset} did not draw")

    def test_smudge_picks_up_canvas_color(self):
        base = "canvas 100 60 #00ff00\nfill color=#ff0000 0,0 50,0 50,60 0,60"
        smudged = base + "\nsmear size=30 color_rate=0.0 smudge_rate=0.95 20,30 80,30"
        self.assertNotEqual(render(base).tobytes(), render(smudged).tobytes())

    def test_same_input_same_pixels(self):
        text = DEMO.read_text(encoding="utf-8")
        self.assertEqual(render(text).tobytes(), render(text).tobytes())

    def test_errors_with_line_numbers(self):
        with self.assertRaisesRegex(CelError, "line 2"):
            render("canvas 20 20\nbrush bad engine=laser")
        with self.assertRaisesRegex(CelError, "line 2"):
            render("canvas 20 20\nbrush bad from=nope")
        with self.assertRaisesRegex(CelError, "line 2"):
            render("canvas 20 20\nbrush bad p_size=1:0,0:1")
        with self.assertRaisesRegex(CelError, "line 2"):
            render("canvas 20 20\nuse missing 1,1 5,5")

    def test_stabilize_and_1px_ink(self):
        from cel.draw import smooth, stabilize_points
        shaky = [(0, 20, 0.5), (20, 5, 1.0), (40, 35, 0.3), (60, 10, 0.9), (80, 20, 0.5)]
        calm = stabilize_points(shaky, 0.8)
        self.assertEqual(calm[0], shaky[0])
        self.assertEqual(calm[-1], shaky[-1])
        self.assertLess(abs(calm[2][1] - 20), abs(shaky[2][1] - 20))
        pts = smooth(calm, step=1.0)
        self.assertGreater(len(pts), 60)
        # 1px ink outline must render cleanly without errors.
        img = render("canvas 120 40 #ffffff\ngpen size=1 stabilize=0.6 10,20,0.4 50,10,1 110,30,0.3")
        self.assertEqual((img.width(), img.height()), (120, 40))


if __name__ == "__main__":
    unittest.main()
