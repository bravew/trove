"""Measure the delivered file; flag issues without claiming visual review."""
from __future__ import annotations

import json
import math
import re
import subprocess
from pathlib import Path

from .config import ConfigError, Project
from .media import decode_args, need, pick_hwaccel, probe
from .mix import audio_settings, loudness
from .probe import contact_sheet, frame_times, image_from_bgr, open_source
from .timeline import Segment, total


def _details(video: Path, hwaccel: str) -> dict:
    # Do not trust nb_frames alone: count decodable output frames and check decode errors.
    hw = pick_hwaccel(hwaccel)
    ffmpeg = need("ffmpeg")
    need("ffprobe")
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-v", "info", "-xerror"]
    args = ["-i", str(video), "-map", "0:v:0", "-an", "-progress", "pipe:1", "-nostats", "-f", "null", "-"]
    run = subprocess.run([*cmd, *decode_args(hw), *args], capture_output=True, text=True)
    used = hw or "software"
    if run.returncode and hw and hwaccel == "auto":
        run = subprocess.run([*cmd, *args], capture_output=True, text=True)
        used = "software"
    counts = re.findall(r"^frame=(\d+)$", run.stdout, flags=re.M)
    raw = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(video)],
                         capture_output=True, text=True)
    if raw.returncode:
        raise ConfigError(f"QA cannot read video streams: {raw.stderr.strip()}")
    return {"decode_ok": run.returncode == 0 and bool(counts), "decoded_frames": int(counts[-1]) if counts else 0,
            "decode": used, "decode_error": run.stderr.strip()[-700:] if run.returncode else None,
            "streams": json.loads(raw.stdout)["streams"]}


def _silence(video: Path, duration: float, noise: float, minimum: float) -> list[dict]:
    cmd = [need("ffmpeg"), "-nostdin", "-hide_banner", "-v", "info", "-i", str(video), "-vn", "-map", "0:a:0",
           "-af", f"silencedetect=n={noise:g}dB:d={minimum:g}", "-f", "null", "-"]
    run = subprocess.run(cmd, capture_output=True, text=True)
    if run.returncode:
        raise ConfigError(f"could not measure silence: {run.stderr[-550:]}")
    gaps, start = [], None
    for tag, value in re.findall(r"silence_(start|end):\s*([-+0-9.eE]+)", run.stderr):
        if tag == "start":
            start = max(0.0, float(value))
        elif start is not None:
            end = min(duration, float(value))
            gaps.append({"start": round(start, 3), "end": round(end, 3), "duration": round(end - start, 3)})
            start = None
    if start is not None:
        gaps.append({"start": round(start, 3), "end": round(duration, 3), "duration": round(duration - start, 3)})
    return gaps


