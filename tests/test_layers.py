# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Abhishek Vilas
import io
import contextlib
import pathlib
import tempfile
import unittest

from cel.__main__ import main
from cel.draw import CelError, render
from cel.layers import LayerCache, list_layers, render_layers

ORB = pathlib.Path(__file__).parent.parent / "examples" / "orb.cel"


class TestLayers(unittest.TestCase):
    def test_order_and_hide(self):
        # Higher order draws on top; hide skips it.
        src = (
            "canvas 40 40 #000000\n"
            "layer top order=2\n"
            "fill color=#ff0000 0,0,0 40,0,0 40,40,0 0,40,0\n"
            "layer bot order=1\n"
            "fill color=#00ff00 0,0,0 40,0,0 40,40,0 0,40,0\n"
        )
        red_img, _ = render_layers(src, scale=1)
        px = red_img.tobytes()[:3]  # top-left pixel
        self.assertGreater(px[0] + px[2], px[1])  # red dominates (handles RGBA/BGRA order)

        hidden_src = src.replace("layer top order=2", "layer top order=2 hide=true")
        green_img, _ = render_layers(hidden_src, scale=1)
        self.assertNotEqual(red_img.tobytes(), green_img.tobytes())

    def test_all_blend_modes(self):
        for mode in ("normal", "multiply", "screen", "add", "overlay"):
            src = (
                "canvas 30 30 #808080\n"
                f"layer fx blend={mode} opacity=0.8\n"
                "fill color=#cc6633 0,0,0 30,0,0 30,30,0 0,30,0\n"
            )
            img, _ = render_layers(src, scale=1)
            self.assertEqual((img.width(), img.height()), (30, 30))

    def test_groups_and_clipping(self):
        src = (
            "canvas 60 60 #000000\n"
            "group char opacity=0.9\n"
            "layer base\n"
            "fill color=#ffffff 10,10,0 30,10,0 30,30,0 10,30,0\n"
            "layer over clip=true\n"
            "fill color=#ff0000 0,0,0 60,0,0 60,60,0 0,60,0\n"
            "end\n"
        )
        img, _ = render_layers(src, scale=1)
        # Corner (2,2) must stay black because `over` is clipped to `base`.
        row = 2 * 60 * 4
        off = row + 2 * 4
        b = img.tobytes()
        self.assertEqual((b[off], b[off + 1], b[off + 2]), (0, 0, 0))

    def test_mask_and_effects(self):
        src = (
            "canvas 60 60 #000000\n"
            "layer lit blur=2 glow=4,#00ffff tint=#ff00ff,0.4\n"
            "fill color=#ffffff 10,10,0 50,10,0 50,50,0 10,50,0\n"
            "mask m\n"
            "fill color=#ffffff 10,10,0 30,10,0 30,50,0 10,50,0\n"
            "end\n"
        )
        img, _ = render_layers(src, scale=1)
        plain, _ = render_layers("canvas 60 60 #000000\nfill color=#ffffff 10,10,0 50,10,0 50,50,0 10,50,0", scale=1)
        self.assertNotEqual(img.tobytes(), plain.tobytes())

    def test_smudge_sample_layer_vs_all(self):
        base = (
            "canvas 80 40 #00ff00\n"
            "layer bg\n"
            "fill color=#ff0000 0,0,0 40,0,0 40,40,0 0,40,0\n"
        )
        all_img, _ = render_layers(base + "layer s\nsmear size=20 color_rate=0 sample=all 10,20 70,20\n", scale=1)
        lay_img, _ = render_layers(base + "layer s\nsmear size=20 color_rate=0 sample=layer 10,20 70,20\n", scale=1)
        self.assertNotEqual(all_img.tobytes(), lay_img.tobytes())

    def test_layer_cache_hits_unchanged_layer(self):
        cache = LayerCache()
        src1 = (
            "canvas 40 40 #000000\n"
            "layer sky\n"
            "fill color=#112244 0,0,0 40,0,0 40,40,0 0,40,0\n"
            "layer dot\n"
            "fill color=#ff0000 10,10 30,10 30,30 10,30\n"
        )
        render_layers(src1, cache=cache, scale=1)
        self.assertEqual(cache.misses, 2)
        src2 = src1.replace("#ff0000", "#00ff00")
        render_layers(src2, cache=cache, scale=1)
        self.assertEqual(cache.hits, 1)    # sky reused from cache
        self.assertEqual(cache.misses, 3)  # only dot re-rendered

    def test_cli_layers_and_export(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["layers", str(ORB)])
        self.assertEqual(rc, 0)
        lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()]
        self.assertEqual(len(lines), 5)
        with tempfile.TemporaryDirectory() as tmp:
            out_png = pathlib.Path(tmp) / "orb.png"
            exp_dir = pathlib.Path(tmp) / "layers"
            rc = main(["draw", str(ORB), str(out_png), "--export-layers", str(exp_dir)])
            self.assertEqual(rc, 0)
            self.assertTrue(out_png.exists())
            exported = sorted(exp_dir.glob("*.png"))
            self.assertEqual(len(exported), 5)

    def test_errors_with_line_numbers(self):
        with self.assertRaisesRegex(CelError, "line 2"):
            list_layers("canvas 20 20\nlayer bad blend=warp")
        with self.assertRaisesRegex(CelError, "unclosed group"):
            list_layers("canvas 20 20\ngroup g\nlayer a")
        with self.assertRaisesRegex(CelError, "line 2"):
            list_layers("canvas 20 20\nmask orphan")

    def test_orb_determinism(self):
        text = ORB.read_text(encoding="utf-8")
        self.assertEqual(render(text, scale=1).tobytes(), render(text, scale=1).tobytes())

    def test_circle_and_ellipse_shapes(self):
        src = (
            "canvas 80 60 #000000\n"
            "circle 25 30 15 color=#ff0000 to=#880000\n"
            "ellipse 60 30 12 20 color=#00ff00 rot=20\n"
        )
        img, _ = render_layers(src, scale=1)
        b = img.tobytes()
        # Corner must remain black; centers of circle (25,30) and ellipse (60,30) must be painted.
        self.assertEqual(b[:3], b"\x00\x00\x00")
        c_off = (30 * 80 + 25) * 4
        e_off = (30 * 80 + 60) * 4
        self.assertGreater(b[c_off] + b[c_off + 2], 100)
        self.assertGreater(b[e_off + 1], 100)
        with self.assertRaisesRegex(CelError, "line 2"):
            render_layers("canvas 20 20\ncircle 10 10 -5", scale=1)
        with self.assertRaisesRegex(CelError, "line 2"):
            render_layers("canvas 20 20\nellipse 10 10 5 0", scale=1)


if __name__ == "__main__":
    unittest.main()
