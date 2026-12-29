"""Choosing a curated gallery: the catalogue, one theme's variations, and themes side by side."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from test_photos import footage, make_job, walk  # noqa: F401

from roughcut import cli, decode, gallery_preview, photoclip, themes
from roughcut.common import RoughCutError, parse_rate

needs_chrome = pytest.mark.skipif(not shutil.which("node") or not photoclip.find_chrome(), reason="Node.js or Chrome is missing")


@pytest.fixture
def job(tmp_path, footage):  # noqa: F811
    return make_job(tmp_path, footage, [walk()])[0]


def theme(job, *args) -> dict:
    return photoclip.theme_command(cli.build_parser().parse_args(["photos", "theme", *args, "--job", str(job.directory)]))


def job_files(job) -> dict:
    return {path.relative_to(job.directory).as_posix(): path.read_bytes() for path in job.directory.rglob("*") if path.is_file()}


@pytest.fixture
def no_drawing(monkeypatch):
    """The real pages, but flat pictures in place of the browser and no video."""
    drawn: dict = {"stills": [], "films": []}

    def moment(pages, size, time):
        scenes = [json.loads(page.read_text("utf-8").rsplit("const scene = ", 1)[1].split(";\n", 1)[0]) for page in pages]
        sources = [(page.parent / photo["src"]).is_file() for page, scene in zip(pages, scenes) for photo in scene["photos"]]
        drawn["stills"].append({"scenes": scenes, "size": size, "time": time, "sources": sources})
        return [Image.new("RGB", (96, 54), "#336699") for _ in pages]

    def film(page, size, rate, frames, handle, out):
        drawn["films"].append({"page": page.read_text("utf-8"), "size": size, "rate": rate, "frames": frames, "handle": handle,
                               "beside": sorted(p.name for p in page.parent.glob("design-*.html"))})
        out.write_bytes(b"video")

    monkeypatch.setattr(photoclip, "_tools", lambda: ("node", "chrome"))
    monkeypatch.setattr(gallery_preview, "_moment", moment)
    monkeypatch.setattr(photoclip, "_film", film)
    return drawn


@pytest.mark.parametrize("args,said", [
    (["--variants"], "needs --theme"),
    (["--compare", "album", "noir", "--motion", "travel"], "legacy"),
    (["--variants", "--theme", "classic"], "no curated theme 'classic'"),
    (["--catalog", "--theme", "noir"], "every theme"),
    (["--compare", "noir"], "two or three"),
    (["--compare", "noir", "noir"], "different"),
    (["--compare", "noir", "museum", "linen", "washi"], "two or three"),
    (["--compare", "noir", "nothing"], "no curated theme 'nothing'"),
    (["--compare", "noir", "museum", "--theme", "linen"], "leave out --theme"),
    (["--compare", "noir", "museum", "--scene", "wall"], "leave out --scene"),
    (["--catalog", "--photos", "nothing"], "nothing"),
    (["--catalog", "--photos", "walk"], "photos only"),
    (["--catalog", "--photos", "tall", "tall"], "twice"),
    (["--variants", "--theme", "noir", "--background", "footage"], "footage"),
])
def test_a_wrong_request_is_refused_and_draws_nothing(job, no_drawing, args, said):
    before = job_files(job)
    with pytest.raises(RoughCutError, match=said):
        theme(job, *args)
    assert no_drawing == {"stills": [], "films": []} and job_files(job) == before


def test_the_catalogue_shows_every_design_with_the_same_photos_and_moment(job, no_drawing):
    before = job_files(job)
    result = theme(job, "--catalog", "--motion", "slide")
    (stills,) = no_drawing["stills"]
    scenes = stills["scenes"]
    assert [scene["album"]["theme"] for scene in scenes] == list(themes.CURATED)
    assert len({json.dumps([scene[key] for key in ("photos", "width", "height", "length", "fps")]) for scene in scenes}) == 1
    assert {scene["motion"] for scene in scenes} == {"calm"} and "not applied" in result["notes"][0]  # as designed
    assert all(stills["sources"]) and result["photos"] == [photo["id"] for photo in scenes[0]["photos"]]
    assert 1 <= len(result["photos"]) <= gallery_preview.PHOTOS
    assert scenes[0]["length"] - 1.5 <= stills["time"] < scenes[0]["length"]  # the group has arrived
    (sheet,) = result["sheets"]
    assert Image.open(job.directory / sheet).size[0] == 4 * (96 + gallery_preview.GAP) - gallery_preview.GAP
    after = job_files(job)
    assert set(after) - set(before) == {sheet} and all(after[name] == data for name, data in before.items())
    assert "videos" not in result and no_drawing["films"] == []


def test_variations_are_three_arrangements_on_two_backgrounds(job, no_drawing):
    result = theme(job, "--variants", "--theme", "atlas", "--photos", "wide", "tall")
    scenes = no_drawing["stills"][0]["scenes"]
    assert [(scene["album"]["variant"], scene["album"]["ground"]) for scene in scenes] == [(v, g) for v in range(3) for g in range(2)]
    assert {scene["album"]["presentation"] for scene in scenes} == {"hero-first"}
    assert [photo["id"] for photo in scenes[0]["photos"]] == ["wide", "tall"] == result["photos"]
    assert Image.open(job.directory / result["sheets"][0]).size[0] == 2 * (96 + gallery_preview.GAP) - gallery_preview.GAP


def test_a_pinned_part_is_no_longer_an_axis(job, no_drawing):
    theme(job, "--variants", "--theme", "atlas", "--variant", "3", "--presentation", "assemble", "--pace", "quick")
    scenes = no_drawing["stills"][0]["scenes"]
    assert [(scene["album"]["variant"], scene["album"]["ground"]) for scene in scenes] == [(2, 0), (2, 1)]
    assert {(scene["album"]["presentation"], scene["pace"]) for scene in scenes} == {("assemble", "quick")}
    theme(job, "--variants", "--theme", "atlas", "--background", "solid", "--color", "#102030")
    scenes = no_drawing["stills"][1]["scenes"]
    assert [scene["album"]["variant"] for scene in scenes] == [0, 1, 2]
    assert {(scene["background"]["kind"], *scene["background"]["colors"]) for scene in scenes} == {("solid", "#102030")}


def test_a_comparison_has_stills_and_one_synchronised_video(job, no_drawing):
    result = theme(job, "--compare", "noir", "museum", "linen", "--motion", "fade")
    (film,) = no_drawing["films"]
    scenes = no_drawing["stills"][0]["scenes"]
    assert [scene["album"]["theme"] for scene in scenes] == ["noir", "museum", "linen"] and {scene["motion"] for scene in scenes} == {"fade"}
    assert film["beside"] == ["design-00.html", "design-01.html", "design-02.html"]
    assert all(f'src="{name}"' in film["page"] for name in film["beside"]) and "http" not in film["page"].replace("http-equiv", "")
    assert film["rate"] == parse_rate("30000/1001") and film["handle"] == 0
    assert film["frames"] == round(scenes[0]["length"] * film["rate"]) and film["size"][0] % 2 == 0 and film["size"][1] % 2 == 0
    (video,) = result["videos"]
    assert video.startswith("sheets/") and Path(video).stem == Path(result["sheets"][0]).stem


def test_a_missing_browser_is_said_before_anything_is_written(job, monkeypatch):
    monkeypatch.setattr(photoclip, "find_chrome", lambda: None)
    before = job_files(job)
    with pytest.raises(RoughCutError, match="not installed"):
        theme(job, "--catalog")
    assert job_files(job) == before


@needs_chrome
def test_a_real_browser_draws_different_designs_and_a_moving_comparison(job):
    result = theme(job, "--compare", "noir", "minimal", "--photos", "wide", "tall")
    sheet = np.asarray(Image.open(job.directory / result["sheets"][0]).convert("RGB"), dtype=float)
    half = (sheet.shape[1] - gallery_preview.GAP) // 2
    left, right = sheet[30:-26, :half], sheet[30:-26, -half:]
    assert left.std() > 10 and right.std() > 10 and np.abs(left - right).mean() > 40  # pictures, on a dark and a light ground
    video = job.directory / result["videos"][0]
    made = decode.probe(video)
    assert made["rate"] == parse_rate("30000/1001") and abs(float(made["duration"]) - result["seconds"]) < 0.1
    frames = [frame.astype(float) for _, frame in decode.read_frames(video, tuple(made["size"]))]
    width = gallery_preview.PANEL[0]
    for panel in (slice(0, width), slice(width + gallery_preview.GAP, None)):  # both frames move, then hold
        part = [frame[gallery_preview.BAR:, panel] for frame in frames]
        assert np.abs(part[0] - part[-1]).mean() > 5 and np.abs(part[-2] - part[-1]).mean() < 1
