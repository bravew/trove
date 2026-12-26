"""Photo clips: several photos drawn as one animated video, or one made elsewhere."""
from __future__ import annotations

import json
import re
import shutil
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from fixture_builder import _clip
from PIL import Image
from test_photos import RATE, SIZE, footage, frames_of, make_job, plan, walk  # noqa: F401

from roughcut import cli, decode, layout, photoclip
from roughcut.common import RoughCutError, parse_fraction
from roughcut.timeline import load_media, load_timeline

HANDLE = 18  # 0.6 s of spare frames on each side
needs_chrome = pytest.mark.skipif(not shutil.which("node") or not photoclip.find_chrome(), reason="Node.js or Chrome is missing")


@pytest.fixture
def job(tmp_path, footage):  # noqa: F811
    return make_job(tmp_path, footage, [walk()])[0]


def clip(job, *args) -> dict:
    return photoclip.make_clip(cli.build_parser().parse_args(["photos", "clip", *args, "--job", str(job.directory)]))


def scene_of(result: dict, job) -> dict:
    return json.loads((job.directory / result["page"]).with_name("scene.json").read_text("utf-8"))


@pytest.fixture
def no_drawing(monkeypatch):
    """Everything but the pictures: a plain clip of the right length stands in for them."""
    made = []

    def film(page, size, rate, frames, handle, out):
        made.append((page, frames, handle))
        _clip(out, f"{rate.numerator}/{rate.denominator}", float(frames / rate), audio=False)

    monkeypatch.setattr(photoclip, "_film", film)
    return made


# ── the request ──────────────────────────────────────────────────────────────

def test_the_look_and_length_follow_the_photos():
    assert [photoclip.look_for(shapes) for shapes in ([0.56], [0.56] * 3, [1.5] * 3, [0.56, 1.5, 0.56, 1.5], [0.56] * 7)] == [
        "gallery", "postcards", "gallery", "table", "film"]
    for look in photoclip.LOOKS:
        assert photoclip.usual_length(look, 1) >= 4 and photoclip.usual_length(look, 12) / 12 > photoclip.SHORTEST_S


@pytest.mark.parametrize("args,said", [
    ([], "name the photos"),
    (["--photos", "tall", "tall"], "twice"),
    (["--photos", "walk"], "photos only"),
    (["--photos", "nothing"], "nothing"),
    (["--photos", "tall", "wide", "--length", "1"], "too short"),
    (["--photos", "tall", "--look", "calm"], "gallery, table, film, postcards"),
    (["--photos", "tall", "--caption", "words"], "PHOTO=words"),
    (["--photos", "tall", "--caption", "wide=words"], "not in this clip"),
    (["--photos", "tall", "--backdrop", "wide@1"], "not footage"),
    (["--photos", "tall", "--backdrop", "walk@7"], "needs"),
    (["--page", "none.html"], "no page"),
    (["--clip", "none.mp4"], "no video"),
])
def test_a_wrong_request_is_refused_in_plain_words(job, no_drawing, args, said):
    with pytest.raises(RoughCutError, match=re.escape(said)):
        clip(job, *args)
    assert no_drawing == []


def test_a_photo_film_names_its_own_looks(job):
    args = cli.build_parser().parse_args(["photos", "film", "--look", "table", "--job", str(job.directory)])
    with pytest.raises(RoughCutError, match="calm"):
        args.handler(args)


def test_missing_tools_are_named_with_another_way(job, monkeypatch):
    monkeypatch.setattr(photoclip, "find_chrome", lambda: None)
    with pytest.raises(RoughCutError, match="Chrome.*collage"):
        clip(job, "--photos", "tall", "turned")
    assert not list((job.directory / "photo-clips").glob("*.mp4"))


def test_words_on_the_page_are_only_data(job, no_drawing):
    evil = "</script><script>alert(1)</script> // <b>two</b>"
    made = clip(job, "--photos", "tall", "wide", "--caption", f"tall={evil}")
    page = (job.directory / made["page"]).read_text("utf-8")
    assert "alert(1)</script>" not in page and "<b>two<\\/b>" in page
    assert scene_of(made, job)["photos"][0]["caption"] == ["</script><script>alert(1)</script>", "<b>two</b>"]
    assert "innerHTML" not in page


def test_the_date_is_left_out_on_request(job, no_drawing):
    assert scene_of(clip(job, "--photos", "tall", "wide"), job)["date"] == "10/3"
    assert scene_of(clip(job, "--photos", "tall", "wide", "--no-date"), job)["date"] == ""


