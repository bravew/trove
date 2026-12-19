"""Exercise the final-file gate independently of the launcher and models."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from fractions import Fraction as F
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

import fixtures

sys.path.insert(
    0, str(Path(__file__).resolve().parents[3] / "skills/media/trove-layer-behind-subject/scripts")
)
import composite
import media
import qa
from probe import probe
from timeline import Schedule, schedule


class QA(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.folder = Path(cls.tmp.name)
        cls.src = fixtures.make(cls.folder / "source 片.mp4")
        cls.info = probe(cls.src)
        cls.clock = schedule(cls.info, F(2), F(4))

    def setUp(self) -> None:
        self.run_dir = self.folder / self._testMethodName
        self.run_dir.mkdir()
        (self.run_dir / "matte").mkdir()
        (self.run_dir / "composite").mkdir()

    def references(self, src: Path, data: dict, clock: Schedule, empty: bool = False) -> None:
        for i, raw in composite.frames(src, data, clock, clock.active):
            (self.run_dir / "composite" / f"{i:06d}.yuv").write_bytes(raw)
            matte = np.frombuffer(fixtures.disk(i), np.uint8).reshape(fixtures.H, fixtures.W)
            mask = matte.astype(np.uint16) * (0 if empty else 257)
            cv2.imwrite(str(self.run_dir / "matte" / f"{i - clock.first:06d}.png"), mask)

    def review(
        self,
        path: Path,
        src: Path | None = None,
        data: dict | None = None,
        clock: Schedule | None = None,
    ) -> dict:
        data = data or self.info
        return qa.review(
            Namespace(input=src or self.src, qa_frames=5),
            data,
            clock or self.clock,
            self.run_dir,
            path,
            dict(mode="full"),
            dict(mode="copy" if data["audio"] else "none", offset=data["audioOffset"]),
            dict(warnings=[]),
            read_id=fixtures.read_id,
        )

    def test_samples_and_evidence(self) -> None:
        self.references(self.src, self.info, self.clock)
        report = self.review(self.src)
        self.assertEqual(report["technical"]["state"], "pass")
        for key in ("visual", "listening", "hdr"):
            self.assertEqual(report[key]["state"], "unchecked")
        self.assertEqual([f["frame"] for f in report["frames"]], [59, 60, 75, 90, 105, 120, 121])
        self.assertEqual([f["local"] for f in report["frames"]], [None, 0, 15, 30, 45, 60, None])
        for row in report["frames"]:
            self.assertTrue((self.run_dir / "qa" / row["path"]).is_file())
            if row["local"] is not None:
                for edge in row["edges"]:
                    self.assertTrue((self.run_dir / "qa" / edge["path"]).is_file())
        self.assertTrue((self.run_dir / "qa/motion.mp4").stat().st_size > 0)
        self.assertTrue(report["inside"]["exact"] and report["outside"]["exact"])
        self.assertEqual(report["timing"]["worstErrorSeconds"], "0")
        self.assertEqual(report["audio"]["errorSeconds"], "0")

    def test_fractional_silent_hdr_end(self) -> None:
        src = fixtures.make(self.run_dir / "hlg.mp4", "30000/1001", audio=False, hdr="arib-std-b67")
        info = probe(src)
        clock = schedule(info, F("7.97"), F("8.008"))
        self.references(src, info, clock, empty=True)
        report = self.review(src, src, info, clock)
        self.assertEqual([f["frame"] for f in report["frames"]], [238, 239])
        self.assertTrue(any("empty" in warning for warning in report["warnings"]))
        self.assertIn("proxy", report["frames"][0]["kind"])
        self.assertEqual(report["hdr"]["state"], "unchecked")
        self.assertEqual(report["technical"]["state"], "pass")
        preview = qa.preview(info, clock, self.run_dir, [239])
        self.assertEqual(preview["frames"][0]["ptsSeconds"], str(239 / clock.fps))

    def test_reject_hev1_even_if_ffmpeg_decodes_it(self) -> None:
        src = fixtures.make(self.run_dir / 'hlg.mp4', audio=False, hdr='arib-std-b67', count=16)
        info = probe(src)
        clock = schedule(info, F(0), F('0.4'))
        self.references(src, info, clock)
        wrong = self.run_dir / 'wrong.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-i', str(src), '-c', 'copy', '-tag:v', 'hev1', str(wrong)], check=True)
        with self.assertRaisesRegex(ValueError, 'hvc1'):
            self.review(wrong, src, info, clock)

    def test_tracking_accuracy_summary(self) -> None:
        self.assertIsNone(qa.tracking(self.run_dir))
        stats = {"60": dict(inliers=400, meanError=0.0, maxLocal=0.0),
                 "61": dict(inliers=380, meanError=0.37, maxLocal=1.56),
                 "62": dict(inliers=350, meanError=0.21, maxLocal=0.9)}
        (self.run_dir / "track.json").write_text(json.dumps(dict(reference=60, statistics=stats, transforms={})))
        summary = qa.tracking(self.run_dir)
        self.assertEqual(
            summary,
            dict(reference=60, frames=3, worstMeanErrorPx=0.37, worstMaxLocalPx=1.56, minInliers=350,
                 budgetPx=dict(meanError=2.0, maxLocal=4.0)),
        )
        state = dict(state="unchecked", reviewer=None, evidence=[], reason=None)
        media.validate("report", dict(dict.fromkeys(["technical", "visual", "listening", "hdr"], state),
                                      schemaVersion=2, tracking=summary))

    def test_sampling_boundaries(self) -> None:
        for n in range(1, 25):
            for requested in (3, 4, 5):
                clock = schedule(self.info, F(0), F(n - 1, 30))
                actual = qa.samples(clock, requested)
                self.assertEqual(len(actual), min(n, requested) + 1)
                self.assertEqual(actual, sorted(set(actual)))
                self.assertEqual(actual[-2:], [n - 1, n])
                self.assertIn(n // 2, actual)

    def test_corrupt_truncated_missing_audio_retagged(self) -> None:
        for name, opts in [
            ("truncated", ["-t", "4"]),
            ("no-audio", ["-an"]),
            (
                "retagged",
                [
                    "-bsf:v",
                    "h264_metadata=colour_primaries=6:transfer_characteristics=6:matrix_coefficients=6",
                ],
            ),
        ]:
            path = self.run_dir / f"{name}.mp4"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-i", str(self.src), "-c", "copy", *opts, str(path)],
                check=True,
            )
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(ValueError, "video end|frame count|audio|color_"),
            ):
                self.review(path)
        bad = self.run_dir / "corrupt.mp4"
        bad.write_bytes(self.src.read_bytes()[:1024])
        with self.assertRaises((ValueError, subprocess.CalledProcessError)):
            self.review(bad)
        report = json.loads((self.run_dir / "qa/report.json").read_text())
        self.assertEqual(report["technical"]["state"], "fail")
        self.assertEqual(report["visual"]["state"], "unchecked")

    def test_shift_preserving_pts_and_count(self) -> None:
        bad = self.run_dir / "shifted.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(self.src),
                "-vf",
                "trim=start_frame=1,setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop=1",
                "-c:v",
                "libx264",
                "-x264-params",
                "colorprim=bt709:transfer=bt709:colormatrix=bt709",
                "-c:a",
                "copy",
                str(bad),
            ],
            check=True,
        )
        with self.assertRaisesRegex(ValueError, "fixture ID at frame 0"):
            self.review(bad)

    def test_drift_and_audio_delay(self) -> None:
        # A drift-free endpoint cannot hide a mid-file frame timing fault.
        pts = self.info["pts"].copy()
        pts[47] += 2
        with self.assertRaisesRegex(ValueError, "drift at frame 47"):
            qa._timing(dict(self.info, pts=pts), self.clock)
        with self.assertRaisesRegex(ValueError, "audio timing"):
            qa._streams(
                self.src,
                dict(self.info, audioOffset="1/4"),
                self.info,
                self.clock,
                dict(mode="copy", offset="0"),
            )

    def test_wrong_audio_same_timing(self) -> None:
        bad = self.run_dir / "dub.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(self.src),
                "-f",
                "lavfi",
                "-i",
                "sine=sample_rate=48000:frequency=300:duration=8",
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                str(bad),
            ],
            check=True,
        )
        with self.assertRaisesRegex(ValueError, "selected source stream"):
            self.review(bad)

    def test_drifting_candidate(self) -> None:
        bad = self.run_dir / "drift.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(self.src),
                "-c",
                "copy",
                "-bsf:v",
                r"setts=pts=PTS+if(between(PTS\,30720\,61440)\,4\,0)",
                str(bad),
            ],
            check=True,
        )
        with self.assertRaisesRegex(ValueError, "presentation drift"):
            self.review(bad)

    def test_recheck_smart_mux(self) -> None:
        with patch.object(qa, "smart_render") as verifier:
            verifier.verify.side_effect = ValueError("damaged join")
            with self.assertRaisesRegex(ValueError, "damaged join"):
                qa.review(
                    Namespace(input=self.src, qa_frames=5),
                    self.info,
                    self.clock,
                    self.run_dir,
                    self.src,
                    dict(mode="smart", first=60, stop=150),
                    dict(mode="copy", offset="0"),
                    dict(warnings=[]),
                )
            verifier.verify.assert_called_once_with(
                self.src, self.src, self.info, 60, 150, self.run_dir / "span.mp4"
            )

    def test_no_sibling(self) -> None:
        with patch.object(qa, "__file__", str(self.run_dir / "isolated/scripts/qa.py")):
            result = qa._delivery(self.src, True)
        self.assertEqual(result["tool"], "ffmpeg")
        self.assertLess(float(result["truePeakDbtp"]), -1)
