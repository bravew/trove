"""Flight sampling, eased camera motion and rendered transition boundaries."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
from PIL import Image

from playbreak.render import Renderer
from playbreak.timeline import Segment
from playbreak.track import Track, fit


class FittedTrailTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "tracks").mkdir()
        self.proj = SimpleNamespace(path=self.root.joinpath)

    def write_points(self, points: dict) -> None:
        (self.root / "tracks/ball.json").write_text(
            json.dumps({"kind": "ball", "points": points}), encoding="utf-8")

    def fitted_track(self, contacts: list[int]) -> Track:
        result = fit(self.proj, "ball", contacts, max_error=3)
        return Track(self.root / "tracks/ball.json", result)

    def test_curve_samples_subframes_and_splits_at_contact(self) -> None:
        self.write_points({f: [10 * f, 100 + (f - 5) ** 2 + (-1) ** f]
                           for f in range(11)})
        track = self.fitted_track([5])
        paths = track.paths(0, 10)
        self.assertEqual(len(paths), 2)
        self.assertAlmostEqual(paths[0][-1][0], 40)
        self.assertAlmostEqual(paths[1][0][0], 50)
        self.assertGreater(len(paths[0]), 5)  # denser than the original source frames
        self.assertTrue(any(abs(x / 10 - round(x / 10)) > 0.01 for x, _ in paths[0]))
        for path in paths:
            for x, y in path:
                self.assertLess(abs(y - (100 + (x / 10 - 5) ** 2)), 2)
        self.assertEqual(track.paths(5, 5), [])
        # A short tail is clipped to its requested source-time interval.
        tail = track.paths(6.25, 8.75)
        self.assertEqual(len(tail), 1)
        self.assertAlmostEqual(tail[0][0][0], 62.5)
        self.assertAlmostEqual(tail[0][-1][0], 87.5)

    def test_long_missing_span_is_never_bridged(self) -> None:
        self.write_points({f: [10 * f, 100 + f] for f in [0, 1, 2, 15, 16]})
        track = self.fitted_track([])
        paths = track.paths(0, 16)
        self.assertEqual(len(paths), 2)
        self.assertAlmostEqual(max(p[0] for p in paths[0]), 20)
        self.assertAlmostEqual(min(p[0] for p in paths[1]), 150)
        self.assertEqual(track.paths(4, 12), [])
        self.assertIsNone(track.at(8))

    def test_outlier_does_not_bend_the_flight(self) -> None:
        points = {f: [10 * f, 200 - 8 * f + f * f] for f in range(15)}
        points[7][1] += 80
        self.write_points(points)
        track = self.fitted_track([])
        self.assertIn(7, track.fits[0]["rejected"])
        self.assertAlmostEqual(track.at(7)[1], 193, places=5)


class ViewEasingTests(unittest.TestCase):
    def test_view_holds_endpoints_and_eases_all_camera_axes(self) -> None:
        seg = Segment("replay", "breakdown", {}, 0, dur=4,
                      view_keys=[(0, (500, 400, 1)), (4, (900, 600, 3))])
        self.assertEqual(seg.view_at(-1), (500, 400, 1))
        self.assertEqual(seg.view_at(5), (900, 600, 3))
        self.assertEqual(seg.view_at(2), (700, 500, 2))
        self.assertEqual(seg.view_at(1), (562.5, 431.25, 1.3125))
        self.assertLess(seg.view_at(0.01)[0] - 500, 0.02)
        self.assertLess(900 - seg.view_at(3.99)[0], 0.02)

    def test_adjacent_moves_meet_at_the_authored_key(self) -> None:
        seg = Segment("replay", "breakdown", {}, 0, dur=4,
                      view_keys=[(0, (500, 400, 1)), (2, (900, 600, 3)), (4, (960, 540, 1))])
        self.assertEqual(seg.view_at(2), (900, 600, 3))
        self.assertLess(abs(seg.view_at(1.999)[0] - seg.view_at(2.001)[0]), 0.001)


class TransitionTests(unittest.TestCase):
    def renderer(self, kind: str) -> Renderer:
        r = Renderer.__new__(Renderer)
        r.size, r.s = (192, 108), 0.1
        r.proj = SimpleNamespace(theme={"transition": {"type": kind, "duration": 0.5}},
                                 strings={"play_breakdown": "PLAY BREAKDOWN"})
        r.style = {}
        r.palette = {"primary": (10, 26, 56), "accent": (214, 38, 56)}
        r.segs = [Segment("live", "live", {}, 0, dur=2),
                  Segment("replay", "breakdown", {}, 1, start=2, dur=2)]
        r.starts = [0, 2]
        r._write = Mock()  # test the transition's painted envelope, independent of fonts
        return r

    def frame(self, r: Renderer, t: float) -> np.ndarray:
        image = Image.new("RGBA", r.size, (0, 0, 0, 255))
        r._transition(image, 0 if t < 2 else 1, t)
        return np.asarray(image)[:, :, :3]

    def test_flash_is_symmetric_and_peaks_at_the_cut(self) -> None:
        r = self.renderer("flash")
        samples = [self.frame(r, t)[0, 0, 0].item() for t in [1.75, 1.875, 2, 2.125, 2.25]]
        self.assertEqual(samples[0], 0)
        self.assertEqual(samples[-1], 0)
        self.assertEqual(samples[1], samples[3])
        self.assertLess(samples[0], samples[1])
        self.assertLess(samples[1], samples[2])
        self.assertEqual(samples[2], 185)

    def test_stinger_covers_the_cut_and_clears_both_sides(self) -> None:
        r = self.renderer("stinger")
        self.assertFalse(self.frame(r, 1.75).any())
        self.assertFalse(self.frame(r, 2.25).any())
        self.assertTrue(self.frame(r, 2).any())
        self.assertTrue(np.all(self.frame(r, 2)[54, 96] == r.palette["primary"]))
        r.segs[1].spec["transition"] = {"type": "cut"}
        self.assertFalse(self.frame(r, 2).any())

    def test_segment_duration_override_controls_both_sides(self) -> None:
        r = self.renderer("flash")
        r.segs[1].spec["transition"] = {"duration": 1.0}
        self.assertTrue(self.frame(r, 1.6).any())
        self.assertTrue(self.frame(r, 2.4).any())
        self.assertFalse(self.frame(r, 1.5).any())
        self.assertFalse(self.frame(r, 2.5).any())


if __name__ == "__main__":
    unittest.main()
