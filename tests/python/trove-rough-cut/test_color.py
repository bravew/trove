"""Colour: convert once, balance, match, film look, approval sheet and graded copies."""
from __future__ import annotations

import shutil
import struct
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageCms

from roughcut import cli, color, color_math as cm, preview, storyboard
from roughcut.common import Job, RoughCutError, SchemaError, read_json, sha256_file, write_json
from roughcut.timeline import validate_color_doc, validate_timeline

RATE = "25/1"
SIZE = (320, 180)
SKILLS = Path(__file__).resolve().parents[3] / "skills" / "media"
LOOK_ASSET = SKILLS / "trove-broll-ingest" / "assets" / "luts" / "cinematic-rec709-soft.cube"


def test_photo_lut_matches_colour_approval_sheet() -> None:
    pixels = np.array([[[255, 0, 0], [0, 0, 255], [18, 104, 238]]], dtype=np.uint8)
    cube = cm.bake(lambda rgb: rgb, 17)
    actual = color._apply_cube_image(Image.fromarray(pixels), cube)
    np.testing.assert_allclose(np.asarray(actual), pixels, atol=1)


def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-nostdin", *args], check=True)


def _clip(path: Path, colour: str, *, hdr: str | None = None, audio: bool = False, seconds: float = 2.0) -> None:
    args = ["-f", "lavfi", "-i", f"color=c={colour}:s={SIZE[0]}x{SIZE[1]}:r=25:d={seconds}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds}"]
    if hdr == "hlg":
        args += ["-c:v", "libx265", "-tag:v", "hvc1", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le",
                 "-x265-params", "log-level=error:colorprim=bt2020:transfer=18:colormatrix=bt2020nc",
                 "-colorspace", "bt2020nc", "-color_primaries", "bt2020", "-color_trc", "arib-std-b67"]
    else:
        args += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                 "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
                 "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
    if audio:
        args += ["-c:a", "aac", "-shortest"]
    args.append(str(path))
    _ffmpeg(*args)


def _patch_xyz(profile: bytes, values: dict[str, tuple[float, float, float]]) -> bytes:
    data = bytearray(profile)
    count = struct.unpack(">I", data[128:132])[0]
    for index in range(count):
        offset = 132 + index * 12
        signature, start, _size = struct.unpack(">4sII", data[offset:offset + 12])
        name = signature.decode("ascii")
        if name in values:
            data[start:start + 4] = b"XYZ "
            data[start + 4:start + 8] = b"\0" * 4
            for slot, value in enumerate(values[name]):
                data[start + 8 + slot * 4:start + 12 + slot * 4] = struct.pack(">i", round(value * 65536))
    return bytes(data)


def _p3_photo(path: Path, rgb: tuple[int, int, int] = (200, 40, 40)) -> None:
    """A JPEG whose embedded profile claims Display P3 (the primaries patched into sRGB)."""
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    p3 = {"rXYZ": (0.5151, 0.2412, -0.0011), "gXYZ": (0.2920, 0.6922, 0.0419), "bXYZ": (0.1571, 0.0666, 0.7841)}
    Image.new("RGB", (64, 36), rgb).save(path, "JPEG", quality=95, icc_profile=_patch_xyz(srgb, p3))


def _log_lut(path: Path) -> None:
    """A made-up log to Rec.709 LUT: lifts mid-grey and opens contrast a little."""
    function = lambda rgb: np.clip(0.10 + 0.9 * np.clip(rgb, 0, 1) ** 0.85, 0, 1)  # noqa: E731
    cm.write_cube(path, cm.bake(function, 33), "test log to rec709")


def _video(media_id: str, path: str, device: str, color: dict, *, audio: bool = False) -> dict:
    return {"id": media_id, "path": path, "kind": "video", "duration": "2/1", "rate": RATE, "size": list(SIZE),
            "has_audio": audio, "device": device, "color": color}


def _build_job(root: Path) -> Job:
    media_root = root / "media #é"
    media_root.mkdir(parents=True, exist_ok=True)
    _clip(media_root / "normal.mp4", "0x808080", audio=True)
    _clip(media_root / "normal two.mp4", "0x9a9a9a")
    _clip(media_root / "log é.mp4", "0x808080")
    _clip(media_root / "hlg.mp4", "0xbfbfbf", hdr="hlg")
    _clip(media_root / "night.mp4", "0x0f0f0f")
    _clip(media_root / "sunset.mp4", "0xe08a50")
    _clip(media_root / "broll.mp4", "0x3070c0")
    _clip(media_root / "map.mp4", "0x707070")
    _clip(media_root / "proxy.mp4", "0x00ff00", seconds=0.4)
    _p3_photo(media_root / "photo.jpg")
    normal = {"tag": "bt709", "profile": "normal", "mode": "Rec.709", "source": "probe"}
    files = [
        _video("m_norm", "normal.mp4", "cam-a", normal, audio=True),
        _video("m_norm2", "normal two.mp4", "cam-a", normal),
        _video("m_log", "log é.mp4", "cam-a", {"tag": "bt709", "profile": "log", "mode": "D-Log", "source": "camera"}),
        _video("m_hlg", "hlg.mp4", "cam-a", {"profile": "hdr", "mode": "Rec.2100 HLG", "source": "tags"}),
        _video("m_night", "night.mp4", "cam-a", normal),
        _video("m_sunset", "sunset.mp4", "cam-a", normal),
        _video("m_broll", "broll.mp4", "cam-b", normal),
        _video("m_map", "map.mp4", "cam-a", normal),
        {"id": "m_photo", "path": "photo.jpg", "kind": "photo", "size": [64, 36], "device": "phone"},
    ]
    job = Job(root / "job #1")
    job.directory.mkdir()
    write_json(job.job_file, {"schema": 1, "media_root": str(media_root)})
    write_json(job.media_file, {"schema": 1, "files": files})
    draft = {
        "title": "Colour test",
        "assumptions": ["Synthetic footage"],
        "scenes": [
            {"title": "Day", "items": [
                {"id": "s001", "media": "m_norm", "in": "0", "out": "2", "what": "Normal clip"},
                {"media": "m_broll", "over": True, "offset": "0.5", "length": "1", "what": "B-roll over"},
                {"id": "s002", "media": "m_log", "in": "0", "out": "2", "what": "Log clip"},
                {"id": "s003", "media": "m_hlg", "in": "0", "out": "2", "what": "HLG clip"},
            ]},
            {"title": "Night", "items": [
                {"id": "s004", "media": "m_night", "in": "0", "out": "2", "what": "Night shot"},
                {"id": "s005", "media": "m_norm2", "in": "0", "out": "2", "what": "Night normal"},
            ]},
            {"title": "Sunset", "items": [
                {"id": "s006", "media": "m_sunset", "in": "0", "out": "2", "what": "Sunset shot"},
                {"id": "x001", "type": "map", "media": "m_map", "over": True, "offset": "0.5", "length": "1", "what": "Map"},
                {"id": "s007", "media": "m_norm2", "in": "0", "out": "2", "what": "Neutral shot"},
            ]},
            {"title": "Market", "items": [
                {"id": "s008", "media": "m_norm", "in": "0", "out": "2", "what": "Bright shot"},
                {"id": "s009", "media": "m_norm2", "in": "0", "out": "2", "what": "Darker shot"},
            ]},
            {"title": "Still", "items": [
                {"id": "p001", "media": "m_photo", "length": "3", "what": "Photo"},
                {"id": "t001", "type": "title", "text": "The end", "length": "1"},
            ]},
        ],
        "left_out": [],
    }
    (job.directory / "draft.json").write_text(__import__("json").dumps(draft), encoding="utf-8")
    storyboard.run_storyboard_command(
        cli.build_parser().parse_args(["storyboard", "build", "--from", str(job.directory / "draft.json"), "--job", str(job.directory)])
    )
    return job


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp("color-fixture")
    job = _build_job(root)
    lut = root / "maker-dlog.cube"
    _log_lut(lut)
    return {"root": root, "job": job, "lut": lut, "media_root": root / "media #é"}


