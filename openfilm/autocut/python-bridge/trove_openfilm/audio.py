"""Project Trove sound items and its programme-wide music gain onto OpenFilm."""
from __future__ import annotations

import math
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import SimpleNamespace

import numpy as np
from roughcut import mixplan
from roughcut.common import RoughCutError, parse_fraction, sha256_file
from roughcut.preview import ALONE_DB, MUSIC_DB, MUSIC_FADE_S
from roughcut.soundtrack import SONG_IN_S, dialogue_items, has_sound
from roughcut.timeline import main_track

SAMPLES_PER_SECOND = 20
# OpenFilm draws a clip's volume points as one ffmpeg `aeval` expression, each
# point nested one level deeper. ffmpeg's evaluator gives up near 100 levels
# (94 points pass, 96 fail), so a longer curve is split into adjoining clips.
MAX_POINTS = 64
ERROR_DB = 0.25
# Exact silence is always kept. Below -60 dB four-decimal levels have limited
# relative precision, so compare errors above that floor rather than log(0).
_DB_FLOOR = .001
_SOUND_EXTENSIONS = set("mp3 m4a qta wav aac ogg oga opus flac aif aiff aifc caf weba".split())
_VIDEO_EXTENSIONS = set("mp4 m4v mov webm mkv avi ogv".split())


def camera_volume(item: dict, ctx: SimpleNamespace) -> float:
    """For CP2's video clips: linear base volume from the Trove item gain (dB)."""
    if item.get("mute"):
        return 0.0
    db = float(item.get("gain") or 0)
    if not math.isfinite(db):
        raise ValueError("gain must be finite dB")
    return 10 ** (db / 20)


def _timing(item: dict) -> bool:
    return (isinstance(item, dict) and type(item.get("at")) is int and item["at"] >= 0
            and type(item.get("frames")) is int and item["frames"] > 0)


def _role(track: dict, item: dict) -> str:
    role = item.get("role") or track.get("role")
    if role == "sound" and track.get("id") == "game-sound":
        return "footage"
    return role if role in ("music", "voice", "footage", "ambience", "sfx") else "sfx"


def _asset(source: Path, entry: dict, item: dict, ctx: SimpleNamespace) -> str:
    """A film-relative path to a playable file that holds this item's sound."""
    if not source.is_file():
        raise ValueError(f"missing audio file: {source.name}")
    playable = getattr(ctx, "make_playable", None)
    if entry.get("kind") == "video" and callable(playable):
        return playable(entry, item)  # rewraps camera containers a browser cannot open
    extension = source.suffix.lower().lstrip(".")
    if extension not in _SOUND_EXTENSIONS | _VIDEO_EXTENSIONS:
        raise ValueError(f"unsupported OpenFilm audio file type {extension!r}")

    if ctx.project_root is not None and source.is_relative_to(ctx.project_root.resolve()):
        relative = ctx.rel_to_film(source)
        if not any(part.startswith(".") or "#" in part or "?" in part for part in Path(relative).parts):
            return relative
    place = getattr(ctx, "place_asset", None)
    if callable(place):
        return place(source, "media")

    target = ctx.asset_dir / "media" / f"{sha256_file(source)[:24]}.{extension}"
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=target.parent, delete=False) as output:
            pending = Path(output.name)
        try:
            shutil.copyfile(source, pending)
            pending.replace(target)
        finally:
            pending.unlink(missing_ok=True)
    relative = ctx.rel_to_film(target)
    assets = getattr(ctx, "assets_written", None)
    if assets is not None and relative not in assets:
        assets.append(relative)
    return relative


@dataclass(frozen=True)
class _CameraCurve:
    """Trove's gain for all sound but the music: full where it leads, a quiet background under a song."""
    samples: np.ndarray
    boundaries: tuple[float, ...] = ()

    def at(self, second: float) -> float:
        return float(np.interp(second * SAMPLES_PER_SECOND, np.arange(len(self.samples)), self.samples))


@dataclass(frozen=True)
class _MusicCurve:
    samples: np.ndarray
    silent: list[mixplan.Span]
    boundaries: tuple[float, ...]

    def at(self, second: float) -> float:
        # Evaluate between grid samples at clip edges and exact ramp boundaries
        # with Trove's own ramp (including overlapping lead spans).
        return float(1 - mixplan.ramp(self.silent, 1, second, SAMPLES_PER_SECOND,
                                     mixplan.MUSIC_OUT_S, mixplan.MUSIC_IN_S)[0])


