#!/usr/bin/env python3
"""Audit video and audio files for the food-video-creator skill.

Extracts stream metadata via ffprobe, detects silence/speech segments via
ffmpeg silencedetect, and renders 4x3 contact sheet PNGs for visual inspection.
Uses Python 3 standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}
AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg"}

SILENCE_START_RE = re.compile(r"silence_start:\s*([0-9.+-eE]+)")
SILENCE_END_RE = re.compile(
    r"silence_end:\s*([0-9.+-eE]+)\s*\|\s*silence_duration:\s*([0-9.+-eE]+)"
)


def parse_fps(raw: str | None) -> float | None:
    """Safely parse an ffprobe rational frame-rate string like '30000/1001'."""
    if not raw or raw in {"0/0", "N/A"}:
        return None
    if "/" in raw:
        num_s, den_s = raw.split("/", 1)
        try:
            num = float(num_s)
            den = float(den_s)
            if den == 0:
                return None
            return round(num / den, 3)
        except ValueError:
            return None
    try:
        val = float(raw)
        return round(val, 3) if val > 0 else None
    except ValueError:
        return None


def ffmpeg_has_filter(name: str) -> bool:
    """Return True if the installed ffmpeg supports the named filter."""
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-filters"],
        capture_output=True,
        text=True,
        check=False,
    )
    pattern = re.compile(rf"\s{re.escape(name)}\s")
    return bool(pattern.search(proc.stdout))


def discover_files(inputs: list[str]) -> list[Path]:
    """Recursively collect supported media files from files or directories."""
    found: list[Path] = []
    seen: set[Path] = set()
    for raw in inputs:
        p = Path(raw).expanduser().resolve()
        if not p.exists():
            print(f"[warn] Path not found, skipping: {raw}", file=sys.stderr)
            continue
        candidates = [p] if p.is_file() else sorted(p.rglob("*"))
        for item in candidates:
            if not item.is_file():
                continue
            ext = item.suffix.lower()
            if ext in VIDEO_EXTS or ext in AUDIO_EXTS:
                if item not in seen:
                    seen.add(item)
                    found.append(item)
    return found


def run_ffprobe(path: Path) -> dict[str, Any]:
    """Run ffprobe and normalize key stream fields."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {proc.stderr.strip()}")
    data = json.loads(proc.stdout or "{}")
    fmt = data.get("format", {})
    streams = data.get("streams", [])

    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duration_raw = fmt.get("duration") or (v_stream or {}).get("duration") or (a_stream or {}).get("duration")
    duration = round(float(duration_raw), 3) if duration_raw else 0.0

    info: dict[str, Any] = {
        "path": str(path),
        "filename": path.name,
        "kind": "video" if (v_stream and path.suffix.lower() in VIDEO_EXTS) else "audio",
        "duration": duration,
        "size_bytes": int(fmt.get("size", path.stat().st_size)),
        "has_video": v_stream is not None,
        "has_audio": a_stream is not None,
    }

    if v_stream:
        fps = parse_fps(v_stream.get("avg_frame_rate")) or parse_fps(v_stream.get("r_frame_rate"))
        info.update(
            {
                "width": v_stream.get("width"),
                "height": v_stream.get("height"),
                "fps": fps,
                "video_codec": v_stream.get("codec_name"),
            }
        )

    if a_stream:
        sr = a_stream.get("sample_rate")
        info.update(
            {
                "audio_codec": a_stream.get("codec_name"),
                "sample_rate": int(sr) if sr else None,
                "channels": a_stream.get("channels"),
            }
        )

    return info


def detect_speech_segments(
    path: Path, duration: float, silence_db: float, silence_dur: float
) -> tuple[list[dict[str, float]], list[dict[str, float]]]:
    """Run ffmpeg silencedetect and return (silences, complementary speech_segments)."""
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-nostats",
        "-i",
        str(path),
        "-vn",
        "-af",
        f"silencedetect=noise={silence_db}dB:d={silence_dur}",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    stderr = proc.stderr or ""

    silences: list[dict[str, float]] = []
    pending_start: float | None = None

    for line in stderr.splitlines():
        m_start = SILENCE_START_RE.search(line)
        if m_start:
            pending_start = float(m_start.group(1))
            continue
        m_end = SILENCE_END_RE.search(line)
        if m_end:
            end_t = float(m_end.group(1))
            dur_t = float(m_end.group(2))
            start_t = pending_start if pending_start is not None else max(0.0, end_t - dur_t)
            silences.append(
                {
                    "start": round(start_t, 3),
                    "end": round(end_t, 3),
                    "duration": round(end_t - start_t, 3),
                }
            )
            pending_start = None

    if pending_start is not None and duration > pending_start:
        silences.append(
            {
                "start": round(pending_start, 3),
                "end": round(duration, 3),
                "duration": round(duration - pending_start, 3),
            }
        )

    speech: list[dict[str, float]] = []
    cursor = 0.0
    for s in silences:
        if s["start"] > cursor + 0.05:
            speech.append(
                {
                    "start": round(cursor, 3),
                    "end": round(s["start"], 3),
                    "duration": round(s["start"] - cursor, 3),
                }
            )
        cursor = max(cursor, s["end"])

    if duration > cursor + 0.05:
        speech.append(
            {
                "start": round(cursor, 3),
                "end": round(duration, 3),
                "duration": round(duration - cursor, 3),
            }
        )

    return silences, speech


