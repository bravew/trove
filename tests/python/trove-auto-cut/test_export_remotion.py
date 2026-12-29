"""The Remotion project: data, copies, refresh, and the TypeScript port of the preview's rules.

Most tests need only Python and ffmpeg.  Those that run the TypeScript rules need
a ``node`` that reads ``.ts``.  One renders with Remotion and needs the template's
``node_modules``; see ``node_modules`` below.
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import subprocess
import wave
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageOps

from roughcut import cli, color, export_remotion, photoclip, picture, preview, soundtrack
from roughcut.common import Job, RoughCutError, read_json, write_json
from roughcut.timeline import validate_media, validate_timeline
from test_preview import RATE, SIZE, _ffmpeg, frames_of, number, numbered, shot

TEMPLATE = export_remotion.TEMPLATE
HOSTILE = 'Hi <img src=x onerror=alert(1)> {process.exit()} </AbsoluteFill> "`${x}'
MODULES_ENV = "TROVE_ROUGHCUT_REMOTION_NODE_MODULES"


def _video(item_id: str, path: str, rate: str, seconds: int, *, sound: bool) -> dict:
    return {"id": item_id, "path": path, "kind": "video", "duration": f"{seconds}/1", "rate": rate,
            "size": list(SIZE), "has_audio": sound}


MEDIA = {"schema": 1, "files": [
    _video("a", "a 2997.mp4", "30000/1001", 6, sound=True),
    _video("h", "h hevc.mp4", "60000/1001", 4, sound=True),
    _video("c", "c 23976.mp4", "24000/1001", 4, sound=False),
    _video("mp", "map.mp4", "30000/1001", 2, sound=False),
    {"id": "wide", "path": "wide é.jpg", "kind": "photo", "size": [900, 500]},
    {"id": "tall", "path": "tall.jpg", "kind": "photo", "size": [400, 900]},
    {"id": "mu", "path": "music.m4a", "kind": "audio", "duration": "12/1"},
]}


def _still(path: Path, size: tuple[int, int]) -> None:
    image = Image.linear_gradient("L").resize(size).convert("RGB")
    draw = ImageDraw.Draw(image)
    for x in range(0, size[0], 100):
        draw.line([(x, 0), (x, size[1])], fill=(220, 40, 40), width=6)
    draw.ellipse([size[0] * 0.6, size[1] * 0.2, size[0] * 0.8, size[1] * 0.45], fill=(250, 220, 30))
    image.save(path, quality=92)


@pytest.fixture(scope="module")
def footage(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("shots #é")
    numbered(root / "a 2997.mp4", "30000/1001", 6)
    numbered(root / "c 23976.mp4", "24000/1001", 4, tone=None)
    numbered(root / "map.mp4", "30000/1001", 2, tone=None)
    # An HEVC source where this ffmpeg can write one: the copy must still be H.264.
    encoders = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    if "libx265" in encoders:
        _ffmpeg("-i", str(root / "a 2997.mp4"), "-vf", "fps=60000/1001,geq=lum='20+4*mod(N,50)':cb=128:cr=128",
                "-t", "4", "-c:v", "libx265", "-x265-params", "qp=4:log-level=none", "-tag:v", "hvc1", "-c:a", "aac",
                str(root / "h hevc.mp4"))
    else:
        numbered(root / "h hevc.mp4", "60000/1001", 4)
    _still(root / "wide é.jpg", (900, 500))
    _still(root / "tall.jpg", (400, 900))
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=12", "-c:a", "aac", str(root / "music.m4a"))
    return root


def cut() -> list[dict]:
    """Eight seconds with a dissolve, moves, a map, a gap, a card, a snapshot and an overlay."""
    def still(item_id, media, at, frames, move, **extra):
        return {"id": item_id, "type": "photo", "media": media, "at": at, "frames": frames, "move": move, **extra}

    def diss(frames):
        return {"transition": {"kind": "dissolve", "frames": frames}}

    main = [
        shot("s1", "a", 0, 0, 40),
        shot("s2", "h", 30, 40, 40, **diss(10)),
        shot("x1", "mp", 0, 80, 20, kind="map"),
        still("p1", "wide", 110, 30, "push-in", focus=[0.7, 0.32]),
        still("p2", "tall", 140, 30, "pan-right", **diss(8)),
        shot("s3", "c", 12, 170, 30),
        {"id": "card", "type": "title", "text": "The end", "at": 200, "frames": 20, **diss(6)},
        still("p3", "wide", 220, 20, "none", treatment="snapshot"),
    ]
    over = [{"id": "t1", "type": "title", "text": HOSTILE, "at": 5, "frames": 20}, shot("b1", "c", 24, 45, 15, kind="broll")]
    music = [{"id": "m1", "type": "clip", "media": "mu", "in": "0/1", "at": 0, "frames": 240}]
    return [
        {"id": "V1", "kind": "video", "role": "main", "items": main},
        {"id": "V2", "kind": "video", "role": "overlay", "items": over},
        {"id": "A1", "kind": "audio", "role": "music", "items": music},
    ]


def build(root: Path, footage: Path, tracks: list[dict] | None = None) -> Job:
    job = Job(root / "job é #1")
    job.directory.mkdir(parents=True)
    write_json(job.job_file, {"schema": 1, "media_root": str(footage)})
    write_json(job.media_file, validate_media(MEDIA))
    save(job, {"schema": 1, "revision": 1, "rate": "30000/1001", "size": list(SIZE), "scenes": [], "rejected": [],
               "markers": [], "tracks": tracks or cut()})
    return job


def save(job: Job, timeline: dict) -> None:
    write_json(job.timeline_file, validate_timeline(timeline, media=MEDIA))


def export(job: Job, *extra: str) -> tuple[dict, Path]:
    args = cli.build_parser().parse_args(["export", "--to", "remotion", "--job", str(job.directory), *extra])
    result = args.handler(args)
    return result, job.directory / result["output"]


def manifest(project: Path) -> dict:
    return read_json(project / export_remotion.MANIFEST)


def item(timeline: dict, item_id: str) -> dict:
    return next(i for track in timeline["tracks"] for i in track["items"] if i["id"] == item_id)


def shorten(timeline: dict, item_id: str, by: int) -> dict:
    """Trim a main shot and close up everything after it, the music too."""
    target = item(timeline, item_id)
    end = target["at"] + target["frames"]
    target["frames"] -= by
    for later in timeline["tracks"][0]["items"]:
        if later["at"] >= end:
            later["at"] -= by
    for music in timeline["tracks"][-1]["items"]:
        music["frames"] -= by
    return timeline


def stream(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
         "stream=codec_name,pix_fmt,width,height,r_frame_rate,avg_frame_rate,nb_read_frames", "-of", "json", str(path)],
        capture_output=True, check=True, text=True).stdout
    return json.loads(out)["streams"][0]


@pytest.fixture(scope="module")
def exported(footage, tmp_path_factory):
    """One export for the tests that only read it."""
    job = build(tmp_path_factory.mktemp("remotion"), footage)
    result, project = export(job)
    return SimpleNamespace(job=job, result=result, project=project, manifest=manifest(project))


# ── the data ─────────────────────────────────────────────────────────────────

def test_the_project_imports_the_jobs_timeline_and_keeps_no_copy(exported):
    source = (exported.project / "src/generated/timeline.ts").read_text("utf-8")
    relative = json.loads(re.search(r"^import data from (.+);$", source, re.M).group(1))
    assert (exported.project / "src/generated" / relative).resolve() == exported.job.timeline_file.resolve()
    assert not Path(relative).is_absolute() and "\\" not in relative
    for found in exported.project.rglob("*.json"):
        assert "tracks" not in json.loads(found.read_text("utf-8")), found
    assert read_json(exported.project / ".roughcut.json")["job"] == "../../.."


def test_paths_in_the_project_are_relative(exported):
    text = (exported.project / export_remotion.MANIFEST).read_text("utf-8")
    assert str(exported.job.directory) not in text and "shots #" not in text
    for kind in ("videos", "photos", "baked"):
        for copy in exported.manifest[kind].values():
            assert copy["file"].startswith("media/") and (exported.project / "public" / copy["file"]).is_file()


def test_what_the_export_reports(exported):
    result = exported.result
    assert result["target"] == "remotion" and result["revision"] == 1 and result["frames"] == 240
    assert result["output"] == os.path.join("exports", "r001", "remotion")
    assert result["copies"] == 8 and result["lost"] == len(read_json(exported.project / "loss-report.json")["lost"])


def test_loss_report_and_export_manifest(exported):
    report = read_json(exported.project / "loss-report.json")
    assert report["target"] == "remotion"
    assert {(entry["kind"], entry.get("item")) for entry in report["lost"]} == {
        ("sound_mixed", None), ("photo_baked", "p3"), ("bit_depth", None)}
    listed = read_json(exported.project / "export.json")
    assert listed["loss_report"] == report
    for name in listed["files"]:
        assert (exported.project / name).is_file(), name


def test_styled_transitions_and_loops_are_reported_lost(footage, tmp_path):
    tracks = cut()
    item({"tracks": tracks}, "s2")["transition"] = {"kind": "dissolve", "frames": 10, "style": "zoom"}
    job = build(tmp_path, footage, tracks)
    timeline = read_json(job.timeline_file)
    timeline["features"] = {"loop": {"frames": 10, "style": "blur"}}
    save(job, timeline)
    _, project = export(job)
    lost = read_json(project / "loss-report.json")["lost"]
    styles = [entry for entry in lost if entry["kind"] == "transition_style"]
    assert [(entry["item"], entry["style"]) for entry in styles] == [("s2", "zoom")]
    assert "plain cross fade" in styles[0]["detail"]
    loops = [entry for entry in lost if entry["kind"] == "loop"]
    assert [(entry["frames"], entry["style"]) for entry in loops] == [(10, "blur")]
    assert "not drawn" in loops[0]["detail"]
    copies = manifest(project)
    assert copies["videos"]["s1"]["frames"] == 5 + 40 + 5 + 30
    assert copies["baked"]["p3"]["frames"] == 20 + 5


def test_disabled_tracks_get_no_copy(footage, tmp_path):
    tracks = cut()
    tracks[1]["enabled"] = False
    _, project = export(build(tmp_path, footage, tracks))
    assert "b1" not in manifest(project)["videos"]
    lost = read_json(project / "loss-report.json")["lost"]
    assert [entry["track"] for entry in lost if entry["kind"] == "disabled_track"] == ["V2"]


def test_title_text_is_data_and_never_code(exported):
    for source in (exported.project / "src").rglob("*.ts*"):
        text = source.read_text("utf-8")
        assert HOSTILE not in text and "onerror" not in text, source
        assert "dangerouslySetInnerHTML" not in text and "innerHTML" not in text and "eval(" not in text, source
    assert item(read_json(exported.job.timeline_file), "t1")["text"] == HOSTILE


# ── the media ────────────────────────────────────────────────────────────────

def test_copies_are_constant_rate_h264_of_the_stated_length(exported):
    copies = {**exported.manifest["videos"], **exported.manifest["baked"]}
    assert set(copies) == {"s1", "s2", "x1", "s3", "b1", "p3"}
    for item_id, copy in copies.items():
        info = stream(exported.project / "public" / copy["file"])
        assert (info["codec_name"], info["pix_fmt"], info["width"], info["height"]) == ("h264", "yuv420p", *SIZE), item_id
        assert info["r_frame_rate"] == info["avg_frame_rate"] == "30000/1001", item_id
        assert int(info["nb_read_frames"]) == copy["frames"], item_id


def test_copies_hold_the_ranges_used_with_handles(exported):
    videos = exported.manifest["videos"]
    # s1 starts its file: no spare before it, half of s2's dissolve plus one second after it.
    assert (videos["s1"]["start"], videos["s1"]["frames"]) == ("0/1", 40 + 5 + 30)
    # s2 starts 30 frames into its file, so that is all the spare there is before it.
    assert (videos["s2"]["start"], videos["s2"]["frames"]) == ("0/1", 30 + 40 + 30)
    for item_id, source_frame in (("s1", lambda n: n), ("s2", lambda n: 2 * n)):
        copy = videos[item_id]
        frames = frames_of(exported.project / "public" / copy["file"])
        first = round(Fraction(copy["start"]) * RATE)
        for index in (0, 7, copy["frames"] - 1):
            assert number(frames[index]) == pytest.approx(source_frame(first + index) % 50, abs=0.6), (item_id, index)


def test_the_sound_is_exactly_as_long_as_the_programme(exported):
    with wave.open(str(exported.project / "public" / export_remotion.SOUND)) as sound:
        assert sound.getframerate() == soundtrack.RATE
        assert sound.getnframes() == soundtrack.sample(240, RATE)


def test_sound_stops_at_the_last_picture(footage, tmp_path):
    tracks = cut()
    tracks[2]["items"][0]["frames"] = 300
    result, project = export(build(tmp_path, footage, tracks))
    assert result["frames"] == 240
    with wave.open(str(project / "public" / export_remotion.SOUND)) as sound:
        assert sound.getnframes() == soundtrack.sample(240, RATE)


def test_colour_is_burnt_into_the_copies(footage, tmp_path):
    job = build(tmp_path, footage)
    _, plain = export(job)
    before = frames_of(plain / "public" / manifest(plain)["videos"]["s1"]["file"]).mean()
    for argv in (["plan"], ["set", "--item", "s1", "--exposure", "-0.3", "--reason", "test"], ["on"]):
        color.run_color_command(cli.build_parser().parse_args(["color", *argv, "--job", str(job.directory)]))
    _, graded = export(job)
    after = frames_of(graded / "public" / manifest(graded)["videos"]["s1"]["file"]).mean()
    assert after < before - 5
    assert manifest(graded)["colour"] == read_json(job.timeline_file)["color_hash"]
    assert "colour" in {entry["kind"] for entry in read_json(graded / "loss-report.json")["lost"]}


# ── refresh ──────────────────────────────────────────────────────────────────

def test_refresh_follows_the_timeline_and_keeps_edited_code(footage, tmp_path):
    job = build(tmp_path, footage)
    _, project = export(job)
    old = manifest(project)
    edited = project / "src/components/Title.tsx"
    edited.write_text(edited.read_text("utf-8") + "// mine\n", "utf-8")

    timeline = shorten(read_json(job.timeline_file), "s3", 12)
    item(timeline, "s1")["in"] = "1001/500"  # frame 60, a second past its handle
    save(job, timeline)
    result, same = export(job, "--into", str(project))

    assert same.resolve() == project.resolve() and result["frames"] == 228
    new = manifest(project)
    assert new["videos"]["s1"]["start"] != old["videos"]["s1"]["start"]
    assert new["videos"]["s3"]["frames"] == old["videos"]["s3"]["frames"] - 12
    assert new["sound"]["signature"] != old["sound"]["signature"]
    kept = {copy["file"] for kind in ("videos", "photos", "baked") for copy in new[kind].values()}
    assert {f"media/{p.name}" for p in (project / "public/media").iterdir()} == kept
    assert edited.read_text("utf-8").endswith("// mine\n")
    assert any("src/components/Title.tsx" in note for note in read_json(project / "loss-report.json")["notes"])


def test_refresh_refuses_folders_that_are_not_this_jobs_project(footage, tmp_path):
    job = build(tmp_path / "one", footage)
    other = build(tmp_path / "two", footage)
    _, project = export(other)
    with pytest.raises(RoughCutError, match="another job"):
        export(job, "--into", str(project))
    folder = tmp_path / "mine"
    folder.mkdir()
    (folder / "notes.txt").write_text("keep", "utf-8")
    with pytest.raises(RoughCutError, match="not a Remotion project"):
        export(job, "--into", str(folder))
    assert [p.name for p in folder.iterdir()] == ["notes.txt"]
    args = cli.build_parser().parse_args(["export", "--to", "otio", "--into", str(folder), "--job", str(job.directory)])
    with pytest.raises(RoughCutError, match="--to remotion"):
        args.handler(args)


def test_refresh_only_prunes_generated_copies():
    with pytest.raises(RoughCutError, match="invalid generated media"):
        export_remotion._files({"videos": {"shot": {"file": "notes.txt"}}})


def test_missing_footage_is_named(footage, tmp_path):
    job = build(tmp_path, footage)
    media = read_json(job.media_file)
    media["files"][0]["path"] = "gone.mp4"
    write_json(job.media_file, media)
    with pytest.raises(RoughCutError, match="a is missing: gone.mp4"):
        export(job)


# ── editable albums ──────────────────────────────────────────────────────────

def album_cut() -> list[dict]:
    """Two galleries of the same two photos, dissolving into each other."""
    def gallery(item_id, at, frames, **extra):
        return {"id": item_id, "type": "photo", "media": "wide", "panels": ["tall"], "treatment": "gallery",
                "at": at, "frames": frames, **extra}

    return [{"id": "V1", "kind": "video", "role": "main", "items": [
        gallery("g1", 0, 90), gallery("g2", 90, 60, transition={"kind": "dissolve", "frames": 10})]}]


def build_album(root: Path, footage: Path, **choice: object) -> Job:
    job = build(root, footage, album_cut())
    themed(job, {"theme": "editorial", "edition": 2, **choice})
    return job


def themed(job: Job, gallery: dict) -> None:
    timeline = read_json(job.timeline_file)
    timeline["features"] = {"gallery": gallery}
    save(job, timeline)


def media_names(project: Path) -> set[str]:
    return {f"media/{path.name}" for path in (project / "public/media").iterdir()}


@pytest.fixture(scope="module")
def album(footage, tmp_path_factory):
    job = build_album(tmp_path_factory.mktemp("album"), footage)
    result, project = export(job)
    return SimpleNamespace(job=job, result=result, project=project, manifest=manifest(project))


def test_a_curated_gallery_is_exported_as_photos_and_a_scene(album):
    assert set(album.manifest["albums"]) == {"g1", "g2"} and not album.manifest["baked"]
    listed = read_json(album.project / "export.json")["files"]
    for copy in album.manifest["albums"].values():
        scene = copy["scene"]
        assert scene["album"]["theme"] == "editorial" and (scene["width"], scene["height"]) == SIZE
        assert [photo["id"] for photo in scene["photos"]] == ["wide", "tall"]
        for photo in scene["photos"]:
            assert photo["caption"] == [] and f"public/{photo['src']}" in listed
            with Image.open(album.project / "public" / photo["src"]) as image:
                assert image.size == (photo["w"], photo["h"])
    assert media_names(album.project) == export_remotion._files(album.manifest)
    text = (album.project / export_remotion.MANIFEST).read_text("utf-8")
    assert str(album.job.directory) not in text and "shots #" not in text
    report = read_json(album.project / "loss-report.json")
    assert "photo_baked" not in {entry["kind"] for entry in report["lost"]}
    assert any("src/album.js" in note and "g1, g2" in note for note in report["notes"])


def test_edits_to_an_album_need_a_refresh(album, tmp_path):
    original = read_json(album.job.timeline_file)

    def edit(change) -> dict:
        timeline = json.loads(json.dumps(original))
        change(timeline)
        return timeline

    edits = {
        "nothing": lambda t: None,
        "order": lambda t: item(t, "g1").update(media="tall", panels=["wide"]),
        "length": lambda t: item(t, "g2").update(frames=45),
        "theme": lambda t: t["features"]["gallery"].update(theme="noir"),
        "baked now": lambda t: item(t, "g1").update(treatment="collage"),
    }
    data = {"manifest": album.manifest, "timelines": {name: edit(change) for name, change in edits.items()}}
    found = run_ts("Object.fromEntries(Object.entries(data.timelines).map("
                   "([name, t]) => [name, checks.problems(t, data.manifest, {sound: false})]))", data, tmp_path)
    assert found["nothing"] == []
    assert found["order"] == ["g1: the gallery is out of date"]
    assert found["length"] == ["g2: the gallery is out of date"]
    assert found["theme"] == ["g1: the gallery is out of date", "g2: the gallery is out of date"]
    # g2 is then the first gallery in turn, so it takes another arrangement.
    assert found["baked now"] == ["g1: the snapshot clip is out of date", "g2: the gallery is out of date"]


def test_refresh_replaces_album_photos_and_bakes_what_album_js_cannot_draw(footage, tmp_path):
    job = build_album(tmp_path, footage)
    _, project = export(job)
    first = media_names(project)
    timeline = read_json(job.timeline_file)
    item(timeline, "g2").update(media="tall", panels=["wide"])
    item(timeline, "g1").update(treatment="collage")
    save(job, timeline)
    export(job, "--into", str(project))
    made = manifest(project)
    assert [photo["id"] for photo in made["albums"]["g2"]["scene"]["photos"]] == ["tall", "wide"]
    assert set(made["albums"]) == {"g2"} and set(made["baked"]) == {"g1"}
    assert media_names(project) == export_remotion._files(made)
    assert not {name for name in first if name.startswith("media/g1-")} & media_names(project)

    themed(job, {"theme": "museum"})  # saved before editions: the older scenes
    export(job, "--into", str(project))
    made = manifest(project)
    assert made["albums"] == {} and set(made["baked"]) == {"g1", "g2"}
    assert media_names(project) == export_remotion._files(made)
    assert all(name.endswith(".mp4") for name in media_names(project))


@pytest.mark.parametrize("ground", ["paper", "image"])
def test_an_albums_own_background_is_copied_and_replaced(footage, tmp_path, ground):
    job = build_album(tmp_path, footage)
    _still(job.directory / "bg source.jpg", (320, 180))
    themed(job, {"theme": "editorial", "edition": 2, "background": {"kind": ground, "image": "bg source.jpg"}})
    _, project = export(job)
    made = manifest(project)
    background = made["albums"]["g1"]["scene"]["background"]
    assert background["kind"] == ground and (project / "public" / background["src"]).is_file()
    assert media_names(project) == export_remotion._files(made)
    themed(job, {"theme": "editorial", "edition": 2})
    export(job, "--into", str(project))
    assert "src" not in manifest(project)["albums"]["g1"]["scene"]["background"]
    assert media_names(project) == export_remotion._files(manifest(project))


def test_a_project_with_older_code_gets_clips_it_can_show(footage, tmp_path):
    job = build_album(tmp_path, footage)
    _, project = export(job)
    layer = project / "src/Layer.tsx"
    layer.write_text("// written by an earlier export\n", "utf-8")
    export(job, "--into", str(project))
    made = manifest(project)
    assert made["albums"] == {} and set(made["baked"]) == {"g1", "g2"}
    assert layer.read_text("utf-8") == "// written by an earlier export\n"
    notes = read_json(project / "loss-report.json")["notes"]
    assert any("older than editable albums" in note and "g1, g2" in note for note in notes)


# ── licence and packages ─────────────────────────────────────────────────────

def test_the_licence_is_stated_before_anything_is_installed(footage, tmp_path, capsys):
    result, project = export(build(tmp_path, footage))
    printed = capsys.readouterr().err
    assert printed.startswith("licence: ") and result["licence"] in printed
    note = (project / "LICENCE-NOTE.md").read_text("utf-8")
    for words in ("free for individuals", "non-profits", "up to 3 people", "Company License", "5.0", "not legal advice"):
        assert words in note, words
    assert "LICENCE-NOTE.md" in (project / "README.md").read_text("utf-8")
    assert not (project / "node_modules").exists()


def test_every_package_is_pinned_and_the_lockfile_agrees():
    package = read_json(TEMPLATE / "package.json")
    lock = read_json(TEMPLATE / "package-lock.json")
    root = lock["packages"][""]
    for section in ("dependencies", "devDependencies"):
        assert root[section] == package[section]
        for name, version in package[section].items():
            assert re.fullmatch(r"\d+\.\d+\.\d+", version), name
            assert lock["packages"][f"node_modules/{name}"]["version"] == version, name
    pinned = package["dependencies"]["remotion"]
    assert pinned.startswith("4.")
    for path, entry in lock["packages"].items():
        name = path.rpartition("node_modules/")[2]
        if name == "remotion" or name.startswith("@remotion/"):
            assert entry["version"] == pinned, name
        if path:
            assert entry["resolved"].startswith("https://registry.npmjs.org/"), name
    sources = "".join(p.read_text("utf-8") for p in (TEMPLATE / "src").rglob("*.ts*"))
    assert "licenseKey" not in sources + (TEMPLATE / "remotion.config.ts").read_text("utf-8")


# ── the TypeScript rules ─────────────────────────────────────────────────────

def run_ts(body: str, data: object, tmp_path: Path) -> object:
    """Run ``body`` in node with the template's rules imported and ``data`` as input."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = tmp_path / "rules.mjs"
    imports = "".join(f"import * as {name} from {json.dumps((TEMPLATE / 'src' / f'{name}.ts').as_uri())};\n"
                      for name in ("timeline", "checks", "photo"))
    script.write_text(f"{imports}import {{readFileSync}} from 'node:fs';\n"
                      "const data = JSON.parse(readFileSync(0, 'utf8'));\n"
                      f"process.stdout.write(JSON.stringify({body}));\n", "utf-8")
    done = subprocess.run([node, str(script)], input=json.dumps(data), capture_output=True, text=True, encoding="utf-8")
    if "ERR_UNKNOWN_FILE_EXTENSION" in done.stderr:
        pytest.skip("this node cannot run TypeScript files (needs 22.18 or newer)")
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def random_timeline(seed: int) -> dict:
    pick = random.Random(seed)
    main, at = [], 0
    for index in range(8):
        at += pick.choice([0, 0, 0, 7])
        entry = {"id": f"s{index}", "type": pick.choice(["clip", "clip", "title"]), "at": at, "frames": pick.randint(20, 50)}
        if pick.random() < 0.5:
            entry["transition"] = {"kind": "dissolve", "frames": pick.randint(2, 15)}
        main.append(entry)
        at += entry["frames"]
    tracks = [{"id": "V1", "kind": "video", "role": "main", "items": main}]
    for number_, kind in enumerate(("broll", "title"), 2):
        items, start = [], pick.randint(0, 30)
        for index in range(4):
            items.append({"id": f"{kind}{index}", "type": kind, "at": start, "frames": pick.randint(5, 60)})
            start += items[-1]["frames"] + pick.randint(0, 40)
        tracks.append({"id": f"V{number_}", "kind": "video", "role": "overlay", "items": items,
                       "enabled": pick.random() < 0.8})
    return {"tracks": tracks}


