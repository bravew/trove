"""Unit tests for standalone sidecar audio-track and multi-language add-track output modes."""

from __future__ import annotations

from pathlib import Path

from voicedub.audio_utils import probe_media, run_ffmpeg
from voicedub.schemas import load_json, save_json
from voicedub.stages.align import run_align
from voicedub.stages.asr import run_asr
from voicedub.stages.mix import run_mix
from voicedub.stages.prepare import run_prepare
from voicedub.stages.qa import run_qa
from voicedub.stages.tts import run_tts
from voicedub.stages.validate import run_validate


def _make_sample_video(out_mp4: Path, duration: float = 3.0) -> None:
    run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size=320x240:rate=30:duration={duration:.2f}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=220:sample_rate=48000:duration={duration:.2f}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-metadata:s:a:0",
            "language=eng",
            "-shortest",
            str(out_mp4),
        ]
    )


def _setup_mock_project(src_video: Path, proj: Path, target_lang: str, target_text: str) -> None:
    run_prepare(
        input_media=src_video,
        project_dir=proj,
        target_lang=target_lang,
        source_lang="en",
        mode="voiceover",
        separator="voiceover",
        diarizer="energy",
    )
    mock_transcript = proj / "mock_asr.json"
    save_json(
        mock_transcript,
        {
            "language": "en",
            "segments": [
                {"start": 0.3, "end": 3.8, "speaker": "SPEAKER_00", "text": "Hello everyone from VoiceDub test."}
            ],
        },
    )
    run_asr(project_dir=proj, backend="mock", mock_transcript=mock_transcript)
    tr = load_json(proj / "translation.json")
    tr["segments"][0]["target_text"] = target_text
    save_json(proj / "translation.json", tr)
    run_validate(project_dir=proj)
    run_tts(project_dir=proj, backend="mock")
    run_align(project_dir=proj)


def test_mix_audio_track_sidecar_and_qa_passes(tmp_path: Path) -> None:
    src_video = tmp_path / "clip.mp4"
    _make_sample_video(src_video, duration=4.5)
    proj = tmp_path / "proj-zh"
    _setup_mock_project(src_video, proj, "zh", "你好，这是一条独立导出的中文音轨。")

    mix_res = run_mix(project_dir=proj, output_mode="audio-track")
    sidecar = Path(mix_res["out_path"])
    assert sidecar.name == "clip.zh.m4a"
    assert sidecar.exists()
    assert not (proj / "out.mp4").exists()
    assert mix_res["output_mode"] == "audio-track"
    assert mix_res["audio_tracks"] == 1
    assert mix_res["language_iso3"] == "zho"

    info = probe_media(sidecar)
    assert info["has_video"] is False
    assert info["has_audio"] is True
    assert info["audio_tracks"][0]["language"] == "zho"

    qa_res = run_qa(project_dir=proj)
    report = qa_res["report"]
    assert report["passed"] is True
    assert report["metrics"]["output_mode"] == "audio-track"
    assert report["metrics"]["av_drift_ms"] < 50.0


def test_mix_add_track_stacks_multiple_languages(tmp_path: Path) -> None:
    src_video = tmp_path / "clip.mp4"
    _make_sample_video(src_video, duration=4.5)

    proj_zh = tmp_path / "proj-zh"
    _setup_mock_project(src_video, proj_zh, "zh", "你好，欢迎收看我们的双语音轨测试。")
    mix_zh = run_mix(project_dir=proj_zh, output_mode="add-track")
    multilang_1 = Path(mix_zh["out_path"])
    assert multilang_1.exists()
    assert mix_zh["audio_tracks"] == 2

    info1 = probe_media(multilang_1)
    assert info1["has_video"] is True
    assert [t["language"] for t in info1["audio_tracks"]] == ["eng", "zho"]

    # Append Spanish on top of the 2-track MP4
    proj_es = tmp_path / "proj-es"
    _setup_mock_project(src_video, proj_es, "es", "Hola a todos, bienvenidos al video de hoy.")
    final_multi = tmp_path / "clip-trilingual.mp4"
    mix_es = run_mix(
        project_dir=proj_es,
        video_override=multilang_1,
        out_path=final_multi,
        output_mode="add-track",
        set_default=True,
    )
    assert mix_es["audio_tracks"] == 3

    info2 = probe_media(final_multi)
    assert info2["has_video"] is True
    assert [t["language"] for t in info2["audio_tracks"]] == ["eng", "zho", "spa"]
    assert [t["default"] for t in info2["audio_tracks"]] == [False, False, True]
    assert info2["subtitle_count"] == 2

    qa_res = run_qa(project_dir=proj_es)
    assert qa_res["report"]["passed"] is True, qa_res["report"]
    assert qa_res["report"]["metrics"]["output_mode"] == "add-track"


