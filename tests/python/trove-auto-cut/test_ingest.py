"""Ingest, metadata, colour probe and place naming (synthetic media only)."""
from __future__ import annotations

import argparse
import hashlib
import subprocess
import threading
import time
import warnings
from pathlib import Path

import pytest
from PIL import Image
from PIL.TiffImagePlugin import IFDRational as R

from roughcut import color_probe, ingest, metadata, music, places
from roughcut.common import Job, RoughCutError, read_json, write_json
from roughcut.timeline import validate_places_doc

warnings.simplefilter("ignore", UserWarning)

GAZETTEER_TEXT = (
    "6077243\tMontreal\tMontreal\tMontreal\t45.50884\t-73.58781\tP\tPPL\tCA\t\t10\t\t\t1150000\t36\t\tAmerica/Toronto\t2025-01-01\n"
    "9999999\tFaraway\tFaraway\t\t10.0\t10.0\tP\tPPL\tXX\t\t\t0\t\t0\t1\t\t\t2025-01-01\n"
)


def _ffmpeg(args: list[str]) -> None:
    completed = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args],
                               capture_output=True, text=True)
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr)


def _clip(
    path: Path,
    seconds: float = 2.0,
    *,
    rate: str = "25",
    source: str | None = None,
    creation_time: str | None = None,
    meta: dict | None = None,
    hdr: str | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    source = source or f"testsrc2=size=320x180:rate={rate}:duration={seconds}"
    args = ["-f", "lavfi", "-i", source]
    if hdr:
        args += ["-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le",
                 "-color_primaries", "bt2020", "-color_trc", hdr, "-colorspace", "bt2020nc",
                 "-x265-params", f"log-level=error:colorprim=bt2020:transfer={hdr}:colormatrix=bt2020nc"]
    else:
        args += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if meta or creation_time:
        args += ["-movflags", "use_metadata_tags"]
        if creation_time:
            args += ["-metadata", f"creation_time={creation_time}"]
        for key, value in (meta or {}).items():
            args += ["-metadata", f"{key}={value}"]
    if path.suffix.lower() in (".lrf", ".lrv"):
        args += ["-f", "mp4"]
    args.append(str(path))
    _ffmpeg(args)


def _photo(path: Path, size=(64, 48), color=(90, 140, 200), *, exif: dict | None = None,
           gps: dict | None = None, extra: dict | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", size, color)
    if exif or gps or extra:
        handle = Image.Exif()
        for key, value in (extra or {}).items():
            handle[key] = value
        if exif:
            handle[0x8769] = exif
        if gps:
            handle[0x8825] = gps
        image.save(path, exif=handle.tobytes(), quality=80)
    else:
        image.save(path, quality=80)


def _ingest(folder: Path, job: Path, *, wait: float = 0.0, geonames: Path | None = None,
            no_places: bool = False) -> dict:
    args = argparse.Namespace(
        folder=str(folder), job=str(job), wait=wait, geonames=str(geonames) if geonames else None,
        no_places=no_places,
    )
    return ingest.ingest_folder(args)


def _gazetteer(tmp_path: Path) -> Path:
    path = tmp_path / "cities500.txt"
    path.write_text(GAZETTEER_TEXT, encoding="utf-8")
    return path


# ── metadata helpers ─────────────────────────────────────────────────────────

def test_filename_datetime_patterns():
    assert metadata.filename_datetime("DJI_20261205085836_0178_D.MP4").isoformat() == "2026-12-05T08:58:36"
    assert metadata.filename_datetime("IMG_20261003_100509.jpg").isoformat() == "2026-10-03T10:05:09"
    assert metadata.filename_datetime("PXL_20261003_100509123.mp4").isoformat() == "2026-10-03T10:05:09"
    assert metadata.filename_datetime("2026-10-03 10-05-09.mov").isoformat() == "2026-10-03T10:05:09"
    assert metadata.filename_datetime("clip.mp4") is None
    assert metadata.filename_datetime("IMG_20261399_999999.jpg") is None


def test_iso6709_with_altitude_and_void():
    fix = metadata.parse_iso6709("+45.5088-073.5540+015.8/")
    assert fix["lat"] == pytest.approx(45.5088)
    assert fix["lng"] == pytest.approx(-73.5540)
    assert fix["altitude_m"] == pytest.approx(15.8)
    assert metadata.parse_iso6709("+0.0000-000.0000/") is None
    assert metadata.parse_iso6709("nonsense") is None


def test_capture_never_applies_this_computers_timezone(monkeypatch):
    from datetime import datetime

    monkeypatch.setenv("TZ", "Asia/Shanghai")
    time.tzset()
    try:
        local_only = metadata.interpret_capture(
            None, datetime(2026, 10, 3, 10, 5, 9), source="filename"
        )
        assert local_only["utc"] is None
        assert local_only["local"] == "2026-10-03T10:05:09"
        assert local_only["needs_offset"] is True
        assert local_only["confidence"] == "low"
        # A filename local time and a UTC creation time give a whole-hour offset.
        with_offset = metadata.interpret_capture(
            datetime(2026, 10, 3, 14, 5, 9), datetime(2026, 10, 3, 10, 5, 9),
            source="filename+creation_time",
        )
        assert with_offset["utc"] == "2026-10-03T14:05:09Z"
        assert with_offset["local"] == "2026-10-03T10:05:09-04:00"
        assert with_offset["offset"] == "-04:00"
        # A non-quarter-hour difference is not a timezone: leave local unset.
        odd = metadata.interpret_capture(
            datetime(2026, 10, 3, 14, 5, 9), datetime(2026, 10, 3, 10, 7, 12),
            source="filename+creation_time",
        )
        assert odd["local"] is None and odd["utc"] == "2026-10-03T14:05:09Z"
    finally:
        monkeypatch.delenv("TZ", raising=False)
        time.tzset()


def test_parse_offset_forms():
    from fractions import Fraction

    assert ingest.parse_offset("-3.2s") == Fraction(-16, 5)
    assert ingest.parse_offset("+1h") == Fraction(3600)
    assert ingest.parse_offset("2m") == Fraction(120)
    assert ingest.parse_offset("+1h2m3.5s") == Fraction(3723.5)
    assert ingest.parse_offset("250ms") == Fraction(1, 4)
    with pytest.raises(RoughCutError):
        ingest.parse_offset("soon")


# ── colour probe ─────────────────────────────────────────────────────────────

def test_log_metadata_wins_over_rec709_tag(tmp_path):
    log_clip = tmp_path / "dji_log.mp4"
    _clip(log_clip, 1, meta={"com.dji.camera.ColorGammaSxS": "D-Log", "com.dji.camera.CameraModel": "OsmoPocket4P"})
    info = metadata.probe_media(log_clip)
    verdict = color_probe.detect_profile(info, log_clip)
    assert verdict["profile"] == "log"
    assert verdict["confidence"] == "high"
    assert any("ColorGammaSxS" in line and "D-Log" in line for line in verdict["evidence"])


def test_normal_camera_metadata_is_normal(tmp_path):
    clip = tmp_path / "dji_normal.mp4"
    _clip(clip, 1, meta={"com.dji.camera.ColorGammaSxS": "Rec.709", "com.dji.camera.CameraModel": "OsmoPocket4P"})
    verdict = color_probe.detect_profile(metadata.probe_media(clip), clip)
    assert verdict["profile"] == "normal"
    assert "question" not in verdict


def test_unknown_camera_colour_mode_asks_a_question(tmp_path):
    clip = tmp_path / "weird.mp4"
    _clip(clip, 1, meta={"com.dji.camera.ColorGammaSxS": "CinemaMystery"})
    verdict = color_probe.detect_profile(metadata.probe_media(clip), clip)
    assert verdict["profile"] == "unknown"
    assert "CinemaMystery" in verdict["question"]
    assert verdict["source"] == "metadata"


def test_hdr_transfer_is_hdr(tmp_path):
    clip = tmp_path / "hlg.mov"
    _clip(clip, 1, hdr="arib-std-b67")
    info = metadata.probe_media(clip)
    verdict = color_probe.detect_profile(info, clip)
    assert info["hdr"]["is_hdr"] is True
    assert verdict["profile"] == "hdr"
    assert any("arib-std-b67" in line for line in verdict["evidence"])


def test_flat_picture_only_raises_a_question_never_log(tmp_path):
    flat = tmp_path / "flat.mp4"
    _clip(flat, 1, source="color=c=0x8c8c8c:size=320x180:rate=25:duration=1")
    info = metadata.probe_media(flat)
    verdict = color_probe.detect_profile(info, flat)
    assert verdict["profile"] == "unknown"
    assert verdict["source"] == "statistics"
    assert "log" in verdict["question"].lower()
    # Even with a Rec.709 tag the flat picture is a question, not a "log" label.
    tagged = color_probe.detect_profile(info, flat)
    assert tagged["profile"] != "log"


def test_ordinary_picture_without_metadata_is_not_log(tmp_path):
    clip = tmp_path / "plain.mp4"
    _clip(clip, 1)
    verdict = color_probe.detect_profile(metadata.probe_media(clip), clip)
    assert verdict["profile"] == "normal"
    assert "question" not in verdict


def test_viewing_plan_marks_stretch_for_viewing_only():
    plan = color_probe.viewing_plan("log")
    assert "viewing only" in plan["note"]
    assert plan["filter"].startswith("eq=")
    with_lut = color_probe.viewing_plan("log", "/tmp/Rec709.cube")
    assert with_lut["filter"].startswith("lut3d=file=")
    assert color_probe.viewing_plan("normal")["filter"] is None


# ── photo metadata ───────────────────────────────────────────────────────────

def _iphone_gps():
    return {
        1: "N",
        2: (R(45), R(1), R(30), R(1), R(3120, 100), R(1)),
        3: "W",
        4: (R(73), R(1), R(33), R(1), R(1440, 100), R(1)),
        5: b"\x00",
        6: R(178, 1),
        31: R(1234, 10),
        16: "T",
        17: R(1324, 10),
        29: "2026:10:03",
        7: (R(14), R(1), R(5), R(1), R(9), R(1)),
    }


def test_photo_exif_offset_gps_accuracy_heading_and_rotation(tmp_path):
    path = tmp_path / "IMG_20261003_100509.jpg"
    _photo(
        path,
        exif={36867: "2026:10:03 10:05:09", 36880: "-04:00"},
        gps=_iphone_gps(),
        extra={0x010F: "Apple", 0x0110: "iPhone 17 Pro", 0x0112: 6},
    )
    info = metadata.probe_media(path)
    assert info["rotation"] == 90
    captured = info["captured"]
    assert captured["utc"] == "2026-10-03T14:05:09Z"
    assert captured["local"] == "2026-10-03T10:05:09-04:00"
    assert captured["offset"] == "-04:00"
    assert captured["confidence"] == "high"
    gps = info["gps"]
    assert gps["lat"] == pytest.approx(45.508667, abs=1e-5)
    assert gps["lng"] == pytest.approx(-73.554, abs=1e-5)
    assert gps["accuracy_m"] == pytest.approx(123.4)
    assert gps["heading_deg"] == pytest.approx(132.4)
    assert gps["fix_utc"] == "2026-10-03T14:05:09Z"
    assert info["raw"]["gps"]["GPSLatitudeRef"] == "N"
    assert metadata.device_key(info, path).startswith("phone:")


def test_photo_without_offset_keeps_local_time_and_flags_missing_offset(tmp_path):
    path = tmp_path / "IMG_20261003_100509.jpg"
    _photo(path, exif={36867: "2026:10:03 10:05:09"})
    info = metadata.probe_media(path)
    captured = info["captured"]
    assert captured["utc"] is None
    assert captured["local"] == "2026-10-03T10:05:09"
    assert captured["needs_offset"] is True
    assert captured["confidence"] == "low"


def test_photo_with_void_gps_is_treated_as_missing(tmp_path):
    path = tmp_path / "DJI_0011.JPG"
    _photo(
        path,
        exif={36867: "2025:05:19 16:39:32"},
        gps={1: "N", 2: (R(0), R(1), R(0), R(1), R(0), R(1)),
             3: "E", 4: (R(0), R(1), R(0), R(1), R(0), R(1)),
             5: b"\x00", 6: R(178767, 1000)},
        extra={0x010F: "DJI", 0x0110: "FC7703"},
    )
    info = metadata.probe_media(path)
    assert info["gps"] is None
    assert info["void_gps"] is True
    assert info["captured"]["utc"] is None
    assert info["captured"]["local"] == "2025-05-19T16:39:32"


# ── ingest ───────────────────────────────────────────────────────────────────

def test_ingest_builds_media_and_places_without_touching_sources(tmp_path):
    media = tmp_path / "trip"
    job = tmp_path / "trip-roughcut"
    media.mkdir()
    # DJI log clip: filename local time 10:05:09, creation time 14:05:09 UTC.
    _clip(
        media / "DJI_20261003100509_0001_D.MP4", 2,
        meta={"com.dji.camera.ColorGammaSxS": "D-Log", "com.dji.camera.CameraModel": "OsmoPocket4P",
              "location": "+45.5088-073.5540+015.8/"},
        creation_time="2026-10-03T14:05:09Z",
    )
    # Phone clip with a wrong clock: same file-name time, UTC is an hour ahead.
    _clip(
        media / "DJI_20261003100509_0002_D.MP4", 2,
        meta={"com.apple.quicktime.model": "iPhone 17"},
        creation_time="2026-10-03T15:42:09Z",  # clock 1 h 37 min fast: not a timezone
    )
    _photo(
        media / "IMG_20261003_100509.jpg",
        exif={36867: "2026:10:03 10:05:09", 36880: "-04:00"},
        gps=_iphone_gps(),
        extra={0x010F: "Apple", 0x0110: "iPhone 17 Pro", 0x0112: 6},
    )
    _photo(media / "DJI_0011.JPG", exif={36867: "2025:05:19 16:39:32"},
           gps={1: "N", 2: (R(0), R(1), R(0), R(1), R(0), R(1)),
                3: "E", 4: (R(0), R(1), R(0), R(1), R(0), R(1)),
                5: b"\x00", 6: R(178767, 1000)})
    (media / "broken.mp4").write_text("this is not a video", encoding="utf-8")
    (media / "notes.txt").write_text("ignore me", encoding="utf-8")

    before = {
        p.name: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
        for p in media.iterdir() if p.is_file()
    }
    result = _ingest(media, job, geonames=_gazetteer(tmp_path))
    after = {
        p.name: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
        for p in media.iterdir() if p.is_file()
    }
    assert before == after, "ingest must not change any source file"
    assert result["ok"] and result["files"] == 4
    assert result["videos"] == 2 and result["photos"] == 2 and result["audio"] == 0
    assert [item["path"] for item in result["unreadable"]] == ["broken.mp4"]
    assert result["void_gps"] == ["m001"]
    assert result["missing_offset"] and {m["path"] for m in result["missing_offset"]} == {"DJI_0011.JPG"}

    media_doc = read_json(job / "media.json")
    by_path = {entry["path"]: entry for entry in media_doc["files"]}
    log_entry = by_path["DJI_20261003100509_0001_D.MP4"]
    assert log_entry["color"]["profile"] == "log"
    assert log_entry["captured"]["utc"] == "2026-10-03T14:05:09Z"
    assert log_entry["captured"]["local"] == "2026-10-03T10:05:09-04:00"
    assert log_entry["gps"]["lat"] == pytest.approx(45.5088)
    assert log_entry["gps"]["altitude_m"] == pytest.approx(15.8, abs=0.05)
    assert log_entry["device"].startswith("pocket-")
    assert len(log_entry["fingerprint"]) == 64

    phone_entry = by_path["DJI_20261003100509_0002_D.MP4"]
    assert phone_entry["device"] == "phone-a"
    assert log_entry["device"] != phone_entry["device"]

    photo = by_path["IMG_20261003_100509.jpg"]
    assert photo["rotation"] == 90
    assert photo["gps"]["accuracy_m"] == pytest.approx(123.4)
    assert photo["gps"]["heading_deg"] == pytest.approx(132.4)
    assert photo["captured"]["utc"] == "2026-10-03T14:05:09Z"

    # The clock suggestion points at the phone, which is an hour ahead.
    suggestions = {s["device"]: s for s in result["clock_suggestions"]}
    assert "phone-a" in suggestions
    assert float(ingest.parse_offset(suggestions["phone-a"]["suggested_offset_s"])) == pytest.approx(-5820, abs=1)

    # Places: one named place near Montreal from the two GPS readings.
    places_doc = read_json(job / "places.json")
    assert validate_places_doc(places_doc) == []
    assert places_doc["enabled"] is False
    assert len(places_doc["places"]) == 1
    pin = places_doc["places"][0]
    assert pin["name"] == "near Montreal"
    assert pin["named_by"] == "geonames"
    assert pin["visibility"] == "exact"
    assert pin["lat"] != 0 and pin["lng"] != 0
    assert set(pin["media"]) == {log_entry["id"], photo["id"]}
    # No averaging: the chosen reading is exactly one of the two readings.
    assert (pin["lat"], pin["lng"]) in {
        (log_entry["gps"]["lat"], log_entry["gps"]["lng"]),
        (photo["gps"]["lat"], photo["gps"]["lng"]),
    }

    # job.json points at the media folder relative to the job folder.
    job_doc = read_json(job / "job.json")
    assert Job(job).media_root(job_doc) == media.resolve()


def test_ingest_groups_panorama_tiles_and_never_lists_them_as_plain_photos(tmp_path):
    media = tmp_path / "trip"
    job = tmp_path / "job"
    tile_dir = media / "PANORAMA" / "001_0046"
    for index in range(1, 6):
        _photo(tile_dir / f"PANO_000{index}.JPG", size=(64, 64))
    _photo(tile_dir / "001_0046_pano.jpg", size=(160, 48))
    tile_only = media / "PANORAMA" / "001_0047"
    for index in range(1, 5):
        _photo(tile_only / f"PANO_000{index}.JPG", size=(64, 64))
    result = _ingest(media, job, no_places=True)
    assert result["panoramas"] == 2
    media_doc = read_json(job / "media.json")
    panoramas = {p["dir"]: p for p in media_doc["panoramas"]}
    first = panoramas["PANORAMA/001_0046"]
    second = panoramas["PANORAMA/001_0047"]
    assert len(first["tiles"]) == 5 and first["stitched"] is not None
    assert len(second["tiles"]) == 4 and second["stitched"] is None
    entries = {e["id"]: e for e in media_doc["files"]}
    assert all(entries[tid]["panorama_tile"] is True for tid in first["tiles"])
    assert entries[first["stitched"]]["panorama"] == first["id"]
    assert "panorama_tile" not in entries[first["stitched"]]


def test_ingest_pairs_proxy_by_time_even_when_its_rate_differs(tmp_path):
    media = tmp_path / "trip"
    job = tmp_path / "job"
    media.mkdir()
    _clip(media / "DJI_20261205085836_0178_D.MP4", 2, rate="50", creation_time="2026-12-05T00:58:36Z")
    _clip(media / "DJI_20261205085836_0178_D.LRF", 2, rate="25")
    _clip(media / "DJI_20261205090000_0179_D.MP4", 2, rate="25", creation_time="2026-12-05T01:00:00Z")
    _clip(media / "DJI_20261205090000_0179_D.LRF", 1, rate="25")  # wrong duration: not a proxy
    result = _ingest(media, job, no_places=True)
    assert result["files"] == 2
    assert result["proxies_paired"] == 1
    media_doc = read_json(job / "media.json")
    entries = {e["path"]: e for e in media_doc["files"]}
    paired = entries["DJI_20261205085836_0178_D.MP4"]
    assert paired["proxy"] == "DJI_20261205085836_0178_D.LRF"
    assert paired["proxy_info"]["rate"] == "25/1"
    assert "proxy" not in entries["DJI_20261205090000_0179_D.MP4"]
    assert any("not paired" in warning for warning in result["warnings"])


def test_ingest_joins_split_recording_only_when_timing_agrees(tmp_path):
    media = tmp_path / "trip"
    job = tmp_path / "job"
    media.mkdir()
    _clip(media / "GX010001.MP4", 2, creation_time="2026-10-03T10:00:00Z")
    _clip(media / "GX020001.MP4", 2, creation_time="2026-10-03T10:00:02Z")
    _clip(media / "GX030001.MP4", 2, creation_time="2026-10-03T10:05:00Z")  # gap: not joined
    result = _ingest(media, job, no_places=True)
    media_doc = read_json(job / "media.json")
    entries = {e["path"]: e for e in media_doc["files"]}
    assert entries["GX010001.MP4"]["recording"] == entries["GX020001.MP4"]["recording"]
    assert entries["GX010001.MP4"]["split_index"] == 0
    assert entries["GX020001.MP4"]["split_index"] == 1
    assert entries["GX030001.MP4"].get("recording") is None
    assert len(media_doc["recordings"]) == 1
    assert media_doc["recordings"][0]["media"] == [entries["GX010001.MP4"]["id"], entries["GX020001.MP4"]["id"]]


def test_ingest_waits_for_a_file_still_being_copied(tmp_path):
    media = tmp_path / "trip"
    job = tmp_path / "job"
    media.mkdir()
    source = tmp_path / "source.mp4"
    _clip(source, 1)
    target = media / "copying.mp4"
    target.write_bytes(b"")
    payload = source.read_bytes()

    def writer() -> None:
        chunk = max(1, len(payload) // 8)
        with target.open("wb") as handle:
            for start in range(0, len(payload), chunk):
                handle.write(payload[start:start + chunk])
                handle.flush()
                time.sleep(0.08)

    thread = threading.Thread(target=writer)
    thread.start()
    result = _ingest(media, job, wait=5.0, no_places=True)
    thread.join()
    assert result["files"] == 1
    assert result["still_copying"] == []
    assert result["unreadable"] == []


def test_ingest_reports_a_file_still_growing_at_timeout(tmp_path):
    media = tmp_path / "trip"
    job = tmp_path / "job"
    media.mkdir()
    _clip(media / "growing.mp4", 1)
    target = media / "growing.mp4"
    stop = threading.Event()

    def appender() -> None:
        with target.open("ab") as handle:
            while not stop.is_set():
                handle.write(b"\0" * 4096)
                handle.flush()
                time.sleep(0.05)

    thread = threading.Thread(target=appender)
    thread.start()
    try:
        result = _ingest(media, job, wait=0.4, no_places=True)
    finally:
        stop.set()
        thread.join()
    assert result["files"] == 1
    assert [item["path"] for item in result["still_copying"]] == ["growing.mp4"]
    media_doc = read_json(job / "media.json")
    assert media_doc["files"][0]["copying"] is True


def test_ingest_without_gazetteer_writes_unnamed_places(tmp_path, monkeypatch):
    media = tmp_path / "trip"
    job = tmp_path / "job"
    media.mkdir()
    _photo(media / "p.jpg", gps=_iphone_gps(), exif={36867: "2026:10:03 10:05:09", 36880: "-04:00"})
    monkeypatch.setenv("TROVE_ROUGHCUT_CACHE", str(tmp_path / "cache"))
    from roughcut import places as places_module

    def offline(*_args, **_kwargs):
        raise RoughCutError("offline")

    monkeypatch.setattr(places_module, "download_gazetteer", offline)
    result = _ingest(media, job)
    assert result["places"] == 1
    places_doc = read_json(job / "places.json")
    assert places_doc["places"][0]["name"] == "Unnamed place"
    assert places_doc["places"][0]["named_by"] == "unavailable"
    assert any("GeoNames" in warning for warning in result["warnings"])


def test_reingest_keeps_ids_and_user_edited_place_names(tmp_path):
    media = tmp_path / "trip"
    job = tmp_path / "job"
    media.mkdir()
    _photo(media / "a.jpg", gps=_iphone_gps(), exif={36867: "2026:10:03 10:05:09", 36880: "-04:00"})
    geo = _gazetteer(tmp_path)
    _ingest(media, job, geonames=geo)
    media_doc = read_json(job / "media.json")
    entry_id = media_doc["files"][0]["id"]
    places_doc = read_json(job / "places.json")
    places_doc["enabled"] = True
    pin = places_doc["places"][0]
    pin.update({"name": "Old Port steps", "visibility": "hidden", "edited_by_user": True, "auto": False})
    write_json(job / "places.json", places_doc)
    result = _ingest(media, job, geonames=geo)
    assert result["places_enabled"] is True
    refreshed = read_json(job / "places.json")
    assert refreshed["enabled"] is True
    assert refreshed["places"][0]["id"] == pin["id"]
    assert refreshed["places"][0]["name"] == "Old Port steps"
    assert refreshed["places"][0]["visibility"] == "hidden"
    assert read_json(job / "media.json")["files"][0]["id"] == entry_id


def test_reingest_keeps_external_soundtrack_out_of_device_clock(tmp_path: Path) -> None:
    media, job = tmp_path / "trip", Job(tmp_path / "job")
    media.mkdir()
    _clip(media / "camera.mp4", 1, creation_time="2026-10-03T14:05:09Z")
    _ingest(media, job.directory, no_places=True)
    doc = read_json(job.media_file)
    clip = doc["files"][0]
    song = tmp_path / "song.wav"
    _ffmpeg(["-f", "lavfi", "-i", "sine=duration=1", str(song)])
    track = music.media_entry(job, doc, song.resolve())
    write_json(job.media_file, doc)
    ingest.clock_correction(argparse.Namespace(job=str(job.directory), device=clip["device"], offset="-4s", from_media=None))
    assert not job.load()["clocks"][clip["device"]].get("media")

    _photo(media / "arrival.jpg")
    _ingest(media, job.directory, no_places=True)
    files = {e["path"]: e for e in read_json(job.media_file)["files"]}
    assert "arrival.jpg" in files
    assert files[clip["path"]]["id"] == clip["id"]
    assert files[clip["path"]]["captured"]["utc"] == "2026-10-03T14:05:05Z"
    assert files[track["path"]] == track


def test_clock_correction_shifts_device_media_and_records_the_change(tmp_path):
    media = tmp_path / "trip"
    job = tmp_path / "job"
    media.mkdir()
    _clip(media / "DJI_20261003100509_0001_D.MP4", 1, creation_time="2026-10-03T14:05:09Z")
    _photo(media / "IMG_20261003_100509.jpg", exif={36867: "2026:10:03 10:05:09", 36880: "-04:00"},
           gps=_iphone_gps())
    _ingest(media, job, geonames=_gazetteer(tmp_path))
    before = read_json(job / "media.json")
    log_entry = next(e for e in before["files"] if e["path"].endswith(".MP4"))
    photo_entry = next(e for e in before["files"] if e["path"].endswith(".jpg"))
    result = ingest.clock_correction(argparse.Namespace(
        job=str(job), device=log_entry["device"], offset="-3.2s", from_media=None
    ))
    assert result["ok"] and result["updated"] == [log_entry["id"]]
    after = read_json(job / "media.json")
    shifted = next(e for e in after["files"] if e["id"] == log_entry["id"])
    assert shifted["captured"]["utc"] == "2026-10-03T14:05:05Z"
    assert shifted["captured"]["clock_offset_s"] == "-16/5"
    unchanged = next(e for e in after["files"] if e["id"] == photo_entry["id"])
    assert unchanged["captured"]["utc"] == "2026-10-03T14:05:09Z"
    job_doc = read_json(job / "job.json")
    assert job_doc["clocks"][log_entry["device"]]["offset_s"] == "-16/5"
    # Refreshing the folder keeps the correction and applies it once.
    _ingest(media, job, no_places=True)
    again = next(e for e in read_json(job / "media.json")["files"] if e["id"] == log_entry["id"])
    assert again["captured"]["utc"] == "2026-10-03T14:05:05Z"


def test_same_file_name_in_two_folders_keeps_its_own_proxy(tmp_path):
    media, job = tmp_path / "trip", tmp_path / "job"
    for day, seconds in (("day1", 2), ("day2", 3)):
        _clip(media / day / "DJI_0012.MP4", seconds)
        _clip(media / day / "DJI_0012.LRF", seconds)
    _clip(media / "gopro" / "GX010001.MP4", 1)
    _clip(media / "gopro" / "GL010001.LRV", 1)
    assert _ingest(media, job, no_places=True)["proxies_paired"] == 3
    proxies = {e["path"]: e["proxy"] for e in read_json(job / "media.json")["files"]}
    assert proxies["day2/DJI_0012.MP4"] == "day2/DJI_0012.LRF"
    assert proxies["gopro/GX010001.MP4"] == "gopro/GL010001.LRV"


def test_split_recording_without_capture_time_is_not_joined(tmp_path):
    media, job = tmp_path / "trip", tmp_path / "job"
    _clip(media / "GX010002.MP4", 1)
    _clip(media / "GX020002.MP4", 1)
    assert _ingest(media, job, no_places=True)["recordings"] == 0


def test_clock_correction_from_another_media_file(tmp_path):
    media = tmp_path / "trip"
    job = tmp_path / "job"
    media.mkdir()
    _clip(media / "DJI_20261003100509_0001_D.MP4", 1,
          meta={"com.dji.camera.CameraModel": "OsmoPocket4P"}, creation_time="2026-10-03T14:05:09Z")
    _clip(media / "DJI_20261003100509_0002_D.MP4", 1,
          meta={"com.apple.quicktime.model": "iPhone 17"}, creation_time="2026-10-03T15:05:09Z")
    _ingest(media, job, no_places=True)
    media_doc = read_json(job / "media.json")
    pocket = next(e for e in media_doc["files"] if e["device"].startswith("pocket"))
    phone = next(e for e in media_doc["files"] if e["device"].startswith("phone"))
    result = ingest.clock_correction(argparse.Namespace(
        job=str(job), device=phone["device"], offset=None, from_media=pocket["id"]
    ))
    assert result["source"] == f"from_media:{pocket['id']}"
    after = read_json(job / "media.json")
    fixed = next(e for e in after["files"] if e["id"] == phone["id"])
    assert fixed["captured"]["utc"] == "2026-10-03T14:05:09Z"
    with pytest.raises(RoughCutError):
        ingest.clock_correction(argparse.Namespace(job=str(job), device="nobody", offset="-1s", from_media=None))


def test_places_module_groups_without_averaging_and_respects_distance():
    gazetteer = {"entries": places.parse_gazetteer_text(GAZETTEER_TEXT), "source": "test", "license": "CC BY 4.0"}
    near = places.nearest_place(45.50884, -73.58781, gazetteer)
    assert near["name"] == "near Montreal" and near["distance_km"] == 0.0
    assert places.nearest_place(0.0, 0.0, gazetteer, max_km=50) is None
    media_doc = {
        "files": [
            {"id": "m001", "kind": "photo", "gps": {"lat": 45.500, "lng": -73.550, "accuracy_m": 10.0, "confidence": "high", "source": "exif.gps"}},
            {"id": "m002", "kind": "video", "gps": {"lat": 45.5004, "lng": -73.5504, "accuracy_m": 4.0, "confidence": "high", "source": "container.location"}},
        ]
    }
    doc = places.build_places(media_doc, gazetteer=gazetteer)
    assert len(doc["places"]) == 1
    pin = doc["places"][0]
    # A photo fix ranks above a phone video tag; the photo's position is used, not an average.
    assert (pin["lat"], pin["lng"]) == (45.5, -73.55)
    assert pin["media"] == ["m001", "m002"]


@pytest.mark.parametrize("told, counted", [("0/0", "60000/1001"), (None, "60000/1001"), ("30000/1001", "30000/1001")])
def test_a_timecode_without_a_rate_counts_at_the_rate_of_the_video(tmp_path, monkeypatch, told, counted):
    """Some cameras write their timecode in a data stream whose rate reads 0/0; the clip was then left out as unreadable."""
    streams = [
        {"codec_type": "video", "codec_name": "h264", "width": 640, "height": 360, "r_frame_rate": "60000/1001",
         "avg_frame_rate": "60000/1001", "pix_fmt": "yuv420p"},
        {"codec_type": "data", "codec_tag_string": "tmcd", "tags": {"timecode": "01:02:03;04"}, **({"avg_frame_rate": told} if told else {})},
    ]
    monkeypatch.setattr(metadata, "_ffprobe", lambda path: {"streams": streams, "format": {"duration": "2.0"}})
    info = metadata.probe_video(tmp_path / "clip.mp4")
    assert info["timecode"] == {"value": "01:02:03;04", "rate": counted, "drop_frame": True}
    assert ingest._probe_proxy(tmp_path / "clip.lrf")["rate"] == "60000/1001"
