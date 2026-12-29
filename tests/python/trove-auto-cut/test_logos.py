"""Official logos as map pins: where they come from, what is refused, and what the map and the credits say."""
from __future__ import annotations

import io
import json
import urllib.parse
from email.message import Message
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw
from test_maps import MARKET_LAT, MARKET_LNG, _map_problems, _renderer_ready, _synthetic_map_clip, run, unit_job

from roughcut import broll, decode, logos, maps, photoclip
from roughcut.common import Job, RoughCutError, read_json, write_json
from roughcut.ledger import write_export_credits

NEEDS_CHROME = pytest.mark.skipif(not photoclip.can_draw(), reason="Chrome or Node.js is not installed")
RED = (200, 20, 40, 255)


def png(picture: Image.Image) -> bytes:
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


def mark(color=RED, size=(300, 200), ground=(0, 0, 0, 0)) -> Image.Image:
    picture = Image.new("RGBA", size, ground)
    ImageDraw.Draw(picture).ellipse((20, 20, size[0] - 20, size[1] - 20), fill=color)
    return picture


def named_job(tmp_path: Path) -> Job:
    """Two venues the user named and allowed on the map; the third is an area and the fourth is hidden."""
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    for place_id, name, visibility in (("p001", "Quay Museum", "exact"), ("p002", "Old Market Hall", "exact"),
                                       ("p003", "Halt House", "area"), ("p004", "Our Flat", "hidden")):
        run(job, "pins", "set", place_id, "--name", name, "--visibility", visibility)
    return job


def file_of(tmp_path: Path, name: str, data: bytes) -> str:
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


class Web:
    """A stand-in for the network that remembers every request."""

    def __init__(self, answers: dict[str, object]):
        self.answers, self.asked = answers, []

    def __call__(self, request, hosts, timeout=30.0):
        url = request.full_url
        self.asked.append((url, dict(request.header_items()), hosts))
        answer = next((value for part, value in self.answers.items() if part in urllib.parse.unquote_plus(url)), None)
        assert answer is not None, f"unexpected request {url}"
        reply = io.BytesIO(answer if isinstance(answer, bytes) else json.dumps(answer).encode())
        reply.headers = Message()
        return reply


def commons(name: str, *, licence="Public domain", restrictions="trademarked", mime="image/svg+xml", index=1) -> dict:
    path = name.replace(" ", "_")
    return {
        "title": f"File:{name}", "index": index, "imageinfo": [{
            "mime": mime, "url": f"https://upload.wikimedia.org/x/{path}", "descriptionurl": f"https://commons.wikimedia.org/wiki/File:{path}",
            "thumburl": f"https://thumb.wikimedia.org/x/1280px-{path}.png",
            "extmetadata": {"LicenseShortName": {"value": licence}, "Artist": {"value": "<b>Some</b> Studio"},
                            "Restrictions": {"value": restrictions}},
        }],
    }


@pytest.fixture
def web(monkeypatch, tmp_path):
    monkeypatch.setenv("TROVE_ROUGHCUT_CACHE", str(tmp_path / "cache"))

    def use(answers):
        fake = Web(answers)
        monkeypatch.setattr(broll, "_open", fake)
        return fake

    return use


# ── the picture ──────────────────────────────────────────────────────────────

def test_a_logo_needs_a_background_that_is_really_transparent():
    with pytest.raises(RoughCutError, match="no transparent background"):
        logos.read_picture(png(mark(ground=(255, 255, 255, 255))))
    with pytest.raises(RoughCutError, match="no transparent background"):
        logos.read_picture(png(mark().convert("RGB")))
    # A filled box inside a transparent border is still a box.
    framed = Image.new("RGBA", (400, 300), (0, 0, 0, 0))
    framed.paste((255, 255, 255, 255), (50, 50, 350, 250))
    with pytest.raises(RoughCutError, match="no transparent background"):
        logos.read_picture(png(framed))
    with pytest.raises(RoughCutError, match="shows nothing"):
        logos.read_picture(png(Image.new("RGBA", (300, 300), (0, 0, 0, 0))))
    with pytest.raises(RoughCutError, match="at least"):
        logos.read_picture(png(mark(size=(60, 60))))
    for other in (b"\xff\xd8\xff\xe0 a photo", b"<!doctype html><html><body><svg></svg></body></html>", b""):
        with pytest.raises(RoughCutError, match="neither"):
            logos.read_picture(other)
    assert logos.read_picture(png(mark())).size == (261, 161)  # cut to its edges


