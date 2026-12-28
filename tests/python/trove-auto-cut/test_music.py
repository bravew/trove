"""Music: beats found in the sound, sections accepted or refused, and cuts moved to the beat."""
from __future__ import annotations

import json
import subprocess
import wave
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from roughcut import music, soundtrack, storyboard
from roughcut.cli import main as cli_main
from roughcut.common import Job, RoughCutError, frac_str, parse_fraction, write_json
from roughcut.timeline import validate_media, validate_timeline

RATE = Fraction(30000, 1001)
SIZE = (320, 180)
SR = 44100
FRAME_S = float(1 / RATE)


# ── generated tracks with known beats ────────────────────────────────────────

def _kick():
    t = np.arange(int(0.18 * SR)) / SR
    return np.sin(2 * np.pi * (55 + 90 * np.exp(-t * 40)) * t) * np.exp(-t * 22)


def _snare(rng):
    t = np.arange(int(0.14 * SR)) / SR
    return (rng.standard_normal(len(t)) * 0.6 + np.sin(2 * np.pi * 190 * t)) * np.exp(-t * 30) * 0.7


def _hat(rng):
    t = np.arange(int(0.05 * SR)) / SR
    n = rng.standard_normal(len(t))
    return np.diff(n, prepend=0) * np.exp(-t * 90) * 0.3


def _put(x, at, sound, gain=1.0):
    start = int(round(at * SR))
    count = min(len(sound), len(x) - start)
    if count > 0:
        x[start:start + count] += sound[:count] * gain


