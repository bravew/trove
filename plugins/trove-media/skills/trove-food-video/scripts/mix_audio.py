#!/usr/bin/env python3
"""Mix user dub, preserved kitchen ASMR/foley, and sidechain-ducked BGM.

Normalizes the final master bus to -14 LUFS (YouTube standard) using FFmpeg.
Uses Python 3 standard library only.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path


def probe_duration(path: Path) -> float:
    """Return media duration in seconds via ffprobe."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {proc.stderr.strip()}")
    data = json.loads(proc.stdout or "{}")
    dur = float(data.get("format", {}).get("duration", 0.0) or 0.0)
    if dur <= 0:
        raise RuntimeError(f"Invalid or zero duration for {path}")
    return dur


def parse_ranges(spec: str | None) -> list[tuple[float, float]]:
    """Parse '12.5-14.0,45.0-47.2' into [(12.5, 14.0), ...]."""
    if not spec:
        return []
    ranges: list[tuple[float, float]] = []
    for token in spec.split(","):
        token = token.strip()
        if not token:
            continue
        if "-" not in token:
            raise ValueError(f"Invalid time range '{token}', expected START-END")
        s_str, e_str = token.split("-", 1)
        start, end = float(s_str), float(e_str)
        if end <= start:
            raise ValueError(f"Range end must be greater than start: '{token}'")
        ranges.append((start, end))
    return ranges


def parse_boosts(spec: str | None) -> list[tuple[float, float, float]]:
    """Parse '12.5-14.0:6,45.0-47.2:4' into [(12.5, 14.0, 6.0), ...]."""
    if not spec:
        return []
    boosts: list[tuple[float, float, float]] = []
    for token in spec.split(","):
        token = token.strip()
        if not token:
            continue
        if ":" not in token or "-" not in token:
            raise ValueError(f"Invalid boost spec '{token}', expected START-END:DB")
        range_part, db_part = token.rsplit(":", 1)
        s_str, e_str = range_part.split("-", 1)
        start, end, db_val = float(s_str), float(e_str), float(db_part)
        if end <= start:
            raise ValueError(f"Boost range end must be greater than start: '{token}'")
        boosts.append((start, end, db_val))
    return boosts


def codec_args_for_output(out_path: Path) -> list[str]:
    """Select clean audio encoder flags based on output file extension."""
    ext = out_path.suffix.lower()
    if ext == ".wav":
        return ["-c:a", "pcm_s16le"]
    if ext == ".mp3":
        return ["-c:a", "libmp3lame", "-b:a", "192k"]
    return ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]


