"""Labels: animated titles that follow the film's setting and the footage under them."""
from __future__ import annotations

import json
import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from test_photoclip import needs_chrome
from test_preview import SIZE, frames_of, project, shot
from test_preview import footage as footage  # expose the shared fixture to pytest
from test_preview import run as preview_of
from test_storyboard import _video, item, row, run, swap, timeline

from roughcut import captures, cli, labelfilm, labels, photoclip, picture, preview, storyboard, titles
from roughcut.common import Job, RoughCutError, write_json
from roughcut.timeline import load_media, validate_timeline

RATE = Fraction(30)
DESIGN = (1920, 1080)
SMALL = (640, 360)


def flat(colour, size=(320, 180)) -> Image.Image:
    return Image.new("RGB", size, colour)


def busy(where: str, colour=(60, 90, 60), size=(320, 180)) -> Image.Image:
    """Noise in the lower or upper half, one colour in the other."""
    noise = np.random.default_rng(5).integers(0, 256, (18, 32, 3), np.uint8)
    values = np.asarray(Image.fromarray(noise).resize(size, Image.Resampling.NEAREST)).copy()
    half = size[1] // 2
    values[slice(0, half) if where == "bottom" else slice(half, None)] = colour
    return Image.fromarray(values)


SHOTS = {"m001": flat((40, 90, 190)), "m002": flat((246, 247, 249)), "m003": busy("bottom"), "m004": busy("top", (50, 20, 60))}


@pytest.fixture
def job(tmp_path, monkeypatch):
    """Four shots whose pictures are known, and a count of how often one was read."""
    job = Job(tmp_path / "trip-roughcut")
    job.directory.mkdir()
    write_json(job.job_file, {"schema": 1, "media_root": str(tmp_path)})
    write_json(job.media_file, {"schema": 1, "files": [_video(name, f"{name}.mp4", rate="30/1") for name in SHOTS]})
    job.read = []

    def still(job_, job_doc, entry, when):
        job.read.append((entry["id"], when))
        return SHOTS[entry["id"]]

    monkeypatch.setattr(captures, "still", still)
    return job


def clip(media, **extra):
    return {"media": media, "in": "1", "length": "4", "what": media, **extra}


def title(text, over=True, **extra):
    return {"type": "title", "text": text, "length": "3", **({"over": True, "offset": "0.5"} if over else {}), **extra}


def build(job, *items, **extra) -> dict:
    path = job.directory / "draft.json"
    path.write_text(json.dumps({"assumptions": ["test"], "scenes": [{"title": "One", "items": list(items)}], **extra}))
    return run(job, "build", "--from", str(path))


def command(job, *argv) -> dict:
    args = cli.build_parser().parse_args([*argv, "--job", str(job.directory)])
    return labelfilm.run_labels_command(args) if argv[0] == "labels" else storyboard.run_shot_command(args)


def dressed(job, item_id) -> dict:
    return next(i for t in labels.dress(timeline(job))["tracks"] for i in t["items"] if i["id"] == item_id)


def label(style="ribbon", text="Old harbour // Porto", frames=90, card=False, **look) -> dict:
    return {"id": "t1", "type": "title", "text": text, "at": 0, "frames": frames, "style": style, "look": {
        "motion": labels.USUAL_MOTION[style], "accent": "#2f5fd0", "position": labels.PLACES[style][0][0], "card": card, "plate": False, "light": True, "raised": False, **look}}


def drawn(job, item, size=SMALL) -> list[np.ndarray]:
    return [np.asarray(Image.open(path).convert("RGBA")) for path in labelfilm.pictures(job, item, size, DESIGN, RATE, None)]


def box_of(alpha: np.ndarray) -> tuple[int, int, int, int]:
    rows, columns = np.nonzero(alpha.any(axis=1))[0], np.nonzero(alpha.any(axis=0))[0]
    return columns[0], rows[0], columns[-1] + 1, rows[-1] + 1


# ── which look a title gets ──────────────────────────────────────────────────