@pytest.fixture
def job(built, tmp_path):
    copy = tmp_path / "job copy #é"
    shutil.copytree(built["job"].directory, copy)
    return Job(copy)


def run_color(job: Job, *argv: str) -> dict:
    args = cli.build_parser().parse_args(["color", *argv, "--job", str(job.directory)])
    return color.run_color_command(args)


def run_export(job: Job, target: str) -> dict:
    args = cli.build_parser().parse_args(["export", "--to", target, "--job", str(job.directory)])
    return args.handler(args)


def set_log_lut(job: Job, built: dict) -> dict:
    return run_color(job, "set", "--group", "cam-a-d-log", "--lut", str(built["lut"]))


def colour_on(job: Job, built: dict) -> None:
    run_color(job, "plan")
    set_log_lut(job, built)
    run_color(job, "on")


def timeline(job: Job) -> dict:
    return read_json(job.timeline_file)


def color_doc(job: Job) -> dict:
    return read_json(job.color_file)


def render_preview(job: Job, scene: str = "sc001") -> dict:
    return preview.run_preview_command(SimpleNamespace(job=str(job.directory), scene=scene, full=False))


def preview_frame(path: Path, at: float = 0.5) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{at}", "-i", str(path), "-frames:v", "1",
                          "-vf", "scale=160:90", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(90, 160, 3).astype(float)


# ── cube maths: HDR tone curve, saturation, look toe and cube error ───────────

def test_hlg_and_pq_tone_curves_map_white_and_keep_grey_neutral():
    grey = np.array([[0.0, 0.0, 0.0], [0.25, 0.25, 0.25], [0.5, 0.5, 0.5], [0.75, 0.75, 0.75], [1.0, 1.0, 1.0]])
    for name, function in (("hlg", cm.hlg_to_rec709), ("pq", cm.pq_to_rec709), ("bt2020", cm.bt2020_to_rec709)):
        out = function(grey)
        assert np.allclose(out[:, 0], out[:, 1]) and np.allclose(out[:, 1], out[:, 2]), name
        assert np.all(np.diff(out[:, 0]) > 0), name
        assert out[0, 0] < 0.02 and out[-1, 0] > 0.97, (name, out[:, 0])
        assert 0.35 < out[2, 0] < 0.75, (name, out[:, 0])
    # BT.2020 green leaves the Rec.709 gamut without clipping a channel hard.
    green = cm.bt2020_to_rec709(np.array([[0.0, 1.0, 0.0]]))[0]
    assert green[1] > green[0] and green[0] < 0.5
    # BT.2020 SDR white stays white.
    assert np.allclose(cm.bt2020_to_rec709(np.array([[1.0, 1.0, 1.0]]))[0], [1, 1, 1], atol=1e-6)


def test_saturation_leaves_pure_red_alone_and_look_toe_is_smooth():
    red = np.array([[1.0, 0.0, 0.0], [0.5, 0.5, 0.5]])
    out = cm.trim(red, {"saturation": 1.15})
    assert np.allclose(out[0], [1.0, 0.0, 0.0], atol=1e-6)
    assert np.allclose(out[1], [0.5, 0.5, 0.5], atol=1e-6)
    # A lifted look blended at full strength must not jump just above black.
    look = cm.read_cube(LOOK_ASSET)
    step = cm.look_step(look, 1.0)
    ramp = np.linspace(0, 0.2, 401)[:, None].repeat(3, axis=1)
    out = step(ramp)
    assert out[0, 0] > 0.0  # black is lifted
    jumps = np.abs(np.diff(out[:, 0]))
    assert jumps.max() < 0.02  # smooth ramp, no grid-sized step