def make_contact_sheet(
    path: Path,
    duration: float,
    out_dir: Path,
    has_drawtext: bool,
) -> tuple[Path | None, list[float]]:
    """Render a 4x3 contact sheet PNG for a video file and return (sheet_path, timestamps)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", path.stem)
    out_path = out_dir / f"{safe_stem}_sheet.png"

    if duration <= 0.05:
        vf = "scale=360:-2"
        timestamps = [0.0]
    else:
        count = 12
        sample_fps = max(0.05, count / duration)
        step = duration / count
        timestamps = [round(min(duration, i * step), 2) for i in range(count)]
        vf_parts = [f"fps={sample_fps:.6f}", "scale=360:-2"]
        if has_drawtext:
            vf_parts.append(
                "drawtext=text='%{pts\\:hms}':x=8:y=8:fontsize=16:fontcolor=white:box=1:boxcolor=black@0.65"
            )
        vf_parts.append("tile=4x3:padding=6:color=0x1F1A17")
        vf = ",".join(vf_parts)

    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(path),
        "-vf",
        vf,
        "-frames:v",
        "1",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not out_path.exists():
        # Fallback for ultra-short clips where fps sampling yields <1 frame
        fallback_cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(path),
            "-vf",
            "scale=360:-2,tile=4x3:padding=6:color=0x1F1A17",
            "-frames:v",
            "1",
            str(out_path),
        ]
        fb_proc = subprocess.run(fallback_cmd, capture_output=True, text=True, check=False)
        if fb_proc.returncode != 0 or not out_path.exists():
            print(f"[warn] Could not create contact sheet for {path}: {proc.stderr.strip()}", file=sys.stderr)
            return None, []

    return out_path, timestamps


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit food video/audio media assets.")
    parser.add_argument("--input", nargs="+", required=True, help="Files or directories to scan.")
    parser.add_argument("--out", required=True, help="Output manifest JSON path.")
    parser.add_argument("--sheets-dir", default=None, help="Directory for 4x3 video contact sheets.")
    parser.add_argument("--silence-db", type=float, default=-35.0, help="Silence threshold in dB (default -35).")
    parser.add_argument("--silence-dur", type=float, default=0.4, help="Min silence duration in sec (default 0.4).")
    parser.add_argument(
        "--detect-video-speech",
        action="store_true",
        help="Also run silencedetect on video files that have audio streams.",
    )
    args = parser.parse_args()

    files = discover_files(args.input)
    if not files:
        print("[error] No supported video or audio files found.", file=sys.stderr)
        return 1

    sheets_dir = Path(args.sheets_dir).expanduser().resolve() if args.sheets_dir else None
    has_drawtext = ffmpeg_has_filter("drawtext") if sheets_dir else False

    entries: list[dict[str, Any]] = []
    for fpath in files:
        info = run_ffprobe(fpath)

        should_detect = info["has_audio"] and (
            info["kind"] == "audio" or args.detect_video_speech
        )
        if should_detect and info["duration"] > 0:
            silences, speech = detect_speech_segments(
                fpath, info["duration"], args.silence_db, args.silence_dur
            )
            info["silences"] = silences
            info["speech_segments"] = speech

        if sheets_dir and info["kind"] == "video":
            sheet_path, timestamps = make_contact_sheet(
                fpath, info["duration"], sheets_dir, has_drawtext
            )
            if sheet_path:
                info["contact_sheet"] = str(sheet_path)
                info["frame_timestamps"] = timestamps

        entries.append(info)

    out_path = Path(args.out).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    manifest = {
        "count": len(entries),
        "silence_db": args.silence_db,
        "silence_dur": args.silence_dur,
        "media": entries,
    }
    out_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    print(f"Probed {len(entries)} media file(s) -> {out_path}")
    for item in entries:
        dims = f"{item.get('width')}x{item.get('height')}@{item.get('fps')}fps" if item.get("has_video") else "audio-only"
        speech_cnt = len(item.get("speech_segments", []))
        print(f"  - {item['filename']} [{item['kind']}] {item['duration']:.2f}s | {dims} | speech_segments={speech_cnt}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
