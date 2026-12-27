"""OTIO and Premiere XML export, round-trip comparison and loss reports."""
from __future__ import annotations

import copy
import subprocess
from fractions import Fraction
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree

import pytest

from fixture_builder import LENGTH_FRAMES, TIMELINE_RATE, build_fixture
from roughcut import export_otio, metadata, titles
from roughcut.common import Job, format_timecode, parse_fraction, read_json, write_json
from roughcut.export_otio import _snapped, export_file, loss_report, readback
from roughcut.picture import frame_count
from roughcut.timeline import validate_media_doc, validate_timeline_doc
from roughcut.titles import bake_titles

RATE_SECONDS = float(Fraction(1) / TIMELINE_RATE)  # one timeline frame in seconds
OTIO_TOL = 1.5e-3
OTIO_IN_TOL = RATE_SECONDS * 0.52  # a source start is on the nearest timeline frame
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


def _in_tolerance(kind):
    return OTIO_IN_TOL if kind == "otio" else XML_TOL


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
                assert abs(clip["source_in_s"] - expected_in) <= _in_tolerance(kind), (item["id"], clip["source_in_s"], expected_in)
                assert abs(clip["source_duration_s"] - expected_duration) <= tol
                entry = media[item["media"]]
                expected_url = str((fixture["media_root"] / entry["path"]).resolve())
                assert clip["target_url"] == expected_url


def test_drop_frame_timecode_offset_survives(fixture, exported):
    # s003 uses a source with timecode 01:00:00;02; its source in is 10 s from the start of the file.
    for kind in ("otio", "xml"):
        v1 = exported[kind]["tracks"][0]
        clip = _find_clip(v1, "s003")
        assert abs(clip["source_in_s"] - 10.0) <= _in_tolerance(kind), (kind, clip)


@pytest.mark.parametrize("target", ["otio", "premiere"])
def test_a_dropped_frame_does_not_change_the_rate_of_the_timecode(fixture, tmp_path, target):
    # An older job recorded the average rate of a file that misses one frame.
    media = copy.deepcopy(fixture["media_doc"])
    entry = next(e for e in media["files"] if e.get("timecode"))
    entry["timecode"]["rate"] = "39540000/1320319"
    done = export_file(fixture["timeline"], media, fixture["media_root"], tmp_path, target)
    clip = _find_clip(readback(Path(done["output"]))["tracks"][0], "s003")
    assert abs(clip["source_in_s"] - 10.0) <= _in_tolerance("otio" if target == "otio" else "xml")


def test_ingest_reads_the_nominal_timecode_rate(monkeypatch):
    picture = {"codec_type": "video", "codec_name": "hevc", "width": 64, "height": 36, "r_frame_rate": "30000/1001",
               "avg_frame_rate": "1558125/52052", "tags": {"timecode": "16:48:36;13"}}
    monkeypatch.setattr(metadata, "_ffprobe", lambda path: {"streams": [picture], "format": {"duration": "27.761067"}})
    assert metadata.probe_video(Path("clip.mp4"))["timecode"] == {
        "value": "16:48:36;13", "rate": "30000/1001", "drop_frame": True}
    # A timecode that really counts at another rate keeps it.
    picture.update(r_frame_rate="60000/1001", avg_frame_rate="60000/1001", tags={})
    code = {"codec_type": "data", "avg_frame_rate": "30000/1001", "tags": {"timecode": "16:48:36;13"}}
    monkeypatch.setattr(metadata, "_ffprobe", lambda path: {"streams": [picture, code], "format": {"duration": "27.761067"}})
    assert metadata.probe_video(Path("clip.mp4"))["timecode"]["rate"] == "30000/1001"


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
        assert abs(clip["source_in_s"] - float(parse_fraction(shot["in"]))) <= _in_tolerance(kind)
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
    assert any("whole timeline frames" in note for note in report["notes"])


def test_exported_documents_validate_against_contract(fixture):
    assert validate_timeline_doc(fixture["timeline"], media=fixture["media_doc"]) == []
    assert validate_media_doc(fixture["media_doc"]) == []


