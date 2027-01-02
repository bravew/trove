"""Titles become editable OpenFilm pages; music ducks under speech on its own audio track.

The rendering tests need an OpenFilm checkout (``OPENFILM_CHECKOUT``), Node and the
``openfilm`` command (``OPENFILM_CLI``, or on PATH).  Without them they are skipped.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import signal
import subprocess
import tempfile
from collections.abc import Iterator
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from roughcut import mixplan, subtitles
from roughcut.common import Job, parse_rate, write_json
from roughcut.preview import MUSIC_DB, MUSIC_FADE_S
from roughcut.timeline import (
    load_media,
    load_timeline,
    media_index,
    validate_media,
    validate_timeline,
)
from trove_openfilm import audio as audio_module
from trove_openfilm.audio import MAX_POINTS, build_audio, camera_volume, duck_camera
from trove_openfilm.titles import build_titles

RATE = Fraction(30000, 1001)
SIZE = (640, 360)
FILM_FRAMES = 480
CHECKOUT = os.environ.get("OPENFILM_CHECKOUT")
OPENFILM = os.environ.get("OPENFILM_CLI") or shutil.which("openfilm")
# Real faces for the render test: one with Chinese characters, one Latin only.
CJK_FACE = Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf")
LATIN_FACE = Path("/System/Library/Fonts/Supplemental/Arial.ttf")


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


@pytest.fixture(scope="module")
def footage(tmp_path_factory: pytest.TempPathFactory) -> Path:
    where = tmp_path_factory.mktemp("footage")
    ffmpeg("-f", "lavfi", "-i", "color=c=0x2a6fb0:s=640x360:r=30000/1001:d=12", "-f", "lavfi", "-i", "sine=f=220:d=12",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(where / "cam.mp4"))
    ffmpeg("-f", "lavfi", "-i", "sine=f=660:d=24", "-ac", "2", str(where / "song.wav"))
    return where


def title(item_id: str, at: int, frames: int, text: str, style: str, **extra: object) -> dict:
    return {"id": item_id, "type": "title", "at": at, "frames": frames, "text": text, "style": style, **extra}


def shot(item_id: str, media: str, at: int, frames: int, **extra: object) -> dict:
    return {"id": item_id, "type": "clip", "media": media, "in": "0/1", "at": at, "frames": frames, **extra}


def project(root: Path, footage: Path, *, features: dict | None = None, said: bool = True) -> SimpleNamespace:
    """A job as storyboard build leaves it, and the context CP1 builds for it."""
    root = root.resolve()
    shutil.copytree(footage, root / "footage")
    job = Job(root / "job")
    job.directory.mkdir()
    write_json(job.job_file, {"schema": 1, "media_root": str(root / "footage")})
    media = {"schema": 1, "files": [
        {"id": "cam", "path": "cam.mp4", "kind": "video", "duration": "12/1", "rate": "30000/1001", "size": [640, 360], "has_audio": True},
        {"id": "mu", "path": "song.wav", "kind": "audio", "duration": "24/1"},
    ]}
    write_json(job.media_file, validate_media(media))
    timeline = {
        "schema": 1, "revision": 1, "rate": "30000/1001", "size": list(SIZE), "scenes": [], "rejected": [], "markers": [],
        "features": features or {},
        "tracks": [
            {"id": "V1", "kind": "video", "role": "main", "items": [
                title("card1", 0, 60, "Day one // 第一天", "chapter"),
                shot("c1", "cam", 60, 330), shot("c2", "cam", 390, 90)]},
            {"id": "V2", "kind": "video", "role": "overlay", "items": [
                title("t1", 90, 90, "周末 // Weekend", "ribbon"), title("t2", 210, 90, "Harbour walk", "plain")]},
            {"id": "A1", "kind": "audio", "role": "music", "items": [shot("mu1", "mu", 0, FILM_FRAMES, gain=-2)]},
        ],
    }
    write_json(job.timeline_file, validate_timeline(timeline, media=media))
    if said:
        write_json(job.directory / subtitles.FILE, {"schema": 1, "lines": [{"media": "cam", "in": "5", "out": "6", "text": "Look"}]})
    media_doc = load_media(job.media_file)
    timeline = load_timeline(job.timeline_file, media_doc)
    assets = root / "assets" / "trove-autocut"
    return SimpleNamespace(
        job=job, timeline=timeline, media_doc=media_doc, media_index=media_index(media_doc), rate=parse_rate(timeline["rate"]),
        size=SIZE, project_root=root, notes=[], keyframe_dict={}, asset_dir=assets, assets_written=[],
        rel_to_film=lambda path: Path(path).resolve().relative_to(root).as_posix(),
    )


def titles_of(ctx: SimpleNamespace) -> list[dict]:
    return [item for track in ctx.timeline["tracks"] for item in track["items"] if item["type"] == "title"]


def scene_in(ctx: SimpleNamespace, clip: dict) -> dict:
    page = (ctx.project_root / clip["src"]).read_text(encoding="utf-8")
    return json.loads(re.search(r"window\.SCENE = (\{.*\});\n", page).group(1))


def test_titles_are_pages_with_editable_words(tmp_path: Path, footage: Path) -> None:
    ctx = project(tmp_path, footage)
    clips = {clip["id"]: clip for clip in build_titles(titles_of(ctx), ctx)}
    assert list(clips) == ["card1", "t1", "t2"] and ctx.notes == []
    card = clips["card1"]
    assert card["box"] == {"x": 0, "y": 0, "w": 640, "h": 360} and card["attrs"] == {"data-trove": "card1"}
    assert card["at"] == 0 and card["time"] == [0, float(60 / RATE)]
    assert card["overrides"] == [{"at": ".line.main", "text": "Day one"}, {"at": ".line.more", "text": "第一天"}]
    assert clips["t2"]["overrides"] == [{"at": ".line.main", "text": "Harbour walk"}]
    # A title on the main track has its own ground, one over the picture does not.
    assert scene_in(ctx, card)["card"] is True and scene_in(ctx, clips["t1"])["card"] is False
    page = (ctx.project_root / card["src"]).read_text(encoding="utf-8")
    assert "window.film" in page and "font-src 'self' data:" in page
    assert "requestAnimationFrame" not in page and "setTimeout" not in page and "setInterval" not in page
    assert set(clip["src"] for clip in clips.values()) <= set(ctx.assets_written)
    # The same words make the same page.
    again = build_titles(titles_of(ctx), ctx)
    assert [clip["src"] for clip in again] == [clip["src"] for clip in clips.values()]


def test_title_fonts_are_copied_beside_the_pages(tmp_path: Path, footage: Path) -> None:
    ctx = project(tmp_path, footage, features={"title_font": {"cjk": "han.ttf", "latin": "abc.otf"}})
    (ctx.job.directory / "han.ttf").write_bytes(b"not really a font, han")
    (ctx.job.directory / "abc.otf").write_bytes(b"not really a font, abc")
    clip = build_titles(titles_of(ctx), ctx)[0]
    page = (ctx.project_root / clip["src"]).read_text(encoding="utf-8")
    urls = dict(re.findall(r'font-family: (Title\w+); src: url\("([^"]+)"\)', page))
    assert set(urls) == {"TitleCjk", "TitleLatin"} and ctx.notes == []
    for url in urls.values():
        assert url.startswith("../fonts/") and (ctx.project_root / clip["src"]).parent.joinpath(url).is_file()
    assert len([path for path in ctx.assets_written if "/fonts/" in path]) == 2


def test_one_bad_title_does_not_stop_the_rest(tmp_path: Path, footage: Path) -> None:
    ctx = project(tmp_path, footage)
    bad = [title("empty", 0, 30, "  ", "plain"), title("never", 0, 0, "Words", "plain"), title("odd", 0, 30, "Words", "no-such-style")]
    clips = build_titles([*bad, title("good", 90, 30, "Words", "plain")], ctx)
    assert [clip["id"] for clip in clips] == ["good"]
    assert len(ctx.notes) == 3 and all(any(f"Title {item['id']}:" in note for note in ctx.notes) for item in bad)


def test_camera_volume_is_linear_gain_or_silence() -> None:
    ctx = SimpleNamespace()
    assert camera_volume({}, ctx) == 1.0
    assert camera_volume({"gain": -6}, ctx) == pytest.approx(10 ** (-6 / 20))
    assert camera_volume({"gain": 12, "mute": True}, ctx) == 0.0
    with pytest.raises(ValueError):
        camera_volume({"gain": float("nan")}, ctx)


def points_of(clip: dict) -> tuple[np.ndarray, np.ndarray]:
    (own,) = clip["overrides"]
    points = np.asarray(own["volume"])
    return points[:, 0], points[:, 1]


def test_percent_escaped_audio_gets_a_url_safe_copy(tmp_path: Path, footage: Path) -> None:
    ctx = project(tmp_path, footage)
    entry = ctx.media_index['mu']
    entry['path'] = 'song%23one.wav'
    source = (ctx.project_root / 'footage' / 'song.wav').rename(ctx.project_root / 'footage' / entry['path'])
    clip, = build_audio(ctx.timeline['tracks'], ctx)['music']
    assert '%' not in clip['src']
    assert (ctx.project_root / clip['src']).read_bytes() == source.read_bytes()


def test_music_follows_the_mix_plan(tmp_path: Path, footage: Path) -> None:
    ctx = project(tmp_path, footage)
    audio = build_audio(ctx.timeline["tracks"], ctx)
    (clip,) = audio["music"]
    assert audio["sfx"] == []
    assert clip["attrs"] == {"data-sound-role": "music", "data-trove": "mu1"}
    assert clip["at"] == 0 and clip["time"] == [0, round(float(FILM_FRAMES / RATE), 3)]
    # The item gain and Trove's level for music beside camera sound; the points are relative to it.
    assert clip["volume"] == round(10 ** ((-2 + MUSIC_DB) / 20), 4)
    assert clip["overrides"][0]["fade"] == [0.0, MUSIC_FADE_S]
    seconds, levels = points_of(clip)
    assert 2 < len(seconds) <= MAX_POINTS and np.all(np.diff(seconds) > 0)
    assert seconds[0] == clip["time"][0] and seconds[-1] == clip["time"][1]
    assert np.all(levels == levels.round(4)) and levels.max() == 1 and levels.min() == 0

    canvas = SimpleNamespace(job=ctx.job, job_doc=ctx.job.load(), media=ctx.media_index, rate=ctx.rate)
    _, wanted, leads = mixplan.gains(canvas, ctx.timeline, 0, int(float(FILM_FRAMES / RATE) * 10), 10)
    assert leads, "the written line makes the camera lead"
    at = np.arange(len(wanted)) / 10
    floor = lambda gain: 20 * np.log10(np.maximum(gain, .001))
    straight = np.interp(at, seconds, levels)
    cubic = np.interp(at, seconds, np.cbrt(levels)) ** 3  # how OpenFilm draws between two points
    for drawn in (straight, cubic):
        assert np.abs(floor(drawn) - floor(wanted)).max() < .5
    # The line at 5 s of the file is heard at c1's place: the music is off there and full well before it.
    line = float(60 / RATE) + 5.5
    assert np.interp(line, seconds, levels) == 0 and np.interp(1.0, seconds, levels) == 1


def test_music_without_speech_has_no_volume_points(tmp_path: Path, footage: Path) -> None:
    ctx = project(tmp_path, footage, said=False)
    for item in ctx.timeline["tracks"][0]["items"]:
        item["sound"] = "under"
    (clip,) = build_audio(ctx.timeline["tracks"], ctx)["music"]
    assert "volume" not in clip["overrides"][0]


def camera_clips(ctx: SimpleNamespace) -> list[dict]:
    return [{"id": item["id"], "src": "footage/cam.mp4", "at": round(float(item["at"] / ctx.rate), 3), "volume": .5,
             "time": [0, round(float(item["frames"] / ctx.rate), 3)], "attrs": {"data-trove": item["id"]}}
            for item in ctx.timeline["tracks"][0]["items"] if item["type"] == "clip"]


def test_camera_sound_is_lowered_where_the_music_leads(tmp_path: Path, footage: Path) -> None:
    ctx = project(tmp_path, footage)
    build_audio(ctx.timeline["tracks"], ctx)
    clips = camera_clips(ctx)
    still = {"id": "p1", "src": "a.jpg", "at": 0, "time": [0, 2], "attrs": {"data-trove": "p1"}}
    silent = {**clips[0], "volume": 0}
    duck_camera([*clips, still, silent], ctx)
    assert "overrides" not in still and "overrides" not in silent

    canvas = SimpleNamespace(job=ctx.job, job_doc=ctx.job.load(), media=ctx.media_index, rate=ctx.rate)
    wanted, _, _ = mixplan.gains(canvas, ctx.timeline, 0, int(float(FILM_FRAMES / RATE) * 100), 100)
    for clip in clips:
        assert clip["volume"] == .5, "the points are relative to the clip's own level"
        seconds, levels = points_of(clip)
        assert [seconds[0], seconds[-1]] == clip["time"] and len(seconds) < 40
        at = np.arange(math.ceil(clip["at"] * 100), int((clip["at"] + clip["time"][1]) * 100))
        drawn = np.interp(at / 100 - clip["at"], seconds, np.cbrt(levels)) ** 3
        assert np.abs(20 * np.log10(drawn / wanted[at])).max() < .5
    seconds, levels = points_of(clips[0])
    assert np.interp(5.5, seconds, levels) == 1 and levels.min() == round(10 ** (mixplan.UNDER_DB / 20), 4)


def test_lowering_the_camera_keeps_a_dissolve(tmp_path: Path, footage: Path) -> None:
    ctx = project(tmp_path, footage)
    build_audio(ctx.timeline["tracks"], ctx)
    plain, crossed = camera_clips(ctx)[0], camera_clips(ctx)[0]
    end = crossed["time"][1]
    crossed["overrides"] = [{"fade": [.5, 0], "volume": [[end - 1, 1], [end - .5, .7071], [end, 0]]}]
    duck_camera([plain, crossed], ctx)
    assert crossed["overrides"][0]["fade"] == [.5, 0]
    (seconds, levels), (base_s, base) = points_of(crossed), points_of(plain)
    level = lambda t, x, y: np.interp(t, x, np.cbrt(y)) ** 3
    assert levels[-1] == 0
    assert level(end - .5, seconds, levels) == pytest.approx(.7071 * level(end - .5, base_s, base), rel=.03)
    assert level(3, seconds, levels) == pytest.approx(level(3, base_s, base), rel=.03)


def test_without_music_the_camera_keeps_its_level(tmp_path: Path, footage: Path) -> None:
    ctx = project(tmp_path, footage)
    build_audio(ctx.timeline["tracks"], ctx)
    build_audio([], ctx)
    clips = camera_clips(ctx)
    duck_camera(clips, ctx)
    assert all("overrides" not in clip for clip in clips)


def test_long_curves_and_other_sounds(tmp_path: Path, footage: Path) -> None:
    ctx = project(tmp_path, footage)
    tracks = [*ctx.timeline["tracks"],
              {"id": "A2", "kind": "audio", "role": "sfx", "items": [
                  shot("hit", "mu", 30, 30, gain=-6), shot("quiet", "mu", 90, 30, mute=True), shot("lost", "gone", 0, 30)]}]
    audio = build_audio(tracks, ctx)
    hit, quiet = audio["sfx"]
    assert hit["attrs"] == {"data-sound-role": "sfx", "data-trove": "hit"} and hit["volume"] == round(10 ** (-6 / 20), 4)
    # Trove's mix lowers every sound but the music while the music leads.
    under = round(10 ** (mixplan.UNDER_DB / 20), 4)
    assert hit["overrides"] == [{"volume": [[0.0, under], [1.001, under]]}]
    assert quiet["volume"] == 0 and "overrides" not in quiet
    assert [clip["id"] for clip in audio["music"]] == ["mu1"]
    assert any("Audio lost:" in note for note in ctx.notes)


def test_a_curve_over_the_point_limit_becomes_adjoining_clips(tmp_path: Path, footage: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = project(tmp_path, footage)
    (whole,) = build_audio(ctx.timeline["tracks"], ctx)["music"]
    monkeypatch.setattr(audio_module, "MAX_POINTS", 10)
    parts = build_audio(ctx.timeline["tracks"], ctx)["music"]
    assert len(parts) > 1 and [part["id"] for part in parts][:2] == ["mu1", "mu1--audio-2"]
    assert all(len(part["overrides"][0]["volume"]) <= 10 for part in parts)
    for before, after in pairwise(parts):
        assert before["time"][1] == after["time"][0]
        assert after["at"] == pytest.approx(before["at"] + before["time"][1] - before["time"][0])
    joined = [point for index, part in enumerate(parts) for point in part["overrides"][0]["volume"][bool(index):]]
    assert joined == whole["overrides"][0]["volume"]
    assert parts[-1]["overrides"][0]["fade"] == [0.0, MUSIC_FADE_S] and "fade" not in parts[0]["overrides"][0]


def test_long_camera_curve_keeps_picture_and_dissolve(tmp_path: Path, footage: Path) -> None:
    ctx = project(tmp_path, footage)
    clip = camera_clips(ctx)[0]
    clip["time"] = [1, 11]
    clip["overrides"] = [{"fade": [.5, 0], "volume": [[10, 1], [10.5, .7071], [11, 0]]}]
    ctx.camera_curve = audio_module._CameraCurve(np.resize([1., .1259], 300))
    parts = duck_camera([clip], ctx)
    assert clip["volume"] == 0 and clip["time"] == [1, 11] and clip["at"] == 2.002
    assert clip["overrides"] == [{"fade": [.5, 0], "volume": [[10, 1], [10.5, .7071], [11, 0]]}]
    assert len(parts) > 1 and len({part["id"] for part in parts} | {clip["id"]}) == len(parts) + 1
    for part in parts:
        assert part["sound"] and part["src"] == clip["src"] and part["volume"] == .5
        assert part["attrs"]["data-link"] == part["attrs"]["data-trove"] == clip["id"]
        assert part["at"] == pytest.approx(clip["at"] + part["time"][0] - 1)
        assert len(part["overrides"][0]["volume"]) <= MAX_POINTS
    assert parts[0]["overrides"][0]["fade"] == [.5, 0]
    for left, right in pairwise(parts):
        assert left["time"][1] == right["time"][0]
    joined = [point for index, part in enumerate(parts) for point in part["overrides"][0]["volume"][bool(index):]]
    assert joined == audio_module._volume_points(ctx.camera_curve, clip["at"], clip["at"] + 10, 1, clip["overrides"][0]["volume"])


def test_split_before_song_fade(tmp_path: Path, footage: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = project(tmp_path, footage)
    # At 20 Hz the naive 64th-point split falls inside the final 1.5 seconds.
    curve = audio_module._CameraCurve(np.r_[np.ones(256), np.resize([.1259, 1.], 66)])
    monkeypatch.setattr(audio_module, "_mix_curves", lambda *_: (curve, None))
    parts = build_audio(ctx.timeline["tracks"], ctx)["music"]
    first, last = parts
    assert first["time"][1] == last["time"][0] <= last["time"][1] - MUSIC_FADE_S
    assert last["overrides"][0]["fade"] == [0., MUSIC_FADE_S]
    assert all(len(part["overrides"][0]["volume"]) <= MAX_POINTS for part in parts)


def test_fade_denser_than_one_chunk_keeps_its_gain(tmp_path: Path, footage: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = project(tmp_path, footage)
    end = round(float(FILM_FRAMES / RATE), 3)
    curve = audio_module._CameraCurve(np.full(322, .5), tuple(end - i / 100 for i in range(1, 101)))
    monkeypatch.setattr(audio_module, "_mix_curves", lambda *_: (curve, None))
    parts = build_audio(ctx.timeline["tracks"], ctx)["music"]
    assert len(parts) > 1
    for part in parts:
        seconds, levels = points_of(part)
        assert len(seconds) <= MAX_POINTS and "fade" not in part["overrides"][0]
        np.testing.assert_allclose(levels, .5 * np.minimum(1, (end - seconds) / MUSIC_FADE_S), atol=.0001)


def test_audio_chunk_ids_avoid_other_items(tmp_path: Path, footage: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = project(tmp_path, footage)
    tracks = ctx.timeline["tracks"]
    tracks.append({"id": "A2", "kind": "audio", "role": "sfx", "items": [shot("mu1--audio-2", "mu", 0, 30)]})
    monkeypatch.setattr(audio_module, "MAX_POINTS", 10)
    result = build_audio(tracks, ctx)
    clips = result["music"] + result["sfx"]
    assert len(result["music"]) > 1 and result["sfx"][0]["id"] == "mu1--audio-2"
    assert len({part["id"] for part in clips}) == len(clips)


def test_a_curve_at_the_point_limit_is_an_expression_ffmpeg_accepts() -> None:
    """OpenFilm nests one ffmpeg eval term per point, and ffmpeg gives up near 100 levels deep."""
    if not CHECKOUT:
        pytest.skip("needs an OpenFilm checkout (OPENFILM_CHECKOUT)")
    lib = Path(CHECKOUT) / "packages" / "openfilm" / "src" / "media-tools.mjs"
    script = (
        f"import {{ fadeFilter }} from {json.dumps(lib.as_uri())};\n"
        f"const points = Array.from({{ length: {MAX_POINTS} }}, (_, i) => [i * 0.5, i % 2 ? 1 : 0.1259]);\n"
        f"process.stdout.write(fadeFilter({{ in: 0, out: 1.5, length: {MAX_POINTS} * 0.5, skip: 0, levels: points }}));\n"
    )
    built = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert built.returncode == 0 and built.stdout.startswith("aeval="), built.stderr
    drawn = subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=440:r=48000:d=0.05",
                            "-af", built.stdout, "-f", "null", "-"], capture_output=True, text=True)
    assert drawn.returncode == 0, drawn.stderr


def node_film(value: dict) -> str:
    """``film.html`` as OpenFilm writes it, refusing anything its reader objects to."""
    lib = Path(CHECKOUT) / "plugins" / "film" / "lib" / "film-doc.mjs"
    script = (
        f"import {{ readFilm, filmHtml, readFilmFile }} from {json.dumps(lib.as_uri())};\n"
        "let text = ''; for await (const chunk of process.stdin) text += chunk;\n"
        "const value = JSON.parse(text);\n"
        "const problems = readFilm(structuredClone(value)).problems;\n"
        "if (problems.length) throw new Error(problems.join('; '));\n"
        "const html = filmHtml(value);\n"
        "const again = readFilmFile(html).problems;\n"
        "if (again.length) throw new Error(again.join('; '));\n"
        "process.stdout.write(html);\n"
    )
    names = Path(CHECKOUT) / "packages" / "openfilm" / "src" / "kernel-names.mjs"
    env = {**os.environ, "OPENFILM_PLUGINS": str(Path(CHECKOUT) / "plugins")}
    done = subprocess.run(["node", "--import", names.as_uri(), "--input-type=module", "-e", script],
                          input=json.dumps(value), capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def openfilm_home() -> Iterator[str]:
    """A throwaway OpenFilm home, so a test never touches the user's own."""
    with tempfile.TemporaryDirectory(prefix="trove-openfilm-", dir="/tmp") as home:
        try:
            yield home
        finally:
            stop_studio(Path(home))


