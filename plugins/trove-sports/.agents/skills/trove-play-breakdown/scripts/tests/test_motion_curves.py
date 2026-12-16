"""Smooth (monotone cubic) time maps and the board framing solver."""
from __future__ import annotations

import unittest

from playbreak import timeline, views


class SmoothTimeTests(unittest.TestCase):
    KEYS = [(0.0, 10.0), (1.0, 11.0), (3.0, 11.3), (4.0, 13.0)]

    def test_passes_every_key_and_never_overshoots(self) -> None:
        for t, s in self.KEYS:
            self.assertAlmostEqual(timeline.smooth_keys(self.KEYS, t), s)
        samples = [timeline.smooth_keys(self.KEYS, i / 100) for i in range(401)]
        self.assertTrue(all(b >= a - 1e-9 for a, b in zip(samples, samples[1:])), "time must not run backwards")
        for (t0, s0), (t1, s1) in zip(self.KEYS, self.KEYS[1:]):
            inside = [timeline.smooth_keys(self.KEYS, t0 + (t1 - t0) * i / 20) for i in range(21)]
            self.assertTrue(all(min(s0, s1) - 1e-9 <= v <= max(s0, s1) + 1e-9 for v in inside))

    def test_eases_instead_of_breaking_speed_at_a_key(self) -> None:
        eps = 1e-3
        left = (timeline.smooth_keys(self.KEYS, 1.0) - timeline.smooth_keys(self.KEYS, 1.0 - eps)) / eps
        right = (timeline.smooth_keys(self.KEYS, 1.0 + eps) - timeline.smooth_keys(self.KEYS, 1.0)) / eps
        self.assertAlmostEqual(left, right, places=2)
        linear_left, linear_right = 1.0, 0.15
        self.assertGreater(abs(linear_left - linear_right), 10 * abs(left - right))

    def test_two_keys_stay_linear(self) -> None:
        keys = [(0.0, 2.0), (2.0, 3.0)]
        self.assertAlmostEqual(timeline.smooth_keys(keys, 1.0), 2.5)


class FitBoardTests(unittest.TestCase):
    def test_everything_on_canvas_and_labels_readable(self) -> None:
        every = [(0.0, 0.0), (9.0, 0.0), (0.0, 6.0), (9.0, 6.0)]
        labelled = [(4.0, 3.0), (5.0, 3.5)]
        scale, ox, oy = views.fit_board(every, labelled)
        for x, y in every:
            px, py = ox + scale * x, oy + scale * y
            self.assertTrue(views.CANVAS[0] - 1e-6 <= px <= views.CANVAS[2] + 1e-6)
            self.assertTrue(views.CANVAS[1] - 1e-6 <= py <= views.CANVAS[3] + 1e-6)
        for x, y in labelled:
            px, py = ox + scale * x, oy + scale * y
            self.assertTrue(views.LABELS[0] - 1e-6 <= px <= views.LABELS[2] + 1e-6)
            self.assertTrue(views.LABELS[1] - 1e-6 <= py <= views.LABELS[3] + 1e-6)

    def test_scale_is_capped_and_a_small_cluster_is_centred(self) -> None:
        scale, ox, oy = views.fit_board([(1.0, 1.0), (1.5, 1.2)], [])
        self.assertEqual(scale, views.MAX_BOARD_SCALE)
        cx = ox + scale * 1.25
        self.assertAlmostEqual(cx, (views.CANVAS[0] + views.CANVAS[2]) / 2)

    def test_wider_play_zooms_out(self) -> None:
        near = views.fit_board([(0.0, 0.0), (4.0, 4.0)], [])[0]
        far = views.fit_board([(0.0, 0.0), (18.0, 9.0)], [])[0]
        self.assertLess(far, near)


if __name__ == "__main__":
    unittest.main()
