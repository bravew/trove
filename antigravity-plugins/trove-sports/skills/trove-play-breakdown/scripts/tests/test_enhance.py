"""Portable replay regressions; run with python -m unittest discover -s tests."""
import unittest

import cv2
import numpy as np

from playbreak.enhance import Enhancer, Window


class Frames:
    fps = 30

    def __init__(self, values):
        self.values = values

    def frame(self, index):
        return self.values[min(max(index, 0), len(self.values) - 1)]


class EnhancementTests(unittest.TestCase):
    def test_nearest_uses_closest_original_frame(self):
        frames = Frames([np.full((108, 192, 3), v, np.uint8) for v in (30, 210)])
        e = Enhancer({'interpolate': 'nearest', 'sharpen': 0}, (10, 0, 0), 0.1)
        out = e.render(frames, 0.75 / frames.fps, Window.of(960, 540, 1), 192, 108)
        self.assertEqual(int(out[50, 90, 0]), 210)

    def test_zoom_maps_native_pixel_and_overlay_to_same_location(self):
        # Design marker at (600, 450), camera centred there, should be screen centre.
        im = np.zeros((216, 384, 3), np.uint8)
        cv2.circle(im, (120, 90), 3, (255, 255, 255), -1)
        camera = Window.of(600, 450, 2)
        e = Enhancer({'sharpen': 0}, (5, 0, 0), 0.2)
        out = e.still(im, camera, 384, 216)
        ys, xs = np.nonzero(out[:, :, 0] > 128)
        x, y = xs.mean(), ys.mean()
        predicted = np.array(camera.T((600, 450))) * 0.2
        self.assertLess(np.linalg.norm(np.array([x, y]) - predicted), 4)

    def test_scene_cut_does_not_create_crossfade(self):
        e = Enhancer({}, (1, 0, 0), 1)
        f0 = np.zeros((64, 96, 3), np.uint8)
        f1 = np.full_like(f0, 255)
        np.testing.assert_array_equal(e.tween(f0, f1, 0.3), f0)
        np.testing.assert_array_equal(e.tween(f0, f1, 0.7), f1)

    def test_zoom_into_pillarbox_padding_returns_black(self):
        frame = np.full((216, 54, 3), 200, np.uint8)
        e = Enhancer({'sharpen': 0}, (5, 825, 0), 0.2)
        output = e.still(frame, Window.of(100, 540, 4), 384, 216)
        self.assertEqual(int(output.max()), 0)

    def test_static_frame_remains_static_during_interpolation(self):
        rng = np.random.default_rng(3)
        frame = rng.integers(30, 200, (64, 96, 3), dtype=np.uint8)
        e = Enhancer({}, (1, 0, 0), 1)
        np.testing.assert_array_equal(e.tween(frame, frame, 0.5), frame)


if __name__ == '__main__':
    unittest.main()