def main() -> int:
    parser = argparse.ArgumentParser(description="Mix dub, kitchen foley, and ducked BGM.")
    parser.add_argument("--dub", required=True, help="Path to user voiceover/dub audio.")
    parser.add_argument("--out", required=True, help="Output mixed audio path (.m4a, .wav, .mp3).")
    parser.add_argument("--foley", default=None, help="Optional kitchen ASMR/foley audio path.")
    parser.add_argument("--bgm", default=None, help="Optional background music audio path.")
    parser.add_argument("--foley-gain", type=float, default=-14.0, help="Base foley gain in dB (default -14).")
    parser.add_argument("--bgm-gain", type=float, default=-7.5, help="Base BGM gain in dB (default -7.5).")
    parser.add_argument("--duck-threshold", type=float, default=0.05, help="Sidechain threshold (default 0.05).")
    parser.add_argument("--duck-ratio", type=float, default=2.6, help="Sidechain ratio (default 2.6).")
    parser.add_argument("--music-drops", default=None, help="Comma-separated START-END windows to mute BGM.")
    parser.add_argument("--foley-boosts", default=None, help="Comma-separated START-END:DB boosts for foley.")
    parser.add_argument("--target-lufs", type=float, default=-14.0, help="Loudnorm target LUFS (default -14).")
    parser.add_argument("--duration", type=float, default=None, help="Target master duration in seconds.")
    parser.add_argument("--dub-offset", type=float, default=0.0, help="Delay dub start in seconds (default 0).")
    args = parser.parse_args()

    dub_path = Path(args.dub).expanduser().resolve()
    if not dub_path.exists():
        print(f"[error] Dub file not found: {dub_path}", file=sys.stderr)
        return 1

    foley_path = Path(args.foley).expanduser().resolve() if args.foley else None
    if foley_path and not foley_path.exists():
        print(f"[error] Foley file not found: {foley_path}", file=sys.stderr)
        return 1

    bgm_path = Path(args.bgm).expanduser().resolve() if args.bgm else None
    if bgm_path and not bgm_path.exists():
        print(f"[error] BGM file not found: {bgm_path}", file=sys.stderr)
        return 1

    music_drops = parse_ranges(args.music_drops)
    foley_boosts = parse_boosts(args.foley_boosts)

    dub_dur = probe_duration(dub_path)
    master_dur = args.duration if args.duration is not None else (dub_dur + max(0.0, args.dub_offset))

    inputs: list[str] = ["-i", str(dub_path)]
    next_idx = 1
    foley_idx = None
    bgm_idx = None

    if foley_path:
        inputs.extend(["-i", str(foley_path)])
        foley_idx = next_idx
        next_idx += 1

    if bgm_path:
        inputs.extend(["-stream_loop", "-1", "-i", str(bgm_path)])
        bgm_idx = next_idx
        next_idx += 1

    filter_parts: list[str] = []

    # 1. Dub branch
    dub_steps = ["aformat=sample_rates=48000:channel_layouts=stereo"]
    if args.dub_offset > 0:
        delay_ms = int(round(args.dub_offset * 1000))
        dub_steps.append(f"adelay={delay_ms}|{delay_ms}")
    dub_steps.extend(
        [
            "apad",
            f"atrim=0:{master_dur:.3f}",
            "highpass=f=80",
            "afftdn=nf=-25",
            "acompressor=threshold=-18dB:ratio=3:attack=10:release=120:makeup=2",
        ]
    )
    if bgm_idx is not None:
        filter_parts.append(f"[0:a]{','.join(dub_steps)},asplit=2[dub_mix][dub_key]")
    else:
        filter_parts.append(f"[0:a]{','.join(dub_steps)}[dub_mix]")

    mix_labels = ["[dub_mix]"]

    # 2. Foley branch (preserved kitchen ASMR)
    if foley_idx is not None:
        foley_steps = [
            "aformat=sample_rates=48000:channel_layouts=stereo",
            "apad",
            f"atrim=0:{master_dur:.3f}",
            "highpass=f=150",
            f"volume={args.foley_gain:.2f}dB",
        ]
        if foley_boosts:
            expr = "1"
            for start, end, db_val in reversed(foley_boosts):
                linear_mul = math.pow(10.0, db_val / 20.0)
                expr = f"if(between(t,{start:.3f},{end:.3f}),{linear_mul:.4f},{expr})"
            foley_steps.append(f"volume='{expr}':eval=frame")
        filter_parts.append(f"[{foley_idx}:a]{','.join(foley_steps)}[foley_out]")
        mix_labels.append("[foley_out]")

    # 3. BGM branch (looped, faded, intentional drops, sidechain ducked by dub)
    if bgm_idx is not None:
        fade_out_dur = min(1.2, max(0.2, master_dur * 0.15))
        fade_out_start = max(0.0, master_dur - fade_out_dur)
        fade_in_dur = min(0.6, max(0.1, master_dur * 0.1))
        bgm_steps = [
            "aformat=sample_rates=48000:channel_layouts=stereo",
            f"atrim=0:{master_dur:.3f}",
            f"afade=t=in:st=0:d={fade_in_dur:.3f}",
            f"afade=t=out:st={fade_out_start:.3f}:d={fade_out_dur:.3f}",
            f"volume={args.bgm_gain:.2f}dB",
        ]
        if music_drops:
            drop_cond = "+".join(f"between(t,{s:.3f},{e:.3f})" for s, e in music_drops)
            bgm_steps.append(f"volume='if({drop_cond},0.0,1.0)':eval=frame")
        filter_parts.append(f"[{bgm_idx}:a]{','.join(bgm_steps)}[bgm_pre]")
        filter_parts.append(
            f"[bgm_pre][dub_key]sidechaincompress=threshold={args.duck_threshold}:ratio={args.duck_ratio}:attack=25:release=350:makeup=1[bgm_out]"
        )
        mix_labels.append("[bgm_out]")

    # 4. Master mix + EBU R128 loudness normalization
    if len(mix_labels) > 1:
        filter_parts.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:normalize=0,"
            f"loudnorm=I={args.target_lufs:.1f}:TP=-1.0:LRA=11[out_a]"
        )
    else:
        filter_parts.append(
            f"[dub_mix]loudnorm=I={args.target_lufs:.1f}:TP=-1.0:LRA=11[out_a]"
        )

    out_path = Path(args.out).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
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
        "-ar",
        "48000",
        "-ac",
        "2",
        *codec_args_for_output(out_path),
        str(out_path),
    ]

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        print(f"[error] ffmpeg mix failed:\n{proc.stderr}", file=sys.stderr)
        return 1

    print(
        f"Mixed master audio -> {out_path} "
        f"(duration={master_dur:.2f}s, target={args.target_lufs:.1f} LUFS, "
        f"foley={'yes' if foley_idx is not None else 'no'}, bgm={'yes' if bgm_idx is not None else 'no'})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