def _mix_curves(ctx: SimpleNamespace, job_doc: dict, music: list[dict]) -> tuple[_MusicCurve | None, _CameraCurve | None]:
    if not any(not item.get("mute") for item in music):
        return None, None
    timeline = ctx.timeline
    # Keep every programme track needed by leads(), but remove malformed ranges
    # and normalise audio roles to the shape music_spans() expects.
    tracks = []
    for track in timeline["tracks"]:
        if track.get("kind") == "audio" and track.get("id") != "game-sound":
            continue
        tracks.append({**track, "items": [item for item in track["items"] if _timing(item) and item.get("id")]})
    tracks.append({"id": "openfilm-music", "kind": "audio", "role": "music", "items": music})
    timeline = {**timeline, "tracks": tracks}
    picture_end = max((item["at"] + item["frames"] for item in main_track(timeline)["items"]), default=0)
    end = max(picture_end, *(item["at"] + item["frames"] for item in music))
    count = math.ceil(end / ctx.rate * SAMPLES_PER_SECOND) + 1
    canvas = SimpleNamespace(job=ctx.job, job_doc=job_doc, media=ctx.media_index, rate=ctx.rate)
    planned = mixplan.gains(canvas, timeline, 0, count, SAMPLES_PER_SECOND)
    if planned is None:
        return None, None
    camera, gains, leads = planned
    silent = mixplan._silent(leads, float(picture_end / ctx.rate))
    boundaries = tuple(sorted({time for a, b, _ in silent
                               for time in (a - mixplan.MUSIC_OUT_S, a, b, b + mixplan.MUSIC_IN_S)}))
    return _MusicCurve(gains, silent, boundaries), _CameraCurve(camera)


def _simplify(times: np.ndarray, gains: np.ndarray, written: np.ndarray, anchors: list[int]) -> list[int]:
    """Ramer–Douglas–Peucker with gain error in dB, not geometric distance."""
    db = 20 * np.log10(np.maximum(gains, _DB_FLOOR))
    roots = np.cbrt(written)
    kept = set(anchors)
    pending = list(zip(anchors, anchors[1:]))
    while pending:
        start, end = pending.pop()
        if end <= start + 1:
            continue
        inner = slice(start + 1, end)
        share = (times[inner] - times[start]) / (times[end] - times[start])
        # OpenFilm interpolates cube roots; also bound plain interpolation so
        # exported handles make sense to consumers of the plan JSON.
        cubic = (roots[start] + (roots[end] - roots[start]) * share) ** 3
        linear = written[start] + (written[end] - written[start]) * share
        wrong = np.maximum(abs(db[inner] - 20 * np.log10(np.maximum(cubic, _DB_FLOOR))),
                           abs(db[inner] - 20 * np.log10(np.maximum(linear, _DB_FLOOR))))
        where = int(wrong.argmax())
        if wrong[where] > ERROR_DB:
            split = start + 1 + where
            kept.add(split)
            pending.extend(((start, split), (split, end)))
    return sorted(kept)


def _level(points: list[list[float]], second: float) -> float:
    """The gain OpenFilm draws at ``second``: straight between cube roots, level beyond either end."""
    return float(np.interp(second, [p[0] for p in points], np.cbrt([p[1] for p in points])) ** 3)


