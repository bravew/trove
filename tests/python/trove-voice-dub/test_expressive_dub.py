"""Unit tests for v0.3 expressive emotion refs, prosody, pauses, and silence-first alignment."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from voicedub.audio_utils import (
    compress_internal_silences,
    normalize_and_gain_samples,
    read_wav_mono,
    slice_rms_dbfs,
    write_wav,
)
from voicedub.schemas import DubConfig, save_json
from voicedub.stages.align import run_align
from voicedub.stages.asr import (
    extract_internal_pauses,
    extract_segment_prosody,
    extract_segment_refs,
    split_segment_on_long_pauses,
)
from voicedub.stages.mix import recover_ambient_bed, run_mix
from voicedub.stages.qa import run_qa
from voicedub.stages.tts import run_tts


def test_extract_internal_pauses() -> None:
    words = [
        {"word": "Quietly,", "start": 0.2, "end": 0.8},
        {"word": "let", "start": 1.4, "end": 1.6},
        {"word": "me", "start": 1.65, "end": 1.8},
        {"word": "share.", "start": 2.2, "end": 2.7},
    ]
    pauses = extract_internal_pauses(words, min_pause_sec=0.35)
    assert len(pauses) == 2
    assert pauses[0]["after_word"] == "Quietly,"
    assert pauses[0]["duration_sec"] == 0.6
    assert pauses[1]["after_word"] == "me"
    assert pauses[1]["duration_sec"] == 0.4


def test_extract_segment_prosody_and_refs(tmp_path: Path) -> None:
    sr = 48000
    dur = 9.5
    samples: list[float] = []
    for i in range(int(dur * sr)):
        t = i / float(sr)
        if 0.2 <= t <= 3.2:  # 3.0s soft
            samples.append(0.05 * math.sin(2.0 * math.pi * 180.0 * t))
        elif 3.5 <= t <= 6.5:  # 3.0s normal
            samples.append(0.18 * math.sin(2.0 * math.pi * 180.0 * t))
        elif 6.8 <= t <= 8.0:  # 1.2s emphatic (too short for segment ref)
            samples.append(0.55 * math.sin(2.0 * math.pi * 220.0 * t))
        else:
            samples.append(0.0)

    vocals = tmp_path / "vocals.wav"
    write_wav(vocals, samples, sample_rate=sr, channels=1)

    segs = [
        {"id": "seg_001", "speaker": "SPEAKER_00", "start": 0.2, "end": 3.2, "text": "Soft line here."},
        {"id": "seg_002", "speaker": "SPEAKER_00", "start": 3.5, "end": 6.5, "text": "Normal line here."},
        {"id": "seg_003", "speaker": "SPEAKER_00", "start": 6.8, "end": 8.0, "text": "Loud!"},
    ]
    prosody = extract_segment_prosody(vocals, segs)
    assert prosody["seg_001"]["energy_tag"] == "soft"
    assert prosody["seg_002"]["energy_tag"] == "normal"
    assert prosody["seg_003"]["energy_tag"] == "emphatic"

    seg_refs = extract_segment_refs(vocals, segs, tmp_path / "refs")
    assert seg_refs["seg_001"]["eligible"] is True
    assert seg_refs["seg_002"]["eligible"] is True
    assert seg_refs["seg_003"]["eligible"] is False  # < 2.5s
    assert (tmp_path / seg_refs["seg_001"]["audio"]).exists()


def test_compress_internal_silences_and_gain_clamp() -> None:
    sr = 48000
    tone = [0.25 * math.sin(2.0 * math.pi * 220.0 * (i / sr)) for i in range(int(0.8 * sr))]
    pause = [0.0] * int(0.8 * sr)
    buf = tone + pause + tone

    compressed, reduced = compress_internal_silences(buf, sr, target_reduction_sec=0.35)
    assert reduced >= 0.30
    assert len(compressed) < len(buf)

    scaled, gain_applied = normalize_and_gain_samples(
        tone, target_dbfs=-20.0, rel_gain_db=9.0, max_abs_gain_db=3.5
    )
    assert gain_applied == 3.5
    assert -18.5 <= slice_rms_dbfs(scaled, sr, 0.0, 0.8) <= -14.5


def test_ref_mode_auto_and_underfill_qa_warning(tmp_path: Path) -> None:
    sr = 48000
    dur = 6.0
    silence_src = [0.02 * math.sin(2.0 * math.pi * 220.0 * (i / sr)) for i in range(int(dur * sr))]
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir(parents=True)
    write_wav(audio_dir / "bgm.wav", silence_src, sample_rate=sr, channels=2)
    write_wav(audio_dir / "vocals.wav", silence_src, sample_rate=sr, channels=2)

    refs_dir = tmp_path / "refs"
    refs_dir.mkdir(parents=True)
    write_wav(refs_dir / "SPEAKER_00.wav", silence_src[: sr * 3], sample_rate=24000, channels=1)
    write_wav(refs_dir / "seg_001.wav", silence_src[: sr * 3], sample_rate=24000, channels=1)
    write_wav(refs_dir / "seg_002.wav", silence_src[: sr * 1], sample_rate=24000, channels=1)

    save_json(
        tmp_path / "dub.json",
        DubConfig(
            source_media=str(audio_dir / "bgm.wav"),
            source_duration_sec=dur,
            source_language="en",
            target_language="zh",
            mode="full-dub",
        ).to_dict(),
    )
    save_json(
        tmp_path / "speakers.json",
        {
            "diarizer": "energy",
            "speakers": [{"id": "SPEAKER_00", "ref_audio": "refs/SPEAKER_00.wav", "ref_text": "Global ref."}],
            "turns": [],
        },
    )
    save_json(
        tmp_path / "translation.json",
        {
            "source_language": "en",
            "target_language": "zh",
            "glossary": {},
            "speaker_casting": {
                "SPEAKER_00": {"ref_audio": "refs/SPEAKER_00.wav", "ref_text": "Global ref."}
            },
            "segments": [
                {
                    "id": "seg_001",
                    "speaker": "SPEAKER_00",
                    "start": 0.2,
                    "end": 4.2,  # 4.0s slot, very short target text -> triggers underfill warning
                    "slot_sec": 4.0,
                    "source_text": "Long source sentence here.",
                    "target_text": "好。",
                    "prosody": {"energy_rel_db": -2.8, "energy_tag": "soft"},
                    "segment_ref": {
                        "audio": "refs/seg_001.wav",
                        "text": "Long source sentence here.",
                        "eligible": True,
                    },
                },
                {
                    "id": "seg_002",
                    "speaker": "SPEAKER_00",
                    "start": 4.4,
                    "end": 5.6,
                    "slot_sec": 1.2,
                    "source_text": "Short!",
                    "target_text": "快点！",
                    "prosody": {"energy_rel_db": 2.9, "energy_tag": "emphatic"},
                    "segment_ref": {
                        "audio": "refs/seg_002.wav",
                        "text": "Short!",
                        "eligible": False,
                    },
                },
            ],
        },
    )

    tts_res = run_tts(project_dir=tmp_path, backend="mock", ref_mode="auto")
    assert tts_res["ref_mode"] == "auto"
    manifest = (tmp_path / "tts-manifest.json").read_text(encoding="utf-8")
    assert '"ref_used": "segment"' in manifest
    assert '"ref_used": "speaker"' in manifest

    run_align(project_dir=tmp_path)
    run_mix(project_dir=tmp_path, out_path=tmp_path / "out.m4a", keep_original_track=False)
    qa_res = run_qa(project_dir=tmp_path, video_path=tmp_path / "out.m4a")
    report = qa_res["report"]
    assert report["metrics"]["segment_ref_count"] == 1
    assert any(w["id"] == "seg_001" and w["type"] == "underfill" for w in report["warnings"])
    coverage = next(c for c in report["checks"] if c["name"] == "speech_coverage")
    assert coverage["passed"] is False
    assert report["passed"] is False


def test_split_segment_on_long_pauses() -> None:
    seg = {
        "speaker": "SPEAKER_00",
        "start": 61.46,
        "end": 66.98,
        "text": "control inflation. Let's look at why.",
        "words": [
            {"word": "control", "start": 61.46, "end": 61.90},
            {"word": "inflation.", "start": 61.90, "end": 62.42},
            {"word": "Let's", "start": 63.64, "end": 64.10},
            {"word": "look", "start": 64.10, "end": 64.35},
            {"word": "at", "start": 64.35, "end": 64.50},
            {"word": "why.", "start": 64.50, "end": 64.90},
        ],
    }
    parts = split_segment_on_long_pauses(seg, pause_threshold_sec=0.75)
    assert len(parts) == 2
    assert parts[0]["text"] == "control inflation."
    assert parts[0]["end"] == 62.42
    assert parts[1]["text"] == "Let's look at why."
    assert parts[1]["start"] == 63.64


def test_recover_ambient_bed_restores_outdoor_gap(tmp_path: Path) -> None:
    sr = 48000
    dur = 4.0
    src_samples: list[float] = []
    bgm_samples: list[float] = []
    for i in range(int(dur * sr)):
        t = i / float(sr)
        if 0.2 <= t <= 1.2 or 2.6 <= t <= 3.7:
            # Speech + light breeze in source; stripped in bgm
            src_samples.append(0.30 * math.sin(2.0 * math.pi * 160.0 * t))
            bgm_samples.append(0.0)
        elif 1.35 <= t <= 2.45:
            # Non-speech ambient gap (geese honk in source, swallowed by Demucs in bgm)
            src_samples.append(0.08 * math.sin(2.0 * math.pi * 440.0 * t))
            bgm_samples.append(0.0)
        else:
            src_samples.append(0.01 * math.sin(2.0 * math.pi * 90.0 * t))
            bgm_samples.append(0.0)

    src_wav = tmp_path / "source.wav"
    bgm_wav = tmp_path / "bgm.wav"
    out_wav = tmp_path / "bgm-recovered.wav"
    write_wav(src_wav, src_samples, sample_rate=sr, channels=2)
    write_wav(bgm_wav, bgm_samples, sample_rate=sr, channels=2)

    transcript = {
        "segments": [
            {"id": "seg_001", "start": 0.2, "end": 1.2, "words": [{"start": 0.2, "end": 1.2}]},
            {"id": "seg_002", "start": 2.6, "end": 3.7, "words": [{"start": 2.6, "end": 3.7}]},
        ]
    }
    res = recover_ambient_bed(src_wav, bgm_wav, transcript, out_wav)
    assert res["recovered"] is True

    r_sr, r_samples = read_wav_mono(out_wav)
    gap_db = slice_rms_dbfs(r_samples, r_sr, 1.5, 2.3)
    speech_db = slice_rms_dbfs(r_samples, r_sr, 0.3, 1.1)
    assert gap_db > -28.0  # Geese/ambient restored
    assert speech_db < -35.0  # English speech NOT leaked into bed


def test_mlx_voice_design_requires_no_real_speaker_consent(tmp_path: Path, monkeypatch) -> None:
    from voicedub.schemas import load_json, save_json
    from voicedub.stages import tts as tts_stage

    save_json(tmp_path / "dub.json", {"target_language": "zh", "voice_cloning_consent": False})
    save_json(
        tmp_path / "translation.json",
        {
            "source_language": "en",
            "target_language": "zh",
            "speaker_casting": {"SPEAKER_00": {"ref_audio": "refs/SPEAKER_00.wav", "ref_text": "orig"}},
            "segments": [
                {
                    "id": "seg_001",
                    "speaker": "SPEAKER_00",
                    "start": 0.2,
                    "end": 3.2,
                    "slot_sec": 3.0,
                    "source_text": "Hello world.",
                    "target_text": "你好，今天随便聊聊。",
                }
            ],
        },
    )

    def fake_worker(design_model: str, base_model: str, synthetic_refs: list, jobs: list, hw: dict) -> None:
        sr = 48000
        samples = [0.2 * math.sin(2.0 * math.pi * 140.0 * (i / sr)) for i in range(sr)]
        for r in synthetic_refs:
            Path(r["out"]).parent.mkdir(parents=True, exist_ok=True)
            write_wav(Path(r["out"]), samples, sample_rate=sr, channels=1)
        for j in jobs:
            write_wav(Path(j["clip_path"]), samples, sample_rate=sr, channels=1)

    monkeypatch.setattr(tts_stage, "_run_voice_design_batch", fake_worker)
    res = run_tts(project_dir=tmp_path, backend="mlx-voice-design", consent_confirmed=False)
    assert res["backend"] == "mlx-voice-design"
    manifest = load_json(tmp_path / "tts-manifest.json")
    assert manifest["segments"][0]["ref_used"] == "synthetic"
    assert manifest["segments"][0]["ref_audio_path"].startswith("refs/synthetic_SPEAKER_00_normal_")
    assert tts_stage.EDGE_VOICE_CATALOG["zh"][0] == "zh-CN-YunjianNeural"
    assert "叹气" not in tts_stage._default_instruct("soft", "zh")


def _voice_design_project(tmp_path: Path, casting: dict) -> None:
    from voicedub.schemas import save_json

    def seg(i: int, spk: str, tag: str, text: str) -> dict:
        return {
            "id": f"seg_00{i}",
            "speaker": spk,
            "start": float(i),
            "end": float(i) + 0.9,
            "target_text": text,
            "prosody": {"energy_tag": tag},
        }

    save_json(tmp_path / "dub.json", {"target_language": "zh"})
    save_json(
        tmp_path / "translation.json",
        {
            "target_language": "zh",
            "speaker_casting": casting,
            "segments": [
                seg(1, "SPEAKER_00", "normal", "你好。"),
                seg(2, "SPEAKER_00", "emphatic", "该死的你！"),
                seg(3, "SPEAKER_01", "normal", "我不知道。"),
            ],
        },
    )


def _run_voice_design(tmp_path: Path, monkeypatch) -> list[dict]:
    from voicedub.stages import tts as tts_stage

    captured: list[dict] = []

    def fake_worker(design_model: str, base_model: str, synthetic_refs: list, jobs: list, hw: dict) -> None:
        captured[:] = synthetic_refs
        samples = [0.2 * math.sin(2.0 * math.pi * 140.0 * (i / 48000)) for i in range(48000)]
        for r in synthetic_refs:
            write_wav(Path(r["out"]), samples, sample_rate=48000, channels=1)
        for j in jobs:
            write_wav(Path(j["clip_path"]), samples, sample_rate=48000, channels=1)

    monkeypatch.setattr(tts_stage, "_run_voice_design_batch", fake_worker)
    run_tts(project_dir=tmp_path, backend="mlx-voice-design")
    return captured


def test_voice_design_clones_each_line_from_a_reference_in_its_own_energy(tmp_path: Path, monkeypatch) -> None:
    # Base cloning ignores `instruct`, so an angry line cloned from a calm
    # reference comes out calm. The emphatic line must get its own reference.
    from voicedub.schemas import load_json

    _voice_design_project(tmp_path, {})
    refs = _run_voice_design(tmp_path, monkeypatch)
    by_id = {s["id"]: s for s in load_json(tmp_path / "tts-manifest.json")["segments"]}

    assert by_id["seg_001"]["energy_tag"] == "normal"
    assert by_id["seg_002"]["energy_tag"] == "emphatic"
    assert by_id["seg_001"]["ref_audio_path"] != by_id["seg_002"]["ref_audio_path"]
    emphatic = next(r for r in refs if "_emphatic_" in r["out"])
    normal = next(r for r in refs if r["speaker"] == "SPEAKER_00" and "_normal_" in r["out"])
    assert emphatic["text"] != normal["text"]
    assert "激动" in emphatic["instruct"]
    assert len(refs) == 3  # (SPEAKER_00, normal), (SPEAKER_00, emphatic), (SPEAKER_01, normal)


def test_voice_design_gives_uncast_speakers_different_voices(tmp_path: Path, monkeypatch) -> None:
    _voice_design_project(tmp_path, {})
    refs = _run_voice_design(tmp_path, monkeypatch)
    spk0 = next(r for r in refs if r["speaker"] == "SPEAKER_00" and "_normal_" in r["out"])
    spk1 = next(r for r in refs if r["speaker"] == "SPEAKER_01")
    assert spk0["instruct"] != spk1["instruct"]
    assert "户外" not in spk0["instruct"]


def test_editing_a_voice_design_redesigns_instead_of_reusing_the_old_reference(
    tmp_path: Path, monkeypatch
) -> None:
    from voicedub.schemas import load_json

    _voice_design_project(tmp_path, {"SPEAKER_01": {"voice_design": "一位七十岁的女性，声音清亮。"}})
    _run_voice_design(tmp_path, monkeypatch)
    first = {s["id"]: s["ref_audio_path"] for s in load_json(tmp_path / "tts-manifest.json")["segments"]}

    _voice_design_project(tmp_path, {"SPEAKER_01": {"voice_design": "一位三十岁的女性，声音低沉。"}})
    refs = _run_voice_design(tmp_path, monkeypatch)
    second = {s["id"]: s["ref_audio_path"] for s in load_json(tmp_path / "tts-manifest.json")["segments"]}

    assert second["seg_003"] != first["seg_003"]
    assert any("三十岁" in r["instruct"] for r in refs)
    assert second["seg_001"] == first["seg_001"]  # unchanged speaker keeps its cached reference


def test_stored_consent_does_not_authorize_a_later_cloning_run(tmp_path: Path) -> None:
    save_json(tmp_path / "dub.json", {"target_language": "zh", "voice_cloning_consent": True})
    save_json(
        tmp_path / "translation.json",
        {
            "target_language": "zh",
            "segments": [
                {"id": "seg_001", "speaker": "SPEAKER_00", "start": 0.0, "end": 2.0, "target_text": "你好。"}
            ],
        },
    )
    with pytest.raises(PermissionError, match="--consent-confirmed"):
        run_tts(project_dir=tmp_path, backend="mlx-audio", only=["seg_001"])
