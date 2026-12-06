"""Tests for pacing, per-speaker tracks, speech coverage, and voice-lock helpers."""

from __future__ import annotations

import math
from pathlib import Path

from voicedub.audio_utils import active_spans, silent_dub_gaps, write_wav
from voicedub.stages.align import compute_slot_plan, distribute_on_islands
from voicedub.stages.voicecheck import drifting_clips, timbre_distance

SR = 16000


def _tone(sec: float, amp: float = 0.3) -> list[float]:
    return [amp * math.sin(2 * math.pi * 180 * i / SR) for i in range(int(sec * SR))]


def _silence(sec: float) -> list[float]:
    return [0.0] * int(sec * SR)


def test_active_spans_follow_real_pauses_not_asr_words() -> None:
    samples = _tone(2.0) + _silence(0.9) + _tone(1.5) + _silence(0.2) + _tone(1.0)
    spans = active_spans(samples, SR, 0.0, len(samples) / SR, min_pause_sec=0.45)
    # The 0.9 s pause splits; the 0.2 s breath does not.
    assert len(spans) == 2
    assert abs(spans[0][1] - 2.0) < 0.1
    assert abs(spans[1][0] - 2.9) < 0.1


def test_silent_dub_gaps_flag_mouth_moving_without_speech() -> None:
    src = _tone(6.0)
    dub = _tone(2.0) + _silence(4.0)  # dub ends 4 s before the speaker does
    gaps = silent_dub_gaps(src, SR, dub, SR, min_gap_sec=1.0)
    assert len(gaps) == 1
    assert 3.8 <= gaps[0][1] - gaps[0][0] <= 4.2


def test_pacing_slows_a_dub_that_ends_far_before_the_speaker() -> None:
    segs = [
        {
            "id": "seg_001",
            "speaker": "SPEAKER_00",
            "start": 0.0,
            "end": 11.0,
            "speech_sec": 10.0,
            "target_text": "x",
        }
    ]
    plan = compute_slot_plan(segs, {"seg_001": 6.0}, total_duration_sec=12.0)
    assert plan[0]["pacing_slowdown"] is True
    assert plan[0]["applied_tempo"] == 0.85  # bounded by min_tempo
    assert plan[0]["placed_end"] > 6.0


def test_pacing_leaves_a_well_filled_dub_alone() -> None:
    segs = [
        {"id": "seg_001", "speaker": "SPEAKER_00", "start": 0.0, "end": 6.0, "speech_sec": 5.0, "target_text": "x"}
    ]
    plan = compute_slot_plan(segs, {"seg_001": 4.8}, total_duration_sec=7.0)
    assert plan[0]["applied_tempo"] == 1.0


def test_other_speaker_talking_over_does_not_squeeze_the_dub() -> None:
    segs = [
        {"id": "seg_001", "speaker": "SPEAKER_00", "start": 0.0, "end": 4.0, "target_text": "a"},
        # SPEAKER_01 starts at 3.0 while SPEAKER_00 is still talking: a real overlap.
        {"id": "seg_002", "speaker": "SPEAKER_01", "start": 3.0, "end": 5.0, "target_text": "b"},
    ]
    plan = compute_slot_plan(segs, {"seg_001": 4.0, "seg_002": 2.0}, total_duration_sec=8.0)
    assert plan[0]["applied_tempo"] == 1.0
    assert plan[0]["placed_end"] == 4.0  # not truncated at 3.0


def test_same_speaker_next_line_is_still_a_hard_limit() -> None:
    segs = [
        {"id": "seg_001", "speaker": "SPEAKER_00", "start": 0.0, "end": 2.0, "target_text": "a"},
        {"id": "seg_002", "speaker": "SPEAKER_00", "start": 2.1, "end": 4.0, "target_text": "b"},
    ]
    plan = compute_slot_plan(segs, {"seg_001": 3.2, "seg_002": 1.0}, total_duration_sec=6.0)
    assert plan[0]["placed_end"] <= 2.1 - 0.05


def test_distribute_on_islands_puts_phrases_where_the_speaker_speaks() -> None:
    clip = _tone(1.5) + _silence(0.25) + _tone(1.5) + _silence(0.25) + _tone(2.0)
    islands = [(10.0, 12.0), (13.0, 15.0), (16.5, 19.5)]
    pieces = distribute_on_islands(clip, SR, islands)
    assert pieces is not None and len(pieces) == 3
    assert [round(p[0], 1) for p in pieces] == [10.0, 13.0, 16.5]


def test_distribute_returns_none_without_internal_pauses() -> None:
    assert distribute_on_islands(_tone(4.0), SR, [(0.0, 2.0), (3.0, 5.0)]) is None


def test_voice_lock_flags_the_clip_that_drifted() -> None:
    dists = {"a": 3.1, "b": 3.4, "c": 3.0, "d": 3.3, "e": 7.9}
    assert drifting_clips(dists) == ["e"]
    assert drifting_clips({"a": 3.1, "b": 3.4}) == []


def test_timbre_distance_is_zero_for_identical_spectra() -> None:
    v = [float(i % 5) for i in range(40)]
    assert timbre_distance(v, v) == 0.0
    assert timbre_distance(None, v) == float("inf")


