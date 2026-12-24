"""OTIO and Premiere XML export, round-trip comparison and loss reports."""
from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree

import pytest

from fixture_builder import LENGTH_FRAMES, TIMELINE_RATE, build_fixture
from roughcut.common import format_timecode, parse_fraction
from roughcut.export_otio import export_file, loss_report, readback
from roughcut.timeline import validate_media_doc, validate_timeline_doc

RATE_SECONDS = float(Fraction(1) / TIMELINE_RATE)  # one timeline frame in seconds
OTIO_TOL = 1.5e-3
XML_TOL = RATE_SECONDS + 2e-3


@pytest.fixture(scope="module")
def fixture(tmp_path_factory):
    return build_fixture(tmp_path_factory.mktemp("export-fixture"))


@pytest.fixture(scope="module")
def exported(fixture, tmp_path_factory):
    out = tmp_path_factory.mktemp("export-out")
    otio = export_file(fixture["timeline"], fixture["media_doc"], fixture["media_root"], out / "otio", "otio")
    xml = export_file(fixture["timeline"], fixture["media_doc"], fixture["media_root"], out / "xml", "premiere")
    return {
        "otio": readback(Path(otio["output"])),
        "xml": readback(Path(xml["output"])),
        "otio_path": Path(otio["output"]),
        "xml_path": Path(xml["output"]),
        "otio_report": otio["report"],
        "xml_report": xml["report"],
    }


def _expected_items(timeline, include_disabled):
    expected = []
    for track in timeline["tracks"]:
        if not include_disabled and not track.get("enabled", True):
            continue
        for item in track["items"]:
            expected.append((track, item))
    return expected


def _find_clip(track, name):
    for entry in track["items"]:
        if entry["kind"] == "Clip" and entry["name"] == name:
            return entry
    raise AssertionError(f"clip {name} not found in track {track['name']!r}")


def _tolerance(kind):
    return OTIO_TOL if kind == "otio" else XML_TOL


@pytest.mark.parametrize("kind", ["otio", "xml"])
def test_every_clip_programme_and_source_range(fixture, exported, kind):
    timeline = fixture["timeline"]
    media = {entry["id"]: entry for entry in fixture["media_doc"]["files"]}
    readback_doc = exported[kind]
    include_disabled = kind == "otio"
    expected_tracks = [t for t in timeline["tracks"] if include_disabled or t.get("enabled", True)]
    # The camera sound track is generated and comes before the music.
    assert len(readback_doc["tracks"]) == len(expected_tracks) + 1
    tracks = readback_doc["tracks"][:-2] + readback_doc["tracks"][-1:]
    tol = _tolerance(kind)
    for track, track_expected in zip(tracks, expected_tracks):
        if kind == "otio":
            assert track["name"] == track_expected["id"]
            assert track["enabled"] == track["metadata"]["roughcut"]["enabled"] == track_expected.get("enabled", True)
        for item in track_expected["items"]:
            clip = _find_clip(track, item["id"])
            expected_start = item["at"] / float(TIMELINE_RATE)
            expected_duration = item["frames"] / float(TIMELINE_RATE)
            assert abs(clip["programme_start_s"] - expected_start) <= tol, (item["id"], clip, expected_start)
            assert abs(clip["duration_s"] - expected_duration) <= tol, (item["id"], clip, expected_duration)
            if item["type"] in ("clip", "broll", "map"):
                expected_in = float(parse_fraction(item["in"]))
                assert abs(clip["source_in_s"] - expected_in) <= tol, (item["id"], clip["source_in_s"], expected_in)
                assert abs(clip["source_duration_s"] - expected_duration) <= tol
                entry = media[item["media"]]
                expected_url = str((fixture["media_root"] / entry["path"]).resolve())
                assert clip["target_url"] == expected_url


def test_drop_frame_timecode_offset_survives(fixture, exported):
    # s003 uses a source with timecode 01:00:00;02; its source in is 10 s from the start of the file.
    for kind in ("otio", "xml"):
        v1 = exported[kind]["tracks"][0]
        clip = _find_clip(v1, "s003")
        assert abs(clip["source_in_s"] - 10.0) <= _tolerance(kind), (kind, clip)


