"""The game cut on three synthetic cameras.

A is the wide camera.  B starts 3 s later, on the left of the line.  C is on
the right and stops at 30 s.  There are three rallies with dead time between.
"""
from __future__ import annotations

import json
import shutil
from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pytest

from roughcut import decode, soundtrack, storyboard
from roughcut.angles import Rig, segments, stale_game
from roughcut.cli import build_parser, main
from roughcut.common import Job, RoughCutError, parse_fraction, read_json, write_json
from roughcut.export_otio import export_file, readback
from roughcut.preview import make_canvas
from roughcut.timeline import load_media, load_timeline, main_track, timeline_length_frames
from test_rally import FPS, H, W, game_sound, make_job

RATE = Fraction(FPS)
RANGES = [(0, 5, "before-serve"), (5, 14, "in-play"), (14, 24, "dead"), (24, 34, "in-play"),
          (34, 44, "dead"), (44, 56, "in-play"), (56, 60, "dead")]
# With 2 s before and 1.5 s after, each end rounded up to a whole frame at 25 fps.
KEPT = [(3, 15.52), (22, 35.52), (42, 57.52)]
OFFSETS = {"m001": 0, "m002": 3, "m003": 0}
SIDES = ["--side", "A=neutral", "--side", "B=left", "--side", "C=right"]


def sync_doc(unsynced: tuple[str, ...] = ()) -> dict:
    cameras = []
    for label, media_id, seconds in (("A", "m001", 60), ("B", "m002", 57), ("C", "m003", 30)):
        state = "unsynced" if media_id in unsynced else "verified"
        offset = None if media_id in unsynced else f"{OFFSETS[media_id]}/1"
        recording = {"media": media_id, "duration": f"{seconds}/1", "status": state, "offset_s": offset,
                     "drift_ppm": 0, "group": "m001"}
        cameras.append({"id": media_id, "label": label, "status": state, "offset_s": offset, "recordings": [recording]})
    return {"schema": 1, "cameras": cameras, "anchors": []}


@pytest.fixture(scope="module")
def game(tmp_path_factory):
    root = tmp_path_factory.mktemp("angles")
    moving = [(8, 14), (27, 34), (47, 56)]
    job = make_job(root, {
        "m001": (game_sound(seed=1), moving),
        "m002": (game_sound(57, seed=11), moving),
        "m003": (game_sound(30, seed=21), moving),
    })
    write_json(job / "sync.json", sync_doc())
    for start, end, label in RANGES:
        assert main(["rally", "set", "--job", str(job), "--media", "m001",
                     "--from", str(start), "--to", str(end), "--label", label]) == 0
    return job


@pytest.fixture
def job(game, tmp_path):
    folder = tmp_path / "job"
    folder.mkdir()
    for name in ("job.json", "media.json", "sync.json", "rallies.json"):
        shutil.copyfile(game / name, folder / name)
    return folder


def command(job: Path, *argv: str) -> dict:
    args = build_parser().parse_args([*argv, "--job", str(job)])
    return args.handler(args)


def apply(job: Path, *extra: str, moments: list | None = None) -> dict:
    if moments is not None:
        (job / "moments.json").write_text(json.dumps([{"at": str(at), "camera": camera} for at, camera in moments]))
        extra = (*extra, "--moments", str(job / "moments.json"))
    return command(job, "angles", "apply", "--wide", "A", *SIDES, *extra)


def timeline(job: Path) -> dict:
    return load_timeline(Job(job).timeline_file, media=load_media(job / "media.json"))


def shots(job: Path) -> list[dict]:
    return main_track(timeline(job))["items"]


def tracks(job: Path) -> dict[str, dict]:
    return {t["id"]: t for t in timeline(job)["tracks"]}


def wide_time(entry: dict, frame: int = 0) -> Fraction:
    """The moment on camera A's clock that ``entry`` shows ``frame`` frames in."""
    return parse_fraction(entry["in"]) + Fraction(frame) / RATE + OFFSETS[entry["media"]]


