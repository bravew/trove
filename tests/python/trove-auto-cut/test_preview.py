"""The preview: exact length, right frames, sound under b-roll, speech and joins."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import wave
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from roughcut import decode, fonts, picture, preview, soundtrack, speech
from roughcut.common import Job, RoughCutError, write_json
from roughcut.timeline import validate_media, validate_timeline

RATE = Fraction(30000, 1001)
SIZE = (320, 180)


def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-nostdin", *args], check=True)


def numbered(path: Path, rate: str, seconds: float, *, tone: int | None = 440, delay: float = 0.0) -> None:
    """A clip whose grey level is its frame number: frame n shows 20 + 4 * (n % 50)."""
    args = ["-f", "lavfi", "-i", f"color=black:size={SIZE[0]}x{SIZE[1]}:rate={rate}:duration={seconds}"]
    if tone:
        args += ["-f", "lavfi", "-i", f"sine=frequency={tone}:sample_rate=48000:duration={seconds}"]
    args += ["-vf", "geq=lum='20+4*mod(N,50)':cb=128:cr=128", "-c:v", "libx264", "-qp", "4", "-pix_fmt", "yuv420p",
             "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
    _ffmpeg(*args, *(["-c:a", "aac"] if tone else []), str(path))


def frames_of(path: Path) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "yuv420p", "pipe:1"],
                         capture_output=True, check=True).stdout
    info = decode.probe(path)
    width, height = info["size"]
    return np.frombuffer(raw, np.uint8).reshape(-1, width * height * 3 // 2)[:, : width * height].reshape(-1, height, width)


def number(frame: np.ndarray) -> float:
    return (float(np.median(frame)) - 20) / 4


@pytest.fixture(scope="module")
def footage(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("shots #é")
    numbered(root / "a 2997.mp4", "30000/1001", 6)
    numbered(root / "b 5994.mp4", "60000/1001", 4, tone=880)
    numbered(root / "c 23976.mp4", "24000/1001", 4, tone=None)
    Image.linear_gradient("L").resize((900, 400)).convert("RGB").save(root / "photo é.jpg")
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=12", "-c:a", "aac", str(root / "music.m4a"))
    return root


MEDIA = {
    "schema": 1,
    "files": [
        {"id": "a", "path": "a 2997.mp4", "kind": "video", "duration": "6/1", "rate": "30000/1001", "size": [320, 180], "has_audio": True},
        {"id": "b", "path": "b 5994.mp4", "kind": "video", "duration": "4/1", "rate": "60000/1001", "size": [320, 180], "has_audio": True},
        {"id": "c", "path": "c 23976.mp4", "kind": "video", "duration": "4/1", "rate": "24000/1001", "size": [320, 180], "has_audio": False},
        {"id": "ph", "path": "photo é.jpg", "kind": "photo", "size": [900, 400]},
        {"id": "mu", "path": "music.m4a", "kind": "audio", "duration": "12/1"},
    ],
}


def shot(item_id, media, frame_in, at, frames, rate=RATE, kind="clip", **extra):
    start = Fraction(frame_in) / rate
    return {"id": item_id, "type": kind, "media": media, "in": f"{start.numerator}/{start.denominator}", "at": at, "frames": frames, **extra}


def project(tmp_path: Path, footage: Path, main: list, overlay: list = (), music: list = (), **extra) -> tuple[Job, dict]:
    job = Job(tmp_path / "job é #1")
    job.directory.mkdir()
    write_json(job.job_file, {"schema": 1, "media_root": str(footage)})
    write_json(job.media_file, validate_media(MEDIA))
    tracks = [{"id": "V1", "kind": "video", "role": "main", "items": list(main)}]
    if overlay:
        tracks.append({"id": "V2", "kind": "video", "role": "overlay", "items": list(overlay)})
    if music:
        tracks.append({"id": "A1", "kind": "audio", "role": "music", "items": list(music)})
    timeline = {"schema": 1, "revision": 1, "rate": "30000/1001", "size": list(SIZE), "scenes": [{"id": "sc001", "title": "One"}, {"id": "sc002", "title": "Two"}],
                "tracks": tracks, "rejected": [], "markers": [], **extra}
    write_json(job.timeline_file, validate_timeline(timeline, media=MEDIA))
    return job, timeline


def run(job: Job, scene=None, full=False) -> dict:
    return preview.run_preview_command(SimpleNamespace(job=str(job.directory), scene=scene, full=full))


def tone_level(samples: np.ndarray, frequency: int) -> float:
    spectrum = np.abs(np.fft.rfft(samples[:, 0] * np.hanning(len(samples))))
    freqs = np.fft.rfftfreq(len(samples), 1 / 48000)
    return float(spectrum[np.abs(freqs - frequency) < 15].max() / len(samples))


# ── flattening ───────────────────────────────────────────────────────────────

def segments_of(main, overlay=(), **kwargs):
    tracks = [{"id": "V1", "kind": "video", "role": "main", "items": list(main)}, {"id": "V2", "kind": "video", "role": "overlay", "items": list(overlay)}]
    return picture.flatten({"tracks": tracks}, **kwargs)


def test_broll_splits_the_shot_and_covers_a_cut():
    found = segments_of([shot("s1", "a", 0, 0, 60), shot("s2", "a", 90, 60, 60)], [shot("b1", "c", 0, 40, 40, kind="broll")])
    assert [(s.start, s.frames, s.a) for s in found] == [(0, 40, "s1"), (40, 40, "b1"), (80, 40, "s2")]


def test_dissolve_is_centred_and_covered_by_broll():
    main = [shot("s1", "a", 0, 0, 60), shot("s2", "a", 90, 60, 60, transition={"kind": "dissolve", "frames": 15})]
    found = segments_of(main)
    assert [(s.start, s.end, s.a, s.b) for s in found] == [(0, 53, "s1", None), (53, 68, "s1", "s2"), (68, 120, "s2", None)]
    covered = segments_of(main, [shot("b1", "c", 0, 58, 30, kind="broll")])
    assert [(s.start, s.end, s.a, s.b, s.fade_start) for s in covered][1] == (53, 58, "s1", "s2", 53)
    assert covered[2].a == "b1"


def test_gap_title_card_and_title_over_picture():
    title = {"id": "t1", "type": "title", "text": "Hi", "at": 80, "frames": 20}
    over = {"id": "t2", "type": "title", "text": "Over", "at": 10, "frames": 20}
    found = segments_of([shot("s1", "a", 0, 0, 60), title], [over])
    assert [(s.start, s.frames, s.a, s.texts) for s in found] == [
        (0, 10, "s1", ()), (10, 20, "s1", ("t2",)), (30, 30, "s1", ()), (60, 20, None, ()), (80, 20, "t1", ())]


def test_a_disabled_angle_is_not_shown():
    timeline = {"tracks": [{"id": "V1", "kind": "video", "role": "main", "items": [shot("s1", "a", 0, 0, 30)]},
                           {"id": "V3", "kind": "video", "role": "camera", "enabled": False, "items": [shot("c1", "a", 0, 0, 90)]}]}
    assert [(s.a, s.frames) for s in picture.flatten(timeline)] == [("s1", 30)]


# ── the rendered file ────────────────────────────────────────────────────────

def test_frames_and_length_are_exact_across_rates(tmp_path, footage):
    main = [shot("s1", "a", 10, 0, 31), shot("s2", "b", 40, 31, 17, rate=Fraction(60000, 1001)),
            shot("s3", "c", 24, 48, 25, rate=Fraction(24000, 1001)), shot("s4", "a", 120, 73, 20)]
    job, _ = project(tmp_path, footage, main)
    result = run(job)
    pictures = frames_of(job.directory / "preview.mp4")
    assert len(pictures) == result["frames"] == 93
    seen = [number(frame) for frame in pictures]
    assert seen[0] == pytest.approx(10, abs=0.3) and seen[30] == pytest.approx(40, abs=0.3)
    # 59.94 fps on a 29.97 timeline shows every second frame, from the exact In.
    assert seen[31] == pytest.approx(40, abs=0.6) and seen[32] == pytest.approx(42, abs=0.6)
    assert seen[48] == pytest.approx(24, abs=0.6)
    assert seen[73] == pytest.approx(20, abs=0.6)  # frame 120 wraps to 20
    assert result["joins"] == 3 and result["join_sheets"]


def test_dissolve_blends_and_holds_when_there_is_no_picture(tmp_path, footage):
    main = [shot("s1", "a", 0, 0, 40), shot("s2", "a", 0, 40, 40, transition={"kind": "dissolve", "frames": 10})]
    job, _ = project(tmp_path, footage, main)
    result = run(job)
    seen = [number(frame) for frame in frames_of(job.directory / "preview.mp4")]
    assert len(seen) == 80
    assert seen[34] == pytest.approx(34, abs=0.5) and seen[45] == pytest.approx(5, abs=0.7)
    assert all(earlier > later for earlier, later in zip(seen[35:44], seen[36:45]))
    assert any("stands still" in note and note.startswith("s2") for note in result["notes"])


def test_sound_continues_under_broll_and_broll_is_silent(tmp_path, footage):
    job, _ = project(tmp_path, footage, [shot("s1", "a", 0, 0, 150)],
                     [shot("b1", "b", 0, 45, 60, rate=Fraction(60000, 1001), kind="broll")])
    run(job)
    sound = decode.read_sound(job.directory / "preview.mp4", 1.8, 1.2)
    assert tone_level(sound, 440) > 50 * tone_level(sound, 880)
    picture_during = frames_of(job.directory / "preview.mp4")[46]
    assert number(picture_during) == pytest.approx(2, abs=0.6)


def test_sound_starts_with_its_shot(tmp_path, footage):
    job, _ = project(tmp_path, footage, [shot("s1", "c", 0, 0, 30, rate=Fraction(24000, 1001)), shot("s2", "a", 30, 30, 30)])
    run(job)
    sound = np.abs(decode.read_sound(job.directory / "preview.mp4", 0, 2.0)[:, 0])
    onset = np.flatnonzero(sound > 0.02)[0] / 48000
    # After a silent shot the sound rises quickly from the cut, never before it.
    assert 0 <= onset - 30 * 1001 / 30000 < 0.05


def test_music_is_off_while_the_camera_leads_and_comes_back_after(tmp_path, footage):
    main = [shot("s1", "a", 0, 0, 60, sound="lead"), shot("s2", "c", 0, 60, 90, rate=Fraction(24000, 1001))]
    job, _ = project(tmp_path, footage, main, music=[shot("m1", "mu", 0, 0, 150)])
    result = run(job)
    path = job.directory / "preview.mp4"
    under, alone = tone_level(decode.read_sound(path, 0.4, 1.2), 220), tone_level(decode.read_sound(path, 2.9, 0.6), 220)
    assert alone > 0.003 and under < alone / 100  # the song is still on its way back
    assert result["music_off"] == [{"from": 0.0, "to": 2.0, "why": "s1 leads"}]


def test_second_run_renders_only_what_changed(tmp_path, footage):
    main = [shot("s1", "a", 0, 0, 30), shot("s2", "a", 60, 30, 30), shot("s3", "b", 0, 60, 30, rate=Fraction(60000, 1001))]
    job, timeline = project(tmp_path, footage, main)
    assert run(job)["reused"] == 0
    items = timeline["tracks"][0]["items"]
    items[0]["frames"], items[1]["at"], items[2]["at"] = 20, 20, 50
    write_json(job.timeline_file, timeline)
    again = run(job)
    assert (again["frames"], again["reused"]) == (80, 2)


def test_scene_preview_matches_the_same_frames(tmp_path, footage):
    main = [shot("s1", "a", 0, 0, 30, scene="sc001"), shot("s2", "a", 60, 30, 30, scene="sc002")]
    job, _ = project(tmp_path, footage, main)
    result = run(job, scene="sc002")
    seen = frames_of(job.directory / "preview-sc002.mp4")
    assert result["output"] == "preview-sc002.mp4" and len(seen) == 30
    assert number(seen[0]) == pytest.approx(10, abs=0.3)
    with pytest.raises(RoughCutError, match="sc001, sc002"):
        run(job, scene="sc009")


def test_rotation_fix_and_photo_and_titles_render(tmp_path, footage):
    main = [shot("s1", "a", 0, 0, 20), {"id": "p1", "type": "photo", "media": "ph", "at": 20, "frames": 30, "move": "push-in"},
            {"id": "t1", "type": "title", "text": "渥太华 the 2nd day", "at": 50, "frames": 20}]
    job, _ = project(tmp_path, footage, main, [{"id": "t2", "type": "title", "text": "Over", "at": 0, "frames": 10}])
    document = json.loads(job.media_file.read_text())
    document["files"][0]["rotate_fix"] = 90
    write_json(job.media_file, document)
    run(job)
    pictures = frames_of(job.directory / "preview.mp4")
    assert len(pictures) == 70
    assert pictures[15][90, 2] <= 17 < number(pictures[15][:, 130:190]) + 40  # turned, so there are bars at the sides
    assert pictures[5].max() > 200 and pictures[15].max() < 200  # the title over the first ten frames
    assert np.abs(pictures[21].astype(int) - pictures[48].astype(int)).mean() > 1  # the photo moves
    assert pictures[60].max() > 200


def test_estimates_are_read_only_and_printable(tmp_path, footage, capsys):
    from roughcut import cli

    job, timeline = project(tmp_path, footage, [shot("s1", "a", 0, 0, 90)])
    report = preview.estimate_mp4(job, timeline, MEDIA, "compact", "h264")
    cli._print_human(report)
    assert "compact: h264" in capsys.readouterr().out
    assert not job.exports_dir.exists()


def test_mp4_export_uses_the_timeline_size(tmp_path, footage):
    job, timeline = project(tmp_path, footage, [shot("s1", "a", 0, 0, 90)])
    result = preview.export_mp4(job, timeline, MEDIA, job.revision_dir(1, "mp4"))
    assert result["frames"] == 90 and result["size"] == [320, 180]
    assert (job.directory / result["output"]).is_file()
    assert not list((job.directory / "cache" / "export").glob("*.mp4"))


@pytest.mark.parametrize("peaks", [(1.3, -1.0), (1.3, 0.4, -0.2)])
def test_export_rechecks_aac_peak(tmp_path: Path, footage: Path, monkeypatch: pytest.MonkeyPatch,
                                 peaks: tuple[float, ...]) -> None:
    job, timeline = project(tmp_path, footage, [shot("s1", "a", 0, 0, 90)])
    engine = preview.engine
    ceilings, gains, measured = [], [], []

    def simulate(script: str, args: list[str], what: str) -> dict:
        if script == "loudness.py" and Path(args[0]).name == "loud.mp4":
            measured.append(peaks[len(measured)])
            return {"measured": {"input_i": "-14.0", "input_tp": str(measured[-1])}}
        if script == "audio.py" and "--limit-ceiling" in args:
            assert Path(args[0]).name == "mixed.mp4"
            ceilings.append(float(args[args.index("--limit-ceiling") + 1]))
            gains.append(args[args.index("--gain") + 1])
        return engine(script, args, what)

    monkeypatch.setattr(preview, "engine", simulate)
    result = preview.export_mp4(job, timeline, MEDIA, job.revision_dir(1, "mp4"))
    assert measured == list(peaks)
    assert len(ceilings) == len(peaks) and all(b < a for a, b in zip(ceilings, ceilings[1:]))
    assert len(set(gains)) == 1
    report = json.loads((job.directory / result["loss_report"]).read_text())
    assert report["delivery"] == result["delivery"]
    assert result["delivery"]["true_peak_dbtp"] == peaks[-1]
    warnings = [loss["detail"] for loss in report["lost"] if loss["kind"] == "true_peak"]
    if peaks[-1] > -1:
        assert warnings and warnings[0] in result["notes"]
        assert "-0.20 dBTP" in warnings[0] and "-1 dBTP" in warnings[0]
    else:
        assert not warnings


def test_setting_the_loudness_keeps_the_balance_of_the_mix(tmp_path):
    """Quiet music and a few very loud sounds: every quiet part rises by the same amount."""
    clock = np.arange(24 * 48000) / 48000
    music = 0.05 * np.sin(2 * np.pi * 220 * clock) * np.where(clock < 12, 1.0, 0.7)
    shout = np.where((clock % 6 > 4) & (clock % 6 < 4.04), 0.9 * np.sin(2 * np.pi * 1000 * clock), 0)
    decode.write_wav(tmp_path / "mix.wav", np.column_stack([music + shout] * 2).astype(np.float32))
    _ffmpeg("-f", "lavfi", "-i", "color=c=gray:s=64x36:r=25:d=24", "-i", str(tmp_path / "mix.wav"), "-c:v", "libx264", "-c:a", "aac", "-b:a", "256k", "-shortest", str(tmp_path / "mix.mp4"))
    made: list[Path] = []
    finished, heard = preview.set_loudness(tmp_path / "mix.mp4", tmp_path, made)

    def rise(at: float) -> float:
        before, after = (tone_level(decode.read_sound(path, at, 1), 220) for path in (tmp_path / "mix.mp4", finished))
        return 20 * np.log10(after / before)

    rises = [rise(at) for at in (1, 2.5, 8, 13, 14.5, 20)]
    assert min(rises) > 3
    assert max(rises) - min(rises) < 0.3
    peak = np.abs(decode.read_sound(finished, 0, 24)).max()
    assert peak < 10 ** (-0.8 / 20)
    assert finished in made and float(heard["input_i"]) < 0


def test_silence_has_no_loudness_to_set(tmp_path):
    decode.write_wav(tmp_path / "none.wav", np.zeros((96000, 2), np.float32))
    assert preview.set_loudness(tmp_path / "none.wav", tmp_path, []) == (tmp_path / "none.wav", None)


def test_missing_media_is_named(tmp_path, footage):
    job, timeline = project(tmp_path, footage, [shot("s1", "a", 0, 0, 30)])
    write_json(job.job_file, {"schema": 1, "media_root": str(tmp_path)})
    with pytest.raises(RoughCutError, match="a 2997.mp4"):
        run(job)


# ── findings ─────────────────────────────────────────────────────────────────

def test_jump_cut_flash_and_flag_are_reported(tmp_path, footage):
    main = [shot("s1", "a", 0, 0, 30), shot("s2", "a", 31, 30, 4), shot("s3", "b", 0, 34, 30, rate=Fraction(60000, 1001))]
    job, _ = project(tmp_path, footage, main)
    write_json(job.signals_dir / "b.json", {"flags": [{"flag": "lens_covered", "in": "0/1", "out": "1/2"}]})
    kinds = {finding["kind"] for finding in run(job)["findings"]}
    assert {"jump", "flash", "flagged"} <= kinds


def syllables(seconds: float, rate: int = 16000) -> np.ndarray:
    """A buzz with a moving pitch and four syllables a second, like a voice."""
    t = np.arange(int(seconds * rate)) / rate
    phase = 2 * np.pi * np.cumsum(130 + 25 * np.sin(2 * np.pi * 0.7 * t)) / rate
    buzz = sum(np.sin(phase * n) / n for n in range(1, 12))
    return (0.12 * buzz * np.clip(np.sin(2 * np.pi * 4 * t), 0.02, 1)).astype(np.float32)


def test_speech_is_found_and_hum_noise_and_silence_are_not():
    rng = np.random.default_rng(1)
    noise = rng.normal(0, 0.003, 16000 * 8).astype(np.float32)
    voice = noise.copy()
    voice[32000:64000] += syllables(2)
    found = speech.speech_ranges(voice)
    assert len(found) == 1
    assert found[0][0] == pytest.approx(2, abs=0.2) and found[0][1] == pytest.approx(4, abs=0.2)
    t = np.arange(len(noise)) / 16000
    assert speech.speech_ranges(noise + 0.2 * np.sin(2 * np.pi * 180 * t).astype(np.float32)) == []
    assert speech.speech_ranges(noise * 20) == [] and speech.speech_ranges(np.zeros(16000, np.float32)) == []


def test_the_voice_detector_hears_a_voice_and_not_music(tmp_path):
    t = np.arange(16000 * 4) / 16000
    chord = sum(np.sin(2 * np.pi * f * t) for f in (220, 277, 330)) * (0.1 + 0.05 * np.sin(2 * np.pi * 3 * t))
    found = speech.detected_ranges(chord.astype(np.float32))
    if found is None:
        pytest.skip("this system has no voice detector package")
    # The model's scores for a wavering chord sit near its threshold, and builds differ,
    # so a short blip is allowed. It must not call the whole chord speech.
    assert sum(end - start for start, end in found) < 1.0
    assert speech.detected_ranges(np.zeros(100, np.float32)) == []
    if not shutil.which("say"):
        pytest.skip("no built-in voice to test with")
    subprocess.run(["say", "-o", str(tmp_path / "v.aiff"), "We arrived at the lake just before the sun went down"], check=True)
    voice = decode.read_sound(tmp_path / "v.aiff", 0, 3, 16000, 1)[:, 0]
    ranges, method = speech.find_speech(np.concatenate([np.zeros(32000, np.float32), voice[:32000], np.zeros(32000, np.float32)]))
    assert method == "voice detector"
    assert ranges[0][0] == pytest.approx(2, abs=0.4) and ranges[-1][1] == pytest.approx(4, abs=0.4)


def test_a_voice_late_in_a_noisy_recording_is_still_heard(tmp_path):
    """Minutes of noise make the detector's memory deaf to a quiet voice, so it starts afresh now and then."""
    pytest.importorskip("pysilero_vad")
    if not shutil.which("say"):
        pytest.skip("needs a voice to listen to")
    subprocess.run(["say", "-o", str(tmp_path / "v.aiff"), "Come here and take a picture with me before the train leaves"], check=True)
    voice = decode.read_sound(tmp_path / "v.aiff", 0, 3, speech.RATE, 1)[:, 0]
    spectrum = np.fft.rfft(np.random.default_rng(3).standard_normal(150 * speech.RATE))
    noise = np.fft.irfft(spectrum / np.sqrt(np.arange(len(spectrum)) + 50)).astype(np.float32)
    noise *= 0.03 / noise.std()
    assert speech.detected_ranges(noise) == []
    at = 130 * speech.RATE
    noise[at:at + len(voice)] += voice * (0.03 / voice.std())  # as loud as the noise
    found = speech.detected_ranges(noise)
    heard = sum(min(b, 133) - max(a, 130) for a, b in found if b > 130 and a < 133)
    assert heard > 1.5 and all(a > 129 and b < 134 for a, b in found)