def test_per_speaker_tracks_written_and_overlap_reported(tmp_path: Path) -> None:
    from voicedub.schemas import load_json, save_json
    from voicedub.stages.align import run_align

    write_wav(tmp_path / "segments" / "seg_001.wav", _tone(3.0) * 3, sample_rate=SR * 3, channels=1)
    write_wav(tmp_path / "segments" / "seg_002.wav", _tone(2.0) * 3, sample_rate=SR * 3, channels=1)
    save_json(tmp_path / "dub.json", {"source_duration_sec": 8.0, "target_language": "zh"})
    seg = lambda i, spk, s, e: {  # noqa: E731
        "id": f"seg_00{i}",
        "speaker": spk,
        "start": s,
        "end": e,
        "target_text": "x",
        "prosody": {"energy_rel_db": 0.0},
    }
    save_json(
        tmp_path / "translation.json",
        {"segments": [seg(1, "SPEAKER_00", 0.5, 3.5), seg(2, "SPEAKER_01", 2.5, 4.5)]},
    )
    save_json(
        tmp_path / "tts-manifest.json",
        {
            "segments": [
                {"id": "seg_001", "audio_path": "segments/seg_001.wav"},
                {"id": "seg_002", "audio_path": "segments/seg_002.wav"},
            ]
        },
    )
    res = run_align(project_dir=tmp_path)
    assert set(res["speaker_tracks"]) == {"SPEAKER_00", "SPEAKER_01"}
    assert (tmp_path / "audio" / "dialogue-SPEAKER_00.wav").exists()
    assert (tmp_path / "audio" / "dialogue-SPEAKER_01.wav").exists()
    timeline = load_json(tmp_path / "timeline.json")
    assert timeline["cross_speaker_overlap_sec"] > 0.4


def _keep_source_project(tmp_path: Path, keep_source: list | None, mode: str = "full-dub") -> None:
    from voicedub.schemas import save_json

    # Speech at 0.5-3.5 s is dubbed; a 2.5 s non-verbal shout at 4.5-7.0 s is not.
    vocals = _silence(0.5) + _tone(3.0) + _silence(1.0) + _tone(2.5, amp=0.4) + _silence(1.0)
    write_wav(tmp_path / "audio" / "vocals.wav", vocals, sample_rate=SR, channels=2)
    write_wav(tmp_path / "segments" / "seg_001.wav", _tone(3.0) * 3, sample_rate=SR * 3, channels=1)
    save_json(tmp_path / "dub.json", {"source_duration_sec": 8.0, "target_language": "zh", "mode": mode})
    translation = {
        "segments": [
            {
                "id": "seg_001",
                "speaker": "SPEAKER_00",
                "start": 0.5,
                "end": 3.5,
                "target_text": "x",
                "prosody": {"energy_rel_db": 0.0},
            }
        ]
    }
    if keep_source is not None:
        translation["keep_source"] = keep_source
    save_json(tmp_path / "translation.json", translation)
    save_json(
        tmp_path / "tts-manifest.json",
        {"segments": [{"id": "seg_001", "audio_path": "segments/seg_001.wav"}]},
    )


def _coverage_gaps(tmp_path: Path) -> list:
    from voicedub.audio_utils import read_wav_mono

    v_sr, vocals = read_wav_mono(tmp_path / "audio" / "vocals.wav")
    d_sr, dub = read_wav_mono(tmp_path / "audio" / "dialogue-dub.wav")
    return silent_dub_gaps(vocals, v_sr, dub, d_sr, min_gap_sec=2.0)


def test_unkept_non_verbal_vocal_is_a_coverage_gap(tmp_path: Path) -> None:
    from voicedub.stages.align import run_align

    _keep_source_project(tmp_path, None)
    run_align(project_dir=tmp_path)
    assert _coverage_gaps(tmp_path)
    assert not (tmp_path / "audio" / "source-kept.wav").exists()


def test_keep_source_lays_the_original_vocal_into_the_dialogue_track(tmp_path: Path) -> None:
    from voicedub.audio_utils import read_wav_mono, slice_rms_dbfs
    from voicedub.schemas import load_json
    from voicedub.stages.align import run_align

    _keep_source_project(tmp_path, [{"start": 4.4, "end": 7.1, "reason": "shout, no words"}])
    res = run_align(project_dir=tmp_path)
    assert res["keep_source"] == [{"start": 4.4, "end": 7.1, "reason": "shout, no words"}]
    assert set(res["speaker_tracks"]) == {"SPEAKER_00"}  # kept audio is not a speaker
    assert _coverage_gaps(tmp_path) == []
    sr, kept = read_wav_mono(tmp_path / "audio" / "source-kept.wav")
    assert slice_rms_dbfs(kept, sr, 5.0, 6.5) > -20.0
    assert slice_rms_dbfs(kept, sr, 1.0, 3.0) < -80.0  # dubbed speech never leaks
    assert load_json(tmp_path / "timeline.json")["keep_source"] == res["keep_source"]


def test_keep_source_is_ignored_in_voiceover_mode(tmp_path: Path) -> None:
    from voicedub.stages.align import run_align

    _keep_source_project(tmp_path, [{"start": 4.4, "end": 7.1, "reason": "shout"}], mode="voiceover")
    assert run_align(project_dir=tmp_path)["keep_source"] == []


def test_keep_source_rejects_ranges_that_would_leak_original_words() -> None:
    from voicedub.schemas import parse_keep_source

    translation = {
        "segments": [{"id": "seg_001", "start": 0.5, "end": 3.5}],
        "keep_source": [
            {"start": 3.0, "end": 4.0, "reason": "laugh"},  # overlaps seg_001
            {"start": 5.0, "end": 6.0},  # no reason
            {"start": 7.5, "end": 9.0, "reason": "gasp"},  # past the end
        ],
    }
    _, errors = parse_keep_source(translation, duration_sec=8.0)
    assert any("overlaps dubbed line seg_001" in e for e in errors)
    assert any("needs a reason" in e for e in errors)
    assert any("keep_source[2]" in e for e in errors)
    assert parse_keep_source({"segments": []}, duration_sec=8.0) == ([], [])
