"""One frame rate for the cut, and a finished film in the footage's own format."""
from __future__ import annotations

import json
import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from roughcut import color_math as cm
from roughcut import decode, formats, picture, preview, storyboard, transitions
from roughcut.common import Job, RoughCutError, write_json
from roughcut.formats import Space, conversion
from roughcut.timeline import validate_media, validate_timeline

NTSC30 = Fraction(30000, 1001)
NTSC60 = Fraction(60000, 1001)
SIZE = (320, 180)
HLG = "arib-std-b67"
TEN_BIT = "yuv420p" + "10le"


def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-nostdin", *args], check=True)


def ball(path: Path, rate: str, seconds: float) -> None:
    """A bright bar over a patterned floor that moves 96 pixels a second to the right."""
    _ffmpeg("-f", "lavfi", "-i", f"color=black:size={SIZE[0]}x{SIZE[1]}:rate={rate}:duration={seconds}",
            "-vf", "geq=lum='60+30*mod(floor((X-96*T)/12)+floor(Y/12),2)+110*between(X,20+96*T,60+96*T)*between(Y,60,120)':cb=128:cr=128",
            "-c:v", "libx264", "-qp", "4", "-pix_fmt", "yuv420p",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv", str(path))


def bar_positions(path: Path) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "gray", "pipe:1"],
                         capture_output=True, check=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, SIZE[1], SIZE[0])
    columns = (frames[:, 70:110] > 140).mean(axis=1)
    return np.array([(np.arange(SIZE[0]) * (c > 0.5)).sum() / max(1, (c > 0.5).sum()) for c in columns])


def deep(path: Path, codec: str = "libx265", *, transfer: str = "bt709", seconds: float = 2, rate: str = "30000/1001") -> None:
    space, primaries = ("bt2020nc", "bt2020") if transfer != "bt709" else ("bt709", "bt709")
    _ffmpeg("-f", "lavfi", "-i", f"gradients=size={SIZE[0]}x{SIZE[1]}:rate={rate}:duration={seconds}:speed=0.01:c0=0x202020:c1=0xb0b0b0:nb_colors=2",
            "-vf", f"scale=out_color_matrix={'bt2020' if transfer != 'bt709' else 'bt709'}:out_range=tv,format={TEN_BIT},"
                   f"setparams=range=tv:color_primaries={primaries}:color_trc={transfer}:colorspace={space}",
            "-c:v", codec, "-preset", "ultrafast", "-crf", "8", "-tag:v", "hvc1", "-x265-params", "log-level=error",
            "-colorspace", space, "-color_primaries", primaries, "-color_trc", transfer, "-color_range", "tv", str(path))


def project(root: Path, files: list[dict], items: list[dict], rate: str = "30000/1001", overlays=()) -> tuple[Job, dict, dict]:
    job = Job(root / "job")
    for folder in (job.directory, job.sheets_dir, job.signals_dir, job.proxies_dir):
        folder.mkdir(parents=True, exist_ok=True)
    media = validate_media({"schema": 1, "files": files})
    timeline = {
        "schema": 1, "revision": 1, "rate": rate, "size": list(SIZE), "features": {}, "scenes": [],
        "tracks": [{"id": "V1", "kind": "video", "role": "main", "items": items},
                   {"id": "V2", "kind": "video", "role": "overlay", "items": list(overlays)}],
        "rejected": [], "markers": [],
    }
    validate_timeline(timeline, media=media)
    write_json(job.job_file, {"schema": 1, "media_root": str(root)})
    write_json(job.media_file, media)
    write_json(job.timeline_file, timeline)
    return job, timeline, media


def video(media_id: str, path: str, rate: str = "30000/1001", seconds: str = "2/1", **extra) -> dict:
    return {"id": media_id, "path": path, "kind": "video", "duration": seconds, "rate": rate, "size": list(SIZE), "has_audio": False, **extra}


def clip(item_id: str, media: str, at: int, frames: int, start: str = "0/1", **extra) -> dict:
    return {"id": item_id, "type": "clip", "media": media, "in": start, "at": at, "frames": frames, **extra}


