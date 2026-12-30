# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Abhishek Vilas
import unittest

from cel.character import expand_characters, list_parts
from cel.draw import CelError, render


class TestCharacter(unittest.TestCase):
    def test_required_part_counts(self):
        parts = list_parts()
        self.assertEqual(parts["hair"], ["messy_short"])
        self.assertEqual(parts["eyes"], ["half_lidded"])
        self.assertEqual(parts["mouth"], ["smirk"])
        self.assertEqual(parts["face"], ["default"])
        self.assertEqual(parts["outfit"], ["hoodie"])

    def test_multiline_character_block_renders_deterministically(self):
        src = (
            "canvas 600 800 cream\n"
            "character hero hair=messy_short hair_color=black\n"
            "  eyes=half_lidded eye_color=brown mouth=smirk outfit=hoodie\n"
        )
        img1 = render(src, scale=1)
        img2 = render(src, scale=1)
        self.assertEqual((img1.width(), img1.height()), (600, 800))
        self.assertEqual(img1.tobytes(), img2.tobytes())

    def test_wrong_names_return_valid_list_in_one_line(self):
        with self.assertRaisesRegex(CelError, r"bad hair 'mullet', use: messy_short$"):
            expand_characters("canvas 600 800 cream\ncharacter h hair=mullet")
        with self.assertRaisesRegex(CelError, r"bad eyes 'laser', use: half_lidded$"):
            expand_characters("canvas 600 800 cream\ncharacter h eyes=laser")
        with self.assertRaisesRegex(CelError, r"bad mouth 'roar', use: smirk$"):
            expand_characters("canvas 600 800 cream\ncharacter h mouth=roar")
        with self.assertRaisesRegex(CelError, r"bad outfit 'armor', use: hoodie$"):
            expand_characters("canvas 600 800 cream\ncharacter h outfit=armor")


if __name__ == "__main__":
    unittest.main()