def test_a_new_film_gets_labels_and_an_older_one_keeps_its_plain_titles(job):
    build(job, clip("m001"), title("Harbour"), title("The end", over=False))
    assert timeline(job)["features"]["labels"] == {"style": "ribbon"}
    assert dressed(job, "t001")["style"] == "ribbon" and dressed(job, "t002")["style"] == "chapter"  # a card of its own
    old = timeline(job)
    del old["features"]["labels"]
    for track in old["tracks"]:
        for one in track["items"]:
            one.pop("sampled", None)
    write_json(job.timeline_file, old)
    assert {i["style"] for t in labels.dress(old)["tracks"] for i in t["items"] if i["type"] == "title"} == {"plain"}
    build(job, clip("m001"), title("Harbour"))  # building again does not restyle it either
    assert "labels" not in timeline(job)["features"] and "sampled" not in job.timeline_file.read_text()


def test_place_colour_and_ground_follow_the_shot(job):
    build(job, clip("m001"), title("Blue"), clip("m002"), title("White", style="lower-third"), clip("m003"), title("Low", style="ticket"), clip("m004"), title("High", style="stamp"))
    looks = [dressed(job, f"t{n:03d}")["look"] for n in range(1, 5)]
    red, green, blue = labels.rgb(looks[0]["accent"])
    assert blue > red and blue > green
    assert looks[1]["accent"] == labels.ACCENT and not looks[1]["light"] and not looks[1]["plate"]  # grey footage has no colour; dark words suit it
    assert looks[2]["position"].startswith("top") and looks[3]["position"].startswith("bottom")


def test_what_the_user_asks_for_wins_over_the_footage(job):
    build(job, clip("m003"), title("One", position="bottom-right", accent="#C42C1E", motion="fade"), title("Two", offset="3.5", length="0.5"),
          labels={"style": "ticket", "accent": "#112233", "position": "top-right"})
    one, two = dressed(job, "t001")["look"], dressed(job, "t002")["look"]
    assert (one["position"], one["accent"], one["motion"]) == ("bottom-right", "#c42c1e", "fade")
    assert (two["position"], two["accent"], two["motion"]) == ("top-right", "#112233", "slide")


def test_footage_is_measured_once_and_again_only_when_it_changed(job):
    build(job, clip("m001"), title("Harbour"), clip("m002"))
    assert [when for media, when in job.read if media == "m001"][:3] == [1.8, 3.0, 4.2]  # near its start, in the middle, near its end
    kept = item(job, "t001")["sampled"]
    job.read.clear()
    command(job, "shot", "t001", "--accent", "#c42c1e")
    assert 3.0 not in [when for _, when in job.read] and item(job, "t001")["sampled"] == kept
    command(job, "shot", "t001", "--style", "stamp")
    assert item(job, "t001")["sampled"]["for"][0] == "stamp" and {when for _, when in job.read} >= {1.8, 3.0, 4.2}


def test_a_label_over_unreadable_footage_brings_its_own_ground(job, monkeypatch):
    def broken(*_):
        raise RoughCutError("the file is not there")

    monkeypatch.setattr(captures, "still", broken)
    build(job, clip("m001"), title("Harbour", style="lower-third"))
    assert "sampled" not in item(job, "t001") and dressed(job, "t001")["look"]["plate"]


def test_words_can_be_read_in_every_colour():
    rng = np.random.default_rng(1)
    for accent in ["#ffffff", "#000000", "#ffff00", "#808080", "#0000ff", *("#%02x%02x%02x" % tuple(rng.integers(0, 256, 3)) for _ in range(60))]:
        for light in (True, False):
            look = {"accent": accent, "light": light, "plate": False}
            for style in ("ribbon", "ticket"):
                found = labels.colours(style, look)
                assert labels.contrast(found["ink"], found["fill"]) >= 3 and labels.contrast(found["ink2"], found["fill2"]) >= 4.5
            stamp = labels.colours("stamp", look)
            assert labels.contrast(stamp["fill"], stamp["fill2"]) >= 4.5, accent