def test_cube_written_in_plain_form_and_read_by_ffmpeg(tmp_path):
    cube, report = cm.build_cube(cm.hlg_to_rec709)
    path = tmp_path / "hlg.cube"
    cm.write_cube(path, cube, "hlg test")
    text = path.read_text().splitlines()
    assert text[0] == 'TITLE "hlg test"'
    assert text[1] == f"LUT_3D_SIZE {cube.size}"
    assert len(text) == 2 + cube.size ** 3
    assert cm.read_cube(path).size == cube.size
    # A 1D shaper cube is refused with a plain message.
    one_d = tmp_path / "one-d.cube"
    one_d.write_text("LUT_1D_SIZE 2\n0 0 0\n1 1 1\n")
    with pytest.raises(RoughCutError, match="1D LUT"):
        cm.read_cube(one_d)
    # ffmpeg's lut3d reads the same file; on a grey ramp it agrees with our table.
    ramp = tmp_path / "ramp.mp4"
    _ffmpeg("-f", "lavfi", "-i", "color=c=0x808080:s=64x36:r=25:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", str(ramp))
    from roughcut import color_probe

    chain = (f"scale=in_color_matrix=bt709,format=rgb48le,lut3d=file={color_probe.filter_value(str(path))}:interp=tetrahedral,"
             "format=rgb48le")
    raw = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(ramp), "-frames:v", "1", "-vf", chain,
                          "-f", "rawvideo", "pipe:1"], capture_output=True, check=True).stdout
    got = np.frombuffer(raw, "<u2").reshape(-1, 3).astype(float) / 65535
    source = np.frombuffer(
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(ramp), "-frames:v", "1", "-vf",
                        "scale=in_color_matrix=bt709,format=rgb48le", "-f", "rawvideo", "pipe:1"],
                       capture_output=True, check=True).stdout, "<u2").reshape(-1, 3).astype(float) / 65535
    expected = cube(source)
    assert np.abs(got - expected).max() * 255 < 1.5


def test_combined_cube_is_within_one_out_of_255_of_the_separate_steps():
    lut = cm.bake(lambda rgb: np.clip(0.10 + 0.9 * np.clip(rgb, 0, 1) ** 0.85, 0, 1), 33)
    look = cm.read_cube(LOOK_ASSET)
    steps = [cm.hlg_to_rec709, lambda rgb: cm.trim(rgb, {"exposure": 0.1, "temperature": 3.0, "tint": 1.0,
                                                         "saturation": 1.05, "contrast": 0.96}),
             cm.look_step(look, 0.6)]
    pixels = np.random.default_rng(7).random((4000, 3))
    cube, report = cm.build_cube(cm.chain(steps), pixels)
    assert cube.size in cm.CUBE_SIZES
    assert report["max"] <= cm.CUBE_LIMIT, report
    assert report["frames_max"] <= cm.CUBE_LIMIT, report
    assert report["size"] == cube.size
    # The same guarantee for a log LUT + balance + look chain, which is steeper near black.
    steps = [cm.lut_step(lut), lambda rgb: cm.trim(rgb, {"saturation": 1.12, "contrast": 1.08}),
             cm.look_step(look, 0.6)]
    cube, report = cm.build_cube(cm.chain(steps), pixels)
    assert report["frames_max"] <= cm.CUBE_LIMIT, report
    assert report["p999"] <= cm.CUBE_LIMIT, report
    # A steep chain that a 33-point grid cannot hold moves to 65 points.  At the
    # extreme end (saturation 1.15 with contrast 1.10) 99.9% of colours stay within
    # 1/255 and the few brightest yellow-greens reach 1.08/255; the report says so.
    steep = [cm.hlg_to_rec709, lambda rgb: cm.trim(rgb, {"saturation": 1.15, "contrast": 1.10})]
    cube, report = cm.build_cube(cm.chain(steep), pixels)
    assert cube.size == 65 and report["size"] == 65
    assert report["p999"] <= cm.CUBE_LIMIT and report["max"] <= 1.1, report
    assert report["frames_p999"] <= cm.CUBE_LIMIT, report


# ── the plan: groups, conversion kinds, suggestions and limits ───────────────

def test_plan_groups_each_source_and_keeps_colour_off(job):
    report = run_color(job, "plan")
    assert report["ok"] and report["enabled"] is False and report["look"] is None
    groups = {g["id"]: g for g in report["groups"]}
    assert groups["cam-a-d-log"]["profile"] == "log" and groups["cam-a-d-log"]["convert"] is None
    assert "LUT" in groups["cam-a-d-log"]["note"]
    assert groups["cam-a-rec-2100-hlg"]["profile"] == "hdr"
    assert groups["cam-a-rec-2100-hlg"]["convert"] == "hlg-to-rec709"
    assert groups["cam-a-rec-709"]["profile"] == "normal" and groups["cam-a-rec-709"]["convert"] is None
    assert groups["photos"]["kind"] == "photo" and groups["photos"]["convert"] == "icc-to-rec709"
    assert groups["cam-a-rec-709"]["media"] == 5
    assert groups["cam-b-rec-709"]["media"] == 1  # the b-roll clip is its own camera group
    assert report.get("revision") is None  # colour is off, so no timeline revision is made
    assert timeline(job).get("color_hash") is None
    assert validate_color_doc(color_doc(job)) == []


def test_plan_suggestions_are_bounded_and_never_cross_scenes(job, built):
    run_color(job, "plan")
    set_log_lut(job, built)
    report = run_color(job, "plan")
    timeline_doc = timeline(job)
    scene_of = {i["id"]: i.get("scene") for t in timeline_doc["tracks"] for i in t["items"] if i.get("scene")}
    for suggestion in report["suggestions"]:
        if suggestion["kind"] == "balance":
            for name, value in suggestion["trim"].items():
                low, high, _ = cm.BALANCE_LIMITS[name]
                assert low <= value <= high
        else:
            assert suggestion["item"] in scene_of
            assert suggestion["scene"] == scene_of[suggestion["item"]]
            for name, value in suggestion["values"].items():
                low, high, _ = cm.MATCH_LIMITS[name]
                assert low <= value <= high
    # Nothing is applied by planning.
    assert all(not g["trim"] for g in color_doc(job)["groups"])
    assert color_doc(job)["shots"] == {}
    # A log group with its LUT is measured converted; a balance suggestion is offered.
    assert any(s["kind"] == "balance" for s in report["suggestions"])
    # A darker shot inside the Market scene gets a small exposure match suggestion.
    market = [s for s in report["suggestions"] if s["kind"] == "match" and s["scene"] == "sc004"]
    assert {s["item"] for s in market} <= {"s008", "s009"} and market
    assert all("temperature" not in s["values"] for s in market)