def _track(beats, length, *, seed=1, weak=False):
    """A drum beat on each of ``beats``, over a quiet pad and hiss."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(length * SR)) / SR
    x = sum(np.sin(2 * np.pi * f * t + rng.random() * 6) * 0.08 for f in (220, 277, 330))
    x = x * (0.5 + 0.5 * np.sin(2 * np.pi * t / 7)) + rng.standard_normal(len(t)) * 0.003
    for index, at in enumerate(beats):
        gain = rng.uniform(0.5, 1.0) if weak else 1.0
        _put(x, at, _kick(), gain)
        if index % 2 == 1:
            _put(x, at, _snare(rng), gain * 0.8)
        if index + 1 < len(beats):
            _put(x, (at + beats[index + 1]) / 2, _hat(rng), rng.uniform(0.5, 1.0))
    return x


def _write_wav(path: Path, x: np.ndarray) -> Path:
    x = x / max(1e-9, np.abs(x).max()) * 0.8
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SR)
        handle.writeframes((x * 32767).astype("<i2").tobytes())
    return path


def steady_beats(length=36.0, bpm=120, first=0.437):
    return np.arange(first, length - 0.3, 60 / bpm)


def uneven_beats(length=36.0, bpm=96, seed=5):
    rng = np.random.default_rng(seed)
    base = np.arange(0.52, length - 0.3, 60 / bpm)
    return base + np.clip(rng.normal(0, 0.02, len(base)), -0.04, 0.04)


def changing_beats(length=40.0, before=100, after=132, at=17.3):
    out, t = [], 0.41
    while t < length - 0.3:
        out.append(t)
        t += 60 / (before if t < at else after)
    return np.array(out)


def pad_only(length=24.0, seed=3):
    rng = np.random.default_rng(seed)
    t = np.arange(int(length * SR)) / SR
    x = sum(np.sin(2 * np.pi * f * t + rng.random() * 6) * 0.1 for f in (110, 165, 220))
    return x * (0.6 + 0.4 * np.sin(2 * np.pi * t / 11)) + rng.standard_normal(len(t)) * 0.004


def noise_only(length=24.0, seed=4):
    rng = np.random.default_rng(seed)
    t = np.arange(int(length * SR)) / SR
    return rng.standard_normal(len(t)) * (0.2 + 0.1 * np.sin(2 * np.pi * t / 9))


def random_hits(length=24.0, seed=6):
    rng = np.random.default_rng(seed)
    x = sum(np.sin(2 * np.pi * f * np.arange(int(length * SR)) / SR) * 0.05 for f in (110, 220))
    x += rng.standard_normal(len(x)) * 0.003
    at = 0.4
    while at < length - 0.3:
        _put(x, at, _snare(rng) if rng.random() < 0.5 else _kick(), rng.uniform(0.4, 1.0))
        at += rng.uniform(0.15, 1.4)
    return x


@pytest.fixture(scope="module")
def tracks(tmp_path_factory) -> dict:
    root = tmp_path_factory.mktemp("tracks")
    out = {}
    for name, (beats, length, weak) in {
        "steady": (steady_beats(), 36.0, False),
        "uneven": (uneven_beats(), 36.0, True),
        "changing": (changing_beats(), 40.0, False),
    }.items():
        out[name] = (_write_wav(root / f"{name}.wav", _track(beats, length, weak=weak)), beats)
    for name, x in {"pad": pad_only(), "noise": noise_only(), "hits": random_hits()}.items():
        out[name] = (_write_wav(root / f"{name}.wav", x), None)
    return out


@pytest.fixture(scope="module")
def analyses(tracks) -> dict:
    return {name: music.analyze_track(path) for name, (path, _) in tracks.items()}


@pytest.mark.parametrize("name", ["steady", "uneven", "changing"])
def test_at_least_95_percent_of_beats_are_found_within_50_ms(tracks, analyses, name):
    _, known = tracks[name]
    analysis = analyses[name]
    assert all(s.accepted for s in analysis["sections"]), [music._summary(s) for s in analysis["sections"]]
    found = np.array([t for t, _ in analysis["beats"]])
    assert len(found) >= 0.95 * len(known)
    close = [np.min(np.abs(found - t)) for t in known]
    assert np.mean([d <= 0.05 for d in close]) >= 0.95
    assert np.median(close) < 0.01
    # Almost every beat is a real attack, not a beat invented between them.
    assert np.mean([np.min(np.abs(known - t)) <= 0.05 for t in found]) >= 0.9


def test_tempo_change_is_recorded_in_sections(analyses):
    sections = [s for s in analyses["changing"]["sections"] if s.accepted]
    early = [s.bpm for s in sections if s.start < 15]
    late = [s.bpm for s in sections if s.start > 25]
    assert early and late and all(abs(b - 100) < 2 for b in early) and all(abs(b - 132) < 2 for b in late)
    assert abs(analyses["changing"]["bpm"] - 116) < 5  # the median of both halves, not one of them


def test_beats_are_placed_on_the_attack_not_the_grid(analyses, tracks):
    _, known = tracks["uneven"]
    found = np.array([t for t, _ in analyses["uneven"]["beats"]])
    # The jittered kicks are up to 40 ms off a fixed grid; each beat sits on its own kick.
    assert np.median([np.min(np.abs(found - t)) for t in known]) < 0.005


@pytest.mark.parametrize("name", ["pad", "noise", "hits"])
def test_a_track_without_a_beat_is_refused_with_points_to_choose(analyses, name):
    analysis = analyses[name]
    assert not any(s.accepted for s in analysis["sections"])
    assert not analysis["beats"]
    assert 3 <= len(analysis["points"]) <= music.POINTS
    assert all(a < b for a, b in zip(analysis["points"], analysis["points"][1:]))
    assert all(0.3 < p < 24 for p in analysis["points"])


def test_hand_picked_points_become_beats_and_bars_need_a_heard_first_beat():
    analysis = {"beats": [(0.5 + 0.5 * n, 0.9) for n in range(16)], "sections": [], "bpm": 120.0, "points": []}
    plain = music.beat_list(analysis, [2.3, 5.0], None)
    assert [b["at"] for b in plain if b["picked"]] == [2.3, 5.0]
    assert not any("bar" in b for b in plain)
    barred = music.beat_list(analysis, [], 2.0)
    first = next(b for b in barred if "bar" in b)
    assert (first["bar"], first["beat"]) == (1, 1)
    assert [b["beat"] for b in barred if "beat" in b][:8] == [1, 2, 3, 4, 1, 2, 3, 4]
    with pytest.raises(RoughCutError, match="nearest"):
        music.beat_list(analysis, [], 0.0)


# ── a job to move cuts in ────────────────────────────────────────────────────

def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-nostdin", *args], check=True)


def _clip(path: Path, seconds: float, colour: str, *, tone: int | None = None) -> None:
    args = ["-f", "lavfi", "-i", f"color={colour}:size={SIZE[0]}x{SIZE[1]}:rate=30000/1001:duration={seconds}"]
    if tone:
        args += ["-f", "lavfi", "-i", f"sine=frequency={tone}:sample_rate=48000:duration={seconds}"]
    args += ["-c:v", "libx264", "-preset", "ultrafast", "-qp", "4", "-pix_fmt", "yuv420p", "-g", "15"]
    _ffmpeg(*args, *(["-c:a", "aac"] if tone else []), str(path))


@pytest.fixture(scope="module")
def footage(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("music clips")
    (root / "media").mkdir()
    for index, colour in enumerate(("red", "green", "blue", "white", "yellow", "purple")):
        _clip(root / "media" / f"c{index}.mp4", 8.0, colour, tone=None if index == 2 else 440 + 100 * index)
    return root


def _media() -> dict:
    return {
        "schema": 1,
        "files": [
            {"id": f"m{i}", "path": f"c{i}.mp4", "kind": "video", "duration": "8/1", "rate": "30000/1001",
             "size": list(SIZE), "has_audio": i != 2}
            for i in range(6)
        ],
    }


def _shot(item_id, media, frame_in, at, frames, scene="sc001", **extra):
    start = Fraction(frame_in) / RATE
    return {"id": item_id, "type": "clip", "media": media, "in": frac_str(start), "at": at, "frames": frames,
            "scene": scene, **extra}


def project(tmp_path: Path, footage: Path, main: list, *, overlay: list = (), markers: list = (), music_track=None,
            scenes=None, revision=1, extra_media: list = ()) -> tuple[Job, dict]:
    job = Job(tmp_path / "job #music")
    job.directory.mkdir(parents=True, exist_ok=True)
    write_json(job.job_file, {"schema": 1, "media_root": str(footage / "media")})
    media = _media()
    media["files"] += list(extra_media)
    write_json(job.media_file, validate_media(media))
    tracks = [{"id": "V1", "kind": "video", "role": "main", "enabled": True, "items": list(main)}]
    if overlay:
        tracks.append({"id": "V2", "kind": "video", "role": "overlay", "enabled": True, "items": list(overlay)})
    if music_track is not None:
        tracks.append({"id": "A1", "kind": "audio", "role": "music", "enabled": True, "items": list(music_track)})
    timeline = {"schema": 1, "revision": revision, "rate": frac_str(RATE), "size": list(SIZE),
                "features": {"map_pins": False, "beat_match": "off"},
                "scenes": scenes or [{"id": "sc001", "title": "One"}, {"id": "sc002", "title": "Two"}, {"id": "sc003", "title": "Three"}],
                "tracks": tracks, "rejected": [], "markers": list(markers)}
    write_json(job.timeline_file, validate_timeline(timeline, media=media))
    return job, timeline


def run_cli(*argv: str) -> dict:
    """Run the real command line and return its JSON."""
    import contextlib
    import io

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = cli_main([*argv, "--json"])
    assert code == 0, buffer.getvalue()
    return json.loads(buffer.getvalue())


def song_file(path: Path, seconds: float = 40.0) -> Path:
    """A plain tone with no beat in it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _ffmpeg("-f", "lavfi", "-i", f"sine=frequency=220:sample_rate=44100:duration={seconds}", "-c:a", "aac", str(path))
    return path


