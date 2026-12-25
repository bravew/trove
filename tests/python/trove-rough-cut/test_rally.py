"""Rally marking on synthetic games.  A cut into a live rally is the worst error."""
from __future__ import annotations

import subprocess
import wave
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from roughcut import cli, rally
from roughcut.common import Job, RoughCutError, frac_str, parse_fraction, read_json, write_json

FS = 16000
FPS = 25
W, H = 192, 108

LIVE = [(8, 18), (35, 45)]                       # the two rallies
MOVING = [(8, 21), (35, 47)]                     # play, then a moment of celebration
WHISTLES = [5, 18, 32, 45]                       # before each serve and after each point
LENGTH = 60


# ── synthetic footage ────────────────────────────────────────────────────────

def tone(seconds: float, hz: float, level: float = 0.3) -> np.ndarray:
    count = int(seconds * FS)
    ramp = np.minimum(1, np.minimum(np.arange(count), np.arange(count)[::-1]) / (0.01 * FS))
    return level * ramp * np.sin(2 * np.pi * hz * np.arange(count) / FS)


def voice(seconds: float) -> np.ndarray:
    """A shout: many harmonics, some of them inside the whistle band."""
    return sum(tone(seconds, 220 * k, 0.4 / k) for k in range(1, 20))


def put(sound: np.ndarray, at: float, piece: np.ndarray) -> None:
    start = int(at * FS)
    piece = piece[: len(sound) - start]
    sound[start:start + len(piece)] += piece


def game_sound(seconds: float = LENGTH, whistles=WHISTLES, seed: int = 1) -> np.ndarray:
    sound = np.random.default_rng(seed).standard_normal(int(seconds * FS)) * 0.01
    for at in whistles:
        put(sound, at, tone(0.5, 3000))
    return sound


