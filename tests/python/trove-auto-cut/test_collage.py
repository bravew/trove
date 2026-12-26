"""Collages of several photos, and the fonts a film chooses for its titles."""
from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from roughcut import cli, collage, photos, picture, storyboard
from roughcut.common import RoughCutError
from roughcut.fonts import Face, candidates
from roughcut.timeline import load_media, load_timeline, validate_timeline
from test_photos import RATE, SIZE, footage, frames_of, make_job, media_doc, photo, run_preview  # noqa: F401


def pictures(count: int) -> list[Image.Image]:
    colours = [(220, 20, 20), (20, 200, 20), (20, 20, 220), (230, 230, 20), (20, 220, 220), (220, 20, 220)]
    return [Image.new("RGB", (90, 160), colour) for colour in colours[:count]]


@pytest.mark.parametrize("layout,count", [("columns", 2), ("columns", 4), ("cards", 2), ("cards", 5), ("wall", 6), ("wall", 3),
                                          ("strip", 2), ("strip", 5), ("magazine", 2), ("magazine", 4), ("magazine", 6)])
def test_every_layout_shows_every_photo_and_keeps_moving(layout, count):
    item = {"frames": 180, "layout": layout}
    frames = [np.asarray(f, dtype=float) for f in collage.collage_frames(pictures(count), SIZE, item, 0, 180, RATE)]
    assert len(frames) == 180 and frames[0].shape == (SIZE[1], SIZE[0], 3)
    for colour in [np.array(p.getpixel((0, 0)), dtype=float) for p in pictures(count)]:
        # Full strength or dimmed while another is picked out, the photo is on screen late in the shot.
        assert any((np.abs(frames[i] - colour).max(-1) < 30).sum() > 100 for i in range(60, 180, 10)), colour
    assert np.abs(frames[20] - frames[80]).mean() > 3
    # A flat colour looks the same however it moves, so stillness is judged on detail.
    textured = [Image.linear_gradient("L").resize((90, 160)).convert("RGB")] * count
    late = [np.asarray(f, dtype=float) for f in collage.collage_frames(textured, SIZE, item, 0, 180, RATE)]
    assert np.abs(late[150] - late[170]).mean() > 0.01


@pytest.mark.parametrize("layout", ["strip", "magazine"])
def test_mixed_shapes_are_shown_whole(layout):
    """Each photo has a coloured rim, which a crop would remove."""
    shown = []
    for colour, size in (((220, 20, 20), (90, 160)), ((20, 200, 20), (160, 90)), ((20, 20, 220), (90, 160))):
        photo_ = Image.new("RGB", size, colour)
        photo_.paste((128, 128, 128), (12, 12, size[0] - 12, size[1] - 12))
        shown.append((colour, photo_))
    item = {"frames": 180, "layout": layout}
    frames = [np.asarray(f, dtype=int) for f in collage.collage_frames([p for _, p in shown], (640, 360), item, 0, 180, RATE)]
    for colour, photo_ in shown:
        whole = False
        for frame in frames[30:180:10]:
            rows, columns = np.nonzero(np.abs(frame - np.array(colour)).max(-1) < 40)
            if len(rows) and 0 < columns.min() and columns.max() < 639:
                shape = (np.ptp(columns) + 1) / (np.ptp(rows) + 1)
                whole = whole or abs(shape / (photo_.width / photo_.height) - 1) < 0.12
        assert whole, colour


def test_a_strip_never_jumps():
    soft = Image.effect_noise((9, 16), 60).convert("RGB").resize((180, 320), Image.Resampling.BICUBIC)
    item = {"frames": 180, "layout": "strip"}
    frames = [np.asarray(f, dtype=float) for f in collage.collage_frames([soft] * 4, SIZE, item, 0, 180, RATE)]
    steps = [np.abs(b - a).mean() for a, b in zip(frames[45:], frames[46:])]
    assert max(abs(b - a) for a, b in zip(steps, steps[1:])) < 0.35 * max(steps)
    assert min(steps) > 0


def test_the_layout_of_a_collage_can_be_changed(tmp_path, footage):  # noqa: F811
    job, _, _ = make_job(tmp_path, footage, [collage_item()])
    media = load_media(job.media_file)
    storyboard.commit(job, load_timeline(job.timeline_file, media=media), media, None, bump=False)
    assert cli.main(["photos", "set", "--item", "p001", "--layout", "strip", "--job", str(job.directory)]) == 0
    assert json.loads(job.timeline_file.read_text())["tracks"][0]["items"][0]["layout"] == "strip"


def collage_item(**extra) -> dict:
    return photo("p001", "tall", 0, 90, treatment="collage", panels=["wide", "other"], scene="sc001", **extra)


def test_a_collage_renders_in_the_preview_and_is_baked_for_editors(tmp_path, footage):  # noqa: F811
    job, timeline, media = make_job(tmp_path, footage, [collage_item()])
    assert run_preview(job)["frames"] == 90
    assert len(frames_of(job.directory / "preview.mp4")) == 90
    baked = photos.bake_for_export(job, timeline, media)
    assert picture.frame_count(Path(baked["p001"]["path"])) == 90
    timeline["tracks"][0]["items"][0]["panels"] = ["wide"]
    assert photos.bake_for_export(job, timeline, media)["p001"]["path"] != baked["p001"]["path"]