def test_the_clip_goes_into_the_film_without_its_spare_frames(job, no_drawing):
    made = clip(job, "--photos", "tall", "turned", "other", "--length", "5")
    assert no_drawing[0][1:] == (150 + 2 * HANDLE, HANDLE)
    again = clip(job, "--photos", "tall", "turned", "other", "--length", "5")
    assert again["media"] == made["media"] and len(no_drawing) == 1  # the same request is not drawn twice
    assert clip(job, "--photos", "turned", "tall", "other", "--length", "5")["media"] != made["media"]

    media = load_media(job.media_file)
    timeline = load_timeline(job.timeline_file, media=media)
    item = layout.make_item({"media": Path(made["file"]).name}, media, timeline, set())
    assert item["type"] == "clip" and item["frames"] == 150
    assert abs(parse_fraction(item["in"]) - Fraction(HANDLE) / RATE) < Fraction(1, 1000)
    part = layout.make_item({"media": made["media"], "in": "2", "length": "1"}, media, timeline, set())
    assert part["frames"] == 30


def test_a_video_from_another_tool_is_taken_in(tmp_path, job):
    source = tmp_path / "from remotion.mp4"
    _clip(source, "25", 2, audio=False)
    made = clip(job, "--clip", str(source), "--photos", "tall")
    entry = next(e for e in load_media(job.media_file)["files"] if e["id"] == made["media"])
    assert (job.directory / made["file"]).read_bytes() == source.read_bytes()
    assert entry["photo_clip"]["photos"] == ["tall"] and made["seconds"] == pytest.approx(2, abs=0.05)
    assert any("25" in note for note in made["notes"])


def test_the_plan_offers_a_clip_for_photos_of_one_moment(job):
    offer = next(o for o in plan(job)["offers"] if o["treatment"] == "clip")
    assert offer["photos"] == ["turned", "tall", "a", "other"] and offer["look"] in photoclip.LOOKS
    assert offer["command"].startswith("photos clip --photos turned tall a other")


# ── the pictures ─────────────────────────────────────────────────────────────

@needs_chrome
def test_a_drawn_clip_is_exact_and_keeps_moving(job):
    made = clip(job, "--photos", "tall", "turned", "wide", "--look", "postcards", "--length", "4")
    path = job.directory / made["file"]
    pictures = frames_of(path)
    info = decode.probe(path)
    assert len(pictures) == 120 + 2 * HANDLE and tuple(info["size"]) == SIZE and info["rate"] == RATE
    assert all(np.abs(b.astype(int) - a).mean() > 0 for a, b in zip(pictures[HANDLE:-HANDLE:15], pictures[HANDLE + 15:-HANDLE:15]))


@needs_chrome
@pytest.mark.parametrize("look", photoclip.LOOKS)
def test_every_look_shows_every_photo(tmp_path, job, look):
    """Each photo is one flat colour, which must fill a good part of some moment."""
    colours = {"tall": (230, 30, 30), "turned": (30, 200, 30), "wide": (30, 30, 230), "other": (225, 225, 30)}
    folder = tmp_path / "flat"
    folder.mkdir()
    media = json.loads(job.media_file.read_text("utf-8"))
    for entry in media["files"]:
        if entry["id"] in colours:
            Image.new("RGB", tuple(entry["size"]), colours[entry["id"]]).save(folder / f"{entry['id']}.png")
            entry["path"] = f"{entry['id']}.png"
    shutil.copyfile(Path(json.loads(job.job_file.read_text("utf-8"))["media_root"]) / "walk.mp4", folder / "walk.mp4")
    job.media_file.write_text(json.dumps(media), "utf-8")
    job.job_file.write_text(json.dumps({"schema": 1, "media_root": str(folder)}), "utf-8")

    made = clip(job, "--photos", *colours, "--look", look, "--stills", "--length", "9")
    sheet = np.asarray(Image.open(job.directory / made["sheets"][0]).convert("RGB")).astype(int)
    height, width = sheet.shape[0] // 2, sheet.shape[1] // 4
    cells = [sheet[y * height:(y + 1) * height, x * width:(x + 1) * width] for y in range(2) for x in range(4)]
    for name, colour in colours.items():
        near = [(np.abs(cell - np.array(colour)).max(-1) < 70).mean() for cell in cells]
        assert max(near) > 0.04, (look, name, near)


@needs_chrome
def test_your_own_page_is_drawn(tmp_path, job):
    page = tmp_path / "own.html"
    page.write_text("<body style='margin:0'><script>window.seek = (t) => { document.body.style.background = t < 1 ? '#000' : '#fff'; };</script>", "utf-8")
    made = clip(job, "--page", str(page), "--length", "2")
    light = [frame[: SIZE[1]].mean() for frame in frames_of(job.directory / made["file"])]
    assert len(light) == 60 + 2 * HANDLE and light[HANDLE + 25] < 30 and light[HANDLE + 35] > 200
    with pytest.raises(RoughCutError, match="--length"):
        clip(job, "--page", str(page))


@needs_chrome
def test_a_broken_page_says_why(tmp_path, job):
    page = tmp_path / "broken.html"
    page.write_text("<script>window.seek = () => { throw new Error('no such photo'); };</script>", "utf-8")
    with pytest.raises(RoughCutError, match="no such photo"):
        clip(job, "--page", str(page), "--length", "1")
    assert not list((job.directory / "photo-clips").glob("page-*.mp4"))
