"""Who is heard when: the music stops for the camera's good sound and comes back slowly."""
from __future__ import annotations

from fractions import Fraction
from types import SimpleNamespace

import numpy as np
import pytest
from test_finishing import change, lines
from test_preview import MEDIA, RATE, SIZE, footage, project, shot, tone_level  # noqa: F401

from roughcut import layout, mixplan, preview, soundtrack, speech, storyboard
from roughcut.common import RoughCutError, read_json
from roughcut.export_otio import loss_report
from roughcut.timeline import validate_timeline

HZ = 100


def seconds(frames: float) -> float:
    return float(frames / RATE)


def canvas_of(job, timeline):
    return preview.make_canvas(job, timeline, MEDIA, SIZE, ("-c:v", "libx264"), originals=True)


def song(frames: int) -> list:
    return [shot("mu1", "mu", 0, 0, frames)]


def plan(job, timeline, frames: int):
    camera, music, spans = mixplan.gains(canvas_of(job, timeline), timeline, 0, round(seconds(frames) * HZ), HZ)
    return camera, music, spans


def test_a_change_over_is_slow_and_has_no_corner():
    rise, fall = mixplan.MUSIC_OUT_S, mixplan.MUSIC_IN_S
    curve = mixplan.ramp([(5.0, 8.0, "x")], 14 * HZ, 0.0, HZ, rise, fall)
    assert curve[: round((5 - rise) * HZ)].max() == 0 and curve[round((8 + fall) * HZ) + 1:].max() == 0
    assert curve[5 * HZ:8 * HZ].min() == pytest.approx(1)
    assert np.abs(np.diff(curve)).max() < 1.6 / (min(rise, fall) * HZ)
    # A piece of the film has the same curve as the whole.
    assert np.allclose(mixplan.ramp([(5.0, 8.0, "x")], 4 * HZ, 4.0, HZ, rise, fall), curve[4 * HZ:8 * HZ], atol=1e-5)


def test_loud_noise_never_moves_the_music(tmp_path, footage):
    """The old gate lowered the song whenever the street was loud, so the song pumped."""
    main = [shot("s1", "a", 0, 0, 90, gain=12), shot("s2", "b", 0, 90, 60, rate=Fraction(60000, 1001), sound="under")]
    job, timeline = project(tmp_path, footage, main, music=song(150))
    lines(job, ("c", "0", "1", "said in another file"))
    camera, music, spans = plan(job, timeline, 150)
    assert spans == [] and music.min() == 1
    assert 20 * np.log10(camera.max()) == pytest.approx(mixplan.UNDER_DB)  # nor does it swell where the song ends with the film


def test_a_line_stops_the_music_before_it_starts(tmp_path, footage):
    main = [shot("s1", "c", 0, 0, 90, rate=Fraction(24000, 1001)), shot("s2", "a", 0, 90, 170), shot("s3", "c", 0, 260, 90, rate=Fraction(24000, 1001))]
    job, timeline = project(tmp_path, footage, main, music=song(350))
    lines(job, ("a", "3.6", "4.0", "Look"))
    camera, music, spans = plan(job, timeline, 350)
    ((start, end, why),) = spans
    at = seconds(90)
    # Far from the first cut the words keep their own start; near the second one the shot leads to its end.
    assert start == pytest.approx(at + 3.6 - mixplan.PAD_S) and end == pytest.approx(seconds(260)) and why == "s2 subtitle"
    assert music[round((at + 3.6) * HZ):round((at + 4.0) * HZ)].max() == 0
    assert camera[round((at + 3.6) * HZ)] == pytest.approx(1)
    assert music[round((start - mixplan.MUSIC_OUT_S) * HZ) - 1] == 1 and music[round((end + mixplan.MUSIC_IN_S) * HZ) + 2] == 1
    # At both edges the two overlap a little: no hole of silence, and never two full sounds.
    assert 0 < music[round(start * HZ)] < 0.3 and 0.2 < music[round(end * HZ)] < 0.5