def _clip_urls(result):
    doc = readback(Path(result["output"]))
    return [Path(e["target_url"]) for t in doc["tracks"] for e in t["items"] if e.get("target_url")]


def _fixture_sources(fixture):
    return {(fixture["media_root"] / e["path"]).resolve() for e in fixture["media_doc"]["files"]}


def test_resolve_export_gathers_every_clip_into_one_folder(fixture, tmp_path):
    """Resolve finds clips by file name in its media locations, so one folder must hold them all."""
    out = tmp_path / "resolve"
    result = export_file(fixture["timeline"], fixture["media_doc"], fixture["media_root"], out, "resolve")
    media_dir = (out / "media").resolve()
    urls = _clip_urls(result)
    sources = _fixture_sources(fixture)
    assert len(urls) > len(sources)  # several clips share a file
    gathered = set(urls)
    assert {url.parent for url in gathered} == {media_dir}
    assert {url.name for url in gathered} == {source.name for source in sources}
    for url in gathered:
        source = next(s for s in sources if s.name == url.name)
        assert url.is_file() and url.samefile(source)  # a hard link costs no disk space
    manifest = read_json(out / "export.json")
    assert manifest["media"] == {"folder": "media", "files": len(sources), "linked": len(sources), "copied": 0}
    assert Path(result["media"]["folder"]) == media_dir
    assert not (out / "photos").exists()


def test_plain_otio_export_still_links_the_originals(fixture, tmp_path):
    out = tmp_path / "otio"
    result = export_file(fixture["timeline"], fixture["media_doc"], fixture["media_root"], out, "otio")
    assert not (out / "media").exists()
    assert "media" not in read_json(out / "export.json")
    assert "media" not in result
    sources = _fixture_sources(fixture)
    assert {Path(e["target_url"]) for e in readback(Path(result["output"]))["tracks"][0]["items"] if e.get("target_url")} <= sources


def test_gathered_clips_with_the_same_name_get_unique_names(tmp_path):
    root = tmp_path / "footage"
    for folder, text in (("train", b"train map"), ("car", b"car map")):
        (root / "maps" / folder).mkdir(parents=True)
        (root / "maps" / folder / "map.mp4").write_bytes(text)
    media = {"schema": 1, "files": [
        {"id": "m_train", "path": "maps/train/map.mp4", "kind": "video", "duration": "10/1", "rate": "30000/1001",
         "size": [320, 180]},
        {"id": "m_car", "path": "maps/car/map.mp4", "kind": "video", "duration": "10/1", "rate": "30000/1001",
         "size": [320, 180]},
    ]}
    timeline = {"schema": 1, "revision": 1, "rate": "30000/1001", "size": [320, 180], "tracks": [
        {"id": "V1", "kind": "video", "role": "main", "enabled": True, "items": [
            {"id": "x1", "type": "map", "media": "m_train", "in": "0/1", "at": 0, "frames": 30},
            {"id": "x2", "type": "map", "media": "m_car", "in": "0/1", "at": 30, "frames": 30},
        ]},
    ]}
    out = tmp_path / "resolve"
    result = export_file(timeline, media, root, out, "resolve")
    clips = {e["name"]: e for e in readback(Path(result["output"]))["tracks"][0]["items"] if e["kind"] == "Clip"}
    assert Path(clips["x1"]["target_url"]).name == "train-map.mp4"
    assert Path(clips["x2"]["target_url"]).name == "car-map.mp4"
    assert clips["x1"]["media_name"] == "train-map.mp4" and clips["x2"]["media_name"] == "car-map.mp4"
    assert (out / "media" / "train-map.mp4").read_bytes() == b"train map"
    assert (out / "media" / "car-map.mp4").read_bytes() == b"car map"


