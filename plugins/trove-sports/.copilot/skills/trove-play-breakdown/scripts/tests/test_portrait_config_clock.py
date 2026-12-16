"""Clock contract independent of the encoder, storyboard parser and audio mixer."""
import unittest
from fractions import Fraction

from playbreak.portrait import Frame, sample
from playbreak.timeline import Segment


class ClockContract(unittest.TestCase):
    def test_minute(self) -> None:
        self.assertEqual(sample(1800, Fraction(30)), 2_880_000)

    def test_absolute_boundaries(self) -> None:
        fps = Fraction(30_000, 1001)
        self.assertEqual([sample(k, fps) for k in range(6)], [0, 1602, 3203, 4805, 6406, 8008])
        self.assertEqual(sample(30_000, fps), 48_048_000)

    def test_native_freeze_does_not_freeze_output(self) -> None:
        seg = Segment('contact', 'breakdown', {'freeze': {'frame': 216}}, 1)
        start, end = (Frame(300 + n, seg, n, 216, Fraction(30), Fraction(60_000, 1001)) for n in (0, 59))
        self.assertAlmostEqual(start.seconds, 3.6036)
        self.assertEqual(start.seconds, end.seconds)
        self.assertEqual(sample(end.index + 1, end.fps) - sample(start.index, start.fps), 96_000)
