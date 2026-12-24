"""Scanning, shake, sheets and viewing (synthetic pictures and clips only)."""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from roughcut import color_probe, decode, jitter, scan, sheets
from roughcut.common import Job, RoughCutError, read_json
from test_ingest import _clip, _ffmpeg, _ingest, _photo

FPS = 30
WIDTH, HEIGHT = 320, 180


# ── shake ────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def world():
    rng = np.random.default_rng(1)
    picture = rng.random((700, 2600)).astype(np.float32)
    for _ in range(6):
        picture = sum((picture, np.roll(picture, 1, 0), np.roll(picture, -1, 0), np.roll(picture, 1, 1), np.roll(picture, -1, 1))) / 5
    return (picture - picture.min()) / (picture.max() - picture.min()) * 255


def _walk(world, path):
    return np.stack([
        world[250 + int(round(y)) : 250 + int(round(y)) + HEIGHT, 300 + int(round(x)) : 300 + int(round(x)) + WIDTH] for x, y in path
    ])


def _ease(value):
    value = np.clip(value, 0, 1)
    return value * value * (3 - 2 * value)


T = np.arange(120) / FPS
CALM = {
    "steady": [(0, 0)] * 120,
    "smooth pan": [(60 * t, 0) for t in T],
    "whip pan": [(1300 * _ease((t - 1.5) / 0.5), 0) for t in T],
    "swing to a new subject and back": [(400 * _ease((t - 0.8) / 0.6) - 500 * _ease((t - 2.2) / 0.6), 0) for t in T],
    "handheld": [(3 * np.sin(2 * np.pi * 0.6 * t), 2 * np.cos(2 * np.pi * 0.5 * t)) for t in T],
    "walking": [(40 * t + 2 * np.sin(2 * np.pi * t), 6 * np.sin(4 * np.pi * t)) for t in T],
}
SHAKY = {
    "shaky": [(12 * np.sin(12 * np.pi * t), 9 * np.sin(10 * np.pi * t + 1)) for t in T],
    "shaky while panning": [(60 * t + 12 * np.sin(12 * np.pi * t), 9 * np.sin(10 * np.pi * t + 1)) for t in T],
}


@pytest.mark.parametrize("name", CALM)
def test_deliberate_or_gentle_movement_is_not_shaky(world, name):
    result = jitter.analyze_jitter(_walk(world, CALM[name]), FPS)
    assert result["status"] == "measured"
    assert not result["jittery"], result


@pytest.mark.parametrize("name", SHAKY)
def test_shake_is_found(world, name):
    result = jitter.analyze_jitter(_walk(world, SHAKY[name]), FPS)
    assert result["jittery"], result
    assert result["provisional"] is True


def test_walking_scores_between_handheld_and_shaky(world):
    score = lambda path: jitter.analyze_jitter(_walk(world, path), FPS)["score_pct"]
    assert score(CALM["handheld"]) <= score(CALM["walking"]) < score(SHAKY["shaky"])


@pytest.mark.parametrize("kind", ["noise", "blank"])
def test_frames_that_cannot_be_matched_are_unknown_never_shaky(kind):
    rng = np.random.default_rng(2)
    frames = rng.integers(0, 255, (60, HEIGHT, WIDTH)) if kind == "noise" else np.full((60, HEIGHT, WIDTH), 90)
    result = jitter.analyze_jitter(frames.astype(np.float32), FPS)
    assert result["status"] == "unknown"
    assert not result.get("jittery")


def test_shake_is_located_inside_a_longer_clip(world):
    path = [(0, 0)] * 90 + SHAKY["shaky"] + [(0, 0)] * 90
    shifts, matches = jitter.shifts_from_frames(_walk(world, path))
    ranges = jitter.merge_jitter_ranges(jitter.jitter_windows(shifts, matches, FPS, WIDTH), FPS)
    assert len(ranges) == 1
    assert 1.5 <= ranges[0]["start_s"] <= 3.5 and 6.5 <= ranges[0]["end_s"] <= 8.5


def test_turning_points_ignore_small_wobble():
    assert jitter.turning_points(np.array([0, 5, 10, 5, 0, 5, 10.0]), 4) == [2, 4]
    assert jitter.turning_points(np.array([0, 5, 4, 10, 9, 15.0]), 4) == []


