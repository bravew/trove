"""Offline audio contract. Use the job's CPU Python; no model or network needed."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
import wave
from argparse import Namespace
from fractions import Fraction as F
from pathlib import Path
from unittest.mock import patch

import fixtures

ROOT = Path(__file__).resolve().parents[3] / "skills/media/trove-layer-behind-subject/scripts"
sys.path.insert(0, str(ROOT))
import sfx  # noqa: E402
from probe import inspect, probe  # noqa: E402
from timeline import schedule  # noqa: E402

try:
    import numpy as np
    import audio
except ModuleNotFoundError as exc:
    if exc.name != "numpy":
        raise
    np = None

RATE = 48000


def tone(path: Path, frequency: int, length: int, amplitude: float = 0.1, lead: int = 0) -> None:
    signal = np.cos(np.arange(length) * (2 * np.pi * frequency / RATE)) * amplitude
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, RATE, 0, "NONE", "NONE"))
        file.writeframes(bytes(lead * 2) + (signal * 32767).astype("<i2").tobytes())


def ffmpeg(*args: str | Path) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-n", *map(str, args)], check=True)


def hashes(path: Path, channel: str) -> list[str]:
    return [
        p["data_hash"]
        for p in inspect(path, "-select_streams", channel, "-show_packets", "-show_data_hash", "sha256")[
            "packets"
        ]
    ]


def amplitude(pcm: np.ndarray, frequency: int) -> float:
    return float(abs(np.fft.rfft(pcm)[round(len(pcm) * frequency / RATE)]) * 2 / len(pcm))


@unittest.skipUnless(np is not None, "run with prepared CPU Python for NumPy")
class Audio(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        root = Path(cls.temp.name)
        cls.video = fixtures.make(root / "silent.mp4", audio=False, count=60)
        cls.silent = probe(cls.video)
        cls.clock = schedule(cls.silent, F(0), F(1))
        cls.bed = root / "score eight.wav"
        tone(cls.bed, 880, RATE, lead=8 * RATE)
        cls.voice = root / "voice.wav"
        tone(cls.voice, 440, RATE * 3)
        cls.source = root / "multi.mp4"
        ffmpeg(
            "-i",
            cls.video,
            "-i",
            cls.voice,
            "-i",
            cls.voice,
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-map",
            "2:a",
            "-filter:a:0",
            "volume=0",
            "-t",
            "2",
            "-disposition:a:0",
            "0",
            "-disposition:a:1",
            "default",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            cls.source,
        )
        cls.info = probe(cls.source)

    def setUp(self) -> None:
        self.run_dir = Path(self.temp.name) / self._testMethodName
        self.run_dir.mkdir()
        self.candidate = self.run_dir / "result.mp4"
        self.a = Namespace(
            input=self.source,
            project=self.run_dir,
            audio_path=self.bed,
            audio_volume=0.5,
            audio_start=F(1),
            audio_trim=F(8),
            fade_in=F(0),
            fade_out=F(0),
            bed_gain_keys=None,
            duck_speech=False,
        )

    def test_no_bed_copy_selected_only(self) -> None:
        self.a.audio_path = None
        self.assertEqual(self.info["audio"]["index"], 2)
        result = audio.mux(self.a, self.info, self.clock, self.run_dir, self.video, self.candidate)
        self.assertEqual(result["mode"], "copy")
        self.assertLess(result["peak"], -1)
        self.assertLess(result["lufs"], -10)
        self.assertEqual(hashes(self.source, "a:1"), hashes(self.candidate, "a"))
        self.assertEqual(hashes(self.video, "v"), hashes(self.candidate, "v"))

    def test_no_stream(self) -> None:
        self.a.audio_path = None
        result = audio.mux(self.a, self.silent, self.clock, self.run_dir, self.video, self.candidate)
        self.assertEqual(result["mode"], "none")
        self.assertIsNone(probe(self.candidate)["audio"])

    def test_bed_only_and_aac_delay(self) -> None:
        pcm, report = audio.mix(self.a, self.silent, self.clock)
        self.assertEqual(np.flatnonzero(pcm[:, 0])[0], RATE)
        self.assertEqual(report["trim"], RATE * 8)
        self.assertAlmostEqual(amplitude(pcm[RATE:, 0], 880), 0.05, places=3)
        result = audio.mux(self.a, self.silent, self.clock, self.run_dir, self.video, self.candidate)
        self.assertEqual(result["mode"], "mix")
        track = probe(self.candidate)["audio"]
        self.assertEqual(track["codec_name"], "aac")
        decoded = audio._decode(self.candidate, track, RATE, 1, 0, 2 * RATE)
        self.assertLess(abs(np.flatnonzero(abs(decoded[:, 0]) > 0.01)[0] - RATE), RATE / 30)
        self.a.audio_trim = F(9)
        with self.assertRaisesRegex(ValueError, "empty bed"):
            audio.mix(self.a, self.silent, self.clock)

    def test_fades_gain_keys_and_subframe_start(self) -> None:
        self.a.audio_start = F(1) + F(3, RATE)
        pcm, _ = audio.mix(self.a, self.silent, self.clock)
        self.assertEqual(np.flatnonzero(pcm[:, 0])[0], RATE + 3)
        self.a.fade_in = self.a.fade_out = F(1)
        fades = audio.envelope(self.a, RATE, 100)
        self.assertEqual(fades[0], 0)
        self.assertEqual(fades[-1], 0)
        self.assertEqual(fades[49], 0.5)
        self.a.fade_in = self.a.fade_out = F(0)
        self.a.bed_gain_keys = self.run_dir / "keys.json"
        self.a.bed_gain_keys.write_text('[{"time":0,"gain":0},{"time":1,"gain":1}]')
        keys = audio.envelope(self.a, RATE, 2 * RATE)
        self.assertAlmostEqual(keys[RATE // 4], 0.5 * 0.15625)
        self.assertEqual(keys[-1], 0.5)
        self.a.bed_gain_keys.write_text('[{"time":1,"gain":0},{"time":1,"gain":2}]')
        with self.assertRaises(ValueError):
            audio.envelope(self.a, RATE, RATE)

    def test_speech_ducks_only_the_bed(self) -> None:
        self.a.duck_speech = True
        with self.assertRaisesRegex(RuntimeError, "--setup"):
            audio.mix(self.a, self.info, self.clock)
        with (
            patch.object(audio, "vad_command", return_value=["fake"]),
            patch.object(audio, "_detect", return_value=[[1600, 6000], [5500, 8000]]) as detector,
        ):
            pcm, _ = audio.mix(self.a, self.info, self.clock)
        self.assertEqual(len(detector.call_args.args[1]), RATE)
        speech = pcm[6 * RATE // 5 : 7 * RATE // 5, 0]
        recovered = pcm[9 * RATE // 5 : 2 * RATE, 0]
        self.assertAlmostEqual(
            20 * np.log10(amplitude(speech, 880) / amplitude(recovered, 880)), -12, delta=1
        )
        self.assertAlmostEqual(amplitude(recovered, 880), 0.05, delta=0.002)
        self.assertAlmostEqual(amplitude(speech, 440), 0.1, delta=0.005)
        self.assertTrue(np.all(audio.duck(10, RATE, 0, []) == 1))
        curve = audio.duck(RATE, RATE, 12000, [[0, 4000]])
        self.assertEqual(curve[8000], 1)
        self.assertAlmostEqual(curve[12000], audio.DUCK)
        self.assertEqual(curve[36000], 1)

    def test_early_late_and_gapped_audio(self) -> None:
        self.a.audio_volume = 0
        for name in ("late", "early", "gap"):
            path = self.run_dir / f"{name}.mp4"
            video_offset = "0.25" if name == "early" else "0"
            audio_offset = "0.25" if name == "late" else "0"
            encoded = self.run_dir / f"{name}-encoded.mp4" if name == "gap" else path
            ffmpeg(
                "-itsoffset",
                video_offset,
                "-i",
                self.video,
                "-itsoffset",
                audio_offset,
                "-i",
                self.voice,
                "-map",
                "0:v",
                "-map",
                "1:a",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                encoded,
            )
            if name == "gap":
                # Drop whole packets so the timestamps jump. Filtering before the encoder is not enough:
                # FFmpeg 8 renumbers AAC packets contiguously and closes the gap.
                ffmpeg("-i", encoded, "-map", "0", "-c", "copy", "-bsf:a", "noise=drop=between(pts*tb\\,0.7\\,1.2)", path)
            self.a.input = path
            info = probe(path)
            pcm, _ = audio.mix(self.a, info, self.clock)
            self.assertEqual(len(pcm), RATE * 2)
            if name == "late":
                self.assertEqual(abs(pcm[: RATE // 5]).max(), 0)
            elif name == "early":
                original = audio._decode(path, info["audio"], RATE, 1, 0, RATE)
                self.assertTrue(np.array_equal(pcm[: RATE // 2], original[RATE // 4 : 3 * RATE // 4]))
            else:
                self.assertEqual(abs(pcm[4 * RATE // 5 : RATE]).max(), 0)
            self.assertAlmostEqual(amplitude(pcm[3 * RATE // 2 : 7 * RATE // 4, 0], 440), 0.1, delta=0.005)
            result = self.run_dir / f"{name}-copy.mp4"
            self.a.audio_path = None
            audio.mux(self.a, info, self.clock, self.run_dir, self.video, result)
            self.assertAlmostEqual(
                float(F(probe(result)["audioOffset"])), float(max(0, F(info["audioOffset"]))), delta=0.001
            )
            self.a.audio_path = self.bed

    def test_synthesized_cues_mix_on_time_with_headroom(self) -> None:
        self.a.audio_path = self.run_dir / "sfx.wav"
        sfx.write(self.a.audio_path, *sfx.render([sfx.cue("impact:0.2")], 1, RATE), RATE)
        self.a.audio_start, self.a.audio_trim, self.a.audio_volume = F(1, 2), F(0), 1
        result = audio.mux(self.a, self.silent, self.clock, self.run_dir, self.video, self.candidate)
        self.assertEqual(result["mode"], "mix")
        self.assertLessEqual(result["peak"], -1)
        track = probe(self.candidate)["audio"]
        decoded = audio._decode(self.candidate, track, RATE, 1, 0, 2 * RATE)
        onset = np.flatnonzero(abs(decoded[:, 0]) > 0.01)[0]
        self.assertLess(abs(onset - 0.7 * RATE), RATE / 30)

    def test_clipping_is_not_normalized(self) -> None:
        self.a.audio_path = self.run_dir / "loud.wav"
        tone(self.a.audio_path, 440, RATE, 0.99)
        self.a.audio_volume = 1
        self.a.audio_trim = F(0)
        with self.assertRaisesRegex(ValueError, "reduce --audio-volume"):
            audio.mux(self.a, self.info, self.clock, self.run_dir, self.video, self.candidate)
        self.assertGreater(json.loads((self.run_dir / "audio.json").read_text())["peak"], -1)