def test_gathering_copies_when_a_hard_link_is_not_possible(fixture, tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError(18, "Invalid cross-device link")

    monkeypatch.setattr(export_otio, "_link_file", refuse)
    out = tmp_path / "resolve"
    result = export_file(fixture["timeline"], fixture["media_doc"], fixture["media_root"], out, "resolve")
    sources = _fixture_sources(fixture)
    gathered = set(_clip_urls(result))
    assert len(gathered) == len(sources)
    for url in gathered:
        source = next(s for s in sources if s.name == url.name)
        assert url.is_file() and not url.samefile(source)
        assert url.read_bytes() == source.read_bytes()
    manifest = read_json(out / "export.json")
    assert manifest["media"]["copied"] == len(sources) and manifest["media"]["linked"] == 0


def test_exporting_again_keeps_the_gathered_folder(fixture, tmp_path):
    out = tmp_path / "resolve"
    export_file(fixture["timeline"], fixture["media_doc"], fixture["media_root"], out, "resolve")
    before = sorted(p.name for p in (out / "media").iterdir())
    inode = (out / "media" / before[0]).stat().st_ino
    export_file(fixture["timeline"], fixture["media_doc"], fixture["media_root"], out, "resolve")
    assert sorted(p.name for p in (out / "media").iterdir()) == before
    assert (out / "media" / before[0]).stat().st_ino == inode
    assert read_json(out / "export.json")["media"]["linked"] == len(before)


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


def test_xml_counts_clips_in_timeline_frames_and_files_at_their_own_rate(fixture, exported):
    root, files = _xml_files(exported)
    assert files["clip 25.mp4"].findtext("rate/timebase") == "25"
    assert files["clip 25.mp4"].findtext("duration") == "250"
    clips = {c.findtext("name"): c for c in root.find(".//video/track").iter("clipitem")}
    # Resolve reads these numbers in timeline frames, whatever rate the clip names.
    for item in fixture["timeline"]["tracks"][0]["items"]:
        clip = clips.get(item["id"])
        if clip is None or item["type"] != "clip":
            continue
        assert clip.findtext("rate/timebase") == "30" and clip.findtext("rate/ntsc") == "TRUE"
        early = (item.get("transition") or {}).get("frames", 0) // 2
        assert int(clip.findtext("in")) == round(parse_fraction(item["in"]) * TIMELINE_RATE) - early, item["id"]
    for clip in root.findall(".//audio/track/clipitem"):
        assert clip.findtext("start") and clip.findtext("start") != "-1"  # never a pointer to the picture's clip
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


def test_otio_starts_survive_rounding_down_to_a_timeline_frame(fixture, exported):
    """Resolve drops the fraction of a source start, so 1.999 frames would show frame 1."""
    for track in fixture["timeline"]["tracks"]:
        for item in track["items"]:
            if item["type"] not in ("clip", "broll"):
                continue
            wanted = round(parse_fraction(item["in"]) * TIMELINE_RATE)
            clip = _find_clip(next(t for t in exported["otio"]["tracks"] if t["name"] == track["id"]), item["id"])
            assert int(clip["source_in_s"] * float(TIMELINE_RATE)) == wanted, item["id"]


def test_a_start_near_the_end_stays_inside_the_file():
    rate = Fraction(30)
    start = _snapped(Fraction(16, 300) + Fraction(8), Fraction(2), Fraction(10) + Fraction(16, 300), rate)
    assert start * rate // 1 == 241  # 241.6 would round to 242, and the clip would end after its file


@pytest.fixture(scope="module")
def titled(tmp_path_factory):
    """A film with a card and two titles over the picture, exported both ways."""
    root = tmp_path_factory.mktemp("titles")
    built = build_fixture(root)
    timeline = copy.deepcopy(built["timeline"])
    timeline["size"] = [320, 180]
    timeline.pop("color_hash", None)  # this job has no colour step
    timeline["tracks"].insert(2, {"id": "V9", "kind": "video", "role": "overlay", "enabled": True, "items": [
        {"id": "t010", "type": "title", "text": "Harbour", "style": "poster", "at": 30, "frames": 45},
        {"id": "t011", "type": "title", "text": "First light", "at": 300, "frames": 40},
    ]})
    job = Job(built["job_dir"])
    write_json(job.job_file, {"schema": 1, "media_root": str(built["media_root"])})
    swaps = bake_titles(job, timeline, built["media_doc"])
    out = {kind: export_file(timeline, built["media_doc"], built["media_root"], root / kind, kind, baked=swaps) for kind in ("otio", "xml")}
    return {"job": job, "timeline": timeline, "media": built["media_doc"], "swaps": swaps, "out": out}


def _pixel(path, frame, x, y):
    done = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-vf", f"select=eq(n\\,{frame}),format=rgba,crop=2:2:{x}:{y}",
                           "-frames:v", "1", "-f", "rawvideo", "-"], capture_output=True, check=True)
    return tuple(done.stdout[:4])


