"""Multi-take local narration: each take is heard back by local Whisper and the best one is kept."""
from __future__ import annotations

import json
import math
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import yaml

from playbreak import voice
from playbreak.config import ConfigError, Project


def _take(**kw) -> dict:
    return {"aligned": True, "accuracy": 1.0, "speech_end": 2.0, "excess_gap": 0.0, "rms_db": -20.0, **kw}


class ChooseTakeTests(unittest.TestCase):
    def test_prefers_accurate_then_gap_free_then_brisk(self) -> None:
        takes = [_take(accuracy=0.85), _take(), _take(excess_gap=0.6), _take(speech_end=2.6)]
        self.assertEqual(voice.choose_take(takes), 1)
        self.assertTrue(takes[1]["chosen"])
        self.assertEqual(sum(bool(t.get("chosen")) for t in takes), 1)

    def test_an_unaligned_take_never_wins_over_an_aligned_one(self) -> None:
        takes = [_take(aligned=False, speech_end=1.0, rms_db=-10.0), _take(accuracy=0.8)]
        self.assertEqual(voice.choose_take(takes), 1)

    def test_ties_keep_the_first_seed(self) -> None:
        self.assertEqual(voice.choose_take([_take(), _take()]), 0)

    def test_metrics_measure_dead_air_and_loudness(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tone.wav"
            with wave.open(str(path), "wb") as w:
                w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
                w.writeframes(b"".join(struct.pack("<h", int(3000 * math.sin(i / 8))) for i in range(16000)))
            words = [{"w": "a", "t": 0.0, "d": 0.2}, {"w": "b", "t": 0.9, "d": 0.2}]
            got = voice._take_metrics(path, words, 0.93, 1.0)
        self.assertEqual(got["excess_gap"], 0.4)  # 0.7 s gap, 0.3 s of it allowed
        self.assertEqual(got["speech_end"], 1.0)
        self.assertTrue(-30 < got["rms_db"] < -15)
        self.assertTrue(got["aligned"])


class GenerateTakesTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.model = self.root / "model"
        self.model.mkdir()

    def project(self, takes) -> Project:
        spec = {"source": "source.mp4", "language": "en", "segments": [{"id": "a", "vo": "Quick set wins."}],
                "voice": {"provider": "mlx", "model_dir": "model", "roles": {"analyst": {"takes": takes, "seed": 5}}}}
        (self.root / "project.yaml").write_text(yaml.safe_dump(spec), encoding="utf-8")
        return Project(self.root)

    def run_generate(self, proj: Project, aligner) -> tuple[list[Path], object]:
        def metrics(path, words, accuracy, duration):
            return _take(accuracy=accuracy, aligned=bool(words))

        with (patch.object(voice, "_model_dir", return_value=self.model),
              patch.object(voice, "_model_stamp", return_value={}),
              patch.object(voice, "CustomVoice") as ctor,
              patch.object(voice, "_open_aligner", return_value=aligner),
              patch.object(voice, "_convert", side_effect=lambda src, dst: dst.write_bytes(src.name.encode())),
              patch.object(voice, "_duration", return_value=2.0),
              patch.object(voice, "_take_metrics", side_effect=metrics)):
            return voice.generate(proj), ctor

    def test_keeps_the_take_whisper_heard_best(self) -> None:
        class Aligner:
            heard = iter([0.80, 0.97, 0.90])

            def align(self, path, text, language, duration, pronounce=None, report=None):
                report["accuracy"] = next(self.heard)
                return [{"w": w, "t": i * 0.4, "d": 0.3} for i, w in enumerate(text.split())]

        paths, ctor = self.run_generate(self.project(3), Aligner())
        seeds = [call.args[1]["seed"] for call in ctor.return_value.write.call_args_list]
        self.assertEqual(seeds, [5, 106, 207])
        self.assertEqual(paths[0].read_bytes(), b"take1.wav")
        data = json.loads(paths[0].with_suffix(".json").read_text())
        self.assertEqual(data["timing"], "aligned")
        self.assertEqual([t["seed"] for t in data["takes"] if t.get("chosen")], [106])
        self.assertEqual(len(data["takes"]), 3)

    def test_takes_need_a_local_aligner_and_a_sane_count(self) -> None:
        with self.assertRaisesRegex(ConfigError, "faster-whisper"):
            self.run_generate(self.project(2), None)
        for bad in (0, 13, 2.5, True):
            with self.subTest(takes=bad), self.assertRaisesRegex(ConfigError, "takes"):
                self.run_generate(self.project(bad), None)


if __name__ == "__main__":
    unittest.main()