def beat_song(path: Path, first: float, step: float, length: float = 24.0) -> Path:
    """A drum beat at ``first + step * n`` seconds, for the music command to find."""
    beats = np.array([first + step * n for n in range(int((length - 0.4 - first) / step) + 1)])
    return _write_wav(path, _track(beats, length))


# ── cuts on the beat ─────────────────────────────────────────────────────────

def test_a_cut_moves_to_the_beat_and_both_sides_roll(tmp_path, footage):
    main = [_shot("s1", "m0", 0, 0, 90), _shot("s2", "m1", 60, 90, 90), _shot("s3", "m3", 30, 180, 120)]
    job, before = project(tmp_path, footage, main)
    # Frame 90 is 3.003 s and frame 180 is 6.006 s; the beats at 3.0 s and 6.0 s round to those frames.
    track = beat_song(tmp_path / "beat 2s.wav", 0.0, 0.5, 24.0)
    result = run_cli("music", str(track), "--mode", "full-rhythm", "--apply", "--job", str(job.directory))
    assert [m["item"] for m in result["matched"]] == ["s2", "s3"]
    assert [m["moved"] for m in result["matched"]] == [0, 0]
    assert result["matched"][0]["error_frames"] == 0 and abs(result["matched"][0]["error_ms"]) < 1000 / float(RATE)
    # Beats at 2.9 s and 6.1 s: the first cut goes 3 frames earlier, the second 3 frames later.
    track = beat_song(tmp_path / "beat 2.5s.wav", 0.1, 0.4, 24.0)
    result = run_cli("music", str(track), "--mode", "full-rhythm", "--apply", "--job", str(job.directory))
    items = {i["id"]: i for i in json.loads(job.timeline_file.read_text())["tracks"][0]["items"]}
    assert [m["moved"] for m in result["matched"]] == [-3, 3]
    assert (items["s1"]["at"], items["s1"]["frames"]) == (0, 87)
    assert (items["s2"]["at"], items["s2"]["frames"]) == (87, 96)
    assert parse_fraction(items["s2"]["in"]) == Fraction(57, RATE)  # its source advanced with its start
    assert (items["s3"]["at"], items["s3"]["frames"]) == (183, 117)
    assert items["s2"]["beat"] == {"n": 7, "error_frames": 0} and items["s3"]["beat"] == {"n": 15, "error_frames": 0}
    assert sum(i["frames"] for i in items.values()) == sum(i["frames"] for i in before["tracks"][0]["items"])
    assert items["s3"]["at"] == 183  # every other item and the end of the programme are where they were


def test_the_window_keeps_a_cut_off_the_beat_when_no_beat_is_close(tmp_path, footage):
    main = [_shot("s1", "m0", 0, 0, 90), _shot("s2", "m1", 30, 90, 90)]
    job, _ = project(tmp_path, footage, main)
    track = beat_song(tmp_path / "song.wav", 0.35, 0.4, 24.0)  # the nearest beat to frame 90 is frame 94
    result = run_cli("music", str(track), "--mode", "full-rhythm", "--apply", "--window", "3", "--job", str(job.directory))
    assert result["matched"] == [] and any("nearest beat is 4 frames later" in line for line in result["off_beat"])
    items = json.loads(job.timeline_file.read_text())["tracks"][0]["items"]
    assert items[1]["at"] == 90 and "beat" not in items[1]
    result = run_cli("music", str(track), "--mode", "full-rhythm", "--apply", "--window", "6", "--job", str(job.directory))
    assert result["matched"][0]["moved"] == 4
    items = json.loads(job.timeline_file.read_text())["tracks"][0]["items"]
    assert (items[1]["at"], items[0]["frames"]) == (94, 94)


def test_a_locked_row_and_a_protected_range_outrank_the_beat(tmp_path, footage):
    main = [_shot("s1", "m0", 0, 0, 90), _shot("s2", "m1", 30, 90, 90, locked=True), _shot("s3", "m3", 30, 180, 90)]
    job, _ = project(tmp_path, footage, main)
    track = beat_song(tmp_path / "song.wav", 0.35, 0.4, 24.0)
    result = run_cli("music", str(track), "--mode", "full-rhythm", "--apply", "--job", str(job.directory))
    items = json.loads(job.timeline_file.read_text())["tracks"][0]["items"]
    assert (items[1]["at"], items[2]["at"]) == (90, 180)  # both cuts touch locked s2, so both stay
    assert result["matched"] == [] and all("s2 is locked" in line for line in result["off_beat"])

    main = [_shot("s1", "m0", 0, 0, 90), _shot("s2", "m1", 30, 90, 90)]
    job, _ = project(tmp_path / "second", footage, main)
    result = run_cli("music", str(track), "--mode", "full-rhythm", "--apply", "--protect", "s1=2.9-3.5", "--job", str(job.directory))
    assert result["matched"] == [] and any("protected" in line for line in result["off_beat"])
    result = run_cli("music", str(track), "--mode", "full-rhythm", "--apply", "--protect", "s1", "s2", "--job", str(job.directory))
    assert result["matched"] == []
    code = cli_main(["music", str(track), "--mode", "full-rhythm", "--apply", "--protect", "nope", "--job", str(job.directory)])
    assert code == 1


