"""The opening title that rises from behind the skyline."""
from __future__ import annotations

from fractions import Fraction

import numpy as np
import pytest
from PIL import Image

from roughcut import picture, preview, skyline, title_themes
from roughcut.common import RoughCutError, read_json
from roughcut.timeline import load_media, load_timeline
from test_finishing import make
from test_preview import _ffmpeg, frames_of, project, shot

SIZE = (640, 360)
RATE = Fraction(30000, 1001)


def _spec(**changes) -> dict:
    return {"text": "HIGH COUNTRY", "captions": [], "place": [0.5, 0.18], "accent": "#f2ad4d", "sky": 0.53,
            "front": False, **changes}


def _frame(ground_from: np.ndarray) -> np.ndarray:
    """8-bit planes: bright sky above ``ground_from`` rows, dark ground below."""
    width, height = SIZE
    luma = np.where(np.arange(height)[:, None] < ground_from[None, :], 190, 40).astype(np.uint8)
    return np.concatenate([luma.ravel(), np.full(width * height // 2, 128, np.uint8)])


def _arrived(spec: dict, frame: np.ndarray) -> tuple[skyline.Skyline, np.ndarray]:
    title = skyline.Skyline(spec, SIZE, 8, "bt709", "bt709", RATE, round(6 * RATE))
    made = title.apply(round(5 * RATE), frame)
    return title, made[:SIZE[0] * SIZE[1]].reshape(SIZE[1], SIZE[0])


def test_the_skyline_passes_in_front_of_the_letters():
    width = SIZE[0]
    ridge = (40 + np.abs(np.arange(width) - width // 2) * 0.4).astype(int)  # a summit reaching into the title
    title, luma = _arrived(_spec(), _frame(ridge))
    ground = np.arange(SIZE[1])[:, None] >= ridge[None, :] + 4
    assert luma[ground].max() <= 45  # nothing is written on the mountain
    assert luma[:120].max() > 215  # and the letters are there in the sky
    assert 0.5 <= title.in_view() < 0.97


def test_front_draws_over_the_ground():
    dark = _frame(np.zeros(SIZE[0], int))
    hidden, luma = _arrived(_spec(), dark)
    assert hidden.in_view() == 0 and luma[:120].max() <= 45
    _, luma = _arrived(_spec(front=True), dark)
    assert luma[:120].max() > 215


def test_captions_sit_in_the_lower_left_and_hdr_white_stays_below_the_peak():
    frame = _frame(np.full(SIZE[0], 200))
    title, luma = _arrived(_spec(captions=["SUMMER", "THE LONG ROAD"]), frame)
    assert luma[270:, :200].max() > 180
    pq = skyline.Skyline(_spec(), SIZE, 10, "smpte2084", "bt2020", RATE, round(6 * RATE))
    assert pq.colours["ink"][0] < 64 + 876 * 0.6


def _scenery(path, ground: str) -> None:
    _ffmpeg("-f", "lavfi", "-i", f"color=black:size={SIZE[0]}x{SIZE[1]}:rate=30000/1001:duration=6",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=6",
            "-vf", f"geq=lum='{ground}':cb=128:cr=128", "-c:v", "libx264", "-qp", "4", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(path))


def _job(tmp_path, ground: str):
    root = tmp_path / "shots"
    root.mkdir()
    _scenery(root / "a 2997.mp4", ground)
    return project(tmp_path, root, [shot("s1", "a", 0, 0, 30)])[0]


def test_derive_makes_a_titled_clip_once_and_keeps_its_sound(tmp_path):
    job = _job(tmp_path, "if(lt(Y,H/2),190,40)")
    wanted = dict(start="0", end="5", title="HIGH  COUNTRY", caption=["A week away"], ink="light")
    first = make(job, "a", **wanted)
    assert first["sound"] == "kept" and "above the skyline" in first["notes"][0]
    assert first["what"].startswith("opening title over footage") and "-title-" in first["file"]
    frames = frames_of(job.directory / first["file"])
    assert len(frames) == round(5 * RATE)
    assert frames[0].max() < 30 and frames[-1][:120].max() > 215  # fades in from black, then shows the title
    assert make(job, "a", **wanted)["media"] == first["media"]
    stored = next(e for e in read_json(job.media_file)["files"] if e["id"] == first["media"])
    assert stored["derived"]["title"]["text"] == "HIGH COUNTRY"


def test_a_title_the_skyline_would_hide_is_refused(tmp_path):
    job = _job(tmp_path, "40")
    with pytest.raises(RoughCutError, match="hides too much"):
        make(job, "a", title="HIGH COUNTRY")
    assert not list(job.directory.glob("derived/*"))


@pytest.mark.parametrize("given, words", [
    ({"caption": ["x"], "speed": "2"}, "--caption needs --title"), ({"front": True, "speed": "2"}, "--front needs"),
    ({"title": "a // b"}, "one line"), ({"title": "a", "place": "0.5,0.9"}, "--place"),
    ({"title": "a", "accent": "red"}, "--accent"), ({"title": "a", "ink": "blue"}, "--ink"),
    ({"title": "a", "theme": "disco"}, "--theme is one of"), ({"theme": "coast", "speed": "2"}, "--theme needs"), ({"title": "a", "sky_level": 2}, "--sky-level"),
    ({"title": "a", "caption": ["1", "2", "3", "4"]}, "at most 3"), ({"title": "a", "end": "2"}, "at least 4 seconds"),
])
def test_a_wrong_title_request_is_refused_in_words(tmp_path, given, words):
    job = _job(tmp_path, "190")
    with pytest.raises(RoughCutError, match=words):
        make(job, "a", **given)


def test_hd_footage_without_a_colour_name_keeps_its_colours(tmp_path):
    root = tmp_path / "shots"
    root.mkdir()
    # Studio-range red-orange, written without saying which matrix it uses, as camcorders do.
    _ffmpeg("-f", "lavfi", "-i", "color=black:size=1280x720:rate=30000/1001:duration=1",
            "-vf", "format=yuv420p,geq=lum=120:cb=90:cr=200", "-c:v", "libx264", "-qp", "0", str(root / "a 2997.mp4"))
    job, _ = project(tmp_path, root, [shot("s1", "a", 0, 0, 15)], size=[1280, 720])
    media = load_media(job.media_file)
    timeline = load_timeline(job.timeline_file, media=media)
    canvas = preview.make_canvas(job, timeline, media, (1280, 720), "libx264", originals=True)
    item = timeline["tracks"][0]["items"][0]
    inputs, filters = picture.clip_chain(canvas, item, canvas.media["a"], root / "a 2997.mp4", 0)
    out = tmp_path / "made.mp4"
    _ffmpeg(*inputs, "-vf", filters, "-frames:v", "1", "-c:v", "libx264", "-qp", "0", str(out))
    import subprocess

    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-f", "rawvideo", "-pix_fmt", "yuv420p", "pipe:1"],
                         capture_output=True, check=True).stdout
    values = np.frombuffer(raw, np.uint8)
    luma, chroma = 1280 * 720, 640 * 360
    found = [values[:luma].mean(), values[luma:luma + chroma].mean(), values[luma + chroma:][:chroma].mean()]
    assert np.allclose(found, [120, 90, 200], atol=2), found


def test_ink_follows_the_sky():
    assert title_themes.ink_for("auto", 0.45, "#f2ad4d")[0] == title_themes.LIGHT_INK
    ink, shade, contrast = title_themes.ink_for("auto", 0.85, "#3a7bd5")
    assert shade == 0 and contrast > 4.5 and ink != title_themes.LIGHT_INK
    assert title_themes.ink_for("light", 0.85, "#3a7bd5")[:2] == (title_themes.LIGHT_INK, title_themes.SHADE)
    assert title_themes.ink_for("#101820", 0.85, "#3a7bd5")[1] == 0


def test_dark_letters_on_a_bright_sky():
    frame = _frame(np.full(SIZE[0], 200))
    _, luma = _arrived(_spec(ink="#10233a", shade=0.0), frame)
    assert luma[:120].min() < 60 and luma[2, 2] == 190  # dark letters, and the sky is left as it was


def test_the_catalog_shows_every_theme_and_makes_no_clip(tmp_path):
    job = _job(tmp_path, "if(lt(Y,H/2),220,40)")
    before = read_json(job.media_file)["files"]
    made = make(job, "a", title="HIGH COUNTRY", catalog=True)
    assert [row["theme"] for row in made["themes"]] == list(title_themes.THEMES)
    assert all(row["contrast"] >= title_themes.READABLE and row["in_view"] > 0.9 for row in made["themes"])
    with Image.open(job.directory / made["sheet"]) as sheet:
        assert sheet.width == 1932
    assert read_json(job.media_file)["files"] == before and not list(job.directory.glob("derived/*"))


def test_a_theme_and_the_colours_it_settled_are_stored(tmp_path):
    job = _job(tmp_path, "if(lt(Y,H/2),220,40)")
    first = make(job, "a", title="HIGH COUNTRY", theme="classic")
    stored = next(e for e in read_json(job.media_file)["files"] if e["id"] == first["media"])["derived"]["title"]
    assert stored["theme"] == "classic" and stored["shade"] == 0 and stored["ink"].startswith("#")
    assert make(job, "a", title="HIGH COUNTRY", theme="city")["media"] != first["media"]
