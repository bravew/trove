"""Measure the delivered file; flag issues without claiming visual review."""
from __future__ import annotations

import json
import math
import re
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING

import cv2
import numpy as np
from PIL import Image

from . import layout, mix, probe as probe_mod, schedule
from .config import ConfigError, Project
from .media import decode_args, need, pick_hwaccel, probe
from .mix import audio_settings, loudness
from .portrait import sample
from .probe import contact_sheet, frame_times, image_from_bgr, open_source
from .timeline import Segment, total

if TYPE_CHECKING:
    from .shorts import Short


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


# ------------------------------------------------------------------ portrait QA
AAC_FRAME = 1024


def _pcm(path: Path, channels: int, samples: int | None = None) -> np.ndarray:
    """Decode the first audio stream as float PCM.

    With `samples`, drop up to one AAC frame of trailing encoder padding. FFmpeg before 7 ignores
    the MP4 end trim, so it decodes the padding of the final frame as extra samples. A short
    stream, or one longer by a whole frame or more, is returned unchanged so the caller sees it.
    """
    run = subprocess.run([need("ffmpeg"), "-nostdin", "-v", "error", "-i", str(path),
                          "-map", "0:a:0", "-f", "f32le", "-"], capture_output=True)
    if run.returncode:
        raise ConfigError(f"QA could not decode audio of {path}: {run.stderr.decode(errors='replace').strip()[-400:]}")
    if not run.stdout:
        return np.empty((0, channels), dtype=np.float32)
    pcm = np.frombuffer(run.stdout, dtype="<f4").reshape(-1, channels)
    if samples is not None and samples <= pcm.shape[0] < samples + AAC_FRAME:
        pcm = pcm[:samples]
    return pcm


def _rms(samples: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64)))) if samples.size else 0.0


def _corr(a: np.ndarray, b: np.ndarray) -> float | None:
    if a.size < 2 or a.size != b.size or not (np.isfinite(a).all() and np.isfinite(b).all()):
        return None
    da = a.astype(np.float64) - float(a.mean())
    db = b.astype(np.float64) - float(b.mean())
    denom = float(np.linalg.norm(da) * np.linalg.norm(db))
    if not math.isfinite(denom) or denom <= 1e-12:
        return None
    r = float(np.dot(da, db) / denom)
    return r if math.isfinite(r) else None


def _align_lag(got: np.ndarray, ref: np.ndarray, windows: list[tuple[int, int]], max_lag: int = 48) -> int:
    """Small sub-millisecond shift to absorb AAC codec delay; real drift stays outside max_lag."""
    if not windows or got.shape != ref.shape or got.shape[0] <= 2 * max_lag:
        return 0
    a, b = windows[0]
    a, b = max(max_lag, a), min(got.shape[0] - max_lag, a + 48000, b)
    if b - a < 256:
        return 0
    g_mono = got.mean(axis=1, dtype=np.float64)
    r_slice = ref[a:b].mean(axis=1, dtype=np.float64)
    best_lag, best_score = 0, -math.inf
    for lag in range(-max_lag, max_lag + 1):
        score = float(np.dot(g_mono[a + lag:b + lag], r_slice))
        if score > best_score:
            best_lag, best_score = lag, score
    return best_lag


def _shift(samples: np.ndarray, lag: int) -> np.ndarray:
    if not lag:
        return samples
    out = np.zeros_like(samples)
    if lag > 0:
        out[:-lag] = samples[lag:]
    else:
        out[-lag:] = samples[:lag]
    return out


SELECT_BATCH = 48  # FFmpeg rejects one very long select expression, so long programmes decode in passes.


def _decode_frames(path: Path, indices: list[int], size: tuple[int, int], hwaccel: str) -> dict[int, np.ndarray]:
    wanted = sorted(set(indices))
    out: dict[int, np.ndarray] = {}
    for start in range(0, len(wanted), SELECT_BATCH):
        out.update(_decode_batch(path, wanted[start:start + SELECT_BATCH], size, hwaccel))
    return out