def stream(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", str(path)],
                         capture_output=True, check=True, text=True).stdout
    return json.loads(out)["streams"][0]


# ── frame rates ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("source, target, how", [
    (NTSC30, NTSC30, "same"),
    (NTSC60, NTSC30, "every"),
    (Fraction(50), Fraction(25), "every"),
    (Fraction(120), Fraction(24), "every"),
    (Fraction(60), NTSC30, "every"),
    (Fraction(30), NTSC30, "nearest"),
    (Fraction(24), Fraction(24000, 1001), "nearest"),
    (Fraction(25), Fraction(50), "repeat"),
    (Fraction(60), Fraction(25), "nearest"),
    (Fraction(25), NTSC30, "motion"),
    (Fraction(24000, 1001), NTSC30, "motion"),
    (NTSC30, Fraction(25), "motion"),
])
def test_how_each_pair_of_rates_is_converted(source, target, how):
    assert conversion(source, target) == how
    assert conversion(source, target, "nearest") == ("nearest" if how == "motion" else how)


def test_a_variable_clip_counts_as_the_standard_rate_nearest_its_average():
    entry = {"rate": "120/1", "variable_rate": True, "average_rate": "2987/100"}
    assert formats.clip_rate(entry) == NTSC30


def test_the_cut_takes_the_rate_and_size_with_most_time_on_screen():
    long_file = {"id": "a", "kind": "video", "rate": "25/1", "duration": "600/1", "size": [1920, 1080]}
    short_file = {"id": "b", "kind": "video", "rate": "60000/1001", "duration": "9/1", "size": [3840, 2160]}
    shots = [({"in": "0", "out": "2"}, long_file), ({"in": "0", "length": "8"}, short_file)]
    assert storyboard._default_format(shots) == ("60000/1001", [3840, 2160])
    upright = {"id": "c", "kind": "video", "rate": "30/1", "duration": "9/1", "size": [3840, 2160], "rotation": -90}
    assert storyboard._default_format([({"in": "0", "out": "3"}, upright)]) == ("30/1", [2160, 3840])


def test_the_film_has_the_highest_resolution_of_its_shape_in_the_users_own_footage():
    def clip(name, size, **more):
        return {"id": name, "kind": "video", "rate": "30/1", "duration": "60/1", "size": size, **more}

    hd = clip("a", [1920, 1080])
    shots = [({"in": "0", "out": "50"}, hd), ({"in": "0", "out": "2"}, clip("b", [2704, 1520]))]
    assert storyboard._default_format(shots)[1] == [2704, 1520]
    unused = clip("c", [3840, 2160])
    assert storyboard._default_format(shots, [hd, unused])[1] == [3840, 2160]
    others = [clip("d", [7680, 4320], broll={"source": "pexels"}), clip("e", [7680, 4320], origin="map"),
              clip("f", [4320, 7680]), clip("g", [6000, 4500])]
    assert storyboard._default_format(shots, others)[1] == [2704, 1520]
    assert storyboard._default_format(shots, [clip("h", [2160, 3840], rotation=90)])[1] == [3840, 2160]


@pytest.mark.parametrize("native, film", [
    ((1920, 1080), (3840, 2160)), ((1080, 1920), (2160, 3840)), ((1920, 1440), (3840, 2880)), ((1920, 1012), (3840, 2024)),
    ((2704, 1520), (3840, 2158)), ((3840, 2160), (3840, 2160)), ((5312, 2988), (5312, 2988)),
])
def test_a_new_cut_is_4k_in_its_own_shape_and_never_reduced(native, film):
    size, resolution = formats.film_size_choice(native, {}, None, True)
    assert (size, resolution) == (film, "4k") and not any(side % 2 for side in size)