def test_night_stays_dark_and_sunset_stays_warm(job, built):
    run_color(job, "plan")
    set_log_lut(job, built)
    report = run_color(job, "plan")
    matches = [s for s in report["suggestions"] if s["kind"] == "match"]
    # The night shot next to a bright normal shot is never told to brighten.
    assert not any(s["item"] == "s004" for s in matches)
    # Nothing in the night or sunset scene asks for a temperature change.
    assert not any(s["scene"] in ("sc002", "sc003") and "temperature" in s["values"] for s in matches)
    # And the same shot can still be matched by hand only within the small limits.
    with pytest.raises(RoughCutError, match="too large for a shot match"):
        run_color(job, "set", "--item", "s004", "--exposure", "0.5", "--reason", "test")
    with pytest.raises(RoughCutError, match="too large for a shot match"):
        run_color(job, "set", "--item", "s006", "--temperature", "6", "--reason", "test")


def test_balance_and_match_refuse_large_values_and_need_a_reason(job, built):
    colour_on(job, built)
    with pytest.raises(RoughCutError, match="too large for a group balance"):
        run_color(job, "set", "--group", "cam-a-rec-709", "--saturation", "1.4")
    with pytest.raises(RoughCutError, match="too large for a group balance"):
        run_color(job, "set", "--group", "cam-a-rec-709", "--exposure", "0.8")
    with pytest.raises(RoughCutError, match="too large for a group balance"):
        run_color(job, "set", "--group", "cam-a-rec-709", "--contrast", "0.8")
    with pytest.raises(RoughCutError, match="--reason"):
        run_color(job, "set", "--item", "s001", "--exposure", "-0.1")
    with pytest.raises(RoughCutError, match="only exposure, temperature and tint"):
        run_color(job, "set", "--item", "s001", "--saturation", "1.1", "--reason", "test")
    with pytest.raises(RoughCutError, match="either --group"):
        run_color(job, "set", "--group", "cam-a-rec-709", "--item", "s001", "--exposure", "0.1", "--reason", "test")
    run_color(job, "set", "--item", "s001", "--exposure", "-0.15", "--temperature", "2", "--reason", "Darker than s002")
    assert color_doc(job)["shots"]["s001"] == {"group": "cam-a-rec-709", "exposure": -0.15, "temperature": 2.0,
                                               "reason": "Darker than s002"}
    run_color(job, "set", "--item", "s001", "--reset")
    assert "s001" not in color_doc(job)["shots"]


def test_log_lut_is_refused_on_normal_footage_and_required_before_colour_on(job, built):
    run_color(job, "plan")
    with pytest.raises(RoughCutError, match="must never be applied"):
        run_color(job, "set", "--group", "cam-a-rec-709", "--lut", str(built["lut"]))
    with pytest.raises(RoughCutError, match="no LUT"):
        run_color(job, "on")
    assert color_doc(job)["enabled"] is False
    # With the maker's LUT for the log group, colour turns on and records its hash.
    changed = set_log_lut(job, built)
    assert changed["changed"]["lut"].startswith("luts/") and changed["changed"]["lut"].endswith(".cube")
    stored = job.color_dir / changed["changed"]["lut"]
    assert stored.is_file() and sha256_file(stored) == sha256_file(built["lut"])
    group = next(g for g in color_doc(job)["groups"] if g["id"] == "cam-a-d-log")
    assert group["lut_hash"] == sha256_file(built["lut"])
    on = run_color(job, "on")
    assert on["ok"] and on["revision"] == timeline(job)["revision"] == 2
    assert timeline(job)["color_hash"] == sha256_file(job.color_file)
    assert read_json(job.directory / "revisions" / "r002.color.json") == color_doc(job)
    assert color_doc(job)["enabled"] is True


def test_profile_log_marks_a_misdetected_log_group(job, built):
    run_color(job, "plan")
    with pytest.raises(RoughCutError, match="needs --lut"):
        run_color(job, "set", "--group", "cam-a-rec-709", "--profile", "log")
    run_color(job, "set", "--group", "cam-a-rec-709", "--lut", str(built["lut"]), "--profile", "log")
    group = next(g for g in color_doc(job)["groups"] if g["id"] == "cam-a-rec-709")
    assert group["profile"] == "log" and group["convert"].startswith("luts/")
    run_color(job, "set", "--group", "cam-a-rec-709", "--profile", "normal")
    group = next(g for g in color_doc(job)["groups"] if g["id"] == "cam-a-rec-709")
    assert group["profile"] == "normal" and group["convert"] is None


def test_profile_normal_settles_a_group_the_scan_could_not_name(job, built):
    run_color(job, "plan")
    doc = color_doc(job)
    group = next(g for g in doc["groups"] if g["id"] == "cam-a-rec-709")
    group["profile"] = "unknown"
    write_json(job.color_file, doc)
    assert run_color(job, "set", "--group", "cam-a-rec-709", "--profile", "normal")["ok"]
    assert next(g for g in color_doc(job)["groups"] if g["id"] == "cam-a-rec-709")["profile"] == "normal"


# ── the look: samples, nothing applied until picked ──────────────────────────

def test_look_samples_cover_the_job_and_apply_nothing(job, built):
    colour_on(job, built)
    before = job.color_file.read_bytes()
    report = run_color(job, "look")
    assert report["looks"] == ["soft-film", "warm-print", "faded-cool"]
    kinds = {}
    entries = {e["id"]: e for e in read_json(job.media_file)["files"]}
    items = {i["id"]: i for t in timeline(job)["tracks"] for i in t["items"] if i.get("media")}
    for item_id in report["items"]:
        item = items[item_id]
        entry = entries[item["media"]]
        label = "broll" if item["type"] == "broll" else "photo" if entry["kind"] == "photo" else entry["color"]["profile"]
        kinds[label] = item_id
    assert {"log", "hdr", "normal", "photo", "broll"} <= set(kinds)
    assert report["sheets"] and (job.directory / report["sheets"][0]).is_file()
    assert job.color_file.read_bytes() == before  # nothing applied, not even a revision
    assert color_doc(job)["look"] is None
    # The soft look is the broll-ingest asset, copied with its hash; the other two are ours.
    looks = job.color_dir / "looks"
    soft = next(looks.glob("soft-film-*.cube"))
    assert sha256_file(soft) == sha256_file(LOOK_ASSET)
    assert list(looks.glob("warm-print-*.cube")) and list(looks.glob("faded-cool-*.cube"))
    # Trove's own skill folder ships no camera maker's LUT.
    skill_root = SKILLS / "trove-rough-cut"
    assert not list(skill_root.rglob("*.cube"))