def test_no_music_leaks_in_where_the_film_starts_or_ends_with_the_camera(tmp_path, footage):
    job, timeline = project(tmp_path, footage, [shot("s1", "a", 0, 0, 90, sound="lead")], music=song(90))
    assert plan(job, timeline, 90)[1].max() == 0
    # A very short stretch still has one moment without music.
    curve = 1 - mixplan.ramp(mixplan._silent([(5.0, 5.4, "x")], 20.0), 10 * HZ, 0.0, HZ, mixplan.MUSIC_OUT_S, mixplan.MUSIC_IN_S)
    assert curve.min() < 0.01


def test_music_does_not_pop_up_between_two_leading_shots(tmp_path, footage):
    def spans(**middle):
        main = [shot("s1", "a", 0, 0, 60, sound="lead"), shot("s2", "a", 90, 60, 60, **middle), shot("s3", "a", 0, 120, 60, sound="lead"),
                shot("s4", "a", 0, 180, 175, sound="under")]
        where = tmp_path / ("-".join(middle) or "plain")
        where.mkdir()
        job, timeline = project(where, footage, main, music=song(355))
        lines(job, ("c", "0", "1", "x"))
        return [(round(a * float(RATE)), round(b * float(RATE))) for a, b, _ in plan(job, timeline, 355)[2]]

    assert spans() == [(0, 180)]
    # Without sound of its own, the middle shot would be a hole of silence, so the music plays there.
    assert spans(mute=True) == spans(sound="under") == [(0, 60), (120, 180)]


def test_speech_leads_without_subtitles_but_a_short_noise_does_not(tmp_path, footage, monkeypatch):
    job, timeline = project(tmp_path, footage, [shot("s1", "a", 0, 0, 170)], music=song(170))
    said = [(1.0, 1.3)]
    monkeypatch.setattr(speech, "ranges_near", lambda *a: (said, "voice"))
    assert plan(job, timeline, 170)[2] == []
    said[:] = [(1.0, 2.5)]
    assert plan(job, timeline, 170)[2] and "s1 voice" in plan(job, timeline, 170)[2][0][2]
    timeline["tracks"][0]["items"][0]["sound"] = "under"
    assert plan(job, timeline, 170)[2] == []