def picture(seconds: float, moving, seed: int = 2):
    """A still hall with six players who move only during ``moving``."""
    rng = np.random.default_rng(seed)
    hall = np.kron(rng.integers(60, 120, (H // 6, W // 6)), np.ones((6, 6))).astype(np.uint8)
    places = np.array([[20, 20], [50, 60], [90, 30], [120, 70], [150, 20], [70, 80]], dtype=float)
    speed = np.array([[6, 3], [-5, 4], [4, -5], [-6, -3], [5, 5], [-4, 6]], dtype=float) * 10 / FPS
    limit = np.array([W - 14, H - 14])
    for number in range(int(seconds * FPS)):
        if any(a <= number / FPS < b for a, b in moving):
            places += speed
            out = (places < 0) | (places > limit)
            speed[out] *= -1
            places = np.clip(places, 0, limit)
        frame = hall.copy()
        for index, (x, y) in enumerate(places.astype(int)):
            frame[y:y + 14, x:x + 14] = 230 if index % 2 else 15
        yield frame


def make_video(path: Path, sound: np.ndarray, moving, seed: int = 2) -> None:
    seconds = len(sound) / FS
    wav = path.with_suffix(".wav")
    with wave.open(str(wav), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(FS)
        handle.writeframes((np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes())
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}",
         "-r", str(FPS), "-i", "pipe:0", "-i", str(wav), "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-shortest", str(path)],
        input=b"".join(frame.tobytes() for frame in picture(seconds, moving, seed)), check=True,
    )
    wav.unlink()


def make_job(root: Path, files: dict[str, tuple[np.ndarray, list]]) -> Path:
    """``files`` maps a media id to its sound and the times when players move."""
    media_root, job = root / "media", root / "job"
    media_root.mkdir(parents=True)
    job.mkdir()
    entries = []
    for media_id, (sound, moving) in files.items():
        make_video(media_root / f"{media_id}.mp4", sound, moving)
        entries.append({
            "id": media_id, "path": f"{media_id}.mp4", "kind": "video", "duration": frac_str(Fraction(len(sound), FS)),
            "rate": f"{FPS}/1", "size": [W, H], "device": media_id, "has_audio": True,
            "color": {"tag": "bt709", "profile": "normal", "source": "probe"},
            "captured": {"utc": "2026-10-03T14:00:00Z", "local": "2026-10-03T14:00:00Z", "source": "test", "confidence": "high"},
        })
    write_json(job / "media.json", {"schema": 1, "files": entries})
    write_json(job / "job.json", {"schema": 1, "media_root": str(media_root)})
    return job


def noisy_game() -> np.ndarray:
    """The game with every kind of false whistle during play."""
    sound = game_sound()
    put(sound, 10.0, tone(0.5, 3700))        # the next court's referee, during rally 1
    put(sound, 13.0, voice(1.0))             # someone shouting
    put(sound, 37.0, tone(5.0, 3000, 0.2))   # a long note in the hall's music
    put(sound, 43.0, tone(0.4, 2500))        # the next court again, just before the point
    return sound


def run(job: Path, *argv: str) -> None:
    assert cli.main([*argv, "--job", str(job)]) == 0


def ranges(job: Path, media_id: str = "m001") -> list[dict]:
    return [r for r in read_json(job / "rallies.json")["ranges"] if r["media"] == media_id]


def removed(job: Path, media_id: str = "m001") -> list[tuple[float, float]]:
    doc = rally.load_rallies(Job(job))
    _, gone = rally.kept_spans(ranges_of(doc, media_id), Fraction(LENGTH), parse_fraction(doc["before_s"]), parse_fraction(doc["after_s"]))
    return [(float(a), float(b)) for a, b in gone]


def ranges_of(doc: dict, media_id: str) -> list[dict]:
    return [r for r in doc["ranges"] if r["media"] == media_id]


def assert_rallies_whole(gone: list[tuple[float, float]]) -> None:
    for serve, point in LIVE:
        for a, b in gone:
            assert b <= serve - 2 or a >= point + 1.5, f"{a} to {b} cuts into the rally at {serve} to {point}"


@pytest.fixture(scope="module")
def marked(tmp_path_factory):
    job = make_job(tmp_path_factory.mktemp("game"), {"m001": (noisy_game(), MOVING)})
    run(job, "rally", "mark")
    return job


@pytest.fixture
def job(marked, tmp_path):
    """A copy of the marked job that a test may change."""
    folder = tmp_path / "job"
    folder.mkdir()
    for name in ("job.json", "media.json", "rallies.json"):
        (folder / name).write_bytes((marked / name).read_bytes())
    return folder


# ── signals ──────────────────────────────────────────────────────────────────

def test_whistle_found_and_false_ones_refused():
    sound = np.random.default_rng(3).standard_normal(20 * FS) * 0.01
    put(sound, 2.0, tone(0.5, 3000))
    put(sound, 6.0, voice(1.0))
    put(sound, 9.0, tone(5.0, 3000))       # music: far too long for a whistle
    put(sound, 16.0, tone(0.05, 3000))     # a squeak of a shoe: too short
    found = rally.whistles(sound.astype(np.float32))
    assert [round(w.start) for w in found] == [2]
    assert abs(found[0].hz - 3000) < 40


def test_a_double_blast_is_one_signal():
    sound = np.zeros(8 * FS)
    put(sound, 2.0, tone(0.3, 3000))
    put(sound, 2.6, tone(0.3, 3000))
    assert len(rally.whistles(sound.astype(np.float32))) == 1


def test_merging_whistles_keeps_the_length_and_pitch_limits():
    long = np.zeros(8 * FS)
    put(long, 2.0, tone(1.5, 3000))
    put(long, 4.0, tone(1.5, 3000))          # 0.5 s apart, but 3.5 s joined
    assert len(rally.whistles(long.astype(np.float32))) == 2
    pitched = np.zeros(8 * FS)
    put(pitched, 2.0, tone(0.3, 3000))
    put(pitched, 2.6, tone(0.3, 3700))
    assert len(rally.whistles(pitched.astype(np.float32))) == 2


# ── rules ────────────────────────────────────────────────────────────────────

def signals(seconds: float, calm: list[tuple[float, float]], loud: list[tuple[float, float]] = ()):
    count = int(seconds / rally.BIN_S)
    at = np.arange(count) * rally.BIN_S
    still = np.zeros(count, bool)
    for a, b in calm:
        still |= (at >= a) & (at < b)
    moved = np.where(still, 0.002, 0.08)
    level = np.zeros(count)
    for a, b in loud:
        level[(at >= a) & (at < b)] = 10
    return moved, np.zeros(count), level


def whistle(*times: float) -> list[rally.Whistle]:
    return [rally.Whistle(t, t + 0.5, 3000) for t in times]


def labels_at(found: list[dict], second: float) -> str:
    return next(r["label"] for r in found if parse_fraction(r["in"]) <= Fraction(str(second)) < parse_fraction(r["out"]))


def test_dead_time_needs_calm_and_a_whistle():
    found = rally.classify(60, whistle(5, 18, 32), *signals(60, [(0, 8), (22, 32.5), (48, 60)]))
    assert labels_at(found, 2) == "before-serve"
    assert labels_at(found, 6) == "in-play"      # after the whistle, the serve may come at any moment
    assert labels_at(found, 27) == "before-serve"
    assert labels_at(found, 50) == "dead"
    assert labels_at(found, 12) == "in-play"


def test_calm_without_a_whistle_stays():
    found = rally.classify(60, [], *signals(60, [(10, 30)]))
    assert {r["label"] for r in found} == {"uncertain"}
    _, gone = rally.kept_spans(found, Fraction(60), rally.BEFORE_S, rally.AFTER_S)
    assert gone == []


def test_a_loud_crowd_is_not_calm():
    found = rally.classify(60, whistle(5), *signals(60, [(30, 45)], loud=[(30, 45)]))
    assert "dead" not in {r["label"] for r in found}


def test_a_neighbouring_courts_whistle_cannot_end_a_live_rally():
    found = rally.classify(60, whistle(5, 14, 16), *signals(60, [(0, 8), (30, 45)]))
    for second in (9, 13, 14, 17, 25, 29):
        assert labels_at(found, second) not in rally.REMOVABLE


def test_footage_that_hardly_moves_is_left_alone():
    found = rally.classify(60, whistle(5), np.full(120, 0.001), np.zeros(120), np.zeros(120))
    assert [r["label"] for r in found] == ["uncertain"]


# ── margins ──────────────────────────────────────────────────────────────────

def make_ranges(*parts: tuple[float, float, str]) -> list[dict]:
    return [{"in": str(a), "out": str(b), "label": label} for a, b, label in parts]


def test_margins_do_not_overlap_and_close_rallies_stay_joined():
    close = make_ranges((0, 10, "in-play"), (10, 13.5, "dead"), (13.5, 30, "in-play"))
    kept, gone = rally.kept_spans(close, Fraction(30), Fraction(2), Fraction(3, 2))
    assert kept == [(0, 30)] and gone == []
    far = make_ranges((0, 10, "in-play"), (10, 20, "dead"), (20, 30, "in-play"))
    kept, gone = rally.kept_spans(far, Fraction(30), Fraction(2), Fraction(3, 2))
    assert kept == [(0, Fraction(23, 2)), (18, 30)] and gone == [(Fraction(23, 2), 18)]


def test_uncertain_stays_and_wins_over_a_removable_overlap():
    mixed = make_ranges((0, 40, "dead"), (10, 20, "uncertain"))
    kept, _ = rally.kept_spans(mixed, Fraction(40), Fraction(2), Fraction(3, 2))
    assert any(a <= 8 and b >= 21.5 for a, b in kept)


def test_margins_are_adjustable(job):
    before = sum(b - a for a, b in removed(job))
    run(job, "rally", "set", "--before", "4", "--after", "3")
    assert sum(b - a for a, b in removed(job)) < before


# ── end to end ───────────────────────────────────────────────────────────────

def test_mark_keeps_every_rally_and_removes_dead_time(marked):
    gone = removed(marked)
    assert_rallies_whole(gone)
    assert sum(b - a for a, b in gone) > 12
    assert all(r["evidence"] and 0 < r["confidence"] <= 1 and r["by"] == "signals" for r in ranges(marked))
    assert list((marked / "sheets").glob("rally-m001-*.jpg"))
    spans = sorted((parse_fraction(r["in"]), parse_fraction(r["out"])) for r in ranges(marked))
    assert spans[0][0] == 0 and spans[-1][1] == LENGTH
    assert all(a[1] == b[0] for a, b in zip(spans, spans[1:]))


def test_the_output_says_experimental(job, capsys):
    run(job, "rally", "list")
    assert "experimental" in capsys.readouterr().out


def test_a_correction_survives_a_new_run(marked, job):
    for name in ("m001.mp4",):
        assert (marked.parent / "media" / name).is_file()
    run(job, "rally", "set", "--media", "m001", "--from", "22", "--to", "31", "--label", "uncertain")
    run(job, "rally", "mark")
    mine = [r for r in ranges(job) if r["by"] == "user"]
    assert [(r["in"], r["out"], r["label"]) for r in mine] == [("22/1", "31/1", "uncertain")]
    assert not any(a < 31 and b > 22 for a, b in removed(job))


def test_a_hand_edit_of_the_file_is_the_users(job):
    doc = read_json(job / "rallies.json")
    edited = next(r for r in doc["ranges"] if r["label"] == "before-serve" and parse_fraction(r["in"]) > 15)
    edited["label"] = "uncertain"
    dropped = next(r for r in doc["ranges"] if r["label"] == "dead")
    doc["ranges"].remove(dropped)
    write_json(job / "rallies.json", doc)
    run(job, "rally", "mark")
    after = ranges(job)
    for entry in (edited, dropped):
        kept = next(r for r in after if r["in"] == entry["in"] and r["out"] == entry["out"])
        assert (kept["label"], kept["by"]) == ("uncertain", "user")


def test_a_shrunk_hand_edit_of_the_file_is_the_users(job):
    doc = read_json(job / "rallies.json")
    edited = max((r for r in doc["ranges"] if r["label"] == "dead"),
                 key=lambda r: parse_fraction(r["out"]) - parse_fraction(r["in"]))
    a, b = parse_fraction(edited["in"]), parse_fraction(edited["out"])
    edited["in"] = frac_str(a + 1)
    edited["out"] = frac_str(b - 1)
    write_json(job / "rallies.json", doc)
    run(job, "rally", "mark")
    after = ranges(job)
    kept = next(r for r in after if parse_fraction(r["in"]) == a + 1 and parse_fraction(r["out"]) == b - 1)
    assert (kept["label"], kept["by"]) == ("dead", "user")


def test_a_bad_file_is_named(job):
    doc = read_json(job / "rallies.json")
    doc["ranges"][0]["label"] = "rubbish"
    write_json(job / "rallies.json", doc)
    with pytest.raises(RoughCutError, match="rallies.json"):
        rally.load_rallies(Job(job))