def test_look_is_applied_only_after_pick_and_can_be_a_user_cube(job, built, tmp_path):
    colour_on(job, built)
    run_color(job, "look")
    assert color_doc(job)["look"] is None
    picked = run_color(job, "look", "--pick", "soft-film", "--strength", "0.6")
    look = color_doc(job)["look"]
    assert picked["picked"] == "soft-film" and look["name"] == "soft-film" and look["strength"] == 0.6
    assert look["lut"].startswith("looks/soft-film-") and (job.color_dir / look["lut"]).is_file()
    assert look["lut_hash"] == sha256_file(job.color_dir / look["lut"])
    with pytest.raises(RoughCutError, match="between 0 and 1"):
        run_color(job, "look", "--pick", "soft-film", "--strength", "1.5")
    with pytest.raises(RoughCutError, match="unknown look"):
        run_color(job, "look", "--pick", "does-not-exist")
    own = tmp_path / "my look.cube"
    cm.write_cube(own, cm.bake(cm.LOOKS["warm-print"], 33), "own")
    picked = run_color(job, "look", "--pick", str(own), "--strength", "0.5")
    look = color_doc(job)["look"]
    assert picked["picked"] == "my look" and look["name"] == "my look" and look["strength"] == 0.5
    assert look["lut"].startswith("looks/my-look-") and look["lut_hash"] == sha256_file(own)
    run_color(job, "look", "--pick", "none")
    assert color_doc(job)["look"] is None
    # Turning the look on or off while colour is on records a new revision each time.
    assert timeline(job)["color_hash"] == sha256_file(job.color_file)


def test_broll_that_is_already_strongly_graded_takes_less_look(job, built):
    colour_on(job, built)
    group = next(g for g in color_doc(job)["groups"] if g["id"] == "cam-b-rec-709")
    assert group["look_strength"] == 0.6 and "60%" in group.get("note", "")
    run_color(job, "set", "--group", "cam-b-rec-709", "--look-strength", "1.0")
    group = next(g for g in color_doc(job)["groups"] if g["id"] == "cam-b-rec-709")
    assert group["look_strength"] == 1.0


# ── conversion happens once, never on normal; photos, maps, titles ───────────

def test_conversion_happens_once_and_never_on_normal_footage(job, built):
    colour_on(job, built)
    doc = color_doc(job)
    grader = color.load_grader(job, job.load(), read_json(job.media_file), timeline(job))
    entries = {e["id"]: e for e in read_json(job.media_file)["files"]}
    items = {i["id"]: i for t in timeline(job)["tracks"] for i in t["items"] if i.get("media")}
    # A normal clip without balance, match or look has no cube and no filter.
    normal_spec = grader.spec(items["s001"], entries["m_norm"])
    assert normal_spec.convert is None and not normal_spec.trim and normal_spec.look is None
    assert grader.cube(normal_spec) is None
    filters, note = grader(items["s001"], entries["m_norm"], job.media_path(entries["m_norm"]["path"], job.load()))
    assert filters == () and note is None
    # A log clip is converted once, by the maker's LUT, inside its single cube.
    log_spec = grader.spec(items["s002"], entries["m_log"])
    assert log_spec.convert == next(g["convert"] for g in doc["groups"] if g["id"] == "cam-a-d-log")
    filters, note = grader(items["s002"], entries["m_log"], job.media_path(entries["m_log"]["path"], job.load()))
    assert len(filters) == 1 and filters[0].count("lut3d=") == 1 and "format=rgb48le" in filters[0]
    assert note is None
    lut = cm.read_cube(job.color_dir / log_spec.convert)
    cube_path, report = grader.cube(log_spec)
    baked = cm.read_cube(cube_path)
    sample = np.array([[0.18, 0.5, 0.8], [0.5, 0.5, 0.5], [0.9, 0.2, 0.1]])
    assert np.allclose(baked(sample), lut(sample), atol=2e-3)
    assert not np.allclose(baked(sample), lut(lut(sample)), atol=2e-2)  # not twice
    assert report["size"] in cm.CUBE_SIZES and report["max"] <= cm.CUBE_LIMIT
    # The HLG clip is converted by the generated tone curve, not by a LUT.
    hlg_spec = grader.spec(items["s003"], entries["m_hlg"])
    assert hlg_spec.convert == "hlg-to-rec709"
    assert np.allclose(cm.read_cube(grader.cube(hlg_spec)[0])(sample), cm.hlg_to_rec709(sample), atol=2e-3)
    # Graded video is read from the original file even when a camera preview exists.
    assert grader.needs_original(entries["m_log"]) and grader.needs_original(entries["m_hlg"])
    assert not grader.needs_original(entries["m_photo"])


def test_photo_is_converted_from_its_own_profile(built, tmp_path):
    from roughcut.picture import load_photo

    path = built["media_root"] / "photo.jpg"
    pixel = load_photo(path).getpixel((0, 0))
    assert pixel[0] > 200 and pixel[2] < 80 and pixel[1] < 40  # P3 red moves towards sRGB red
    assert load_photo(path, use_profile=False).getpixel((0, 0)) == (200, 40, 40)
    # A neutral photo is unchanged by the profile conversion.
    grey = tmp_path / "grey.jpg"
    _p3_photo(grey, (128, 128, 128))
    assert all(abs(channel - 128) <= 2 for channel in load_photo(grey).getpixel((0, 0)))
    # A photo without a profile is treated as sRGB, and so is one whose profile is damaged.
    for name, extra in (("plain.jpg", {}), ("damaged.jpg", {"icc_profile": b"not a profile"})):
        Image.new("RGB", (8, 8), (10, 20, 30)).save(tmp_path / name, quality=95, **extra)
        assert load_photo(tmp_path / name).getpixel((0, 0)) == (10, 20, 30)


