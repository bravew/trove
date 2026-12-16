#!/usr/bin/env python3
"""Build a timed cloned-voice dub WAV using f5-tts-mlx (single model load).

Designed to be invoked by voice_dub.py using a shared TTS Python environment
(for example ~/.local/share/ai-media/venvs/tts/bin/python).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

import mlx.core as mx
import numpy as np
import soundfile as sf

from f5_tts_mlx.cfm import F5TTS
from f5_tts_mlx.generate import (
    FRAMES_PER_SEC,
    SAMPLE_RATE,
    TARGET_RMS,
    estimated_duration,
    split_sentences,
)
from f5_tts_mlx.utils import convert_char_to_pinyin


def probe_duration(path: Path) -> float:
    """Return audio file duration in seconds via ffprobe."""
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(json.loads(proc.stdout)["format"]["duration"])


def synthesize_cue(
    f5tts: F5TTS,
    ref_audio: mx.array,
    ref_text: str,
    text: str,
    speed: float,
    steps: int,
    seed: int | None,
) -> np.ndarray:
    """Synthesize a single cue string by sentence chunking with F5-TTS-MLX."""
    sentences = split_sentences(text)
    if not sentences:
        sentences = [text.strip()]

    chunks: list[mx.array] = []
    for sent in sentences:
        est_sec = estimated_duration(ref_audio, ref_text, sent, speed)
        dur_frames = int(est_sec * FRAMES_PER_SEC)
        pinyin_text = convert_char_to_pinyin([ref_text.strip() + " " + sent])
        wave, _ = f5tts.sample(
            mx.expand_dims(ref_audio, axis=0),
            text=pinyin_text,
            duration=dur_frames,
            steps=steps,
            method="rk4",
            speed=speed,
            cfg_strength=2.0,
            sway_sampling_coef=-1.0,
            seed=seed,
        )
        wave = wave[ref_audio.shape[0] :]
        mx.eval(wave)
        chunks.append(wave)

    full_wave = mx.concatenate(chunks, axis=0) if len(chunks) > 1 else chunks[0]
    mx.eval(full_wave)
    return np.array(full_wave)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Synthesize timed cloned voiceover WAV via f5-tts-mlx."
    )
    parser.add_argument("--cues", required=True, help="Path to narration_cues_*.json")
    parser.add_argument(
        "--ref-audio", required=True, help="Path to 24kHz mono WAV reference clip"
    )
    parser.add_argument(
        "--ref-text", required=True, help="Exact verbatim transcript of reference clip"
    )
    parser.add_argument(
        "--duration", type=float, required=True, help="Total timeline duration in seconds"
    )
    parser.add_argument("--out", required=True, help="Output 48kHz stereo WAV path")
    parser.add_argument(
        "--model", default="lucasnewman/f5-tts-mlx", help="HF model ID or local path"
    )
    parser.add_argument(
        "--speed", type=float, default=1.0, help="Base generation speed (default 1.0)"
    )
    parser.add_argument(
        "--steps", type=int, default=8, help="ODE sampling steps (default 8)"
    )
    parser.add_argument(
        "--seed", type=int, default=42, help="Base random seed (default 42)"
    )
    parser.add_argument(
        "--max-fit-speed",
        type=float,
        default=1.28,
        help="Maximum atempo factor if a cue exceeds maxDurationSec (default 1.28)",
    )
    args = parser.parse_args()

    cues = json.loads(Path(args.cues).read_text(encoding="utf-8"))
    ref_path = Path(args.ref_audio).expanduser().resolve()
    out_path = Path(args.out).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    ref_np, sr = sf.read(str(ref_path))
    if sr != SAMPLE_RATE:
        raise ValueError(f"Reference audio must be {SAMPLE_RATE} Hz, got {sr} Hz")
    ref_mx = mx.array(ref_np)
    rms = mx.sqrt(mx.mean(mx.square(ref_mx)))
    if rms < TARGET_RMS:
        ref_mx = ref_mx * TARGET_RMS / rms

    print(f"Loading F5-TTS-MLX ({args.model})...")
    f5tts = F5TTS.from_pretrained(args.model)

    with tempfile.TemporaryDirectory(prefix="cloned_dub_") as tmp:
        tmp_dir = Path(tmp)
        inputs: list[str] = [
            "-f",
            "lavfi",
            "-t",
            f"{args.duration:.3f}",
            "-i",
            "anullsrc=r=48000:cl=stereo",
        ]
        filter_parts: list[str] = []
        mix_labels: list[str] = ["[0:a]"]

        for idx, cue in enumerate(cues, start=1):
            raw_wav = tmp_dir / f"cue_{idx:02d}_raw.wav"
            clean_wav = tmp_dir / f"cue_{idx:02d}_clean.wav"

            wave_np = synthesize_cue(
                f5tts=f5tts,
                ref_audio=ref_mx,
                ref_text=args.ref_text,
                text=cue["text"],
                speed=args.speed,
                steps=args.steps,
                seed=(args.seed + idx) if args.seed is not None else None,
            )
            sf.write(str(raw_wav), wave_np, SAMPLE_RATE)

            # Trim dead leading/trailing silence and convert to 48kHz stereo
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(raw_wav),
                    "-af",
                    "silenceremove=start_periods=1:start_threshold=-45dB:detection=peak,"
                    "areverse,"
                    "silenceremove=start_periods=1:start_threshold=-45dB:detection=peak,"
                    "areverse",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    str(clean_wav),
                ],
                check=True,
            )

            dur = probe_duration(clean_wav)
            max_dur = float(cue.get("maxDurationSec", 0) or 0)
            filters = ["aformat=sample_rates=48000:channel_layouts=stereo"]
            if max_dur > 0 and dur > max_dur:
                fit_speed = min(args.max_fit_speed, dur / max_dur)
                filters.append(f"atempo={fit_speed:.4f}")
                print(
                    f"  [fit] {cue['id']}: {dur:.2f}s -> {dur / fit_speed:.2f}s "
                    f"(max {max_dur:.2f}s) @ {cue['startSec']:.2f}s"
                )
            else:
                print(
                    f"  [ok]  {cue['id']}: {dur:.2f}s <= {max_dur:.2f}s @ {cue['startSec']:.2f}s"
                )

            delay_ms = max(0, int(round(float(cue["startSec"]) * 1000)))
            filters.append(f"adelay={delay_ms}|{delay_ms}")
            label = f"[c{idx}]"
            filter_parts.append(f"[{idx}:a]{','.join(filters)}{label}")
            mix_labels.append(label)
            inputs.extend(["-i", str(clean_wav)])

        filter_parts.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:normalize=0[out_a]"
        )

        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                *inputs,
                "-filter_complex",
                ";".join(filter_parts),
                "-map",
                "[out_a]",
                "-t",
                f"{args.duration:.3f}",
                "-c:a",
                "pcm_s16le",
                str(out_path),
            ],
            check=True,
        )

    print(f"Built cloned dub -> {out_path} ({args.duration:.2f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