def test_who_decides_the_size_of_the_film():
    choose, hd, small = formats.film_size_choice, (1920, 1080), (1280, 720)
    assert choose(small, {}, None, True) == (small, "source")  # too small to gain anything
    assert choose(small, {"resolution": "4k"}, None, True) == ((3840, 2160), "4k")
    assert choose(hd, {"resolution": "source"}, None, True) == (hd, "source")
    assert choose((2560, 1440), {}, None, False) == ((2560, 1440), "source")  # photos alone: as large as they stay sharp
    # An exact size stays, and an earlier build is not changed by building again.
    assert choose(hd, {"size": list(hd)}, None, True) == (hd, None)
    assert choose(hd, {"size": list(hd), "resolution": "4k"}, None, True) == ((3840, 2160), "4k")
    assert choose(hd, {}, {"features": {}}, True) == (hd, None)
    assert choose(hd, {}, {"features": {"resolution": "4k"}}, True) == ((3840, 2160), "4k")
    assert choose(hd, {"resolution": "4k"}, {"features": {"resolution": "source"}}, True) == ((3840, 2160), "4k")
    with pytest.raises(ValueError, match="4k, source"):
        choose(hd, {"resolution": "8k"}, None, True)


def test_the_encoder_is_tried_at_the_size_of_the_film(monkeypatch):
    tried = []

    def encodes(args, size=(1280, 720), fps=30):
        tried.append((args[1], size))
        return max(size) <= 4096 or args[1].startswith("lib")

    monkeypatch.setattr(decode, "_encodes", encodes)
    monkeypatch.delenv("TROVE_ROUGHCUT_SOFTWARE", raising=False)
    decode.film_encoder.cache_clear()
    try:
        assert not decode.film_encoder("hevc", 10, (3840, 2160))[0][1].startswith("lib")
        assert decode.film_encoder("hevc", 10, (5312, 2988))[0][1] == "libx265"  # hardware refused, software did not
        assert {size for _, size in tried} == {(3840, 2160), (5312, 2988)}
    finally:
        decode.film_encoder.cache_clear()


def test_the_review_says_why_the_film_has_its_size_and_length():
    media = {"files": [{"id": "a", "kind": "video", "size": [1920, 1080]}, {"id": "b", "kind": "video", "size": [3840, 2160]}]}
    items = [{"id": f"c{n}", "type": "clip", "media": m, "at": n * 1800, "frames": 1800} for n, m in enumerate("ab")]
    timeline = {"rate": "30/1", "size": [3840, 2160], "tracks": [{"id": "V1", "kind": "video", "role": "main", "items": items}]}
    timeline["reasons"] = formats.format_reasons({"length_reason": "nine good\nmoments"}, True, None)
    says = formats.format_summary(timeline, media)
    assert (says["size"], says["size_reason"]) == ("3840 × 2160", "the highest resolution in your footage")
    assert (says["length"], says["length_reason"], says["rate"]) == ("2:00", "nine good moments", "30 fps")
    assert says["enlarged"] == "1 of 2 clips are smaller than the film and are enlarged: 1 by 2×" and says["enlarged_clips"] == {"2×": ["c0"]}
    assert formats.format_reasons({}, True, None, (1920, 1080))["size"] == "4K, enlarged from your 1920 × 1080 footage"
    rebuilt = formats.format_reasons({"size": [1920, 1080]}, True, timeline)
    assert rebuilt == {"size": "set in the draft", "length": "nine good moments"}


def test_the_chosen_rate_leaves_the_least_uneven_footage():
    pal = Fraction(25)
    assert formats.common_rate({NTSC30: 4.8, NTSC60: 5.0, pal: 5.0}) == NTSC30  # 60 divides into 30; no clear majority
    assert formats.common_rate({NTSC30: 2.0, NTSC60: 9.0}) == NTSC60
    assert formats.common_rate({pal: 6.0, NTSC30: 4.0, NTSC60: 4.0}) == NTSC30
    assert formats.common_rate({}) == NTSC30