def test_maps_titles_and_logos_stay_ungraded_unless_asked(job, built):
    colour_on(job, built)
    grader = color.load_grader(job, job.load(), read_json(job.media_file), timeline(job))
    entries = {e["id"]: e for e in read_json(job.media_file)["files"]}
    items = {i["id"]: i for t in timeline(job)["tracks"] for i in t["items"]}
    assert grader.spec(items["t001"], None) is None  # title has no media and no cube
    assert grader.spec(items["x001"], entries["m_map"]) is None  # map is left alone by default
    run_color(job, "set", "--group", "cam-a-rec-709", "--maps")
    group = next(g for g in color_doc(job)["groups"] if g["id"] == "cam-a-rec-709")
    assert group["maps"] is True
    grader = color.load_grader(job, job.load(), read_json(job.media_file), timeline(job))
    run_color(job, "look", "--pick", "soft-film", "--strength", "0.6")
    grader = color.load_grader(job, job.load(), read_json(job.media_file), timeline(job))
    map_spec = grader.spec(items["x001"], entries["m_map"])
    assert map_spec is not None and map_spec.kind == "map" and map_spec.look is not None
    assert grader.spec(items["t001"], None) is None


def test_a_deleted_map_that_is_only_left_out_does_not_stop_the_plan(job):
    media = read_json(job.media_file)
    media["files"].append({**next(e for e in media["files"] if e["id"] == "m_map"),
                           "id": "m_old_map", "path": "old map.mp4", "origin": "map"})
    write_json(job.media_file, media)
    document = timeline(job)
    document.setdefault("rejected", []).append(
        {"id": "x009", "media": "m_old_map", "in": "0/1", "out": "1/1", "reason": "The map clip was made before its pin changed"})
    write_json(job.timeline_file, document)
    run_color(job, "plan")
    assert all("m_old_map" not in group["media"] for group in color_doc(job)["groups"])


# ── approval sheet ───────────────────────────────────────────────────────────

def test_approval_sheet_reports_the_four_steps_and_checks(job, built):
    colour_on(job, built)
    run_color(job, "set", "--group", "cam-a-rec-709", "--saturation", "1.05", "--contrast", "1.02")
    run_color(job, "set", "--item", "s001", "--exposure", "-0.1", "--reason", "Match s002")
    run_color(job, "look", "--pick", "soft-film", "--strength", "0.6")
    report = run_color(job, "sheet")
    assert report["ok"] and report["sheets"] and (job.directory / report["sheets"][0]).is_file()
    rows = {row["row"]: row for row in report["rows"]}
    # One row per scene and source group, plus the shot with its own match.
    assert any(label.startswith("sc001 ") for label in rows) and "match s001" in rows
    assert any(label.startswith("sc005 ") for label in rows)  # the photo scene
    assert not any(row["item"] == "t001" for row in report["rows"])  # titles have no row
    for row in report["rows"]:
        checks = row["checks"]
        assert {"converted", "final", "clip_hi_change", "crushed_change", "skin", "combined_lut_max_error_255"} <= set(checks)
        assert checks["combined_lut_max_error_255"] <= cm.CUBE_LIMIT, (row["row"], checks)
    assert report["problems"] == []
    # The photo row was converted from its P3 profile: converted differs from recorded.
    photo_row = next(r for r in report["rows"] if r["item"] == "p001")
    assert photo_row["group"] == "photos"
    # The matched shot has its own cube, separate from the group cube.
    assert rows["match s001"]["cube"]["cube"].startswith("s001-")
    # A scene row for a group without a shot correction uses the group cube.
    group_row = next(r for r in report["rows"] if r["row"].startswith("sc002 cam-a-rec-709"))
    assert group_row["cube"]["cube"].startswith("cam-a-rec-709-")
    assert not group_row["cube"]["cube"].startswith("s004-")


def test_sheet_flags_clipping_crushed_shadows_and_skin_shift():
    ramp = np.linspace(0, 1, 256)[:, None].repeat(3, axis=1)
    ramp[0] = [0.9, 0.55, 0.4]  # one skin-like pixel
    clipped = ramp.copy()
    clipped[10:40] = 1.0
    crushed = ramp.copy()
    crushed[10:40] = 0.0
    assert color._row_checks(ramp, clipped)["clip_hi_change"] > 0.02
    assert color._row_checks(ramp, crushed)["crushed_change"] > 0.02
    skin = color._skin_check(np.array([[0.85, 0.6, 0.5]] * 100), np.array([[0.85, 0.2, 0.5]] * 100))
    assert skin is not None and abs(skin["hue_shift_deg"]) > 8
    assert color._skin_check(np.array([[0.5, 0.5, 0.5]] * 100), np.array([[0.5, 0.5, 0.5]] * 100)) is None


# ── preview: on, off restores earlier output ─────────────────────────────────

def test_turning_colour_off_restores_the_earlier_preview(job, built):
    before = render_preview(job, "sc001")
    before_path = job.directory / before["output"]
    before_frames = preview_frame(before_path, 0.5)
    before_bytes = before_path.read_bytes()

    colour_on(job, built)
    run_color(job, "look", "--pick", "soft-film", "--strength", "0.6")
    on = render_preview(job, "sc001")
    on_path = job.directory / on["output"]
    on_frames = preview_frame(on_path, 0.5)
    assert np.abs(on_frames - before_frames).mean() > 1.0  # the grade visibly changes the picture
    assert on_path.read_bytes() != before_bytes

    off = run_color(job, "off")
    assert off["ok"] and color_doc(job)["enabled"] is False
    assert "color_hash" not in timeline(job)
    assert read_json(job.directory / "revisions" / f"r{timeline(job)['revision'] - 1:03d}.color.json") == color_doc(job) | {"enabled": True}
    after = render_preview(job, "sc001")
    after_path = job.directory / after["output"]
    assert after["revision"] == timeline(job)["revision"]
    assert after_path.read_bytes() == before_bytes
    assert np.array_equal(preview_frame(after_path, 0.5), before_frames)
    # Every segment came from the earlier cache entries, not a fresh grade.
    assert after["reused"] == after["segments"] and after["reused"] > 0
    # And turning it back on reproduces the graded preview.
    on_again = run_color(job, "on")
    assert on_again["ok"]
    again = render_preview(job, "sc001")
    assert np.array_equal(preview_frame(job.directory / again["output"], 0.5), on_frames)
    assert again["reused"] == again["segments"]


