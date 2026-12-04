"""Unit tests for deterministic slot alignment and bounded stretching."""

from __future__ import annotations

import math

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


def test_slight_overrun_that_fits_the_borrowed_pause_plays_at_natural_speed() -> None:
    # slot 0-2.0 s, next line at 3.0 s: a 2.01 s clip fits the borrowed pause and
    # must not be slowed down to fill it.
    segs = [
        {"id": "seg_001", "speaker": "SPEAKER_00", "start": 0.0, "end": 2.0, "target_text": "Line"},
        {"id": "seg_002", "speaker": "SPEAKER_00", "start": 3.0, "end": 4.0, "target_text": "Next"},
    ]
    plan = compute_slot_plan(segs, {"seg_001": 2.01, "seg_002": 0.5}, total_duration_sec=5.0)
    assert plan[0]["applied_tempo"] == 1.0
    assert plan[0]["placed_end"] == 2.01


def test_run_align_never_pastes_audio_past_the_planned_end(tmp_path) -> None:
    import array

    from voicedub.audio_utils import read_wav_mono, slice_rms_dbfs, write_wav
    from voicedub.schemas import load_json, save_json
    from voicedub.stages.align import run_align

    sr = 48000
    tone = [0.3 * math.sin(2.0 * math.pi * 200.0 * (i / sr)) for i in range(int(0.6 * sr))]
    write_wav(tmp_path / "clips" / "seg_001.wav", tone, sample_rate=sr, channels=1)
    write_wav(tmp_path / "clips" / "seg_002.wav", tone[: int(0.3 * sr)], sample_rate=sr, channels=1)
    save_json(tmp_path / "dub.json", {"source_duration_sec": 1.0})
    # seg_001 has 0.1 s of room before seg_002 at 0.15 s; its clip is 0.6 s long.
    save_json(
        tmp_path / "translation.json",
        {
            "segments": [
                {"id": "seg_001", "speaker": "S", "start": 0.0, "end": 0.1, "target_text": "x" * 40},
                {"id": "seg_002", "speaker": "S", "start": 0.15, "end": 0.45, "target_text": "y"},
            ]
        },
    )
    save_json(
        tmp_path / "tts-manifest.json",
        {
            "segments": [
                {"id": "seg_001", "audio_path": "clips/seg_001.wav"},
                {"id": "seg_002", "audio_path": "clips/seg_002.wav"},
            ]
        },
    )

    run_align(project_dir=tmp_path)

    timeline = load_json(tmp_path / "timeline.json")
    first, second = timeline["segments"]
    assert first["placed_end"] <= second["placed_start"]
    assert first["truncated_sec"] > 0
    out_sr, dialogue = read_wav_mono(tmp_path / "audio" / "dialogue-dub.wav")
    assert isinstance(dialogue, array.array)
    # Nothing between the first clip's end and the second clip's start.
    assert slice_rms_dbfs(dialogue, out_sr, first["placed_end"] + 0.005, second["placed_start"]) < -80.0
    assert not list((tmp_path / "segments_aligned").glob("*_pre.wav"))