def test_uneven_rates_move_evenly_and_start_on_the_in_point(tmp_path):
    ball(tmp_path / "a.mp4", "25", 3)
    start = Fraction(1, 5)
    results = {}
    for mode in ("motion", "nearest"):
        (tmp_path / mode).mkdir()
        job, timeline, media = project(tmp_path, [video("a", "a.mp4", "25/1", "3/1")], [clip("s1", "a", 0, 50, "1/5")])
        timeline["features"]["uneven_rates"] = mode
        canvas = preview.make_canvas(job, timeline, media, SIZE, ("-c:v", "libx264", "-qp", "4"), originals=True)
        path, _ = picture.render_segment(canvas, picture.flatten(timeline)[0], tmp_path / mode)
        found = bar_positions(path)
        assert len(found) == 50
        true = 40 + 96 * (float(start) + np.arange(50) * float(1 / NTSC30))
        results[mode] = np.abs(found - true)
    # 96 pixels a second is 3.2 a frame, so a repeated frame is that far off.
    assert np.percentile(results["motion"], 90) < 1.2
    assert results["nearest"].max() > 1.8
    assert results["motion"].mean() < results["nearest"].mean() / 2


def test_motion_at_the_very_start_and_end_of_a_file_keeps_the_count(tmp_path):
    ball(tmp_path / "a.mp4", "25", 2)
    job, timeline, media = project(tmp_path, [video("a", "a.mp4", "25/1", "2/1")], [clip("s1", "a", 0, 59)])
    canvas = preview.make_canvas(job, timeline, media, SIZE, ("-c:v", "libx264", "-qp", "4"), originals=True)
    path, _ = picture.render_segment(canvas, picture.flatten(timeline)[0], tmp_path)
    found = bar_positions(path)
    assert len(found) == 59 and found[0] == pytest.approx(40, abs=1.5)


def test_the_storyboard_says_how_mixed_rates_are_brought_together(tmp_path):
    files = [video("a", "a.mp4"), video("b", "b.mp4", "60000/1001"), video("c", "c.mp4", "25/1")]
    job, timeline, media = project(tmp_path, files, [clip("s1", "a", 0, 40), clip("s2", "b", 40, 30), clip("s3", "c", 70, 20)])
    report = formats.rate_report(timeline, media)
    assert report["mixed"] and {c["items"][0]: c["how"] for c in report["clips"]} == {"s1": "same", "s2": "every", "s3": "motion"}
    text = storyboard.render(job, timeline, media, None)
    assert "Every clip runs at 29.97 fps before dissolves" in text and "every 2nd frame" in text
    timeline["tracks"][0]["items"] = timeline["tracks"][0]["items"][:1]
    assert "Every clip runs at" not in storyboard.render(job, timeline, media, None)


# ── the finished film ────────────────────────────────────────────────────────

def info(codec="hevc", depth=10, transfer="bt709", megabits=80, size=(3840, 2160), rate=NTSC30, pix="yuv420p") -> dict:
    return {"codec": codec, "size": list(size), "rate": rate, "bit_rate": megabits * 1_000_000,
            "hdr": {"bit_depth": depth, "transfer": transfer, "pix_fmt": pix}}


@pytest.fixture
def any_encoder(monkeypatch):
    monkeypatch.setattr(decode, "film_encoder", lambda codec, depth, size, **kwargs: (("-c:v", codec), depth))


def test_master_keeps_the_source_codec_and_density(any_encoder):
    size = (3840, 2160)
    made = formats.delivery([(10, info())], size, NTSC30, graded=False, profile="master")
    assert (made.codec, made.space, made.megabits) == ("hevc", Space(10, "bt709"), 120)
    made = formats.delivery([(10, info("h264", 8, megabits=50))], size, NTSC30, graded=False, profile="master")
    assert (made.codec, made.space.depth, made.megabits) == ("h264", 8, 75)
    made = formats.delivery([(10, info(transfer=HLG)), (4, info())], size, NTSC30, graded=False, profile="master")
    assert made.space == Space(10, HLG) and made.summary() == "HEVC, 10-bit, HLG"
    assert formats.delivery([(10, info(transfer=HLG))], size, NTSC30, graded=True).space == Space(10, "bt709")
    half = formats.delivery([(10, info())], (1920, 1080), NTSC30, graded=False, profile="master")
    assert half.megabits == 30