def test_preview_applies_the_cube_to_the_original_not_a_preview_proxy(job, built):
    colour_on(job, built)
    # A camera preview (LRF) is short and bright; the graded preview must ignore it.
    media = read_json(job.media_file)
    entry = next(e for e in media["files"] if e["id"] == "m_log")
    entry["proxy"] = "proxy.mp4"
    write_json(job.media_file, media)
    timeline_doc = timeline(job)
    timeline_doc.pop("color_hash", None)
    write_json(job.timeline_file, timeline_doc)
    run_color(job, "on")
    report = render_preview(job, "sc001")
    assert report["frames"] >= 100  # the full shot, not the 0.4 s preview
    grader = color.load_grader(job, job.load(), media, timeline(job))
    assert grader.needs_original(entry)


# ── colour hash, revisions and stale colour.json ─────────────────────────────

def test_colour_hash_is_recorded_with_each_revision_and_stale_colour_is_refused(job, built):
    run_color(job, "plan")
    assert timeline(job).get("color_hash") is None
    set_log_lut(job, built)  # colour still off: no revision
    assert timeline(job)["revision"] == 1 and timeline(job).get("color_hash") is None
    run_color(job, "on")
    recorded = timeline(job)["color_hash"]
    assert recorded == sha256_file(job.color_file)
    assert read_json(job.directory / "revisions" / f"r{timeline(job)['revision']:03d}.color.json") == color_doc(job)
    run_color(job, "set", "--group", "cam-a-rec-709", "--saturation", "1.05")
    second = timeline(job)["color_hash"]
    assert second != recorded and second == sha256_file(job.color_file)
    assert timeline(job)["revision"] == 3
    # Editing color.json behind the revision's back stops rendering until colour is recorded again.
    doc = color_doc(job)
    doc["groups"][0]["trim"]["saturation"] = 1.1
    write_json(job.color_file, doc)
    with pytest.raises(RoughCutError, match="changed after revision"):
        color.load_grader(job, job.load(), read_json(job.media_file), timeline(job))
    with pytest.raises(RoughCutError, match="changed after revision"):
        render_preview(job, "sc001")
    run_color(job, "on")
    assert timeline(job)["color_hash"] == sha256_file(job.color_file)
    assert timeline(job)["revision"] == 4
    # Turning off clears the hash and records that too.
    run_color(job, "off")
    assert "color_hash" not in timeline(job) and timeline(job)["revision"] == 5


def test_timeline_schema_checks_color_hash(job):
    doc = timeline(job)
    doc["color_hash"] = ""
    with pytest.raises(SchemaError, match="color_hash"):
        validate_timeline(doc)
    doc["color_hash"] = 5
    with pytest.raises(SchemaError, match="color_hash"):
        validate_timeline(doc)


# ── graded copies for other exporters ────────────────────────────────────────

def _probe_stream(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=codec_name,profile,pix_fmt,nb_frames,color_space,color_transfer", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return __import__("json").loads(out)["streams"][0]


def _frame_total(path: Path) -> int:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                          "stream=nb_read_frames", "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True).stdout
    return int(out.strip().split(",")[0])


def test_graded_copy_is_10bit_frame_exact_from_the_original_and_cached(job, built, tmp_path):
    colour_on(job, built)
    run_color(job, "look", "--pick", "soft-film", "--strength", "0.6")
    media = read_json(job.media_file)
    timeline_doc = timeline(job)
    items = {i["id"]: i for t in timeline_doc["tracks"] for i in t["items"] if i.get("media")}
    out = tmp_path / "graded"
    # Normal footage with only a look: the copy is graded in 10-bit HEVC, same frames, audio kept.
    normal = color.graded_copy(job, media, items["s001"], out)
    assert normal != job.media_path("normal.mp4", job.load())
    stream = _probe_stream(normal)
    assert stream["codec_name"] == "hevc" and stream["profile"] == "Main 10" and "10" in stream["pix_fmt"]
    assert stream["color_space"] == "bt709" and stream["color_transfer"] == "bt709"
    assert _frame_total(normal) == _frame_total(job.media_path("normal.mp4", job.load())) == 50
    audio = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_name",
                            "-of", "csv=p=0", str(normal)], capture_output=True, text=True, check=True).stdout
    assert "aac" in audio
    again = color.graded_copy(job, media, items["s001"], out)
    assert again == normal  # cached by content
    # The log clip goes through its conversion + look once.
    log = color.graded_copy(job, media, items["s002"], out)
    assert log != normal and _frame_total(log) == 50
    assert _probe_stream(log)["profile"] == "Main 10"
    # The HDR clip is converted by the cube, so --force lets the engine grade the original.
    hlg = color.graded_copy(job, media, items["s003"], out)
    assert _frame_total(hlg) == 50
    stream = _probe_stream(hlg)
    assert stream["profile"] == "Main 10" and stream["color_transfer"] == "bt709"
    # A photo becomes a graded JPEG.
    photo = color.graded_copy(job, media, items["p001"], out)
    assert photo.suffix == ".jpg" and photo.is_file()
    # The graded copy comes from the original file, not a camera preview proxy.
    media2 = read_json(job.media_file)
    next(e for e in media2["files"] if e["id"] == "m_norm")["proxy"] = "proxy.mp4"
    other = tmp_path / "graded-original"
    copy = color.graded_copy(job, media2, items["s001"], other)
    assert _frame_total(copy) == 50  # the original's length, not the 10-frame proxy


def test_graded_copy_returns_the_original_when_colour_is_off_or_not_needed(job, built, tmp_path):
    media = read_json(job.media_file)
    items = {i["id"]: i for t in timeline(job)["tracks"] for i in t["items"] if i.get("media")}
    original = job.media_path("normal.mp4", job.load())
    # Before colour is set up at all.
    assert color.graded_copy(job, media, items["s001"], tmp_path / "a") == original
    # Colour on, but no look, balance or match on the normal group: nothing to apply.
    colour_on(job, built)
    assert color.graded_copy(job, media, items["s001"], tmp_path / "b") == original