def test_camera_angles_and_broll_keep_their_place(tmp_path, footage):
    main = [_shot("s1", "m0", 0, 0, 90), _shot("s2", "m1", 30, 90, 90), _shot("s3", "m3", 30, 180, 120)]
    angle = [{"id": "c1", "type": "clip", "media": "m4", "in": "0/1", "at": 20, "frames": 100},
             {"id": "c2", "type": "clip", "media": "m5", "in": "0/1", "at": 120, "frames": 100}]
    job, _ = project(tmp_path, footage, main)
    timeline = json.loads(job.timeline_file.read_text())
    timeline["tracks"].append({"id": "V3", "kind": "video", "role": "camera", "enabled": True, "items": angle})
    write_json(job.timeline_file, timeline)
    track = beat_song(tmp_path / "song.wav", 0.35, 0.4, 24.0)
    before_camera = json.dumps(angle, sort_keys=True)
    result = run_cli("music", str(track), "--mode", "full-rhythm", "--apply", "--job", str(job.directory))
    after = json.loads(job.timeline_file.read_text())
    camera = next(t for t in after["tracks"] if t.get("role") == "camera")
    assert json.dumps(camera["items"], sort_keys=True) == before_camera  # sync never changes
    assert [m["item"] for m in result["matched"]] == ["s2", "s3"]
    # B-roll covering the cut: the cut stays, because nobody would see it move.  The b-roll start is a cut itself.
    main = [_shot("s1", "m0", 0, 0, 90), _shot("s2", "m1", 30, 90, 90)]
    over = [{"id": "b1", "type": "broll", "media": "m4", "in": "1/2", "at": 60, "frames": 60}]
    job, _ = project(tmp_path / "over", footage, main, overlay=over)
    result = run_cli("music", str(track), "--mode", "full-rhythm", "--apply", "--job", str(job.directory))
    assert [m["item"] for m in result["matched"]] == ["b1"]
    assert any("b1 covers" in line for line in result["off_beat"])
    b1 = next(i for t in json.loads(job.timeline_file.read_text())["tracks"] if t.get("role") == "overlay" for i in t["items"])
    assert b1["at"] == 58 and b1["frames"] == 62  # the beat at 1.95 s, two frames earlier; still over the cut


def test_broll_start_rolls_its_source_too(tmp_path, footage):
    main = [_shot("s1", "m0", 0, 0, 150)]
    over = [{"id": "b1", "type": "broll", "media": "m4", "in": "2/1", "at": 63, "frames": 40}]
    job, _ = project(tmp_path, footage, main, overlay=over)
    track = beat_song(tmp_path / "song.wav", 0.15, 0.4, 24.0)  # the beat at 2.15 s is frame 64
    result = run_cli("music", str(track), "--mode", "full-rhythm", "--apply", "--job", str(job.directory))
    b1 = next(i for t in json.loads(job.timeline_file.read_text())["tracks"] if t.get("role") == "overlay" for i in t["items"])
    assert b1["at"] == 64 and b1["frames"] == 39 and parse_fraction(b1["in"]) == Fraction(2) + 1 / RATE
    assert result["matched"][0]["error_frames"] == 0


def test_key_moments_only_moves_scene_changes_and_titles(tmp_path, footage):
    main = [_shot("s1", "m0", 0, 0, 90, scene="sc001"), _shot("s2", "m1", 30, 90, 90, scene="sc002"),
            _shot("s3", "m3", 30, 180, 90, scene="sc002"), _shot("s4", "m4", 30, 270, 90, scene="sc002"),
            _shot("s5", "m5", 30, 360, 90, scene="sc003")]
    job, _ = project(tmp_path, footage, main)
    track = beat_song(tmp_path / "song.wav", 0.35, 0.4, 30.0)
    result = run_cli("music", str(track), "--mode", "key-moments", "--apply", "--job", str(job.directory))
    # Cuts inside sc002 stay; the two scene changes move onto their beats, four frames later and two earlier.
    items = json.loads(job.timeline_file.read_text())["tracks"][0]["items"]
    assert [m["item"] for m in result["matched"]] == ["s2", "s5"]
    assert [m["moved"] for m in result["matched"]] == [4, -2]
    assert (items[1]["at"], items[2]["at"], items[3]["at"]) == (94, 180, 270) and "beat" not in items[3]
    assert (items[4]["at"], items[4]["frames"]) == (358, 92)
    # Limited to sc002, only the cut into sc002 follows the beat.
    result = run_cli("music", str(track), "--scenes", "sc002", "--apply", "--job", str(job.directory))
    assert [m["item"] for m in result["matched"]] == ["s2"]
    assert cli_main(["music", str(track), "--scenes", "sc009", "--job", str(job.directory)]) == 1