# ── picture flags ────────────────────────────────────────────────────────────

def _samples(frames, step=0.5):
    samples, previous = scan._empty(), None
    for index, frame in enumerate(frames):
        scan._add(samples, index * step, frame, previous)
        previous = frame
    return samples, len(frames) * step


def _names(flags):
    return {flag["flag"] for flag in flags}


def _night():
    """Mostly black, with street lights and lit windows."""
    frame = np.full((HEIGHT, WIDTH), 6, dtype=np.uint8)
    frame[60:66, 20:300:24] = 235
    frame[100:120, 40:280:40] = 180
    return frame


def _scene(world):
    return _walk(world, [(0, 0)])[0].astype(np.uint8)


def _blur(frame, radius):
    from PIL import ImageFilter

    return np.asarray(Image.fromarray(frame).filter(ImageFilter.GaussianBlur(radius)))


def test_black_frames_are_dark_and_a_night_scene_is_not():
    black = np.full((HEIGHT, WIDTH), 3, dtype=np.uint8)
    assert _names(scan.picture_flags(*_samples([black] * 8))) == {"dark"}
    assert "dark" not in _names(scan.picture_flags(*_samples([_night()] * 8)))
    assert "covered" not in _names(scan.picture_flags(*_samples([_night()] * 8)))


def test_short_fade_is_not_flagged(world):
    scene = _scene(world)
    fade = [(scene * k).astype(np.uint8) for k in (1, 0.5, 0.0, 0.5, 1, 1, 1, 1)]
    assert "dark" not in _names(scan.picture_flags(*_samples(fade, step=0.25)))


def test_covered_lens_is_flagged():
    finger = np.tile(np.linspace(40, 55, WIDTH), (HEIGHT, 1)).astype(np.uint8)
    flags = scan.picture_flags(*_samples([finger] * 8))
    assert _names(flags) == {"covered"}
    assert "detail" in flags[0]["signal"]


def test_blur_is_judged_by_edges_and_not_by_how_busy_the_scene_is():
    edges = np.full((HEIGHT, WIDTH), 200, dtype=np.uint8)
    edges[90:, :] = 70  # a plain sky over a plain ridge: little detail, sharp edge
    assert scan.picture_flags(*_samples([edges] * 8)) == []
    assert _names(scan.picture_flags(*_samples([_blur(edges, 4)] * 8))) == {"blurred"}


def test_one_soft_keyframe_is_no_evidence_of_a_soft_range():
    edges = np.full((HEIGHT, WIDTH), 200, dtype=np.uint8)
    edges[90:, :] = 70
    frames = [edges] * 4 + [_blur(edges, 4)] + [edges] * 4
    assert scan.picture_flags(*_samples(frames)) == []


def test_frozen_and_left_running(world):
    rng = np.random.default_rng(3)
    scene = _scene(world)
    plain = np.full((HEIGHT, WIDTH), 120, dtype=np.uint8)
    alive = [np.clip(scene.astype(int) + rng.integers(-14, 14, scene.shape), 0, 255).astype(np.uint8) for _ in range(20)]
    ground = [np.clip(plain.astype(int) + rng.integers(-1, 2, plain.shape), 0, 255).astype(np.uint8) for _ in range(24)]
    samples, duration = _samples(alive + ground)
    quiet = np.zeros(60, dtype=bool)
    assert "left_running" in _names(scan.motion_flags(samples, duration, quiet))
    # The same picture with somebody talking over it is kept.
    assert "left_running" not in _names(scan.motion_flags(samples, duration, ~quiet))
    samples, duration = _samples([scene] * 12)
    assert "frozen" in _names(scan.motion_flags(samples, duration, None))
    samples, duration = _samples(alive)
    assert scan.motion_flags(samples, duration, quiet) == []


# ── sheets ───────────────────────────────────────────────────────────────────

def _strip(name, count):
    return sheets.Strip(name, name, [(str(i), Image.new("RGB", (320, 180)), None) for i in range(count)])


def test_short_clips_share_a_sheet_and_long_clips_continue():
    pages = sheets.layout([_strip("a", 4), _strip("b", 4), _strip("c", 8)])
    assert len(pages) == 1
    pages = sheets.layout([_strip("a", 4), _strip("long", 30)])
    assert [(s.media_id, a, b) for page in pages for s, a, b, _ in page] == [("a", 0, 4), ("long", 0, 24), ("long", 24, 30)]
    assert pages[2][0][3] is True  # marked as continued


