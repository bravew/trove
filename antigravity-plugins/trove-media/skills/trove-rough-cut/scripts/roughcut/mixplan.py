"""Who is heard when: the camera's sound or the music, never both at full.

A gate that lowers the music whenever the camera is loud makes street noise
pump the song up and down.  So the change-overs are planned instead, the way an
editor draws volume keyframes: in some stretches the camera leads and the music
is silent, in the others the music leads and the camera's sound is a quiet
background.  Every change is one slow fade.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Iterable, Optional

import numpy as np

from . import speech
from .common import SchemaError, frames_to_seconds, parse_fraction, read_json
from .timeline import main_track, visible_tracks

SOUNDS = ("lead", "under")
MUSIC_OUT_S = 1.2
MUSIC_IN_S = 2.0
# The two sounds overlap a little, or a hole of silence opens between them.
MUSIC_LATE_S = 0.3  # the last, faint end of the song under the first moment of the camera
MUSIC_EARLY_S = 0.8  # the song is already on its way when the camera's sound ends
CAMERA_IN_S = 0.5
CAMERA_OUT_S = 1.2
UNDER_DB = -18  # the camera's sound while the music leads
PAD_S = 0.4  # room around the words
EDGE_S = 3.0  # words this near a cut lead from the cut
GAP_S = 5.0  # music does not come back for less than this
SHORT_S = 0.6  # when nobody wrote the words down, less voice than this may be noise

Span = tuple[float, float, str]


def _subtitles(job) -> list[dict]:
    """Every line the user wrote down, shown on screen or not."""
    from . import subtitles

    path = job.directory / subtitles.FILE
    if not path.is_file():
        return []
    doc = read_json(path)
    errors = subtitles.validate_doc(doc)
    if errors:
        raise SchemaError(subtitles.FILE, errors)
    return doc["lines"]


def _words(canvas, entry: dict, lines: list[dict], start: float, end: float) -> tuple[list[tuple[float, float]], str]:
    """What is said in one stretch of a file, in source seconds.

    Subtitles are a choice of what the film wants heard, so when there are any,
    other talk does not stop the music.
    """
    if lines:
        found = [(float(parse_fraction(l["in"])), float(parse_fraction(l["out"]))) for l in lines if l["media"] == entry["id"]]
        return [r for r in found if r[1] > start and r[0] < end], "subtitle"
    found, method = speech.ranges_near(canvas.job, entry, canvas.job.media_path(entry["path"], canvas.job_doc), start, end)
    cut = [(max(a, start), min(b, end)) for a, b in found]
    return (cut if method == "transcript" or sum(b - a for a, b in cut) >= SHORT_S else []), method


def _join(spans: Iterable[Span], gap: float = 0.0, may: Optional[list[tuple[float, float]]] = None) -> list[Span]:
    """Spans joined when they touch, or when the short gap between them is inside one ``may`` stretch."""
    joined: list[Span] = []
    for start, end, why in sorted(spans):
        if joined:
            a, b, reason = joined[-1]
            if start <= b + 1e-6 or (start - b < gap and any(x <= b + 1e-3 and y >= start - 1e-3 for x, y in may or [])):
                joined[-1] = (a, max(b, end), reason if why in reason.split(", ") else f"{reason}, {why}")
                continue
        joined.append((start, end, why))
    return joined


def leads(canvas, timeline: dict) -> list[Span]:
    """``(from, to, why)`` in programme seconds: where the camera's sound leads and the music is off."""
    from .soundtrack import dialogue_items, has_sound

    rate = canvas.rate
    lines = _subtitles(canvas.job)
    spans: list[Span] = []
    open_: list[Span] = []  # where the camera has sound that may lead
    for item in dialogue_items(timeline):
        entry = canvas.media.get(item.get("media") or "")
        if entry is None or not has_sound(canvas, entry) or item.get("sound") == "under":
            continue
        at, end = (float(frames_to_seconds(f, rate)) for f in (item["at"], item["at"] + item["frames"]))
        if item.get("sound") == "lead":
            spans.append((at, end, f"{item['id']} leads"))
        elif item["type"] == "clip":
            start = float(parse_fraction(item.get("in") or "0/1"))
            found, how = _words(canvas, entry, lines, start, start + end - at)
            here = _join(((max(at, at + a - start - PAD_S), min(end, at + b - start + PAD_S), f"{item['id']} {how}") for a, b in found),
                         GAP_S, [(at, end)])
            spans += [(at if a - at < EDGE_S else a, end if end - b < EDGE_S else b, why) for a, b, why in here]
        else:
            continue  # a map's own effects stay under the music
        open_.append((at, end, ""))
    if not spans:
        return []
    may = [(a, b) for a, b, _ in _join(open_)]
    spans = _join(spans, GAP_S, may)
    total = _length(timeline, rate)
    # The music does not start, or come back, for a moment at either end of the film.
    if spans[0][0] < GAP_S and any(a <= 1e-3 and b >= spans[0][0] - 1e-3 for a, b in may):
        spans[0] = (0.0, *spans[0][1:])
    if total - spans[-1][1] < GAP_S and any(a <= spans[-1][1] + 1e-3 and b >= total - 1e-3 for a, b in may):
        spans[-1] = (spans[-1][0], total, spans[-1][2])
    return spans


