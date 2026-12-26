"""Finishing: clips made from footage, subtitles, volume of a shot and title styles."""
from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image
from test_preview import MEDIA, RATE, SIZE, footage, frames_of, number, project, run, shot, tone_level  # noqa: F401

from roughcut import cli, decode, derive, layout, picture, soundtrack, storyboard, subtitles
from roughcut.common import RoughCutError, SchemaError, read_json, write_json
from roughcut.timeline import validate_timeline


def make(job, media: str, **given) -> dict:
    wanted = dict(start=None, end=None, speed=None, zoom=None, focus=None, freeze=None, hold=None)
    return derive.run_derive_command(SimpleNamespace(job=str(job.directory), media=media, **{**wanted, **given}))


def lines(job, *rows, **extra) -> None:
    write_json(job.directory / subtitles.FILE, {"schema": 1, "lines": [
        {"media": media, "in": a, "out": b, "text": text} for media, a, b, text in rows], **extra})


# ── derived clips ────────────────────────────────────────────────────────────

def test_a_freeze_holds_the_asked_picture(tmp_path, footage):
    job, _ = project(tmp_path, footage, [shot("s1", "a", 0, 0, 30)])
    made = make(job, "a", freeze="1.0", hold="0.5")
    frames = frames_of(job.directory / made["file"])
    assert len(frames) == 15 and made["sound"] == "none"
    assert {round(number(frame)) for frame in frames} == {30}


@pytest.mark.parametrize("speed, steps", [("2", {2}), ("3", {3})])
def test_a_faster_clip_skips_frames_evenly(tmp_path, footage, speed, steps):
    job, _ = project(tmp_path, footage, [shot("s1", "a", 0, 0, 30)])
    made = make(job, "a", start="0", end="1.4", speed=speed)
    found = [number(frame) for frame in frames_of(job.directory / made["file"])]
    assert len(found) == round(Fraction(14, 10) / int(speed) * RATE)
    assert abs(found[0]) < 0.6
    assert {round(b - a) for a, b in zip(found, found[1:])} == steps


def test_slow_motion_has_the_right_length_and_says_how_it_was_made(tmp_path, footage):
    job, _ = project(tmp_path, footage, [shot("s1", "a", 0, 0, 30)])
    made = make(job, "a", start="0", end="1", speed="0.5")
    found = [number(frame) for frame in frames_of(job.directory / made["file"])]
    assert len(found) == 60 and made["notes"]
    assert max(found) > 25 and all(b >= a - 1 for a, b in zip(found, found[1:]))


def test_a_closer_view_keeps_sound_size_and_sync(tmp_path, footage):
    job, _ = project(tmp_path, footage, [shot("s1", "a", 0, 0, 30)])
    made = make(job, "a", start="1", end="2", zoom="1.5", focus="0.9,0.1")
    path = job.directory / made["file"]
    assert decode.probe(path)["size"] == list(SIZE) or tuple(decode.probe(path)["size"]) == SIZE
    assert made["sound"] == "kept" and tone_level(decode.read_sound(path, 0.2, 0.5, 48000), 440) > 0.01
    assert round(number(frames_of(path)[0])) == 30


