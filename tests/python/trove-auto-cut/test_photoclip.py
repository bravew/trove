"""Photo clips: several photos drawn as one animated video, or one made elsewhere."""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import socket
import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from fixture_builder import _clip
from PIL import Image
from test_photos import RATE, SIZE, footage, frames_of, make_job, plan, walk  # noqa: F401

from roughcut import cli, decode, layout, photoclip, photos, themes
from roughcut.common import RoughCutError, parse_fraction
from roughcut.timeline import load_media, load_timeline

HANDLE = 18  # 0.6 s of spare frames on each side
needs_chrome = pytest.mark.skipif(not shutil.which("node") or not photoclip.find_chrome(), reason="Node.js or Chrome is missing")


@pytest.fixture
def job(tmp_path, footage):  # noqa: F811
    return make_job(tmp_path, footage, [walk()])[0]


def clip(job, *args) -> dict:
    return photoclip.make_clip(cli.build_parser().parse_args(["photos", "clip", *args, "--job", str(job.directory)]))


def scene_of(result: dict, job) -> dict:
    return json.loads((job.directory / result["page"]).with_name("scene.json").read_text("utf-8"))


@pytest.fixture
def no_drawing(monkeypatch):
    """Everything but the pictures: a plain clip of the right length stands in for them."""
    made = []

    def film(page, size, rate, frames, handle, out):
        made.append((page, frames, handle))
        _clip(out, f"{rate.numerator}/{rate.denominator}", float(frames / rate), audio=False)

    monkeypatch.setattr(photoclip, "_film", film)
    return made


# ── the request ──────────────────────────────────────────────────────────────

def test_the_look_and_length_follow_the_photos():
    assert [photoclip.look_for(shapes) for shapes in ([0.56], [0.56] * 3, [1.5] * 3, [0.56, 1.5, 0.56, 1.5], [0.56] * 7)] == [
        "gallery", "postcards", "gallery", "table", "film"]
    for look in photoclip.LOOKS:
        assert photoclip.usual_length(look, 1) >= 4 and photoclip.usual_length(look, 12) / 12 > photoclip.SHORTEST_S


@pytest.mark.parametrize("args,said", [
    ([], "name the photos"),
    (["--photos", "tall", "tall"], "twice"),
    (["--photos", "walk"], "photos only"),
    (["--photos", "nothing"], "nothing"),
    (["--photos", "tall", "wide", "--length", "1"], "too short"),
    (["--photos", "tall", "--look", "calm"], "gallery, table, film, postcards"),
    (["--photos", "tall", "--caption", "words"], "PHOTO=words"),
    (["--photos", "tall", "--caption", "wide=words"], "not in this clip"),
    (["--photos", "tall", "--backdrop", "wide@1"], "not footage"),
    (["--photos", "tall", "--backdrop", "walk@7"], "needs"),
    (["--page", "none.html"], "no page"),
    (["--clip", "none.mp4"], "no video"),
])
def test_a_wrong_request_is_refused_in_plain_words(job, no_drawing, args, said):
    with pytest.raises(RoughCutError, match=re.escape(said)):
        clip(job, *args)
    assert no_drawing == []


def test_a_photo_film_names_its_own_looks(job):
    args = cli.build_parser().parse_args(["photos", "film", "--look", "table", "--job", str(job.directory)])
    with pytest.raises(RoughCutError, match="calm"):
        args.handler(args)


def test_missing_tools_are_named_with_another_way(job, monkeypatch):
    monkeypatch.setattr(photoclip, "find_chrome", lambda: None)
    with pytest.raises(RoughCutError, match="Chrome.*collage"):
        clip(job, "--photos", "tall", "turned")
    assert not list((job.directory / "photo-clips").glob("*.mp4"))


def test_words_on_the_page_are_only_data(job, no_drawing):
    evil = "</script><script>alert(1)</script> // <b>two</b>"
    made = clip(job, "--photos", "tall", "wide", "--caption", f"tall={evil}")
    page = (job.directory / made["page"]).read_text("utf-8")
    assert "alert(1)</script>" not in page and "<b>two<\\/b>" in page
    assert scene_of(made, job)["photos"][0]["caption"] == ["</script><script>alert(1)</script>", "<b>two</b>"]
    assert "innerHTML" not in page


