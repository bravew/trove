"""Unit tests for ASR sentence merging and paired (ref_audio, ref_text) extraction."""

from __future__ import annotations

import math
from pathlib import Path

from voicedub.audio_utils import wav_duration, write_wav
from voicedub.stages.asr import extract_paired_speaker_refs, merge_utterances


def test_merge_utterances_respects_punctuation_pauses_speakers_and_max_len() -> None:
    turns = [
        {"speaker": "SPEAKER_00", "start": 0.0, "end": 7.0},
        {"speaker": "SPEAKER_01", "start": 7.5, "end": 12.0},
    ]
    raw = [
        {"start": 0.2, "end": 1.6, "text": "Hello everyone,", "words": [{"word": "Hello", "start": 0.2, "end": 0.6}]},
        {"start": 1.75, "end": 3.4, "text": "welcome to VoiceDub.", "words": [{"word": "welcome", "start": 1.75, "end": 2.2}]},
        # After terminal period -> must NOT merge with next
        {"start": 3.5, "end": 5.0, "text": "Here is part one", "words": []},
        # Pause >= 0.50s -> must NOT merge
        {"start": 5.6, "end": 6.8, "text": "after a pause.", "words": []},
        # Speaker change -> must NOT merge
        {"start": 7.6, "end": 9.2, "text": "Thanks for watching!", "words": []},
    ]
    merged = merge_utterances(raw, turns, max_utterance_sec=10.0, pause_split_sec=0.50)
    assert len(merged) == 4
    assert merged[0]["text"] == "Hello everyone, welcome to VoiceDub."
    assert merged[0]["start"] == 0.2
    assert merged[0]["end"] == 3.4
    assert merged[0]["speaker"] == "SPEAKER_00"
    assert len(merged[0]["words"]) == 2
    assert merged[1]["text"] == "Here is part one"
    assert merged[2]["text"] == "after a pause."
    assert merged[3]["speaker"] == "SPEAKER_01"


def test_merge_utterances_joins_cjk_without_extra_space() -> None:
    turns = [{"speaker": "SPEAKER_00", "start": 0.0, "end": 5.0}]
    raw = [
        {"start": 0.1, "end": 1.2, "text": "欢迎来到", "words": []},
        {"start": 1.3, "end": 2.5, "text": "语音配音系统。", "words": []},
    ]
    merged = merge_utterances(raw, turns)
    assert len(merged) == 1
    assert merged[0]["text"] == "欢迎来到语音配音系统。"


def test_extract_paired_speaker_refs_writes_wav_and_ref_text(tmp_path: Path) -> None:
    sr = 48000
    samples = [0.25 * math.sin(2.0 * math.pi * 160.0 * (i / sr)) for i in range(int(7.0 * sr))]
    vocals = tmp_path / "vocals.wav"
    write_wav(vocals, samples, sample_rate=sr, channels=1)

    merged_segs = [
        {"id": "seg_001", "speaker": "SPEAKER_00", "start": 0.2, "end": 1.4, "text": "Short line."},
        {
            "id": "seg_002",
            "speaker": "SPEAKER_00",
            "start": 1.6,
            "end": 6.4,
            "text": "This cleaner five-second line is ideal for voice cloning.",
        },
    ]
    manifest = {"diarizer": "energy", "speakers": [], "turns": []}
    refs_dir = tmp_path / "refs"
    casting = extract_paired_speaker_refs(vocals, merged_segs, manifest, refs_dir)

    assert "SPEAKER_00" in casting
    assert casting["SPEAKER_00"]["ref_text"] == "This cleaner five-second line is ideal for voice cloning."
    ref_wav = tmp_path / casting["SPEAKER_00"]["ref_audio"]
    assert ref_wav.exists()
    assert 4.5 <= wav_duration(ref_wav) <= 5.0
    assert manifest["speakers"][0]["ref_text"] == casting["SPEAKER_00"]["ref_text"]


def _make_words(tokens: list[str], start: float, step: float = 0.35, gap_after: dict[int, float] | None = None) -> list[dict]:
    out = []
    t = start
    gaps = gap_after or {}
    for idx, tok in enumerate(tokens):
        end = round(t + step, 3)
        out.append({"word": tok, "start": round(t, 3), "end": end})
        t = end + gaps.get(idx, 0.03)
    return out


def test_merge_utterances_repairs_mid_sentence_whisper_chunks() -> None:
    turns = [{"speaker": "SPEAKER_00", "start": 0.0, "end": 20.0}]
    w1 = _make_words(
        ["Two", "years", "ago", "I", "started", "planning", "my", "exit", "and", "to", "be"],
        start=1.0,
        step=0.48,
    )
    w2 = _make_words(
        ["honest", "it's", "worse", "since.", "In", "60", "days", "I'll", "wrap", "up", "my", "final"],
        start=6.7,
        step=0.45,
        gap_after={3: 0.42},
    )
    w3 = _make_words(
        ["tax", "return", "here", "in", "Canada."],
        start=13.0,
        step=0.45,
    )
    raw = [
        {"start": w1[0]["start"], "end": w1[-1]["end"], "text": " ".join(w["word"] for w in w1), "words": w1},
        {"start": w2[0]["start"], "end": w2[-1]["end"], "text": " ".join(w["word"] for w in w2), "words": w2},
        {"start": w3[0]["start"], "end": w3[-1]["end"], "text": " ".join(w["word"] for w in w3), "words": w3},
    ]
    merged = merge_utterances(raw, turns, max_utterance_sec=10.0)
    assert len(merged) == 2
    assert merged[0]["text"] == "Two years ago I started planning my exit and to be honest it's worse since."
    assert merged[1]["text"] == "In 60 days I'll wrap up my final tax return here in Canada."


def test_merge_utterances_preserves_long_ambient_pause_between_sentences() -> None:
    turns = [{"speaker": "SPEAKER_00", "start": 0.0, "end": 12.0}]
    w1 = _make_words(["Look", "at", "that."], start=1.0, step=0.45)
    w2 = _make_words(["What", "a", "mess."], start=3.6, step=0.45)  # 1.22s ambient gap
    raw = [
        {"start": w1[0]["start"], "end": w1[-1]["end"], "text": "Look at that.", "words": w1},
        {"start": w2[0]["start"], "end": w2[-1]["end"], "text": "What a mess.", "words": w2},
    ]
    merged = merge_utterances(raw, turns, long_pause_split_sec=0.75)
    assert len(merged) == 2
    assert merged[0]["text"] == "Look at that."
    assert merged[1]["text"] == "What a mess."
