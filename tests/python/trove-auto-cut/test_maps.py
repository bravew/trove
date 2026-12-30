"""Map pins, privacy, map transition clips, credits and location tags."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from roughcut import decode, ingest, maps, places
from roughcut.cli import build_parser
from roughcut.common import Job, RoughCutError, read_json, write_json
from roughcut.timeline import empty_timeline, validate_media_doc, validate_timeline

RATE = "30/1"


def run(job: Job, *argv):
    args = build_parser().parse_args([*argv, "--job", str(job.directory)])
    return args.handler(args)


def _gps(lat, lng, source, *, accuracy=None, altitude=None, heading=None, fix=None, confidence="high"):
    gps = {"lat": lat, "lng": lng, "source": source, "confidence": confidence}
    if accuracy is not None:
        gps["accuracy_m"] = accuracy
    if altitude is not None:
        gps["altitude_m"] = altitude
    if heading is not None:
        gps["heading_deg"] = heading
    if fix is not None:
        gps["fix_utc"] = fix
    return gps


# Invented stops: a photo fix and a phone tag in one group, two video tags in
# another, one estimate and one home address.  No real place is described.
PHOTO_LAT, PHOTO_LNG = 38.7123456, -9.1456789
MARKET_LAT, MARKET_LNG = 38.7523456, -9.1056789
ESTIMATE_LAT, ESTIMATE_LNG = 38.7300000, -9.1200000
HOME_LAT, HOME_LNG = 38.7200000, -9.1300000


def _entry(media_id, kind, when, gps=None, **extra):
    entry = {
        "id": media_id, "path": f"{media_id}.{'jpg' if kind == 'photo' else 'mp4'}", "kind": kind,
        "device": "phone",
        "captured": {"utc": when.replace("-04:00", "Z").replace("T10:", "T14:"), "local": when,
                     "source": "filename", "confidence": "high"},
    }
    if kind == "video":
        entry.update({"duration": "5/1", "rate": RATE, "size": [320, 180], "has_audio": True,
                      "color": {"tag": "bt709", "profile": "normal", "source": "probe"}})
    else:
        entry.update({"size": [320, 180], "color": {"tag": "bt709", "profile": "normal", "source": "probe"}})
    if gps:
        entry["gps"] = gps
    entry.update(extra)
    return entry


def unit_job(tmp_path: Path) -> Job:
    """A job with invented stops, no media files; good for pins, plan and storyboard."""
    job = Job(tmp_path / "trip-roughcut")
    job.directory.mkdir()
    media = {"schema": 1, "files": [
        _entry("m001", "photo", "2026-10-03T10:00:00-04:00",
               _gps(PHOTO_LAT, PHOTO_LNG, "exif.gps", accuracy=4.7, altitude=47.1, heading=218.3,
                    fix="2026-10-03T14:00:00Z")),
        _entry("m002", "video", "2026-10-03T10:20:00-04:00",
               _gps(38.7123999, -9.1457000, "container.location", confidence="medium")),
        _entry("m003", "video", "2026-10-03T15:00:00-04:00",
               _gps(MARKET_LAT, MARKET_LNG, "container.location", confidence="medium")),
        _entry("m004", "video", "2026-10-03T15:10:00-04:00",
               _gps(38.7523999, -9.1057000, "container.location", confidence="medium")),
        _entry("m005", "video", "2026-10-03T18:00:00-04:00",
               _gps(ESTIMATE_LAT, ESTIMATE_LNG, "paired-phone", confidence="medium")),
        _entry("m006", "photo", "2026-10-03T21:00:00-04:00",
               _gps(HOME_LAT, HOME_LNG, "exif.gps", accuracy=8.0)),
    ]}
    assert validate_media_doc(media) == []
    write_json(job.job_file, {"schema": 1, "media_root": str(tmp_path), "title": "Invented", "clocks": {}})
    write_json(job.media_file, media)
    doc = places.build_places(media, enabled=False)
    names = ["North Quay", "Old Market", "Railway Halt", "Home Lane"]
    for pin, name in zip(doc["places"], names):
        pin["name"] = name
    assert [p["id"] for p in doc["places"]] == ["p001", "p002", "p003", "p004"]
    write_json(job.places_file, doc)
    timeline = empty_timeline(RATE, [320, 180], title="Invented")
    timeline["revision"] = 1
    timeline["scenes"] = [
        {"id": "sc001", "title": "North Quay morning", "place": "p001"},
        {"id": "sc002", "title": "Old Market", "place": "p002"},
        {"id": "sc003", "title": "Railway Halt", "place": "p003"},
        {"id": "sc004", "title": "Evening", "place": "p004"},
    ]
    timeline["tracks"][0]["items"] = [
        {"id": "s001", "type": "clip", "media": "m002", "in": "0/1", "at": 0, "frames": 90, "scene": "sc001", "status": "approved"},
        {"id": "s002", "type": "clip", "media": "m003", "in": "0/1", "at": 90, "frames": 90, "scene": "sc002", "status": "approved"},
        {"id": "s003", "type": "clip", "media": "m005", "in": "0/1", "at": 180, "frames": 90, "scene": "sc003", "status": "approved"},
        {"id": "s004", "type": "photo", "media": "m006", "at": 270, "frames": 60, "scene": "sc004", "status": "approved"},
    ]
    write_json(job.timeline_file, validate_timeline(timeline, media=media, places=doc))
    run(job, "storyboard", "build")
    return job


def _clip(path: Path, seconds: float, tone: int, *, location: str | None = None, when: str | None = None,
          rate: str = "30", size: str = "320x180") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    args = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}:duration={seconds}",
        "-f", "lavfi", "-i", f"sine=frequency={tone}:duration={seconds}",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
    ]
    if location:
        args += [
            "-movflags", "use_metadata_tags",
            "-metadata", f"location={location}",
            "-metadata", f"com.apple.quicktime.location.ISO6709={location.rstrip('/')}+47.1/",
            "-metadata", f"©xyz={location}",
        ]
    if when:
        args += ["-metadata", f"creation_time={when}"]
    args.append(str(path))
    subprocess.run(args, check=True)


def real_job(tmp_path: Path, *, privacy: bool = False) -> Job:
    """A job with real small clips, QuickTime location tags and three invented stops."""
    media_root = tmp_path / "media folder"
    media_root.mkdir()
    _clip(media_root / "arrival.mov", 4, 440, location="+38.7123-009.1457/", when="2026-10-03T10:00:00Z")
    _clip(media_root / "market.mov", 4, 660, location="+38.7523-009.1057/", when="2026-10-03T15:00:00Z")
    _clip(media_root / "evening.mov", 3, 330, location="+38.7200-009.1300/", when="2026-10-03T21:00:00Z")
    gaz = tmp_path / "gaz.tsv"
    gaz.write_text(
        "1\tNorth Quay\tNorth Quay\t\t38.7124\t-9.1457\tP\tPT\t00\t\t\t\t1234\t0\t0\tEurope/Lisbon\t2026-01-01\n"
        "2\tOld Market\tOld Market\t\t38.7523\t-9.1057\tP\tPT\t00\t\t\t\t2345\t0\t0\tEurope/Lisbon\t2026-01-01\n"
        "3\tEvening Pier\tEvening Pier\t\t38.7200\t-9.1300\tP\tPT\t00\t\t\t\t3456\t0\t0\tEurope/Lisbon\t2026-01-01\n",
        encoding="utf-8",
    )
    job = Job(tmp_path / "trip-roughcut")
    ingest.ingest_folder(SimpleNamespace(folder=str(media_root), job=str(job.directory), wait=0.0,
                                         geonames=str(gaz), no_places=False))
    if privacy:
        # Decide visibility before the first storyboard, so no revision ever holds the exact reading.
        pids = [p["id"] for p in read_json(job.places_file)["places"]]
        run(job, "pins", "set", pids[2], "--visibility", "hidden")
        run(job, "pins", "set", pids[0], "--visibility", "area")
    draft = {
        "title": "Invented Trip",
        "scenes": [
            {"title": "Arrival", "items": [{"media": "arrival.mov", "in": "0", "out": "4", "why": "Harbour view"}]},
            {"title": "Market", "items": [{"media": "market.mov", "in": "0", "out": "4", "why": "Stalls"}]},
            {"title": "Evening", "items": [{"media": "evening.mov", "in": "0", "out": "3", "why": "Lights"}]},
        ],
    }
    (job.directory / "draft.json").write_text(json.dumps(draft), encoding="utf-8")
    run(job, "storyboard", "build", "--from", str(job.directory / "draft.json"))
    return job


def _ffprobe_tags(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format_tags:stream_tags", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    return json.loads(out)


def _all_tags(tags_doc: dict) -> dict:
    merged = dict((tags_doc.get("format") or {}).get("tags") or {})
    for stream in tags_doc.get("streams") or []:
        merged.update(stream.get("tags") or {})
    return merged


def _peak_hz(path: Path, start: float, seconds: float) -> float:
    sound = decode.read_sound(path, start, seconds, 48000)
    mono = sound[:, 0] * np.hanning(len(sound))
    spectrum = np.abs(np.fft.rfft(mono))
    freqs = np.fft.rfftfreq(len(mono), 1 / 48000)
    return float(freqs[int(spectrum.argmax())])


# ── readings and visibility ──────────────────────────────────────────────────

def test_reading_rank_uses_best_reading_and_never_an_average():
    media = {"files": [
        {"id": "m1", "kind": "photo", "gps": _gps(1.0, 1.0, "exif.gps", accuracy=30.0)},
        {"id": "m2", "kind": "video", "gps": _gps(1.0001, 1.0001, "container.location", accuracy=1.0)},
        {"id": "m3", "kind": "video", "gps": _gps(1.0002, 1.0002, "paired-phone", accuracy=0.1)},
    ]}
    pin = places.build_places(media)["places"][0]
    assert (pin["lat"], pin["lng"]) == (1.0, 1.0)  # the photo fix, not the tighter phone reading
    assert pin["source"] == "exif.gps" and not pin.get("estimated")

    track = {"files": [{"id": "m1", "kind": "video", "gps": _gps(2.0, 2.0, "camera.gps.track", accuracy=50.0)},
                       {"id": "m2", "kind": "video", "gps": _gps(2.0001, 2.0001, "container.location", accuracy=1.0)}]}
    assert places.build_places(track)["places"][0]["source"] == "camera.gps.track"

    estimate = {"files": [{"id": "m1", "kind": "video", "gps": _gps(3.0, 3.0, "paired-phone", confidence="medium")}]}
    estimated = places.build_places(estimate)["places"][0]
    assert estimated["estimated"] is True and places.origin_text(estimated) == "estimated from another device"

    # A pin set by the user outranks every reading, and its position is kept.
    existing = {"enabled": True, "places": [{
        "id": "p001", "name": "Mine", "lat": 1.0005, "lng": 1.0005, "visibility": "exact",
        "edited_by_user": True, "source": "user", "confidence": "high", "media": ["m1"],
    }]}
    user_pin = places.build_places(media, existing=existing)["places"][0]
    assert (user_pin["lat"], user_pin["lng"], user_pin["name"]) == (1.0005, 1.0005, "Mine")


def test_hidden_and_area_visibility_spread_to_nearby_stops():
    pins = [
        {"id": "p001", "name": "Home", "lat": 10.0, "lng": 10.0, "visibility": "hidden"},
        {"id": "p002", "name": "Corner", "lat": 10.001, "lng": 10.0, "visibility": "exact"},
        {"id": "p003", "name": "Park", "lat": 10.003, "lng": 10.0, "visibility": "exact"},
        {"id": "p004", "name": "Area", "lat": 20.0, "lng": 20.0, "visibility": "area"},
        {"id": "p005", "name": "Near area", "lat": 20.001, "lng": 20.0, "visibility": "exact"},
        {"id": "p006", "name": "Far", "lat": 30.0, "lng": 30.0, "visibility": "exact"},
    ]
    assert places.effective_visibility(pins[1], pins) == "hidden"
    assert places.public_position(pins[1], pins) is None
    assert places.effective_visibility(pins[2], pins) == "exact"
    assert places.effective_visibility(pins[4], pins) == "area"
    assert places.public_position(pins[4], pins) == (20.0, 20.0)
    assert places.public_position(pins[3], pins) == (20.0, 20.0)
    assert places.public_position(pins[5], pins) == (30.0, 30.0)


# ── on, off, area, hidden ────────────────────────────────────────────────────

def test_pins_are_off_until_on_and_off_again_without_losing_readings(tmp_path):
    job = unit_job(tmp_path)
    # With pins off only the place name is shown; no pin and no coordinates.
    text = job.storyboard_file.read_text(encoding="utf-8")
    assert "Map pins: off" in text
    assert "Place: North Quay\n" in text and "38.7123456" not in text and "Pin p001" not in text
    assert "Place: Home Lane\n" in text and "## Stops" not in text

    result = run(job, "pins", "on")
    assert result["enabled"] is True and result["count"] == 4
    text = job.storyboard_file.read_text(encoding="utf-8")
    assert "Map pins: on" in text and "## Stops" in text
    assert f"Place: North Quay · Pin p001 · {PHOTO_LAT!r}, {PHOTO_LNG!r} (±4.7 m, from the photo) · alt 47.1 m · heading 218.3° · fix 2026-10-03T14:00:00Z" in text
    assert f"Place: Home Lane · Pin p004 · {HOME_LAT!r}, {HOME_LNG!r} (±8 m, from the photo)" in text
    assert "- Pin p001 · North Quay · 38.7123456, -9.1456789 · ±4.7 m · alt 47.1 m · heading 218.3° · fix 2026-10-03T14:00:00Z · from the photo" in text
    assert read_json(job.timeline_file)["features"]["map_pins"] is True
    # The first and last stop of the day are asked about.
    asked = [(q["position"], q["place"]) for q in result["ask"]]
    assert ("first", "p001") in asked and ("last", "p004") in asked

    # A hidden stop keeps its name and position out of the storyboard even with pins on.
    run(job, "pins", "hide", "p004")
    text = job.storyboard_file.read_text(encoding="utf-8")
    assert "Home Lane" not in text and f"{HOME_LAT!r}" not in text
    assert "Place: Hidden stop · Pin p004 · hidden in the video" in text and "- Pin p004 · hidden" in text

    off = run(job, "pins", "off")
    assert off["enabled"] is False
    assert read_json(job.timeline_file)["features"]["map_pins"] is False
    text = job.storyboard_file.read_text(encoding="utf-8")
    assert "Map pins: off" in text and "Place: North Quay\n" in text and "38.7123456" not in text
    assert "Home Lane" not in text and "Place: Hidden stop · Pin p004" in text and "## Stops" not in text
    # Readings are kept in places.json and media.json.
    saved = read_json(job.places_file)
    assert saved["places"][0]["lat"] == PHOTO_LAT
    assert saved["places"][3]["name"] == "Home Lane"
    assert read_json(job.media_file)["files"][0]["gps"]["lat"] == PHOTO_LAT


def test_hidden_stops_and_area_positions_never_reach_storyboard_trip_or_logs(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "set", "p001", "--visibility", "area")
    run(job, "pins", "hide", "p004")
    run(job, "pins", "on")

    listing = json.dumps(run(job, "pins", "list"))
    assert "Home Lane" not in listing and f"{HOME_LAT!r}" not in listing and "-9.13" not in listing
    assert f"{PHOTO_LAT!r}" not in listing and "-9.1456789" not in listing
    stops = {s["id"]: s for s in run(job, "pins", "list")["stops"]}
    assert (stops["p001"]["lat"], stops["p001"]["lng"], stops["p001"]["visibility"]) == (38.71, -9.15, "area")
    assert stops["p004"] == {"id": "p004", "visibility": "hidden"}

    text = job.storyboard_file.read_text(encoding="utf-8")
    assert f"{PHOTO_LAT!r}" not in text and f"{PHOTO_LNG!r}" not in text
    assert "Home Lane" not in text and "38.72," not in text and "-9.13" not in text
    assert "Place: North Quay · Pin p001 · 38.71, -9.15 (from the photo) · shown as an area" in text
    assert "Place: Hidden stop · Pin p004 · hidden in the video" in text
    assert "- Pin p001 · North Quay · 38.71, -9.15 · shown as an area · from the photo" in text
    assert "- Pin p004 · hidden" in text

    breaks = run(job, "map", "plan")["breaks"]
    hidden_break = next(b for b in breaks if b["to_place"] == "p004")
    assert hidden_break["suggested"] is False and hidden_break["reason"] == "a stop is hidden"
    assert "Home Lane" not in json.dumps(breaks) and "38.72" not in json.dumps(breaks)

    plan = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car")
    trip = read_json(job.directory / plan["trip"])
    stops_by_id = {s["id"]: s for s in trip["stops"]}
    assert (stops_by_id["p001"]["lat"], stops_by_id["p001"]["lng"]) == (38.71, -9.15)
    assert (stops_by_id["p002"]["lat"], stops_by_id["p002"]["lng"]) == (MARKET_LAT, MARKET_LNG)
    trip_text = (job.directory / plan["trip"]).read_text(encoding="utf-8")
    assert f"{PHOTO_LAT!r}" not in trip_text and f"{PHOTO_LNG!r}" not in trip_text

    # Renaming a hidden pin does not print the name either.
    renamed = run(job, "pins", "set", "p004", "--name", "Secret House")
    assert "Secret House" not in json.dumps(renamed)
    assert "Secret House" not in job.storyboard_file.read_text(encoding="utf-8")

    # A nearby exact pin takes the hidden stop's visibility too.
    run(job, "pins", "set", "p001", "--lat", str(HOME_LAT + 0.0005), "--lng", str(HOME_LNG))
    result = run(job, "pins", "list")
    p001 = next(s for s in result["stops"] if s["id"] == "p001")
    assert p001 == {"id": "p001", "visibility": "hidden"}


# ── map plan ─────────────────────────────────────────────────────────────────

def test_trip_json_coordinates_equal_the_source_reading(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    plan = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car")
    trip = read_json(job.directory / plan["trip"])
    by_id = {s["id"]: s for s in trip["stops"]}
    # Exact pins keep the reading to the last digit; nothing is averaged or rounded.
    assert by_id["p001"]["lat"] == PHOTO_LAT and by_id["p001"]["lng"] == PHOTO_LNG
    assert by_id["p002"]["lat"] == MARKET_LAT and by_id["p002"]["lng"] == MARKET_LNG
    assert plan["stops"][0]["lat"] == PHOTO_LAT
    assert trip["legs"] == [{"from": "p001", "to": "p002", "mode": "car"}]


def test_a_leg_starts_at_the_last_scene_with_a_known_place():
    from roughcut.maps import _breaks

    def pin(name, lat, visibility="exact"):
        return {"id": name, "name": name, "lat": lat, "lng": 10.0, "visibility": visibility}

    scenes = [{"id": "sc001", "place": "p001"}, {"id": "sc002"}, {"id": "sc003"}, {"id": "sc004", "place": "p002"}]
    places = {"places": [pin("p001", 45.0), pin("p002", 46.0)]}
    first, middle, last = _breaks({"scenes": scenes}, places)
    assert not first["suggested"] and not middle["suggested"] and "sc002 has no place" in first["reason"]
    assert last["suggested"] and (last["from_place"], last["to_place"]) == ("p001", "p002")
    assert (last["from_scene"], last["to_scene"]) == ("sc003", "sc004") and last["note"].startswith("sc002, sc003 in between")

    # A hidden stop is known, so the leg never jumps over it to an earlier one.
    scenes[1]["place"] = "p003"
    places["places"].append(pin("p003", 47.0, "hidden"))
    last = _breaks({"scenes": scenes}, places)[-1]
    assert not last["suggested"] and last["reason"] == "a stop is hidden" and last["from_place"] == "p003"


def test_unsupported_travel_modes_are_left_out_until_a_substitute_is_chosen(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    for mode in ("walk", "cycle", "ferry"):
        result = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", mode)
        assert result["excluded"] is True and result["suggested"] is False
        assert "only car, train, plane and ship" in result["message"] and mode in result["message"]
        assert not (job.maps_dir / f"p001-p002-{mode}").exists()
        assert result["pins_instead"] == "map plan --places p001 p002"  # a walk is two pins, never a car
    no_mode = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002")
    assert no_mode["suggested"] is True and "travel mode" in no_mode["next"]
    assert not job.maps_dir.exists() or not any(job.maps_dir.iterdir())
    with pytest.raises(RoughCutError, match="no scene break"):
        run(job, "map", "plan", "--from-place", "p001", "--to-place", "p004", "--mode", "car")
    same = run(job, "map", "plan", "--from-place", "p002", "--to-place", "p003", "--mode", "car")
    assert same["suggested"] is True  # a real change of place


def test_flight_puts_the_airport_in_the_stop_so_the_pin_stays(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    with pytest.raises(RoughCutError, match="--airport"):
        run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "plane")
    run(job, "pins", "set", "p001", "--airport", "38.7700,-9.1300")
    run(job, "pins", "set", "p002", "--airport", "38.7800,-9.1000")
    plan = run(job, "map", "plan", "--from-place", "p001", "--to-place", "002" if False else "p002", "--mode", "plane")
    trip = read_json(job.directory / plan["trip"])
    by_id = {s["id"]: s for s in trip["stops"]}
    assert (by_id["p001"]["lat"], by_id["p001"]["lng"]) == (PHOTO_LAT, PHOTO_LNG)
    assert by_id["p001"]["airport"] == {"lat": 38.77, "lng": -9.13}
    assert by_id["p002"]["airport"] == {"lat": 38.78, "lng": -9.10}
    assert trip["legs"][0]["mode"] == "plane"
    # A hidden stop is not planned either, even when asked for by name.
    run(job, "pins", "hide", "p002")
    refused = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "plane")
    assert refused["suggested"] is False and refused["break"]["reason"] == "a stop is hidden"
    assert "Home Lane" not in json.dumps(refused) and "38.75" not in json.dumps(refused)


def test_online_engines_need_approval_and_satellite_warns(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    with pytest.raises(RoughCutError, match="offline") as error:
        run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car", "--engine", "maplibre")
    assert "--online-approved" in str(error.value)
    assert not (job.maps_dir / "p001-p002-car").exists()

    offline = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car")
    assert offline["engine"] == "offline"
    assert "--offline" in offline["commands"][0] and "--engine offline" in offline["commands"][1]
    kinds = {(row["kind"], row["source"]) for row in offline["credits"]}
    assert "map" in {kind for kind, _ in kinds} and "sound" not in {kind for kind, _ in kinds}  # maps render silent

    online = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car",
                 "--engine", "maplibre", "--style", "satellite", "--online-approved")
    assert online["engine"] == "maplibre" and online["style"] == "satellite"
    assert any("non-commercial" in w for w in online["warnings"])
    texts = [row["text"] for row in online["credits"]]
    assert any("EOxCloudless" in t for t in texts) and any("non-commercial" in t for t in texts)
    assert "--offline" not in online["commands"][0] and "--style satellite" in online["commands"][0]
    assert "--engine maplibre" in online["commands"][1] and "--style satellite" in online["commands"][1]
    # The routing step keeps to the chosen service too, so a saved Google key is never used.
    assert "--engine maplibre" in online["commands"][0]


def test_towns_added_to_correct_a_line_stay_and_never_reveal_a_hidden_stop(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    leg = ("map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "train", "--engine", "maplibre", "--online-approved")
    trip_file = job.directory / run(job, *leg)["trip"]
    trip = read_json(trip_file)
    trip["legs"][0]["waypoints"] = [{"lat": 38.8, "lng": -9.1}]
    write_json(trip_file, trip)
    run(job, *leg)
    assert read_json(trip_file)["legs"][0]["waypoints"] == [{"lat": 38.8, "lng": -9.1}]

    hidden = next(p for p in read_json(job.places_file)["places"] if p["id"] == "p003")
    run(job, "pins", "hide", "p003")
    trip["legs"][0]["waypoints"] = [{"lat": hidden["lat"], "lng": hidden["lng"]}]
    write_json(trip_file, trip)
    with pytest.raises(RoughCutError, match="hidden stop"):
        run(job, *leg)


# ── map place, storyboard and staleness ──────────────────────────────────────

def _synthetic_map_clip(job: Job, project: str, seconds: float = 0.5, tone: int = 1000) -> Path:
    clip = job.directory / project / "map.mp4"
    _clip(clip, seconds, tone)
    return clip


def test_map_clip_becomes_a_normal_item_once_per_break(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    plan = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car")
    clip = _synthetic_map_clip(job, plan["project"])
    placed = run(job, "map", "place", "--clip", str(clip))
    assert placed["item"] == "x001" and placed["frames"] == 15 and placed["revision"] > 0
    timeline = read_json(job.timeline_file)
    main = timeline["tracks"][0]["items"]
    assert [(i["id"], i["type"], i["at"], i["frames"]) for i in main] == [
        ("s001", "clip", 0, 90), ("x001", "map", 90, 15), ("s002", "clip", 105, 90),
        ("s003", "clip", 195, 90), ("s004", "photo", 285, 60),
    ]
    item = main[1]
    assert item["scene"] == "sc002" and item["place"] == "p002" and item["status"] == "proposed"
    assert item["in"] == "0/1" and item["why"] == "Map: North Quay to Old Market"
    media = read_json(job.media_file)
    entry = next(e for e in media["files"] if e["id"] == placed["media"])
    assert entry["path"] == "@job/maps/p001-p002-car/map.mp4" and entry["origin"] == "map"
    assert entry["map"]["positions"] == {"p001": [PHOTO_LAT, PHOTO_LNG], "p002": [MARKET_LAT, MARKET_LNG]}
    text = job.storyboard_file.read_text(encoding="utf-8")
    assert "| x001 | proposed | 00:00:03:00 | 0.5 s | Map: North Quay to Old Market | map.mp4 | 0.00 | 0.50 | cut |" in text

    # The row can be approved and trimmed like any other item.
    text = text.replace("| x001 | proposed | 00:00:03:00 | 0.5 s |", "| x001 | yes | 00:00:03:00 | 0.3 s |")
    job.storyboard_file.write_text(text, encoding="utf-8")
    applied = run(job, "storyboard", "apply")
    assert applied["ok"] is True and "x001 is approved" in applied["changes"]
    main = read_json(job.timeline_file)["tracks"][0]["items"]
    assert (main[1]["status"], main[1]["frames"], main[2]["at"]) == ("approved", 9, 99)

    # Placing again replaces the clip at the same break; still only one map item.
    clip2 = _synthetic_map_clip(job, plan["project"], seconds=1.0)
    again = run(job, "map", "place", "--clip", str(clip2))
    assert again["replaced"] == ["x001"]
    timeline = read_json(job.timeline_file)
    maps_here = [i for i in timeline["tracks"][0]["items"] if i["type"] == "map" and i["scene"] == "sc002"]
    assert len(maps_here) == 1 and maps_here[0]["id"] == again["item"] and maps_here[0]["frames"] == 30
    assert "x001" in [e["id"] for e in timeline["rejected"]]
    # A second scene break has no map yet.
    assert not [i for i in timeline["tracks"][0]["items"] if i["type"] == "map" and i["scene"] != "sc002"]


def test_stale_map_clips_are_moved_out_and_block_preview_and_export(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    plan = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car")
    clip = _synthetic_map_clip(job, plan["project"])
    placed = run(job, "map", "place", "--clip", str(clip))
    trip_file = job.directory / plan["trip"]
    assert trip_file.is_file()

    # Hiding a stop used by the clip removes the clip, its project coordinates and the storyboard row.
    hidden = run(job, "pins", "hide", "p002")
    assert any("moved to Left out" in note for note in hidden["notes"])
    timeline = read_json(job.timeline_file)
    assert not [i for i in timeline["tracks"][0]["items"] if i["type"] == "map"]
    assert placed["item"] in [e["id"] for e in timeline["rejected"]]
    assert not trip_file.exists() and (job.directory / plan["project"] / "plan.json").is_file()
    assert "x001" not in [line for line in job.storyboard_file.read_text(encoding="utf-8").splitlines() if line.startswith("| x001 |")]

    # Putting the row back is allowed, but check, preview and export refuse the old clip.
    restored = run(job, "storyboard", "restore", "--id", placed["item"])
    assert restored["ok"] is True
    check = run(job, "check")
    assert check["ok"] is False and any("out of date" in p for p in check["problems"])
    with pytest.raises(RoughCutError, match="out of date"):
        run(job, "preview")
    with pytest.raises(RoughCutError, match="out of date"):
        run(job, "export", "--to", "otio")
    with pytest.raises(RoughCutError, match="out of date"):
        run(job, "export", "--to", "mp4")


def test_pins_off_removes_map_items_from_the_storyboard_and_keeps_readings(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    plan = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car")
    clip = _synthetic_map_clip(job, plan["project"])
    placed = run(job, "map", "place", "--clip", str(clip))
    off = run(job, "pins", "off")
    assert off["enabled"] is False and placed["item"] in off["removed"]
    timeline = read_json(job.timeline_file)
    assert timeline["features"]["map_pins"] is False
    assert not [i for i in timeline["tracks"][0]["items"] if i["type"] == "map"]
    rejected = next(e for e in timeline["rejected"] if e["id"] == placed["item"])
    assert rejected["reason"] == "Map pins turned off"
    text = job.storyboard_file.read_text(encoding="utf-8")
    assert "Map pins: off" in text and "Map: North Quay" not in text
    assert read_json(job.places_file)["places"][0]["lat"] == PHOTO_LAT


def test_map_place_refuses_a_stale_trip_or_an_old_clip(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    plan = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car")
    clip = _synthetic_map_clip(job, plan["project"])
    moved = run(job, "pins", "set", "p002", "--lat", "38.7600", "--lng", "-9.1000")
    # The pin moved, so the old project's coordinates and clip are scrubbed straight away.
    assert any("removed old map project files" in note for note in moved["notes"])
    assert not (job.directory / plan["project"] / "trip.json").exists()
    assert not clip.exists()
    with pytest.raises(RoughCutError, match="not found"):
        run(job, "map", "place", "--clip", str(clip))
    plan2 = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car")
    trip = job.directory / plan2["trip"]
    clip2 = _synthetic_map_clip(job, plan2["project"])
    old = trip.stat().st_mtime - 100
    import os

    os.utime(clip2, (old, old))
    with pytest.raises(RoughCutError, match="older than trip.json"):
        run(job, "map", "place", "--clip", str(clip2))
    # A hidden stop cannot be placed at all.
    run(job, "pins", "hide", "p002")
    _synthetic_map_clip(job, plan2["project"])
    with pytest.raises(RoughCutError, match="hidden"):
        run(job, "map", "place", "--clip", str(job.directory / plan2["project"] / "map.mp4"))


def test_map_place_refuses_trip_coordinates_that_would_leak_a_hidden_stop(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    plan = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car")
    trip_file = job.directory / plan["trip"]
    trip = read_json(trip_file)
    # Someone edits trip.json to hold the home stop's exact position.
    trip["stops"][0]["lat"], trip["stops"][0]["lng"] = HOME_LAT, HOME_LNG
    write_json(trip_file, trip)
    clip = _synthetic_map_clip(job, plan["project"])
    with pytest.raises(RoughCutError, match="hidden stop|does not match"):
        run(job, "map", "place", "--clip", str(clip))


# ── maps of pins without a route ─────────────────────────────────────────────

def _answered(job: Job, *ids: str) -> None:
    for place_id in ids:
        run(job, "pins", "set", place_id, "--visibility", "exact")


def _map_problems(job: Job) -> list[str]:
    """What check says, without the footage files that a unit job does not have."""
    return [p for p in run(job, "check")["problems"] if "missing" not in p]


def test_known_positions_are_reported_as_map_ideas_before_pins_are_on(tmp_path):
    job = unit_job(tmp_path)
    ideas = run(job, "pins", "list")["map_ideas"]
    assert ideas["pin_clip"]["suggested"] is True and ideas["pin_clip"]["places"] == ["p001", "p002", "p003", "p004"]
    assert [(leg["from"], leg["to"]) for leg in ideas["routes"]] == [("p001", "p002"), ("p002", "p003"), ("p003", "p004")]
    assert read_json(job.places_file)["enabled"] is False  # a report turns nothing on

    # A hidden stop is not named, and no leg jumps over it.
    run(job, "pins", "hide", "p002")
    ideas = run(job, "pins", "list")["map_ideas"]
    assert ideas["pin_clip"]["places"] == ["p001", "p003", "p004"]
    assert [(leg["from"], leg["to"]) for leg in ideas["routes"]] == [("p003", "p004")]
    assert "Old Market" not in json.dumps(ideas)

    # One place gives pins only. No place, or only hidden ones, gives nothing.
    for place_id in ("p003", "p004"):
        run(job, "pins", "hide", place_id)
    ideas = run(job, "pins", "list")["map_ideas"]
    assert ideas["pin_clip"]["places"] == ["p001"] and ideas["routes"] == []
    run(job, "pins", "hide", "p001")
    assert run(job, "pins", "list")["map_ideas"]["pin_clip"] == {"suggested": False, "reason": "every place is hidden"}
    assert maps._pin_clip_idea(None, {"places": []}) == {"suggested": False, "reason": "no place is known"}


def test_a_pin_map_asks_for_visibility_and_names_before_writing_anything(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    doc = read_json(job.places_file)
    doc["places"][1]["name"] = maps.UNNAMED
    write_json(job.places_file, doc)
    asked = run(job, "map", "plan", "--places", "p001", "p002")
    assert asked["planned"] is False and "commands" not in asked
    assert [(q["place"], q["ask"]) for q in asked["ask"]] == [("p001", "visibility"), ("p002", "name"), ("p002", "visibility")]
    assert not job.maps_dir.exists() or not any(job.maps_dir.iterdir())
    # A route writes the names too, so it asks for a missing one.
    leg = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car")
    assert leg["planned"] is False and [q["ask"] for q in leg["ask"]] == ["name"]

    _answered(job, "p001", "p002")
    run(job, "pins", "set", "p002", "--name", "Old Market")
    plan = run(job, "map", "plan", "--places", "p001", "p002", "--seconds", "5")
    trip = read_json(job.directory / plan["trip"])
    assert "legs" not in trip and trip["durationSec"] == 5 and trip["hud"] is False
    assert [(s["id"], s["lat"]) for s in trip["stops"]] == [("p001", PHOTO_LAT), ("p002", MARKET_LAT)]
    assert plan["project"] == "maps/pins-p001-p002" and plan["before_scene"] == "sc001"

    # An area place is drawn at its rounded position, and a hidden one is refused.
    run(job, "pins", "set", "p001", "--visibility", "area")
    trip = read_json(job.directory / run(job, "map", "plan", "--places", "p001", "p002")["trip"])
    assert (trip["stops"][0]["lat"], trip["stops"][0]["lng"]) == (38.71, -9.15)
    run(job, "pins", "hide", "p001")
    with pytest.raises(RoughCutError, match="hidden"):
        run(job, "map", "plan", "--places", "p001", "p002")
    with pytest.raises(RoughCutError, match="without a route"):
        run(job, "map", "plan", "--places", "p002", "--mode", "car")
    with pytest.raises(RoughCutError, match="no pin p099"):
        run(job, "map", "plan", "--places", "p099")


def test_a_pin_added_without_a_visibility_is_still_asked_about(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "add", "--name", "Hill Garden", "--lat", "38.8", "--lng", "-9.2")
    added = run(job, "pins", "add", "--name", "Lake Hut", "--lat", "38.9", "--lng", "-9.3", "--visibility", "area")
    assert added["added"] == "p006"
    run(job, "pins", "on")
    asked = run(job, "map", "plan", "--places", "p005", "p006")
    assert [(q["place"], q["ask"]) for q in asked["ask"]] == [("p005", "visibility")]


def test_a_pin_map_goes_before_its_first_place_and_lives_beside_a_route_map(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    _answered(job, "p002", "p003")
    leg = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car")
    route = run(job, "map", "place", "--clip", str(_synthetic_map_clip(job, leg["project"])))
    plan = run(job, "map", "plan", "--places", "p002", "p003")
    placed = run(job, "map", "place", "--clip", str(_synthetic_map_clip(job, plan["project"])))
    assert placed["replaced"] == []  # the drive to the market stays
    items = {i["id"]: i for i in read_json(job.timeline_file)["tracks"][0]["items"]}
    item = items[placed["item"]]
    assert (item["scene"], item["place"], item["why"]) == ("sc002", "p002", "Map: Old Market and Railway Halt")
    assert route["item"] in items
    record = next(e for e in read_json(job.media_file)["files"] if e["id"] == placed["media"])["map"]
    assert record["mode"] == "pins" and record["places"] == ["p002", "p003"]

    # Drawing the pins again replaces the pins, and drawing the route again replaces the route.
    again = run(job, "map", "place", "--clip", str(_synthetic_map_clip(job, plan["project"], seconds=1.0)))
    assert again["replaced"] == [placed["item"]]
    route2 = run(job, "map", "place", "--clip", str(_synthetic_map_clip(job, leg["project"], seconds=1.0)))
    assert route2["replaced"] == [route["item"]]
    assert next(b for b in run(job, "map", "plan")["breaks"] if b["to_place"] == "p002")["map_item"] == route2["item"]
    assert _map_problems(job) == []


def test_hiding_a_middle_place_of_a_pin_map_takes_the_clip_out(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    _answered(job, "p001", "p002", "p003")
    plan = run(job, "map", "plan", "--places", "p001", "p002", "p003")
    clip = _synthetic_map_clip(job, plan["project"])
    write_json(clip.with_suffix(".render.json"), {"video": "map.mp4", "engine": "offline-fallback"})
    placed = run(job, "map", "place", "--clip", str(clip))
    media, doc = read_json(job.media_file), read_json(job.places_file)
    timeline = read_json(job.timeline_file)
    assert maps.stale_map_items(timeline, media, doc) == []
    doc["places"][1]["lat"] += 0.01
    assert any("p002 has moved" in problem for problem in maps.stale_map_items(timeline, media, doc))

    run(job, "pins", "hide", "p002")
    timeline = read_json(job.timeline_file)
    assert not [i for i in timeline["tracks"][0]["items"] if i["type"] == "map"]
    assert placed["item"] in [e["id"] for e in timeline["rejected"]]
    left = {p.name for p in (job.directory / plan["project"]).iterdir()}
    assert left == {"plan.json"}  # nothing that holds a position


def test_a_drive_is_not_stale_because_its_stop_has_an_airport(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    run(job, "pins", "set", "p001", "--airport", "38.7700,-9.1300")
    plan = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car")
    run(job, "map", "place", "--clip", str(_synthetic_map_clip(job, plan["project"])))
    assert _map_problems(job) == []


@pytest.mark.parametrize("drawn, engine, credit", [
    ("maplibre-3d", "maplibre", maps.CREDIT_MAPLIBRE),
    ("offline-fallback", "offline", maps.CREDIT_OFFLINE),
])
def test_the_engine_that_really_drew_a_map_is_saved_and_credited(tmp_path, drawn, engine, credit):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    plan = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car", "--engine", "google", "--online-approved")
    assert any("Google's terms" in w for w in plan["warnings"])
    clip = _synthetic_map_clip(job, plan["project"])
    write_json(clip.with_suffix(".render.json"), {"video": "map.mp4", "engine": drawn, "style": "3d-terrain"})
    placed = run(job, "map", "place", "--clip", str(clip))
    assert placed["engine"] == engine and any("planned with google" in w for w in placed["warnings"])
    rows = maps.credit_rows(job)
    assert credit in rows and maps.CREDIT_GOOGLE not in rows


def test_a_map_record_from_an_older_version_still_works():
    old = {"from": "p001", "to": "p002", "mode": "car"}
    assert maps._places_shown(old) == ["p001", "p002"]
    assert maps._places_shown({"places": ["p003", "p001", "p002"], "mode": "pins"}) == ["p003", "p001", "p002"]


# ── credits ──────────────────────────────────────────────────────────────────

def test_credit_rows_cover_map_data_sounds_and_geonames(tmp_path):
    job = unit_job(tmp_path)
    doc = read_json(job.places_file)
    doc["attribution"] = {"gazetteer": "GeoNames cities500", "license": "CC BY 4.0 (GeoNames cities500)"}
    doc["enabled"] = True
    doc["places"][0]["named_from"] = {"source": "GeoNames cities500", "license": "CC BY 4.0 (GeoNames cities500)"}
    write_json(job.places_file, doc)
    rows = maps.credit_rows(job)
    assert ("place names", "Place names: GeoNames cities500 (geonames.org), CC BY 4.0", "GeoNames cities500, CC BY 4.0") in rows

    car = maps._credit_rows_for("maplibre", "satellite", ["car"], True, ["osrm-drive"], places=doc, job=job)
    assert maps.CREDIT_MAPLIBRE in car and maps.CREDIT_SATELLITE in car
    assert maps.CREDIT_SATELLITE_WARNING in car and maps.CREDIT_ROUTING in car
    assert maps.CREDIT_SOUNDS["car"] in car and maps.CREDIT_SOUNDS["car"][2] == "CC BY 4.0"
    assert maps.CREDIT_GEONAMES in car
    plane = maps._credit_rows_for("offline", None, ["plane"], True, [])
    assert maps.CREDIT_SOUNDS["plane"] in plane and maps.CREDIT_SOUNDS["plane"][2] == "CC BY 4.0"
    assert maps.CREDIT_OFFLINE in plane and maps.CREDIT_GEONAMES not in plane
    ship = maps._credit_rows_for("offline", None, ["ship"], True, [])
    assert maps.CREDIT_SOUNDS["ship"] in ship and maps.CREDIT_SOUNDS["ship"][2] == "CC BY 4.0"
    silent = maps._credit_rows_for("offline", None, ["train"], False, [])
    assert maps.CREDIT_SOUNDS["train"] not in silent
    assert "CC0" in maps.CREDIT_SOUNDS["train"][2]

    command = run(job, "map", "credits")
    assert command["action"] == "credits"
    assert any(row["kind"] == "place names" for row in command["credits"])


def test_credit_rows_follow_placed_map_clips(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    plan = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car")
    _synthetic_map_clip(job, plan["project"])
    run(job, "map", "place", "--clip", str(job.directory / plan["project"] / "map.mp4"))
    rows = maps.credit_rows(job)
    assert maps.CREDIT_OFFLINE in rows
    assert maps.CREDIT_SOUNDS["car"] in rows

    # An export carries them without the b-roll ledger, and drops them with the clip.
    from roughcut.ledger import write_export_credits

    out = tmp_path / "export"
    assert write_export_credits(job, read_json(job.timeline_file), out) == []
    text = (out / "credits.md").read_text(encoding="utf-8")
    assert "## Map" in text and "CC BY 4.0" in text and not job.ledger_file.is_file()
    run(job, "pins", "off")
    write_export_credits(job, read_json(job.timeline_file), out)
    assert not (out / "credits.md").exists()


# ── real files: preview, export, metadata and sound ──────────────────────────

def test_preview_and_mp4_export_carry_no_location_tag_and_map_sound_plays(tmp_path):
    job = real_job(tmp_path, privacy=True)
    media_root = job.media_root()
    source = media_root / "arrival.mov"
    source_tags = _all_tags(_ffprobe_tags(source))
    assert "com.apple.quicktime.location.ISO6709" in source_tags and "©xyz" in source_tags

    places_doc = read_json(job.places_file)
    pids = [p["id"] for p in places_doc["places"]]
    assert len(pids) == 3
    run(job, "pins", "on")
    plan = run(job, "map", "plan", "--from-place", pids[0], "--to-place", pids[1], "--mode", "car")
    map_clip = job.directory / plan["project"] / "map.mp4"
    _clip(map_clip, 2.0, 1000)
    placed = run(job, "map", "place", "--clip", str(map_clip))
    text = job.storyboard_file.read_text(encoding="utf-8")
    text = text.replace(f"| {placed['item']} | proposed |", f"| {placed['item']} | yes |")
    job.storyboard_file.write_text(text, encoding="utf-8")
    assert run(job, "storyboard", "apply")["ok"] is True

    rendered = run(job, "preview")
    assert rendered["ok"] is True and placed["item"] not in " ".join(rendered["notes"])
    exported = run(job, "export", "--to", "mp4")
    assert exported["frames"] == rendered["frames"]
    otio = run(job, "export", "--to", "otio")
    xml = run(job, "export", "--to", "xml")
    check = run(job, "check")
    assert check["ok"] is True, check["problems"]

    # The map clip's own sound plays where it sits, between the 440 Hz and 660 Hz clips.
    preview_file = job.directory / "preview.mp4"
    assert abs(_peak_hz(preview_file, 4.3, 1.4) - 1000) < 40
    assert abs(_peak_hz(preview_file, 0.5, 3.0) - 440) < 20
    assert abs(_peak_hz(preview_file, 6.5, 3.0) - 660) < 20

    # No location tag survives in the preview or the mp4 export, in tags or bytes.
    mp4_file = job.directory / "exports" / f"r{exported['revision']:03d}" / "mp4" / "autocut.mp4"
    for output in (preview_file, mp4_file):
        tags = _all_tags(_ffprobe_tags(output))
        for key, value in tags.items():
            assert "location" not in key.lower() and "xyz" not in key.lower()
            assert "38.7123" not in value and "ISO6709" not in value
        raw = output.read_bytes()
        for needle in (b"ISO6709", b"com.apple.quicktime.location", b"+38.7123-009.1457", "©xyz".encode()):
            assert needle not in raw

    # Hidden name and exact positions of area and hidden stops stay out of outputs and logs.
    places_doc = read_json(job.places_file)
    area_exact = [p for p in places_doc["places"] if p["id"] == pids[0]][0]
    hidden_pin = [p for p in places_doc["places"] if p["id"] == pids[2]][0]
    forbidden = [f"{area_exact['lat']:.4f}", f"{area_exact['lng']:.4f}", f"{hidden_pin['lat']:.2f}", f"{hidden_pin['lng']:.2f}",
                 "Evening Pier"]
    scanned: list[Path] = [job.storyboard_file, job.timeline_file, job.directory / "preview.json",
                           job.directory / plan["trip"], job.directory / plan["project"] / "plan.json",
                           job.directory / "maps" / "credits.json"]
    scanned += [p for p in (job.directory / "revisions").glob("*")]
    scanned += [p for p in (job.directory / "exports").rglob("*") if p.is_file()]
    for path in scanned:
        if not path.is_file():
            continue
        if path.suffix in (".mp4", ".mov", ".jpg", ".png"):
            data = path.read_bytes()
            for needle in forbidden:
                assert needle.encode() not in data, f"{needle} found in {path}"
        else:
            content = path.read_text(encoding="utf-8", errors="replace")
            for needle in forbidden:
                assert needle not in content, f"{needle} found in {path}"
    for result in (rendered, exported, otio, xml, check, placed, plan):
        dumped = json.dumps(result)
        for needle in forbidden:
            assert needle not in dumped, f"{needle} found in command output"

    # A refresh of the footage keeps the map clip entry and the user's pin choices.
    ingest.ingest_folder(SimpleNamespace(folder=str(media_root), job=str(job.directory), wait=0.0,
                                         geonames=None, no_places=False))
    refreshed = read_json(job.media_file)
    assert any(e.get("origin") == "map" and e["id"] == placed["media"] for e in refreshed["files"])
    pins_after = {p["id"]: p for p in read_json(job.places_file)["places"]}
    assert pins_after[pids[2]]["visibility"] == "hidden" and pins_after[pids[0]]["visibility"] == "area"


# ── offline map render (needs the map renderer's node modules) ───────────────

def _renderer_ready() -> bool:
    try:
        scripts = maps.sibling_skill_dir("trove-video-mapview") / "scripts"
    except RoughCutError:
        return False
    return (scripts / "node_modules" / "playwright-core").is_dir() and bool(shutil.which("node") and shutil.which("ffmpeg"))


@pytest.mark.skipif(not _renderer_ready(), reason="trove-video-mapview node modules are not installed")
@pytest.mark.parametrize("style", [None, "cartoon"])
def test_a_map_drawn_here_renders_and_goes_into_the_cut(tmp_path, style):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    plan = run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car",
               *(["--style", style] if style else []))
    project = job.directory / plan["project"]
    route_cmd, render_cmd, qa_cmd = plan["argv"]
    for argv in (route_cmd, render_cmd, qa_cmd):
        assert argv[0] == "node"
        done = subprocess.run(argv, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr[-800:]
    clip = project / "map.mp4"
    info = decode.probe(clip)
    assert info["size"] == [1920, 1080] and not info["has_audio"]  # the programme mix brings the sound
    report = read_json(project / "qa" / "qa-report.json")
    assert report.get("passed") is True
    assert (project / "qa" / "contact-sheet.png").is_file()
    trip = read_json(project / "trip.json")
    assert trip["stops"][0]["lat"] == PHOTO_LAT and trip["stops"][1]["lat"] == MARKET_LAT
    route = read_json(project / "route.json")
    assert route["legs"][0]["mode"] == "car" and route["legs"][0]["routingSource"] == "offline-corridor"
    # Frames show the drawn map, not a blank screen.
    frame = next(decode.read_frames(clip, (320, 180)))[1]
    assert frame.shape == (180, 320, 3) and float(frame.std()) > 5

    placed = run(job, "map", "place", "--clip", str(clip))
    assert placed["item"] == "x001" and placed["seconds"] == round(float(info["duration"]), 3)
    rows = {row["kind"]: row["text"] for row in placed["credits"]}
    assert ("not to scale" if style else "offline") in rows["map"] and "sound" not in rows
    if style:
        assert float(info["duration"]) == pytest.approx(maps.CARTOON_SECONDS, abs=0.1)
    # The real render is longer than the 0.5 s synthetic test clips, so placing it is all this test checks.
    assert read_json(job.timeline_file)["tracks"][0]["items"][1]["type"] == "map"


# ── stops without GPS, and the cartoon map ───────────────────────────────────

def test_a_stop_added_by_name_serves_footage_without_a_position(tmp_path):
    job = unit_job(tmp_path)
    added = run(job, "pins", "add", "--name", "Harbour Steps", "--local-name", "港の階段", "--lat", "38.80", "--lng", "-9.05",
                "--landmark", "bridge", "--scenes", "sc003")
    assert added["added"] == "p005" and "map pins are off" in added["notes"][0]
    assert read_json(job.places_file)["enabled"] is False  # adding a stop is not a yes to showing it
    pin = next(p for p in read_json(job.places_file)["places"] if p["id"] == "p005")
    assert (pin["source"], pin["confidence"], pin["landmark"], pin["local_name"]) == ("user", "medium", "bridge", "港の階段")
    scenes = {s["id"]: s for s in read_json(job.timeline_file)["scenes"]}
    assert scenes["sc003"]["place"] == "p005" and scenes["sc002"]["place"] == "p002"
    # A refresh of the media keeps it, with its picture and its second name.
    again = places.build_places(read_json(job.media_file), existing=read_json(job.places_file))
    assert next(p for p in again["places"] if p["id"] == "p005")["landmark"] == "bridge"
    for wrong, words in (
        (("--name", "Harbour Steps", "--lat", "38.80", "--lng", "-9.05"), "already there"),
        (("--name", "Nowhere"), "needs --name, --lat and --lng"),
        (("--name", "Moon", "--lat", "99", "--lng", "0"), "not a latitude"),
        (("--name", "Fort", "--lat", "1", "--lng", "1", "--landmark", "castle"), "unknown landmark"),
        (("--name", "Fort", "--lat", "1", "--lng", "1", "--scenes", "sc099"), "no scene sc099"),
    ):
        with pytest.raises(RoughCutError, match=words):
            run(job, "pins", "add", *wrong)
    assert len(read_json(job.places_file)["places"]) == 5
    changed = run(job, "pins", "set", "p002", "--landmark", "food", "--scenes", "sc004")
    assert "pin p002 landmark is 'food'" in changed["changes"] and "scene sc004 is at pin p002" in changed["changes"]


def test_the_cartoon_map_is_drawn_here_at_the_wanted_length(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    listing = run(job, "map", "plan")
    assert "cartoon" in listing["question"] and "sends the stops to Google" in listing["question"]
    assert "Recommend maplibre" in listing["question"] and "not where they really are" in listing["question"]
    assert "question" not in run(job, "map", "plan", "--style", "cartoon")
    run(job, "pins", "set", "p001", "--landmark", "bridge", "--local-name", "Cais Norte")
    leg = ("map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "train", "--style", "cartoon")
    plan = run(job, *leg, "--seconds", "5")
    assert (plan["engine"], plan["style"], plan["warnings"]) == ("offline", "cartoon", [])
    assert "--offline" in plan["argv"][0] and all(["--style", "cartoon"] == a[a.index("--style"):a.index("--style") + 2] for a in plan["argv"])
    assert plan["argv"][1][plan["argv"][1].index("--res") + 1] == "1080p"
    trip_file = job.directory / plan["trip"]
    trip = read_json(trip_file)
    assert (trip["mapStyle"], trip["hud"], trip["bilingual"]) == ("cartoon", False, True)
    assert trip["stops"][0]["landmark"] == "bridge" and trip["stops"][0]["localName"] == "Cais Norte"
    assert trip["introDurationSec"] + trip["legs"][0]["durationSec"] + trip["outroDurationSec"] == pytest.approx(5.0)
    assert any("not to scale" in row["text"] for row in plan["credits"])

    # Rivers written into the trip by hand survive another plan.
    trip["cartoon"] = {"rivers": [{"points": [[38.8, -9.2], [38.7, -9.0]]}]}
    write_json(trip_file, trip)
    run(job, *leg)
    kept = read_json(trip_file)
    assert kept["cartoon"] == trip["cartoon"]
    assert kept["introDurationSec"] + kept["legs"][0]["durationSec"] + kept["outroDurationSec"] == pytest.approx(maps.CARTOON_SECONDS)

    with pytest.raises(RoughCutError, match="drawn on this computer"):
        run(job, *leg, "--engine", "google", "--online-approved")
    with pytest.raises(RoughCutError, match="--seconds"):
        run(job, *leg, "--seconds", "1")
    assert maps._map_resolution({"size": [3840, 2160]}) == "4k"
    assert maps._map_resolution({"size": [1920, 1080]}) == "1080p"
    assert maps._map_resolution({"size": [3840, 2160]}, "1080p") == "1080p"


def test_a_google_map_takes_the_size_of_a_4k_film(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    timeline = read_json(job.timeline_file)
    timeline["size"] = [3840, 2160]
    write_json(job.timeline_file, timeline)
    leg = ("map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "train", "--engine", "google", "--online-approved")
    plan = run(job, *leg)
    assert all(argv[argv.index("--res") + 1] == "4k" for argv in plan["argv"][1:])
    plan = run(job, *leg, "--resolution", "1080p")
    assert all(argv[argv.index("--res") + 1] == "1080p" for argv in plan["argv"][1:])


def test_the_landmark_list_is_the_one_the_map_renderer_draws():
    import re

    source = (maps.sibling_skill_dir("trove-video-mapview") / "scripts" / "lib" / "view-selector.mjs").read_text(encoding="utf-8")
    block = re.search(r"VALID_LANDMARKS = new Set\(\[(.*?)\]\)", source, re.S).group(1)
    assert set(re.findall(r"'([a-z]+)'", block)) == set(maps.LANDMARKS)


def test_a_map_can_go_before_the_ride_between_two_places(tmp_path):
    job = unit_job(tmp_path)
    timeline = read_json(job.timeline_file)
    timeline["scenes"][1].pop("place")  # the ride itself has no place
    write_json(job.timeline_file, timeline)
    run(job, "pins", "on")
    timeline = read_json(job.timeline_file)
    timeline["scenes"][1].pop("place", None)
    write_json(job.timeline_file, timeline)
    run(job, "storyboard", "build")
    leg = ("map", "plan", "--from-place", "p001", "--to-place", "p003", "--mode", "train", "--style", "cartoon")
    with pytest.raises(RoughCutError, match="before sc002, sc003, not before sc004"):
        run(job, *leg, "--scene", "sc004")
    plan = run(job, *leg, "--scene", "sc002")
    clip = _synthetic_map_clip(job, plan["project"])
    placed = run(job, "map", "place", "--clip", str(clip))
    main = read_json(job.timeline_file)["tracks"][0]["items"]
    assert [i["id"] for i in main] == ["s001", placed["item"], "s002", "s003", "s004"]
    assert main[1]["scene"] == "sc002" and main[1]["place"] == "p003"
    record = next(b for b in run(job, "map", "plan")["breaks"] if b["to_scene"] == "sc003")
    assert record["map_item"] == placed["item"]
    # Moving it to the arrival replaces it: one leg has one map.
    moved = run(job, "map", "place", "--clip", str(clip), "--scene", "sc003")
    main = read_json(job.timeline_file)["tracks"][0]["items"]
    assert moved["replaced"] == [placed["item"]] and [i["id"] for i in main if i["type"] == "map"] == [moved["item"]]
    assert main[2]["id"] == moved["item"]


@pytest.mark.skipif(not _renderer_ready(), reason="trove-video-mapview node modules are not installed")
@pytest.mark.parametrize("ids, style", [(["p001"], None), (["p001", "p002", "p003"], None), (["p001", "p002", "p003"], "cartoon")])
def test_a_pin_map_drawn_here_renders_and_goes_into_the_cut(tmp_path, ids, style):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    _answered(job, *ids)
    plan = run(job, "map", "plan", "--places", *ids, *(["--style", style] if style else []))
    for argv in plan["argv"]:
        done = subprocess.run(argv, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr[-800:]
    project = job.directory / plan["project"]
    assert read_json(project / "qa" / "qa-report.json")["passed"] is True
    assert read_json(project / "route.json")["legs"] == []
    assert read_json(project / "map.render.json")["engine"].startswith("offline")
    placed = run(job, "map", "place", "--clip", str(project / "map.mp4"))
    assert placed["engine"] == "offline" and placed["warnings"] == [] and placed["seconds"] >= 3


def test_the_rough_offline_map_is_not_sold_for_places_close_together(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    _answered(job, "p001", "p002")
    near = ("map", "plan", "--places", "p001", "p002")
    assert maps.COARSE_WARNING in run(job, *near)["warnings"]
    assert maps.COARSE_WARNING in run(job, "map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "car")["warnings"]
    for better in (("--style", "cartoon"), ("--engine", "maplibre", "--online-approved")):
        assert maps.COARSE_WARNING not in run(job, *near, *better)["warnings"]
    run(job, "pins", "set", "p002", "--lat", "48.1", "--lng", "11.5", "--visibility", "exact")
    assert maps.COARSE_WARNING not in run(job, *near)["warnings"]


def test_ship_plan_preserves_the_confirmed_course_and_model(tmp_path):
    job = unit_job(tmp_path)
    run(job, "pins", "on")
    leg = ("map", "plan", "--from-place", "p001", "--to-place", "p002", "--mode", "ship")
    path = job.directory / run(job, *leg)["trip"]
    trip = read_json(path)
    trip["legs"][0].update(waypoints=[{"lat": 38.8, "lng": -9.2}], modelUrl="/ship.glb", modelYawDeg=90, tilt=45)
    write_json(path, trip)
    run(job, *leg)
    assert read_json(path)["legs"] == trip["legs"]