def test_the_date_is_left_out_on_request(job, no_drawing):
    assert scene_of(clip(job, "--photos", "tall", "wide"), job)["date"] == "10/3"
    assert scene_of(clip(job, "--photos", "tall", "wide", "--no-date"), job)["date"] == ""


def test_the_clip_goes_into_the_film_without_its_spare_frames(job, no_drawing):
    made = clip(job, "--photos", "tall", "turned", "other", "--length", "5")
    assert no_drawing[0][1:] == (150 + 2 * HANDLE, HANDLE)
    again = clip(job, "--photos", "tall", "turned", "other", "--length", "5")
    assert again["media"] == made["media"] and len(no_drawing) == 1  # the same request is not drawn twice
    assert clip(job, "--photos", "turned", "tall", "other", "--length", "5")["media"] != made["media"]

    media = load_media(job.media_file)
    timeline = load_timeline(job.timeline_file, media=media)
    item = layout.make_item({"media": Path(made["file"]).name}, media, timeline, set())
    assert item["type"] == "clip" and item["frames"] == 150
    assert abs(parse_fraction(item["in"]) - Fraction(HANDLE) / RATE) < Fraction(1, 1000)
    part = layout.make_item({"media": made["media"], "in": "2", "length": "1"}, media, timeline, set())
    assert part["frames"] == 30


def test_a_video_from_another_tool_is_taken_in(tmp_path, job):
    source = tmp_path / "from remotion.mp4"
    _clip(source, "25", 2, audio=False)
    made = clip(job, "--clip", str(source), "--photos", "tall")
    entry = next(e for e in load_media(job.media_file)["files"] if e["id"] == made["media"])
    assert (job.directory / made["file"]).read_bytes() == source.read_bytes()
    assert entry["photo_clip"]["photos"] == ["tall"] and made["seconds"] == pytest.approx(2, abs=0.05)
    assert any("25" in note for note in made["notes"])


def test_the_plan_offers_a_clip_for_photos_of_one_moment(job):
    offer = next(o for o in plan(job)["offers"] if o["treatment"] == "clip")
    assert offer["photos"] == ["turned", "tall", "a", "other"] and offer["look"] in photoclip.LOOKS
    assert offer["command"].startswith("photos clip --photos turned tall a other")


# ── the pictures ─────────────────────────────────────────────────────────────

@needs_chrome
def test_a_drawn_clip_is_exact_and_keeps_moving(job):
    made = clip(job, "--photos", "tall", "turned", "wide", "--look", "postcards", "--length", "4")
    path = job.directory / made["file"]
    pictures = frames_of(path)
    info = decode.probe(path)
    assert len(pictures) == 120 + 2 * HANDLE and tuple(info["size"]) == SIZE and info["rate"] == RATE
    assert all(np.abs(b.astype(int) - a).mean() > 0 for a, b in zip(pictures[HANDLE:-HANDLE:15], pictures[HANDLE + 15:-HANDLE:15]))


@needs_chrome
@pytest.mark.parametrize("look", photoclip.LOOKS)
def test_every_look_shows_every_photo(tmp_path, job, look):
    """Each photo is one flat colour, which must fill a good part of some moment."""
    colours = {"tall": (230, 30, 30), "turned": (30, 200, 30), "wide": (30, 30, 230), "other": (225, 225, 30)}
    folder = tmp_path / "flat"
    folder.mkdir()
    media = json.loads(job.media_file.read_text("utf-8"))
    for entry in media["files"]:
        if entry["id"] in colours:
            Image.new("RGB", tuple(entry["size"]), colours[entry["id"]]).save(folder / f"{entry['id']}.png")
            entry["path"] = f"{entry['id']}.png"
    shutil.copyfile(Path(json.loads(job.job_file.read_text("utf-8"))["media_root"]) / "walk.mp4", folder / "walk.mp4")
    job.media_file.write_text(json.dumps(media), "utf-8")
    job.job_file.write_text(json.dumps({"schema": 1, "media_root": str(folder)}), "utf-8")

    made = clip(job, "--photos", *colours, "--look", look, "--stills", "--length", "9")
    sheet = np.asarray(Image.open(job.directory / made["sheets"][0]).convert("RGB")).astype(int)
    height, width = sheet.shape[0] // 2, sheet.shape[1] // 4
    cells = [sheet[y * height:(y + 1) * height, x * width:(x + 1) * width] for y in range(2) for x in range(4)]
    for name, colour in colours.items():
        near = [(np.abs(cell - np.array(colour)).max(-1) < 70).mean() for cell in cells]
        assert max(near) > 0.04, (look, name, near)