def test_clock_label():
    assert sheets.clock_label(0) == "0:00:00.00"
    assert sheets.clock_label(3725.5) == "1:02:05.50"


# ── whole commands ───────────────────────────────────────────────────────────

def _scan(job, **options):
    defaults = dict(job=str(job), full=False, files=None, lut=None, rotate=None, estimate=False)
    return scan.run_scan(argparse.Namespace(**{**defaults, **options}))


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    root = tmp_path_factory.mktemp("scan")
    media = root / "media"
    _clip(media / "a.mp4", 4)
    _clip(media / "black.mp4", 4, source="color=c=black:size=320x180:rate=25:duration=4")
    _ffmpeg(["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=50:duration=3", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
             "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(media / "sound.mp4")])
    _clip(media / "blip.mp4", 0.2)
    _photo(media / "photo.jpg")
    (media / "broken.mp4").write_bytes(b"not a video")
    job = root / "job"
    _ingest(media, job, no_places=True)
    ids = {Path(e["path"]).name: e["id"] for e in read_json(job / "media.json")["files"]}
    return media, job, ids


def test_keyframe_pass_flags_name_signal_range_and_sheet(folder):
    media, job, ids = folder
    before = sorted((p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in media.iterdir())
    result = _scan(job)
    assert result["scanned"] == 4 and result["sheets_to_read"] == len(result["sheets"]) >= 1
    dark = [f for f in result["flags"] if f["media"] == ids["black.mp4"] and f["flag"] == "dark"]
    assert len(dark) == 1 and "brightness" in dark[0]["signal"]
    assert (job / dark[0]["sheet"]).is_file()
    assert {f["flag"] for f in result["flags"] if f["media"] == ids["blip.mp4"]} >= {"too_short"}
    report = read_json(job / "signals" / f"{ids['black.mp4']}.json")
    assert all(flag["provisional"] for flag in report["flags"])
    assert sorted((p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in media.iterdir()) == before


def test_full_pass_writes_proxy_sound_and_signals_from_one_command(folder):
    media, job, ids = folder
    with pytest.raises(RoughCutError, match="--files"):
        _scan(job, full=True)
    target = ids["sound.mp4"]
    result = _scan(job, full=True, files=[target])
    assert result["scanned"] == 1 and not result["unreadable"]
    proxy = decode.probe(job / "proxies" / f"{target}.mp4")
    assert abs(float(proxy["duration"]) - 3) < 0.05 and proxy["has_audio"] and round(float(proxy["rate"])) == 50
    data, rate = decode.read_wav(job / "audio" / f"{target}.wav")
    assert rate == 16000 and abs(len(data) / rate - 3) < 0.1 and np.abs(data).max() > 0.05
    assert not list((job / "proxies").glob("*.partial*"))
    # The proxy is used from now on.
    entry = next(e for e in read_json(job / "media.json")["files"] if e["id"] == target)
    assert sheets.picture_source(Job(job), entry).parent.name == "proxies"


def test_estimate_scans_nothing_and_reports_time_and_space(folder):
    _, job, _ = folder
    result = _scan(job, estimate=True)["estimate"]
    assert {"keyframe_pass_s", "full_pass_s", "disk_mb", "free_mb"} <= set(result)


def test_rotation_is_recorded_and_survives_a_new_ingest(folder):
    media, job, ids = folder
    result = _scan(job, rotate=[f"{ids['a.mp4']}=90"])
    assert result["rotated"] == [{"id": ids["a.mp4"], "rotate_fix": 90}]
    _ingest(media, job, no_places=True)
    entry = next(e for e in read_json(job / "media.json")["files"] if e["id"] == ids["a.mp4"])
    assert entry["rotate_fix"] == 90
    with pytest.raises(RoughCutError, match="0, 90, 180 or 270"):
        _scan(job, rotate=[f"{ids['a.mp4']}=45"])


def test_sheet_command_covers_a_range_at_the_asked_rate(folder):
    _, job, ids = folder
    args = argparse.Namespace(job=str(job), media_id=ids["sound.mp4"], start=1.0, end=2.0, fps=10.0, columns=5, lut=None)
    result = sheets.run_sheet_command(args)
    assert result["pictures"] == 10
    with Image.open(job / result["sheets"][0]) as image:
        assert image.width == 5 * sheets.CELL[0]
    args.start, args.end = 9.0, 10.0
    with pytest.raises(RoughCutError, match="empty"):
        sheets.run_sheet_command(args)


# ── log and HDR clips on sheets ──────────────────────────────────────────────

def _dark_lut(path: Path) -> Path:
    """A 2-point cube that maps everything to a quarter of its brightness."""
    rows = [f"{r / 4} {g / 4} {b / 4}" for b in (0, 1) for g in (0, 1) for r in (0, 1)]
    path.write_text("LUT_3D_SIZE 2\n" + "\n".join(rows) + "\n")
    return path


@pytest.mark.parametrize("converted", [False, True])
def test_log_preview_file_is_judged_by_its_picture_and_not_by_its_tag(tmp_path, converted):
    media = tmp_path / "media"
    flat = "color=c=0x909090:size=320x180:rate=25:duration=2"
    _clip(media / "DJI_20261003100509_0001_D.MP4", 2, source=flat, meta={"com.dji.camera.ColorGammaSxS": "D-Log"})
    _clip(media / "DJI_20261003100509_0001_D.LRF", 2, source=flat.replace("0x909090", "0x303030") if converted else flat)
    job = tmp_path / "job"
    _ingest(media, job, no_places=True)
    entry = read_json(job / "media.json")["files"][0]
    assert entry["color"]["profile"] == "log" and entry["color"]["mode"] == "D-Log"
    lut = str(_dark_lut(tmp_path / "it's a:lut.cube"))
    original = media / entry["path"]
    filters, note = sheets.viewing_filters(entry, media / entry["proxy"], original, lut)
    if converted:
        assert filters == () and "already converted" in note
    else:
        _, frame = next(decode.read_frames(media / entry["proxy"], (32, 18), filters=filters))
        assert 25 < frame.mean() < 50  # 0x90 through the LUT


def test_log_without_a_lut_gets_a_stretch_marked_for_viewing_only():
    assert "viewing only" in color_probe.viewing_plan("log")["note"]
    assert color_probe.viewing_plan("normal", "x.cube")["filter"] is None


def test_pq_clip_is_hdr_and_a_missing_metadata_track_is_not_an_error(tmp_path):
    from roughcut import metadata

    _clip(tmp_path / "pq.mp4", 1, hdr="smpte2084")
    assert color_probe.detect_profile(metadata.probe_video(tmp_path / "pq.mp4"), tmp_path / "pq.mp4")["profile"] == "hdr"
    _clip(tmp_path / "plain.mp4", 1)
    assert color_probe.detect_profile(metadata.probe_video(tmp_path / "plain.mp4"), tmp_path / "plain.mp4")["profile"] == "normal"


@pytest.mark.parametrize("mode, profile", [
    ("Rec.709", "normal"), ("D-Log", "log"), ("D-Log2", "log"), ("Rec.2100 HLG", "hdr"), ("Hyper-7", "unknown"),
])
def test_the_makers_own_mode_field_decides_even_when_the_picture_is_flat(mode, profile):
    flat = {"p5": 0.3, "p50": 0.4, "p95": 0.5, "contrast": 0.2, "saturation": 0.1, "mean_luma": 0.4}
    info = {"kind": "video", "color_tag": "bt709", "raw": {"format_tags": {"com.dji.camera.ColorGammaSxS": mode}}}
    result = color_probe.detect_profile(info, stats=flat)
    assert result["profile"] == profile
    assert ("question" in result) == (profile == "unknown")


def test_sheet_titles_draw_chinese_file_names():
    from PIL import Image

    from roughcut import fonts, sheets

    if not fonts.can_draw("成都火锅"):
        pytest.skip("no Chinese font on this system")

    def page(title):
        strip = sheets.Strip("m001", title, [("0:00:01.00", Image.new("RGB", (32, 18)), None)])
        return sheets.draw_page([(strip, 0, 1, False)]).tobytes()

    # A face without these characters draws the same box for each of them.
    assert page("成都") != page("火锅")