def test_balanced_delivery_ignores_outliers_and_keeps_depth(any_encoder):
    size = (3840, 2160)
    native = (10, info("h264", 8, megabits=50))
    small = (1, info("h264", 8, megabits=150, size=(1920, 1080)))
    made = formats.delivery([native, small], size, NTSC30, graded=False)
    assert (made.codec, made.megabits, made.space.depth) == ("hevc", 22, 8)
    assert formats.delivery([small], size, NTSC30, graded=False).megabits == 28
    assert formats.delivery([native], size, NTSC30, graded=False, codec="h264").megabits == 36
    for profile, expected, h264 in (("compact", 24, 36), ("balanced", 38, 58), ("high", 52, 78)):
        avc = formats.delivery([native], size, NTSC30 * 2, graded=False, profile=profile, codec="h264")
        assert avc.megabits == h264
        assert "-crf" not in avc.encoder and "hvc1" not in avc.encoder
        film = formats.delivery([(4, info())], size, NTSC30 * 2, graded=False, profile=profile)
        assert film.megabits == expected and film.space.depth == 10
    with pytest.raises(ValueError, match="10-bit"):
        formats.delivery([(1, info())], size, NTSC30, graded=False, codec="h264")


def test_what_the_film_cannot_keep_is_said(any_encoder):
    size = (3840, 2160)
    made = formats.delivery([(5, info("prores", 10, pix="yuv422p" + "10le"))], size, NTSC30, graded=False)
    assert made.codec == "hevc" and any("prores" in n for n in made.notes) and any("4:2:2" in n for n in made.notes)
    assert formats.delivery([], size, NTSC30, graded=False).space == Space(8, "bt709")


@pytest.mark.parametrize("software", [False, True])
def test_a_10_bit_hevc_cut_comes_out_as_10_bit_hevc(tmp_path, monkeypatch, software):
    if software:
        monkeypatch.setenv("TROVE_ROUGHCUT_SOFTWARE", "1")
    decode.film_encoder.cache_clear()
    deep(tmp_path / "a.mp4")
    Image.linear_gradient("L").resize((640, 360)).convert("RGB").save(tmp_path / "p.jpg")
    files = [video("a", "a.mp4"), {"id": "ph", "path": "p.jpg", "kind": "photo", "size": [640, 360]}]
    items = [clip("s1", "a", 0, 20), {"id": "p1", "type": "photo", "media": "ph", "at": 20, "frames": 20, "move": "push-in",
                                      "transition": {"kind": "dissolve", "frames": 8}},
             {"id": "t1", "type": "title", "text": "The end", "at": 40, "frames": 10}]
    over = [{"id": "t2", "type": "title", "text": "Over", "at": 2, "frames": 6}]
    job, timeline, media = project(tmp_path, files, items, overlays=over)
    result = preview.export_mp4(job, timeline, media, job.revision_dir(1, "mp4"))
    decode.film_encoder.cache_clear()
    found = stream(job.directory / result["output"])
    assert result["frames"] == 50
    assert (found["codec_name"], found["codec_tag_string"], found["profile"]) == ("hevc", "hvc1", "Main 10")
    assert found["color_transfer"] == "bt709" and found["r_frame_rate"] == "30000/1001"
    _ffmpeg("-xerror", "-i", str(job.directory / result["output"]), "-f", "null", "-")


def test_a_10_bit_film_says_which_shots_went_through_the_8_bit_motion_filter(tmp_path):
    deep(tmp_path / "a.mp4")
    deep(tmp_path / "pal.mp4", rate="25")
    ball(tmp_path / "flat.mp4", "25", 2)
    files = [video("a", "a.mp4"), video("b", "pal.mp4", "25/1"), video("c", "flat.mp4", "25/1")]
    items = [clip("s1", "a", 0, 20), clip("s2", "b", 20, 10), clip("s3", "c", 30, 10)]
    job, timeline, media = project(tmp_path, files, items)
    result = preview.export_mp4(job, timeline, media, job.revision_dir(1, "mp4"))
    said = [note for note in result["notes"] if "8-bit" in note]
    assert len(said) == 1 and "s2" in said[0] and "s1" not in said[0] and "s3" not in said[0]
    assert "nearest" in said[0] and "10-bit" in result["format"]
    timeline["features"]["uneven_rates"] = "nearest"
    canvas, _ = preview.film_canvas(job, timeline, media, SIZE)
    assert picture.shallow_shots(canvas, picture.flatten(timeline)) == []


