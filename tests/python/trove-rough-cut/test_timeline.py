"""Timeline contract: exact time arithmetic, timecodes and schema validation."""
from __future__ import annotations

import copy
from fractions import Fraction

import pytest

from fixture_builder import LENGTH_FRAMES, TIMELINE_RATE, build_fixture
from roughcut.common import (
    SchemaError,
    format_timecode,
    frac_str,
    parse_fraction,
    parse_rate,
    parse_time_value,
    parse_timecode,
    round_frames,
    snap_to_frame,
)
from roughcut.timeline import (
    all_ids,
    new_id,
    timeline_length_frames,
    validate_color_doc,
    validate_media_doc,
    validate_music_doc,
    validate_places_doc,
    validate_sync_doc,
    validate_timeline_doc,
)


@pytest.fixture(scope="module")
def fixture(tmp_path_factory):
    return build_fixture(tmp_path_factory.mktemp("timeline-fixture"))


def test_exact_fractions_and_rates():
    assert parse_fraction("30000/1001") == Fraction(30000, 1001)
    assert frac_str(Fraction(372, 30)) == "62/5"
    assert parse_rate("29.97") == Fraction(30000, 1001)
    assert parse_rate("23.976") == Fraction(24000, 1001)
    assert parse_rate("59.94") == Fraction(60000, 1001)
    assert parse_rate("25") == Fraction(25, 1)
    assert parse_rate("30") == Fraction(30000, 1001)
    with pytest.raises(ValueError):
        parse_fraction(0.1)  # floats are not exact schema fields
    with pytest.raises(ValueError):
        parse_rate("0")


@pytest.mark.parametrize(
    "rate, drop, frames",
    [
        (Fraction(30000, 1001), True, 0),
        (Fraction(30000, 1001), True, 1799),
        (Fraction(30000, 1001), True, 1800),
        (Fraction(30000, 1001), True, 108002),
        (Fraction(30000, 1001), False, 123456),
        (Fraction(60000, 1001), True, 3598),
        (Fraction(60000, 1001), True, 3600),
        (Fraction(24000, 1001), False, 86400),
        (Fraction(25, 1), False, 22500),
    ],
)
def test_timecode_round_trip(rate, drop, frames):
    text = format_timecode(frames, rate, drop_frame=drop)
    assert parse_timecode(text, rate) == frames


def test_drop_frame_skips_numbers():
    rate = Fraction(30000, 1001)
    # 00:01:00;02 is the first frame after the skipped 00:01:00;00 and ;01.
    assert format_timecode(1800, rate, drop_frame=True) == "00:01:00;02"
    assert format_timecode(1799, rate, drop_frame=True) == "00:00:59;29"
    assert format_timecode(1802, rate, drop_frame=True) == "00:01:00;04"
    # Every tenth minute is not dropped.
    assert format_timecode(17982, rate, drop_frame=True) == "00:10:00;00"
    assert parse_timecode("01:00:00;02", rate) == 107894


def test_typed_times_and_snapping():
    rate = Fraction(30000, 1001)
    assert parse_time_value("4.8", rate) == Fraction(24, 5)
    assert parse_time_value("00:00:36.500", rate) == Fraction(365, 10)
    assert parse_time_value("00:00:36;12", rate) == Fraction(parse_timecode("00:00:36;12", rate)) / rate
    snapped = snap_to_frame(Fraction(124, 10), rate)
    assert snapped == Fraction(round_frames(Fraction(124, 10), rate)) / rate
    assert round_frames(Fraction(1, 100), rate) == 0


def test_fixture_documents_are_valid(fixture):
    assert validate_media_doc(fixture["media_doc"]) == []
    assert validate_timeline_doc(fixture["timeline"], media=fixture["media_doc"]) == []
    assert timeline_length_frames(fixture["timeline"]) == LENGTH_FRAMES


def test_three_clocks_stay_in_separate_fields(fixture):
    item = fixture["timeline"]["tracks"][0]["items"][2]
    assert item["at"] == 180 and item["frames"] == 120  # programme time, whole frames
    assert item["in"] == "10/1"  # source time, exact fraction
    media = next(f for f in fixture["media_doc"]["files"] if f["id"] == item["media"])
    assert media["captured"]["utc"].startswith("2026-10-03T14:02:00")  # capture time
    assert media["timecode"]["value"] == "01:00:00;02"  # never the time of day


def _errors(timeline, media=None, places=None):
    return validate_timeline_doc(timeline, media=media, places=places)


def test_rejects_overlap_on_a_track(fixture):
    doc = copy.deepcopy(fixture["timeline"])
    doc["tracks"][0]["items"][1]["at"] = 89
    errors = _errors(doc, fixture["media_doc"])
    assert any("overlapping" in e for e in errors)


def test_rejects_unknown_media(fixture):
    doc = copy.deepcopy(fixture["timeline"])
    doc["tracks"][0]["items"][0]["media"] = "m_missing"
    errors = _errors(doc, fixture["media_doc"])
    assert any("unknown media" in e for e in errors)