@pytest.mark.parametrize("change,problem", [
    ({"panels": []}, "panels"),
    ({"panels": ["walk"]}, "not a photo"),
    ({"layout": "spiral"}, "layout"),
    ({"treatment": "full-screen"}, "only a collage"),
])
def test_a_bad_collage_is_refused(change, problem):
    item = {**collage_item(), **change}
    timeline = {"schema": 1, "revision": 1, "rate": "30000/1001", "size": list(SIZE), "scenes": [{"id": "sc001", "title": "One"}],
                "tracks": [{"id": "V1", "kind": "video", "role": "main", "items": [item]}], "rejected": [], "markers": []}
    with pytest.raises(Exception, match=problem):
        validate_timeline(timeline, media=media_doc())


def test_a_draft_collage_is_named_by_all_its_photos():
    draft = {"scenes": [{"title": "One", "items": [
        {"media": "tall", "treatment": "collage", "panels": ["wide", "other"], "length": "3"}]}],
        "title_font": {"latin": "a.ttf"}}
    timeline = storyboard.from_draft(draft, media_doc(), None, None)
    item = timeline["tracks"][0]["items"][0]
    assert item["panels"] == ["wide", "other"] and item["layout"] == "magazine"
    assert timeline["features"]["title_font"] == {"latin": "a.ttf"}
    text = storyboard.render_storyboard(timeline, media_doc(), None) if hasattr(storyboard, "render_storyboard") else None
    if text:
        assert "tall é.png + wide.jpg + other.jpg" in text


def test_a_row_of_several_files_is_a_collage():
    row = {"ID": "", "Keep": "yes", "Length": "3.0 s", "What": "", "Source": "a.jpg + b.jpg", "In": "", "Out": "",
           "Transition": "", "Notes": ""}
    spec = storyboard._new_spec(row)
    assert (spec["media"], spec["panels"], spec["treatment"]) == ("a.jpg", ["b.jpg"], "collage")


@pytest.mark.parametrize("media,panels,layout", [
    ("tall", ["turned", "tall"], "columns"), ("tall", ["turned"], "cards"), ("tall", ["turned", "other"], "strip"),
    ("tall", ["wide", "other"], "magazine"), ("tall", ["turned"] * 4, "strip"),
    ("wide", ["a", "other"], "wall"), ("wide", ["a"], "cards")])
def test_an_unnamed_layout_follows_the_shapes_of_the_photos(media, panels, layout):
    draft = {"scenes": [{"title": "One", "items": [
        {"media": media, "treatment": "collage", "panels": panels, "length": "3"}]}]}
    assert storyboard.from_draft(draft, media_doc(), None, None)["tracks"][0]["items"][0]["layout"] == layout


def test_title_fonts_can_be_set_on_an_existing_cut(tmp_path, footage):  # noqa: F811
    job, _, _ = make_job(tmp_path, footage, [collage_item()])
    file = next((path for path in candidates() if path.endswith((".ttf", ".ttc"))), None)
    if file is None:
        pytest.skip("this system has no font file to choose")
    media = load_media(job.media_file)
    storyboard.commit(job, load_timeline(job.timeline_file, media=media), media, None, bump=False)
    chosen = tmp_path / "fonts.json"
    chosen.write_text(json.dumps({"latin": file}), encoding="utf-8")
    for source, expected in ((str(chosen), {"latin": file}), ("off", None)):
        assert cli.main(["storyboard", "fonts", "--from", source, "--job", str(job.storyboard_file.parent)]) == 0
        assert json.loads(job.timeline_file.read_text())["features"].get("title_font") == expected


def test_a_missing_title_font_is_reported(tmp_path, footage):  # noqa: F811
    job, _, _ = make_job(tmp_path, footage, [collage_item()])
    with pytest.raises(RoughCutError, match="title font is missing"):
        picture.title_font(job, {"title_font": {"cjk": "fonts/none.ttf"}})


def test_chosen_title_fonts_draw_and_borrow_missing_letters():
    file = next((path for path in candidates() if path.endswith((".ttf", ".ttc"))), None)
    if file is None:
        pytest.skip("this system has no font file to choose")
    spec = {"latin": file, "accent": "#c42c1e"}
    face = Face("Lijiang · 7/17", 24, spec)
    assert "".join(text for text, _ in face.runs("Lijiang · 7/17")) == "Lijiang · 7/17"
    assert face.getlength("Lijiang") > 20
    plain = picture.draw_title("丽江 // Lijiang", (640, 360), over=True, style="label")
    chosen = picture.draw_title("丽江 // Lijiang", (640, 360), over=True, style="label", fonts=spec)
    colours = {pixel[:3] for pixel in chosen.getdata() if pixel[3] == 255}
    assert (196, 44, 30) in colours and chosen.tobytes() != plain.tobytes()
