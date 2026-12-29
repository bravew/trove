"""A gallery in the timeline: one row, several photos, drawn with the film's theme."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from test_export_remotion import run_ts
from test_photoclip import needs_chrome
from test_photos import RATE, SIZE, footage, frames_of, make_job, media_doc, photo, run_preview, walk  # noqa: F401
from test_storyboard import edit, item, row, run

from roughcut import cli, collage, export_remotion, layout, maps, photoclip, photos, picture, preview, storyboard
from roughcut.color import Grader
from roughcut.common import read_json, write_json
from roughcut.ledger import ranges_used, write_export_credits
from roughcut.timeline import load_media, load_timeline, validate_timeline

THEME = {"theme": "atlas"}


def gallery(item_id="p001", at=0, frames=90, panels=("wide", "other"), **extra) -> dict:
    return photo(item_id, "tall", at, frames, **{"treatment": "gallery", "panels": list(panels), "scene": "sc001", **extra})


def film(items: list, features: dict | None = THEME) -> dict:
    return {"schema": 1, "revision": 1, "rate": "30000/1001", "size": list(SIZE), "scenes": [{"id": "sc001", "title": "One"}],
            "features": {"gallery": features} if features is not None else {},
            "tracks": [{"id": "V1", "kind": "video", "role": "main", "items": items}], "rejected": [], "markers": []}


@pytest.fixture
def board(tmp_path, footage):  # noqa: F811
    """A cut with a clip and a gallery, already written to storyboard.md."""
    job, _, media = make_job(tmp_path, footage, [walk()])
    timeline = film([walk(60), gallery(at=60)])
    storyboard.commit(job, timeline, media, None, bump=False)
    return job


@pytest.fixture
def drawn(monkeypatch):
    """Stands in for the browser: every page becomes a film that slowly gets brighter, and the pages are kept."""
    pages = []

    def fake(page, size, rate, frames, handle, out, made_at=None, **_):
        scene = json.loads(Path(page).with_name("scene.json").read_text("utf-8"))
        pages.append({"scene": scene, "size": size, "made_at": made_at, "frames": frames, "handle": handle})
        colours = np.linspace(40, 200, frames)
        _plain_film(out, colours, made_at, rate)

    monkeypatch.setattr(photoclip, "_film", fake)
    monkeypatch.setattr(photoclip, "can_draw", lambda: True)
    return pages


def _plain_film(out, colours, size, rate):
    frames = b"".join(np.full((size[1], size[0], 3), int(c), np.uint8).tobytes() for c in colours)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}", "-r", str(rate),
                    "-i", "-", "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", str(out)], input=frames, check=True)


# ── the item ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("change,problem", [
    ({"panels": []}, "panels"),
    ({"panels": ["wide", "tall"]}, "twice"),
    ({"panels": ["walk"]}, "not a photo"),
    ({"layout": "strip"}, "layout"),
    ({"treatment": "slideshow"}, "only a collage or a gallery"),
])
def test_a_bad_gallery_is_refused(change, problem):
    with pytest.raises(Exception, match=problem):
        validate_timeline(film([{**gallery(), **change}]), media=media_doc())


def test_a_draft_gallery_follows_the_theme_and_gets_time_for_its_photos():
    spec = {"media": "tall", "treatment": "gallery", "panels": ["wide", "other"]}
    draft = {"scenes": [{"title": "One", "items": [dict(spec), {**spec, "layout": "wall", "length": "9"}]}]}
    first, second = storyboard.from_draft(draft, media_doc(), None, None)["tracks"][0]["items"]
    assert "layout" not in first and second["layout"] == "wall"
    assert float(first["frames"] / RATE) == pytest.approx(photoclip.usual_length("gallery", 3), abs=0.05)
    assert float(second["frames"] / RATE) == pytest.approx(9, abs=0.05)


def test_a_web_photo_inside_a_gallery_waits_for_a_yes():
    media = media_doc()
    next(f for f in media["files"] if f["id"] == "other")["broll"] = {"source": "commons"}
    made = layout.make_item({"media": "tall", "treatment": "gallery", "panels": ["wide", "other"]}, media, film([]), set())
    assert made["status"] == "proposed"


def test_every_photo_of_a_gallery_is_credited_and_votes_for_the_place(tmp_path, footage):  # noqa: F811
    timeline = film([gallery()])
    assert [r["item"] for r in ranges_used(timeline, "other")] == ["p001"]
    pin = {"id": "l001", "name": "Harbour", "lat": 1.0, "lng": 2.0, "media": ["wide", "other"]}
    assert maps._assign_scene_places(timeline, {"places": [{"id": "l000", "media": ["tall"]}, pin]})
    assert timeline["scenes"][0]["place"] == "l001"

    job, _, _ = make_job(tmp_path, footage, [walk()])
    write_json(job.ledger_file, {"schema": 1, "credits": [], "assets": [
        {"id": "a001", "media": "other", "file": str(footage / "other.jpg"), "source": "commons", "title": "Harbour at dusk", "author": "Someone",
         "licence": {"name": "CC BY 4.0", "status": "confirmed"}}]})
    write_export_credits(job, timeline, tmp_path / "out")
    assert "Harbour at dusk" in (tmp_path / "out" / "credits.md").read_text("utf-8")


def test_each_photo_of_a_group_gets_its_own_grade(monkeypatch):
    """The first photo's grade was used for all of them."""
    grader = Grader.__new__(Grader)
    grader._specs = {}
    monkeypatch.setattr(Grader, "_make_spec", lambda self, item, entry: entry["id"])
    assert [grader.spec(gallery(), {"id": name}) for name in ("tall", "wide", "tall")] == ["tall", "wide", "tall"]


