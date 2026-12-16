import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
import yaml

from playbreak.config import Project
from playbreak.fixture import read_id
from playbreak.media import FrameSource
from playbreak.timeline import build, total
from playbreak.voice import generate


def _fixture_tools() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe") and (
        (sys.platform == "darwin" and shutil.which("say"))
        or shutil.which("espeak-ng") or shutil.which("espeak")
    ))


def _json(path: Path) -> dict | list:
    return json.loads(path.read_text(encoding="utf-8"))


@unittest.skipUnless(_fixture_tools(), "needs ffmpeg, ffprobe, and local say or espeak")
class PortraitFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        result = subprocess.run(
            [sys.executable, "-m", "playbreak.fixture", str(cls.root)],
            capture_output=True, text=True, timeout=120,
        )
        if result.returncode:
            raise AssertionError(f"fixture CLI failed: {result.stderr}")
        cls.project = Project(cls.root)
        cls.evidence = _json(cls.root / "evidence.json")

    def test_frame_ids_survive_encoding_and_random_access(self) -> None:
        with self.project.source.open("rb") as stream:
            self.assertEqual(self.evidence["source"]["sha256"], hashlib.file_digest(stream, "sha256").hexdigest())
        meta = _json(self.root / "evidence.json")["source"]
        source = FrameSource(str(self.project.source))
        self.addCleanup(source.close)
        self.assertEqual((source.w, source.h, source.n), (640, 360, 600))
        self.assertAlmostEqual(source.fps, 60000 / 1001, places=7)
        self.assertEqual((meta["width"], meta["height"], meta["frames"], meta["fps"]), (640, 360, 600, "60000/1001"))
        for frame in (0, 1, 71, 72, 73, 215, 216, 217, 264, 359, 360, 361, 467, 468, 485, 486, 599, 216, 72):
            with self.subTest(frame=frame):
                self.assertEqual(read_id(source.frame(frame)), frame)

    def test_cut_and_saturated_patches(self) -> None:
        source = FrameSource(str(self.project.source))
        self.addCleanup(source.close)
        before, after = source.frame(359).copy(), source.frame(360)
        self.assertGreater(np.abs(before[24, 24].astype(float) - after[24, 24]).max(), 30)
        for frame in (before, after):
            for x, expected_bgr in ((286, (18, 18, 235)), (320, (18, 235, 18)), (354, (235, 18, 18))):
                with self.subTest(patch=x):
                    np.testing.assert_allclose(frame[62, x], expected_bgr, atol=7)
        stream = subprocess.check_output([
            "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
            "stream=color_space,color_transfer,color_primaries,color_range", "-of", "json", str(self.project.source),
        ])
        self.assertEqual(json.loads(stream)["streams"][0], {
            "color_space": "bt709", "color_transfer": "bt709", "color_primaries": "bt709", "color_range": "tv",
        })

    def test_contacts_and_gaps_are_auditable(self) -> None:
        self.assertEqual(self.evidence["provenance"], "synthetic")
        self.assertEqual(self.evidence["cuts"], [360])
        tracks = {key: _json(self.root / path) for key, path in self.evidence["tracks"].items()}
        self.assertEqual(set(tracks), {"ball", "players", "subjects", "flight"})
        for gap in self.evidence["gaps"]:
            observed = {sample["t"] for sample in tracks[gap["track"]]
                        if sample.get("id") == gap.get("id")}
            self.assertFalse(observed.intersection(range(gap["start"], gap["end"])))
            self.assertIn(gap["start"] - 1, observed)
            self.assertIn(gap["end"], observed)
        for event in self.evidence["events"]:
            self.assertLessEqual(event["window"][0], event["t"])
            self.assertLess(event["t"], event["window"][1])
        contacts = [(event["t"], event["actor"]) for event in self.evidence["events"]
                    if event["review"] == "confirmed" and event["actor"] is not None]
        self.assertEqual(contacts, [(72, "b"), (216, "a"), (264, "b")])
        source = FrameSource(str(self.project.source))
        self.addCleanup(source.close)
        bgr = source.frame(216)
        ball = next(sample for sample in tracks["ball"] if sample["t"] == 216)
        a = next(sample for sample in tracks["subjects"] if sample["id"] == "a" and sample["t"] == 216)
        self.assertLess(abs(ball["x"] - a["x"]), 25)
        self.assertLess(abs(ball["y"] - a["y"]), 25)
        np.testing.assert_allclose(bgr[round(ball["y"]), round(ball["x"])], (30, 245, 250), atol=10)
        hidden = [event for event in self.evidence["events"] if event["review"] == "uncertain"]
        self.assertEqual([(event["t"], event["actor"]) for event in hidden], [(474, None)])

    def test_file_provider_ingests_aligned_spoken_takes_within_budget(self) -> None:
        spec = self.project.spec
        output = spec["output"]
        self.assertEqual((output["profile"], output["size"], output["fps"]), ("portrait-coach", "1080x1920", 30))
        self.assertEqual(spec["voice"]["provider"], "file")
        segments = spec["segments"]
        self.assertEqual([segment["beat"] for segment in segments[-4:]], ["team", "player", "drill", "cue"])
        self.assertTrue(all(segment["instruction"] for segment in segments[-4:]))
        self.assertEqual((segments[-2]["reps"], segments[-2]["target"]), (10, 8))
        self.assertEqual(segments[-1]["pane"]["view"], "checklist")
        self.assertEqual(segments[1]["beat"], "outcome")
        self.assertTrue(any(segment["pane"]["view"] == "detail" for segment in segments))
        self.assertIn({"frame": 216}, [segment.get("freeze") for segment in segments])
        events = {event["id"]: event for event in self.evidence["events"]}
        mentions = []
        for segment in segments:
            sid = segment["id"]
            self.assertIn(segment["event"], events)
            external = spec["voice"]["files"][sid]
            self.assertNotEqual(Path(external["audio"]).parts[0], "vo")
            with self.subTest(clip=sid), wave.open(str(self.root / external["audio"]), "rb") as wav:
                self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()), (1, 2, 48000))
                rate = wav.getframerate()
                pcm = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype(float)
                self.assertLess(segment["vo"]["at"] + len(pcm) / rate, segment["duration"])
                words = _json(self.root / external["words"])
                self.assertEqual(" ".join(word["w"] for word in words), segment["vo"]["text"])
                cursor = 0
                for word in words:
                    start, stop = round(word["t"] * rate), round((word["t"] + word["d"]) * rate)
                    self.assertLessEqual(cursor, start)
                    self.assertTrue(np.all(pcm[cursor:start] == 0))
                    self.assertGreater(stop, start)
                    self.assertLessEqual(stop, len(pcm))
                    self.assertGreater(np.abs(pcm[start:stop]).max(), 200)
                    cursor = stop
                    if word["w"].strip(".,").casefold() in {"sam", "jo"}:
                        mentions.append((word["w"].strip(".,"), events[segment["event"]]["review"], events[segment["event"]]["actor"]))
                self.assertTrue(np.all(pcm[cursor:] == 0))
        self.assertEqual(mentions, [("Sam", "confirmed", "a")])
        voice = generate(self.project)
        self.assertEqual(len(voice), len(segments))
        self.assertTrue(all(_json(take.with_suffix(".json"))["timing"] == "provided" for take in voice))
        self.assertEqual(total(build(self.project, 60000 / 1001, frame_grid=30)), 60.0)

    def test_basketball_without_xyz(self) -> None:
        root = self.root / "basketball"
        subprocess.run([
            sys.executable, "-m", "playbreak.fixture", str(root), "--no-xyz", "--sport", "basketball",
        ], check=True, capture_output=True, text=True, timeout=120)
        config = yaml.safe_load((root / "project.yaml").read_text(encoding="utf-8"))
        self.assertEqual(config["sport"], "basketball")
        self.assertEqual(config["portrait"]["fallback"], "board")
        self.assertTrue(any(segment["pane"]["view"] == "flight" for segment in config["segments"]))
        self.assertNotIn("flight", _json(root / "evidence.json")["tracks"])
        self.assertFalse((root / "flight.json").exists())
        source = FrameSource(str(root / config["source"]))
        self.addCleanup(source.close)
        self.assertEqual(read_id(source.frame(216)), 216)
        self.assertEqual(read_id(source.frame(360)), 360)