def test_an_hlg_cut_stays_hlg_and_a_preview_of_it_is_rec709(tmp_path):
    deep(tmp_path / "h.mp4", transfer=HLG)
    Image.new("RGB", (640, 360), "white").save(tmp_path / "w.png")
    files = [video("h", "h.mp4", color={"profile": "hdr"}), {"id": "ph", "path": "w.png", "kind": "photo", "size": [640, 360]}]
    items = [clip("s1", "h", 0, 20), {"id": "p1", "type": "photo", "media": "ph", "at": 20, "frames": 10}]
    job, timeline, media = project(tmp_path, files, items)
    result = preview.export_mp4(job, timeline, media, job.revision_dir(1, "mp4"))
    out = job.directory / result["output"]
    found = stream(out)
    assert (found["color_transfer"], found["color_primaries"], found["color_space"]) == (HLG, "bt2020", "bt2020nc")
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-vf", "select=eq(n\\,25)", "-frames:v", "1", "-f", "rawvideo",
                          "-pix_fmt", TEN_BIT, "pipe:1"], capture_output=True, check=True).stdout
    luma = np.frombuffer(raw, "<u2")[: SIZE[0] * SIZE[1]]
    assert (np.median(luma) / 4 - 16) / 219 == pytest.approx(0.75, abs=0.01)  # HDR reference white
    canvas = preview.make_canvas(job, timeline, media, SIZE, decode.proxy_encoder(), originals=False)
    filters = canvas.look(items[0], canvas.media["h"], tmp_path / "h.mp4")
    assert "space-hlg.cube" in filters[0] and "HLG brought to Rec.709" in canvas.notes[0]


def test_log_footage_is_not_changed_by_a_viewing_lut_in_the_film(tmp_path):
    deep(tmp_path / "a.mp4")
    job, timeline, media = project(tmp_path, [video("a", "a.mp4", color={"profile": "log"})], [clip("s1", "a", 0, 20)])
    canvas, _ = preview.film_canvas(job, timeline, media, SIZE)
    assert canvas.look(timeline["tracks"][0]["items"][0], canvas.media["a"], tmp_path / "a.mp4") == ()
    assert "as recorded" in canvas.notes[0]
    shown = preview.make_canvas(job, timeline, media, SIZE, decode.proxy_encoder(), originals=False)
    assert shown.look(timeline["tracks"][0]["items"][0], shown.media["a"], tmp_path / "a.mp4") != ()


@pytest.mark.parametrize("transfer", [HLG, "smpte2084"])
def test_sdr_goes_into_hdr_and_back(transfer):
    grey = np.repeat(np.linspace(0, 0.7, 15)[:, None], 3, axis=1)
    there = cm.from_rec709(transfer)(grey)
    assert np.abs(cm.to_rec709(transfer)(there) - grey).max() < 0.004


def test_deep_frames_mix_without_running_over():
    a, b = np.full(6, 1023, np.uint16), np.full(6, 940, np.uint16)
    assert transitions.mix(a, b, 0).tolist() == [1023] * 6 and transitions.mix(a, b, 1).tolist() == [940] * 6
    white = picture.rgb_to_yuv(Image.new("RGB", (4, 2), "white"), Space(10))
    assert white.dtype == np.uint16 and white.tolist() == [940] * 8 + [512] * 4


# ── footage that is smaller than the film ─────────────────────────────────────

def small_clip(root, *, wide=(640, 360), **features):
    """A 320 x 180 clip in a larger film."""
    ball(root / "a.mp4", "30000/1001", 1)
    job, timeline, media = project(root, [video("a", "a.mp4", seconds="1/1")], [clip("s1", "a", 0, 12)])
    timeline["size"], timeline["features"] = list(wide), features
    write_json(job.timeline_file, timeline)
    return job, timeline, media


