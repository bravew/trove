"""stage.finish changes the volume of the whole mix by one amount. Offline, with generated sound."""

import re
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path

import numpy as np

SCRIPTS = Path(__file__).resolve().parents[3] / "skills/media/trove-cinetic-studio/scripts"
sys.path.insert(0, str(SCRIPTS))
import stage

SECONDS, FPS, HIT_AT = 24, 10, 16.5


def sound(first, hit=None):
    """Noise whose first half is `first` dB louder than the rest, with a hit that peaks at `hit`."""
    n = SECONDS * stage.RATE
    spectrum = np.fft.rfft(np.random.default_rng(7).standard_normal((n, 2)), axis=0)
    # AAC thins out the very top, where music has little. In this noise it would pass for a change.
    spectrum[12_000 * SECONDS :] = 0
    noise = np.fft.irfft(spectrum, n, axis=0)
    noise[: n // 2] *= stage._db(first)
    # The level that mix_audio gives every bed, so that the hit keeps its own.
    noise *= stage._db(-18) / np.sqrt(np.mean(noise**2))
    if hit is not None:
        click = np.sin(np.linspace(0, 6 * np.pi, 192)) * np.hanning(192)
        start = round(HIT_AT * stage.RATE)
        noise[start : start + 192] = (click / abs(click).max() * stage._db(hit))[:, None]
    return noise.astype("f4")


class Level(unittest.TestCase):
    def finish(self, bed):
        """The change in dB for each second, the film's loudness and true peak, and any warnings."""
        with tempfile.TemporaryDirectory(prefix="finish ") as folder:
            picture, film = Path(folder) / "picture.mp4", Path(folder) / "film.mp4"
            black = f"color=black:s=64x64:r={FPS}:d={SECONDS}"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", black, "-c:v", "libx264", picture],
                check=True,
            )
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                stage.finish(picture, film, SECONDS, FPS, bed)
            after = stage._decode(film, 0, SECONDS)
        before = stage.mix_audio(SECONDS, FPS, bed)
        size = [np.sqrt(np.mean(x.reshape(SECONDS, -1) ** 2, axis=1)) for x in (before, after)]
        meter, _, _ = stage._meter(after, "loudnorm=I=-14.5")
        # The last second is a fade-out.
        change = 20 * np.log10(size[1] / size[0])[:-1]
        said = [str(w.message) for w in caught]
        return change, float(meter["input_i"]), float(meter["input_tp"]), said

    def test_a_quiet_passage_stays_quiet(self):
        change, loudness, _, said = self.finish(sound(-20))
        self.assertLess(np.ptp(change), 0.1, change.round(2))
        self.assertAlmostEqual(loudness, -14.5, delta=0.1)
        self.assertEqual(said, [])

    def test_a_peak_just_over_the_limit_moves_nothing(self):
        change, loudness, peak, said = self.finish(sound(-8, hit=1))
        self.assertLess(np.ptp(change), 0.1, change.round(2))
        self.assertAlmostEqual(loudness, -14.8, delta=0.1)
        self.assertLess(peak, -1)
        self.assertEqual(said, [])

    def test_a_hit_far_over_the_limit_makes_the_film_quieter_and_says_so(self):
        change, loudness, peak, said = self.finish(sound(0, hit=4))
        self.assertLess(np.ptp(change), 0.1, change.round(2))
        self.assertLess(peak, -1)
        self.assertEqual(len(said), 1)
        reached, asked = map(float, re.findall(r"-\d+\.\d", said[0]))
        self.assertAlmostEqual(loudness, reached, delta=0.1)
        self.assertEqual(asked, -14.5)
        self.assertIn(f"near {HIT_AT} s", said[0])


if __name__ == "__main__":
    unittest.main()