def test_mix_add_track_in_place_is_safe(tmp_path: Path) -> None:
    src_video = tmp_path / "clip.mp4"
    _make_sample_video(src_video, duration=4.5)
    proj = tmp_path / "proj-zh"
    _setup_mock_project(src_video, proj, "zh", "原地安全附加一条中文音轨测试。")

    mix_res = run_mix(
        project_dir=proj,
        video_override=src_video,
        out_path=src_video,
        output_mode="add-track",
    )
    assert Path(mix_res["out_path"]).resolve() == src_video.resolve()
    info = probe_media(src_video)
    assert info["has_video"] is True
    assert len(info["audio_tracks"]) == 2
    assert [t["language"] for t in info["audio_tracks"]] == ["eng", "zho"]


def test_mix_video_mode_writes_soft_subtitles_into_mkv(tmp_path: Path) -> None:
    src_video = tmp_path / "clip.mp4"
    _make_sample_video(src_video, duration=4.5)
    proj = tmp_path / "proj-es"
    _setup_mock_project(src_video, proj, "es", "Hola a todos, bienvenidos.")

    out = tmp_path / "dubbed.mkv"
    mix_res = run_mix(project_dir=proj, out_path=out, subtitles="soft")
    assert mix_res["subtitles"] == "soft"
    info = probe_media(out)
    assert info["subtitle_count"] == 1
    assert info["audio_tracks"][0]["codec"] == "aac"


def test_mix_add_track_into_webm_uses_opus_and_qa_accepts_explicit_path(tmp_path: Path) -> None:
    src_video = tmp_path / "clip.webm"
    run_ffmpeg(
        [
            "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30:duration=4.5",
            "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=4.5",
            "-c:v", "libvpx", "-deadline", "realtime", "-b:v", "200k",
            "-c:a", "libopus", "-metadata:s:a:0", "language=eng",
            "-shortest", str(src_video),
        ]
    )
    proj = tmp_path / "proj-zh"
    _setup_mock_project(src_video, proj, "zh", "你好，这是一条附加的中文音轨。")

    mix_res = run_mix(project_dir=proj, output_mode="add-track")
    out = Path(mix_res["out_path"])
    assert out.suffix == ".webm"
    info = probe_media(out)
    assert [t["codec"] for t in info["audio_tracks"]] == ["opus", "opus"]
    assert [t["language"] for t in info["audio_tracks"]] == ["eng", "zho"]

    # Naming the output explicitly must not switch QA to the replace-audio rules.
    qa_res = run_qa(project_dir=proj, video_path=out)
    assert qa_res["report"]["metrics"]["output_mode"] == "add-track"
    streams = next(c for c in qa_res["report"]["checks"] if c["name"] == "streams_valid")
    assert streams["passed"] is True, streams


def test_burned_mp4_uses_balanced_hevc(tmp_path: Path, monkeypatch) -> None:
    from voicedub.stages import mix

    source = tmp_path / "clip.mp4"
    _make_sample_video(source, duration=4.5)
    project = tmp_path / "dub"
    _setup_mock_project(source, project, "es", "Hola a todos, bienvenidos.")

    # The local ffmpeg build may lack libass. Exercise real encoding and muxing,
    # substituting only the subtitle filter, whose escaping has separate tests.
    def without_libass(args):
        if any(arg.startswith("subtitles=") for arg in args):
            assert args[:3] == ["-hwaccel", "auto", "-i"]
        return run_ffmpeg(["null" if arg.startswith("subtitles=") else arg for arg in args])

    monkeypatch.setattr(mix, "run_ffmpeg", without_libass)
    result = run_mix(project_dir=project, subtitles="hard")
    assert result["delivery"]["profile"] == "balanced"
    assert probe_media(result["out_video"])["video"]["codec"] == "hevc"