def _length(timeline: dict, rate: Fraction) -> float:
    return max((float(frames_to_seconds(i["at"] + i["frames"], rate)) for i in main_track(timeline)["items"]), default=0.0)


def music_spans(timeline: dict, rate: Fraction) -> list[Span]:
    """Where a song is placed at all."""
    items = [i for t in visible_tracks(timeline, "audio") if t.get("role") == "music" for i in t.get("items", []) if not i.get("mute")]
    return _join((float(frames_to_seconds(i["at"], rate)), float(frames_to_seconds(i["at"] + i["frames"], rate)), "music") for i in items)


def ramp(spans: list[Span], count: int, start: float, per_second: int, rise: float, fall: float) -> np.ndarray:
    """1 inside the spans and 0 outside, with a smooth rise that ends at each start and a fall after each end."""
    out = np.zeros(count, np.float32)
    for a, b, _ in spans:
        points = [(a - rise - start) * per_second, (a - start) * per_second, (b - start) * per_second, (b + fall - start) * per_second]
        low, high = max(0, int(points[0])), min(count, int(points[3]) + 2)
        if low < high:
            shape = np.interp(np.arange(low, high), points, [0, 1, 1, 0]).astype(np.float32)
            out[low:high] = np.maximum(out[low:high], shape)
    return out * out * (3 - 2 * out)


def _silent(spans: list[Span], total: float) -> list[Span]:
    """Where the music is fully off: the leading stretches without their overlaps."""
    out = []
    for a, b, why in spans:
        late, early = MUSIC_LATE_S if a > 1e-3 else 0.0, MUSIC_EARLY_S if b < total - 1e-3 else 0.0
        share = min(1.0, (b - a) / (late + early)) if late + early else 0.0
        out.append((a + late * share, b - early * share, why))
    return out


def gains(canvas, timeline: dict, first: int, count: int, per_second: int) -> Optional[tuple[np.ndarray, np.ndarray, list[Span]]]:
    """``(camera gain, music gain, where the camera leads)`` for ``count`` samples, or None without music."""
    songs = music_spans(timeline, canvas.rate)
    if not songs:
        return None
    spans = leads(canvas, timeline)
    start = float(frames_to_seconds(first, canvas.rate))
    total = _length(timeline, canvas.rate)
    music = 1 - ramp(_silent(spans, total), count, start, per_second, MUSIC_OUT_S, MUSIC_IN_S)
    # Without a song the camera is all there is to hear.  A moment too short for
    # the fade, or the end of the film itself, must not make it swell.
    ends = [0.0, *(min(edge, total) for a, b, _ in songs for edge in (a, b)), total]
    alone = [(a, b, "no music") for a, b in zip(ends[::2], ends[1::2]) if b - a >= CAMERA_IN_S]
    camera = ramp(_join([*spans, *alone]), count, start, per_second, CAMERA_IN_S, CAMERA_OUT_S)
    return 10 ** (UNDER_DB * (1 - camera) / 20), music, spans


def report(canvas, timeline: dict, first: int, last: int) -> list[dict]:
    """Where the music is off and why, in seconds of the film, for frames ``[first, last)``."""
    if not music_spans(timeline, canvas.rate):
        return []
    start, end = (float(frames_to_seconds(f, canvas.rate)) for f in (first, last))
    return [{"from": round(a, 2), "to": round(b, 2), "why": why} for a, b, why in leads(canvas, timeline) if b > start and a < end]