def _volume_points(curve: _MusicCurve | _CameraCurve, at: float, end: float, source: float,
                   own: list[list[float]] | None = None) -> list[list[float]]:
    """``[[second of the file, gain]]`` for the part of the programme from ``at`` to ``end``.

    ``own`` are points the clip already has, such as a dissolve's: the result is
    both at once.  Empty when the curve leaves this part at full volume.
    """
    inside = range(math.ceil(at * SAMPLES_PER_SECOND), min(len(curve.samples), math.ceil(end * SAMPLES_PER_SECOND)))
    edges = [at, *(t for t in curve.boundaries if at < t < end), end]
    if min(curve.at(t) for t in edges) > .9999 and all(curve.samples[n] > .9999 for n in inside):
        return []
    # Keep both sides of each ramp exactly, plus off-grid clip edges.  Round
    # in source coordinates once, deduplicating any sub-ms timing collisions.
    rows = {round(source + n / SAMPLES_PER_SECOND - at, 3): (float(curve.samples[n]), False) for n in inside}
    edges += [t for t in (at + point[0] - source for point in own or []) if at < t < end]
    for t in edges:
        rows[round(source + t - at, 3)] = (curve.at(t), True)
    origin = sorted(rows)
    times = np.asarray(origin)
    gains = np.asarray([rows[t][0] * (_level(own, t) if own else 1) for t in origin])
    written = gains.round(4)
    anchors = [i for i, t in enumerate(origin) if rows[t][1]]
    return [[origin[i], float(written[i])] for i in _simplify(times, gains, written, anchors)]


def duck_camera(clips: list[dict], ctx: SimpleNamespace) -> None:
    """Lower the main track's own sound where the music leads, as Trove's mix does.

    Call after ``build_audio``, which plans the curve.  Clips are changed in place.
    """
    curve = getattr(ctx, "camera_curve", None)
    if curve is None:
        return
    items = {item.get("id"): item for item in main_track(ctx.timeline)["items"]}
    for clip in clips:
        item = items.get(clip.get("attrs", {}).get("data-trove"), {})
        entry = ctx.media_index.get(item.get("media") or "", {})
        if (Path(clip["src"]).suffix.lower().lstrip(".") not in _VIDEO_EXTENSIONS
                or not clip.get("volume", 1) or entry.get("has_audio") is False):
            continue
        start, end = clip["time"]
        overrides = clip.get("overrides", [])
        whole = next((override for override in overrides if "at" not in override), None)
        points = _volume_points(curve, clip["at"], clip["at"] + end - start, start, (whole or {}).get("volume"))
        if len(points) > MAX_POINTS:
            ctx.notes.append(f"Camera sound {clip['id']}: too many volume changes for one clip; not lowered under the music")
        elif points and whole is not None:
            whole["volume"] = points
        elif points:
            clip["overrides"] = [{"volume": points}, *overrides]


def _music_bed_db(ctx: SimpleNamespace, job_doc: dict) -> float:
    """Trove's level for the music: lower when the film also has camera sound to balance it with."""
    canvas = SimpleNamespace(job=ctx.job, job_doc=job_doc, media=ctx.media_index, rate=ctx.rate)
    for item in dialogue_items(ctx.timeline):
        entry = ctx.media_index.get(item.get("media") or "")
        if entry is not None and has_sound(canvas, entry):
            return MUSIC_DB
    return ALONE_DB


def _music_fades(item: dict, music: list[dict], programme_end: int, rate) -> list[float]:
    """``[in, out]`` seconds, by the rules Trove's mix uses for a song that starts or stops alone."""
    end = item["at"] + item["frames"]
    others = [other for other in music if other is not item]
    continued = any(other["at"] < item["at"] <= other["at"] + other["frames"] for other in others)
    followed = any(item["at"] < other["at"] <= end for other in others)
    fade_in = SONG_IN_S if parse_fraction(item.get("in") or "0/1") > 0 and not continued else 0.0
    fade_out = MUSIC_FADE_S if end >= programme_end or not followed else 0.0
    seconds = float(item["frames"] / rate)
    return [round(min(fade_in, seconds), 3), round(min(fade_out, seconds), 3)]


