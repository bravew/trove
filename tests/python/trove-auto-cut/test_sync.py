"""Two-camera sync on synthetic sound: right answers verified, everything else unsynced."""
from __future__ import annotations

import subprocess
import wave
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from roughcut import cli, sync
from roughcut.common import Job, RoughCutError, frac_str, parse_fraction, read_json, write_json

FS = 16000
START = datetime(2026, 10, 3, 14, 0, 0, tzinfo=timezone.utc)


def world(seed: int, seconds: float) -> np.ndarray:
    """A busy hall: noise whose level wanders, with calls and hits at random times."""
    rng = np.random.default_rng(seed)
    count = int(seconds * FS)
    level = np.repeat(rng.uniform(0.01, 0.12, count // (FS // 5) + 1), FS // 5)[:count]
    sound = rng.standard_normal(count) * level
    for _ in range(int(seconds * 1.5)):
        length = int(rng.uniform(0.05, 0.4) * FS)
        at = int(rng.integers(0, count - length))
        tone = np.sin(2 * np.pi * rng.uniform(200, 3000) * np.arange(length) / FS)
        sound[at:at + length] += tone * np.hanning(length) * rng.uniform(0.05, 0.3)
    for at in rng.integers(0, count - 200, int(seconds / 2)):
        sound[at:at + 200] += rng.standard_normal(200) * np.linspace(0.6, 0, 200)
    return sound


def loop(seed: int, seconds: float, period: float = 4.0) -> np.ndarray:
    """The same few seconds again and again, as a PA music loop is."""
    piece = world(seed, period)
    return np.tile(piece, int(np.ceil(seconds / period)))[: int(seconds * FS)]


def heard(source: np.ndarray, start: float, seconds: float, *, ppm: float = 0.0, seed: int = 9, gain: float = 0.7, noise: float = 0.01) -> np.ndarray:
    """What a camera records from ``start``. A fast camera (ppm > 0) takes more samples per second."""
    times = start * FS + np.arange(int(seconds * FS)) / (1 + ppm / 1e6)
    picked = np.interp(times, np.arange(len(source)), source)
    return picked * gain + np.random.default_rng(seed).standard_normal(len(picked)) * noise


def camera_file(path: Path, samples: np.ndarray) -> float:
    """A tiny video with this sound. Returns its length in seconds."""
    sound = path.with_suffix(".wav")
    with wave.open(str(sound), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(FS)
        handle.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    seconds = len(samples) / FS
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=size=64x36:rate=2:duration={seconds}",
         "-i", str(sound), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-shortest", str(path)],
        check=True, capture_output=True,
    )
    return seconds


def make_job(root: Path, files: list[tuple[str, str, np.ndarray, float]]) -> Path:
    """``files`` are ``(media id, camera, samples, capture time in seconds after START)``."""
    media_root, job = root / "media", root / "job"
    media_root.mkdir(parents=True)
    job.mkdir()
    entries = []
    for media_id, camera, samples, captured in files:
        seconds = camera_file(media_root / f"{media_id}.mov", samples)
        when = (START + timedelta(seconds=captured)).isoformat().replace("+00:00", "Z")
        entries.append({
            "id": media_id, "path": f"{media_id}.mov", "kind": "video", "duration": frac_str(Fraction(round(seconds * 1000), 1000)),
            "rate": "2/1", "size": [64, 36], "device": camera, "has_audio": True,
            "color": {"tag": "bt709", "profile": "normal", "source": "probe"},
            "captured": {"utc": when, "local": when, "source": "test", "confidence": "high"},
        })
    write_json(job / "media.json", {"schema": 1, "files": entries})
    write_json(job / "job.json", {"schema": 1, "media_root": str(media_root)})
    return job


def run(job: Path, *extra: str) -> dict:
    assert cli.main(["sync", "--job", str(job), *extra]) == 0
    return read_json(job / "sync.json")


def recordings(document: dict) -> dict[str, dict]:
    return {r["media"]: r for camera in document["cameras"] for r in camera["recordings"]}


def offset(entry: dict) -> float:
    return float(parse_fraction(entry["offset_s"]))


# ── the sign convention ──────────────────────────────────────────────────────

def test_offset_is_positive_for_a_late_start_and_drift_for_a_fast_clock():
    late_and_fast = sync.Clock(offset=10.0, rate=1 + 100e-6)
    assert late_and_fast.to_parent(0) == 10.0
    # 100 ppm fast: after 1000 reference seconds its file has counted 1000.1.
    assert late_and_fast.to_parent(1000.1) == pytest.approx(1010.0)
    assert late_and_fast.drift_ppm == pytest.approx(100)
    there_and_back = late_and_fast.inverse().to_parent(late_and_fast.to_parent(500.0))
    assert there_and_back == pytest.approx(500.0)
    outer = sync.Clock(offset=5.0, rate=1 - 40e-6)
    assert late_and_fast.within(outer).to_parent(300.0) == pytest.approx(outer.to_parent(late_and_fast.to_parent(300.0)))


def synced_document() -> dict:
    def entry(media, offset_s, drift, status="verified", group=1):
        return {"media": media, "status": status, "offset_s": offset_s, "drift_ppm": drift, "duration": "600/1", "group": group}

    return {"schema": 1, "cameras": [
        {"id": "a", "status": "verified", "recordings": [entry("m1", "0/1", 0.0)]},
        {"id": "b", "status": "verified", "recordings": [entry("m2", "25/2", 40.0)]},
        {"id": "c", "status": "unsynced", "recordings": [{"media": "m3", "status": "unsynced", "offset_s": None}]},
        {"id": "d", "status": "verified", "recordings": [entry("m4", "0/1", 0.0, group=2)]},
    ]}


def test_mapping_between_cameras_and_from_the_programme():
    document = synced_document()
    there = sync.map_source_time(document, "m1", Fraction(512), "m2")
    assert float(there) == pytest.approx((512 - 12.5) * 1.00004)
    assert float(sync.map_source_time(document, "m2", there, "m1")) == pytest.approx(512)
    item = {"id": "s1", "media": "m1", "in": "100/1", "at": 300, "frames": 90}
    assert sync.map_programme_frame(document, item, 330, Fraction(30), "m2") == sync.map_source_time(document, "m1", 101, "m2")


def test_mapping_refuses_unsynced_unrelated_and_uncovered():
    document = synced_document()
    for source, target in (("m1", "m3"), ("m3", "m1"), ("m1", "m9")):
        with pytest.raises(RoughCutError, match="not synced"):
            sync.map_source_time(document, source, Fraction(1), target)
    with pytest.raises(RoughCutError, match="not synced to each other"):
        sync.map_source_time(document, "m1", Fraction(1), "m4")
    with pytest.raises(RoughCutError, match="not recording"):
        sync.map_source_time(document, "m1", Fraction(5), "m2")


# ── sound ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("late", [12.5, 95.25, 150.0])
def test_a_camera_that_started_later_is_verified_with_a_positive_offset(tmp_path, late):
    hall = world(1, 420)
    job = make_job(tmp_path, [
        ("m1", "wide", heard(hall, 0, 360, seed=2), 0),
        ("m2", "side", heard(hall, late, 240, seed=3, gain=0.4, noise=0.02), late + 3),
    ])
    found = recordings(run(job))
    assert found["m1"]["status"] == found["m2"]["status"] == "verified", found
    # "side" sorts first, so it is camera A; the longer file is the reference.
    assert offset(found["m1"]) == 0
    assert offset(found["m2"]) == pytest.approx(late, abs=0.01)
    assert abs(found["m2"]["drift_ppm"]) < 5
    assert list(job.glob("sheets/sync-g1-*.jpg"))


def test_a_camera_that_runs_fast_is_measured_with_positive_drift(tmp_path):
    hall = world(4, 640)
    job = make_job(tmp_path, [
        ("m1", "a", heard(hall, 0, 620, seed=2), 0),
        ("m2", "b", heard(hall, 20, 480, ppm=40, seed=3), 18),
    ])
    document = run(job)
    entry = recordings(document)["m2"]
    assert entry["status"] == "verified", entry
    assert entry["drift_ppm"] == pytest.approx(40, abs=5)
    assert offset(entry) == pytest.approx(20, abs=0.01)
    # 400 reference seconds after its start the fast file has counted 16 ms extra.
    assert float(sync.map_source_time(document, "m1", Fraction(420), "m2")) == pytest.approx(400 * (1 + 40e-6), abs=0.005)


def test_clocks_an_hour_apart_still_sync_and_say_so(tmp_path):
    hall = world(5, 300)
    job = make_job(tmp_path, [
        ("m1", "a", heard(hall, 0, 260, seed=2), 0),
        ("m2", "b", heard(hall, 40, 180, seed=3), 40 + 3600),
    ])
    entry = recordings(run(job))["m2"]
    assert entry["status"] == "verified", entry
    assert offset(entry) == pytest.approx(40, abs=0.01)
    assert "3600" in entry["note"]


def test_capture_time_wrong_by_minutes_is_found_by_searching_everything(tmp_path):
    hall = world(6, 800)
    job = make_job(tmp_path, [
        ("m1", "a", heard(hall, 0, 780, seed=2), 0),
        ("m2", "b", heard(hall, 500, 150, seed=3), 30),
    ])
    entry = recordings(run(job))["m2"]
    assert entry["status"] == "verified", entry
    assert offset(entry) == pytest.approx(500, abs=0.01)


def test_a_restarted_camera_gets_one_offset_per_recording(tmp_path):
    hall = world(7, 420)
    job = make_job(tmp_path, [
        ("m1", "a", heard(hall, 0, 400, seed=2), 0),
        ("m2", "b", heard(hall, 15, 120, seed=3), 15),
        ("m3", "b", heard(hall, 230.4, 130, seed=4), 232),
    ])
    document = run(job)
    found = recordings(document)
    assert [found[m]["status"] for m in ("m1", "m2", "m3")] == ["verified"] * 3, found
    assert offset(found["m2"]) == pytest.approx(15, abs=0.01)
    assert offset(found["m3"]) == pytest.approx(230.4, abs=0.01)
    assert [c["label"] for c in document["cameras"]] == ["A", "B"]
    assert len(document["cameras"][1]["recordings"]) == 2


@pytest.mark.parametrize("name", ["repeating music", "a silent camera", "two different events", "a recorder that skipped"])
def test_what_cannot_be_known_stays_unsynced(tmp_path, name):
    hall = world(8, 300)
    first = heard(hall, 0, 260, seed=2)
    if name == "repeating music":
        music = loop(9, 300)
        first, second = heard(music, 0, 260, seed=2), heard(music, 21, 180, seed=3)
    elif name == "a silent camera":
        second = np.zeros(180 * FS)
    elif name == "two different events":
        second = heard(world(10, 200), 0, 180, seed=3)
    else:  # half a second is missing from the middle of the second file
        second = np.concatenate([heard(hall, 20, 90, seed=3), heard(hall, 110.5, 90, seed=4)])
    job = make_job(tmp_path, [("m1", "a", first, 0), ("m2", "b", second, 20)])
    document = run(job)
    for entry in recordings(document).values():
        assert entry["status"] == "unsynced" and entry["offset_s"] is None, entry
        assert entry["reason"]
    assert [c["status"] for c in document["cameras"]] == ["unsynced", "unsynced"]
    assert not list(job.glob("sheets/sync-*.jpg"))
    with pytest.raises(RoughCutError, match="not synced"):
        sync.map_source_time(document, "m1", Fraction(30), "m2")


def test_one_method_alone_is_never_enough(tmp_path, monkeypatch):
    hall = world(11, 260)
    job = make_job(tmp_path, [("m1", "a", heard(hall, 0, 220, seed=2), 0), ("m2", "b", heard(hall, 10, 180, seed=3), 10)])
    real = sync.EngineCheck.run

    def one_period_off(self):
        return [(centre, at + 2.0, confidence) for centre, at, confidence in real(self)]

    monkeypatch.setattr(sync.EngineCheck, "run", one_period_off)
    entry = recordings(run(job))["m2"]
    assert entry["status"] == "unsynced" and "disagree" in entry["reason"]


# ── anchors ──────────────────────────────────────────────────────────────────

def test_one_anchor_fixes_offset_two_fix_drift_and_they_are_kept(tmp_path):
    quiet = np.zeros(400 * FS)
    job = make_job(tmp_path, [("m1", "a", heard(world(12, 620), 0, 600, seed=2), 0), ("m2", "b", quiet, 30)])
    one = recordings(run(job, "--anchor", "A=0:01:40.0,B=0:01:12.0"))
    assert one["m2"]["status"] == "user-set" and offset(one["m2"]) == pytest.approx(28.0)
    assert one["m2"]["drift_ppm"] == 0 and "second anchor" in one["m2"]["note"]
    # a second moment, 300 s later in B: its file has counted 30 ms more than the reference
    again = run(job, "--anchor", "m1=400,m2=372.030")
    entry = recordings(again)["m2"]
    assert len(again["anchors"]) == 2
    assert entry["drift_ppm"] == pytest.approx(100, abs=1)
    assert float(sync.map_source_time(again, "m1", Fraction(400), "m2")) == pytest.approx(372.030, abs=0.001)
    cleared = recordings(run(job, "--clear-anchors"))
    assert cleared["m2"]["status"] == "unsynced"


def test_bad_anchors_are_refused(tmp_path):
    hall = world(13, 100)
    job = make_job(tmp_path, [("m1", "a", heard(hall, 0, 90), 0), ("m2", "b", heard(hall, 5, 40), 5), ("m3", "b", heard(hall, 50, 40), 50)])
    found = sync.collect_recordings(read_json(job / "media.json"))
    for text, message in (
        ("A=10", "two cameras"),
        ("A=10,B=5", "more than one file"),
        ("A=10,C=5", "no camera or file"),
        ("m2=10,m3=5", "same camera"),
        ("A=10,m2=55", "past the end"),
    ):
        with pytest.raises(RoughCutError, match=message):
            sync.parse_anchor(text, found)
    clash = [sync.parse_anchor("A=10,m2=5", found), sync.parse_anchor("A=20,m2=5", found)]
    with pytest.raises(RoughCutError, match="disagree"):
        sync.anchor_clocks(clash, found)


# ── cameras ──────────────────────────────────────────────────────────────────

def media(*files):
    return {"files": [
        {"id": i, "kind": "video", "device": device, "duration": "100/1",
         "captured": {"utc": f"2026-10-03T14:{minute:02d}:00Z"}}
        for i, device, minute in files
    ]}


def test_two_cameras_of_one_model_are_told_apart_by_overlap_or_by_name():
    same = media(("m1", "pocket", 0), ("m2", "pocket", 1), ("m3", "pocket", 10))
    assert {r.camera for r in sync.collect_recordings(same)} == {"pocket", "pocket-2"}
    named = sync.collect_recordings(media(("m1", "pocket", 0), ("m2", "pocket", 30)), {"m2": "side"})
    assert {r.camera for r in named} == {"pocket", "side"}


def test_one_camera_is_an_error(tmp_path):
    job = tmp_path / "job"
    write_json(job / "job.json", {"schema": 1, "media_root": str(tmp_path)})
    document = media(("m1", "pocket", 0), ("m2", "pocket", 30))
    for entry in document["files"]:
        entry.update({"path": entry["id"] + ".mov", "rate": "30/1", "size": [64, 36]})
    write_json(job / "media.json", {"schema": 1, **document})
    with pytest.raises(RoughCutError, match="two cameras"):
        sync.run_sync_command(type("Args", (), {"job": str(job), "anchor": [], "camera": [], "clear_anchors": False})())
    assert not Job(job).sync_file.exists()
