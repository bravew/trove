"""Synthetic picture-plan tests. Set OPENFILM_CHECKOUT to run the reader test.

"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from roughcut import color, photoclip
from roughcut.common import Job, write_json
from trove_openfilm.picture import build_main_track


STAGE = (320, 180)


def _photo(root: Path, name: str, rgb: tuple[int, int, int] = (160, 100, 80), *,
           size: tuple[int, int] = STAGE, marker: tuple[int, int] | None = None) -> dict:
    image = Image.new("RGB", size, rgb)
    if marker:
        x, y = marker
        ImageDraw.Draw(image).rectangle((x - 8, y - 8, x + 8, y + 8), fill="white")
    image.save(root / f"{name}.jpg", quality=99)
    return {"id": name, "kind": "photo", "path": f"{name}.jpg", "size": list(size)}


def _video(root: Path, name: str, duration: str = "2/1", *, encode: bool = False) -> dict:
    path = root / f"{name}.mp4"
    if encode:
        if shutil.which("ffmpeg") is None:
            pytest.skip("ffmpeg is required for synthetic MP4s")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=320x180:r=30:d=2",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y", str(path)], check=True)
    else:
        # Dissolve/volume unit tests use metadata only. Integration tests encode real footage.
        path.touch()
    return {"id": name, "kind": "video", "path": path.name, "duration": duration, "size": list(STAGE)}


def _item(entry: dict, at: int, frames: int = 30, *, dissolve: int = 0, **kw: object) -> dict:
    item = {"id": f"p-{entry['id']}", "type": "photo" if entry["kind"] == "photo" else "clip",
            "media": entry["id"], "at": at, "frames": frames, **kw}
    if item["type"] in ("clip", "broll"):
        item.setdefault("in", "0/1")
    if dissolve:
        item["transition"] = {"kind": "dissolve", "frames": dissolve}
    return item


def _context(root: Path, entries: list[dict], items: list[dict], rate: Fraction = Fraction(30)) -> SimpleNamespace:
    job = Job(root / "autocut")
    job.save({"media_root": str(root)})
    media = {"schema": 1, "files": entries}
    timeline = {"schema": 1, "revision": 1, "size": list(STAGE), "rate": str(rate),
                "tracks": [{"id": "v1", "kind": "video", "role": "main", "items": items}]}
    write_json(job.timeline_file, timeline)
    return SimpleNamespace(job=job, media_doc=media, timeline=timeline, media_index={e["id"]: e for e in entries},
                           size=STAGE, rate=rate, project_root=root, asset_dir=root / "assets" / "trove-autocut",
                           rel_to_film=lambda path: Path(path).relative_to(root).as_posix(),
                           notes=[], keyframe_dict={}, assets_written=[])


def _track_times(tracks: dict) -> None:
    for clips in tracks.values():
        end = 0
        for clip in clips:
            assert round(clip["at"], 3) >= end
            assert clip["time"][1] > clip["time"][0]
            end = round(clip["at"] + clip["time"][1] - clip["time"][0], 3)


@pytest.mark.parametrize(("frames", "start", "end", "duration"), [(10, 0.833, 1.167, 0.334), (9, 0.867, 1.167, 0.3)])
def test_centered_dissolve_into_last_still(tmp_path: Path, frames: int, start: float, end: float, duration: float) -> None:
    entries = [_photo(tmp_path, "one"), _photo(tmp_path, "two")]
    items = [_item(entries[0], 0), _item(entries[1], 30, dissolve=frames, scene="s1")]
    ctx = _context(tmp_path, entries, items)
    plan = build_main_track(items, ctx)
    outgoing, incoming = plan["main"]
    head, = plan["heads"]
    assert outgoing["time"] == [0, end]
    assert incoming["at"] == end and incoming["time"] == [0, 2 - end]
    assert head["at"] == start and head["time"] == [0, duration]
    assert head["overrides"] == [{"fade": [duration, 0]}]
    assert head["id"] == incoming["id"] + "-h"
    assert head["attrs"] == incoming["attrs"] == {"data-trove": "p-two", "data-link": "p-two", "data-trove-scene": "s1"}
    _track_times(plan)
    assert not ctx.notes


def test_first_dissolve_fades_from_black(tmp_path: Path) -> None:
    entry = _photo(tmp_path, "one")
    items = [_item(entry, 0, frames=5, dissolve=10)]
    ctx = _context(tmp_path, [entry], items)
    plan = build_main_track(items, ctx)
    assert not plan["heads"]
    assert plan["main"][0]["overrides"] == [{"fade": [0.167, 0]}]
    assert "fade in from black" in ctx.notes[0]


@pytest.mark.parametrize(("in_point", "tail_duration", "start", "end", "trim"), [
    ("1/30", "2/1", 0.967, 1.067, [0, 0.1]),  # one source pre-roll frame: odd N=3 is possible
    ("1/2", "16/15", 0.933, 1.067, [0.433, 0.567]),  # two tail frames: N=4
])
def test_short_video_handles(tmp_path: Path, in_point: str, tail_duration: str, start: float,
                             end: float, trim: list[float]) -> None:
    entries = [_video(tmp_path, "out", tail_duration), _video(tmp_path, "in")]
    items = [_item(entries[0], 0), _item(entries[1], 30, dissolve=12, **{"in": in_point})]
    ctx = _context(tmp_path, entries, items)
    tracks = build_main_track(items, ctx)
    head, = tracks["heads"]
    assert head["at"] == start
    assert head["time"] == trim
    assert tracks["main"][1]["at"] == end
    assert tracks["main"][1]["time"][0] == trim[1]
    assert "shortened from 12" in ctx.notes[0]
    _track_times(tracks)


def test_no_tail_handle_falls_back_to_a_cut(tmp_path: Path) -> None:
    entries = [_video(tmp_path, "out", "1/1"), _photo(tmp_path, "in")]
    items = [_item(entries[0], 0), _item(entries[1], 30, dissolve=9)]
    ctx = _context(tmp_path, entries, items)
    tracks = build_main_track(items, ctx)
    assert tracks["heads"] == []
    assert tracks["main"][1]["at"] == tracks["main"][0]["time"][1] == 1
    assert "shortened from 9 to 0" in ctx.notes[0]


def test_adjacent_dissolves_at_ntsc_never_overlap_or_create_gaps(tmp_path: Path) -> None:
    entries = [_photo(tmp_path, "one"), _video(tmp_path, "two"), _photo(tmp_path, "three")]
    items = [_item(entries[0], 0), _item(entries[1], 30, frames=9, dissolve=9, **{"in": "1/7"}),
             _item(entries[2], 39, dissolve=9)]
    ctx = _context(tmp_path, entries, items, Fraction(30000, 1001))
    tracks = build_main_track(items, ctx)
    head1, head2 = tracks["heads"]
    assert head2["at"] == round(head1["at"] + head1["time"][1] - head1["time"][0], 3)
    assert [c["at"] for c in tracks["main"][1:]] == [
        round(c["at"] + c["time"][1] - c["time"][0], 3) for c in tracks["main"][:-1]
    ]
    _track_times(tracks)


def test_outgoing_camera_sound_crosses_out(tmp_path: Path) -> None:
    entries = [_video(tmp_path, "out"), _video(tmp_path, "in"), _video(tmp_path, "silent") | {"has_audio": False}]
    items = [_item(entries[0], 0, gain=-3), _item(entries[1], 30, dissolve=8, **{"in": "1/2"}),
             _item(entries[2], 60, dissolve=8, **{"in": "1/2"})]
    ctx = _context(tmp_path, entries, items)
    tracks = build_main_track(items, ctx)
    out, middle, last = tracks["main"]
    points = out["overrides"][0]["volume"]
    # Source seconds of programme frames 26..34, equal power, on top of the clip's own -3 dB.
    assert [p[0] for p in points] == [0.867, 0.933, 1.0, 1.067, 1.133]
    assert [p[1] for p in points] == [1.0, 0.9239, 0.7071, 0.3827, 0.0]
    assert out["volume"] == 0.7079 and "fade" not in out["overrides"][0]
    assert middle["overrides"][0]["volume"][-1][1] == 0
    assert "overrides" not in last
    assert "volume" not in tracks["heads"][0]["overrides"][0]


def test_photo_style_rotation_and_focus(tmp_path: Path) -> None:
    upright = _photo(tmp_path, "portrait", size=(240, 320))
    wide = _photo(tmp_path, "wide")
    turned = _photo(tmp_path, "turned", size=(320, 240)) | {"rotate_fix": 90}
    entries = [upright, wide, turned]
    items = [_item(upright, 0), _item(wide, 30, dissolve=8, move="push-in", focus=[0.72, 0.45]), _item(turned, 60)]
    ctx = _context(tmp_path, entries, items)
    plan = build_main_track(items, ctx)
    assert plan["main"][0]["style"] == "object-fit: contain; --of-fill: blur 60"
    assert plan["main"][2]["style"] == plan["main"][0]["style"]
    assert plan["main"][2]["src"].startswith("assets/trove-autocut/media/")
    assert plan["main"][1]["style"].startswith("object-fit: cover; object-position:")
    for name in ["p-wide", "p-wide-h"]:
        assert re.fullmatch(r"(?:\d+% \{ scale: \d+\.\d+ \} ?){11}", ctx.keyframe_dict[f"{name}--scale"])
        assert re.fullmatch(r"(?:\d+% \{ translate: -?\d+\.\d+px -?\d+\.\d+px \} ?){11}", ctx.keyframe_dict[f"{name}--translate"])
    assert "100% { translate: -" in ctx.keyframe_dict["p-wide--translate"]
    for mode in ("scale", "translate"):
        head_stops = re.findall(r"\{[^}]*\}", ctx.keyframe_dict[f"p-wide-h--{mode}"])
        main_stops = re.findall(r"\{[^}]*\}", ctx.keyframe_dict[f"p-wide--{mode}"])
        assert head_stops[-1] == main_stops[0]  # the move carries across the cut without a jump
    assert build_main_track(items, ctx) == plan


def test_symlinked_project_root_still_references_media_in_place(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    linked = tmp_path / "linked"
    linked.symlink_to(real, target_is_directory=True)
    entry = _photo(real, "a", size=STAGE)
    ctx = _context(linked, [entry], [_item(entry, 0)])
    name = entry["path"]
    entry["path"] = str((real / name).resolve())  # as ingest records it, past the symlink
    clips = build_main_track(ctx.timeline["tracks"][0]["items"], ctx)["main"]
    assert [clip["src"] for clip in clips] == [name], ctx.notes


def test_a_moving_upright_photo_that_fades_is_baked_onto_its_backdrop(tmp_path: Path) -> None:
    entries = [_photo(tmp_path, "a"), _photo(tmp_path, "b", size=(240, 320)), _photo(tmp_path, "c", size=(240, 320)),
               _photo(tmp_path, "d", size=(240, 320))]
    items = [_item(entries[0], 0), _item(entries[1], 30, dissolve=12, move="push-out"),
             _item(entries[2], 60, move="push-in"), _item(entries[3], 90, dissolve=12)]
    ctx = _context(tmp_path, entries, items)
    tracks = build_main_track(items, ctx)
    head = tracks["heads"][0]
    main = {clip["id"]: clip for clip in tracks["main"]}
    for clip in (head, main["p-b"]):  # the same board on both sides of the cut
        assert clip["src"] == head["src"] and "/boards/" in clip["src"]
        assert "--of-fill" not in clip["style"] and "object-fit: cover" in clip["style"]
    with Image.open(tmp_path / head["src"]) as board:
        assert board.size == (358, 202)  # the stage times the move's zoom
        assert board.getpixel((10, 100))[0] < 110  # Trove's darkened backdrop beside the photo
    assert head["overrides"] == [{"fade": [0.4, 0]}]
    assert ctx.keyframe_dict["p-b-h--scale"].startswith("0% { scale: 1.120000 }")  # zooms the whole board
    # Without both a move and a fade the original stays, over OpenFilm's own blur.
    for clip in (main["p-c"], main["p-d"], tracks["heads"][1]):
        assert "/boards/" not in clip["src"] and "--of-fill: blur 60" in clip["style"]
    assert not ctx.notes


def test_gain_mute_maps_and_bad_items(tmp_path: Path) -> None:
    entry = _video(tmp_path, "one")
    items = [_item(entry, 0, gain=-3), {"id": "map", "type": "map", "at": 30, "frames": 30},
             _item(entry, 60, dissolve=12, id="muted", mute=True, gain=6, type="broll"),
             {"id": "bad"}, _item(entry, 90, id="missing", media="unknown"),
             _item(entry, 120, id="loud", gain=6)]
    ctx = _context(tmp_path, [entry], items)
    plan = build_main_track(items, ctx)
    assert [(c["id"], c["volume"]) for c in plan["main"]] == [("p-one", 0.7079), ("muted", 0), ("loud", 1.9953)]
    assert not plan["heads"]
    assert "map became a hard cut" in ctx.notes[0] if len(ctx.notes) == 1 else any("map became a hard cut" in n for n in ctx.notes)
    assert any(n.startswith("bad: picture skipped") for n in ctx.notes)
    assert any(n.startswith("missing: picture skipped") for n in ctx.notes)


def _enable_color(ctx: SimpleNamespace, *ids: str) -> None:
    groups = [{"id": f"grade-{i}", "profile": "normal", "convert": None, "media": [i], "trim": {"exposure": 0.7}}
              for i in ids]
    write_json(ctx.job.color_file, {"schema": 1, "enabled": True, "groups": groups, "shots": {}})
    color.record_colour(ctx.job, ctx.timeline)
    write_json(ctx.job.timeline_file, ctx.timeline)


def test_color_lut_and_graded_photo(tmp_path: Path) -> None:
    entries = [_video(tmp_path, "video", encode=True), _photo(tmp_path, "still")]
    items = [_item(entries[0], 0), _item(entries[1], 30)]
    ctx = _context(tmp_path, entries, items)
    _enable_color(ctx, "video", "still")
    video, still = build_main_track(items, ctx)["main"]
    lut, = re.findall(r"--of-lut: url\(([^)]+)\)", video["style"])
    assert lut.startswith("assets/trove-autocut/looks/") and (tmp_path / lut).is_file()
    assert still["src"].startswith("assets/trove-autocut/looks/")
    with Image.open(tmp_path / still["src"]) as graded, Image.open(tmp_path / entries[1]["path"]) as source:
        assert graded.getpixel((160, 90))[0] > source.getpixel((160, 90))[0]
    assert ctx.assets_written == [lut, still["src"]]
    assert not ctx.notes


def test_gallery_bakes_and_reuses_mp4(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("ffmpeg and ffprobe are required to bake the synthetic gallery")
    # Keep the test independent of the optional Trove browser renderer; the real
    # Pillow gallery renderer is the fallback on machines without that runtime.
    monkeypatch.setattr(photoclip, "can_draw", lambda: False)
    entries = [_photo(tmp_path, "first", size=(240, 320)), _photo(tmp_path, "second", (10, 40, 100), size=(240, 320))]
    items = [_item(entries[0], 0, frames=12, treatment="gallery", panels=["second"], layout="table")]
    ctx = _context(tmp_path, entries, items)
    plan = build_main_track(items, ctx)
    clip, = plan["main"]
    path = tmp_path / clip["src"]
    assert path.parent == ctx.asset_dir / "baked" and path.suffix == ".mp4"
    assert clip["volume"] == 0 and clip["time"] == [0, 0.4]
    video_info = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0",
                                         "-show_entries", "stream=codec_name,nb_frames,color_transfer",
                                         "-of", "json", str(path)])
    # A bake of photos is tagged sRGB, so Chrome shows it as it shows the photos around it.
    assert json.loads(video_info)["streams"] == [{"codec_name": "h264", "nb_frames": "12",
                                                  "color_transfer": "iec61966-2-1"}]
    assert "not inside the layout" in ctx.notes[0]
    before = path.stat().st_mtime_ns
    assert build_main_track(items, ctx) == plan
    assert path.stat().st_mtime_ns == before


_OPENFILM_READ = """
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { library } from 'openfilm/plugin-command';
const film = await library('film');
const value = JSON.parse(fs.readFileSync(0, 'utf8'));
const { doc, problems } = film.readFilm(value);
assert.deepEqual(problems, []);
assert.ok(doc);
const html = film.filmHtml(value);
assert.deepEqual(film.readFilmFile(html).problems, []);
fs.writeFileSync('film.html', html);
"""


@pytest.fixture
def picture_film(tmp_path: Path) -> Path:
    checkout_path = os.getenv("OPENFILM_CHECKOUT")
    if not checkout_path or not shutil.which("node"):
        pytest.skip("set OPENFILM_CHECKOUT and install Node to test the OpenFilm reader")
    checkout = Path(checkout_path)
    entries = [_photo(tmp_path, "red", (220, 10, 10)), _photo(tmp_path, "blue", (10, 10, 220)),
               _photo(tmp_path, "upright", (25, 150, 50), size=(240, 320), marker=(145, 135)),
               _photo(tmp_path, "wide", (35, 120, 65), marker=(220, 90)),
               _video(tmp_path, "graded", encode=True), _video(tmp_path, "control", encode=True)]
    items = [_item(e, 30 * i, dissolve=12 if i in (1, 2, 3) else 0) for i, e in enumerate(entries)]
    items[2].update(move="push-out", focus=[0.6, 0.42])
    items[3].update(move="push-in", focus=[220 / 320, 0.5])
    ctx = _context(tmp_path, entries, items)
    _enable_color(ctx, "graded")
    tracks = build_main_track(items, ctx)
    assert not ctx.notes
    value = {"stage": {"w": STAGE[0], "h": STAGE[1]}, "tracks": [{"clips": tracks[k]} for k in ("heads", "main")],
             "keyframes": ctx.keyframe_dict}
    assert build_main_track(items, ctx) == tracks
    with tempfile.TemporaryDirectory(prefix="openfilm-cp2-home-", dir="/tmp") as home:
        result = subprocess.run(["node", "--import", str(checkout / "packages/openfilm/src/kernel-names.mjs"),
                                 "--input-type=module", "-e", _OPENFILM_READ], cwd=tmp_path, text=True,
                                input=json.dumps(value), capture_output=True, timeout=30,
                                env={**os.environ, "OPENFILM_PLUGINS": str(checkout / "plugins"), "OPENFILM_HOME": home})
    assert result.returncode == 0, result.stderr
    return tmp_path / "film.html"


def test_openfilm_read_film(picture_film: Path) -> None:
    html = picture_film.read_text()
    assert html.count("data-link=") == 6
    assert "@keyframes p-upright--scale" in html
    assert "--of-lut: url(" in html
