"""Stage 5: Silence-first bounded slot alignment, prosody loudness matching, and dialogue assembly."""

from __future__ import annotations

import array
from pathlib import Path
from typing import Any

from ..audio_utils import (
    compress_internal_silences,
    normalize_and_gain_samples,
    read_wav_mono,
    time_stretch_wav,
    wav_duration,
    write_wav,
)
from ..hardware import detect_hardware
from ..schemas import load_json, save_json


def _slot_limits(
    ordered: list[dict[str, Any]],
    idx: int,
    *,
    total_duration_sec: float,
    max_borrow_sec: float,
    min_gap_sec: float,
) -> tuple[float, float, float, float]:
    """Return (slot_dur, borrow, effective_slot, hard_limit_end) for segment `idx`."""
    seg = ordered[idx]
    src_start = float(seg["start"])
    src_end = float(seg["end"])
    slot_dur = max(0.2, src_end - src_start)

    if idx + 1 < len(ordered):
        next_start = float(ordered[idx + 1]["start"])
        gap_after = max(0.0, next_start - src_end)
        hard_limit_end = max(src_end, next_start - min_gap_sec)
    else:
        gap_after = max(0.0, total_duration_sec - src_end)
        hard_limit_end = max(src_end, total_duration_sec)

    borrow = min(max_borrow_sec, max(0.0, gap_after - min_gap_sec) * 0.65)
    effective_slot = max(0.2, min(slot_dur + borrow, hard_limit_end - src_start))
    return slot_dur, borrow, effective_slot, hard_limit_end


def compute_slot_plan(
    segments: list[dict[str, Any]],
    raw_durations: dict[str, float],
    *,
    total_duration_sec: float,
    min_tempo: float = 0.85,
    max_tempo: float = 1.25,
    max_borrow_sec: float = 0.35,
    min_gap_sec: float = 0.06,
) -> list[dict[str, Any]]:
    """Pure deterministic slot alignment planner (unit-testable without FFmpeg)."""
    ordered = sorted(segments, key=lambda s: (float(s["start"]), float(s["end"])))
    plan: list[dict[str, Any]] = []

    for i, seg in enumerate(ordered):
        seg_id = seg["id"]
        src_start = float(seg["start"])
        src_end = float(seg["end"])
        slot_dur, borrow, effective_slot, hard_limit_end = _slot_limits(
            ordered,
            i,
            total_duration_sec=total_duration_sec,
            max_borrow_sec=max_borrow_sec,
            min_gap_sec=min_gap_sec,
        )
        raw_dur = max(0.05, float(raw_durations[seg_id]))

        if raw_dur <= slot_dur:
            placed_start = src_start
            placed_end = src_start + raw_dur
            fill_ratio = round(raw_dur / slot_dur, 3)
            plan.append(
                {
                    "id": seg_id,
                    "speaker": seg["speaker"],
                    "source_start": round(src_start, 4),
                    "source_end": round(src_end, 4),
                    "placed_start": round(placed_start, 4),
                    "placed_end": round(placed_end, 4),
                    "raw_duration_sec": round(raw_dur, 4),
                    "needed_tempo": 1.0,
                    "applied_tempo": 1.0,
                    "borrowed_sec": 0.0,
                    "fill_ratio": fill_ratio,
                    "underfill_warning": bool(slot_dur >= 2.5 and fill_ratio < 0.60),
                    "status": "ok",
                    "recommended_max_chars": None,
                }
            )
            continue

        needed_tempo = raw_dur / effective_slot
        target_text = str(seg.get("target_text") or "")

        if needed_tempo <= max_tempo:
            # The clip is longer than its slot, so it is never slowed down: when
            # the borrowed pause already fits it (needed_tempo < 1), play it at 1x.
            applied_tempo = max(1.0, needed_tempo)
            status = "ok"
            rec_chars = None
        else:
            min_non_overlap_tempo = raw_dur / max(0.2, hard_limit_end - src_start)
            applied_tempo = max(max_tempo, min_non_overlap_tempo)
            status = "needs_retranslation"
            rec_chars = max(4, int(len(target_text) * (max_tempo / needed_tempo) * 0.95))

        placed_dur = raw_dur / applied_tempo
        placed_end = min(hard_limit_end, src_start + placed_dur)
        fill_ratio = round(min(1.5, (placed_end - src_start) / slot_dur), 3)
        plan.append(
            {
                "id": seg_id,
                "speaker": seg["speaker"],
                "source_start": round(src_start, 4),
                "source_end": round(src_end, 4),
                "placed_start": round(src_start, 4),
                "placed_end": round(placed_end, 4),
                "raw_duration_sec": round(raw_dur, 4),
                "needed_tempo": round(needed_tempo, 4),
                "applied_tempo": round(applied_tempo, 4),
                "borrowed_sec": round(borrow, 4),
                "fill_ratio": fill_ratio,
                "underfill_warning": bool(slot_dur >= 2.5 and fill_ratio < 0.60),
                "status": status,
                "recommended_max_chars": rec_chars,
            }
        )
    return plan