def test_tracks_disabled_angle_and_loss_report(fixture, exported):
    # OTIO keeps the disabled angle on a disabled track; XML leaves it out.
    otio_names = [t["name"] for t in exported["otio"]["tracks"]]
    assert otio_names == ["V1", "V2", "V3", "camera-sound", "A1"]
    assert exported["otio"]["tracks"][2]["metadata"]["roughcut"]["enabled"] is False
    assert [t["kind"] for t in exported["xml"]["tracks"]] == ["Video", "Video", "Audio", "Audio"]
    kinds = {entry["kind"] for entry in exported["xml_report"]["lost"]}
    assert "disabled_track" in kinds
    disabled = [e for e in exported["xml_report"]["lost"] if e["kind"] == "disabled_track"]
    assert disabled[0]["track"] == "V3"
    assert "disabled_track" not in {e["kind"] for e in exported["otio_report"]["lost"]}
    for report in (exported["otio_report"], exported["xml_report"]):
        lost_kinds = {entry["kind"] for entry in report["lost"]}
        assert "photo_move" in lost_kinds  # p001 push-in cannot be an editable OTIO/XML effect
        assert "colour" in lost_kinds  # timeline carries color_hash


@pytest.mark.parametrize("kind", ["otio", "xml"])
def test_every_main_shot_brings_its_own_sound(fixture, exported, kind):
    sound = exported[kind]["tracks"][-2]
    assert sound["kind"] == "Audio" and not [e for e in sound["items"] if e["kind"] == "Transition"]
    shots = [i for i in fixture["timeline"]["tracks"][0]["items"] if i["type"] == "clip"]
    clips = [e for e in sound["items"] if e["kind"] == "Clip"]
    assert [c["name"] for c in clips] == [s["id"] for s in shots]  # no photo, title or b-roll
    for clip, shot in zip(clips, shots):
        assert abs(clip["programme_start_s"] - shot["at"] * RATE_SECONDS) <= _tolerance(kind)
        assert abs(clip["source_in_s"] - float(parse_fraction(shot["in"]))) <= _tolerance(kind)
    assert "sound_fade" in {e["kind"] for e in exported[f"{kind}_report"]["lost"]}


def test_a_silent_cut_gets_no_sound_track(fixture, tmp_path):
    media = {**fixture["media_doc"], "files": [{**e, "has_audio": False} for e in fixture["media_doc"]["files"]]}
    result = export_file(fixture["timeline"], media, fixture["media_root"], tmp_path, "otio")
    assert [t["name"] for t in readback(Path(result["output"]))["tracks"]] == ["V1", "V2", "V3", "A1"]


def test_transitions_markers_titles_and_length(fixture, exported):
    timeline = fixture["timeline"]
    for kind in ("otio", "xml"):
        tol = _tolerance(kind)
        v1 = exported[kind]["tracks"][0]
        transitions = [entry for entry in v1["items"] if entry["kind"] == "Transition"]
        assert len(transitions) == 2
        assert abs(transitions[0]["duration_s"] - 12 / float(TIMELINE_RATE)) <= tol
        assert abs(transitions[1]["duration_s"] - 15 / float(TIMELINE_RATE)) <= tol
        markers = exported[kind]["markers"]
        assert [(m["name"], round(m["at_s"], 3)) for m in markers] == [
            ("Sunset", round(180 / float(TIMELINE_RATE), 3)),
            ("Bar 17", round(900 / float(TIMELINE_RATE), 3)),
        ]
        title = _find_clip(v1, "t001")
        assert abs(title["duration_s"] - 60 / float(TIMELINE_RATE)) <= tol
        # Total length: the last clip on V1 ends at LENGTH_FRAMES.
        last = _find_clip(v1, "s011")
        end = last["programme_start_s"] + last["duration_s"]
        assert abs(end - LENGTH_FRAMES / float(TIMELINE_RATE)) <= tol
        # The photo keeps its exact length in both formats.
        photo = _find_clip(v1, "p001")
        assert abs(photo["duration_s"] - 90 / float(TIMELINE_RATE)) <= tol