def _number(value: str | float | None) -> float | None:
    if value in (None, "N/A"):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def verify(proj: Project, segs: list[Segment], video: Path | None = None, *,
           size: tuple[int, int] | None = None, fps: float | None = None, hwaccel: str = "auto",
           samples: int = 12, min_silence: float = 1.25, noise: float = -48.0,
           sheet_segments: list[Segment] | None = None) -> dict:
    if not math.isfinite(min_silence) or min_silence <= 0 or not math.isfinite(noise) or noise >= 0:
        raise ConfigError("QA needs a positive silence duration and negative dB threshold")
    path = video or proj.path("build", "final.mp4")
    info = probe(str(path))
    details = _details(path, hwaccel)
    checks, warnings = [], []

    def check(name: str, passed: bool, actual, expected) -> None:
        checks.append({"name": name, "pass": passed, "actual": actual, "expected": expected})

    v = next(s for s in details["streams"] if s["codec_type"] == "video")
    a = next((s for s in details["streams"] if s["codec_type"] == "audio"), None)
    expected_fps = info.fps if fps is None else float(fps)
    if not math.isfinite(expected_fps) or not 1 <= expected_fps <= 120:
        raise ConfigError("expected QA fps must be between 1 and 120")
    frame_target = max(1, math.ceil(total(segs) * expected_fps - 1e-8))
    duration_target = frame_target / expected_fps
    check("decode", details["decode_ok"], details["decode_error"] or details["decode"], True)
    check("dimensions", (info.width, info.height) == size if size else info.width * 9 == info.height * 16,
          [info.width, info.height], list(size) if size else "16:9")
    check("fps", abs(info.fps - expected_fps) <= 0.002, info.fps, expected_fps)
    check("frame_count", details["decoded_frames"] == frame_target, details["decoded_frames"], frame_target)
    check("duration", abs(info.duration - duration_target) <= max(0.012, 0.5 / expected_fps), info.duration, duration_target)
    check("audio_stream", a is not None, a.get("codec_name") if a else None, "present")
    audio = None
    if a:
        cfg = audio_settings(proj)
        levels = loudness(need("ffmpeg"), path, cfg["target_lufs"], cfg["true_peak"])
        lufs, peak = _number(levels["input_i"]), _number(levels["input_tp"])
        audio_duration = _number(a.get("duration"))
        if audio_duration is not None:
            check("audio_duration", abs(audio_duration - info.duration) <= max(0.05, 1 / info.fps), audio_duration, info.duration)
        if lufs is None:
            if any(s.clips for s in segs):
                check("integrated_loudness", False, None, cfg["target_lufs"])
            else:
                warnings.append("No measurable integrated loudness; an unvoiced or very short program can be intentionally silent.")
        else:
            check("integrated_loudness", abs(lufs - cfg["target_lufs"]) <= 2, lufs, cfg["target_lufs"])
        if peak is not None:
            check("true_peak", peak <= min(0, cfg["true_peak"] + 0.5), peak, f"≤ {cfg['true_peak']} dBTP (0.5 dB AAC tolerance)")
        gaps = _silence(path, info.duration, noise, min_silence)
        for gap in gaps:
            gap["segments"] = [s.id for s in segs if s.start < gap["end"] and s.start + s.dur > gap["start"]]
            gap["overlaps_voice"] = any(s.start + clip.at < gap["end"] and s.start + clip.end > gap["start"]
                                         for s in segs for clip in s.clips)
        if gaps:
            warnings.append("Review detected silence by ear; holds and unvoiced graphics may be intentional.")
        if any(gap["overlaps_voice"] for gap in gaps):
            warnings.append("One or more silence gaps intersect scheduled narration; listen before delivery.")
        audio = {"codec": a.get("codec_name"), "lufs": lufs, "true_peak_dbtp": peak, "duration": audio_duration,
                 "silence_threshold_db": noise, "minimum_silence_seconds": min_silence, "silence": gaps}
    sheet = None
    if details["decode_ok"]:
        src = open_source(str(path), hwaccel)
        try:
            frame_labels = {min(info.frames - 1, max(0, round(t * info.fps))): ""
                            for t in frame_times(info, samples=samples)}
            for s in segs if sheet_segments is None else sheet_segments:
                f = min(info.frames - 1, max(0, round((s.start + s.dur * 0.56) * info.fps)))
                frame_labels[f] = s.id
            sheet = contact_sheet(((image_from_bgr(src.frame(f)), f"{f / info.fps:07.2f}s  {label}")
                                   for f, label in sorted(frame_labels.items())), proj.path("qa", "contact-sheet.jpg"))
        finally:
            src.close()
    report = {"file": str(path), "numeric_pass": all(c["pass"] for c in checks), "checks": checks,
              "video": {"width": info.width, "height": info.height, "fps": info.fps, "duration": info.duration,
                        "frame_count": details["decoded_frames"], "codec": v.get("codec_name"),
                        "encoder": v.get("tags", {}).get("encoder")},
              "audio": audio, "warnings": warnings,
              "contact_sheet": str(sheet) if sheet else None,
              "visual_review": "pending — inspect the sheet and play the contact, replay, and transition passages"}
    proj.path("qa", "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report