def test_footage_with_light_and_dark_under_the_words_needs_a_ground():
    values = np.zeros((180, 320, 3), np.uint8)
    values[:, ::40] = values[:, 1::40] = 255
    values[:, ::3] = 255
    assert labels.measure([Image.fromarray(values)], "lower-third")["plate"]
    assert not labels.measure([flat((20, 20, 24))], "lower-third")["plate"]


# ── the storyboard and the commands ──────────────────────────────────────────

def test_the_style_column_reads_and_writes_the_look(job):
    build(job, clip("m001"), title("Harbour"), clip("m002"))
    assert storyboard.STYLE in job.storyboard_file.read_text() and not run(job, "check").get("requests")
    line = row(job, "t001")
    swap(job, line, line.rstrip()[:-1].rstrip() + " stamp top-left #2a9d8f |")
    assert run(job, "apply")["ok"]
    found = item(job, "t001")
    assert (found["style"], found["position"], found["accent"]) == ("stamp", "top-left", "#2a9d8f")
    swap(job, "stamp top-left #2a9d8f", "")
    run(job, "apply")
    assert not any(key in item(job, "t001") for key in labels.KEYS)


def test_a_storyboard_from_before_the_style_column_still_reads(job):
    build(job, clip("m001"), title("Harbour", style="stamp"), clip("m002"))
    lines = []
    for line in job.storyboard_file.read_text().splitlines():
        if line.startswith("|"):
            line = line.rstrip()[:-1].rpartition("|")[0] + "|"
        lines.append(line)
    text = "\n".join(lines) + "\n"
    assert f"| {storyboard.STYLE} |" not in text
    job.storyboard_file.write_text(text)
    assert not run(job, "check").get("requests")
    swap(job, ": Harbour |", ": New port |")
    run(job, "apply")
    assert item(job, "t001")["text"] == "New port" and item(job, "t001")["style"] == "stamp"


@pytest.mark.parametrize("words", ["neon", "stamp ticket", "#12", "label fade"])
def test_a_wrong_style_is_refused_in_words(job, words):
    build(job, clip("m001"), title("Harbour"), clip("m002"))
    before, line = timeline(job), row(job, "t001")
    swap(job, line, line.rstrip()[:-1].rstrip() + f" {words} |")
    try:
        problems = run(job, "apply")
        assert not problems["ok"]
    except RoughCutError:
        pass
    assert timeline(job)["tracks"] == before["tracks"]


def test_the_film_and_one_title_change_apart(job):
    build(job, clip("m001"), title("Harbour"), clip("m002"), title("Snow"))
    command(job, "shot", "t002", "--style", "ticket", "--position", "top-right")
    said = command(job, "labels", "--style", "lower-third", "--accent", "#2a9d8f")
    assert "t002" in said["notes"][0] and "t001" not in said["notes"][0]
    assert dressed(job, "t001")["style"] == "lower-third" and dressed(job, "t001")["look"]["accent"] == "#2a9d8f"
    assert dressed(job, "t002")["style"] == "ticket"
    command(job, "shot", "t002", "--style", "film")
    assert dressed(job, "t002")["style"] == "lower-third" and "position" not in item(job, "t002")
    assert command(job, "labels")["current"] == {"style": "lower-third", "accent": "#2a9d8f"}
    with pytest.raises(RoughCutError):
        command(job, "shot", "m001-not-there", "--style", "ticket")
    with pytest.raises(RoughCutError, match="only a title"):
        command(job, "shot", "s001", "--style", "ticket")
    with pytest.raises(RoughCutError, match="motion"):
        command(job, "labels", "--style", "poster", "--motion", "fade")