def test_otio_keeps_item_metadata_and_title_text(exported):
    v1 = exported["otio"]["tracks"][0]
    s003 = _find_clip(v1, "s003")
    meta = s003["metadata"]["roughcut"]
    assert meta["scene"] == "sc001"
    assert meta["beat"] == {"n": 96, "error_frames": 0}
    assert meta["transition"] == {"kind": "dissolve", "frames": 12}
    title = _find_clip(v1, "t001")
    assert title["media_kind"] == "GeneratorReference"


def test_xml_is_well_formed_and_paths_survive(exported):
    text = exported["xml_path"].read_text(encoding="utf-8")
    assert text.startswith("<?xml")
    assert "Cross Dissolve" in text
    assert "clip 23976.mp4" in text


def test_loss_report_for_xml_lists_metadata_and_frame_snapping(fixture):
    report = loss_report(fixture["timeline"], "premiere")
    kinds = [entry["kind"] for entry in report["lost"]]
    assert "item_metadata" in kinds
    assert any("whole frames" in note for note in report["notes"])


def test_exported_documents_validate_against_contract(fixture):
    assert validate_timeline_doc(fixture["timeline"], media=fixture["media_doc"]) == []
    assert validate_media_doc(fixture["media_doc"]) == []


def _xml_files(exported):
    root = ElementTree.parse(exported["xml_path"]).getroot()
    return root, {f.findtext("name"): f for f in root.iter("file") if f.find("pathurl") is not None}


def test_xml_links_are_urls_and_keep_the_file_name(fixture, exported):
    _, files = _xml_files(exported)
    entry = files["photo é #.jpg"]
    link = entry.findtext("pathurl")
    assert link.startswith("file://localhost/")
    assert "#" not in link and " " not in link
    assert Path(unquote(link.removeprefix("file://localhost"))).samefile(fixture["media_root"] / "photo é #.jpg")


def test_xml_says_which_files_have_sound(exported):
    _, files = _xml_files(exported)
    sound = {name: f.find("media/audio") is not None for name, f in files.items()}
    assert sound["clip 25.mp4"] and sound["music.m4a"]
    assert not sound["photo é #.jpg"] and not sound["broll é.mp4"]


def test_xml_describes_each_file_and_clip_at_its_own_rate(fixture, exported):
    root, files = _xml_files(exported)
    assert files["clip 25.mp4"].findtext("rate/timebase") == "25"
    assert files["clip 25.mp4"].findtext("duration") == "250"
    clips = {c.findtext("name"): c for c in root.find(".//video/track").iter("clipitem")}
    # s002 (25 fps) and s005 (23.976 fps) sit next to a dissolve.
    assert clips["s002"].findtext("rate/timebase") == "25"
    assert clips["s002"].findtext("in") == "50"
    assert clips["s005"].findtext("rate/timebase") == "24"
    assert all(len(c.findall("rate")) == 1 for c in clips.values())
    traits = root.find(".//sequence/media/video/format/samplecharacteristics")
    assert [int(traits.findtext(k)) for k in ("width", "height")] == list(fixture["timeline"]["size"])


def test_xml_keeps_drop_frame_timecode(exported):
    _, files = _xml_files(exported)
    code = files["clip 2997.mp4"].find("timecode")
    assert (code.findtext("string"), code.findtext("displayformat")) == ("01:00:00;02", "DF")
    assert files["clip 25.mp4"].findtext("timecode/displayformat") == "NDF"


@pytest.mark.parametrize("frame,base,text", [
    (0, 30, "00:00:00;00"), (1799, 30, "00:00:59;29"), (1800, 30, "00:01:00;02"),
    (17981, 30, "00:09:59;29"), (17982, 30, "00:10:00;00"), (107892, 30, "01:00:00;00"),
    (3599, 60, "00:00:59;59"), (3600, 60, "00:01:00;04"),
])
def test_drop_frame_text(frame, base, text):
    assert format_timecode(frame, Fraction(base * 1000, 1001), True) == text


@pytest.mark.parametrize("kind", ["otio", "xml"])
def test_odd_dissolve_keeps_its_length(exported, kind):
    dissolves = [e for e in exported[kind]["tracks"][0]["items"] if e["kind"] == "Transition"]
    assert [round(d["duration_s"] * float(TIMELINE_RATE), 3) for d in dissolves] == [12, 15]
