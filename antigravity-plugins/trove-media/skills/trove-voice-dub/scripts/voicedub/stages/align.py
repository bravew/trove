"""Stage 5: Silence-first bounded slot alignment, per-speaker tracks, pacing, and dialogue assembly."""

from __future__ import annotations

import array
import tempfile
from pathlib import Path
from typing import Any

from ..audio_utils import (
    active_spans,
    compress_internal_silences,
    convert_to_wav,
    normalize_and_gain_samples,
    read_wav_mono,
    time_stretch_wav,
    wav_duration,
    write_wav,
)
from ..hardware import detect_hardware
from ..schemas import load_json, parse_keep_source, save_json


PACING_UNDERFILL_RATIO = 0.85
PACING_TARGET_RATIO = 0.92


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

    next_start: float | None = None
    for other in ordered[idx + 1 :]:
        o_start = float(other["start"])
        if other.get("speaker") == seg.get("speaker") or o_start >= src_end - 0.05:
            next_start = o_start
            break

    if next_start is not None:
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
            speech_sec = float(seg.get("speech_sec") or 0.0)
            applied = 1.0
            if speech_sec >= 2.5 and raw_dur < PACING_UNDERFILL_RATIO * speech_sec:
                applied = max(min_tempo, raw_dur / (PACING_TARGET_RATIO * speech_sec))
                applied = min(1.0, applied)
            placed_start = src_start
            placed_end = src_start + raw_dur / applied
            fill_ratio = round((placed_end - src_start) / slot_dur, 3)
            plan.append(
                {
                    "id": seg_id,
                    "speaker": seg["speaker"],
                    "source_start": round(src_start, 4),
                    "source_end": round(src_end, 4),
                    "placed_start": round(placed_start, 4),
                    "placed_end": round(placed_end, 4),
                    "raw_duration_sec": round(raw_dur, 4),
                    "needed_tempo": round(applied, 4),
                    "applied_tempo": round(applied, 4),
                    "borrowed_sec": 0.0,
                    "fill_ratio": fill_ratio,
                    "underfill_warning": bool(slot_dur >= 2.5 and fill_ratio < 0.60),
                    "pacing_slowdown": bool(applied < 1.0),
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


def distribute_on_islands(
    samples: list[float],
    sr: int,
    islands: list[tuple[float, float]],
    *,
    pad_sec: float = 0.03,
    min_clip_pause_sec: float = 0.12,
) -> list[tuple[float, list[float], float]] | None:
    """Cut a dubbed clip at its own pauses and map the pieces onto the speaker's pauses."""
    if len(islands) < 2 or not samples or sr <= 0:
        return None
    dur = len(samples) / float(sr)
    clip_isl = active_spans(
        samples, sr, 0.0, dur, min_pause_sec=min_clip_pause_sec, min_span_sec=0.1
    )
    n = min(len(islands), len(clip_isl))
    if n < 2:
        return None

    gaps = sorted(
        range(len(islands) - 1),
        key=lambda i: islands[i + 1][0] - islands[i][1],
        reverse=True,
    )[: n - 1]
    groups: list[list[tuple[float, float]]] = []
    start = 0
    for cut in sorted(gaps):
        groups.append(list(islands[start : cut + 1]))
        start = cut + 1
    groups.append(list(islands[start:]))
    src_start = [g[0][0] for g in groups]
    src_speech = [sum(b - a for a, b in g) for g in groups]
    total_src = sum(src_speech) or 1.0

    clip_speech = [b - a for a, b in clip_isl]
    total_clip = sum(clip_speech) or 1.0
    bounds: list[int] = []
    prev = -1
    cum_src = 0.0
    for k in range(n - 1):
        cum_src += src_speech[k]
        target = cum_src / total_src
        best: tuple[float, int] | None = None
        for jj in range(prev + 1, len(clip_isl) - (n - 1 - k)):
            frac = sum(clip_speech[: jj + 1]) / total_clip
            if best is None or abs(frac - target) < best[0]:
                best = (abs(frac - target), jj)
        if best is None:
            return None
        bounds.append(best[1])
        prev = best[1]

    pieces: list[tuple[float, list[float], float]] = []
    first = 0
    for k, last in enumerate(bounds + [len(clip_isl) - 1]):
        a = max(0.0, clip_isl[first][0] - pad_sec)
        b = min(dur, clip_isl[last][1] + pad_sec)
        pieces.append(
            (src_start[k], samples[int(a * sr) : int(b * sr)], clip_isl[first][0] - a)
        )
        first = last + 1
    return pieces


KEEP_SOURCE_FADE_SEC = 0.03


def render_kept_source(
    vocals_wav: Path, ranges: list[dict[str, Any]], *, total_samples: int, sr: int
) -> array.array:
    """Lay the original vocal stem into a silent track for each `keep_source` range."""
    out = array.array("f", bytes(4 * total_samples))
    if not ranges:
        return out
    v_sr, vocals = read_wav_mono(vocals_wav)
    if v_sr != sr:
        with tempfile.TemporaryDirectory(prefix="voicedub-keep-") as tmp:
            resampled = Path(tmp) / "vocals.wav"
            convert_to_wav(vocals_wav, resampled, sample_rate=sr, channels=1)
            _, vocals = read_wav_mono(resampled)
    fade = max(1, int(KEEP_SOURCE_FADE_SEC * sr))
    for r in ranges:
        a = max(0, round(float(r["start"]) * sr))
        b = min(total_samples, len(vocals), round(float(r["end"]) * sr))
        n = b - a
        for j in range(max(0, n)):
            env = min(1.0, j / fade, (n - j) / fade)
            out[a + j] = vocals[a + j] * env
    return out


def run_align(
    *,
    project_dir: str | Path,
    max_tempo: float | None = None,
    max_borrow: float | None = None,
    distribute: bool = True,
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
    # Fail before any stretching if keep_source is malformed. Voiceover mode
    # already plays the original audio, so the ranges have nothing to add.
    keep_source, keep_errors = parse_keep_source(translation, duration_sec=total_dur)
    if keep_errors:
        raise ValueError("Invalid keep_source in translation.json:\n- " + "\n- ".join(keep_errors))
    if str(dub_cfg.get("mode") or "full-dub") == "voiceover":
        keep_source = []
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
        speaker_bufs: dict[str, array.array] = {}
        fade_samples = int(0.010 * sr)

        def _buf(spk: str) -> array.array:
            if spk not in speaker_bufs:
                speaker_bufs[spk] = array.array("f", bytes(4 * total_samples))
            return speaker_bufs[spk]

        outliers: list[dict[str, Any]] = []
        for idx, item in enumerate(plan):
            sid = item["id"]
            spk = str(item["speaker"])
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

            placements: list[tuple[float, list[float], int | None]] = [
                (
                    item["placed_start"],
                    clip_samples,
                    int(round((item["placed_end"] - item["placed_start"]) * sr)),
                )
            ]
            islands = [tuple(x) for x in (seg_by_id[sid].get("source_islands") or [])]
            slot_dur = max(0.2, item["source_end"] - item["source_start"])
            if distribute and item["status"] == "ok" and len(islands) >= 2 and slot_dur >= 3.0:
                pieces = distribute_on_islands(clip_samples, sr, islands)
                if pieces:
                    _, _, _, hard_limit_end = _slot_limits(
                        ordered_segs,
                        idx,
                        total_duration_sec=total_dur,
                        max_borrow_sec=eff_max_borrow,
                        min_gap_sec=eff_min_gap,
                    )
                    cursor = -1.0
                    laid: list[tuple[float, list[float], int | None]] = []
                    for t0, smp, lead in pieces:
                        start = max(0.0, t0 - lead, cursor + 0.06)
                        laid.append((start, smp, None))
                        cursor = start + len(smp) / float(sr)
                    if cursor <= hard_limit_end + 0.02:
                        placements = laid
                        item["placed_start"] = round(laid[0][0], 4)
                        item["placed_end"] = round(cursor, 4)
                        item["distributed_pieces"] = len(laid)
                        item["fill_ratio"] = round(min(1.5, (cursor - laid[0][0]) / slot_dur), 3)
                        item["underfill_warning"] = bool(slot_dur >= 2.5 and item["fill_ratio"] < 0.60)

            buf = _buf(spk)
            last_max_len = 0
            for start_sec, smp, cap_len in placements:
                start_idx = max(0, int(round(start_sec * sr)))
                avail = max(0, total_samples - start_idx)
                max_len = min(len(smp), cap_len, avail) if cap_len is not None else min(len(smp), avail)
                last_max_len = max_len
                for j in range(max_len):
                    env = 1.0
                    if j < fade_samples:
                        env = j / float(max(1, fade_samples))
                    elif j > max_len - fade_samples:
                        env = (max_len - j) / float(max(1, fade_samples))
                    buf[start_idx + j] = max(-1.0, min(1.0, buf[start_idx + j] + smp[j] * env))

            item["silence_trimmed_sec"] = silence_trimmed[sid]
            item["applied_gain_db"] = applied_gain_db
            item["audio_path"] = f"segments_aligned/{sid}.wav"
            item["aligned_duration_sec"] = round(len(clip_samples) / float(sr), 4)
            if len(placements) == 1:
                item["placed_end"] = round(item["placed_start"] + last_max_len / float(sr), 4)
                item["truncated_sec"] = round(max(0, len(clip_samples) - last_max_len) / float(sr), 4)
            else:
                item["truncated_sec"] = 0.0
            if item["status"] == "needs_retranslation":
                outliers.append(item)

        # Non-verbal original vocals (laughs, screams) the user chose to keep.
        # They join the dialogue track, not the bed, so they duck the music the
        # same way speech does.
        kept_buf: array.array | None = None
        kept_path = proj / "audio" / "source-kept.wav"
        if keep_source:
            vocals_wav = proj / "audio" / "vocals.wav"
            if not vocals_wav.exists():
                raise FileNotFoundError(f"keep_source needs the separated vocal stem: {vocals_wav}")
            kept_buf = render_kept_source(vocals_wav, keep_source, total_samples=total_samples, sr=sr)
            write_wav(kept_path, kept_buf, sample_rate=sr, channels=2)
        else:
            kept_path.unlink(missing_ok=True)

        merged = array.array("f", bytes(4 * total_samples))
        stems: dict[str, str] = {}
        for spk, buf in sorted(speaker_bufs.items()):
            stem_path = proj / "audio" / f"dialogue-{spk}.wav"
            write_wav(stem_path, buf, sample_rate=sr, channels=2)
            stems[spk] = f"audio/dialogue-{spk}.wav"
            for i in range(total_samples):
                merged[i] += buf[i]
        if kept_buf is not None:
            for i in range(total_samples):
                merged[i] += kept_buf[i]
        peak = max((abs(x) for x in merged), default=0.0)
        if peak > 0.98:
            scale = 0.98 / peak
            for i in range(total_samples):
                merged[i] *= scale

        dialogue_out = proj / "audio" / "dialogue-dub.wav"
        write_wav(dialogue_out, merged, sample_rate=sr, channels=2)
    finally:
        for p in temp_pre_paths:
            p.unlink(missing_ok=True)

    cross_overlap_sec = 0.0
    for a_i, a in enumerate(plan):
        for b in plan[a_i + 1 :]:
            if b["placed_start"] >= a["placed_end"]:
                break
            if a["speaker"] != b["speaker"]:
                cross_overlap_sec += min(a["placed_end"], b["placed_end"]) - b["placed_start"]

    timeline = {
        "duration_sec": total_dur,
        "max_tempo": eff_max_tempo,
        "time_stretch_engine": "rubberband" if use_rubberband else "atempo",
        "outliers_count": len(outliers),
        "speaker_tracks": stems,
        "keep_source": keep_source,
        "cross_speaker_overlap_sec": round(cross_overlap_sec, 3),
        "segments": plan,
    }
    save_json(proj / "timeline.json", timeline)

    return {
        "timeline_path": str(proj / "timeline.json"),
        "dialogue_wav": str(dialogue_out),
        "speaker_tracks": stems,
        "keep_source": keep_source,
        "segments_count": len(plan),
        "outliers": outliers,
    }