def test_segments_match_the_preview(tmp_path):
    timelines = [random_timeline(seed) for seed in range(200)]
    found = run_ts("data.map(timeline.flatten)", timelines, tmp_path)
    for seed, (mine, theirs) in enumerate(zip(found, timelines)):
        expected = [{"start": s.start, "frames": s.frames, "a": s.a, "b": s.b, "fadeStart": s.fade_start,
                     "fadeFrames": s.fade_frames, "texts": list(s.texts)} for s in picture.flatten(theirs)]
        assert mine == expected, seed


def test_photo_moves_match_the_preview(tmp_path):
    size = list(SIZE)
    cases = [
        {"photo": shape, "size": size, "item": {"move": move, "focus": focus, "frames": 30},
         "index": index, "seen": seen}
        for shape in ([900, 500], [400, 900], [1200, 400], [901, 601])
        for move in ("none", "push-in", "push-out", "pan-left", "pan-right", "pan-up", "pan-down")
        for focus in (None, [0.7, 0.32], [0.02, 0.97])
        for index in (-5, 0, 11, 29, 34)
        for seen in ([0, 0], [5, 5])
    ]
    found = run_ts("data.map((c) => photo.photoView(c.photo, c.size, c.item, c.index, c.seen))", cases, tmp_path)
    for case, view in zip(cases, found):
        shape, move, focus = tuple(case["photo"]), case["item"]["move"], case["item"]["focus"]
        zoom, inset = 1.0, 1.0
        if move != "none":
            zoom = picture.focus_zoom(shape, SIZE, focus) if focus else picture.MOVE_ZOOM
            inset = 2 - zoom if move.startswith("pan") else 1.0
        board = picture.photo_board(Image.new("RGB", shape), SIZE, zoom, focus, inset)
        assert view["board"] == list(board.size), case
        box = [0, 0, *board.size]
        if move != "none":
            point = picture.board_point(shape, SIZE, focus, zoom, inset) if focus else None
            head, tail = case["seen"]
            last = max(1, case["item"]["frames"] + head + tail - 1)
            progress = min(1.0, max(0.0, (case["index"] + head) / last))
            box = picture.move_box(move, progress, board.size, point, zoom, glide=bool(head or tail))
        assert view["box"] == pytest.approx(list(box), abs=1e-6), case
        if not picture.fills_frame(shape, SIZE):
            whole = ImageOps.contain(Image.new("RGB", shape), (round(SIZE[0] * inset), round(SIZE[1] * inset)))
            rect = view["photo"]
            assert (rect["width"], rect["height"]) == whole.size, case
            assert (rect["left"], rect["top"]) == ((board.width - whole.width) // 2, (board.height - whole.height) // 2)


def test_a_filled_photo_is_cropped_like_the_preview(tmp_path):
    photo = Image.linear_gradient("L").resize((900, 600)).convert("RGB")
    ImageDraw.Draw(photo).ellipse([500, 100, 700, 300], fill=(250, 220, 30))
    move = {"move": "push-in", "focus": [0.8, 0.2], "frames": 30}
    cases = [{"index": index} for index in (0, 15, 29)]
    found = run_ts("data.cases.map((c) => photo.photoView([900, 600], data.size, data.item, c.index))",
                   {"size": list(SIZE), "item": move, "cases": cases}, tmp_path)
    for case, view in zip(cases, found):
        rect = view["photo"]
        sx, sy = rect["width"] / photo.width, rect["height"] / photo.height
        board = photo.resize(tuple(view["board"]), Image.Resampling.LANCZOS,
                             box=(-rect["left"] / sx, -rect["top"] / sy,
                                  (view["board"][0] - rect["left"]) / sx, (view["board"][1] - rect["top"]) / sy))
        mine = picture.rgb_to_yuv(board.resize(SIZE, Image.Resampling.BICUBIC, box=tuple(view["box"])))
        theirs = next(picture.photo_frames(photo, SIZE, move, case["index"], 1))
        assert np.abs(mine.astype(int) - theirs).mean() < 1, case


def test_snapshot_signature_tracks_the_shot_behind_and_its_dissolve(tmp_path):
    def case(under_frames=60, dissolve=10):
        return {
            "rate": "30000/1001", "size": list(SIZE),
            "tracks": [
                {"id": "V1", "kind": "video", "role": "main", "items": [
                    {"id": "s0", "type": "clip", "media": "a", "in": "0/1", "at": 0, "frames": 10},
                    {"id": "s1", "type": "clip", "media": "a", "in": "0/1", "at": 10, "frames": under_frames,
                     "transition": {"kind": "dissolve", "frames": dissolve}},
                ]},
                {"id": "V2", "kind": "video", "role": "overlay", "items": [
                    {"id": "p1", "type": "photo", "media": "wide", "at": 20, "frames": 20, "treatment": "snapshot"},
                ]},
            ],
        }

    timelines = {"base": case(), "under frames": case(under_frames=70), "under seen": case(dissolve=8)}
    found = run_ts(
        "Object.fromEntries(Object.entries(data.timelines).map(([name, t]) => "
        "[name, timeline.snapshotSignature(t, timeline.itemsById(t).get('p1'))]))",
        {"timelines": timelines}, tmp_path)
    for name, timeline in timelines.items():
        photo = next(i for track in timeline["tracks"] for i in track["items"] if i["id"] == "p1")
        under = picture.snapshot_backgrounds(timeline).get("p1")
        assert found[name] == export_remotion.snapshot_signature(timeline, photo, under), name
    assert len({json.dumps(value) for value in found.values()}) == 3


def test_edits_that_need_a_refresh_are_noticed(exported, tmp_path):
    original = read_json(exported.job.timeline_file)

    def edit(change) -> dict:
        timeline = json.loads(json.dumps(original))
        change(timeline)
        return timeline

    edits = {
        "nothing": lambda t: None,
        "overlay title": lambda t: item(t, "t1").update(text="new"),
        "slip within the handles": lambda t: item(t, "s3").update({"in": "1001/2000"}),  # frame 15
        "half a frame": lambda t: item(t, "s3").update({"in": "1001/2400"}),  # frame 12.5
        "too long": lambda t: item(t, "b1").update(frames=55),
        "card text": lambda t: item(t, "card").update(text="new"),
        "other photo": lambda t: item(t, "p1").update(media="tall"),
        "trim": lambda t: shorten(t, "s3", 10),
        "colour": lambda t: t.update(color_hash="abc"),
    }
    data = {"manifest": exported.manifest, "timelines": {name: edit(change) for name, change in edits.items()}}
    found = run_ts("Object.fromEntries(Object.entries(data.timelines).map("
                   "([name, t]) => [name, checks.problems(t, data.manifest)]))", data, tmp_path)
    text = {name: " / ".join(problems) for name, problems in found.items()}
    assert found["nothing"] == [] and found["overlay title"] == []
    assert found["slip within the handles"] == ["the sound was mixed for an earlier cut"]
    assert "s3: its new In needs a new copy" in text["half a frame"]
    assert "b1: it now reaches outside its copy" in text["too long"]
    assert "p3: the snapshot clip is out of date" in text["card text"]
    assert "p1: there is no copy of the photo" in text["other photo"]
    assert found["trim"] == ["the sound was mixed for an earlier cut"]
    assert "the colour settings changed" in text["colour"]


# ── Remotion itself ──────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def node_modules() -> Path:
    """The template's installed packages, with Remotion's browser already fetched.

    Run ``npm ci`` in a copy of ``assets/remotion``, render once there, and name
    its ``node_modules`` in the environment.
    """
    folder = Path(os.environ.get(MODULES_ENV) or TEMPLATE / "node_modules")
    if not (folder / ".bin" / "remotion").exists():
        pytest.skip(f"Remotion is not installed; set {MODULES_ENV} to an installed node_modules")
    if not (folder / ".remotion").is_dir():
        pytest.skip("Remotion's browser is not downloaded; render once in that install first")
    return folder.resolve()


def test_remotion_renders_the_preview(exported, node_modules, tmp_path):
    job_dir = tmp_path / "job é"
    shutil.copytree(exported.job.directory, job_dir)
    job = Job(job_dir)
    project = job_dir / "exports/r001/remotion"
    (project / "node_modules").symlink_to(node_modules, target_is_directory=True)

    def run(*args: str) -> None:
        done = subprocess.run(list(args), cwd=project, capture_output=True, text=True)
        assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]

    run("node_modules/.bin/tsc")
    run("node_modules/.bin/remotion", "render", "Cut", "out/cut.mp4")
    run("node_modules/.bin/remotion", "render", "Shot", "out/shot.mp4", '--props={"item": "p1"}', "--muted")
    assert int(stream(project / "out/shot.mp4")["nb_read_frames"]) == 30

    preview.run_preview_command(SimpleNamespace(job=str(job_dir), scene=None, full=False))
    theirs = frames_of(job.directory / "preview.mp4").astype(int)
    mine = frames_of(project / "out/cut.mp4").astype(int)
    assert mine.shape == theirs.shape
    apart = np.abs(mine - theirs).mean(axis=(1, 2))
    assert apart.max() < 6, (int(apart.argmax()), float(apart.max()))
    # Where the picture changes, the same frame must be the closest one.
    for start in (s.start for s in picture.flatten(read_json(job.timeline_file))):
        for index in range(max(1, start - 1), min(len(mine) - 1, start + 2)):
            own = np.abs(mine[index] - theirs[index]).mean()
            near = min(np.abs(mine[index] - theirs[index + step]).mean() for step in (-1, 1))
            assert own <= near + 0.5, (start, index, own, near)

    # A shortened shot stops the render until the project is refreshed.
    save(job, shorten(read_json(job.timeline_file), "s3", 10))
    stale = subprocess.run(["node_modules/.bin/remotion", "still", "Cut", "out/x.png"], cwd=project, capture_output=True, text=True)
    assert stale.returncode != 0 and "Run npm run refresh" in stale.stdout + stale.stderr
    export(job, "--into", str(project))
    run("node_modules/.bin/remotion", "render", "Cut", "out/cut.mp4")
    assert int(stream(project / "out/cut.mp4")["nb_read_frames"]) == 230