def angle_runs(job: Path) -> list[tuple[str, float, float]]:
    """``(camera, from, to)`` on camera A's clock, joined across shot boundaries."""
    runs: list[list] = []
    for shot in shots(job):
        start, end = float(wide_time(shot)), float(wide_time(shot, shot["frames"]))
        if runs and runs[-1][0] == shot["camera"] and abs(runs[-1][2] - start) < 1e-6:
            runs[-1][2] = end
        else:
            runs.append([shot["camera"], start, end])
    return [tuple(run) for run in runs]


def check_sound(job: Path, camera: str = "m001") -> None:
    """The mix is that one camera's sound, at the right moment, once."""
    doc, media = timeline(job), load_media(job / "media.json")
    canvas = make_canvas(Job(job), doc, media, (W, H), decode.proxy_encoder(), originals=True)
    mix, music = soundtrack.build(canvas, doc, 0, timeline_length_frames(doc))
    assert music is None
    path = canvas.job.media_path(f"{camera}.mp4", canvas.job_doc)
    for shot in main_track(doc)["items"]:
        assert shot["mute"]
        left, right = soundtrack.sample(shot["at"], RATE), soundtrack.sample(shot["at"] + shot["frames"], RATE)
        start = wide_time(shot) - OFFSETS[camera]
        expected = decode.read_sound(path, float(start), (right - left) / soundtrack.RATE, soundtrack.RATE)
        # Keep clear of the 5 ms edges where dead time was removed.
        np.testing.assert_allclose(mix[left + 480:right - 480], expected[480:-480], atol=2e-3)


# ── the cut ──────────────────────────────────────────────────────────────────

def test_dead_time_out_and_angles_switch_between_rallies(job):
    result = apply(job)
    assert "experimental" in result["mode"] and result["rallies"] == 3
    assert angle_runs(job) == [("A", 3, 15.52), ("B", 22, 35.52), ("A", 42, 57.52)]
    assert any("camera C was not recording" in note for note in result["notes"])
    assert result["removed_s"] == pytest.approx(18.5, abs=0.2)
    assert "experimental" in (job / "storyboard.md").read_text()
    assert [e["after"] for e in timeline(job)["rejected"] if e["id"] in ("dead002", "dead003")] == ["g001", "g002"]
    assert (job / "multicam-switch.txt").read_text().startswith("3.000000-15.520000:0,22.000000-35.520000:1")
    assert "multicam.py" in result["quick_look"]
    assert command(job, "check")["ok"]


def test_the_wide_camera_and_every_side_must_be_said(job):
    with pytest.raises(RoughCutError, match="--wide"):
        command(job, "angles", "apply", *SIDES)
    with pytest.raises(RoughCutError, match="side of the court"):
        command(job, "angles", "apply", "--wide", "A", "--side", "A=neutral")
    plan = command(job, "angles", "plan")
    assert plan["suggested_wide"] == "A" and not (job / "timeline.json").exists()


def test_each_angle_is_held_at_least_three_seconds(job):
    result = apply(job, moments=[(4, "B"), (7, "B"), (8, "A"), (11, "A"), (14, "B")])
    assert [r for r in angle_runs(job) if r[2] <= 16] == [("A", 3, 7), ("B", 7, 11), ("A", 11, 15.52)]
    assert sum("held for less than 3 s" in note for note in result["notes"]) == 3


def test_a_switch_across_the_line_is_refused_inside_a_rally(job):
    result = apply(job, moments=[(7, "B"), (10.5, "C")])
    assert [r for r in angle_runs(job) if r[2] <= 16] == [("A", 3, 7), ("B", 7, 15.52)]
    assert any("reverse the direction of play" in note for note in result["notes"])


def test_a_neutral_camera_carries_play_across_the_line(job):
    apply(job, moments=[(6.5, "B"), (9.5, "A"), (12.5, "C")])
    assert [r[0] for r in angle_runs(job) if r[2] <= 16] == ["A", "B", "A", "C"]


def test_an_unsynced_camera_is_never_used(job):
    write_json(job / "sync.json", sync_doc(unsynced=("m002",)))
    result = apply(job, moments=[(7, "B")])
    doc = timeline(job)
    used = {item["media"] for track in doc["tracks"] for item in track["items"]}
    assert "m002" not in used
    assert any("using the wide camera" in note for note in result["notes"])
    assert any("camera B is not synced" in note for note in result["notes"])
    for extra in (["--wide", "B"], ["--wide", "A", "--sound", "B"]):
        with pytest.raises(RoughCutError, match="not synced"):
            command(job, "angles", "apply", *extra, *SIDES)