def test_full_rhythm_moves_every_cut_and_a_second_run_undoes_its_own_moves(tmp_path, footage):
    main = [_shot("s1", "m0", 0, 0, 90), _shot("s2", "m1", 30, 90, 90), _shot("s3", "m3", 30, 180, 90)]
    job, _ = project(tmp_path, footage, main)
    track = beat_song(tmp_path / "song.wav", 0.35, 0.4, 24.0)
    run_cli("music", str(track), "--mode", "full-rhythm", "--apply", "--job", str(job.directory))
    moved = [i["at"] for i in json.loads(job.timeline_file.read_text())["tracks"][0]["items"]]
    assert moved == [0, 94, 178]
    # Every shot is in sc001, so key moments has nothing to move: the earlier moves are put back first.
    result = run_cli("music", str(track), "--mode", "key-moments", "--apply", "--job", str(job.directory))
    assert result["matched"] == []
    restored = [i["at"] for i in json.loads(job.timeline_file.read_text())["tracks"][0]["items"]]
    assert restored == [0, 90, 180]
    # Background only places the song and leaves every cut where it was.
    result = run_cli("music", str(track), "--mode", "background", "--apply", "--job", str(job.directory))
    assert result["matched"] == [] and result["mode"] == "background only"
    after = json.loads(job.timeline_file.read_text())
    assert after["features"]["beat_match"] == "off"
    assert [i["at"] for i in after["tracks"][0]["items"]] == [0, 90, 180]


def test_a_cut_never_moves_into_speech(tmp_path, footage):
    main = [_shot("s1", "m0", 0, 0, 90), _shot("s2", "m1", 30, 90, 90)]  # s2 starts 1.001 s into its source
    job, _ = project(tmp_path, footage, main)
    (job.directory / "transcripts").mkdir()
    write_json(job.directory / "transcripts" / "m0.json", {"segments": [{"start": 3.05, "end": 3.6, "text": "hello there"}]})
    write_json(job.directory / "transcripts" / "m1.json", {"segments": []})
    track = beat_song(tmp_path / "song.wav", 0.35, 0.4, 24.0)  # the beat at 3.15 s is frame 94, four frames later
    result = run_cli("music", str(track), "--mode", "full-rhythm", "--apply", "--job", str(job.directory))
    items = json.loads(job.timeline_file.read_text())["tracks"][0]["items"]
    assert items[1]["at"] == 90 and any("speech" in line for line in result["off_beat"])
    # Four frames later would also lose the first word of s2, even though the new cut itself is between words.
    write_json(job.directory / "transcripts" / "m0.json", {"segments": []})
    write_json(job.directory / "transcripts" / "m1.json", {"segments": [{"start": 1.02, "end": 1.12, "text": "yes"}]})
    result = run_cli("music", str(track), "--mode", "full-rhythm", "--apply", "--job", str(job.directory))
    items = json.loads(job.timeline_file.read_text())["tracks"][0]["items"]
    assert items[1]["at"] == 90 and any("cut words off s2" in line for line in result["off_beat"])
    # Four frames earlier brings in the footage before s2, so a word there would be cut in half.
    earlier = beat_song(tmp_path / "earlier.wav", 0.06, 0.4, 24.0)  # the beat at 2.86 s is frame 86
    write_json(job.directory / "transcripts" / "m1.json", {"segments": [{"start": 0.7, "end": 0.98, "text": "well"}]})
    result = run_cli("music", str(earlier), "--mode", "full-rhythm", "--apply", "--job", str(job.directory))
    items = json.loads(job.timeline_file.read_text())["tracks"][0]["items"]
    assert items[1]["at"] == 90 and any("cut into speech in s2" in line for line in result["off_beat"])
    # The word at the start of s2 stays whole when the cut moves earlier, so that move is allowed.
    write_json(job.directory / "transcripts" / "m1.json", {"segments": [{"start": 1.02, "end": 1.12, "text": "yes"}]})
    result = run_cli("music", str(earlier), "--mode", "full-rhythm", "--apply", "--job", str(job.directory))
    items = json.loads(job.timeline_file.read_text())["tracks"][0]["items"]
    assert items[1]["at"] == 86 and result["matched"][0]["moved"] == -4
    assert parse_fraction(items[1]["in"]) == Fraction(26, RATE)


def test_a_cut_never_moves_before_the_start_of_the_next_file(tmp_path, footage):
    # The next shot starts at its file's first frame, as a map clip does.
    main = [_shot("s1", "m0", 0, 0, 90), _shot("s2", "m1", 0, 90, 90)]
    job, _ = project(tmp_path, footage, main)
    earlier = beat_song(tmp_path / "earlier.wav", 0.06, 0.4, 24.0)  # frame 86, which would need four frames before the file
    result = run_cli("music", str(earlier), "--mode", "full-rhythm", "--apply", "--job", str(job.directory))
    items = json.loads(job.timeline_file.read_text())["tracks"][0]["items"]
    assert items[1]["at"] == 90 and any("the file of s2 starts there" in line for line in result["off_beat"])
    later = beat_song(tmp_path / "later.wav", 0.35, 0.4, 24.0)  # frame 94 only trims the start of s2
    result = run_cli("music", str(later), "--mode", "full-rhythm", "--apply", "--job", str(job.directory))
    items = json.loads(job.timeline_file.read_text())["tracks"][0]["items"]
    assert items[1]["at"] == 94 and parse_fraction(items[1]["in"]) == Fraction(4, RATE)


