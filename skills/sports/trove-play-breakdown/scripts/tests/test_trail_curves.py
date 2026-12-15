"""Curve rendering preserves endpoints and translucent surfaces preserve players."""
import unittest

import numpy as np

from playbreak.layout import Sheet
from playbreak.views import smooth_trail


class TrailCurves(unittest.TestCase):
    def test_vertical_turn_is_curved_and_stays_inside_observed_bounds(self):
        points = [(0.0, 0.0), (0.0, 100.0), (40.0, 160.0), (90.0, 170.0)]
        curve = smooth_trail(points)
        self.assertEqual(curve[0], points[0])
        self.assertEqual(curve[-1], points[-1])
        self.assertTrue(all(0 <= x <= 90 and 0 <= y <= 170 for x, y in curve))
        # The middle interval should bow smoothly rather than draw its straight chord.
        middle = [(x, y) for x, y in curve if 0 < x < 40 and 100 < y < 160]
        self.assertTrue(any(abs((y - 100) - x * 1.5) > 1 for x, y in middle))

    def test_repeated_positions_and_short_traces_are_safe(self):
        self.assertEqual(smooth_trail([]), [])
        self.assertEqual(smooth_trail([(2, 3), (2, 3), (2, 3)]), [(2, 3)])
        self.assertEqual(smooth_trail([(2, 3), (5, 9)]), [(2, 3), (5, 9)])

    def test_translucent_net_preserves_player_colour_and_geometry_outside_it(self):
        pixels = np.full((192, 108, 3), (20, 70, 90), np.uint8)
        pixels[110:160, 30:70] = (220, 50, 60)  # Far-side player behind the net.
        before = pixels.copy()
        sheet = Sheet(pixels, {})
        sheet.poly_alpha([(100, 1200), (900, 1200), (900, 1500), (100, 1500)], (220, 230, 240), 0.2)
        self.assertTrue(np.array_equal(pixels[:110], before[:110]))
        self.assertTrue(np.array_equal(pixels[160:], before[160:]))
        # Red remains visible through the net; the surface only tints it.
        self.assertGreater(int(pixels[130, 50, 0]), int(pixels[130, 50, 1]) + 100)
        self.assertTrue(np.allclose(pixels[130, 50], np.array((220, 50, 60)) * 0.8
                                    + np.array((220, 230, 240)) * 0.2, atol=1))