def test_a_stopped_camera_is_never_used_after_it_stops(job):
    apply(job, moments=[(25, "C"), (31, "C"), (48, "C")])
    doc = timeline(job)
    on_c = [item for track in doc["tracks"] for item in track["items"] if item["media"] == "m003"]
    assert on_c and all(parse_fraction(i["in"]) + Fraction(i["frames"]) / RATE <= 30 for i in on_c)
    assert all(camera != "C" for camera, start, end in angle_runs(job) if end > 30)


def test_a_file_that_is_gone_is_never_used(job, game, tmp_path):
    root = tmp_path / "media-copy"
    shutil.copytree(game.parent / "media", root)
    (root / "m002.mp4").unlink()
    write_json(job / "job.json", {"schema": 1, "media_root": str(root)})
    apply(job)
    assert all(item["media"] != "m002" for track in timeline(job)["tracks"] for item in track["items"])


# ── sound ────────────────────────────────────────────────────────────────────

def test_one_continuous_sound_through_every_switch(job):
    apply(job, moments=[(7, "B"), (11, "A")])
    sound = tracks(job)["game-sound"]["items"]
    # One unbroken piece per kept stretch, however often the picture changes.
    assert [(float(parse_fraction(i["in"])), i["frames"]) for i in sound] == [(a, round((b - a) * FPS)) for a, b in KEPT]
    check_sound(job)


def test_another_cameras_sound_can_run_through(job):
    apply(job, "--sound", "B")
    check_sound(job, "m002")


def test_where_the_sound_camera_stopped_the_shot_keeps_its_own(job):
    result = apply(job, "--sound", "C")
    assert [bool(s.get("mute")) for s in shots(job)] == [True, False, False]
    assert any("keep their own sound" in note for note in result["notes"])


def test_sound_is_checked_for_each_recording(job):
    # Camera B has an audio file and a silent file.  The silent file covers
    # the first rally, so that shot must keep its own sound instead of being
    # muted under a silent game-sound track.
    media = read_json(job / "media.json")
    for entry in media["files"]:
        if entry["id"] == "m003":
            entry["has_audio"] = False
    write_json(job / "media.json", media)
    doc = sync_doc()
    b = next(camera for camera in doc["cameras"] if camera["label"] == "B")
    c = next(camera for camera in doc["cameras"] if camera["label"] == "C")
    b["recordings"][0]["offset_s"] = "20/1"
    b["recordings"].append(c["recordings"][0])
    doc["cameras"].remove(c)
    write_json(job / "sync.json", doc)
    result = command(job, "angles", "apply", "--wide", "A", "--side", "A=neutral", "--side", "B=left", "--sound", "B")
    assert [(s["media"], bool(s.get("mute"))) for s in shots(job)] == [
        ("m001", False), ("m003", False), ("m002", True), ("m001", True)]
    assert any("has no sound" in note and "keep their own sound" in note for note in result["notes"])
    sound = tracks(job)["game-sound"]["items"]
    assert {item["media"] for item in sound} == {"m002"}