@needs_chrome
def test_your_own_page_is_drawn(tmp_path, job):
    page = tmp_path / "own.html"
    page.write_text("<body style='margin:0'><script>window.seek = (t) => { document.body.style.background = t < 1 ? '#000' : '#fff'; };</script>", "utf-8")
    made = clip(job, "--page", str(page), "--length", "2")
    light = [frame[: SIZE[1]].mean() for frame in frames_of(job.directory / made["file"])]
    assert len(light) == 60 + 2 * HANDLE and light[HANDLE + 25] < 30 and light[HANDLE + 35] > 200
    with pytest.raises(RoughCutError, match="--length"):
        clip(job, "--page", str(page))


@needs_chrome
def test_a_broken_page_says_why(tmp_path, job):
    page = tmp_path / "broken.html"
    page.write_text("<script>window.seek = () => { throw new Error('no such photo'); };</script>", "utf-8")
    with pytest.raises(RoughCutError, match="no such photo"):
        clip(job, "--page", str(page), "--length", "1")
    assert not list((job.directory / "photo-clips").glob("page-*.mp4"))


# ── themes ───────────────────────────────────────────────────────────────────

def theme(job, *args) -> dict:
    return photos.run_photos_command(cli.build_parser().parse_args(["photos", "theme", *args, "--job", str(job.directory)]))


def saved_gallery(job) -> dict:
    return json.loads(job.timeline_file.read_text("utf-8"))["features"]["gallery"]


def test_a_theme_is_the_users_choice_and_each_part_can_change():
    plain = themes.resolve(None)
    assert plain["theme"] == "classic" and plain["motion"] == {"preset": "travel", "pace": "normal"} and plain["background"]["kind"] == "auto"
    mixed = themes.resolve({"theme": "museum"}, {"background": {"kind": "linen"}, "motion": {"pace": "quick"}})
    assert mixed["frame"]["style"] == "gilt" and mixed["motion"] == {"preset": "calm", "pace": "quick"}
    assert mixed["background"] == {"kind": "linen", "colors": themes.COLOURS["linen"]}  # not the museum's colours
    fresh = themes.resolve({"theme": "museum", "frame": {"style": "none"}}, {"theme": "cork"})
    assert fresh["frame"]["style"] == "print" and fresh["background"]["kind"] == "cork"
    assert themes.validate({"theme": "neon", "frame": {"style": "gold"}, "motion": {"pace": "slow"}, "sparkle": 1,
                            "background": {"kind": "lava", "colors": ["red"]}, "scenes": ["carousel"]}).__len__() == 6
    assert themes.ink("#e9dcc2") == "dark" and themes.ink("#141210") == "light"


def test_the_films_theme_reaches_every_clip(job, no_drawing):
    before = clip(job, "--photos", "tall", "wide", "--scene", "table")
    said = theme(job, "--theme", "linen", "--motion", "lively")
    assert said["current"]["frame"] == {"style": "polaroid"} and saved_gallery(job) == {"theme": "linen", "motion": {"preset": "lively"}}
    after = clip(job, "--photos", "tall", "wide", "--scene", "table")
    scene = scene_of(after, job)
    assert after["file"] != before["file"] and scene["frame"] == "polaroid" and scene["motion"] == "lively" and scene["ink"] == "dark"
    assert scene["background"] == {"kind": "linen", "colors": themes.COLOURS["linen"], "src": "bg.jpg"}
    one_off = clip(job, "--photos", "tall", "wide", "--scene", "table", "--frame", "none")
    assert one_off["file"] != after["file"] and saved_gallery(job)["theme"] == "linen"
    assert clip(job, "--photos", "tall", "wide")["look"] == "stack"  # the theme's first scene, when the usual one is not in it
    # Changing one part keeps the rest; naming a theme starts again.
    theme(job, "--background", "solid", "--color", "#102030")
    assert saved_gallery(job) == {"theme": "linen", "motion": {"preset": "lively"}, "background": {"kind": "solid", "colors": ["#102030"]}}
    theme(job, "--theme", "classic")
    assert saved_gallery(job) == {"theme": "classic"}
    for args, said in ((["--color", "#000000"], "--color goes with"), (["--background", "image"], "--image")):
        with pytest.raises(RoughCutError, match=said):
            theme(job, *args)
    assert saved_gallery(job) == {"theme": "classic"}


