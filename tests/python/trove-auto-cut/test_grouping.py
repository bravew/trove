"""Galleries by default: a draft of single photos becomes galleries when it is built."""
from __future__ import annotations

import copy
import json
from fractions import Fraction

import pytest
from test_photos import captured, textured, walk
from test_storyboard import edit, item, run, timeline

from roughcut import grouping, photoclip, photos, storyboard, themes
from roughcut.common import Job, RoughCutError, write_json
from roughcut.timeline import main_track, validate_media

NOON, LATER = range(6), range(6, 12)  # two moments, an hour apart


def shot(number: int, **extra) -> dict:
    minute = number if number < 6 else 50 + number - 6
    return {"id": f"m{number:03d}", "path": f"p{number:02d}.jpg", "kind": "photo", "size": [640, 480] if number % 2 else [480, 640],
            "captured": {**captured(0, minute), "utc": f"2026-10-03T{14 + (number >= 6)}:{minute:02d}:00Z",
                         "local": f"2026-10-03T{14 + (number >= 6)}:{minute:02d}:00"}, **extra}


@pytest.fixture
def job(tmp_path):
    """A clip and sixteen photos: twelve of two moments, and four spares of the first."""
    job = Job(tmp_path / "trip")
    job.directory.mkdir()
    media_root = tmp_path / "photos"
    media_root.mkdir()
    files = [shot(n) for n in range(12)]
    files += [shot(n, id=f"m{n:03d}", path=f"p{n:02d}.jpg") | {"captured": captured(30, n - 12)} for n in range(12, 16)]
    for n, entry in enumerate(files):
        textured(100 + n, tuple(entry["size"])).save(media_root / entry["path"], quality=92)
    files.insert(0, {"id": "clip", "path": "walk.mp4", "kind": "video", "duration": "8/1", "rate": "30000/1001", "size": [1920, 1080],
                     "captured": {"utc": "2026-10-03T13:00:00Z", "local": "2026-10-03T13:00:00"}})
    write_json(job.job_file, {"schema": 1, "media_root": str(media_root)})
    write_json(job.media_file, validate_media({"schema": 1, "files": files}))
    return job


def change_media(job, media_id, **values) -> None:
    doc = json.loads(job.media_file.read_text())
    next(f for f in doc["files"] if f["id"] == media_id).update(values)
    write_json(job.media_file, doc)


def review(job, *media_ids, **others) -> None:
    """The analysis: these photos were looked at and are usable."""
    rows = {i: {"kind": "photo", "review": {"what": f"Photo {i}", "kind": "detail"}} for i in media_ids}
    rows.update({i: {"kind": "photo", "review": {"skip": reason}} for i, reason in others.items()})
    write_json(job.directory / "analysis.json", {"schema": 1, "files": rows, "missing": [], "chapters": [], "signatures": {}})


def singles(numbers, **extra) -> list[dict]:
    return [{"media": f"m{n:03d}", "treatment": "full-screen", "move": "push-in", "length": "4", "what": f"Picture {n}", **extra} for n in numbers]


def draft(*scenes, **extra) -> dict:
    return {"assumptions": ["test"], "length_reason": "test", "scenes": [{"title": f"Scene {n}", "items": list(items)} for n, items in enumerate(scenes, 1)], **extra}


def build(job, value) -> dict:
    path = job.directory / "draft.json"
    path.write_text(json.dumps(value))
    return run(job, "build", "--from", str(path))


def shown(job) -> list[tuple[str, list[str]]]:
    return [(i.get("treatment", i["type"]), [i["media"], *i.get("panels", [])] if i.get("media") else []) for i in main_track(timeline(job))["items"]]


def ids(*numbers) -> list[str]:
    return [f"m{n:03d}" for n in numbers]


# ── the regression ───────────────────────────────────────────────────────────

def test_a_draft_of_single_photos_becomes_a_gallery_for_each_moment(job):
    """Twelve full-screen photos with a push-in each played as a plain slide show."""
    clip = {"media": "clip", "in": "0", "out": "4"}
    result = build(job, draft([clip, *singles(range(12))]))
    assert shown(job) == [("clip", ["clip"]), ("gallery", ids(*NOON)), ("gallery", ids(*LATER))]
    galleries = main_track(timeline(job))["items"][1:]
    rate = Fraction(30000, 1001)
    assert all(abs(g["frames"] / rate - 24) < 0.1 for g in galleries)  # the time the draft gave them
    assert all(g["transition"]["style"] == "blur" and "layout" not in g for g in galleries)
    assert galleries[0]["why"].startswith("Picture 0; Picture 1")
    saved = timeline(job)["features"]["gallery"]
    assert saved == {"theme": themes.DEFAULT, "edition": 2} and themes.resolve(saved)["motion"]["preset"] == "calm"
    assert "film" not in themes.THEMES[themes.DEFAULT]["scenes"]
    assert [g["photos"] for g in result["galleries"]] == [ids(*NOON), ids(*LATER)]
    assert any("share the frame" in note and "solo" in note for note in result["notes"])


