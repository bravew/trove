"""Unit tests for deterministic slot alignment and bounded stretching."""

from __future__ import annotations

from voicedub.stages.align import compute_slot_plan


def test_short_clip_keeps_natural_1x_tempo() -> None:
    segs = [
        {"id": "seg_001", "speaker": "SPEAKER_00", "start": 0.5, "end": 2.5, "target_text": "Short line"},
    ]
    plan = compute_slot_plan(segs, {"seg_001": 1.4}, total_duration_sec=5.0)
    assert len(plan) == 1
    assert plan[0]["applied_tempo"] == 1.0
    assert plan[0]["placed_start"] == 0.5
    assert plan[0]["placed_end"] == 1.9
    assert plan[0]["status"] == "ok"


def test_moderate_overrun_borrows_pause_and_stretches_within_bounds() -> None:
    segs = [
        {"id": "seg_001", "speaker": "SPEAKER_00", "start": 0.5, "end": 2.5, "target_text": "Slightly longer line"},
        {"id": "seg_002", "speaker": "SPEAKER_01", "start": 3.5, "end": 5.0, "target_text": "Reply"},
    ]
    # slot is 2.0s, gap is 1.0s -> can borrow up to 0.35s (effective 2.35s); raw 2.6s -> ~1.106x <= 1.25x
    plan = compute_slot_plan(segs, {"seg_001": 2.6, "seg_002": 1.2}, total_duration_sec=6.0)
    assert plan[0]["status"] == "ok"
    assert plan[0]["borrowed_sec"] == 0.35
    assert 1.0 < plan[0]["applied_tempo"] <= 1.25
    assert plan[0]["placed_end"] < plan[1]["placed_start"]


def test_extreme_overrun_flags_needs_retranslation_and_prevents_overlap() -> None:
    segs = [
        {
            "id": "seg_001",
            "speaker": "SPEAKER_00",
            "start": 0.5,
            "end": 1.5,
            "target_text": "Way too many words stuffed into one tiny one second slot",
        },
        {"id": "seg_002", "speaker": "SPEAKER_01", "start": 1.7, "end": 3.0, "target_text": "Next"},
    ]
    plan = compute_slot_plan(segs, {"seg_001": 3.2, "seg_002": 1.0}, total_duration_sec=4.0)
    assert plan[0]["status"] == "needs_retranslation"
    assert plan[0]["recommended_max_chars"] is not None
    assert plan[0]["recommended_max_chars"] < len(segs[0]["target_text"])
    assert plan[0]["placed_end"] <= plan[1]["placed_start"] - 0.05