def test_the_detector_forgets_old_noise_on_a_fixed_grid(monkeypatch):
    import types

    class Tires:
        """Hears a loud chunk only in its first 15 seconds of listening."""

        heard = 0

        def chunk_samples(self):
            return 512

        def reset(self):
            self.heard = 0

        def process_chunk(self, data):
            self.heard += 1
            return float(self.heard * 512 < 15 * speech.RATE and np.abs(np.frombuffer(data, np.int16)).max() > 9000)

    monkeypatch.setitem(sys.modules, "pysilero_vad", types.SimpleNamespace(SileroVoiceActivityDetector=Tires))
    sound = np.zeros(60 * speech.RATE, np.float32)
    sound[39 * speech.RATE:43 * speech.RATE] = 0.5  # crosses a grid line
    found = speech.detected_ranges(sound)
    assert len(found) == 1 and found[0] == (pytest.approx(39, abs=0.05), pytest.approx(43, abs=0.05))
    assert speech.detected_ranges(sound[:50 * speech.RATE]) == found


def test_the_voice_scan_starts_at_the_start_of_the_file_and_keeps_what_reaches_the_window(tmp_path, monkeypatch):
    job = Job(tmp_path / "trip-roughcut")
    job.audio_dir.mkdir(parents=True)
    with wave.open(str(job.audio_dir / "m001.wav"), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(np.zeros(16000 * 10, "<i2").tobytes())
    heard = []

    def fake(part):
        heard.append(len(part))
        return [(0.5, 1.0), (4.0, 6.0), (8.0, 9.0), (9.5, 10.0)], "voice detector"

    monkeypatch.setattr(speech, "find_speech", fake)
    ranges, method = speech.ranges_near(job, {"id": "m001"}, tmp_path / "m001.mp4", 5.0, 8.5)
    assert heard == [int(8.5 * 16000)] and method == "voice detector"
    assert ranges == [(4.0, 6.0), (8.0, 9.0)]


def test_the_loudness_note_says_what_the_file_measures():
    assert preview.loudness_note({"input_i": "-14.0"}) == "loudness measured at -14.0 LUFS (target -14 LUFS)"
    missed = preview.loudness_note({"input_i": "-15.26", "note": "the peak ceiling held the gain back"})
    assert missed == "loudness measured at -15.3 LUFS, -14 LUFS asked: the peak ceiling held the gain back"
    assert preview.loudness_note(None) == "the sound is too quiet to normalise; loudness was left as recorded"


def test_the_simple_method_takes_over_without_the_package(monkeypatch):
    monkeypatch.setattr(speech, "detected_ranges", lambda samples: None)
    assert speech.find_speech(syllables(2))[1] == "simple method"


def test_cut_inside_speech_names_the_pauses(tmp_path, footage):
    job, _ = project(tmp_path, footage, [shot("s1", "a", 30, 0, 60)])
    folder = job.directory / "transcripts"
    folder.mkdir()
    (folder / "a.srt").write_text("1\n00:00:02,200 --> 00:00:03,900\nWe are here\n")
    spoken = [f for f in run(job)["findings"] if f["kind"] == "speech"]
    assert [(f["item"], f["edge"], f["pauses"], f["from"]) for f in spoken] == [("s1", "Out", [2.1, 4.0], "transcript")]


def test_transcript_formats(tmp_path):
    job = Job(tmp_path)
    folder = tmp_path / "transcripts"
    folder.mkdir()
    (folder / "x.vtt").write_text("WEBVTT\n\n01:02.500 --> 01:04.000\nHello\n")
    (folder / "y.json").write_text('{"segments": [{"start": 1, "end": 2.5, "text": "hi"}]}')
    (folder / "z.json").write_text('{"segments": [{"begin": 1}]}')
    assert speech.transcript(job, "x") == [(62.5, 64.0)] and speech.transcript(job, "y") == [(1.0, 2.5)]
    assert speech.transcript(job, "none") is None
    with pytest.raises(RoughCutError, match="z.json"):
        speech.transcript(job, "z")


def test_unbroken_shots_keep_their_sound_whole(tmp_path, footage):
    job, timeline = project(tmp_path, footage, [shot("s1", "a", 0, 0, 30), shot("s2", "a", 30, 30, 30)])
    canvas = preview.make_canvas(job, timeline, MEDIA, SIZE, ("-c:v", "libx264"), originals=True)
    main, music = soundtrack.build(canvas, timeline, 0, 60)
    assert music is None and len(main) == round(60 * 1001 / 30000 * 48000)
    middle = round(30 * 1001 / 30000 * 48000)
    assert np.abs(main[middle - 120:middle + 120]).max() == pytest.approx(np.abs(main[20000:21000]).max(), rel=0.05)


def test_moves_stay_inside_the_board():
    for move in ("push-in", "push-out", "pan-left", "pan-right", "pan-up", "pan-down"):
        for progress in (0, 0.3, 1):
            left, top, right, bottom = picture.move_box(move, progress, (358, 202))
            assert -1e-6 <= left < right <= 358 + 1e-6 and -1e-6 <= top < bottom <= 202 + 1e-6


@pytest.mark.skipif(not fonts.candidates(), reason="no system font found")
def test_chinese_title_draws_real_glyphs():
    if not fonts.can_draw("渥太华"):
        pytest.skip("this system has no Chinese font")
    assert fonts.font_for("渥", 40).getmask("渥").getbbox() != fonts.font_for("渥", 40).getmask("\U0010fffe").getbbox()