def run_align(
    *,
    project_dir: str | Path,
    max_tempo: float | None = None,
    max_borrow: float | None = None,
) -> dict[str, Any]:
    """Run Stage 5: silence-first compression, bounded stretch, prosody gain, and dialogue mix."""
    proj = Path(project_dir)
    dub_cfg = load_json(proj / "dub.json")
    translation = load_json(proj / "translation.json")
    tts_manifest = load_json(proj / "tts-manifest.json")
    hw = detect_hardware()
    use_rubberband = bool(hw.get("ffmpeg_rubberband"))

    total_dur = float(dub_cfg["source_duration_sec"])
    eff_min_tempo = float(dub_cfg.get("min_tempo", 0.85))
    eff_max_tempo = float(max_tempo if max_tempo is not None else dub_cfg.get("max_tempo", 1.25))
    eff_max_borrow = float(max_borrow if max_borrow is not None else dub_cfg.get("max_borrow_sec", 0.35))
    eff_min_gap = float(dub_cfg.get("min_gap_sec", 0.06))

    tts_by_id = {s["id"]: s for s in tts_manifest.get("segments", [])}
    ordered_segs = sorted(
        translation.get("segments", []), key=lambda s: (float(s["start"]), float(s["end"]))
    )
    seg_by_id = {s["id"]: s for s in ordered_segs}

    aligned_dir = proj / "segments_aligned"
    aligned_dir.mkdir(parents=True, exist_ok=True)

    temp_pre_paths: list[Path] = []
    try:
        raw_durations: dict[str, float] = {}
        pre_stretch_paths: dict[str, Path] = {}
        silence_trimmed: dict[str, float] = {}

        for i, seg in enumerate(ordered_segs):
            sid = seg["id"]
            entry = tts_by_id.get(sid)
            if not entry:
                raise KeyError(f"Missing synthesized clip for '{sid}' in tts-manifest.json")
            clip_path = proj / entry["audio_path"]
            raw_dur = wav_duration(clip_path)

            _, _, effective_slot, _ = _slot_limits(
                ordered_segs,
                i,
                total_duration_sec=total_dur,
                max_borrow_sec=eff_max_borrow,
                min_gap_sec=eff_min_gap,
            )
            if raw_dur > effective_slot:
                clip_sr, clip_samples = read_wav_mono(clip_path)
                compressed_samples, reduced_sec = compress_internal_silences(
                    clip_samples, clip_sr, raw_dur - effective_slot
                )
                if reduced_sec > 0.01:
                    pre_path = aligned_dir / f"{sid}_pre.wav"
                    write_wav(pre_path, compressed_samples, sample_rate=clip_sr, channels=1)
                    temp_pre_paths.append(pre_path)
                    pre_stretch_paths[sid] = pre_path
                    raw_durations[sid] = len(compressed_samples) / float(clip_sr)
                    silence_trimmed[sid] = round(reduced_sec, 4)
                    continue

            pre_stretch_paths[sid] = clip_path
            raw_durations[sid] = raw_dur
            silence_trimmed[sid] = 0.0

        plan = compute_slot_plan(
            ordered_segs,
            raw_durations,
            total_duration_sec=total_dur,
            min_tempo=eff_min_tempo,
            max_tempo=eff_max_tempo,
            max_borrow_sec=eff_max_borrow,
            min_gap_sec=eff_min_gap,
        )

        sr = 48000
        total_samples = int(round(total_dur * sr))
        # Zero-filled float32 buffer: 4 bytes per sample instead of a Python list's ~32.
        dialogue_buf = array.array("f", bytes(4 * total_samples))
        fade_samples = int(0.010 * sr)

        outliers: list[dict[str, Any]] = []
        for item in plan:
            sid = item["id"]
            src_clip = pre_stretch_paths[sid]
            aligned_clip = aligned_dir / f"{sid}.wav"
            time_stretch_wav(
                src_clip,
                aligned_clip,
                item["applied_tempo"],
                use_rubberband=use_rubberband,
                sample_rate=sr,
            )
            _, clip_samples = read_wav_mono(aligned_clip)

            rel_db = float((seg_by_id[sid].get("prosody") or {}).get("energy_rel_db", 0.0))
            clip_samples, applied_gain_db = normalize_and_gain_samples(
                clip_samples, target_dbfs=-20.0, rel_gain_db=rel_db, max_abs_gain_db=3.5
            )

            start_idx = max(0, int(round(item["placed_start"] * sr)))
            # Never paste past the planned end: the 0.2 s slot floor and stretch
            # rounding can leave the clip longer than the room before the next line.
            # The fade-out below then lands on the cut.
            planned_len = int(round((item["placed_end"] - item["placed_start"]) * sr))
            max_len = max(0, min(len(clip_samples), planned_len, total_samples - start_idx))
            for j in range(max_len):
                env = 1.0
                if j < fade_samples:
                    env = j / float(max(1, fade_samples))
                elif j > max_len - fade_samples:
                    env = (max_len - j) / float(max(1, fade_samples))
                val = dialogue_buf[start_idx + j] + clip_samples[j] * env
                dialogue_buf[start_idx + j] = max(-1.0, min(1.0, val))

            item["silence_trimmed_sec"] = silence_trimmed[sid]
            item["applied_gain_db"] = applied_gain_db
            item["audio_path"] = f"segments_aligned/{sid}.wav"
            item["aligned_duration_sec"] = round(len(clip_samples) / float(sr), 4)
            # placed_end records where the audio really stops, so QA overlap checks see it.
            item["placed_end"] = round(item["placed_start"] + max_len / float(sr), 4)
            item["truncated_sec"] = round(max(0, len(clip_samples) - max_len) / float(sr), 4)
            if item["status"] == "needs_retranslation":
                outliers.append(item)

        dialogue_out = proj / "audio" / "dialogue-dub.wav"
        write_wav(dialogue_out, dialogue_buf, sample_rate=sr, channels=2)
    finally:
        for p in temp_pre_paths:
            p.unlink(missing_ok=True)

    timeline = {
        "duration_sec": total_dur,
        "max_tempo": eff_max_tempo,
        "time_stretch_engine": "rubberband" if use_rubberband else "atempo",
        "outliers_count": len(outliers),
        "segments": plan,
    }
    save_json(proj / "timeline.json", timeline)

    return {
        "timeline_path": str(proj / "timeline.json"),
        "dialogue_wav": str(dialogue_out),
        "segments_count": len(plan),
        "outliers": outliers,
    }