# ── storyboard.md ────────────────────────────────────────────────────────────

def test_a_gallery_is_one_row_and_loses_a_photo_by_editing_it(board):
    assert "tall é.png + wide.jpg + other.jpg" in row(board, "p001")
    before = item(board, "p001")
    assert run(board, "apply")["changes"] == ["none"] and item(board, "p001") == before

    edit(board, "p001", Source="tall é.png + other.jpg")
    assert run(board, "apply")["ok"]
    assert item(board, "p001") == {**before, "panels": ["other"]}
    edit(board, "p001", Source="other.jpg + turned.heic + tall é.png")
    run(board, "apply")
    now = item(board, "p001")
    assert (now["media"], now["panels"], now["treatment"], now["frames"]) == ("other", ["turned", "tall"], "gallery", 90)
    edit(board, "p001", Source="wide.jpg")
    run(board, "apply")
    now = item(board, "p001")
    assert (now["media"], now["treatment"]) == ("wide", "full-screen") and "panels" not in now
    edit(board, "p001", Source="wide.jpg + other.jpg")  # the film has a theme, so several photos are a gallery again
    run(board, "apply")
    assert item(board, "p001")["treatment"] == "gallery"


@pytest.mark.parametrize("cell,said", [
    ("tall é.png + tall é.png", "twice"), ("tall é.png + walk.mp4", "photos only"), ("tall é.png + none.jpg", "none.jpg"),
    ("walk.mp4", "not a photo"),
])
def test_a_wrong_source_cell_changes_nothing(board, cell, said):
    before = board.timeline_file.read_text()
    edit(board, "p001", Source=cell)
    result = run(board, "apply")
    assert not result["ok"] and re.search(re.escape(said), json.dumps(result, ensure_ascii=False))
    assert board.timeline_file.read_text() == before


def test_a_locked_gallery_keeps_its_photos_and_look(board, tmp_path):
    edit(board, "p001", Keep="locked")
    run(board, "apply")
    edit(board, "p001", Source="tall é.png + wide.jpg")
    assert "locked" in json.dumps(run(board, "apply"))
    assert item(board, "p001")["panels"] == ["wide", "other"]
    storyboard._write_text(board.storyboard_file, storyboard.render(
        board, read_json(board.timeline_file), load_media(board.media_file), None))

    kept = {"id": "p001", "media": "tall", "treatment": "gallery", "panels": ["wide", "other"], "length": "3.003"}
    draft = {"assumptions": ["test"], "scenes": [{"title": "One", "items": [{"media": "walk", "in": "1", "out": "3"}, kept]}]}
    path = tmp_path / "again.json"
    for change in ({"panels": ["other"]}, {"treatment": "collage"}, {"layout": "wall"}):
        path.write_text(json.dumps({**draft, "scenes": [{"title": "One", "items": [{**kept, **change}]}]}))
        with pytest.raises(Exception, match="p001 is locked.*same id and photos"):
            run(board, "build", "--from", str(path))
    path.write_text(json.dumps(draft))
    run(board, "build", "--from", str(path))
    assert item(board, "p001")["locked"] and item(board, "p001")["panels"] == ["wide", "other"]