def test_the_shot_after_a_gallery_blends_in_unless_the_draft_says_otherwise(job):
    after = {"media": "clip", "in": "3", "out": "5"}
    build(job, draft([after, *singles([0, 1, 2])], [after, after]))
    assert [(i.get("transition") or {}).get("style") for i in main_track(timeline(job))["items"]] == [None, "blur", "blur", None]
    build(job, draft([*singles([0, 1, 2]), {**after, "transition": "cut"}]))
    last = main_track(timeline(job))["items"][-1]
    assert last["type"] == "clip" and (last.get("transition") or {"kind": "cut"})["kind"] == "cut"


def test_the_count_decides_the_treatment_and_many_photos_are_split(job):
    build(job, draft(singles([0, 1, 6])))
    assert shown(job) == [("collage", ids(0, 1)), ("full-screen", ids(6))]


def test_more_photos_than_a_gallery_holds_make_two():
    media = {"files": [shot(n) | {"id": f"m{n:03d}", "captured": captured(0, n)} for n in range(11)]}
    made = storyboard.from_draft(draft(singles(range(11))), media, None, None)
    assert [1 + len(i["panels"]) for i in main_track(made)["items"]] == [6, 5]


def test_photos_are_grouped_by_moment_even_when_the_draft_mixes_them(job):
    build(job, draft(singles([0, 6, 1, 7, 2, 8])))
    assert shown(job) == [("gallery", ids(0, 1, 2)), ("gallery", ids(6, 7, 8))]


def test_a_clip_between_photos_and_a_new_scene_keep_them_apart(job):
    clip = {"media": "clip", "in": "0", "out": "4"}
    build(job, draft([*singles([0]), clip, *singles([1])], singles([2])))
    assert [kind for kind, _ in shown(job)] == ["full-screen", "clip", "full-screen", "full-screen"]


def test_untimed_photos_go_with_the_photo_before_them(job):
    for media_id in ids(1, 7):
        change_media(job, media_id, captured=None)
    build(job, draft(singles([0, 1, 2, 6, 7, 8])))
    assert shown(job) == [("gallery", ids(0, 1, 2)), ("gallery", ids(6, 7, 8))]


def test_only_untimed_photos_keep_the_order_of_the_draft(job):
    for media_id in ids(0, 1, 2):
        change_media(job, media_id, captured=None)
    build(job, draft(singles([2, 0, 1])))
    assert shown(job) == [("gallery", ids(2, 0, 1))]


def test_a_title_over_a_photo_stays_at_its_moment_in_the_gallery(job):
    title = {"type": "title", "text": "The gate", "over": True, "offset": "0.5", "length": "2"}
    build(job, draft([*singles([0, 1]), title, *singles([2])]))
    placed = next(i for t in timeline(job)["tracks"] if t.get("role") == "overlay" for i in t["items"])
    assert placed["text"] == "The gate" and abs(placed["at"] * 1001 / 30000 - 4.5) < 0.05  # 4 s of the first photo, then 0.5 s


# ── what stays alone ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("change", [{"solo": True}, {"treatment": "snapshot"}, {"locked": True}])
def test_a_photo_that_was_set_apart_stays_alone(job, change):
    rows = singles([0, 1, 2])
    rows[1].update(change)
    build(job, draft(rows))
    assert [photos_ for _, photos_ in shown(job)] == [ids(0), ids(1), ids(2)]
    assert item(job, main_track(timeline(job))["items"][1]["id"]).get("solo", False) is bool(change.get("solo"))


def test_a_panorama_and_a_web_photo_stay_alone(job):
    change_media(job, "m001", size=[3000, 800])
    change_media(job, "m004", path=str(job.media_path("p04.jpg", job.load())), broll={"source": "commons"})
    build(job, draft(singles([0, 1, 2, 3, 4, 5])))
    assert [photos_ for _, photos_ in shown(job)] == [ids(0), ids(1), ids(2, 3), ids(4), ids(5)]