def test_remotion_draws_an_album_like_the_preview(album, node_modules, tmp_path):
    job_dir = tmp_path / "job é"
    shutil.copytree(album.job.directory, job_dir)
    project = job_dir / "exports/r001/remotion"
    (project / "node_modules").symlink_to(node_modules, target_is_directory=True)
    for command in (["node_modules/.bin/tsc"], ["node_modules/.bin/remotion", "render", "Cut", "out/cut.mp4"],
                    ["node_modules/.bin/remotion", "render", "Shot", "out/shot.mp4", '--props={"item": "g2"}', "--muted"]):
        done = subprocess.run(command, cwd=project, capture_output=True, text=True)
        assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    assert int(stream(project / "out/shot.mp4")["nb_read_frames"]) == 60
    if not photoclip.can_draw():
        pytest.skip("the preview needs Node.js and Chrome to draw galleries")
    preview.run_preview_command(SimpleNamespace(job=str(job_dir), scene=None, full=False))
    theirs = frames_of(job_dir / "preview.mp4").astype(int)
    mine = frames_of(project / "out/cut.mp4").astype(int)
    assert mine.shape == theirs.shape
    apart = np.abs(mine - theirs).mean(axis=(1, 2))
    assert apart.max() < 6, (int(apart.argmax()), float(apart.max()))