def _clips(item: dict, role: str, ctx: SimpleNamespace, job_doc: dict, curve: _MusicCurve | _CameraCurve | None,
           level: float, fades: list[float], assets: dict[Path, str]) -> Iterator[dict]:
    clip_id = item["id"]
    if not isinstance(clip_id, str) or not clip_id or not _timing(item):
        raise ValueError("expected an id, non-negative placement and positive frame length")
    entry = ctx.media_index[item["media"]]
    source = ctx.job.media_path(entry["path"], job_doc).resolve()
    if entry.get("kind") not in ("audio", "video") or entry.get("has_audio") is False:
        raise ValueError("media does not contain sound")
    start = float(parse_fraction(item.get("in") or "0/1"))
    if start < 0:
        raise ValueError("source in-point is before the start of the file")
    at, duration = float(item["at"] / ctx.rate), float(item["frames"] / ctx.rate)
    low, high = round(start, 3), round(start + duration, 3)
    if low >= high:
        raise ValueError("source range is too short for OpenFilm's millisecond trim")
    volume = camera_volume(item, ctx)
    if source not in assets:
        assets[source] = _asset(source, entry, item, ctx)
    clip = {"src": assets[source], "volume": round(volume * level, 4),
            "attrs": {"data-sound-role": role, "data-trove": clip_id}}
    if Path(clip["src"]).suffix.lower().lstrip(".") in _VIDEO_EXTENSIONS:
        clip["sound"] = True  # OpenFilm emits <audio> although the container holds video.

    points = _volume_points(curve, at, at + duration, start) if curve is not None and volume else []
    chunks = [points]
    if len(points) > MAX_POINTS:
        # Split at shared points instead of losing transitions.
        chunks = [points[i:i + MAX_POINTS] for i in range(0, len(points) - 1, MAX_POINTS - 1)]
        ctx.notes.append(f"{'Music' if role == 'music' else 'Audio'} {clip_id}: split into {len(chunks)} clips to keep each volume curve short enough for ffmpeg's expression limit")
    for index, keys in enumerate(chunks):
        first, last = index == 0, index == len(chunks) - 1
        a = low if first else keys[0][0]
        b = high if last else keys[-1][0]
        fade = [fades[0] if first else 0.0, fades[1] if last else 0.0]
        own = {**({"fade": fade} if any(fade) else {}), **({"volume": keys} if keys else {})}
        yield {**clip, "id": clip_id if first else f"{clip_id}--audio-{index + 1}",
               "at": at + (a - start if not first else 0.0), "time": [a, b],
               **({"overrides": [own]} if own else {})}


def build_audio(tracks: list[dict], ctx: SimpleNamespace) -> dict[str, list[dict]]:
    """Build music and effects clips.

    A clip's ``volume`` is its base level; OpenFilm multiplies the automation
    points and fades by it, so the points hold only Trove's mix gain.  The plan
    for the camera's own sound is left in ``ctx.camera_curve`` for ``duck_camera``.
    """
    ctx.camera_curve = None
    result: dict[str, list[dict]] = {"music": [], "sfx": []}
    items = [(track, item) for track in tracks if track.get("enabled", True) for item in track.get("items", [])
             if track.get("kind") == "audio" or item.get("type") in ("audio", "sound")]
    if not items:
        return result
    try:
        job_doc = getattr(ctx, "job_doc", None) or ctx.job.load()
    except (OSError, RoughCutError, TypeError, ValueError) as error:
        ctx.notes.append(f"OpenFilm audio: could not read the job: {error}")
        return result
    music = [item for track, item in items if _timing(item) and _role(track, item) == "music"]
    curve, camera, bed, programme_end = None, None, 1.0, 0
    if music:
        try:
            programme_end = max((item["at"] + item["frames"] for item in main_track(ctx.timeline)["items"] if _timing(item)), default=0)
            bed = 10 ** (_music_bed_db(ctx, job_doc) / 20)
            curve, camera = _mix_curves(ctx, job_doc, music)
        except (KeyError, AttributeError, OSError, RoughCutError, TypeError, ValueError) as error:
            ctx.notes.append(f"OpenFilm music: could not plan ducking ({error}); keeping base levels")
    ctx.camera_curve = camera
    if camera is not None:
        ctx.notes.append("OpenFilm volume points follow Trove's mix of music and camera sound; "
                         "final loudness is not normalised")
    assets: dict[Path, str] = {}
    for track, item in items:
        try:
            role = _role(track, item)
            is_music = role == "music"
            fades = _music_fades(item, music, programme_end, ctx.rate) if is_music and _timing(item) else [0.0, 0.0]
            clips = list(_clips(item, role, ctx, job_doc, curve if is_music else camera, bed if is_music else 1.0, fades, assets))
            result["music" if is_music else "sfx"].extend(clips)
        except Exception as error:  # one bad item, including a failed ffmpeg rewrap, must not lose the rest
            ctx.notes.append(f"Audio {item.get('id', '?')}: {error}; skipped")
    for clips in result.values():
        clips.sort(key=lambda clip: clip["at"])
    return result
