"""Native ball refinement keeps real motion and drops detections that leave the trajectory."""
import unittest

from playbreak.track import TrajectoryGate


class TrajectoryGateTest(unittest.TestCase):
    def test_follows_fast_constant_motion(self) -> None:
        gate = TrajectoryGate(20.0)
        # 35 px per frame is well over the step allowance, but once measured it is the predicted motion.
        for k in range(12):
            accepted, reason = gate((100.0 + 35 * k, 300.0 - 10 * k))
            self.assertIsNotNone(accepted, k)
            self.assertEqual(reason, "")

    def test_rejects_a_jump_then_reacquires(self) -> None:
        gate = TrajectoryGate(20.0)
        for k in range(5):
            gate((100.0 + 10 * k, 100.0))
        accepted, reason = gate((400.0, 120.0))  # A light or hand beside the guide.
        self.assertIsNone(accepted)
        self.assertIn("trajectory jump", reason)
        # The real ball, one frame later, is still on the predicted path.
        self.assertEqual(gate((160.0, 100.0))[0], [160.0, 100.0])

    def test_dropouts_widen_the_allowance_and_reset_clears_history(self) -> None:
        gate = TrajectoryGate(20.0)
        gate((0.0, 0.0))
        gate((10.0, 0.0))
        for _ in range(4):
            self.assertEqual(gate(None), (None, ""))
        # Five frames later the prediction is (60, 0); 35 px off is inside 20 * (1 + 0.25 * 4).
        self.assertIsNotNone(gate((60.0, 35.0))[0])
        gate.reset()
        self.assertIsNotNone(gate((900.0, 900.0))[0])


if __name__ == "__main__":
    unittest.main()