def test_titles_are_clips_every_editor_can_open(titled):
    swaps = titled["swaps"]
    assert {name: (swap["frames"], swap["alpha"]) for name, swap in swaps.items()} == {
        "t001": (60, False), "t010": (45, True), "t011": (40, True)}
    for name, swap in swaps.items():
        assert frame_count(Path(swap["path"])) == swap["frames"], name
        assert Path(swap["path"]).suffix == (".mov" if swap["alpha"] else ".mp4")
    for kind, result in titled["out"].items():
        document = readback(Path(result["output"]))
        found = {e["name"]: e for t in document["tracks"] for e in t["items"] if e["kind"] == "Clip" and e["name"] in swaps}
        assert set(found) == set(swaps)
        for name, clip in found.items():
            assert clip["media_kind"] == "ExternalReference"
            assert Path(clip["target_url"]).samefile(swaps[name]["path"])
        kinds = {entry["kind"] for entry in result["report"]["lost"]}
        assert "title_baked" in kinds and not kinds & {"title_text", "title_style"}, kind
    root = ElementTree.parse(titled["out"]["xml"]["output"]).getroot()
    assert {c.findtext("name") for c in root.iter("clipitem") if c.findtext("alphatype") == "straight"} == {"t010", "t011"}


def test_a_title_over_the_picture_is_clear_around_its_words_and_fades(titled):
    path = titled["swaps"]["t010"]["path"]
    assert _pixel(path, 20, 4, 4)[3] <= 2
    rows = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-vf", "format=rgba", "-f", "rawvideo", "-"],
                          capture_output=True, check=True).stdout
    size = 320 * 180 * 4
    solid = [max(rows[n * size + 3:(n + 1) * size:4]) for n in range(45)]
    assert solid[20] >= 250 and solid[0] < solid[20] and solid[44] < 100
    # The words keep their yellow: red high, blue low.
    middle = rows[20 * size:21 * size]
    pixels = [middle[i:i + 4] for i in range(0, size, 4)]
    assert any(p[3] > 250 and p[0] > 235 and 170 < p[1] < 220 and p[2] < 100 for p in pixels)


def test_the_portable_encoder_writes_the_same_kind_of_title(titled, tmp_path, monkeypatch):
    monkeypatch.setattr(titles, "ENCODERS", titles.ENCODERS[1:] * 2)
    item = titled["timeline"]["tracks"][2]["items"][0]
    path = titles._over_picture(item, (320, 180), TIMELINE_RATE, False, tmp_path)
    assert frame_count(path) == 45 and _pixel(path, 20, 4, 4)[3] <= 2


def test_an_unchanged_title_is_not_drawn_again(titled, monkeypatch):
    monkeypatch.setattr(titles, "_write", lambda *a: pytest.fail("drawn again"))
    assert bake_titles(titled["job"], titled["timeline"], titled["media"]) == titled["swaps"]


def test_the_loss_report_names_clips_smaller_than_the_timeline():
    from roughcut.export_otio import loss_report

    timeline = {"revision": 1, "tracks": [{"id": "V1", "kind": "video", "role": "main", "items": []}], "features": {}}
    lost = loss_report(timeline, "premiere", enlarged={"2×": ["s001", "s002"], "1.5×": ["s003"]})["lost"]
    assert [row["kind"] for row in lost] == ["clip_size"]
    assert "s001, s002 by 2×; s003 by 1.5×" in lost[0]["detail"] and "Set to Frame Size" in lost[0]["detail"]
    assert loss_report(timeline, "premiere", enlarged={})["lost"] == []