def test_the_view_stays_inside_the_picture_and_moves_smoothly():
    assert derive.view(2, (0.95, 0.0), (100, 100)) == (50, 0, 100, 50)
    assert derive.view(1, (0.2, 0.9), (100, 60)) == (0, 0, 100, 60)
    size = (64, 36)
    ramp = np.tile(np.arange(64, dtype=np.uint8) * 3, (36, 1))
    frame = np.concatenate([ramp.ravel(), np.full(64 * 36 // 2, 128, np.uint8)])
    shown = list(derive._closer(iter([frame] * 30), 30, size, {"zoom": (1.0, 2.0), "focus": (0.0, 0.5)}, picture.SDR))
    right = [int(f[:64 * 36].reshape(36, 64)[18, 60]) for f in shown]
    assert right[0] == 180 and right[-1] < 100
    assert all(b <= a for a, b in zip(right, right[1:]))
    assert np.array_equal(shown[0], frame)


def test_the_same_recipe_is_made_once_and_the_clip_goes_through_a_preview(tmp_path, footage):
    job, timeline = project(tmp_path, footage, [shot("s1", "a", 0, 0, 30)])
    first = make(job, "a", freeze="1.0", hold="1")
    again = make(job, "a", freeze="1.0", hold="1")
    assert first["media"] == again["media"]
    media = read_json(job.media_file)
    assert sum(entry.get("origin") == "derived" for entry in media["files"]) == 1
    timeline["tracks"][0]["items"].append(shot("s2", first["media"], 0, 30, 20))
    write_json(job.timeline_file, validate_timeline(timeline, media=media))
    assert run(job)["ok"]
    assert round(number(frames_of(job.directory / "preview.mp4")[40])) == 30


@pytest.mark.parametrize("given, words", [
    ({}, "nothing to make"), ({"focus": "0.5,0.5", "speed": "2"}, "--focus needs --zoom"), ({"freeze": "9"}, "outside"),
    ({"zoom": "9"}, "--zoom"), ({"speed": "0"}, "--speed"), ({"speed": "2", "end": "99"}, "past the end"),
    ({"freeze": "1", "speed": "2"}, "--freeze"), ({"hold": "1", "speed": "2"}, "--hold needs"),
    ({"zoom": "1.2", "focus": "2,1"}, "--focus"), ({"speed": "2", "start": "2", "end": "1"}, "after --from"),
])
def test_a_wrong_request_is_refused_in_words(tmp_path, footage, given, words):
    job, _ = project(tmp_path, footage, [shot("s1", "a", 0, 0, 30)])
    with pytest.raises(RoughCutError, match=words):
        make(job, "a", **given)
    assert not list(job.directory.glob("derived/*"))


def test_a_made_clip_is_not_a_source_again(tmp_path, footage):
    job, _ = project(tmp_path, footage, [shot("s1", "a", 0, 0, 30)])
    made = make(job, "a", start="0", end="1", zoom="1.5")
    with pytest.raises(RoughCutError, match="start from that"):
        make(job, made["media"], speed="2")


# ── subtitles ────────────────────────────────────────────────────────────────

def test_subtitles_follow_the_words_when_the_cut_moves(tmp_path, footage):
    job, timeline = project(tmp_path, footage, [shot("s1", "a", 30, 0, 60), shot("s2", "b", 0, 60, 30)])
    lines(job, ("a", "1.5", "2.5", ["Hello", "你好"]), ("a", "5", "5.9", "not in the cut"), ("b", "0.9", "3", "cut too short to read"))
    media = read_json(job.media_file)
    found = subtitles.cues(timeline, media, subtitles.load(job, media))
    assert found == [(15, 45, ["Hello", "你好"])]
    timeline["tracks"][0]["items"] = [shot("s2", "b", 0, 0, 30), shot("s1", "a", 45, 30, 40)]
    assert subtitles.cues(timeline, media, subtitles.load(job, media)) == [(30, 60, ["Hello", "你好"])]
    timeline["tracks"][0]["items"][1]["mute"] = True
    assert subtitles.cues(timeline, media, subtitles.load(job, media)) == []


def test_subtitles_follow_a_closer_view_but_not_a_freeze(tmp_path, footage):
    job, timeline = project(tmp_path, footage, [shot("s1", "a", 0, 0, 30)])
    lines(job, ("a", "1.5", "2.5", "Hello"))
    crop, still = make(job, "a", start="1", end="3", zoom="1.2"), make(job, "a", freeze="2", hold="1")
    media = read_json(job.media_file)
    timeline["tracks"][0]["items"] = [shot("s1", crop["media"], 0, 0, 60), shot("s2", still["media"], 0, 60, 30)]
    assert subtitles.cues(timeline, media, subtitles.load(job, media)) == [(15, 45, ["Hello"])]


def test_subtitles_are_drawn_written_and_never_saved_in_the_timeline(tmp_path, footage):
    job, _ = project(tmp_path, footage, [shot("s1", "a", 0, 0, 90)])
    before = job.timeline_file.read_bytes()
    lines(job, ("a", "1", "2", ["Hello there", "你好"]))
    report = run(job)
    frames = frames_of(job.directory / "preview.mp4")
    low = frames[:, 140:, 60:260].max(axis=(1, 2))
    assert low[45] > 230 and low[10] < 100 and low[75] < 255
    assert report["joins"] == 0 and not [f for f in report["findings"] if f["kind"] == "flash"]
    assert job.timeline_file.read_bytes() == before
    out = job.directory / "exports"
    out.mkdir(exist_ok=True)
    timeline, media = read_json(job.timeline_file), read_json(job.media_file)
    assert subtitles.export(job, timeline, media, out) == "subtitles.srt"
    text = (out / "subtitles.srt").read_text("utf-8")
    assert "00:00:01,001 --> 00:00:02,002\nHello there\n你好" in text
    lines(job, ("a", "1", "2", "x"), show=False)
    assert subtitles.export(job, timeline, media, out) is None and not (out / "subtitles.srt").exists()


def test_two_lines_never_overlap(tmp_path, footage):
    job, timeline = project(tmp_path, footage, [shot("s1", "a", 0, 0, 120)])
    lines(job, ("a", "2", "3", "second"), ("a", "1", "2.5", "first"))
    media = read_json(job.media_file)
    found = subtitles.cues(timeline, media, subtitles.load(job, media))
    assert [(a, b) for a, b, _ in found] == [(30, 60), (60, 90)]


def test_a_broken_subtitle_file_names_every_problem(tmp_path, footage):
    job, _ = project(tmp_path, footage, [shot("s1", "a", 0, 0, 30)])
    lines(job, ("zz", "1", "2", "x"), ("a", "2", "1", "x"), ("a", "1", "2", ["a", "b", "c"]))
    with pytest.raises(SchemaError) as caught:
        run(job)
    assert len(caught.value.errors) == 3
    result = cli.cmd_check(SimpleNamespace(job=str(job.directory)))
    assert sum("subtitles.json" in problem for problem in result["problems"]) == 3


# ── volume ───────────────────────────────────────────────────────────────────

def change(job, *items, gain=None, sound=None, style=None) -> dict:
    return storyboard.run_shot_command(SimpleNamespace(job=str(job.directory), items=list(items), gain=gain, sound=sound, style=style))


def test_a_shot_plays_quieter_or_not_at_all(tmp_path, footage):
    job, _ = project(tmp_path, footage, [shot("s1", "a", 0, 0, 30), shot("s2", "a", 30, 30, 30, gain=-12), shot("s3", "a", 60, 60, 30, mute=True)])
    run(job)
    sound = decode.read_sound(job.directory / "preview.mp4", 0, 3, 48000)
    levels = [tone_level(sound[round(at * 48000):round((at + 0.6) * 48000)], 440) for at in (0.2, 1.2, 2.2)]
    assert 20 * np.log10(levels[1] / levels[0]) == pytest.approx(-12, abs=1)
    assert levels[2] < levels[0] / 300


def test_the_storyboard_shows_volume_and_never_reads_it_as_a_request(tmp_path, footage):
    job, _ = project(tmp_path, footage, [shot("s1", "a", 0, 0, 30, scene="sc001"), shot("s2", "a", 90, 30, 30, scene="sc001")])
    storyboard.run_storyboard_command(cli.build_parser().parse_args(["storyboard", "build", "--job", str(job.directory)]))
    changed = change(job, "s1", gain="-6")
    assert changed["changes"] == ["s1: sound -6 dB"]
    change(job, "s2", sound="off")
    text = job.storyboard_file.read_text("utf-8")
    assert "Sound: s1 -6 dB, s2 off" in text
    result = storyboard.run_storyboard_command(cli.build_parser().parse_args(["storyboard", "check", "--job", str(job.directory)]))
    assert not result.get("requests") and result["ok"]
    change(job, "s1", "s2", gain="0", sound="on")
    items = read_json(job.timeline_file)["tracks"][0]["items"]
    assert not any("gain" in item or "mute" in item for item in items)
    assert "Sound:" not in job.storyboard_file.read_text("utf-8")


@pytest.mark.parametrize("given", [{"gain": "loud"}, {"gain": "90"}, {"style": "big"}, {}])
def test_a_wrong_shot_change_is_refused(tmp_path, footage, given):
    job, _ = project(tmp_path, footage, [shot("s1", "a", 0, 0, 30)])
    with pytest.raises(RoughCutError):
        change(job, "s1", **given)


def test_a_shot_that_would_clip_does_not_lower_the_others():
    at = np.arange(soundtrack.RATE * 3) / soundtrack.RATE
    sound = np.repeat((0.2 * np.sin(2 * np.pi * 330 * at))[:, None], 2, axis=1).astype(np.float32)
    second = slice(soundtrack.RATE, 2 * soundtrack.RATE)
    sound[second] *= 20
    out = soundtrack.limit(sound)
    assert np.abs(out).max() <= soundtrack.CEILING + 1e-6 and np.abs(out[second]).max() > 0.9
    quiet = slice(0, soundtrack.RATE - soundtrack.RATE // 10)
    assert np.allclose(out[quiet], sound[quiet], atol=1e-6)


# ── title styles ─────────────────────────────────────────────────────────────

def test_each_style_has_its_place_and_a_small_text_stays_inside():
    shown = {style: np.asarray(picture.draw_title("TWO DAYS EARLIER // Porto", (640, 360), over=True, style=style).getchannel("A"))
             for style in ("plain", "big", "label", "poster")}
    centre = {style: np.average(np.arange(360), weights=alpha.sum(axis=1) + 1e-9) for style, alpha in shown.items()}
    assert centre["label"] < 90 < 140 < centre["big"] < 220 < centre["poster"] < centre["plain"]
    assert np.nonzero(shown["poster"].sum(axis=1))[0].min() > 180  # a poster leaves the faces above it free
    under = np.asarray(picture.draw_title("Hello\n你好", (640, 360), over=True, style="subtitle").getchannel("A"))
    also = np.asarray(picture.draw_title("Hello\n你好", (640, 360), over=True, style="subtitle", raised=True).getchannel("A"))
    assert np.array_equal(under, also)  # only the titles above a subtitle move, never the subtitle
    raised = np.asarray(picture.draw_title("A place", (640, 360), over=True, raised=True).getchannel("A"))
    assert np.nonzero(raised.sum(axis=1))[0].max() < np.nonzero((under > 60).sum(axis=1))[0].min()
    long = np.asarray(picture.draw_title("word " * 60, (640, 360), over=True, style="big").getchannel("A"))
    assert long[:4].max() == 0 and long[-4:].max() == 0 and long[:, :4].max() == 0


def test_a_styled_title_fades_in_and_out_and_a_plain_one_does_not():
    big = {"style": "big", "frames": 60}
    opacity = [picture.title_state(big, frame, RATE)[0] for frame in range(60)]
    assert opacity[0] < 1 and opacity[-1] < 1 and set(opacity[8:52]) == {1.0}
    assert picture.title_state(big, 0, RATE)[1] > 1 and picture.title_state(big, 30, RATE)[1] == 1
    assert picture.title_state({"frames": 60}, 0, RATE) == (1.0, 1.0)


def test_a_poster_makes_room_for_subtitles_and_a_new_drawing_is_not_taken_from_the_cache(tmp_path, footage, monkeypatch):
    low, raised = (np.nonzero(np.asarray(picture.draw_title("NO // more", (640, 360), over=True, style="poster", raised=up).getchannel("A")).sum(axis=1))[0].max()
                   for up in (False, True))
    assert raised < low - 30
    draft = {"title": "T", "scenes": [{"title": "One", "items": [
        {"media": "a", "in": 0, "length": 2, "what": "shot"}, {"type": "title", "text": "NO", "style": "poster", "length": 1, "over": True}]}]}
    job, _ = project(tmp_path, footage, [shot("s1", "a", 0, 0, 30)])
    write_json(tmp_path / "draft.json", draft)
    storyboard.run_storyboard_command(cli.build_parser().parse_args(["storyboard", "build", "--job", str(job.directory), "--from", str(tmp_path / "draft.json")]))
    folder = job.directory / "cache"
    run(job)
    before = {p.name for p in folder.rglob("*.mp4")}
    monkeypatch.setattr(picture, "TITLE_RENDERER", picture.TITLE_RENDERER + 1)
    run(job)
    assert {p.name for p in folder.rglob("*.mp4")} != before


def test_layer_over_equals_plain_alpha_blending():
    size = (64, 48)
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    layer.paste((250, 200, 40, 180), (11, 7, 38, 30))
    under = picture.rgb_to_yuv(Image.linear_gradient("L").resize(size).convert("RGB"))
    alpha = np.asarray(layer.getchannel("A"), np.float32) / 255
    small = alpha.reshape(24, 2, 32, 2).mean(axis=(1, 3)).ravel()
    weight = np.concatenate([alpha.ravel(), small, small])
    wanted = (under * (1 - weight) + picture.rgb_to_yuv(layer.convert("RGB")).astype(np.float32) * weight).round()
    kept = under.copy()
    luma = size[0] * size[1]
    assert np.abs(picture.layer_over(layer)(under)[:luma] - wanted[:luma]).max() <= 1
    assert np.array_equal(under, kept)


def test_a_title_can_stand_on_broll(tmp_path, footage):
    draft = {"title": "T", "scenes": [{"title": "One", "items": [
        {"media": "a", "in": 0, "length": 3, "what": "shot"}, {"media": "c", "in": 0, "length": 2, "over": True, "what": "cover"},
        {"type": "title", "text": "Where", "style": "label", "length": 2, "over": True}]}]}
    job, _ = project(tmp_path, footage, [shot("s1", "a", 0, 0, 30)])
    path = tmp_path / "draft.json"
    write_json(path, draft)
    storyboard.run_storyboard_command(cli.build_parser().parse_args(["storyboard", "build", "--job", str(job.directory), "--from", str(path)]))
    timeline = read_json(job.timeline_file)
    title = next(t for t in timeline["tracks"] if t["id"] == layout.TITLE_TRACK)["items"][0]
    assert title["style"] == "label" and title["at"] == 0
    assert run(job)["ok"]