def test_photos_set_changes_a_group_and_refuses_a_single_photo(board, capsys):
    def set_(*args) -> int:
        return cli.main(["photos", "set", "--item", *args, "--job", str(board.directory)])

    assert set_("p001", "--layout", "wall") == 0 and item(board, "p001")["layout"] == "wall"
    assert set_("p001", "--layout", "theme") == 0 and "layout" not in item(board, "p001")
    assert set_("p001", "--treatment", "collage") == 0 and item(board, "p001")["layout"] == "magazine"
    assert set_("p001", "--treatment", "gallery") == 0 and "layout" not in item(board, "p001")
    assert set_("p001", "--layout", "strip") != 0 and set_("p001", "--treatment", "slideshow") != 0
    edit(board, "p001", Source="wide.jpg")
    run(board, "apply")
    assert set_("p001", "--treatment", "gallery") != 0 and "shows one photo" in capsys.readouterr().err


# ── the picture ──────────────────────────────────────────────────────────────

def test_a_gallery_is_drawn_once_and_again_only_when_its_picture_changes(tmp_path, footage, drawn):  # noqa: F811
    fade = {"kind": "dissolve", "frames": 12}
    job, _, media = make_job(tmp_path, footage, [walk()])

    def show(items, features=THEME) -> None:
        write_json(job.timeline_file, validate_timeline(film(items, features), media=media))
        run_preview(job)

    after = {**walk(60, 120), "id": "s002", "in": "3/1", "transition": fade}
    items = [walk(30), gallery(at=30, transition=fade), after]
    show(items)
    assert len(drawn) == 1  # both transitions and the middle share one film
    assert drawn[0]["frames"] == 90 + 2 * drawn[0]["handle"]
    frames = frames_of(job.directory / "preview.mp4")
    # The clip's own range is on screen between the transitions: its brightness goes on without a jump.
    levels = [float(f.mean()) for f in frames[44:106]]
    assert len(frames) == 180 and max(abs(b - a) for a, b in zip(levels, levels[1:])) < 4 and levels[-1] > levels[0] + 40

    show(items)
    show([walk(24), {**gallery(at=24, transition=fade)}, {**after, "at": 114}])  # moved, not changed
    assert len(drawn) == 1
    show([walk(30), gallery(at=30, panels=["wide"], transition=fade), after])
    show([walk(30), gallery(at=30, panels=["wide"], transition=fade), after], {"theme": "museum"})
    assert len(drawn) == 3
    assert len(list((job.directory / "cache" / "galleries").rglob("*.mp4"))) == 1  # the unused ones are gone


def test_galleries_take_the_scenes_of_the_theme_in_turn(tmp_path, footage, drawn):  # noqa: F811
    features = {"theme": "atlas", "scenes": ["wall", "table"]}
    job, _, media = make_job(tmp_path, footage, [walk()])
    items = [gallery("p001", 0), gallery("p002", 90, layout="stack"), gallery("p003", 180), gallery("p004", 270)]
    write_json(job.timeline_file, validate_timeline(film(items, features), media=media))
    names = [path.stem.split("-")[0] for path in (photoclip._gallery(_canvas(job), i)[0] for i in items)]
    assert names == ["wall", "stack", "table", "wall"]


def _canvas(job):
    media = load_media(job.media_file)
    return preview.make_canvas(job, load_timeline(job.timeline_file, media=media), media, SIZE, (), originals=False)


def test_without_a_browser_the_photos_move_as_collages_and_the_user_is_told(tmp_path, footage, monkeypatch):  # noqa: F811
    job, _, _ = make_job(tmp_path, footage, [gallery()])
    here = photoclip.gallery_name(_canvas(job), gallery()) if photoclip.can_draw() else "with a browser"
    monkeypatch.setattr(photoclip, "can_draw", lambda: False)
    result = run_preview(job)
    assert any("p001" in note and "Chrome" in note for note in result["notes"])
    assert photoclip.gallery_name(_canvas(job), gallery()) is None != here
    frames = frames_of(job.directory / "preview.mp4")
    assert len(frames) == 90 and frames[40].std() > 10 and np.abs(frames[20].astype(int) - frames[60]).mean() > 1
    assert not (job.directory / "cache" / "galleries").exists()


