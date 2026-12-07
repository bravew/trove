"""Tests for translation validation, duration budgets, and SRT generation."""

from __future__ import annotations

from pathlib import Path

import pytest

from voicedub.schemas import DubConfig, save_json
from voicedub.stages.validate import run_validate


def _setup_project(proj: Path, target_text: str) -> None:
    cfg = DubConfig(
        source_media="/tmp/fake.mp4",
        source_duration_sec=4.0,
        source_language="en",
        target_language="es",
    )
    save_json(proj / "dub.json", cfg.to_dict())
    save_json(
        proj / "transcript.json",
        {
            "language": "en",
            "duration_sec": 4.0,
            "segments": [
                {"id": "seg_001", "speaker": "SPEAKER_00", "start": 0.5, "end": 2.0, "text": "Hello world"}
            ],
        },
    )
    save_json(
        proj / "translation.json",
        {
            "source_language": "en",
            "target_language": "es",
            "glossary": {},
            "speaker_casting": {},
            "segments": [
                {
                    "id": "seg_001",
                    "speaker": "SPEAKER_00",
                    "start": 0.5,
                    "end": 2.0,
                    "slot_sec": 1.5,
                    "source_text": "Hello world",
                    "target_text": target_text,
                }
            ],
        },
    )


def test_validate_passes_and_writes_srt(tmp_path: Path) -> None:
    _setup_project(tmp_path, "Hola mundo")
    res = run_validate(project_dir=tmp_path)
    assert res["valid"] is True
    assert res["warnings"] == []
    srt = (tmp_path / "target.srt").read_text(encoding="utf-8")
    assert "00:00:00,500 --> 00:00:02,000" in srt
    assert "Hola mundo" in srt


def test_validate_warns_when_exceeding_budget(tmp_path: Path) -> None:
    _setup_project(
        tmp_path,
        "Esta es una frase extremadamente larga que definitivamente no cabe en un segundo y medio.",
    )
    res = run_validate(project_dir=tmp_path)
    assert res["valid"] is True
    assert len(res["warnings"]) == 1
    assert res["warnings"][0]["id"] == "seg_001"


def test_validate_errors_on_empty_target_text(tmp_path: Path) -> None:
    _setup_project(tmp_path, "   ")
    with pytest.raises(ValueError, match="empty target_text"):
        run_validate(project_dir=tmp_path)


def test_srt_cue_numbers_stay_contiguous_when_a_segment_is_empty(tmp_path: Path) -> None:
    from voicedub.audio_utils import write_srt

    out = write_srt(
        [
            {"start": 0.0, "end": 1.0, "text": "a"},
            {"start": 1.0, "end": 2.0, "text": "  "},
            {"start": 2.0, "end": 3.0, "text": "c"},
        ],
        tmp_path / "x.srt",
    )
    blocks = out.read_text(encoding="utf-8").strip().split("\n\n")
    assert [b.splitlines()[0] for b in blocks] == ["1", "2"]


def test_validate_rejects_a_translation_left_over_from_an_earlier_asr_run(tmp_path: Path) -> None:
    save_json(tmp_path / "dub.json", {"target_language": "es"})
    save_json(
        tmp_path / "transcript.json",
        {"segments": [{"id": "seg_001", "start": 4.0, "end": 6.0, "text": "New sentence."}]},
    )
    save_json(
        tmp_path / "translation.json",
        {
            "target_language": "es",
            "segments": [
                {
                    "id": "seg_001",
                    "start": 0.5,
                    "end": 2.0,
                    "source_text": "Old sentence.",
                    "target_text": "Frase vieja.",
                }
            ],
        },
    )
    with pytest.raises(ValueError, match="no longer matches transcript.json"):
        run_validate(project_dir=tmp_path)