def test_rejects_range_past_end_of_file(fixture):
    doc = copy.deepcopy(fixture["timeline"])
    doc["tracks"][0]["items"][0]["in"] = "9/1"  # 10 s clip, 90 frames = 3 s
    errors = _errors(doc, fixture["media_doc"])
    assert any("past the end" in e for e in errors)


def test_allows_rounding_within_half_a_timeline_frame(fixture):
    doc = copy.deepcopy(fixture["timeline"])
    # clip 2997 is 20 s; in 17 s + 120 frames (4.004 s) = 21.004 s, more than half a frame past.
    doc["tracks"][0]["items"][2]["in"] = "17/1"
    assert any("past the end" in e for e in _errors(doc, fixture["media_doc"]))
    doc["tracks"][0]["items"][2]["in"] = "16/1"  # 20.004 s: within half a frame of the end
    assert _errors(doc, fixture["media_doc"]) == []


def test_rejects_non_whole_frames_and_bad_types(fixture):
    doc = copy.deepcopy(fixture["timeline"])
    doc["tracks"][0]["items"][0]["frames"] = 90.5
    doc["tracks"][0]["items"][1]["type"] = "video"
    errors = _errors(doc, fixture["media_doc"])
    assert any("whole number of frames" in e for e in errors)
    assert any("must be one of" in e for e in errors)


def test_rejects_duplicate_ids_and_unknown_scene(fixture):
    doc = copy.deepcopy(fixture["timeline"])
    doc["tracks"][0]["items"][1]["id"] = "s001"
    doc["tracks"][0]["items"][0]["scene"] = "sc999"
    errors = _errors(doc, fixture["media_doc"])
    assert any("duplicate item id" in e for e in errors)
    assert any("unknown scene" in e for e in errors)


def test_rejects_dissolve_longer_than_neighbours(fixture):
    doc = copy.deepcopy(fixture["timeline"])
    doc["tracks"][0]["items"][1]["transition"] = {"kind": "dissolve", "frames": 200}
    errors = _errors(doc, fixture["media_doc"])
    assert any("longer than" in e for e in errors)


def test_rejects_first_item_dissolve_and_bad_schema(fixture):
    doc = copy.deepcopy(fixture["timeline"])
    doc["tracks"][0]["items"][0]["transition"] = {"kind": "dissolve", "frames": 10}
    doc["schema"] = 2
    errors = _errors(doc, fixture["media_doc"])
    assert any("previous item" in e for e in errors)
    assert any("schema must be 1" in e for e in errors)


def test_rejects_void_gps_and_absolute_paths(fixture):
    media = copy.deepcopy(fixture["media_doc"])
    media["files"][0]["gps"] = {"lat": 0, "lng": 0}
    media["files"][1]["path"] = "/Users/someone/clip.mp4"
    errors = validate_media_doc(media)
    assert any("0,0 is treated as missing" in e for e in errors)
    assert any("relative to the media root" in e for e in errors)


def test_other_documents_validate():
    assert validate_places_doc({
        "schema": 1, "enabled": True,
        "places": [{"id": "p03", "name": "Old Port, Montreal", "lat": 45.5088412, "lng": -73.5540017,
                    "altitude_m": 47.1, "accuracy_m": 4.7, "heading_deg": 218.3,
                    "fix_utc": "2026-10-03T14:05:08Z",
                    "source": {"media": "m019", "field": "exif.gps"},
                    "confidence": "high", "visibility": "exact", "media": ["m014", "m019"]}],
    }) == []
    assert any("visibility" in e for e in validate_places_doc({
        "schema": 1, "enabled": True,
        "places": [{"id": "p03", "name": "X", "lat": 1, "lng": 2, "visibility": "secret"}],
    }))
    assert validate_sync_doc({
        "schema": 1,
        "cameras": [{"id": "cam-a", "status": "verified", "offset_s": "0/1", "drift_ppm": 0.0},
                    {"id": "cam-b", "status": "unsynced", "offset_s": None}],
    }) == []
    assert validate_music_doc({
        "schema": 1, "track": "broll/song.mp3", "mode": "key-moments",
        "beats": [{"t": "1/2"}, {"t": "3/2"}],
    }) == []
    assert validate_color_doc({
        "schema": 1, "enabled": True,
        "look": {"lut": "looks/soft.cube", "strength": 0.6},
        "groups": [{"id": "pocket-log", "convert": "luts/dlog.cube", "trim": {}}],
        "shots": {"s014": {"group": "pocket-log", "exposure": 0.2}},
    }) == []


def test_ids_are_never_reused(fixture):
    ids = all_ids(fixture["timeline"])
    assert new_id("s", ids) == "s012"
    assert new_id("r", ids) == "r002"
    assert new_id("p", ids) == "p002"


def test_schema_error_lists_every_problem():
    with pytest.raises(SchemaError) as caught:
        from roughcut.timeline import validate_timeline

        validate_timeline({"schema": 1})
    assert len(caught.value.errors) >= 2