def _decode_batch(path: Path, wanted: list[int], size: tuple[int, int], hwaccel: str) -> dict[int, np.ndarray]:
    if not wanted:
        return {}
    expr = "+".join(f"eq(n,{i})" for i in wanted)
    w, h = size
    # Decode with explicit BT.709 limited-range rules so a misconverted YUV stream surfaces as colour error.
    vf = f"select='{expr}',scale=in_color_matrix=bt709:in_range=tv,format=rgb24"
    hw = pick_hwaccel(hwaccel)
    args = ["-i", str(path), "-map", "0:v:0", "-an", "-vf", vf, "-fps_mode", "passthrough", "-f", "rawvideo", "-"]
    run = subprocess.run([need("ffmpeg"), "-nostdin", "-v", "error", *decode_args(hw), *args], capture_output=True)
    if run.returncode and hw and hwaccel == "auto":
        run = subprocess.run([need("ffmpeg"), "-nostdin", "-v", "error", *args], capture_output=True)
    if run.returncode:
        raise ConfigError(f"QA could not decode sample frames: {run.stderr.decode(errors='replace').strip()[-400:]}")
    frame_bytes = w * h * 3
    if len(run.stdout) != frame_bytes * len(wanted):
        raise ConfigError(f"QA decoded {len(run.stdout) // frame_bytes} sample frames, expected {len(wanted)}")
    raw = np.frombuffer(run.stdout, dtype=np.uint8).reshape(len(wanted), h, w, 3)
    return {idx: raw[k].copy() for k, idx in enumerate(wanted)}


