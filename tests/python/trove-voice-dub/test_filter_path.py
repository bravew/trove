"""Filtergraph path quoting used by `mix --subtitles hard`."""

from __future__ import annotations

from pathlib import Path

from voicedub.audio_utils import probe_media, run_ffmpeg, write_wav
from voicedub.stages.mix import ffmpeg_filter_path


def test_quotes_drive_colon_and_apostrophe() -> None:
    # A Windows path keeps its drive letter but uses forward slashes.
    quoted = ffmpeg_filter_path(Path("/tmp/it's: here/zh.srt"))
    assert quoted.startswith("'") and quoted.endswith("'")
    assert "\\:" in quoted
    assert "'\\''" in quoted
    assert "\\" not in quoted.replace("\\:", "").replace("\\'", "")


def test_ffmpeg_reads_the_file_through_the_quoted_path(tmp_path: Path) -> None:
    # `amovie` parses its filename through the same two escaping levels as
    # `subtitles`, and unlike `subtitles` it needs no libass build.
    hostile = tmp_path / "it's: a dir"
    hostile.mkdir()
    src = hostile / "tone.wav"
    write_wav(src, [0.1] * 4800, sample_rate=48000, channels=1)
    out = tmp_path / "copy.wav"
    run_ffmpeg(["-f", "lavfi", "-i", f"amovie={ffmpeg_filter_path(src)}", str(out)])
    assert probe_media(out)["duration_sec"] > 0