def chain_of(job, timeline, media, size, *, originals=True):
    canvas = preview.make_canvas(job, timeline, media, size, ("-c:v", "libx264", "-qp", "4"), originals=originals)
    item = timeline["tracks"][0]["items"][0]
    return canvas, picture.clip_chain(canvas, item, canvas.media["a"], canvas.source(canvas.media["a"]), 0)[1]


def test_only_enlarged_footage_is_scaled_the_finer_way_and_sharpened(tmp_path, monkeypatch):
    made = small_clip(tmp_path, sharpen=0.4)
    if decode.can_sharpen():
        _, chain = chain_of(*made, (640, 360))
        assert "flags=lanczos+accurate_rnd" in chain and ",cas=strength=0.4,pad=640:360" in chain
        assert chain.index("scale=640") < chain.index("format=yuv420p") < chain.index("cas=")
    for size, originals in (((320, 180), True), ((640, 360), False)):  # its own size, and a preview made of proxies
        _, chain = chain_of(*made, size, originals=originals)
        assert "cas" not in chain and "flags=bicubic" in chain
    monkeypatch.setattr(decode, "can_sharpen", lambda: False)
    canvas, chain = chain_of(*made, (640, 360))
    assert "cas" not in chain and "lanczos" in chain
    assert "a: enlarged without sharpening, because this ffmpeg has no 'cas' filter" in canvas.notes


def test_the_strength_can_be_off_and_an_older_film_keeps_its_picture(tmp_path):
    job, timeline, media = small_clip(tmp_path, sharpen=0)
    canvas, chain = chain_of(job, timeline, media, (640, 360))
    assert "lanczos" in chain and "cas" not in chain and not any("sharpening" in note for note in canvas.notes)
    timeline["features"] = {}
    _, chain = chain_of(job, timeline, media, (640, 360))
    assert "bicubic" in chain and "lanczos" not in chain and "cas" not in chain


@pytest.mark.skipif(not decode.can_sharpen(), reason="this ffmpeg has no cas filter")
def test_another_strength_draws_the_shot_again_but_only_when_it_is_enlarged(tmp_path):
    job, timeline, media = small_clip(tmp_path)

    def key(size, **features):
        timeline["features"] = features
        canvas = preview.make_canvas(job, timeline, media, size, ("-c:v", "libx264", "-qp", "4"), originals=True)
        return picture._key(canvas, picture.flatten(timeline)[0])

    assert len({key((640, 360)), key((640, 360), sharpen=0), key((640, 360), sharpen=0.4), key((640, 360), sharpen=0.6)}) == 4
    assert key((320, 180)) == key((320, 180), sharpen=0.4) == key((320, 180), sharpen=0.6)


@pytest.mark.skipif(not decode.can_sharpen(), reason="this ffmpeg has no cas filter")
def test_enlarged_footage_is_sharper_with_the_filter_and_stays_10_bit(tmp_path):
    deep(tmp_path / "a.mp4", seconds=1)
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30000/1001:duration=1", "-c:v", "libx264", "-qp", "4", "-pix_fmt", "yuv420p",
            str(tmp_path / "b.mp4"))
    job, timeline, media = project(tmp_path, [video("a", "a.mp4", seconds="1/1"), video("b", "b.mp4", seconds="1/1")],
                                   [clip("s1", "a", 0, 6), clip("s2", "b", 6, 6)])
    timeline["size"] = [640, 360]
    edges = {}
    for strength in (0, 0.8):
        timeline["features"] = {"sharpen": strength}
        canvas = preview.make_canvas(job, timeline, media, (640, 360), ("-c:v", "libx265", "-crf", "4", "-x265-params", "log-level=error"),
                                     originals=True, space=Space(10))
        folder = tmp_path / str(strength)
        folder.mkdir()
        path, _ = picture.render_segment(canvas, picture.flatten(timeline)[1], folder)
        assert stream(path)["pix_fmt"] == TEN_BIT
        frame = next(decode.read_frames(path, (640, 360), pix_fmt="gray"))[1].astype(float)
        edges[strength] = np.abs(np.diff(frame, axis=1)).mean()
    assert edges[0.8] > edges[0] * 1.03