def test_a_pale_logo_gets_a_dark_plate():
    assert logos.ground_for(mark(RED)) == "light"
    assert logos.ground_for(mark((20, 20, 20, 255))) == "light"
    assert logos.ground_for(mark((255, 255, 255, 255))) == "dark"


@NEEDS_CHROME
def test_an_svg_is_only_a_picture_and_its_script_does_not_run():
    drawing = b"""<?xml version="1.0"?><!-- a drawing --><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100" onload="document.getElementById('m').setAttribute('fill','#00ff00')">
      <circle id="m" cx="100" cy="50" r="48" fill="#c81428"/>
      <script>document.getElementById('m').setAttribute('fill','#00ff00'); fetch('https://example.com/')</script></svg>"""
    picture = logos.read_picture(drawing)
    assert picture.getpixel((picture.width // 2, picture.height // 2)) == (200, 20, 40, 255)
    assert picture.getpixel((2, 2))[3] == 0 and abs(picture.width - picture.height) <= 2
    for link in (b'href="https://example.com/track.png"', b"xlink:href='file:///etc/hosts'", b'width="9" href = "logo.png"'):
        with pytest.raises(RoughCutError, match="not inside the file"):
            logos.read_picture(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><image ' + link + b"/></svg>")
    with pytest.raises(RoughCutError, match="no transparent background"):
        logos.read_picture(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 90 60"><rect width="90" height="60" fill="#123"/></svg>')


# ── which place ──────────────────────────────────────────────────────────────

def test_only_a_named_venue_at_its_exact_position_gets_a_logo(tmp_path, web):
    fake = web({})
    job = unit_job(tmp_path)
    given = file_of(tmp_path, "logo.png", png(mark()))
    with pytest.raises(RoughCutError, match="no name from the user"):
        run(job, "logo", "use", "p001", "--file", given)
    run(job, "pins", "set", "p001", "--name", "Quay Museum")
    with pytest.raises(RoughCutError, match="ask first"):
        run(job, "logo", "find", "p001")
    for visibility in ("area", "hidden"):
        run(job, "pins", "set", "p001", "--visibility", visibility)
        for command in (("find", "p001"), ("use", "p001", "--file", given)):
            with pytest.raises(RoughCutError, match="gets no logo") as refused:
                run(job, "logo", *command)
            assert "Quay" not in str(refused.value)
    assert fake.asked == []


# ── looking for one ──────────────────────────────────────────────────────────

WIKIDATA_ENTRY = {"entities": {"Q42": {"claims": {
    "P154": [
        {"rank": "deprecated", "mainsnak": {"datavalue": {"value": "Wrong.svg"}}},
        {"rank": "normal", "mainsnak": {"datavalue": {"value": "Old.svg"}}, "qualifiers": {"P582": [{}]}},
        {"rank": "normal", "mainsnak": {"datavalue": {"value": "Quay logo.svg"}}},
    ],
    "P856": [{"rank": "normal", "mainsnak": {"datavalue": {"value": "https://quay.example.org/"}}}],
}}}}


def test_a_logo_from_wikimedia_is_picked_shown_and_approved(tmp_path, web):
    job = named_job(tmp_path)
    fake = web({
        "wbsearchentities": {"search": [{"id": "Q42", "label": "Quay Museum", "description": "museum \u202e in a port"}, {"id": "x"}]},
        "wbgetentities": WIKIDATA_ENTRY,
        "titles=File:Quay logo.svg": {"query": {"pages": {"7": commons("Quay logo.svg")}}},
        "thumb.wikimedia.org": png(mark()),
    })
    found = run(job, "logo", "find", "p001")
    assert found["sent"] == "Quay Museum" and [e["entity"] for e in found["entries"]] == ["Q42"]
    assert "\u202e" not in found["entries"][0]["what"]
    shown = run(job, "logo", "find", "p001", "--entity", "Q42")
    assert shown["official_sites"] == ["https://quay.example.org/"]
    (offer,) = shown["found"]
    assert offer["trademarked"] and offer["licence"] == "Public domain" and (job.directory / offer["look_at"]).is_file()
    # Nothing is on the pin before the yes, and the yes counts for this place only.
    assert "logo" not in read_json(job.places_file)["places"][0]
    for place_id, code, why in (("p002", offer["approve"], "was shown for pin p001"), ("p001", "0123456789", "not from 'logo find'")):
        with pytest.raises(RoughCutError, match=why):
            run(job, "logo", "use", place_id, "--approve", code)
    used = run(job, "logo", "use", "p001", "--approve", offer["approve"])
    assert used["credit"] == ('Logo of Quay Museum: "Quay logo.svg" by Some Studio, Public domain, via Wikimedia Commons. '
                              "Trademark of its owner.")
    # Only the name went out, with the tool's public page as contact and to Wikimedia alone.
    for url, headers, hosts in fake.asked:
        assert headers["User-agent"] == "trove-auto-cut (+https://github.com/bravew/trove)"
        assert urllib.parse.urlsplit(url).hostname.endswith((".wikimedia.org", ".wikidata.org"))
        assert "38.7" not in url and "Wrong" not in url and "Old" not in url and "@" not in url


@pytest.mark.parametrize("changed", ["venue", "picture", "badge", "licence"])
def test_approval_only_applies_to_the_offer_the_user_saw(tmp_path, web, changed):
    job = named_job(tmp_path)
    web({"quay.example.org": png(mark())})
    (offer,) = run(job, "logo", "find", "p001", "--url", "https://quay.example.org/logo.png", "--site-approved")["found"]
    code = offer["approve"]
    badge = job.directory / offer["look_at"]
    if changed == "venue":
        run(job, "pins", "set", "p001", "--name", "Another museum")
    elif changed == "licence":
        path = badge.parent / "found.json"
        records = read_json(path)
        records[code]["licence"]["name"] = "CC0"
        write_json(path, records)
    else:
        target = badge if changed == "badge" else badge.parent / f"{code}.png"
        target.write_bytes(png(mark((0, 0, 255, 255))))
    before = job.places_file.read_bytes()
    with pytest.raises(RoughCutError, match="changed"):
        run(job, "logo", "use", "p001", "--approve", code)
    assert job.places_file.read_bytes() == before


def test_a_free_icon_is_never_called_the_logo(tmp_path, web):
    job = named_job(tmp_path)
    web({
        "museum icon filemime:svg": {"query": {"pages": {
            "1": commons("Museum.svg", licence="CC0", restrictions="", index=1),
            "2": commons("Brand.svg", licence="CC BY 4.0", index=2),  # somebody's trademark is no neutral icon
            "3": commons("Unclear.svg", licence="", restrictions="", index=3),
        }}},
        "Museum.svg": png(mark()),
    })
    (offer,) = run(job, "logo", "find", "p001", "--icon", "museum")["found"]
    assert "not an official logo" in offer["kind"] and offer["title"] == "Museum.svg"
    used = run(job, "logo", "use", "p001", "--approve", offer["approve"])
    assert used["kind"] == "icon" and used["credit"].startswith("Icon for Quay Museum") and "Logo" not in used["credit"]


def test_another_site_is_asked_about_first_and_wikipedia_files_are_refused(tmp_path, web):
    job = named_job(tmp_path)
    fake = web({"quay.example.org": png(mark())})
    link = "https://quay.example.org/press/logo.png"
    with pytest.raises(RoughCutError, match="ask the user whether the logo may be fetched from quay.example.org"):
        run(job, "logo", "find", "p001", "--url", link)
    for bad in ("https://upload.wikimedia.org/wikipedia/en/1/1a/Quay.png", "https://en.wikipedia.org/wiki/File:Quay.png",
                "https://127.0.0.1/logo.png", "https://printer.local/logo.png", "http://quay.example.org/logo.png", "https://localhost/a.png"):
        with pytest.raises(RoughCutError):
            run(job, "logo", "find", "p001", "--url", bad, "--site-approved")
    assert fake.asked == []
    (offer,) = run(job, "logo", "find", "p001", "--url", link, "--site-approved")["found"]
    assert fake.asked[0][2] == ("quay.example.org",) and "github" not in fake.asked[0][1]["User-agent"]
    used = run(job, "logo", "use", "p001", "--approve", offer["approve"])
    assert "no licence was stated" in used["credit"]


def test_private_words_are_not_searched_and_a_busy_service_is_named(tmp_path, web):
    job = named_job(tmp_path)
    fake = web({"wikidata": {"error": {"code": "busy"}}, "commons": {"error": {"code": "cirrussearch-too-busy-error"}}})
    for words in ("38.7123, -9.1456", "IMG_2041.jpg", "me@example.com"):
        with pytest.raises(RoughCutError, match="Nothing was sent"):
            run(job, "logo", "find", "p001", "--venue", words)
    assert fake.asked == []
    with pytest.raises(RoughCutError, match="Wikidata did not answer"):
        run(job, "logo", "find", "p001")
    with pytest.raises(RoughCutError, match="too busy"):
        run(job, "logo", "find", "p001", "--icon", "museum")


# ── on the map ───────────────────────────────────────────────────────────────

def _with_logo(job: Job, tmp_path: Path, place_id: str = "p001", color=RED) -> None:
    run(job, "logo", "use", place_id, "--file", file_of(tmp_path, f"{place_id}.png", png(mark(color))))


def test_the_logo_goes_into_the_map_project_and_stays_when_it_is_planned_again(tmp_path):
    job = named_job(tmp_path)
    _with_logo(job, tmp_path)
    for _ in range(2):
        plan = run(job, "map", "plan", "--places", "p001", "p002")
        project = job.directory / plan["project"]
        first, second = read_json(project / "trip.json")["stops"]
        assert (first["logo"], first["logoGround"]) == ("logo-p001", "light") and "logo" not in second
        assert (project / "city-icons" / "logo-p001.png").is_file()
    route = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car")
    assert route["stops"][0]["logo"] == "logo-p001"
    # The cartoon map keeps its own drawings, and says so.
    drawn = run(job, "map", "plan", "--places", "p001", "p002", "--style", "cartoon")
    assert "logo" not in drawn["stops"][0] and any("keeps its own drawing" in w for w in drawn["warnings"])
    assert not (project / "city-icons" / "logo-p001.png").exists()
    # A picture that was swapped behind the skill's back is not drawn.
    kept = job.directory / read_json(job.places_file)["places"][0]["logo"]["file"]
    kept.write_bytes(png(mark((0, 0, 255, 255))))
    with pytest.raises(RoughCutError, match="missing or was changed"):
        run(job, "map", "plan", "--places", "p001", "p002")


def test_a_place_that_is_hidden_later_loses_its_logo_everywhere(tmp_path):
    job = named_job(tmp_path)
    _with_logo(job, tmp_path)
    project = job.directory / run(job, "map", "plan", "--places", "p001", "p002")["project"]
    (project / "city-icons" / "logo-of-mine.png").write_bytes(b"the user's own icon")
    for visibility in ("area", "hidden"):
        listed = run(job, "pins", "set", "p001", "--visibility", visibility)
        assert not (project / "city-icons" / "logo-p001.png").exists()
        assert "logo" not in next(stop for stop in listed["stops"] if stop["id"] == "p001")
        assert (project / "city-icons" / "logo-of-mine.png").is_file()
    run(job, "pins", "set", "p001", "--visibility", "area")
    assert all("logo" not in stop for stop in run(job, "map", "plan", "--places", "p001", "p002")["stops"])
    # Taking it off works whatever the place shows, and leaves no file behind.
    assert run(job, "logo", "remove", "p001")["removed"] is True
    assert not list((job.directory / "logos").glob("*.png"))


def test_a_changed_logo_makes_the_map_out_of_date_and_its_credit_follows_the_cut(tmp_path, web):
    job = named_job(tmp_path)
    web({"wbgetentities": WIKIDATA_ENTRY, "titles=File:Quay logo.svg": {"query": {"pages": {"7": commons("Quay logo.svg")}}},
         "thumb.wikimedia.org": png(mark())})
    (offer,) = run(job, "logo", "find", "p001", "--entity", "Q42")["found"]
    run(job, "logo", "use", "p001", "--approve", offer["approve"])
    plan = run(job, "map", "plan", "--places", "p001", "p002")
    assert any(row["kind"] == "logos" for row in plan["credits"])
    clip = _synthetic_map_clip(job, plan["project"])
    placed = run(job, "map", "place", "--clip", str(clip))
    assert placed["ok"] and _map_problems(job) == []
    out = tmp_path / "out"
    write_export_credits(job, read_json(job.timeline_file), out)
    written = (out / "credits.md").read_text(encoding="utf-8")
    assert "Logo of Quay Museum" in written and "<https://commons.wikimedia.org/wiki/File:Quay_logo.svg>" in written
    run(job, "logo", "remove", "p001")
    assert any("the logo of pin p001 changed" in problem for problem in _map_problems(job))
    with pytest.raises(RoughCutError, match="another logo"):
        run(job, "map", "place", "--clip", str(clip))


def test_a_logo_survives_new_footage_and_a_rename_is_mentioned(tmp_path):
    from roughcut import places

    job = named_job(tmp_path)
    _with_logo(job, tmp_path)
    kept = read_json(job.places_file)["places"][0]["logo"]
    again = places.build_places(read_json(job.media_file), existing=read_json(job.places_file))
    assert next(p for p in again["places"] if p["id"] == "p001")["logo"] == kept
    alone = places.build_places({"schema": 1, "files": []}, existing=read_json(job.places_file))
    assert next(p for p in alone["places"] if p["id"] == "p001")["logo"] == kept
    renamed = run(job, "pins", "set", "p001", "--name", "Harbour Library")
    assert any("keeps its logo" in note for note in renamed["notes"])


def test_a_logo_is_offered_for_the_named_venues_that_have_none(tmp_path):
    job = named_job(tmp_path)
    assert run(job, "pins", "list")["map_ideas"]["pin_clip"]["logos"]["places"] == ["p001", "p002"]
    _with_logo(job, tmp_path)
    assert run(job, "pins", "list")["map_ideas"]["pin_clip"]["logos"]["places"] == ["p002"]
    (tmp_path / "other").mkdir()
    assert "logos" not in run(unit_job(tmp_path / "other"), "pins", "list")["map_ideas"]["pin_clip"]


def test_a_places_file_cannot_point_a_logo_elsewhere(tmp_path):
    job = named_job(tmp_path)
    _with_logo(job, tmp_path)
    doc = read_json(job.places_file)
    doc["places"][0]["logo"]["file"] = "logos/../../secret.png"
    write_json(job.places_file, doc)
    for command in (("map", "plan", "--places", "p001"), ("logo", "remove", "p001")):
        with pytest.raises(RoughCutError, match="outside the job's logos folder"):
            run(job, *command)


@NEEDS_CHROME
@pytest.mark.skipif(not _renderer_ready(), reason="trove-video-mapview node modules are not installed")
def test_a_supplied_svg_logo_is_the_marker_in_a_rendered_map(tmp_path):
    import subprocess

    job = named_job(tmp_path)
    drawing = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><circle cx="50" cy="50" r="48" fill="#ff00c8"/></svg>'
    run(job, "logo", "use", "p002", "--file", file_of(tmp_path, "hall.svg", drawing))
    plan = run(job, "map", "plan", "--places", "p002", "--seconds", "3", "--resolution", "1080p")
    for argv in plan["argv"]:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=300)
        assert done.returncode == 0, done.stderr[-800:]
    clip = job.directory / plan["project"] / "map.mp4"
    _, frame = next(iter(decode.read_frames(clip, (1920, 1080), start=2.5)))
    pink = (frame[..., 0] > 200) & (frame[..., 1] < 70) & (frame[..., 2] > 150)
    rows, columns = np.nonzero(pink)
    assert pink.sum() > 2500  # a disc of about 72 pixels
    assert abs(columns.mean() - frame.shape[1] / 2) < 40 and rows.max() < frame.shape[0] / 2 + 40
    assert not ((frame[..., 0] > 215) & (abs(frame[..., 1].astype(int) - 72) < 12) & (abs(frame[..., 2].astype(int) - 77) < 12)).any()  # no red pin
    placed = run(job, "map", "place", "--clip", str(clip))
    assert placed["ok"]
    record = next(e["map"] for e in read_json(job.media_file)["files"] if e.get("map"))
    assert list(record["logos"]) == ["p002"] and MARKET_LAT in record["positions"]["p002"] and MARKET_LNG in record["positions"]["p002"]
    assert maps.credit_rows(job)  # the user's own file adds no line, the map itself does
    assert not any(row[0] == "logos" for row in maps.credit_rows(job))