def test_soundtrack_is_placed_whole_trimmed_and_faded(tmp_path, footage):
    main = [_shot("s1", "m0", 0, 0, 90), _shot("s2", "m1", 0, 90, 90)]  # 180 frames, 6.006 s
    job, _ = project(tmp_path, footage, main)
    song = song_file(tmp_path / "elsewhere" / "song.m4a", 40.0)
    result = run_cli("music", str(song), "--mode", "background", "--apply", "--job", str(job.directory))
    timeline = json.loads(job.timeline_file.read_text())
    media = json.loads(job.media_file.read_text())
    entry = next(e for e in media["files"] if e.get("external"))
    assert entry["path"] == str(song.resolve()) and entry["kind"] == "audio"
    track = next(t for t in timeline["tracks"] if t.get("role") == "music")
    item = track["items"][0]
    assert (item["at"], item["in"], item["frames"]) == (0, "0/1", 180)  # whole song from the start, cut to the picture
    music_doc = json.loads(job.music_file.read_text())
    assert music_doc["track"] == str(song.resolve()) and music_doc["media"] == entry["id"]
    # A short song keeps its own length and says so.
    short = song_file(tmp_path / "short.m4a", 2.0)
    result = run_cli("music", str(short), "--mode", "background", "--apply", "--job", str(job.directory))
    item = next(i for t in json.loads(job.timeline_file.read_text())["tracks"] if t.get("role") == "music" for i in t["items"])
    assert 59 <= item["frames"] <= 60 and any("ends" in note for note in result["notes"])
    # The soundtrack survives a re-ingest of the media folder, with the same id.
    from roughcut import ingest

    ingest.ingest_folder(SimpleNamespace(job=str(job.directory), folder=str(footage / "media"), wait=0.0, no_places=True, geonames=None))
    media = json.loads(job.media_file.read_text())
    assert any(e.get("external") and e["id"] == item["media"] for e in media["files"])


def test_the_finished_preview_has_the_song_and_a_fade_at_its_end(tmp_path, footage):
    from roughcut import decode, preview

    main = [_shot("s1", "m2", 0, 0, 90)]  # a silent shot: the song is all there is to hear
    job, _ = project(tmp_path, footage, main)
    song = song_file(tmp_path / "song.m4a", 20.0)
    run_cli("music", str(song), "--mode", "background", "--apply", "--job", str(job.directory))
    result = preview.run_preview_command(SimpleNamespace(job=str(job.directory), scene=None, full=False))
    assert result["frames"] == 90
    sound = decode.read_sound(job.directory / "preview.mp4", 0, 3.0)[:, 0]
    loud = float(np.sqrt(np.mean(sound[:48000] ** 2)))
    tail = float(np.sqrt(np.mean(sound[-4800:] ** 2)))
    assert loud > 0.01 and tail < loud * 0.15  # it plays, and it fades before the picture ends


def test_storyboard_shows_the_beat_and_error_for_each_matched_cut(tmp_path, footage):
    main = [_shot("s1", "m0", 0, 0, 90), _shot("s2", "m1", 30, 90, 90)]
    job, timeline = project(tmp_path, footage, main)
    from roughcut import storyboard as board

    board.commit(job, timeline, _media(), None, bump=False)
    track = beat_song(tmp_path / "song.wav", 0.35, 0.4, 20.0)
    run_cli("music", str(track), "--mode", "full-rhythm", "--apply", "--job", str(job.directory))
    text = job.storyboard_file.read_text()
    assert "Beat match: full rhythm" in text
    row = next(line for line in text.splitlines() if line.startswith("| s2 "))
    assert "| beat 7, +0 f |" in row
    parsed = storyboard.parse(text)
    assert parsed.revision == 2 and not parsed.problems
    diff = storyboard.pending(job)
    assert diff is not None and not diff.edits
    # A later edit through the storyboard keeps the beat on s2; when the cut under it moves, relay says so.
    edited = text.replace("| s1 | yes | 00:00:00;00 | 3.1 s |", "| s1 | yes | 00:00:00;00 | 3.3 s |")
    assert edited != text
    job.storyboard_file.write_text(edited)
    result = run_cli("storyboard", "apply", "--job", str(job.directory))
    items = json.loads(job.timeline_file.read_text())["tracks"][0]["items"]
    assert items[0]["frames"] == 99 and "beat" not in items[1]
    assert any("music --apply" in note for note in result["notes"])


def test_analysis_without_apply_changes_nothing_and_asks_the_question(tmp_path, footage):
    main = [_shot("s1", "m0", 0, 0, 90), _shot("s2", "m1", 0, 90, 90)]
    job, _ = project(tmp_path, footage, main)
    before = job.timeline_file.read_text()
    track = song_file(tmp_path / "song.m4a", 30.0)
    result = run_cli("music", str(track), "--job", str(job.directory))
    assert job.timeline_file.read_text() == before
    assert "Should the edit follow the music" in result["question"]
    assert result["mode"] == "key moments" and result["sections"] and "would_match" in result
    assert any("assumed" in note for note in result["notes"])
    doc = json.loads(job.music_file.read_text())
    assert doc["track"] == str(track.resolve()) and doc["mode"] == "key-moments" and doc["mode_chosen"] is False
    run_cli("music", str(track), "--mode", "full-rhythm", "--job", str(job.directory))
    doc = json.loads(job.music_file.read_text())
    assert doc["mode"] == "full-rhythm" and doc["mode_chosen"] is True


def test_a_soundtrack_without_a_beat_is_refused_and_points_are_offered(tmp_path, footage):
    main = [_shot("s1", "m0", 0, 0, 90), _shot("s2", "m1", 0, 90, 90)]
    job, _ = project(tmp_path, footage, main)
    pad = _write_wav(tmp_path / "pad.wav", pad_only(24.0))
    result = run_cli("music", str(pad), "--mode", "full-rhythm", "--apply", "--job", str(job.directory))
    assert "no steady beat" in result["no_beat"] and 2 <= len(result["points"]) <= music.POINTS
    assert result["matched"] == []
    assert any(t.get("role") == "music" and t["items"] for t in json.loads(job.timeline_file.read_text())["tracks"])
    beats = music.beat_list({"beats": [], "sections": [], "bpm": None, "points": []}, result["points"][:2], None)
    assert [b["picked"] for b in beats] == [True, True]