def _portrait_samples(short: Short) -> tuple[list[int], list[int]]:
    """Output frame indices for pixel verification and for the visual review sheet."""
    frames = short.frames
    by_seg: dict[int, list[int]] = {}
    for f in frames:
        by_seg.setdefault(f.segment.index, []).append(f.index)
    verify_ids: set[int] = set()
    sheet_ids: set[int] = set()
    for seg in short.plan.segments:
        idxs = by_seg[seg.index]
        mid = idxs[len(idxs) // 2]
        verify_ids.update((idxs[0], mid, idxs[-1]))
        sheet_ids.add(mid)
        if idxs[0] > 0:
            sheet_ids.add(idxs[0])
        # Pick motion-transition frames inside the segment so a 1-frame skew in either pane changes pixels.
        moving = [k for k in idxs[1:] if frames[k].source != frames[k - 1].source
                  or seg.spec["pane"]["view"] == "drill"]
        if moving:
            verify_ids.add(moving[len(moving) // 3])
            verify_ids.add(moving[(2 * len(moving)) // 3])
    contact_sources = {e.frame for e in short.evidence.events.values() if e.review == "confirmed"}
    seen_contacts: set[tuple[int, int]] = set()
    for f in frames:
        key = (f.segment.index, f.source)
        if f.source in contact_sources and key not in seen_contacts:
            seen_contacts.add(key)
            verify_ids.add(f.index)
            sheet_ids.add(f.index)
    return sorted(verify_ids), sorted(sheet_ids)


def _color_metrics(got: np.ndarray, ref: np.ndarray) -> dict[str, tuple[float, int]]:
    """Mean RGB error inside flat, non-edge colour regions (avoiding 4:2:0 subsampling seams)."""
    kernel = np.ones((5, 5), np.uint8)
    spread = (cv2.dilate(ref, kernel) - cv2.erode(ref, kernel)).max(axis=2)
    flat = spread < 12
    diff = np.abs(got.astype(np.float32) - ref.astype(np.float32)).mean(axis=2)
    r, g, b = ref[:, :, 0].astype(np.int16), ref[:, :, 1].astype(np.int16), ref[:, :, 2].astype(np.int16)
    sat = ref.max(axis=2).astype(np.int16) - ref.min(axis=2).astype(np.int16)
    buckets = {
        "saturated": flat & (sat >= 80),
        "red": flat & (r > g + 60) & (r > b + 60),
        "green": flat & (g > r + 60) & (g > b + 60),
        "blue": flat & (b > r + 60) & (b > g + 60),
        "range": flat & ((ref.max(axis=2) < 40) | (ref.min(axis=2) > 215)),
    }
    return {name: (float(diff[mask].mean()), int(mask.sum()))
            for name, mask in buckets.items() if int(mask.sum()) >= 25}


def verify_portrait(short: Short, video: Path | None = None, *, size: tuple[int, int] | None = None,
                    hwaccel: str = "auto", min_silence: float = 1.25, noise: float = -48.0,
                    preview: Path | None = None, audited_layout: dict | None = None) -> dict:
    """Verify a portrait coaching export: container, BT.709, pane sync, stereo audio, layout and masks."""
    if not math.isfinite(min_silence) or min_silence <= 0 or not math.isfinite(noise) or noise >= 0:
        raise ConfigError("QA needs a positive silence duration and negative dB threshold")
    from . import shorts

    proj = short.proj
    portrait = proj.portrait
    path = video or shorts.outputs(proj)[0]
    expected_size = size or probe_mod.parse_size(portrait.size, portrait=True,
                                                 horizontal=getattr(portrait, "layout", "portrait") == "horizontal")
    expected_fps = portrait.fps
    expected_frames = short.plan.timing["frames"]
    expected_samples = sample(expected_frames, expected_fps)
    duration_target = float(expected_frames / expected_fps)
    info = probe(str(path))
    details = _details(path, hwaccel)
    checks, warnings = [], []

    def check(name: str, passed: bool, actual, expected) -> None:
        checks.append({"name": name, "pass": bool(passed), "actual": actual, "expected": expected})

    v = next(s for s in details["streams"] if s["codec_type"] == "video")
    a = next((s for s in details["streams"] if s["codec_type"] == "audio"), None)
    subs = [{"codec": s.get("codec_name"), "language": (s.get("tags") or {}).get("language")}
            for s in details["streams"] if s["codec_type"] == "subtitle"]

    check("decode", details["decode_ok"], details["decode_error"] or details["decode"], True)
    check("dimensions", (info.width, info.height) == expected_size, [info.width, info.height], list(expected_size))
    check("video_codec", v.get("codec_name") == "h264" and v.get("pix_fmt") == "yuv420p",
          {"codec": v.get("codec_name"), "pix_fmt": v.get("pix_fmt")}, {"codec": "h264", "pix_fmt": "yuv420p"})
    try:
        reported_fps = Fraction(v.get("avg_frame_rate") or "0/1")
    except (ValueError, ZeroDivisionError):
        reported_fps = Fraction(0)
    check("fps", abs(info.fps - float(expected_fps)) <= 0.002 and abs(float(reported_fps - expected_fps)) <= 0.002,
          v.get("avg_frame_rate"), str(expected_fps))
    check("frame_count", details["decoded_frames"] == expected_frames, details["decoded_frames"], expected_frames)
    try:
        schedule.timestamps(path, expected_fps, expected_frames)
        ts_ok, ts_actual = True, "cfr"
    except ConfigError as exc:
        ts_ok, ts_actual = False, str(exc)
    check("timestamps", ts_ok, ts_actual, "zero-based CFR")
    check("duration", abs(info.duration - duration_target) <= max(0.012, 0.5 / float(expected_fps)),
          round(info.duration, 4), round(duration_target, 4))

    meta = {k: v.get(k) for k in ("color_range", "color_space", "color_primaries", "color_transfer")}
    expected_meta = {"color_range": "tv", "color_space": "bt709", "color_primaries": "bt709", "color_transfer": "bt709"}
    check("color_metadata", meta == expected_meta, meta, expected_meta)

    # ---- audio
    cfg = audio_settings(proj)
    audio_ok = (a is not None and a.get("codec_name") == "aac"
                and int(a.get("sample_rate") or 0) == 48000 and int(a.get("channels") or 0) == 2)
    check("audio_stream", audio_ok,
          {"codec": a.get("codec_name"), "sample_rate": int(a.get("sample_rate") or 0),
           "channels": int(a.get("channels") or 0)} if a else None,
          {"codec": "aac", "sample_rate": 48000, "channels": 2})
    audio_report: dict | None = None
    if a is not None:
        channels = max(1, int(a.get("channels") or 2))
        pcm = _pcm(path, channels, expected_samples)
        finite = bool(pcm.size and np.isfinite(pcm).all())
        check("audio_finite", finite, finite, True)
        check("audio_samples", pcm.shape == (expected_samples, 2), list(pcm.shape), [expected_samples, 2])
        levels = loudness(need("ffmpeg"), path, cfg["target_lufs"], cfg["true_peak"])
        lufs, peak = _number(levels["input_i"]), _number(levels["input_tp"])
        with tempfile.TemporaryDirectory(dir=proj.path("qa")) as tmp:
            wav = Path(tmp) / "intended.wav"
            mix.premix(proj, short.plan.segments, expected_samples / 48000, wav)
            intended = _pcm(wav, 2)
        if not portrait.narration:
            peaks = [float(np.abs(pcm[:, c]).max()) if pcm.size else math.inf for c in range(min(2, pcm.shape[1]))]
            silent_ok = finite and len(peaks) == 2 and all(math.isfinite(p) and p < 3e-4 for p in peaks)
            check("silent_audio", silent_ok, [round(p, 6) for p in peaks], "< 0.0003 both channels")
            audio_report = {"policy": "silent_diagnostic", "codec": a.get("codec_name"), "sample_rate": 48000,
                            "channels": channels, "samples_per_channel": int(pcm.shape[0]),
                            "channel_peaks": [round(p, 6) for p in peaks], "lufs": lufs, "true_peak_dbtp": peak}
        else:
            has_venue = (short.source.has_audio and any(
                seg.spec.get("audio") is not False and (
                    float((seg.spec.get("audio") or {}).get("bed", cfg["live_bed" if seg.type == "live" else "replay_bed"])) > 0
                    or float((seg.spec.get("audio") or {}).get("room_tone", cfg["room_tone"])) > 0)
                for seg in short.plan.segments))
            ref_kind = "intended_mix" if (has_venue or cfg["whoosh"] > 0) else "aligned_voice"
            check("integrated_loudness", lufs is not None and abs(lufs - cfg["target_lufs"]) <= 2.0,
                  lufs, cfg["target_lufs"])
            check("true_peak", peak is not None and peak <= cfg["true_peak"],
                  peak, f"<= {cfg['true_peak']} dBTP")
            clips = short.plan.timing["clips"]
            clip_spans = [(c["start_sample"], c["end_sample"]) for c in clips]
            lag = _align_lag(pcm, intended, clip_spans) if finite and pcm.shape == intended.shape else 0
            aligned = _shift(pcm, lag) if finite and pcm.shape == intended.shape else pcm
            clip_rows, active_ok, stereo_ok, match_ok = [], True, True, True
            min_corr = 0.95 if ref_kind == "aligned_voice" else 0.85
            if finite and pcm.shape == intended.shape:
                for clip in clips:
                    a_s, b_s = clip["start_sample"], clip["end_sample"]
                    ref_seg, got_seg = intended[a_s:b_s], aligned[a_s:b_s]
                    rms_ref = [_rms(ref_seg[:, c]) for c in (0, 1)]
                    rms_got = [_rms(got_seg[:, c]) for c in (0, 1)]
                    corrs = [_corr(got_seg[:, c], ref_seg[:, c]) for c in (0, 1)]
                    if min(rms_got) < 0.003:
                        active_ok = False
                    if min(rms_got) < 0.003 or (min(rms_ref) >= 0.003 and abs(
                            20 * math.log10((rms_got[0] / rms_got[1]) / (rms_ref[0] / rms_ref[1]))) > 3.0):
                        stereo_ok = False
                    if any(r is None or r < min_corr for r in corrs):
                        match_ok = False
                    clip_rows.append({"id": clip["id"], "rms": [round(x, 5) for x in rms_got],
                                      "corr": [round(r, 5) if r is not None else None for r in corrs]})
                guard = 2400  # 50 ms guard around active edges so AAC pre-echo does not taint silent windows.
                silent_windows, active_windows, silent_win_ok = [], [], True
                for sec in range(math.ceil(expected_samples / 48000)):
                    s0, s1 = sec * 48000, min((sec + 1) * 48000, expected_samples)
                    if s1 - s0 < 4800:
                        continue
                    pad_ref = intended[max(0, s0 - guard):min(expected_samples, s1 + guard)]
                    got_w, ref_w = aligned[s0:s1], intended[s0:s1]
                    rms_got = [_rms(got_w[:, c]) for c in (0, 1)]
                    rms_ref = [_rms(ref_w[:, c]) for c in (0, 1)]
                    if _rms(pad_ref) < 1e-4:
                        ok = max(rms_got) < 0.005
                        if not ok:
                            silent_win_ok = False
                        silent_windows.append({"second": sec, "rms": [round(x, 5) for x in rms_got], "ok": ok})
                    elif min(rms_ref) >= 0.005:
                        corrs = [_corr(got_w[:, c], ref_w[:, c]) for c in (0, 1)]
                        win_min = 0.90 if ref_kind == "aligned_voice" else 0.80
                        ok = min(rms_got) >= 0.002 and all(r is not None and r >= win_min for r in corrs)
                        if not ok:
                            match_ok = False
                        active_windows.append({"second": sec, "rms": [round(x, 5) for x in rms_got],
                                               "corr": [round(r, 5) if r is not None else None for r in corrs], "ok": ok})
            else:
                active_ok = stereo_ok = match_ok = silent_win_ok = False
                silent_windows, active_windows = [], []
            check("active_speech", active_ok,
                  [r["id"] for r in clip_rows if min(r["rms"]) < 0.003] or "all active", "all active")
            check("stereo_channels", stereo_ok,
                  [r["id"] for r in clip_rows if min(r["rms"]) < 0.003] or "balanced", "both channels balanced")
            min_seen = min((r for row in clip_rows for r in row["corr"] if r is not None), default=None)
            check("audio_mix_match", match_ok,
                  round(min_seen, 5) if min_seen is not None else None, f">= {min_corr} ({ref_kind})")
            check("silent_windows", silent_win_ok,
                  [w["second"] for w in silent_windows if not w["ok"]] or len(silent_windows), "quiet by energy")
            gaps = _silence(path, info.duration, noise, min_silence)
            for gap in gaps:
                gap["segments"] = [s.id for s in short.plan.segments if s.start < gap["end"] and s.start + s.dur > gap["start"]]
                gap["overlaps_voice"] = any(
                    min(gap["end"], c["end_sample"] / 48000) - max(gap["start"], c["start_sample"] / 48000) > 0.25
                    for c in clips)
            check("unintended_silence", not any(g["overlaps_voice"] for g in gaps),
                  [g for g in gaps if g["overlaps_voice"]], [])
            if gaps:
                warnings.append("Silence gaps detected outside speech (for example a held closing checklist); review by ear.")
            audio_report = {"policy": "narrated", "reference": ref_kind, "codec": a.get("codec_name"),
                            "sample_rate": 48000, "channels": channels, "samples_per_channel": int(pcm.shape[0]),
                            "lag_samples": lag, "lufs": lufs, "true_peak_dbtp": peak, "clips": clip_rows,
                            "active_windows": active_windows, "silent_windows": silent_windows, "silence": gaps}

    # ---- layout preflight
    if audited_layout is None:
        short.composer.preflight(expected_size)
        layout_report = short.composer.report()
    else:
        layout_report = audited_layout
    check("layout_audit", layout_report["unresolved"] == 0, layout_report["unresolved"], 0)

    # ---- captions (independent reporting of burned, separate SRT and embedded tracks)
    srt_path = path.with_suffix(".srt")
    srt_exists = srt_path.is_file()
    srt_matches = srt_exists and srt_path.read_text(encoding="utf-8") == short.plan.srt()
    if portrait.srt and portrait.narration:
        check("captions_srt", srt_matches, "matching" if srt_matches else ("mismatch" if srt_exists else "missing"),
              "matching")
    captions_report = {
        "burned": len(short.plan.captions),
        "srt": shorts.relative(proj, srt_path) if srt_exists else None,
        "srt_present": srt_exists,
        "srt_matches": srt_matches if portrait.srt and portrait.narration else None,
        "embedded": subs,
    }

    # ---- decoded frames: pane sync, BT.709 pixels, label visibility, contact sheets & preview geometry
    sync_report: dict = {"checked_frames": 0, "skew_failures": []}
    color_report: dict = {"metadata": meta, "pixel_errors": {}}
    label_failures: list[dict] = []
    sheet_path: Path | None = None
    masked_sheets: dict[str, str] = {}
    preview_report: dict | None = None

    if details["decode_ok"] and details["decoded_frames"] == expected_frames and (info.width, info.height) == expected_size:
        verify_ids, sheet_ids = _portrait_samples(short)
        all_ids = sorted(set(verify_ids) | set(sheet_ids))
        decoded = _decode_frames(path, all_ids, expected_size, hwaccel)
        L = short.composer.L
        s = expected_size[0] / L.width

        def pixel_box(box):
            x0, y0, x1, y1 = (round(v * s) for v in box)
            return slice(y0, y1), slice(x0, x1)

        if L.kind == "horizontal":
            sl_u, sl_l = pixel_box(L.footage), pixel_box(L.analysis)
        else:
            y_foot, y_anal = round(L.footage[3] * s), round(L.analysis[1] * s)
            sl_u, sl_l = (slice(0, y_foot), slice(None)), (slice(y_anal, None), slice(None))
        src = open_source(str(proj.source), hwaccel)
        src.strict = True
        color_acc: dict[str, list[tuple[float, int]]] = {}
        upper_max, lower_max = 0.0, 0.0
        motion_checks = {"upper": 0, "lower": 0}
        try:
            ref_cache: dict[int, tuple[np.ndarray, list[layout.Item]]] = {}

            def expected_frame(idx: int) -> tuple[np.ndarray, list[layout.Item]]:
                if idx not in ref_cache:
                    f = short.frames[idx]
                    img = np.asarray(short.composer.draw(f, src.frame(f.source), expected_size))
                    ref_cache[idx] = (img, list(short.composer.sheet.items))
                    if len(ref_cache) > 8:
                        ref_cache.pop(next(iter(ref_cache)))
                return ref_cache[idx]

            color_sample_ids = set(verify_ids[::max(1, len(verify_ids) // 8)])
            for idx in verify_ids:
                got = decoded[idx]
                ref, items = expected_frame(idx)
                current_layout = short.composer.layout_at(short.frames[idx])
                sl_u = pixel_box(current_layout.footage)
                analysis_box = current_layout.analysis
                sl_l = pixel_box(analysis_box if analysis_box[2] > analysis_box[0] else current_layout.footage)
                u_mae = float(np.abs(got[sl_u].astype(np.float32) - ref[sl_u].astype(np.float32)).mean())
                l_mae = float(np.abs(got[sl_l].astype(np.float32) - ref[sl_l].astype(np.float32)).mean())
                upper_max, lower_max = max(upper_max, u_mae), max(lower_max, l_mae)
                if u_mae > 14.0:
                    sync_report["skew_failures"].append({"frame": idx, "pane": "upper", "mae": round(u_mae, 2)})
                if l_mae > 14.0:
                    sync_report["skew_failures"].append({"frame": idx, "pane": "lower", "mae": round(l_mae, 2)})
                # Compare against adjacent frames on actually-changing pixels to catch 1-frame skew cleanly.
                for neighbor in (idx - 1, idx + 1):
                    if not 0 <= neighbor < expected_frames:
                        continue
                    same_seg = short.frames[idx].segment.index == short.frames[neighbor].segment.index
                    changes = (not same_seg or short.frames[idx].source != short.frames[neighbor].source
                               or short.frames[idx].segment.spec["pane"]["view"] == "drill")
                    if not changes:
                        continue
                    alt, _ = expected_frame(neighbor)
                    for pane_name, sl in (("upper", sl_u), ("lower", sl_l)):
                        rp, ap, gp = ref[sl], alt[sl], got[sl]
                        mask = np.abs(rp.astype(np.int16) - ap.astype(np.int16)).max(axis=2) > 24
                        if int(mask.sum()) < 30:
                            continue
                        motion_checks[pane_name] += 1
                        err_ref = float(np.abs(gp[mask].astype(np.float32) - rp[mask].astype(np.float32)).mean())
                        err_alt = float(np.abs(gp[mask].astype(np.float32) - ap[mask].astype(np.float32)).mean())
                        if err_ref >= err_alt * 0.85 or err_ref > 26.0:
                            sync_report["skew_failures"].append({
                                "frame": idx, "neighbor": neighbor, "pane": pane_name,
                                "err_ref": round(err_ref, 2), "err_alt": round(err_alt, 2)})
                if idx in color_sample_ids:
                    for bucket, (err, count) in _color_metrics(got, ref).items():
                        color_acc.setdefault(bucket, []).append((err, count))
                for item in items:
                    if not item.critical or item.line is not None:
                        continue
                    x0 = max(0, round(item.box[0] * s))
                    y0 = max(0, round(item.box[1] * s))
                    x1 = min(expected_size[0], round(item.box[2] * s))
                    y1 = min(expected_size[1], round(item.box[3] * s))
                    if x1 - x0 < 8 or y1 - y0 < 8:
                        continue
                    mae = float(np.abs(got[y0:y1, x0:x1].astype(np.float32) - ref[y0:y1, x0:x1].astype(np.float32)).mean())
                    if mae > 18.0:
                        label_failures.append({"frame": idx, "item": item.name, "mae": round(mae, 2)})
        finally:
            src.close()

        sync_report.update(checked_frames=len(verify_ids), upper_max_mae=round(upper_max, 2),
                           lower_max_mae=round(lower_max, 2), motion_checks=motion_checks)
        check("pane_sync", not sync_report["skew_failures"],
              sync_report["skew_failures"][:5] or {"upper_mae": round(upper_max, 2), "lower_mae": round(lower_max, 2)},
              "0 skew failures")

        color_summary = {bucket: round(sum(e * c for e, c in vals) / sum(c for _, c in vals), 2)
                         for bucket, vals in color_acc.items()}
        color_report["pixel_errors"] = color_summary
        sat_err = color_summary.get("saturated", 0.0)
        range_err = color_summary.get("range", 0.0)
        worst_rgb = max((color_summary.get(k, 0.0) for k in ("red", "green", "blue")), default=sat_err)
        check("color_pixels", sat_err <= 8.0 and worst_rgb <= 10.0 and range_err <= 7.0,
              color_summary, "saturated <= 8, rgb <= 10, range <= 7")

        check("label_visibility", not label_failures, label_failures[:5] or "clear", "0 obscured labels")

        # Contact sheets: unmasked plus every selected platform mask.
        labels = [(Image.fromarray(decoded[idx]), f"{idx:04d}  {short.frames[idx].segment.id}") for idx in sheet_ids]
        sheet_path = contact_sheet(labels, proj.path("qa", "contact-sheet.jpg"))
        for mask in short.composer.masks:
            masked = contact_sheet(((layout.mask_overlay(im, mask), text) for im, text in labels),
                                   proj.path("qa", f"contact-sheet-{mask.name}.jpg"))
            masked_sheets[mask.name] = str(masked)

        # Preview-to-final geometry when a preview for this same plan exists (or was explicitly given).
        prev_path = preview
        if prev_path is None:
            entry = shorts.manifest(proj).get("preview") or {}
            if entry.get("status") == "complete" and entry.get("plan") == short.digest and entry.get("path"):
                candidate = proj.path(entry["path"])
                if candidate.is_file():
                    prev_path = candidate
        if prev_path is not None:
            pinfo = probe(str(prev_path))
            p_ids = [all_ids[i] for i in sorted({0, len(all_ids) // 4, len(all_ids) // 2,
                                                 (3 * len(all_ids)) // 4, len(all_ids) - 1})]
            p_frames = _decode_frames(prev_path, p_ids, (pinfo.width, pinfo.height), hwaccel)
            maes = [float(np.abs(cv2.resize(decoded[i], (pinfo.width, pinfo.height), interpolation=cv2.INTER_AREA).astype(np.float32)
                                 - p_frames[i].astype(np.float32)).mean()) for i in p_ids]
            # Same aspect as the delivery, within the rounding of an even-sized preview.
            aspect_ok = abs(pinfo.width / pinfo.height - expected_size[0] / expected_size[1]) <= 2 / min(
                pinfo.width, pinfo.height)
            geom_ok = (pinfo.frames == expected_frames and abs(pinfo.fps - float(expected_fps)) <= 0.002
                       and aspect_ok and max(maes, default=0.0) <= 12.0)
            preview_report = {"path": shorts.relative(proj, prev_path), "width": pinfo.width, "height": pinfo.height,
                              "frames": pinfo.frames, "max_mae": round(max(maes, default=0.0), 2), "ok": geom_ok}
            check("preview_geometry", geom_ok, preview_report,
                  f"matching plan and {expected_size[0]}:{expected_size[1]} aspect")

    report = {
        "file": str(path),
        "profile": "portrait-coach",
        "plan": short.digest,
        "numeric_pass": all(c["pass"] for c in checks),
        "checks": checks,
        "video": {"width": info.width, "height": info.height, "fps": info.fps, "avg_frame_rate": v.get("avg_frame_rate"),
                  "duration": info.duration, "frame_count": details["decoded_frames"], "codec": v.get("codec_name"),
                  "pix_fmt": v.get("pix_fmt"), "encoder": (v.get("tags") or {}).get("encoder")},
        "color": color_report,
        "sync": sync_report,
        "audio": audio_report,
        "layout": layout_report,
        "captions": captions_report,
        "preview": preview_report,
        "coaching": short.plan.report(),
        "evidence": short.evidence.report(),
        "warnings": warnings,
        "contact_sheet": str(sheet_path) if sheet_path else None,
        "masked_sheets": masked_sheets,
        "review": dict(shorts.REVIEW),
    }
    proj.path("qa", "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report
