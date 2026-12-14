#!/usr/bin/env python3
"""Build a timed native-English cloned-voice dub WAV using Chatterbox Turbo (mlx-audio).

Designed to be invoked by voice_dub.py using a shared Chatterbox Python environment
(for example ~/.local/share/ai-media/venvs/chatterbox/bin/python).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

DEFAULT_MODEL = "mlx-community/chatterbox-turbo-fp16"


def probe_duration(path: Path) -> float:
    """Return audio duration in seconds via ffprobe."""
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


def synthesize_text(model, ref_path: Path, text: str) -> tuple[np.ndarray, int]:
    """Synthesize a single cue string using Chatterbox Turbo."""
    chunks: list[np.ndarray] = []
    sr = int(getattr(model, "sample_rate", 24000))
    for result in model.generate(text=text.strip(), ref_audio=str(ref_path)):
        res_sr = getattr(result, "sample_rate", None)
        if res_sr:
            sr = int(res_sr)
        arr = np.array(result.audio, dtype=np.float32).reshape(-1)
        if arr.size > 0:
            chunks.append(arr)

    if not chunks:
        raise RuntimeError(f"Chatterbox returned empty audio for: {text!r}")

    wave = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
    peak = float(np.max(np.abs(wave)))
    if peak > 0.99:
        wave = wave * (0.98 / peak)
    return wave, sr


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Synthesize timed cloned voiceover WAV via Chatterbox Turbo (mlx-audio)."
    )
    parser.add_argument("--cues", help="Path to narration_cues JSON")
    parser.add_argument("--ref-audio", required=True, help="Path to reference voice WAV")
    parser.add_argument("--duration", type=float, help="Total timeline duration in seconds")
    parser.add_argument("--out", required=True, help="Output WAV path")
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"HuggingFace model ID (default {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--test-text",
        help="If set, synthesize a single sentence directly to --out for auditioning",
    )
    parser.add_argument(
        "--max-fit-speed",
        type=float,
        default=1.28,
        help="Maximum atempo factor if a cue exceeds maxDurationSec (default 1.28)",
    )
    args = parser.parse_args()

    ref_path = Path(args.ref_audio).expanduser().resolve()
    out_path = Path(args.out).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    from mlx_audio.tts.utils import load_model

    print(f"Loading Chatterbox model ({args.model})...")
    model = load_model(args.model)

    if args.test_text:
        wave, sr = synthesize_text(model, ref_path, args.test_text)
        sf.write(str(out_path), wave, sr)
        print(f"Built test clip -> {out_path} ({len(wave) / sr:.2f}s @ {sr} Hz)")
        return 0

    if not args.cues or args.duration is None:
        raise ValueError("--cues and --duration are required unless --test-text is set")

    cues = json.loads(Path(args.cues).read_text(encoding="utf-8"))

    with tempfile.TemporaryDirectory(prefix="chatterbox_dub_") as tmp:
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

            wave_np, sr = synthesize_text(model, ref_path, cue["text"])
            sf.write(str(raw_wav), wave_np, sr)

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
            max_dur = float(cue.get("maxDurationSec", dur))
            filters = ["aformat=sample_rates=48000:channel_layouts=stereo"]
            if dur > max_dur and max_dur > 0:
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

    print(f"Built Chatterbox dub -> {out_path} ({args.duration:.2f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
