"""Stage 3: Validate translated script timing budgets and export target.srt + bilingual.srt."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..audio_utils import write_srt
from ..schemas import estimate_char_budget, estimate_spoken_duration, load_json, parse_keep_source


# asr writes start/end/source_text into translation.json and keeps an existing
# file on re-run, so a mismatch means the ids now name different speech.
_TIME_TOLERANCE_SEC = 0.01


def _stale_fields(src: dict[str, Any], tseg: dict[str, Any]) -> list[str]:
    stale = [
        key
        for key in ("start", "end")
        if key in tseg and abs(float(tseg[key]) - float(src[key])) > _TIME_TOLERANCE_SEC
    ]
    if "source_text" in tseg and str(tseg["source_text"]).strip() != str(src.get("text") or "").strip():
        stale.append("source_text")
    return stale


def run_validate(*, project_dir: str | Path) -> dict[str, Any]:
    """Validate translation.json against transcript.json and generate target.srt + bilingual.srt."""
    proj = Path(project_dir)
    dub_cfg = load_json(proj / "dub.json")
    transcript = load_json(proj / "transcript.json")
    translation = load_json(proj / "translation.json")

    max_tempo = float(dub_cfg.get("max_tempo", 1.25))
    target_lang = str(translation.get("target_language") or dub_cfg.get("target_language") or "en")

    trans_by_id = {s["id"]: s for s in translation.get("segments", []) if "id" in s}
    errors: list[str] = []
    warnings: list[dict[str, Any]] = []
    srt_segments: list[dict[str, Any]] = []
    bilingual_segments: list[dict[str, Any]] = []

    for src in transcript.get("segments", []):
        seg_id = src["id"]
        tseg = trans_by_id.get(seg_id)
        if not tseg:
            errors.append(f"Missing segment '{seg_id}' in translation.json")
            continue

        stale = _stale_fields(src, tseg)
        if stale:
            errors.append(
                f"Segment '{seg_id}' no longer matches transcript.json ({', '.join(stale)} changed). "
                "translation.json predates the last asr run: move it aside, re-run asr, and translate again."
            )
            continue

        target_text = str(tseg.get("target_text") or "").strip()
        if not target_text:
            errors.append(f"Segment '{seg_id}' has empty target_text")
            continue

        source_text = str(tseg.get("source_text") or src.get("text") or "").strip()
        slot_sec = max(0.2, float(tseg.get("slot_sec") or (float(src["end"]) - float(src["start"]))))
        est_dur = estimate_spoken_duration(target_text, target_lang)
        est_tempo = est_dur / slot_sec
        budget = estimate_char_budget(slot_sec, target_lang, max_tempo)

        if est_tempo > max_tempo:
            warnings.append(
                {
                    "id": seg_id,
                    "estimated_duration_sec": round(est_dur, 2),
                    "slot_sec": round(slot_sec, 2),
                    "estimated_tempo": round(est_tempo, 2),
                    "current_chars": len(target_text),
                    "recommended_max_chars": budget,
                    "message": (
                        f"{seg_id}: estimated {est_dur:.2f}s for {slot_sec:.2f}s slot "
                        f"(~{est_tempo:.2f}x > {max_tempo:.2f}x). Tighten to <= {budget} chars."
                    ),
                }
            )

        goal = tseg.get("target_char_goal")
        speech_sec = float(tseg.get("speech_sec") or 0.0)
        if goal and speech_sec >= 2.5 and len(target_text) < 0.75 * int(goal):
            warnings.append(
                {
                    "id": seg_id,
                    "type": "underfill",
                    "speech_sec": round(speech_sec, 2),
                    "current_chars": len(target_text),
                    "target_char_goal": int(goal),
                    "message": (
                        f"{seg_id}: {len(target_text)} chars will leave the speaker's mouth moving "
                        f"in silence ({speech_sec:.1f}s of real speech). Expand toward ~{int(goal)} chars."
                    ),
                }
            )

        start = float(tseg.get("start", src["start"]))
        end = float(tseg.get("end", src["end"]))
        srt_segments.append(
            {
                "id": seg_id,
                "start": start,
                "end": end,
                "target_text": target_text,
            }
        )
        bilingual_text = f"{target_text}\n{source_text}" if source_text else target_text
        bilingual_segments.append(
            {
                "id": seg_id,
                "start": start,
                "end": end,
                "bilingual_text": bilingual_text,
            }
        )

    keep_source, keep_errors = parse_keep_source(
        translation, duration_sec=float(dub_cfg.get("source_duration_sec") or float("inf"))
    )
    errors.extend(keep_errors)
    if keep_source and str(dub_cfg.get("mode") or "full-dub") == "voiceover":
        warnings.append(
            {
                "type": "keep_source_ignored",
                "message": "keep_source has no effect in voiceover mode: the original audio already plays under the dub.",
            }
        )

    if errors:
        raise ValueError("Translation validation failed:\n- " + "\n- ".join(errors))

    srt_path = write_srt(srt_segments, proj / "target.srt", text_key="target_text")
    bilingual_path = write_srt(bilingual_segments, proj / "bilingual.srt", text_key="bilingual_text")
    return {
        "valid": True,
        "segments_count": len(srt_segments),
        "keep_source": keep_source,
        "warnings": warnings,
        "target_srt": str(srt_path),
        "bilingual_srt": str(bilingual_path),
    }
