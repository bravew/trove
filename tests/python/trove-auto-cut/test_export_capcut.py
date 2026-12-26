"""The CapCut package: clips that add up, sounds, captions, and never a draft."""
from __future__ import annotations

import json
import re

import numpy as np
import pytest

from roughcut import cli, decode, export_capcut
from roughcut.common import read_json
from roughcut.picture import frame_count
from test_preview import RATE, footage, frames_of, number, project, shot, tone_level  # noqa: F401 - footage is a fixture

TITLE = "Harbour | <b>*first* day</b> --> \u6d77"


def cut() -> dict:
    return {
        "main": [
            shot("s001", "a", 30, 0, 45),
            shot("s002", "b", 15, 45, 40, transition={"kind": "dissolve", "frames": 10}),
            # A gap of five frames, then a photo and a shot without sound.
            {"id": "p001", "type": "photo", "media": "ph", "at": 90, "frames": 30, "move": "push-in"},
            shot("s003", "c", 10, 120, 30),
        ],
        "overlay": [
            shot("b001", "c", 20, 20, 15, kind="broll"),
            {"id": "t001", "type": "title", "text": TITLE, "at": 60, "frames": 20},
        ],
        "music": [shot("m001", "mu", 0, 0, 150)],
    }


def export(job, capsys) -> dict:
    assert cli.main(["export", "--to", "capcut", "--job", str(job.directory), "--json"]) == 0
    return json.loads(capsys.readouterr().out)


@pytest.fixture
def package(tmp_path, footage, capsys):  # noqa: F811
    job, _ = project(tmp_path, footage, **cut())
    (job.directory / "transcripts").mkdir()
    (job.directory / "transcripts/a.srt").write_text(
        "1\n00:00:01,500 --> 00:00:02,000\n<i>Look</i> at\nthat --> boat\n\n2\n00:00:05,000 --> 00:00:05,500\nNot in the cut\n", "utf-8")
    result = export(job, capsys)
    return job, job.directory / result["output"], result


def test_clips_in_number_order_are_the_whole_programme(package):
    _, folder, result = package
    manifest = read_json(folder / "export.json")
    clips = sorted((folder / "clips").iterdir())
    assert [c.name for c in clips] == ["001_s001.mp4", "002_s002.mp4", "003_gap.mp4", "004_p001.mp4", "005_s003.mp4"]
    counts = [frame_count(c) for c in clips]
    assert counts == [45, 40, 5, 30, 30] and sum(counts) == result["frames"] == 150
    assert all((folder / name).is_file() for name in manifest["files"])
    assert {decode.probe(c)["rate"] for c in clips} == {RATE}
    # Source frames: s001 starts on frame 30 and c, a 23.976 source, on programme frame 10.
    assert number(frames_of(clips[0])[0]) == pytest.approx(30, abs=1)
    assert number(frames_of(clips[4])[0]) == pytest.approx(8, abs=1)
    assert np.median(frames_of(clips[2])) <= 17  # the gap is black
    assert frame_count(folder / "guide.mp4") == 150


def test_overlays_and_the_list_say_where_everything_goes(package):
    _, folder, _ = package
    overlays = list((folder / "overlays").iterdir())
    assert [o.name for o in overlays] == ["001_b001.mp4"] and frame_count(overlays[0]) == 15
    text = (folder / "list.md").read_text("utf-8")
    assert "| 1 | `overlays/001_b001.mp4` | 00:00:00:20 |" in text
    assert "add a dissolve of 10 frames" in text
    for name in ("music.wav", "captions.srt", "titles.srt", "guide.mp4"):
        assert f"`{name}`" in text


def test_sound_is_in_the_clips_and_the_music_is_apart(package):
    _, folder, _ = package
    first = decode.read_sound(folder / "clips/001_s001.mp4", 0, 1.4, 48000)
    assert tone_level(first, 440) > 0.01 and tone_level(first, 220) < 0.001
    music, _ = decode.read_wav(folder / "music.wav")
    music = music.reshape(-1, 2)
    # Somebody speaks in the first shot, so the song is off there.  It comes back, and soon fades out with the film.
    song = music[round(3.3 * 48000):round(4.1 * 48000)]
    assert tone_level(song, 220) > 0.004 and tone_level(song, 440) < 0.0004 and tone_level(music[:48000], 220) < 0.0004
    assert len(music) == round(150 * 1001 / 30000 * 48000) and abs(music[-1]).max() < 0.001
    assert not (folder / "sounds.wav").exists()


def test_captions_follow_the_cut_and_cannot_break_the_file(package):
    _, folder, _ = package
    captions = (folder / "captions.srt").read_text("utf-8")
    # Source 1.5 s with an In point of about 1.0 s is 0.5 s into the programme.
    assert captions == "1\n00:00:00,499 --> 00:00:00,999\nLook at that \u2192 boat\n"
    titles = (folder / "titles.srt").read_text("utf-8")
    assert len(re.findall("-->", titles)) == 1 and "\u6d77" in titles


@pytest.mark.parametrize("version", [None, "9.5.0", "10.0.0", "99.0"])
def test_no_build_gets_a_draft_until_one_is_proven(tmp_path, footage, capsys, monkeypatch, version):  # noqa: F811
    assert export_capcut.DRAFT_BUILDS == ()
    monkeypatch.setattr(export_capcut, "installed_version", lambda: version)
    assert not export_capcut.draft_allowed(version)
    job, _ = project(tmp_path, footage, [shot("s001", "a", 0, 0, 10)])
    result = export(job, capsys)
    names = {p.name for p in (job.directory / result["output"]).rglob("*")}
    assert not {n for n in names if n.startswith("draft")}
    lost = read_json(job.directory / result["loss_report"])["lost"]
    assert [e for e in lost if e["kind"] == "draft"]


def test_a_second_export_replaces_only_its_own_clips(package, capsys):
    job, folder, _ = package
    (folder / "clips/my notes.txt").write_text("keep")
    timeline = read_json(job.timeline_file)
    timeline["tracks"][0]["items"] = timeline["tracks"][0]["items"][:1]
    timeline["tracks"] = timeline["tracks"][:1]
    job.timeline_file.write_text(json.dumps(timeline))
    export(job, capsys)
    assert sorted(p.name for p in (folder / "clips").iterdir()) == ["001_s001.mp4", "my notes.txt"]
    assert not list((folder / "overlays").iterdir()) and not (folder / "music.wav").exists()