def test_without_a_song_the_camera_is_untouched(tmp_path, footage):
    job, timeline = project(tmp_path, footage, [shot("s1", "a", 0, 0, 60)])
    assert mixplan.gains(canvas_of(job, timeline), timeline, 0, 200, HZ) is None
    assert mixplan.report(canvas_of(job, timeline), timeline, 0, 60) == []
    # After a song ends, the camera comes up to full.
    where = tmp_path / "later"
    where.mkdir()
    job, timeline = project(where, footage, [shot("s1", "a", 0, 0, 170, sound="under")], music=song(60))
    camera, _, _ = plan(job, timeline, 170)
    assert 20 * np.log10(camera[HZ // 2]) == pytest.approx(mixplan.UNDER_DB) and camera[3 * HZ] == pytest.approx(1)


def test_a_cut_between_two_sounds_has_no_hole(tmp_path, footage):
    job, timeline = project(tmp_path, footage, [shot("s1", "a", 0, 0, 60), shot("s2", "b", 60, 60, 60, rate=Fraction(60000, 1001))])
    sound, _ = soundtrack.build(canvas_of(job, timeline), timeline, 0, 120)
    cut, usual = round(seconds(60) * 48000), float(np.sqrt(np.mean(sound[24000:48000] ** 2)))
    around = [float(np.sqrt(np.mean(sound[cut + at:cut + at + 960] ** 2))) for at in range(-9600, 9600, 960)]
    assert min(around) > 0.6 * usual and max(around) < 1.5 * usual
    # Both are heard in the cross-over, and only one outside it.
    assert tone_level(sound[cut - 4800:cut], 880) > 0.05 * tone_level(sound[cut:cut + 4800], 880)
    assert tone_level(sound[cut - 24000:cut - 9600], 880) < 0.01 * tone_level(sound[cut + 9600:cut + 24000], 880)


def test_a_muted_neighbour_hears_nothing(tmp_path, footage):
    main = [shot("s1", "b", 0, 0, 30, rate=Fraction(60000, 1001)), shot("s2", "a", 30, 30, 30, mute=True), shot("s3", "a", 90, 60, 30)]
    job, timeline = project(tmp_path, footage, main)
    sound, _ = soundtrack.build(canvas_of(job, timeline), timeline, 0, 90)
    first, last = round(seconds(30) * 48000), round(seconds(60) * 48000)
    assert np.abs(sound[first + 2:last - 2]).max() < 1e-4 and np.abs(sound[last + 9600:last + 14400]).max() > 0.05


def test_the_shot_command_and_the_draft_choose_who_leads(tmp_path, footage):
    job, timeline = project(tmp_path, footage, [shot("s1", "a", 0, 0, 30, scene="sc001"), shot("s2", "a", 30, 30, 30, scene="sc001")])
    storyboard.commit(job, timeline, MEDIA, None, bump=False)
    assert change(job, "s1", sound="lead")["changes"] == ["s1: sound leads"]
    change(job, "s2", sound="under", gain="-3")
    assert "Sound: s1 leads, s2 under the music -3 dB" in job.storyboard_file.read_text("utf-8")
    change(job, "s1", "s2", sound="off")
    items = read_json(job.timeline_file)["tracks"][0]["items"]
    assert all(item["mute"] is True and "sound" not in item for item in items)
    change(job, "s1", "s2", sound="on", gain="0")
    assert not any({"mute", "sound", "gain"} & set(item) for item in read_json(job.timeline_file)["tracks"][0]["items"])

    spec = {"media": "a", "in": "0", "length": "1", "sound": "lead"}
    assert layout.make_item(spec, MEDIA, timeline, set())["sound"] == "lead"
    with pytest.raises(ValueError):
        layout.make_item({**spec, "sound": "loud"}, MEDIA, timeline, set())
    timeline["tracks"][0]["items"][0]["sound"] = "loud"
    with pytest.raises((RoughCutError, ValueError)):
        validate_timeline(timeline, media=MEDIA)


def test_an_editor_is_told_where_to_fade_the_song(tmp_path, footage):
    _, timeline = project(tmp_path, footage, [shot("s1", "a", 0, 0, 60)], music=song(60))
    lost = {row["kind"]: row["detail"] for row in loss_report(timeline, "premiere", None, [{"from": 1.0, "to": 2.5, "why": "s1 leads"}])["lost"]}
    assert "1.0-2.5 s" in lost["music_fades"]
    assert "music_fades" not in {row["kind"] for row in loss_report(timeline, "premiere")["lost"]}


def test_a_sentence_over_silence_is_not_speech(tmp_path):
    """Engines write words over silent sound; those must not stop the music."""
    import subprocess

    from roughcut import speech
    from roughcut.common import Job

    source = tmp_path / "clip.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=200:sample_rate=16000:duration=2",
                    "-af", "adelay=3000,apad=pad_dur=1", str(source)], check=True)
    job = Job(tmp_path / "job")
    (job.directory / "transcripts").mkdir(parents=True)
    (job.directory / "transcripts" / "m1.json").write_text(
        '[{"start": 0.5, "end": 2.0, "text": "Thank you."}, {"start": 3.2, "end": 4.5, "text": "look"}]', encoding="utf-8")
    found, method = speech.ranges_near(job, {"id": "m1", "has_audio": True}, source, 0.0, 6.0)
    assert method == "transcript" and found == [(3.2, 4.5)]
