"""Shared pytest fixtures for VoiceDub."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

# The package ships inside the skill bundle; import it from there so the suite
# runs from any working directory without installing it.
SCRIPTS = Path(__file__).resolve().parents[3] / "skills" / "media" / "trove-voice-dub" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from voicedub.audio_utils import run_ffmpeg, write_wav  # noqa: E402


@pytest.fixture
def two_speaker_mp4(tmp_path: Path) -> Path:
    """Synthesize a deterministic 8-second 720p MP4 with 2 distinct speech bursts + quiet BGM."""
    sr = 48000
    dur_sec = 8.0
    n_samples = int(dur_sec * sr)
    samples: list[float] = []

    for i in range(n_samples):
        t = i / float(sr)
        # Quiet ambient BGM chord throughout
        bgm = 0.03 * math.sin(2.0 * math.pi * 220.0 * t) + 0.02 * math.sin(2.0 * math.pi * 277.18 * t)
        speech = 0.0
        # Speaker 0: 0.5s .. 2.8s (lower pitch ~135 Hz)
        if 0.5 <= t <= 2.8:
            speech = 0.35 * (
                0.7 * math.sin(2.0 * math.pi * 135.0 * t)
                + 0.3 * math.sin(2.0 * math.pi * 270.0 * t)
            )
        # Speaker 1: 3.6s .. 6.4s (higher pitch ~235 Hz + brighter harmonic)
        elif 3.6 <= t <= 6.4:
            speech = 0.35 * (
                0.55 * math.sin(2.0 * math.pi * 235.0 * t)
                + 0.45 * math.sin(2.0 * math.pi * 705.0 * t)
            )
        samples.append(max(-1.0, min(1.0, bgm + speech)))

    wav_path = tmp_path / "fixture_src.wav"
    write_wav(wav_path, samples, sample_rate=sr, channels=2)

    mp4_path = tmp_path / "fixture_2spk.mp4"
    run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size=1280x720:rate=30:duration={dur_sec}",
            "-i",
            str(wav_path),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            str(mp4_path),
        ]
    )
    return mp4_path
