"""Photos: rotation, HEIC, layouts, moves, snapshots, bursts and baked clips."""
from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter

from fixture_builder import _clip
from roughcut import cli, decode, photos, picture, preview, transitions
from roughcut.common import Job, RoughCutError, read_json, write_json
from roughcut.export_otio import readback
from roughcut.metadata import _register_heif
from roughcut.timeline import validate_media, validate_timeline, validate_timeline_doc

SIZE = (320, 180)
RATE = Fraction(30000, 1001)
RED, GREEN, BLUE, YELLOW = (220, 20, 20), (20, 200, 20), (20, 20, 220), (230, 230, 20)


def quadrants(size=(160, 96)) -> Image.Image:
    """Four colours, so every turn and mirror looks different."""
    width, height = size
    image = Image.new("RGB", size, RED)
    draw = ImageDraw.Draw(image)
    draw.rectangle([width // 2, 0, width, height // 2 - 1], fill=GREEN)
    draw.rectangle([0, height // 2, width // 2 - 1, height], fill=BLUE)
    draw.rectangle([width // 2, height // 2, width, height], fill=YELLOW)
    return image


def corners(image: Image.Image) -> list[str]:
    names = {RED: "r", GREEN: "g", BLUE: "b", YELLOW: "y"}
    w, h = image.size
    points = ((w // 4, h // 4), (3 * w // 4, h // 4), (w // 4, 3 * h // 4), (3 * w // 4, 3 * h // 4))
    return [names[min(names, key=lambda c: sum(abs(a - b) for a, b in zip(c, image.getpixel(p))))] for p in points]


def save_turned(path: Path, upright: Image.Image, orientation: int) -> None:
    """Store the pixels turned, with the EXIF tag that turns them back."""
    ops = Image.Transpose
    stored = {2: ops.FLIP_LEFT_RIGHT, 3: ops.ROTATE_180, 4: ops.FLIP_TOP_BOTTOM, 5: ops.TRANSPOSE,
              6: ops.ROTATE_90, 7: ops.TRANSVERSE, 8: ops.ROTATE_270}
    exif = Image.Exif()
    exif[0x0112] = orientation
    _register_heif()
    (upright.transpose(stored[orientation]) if orientation in stored else upright).save(path, exif=exif.tobytes(), quality=95)


@pytest.mark.parametrize("suffix", ["jpg", "heic"])
@pytest.mark.parametrize("orientation", range(1, 9))
def test_every_rotation_tag_loads_upright(tmp_path, suffix, orientation):
    path = tmp_path / f"é {orientation}.{suffix}"
    save_turned(path, quadrants(), orientation)
    loaded = picture.load_photo(path)
    assert loaded.size == (160, 96) and corners(loaded) == ["r", "g", "b", "y"]
    # The correction found on a sheet comes on top.
    assert corners(picture.load_photo(path, 90)) == ["b", "r", "y", "g"]


# ── layouts and moves ────────────────────────────────────────────────────────

def banded_portrait() -> Image.Image:
    """Tall, with a green band along the top edge and a blue one along the bottom."""
    image = Image.new("RGB", (180, 320), RED)
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, 180, 7], fill=GREEN)
    draw.rectangle([0, 312, 180, 320], fill=BLUE)
    return image


def rgb_of(frame: np.ndarray, size=SIZE) -> np.ndarray:
    width, height = size
    y, u, v = (p.astype(np.float32) for p in transitions.planes(frame, size))
    u, v = (np.repeat(np.repeat(p, 2, 0), 2, 1) - 128 for p in (u, v))
    y = (y - 16) / 219
    r, b = y + 1.5748 * v / 224, y + 1.8556 * u / 224
    g = (y - 0.2126 * r - 0.0722 * b) / 0.7152
    return np.clip(np.stack([r, g, b], -1) * 255, 0, 255)


def pixels_like(frame: np.ndarray, colour: tuple) -> np.ndarray:
    return np.argwhere(np.abs(rgb_of(frame) - colour).sum(-1) < 110)


@pytest.mark.parametrize("move", picture_moves := ["push-in", "push-out", "pan-left", "pan-right", "pan-up", "pan-down"])
def test_a_move_never_cuts_the_edges_off_a_portrait_photo(tmp_path, move):
    path = tmp_path / "tall.png"
    banded_portrait().save(path)
    frames = list(picture.photo_frames(picture.load_photo(path), SIZE, {"move": move, "frames": 30}, 0, 30))
    for frame in (frames[0], frames[15], frames[29]):
        assert len(pixels_like(frame, GREEN)) > 100 and len(pixels_like(frame, BLUE)) > 100
    # It is a move, not a still.
    assert np.abs(frames[0].astype(int) - frames[29].astype(int)).mean() > 0.2
    # The sides are a dim blurred copy, not black bars.
    side = rgb_of(frames[0])[90, 20]
    assert side[0] > 60 and side[0] < 180


def subject(size, at) -> Image.Image:
    image = Image.new("RGB", size, (60, 60, 60))
    x, y = at[0] * size[0], at[1] * size[1]
    ImageDraw.Draw(image).ellipse([x - 12, y - 12, x + 12, y + 12], fill=RED)
    return image


def centre_of_subject(frame) -> tuple[float, float]:
    found = pixels_like(frame, RED)
    assert len(found) > 20
    return float(found[:, 1].mean() / SIZE[0]), float(found[:, 0].mean() / SIZE[1])


def test_a_focus_point_is_where_the_move_ends(tmp_path):
    path = tmp_path / "subject.png"
    subject((640, 360), (0.3, 0.35)).save(path)

    def ends(move, focus):
        item = {"move": move, "frames": 20, **({"focus": focus} if focus else {})}
        frames = list(picture.photo_frames(picture.load_photo(path), SIZE, item, 0, 20))
        return centre_of_subject(frames[0]), centre_of_subject(frames[-1])

    def off(point):
        return abs(point[0] - 0.5) + abs(point[1] - 0.5)

    start, end = ends("push-in", [0.3, 0.35])
    assert off(end) < off(start) - 0.1
    plain_start, plain_end = ends("push-in", None)
    assert off(end) < off(plain_end) - 0.1
    # A push-out runs the same way backwards.
    out_start, out_end = ends("push-out", [0.3, 0.35])
    assert out_start == pytest.approx(end, abs=0.01) and out_end == pytest.approx(start, abs=0.01)
    # A pan stops with the subject as near the middle as the board allows.
    pan_start, pan_end = ends("pan-left", [0.3, 0.35])
    assert off(pan_end) < off(pan_start) - 0.1


def test_the_fill_crop_keeps_the_subject(tmp_path):
    path = tmp_path / "squarish.png"
    subject((400, 300), (0.5, 0.05)).save(path)  # a 16:9 crop from the middle would lose the top
    without = next(picture.photo_frames(picture.load_photo(path), SIZE, {"frames": 1}, 0, 1))
    assert len(pixels_like(without, RED)) == 0
    kept = next(picture.photo_frames(picture.load_photo(path), SIZE, {"frames": 1, "focus": [0.5, 0.05]}, 0, 1))
    assert centre_of_subject(kept)[1] < 0.3


@pytest.mark.parametrize("move", picture_moves)
def test_the_view_stays_on_the_board(move):
    for point in (None, (0.0, 0.0), (1.0, 1.0), (0.2, 0.8)):
        for progress in (0, 0.3, 0.7, 1):
            left, top, right, bottom = picture.move_box(move, progress, (416, 234), point, 1.3)
            assert -1e-6 <= left < right <= 416 + 1e-6 and -1e-6 <= top < bottom <= 234 + 1e-6


def test_focus_is_validated():
    def errors(focus):
        item = {"id": "p001", "type": "photo", "media": "m", "at": 0, "frames": 10, "focus": focus}
        return validate_timeline_doc({"schema": 1, "revision": 1, "rate": "30/1", "size": [320, 180],
                                      "tracks": [{"id": "V1", "kind": "video", "items": [item]}]})

    assert errors([0.2, 1]) == []
    for bad in ([2, 0], [0.5], "0.5,0.5", [True, 0]):
        assert any("focus" in e for e in errors(bad))


# ── a job with photos ────────────────────────────────────────────────────────

def textured(seed: int, size=(640, 480)) -> Image.Image:
    random = np.random.default_rng(seed)
    blocks = Image.fromarray(random.integers(0, 255, (12, 16, 3), dtype=np.uint8))
    return blocks.resize(size, Image.Resampling.NEAREST)


def captured(second: int, minute: int = 0) -> dict:
    stamp = f"2026-10-03T14:{minute:02d}:{second:02d}"
    return {"utc": stamp + "Z", "local": stamp, "source": "exif", "confidence": "high"}


@pytest.fixture(scope="module")
def footage(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("photos #é")
    _clip(root / "walk.mp4", "30000/1001", 8)
    textured(1, (640, 360)).save(root / "wide.jpg", quality=92)
    save_turned(root / "turned.heic", quadrants((640, 480)), 6)
    banded_portrait().save(root / "tall é.png")
    sharp = textured(2)
    sharp.save(root / "burst-a.jpg", quality=95)
    sharp.filter(ImageFilter.GaussianBlur(4)).save(root / "burst-b.jpg", quality=95)
    textured(3).save(root / "other.jpg", quality=95)
    return root


def media_doc() -> dict:
    def photo(media_id, path, size, **extra):
        return {"id": media_id, "path": path, "kind": "photo", "size": list(size), **extra}

    return {"schema": 1, "files": [
        {"id": "walk", "path": "walk.mp4", "kind": "video", "duration": "8/1", "rate": "30000/1001", "size": [320, 180],
         "has_audio": True, "captured": captured(0)},
        photo("wide", "wide.jpg", (640, 360), captured=captured(3)),
        photo("turned", "turned.heic", (480, 640), captured=captured(0, 30)),
        photo("tall", "tall é.png", (180, 320), captured=captured(0, 31)),
        photo("a", "burst-a.jpg", (640, 480), captured=captured(0, 32)),
        photo("b", "burst-b.jpg", (640, 480), captured=captured(1, 32)),
        photo("other", "other.jpg", (640, 480), captured=captured(2, 32)),
    ]}


def photo(item_id, media, at, frames, **extra) -> dict:
    return {"id": item_id, "type": "photo", "media": media, "at": at, "frames": frames, **extra}


def make_job(tmp_path: Path, footage: Path, main: list, overlay: list = ()) -> tuple[Job, dict, dict]:
    job = Job(tmp_path / "job é #1")
    job.directory.mkdir()
    write_json(job.job_file, {"schema": 1, "media_root": str(footage)})
    media = validate_media(media_doc())
    write_json(job.media_file, media)
    tracks = [{"id": "V1", "kind": "video", "role": "main", "items": list(main)}]
    if overlay:
        tracks.append({"id": "V2", "kind": "video", "role": "overlay", "items": list(overlay)})
    timeline = {"schema": 1, "revision": 1, "rate": "30000/1001", "size": list(SIZE), "scenes": [{"id": "sc001", "title": "One"}],
                "tracks": tracks, "rejected": [], "markers": []}
    write_json(job.timeline_file, validate_timeline(timeline, media=media))
    return job, timeline, media


def frames_of(path: Path) -> list[np.ndarray]:
    return [f.copy() for _, f in decode.read_frames(path, SIZE)]


def walk(frames=90, at=0) -> dict:
    return {"id": "s001", "type": "clip", "media": "walk", "in": "1/1", "at": at, "frames": frames, "scene": "sc001"}


def run_preview(job: Job) -> dict:
    return preview.run_preview_command(SimpleNamespace(job=str(job.directory), scene=None, full=False))


def test_a_snapshot_lands_on_the_held_clip_while_its_sound_goes_on(tmp_path, footage):
    job, timeline, _ = make_job(tmp_path, footage, [walk()], [photo("p001", "tall", 30, 45, treatment="snapshot")])
    result = run_preview(job)
    frames = frames_of(job.directory / "preview.mp4")
    assert len(frames) == result["frames"] == 90
    assert frames[30].mean() > 200  # the flash
    landed = frames[50:75]
    # The corner is the clip, held and dimmed: it no longer changes, and is darker than the running clip.
    corner = [f[:30, :40].astype(float) for f in landed]
    assert max(np.abs(c - corner[0]).mean() for c in corner) < 3
    assert np.abs(frames[10][:100].astype(float) - frames[20][:100]).mean() > 3
    assert corner[0].mean() < frames[29][:30, :40].mean() - 20
    # The print: white border around the photo in the middle of the frame.
    middle = landed[0][90]
    assert (middle.min(-1) > 215).sum() >= 4
    sound = decode.read_sound(job.directory / "preview.mp4", 1.2, 1.0)
    assert np.abs(sound).max() > 0.05


def test_snapshot_backgrounds_between_and_over_shots():
    main = [walk(30), photo("p001", "tall", 30, 30, treatment="snapshot")]
    over = [photo("p002", "wide", 10, 5, treatment="snapshot"), photo("p003", "wide", 20, 5)]
    timeline = {"tracks": [{"id": "V1", "kind": "video", "role": "main", "items": main},
                           {"id": "V2", "kind": "video", "role": "overlay", "items": over}]}
    assert picture.snapshot_backgrounds(timeline) == {"p001": ("s001", 29), "p002": ("s001", 10)}


# ── bursts and offers ────────────────────────────────────────────────────────

def plan(job: Job, action="plan") -> dict:
    return photos.run_photos_command(SimpleNamespace(job=str(job.directory), action=action, item=None))


def test_a_burst_keeps_every_photo_and_suggests_the_sharpest(tmp_path, footage):
    job, _, _ = make_job(tmp_path, footage, [walk()])
    result = plan(job, "bursts")
    assert [(g["photos"], g["suggested"], g["kind"]) for g in result["groups"]] == [(["a", "b"], "a", "burst")]
    assert result["groups"][0]["sharpness"]["a"] > 2 * result["groups"][0]["sharpness"]["b"]
    assert result["photos"] == 6 and result["sheets"] and (job.directory / result["sheets"][0]).is_file()
    assert read_json(job.directory / "photos.json")["groups"] == result["groups"]
    # Nothing was changed or removed.
    assert read_json(job.media_file) == media_doc()


def test_likeness_needs_the_same_picture(tmp_path, footage):
    job, _, media = make_job(tmp_path, footage, [walk()])
    seen = {e["id"]: photos.measure(job, job.load(), e)["signature"] for e in media["files"][1:]}
    assert photos.likeness(seen["a"], seen["b"]) > 0.92 > 0.5 > photos.likeness(seen["a"], seen["other"])


def test_offers_a_snapshot_during_a_clip_and_a_shared_picture_for_upright_photos(tmp_path, footage):
    job, _, _ = make_job(tmp_path, footage, [walk()])
    offers = plan(job)["offers"]
    snapshot = next(o for o in offers if o["treatment"] == "snapshot")
    assert snapshot["photo"] == "wide" and snapshot["during"] == "walk" and snapshot["over_shot"] == "s001"
    assert snapshot["spec"]["offset"] == "2.0" and snapshot["spec"]["over"] is True
    shared = next(o for o in offers if o["treatment"] == "gallery")
    # The blurred spare of the burst is left out of the offer.
    assert shared["photos"] == ["turned", "tall", "a", "other"]
    assert shared["spec"]["panels"] == ["tall", "a", "other"] and float(shared["spec"]["length"]) >= 8


def test_photos_of_one_moment_are_offered_as_a_gallery_whatever_their_shape():
    entries = [e for e in media_doc()["files"] if e["id"] in ("turned", "tall", "a", "other")]
    sizes = {e["id"]: {"size": e["size"]} for e in entries}
    upright = photos.suggest(entries, sizes, [], [], {"size": [1080, 1920]})
    assert [o["treatment"] for o in upright] == ["gallery", "clip"]
    wide = photos.suggest(entries, {i: {"size": [640, 480]} for i in sizes}, [], [], None)
    assert wide[0]["photos"] == ["turned", "tall", "a", "other"] and wide[0]["spec"]["transition"] == "blur 0.6"
    # A panorama would be a thin strip there, so it stays alone, and two photos make a collage.
    one = photos.suggest(entries[:3], {i: {"size": [3000, 1000] if i == "a" else [640, 480]} for i in sizes}, [], [], None)
    assert [(o["treatment"], o["spec"].get("move")) for o in one] == [("collage", None), ("full-screen", "pan-right")]


@pytest.mark.parametrize("count,sizes", [(2, [2]), (4, [4]), (5, [3, 2]), (9, [3, 3, 3]), (10, [4, 3, 3])])
def test_many_photos_are_shared_out_evenly_and_in_order(count, sizes):
    parts = photos.shares([{"id": str(n)} for n in range(count)])
    assert [len(part) for part in parts] == sizes
    assert [e["id"] for part in parts for e in part] == [str(n) for n in range(count)]


# ── baked clips and exports ──────────────────────────────────────────────────

def mixed_cut() -> list:
    return [
        photo("p001", "wide", 0, 31),  # already frame shaped: stays a still
        photo("p002", "turned", 31, 40, move="push-in", focus=[0.3, 0.3], transition={"kind": "dissolve", "frames": 9}),
        photo("p003", "tall", 71, 25, transition={"kind": "dissolve", "frames": 8}),
        walk(30, at=96),
    ]


def test_a_baked_clip_is_the_preview_to_the_frame(tmp_path, footage):
    job, timeline, media = make_job(tmp_path, footage, mixed_cut())
    assert photos.dissolve_handles(timeline, "p002") == (5, 4)
    baked = photos.bake_photo(job, timeline, "p002", media, job.directory / "baked", head=5, tail=4)
    assert picture.frame_count(baked) == 49 and baked.name.startswith("p002-")
    run_preview(job)
    shown, clip = frames_of(job.directory / "preview.mp4"), frames_of(baked)
    for offset in (10, 25, 35):  # clear of both dissolves
        assert np.abs(shown[31 + offset].astype(float) - clip[5 + offset]).mean() < 6, offset
    stamp = baked.stat().st_mtime_ns
    assert photos.bake_photo(job, timeline, "p002", media, job.directory / "baked", head=5, tail=4) == baked
    assert baked.stat().st_mtime_ns == stamp
    timeline["tracks"][0]["items"][1]["focus"] = [0.7, 0.7]
    assert photos.bake_photo(job, timeline, "p002", media, job.directory / "baked", head=5, tail=4) != baked


def test_only_photos_an_editor_would_show_differently_are_baked(tmp_path, footage):
    job, timeline, media = make_job(tmp_path, footage, mixed_cut())
    baked = photos.bake_for_export(job, timeline, media)
    assert sorted(baked) == ["p002", "p003"]
    assert (baked["p002"]["head"], baked["p002"]["frames"]) == (5, 49)
    assert picture.frame_count(Path(baked["p003"]["path"])) == baked["p003"]["frames"] == 29


def test_resolve_export_into_media_storage(tmp_path: Path, footage: Path) -> None:
    job, _, _ = make_job(tmp_path, footage, mixed_cut())
    dest = tmp_path.resolve() / "Media Storage" / "film é #1"
    args = cli.build_parser().parse_args(["export", "--to", "resolve", "--job", str(job.directory), "--into", str(dest)])
    result = args.handler(args)
    assert Path(result["output"]) == dest / "roughcut.otio"
    assert Path(result["media_folder"]) == dest / "media"
    assert Path(result["loss_report"]).parent == dest
    assert read_json(dest / "export.json")["media"]["files"] == result["media_files"]
    paths = {Path(item["target_url"]) for track in readback(dest / "roughcut.otio")["tracks"]
             for item in track["items"] if item["kind"] == "Clip"}
    assert paths == set((dest / "media").iterdir())
    assert len(paths) == result["media_files"] > 1
    assert all(path.is_file() for path in paths)
    assert not job.revision_dir(1, "resolve").exists()


def test_resolve_export_shows_media_access_hint(tmp_path: Path, footage: Path, capsys: pytest.CaptureFixture[str]) -> None:
    job, _, _ = make_job(tmp_path, footage, [walk()])
    assert cli.main(["export", "--to", "resolve", "--job", str(job.directory)]) == 0
    output = capsys.readouterr().out
    assert str(Path("exports/r001/resolve/media")) in output
    assert "--into" in output and "Media Storage" in output


def test_resolve_into_preserves_existing_files(tmp_path: Path, footage: Path) -> None:
    job, _, _ = make_job(tmp_path, footage, [walk()])
    dest = tmp_path / "Media Storage"
    dest.mkdir()
    timeline = dest / "roughcut.otio"
    timeline.write_text("keep", encoding="utf-8")
    args = cli.build_parser().parse_args(["export", "--to", "resolve", "--job", str(job.directory), "--into", str(dest)])
    with pytest.raises(RoughCutError, match="empty"):
        args.handler(args)
    assert list(dest.iterdir()) == [timeline]
    assert timeline.read_text(encoding="utf-8") == "keep"


@pytest.mark.parametrize("target", ["otio", "resolve", "premiere", "xml"])
def test_a_photo_keeps_its_exact_length_in_every_editor_export(tmp_path, footage, target, capsys):
    job, _, _ = make_job(tmp_path, footage, mixed_cut())
    assert cli.main(["export", "--to", target, "--job", str(job.directory), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    clips = {e["name"]: e for e in readback(job.directory / result["output"])["tracks"][0]["items"] if e["kind"] == "Clip"}
    for item in mixed_cut()[:3]:
        clip = clips[item["id"]]
        assert round(clip["programme_start_s"] * RATE) == item["at"]
        assert round(clip["duration_s"] * RATE) == round(clip["source_duration_s"] * RATE) == item["frames"]
    assert clips["p001"]["target_url"].endswith("wide.jpg")
    for item_id, head in (("p002", 5), ("p003", 4)):
        assert clips[item_id]["target_url"].endswith(".mp4")
        assert round(clips[item_id]["source_in_s"] * RATE) == head
    if target == "resolve":
        # Resolve is handed one folder with a link to every file it needs.
        media = (job.directory / result["output"]).parent.resolve() / "media"
        assert result["media_folder"] == str(media.relative_to(job.directory))
        assert Path(clips["p001"]["target_url"]).parent == media
        assert Path(clips["p001"]["target_url"]).samefile(footage / "wide.jpg")
        for item_id in ("p002", "p003"):
            gathered = Path(clips[item_id]["target_url"])
            baked = [p for p in (job.directory / "baked").iterdir() if p.name.startswith(item_id + "-")]
            assert gathered.parent == media and len(baked) == 1 and gathered.samefile(baked[0])
    else:
        for item_id in ("p002", "p003"):
            assert "/baked/" in clips[item_id]["target_url"]
    lost = read_json(job.directory / result["loss_report"])["lost"]
    assert sorted(e["item"] for e in lost if e["kind"] == "photo_baked") == ["p002", "p003"]
    assert not [e for e in lost if e["kind"] in ("photo_move", "photo_layout")]


def test_premiere_xml_describes_a_baked_photo_as_a_silent_clip(tmp_path, footage, capsys):
    from xml.etree import ElementTree

    job, timeline, _ = make_job(tmp_path, footage, mixed_cut())
    assert cli.main(["export", "--to", "xml", "--job", str(job.directory), "--json"]) == 0
    root = ElementTree.parse(job.directory / json.loads(capsys.readouterr().out)["output"]).getroot()
    files = {f.findtext("name"): f for f in root.iter("file") if f.find("pathurl") is not None}
    baked = [f for name, f in files.items() if name.startswith(("p002-", "p003-"))]
    assert len(baked) == 2
    for file_e in baked:
        assert file_e.findtext("pathurl").startswith("file://localhost/") and file_e.findtext("pathurl").endswith(".mp4")
        assert file_e.find("media/audio") is None
        size = file_e.find("media/video/samplecharacteristics")
        assert [int(size.findtext("width")), int(size.findtext("height"))] == timeline["size"]


def test_a_photo_keeps_its_exact_length_in_the_mp4(tmp_path, footage, capsys):
    job, _, _ = make_job(tmp_path, footage, mixed_cut())
    assert cli.main(["export", "--to", "mp4", "--job", str(job.directory), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["frames"] == 126 == picture.frame_count(job.directory / result["output"])
    frames = frames_of(job.directory / result["output"])
    # The HEIC photo is upright: its four colour quarters sit the right way round in the frame.
    colour = frames[31 + 20].astype(np.float32)
    where = {name: np.argwhere(np.abs(colour - rgb).sum(-1) < 110).mean(0) for name, rgb in
             (("red", RED), ("green", GREEN), ("blue", BLUE), ("yellow", YELLOW))}
    assert where["red"][0] < where["blue"][0] and where["green"][0] < where["yellow"][0]  # rows: top before bottom
    assert where["red"][1] < where["green"][1] and where["blue"][1] < where["yellow"][1]  # columns: left before right


def test_bake_command_and_set(tmp_path, footage, capsys):
    job, _, _ = make_job(tmp_path, footage, mixed_cut())
    assert cli.main(["photos", "bake", "--item", "p002", "--job", str(job.directory), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["clips"][0]["frames"] == 40 and result["sheets"]
    assert cli.main(["photos", "set", "--item", "p001", "--move", "pan-right", "--focus", "0.1,0.5",
                     "--treatment", "snapshot", "--job", str(job.directory), "--json"]) == 0
    changed = json.loads(capsys.readouterr().out)
    assert changed["revision"] == 2 and changed["focus"] == [0.1, 0.5] and "pan-left" in changed["note"]
    item = read_json(job.timeline_file)["tracks"][0]["items"][0]
    assert (item["treatment"], item["move"], item["frames"]) == ("snapshot", "pan-right", 31)
    assert job.storyboard_file.is_file()
    assert cli.main(["photos", "set", "--item", "p001", "--focus", "none", "--job", str(job.directory)]) == 0
    assert "focus" not in read_json(job.timeline_file)["tracks"][0]["items"][0]
    for bad in (["--item", "s001", "--move", "none"], ["--item", "p001", "--focus", "3,0"], ["--item", "p001", "--move", "spin"]):
        assert cli.main(["photos", "set", *bad, "--job", str(job.directory)]) == 1


def test_a_missing_photo_is_named(tmp_path, footage):
    job, timeline, media = make_job(tmp_path, footage, mixed_cut())
    media["files"][2]["path"] = "gone.heic"
    with pytest.raises(RoughCutError, match="turned is missing"):
        photos.bake_photo(job, timeline, "p002", media, tmp_path / "out")