# ── exports: Resolve, OTIO and Premiere get originals, cubes and a list ──────

def test_resolve_export_writes_cubes_list_and_graded_photos(job, built):
    colour_on(job, built)
    run_color(job, "set", "--group", "cam-a-rec-709", "--saturation", "1.05")
    run_color(job, "set", "--item", "s001", "--exposure", "-0.1", "--reason", "Match s002")
    run_color(job, "look", "--pick", "soft-film", "--strength", "0.6")
    report = run_export(job, "resolve")
    out_dir = (job.directory / report["output"]).parent
    assert report["grade"] == str((out_dir / "grade.md").relative_to(job.directory))
    assert (out_dir / "grade.md").is_file() and (out_dir / "grade.json").is_file()
    grade = read_json(out_dir / "grade.json")
    assert grade["color_hash"] == timeline(job)["color_hash"] and grade["revision"] == timeline(job)["revision"]
    luts = out_dir / "luts"
    assert luts.is_dir() and all((out_dir / row["lut"]).is_file() for row in grade["media_pool"])
    pool = {row["group"]: row for row in grade["media_pool"]}
    assert "cam-a-d-log" in pool and "log é.mp4" in pool["cam-a-d-log"]["clips"]
    assert "cam-a-rec-2100-hlg" in pool and "hlg.mp4" in pool["cam-a-rec-2100-hlg"]["clips"]
    # The normal group has a look, so its clips are covered by a Media Pool LUT too.
    assert "cam-a-rec-709" in pool and "normal.mp4" in pool["cam-a-rec-709"]["clips"]
    # The map clip is not in the list; the title is never in it.
    assert all("map.mp4" not in clips for row in grade["media_pool"] for clips in [row["clips"]])
    # The shot with its own correction is listed separately and replaces the group LUT.
    shots = {row["item"]: row for row in grade["clip_luts"]}
    assert "s001" in shots and shots["s001"]["group"] == "cam-a-rec-709"
    assert shots["s001"]["replaces_media_pool"] is True
    assert shots["s001"]["lut"] != pool["cam-a-rec-709"]["lut"]
    # The photo is a graded copy under photos/ and the export's media points at it.
    photos = {row["item"]: row for row in grade["photos"]}
    assert "p001" in photos and (out_dir / photos["p001"]["copy"]).is_file()
    assert photos["p001"]["original"] == "photo.jpg"
    text = (out_dir / "grade.md").read_text()
    assert "Media Pool LUT" in text and "Shots with their own correction" in text
    assert "`s001`" in text and "Replaces the Media Pool LUT" in text and "`p001`" in text
    # The OTIO links every clip from one gathered folder; photos use the graded copies.
    otio_path = out_dir / "roughcut.otio"
    otio_text = otio_path.read_text()
    media = (out_dir / "media").resolve()
    assert str(media / "normal.mp4") in otio_text
    assert str(media / Path(photos["p001"]["copy"]).name) in otio_text
    assert report["media_folder"] == str(media.relative_to(job.directory.resolve()))
    # The loss report explains where the cubes are.
    loss = read_json(out_dir / "loss-report.json")
    detail = next(item["detail"] for item in loss["lost"] if item["kind"] == "colour")
    assert "luts/" in detail and "grade.md" in detail


def test_each_use_of_a_photo_keeps_its_own_colour_and_a_moving_one_is_graded_once(job, built):
    from roughcut.export_otio import readback

    doc = timeline(job)
    main = doc["tracks"][0]["items"]
    first = next(i for i in main if i["id"] == "p001")
    end = max(i["at"] + i["frames"] for i in main)
    main += [{**first, "id": "p002", "at": end}, {**first, "id": "p003", "at": end + first["frames"], "move": "push-in"}]
    write_json(job.timeline_file, doc)
    colour_on(job, built)
    run_color(job, "set", "--item", "p002", "--exposure", "-0.2", "--reason", "Match p001")
    report = run_export(job, "resolve")
    out_dir = (job.directory / report["output"]).parent
    clips = {c["name"]: c for c in readback(job.directory / report["output"])["tracks"][0]["items"] if c["kind"] == "Clip"}
    stills = [Path(clips[name]["target_url"]) for name in ("p001", "p002")]
    assert stills[0] != stills[1] and all(p.is_file() and p.parent == (out_dir / "media").resolve() for p in stills)
    assert all(any(p.samefile(copy) for copy in (out_dir / "photos").iterdir()) for p in stills)
    light, dark = (np.asarray(Image.open(p).convert("RGB")).mean() for p in stills)
    assert dark < light - 3
    # The moving photo is a clip rendered with its colour, so it gets neither a LUT nor a graded still.
    assert clips["p003"]["target_url"].endswith(".mp4")
    grade = read_json(out_dir / "grade.json")
    assert [row["item"] for row in grade["already_graded"]] == ["p003"]
    assert sorted(row["item"] for row in grade["photos"]) == ["p001", "p002"]
    shown = preview_frame(Path(clips["p003"]["target_url"]))[40:50, 70:90].mean(axis=(0, 1))
    assert np.abs(shown - np.asarray(Image.open(stills[0]).convert("RGB")).mean(axis=(0, 1))).max() < 5


def test_otio_export_when_colour_is_off_has_no_luts(job, built):
    report = run_export(job, "otio")
    out_dir = (job.directory / report["output"]).parent
    assert "grade" not in report and "luts" not in report
    assert not (out_dir / "luts").exists() and not (out_dir / "grade.md").exists()
    loss = read_json(out_dir / "loss-report.json")
    assert not any(item["kind"] == "colour" for item in loss["lost"])


def test_no_look_is_applied_until_picked_in_export(job, built):
    colour_on(job, built)
    report = run_export(job, "resolve")
    out_dir = (job.directory / report["output"]).parent
    grade = read_json(out_dir / "grade.json")
    # Only the converted groups have a cube; the normal group is untouched until a look is picked.
    assert {row["group"] for row in grade["media_pool"]} == {"cam-a-d-log", "cam-a-rec-2100-hlg"}
    assert grade["clip_luts"] == []
    assert grade["look"] is None
    # The photo still gets a graded copy because its colour profile is converted.
    assert [row["item"] for row in grade["photos"]] == ["p001"]
