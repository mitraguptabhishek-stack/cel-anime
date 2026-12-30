# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Abhishek Vilas
from collections import deque
import os
import unittest

import numpy as np
from PIL import Image

from cel.draw import render

PARTS_PNG = (
    "cel/parts/face/default.png",
    "cel/parts/hair/messy_short_back.png",
    "cel/parts/hair/messy_short_front.png",
    "cel/parts/eyes/half_lidded_whites.png",
    "cel/parts/eyes/half_lidded_iris.png",
    "cel/parts/eyes/half_lidded_lines.png",
    "cel/parts/mouth/smirk.png",
    "cel/parts/outfit/hoodie.png",
)


def _min_component_area(alpha):
    mask = alpha > 16
    h, w = mask.shape
    seen = np.zeros((h, w), dtype=bool)
    smallest = None
    for y in range(h):
        for x in range(w):
            if mask[y, x] and not seen[y, x]:
                area = 0
                q = deque([(y, x)])
                seen[y, x] = True
                while q:
                    cy, cx = q.popleft()
                    area += 1
                    for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                        ny, nx = cy + dy, cx + dx
                        if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                            seen[ny, nx] = True
                            q.append((ny, nx))
                if smallest is None or area < smallest:
                    smallest = area
    return smallest or 0


class TestCharacterChromaParts(unittest.TestCase):
    def test_no_stray_speckles_or_green_fringe(self):
        for rel in PARTS_PNG:
            self.assertTrue(os.path.exists(rel), f"missing {rel}")
            arr = np.array(Image.open(rel).convert("RGBA"))
            # No stray tiny alpha islands (< 10 px)
            min_area = _min_component_area(arr[:, :, 3])
            self.assertGreaterEqual(min_area, 10, f"stray speckle (area={min_area}) in {rel}")
            # No bright green chroma fringe pixels
            opaque = arr[:, :, 3] > 128
            r, g, b = arr[:, :, 0].astype(int), arr[:, :, 1].astype(int), arr[:, :, 2].astype(int)
            green_fringe = opaque & ((g - np.maximum(r, b)) > 40)
            self.assertEqual(int(green_fringe.sum()), 0, f"green fringe in {rel}")

    def test_eye_tint_does_not_leak_onto_whites(self):
        whites = np.array(Image.open("cel/parts/eyes/half_lidded_whites.png").convert("RGBA"))
        ys, xs = np.where(whites[:, :, 3] > 200)
        self.assertGreater(len(xs), 20, "expected eye white sclera pixels")
        # Render eyes with blue tint vs red tint; sclera white pixels must stay IDENTICAL (0 tint leak).
        def _render_eyes(tint_col):
            src = (
                "canvas 600 800 black\n"
                "layer e\n"
                "image cel/parts/eyes/half_lidded_whites.png w=600 h=800\n"
                f"image cel/parts/eyes/half_lidded_iris.png w=600 h=800 tint={tint_col}\n"
                "image cel/parts/eyes/half_lidded_lines.png w=600 h=800\n"
            )
            return np.frombuffer(render(src, scale=1).tobytes(), dtype=np.uint8).reshape(800, 600, 4)

        b_img = _render_eyes("blue")
        r_img = _render_eyes("red")
        self.assertTrue(np.array_equal(b_img[ys, xs, :3], r_img[ys, xs, :3]),
                        "eye tint leaked onto white sclera pixels")

    def test_outfit_neck_is_hollow(self):
        arr = np.array(Image.open("cel/parts/outfit/hoodie.png").convert("RGBA"))
        # Center of neck opening must be completely transparent
        self.assertEqual(int(arr[560, 300, 3]), 0)
        self.assertEqual(int(arr[585, 300, 3]), 0)


if __name__ == "__main__":
    unittest.main()
