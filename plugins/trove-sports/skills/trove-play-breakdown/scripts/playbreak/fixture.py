"""Generate an offline portrait-coach regression job, not a finished export.

From scripts/: ``uv run --frozen python -m playbreak.fixture JOB``.
Use an empty/new JOB and FFmpeg with libx264, plus an installed English ``say``
voice on macOS or ``espeak-ng``/``espeak``. No model, download or recorded media
is used. ``--sport basketball`` changes the court; ``--no-xyz`` keeps flight
requests but removes the flight track so they should fall back to the board.

Expected: source.mp4 is 600 native frames at 60000/1001, 640x360, limited-range
BT.709. Contacts are 72 (b), 216 (a), and 264 (b), with 216 held on the freeze.
The shot changes on frame 360. Frames [468, 486) omit the ball and b in both
player tracks (and omit XYZ when present); the actor at 474 is unknown. Ball and
subject XY are native pixels; players XY and flight XYZ are court metres.

The central, MSB-first ten-bit barcode has cell centres (275 + 10*i, 259),
i=0..9, and a decimal label below it. Patches centred at (286, 62), (320, 62),
(354, 62) are saturated red, green and blue. Coordinates are native (x, y).
The storyboard budgets 1800 frames at 30 fps. ``speech/`` holds separate
48 kHz mono speech WAVs and sample-derived word timings for the file provider.
The reference voice is assembled from locally spoken, individually timed words
for reproducible boundaries, not intended to sound like a production narrator.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
import wave
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import yaml
from PIL import Image, ImageDraw, ImageFont

from .config import DATA, ConfigError, read_yaml
from .media import need
from .voice import _mac_voices, _pick_mac_voice

WIDTH = 640
HEIGHT = 360
FRAMES = 600
FPS = "60000/1001"
CUT = 360
GAP = (468, 486)
CONTACTS = {72: "b", 216: "a", 264: "b"}
BARCODE_CENTRES = tuple((275 + 10 * i, 259) for i in range(10))
PATCHES = {(286, 62): (235, 18, 18), (320, 62): (18, 235, 18), (354, 62): (18, 18, 235)}
COURT_BOUNDS = (78, 88, 562, 308)
SPORTS = ("volleyball", "basketball")
AUDIO_RATE = 48000
BALL_RGB = (250, 245, 30)


def read_id(bgr: np.ndarray) -> int:
    """Read the binary source index from a decoded native 640x360 BGR frame."""
    if bgr.shape != (HEIGHT, WIDTH, 3):
        raise ValueError("fixture barcode needs a native 640x360 BGR frame")
    index = 0
    for x, y in BARCODE_CENTRES:
        index = (index << 1) | int(bgr[y-2:y+3, x-2:x+3].mean() > 127)
    if index >= FRAMES:
        raise ValueError(f"invalid fixture frame index {index}")
    return index


def _visible(track: str, t: int, ident: str | None = None) -> bool:
    return not (GAP[0] <= t < GAP[1] and (track in ("ball", "flight") or ident == "b"))


def _subject(t: int, ident: str) -> tuple[int, int]:
    if ident == "a":
        return round(298 + 12 * math.sin(t / 28)), round(208 + 10 * math.cos(t / 41))
    return round(353 + 14 * math.sin(t / 35 + 0.6)), round(203 + 14 * math.cos(t / 38))


def _contact(t: int, ident: str) -> tuple[int, float, float, float]:
    x, y = _subject(t, ident)
    return t, x + (17 if ident == "a" else -17), y + 24, 2.05


def _flight_keys() -> tuple[tuple[tuple[int, float, float, float], ...], ...]:
    return (
        ((0, 220, 236, 0.25), _contact(72, CONTACTS[72]), (123, 471, 246, 0.0),
         (164, 488, 252, 0.2), _contact(216, CONTACTS[216]), _contact(264, CONTACTS[264]),
         (335, 548, 280, 0.0), (359, 559, 285, 0.0)),
        ((360, 285, 236, 0.8), (426, 330, 246, 1.3), (474, 356, 235, 1.3),
         (521, 420, 254, 0.0), (599, 434, 256, 0.0)),
    )


def _ball(t: int, keys: tuple[tuple[int, float, float, float], ...]) -> tuple[float, float, float]:
    for (start, x0, y0, z0), (end, x1, y1, z1) in zip(keys, keys[1:]):
        if start <= t <= end:
            u = (t - start) / (end - start)
            lift = 1.1 * 4 * u * (1 - u) if max(z0, z1) > 0.25 else 0
            return x0 + (x1 - x0) * u, y0 + (y1 - y0) * u, z0 + (z1 - z0) * u + lift
    raise ValueError(f"no ball path for frame {t}")


def _floor(x: float, y: float, length: float, width: float) -> tuple[float, float]:
    l, top, r, bottom = COURT_BOUNDS
    return round((x - l) / (r - l) * length, 4), round((y - top) / (bottom - top) * width, 4)


def _court(sport: str, after: bool) -> Image.Image:
    image = Image.new("RGB", (WIDTH, HEIGHT), (76, 34, 96) if after else (16, 40, 70))
    draw = ImageDraw.Draw(image)
    draw.rectangle(COURT_BOUNDS, fill=(92, 57, 97) if after else (24, 101, 99),
                   outline=(241, 245, 220), width=3)
    court_line = (209, 233, 219)
    draw.line((320, 88, 320, 308), fill=court_line, width=3)
    if sport == "basketball":
        draw.ellipse((286, 164, 354, 232), outline=court_line, width=3)
        for bounds in ((78, 155, 200, 241), (440, 155, 562, 241)):
            draw.rectangle(bounds, outline=court_line, width=3)
        for x in (96, 544):
            draw.ellipse((x-6, 192, x+6, 204), outline=(245, 145, 48), width=3)
    else:
        for x in (239, 401):
            draw.line((x, 88, x, 308), fill=court_line, width=2)
        draw.line((320, 80, 320, 315), fill=(238, 247, 232), width=4)
    for (x, y), rgb in PATCHES.items():
        draw.rectangle((x-10, y-10, x+9, y+9), fill=rgb)
    return image


def _player(draw: ImageDraw.ImageDraw, x: int, y: int, ident: str) -> None:
    jersey = (67, 220, 245) if ident == "a" else (246, 123, 91)
    draw.line((x-9, y-5, x-17, y-17), fill=jersey, width=5)
    draw.line((x+9, y-5, x+17, y-17), fill=jersey, width=5)
    draw.line((x-5, y+9, x-12, y+24), fill=(230, 237, 238), width=5)
    draw.line((x+5, y+9, x+12, y+24), fill=(230, 237, 238), width=5)
    draw.rectangle((x-9, y-11, x+9, y+11), fill=jersey, outline=(12, 20, 35), width=2)
    draw.ellipse((x-6, y-25, x+6, y-13), fill=(244, 194, 150), outline=(12, 20, 35), width=2)


def _frames(sport: str, xyz: bool, tracks: dict[str, list[dict]]) -> Iterator[bytes]:
    dimensions = read_yaml(DATA / "sports" / f"{sport}.yaml")["court"]
    length, width = dimensions["length"], dimensions["width"]
    courts = (_court(sport, False), _court(sport, True))
    keys = _flight_keys()
    font = ImageFont.load_default(size=17)
    for t in range(FRAMES):
        after = int(t >= CUT)
        image = courts[after].copy()
        draw = ImageDraw.Draw(image)
        for ident in ("a", "b"):
            if _visible("subjects", t, ident):
                x, y = _subject(t, ident)
                _player(draw, x, y, ident)
                tracks["subjects"].append(dict(t=t, id=ident, x=x, y=y))
                px, py = _floor(x, y+24, length, width)
                tracks["players"].append(dict(t=t, id=ident, x=px, y=py))
        if _visible("ball", t):
            x, y, z = _ball(t, keys[after])
            bx, by = round(x), round(y - 20 * z)
            draw.ellipse((bx-7, by-7, bx+7, by+7), fill=BALL_RGB, outline=(20, 28, 40), width=2)
            tracks["ball"].append(dict(t=t, x=bx, y=by))
            if xyz:
                px, py = _floor(x, y, length, width)
                tracks["flight"].append(dict(t=t, x=px, y=py, z=round(z, 4)))
        else:
            draw.rectangle((324, 126, 405, 245), fill=(34, 24, 44), outline=(189, 162, 204), width=3)
        draw.rectangle((265, 249, 375, 288), fill=(16, 16, 16))
        for i, (x, y) in enumerate(BARCODE_CENTRES):
            bit = 248 if t & (1 << (len(BARCODE_CENTRES) - 1 - i)) else 4
            draw.rectangle((x-5, y-6, x+4, y+5), fill=(bit, bit, bit))
        draw.text((320, 278), f"{t:04}", anchor="mm", fill=(255, 255, 255), font=font)
        yield image.tobytes()


def _source(path: Path, sport: str, xyz: bool, tracks: dict[str, list[dict]]) -> None:
    cmd = [need("ffmpeg"), "-v", "error", "-f", "rawvideo", "-pixel_format", "rgb24",
           "-video_size", f"{WIDTH}x{HEIGHT}", "-framerate", FPS, "-i", "-", "-an",
           "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,"
           "setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709",
           "-c:v", "libx264", "-preset", "fast", "-crf", "16", str(path)]
    with tempfile.TemporaryFile() as log, subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=log) as proc:
        assert proc.stdin is not None
        try:
            with proc.stdin:
                for frame in _frames(sport, xyz, tracks):
                    proc.stdin.write(frame)
        except BrokenPipeError:
            pass  # Surface encoder diagnostics below.
        if proc.wait():
            log.seek(0)
            raise ConfigError(f"fixture source encode failed: {log.read().decode(errors='replace').strip()}")


def _json(path: Path, value: dict | list) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def _event(ident: str, possession: str, order: int, window: tuple[int, int], t: int, actor: str | None,
           evidence: str, consequence: str, uncertainty: str = "") -> dict:
    return dict(id=ident, possession=possession, order=order, window=window, t=t, actor=actor,
                evidence=evidence, review="uncertain" if uncertainty else "confirmed",
                consequence=consequence, uncertainty=uncertainty)


def _evidence(root: Path, source: Path, tracks: dict[str, list[dict]]) -> None:
    for name, samples in tracks.items():
        _json(root / f"{name}.json", samples)
    with source.open("rb") as stream:
        sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
    start, end = GAP
    gaps = [dict(track="ball", start=start, end=end),
            *(dict(track=track, id="b", start=start, end=end) for track in ("players", "subjects"))]
    if "flight" in tracks:
        gaps.append(dict(track="flight", start=start, end=end))
    _json(root / "evidence.json", dict(
        version=1, source=dict(sha256=sha256, width=WIDTH, height=HEIGHT, fps=FPS, frames=FRAMES),
        time=dict(unit="frames", origin=0),
        court=dict(unit="m", axes=["length", "width"], origin=[0, 0], orientation=[1, 1]),
        provenance="synthetic", tracks={name: f"{name}.json" for name in tracks}, cuts=[CUT], gaps=gaps,
        events=[
            _event("good-touch", "first-play", 1, (0, 124), 72, "b", "Visible hand contact", "Ball lands in open space"),
            _event("first-contact", "second-play", 1, (204, 239), 216, "a", "Visible hand contact", "Ball goes toward the other player"),
            _event("second-contact", "second-play", 2, (252, 282), 264, "b", "Visible hand contact", "Ball goes toward the end line"),
            _event("result", "second-play", 3, (282, 360), 335, None, "Ball visible at floor", "Ball lands just inside the end line"),
            _event("hidden-touch", "third-play", 1, (460, 500), 474, None, "Ball and player occluded", "Contact not visible", "Actor unknown"),
        ],
    ))


def _segment(sid: str, duration: int, text: str, view: str, event: str, *, frame: int,
             speed: float | None = None, subject: str | None = None,
             route: list[list[int]] | None = None, **closing: object) -> dict:
    pane: dict = {"view": view}
    if subject is not None:
        pane["subject"] = subject
    if route is not None:
        pane["route"] = route
    source = {"freeze": {"frame": frame}} if speed is None else {"src_start": {"frame": frame}, "speed": speed}
    return dict(id=sid, type="breakdown", duration=duration, vo=dict(text=text, at=0.35),
                pane=pane, event=event, **source, **closing)


def _storyboard() -> list[dict]:
    return [
        _segment("success", 3, "The touch finds space.", "flight", "good-touch", frame=0, speed=1),
        _segment("outcome", 3, "The ball lands inside.", "board", "result", frame=180, speed=1, beat="outcome"),
        _segment("slow", 9, "Slow it down. The first touch changes where the second player has to move.",
                 "board", "second-contact", frame=180, speed=0.18),
        _segment("detail", 8, "Sam moves early. Watch the hand at the first contact.",
                 "detail", "first-contact", frame=187, speed=0.2, subject="a"),
        _segment("freeze", 7, "Hold this frame. The ball is at the hand.", "detail", "first-contact", frame=216, subject="a"),
        _segment("cut", 6, "The camera cuts. The screen hides who touched the ball.",
                 "board", "hidden-touch", frame=330, speed=0.6),
        _segment("team", 6, "Call early. The second player covers the open lane.", "board", "result", frame=335,
                 route=[[8, 4], [11, 5]], beat="team", instruction="Call early and cover the open lane."),
        _segment("player", 6, "Move on the first read. Get set before the ball arrives.", "detail", "first-contact", frame=216,
                 subject="a", beat="player", instruction="Move early and get set."),
        _segment("drill", 6, "Mix short and deep feeds. Aim for eight clean stops in ten.", "drill", "result", frame=335,
                 route=[[8, 4], [10, 6]], beat="drill", instruction="Mix short and deep feeds.", reps=10, target=8),
        _segment("cue", 6, "Next game, keep it simple. Call early, then get set.", "checklist", "result", frame=335,
                 beat="cue", instruction="Call early, then get set."),
    ]


def _speech_engine() -> tuple[list[str], str]:
    if sys.platform == "darwin" and (say := shutil.which("say")):
        voice = _pick_mac_voice(_mac_voices("en"), None)
        return [say, "-v", voice, "-r", "225", "-o"], "aiff"
    if engine := shutil.which("espeak-ng") or shutil.which("espeak"):
        return [engine, "-v", "en-us", "-s", "195", "-w"], "wav"
    raise ConfigError("fixture speech needs an installed English macOS say voice or espeak-ng/espeak on PATH")


def _speech_pcm(command: list[str], tmp: Path, ffmpeg: str, text: str) -> bytes:
    subprocess.run([*command, str(tmp), text], check=True, capture_output=True)
    return subprocess.run([ffmpeg, "-v", "error", "-i", str(tmp), "-ac", "1", "-ar", str(AUDIO_RATE),
                           "-f", "s16le", "-"], check=True, capture_output=True).stdout


def _word_chunks(data: bytes, *, split: bool = False) -> list[bytes]:
    pcm = np.abs(np.frombuffer(data, dtype="<i2").astype(np.int32))
    active = np.flatnonzero(pcm >= 50)
    if not active.size:
        return []
    # A deliberate half-second silence separates tokens in a batch. The much
    # shorter threshold leaves room for low-level word endings and resampling.
    cuts = np.flatnonzero(np.diff(active) >= AUDIO_RATE * 0.28) + 1 if split else []
    padding = AUDIO_RATE * 15 // 1000
    chunks = []
    for group in np.split(active, cuts):
        start, end = max(0, group[0] - padding), min(pcm.size, group[-1] + 1 + padding)
        if pcm[start:end].max() >= 200:
            chunks.append(data[start*2:end*2])
    return chunks


def _word_cache(command: list[str], tmp: Path, ffmpeg: str, tokens: list[str]) -> dict[str, bytes]:
    if tmp.suffix == ".aiff":
        # One say launch on macOS; its per-process startup dominates fixture generation.
        marker = " [[slnc 500]] "
        batch = _speech_pcm(command, tmp, ffmpeg, marker.join(tokens))
        chunks = _word_chunks(batch, split=True)
        if len(chunks) == len(tokens):
            return dict(zip(tokens, chunks, strict=True))
    # eSpeak writes individual words cheaply. This also handles say voices
    # that don't produce clean boundaries around the explicit silence markers.
    cache = {}
    for token in tokens:
        chunks = _word_chunks(_speech_pcm(command, tmp, ffmpeg, token))
        if not chunks:
            raise ConfigError(f"local speech engine produced no audible word for {token!r}")
        cache[token] = chunks[0]
    return cache


def _speech(root: Path, segments: list[dict], engine: tuple[list[str], str]) -> dict[str, dict]:
    speech = root / "speech"
    speech.mkdir()
    files = {}
    tokens = list(dict.fromkeys(word.strip(".,") for s in segments for word in s["vo"]["text"].split()))
    command, suffix = engine
    with tempfile.TemporaryDirectory(dir=root) as work:
        tmp = Path(work) / f"word.{suffix}"
        cache = _word_cache(command, tmp, need("ffmpeg"), tokens)
        for segment in segments:
            sid = segment["id"]
            audio, timings = speech / f"{sid}.wav", speech / f"{sid}.json"
            words = []
            cursor = AUDIO_RATE * 60 // 1000
            with wave.open(str(audio), "wb") as wav:
                wav.setparams((1, 2, AUDIO_RATE, 0, "NONE", "not compressed"))
                wav.writeframesraw(bytes(cursor * 2))
                for word in segment["vo"]["text"].split():
                    chunk = cache[word.strip(".,")]
                    count = len(chunk) // 2
                    words.append(dict(w=word, t=cursor / AUDIO_RATE, d=count / AUDIO_RATE))
                    wav.writeframesraw(chunk)
                    pause = AUDIO_RATE * (125 if word.endswith((".", ",")) else 35) // 1000
                    wav.writeframesraw(bytes(pause * 2))
                    cursor += count + pause
            if segment["vo"]["at"] + cursor / AUDIO_RATE > segment["duration"]:
                raise ConfigError(f"fixture take {sid!r} exceeds its segment on this speech engine")
            _json(timings, words)
            files[sid] = dict(audio=audio.relative_to(root).as_posix(), words=timings.relative_to(root).as_posix())
    return files


def create(root: Path, *, sport: str = "volleyball", xyz: bool = True) -> None:
    """Write a complete fictional portrait job into a new or empty directory."""
    if sport not in SPORTS:
        raise ConfigError(f"fixture sport must be one of {', '.join(SPORTS)}")
    root = root.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        raise ConfigError(f"fixture destination is not empty: {root}")
    engine = _speech_engine()
    need("ffmpeg")
    names = ("ball", "players", "subjects", "flight") if xyz else ("ball", "players", "subjects")
    tracks: dict[str, list[dict]] = {name: [] for name in names}
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        segments = _storyboard()
        files = _speech(work, segments, engine)
        source = work / "source.mp4"
        _source(source, sport, xyz, tracks)
        _evidence(work, source, tracks)
        project = dict(
            source=source.name, sport=sport,
            output=dict(profile="portrait-coach", size="1080x1920", fps=30, encoder="libx264", hwaccel="none"),
            portrait=dict(version=1, frames=1800, platforms=["reels", "linkedin"], evidence="evidence.json",
                          focus="a", names={"a": ["Sam"], "b": ["Jo"]}, mentions=1, fallback="board", approved=True, srt=True),
            audio=dict(whoosh=0, room_tone=0), voice=dict(provider="file", files=files), segments=segments,
        )
        for path in work.iterdir():
            path.rename(root / path.name)
        (root / "project.yaml").write_text(yaml.safe_dump(project, sort_keys=False), encoding="utf-8")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("job", metavar="JOB", type=Path, help="new or empty fixture directory")
    parser.add_argument("--no-xyz", action="store_true", help="omit flight data to exercise board fallback")
    parser.add_argument("--sport", choices=SPORTS, default="volleyball")
    args = parser.parse_args(argv)
    try:
        create(args.job, sport=args.sport, xyz=not args.no_xyz)
    except subprocess.CalledProcessError as exc:
        error = exc.stderr.decode(errors="replace").strip() if exc.stderr else str(exc)
        parser.exit(1, f"fixture speech failed: {error}\n")
    except (ConfigError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    print(args.job.expanduser().resolve())


if __name__ == "__main__":
    main()