def test_galleries_can_be_turned_off_for_good(job):
    build(job, draft(singles(range(4)), gallery="off"))
    assert [kind for kind, _ in shown(job)] == ["full-screen"] * 4 and timeline(job)["features"]["gallery"] == "off"
    result = build(job, draft(singles(range(4))))  # the choice is kept
    assert [kind for kind, _ in shown(job)] == ["full-screen"] * 4 and result["galleries"] == []
    assert grouping.plain_runs(timeline(job)) == []
    build(job, draft(singles(range(4)), gallery="cork"))
    assert [kind for kind, _ in shown(job)] == ["gallery"] and timeline(job)["features"]["gallery"] == {"theme": "cork"}


def test_a_wrong_theme_is_named(job):
    with pytest.raises(RoughCutError, match="gallery: theme must be one of"):
        build(job, draft(singles(range(4)), gallery="neon"))
    with pytest.raises(RoughCutError, match="solo"):
        value = storyboard.from_draft(draft(singles([0], solo=True)), json.loads(job.media_file.read_text()), None, None)
        main_track(value)["items"][0]["solo"] = "yes"
        storyboard.commit(job, value, json.loads(job.media_file.read_text()), None)


def test_a_display_film_shows_every_photo_alone(job):
    photos.run_photos_command(storyboard_args("film", job))
    path = job.directory / "film-draft.json"
    assert json.loads(path.read_text())["gallery"] == "off"
    run(job, "build", "--from", str(path))
    assert {kind for kind, _ in shown(job)} == {"full-screen"} and grouping.plain_runs(timeline(job)) == []


def storyboard_args(action, job):
    from roughcut.cli import build_parser

    return build_parser().parse_args(["photos", action, "--job", str(job.directory)])


# ── unused photos that join ──────────────────────────────────────────────────

def test_unused_photos_of_the_moment_join_and_are_named(job):
    review(job, *ids(0, 1, 2, 12, 13))
    result = build(job, draft(singles([0, 1, 2])))
    kind, photos_ = shown(job)[0]
    assert kind == "gallery" and photos_ == ids(0, 12, 1, 13, 2)  # in the order they were taken
    assert result["galleries"][0]["added"] == ids(12, 13)
    assert any("p12.jpg, p13.jpg" in note and "Source" in note for note in result["notes"])
    assert abs(main_track(timeline(job))["items"][0]["frames"] * 1001 / 30000 - 12) < 0.1


def test_no_more_join_than_there_is_time_for(job):
    review(job, *ids(0, 1, 12, 13, 14, 15))
    build(job, draft(singles([0, 1], length="3")))
    count = len(shown(job)[0][1])
    assert count == 3 and photoclip.usual_length("mosaic", count) <= 6 < photoclip.usual_length("mosaic", count + 1)


def test_one_strong_photo_is_left_alone(job):
    review(job, *ids(0, 12, 13))
    build(job, draft(singles([0], length="9")))
    assert shown(job) == [("full-screen", ids(0))]


@pytest.mark.parametrize("why", ["not reviewed", "skipped", "left out", "web", "hidden", "burst spare", "missing", "tile", "another moment", "drafted later"])
def test_a_photo_that_should_not_be_shown_never_joins(job, why):
    review(job, *ids(0, 1, 2, 12))
    value = draft(singles([0, 1, 2]))
    if why == "not reviewed":
        review(job, *ids(0, 1, 2))
    elif why == "skipped":
        review(job, *ids(0, 1, 2), m012="Stranger in front")
    elif why == "left out":
        value["left_out"] = [{"media": "m012", "reason": "Blurred"}]
    elif why == "web":
        change_media(job, "m012", path=str(job.media_path("p12.jpg", job.load())), broll={"source": "pexels"})
    elif why == "hidden":
        write_json(job.places_file, {"schema": 1, "enabled": True, "places": [
            {"id": "p001", "name": "Home", "lat": 1.0, "lng": 2.0, "visibility": "hidden", "source": "exif", "media": ["m012"]}]})
    elif why == "burst spare":
        root = job.media_path("p00.jpg", job.load()).parent
        (root / "p12.jpg").write_bytes((root / "p00.jpg").read_bytes())
    elif why == "missing":
        change_media(job, "m012", missing=True)
    elif why == "tile":
        change_media(job, "m012", panorama_tile=True)
    elif why == "another moment":
        change_media(job, "m012", captured=captured(0, 59))
    elif why == "drafted later":
        value["scenes"].append({"title": "End", "items": singles([12])})
    result = build(job, value)
    assert shown(job)[0] == ("gallery", ids(0, 1, 2)) and result["galleries"][0]["added"] == []