def test_gallery_mix_rotates_saved_designs_and_backgrounds(tmp_path, job):
    paths = [tmp_path / "sea.png", tmp_path / "sand.png"]
    for path in paths:
        Image.new("RGB", (64, 36), "blue").save(path)
    theme(job, "--mix", "scrapbook", "polaroid", "postmark", "--image", *map(str, paths), "--credit", "Sea by Ada")
    saved = saved_gallery(job)
    pages = [themes.resolve(themes.for_turn(saved, i)) for i in range(4)]
    assert [page["album"]["theme"] for page in pages] == ["scrapbook", "polaroid", "postmark", "scrapbook"]
    assert [page["background"]["image"] for page in pages] == saved["background"]["images"] * 2
    assert all((job.directory / name).is_file() for name in saved["background"]["images"])
    theme(job, "--image", str(paths[0]))
    assert "images" not in saved_gallery(job)["background"]
    theme(job, "--mix", "scrapbook", "polaroid")
    theme(job, "--scene", "wall")
    assert "mix" not in saved_gallery(job) and saved_gallery(job)["scenes"] == ["wall"]


def test_your_picture_and_template_are_kept_inside_the_job(tmp_path, job):
    Image.new("RGB", (64, 36), (10, 20, 30)).save(tmp_path / "desk.png")
    (tmp_path / "mine.html").write_text("<script>window.seek = () => {};</script>", "utf-8")
    theme(job, "--image", str(tmp_path / "desk.png"), "--template", str(tmp_path / "mine.html"))
    saved = saved_gallery(job)
    assert saved["background"]["kind"] == "image"
    for path in (saved["background"]["image"], saved["template"]):
        assert path.startswith("templates/") and (job.directory / path).is_file()
    assert theme(job)["current"]["template"] == saved["template"]
    theme(job, "--scene", "wall")
    assert "template" not in saved_gallery(job)


@pytest.mark.parametrize("args,said", [
    (["--theme", "neon"], "theme must be one of"),
    (["--background", "footage", "--scene", "gallery"], "--backdrop"),
    (["--background", "image"], "--image"),
    (["--color", "#000000"], "--color goes with"),
    (["--scene", "wall", "mosaic"], "one scene"),
    (["--template", "missing.html"], "there is no template"),
])
def test_wrong_theme_requests_say_why(job, no_drawing, args, said):
    with pytest.raises(RoughCutError, match=said):
        clip(job, "--photos", "tall", "wide", *args)
    assert not no_drawing


@needs_chrome
def test_every_theme_can_be_seen_before_the_first_storyboard(job):
    job.timeline_file.unlink()
    made = theme(job, "--stills", "--photos", "tall", "turned", "wide")
    assert len(made["sheets"]) == len(themes.THEMES) == len(set(made["sheets"]))
    assert all((job.directory / sheet).is_file() for sheet in made["sheets"]) and not job.timeline_file.exists()


# ── your own template ────────────────────────────────────────────────────────