def test_a_long_fallback_shows_every_photo_and_never_cuts():
    colours = [(int(20 + 18 * i), int(230 - 18 * i), int(60 + (i * 70) % 180)) for i in range(11)]
    pictures = [Image.new("RGB", (90, 160), colour) for colour in colours]
    frames = [np.asarray(f, dtype=float) for f in collage.gallery_frames(pictures, SIZE, {"frames": 330}, 0, 330, RATE)]
    assert len(frames) == 330
    for colour in colours:
        assert any((np.abs(f - colour).max(-1) < 12).sum() > 60 for f in frames[::5]), colour
    part = [np.asarray(f, dtype=float) for f in collage.gallery_frames(pictures, SIZE, {"frames": 330}, 150, 40, RATE)]
    assert all(np.array_equal(a, b) for a, b in zip(part, frames[150:190]))  # segments join without a seam


def test_too_many_photos_for_the_time_is_reported():
    notes = photoclip.gallery_notes([gallery(frames=30)], RATE)
    assert any("too quick" in note for note in notes)
    assert not any("too quick" in note for note in photoclip.gallery_notes([gallery(frames=300)], RATE))


@needs_chrome
def test_a_real_gallery_blends_into_the_clips_around_it(tmp_path, footage):  # noqa: F811
    fade = {"kind": "dissolve", "frames": 12}
    job, _, media = make_job(tmp_path, footage, [walk()])
    items = [walk(45), gallery(at=45, frames=120, transition=fade), {**walk(45, 165), "id": "s002", "in": "3/1", "transition": fade}]
    write_json(job.timeline_file, validate_timeline(film(items, {"theme": "atlas", "scenes": ["gallery"]}), media=media))
    result = run_preview(job)
    frames = [f.astype(float) for f in frames_of(job.directory / "preview.mp4")]
    assert result["frames"] == len(frames) == 210
    clip, middle = frames[30], frames[90]
    assert np.abs(clip - middle).mean() > 20
    # Every frame of the blend lies between the two pictures: no black or empty page on either side.
    assert min(f.mean() for f in frames[38:172]) > 40
    red = [(np.abs(f - (220, 20, 20)).max(-1) < 60).sum() for f in frames[52:158]]
    assert max(red) > 500  # the portrait photo is on screen


# ── other editors ────────────────────────────────────────────────────────────

def test_editors_get_the_gallery_as_a_video(tmp_path, footage, drawn):  # noqa: F811
    job, _, media = make_job(tmp_path, footage, [walk()])
    timeline = validate_timeline(film([walk(30), gallery(at=30)]), media=media)
    write_json(job.timeline_file, timeline)
    baked = photos.bake_for_export(job, timeline, media)
    assert picture.frame_count(Path(baked["p001"]["path"])) == 90
    timeline["features"]["gallery"] = {"theme": "museum"}
    assert photos.bake_for_export(job, timeline, media)["p001"]["path"] != baked["p001"]["path"]


def test_remotion_notices_a_change_to_a_gallery_or_its_theme(tmp_path):
    def case(features=THEME, first=None, **extra) -> dict:
        return film([{**gallery("p000", 0), **(first or {})}, gallery(at=90, **extra)], features)

    # A collage or gallery after another shot does not show that shot, so both sides leave it out.
    timelines = {"base": case(), "theme": case({"theme": "museum"}), "photos": case(panels=["wide"]), "scene": case(layout="wall"),
                 "turn": case(first={"layout": "wall"})}
    timelines["collage"] = film([walk(), gallery(at=90, treatment="collage", layout="wall")])
    found = run_ts("Object.fromEntries(Object.entries(data).map(([name, t]) => "
                   "[name, timeline.snapshotSignature(t, timeline.itemsById(t).get('p001'))]))", timelines, tmp_path)
    for name, timeline in timelines.items():
        assert found[name] == export_remotion.snapshot_signature(timeline, timeline["tracks"][0]["items"][1], None), name
    assert len({json.dumps(value) for value in found.values()}) == len(timelines)