@pytest.mark.parametrize("codec, target", [("h264", 42), ("hevc", 28)])
def test_a_full_hd_clip_leaves_as_a_4k_film(tmp_path, codec, target):
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30000/1001:duration=1", "-c:v", "libx264", "-preset", "ultrafast",
            "-pix_fmt", "yuv420p", str(tmp_path / "hd.mp4"))
    files = [{**video("a", "hd.mp4", seconds="1/1"), "size": [1920, 1080]}]
    job, _, media = project(tmp_path, files, [clip("s1", "a", 0, 6)])
    made = storyboard.from_draft({"scenes": [{"items": [{"media": "a", "in": "0", "length": "0.4"},
                                                        {"type": "title", "text": "End", "length": "0.2"}]}]}, media, None, None)
    assert made["size"] == [3840, 2160] and made["features"]["resolution"] == "4k" and made["features"]["sharpen"] == formats.SHARPEN
    result = preview.export_mp4(job, made, media, job.revision_dir(1, "mp4"), codec=codec)
    found = stream(job.directory / result["output"])
    assert found["codec_name"] == codec and result["delivery"]["target_mbps"] == target
    assert (found["width"], found["height"], int(found["nb_frames"])) == (3840, 2160, result["frames"])
    assert result["film"]["enlarged_clips"] == {"2×": ["s001"]}


def test_an_export_that_does_not_fit_on_the_disk_stops_before_it_starts(tmp_path, monkeypatch):
    job, timeline, media = small_clip(tmp_path)
    usage = type("Usage", (), {"free": 1000})
    monkeypatch.setattr(preview.shutil, "disk_usage", lambda folder: usage)
    monkeypatch.setattr(preview, "render", lambda *a, **k: pytest.fail("it rendered"))
    with pytest.raises(RoughCutError, match="GB are free.*storyboard size source"):
        preview.export_mp4(job, timeline, media, job.revision_dir(1, "mp4"))
    # What an interrupted export already wrote is not needed twice.
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "a.mp4").write_bytes(b"0" * 6000)
    preview.check_room(tmp_path, cache, 0.0128, 1)
    with pytest.raises(RoughCutError):
        preview.check_room(tmp_path, cache, 0.016, 1)


# ── shrinking on the graphics chip ───────────────────────────────────────────

def test_large_footage_is_shrunk_before_the_viewing_lut(tmp_path, monkeypatch):
    source = tmp_path / "big.mp4"
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=30:duration=0.5", "-c:v", "libx264", "-preset", "ultrafast",
            "-pix_fmt", "yuv420p", str(source))
    entry = video("a", "big.mp4", "30/1", "1/2", color={"profile": "log"})
    entry["size"] = [3840, 2160]
    job, timeline, media = project(tmp_path, [entry], [clip("s1", "a", 0, 10)], rate="30/1")
    canvas = preview.make_canvas(job, timeline, media, SIZE, decode.proxy_encoder(), originals=False)
    for software in (False, True):
        if software:
            monkeypatch.setenv("TROVE_ROUGHCUT_SOFTWARE", "1")
        options, chain = picture.clip_chain(canvas, timeline["tracks"][0]["items"][0], canvas.media["a"], source, 0)
        assert chain.index("320") < chain.index("eq=contrast")
        folder = tmp_path / f"out{software}"
        folder.mkdir()
        path, _ = picture.render_segment(canvas, picture.flatten(timeline)[0], folder)
        assert picture.frame_count(path) == 10


def test_hardware_probe_uses_delivery_rate_and_retries_in_software(monkeypatch):
    tried = []

    def probe(args, size, fps=30):
        tried.append((args, size, fps))
        return fps == 30

    monkeypatch.delenv("TROVE_ROUGHCUT_SOFTWARE", raising=False)
    monkeypatch.setattr(decode, "_encodes", probe)
    decode.film_encoder.cache_clear()
    try:
        size = (3840, 2160)
        film = formats.delivery([], size, NTSC30 * 2, graded=False, codec="h264")
        assert film.encoder[1] == "libx264"
        assert tried and all("58M" in args and dims == size and fps == NTSC30 * 2 for args, dims, fps in tried)
    finally:
        decode.film_encoder.cache_clear()