def test_wrong_settings_in_the_files_are_named(job):
    build(job, clip("m001"), title("Harbour"))
    doc, media = timeline(job), load_media(job.media_file)
    for change, words in ((lambda d: d["features"].update(labels={"style": "neon"}), "features.labels"),
                          (lambda d: d["features"].update(labels={"style": "ribbon", "accent": "red"}), "accent"),
                          (lambda d: d["tracks"][-1]["items"][0].update(position="middle"), "position")):
        wrong = json.loads(json.dumps(doc))
        change(wrong)
        with pytest.raises(RoughCutError, match=words):
            validate_timeline(wrong, media=media)


# ── the drawn pictures ───────────────────────────────────────────────────────

def test_frames_map_to_entrance_rest_and_exit():
    one = label(frames=90)
    enter, leave = labelfilm.spans(90, RATE)
    numbers = [labelfilm.picture_number(one, frame, RATE) for frame in range(-1, 91)]
    assert numbers[0] is None and numbers[-1] is None
    assert numbers[1:enter + 1] == list(range(enter)) and set(numbers[enter + 1:91 - leave]) == {enter}
    assert numbers[91 - leave:91] == list(range(enter + 1, enter + 1 + leave))
    for frames in range(1, 40):  # a very short one still maps to pictures that exist
        short = label(frames=frames)
        count = labelfilm.scene_of(short, DESIGN, RATE, None)["pictures"]
        assert max(labelfilm.picture_number(short, frame, RATE) for frame in range(frames)) < count


@pytest.fixture(params=["browser", "simple"])
def way(request, monkeypatch):
    if request.param == "simple":
        monkeypatch.setattr(photoclip, "can_draw", lambda: False)
    elif not photoclip.can_draw():
        pytest.skip("Node.js or Chrome is missing")
    return request.param


