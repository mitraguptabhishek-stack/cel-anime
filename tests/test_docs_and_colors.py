# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Abhishek Vilas
import contextlib
import io
import pathlib
import re
import unittest

from cel.__main__ import main
from cel.brushes import PRESETS
from cel.draw import BRUSHES, NAMED_COLORS, CelError, color, render, resolve_hex

AGENTS_MD = pathlib.Path(__file__).parent.parent / "AGENTS.md"
EXPECTED_COLORS = (
    "violet", "indigo", "blue", "green", "yellow", "orange", "red",
    "black", "white", "grey", "brown", "cream", "skin", "skin_shadow",
)


class TestDocsAndColors(unittest.TestCase):
    def test_named_colors_and_hex(self):
        for name in EXPECTED_COLORS:
            self.assertIn(name, NAMED_COLORS)
            hx = resolve_hex(name)
            self.assertEqual(color(name), color(hx))
        self.assertEqual(resolve_hex("#AbCdEf"), "#abcdef")
        with self.assertRaises(CelError):
            resolve_hex("notacolor")
        # Named colours work on circle and ellipse shapes too.
        img = render(
            "canvas 80 60 cream\n"
            "circle 25 30 14 color=orange to=red line=brown width=2\n"
            "ellipse 58 30 12 18 color=violet to=indigo\n",
            scale=1,
        )
        self.assertEqual((img.width(), img.height()), (80, 60))

    def test_cli_brushes_lists_all(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["brushes"])
        self.assertEqual(rc, 0)
        lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()]
        self.assertEqual(len(lines), len(PRESETS) + len(BRUSHES))
        for name in list(PRESETS) + list(BRUSHES):
            self.assertTrue(any(ln.startswith(f"{name}:") for ln in lines), f"missing {name}")

    def test_every_brush_draws_with_named_color(self):
        blank = render("canvas 100 60 cream", scale=1).tobytes()
        for name in list(PRESETS) + list(BRUSHES):
            src = f"canvas 100 60 cream\n{name} color=violet 15,30,0.6 50,20,1 85,40,0.6"
            out = render(src, scale=1).tobytes()
            self.assertNotEqual(out, blank, f"brush {name} failed with named color")

    def test_agents_md_examples_render(self):
        text = AGENTS_MD.read_text(encoding="utf-8")
        blocks = re.findall(r"```cel\s*\n(.*?)```", text, flags=re.DOTALL)
        self.assertGreaterEqual(len(blocks), 1)
        for idx, block in enumerate(blocks, 1):
            img = render(block, scale=1)
            self.assertGreater(img.width(), 0, f"example {idx} empty")
            self.assertGreater(img.height(), 0, f"example {idx} empty")


if __name__ == "__main__":
    unittest.main()
