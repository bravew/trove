#!/usr/bin/env python3
"""Animate a still food photograph into smooth Ken Burns B-roll MP4.

Pre-scales to 2x target resolution before zoompan to prevent jitter and
explicitly sets zoompan output fps and dimensions.
Uses Python 3 standard library only.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from delivery_policy import PROFILES, estimate_mb
from video_encoder import video_args

ASPECT_DIMENSIONS = {
    "16:9": (1920, 1080),
    "9:16": (1080, 1920),
}


def build_zoompan_expr(motion: str, frames: int, fps: int, width: int, height: int) -> str:
    """Return an FFmpeg zoompan filter string for the requested motion."""
    denom = max(1, frames - 1)
    if motion == "zoom-in":
        z_expr = f"1+0.12*(on/{denom})"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif motion == "zoom-out":
        z_expr = f"1.12-0.12*(on/{denom})"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif motion == "pan-left":
        z_expr = "1.10"
        x_expr = f"(iw-iw/zoom)*(1-on/{denom})"
        y_expr = "ih/2-(ih/zoom/2)"
    elif motion == "pan-right":
        z_expr = "1.10"
        x_expr = f"(iw-iw/zoom)*(on/{denom})"
        y_expr = "ih/2-(ih/zoom/2)"
    else:
        raise ValueError(f"Unsupported motion: {motion}")

    return f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={frames}:fps={fps}:s={width}x{height}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Render smooth Ken Burns B-roll MP4 from an image.")
    parser.add_argument("--profile", choices=PROFILES, help="Opt into finished delivery; default is an editing intermediate")
    parser.add_argument("--codec", choices=("hevc", "h264"))
    parser.add_argument("--image", required=True, help="Source image path (.png, .jpg, .webp).")
    parser.add_argument("--out", required=True, help="Output MP4 path.")
    parser.add_argument("--duration", type=float, default=4.0, help="Clip duration in seconds (default 4.0).")
    parser.add_argument("--fps", type=int, default=30, help="Output frame rate (default 30).")
    parser.add_argument("--aspect", choices=["16:9", "9:16"], default="16:9", help="Target aspect ratio.")
    parser.add_argument(
        "--motion",
        choices=["zoom-in", "zoom-out", "pan-left", "pan-right"],
        default="zoom-in",
        help="Camera motion direction.",
    )
    parser.add_argument(
        "--warmth",
        type=float,
        default=0.04,
        help="Editorial warmth grading strength 0..0.15 (default 0.04, 0 disables).",
    )
    args = parser.parse_args()

    img_path = Path(args.image).expanduser().resolve()
    if not img_path.exists():
        print(f"[error] Image not found: {img_path}", file=sys.stderr)
        return 1

    width, height = ASPECT_DIMENSIONS[args.aspect]
    frames = max(1, int(round(args.duration * args.fps)))

    vf_parts = [
        f"scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase",
        f"crop={width * 2}:{height * 2}",
        "setsar=1",
        build_zoompan_expr(args.motion, frames, args.fps, width, height),
    ]

    if args.warmth > 0:
        w = max(0.0, min(0.15, args.warmth))
        vf_parts.append("eq=saturation=1.06:contrast=1.03")
        vf_parts.append(f"colorbalance=rs={w:.3f}:gs={w * 0.35:.3f}:bs={-w * 0.8:.3f}")

    out_path = Path(args.out).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # The default asset goes back into an editor, not directly to viewers.
    codec = args.codec or ("hevc" if args.profile else "h264")
    encoding, mbps = video_args((width, height), args.fps, args.profile or "high", codec)
    print(f"{encoding[1]}: {mbps} Mb/s, about {estimate_mb(args.duration, mbps, 0)} MB")
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(img_path),
        "-vf",
        ",".join(vf_parts),
        "-t",
        f"{args.duration:.3f}",
        "-r",
        str(args.fps),
        *encoding,
        "-movflags",
        "+faststart",
        str(out_path),
    ]

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        print(f"[error] ffmpeg render failed:\n{proc.stderr}", file=sys.stderr)
        return 1

    print(f"Rendered Ken Burns clip -> {out_path} ({width}x{height}@{args.fps}fps, {args.duration:.2f}s, {args.motion})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