@pytest.mark.parametrize("style", labels.STYLES)
def test_a_label_moves_in_rests_and_leaves_and_is_clear_around(tmp_path, way, style):
    job = Job(tmp_path)
    one = label(style)
    shown = drawn(job, one)
    enter, leave = labelfilm.spans(one["frames"], RATE)
    assert len(shown) == enter + 1 + leave and all(p.shape == (SMALL[1], SMALL[0], 4) for p in shown)
    rest = shown[enter][..., 3]
    left, top, right, bottom = box_of(rest > 100)
    assert rest[(rest > 0)].max() > 200 and (rest == 0).mean() > 0.6  # clear outside the label
    assert not np.array_equal(shown[0], shown[enter // 2]) and not np.array_equal(shown[enter // 2], shown[enter])
    amount = [float(p[..., 3].sum()) for p in shown]
    assert amount[0] < 0.7 * amount[enter] and amount[-1] < 0.3 * amount[enter]
    assert all(b <= a * 1.01 for a, b in zip(amount[enter:], amount[enter + 1:]))  # it leaves without a flash
    # Only the band of a ribbon and the turned paper of a stamp may come nearer than 5% to an edge.
    edge_x, edge_y = SMALL[0] * labels.MARGIN - 2, SMALL[1] * labels.MARGIN - 2
    if style not in ("ribbon", "stamp") or way == "simple":
        assert left >= edge_x and top >= edge_y and right <= SMALL[0] - edge_x and bottom <= SMALL[1] - edge_y


@pytest.mark.parametrize("style", labels.STYLES)
@pytest.mark.parametrize("size, design", [(SMALL, DESIGN), ((360, 640), (1080, 1920))])
def test_long_words_stay_in_the_picture(tmp_path, way, style, size, design):
    one = label(style, text="A very long name of a harbour nobody can say in one breath // and all that is said about it", frames=6)
    rest = np.asarray(Image.open(labelfilm.pictures(Job(tmp_path), one, size, design, RATE, None)[2]).convert("RGBA"))
    solid = rest[..., 3] > 100
    left, top, right, bottom = box_of(solid)
    assert top > 0 and bottom < size[1] and right < size[0]
    assert solid.mean() < 0.5


def test_markup_in_a_title_is_shown_as_words(tmp_path, way):
    job = Job(tmp_path)
    hostile, plain = (drawn(job, label("chapter", text=text, frames=6))[2] for text in ("<b>Day</b><script>document.body.innerHTML=''</script>", "Day"))
    assert box_of(hostile[..., 3] > 100)[2] - box_of(hostile[..., 3] > 100)[0] > 1.5 * (box_of(plain[..., 3] > 100)[2] - box_of(plain[..., 3] > 100)[0])


def test_a_label_makes_room_for_subtitles(tmp_path, way):
    low, raised = (box_of(drawn(Job(tmp_path), label("ticket", frames=6, raised=up))[2][..., 3] > 100)[3] for up in (False, True))
    assert raised < low - 30


def test_a_simple_glow_is_white_and_not_grey():
    scene = labelfilm.scene_of(label("lower-third", light=False), DESIGN, RATE, None)
    values = np.asarray(labelfilm.draw_simple(scene, SMALL))
    faint = values[(values[..., 3] > 10) & (values[..., 3] < 120)]
    assert len(faint) and np.median(faint[:, :3]) > 230


def test_a_missing_browser_is_said_once_for_each_title(monkeypatch):
    monkeypatch.setattr(photoclip, "can_draw", lambda: False)
    (note,) = labelfilm.label_notes([label(), label()])
    assert note.startswith("t1: drawn as simpler labels")
    assert labelfilm.label_notes([{"id": "t2", "style": "plain"}]) == []


def test_pictures_are_drawn_once_and_again_for_any_change(tmp_path, monkeypatch):
    monkeypatch.setattr(photoclip, "can_draw", lambda: False)
    job, calls, real = Job(tmp_path), [], labelfilm._pillow
    monkeypatch.setattr(labelfilm, "_pillow", lambda *a: calls.append(1) or real(*a))
    drawn(job, label())
    drawn(job, label())
    drawn(job, label(frames=200))  # only its rest is longer
    assert len(calls) == 1
    for other in (label(text="Else"), label(accent="#c42c1e"), label(position="top-right"), label(motion="fade"), label("stamp")):
        drawn(job, other)
    assert len(calls) == 6
    monkeypatch.setattr(labelfilm, "RENDERER", labelfilm.RENDERER + 1)
    drawn(job, label())
    assert len(calls) == 7


# ── in the film ──────────────────────────────────────────────────────────────

def test_the_ground_of_a_card_is_dark_soft_and_from_the_shot_beside_it():
    space = picture.SDR
    checks = Image.fromarray(np.uint8(np.indices((180, 320)).sum(axis=0) // 8 % 2 * 255)).convert("RGB")
    size = SIZE
    luma = size[0] * size[1]
    for under in (checks, flat((255, 255, 255)), flat((230, 60, 40))):
        ground = labelfilm.card_ground(picture.rgb_to_yuv(under.resize(size), space), size, space)
        values = ground[:luma].reshape(size[1], size[0]).astype(int)
        assert values.max() < 16 + 0.42 * 219 and np.abs(np.diff(values, axis=1)).max() <= 4
    red = labelfilm.card_ground(picture.rgb_to_yuv(flat((230, 60, 40), size), space), size, space)
    assert np.median(red[luma + luma // 4:]) > 136  # still its colour
    assert np.array_equal(red, labelfilm.card_ground(picture.rgb_to_yuv(flat((230, 60, 40), size), space), size, space))


def with_labels(tmp_path, footage, **style):
    main = [shot("s1", "a", 0, 0, 60), {"id": "t9", "type": "title", "text": "Day two", "at": 60, "frames": 30}, shot("s2", "a", 90, 90, 30)]
    over = [{"id": "t1", "type": "title", "text": "Harbour", "at": 10, "frames": 40, "style": "ticket", "position": "top-left", "accent": "#c42c1e"}]
    return project(tmp_path, footage, main, over, features={"labels": {"style": "ribbon", **style}})


def test_a_preview_shows_the_label_only_while_it_lasts(tmp_path, footage, way):
    job, _ = with_labels(tmp_path, footage)
    result = preview_of(job)
    frames = frames_of(job.directory / "preview.mp4").astype(int)
    corner = [float(np.abs(f[10:60, 16:150] - np.median(f[100:])).mean()) for f in frames]
    assert result["frames"] == 120 and max(corner[:10] + corner[50:60]) < 2 and min(corner[25:40]) > 8
    card = frames[75]
    assert card.max() > 200 and np.median(card) < 110  # white words on a dark ground
    assert any("simpler labels" in note for note in result["notes"]) == (way == "simple")


def test_a_changed_label_or_shot_beside_a_card_is_rendered_again(tmp_path, footage, monkeypatch):
    monkeypatch.setattr(photoclip, "can_draw", lambda: False)
    job, doc = with_labels(tmp_path, footage)
    cards, over = picture.Segment(60, 30, "t9"), picture.Segment(10, 40, "s1", texts=("t1",))

    def keys(change=None):
        other = json.loads(json.dumps(doc))
        if change:
            change({i["id"]: i for t in other["tracks"] for i in t["items"]}, other)
        made = preview.film_canvas(job, other, load_media(job.media_file), SIZE)[0]
        return picture._key(made, cards), picture._key(made, over)

    card, label_ = keys()
    assert keys() == (card, label_)
    changed = keys(lambda items, _: items["t1"].update(accent="#2a9d8f"))
    assert changed[0] == card and changed[1] != label_
    changed = keys(lambda items, _: items["s2"].update({"in": "1/1"}))
    assert changed[0] != card and changed[1] == label_
    changed = keys(lambda _, t: t["features"]["labels"].update(motion="fade"))
    assert changed[0] != card and changed[1] != label_


def test_an_editor_gets_the_label_as_a_clear_clip(tmp_path, footage, way):
    job, doc = with_labels(tmp_path, footage)
    made = titles.bake_titles(job, doc, load_media(job.media_file))
    assert made["t1"]["alpha"] and made["t1"]["frames"] == 40 and not made["t9"]["alpha"]
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", made["t1"]["path"], "-f", "rawvideo", "-pix_fmt", "rgba", "pipe:1"], capture_output=True, check=True).stdout
    shown = np.frombuffer(raw, np.uint8).reshape(-1, SIZE[1], SIZE[0], 4)
    assert len(shown) == 40 and shown[20, 100:, 200:, 3].max() <= 1 and shown[20, 10:40, 20:80, 3].max() > 250
    assert shown[0, ..., 3].sum() < 0.7 * shown[20, ..., 3].sum() and shown[-1, ..., 3].sum() < 0.3 * shown[20, ..., 3].sum()
    again = titles.bake_titles(job, doc, load_media(job.media_file))
    assert again == made
    doc["tracks"][1]["items"][0]["accent"] = "#2a9d8f"
    assert titles.bake_titles(job, doc, load_media(job.media_file))["t1"]["path"] != made["t1"]["path"]


def test_the_sheet_shows_every_style_over_the_films_own_pictures(job, monkeypatch):
    monkeypatch.setattr(photoclip, "can_draw", lambda: False)
    build(job, clip("m001"), title("Harbour"), clip("m002"), title("The end", over=False))
    before = job.timeline_file.read_text()
    result = command(job, "labels", "--stills")
    with Image.open(job.directory / result["sheets"][0]) as sheet:
        everything = sheet.height
    assert everything == (len(labels.STYLES) + 1) * 300 and job.timeline_file.read_text() == before
    command(job, "labels", "--stills", "--style", "stamp", "--text", "Somewhere else")
    with Image.open(job.directory / result["sheets"][0]) as sheet:
        assert sheet.height == 2 * 300
    with pytest.raises(RoughCutError):
        command(job, "labels", "--stills", "--style", "big")


@needs_chrome
def test_nothing_in_the_page_can_reach_out():
    page = Path(labelfilm.PAGE).read_text("utf-8")
    assert "default-src 'none'" in page and "innerHTML" not in page and "http" not in page.replace("http-equiv", "")