def bands(job, made: dict) -> np.ndarray:
    """The middle frame of a clip."""
    frames = frames_of(job.directory / made["file"])
    return frames[len(frames) // 2][: SIZE[1]].astype(int)


@needs_chrome
def test_a_template_draws_any_photos(tmp_path, job):
    page = tmp_path / "row.html"
    page.write_text(
        "<body style='margin:0;background:#000;display:flex;height:100vh'><script>"
        "for (const photo of window.SCENE.photos) { const i = new Image(); i.src = photo.src;"
        " i.style.cssText = 'flex:1;min-width:0;height:100%;object-fit:cover'; document.body.appendChild(i); }"
        "window.ready = Promise.all([...document.images].map((i) => i.decode())); window.seek = () => {};</script>", "utf-8")
    one = clip(job, "--photos", "tall", "wide", "--template", str(page), "--length", "2")
    two = clip(job, "--photos", "turned", "other", "--template", str(page), "--length", "2")
    assert one["file"] != two["file"] and one["look"] == "template"
    assert np.abs(bands(job, one) - bands(job, two)).mean() > 5 and bands(job, one).mean() > 30


@needs_chrome
def test_a_template_cannot_read_files(tmp_path, job):
    Image.new("RGB", (32, 32), (255, 255, 255)).save(tmp_path / "secret.png")
    secret = (tmp_path / "secret.png").as_uri()
    half = ("const half = async (src, left) => { const i = new Image(); i.src = src; try { await i.decode(); } catch { return; }"
            " i.style.cssText = `position:absolute;top:0;height:100%;width:50%;left:${left}`; document.body.appendChild(i); };")
    page = tmp_path / "peek.html"
    page.write_text(f"<body style='margin:0;background:#000'><script>{half} window.seek = () => {{}};"
                    f"window.ready = (async () => {{ await half({secret!r}, '50%');"
                    " await half(window.SCENE ? window.SCENE.photos[0].src : 'none', '0'); })();</script>", "utf-8")
    sealed = bands(job, clip(job, "--photos", "wide", "--template", str(page), "--length", "1"))
    middle = SIZE[0] // 2
    assert sealed[:, :middle].mean() > 30 and sealed[:, middle + 4:].mean() < 5  # its photo, but not the file
    open_page = bands(job, clip(job, "--page", str(page), "--length", "1"))
    assert open_page[:, middle + 4:].mean() > 200  # the file is there to be read without the seal


@needs_chrome
@pytest.mark.parametrize("move", [
    "location.href = 'about:blank#gone'",
    "location.assign('elsewhere.html')",
    "document.body.appendChild(Object.assign(document.createElement('meta'), {httpEquiv: 'refresh', content: '0;url=other.html'}))",
])
def test_a_template_cannot_leave_its_page(tmp_path, job, move):
    page = tmp_path / "leave.html"
    page.write_text(f"<body><script>window.seek = () => {{ {move}; }};</script>", "utf-8")
    with pytest.raises(RoughCutError, match="tried to leave"):
        clip(job, "--photos", "wide", "--template", str(page), "--length", "1")
    assert not list((job.directory / "photo-clips").glob("template-*.mp4"))


@needs_chrome
def test_a_capture_can_keep_its_background_clear(tmp_path):
    page = tmp_path / "clear.html"
    page.write_text("<body style='margin:0'><div style='width:32px;height:64px;background:rgba(255,0,0,.5)'></div>"
                    "<script>window.seek = () => {};</script>", "utf-8")
    process = photoclip._capture(page, (64, 64), [0], 1, tmp_path, alpha=True)
    with process.stdout as stream:
        picture = Image.open(io.BytesIO(next(photoclip._pngs(stream)))).convert("RGBA")
        stream.read()
    photoclip._finish(process, tmp_path)
    assert picture.getpixel((48, 32))[3] == 0 and picture.getpixel((8, 32))[0] == 255 and 120 < picture.getpixel((8, 32))[3] < 136


@needs_chrome
@pytest.mark.skipif(not os.environ.get("TROVE_NETWORK_TESTS"), reason="opens a loopback listener; set TROVE_NETWORK_TESTS=1")
def test_a_template_cannot_reach_the_network(tmp_path, job):
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(5)
        url = f"http://127.0.0.1:{server.getsockname()[1]}/"
        # Without the seal and its flags the browser does reach the listener.
        control = subprocess.Popen([photoclip.find_chrome(), "--headless=new", f"--user-data-dir={tmp_path / 'profile'}", "--dump-dom", url],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            server.accept()[0].close()
        finally:
            control.kill()
            control.wait()
        page = tmp_path / "call.html"
        page.write_text(f"<body><script>window.seek = () => {{}}; window.ready = (async () => {{ const i = new Image(); i.src = {url!r};"
                        f" document.body.appendChild(i); await fetch({url!r}).catch(() => {{}});"
                        f" try {{ new WebSocket({url.replace('http', 'ws')!r}); }} catch {{}}"
                        " await new Promise((done) => setTimeout(done, 1000)); })();</script>", "utf-8")
        for flag in ("--template", "--page"):
            clip(job, "--photos", "wide", flag, str(page), "--length", "1")
        server.settimeout(0.5)
        with pytest.raises(TimeoutError):
            server.accept()
