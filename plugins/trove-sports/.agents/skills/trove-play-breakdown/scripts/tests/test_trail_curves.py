"""Curve rendering preserves endpoints and translucent surfaces preserve players."""
import unittest

import numpy as np

from playbreak.layout import Sheet
from playbreak.views import clear_of, smooth_track, smooth_trail, trim_head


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

    def test_time_smoothing_removes_jitter_but_keeps_the_arc(self):
        rng = np.random.default_rng(7)
        frames = list(range(60))
        truth = np.array([(10.0 * f, 600 - 30.0 * f + 0.5 * f * f) for f in frames])
        noisy = truth + rng.normal(0, 6.0, truth.shape)
        smoothed = np.array(smooth_track(frames, noisy, 6))
        self.assertLess(np.abs(smoothed - truth).mean(), 0.5 * np.abs(noisy - truth).mean())
        # A quadratic is reproduced exactly, including at the current (last) frame.
        np.testing.assert_allclose(smooth_track(frames, truth, 6), truth, atol=1e-6)
        self.assertEqual(smooth_track([0, 1], [(1, 2), (3, 4)], 6), [(1.0, 2.0), (3.0, 4.0)])

    def test_trail_stops_behind_the_ball(self):
        path = [(0.0, 0.0), (30.0, 0.0), (30.0, 40.0)]
        trimmed = trim_head(path, 25.0)
        self.assertEqual(trimmed[:2], path[:2])
        self.assertEqual(trimmed[-1], (30.0, 15.0))
        self.assertEqual(trim_head(path, 50.0), [(0.0, 0.0), (20.0, 0.0)])
        self.assertEqual(trim_head(path, 500.0), [])

    def test_fade_line_ramps_from_clear_tail_to_translucent_head(self):
        pixels = np.zeros((192, 108, 3), np.uint8)
        sheet = Sheet(pixels, {})
        sheet.fade_line([(100.0, 1000.0), (980.0, 1000.0)], (255, 255, 255), 12, 0.0, 0.55)
        row = pixels[100, :, 0].astype(int)
        self.assertLess(row[12], row[95])
        self.assertLessEqual(row.max(), round(255 * 0.55) + 1)  # Never fully opaque, joints included.
        self.assertGreater(row[95], 100)

    def test_trail_head_stays_outside_the_ball(self):
        path = [(0.0, 0.0), (50.0, 0.0), (100.0, 0.0)]
        cut = clear_of(path, (104.0, 0.0), 30.0)
        self.assertEqual(cut[:2], path[:2])
        self.assertAlmostEqual(cut[-1][0], 74.0)
        self.assertEqual(clear_of(path, (0.0, 0.0), 500.0), [])
        self.assertEqual(clear_of(path, (300.0, 0.0), 30.0), path)


    def test_replay_icon_has_translucent_plate_and_no_voice_label(self):
        pixels = np.full((192, 108, 3), 100, np.uint8)
        sheet = Sheet(pixels, {})
        sheet.replay_icon((100, 100, 580, 500), (255, 255, 255), (0, 0, 0))
        # Interior plate away from the icon mixes background through the navy plate.
        self.assertTrue(30 <= int(pixels[14, 14, 0]) <= 40)
        self.assertTrue(np.array_equal(pixels[60, 60], (100, 100, 100)))
        self.assertEqual([(i.name, i.critical) for i in sheet.items], [("replay_tag", False)])
        self.assertEqual(sheet._text, [])