def test_export_carries_the_angles_frame_exact_and_the_sound_once(job, tmp_path):
    apply(job, moments=[(7, "B"), (11, "A")])
    doc, media = timeline(job), load_media(job / "media.json")
    root = Path(read_json(job / "job.json")["media_root"])
    read = readback(Path(export_file(doc, media, root, tmp_path / "otio", "otio")["output"]))
    by_name = {t["name"]: t for t in read["tracks"]}
    assert [t["name"] for t in read["tracks"] if t["kind"] == "Audio"] == ["game-sound"]
    for label in ("A", "B", "C"):
        track = by_name[f"cam-{label}"]
        assert not track["enabled"]
        clips = {c["name"]: c for c in track["items"] if c["kind"] == "Clip"}
        expected = tracks(job)[f"cam-{label}"]["items"]
        assert set(clips) == {i["id"] for i in expected}
        for item in expected:
            clip = clips[item["id"]]
            # A hair past the frame, because Resolve rounds an in-point down.
            assert 0 <= clip["source_in_s"] * FPS - float(parse_fraction(item["in"]) * FPS) < 0.02
            assert round(clip["programme_start_s"] * FPS, 6) == item["at"]
            assert round(clip["duration_s"] * FPS, 6) == item["frames"]
            # In step with the picture it is an angle of.
            shot = next(s for s in main_track(doc)["items"] if s["at"] <= item["at"] < s["at"] + s["frames"])
            assert wide_time(item) == wide_time(shot, item["at"] - shot["at"])
    xml = export_file(doc, media, root, tmp_path / "xml", "premiere")
    sound = ElementTree.parse(xml["output"]).getroot().find(".//sequence/media/audio")
    assert len(sound.findall(".//clipitem")) == len(tracks(job)["game-sound"]["items"])
    assert any(entry["kind"] == "disabled_track" for entry in xml["report"]["lost"])