def test_a_song_that_ends_before_the_picture_fades_out(tmp_path, footage):
    from roughcut import decode, preview

    main = [_shot("s1", "m2", 0, 0, 150)]  # 5 s of silent picture
    song = song_file(tmp_path / "short.m4a", 3.0)
    media = _media()
    media["files"].append({"id": "mu", "path": str(song.resolve()), "kind": "audio", "duration": "3/1", "external": True})
    timeline = {"schema": 1, "revision": 1, "rate": frac_str(RATE), "size": list(SIZE), "scenes": [{"id": "sc001", "title": "One"}],
                "tracks": [{"id": "V1", "kind": "video", "role": "main", "enabled": True, "items": main},
                           {"id": "A1", "kind": "audio", "role": "music", "enabled": True,
                            "items": [{"id": "mu001", "type": "clip", "media": "mu", "in": "0/1", "at": 0, "frames": 90}]}],
                "rejected": [], "markers": []}
    job = Job(tmp_path / "shortjob")
    job.directory.mkdir()
    write_json(job.job_file, {"schema": 1, "media_root": str(footage / "media")})
    write_json(job.media_file, validate_media(media))
    write_json(job.timeline_file, validate_timeline(timeline, media=media))
    canvas = preview.make_canvas(job, timeline, media, SIZE, decode.proxy_encoder(), originals=False)
    main_sound, bed = soundtrack.build(canvas, timeline, 0, 150)
    assert bed is not None and not main_sound.any()
    level = np.sqrt(np.mean(bed ** 2, axis=1))
    middle = float(level[48000:72000].mean())
    near_end = float(level[int(2.9 * 48000) - 4800:int(2.9 * 48000)].mean())
    assert middle > 0.01 and near_end < middle * 0.6 and float(level[int(3.05 * 48000):].max()) == 0.0


# ── several songs ────────────────────────────────────────────────────────────

def _three_scenes():
    return [_shot("s1", "m0", 0, 0, 90), _shot("s2", "m1", 30, 90, 90, scene="sc002"),
            _shot("s3", "m3", 30, 180, 90, scene="sc003"), _shot("s4", "m4", 30, 270, 90, scene="sc003")]


def test_each_song_starts_at_its_scene_and_fades_into_the_next(tmp_path, footage):
    job, _ = project(tmp_path, footage, _three_scenes())
    first = beat_song(tmp_path / "first @ home.wav", 0.0, 0.5, 24.0)
    second = beat_song(tmp_path / "second.wav", 0.1, 0.4, 24.0)
    where = ("--job", str(job.directory))
    result = run_cli("music", "--cue", f"{first}@sc001", "--cue", f"{second}@sc002+4", "--cue", f"{first}@sc003+10",
                     "--mode", "full-rhythm", "--apply", *where)
    timeline = json.loads(job.timeline_file.read_text())
    songs = next(t for t in timeline["tracks"] if t.get("role") == "music")["items"]
    assert [(i["at"], i["frames"], float(parse_fraction(i["in"]))) for i in songs] == [(0, 90, 0), (90, 90, 4), (180, 180, 10)]
    assert "transition" not in songs[0] and [i["transition"] for i in songs[1:]] == [{"kind": "dissolve", "frames": 30}] * 2
    assert songs[0]["media"] == songs[2]["media"] != songs[1]["media"]  # one song twice is one file
    # Every matched cut is on a beat of the song heard there: the first has beats at 0.5 s, the second at 4.1 s + 0.4 n.
    seconds = {i["id"]: i["at"] * FRAME_S for i in timeline["tracks"][0]["items"]}
    assert {m["item"] for m in result["matched"]} == {"s2", "s3", "s4"}
    assert abs((seconds["s4"] - 180 * FRAME_S + 10) % 0.5) < 0.03 or abs((seconds["s4"] - 180 * FRAME_S + 10) % 0.5 - 0.5) < 0.03
    stored = json.loads(job.music_file.read_text())
    assert [c["scene"] for c in stored["cues"]] == ["sc001", "sc002", "sc003"] and stored["track"] == str(first)

    # Asking again changes nothing; one plain song replaces the cues.
    revision = json.loads(job.timeline_file.read_text())["revision"]
    assert run_cli("music", "--apply", *where)["revision"] == revision
    run_cli("music", str(first), "--apply", *where)
    songs = next(t for t in json.loads(job.timeline_file.read_text())["tracks"] if t.get("role") == "music")["items"]
    assert len(songs) == 1 and "cues" not in json.loads(job.music_file.read_text())


