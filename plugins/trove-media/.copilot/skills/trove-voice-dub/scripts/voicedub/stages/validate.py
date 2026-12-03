"""Stage 3: Validate translated script timing budgets and export target.srt + bilingual.srt."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..audio_utils import write_srt
from ..schemas import estimate_char_budget, estimate_spoken_duration, load_json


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

    if errors:
        raise ValueError("Translation validation failed:\n- " + "\n- ".join(errors))

    srt_path = write_srt(srt_segments, proj / "target.srt", text_key="target_text")
    bilingual_path = write_srt(bilingual_segments, proj / "bilingual.srt", text_key="bilingual_text")
    return {
        "valid": True,
        "segments_count": len(srt_segments),
        "warnings": warnings,
        "target_srt": str(srt_path),
        "bilingual_srt": str(bilingual_path),
    }