def test_preview_renders_and_says_experimental(job, capsys):
    apply(job)
    capsys.readouterr()
    assert main(["preview", "--job", str(job), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert "experimental" in report["mode"] and (job / "preview.mp4").is_file()


# ── edits afterwards ─────────────────────────────────────────────────────────

def test_a_storyboard_edit_keeps_sound_and_angles_in_step(job):
    apply(job, moments=[(7, "B"), (11, "A")])
    lines = job.joinpath("storyboard.md").read_text().splitlines()
    gone = next(i for i, line in enumerate(lines) if line.startswith("| g001 |"))
    del lines[gone]                                   # the first shot goes
    (job / "storyboard.md").write_text("\n".join(lines) + "\n")
    assert command(job, "storyboard", "apply")["ok"]
    check_sound(job)
    for track_id, track in tracks(job).items():
        for item in track["items"] if track_id.startswith("cam-") else []:
            shot = next(s for s in shots(job) if s["at"] <= item["at"] < s["at"] + s["frames"])
            assert wide_time(item) == wide_time(shot, item["at"] - shot["at"])
    assert command(job, "storyboard", "restore", "--id", "dead002")["ok"]
    check_sound(job)
    assert command(job, "check")["ok"]


def test_one_shot_changes_angle_with_one_command(job):
    apply(job)
    command(job, "angles", "switch", "g002", "A")
    assert angle_runs(job) == [("A", 3, 15.52), ("A", 22, 35.52), ("A", 42, 57.52)]
    command(job, "angles", "switch", "g001", "C")
    assert shots(job)[0]["camera"] == "C"
    check_sound(job)
    with pytest.raises(RoughCutError, match="not recording"):
        command(job, "angles", "switch", "g003", "C")


def test_one_shot_changes_angle_with_one_storyboard_edit(job):
    apply(job)                                        # g002 is camera B, 22 to 35.52
    board = job / "storyboard.md"
    lines = board.read_text().splitlines()
    row = next(i for i, line in enumerate(lines) if line.startswith("| g002 |"))
    # Another file is a new row: the same moment on camera A, in place of the old one.
    lines[row] = "|  | yes |  |  |  | m001.mp4 | 22.00 | 35.52 | cut |  |  |"
    board.write_text("\n".join(lines) + "\n")
    assert command(job, "storyboard", "apply")["ok"]
    assert angle_runs(job) == [("A", 3, 15.52), ("A", 22, 35.52), ("A", 42, 57.52)]
    check_sound(job)


def test_switching_a_shot_obeys_the_rally_rules(job):
    apply(job, moments=[(7, "B"), (11, "A")])
    with pytest.raises(RoughCutError, match="across the line"):
        command(job, "angles", "switch", "g003", "C")    # B on the left is just before it


def test_a_changed_sync_blocks_the_export(job):
    apply(job)
    doc = sync_doc()
    doc["cameras"][1]["recordings"][0]["offset_s"] = "7/2"
    write_json(job / "sync.json", doc)
    assert stale_game(Job(job), timeline(job))
    assert not command(job, "check")["ok"]
    with pytest.raises(RoughCutError, match="sync changed"):
        command(job, "export", "--to", "otio")


def test_added_removed_or_relabelled_sync_is_stale(job):
    apply(job)
    original = sync_doc()

    added = json.loads(json.dumps(original))
    added["cameras"][2]["recordings"].append(added["cameras"][1]["recordings"][0])
    write_json(job / "sync.json", added)
    assert stale_game(Job(job), timeline(job))

    removed = json.loads(json.dumps(original))
    removed["cameras"][1]["recordings"] = []
    write_json(job / "sync.json", removed)
    assert stale_game(Job(job), timeline(job))

    relabelled = json.loads(json.dumps(original))
    relabelled["cameras"][1]["label"] = "B2"
    write_json(job / "sync.json", relabelled)
    assert stale_game(Job(job), timeline(job))


def test_missing_drift_is_the_same_as_zero_drift(job):
    apply(job)
    doc = sync_doc()
    for camera in doc["cameras"]:
        for recording in camera["recordings"]:
            recording.pop("drift_ppm", None)
    write_json(job / "sync.json", doc)
    assert stale_game(Job(job), timeline(job)) == []


def test_drift_beyond_a_frame_is_warned(job):
    doc = sync_doc()
    camera = next(c for c in doc["cameras"] if c["label"] == "B")
    camera["recordings"][0]["drift_ppm"] = 5000
    write_json(job / "sync.json", doc)
    result = apply(job)
    assert any("drift" in note and "frame" in note for note in result["notes"])


def test_a_file_break_in_dead_time_does_not_continue_the_same_play():
    def sync_and_media():
        sync = {"schema": 1, "cameras": [{
            "id": "m001", "label": "A", "status": "verified", "offset_s": "0/1",
            "recordings": [
                {"media": "m001", "duration": "10/1", "status": "verified", "offset_s": "0/1",
                 "drift_ppm": 0, "group": "m001"},
                {"media": "m002", "duration": "10/1", "status": "verified", "offset_s": "10/1",
                 "drift_ppm": 0, "group": "m001"},
            ],
        }]}
        media = {"files": [
            {"id": "m001", "path": "m001.mp4", "duration": "10/1", "rate": "25/1"},
            {"id": "m002", "path": "m002.mp4", "duration": "10/1", "rate": "25/1"},
        ]}
        return Rig(sync, media)

    rig = sync_and_media()
    rallies = {
        "before_s": "2/1", "after_s": "3/2",
        "ranges": [
            {"media": "m001", "in": "0/1", "out": "7/1", "label": "in-play"},
            {"media": "m001", "in": "7/1", "out": "10/1", "label": "dead"},
            {"media": "m002", "in": "0/1", "out": "2/1", "label": "dead"},
            {"media": "m002", "in": "2/1", "out": "10/1", "label": "in-play"},
        ],
    }
    found, _ = segments(rig, "A", rallies, Fraction(25))
    assert [segment.continues for segment in found] == [False, False]

    playing = {
        "before_s": "2/1", "after_s": "3/2",
        "ranges": [
            {"media": "m001", "in": "0/1", "out": "10/1", "label": "in-play"},
            {"media": "m002", "in": "0/1", "out": "10/1", "label": "in-play"},
        ],
    }
    found, _ = segments(rig, "A", playing, Fraction(25))
    assert [segment.continues for segment in found] == [False, True]


def test_the_storyboard_is_not_overwritten_over_unapplied_edits(job):
    apply(job)
    board = job / "storyboard.md"
    edited = next(line for line in board.read_text().splitlines() if line.startswith("| g002 |"))
    board.write_text(board.read_text().replace(edited + "\n", ""))
    with pytest.raises(RoughCutError, match="not applied"):
        apply(job)
    assert storyboard.pending(Job(job)).edits


def test_dialogue_follows_the_sound_camera_until_a_gap() -> None:
    main = {"kind": "video", "role": "main", "items": [
        {"at": 0, "media": "side", "mute": True}, {"at": 90, "media": "fallback"}]}
    heard = {"id": "game-sound", "kind": "audio", "items": [{"at": 0, "media": "wide"}]}
    assert [i["media"] for i in soundtrack.dialogue_items({"tracks": [main, heard]})] == ["wide", "fallback"]