def test_a_quiet_song_is_turned_up_to_match_the_first_without_clipping(tmp_path, footage):
    job, _ = project(tmp_path, footage, _three_scenes())
    loud = beat_song(tmp_path / "loud.wav", 0.0, 0.5, 24.0)
    quiet = tmp_path / "quiet.wav"
    _ffmpeg("-i", str(loud), "-af", "volume=-9dB", str(quiet))
    where = ("--job", str(job.directory))
    result = run_cli("music", "--cue", f"{loud}@sc001", "--cue", f"{quiet}@sc002", "--cue", f"{loud}@sc003", "--apply", *where)
    timeline = json.loads(job.timeline_file.read_text())
    songs = next(t for t in timeline["tracks"] if t.get("role") == "music")["items"]
    assert "gain" not in songs[0] and "gain" not in songs[2] and songs[1]["gain"] == pytest.approx(9, abs=0.6)
    assert any("quiet.wav plays" in n and "louder to match loud.wav" in n for n in result["notes"])
    # A volume the user chose stays, and asking again changes nothing.
    run_cli("shot", songs[1]["id"], "--gain", "3", *where)
    run_cli("music", "--apply", *where)
    again = next(t for t in json.loads(job.timeline_file.read_text())["tracks"] if t.get("role") == "music")["items"]
    assert again[1]["gain"] == 3.0
    run_cli("shot", songs[1]["id"], "--gain", "0", *where)
    run_cli("music", "--apply", *where)
    back = next(t for t in json.loads(job.timeline_file.read_text())["tracks"] if t.get("role") == "music")["items"]
    assert back[1]["gain"] == songs[1]["gain"]
    with pytest.raises(RoughCutError, match="--sound is for shots"):
        storyboard.run_shot_command(SimpleNamespace(job=str(job.directory), items=[songs[1]["id"]], gain=None, sound="off", style=None))

    # One song over the whole film keeps a chosen volume too.
    run_cli("music", str(quiet), "--apply", *where)
    only = next(t for t in json.loads(job.timeline_file.read_text())["tracks"] if t.get("role") == "music")["items"]
    run_cli("shot", only[0]["id"], "--gain=-4", *where)
    run_cli("music", "--apply", *where)
    only = next(t for t in json.loads(job.timeline_file.read_text())["tracks"] if t.get("role") == "music")["items"]
    assert len(only) == 1 and only[0]["gain"] == -4.0

    bed, lowered = soundtrack.headroom(np.array([[0.5, 2.0], [-1.0, 0.0]], np.float32))
    assert float(np.abs(bed).max()) == 1.0 and lowered == pytest.approx(6.02, abs=0.01)
    assert soundtrack.headroom(np.full((4, 2), 0.5, np.float32))[1] == 0.0


def _quiet_end(path: Path, sound: float, silence: float) -> Path:
    """A tone followed by silence, as many song files are."""
    _ffmpeg("-f", "lavfi", "-i", f"sine=frequency=220:sample_rate=44100:duration={sound}",
            "-af", f"apad=pad_dur={silence}", "-c:a", "pcm_s16le", str(path))
    return path


def test_the_last_sound_of_an_end_cue_falls_on_the_last_frame(tmp_path, footage):
    job, _ = project(tmp_path, footage, _three_scenes())  # 360 frames, 12.012 s
    first = song_file(tmp_path / "first.m4a", 20.0)
    last = _quiet_end(tmp_path / "last.wav", 5.0, 3.0)
    where = ("--job", str(job.directory))
    result = run_cli("music", "--cue", f"{first}@sc001", "--cue", f"{last}@end", "--apply", *where)
    assert not any("silent" in n or "before the" in n for n in result["notes"])
    items = next(t for t in json.loads(job.timeline_file.read_text())["tracks"] if t.get("role") == "music")["items"]
    heard = round(5 * RATE)
    assert abs(items[1]["at"] - (360 - heard)) <= 3 and items[1]["at"] + items[1]["frames"] == 360
    assert items[1]["in"] == "0/1" and items[1]["ends"] == "film"
    assert items[0]["at"] + items[0]["frames"] == items[1]["at"]
    # Asked for again without cues, it is worked out again.
    again = run_cli("music", "--apply", *where)
    assert [c["from"] for c in again["cues"]] == [c["from"] for c in result["cues"]]


def test_a_song_longer_than_the_film_is_joined_partway_to_end_with_it(tmp_path, footage):
    job, _ = project(tmp_path, footage, _three_scenes())
    song = _quiet_end(tmp_path / "long.wav", 20.0, 4.0)
    run_cli("music", "--cue", f"{song}@end", "--apply", "--job", str(job.directory))
    item = next(t for t in json.loads(job.timeline_file.read_text())["tracks"] if t.get("role") == "music")["items"][0]
    assert (item["at"], item["frames"]) == (0, 360)
    assert abs(float(parse_fraction(item["in"])) - (20 - 360 / float(RATE))) < 0.15


def test_a_song_that_stops_in_silence_is_reported_and_end_cues_are_checked(tmp_path, footage):
    job, _ = project(tmp_path, footage, _three_scenes())
    song = _quiet_end(tmp_path / "tail.wav", 9.0, 6.0)
    where = ("--job", str(job.directory))
    result = run_cli("music", "--cue", f"{song}@sc001", *where)
    assert any("falls silent" in n and "@end" in n for n in result["notes"])
    for argv in (("--cue", f"{song}@end", "--cue", f"{song}@sc002"), ("--cue", f"{song}@sc003", "--cue", f"{song}@end"),
                 ("--cue", f"{song}@end+9.5")):
        assert cli_main(["music", *argv, *where]) != 0, argv


def test_a_song_that_runs_out_is_reported_and_wrong_cues_are_refused(tmp_path, footage, capsys):
    job, _ = project(tmp_path, footage, _three_scenes())
    short = beat_song(tmp_path / "short.wav", 0.0, 0.5, 4.0)
    where = ("--job", str(job.directory))
    result = run_cli("music", "--cue", f"{short}@sc001+3", "--cue", f"{short}@sc003", *where)
    assert any("ends 5.0 s before the next song" in n for n in result["notes"])
    assert any("ends 2.0 s before the picture does" in n for n in result["notes"])
    assert not any(t.get("role") == "music" for t in json.loads(job.timeline_file.read_text())["tracks"])  # only a look
    for argv in (
        ("--cue", f"{short}@sc002", "--cue", f"{short}@sc001"), ("--cue", f"{short}@sc009"), ("--cue", str(short)),
        ("--cue", f"{short}@sc001+9"), ("--cue", f"{short}@sc001", "--points", "1"), (str(short), "--cue", f"{short}@sc001"),
    ):
        assert cli_main(["music", *argv, *where]) != 0, argv
