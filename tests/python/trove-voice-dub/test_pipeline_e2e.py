"""End-to-end 6-stage CLI test on synthetic 2-speaker MP4."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from voicedub.audio_utils import probe_media
from voicedub.cli import main
from voicedub.schemas import load_json, save_json


def test_full_pipeline_e2e_and_partial_patch(two_speaker_mp4: Path, tmp_path: Path) -> None:
    proj = tmp_path / "dub-proj"

    # Stage 1: prepare (force voiceover + energy diarizer so test is self-contained without optional ML)
    rc = main(
        [
            "prepare",
            "--input",
            str(two_speaker_mp4),
            "--out",
            str(proj),
            "--target-lang",
            "es",
            "--mode",
            "full-dub",
            "--separator",
            "voiceover",
            "--diarizer",
            "energy",
            "--speakers",
            "2",
        ]
    )
    assert rc == 0
    assert (proj / "dub.json").exists()
    assert (proj / "speakers.json").exists()
    speakers_doc = load_json(proj / "speakers.json")
    assert len(speakers_doc["speakers"]) == 2
    for spk in speakers_doc["speakers"]:
        assert (proj / spk["ref_audio"]).exists()

    # Stage 2: asr (mock backend deriving segments from detected speaker turns + paired ref_text)
    rc = main(["asr", "--dir", str(proj), "--backend", "mock", "--language", "en"])
    assert rc == 0
    assert (proj / "transcript.json").exists()
    assert (proj / "source.srt").exists()
    speakers_after_asr = load_json(proj / "speakers.json")
    assert all(s.get("ref_text") for s in speakers_after_asr["speakers"])

    # Stage 3: populate idiomatic translation within budget & validate
    trans = load_json(proj / "translation.json")
    assert all(v.get("ref_text") for v in trans["speaker_casting"].values())
    assert len(trans["segments"]) >= 2
    for idx, seg in enumerate(trans["segments"], start=1):
        phrase = f"Línea corta {idx}. "
        goal = int(seg.get("target_char_goal") or len(phrase))
        seg["target_text"] = (phrase * (goal // len(phrase) + 1))[: max(len(phrase), goal)].strip()
    save_json(proj / "translation.json", trans)

    rc = main(["validate", "--dir", str(proj)])
    assert rc == 0
    assert (proj / "target.srt").exists()
    assert (proj / "bilingual.srt").exists()
    bilingual_txt = (proj / "bilingual.srt").read_text(encoding="utf-8")
    assert "Línea corta 1." in bilingual_txt
    assert "Sample line 1" in bilingual_txt

    # Verify cloning consent gate refuses unconfirmed cloning backend
    with pytest.raises(SystemExit) if False else (
        # cli.main catches PermissionError and returns 1
        _noop_ctx()
    ):
        pass
    rc_consent = main(["tts", "--dir", str(proj), "--backend", "mlx-audio"])
    assert rc_consent == 1

    # Stage 4: synthesize all segments with mock backend
    rc = main(["tts", "--dir", str(proj), "--backend", "mock"])
    assert rc == 0
    manifest = load_json(proj / "tts-manifest.json")
    assert len(manifest["segments"]) == len(trans["segments"])

    # Verify --only partial re-synthesis touches only target segment
    first_seg = manifest["segments"][0]["id"]
    second_seg = manifest["segments"][1]["id"]
    seg1_mtime_before = (proj / "segments" / f"{first_seg}.wav").stat().st_mtime_ns
    rc = main(["tts", "--dir", str(proj), "--backend", "mock", "--only", second_seg])
    assert rc == 0
    seg1_mtime_after = (proj / "segments" / f"{first_seg}.wav").stat().st_mtime_ns
    assert seg1_mtime_before == seg1_mtime_after

    # Stage 5: align
    rc = main(["align", "--dir", str(proj)])
    assert rc == 0
    timeline = load_json(proj / "timeline.json")
    assert timeline["outliers_count"] == 0
    assert (proj / "audio" / "dialogue-dub.wav").exists()

    # Optional v0.3 lipsync hook check
    rc = main(["lipsync", "--dir", str(proj)])
    assert rc == 0

    # Stage 6: mix (multi-track MP4: Track 1 = Dubbed, Track 2 = Original) + qa
    rc = main(["mix", "--dir", str(proj), "--subtitles", "soft"])
    assert rc == 0
    assert (proj / "out.mp4").exists()
    assert (proj / "CREDITS.txt").exists()

    out_probe = probe_media(proj / "out.mp4")
    assert len(out_probe["audio_tracks"]) == 2
    assert out_probe["audio_tracks"][0]["language"] == "spa"
    assert out_probe["audio_tracks"][1]["language"] == "eng"

    rc = main(["qa", "--dir", str(proj)])
    assert rc == 0
    report = json.loads((proj / "qa" / "qa-report.json").read_text(encoding="utf-8"))
    assert report["passed"] is True
    assert report["metrics"]["audio_track_count"] == 2
    assert all(c["passed"] for c in report["checks"])

    sheet_path = proj / "qa" / "timeline-sheet.png"
    assert sheet_path.exists()
    with Image.open(sheet_path) as im:
        assert im.size == (1600, 900)


class _noop_ctx:
    def __enter__(self):
        return None

    def __exit__(self, *args):
        return False


def test_prepare_without_separation_downgrades_full_dub_to_voiceover(two_speaker_mp4: Path, tmp_path: Path) -> None:
    from voicedub.stages.prepare import run_prepare

    res = run_prepare(
        input_media=two_speaker_mp4,
        project_dir=tmp_path / "proj",
        mode="full-dub",
        separator="voiceover",
        diarizer="energy",
    )
    assert res["dub_config"]["mode"] == "voiceover"
    assert any("downgraded" in w for w in res["warnings"])


def test_prepare_auto_diarizer_falls_back_to_energy_when_pyannote_fails(
    two_speaker_mp4: Path, tmp_path: Path, monkeypatch
) -> None:
    from voicedub.stages import prepare as prepare_stage

    def broken_pyannote(*args, **kwargs):
        raise TypeError("from_pretrained() got an unexpected keyword argument 'use_auth_token'")

    monkeypatch.setenv("HF_TOKEN", "hf_test")
    monkeypatch.setattr(prepare_stage, "uv_available", lambda: True)
    monkeypatch.setattr(prepare_stage, "_diarize_pyannote", broken_pyannote)
    res = prepare_stage.run_prepare(
        input_media=two_speaker_mp4,
        project_dir=tmp_path / "proj",
        mode="voiceover",
        separator="voiceover",
        diarizer="auto",
    )
    assert res["dub_config"]["diarizer"] == "energy"
    assert res["turns_count"] > 0
    assert any("fell back to energy" in w for w in res["warnings"])

    with pytest.raises(TypeError):
        prepare_stage.run_prepare(
            input_media=two_speaker_mp4,
            project_dir=tmp_path / "proj2",
            mode="voiceover",
            separator="voiceover",
            diarizer="pyannote",
        )
