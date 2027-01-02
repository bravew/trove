"""build_maps: map items that ``autocut map place`` put into a job, as OpenFilm clips."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "tests/python/trove-auto-cut"))

from test_maps import _synthetic_map_clip, run, unit_job  # noqa: E402

from roughcut.common import Job, parse_rate, read_json  # noqa: E402
from roughcut.timeline import media_index  # noqa: E402
from trove_openfilm.maps import build_maps  # noqa: E402

FOLDER = "p001-p002-car"


@pytest.fixture
def placed(tmp_path: Path) -> Job:
    """A job where a 0.5 s map sits between the first two scenes, placed by Trove itself."""
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    plan = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car")
    assert plan["project"] == f"maps/{FOLDER}"
    run(job, "map", "place", "--clip", str(_synthetic_map_clip(job, plan["project"])))
    return job


def context(job: Job, project: Path) -> SimpleNamespace:
    """The attributes CONTRACT.md amendment 2 pins, without the optional helpers."""
    timeline = read_json(job.timeline_file)
    media = read_json(job.media_file)
    assets = project / "assets" / "trove-autocut"
    assets.mkdir(parents=True)
    return SimpleNamespace(
        job=job, timeline=timeline, media_doc=media, media_index=media_index(media),
        rate=parse_rate(timeline["rate"]), size=tuple(timeline["size"]), project_root=project,
        notes=[], keyframe_dict={}, asset_dir=assets, assets_written=[],
        rel_to_film=lambda path: Path(path).resolve().relative_to(project.resolve()).as_posix(),
    )


def map_item(ctx: SimpleNamespace) -> dict:
    return next(i for i in ctx.timeline["tracks"][0]["items"] if i["type"] == "map")


def test_placed_map_becomes_a_video_clip_with_its_render_copied_into_the_project(placed: Job, tmp_path: Path) -> None:
    ctx = context(placed, tmp_path / "film")

    clips = build_maps(ctx)

    assert len(clips) == 1
    clip = clips[0]
    assert (clip["id"], clip["at"], clip["time"], clip["volume"]) == ("x001", 3.0, [0.0, 0.5], 1.0)
    assert clip["attrs"] == {"data-trove": "x001", "data-map": FOLDER, "data-trove-scene": "sc002"}
    assert clip["src"].startswith("assets/trove-autocut/maps/")
    source = placed.directory / "maps" / FOLDER / "map.mp4"
    assert (ctx.project_root / clip["src"]).read_bytes() == source.read_bytes()
    credits = ctx.project_root / "assets/trove-autocut/maps/CREDITS.txt"
    assert credits.read_text(encoding="utf-8").strip()
    assert ctx.assets_written == [clip["src"], "assets/trove-autocut/maps/CREDITS.txt"]


def test_the_shared_asset_helper_is_used_when_the_context_has_one(placed: Job, tmp_path: Path) -> None:
    ctx = context(placed, tmp_path / "film")
    calls: list[tuple] = []

    def place_asset(source: Path, sub: str, ext: str | None = None) -> str:
        calls.append((source, sub, ext))
        return "assets/trove-autocut/maps/shared.mp4"

    ctx.place_asset = place_asset

    assert build_maps(ctx)[0]["src"] == "assets/trove-autocut/maps/shared.mp4"
    assert calls == [((placed.directory / "maps" / FOLDER / "map.mp4").resolve(), "maps", None)]


def test_fractional_in_gain_and_mute(placed: Job, tmp_path: Path) -> None:
    ctx = context(placed, tmp_path / "film")
    item = map_item(ctx)
    item.update({"in": "1/10", "frames": 9, "gain": -6})

    clip = build_maps(ctx)[0]

    assert clip["time"] == pytest.approx([0.1, 0.4])
    assert clip["volume"] == pytest.approx(10 ** (-6 / 20))
    item["mute"] = True
    assert build_maps(ctx)[0]["volume"] == 0


def test_a_slot_longer_than_the_render_is_shortened_and_noted(placed: Job, tmp_path: Path) -> None:
    ctx = context(placed, tmp_path / "film")
    map_item(ctx)["frames"] = 60

    assert build_maps(ctx)[0]["time"] == [0.0, 0.5]
    assert any("shortened" in note for note in ctx.notes)


@pytest.mark.parametrize("damage", ["entry", "file", "start"])
def test_an_unusable_map_is_left_out_with_a_note(placed: Job, tmp_path: Path, damage: str) -> None:
    ctx = context(placed, tmp_path / "film")
    if damage == "entry":
        del ctx.media_index[map_item(ctx)["media"]]
    elif damage == "file":
        (placed.directory / "maps" / FOLDER / "map.mp4").unlink()
    else:
        map_item(ctx)["in"] = "2/1"

    assert build_maps(ctx) == []
    assert len(ctx.notes) == 1 and ctx.notes[0].startswith("Map x001 left out:")


def test_a_timeline_without_maps_writes_nothing(tmp_path: Path) -> None:
    job = unit_job(tmp_path)
    ctx = context(job, tmp_path / "film")

    assert build_maps(ctx) == []
    assert ctx.assets_written == [] and ctx.notes == []
    assert not (ctx.asset_dir / "maps").exists()