def stop_studio(home: Path) -> None:
    """``look`` starts a Studio for its home; stop that one, which its own run.json names."""
    for record in home.rglob("run.json"):
        run = json.loads(record.read_text(encoding="utf-8"))
        for pid in (run.get("supervisor"), run.get("pid")):
            if pid:
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass


def look(root: Path, home: str, *args: str) -> str:
    env = {**os.environ, "OPENFILM_HOME": home, "OPENFILM_NO_BROWSER": "1"}
    done = subprocess.run([OPENFILM, "film", "look", *args], cwd=root, capture_output=True, text=True, env=env, timeout=600)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout + done.stderr


def write_film(ctx: SimpleNamespace, titles: list[dict], music: list[dict]) -> None:
    """Titles on the top track, the camera (opaque) under them, the music last."""
    camera = [{"id": item["id"], "src": "footage/cam.mp4", "at": float(item["at"] / ctx.rate),
               "time": [0, round(float(item["frames"] / ctx.rate), 3)]}
              for item in ctx.timeline["tracks"][0]["items"] if item["type"] == "clip"]
    for clip in camera:
        clip["attrs"] = {"data-trove": clip["id"]}
    duck_camera(camera, ctx)
    assert any("overrides" in clip for clip in camera)
    value = {"stage": {"w": SIZE[0], "h": SIZE[1]},
             "tracks": [{"clips": titles}, {"clips": camera}, {"clips": music}]}
    (ctx.project_root / "film.html").write_text(node_film(value), encoding="utf-8")


