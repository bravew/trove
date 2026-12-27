"""The Remotion export of opening and closing scenes.

The evaluator is replaced by a small stub with known layers, so these tests are
about the export's copies and the project's renderer, not about any theme.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from types import ModuleType

import numpy as np
import pytest
from PIL import Image

import roughcut
from roughcut import export_remotion
from roughcut.common import RoughCutError, write_json
import test_export_remotion as fixtures
from test_export_remotion import build, export, item, manifest, run_ts, save, stream
from test_preview import frames_of, number, shot

footage = fixtures.footage
node_modules = fixtures.node_modules

START = 1.5015  # frame 45 of "a" at 30000/1001
SECONDS = 1.001  # 30 frames
STILLS = {"a": (90, 90, 90), "wide": (200, 200, 200)}
COVER = (60, 60, 60)

STUB = """
export function bookend(spec, frame, frames, fps, width, height) {
  const full = {left: 0, top: 0, width, height, objectFit: 'cover'};
  const words = {type: 'text', text: spec.title, style: {left: 4, top: 4, color: '#fff', fontSize: 12}};
  if (frame < 20) return [{type: 'video', style: full, index: 0, offset: frame}, words];
  if (frame < 30) return [{type: 'image', style: full, index: 1}, words];
  if (frame < 40) return [{type: 'image', style: full, index: -1}, words];
  if (frame < 50) return [{type: 'video', style: full, index: 0, offset: 500}];
  return [{type: 'shape', style: {left: 0, top: 0, width, height, background: 'rgb(150,150,150)'}}];
}
"""


@pytest.fixture
def stubs(monkeypatch, tmp_path_factory) -> list:
    """A template with the stub evaluator, and stills of one grey each."""
    template = tmp_path_factory.mktemp("template") / "remotion"
    shutil.copytree(export_remotion.TEMPLATE, template, ignore=shutil.ignore_patterns("node_modules", "out"))
    (template / "src/bookend.js").write_text(STUB, "utf-8")
    monkeypatch.setattr(export_remotion, "TEMPLATE", template)

    asked: list = []
    covers = ModuleType("roughcut.covers")

    def pick_image(job, media_doc, pick, size):
        asked.append((pick["media"], tuple(size)))
        return Image.new("RGB", size, STILLS[pick["media"]])

    covers.pick_image = pick_image
    monkeypatch.setitem(sys.modules, "roughcut.covers", covers)
    monkeypatch.setattr(roughcut, "covers", covers, raising=False)
    return asked


def scene(cover_id: str, **changes) -> dict:
    return {
        "kind": "intro", "theme": "stub", "variant": 1, "title": "old words", "subtitle": "", "stamp": "",
        "motion": "gentle", "sections": [], "beats": [], "stops": [], "cover": True, "cover_id": cover_id,
        "picks": [{"media": "a", "kind": "video", "start": START, "seconds": SECONDS, "caption": "one"},
                  {"media": "wide", "kind": "photo", "start": 0, "seconds": 0, "caption": "two"}],
        **changes,
    }


def tracks(spec: dict) -> list[dict]:
    opening = {"id": "open", "type": "title", "text": 'Hi <img src=x> "`${x}', "at": 0, "frames": 60, "bookend": spec}
    return [{"id": "V1", "kind": "video", "role": "main", "items": [opening, shot("s1", "a", 90, 60, 30)]}]


def make(root, footage, **changes):
    png = root / "cover.png"
    root.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (320, 180), COVER).save(png)
    cover_id = hashlib.sha256(png.read_bytes()).hexdigest()
    job = build(root, footage, tracks(scene(cover_id, **changes)))
    (job.directory / "covers").mkdir()
    png.replace(job.directory / "covers" / f"{cover_id}.png")
    return job


def names(project) -> set[str]:
    return {f"media/{p.name}" for p in (project / "public/media").iterdir()}


def test_the_export_copies_stills_the_exact_range_and_the_cover(footage, tmp_path, stubs):
    job = make(tmp_path, footage)
    _, project = export(job)
    made = manifest(project)
    copy = made["bookends"]["open"]
    first, second = copy["picks"]
    assert stubs == [("a", (320, 180)), ("wide", (320, 180))]
    assert first["frames"] == 30 and "video" not in second
    frames = frames_of(project / "public" / first["video"])
    # Exactly the chosen range, with no spare footage around it.
    assert len(frames) == 30
    assert [round(number(f)) for f in (frames[0], frames[4], frames[29])] == [45, 49, 74 % 50]
    assert names(project) == export_remotion._files(made)
    assert {first["file"], first["video"], second["file"], copy["cover"]} <= names(project)
    assert Image.open(project / "public" / copy["cover"]).mode == "RGB"
    report = (project / "loss-report.json").read_text("utf-8")
    assert "src/bookend.js: open" in report and "bookend_scene" not in report


@pytest.mark.usefixtures("stubs")
def test_the_browser_notices_new_media_and_ignores_new_words(footage, tmp_path):
    job = make(tmp_path, footage)
    _, project = export(job)
    made = manifest(project)
    timeline = {"schema": 1, "revision": 1, "rate": "30000/1001", "size": [320, 180], "scenes": [], "rejected": [],
                "markers": [], "tracks": tracks(scene(made["bookends"]["open"]["signature"][0]))}

    def edited(**changes):
        new = {**timeline, "tracks": tracks(scene(made["bookends"]["open"]["signature"][0], **changes))}
        new["tracks"][0]["items"][0]["text"] = "new words"
        return new

    picks = timeline["tracks"][0]["items"][0]["bookend"]["picks"]
    data = {"manifest": made, "timelines": {
        "words": edited(subtitle="s", theme="other", motion="lively"),
        "range": edited(picks=[{**picks[0], "start": 2}, picks[1]]),
        "cover off": edited(cover=False),
    }}
    found = run_ts("Object.fromEntries(Object.entries(data.timelines).map(([name, t]) => "
                   "[name, checks.problems(t, data.manifest, {sound: false}).filter((p) => p.startsWith('open'))]))",
                   data, tmp_path)
    assert found["words"] == []
    assert found["range"] == found["cover off"] == ["open: the media of the intro scene is out of date"]


def test_a_snapshot_notices_a_change_to_the_scene_it_freezes(tmp_path):
    spec = scene("0" * 64)
    opening = {"id": "open", "type": "title", "text": "t", "at": 0, "frames": 10, "bookend": spec}
    snap = {"id": "p", "type": "photo", "media": "wide", "at": 10, "frames": 10, "treatment": "snapshot"}
    timeline = {"rate": "30000/1001", "size": [320, 180],
                "tracks": [{"id": "V1", "kind": "video", "role": "main", "items": [opening, snap]}]}
    found = run_ts(
        "(() => { const t = data.timeline; const snap = t.tracks[0].items[1];"
        " const m = {baked: {p: {file: 'f', head: 0, frames: 10, signature: timeline.snapshotSignature(t, snap),"
        " bookend: structuredClone(t.tracks[0].items[0].bookend)}}};"
        " const before = checks.movieOf(t, m, snap, [0, 10]); t.tracks[0].items[0].bookend.theme = 'other';"
        " return [before, checks.movieOf(t, m, snap, [0, 10])]; })()", {"timeline": timeline}, tmp_path)
    assert found == [{"file": "f", "first": 0}, {"problem": "p: the snapshot clip is out of date"}]


@pytest.mark.parametrize(("changes", "review", "message"), [
    ({"cover_id": "../../job"}, None, "64 lower-case hex"),
    ({"cover_id": "0" * 64}, None, "is missing"),
    ({"picks": [{"media": "zz", "kind": "video", "start": 0, "seconds": 1, "caption": ""}]}, None, "not a video"),
    ({"picks": [{"media": "a", "kind": "video", "start": 99, "seconds": 1, "caption": ""}]}, None, "outside the video"),
    ({}, {"files": {"a": {"review": {"skip": "private"}}}}, "left out"),
])
@pytest.mark.usefixtures("stubs")
def test_media_that_may_not_be_used_stops_the_export_before_it_writes(footage, tmp_path, changes, review, message):
    job = make(tmp_path, footage)
    timeline = tracks({**item({"tracks": tracks(scene("1" * 64))}, "open")["bookend"], **changes})
    if "cover_id" not in changes:
        timeline[0]["items"][0]["bookend"]["cover"] = False
    save(job, {"schema": 1, "revision": 2, "rate": "30000/1001", "size": [320, 180], "scenes": [], "rejected": [],
               "markers": [], "tracks": timeline})
    if review:
        write_json(job.directory / "analysis.json", review)
    with pytest.raises(RoughCutError, match=message):
        export(job)
    assert not list(job.directory.glob("exports/*/remotion/public/media/*"))


@pytest.mark.usefixtures("stubs")
def test_an_older_custom_project_keeps_its_code_and_gets_no_scene_media(footage, tmp_path):
    job = make(tmp_path, footage)
    _, project = export(job)
    scene_media = {p[key] for p in manifest(project)["bookends"]["open"]["picks"] for key in ("file", "video") if key in p}
    layer = project / "src/Layer.tsx"
    older = layer.read_text("utf-8").replace("bookendOf(item", "other(item").replace("bookendOf(manifest", "other(manifest")
    layer.write_text(older, "utf-8")
    export(job, "--into", str(project))
    assert layer.read_text("utf-8") == older
    assert "bookends" not in manifest(project) and not scene_media & names(project)
    report = (project / "loss-report.json").read_text("utf-8")
    assert "bookend_scene" in report and "src/Layer.tsx" in report


@pytest.mark.usefixtures("stubs")
def test_remotion_draws_the_scene(footage, tmp_path, node_modules):  # noqa: F811
    job = make(tmp_path, footage)
    _, project = export(job)
    (project / "node_modules").symlink_to(node_modules, target_is_directory=True)
    for command in (["node_modules/.bin/tsc"], ["node_modules/.bin/remotion", "render", "Cut", "out/cut.mp4"],
                    ["node_modules/.bin/remotion", "render", "Shot", "out/shot.mp4", '--props={"item": "open"}', "--muted"]):
        done = subprocess.run(command, cwd=project, capture_output=True, text=True, check=False)
        assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    assert int(stream(project / "out/shot.mp4")["nb_read_frames"]) == 60
    assert int(stream(project / "out/cut.mp4")["nb_read_frames"]) == 90
    frames = frames_of(project / "out/cut.mp4")
    middle = np.array([np.median(f) for f in frames])
    # The video layer shows the frame its offset names, and holds its last one.
    for at, source in ((0, 45), (1, 46), (4, 49), (7, 52 % 50), (19, 64 % 50), (45, 74 % 50)):
        assert abs(number(frames[at]) - source) <= 0.75, (at, number(frames[at]), source)
    for at, grey in ((25, STILLS["wide"][0]), (35, COVER[0]), (55, 150)):
        assert abs(middle[at] - (16 + grey * 219 / 255)) <= 4, (at, middle[at])
    # The title's own words are on the picture, shown as text.
    assert frames[25][4:20, 4:120].max() > 225 and frames[25][4:20, 4:120].min() < 190


def test_remotion_renders_the_real_themes_from_real_stills(footage, tmp_path, node_modules):  # noqa: F811
    """The shipped evaluator and stills: it type-checks and renders, moving video included."""
    words = {"subtitle": "Sub", "stamp": "2026", "motion": "gentle", "sections": [], "beats": [], "stops": [], "cover": False}
    picks = scene("", cover=False)["picks"]
    items = [
        {"id": "open", "type": "title", "text": "Opening", "at": 0, "frames": 90,
         "bookend": {"kind": "intro", "theme": "THEME_IN", "variant": 1, "picks": picks, **words}},
        shot("s1", "a", 90, 90, 30),
        {"id": "close", "type": "title", "text": "Closing", "at": 120, "frames": 60, "transition": {"kind": "dissolve", "frames": 10},
         "bookend": {"kind": "outro", "theme": "THEME_OUT", "variant": 2, "picks": picks, **words}},
    ]
    themes = run_ts("(await import(data)).themes",
                    (export_remotion.TEMPLATE / "src/bookend.js").as_uri(), tmp_path)
    items[0]["bookend"]["theme"], items[2]["bookend"]["theme"] = themes["intro"][0], themes["outro"][0]
    job = build(tmp_path, footage, [{"id": "V1", "kind": "video", "role": "main", "items": items}])
    _, project = export(job)
    (project / "node_modules").symlink_to(node_modules, target_is_directory=True)
    for command in (["node_modules/.bin/tsc"], ["node_modules/.bin/remotion", "render", "Cut", "out/cut.mp4"]):
        done = subprocess.run(command, cwd=project, capture_output=True, text=True, check=False)
        assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    frames = frames_of(project / "out/cut.mp4")
    assert len(frames) == 180 and frames[[10, 60, 150]].std(axis=(1, 2)).min() > 5