def test_a_photo_taken_out_of_a_gallery_does_not_come_back(job):
    review(job, *ids(0, 1, 2, 12))
    build(job, draft(singles([0, 1, 2])))
    first = main_track(timeline(job))["items"][0]["id"]
    assert "m012" in item(job, first)["panels"]
    edit(job, first, Source="p00.jpg + p01.jpg + p02.jpg")
    result = run(job, "apply")
    out = next(e for e in timeline(job)["rejected"] if e["media"] == "m012")
    assert any("p12.jpg is left out" in change for change in result["changes"])
    assert out["id"] in job.storyboard_file.read_text()
    build(job, draft(singles([0, 1, 2])))
    assert shown(job) == [("gallery", ids(0, 1, 2))]
    # Written back by hand, it is no longer listed as left out.
    again = main_track(timeline(job))["items"][0]["id"]
    edit(job, again, Source="p00.jpg + p01.jpg + p02.jpg + p12.jpg")
    run(job, "apply")
    assert not [e for e in timeline(job)["rejected"] if e["media"] == "m012"]


# ── builds after the first ───────────────────────────────────────────────────

def test_a_rebuild_regroups_nothing_that_was_there(job):
    build(job, draft(singles([0, 1, 2])))
    group = main_track(timeline(job))["items"][0]["id"]
    edit(job, group, Source="p00.jpg")  # the user wants this one alone
    run(job, "apply")
    assert item(job, group)["solo"] is True
    kept = {"id": group, "media": "m000", "length": "4"}
    build(job, draft([kept, *singles([1, 2, 3])]))
    assert shown(job) == [("full-screen", ids(0)), ("gallery", ids(1, 2, 3))]
    # Also without its id: a photo that stood alone is left alone.
    build(job, draft(singles([0, 3, 4])))
    assert shown(job) == [("full-screen", ids(0)), ("collage", ids(3, 4))]


def test_an_older_cut_without_a_theme_is_left_as_it_was(job):
    build(job, draft(singles([0, 1, 2]), gallery="off"))
    old = timeline(job)
    del old["features"]["gallery"]
    storyboard.commit(job, copy.deepcopy(old), json.loads(job.media_file.read_text()), None)
    build(job, draft(singles([0, 1, 2])))
    assert [kind for kind, _ in shown(job)] == ["full-screen"] * 3 and "gallery" not in timeline(job)["features"]
    build(job, draft(singles([0, 1, 2]), gallery="album"))  # until someone asks for them
    assert shown(job) == [("gallery", ids(0, 1, 2))]


def test_a_film_without_photos_gets_no_theme():
    media = {"files": [{"id": "clip", "path": "walk.mp4", "kind": "video", "duration": "8/1", "rate": "30000/1001", "size": [1920, 1080]}]}
    made = storyboard.from_draft(draft([{"media": "clip", "in": "0", "out": "4"}]), media, None, None)
    assert "gallery" not in made["features"]


# ── the warning ──────────────────────────────────────────────────────────────

def test_single_photos_in_a_row_are_pointed_out():
    def cut(*items, features=None):
        at, placed = 0, []
        for n, value in enumerate(items):
            placed.append({"id": f"p{n}", "type": "photo", "media": "a", "at": at, "frames": 60, **value})
            at += 60
        return {"features": features or {}, "tracks": [{"id": "V1", "kind": "video", "role": "main", "items": placed}]}

    plain, solo, group = {"treatment": "full-screen"}, {"treatment": "full-screen", "solo": True}, {"treatment": "gallery", "panels": ["b"]}
    runs = grouping.plain_runs(cut(plain, plain, {"treatment": "slideshow"}, group, plain, plain, solo, plain))
    assert [[i["id"] for i in run_] for run_ in runs] == [["p0", "p1", "p2"]]
    assert grouping.plain_runs(cut(plain, plain, plain, features={"gallery": "off"})) == []
    assert grouping.plain_runs(cut(solo, solo, solo, plain, plain)) == []


def test_the_preview_reports_plain_photos(tmp_path):
    from fixture_builder import _clip
    from test_photos import make_job, photo, run_preview

    root = tmp_path / "files"
    root.mkdir()
    _clip(root / "walk.mp4", "30000/1001", 8)
    for name in ("wide.jpg", "burst-a.jpg", "other.jpg"):
        textured(len(name)).save(root / name)
    items = [walk(30), *(photo(f"p{n}", media, 30 + 20 * n, 20, treatment="full-screen", scene="sc001") for n, media in enumerate(("wide", "a", "other")))]
    job_, _, _ = make_job(tmp_path, root, items)
    result = run_preview(job_)
    assert result["plain_photos"] == [["p0", "p1", "p2"]] and any("without a gallery" in note for note in result["notes"])