def frames_of(root: Path, output: str, count: int) -> list[bytes]:
    """The single pictures ``look --frames`` wrote, in the order of the times asked."""
    folder = root / re.search(r"(\S*frames-[^/\s]+)/", output).group(1)
    files = sorted(folder.glob("*.jpg"), key=lambda path: int(path.stem))
    assert len(files) == count
    return [path.read_bytes() for path in files]


@pytest.mark.skipif(not (CHECKOUT and OPENFILM and shutil.which("node")), reason="needs OPENFILM_CHECKOUT, openfilm and node")
def test_openfilm_draws_the_titles_and_mixes_the_music(tmp_path: Path, footage: Path, openfilm_home: str) -> None:
    features = {}
    if CJK_FACE.is_file() and LATIN_FACE.is_file():
        features = {"title_font": {"cjk": str(CJK_FACE), "latin": str(LATIN_FACE)}}
    ctx = project(tmp_path, footage, features=features)
    titles = build_titles(titles_of(ctx), ctx)
    music = build_audio(ctx.timeline["tracks"], ctx)["music"]
    write_film(ctx, titles, music)
    look(ctx.project_root, openfilm_home, "--check")
    times = ["0.2", "1.0", "1.9", "4.0", "4.9", "7.5", "9.8"]
    first = look(ctx.project_root, openfilm_home, *times, "--frames")
    assert "same t, same picture" in first and "font-decode" not in first and "\u2717" not in first
    assert "card1  overrides: .line.main text" in first
    second = look(ctx.project_root, openfilm_home, *times, "--frames")
    drawn = frames_of(ctx.project_root, first, len(times))
    assert drawn == frames_of(ctx.project_root, second, len(times))

    # Words edited in OpenFilm are an override in film.html: the page shows them after every seek.
    film = ctx.project_root / "film.html"
    film.write_text(film.read_text(encoding="utf-8").replace('"text":"Day one"', '"text":"OVERRIDE TEST 123"'), encoding="utf-8")
    edited = frames_of(ctx.project_root, look(ctx.project_root, openfilm_home, *times, "--frames"), len(times))
    assert edited[1] != drawn[1], "the card's words changed"
    assert edited[3:] == drawn[3:], "nothing after the card did"
