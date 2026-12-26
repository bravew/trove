"""Sync two or more cameras by sound, checked two ways.

Sign convention. This is the only place in the code that defines it::

    group_time = offset_s + file_time / (1 + drift_ppm / 1e6)

``file_time`` is seconds from the start of a camera's file. ``group_time`` is
seconds on the reference recording, the longest one in its group.

* ``offset_s`` is positive when the camera started later than the reference.
* ``drift_ppm`` is positive when the camera's clock runs fast: in one reference
  second its file advances ``1 + drift_ppm / 1e6`` seconds.

A recording is ``verified`` only when two methods agree: GCC-PHAT (here, each
window searched across the whole reference) and trove-ffmpeg's ``sync.py``
(loudness envelope, excerpts chosen from capture time). Neither is given the
other's answer. Anything else is ``unsynced`` until the user gives an anchor.
Nothing may cut to an unsynced camera: use :func:`map_source_time`.
"""
from __future__ import annotations

import math
import tempfile
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image

from . import decode
from .common import Job, RoughCutError, fraction_from_float, frac_str, job_from_args, parse_fraction, parse_rate, parse_time_value, read_json, write_json
from .preview import engine
from .sheets import CELL, Strip, clock_label, picture_source, to_image, viewing_filters, write_sheets
from .timeline import load_media, media_index, validate_sync

RATE = 8000
BAND_HZ = (100.0, 3500.0)

MIN_OVERLAP_S = 30.0
WINDOW_MAX_S = 30.0
RIVAL_GUARD_S = 0.1          # a second match further than this from the best is a rival
CLEAR_RATIO = 1.4            # best match over the best rival
CLEAR_STRENGTH = 8.0         # best match over the rms of everything else
CLUSTER_S = 1.0
WINDOW_RESIDUAL_S = 0.06     # windows may scatter this far: sound needs 87 ms to cross 30 m
METHOD_TOLERANCE_S = 0.05
DRIFT_SPAN_S = 120.0         # shorter than this, drift cannot be told from noise
MAX_DRIFT_PPM = 200.0

ENGINE_CONFIDENCE = 0.5
ENGINE_EXCERPT_S = 90.0
ENGINE_SLACK_S = 240.0       # how far capture time may be off before the whole reference is searched
ENGINE_TILE_S = 600.0

ANCHOR_SPAN_S = 300.0        # anchors closer than this cannot fix drift
ANCHOR_AGREE_S = 0.5
MAX_ANCHOR_DRIFT_PPM = 500.0

SILENT_RMS = 1e-4


# ── the transform ────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Clock:
    """``parent_time = offset + time / rate``, with ``rate = 1 + drift``."""

    offset: float = 0.0
    rate: float = 1.0

    @property
    def drift_ppm(self) -> float:
        return (self.rate - 1.0) * 1e6

    def to_parent(self, time: float) -> float:
        return self.offset + time / self.rate

    def inverse(self) -> "Clock":
        return Clock(-self.offset * self.rate, 1.0 / self.rate)

    def within(self, outer: "Clock") -> "Clock":
        """This clock is relative to a parent that itself has ``outer``."""
        return Clock(outer.offset + self.offset / outer.rate, self.rate * outer.rate)


def _recording_entries(sync: dict) -> dict[str, dict]:
    return {r["media"]: r for camera in sync.get("cameras", []) for r in camera.get("recordings") or []}


def map_source_time(sync: dict, from_media: str, seconds: Fraction | str | int, to_media: str) -> Fraction:
    """The moment ``seconds`` into ``from_media``, as source time in ``to_media``.

    Raises :class:`RoughCutError` when either file is unsynced, the two do not
    share a clock, or ``to_media`` was not recording at that moment.
    """
    seconds = parse_fraction(seconds)
    if from_media == to_media:
        return seconds
    shift, scale = clock_between(sync, from_media, to_media)
    mapped = shift + seconds * scale
    duration = _recording_entries(sync)[to_media].get("duration")
    if mapped < 0 or (duration and mapped >= parse_fraction(duration)):
        raise RoughCutError(f"{to_media} was not recording at that moment")
    return mapped


def clock_between(sync: dict, from_media: str, to_media: str) -> tuple[Fraction, Fraction]:
    """``(shift, scale)`` with ``to_time = shift + from_time * scale``.

    Says nothing about whether ``to_media`` was recording then; a caller that
    needs one moment uses :func:`map_source_time`.
    """
    if from_media == to_media:
        return Fraction(0), Fraction(1)
    entries = _recording_entries(validate_sync(sync))
    pair = []
    for media_id in (from_media, to_media):
        entry = entries.get(media_id)
        if entry is None or entry.get("status") not in ("verified", "user-set") or entry.get("offset_s") is None:
            raise RoughCutError(f"{media_id} is not synced, so nothing may cut to or from it; run sync or give an anchor")
        pair.append(entry)
    source, target = pair
    if source.get("group") != target.get("group"):
        raise RoughCutError(f"{from_media} and {to_media} were not synced to each other; give an anchor between them")

    def clock(entry: dict) -> tuple[Fraction, Fraction]:
        return parse_fraction(entry["offset_s"]), 1 + Fraction(str(entry.get("drift_ppm") or 0)) / 1_000_000

    offset_from, rate_from = clock(source)
    offset_to, rate_to = clock(target)
    return (offset_from - offset_to) * rate_to, rate_to / rate_from


def map_programme_frame(sync: dict, item: dict, frame: int, rate: Fraction, to_media: str) -> Fraction:
    """Source time in ``to_media`` for programme ``frame`` of the shot ``item``."""
    if not item["at"] <= frame < item["at"] + item["frames"]:
        raise RoughCutError(f"frame {frame} is outside shot {item.get('id')}")
    source = parse_fraction(item.get("in") or "0/1") + Fraction(frame - item["at"]) / rate
    return map_source_time(sync, item["media"], source, to_media)


# ── recordings ───────────────────────────────────────────────────────────────

@dataclass
class Recording:
    """One continuous recording: a file, or the chapters of a split recording."""

    camera: str
    parts: list[tuple[dict, float]]          # media entry, start within the recording
    duration: float
    captured: Optional[float]
    label: str = ""

    @property
    def key(self) -> str:
        return self.parts[0][0]["id"]


def _capture_seconds(entry: dict) -> Optional[float]:
    captured = entry.get("captured") or {}
    text = captured.get("utc") or captured.get("local")
    if not text:
        return None
    try:
        value = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).timestamp()


def collect_recordings(media_doc: dict, cameras: Optional[dict[str, str]] = None) -> list[Recording]:
    """Video files by camera. ``cameras`` maps media ids to a camera name."""
    cameras = cameras or {}
    groups: OrderedDict[tuple[str, str], list[dict]] = OrderedDict()
    for entry in media_doc.get("files", []):
        if entry.get("kind") != "video" or entry.get("has_audio") is False:
            continue
        camera = cameras.get(entry["id"]) or entry.get("device") or "unknown"
        chapter_of = entry.get("recording") if entry.get("split_total") else None
        groups.setdefault((camera, chapter_of or entry["id"]), []).append(entry)
    recordings = []
    for (camera, _), entries in groups.items():
        entries.sort(key=lambda e: e.get("split_index") or 0)
        parts, start = [], 0.0
        for entry in entries:
            parts.append((entry, start))
            start += float(parse_fraction(entry["duration"]))
        recordings.append(Recording(camera, parts, start, _capture_seconds(entries[0])))

    # Two files of "one camera" that run at the same time come from two cameras
    # of the same model.
    lanes: dict[str, list[list[Recording]]] = {}
    for recording in sorted((r for r in recordings if r.captured is not None), key=lambda r: r.captured):
        own = lanes.setdefault(recording.camera, [])
        lane = next((l for l in own if l[-1].captured + l[-1].duration <= recording.captured + 5), None)
        if lane is None:
            lane = []
            own.append(lane)
        lane.append(recording)
    for camera, own in lanes.items():
        for number, lane in enumerate(own[1:], start=2):
            for recording in lane:
                recording.camera = f"{camera}-{number}"

    for index, camera in enumerate(sorted({r.camera for r in recordings})):
        label = chr(ord("A") + index) if index < 26 else f"C{index + 1}"
        for recording in recordings:
            if recording.camera == camera:
                recording.label = label
    return sorted(recordings, key=lambda r: (r.label, r.captured or 0.0, r.key))


class Sound:
    """Mono low-rate sound, read only as asked; whole files are kept for a while."""

    def __init__(self, job: Job, job_doc: dict):
        self.job, self.job_doc = job, job_doc
        self._whole: OrderedDict[str, np.ndarray] = OrderedDict()

    def read(self, recording: Recording, start: float, duration: float) -> np.ndarray:
        cached = self._whole.get(recording.key)
        first, count = round(start * RATE), round(duration * RATE)
        if cached is not None:
            return cached[first:first + count]
        out = np.zeros(count, dtype=np.float32)
        for entry, at in recording.parts:
            length = float(parse_fraction(entry["duration"]))
            low, high = max(start, at), min(start + duration, at + length)
            if high - low <= 0:
                continue
            path = self.job.media_path(entry["path"], self.job_doc)
            data = decode.read_sound(path, low - at, high - low, RATE, 1)[:, 0]
            position = round((low - start) * RATE)
            data = data[: max(0, count - position)]
            room = max(0, count - position)
            out[position:position + min(len(data), room)] = data[:room]
        return out

    def whole(self, recording: Recording) -> np.ndarray:
        if recording.key not in self._whole:
            self._whole[recording.key] = self.read(recording, 0.0, recording.duration)
            while len(self._whole) > 3:
                self._whole.popitem(last=False)
        self._whole.move_to_end(recording.key)
        return self._whole[recording.key]


# ── method two: GCC-PHAT ─────────────────────────────────────────────────────

@dataclass
class Match:
    time: float          # seconds into the reference where the window starts
    ratio: float
    strength: float

    @property
    def clear(self) -> bool:
        return self.ratio >= CLEAR_RATIO and self.strength >= CLEAR_STRENGTH


def phat_search(reference: np.ndarray, window: np.ndarray) -> Match:
    """Find ``window`` anywhere inside ``reference``, and its best rival."""
    length = len(window)
    count = len(reference) - length + 1
    if count < 1 or length < RATE or float(np.sqrt(np.mean(np.square(window)))) < SILENT_RMS:
        return Match(0.0, 1.0, 0.0)
    nfft = 1 << max(18, (4 * length - 1).bit_length())
    step = nfft - length + 1
    guard = int(RIVAL_GUARD_S * RATE)
    spectrum = np.conj(np.fft.rfft(window, nfft))
    frequency = np.fft.rfftfreq(nfft, 1.0 / RATE)
    band = (frequency >= BAND_HZ[0]) & (frequency <= BAND_HZ[1])
    peaks: list[tuple[float, float]] = []
    squares, seen = 0.0, 0
    for start in range(0, count, step):
        cross = np.fft.rfft(reference[start:start + nfft], nfft) * spectrum
        magnitude = np.abs(cross)
        cross = np.where(band & (magnitude > 0), cross / np.maximum(magnitude, 1e-20), 0)
        correlation = np.abs(np.fft.irfft(cross, nfft)[: min(step, count - start)])
        squares += float(np.sum(np.square(correlation, dtype=np.float64)))
        seen += len(correlation)
        for _ in range(3):
            index = int(np.argmax(correlation))
            value = float(correlation[index])
            if value <= 0:
                break
            shift = 0.0
            if 0 < index < len(correlation) - 1:
                left, right = float(correlation[index - 1]), float(correlation[index + 1])
                bend = left - 2 * value + right
                shift = 0.5 * (left - right) / bend if bend < 0 else 0.0
            peaks.append((value, start + index + shift))
            correlation[max(0, index - guard): index + guard + 1] = 0
    if not peaks:
        return Match(0.0, 1.0, 0.0)
    best, where = max(peaks)
    rival = max((value for value, lag in peaks if abs(lag - where) > guard), default=0.0)
    noise = math.sqrt(squares / seen)
    return Match(where / RATE, best / rival if rival else 99.0, best / noise if noise else 0.0)


def _activity(sound: np.ndarray) -> float:
    block = RATE // 20
    usable = sound[: len(sound) // block * block].reshape(-1, block)
    if not len(usable):
        return 0.0
    return float(np.std(np.log(np.sqrt(np.mean(np.square(usable), axis=1)) + 1e-4)))


@dataclass
class Line:
    """``reference_time - file_time = intercept + slope * file_time``."""

    intercept: float
    slope: float
    low: float           # overlap, in the other recording's time
    high: float
    points: list[tuple[float, float, float]] = field(default_factory=list)   # centre, offset, ratio

    def at(self, time: float) -> float:
        return self.intercept + self.slope * time

    @property
    def clock(self) -> Clock:
        return Clock(self.intercept, 1.0 / (1.0 + self.slope))


class NoSync(Exception):
    """Why a pair could not be synced, in words for the user."""


def method_two(sound: Sound, reference: Recording, other: Recording) -> Line:
    whole = sound.whole(reference)
    probe = min(WINDOW_MAX_S, max(8.0, other.duration / 3))
    count = max(3, min(10, math.ceil(other.duration / 90)))
    found: list[tuple[float, float]] = []      # probe start, offset
    for index in range(count):
        start = (other.duration - probe) * index / (count - 1)
        match = phat_search(whole, sound.read(other, start, probe))
        if match.clear:
            found.append((start, match.time - start))
    if not found:
        raise NoSync("no part of the sound has one clear match; it may be silent, repetitive or not the same event")
    clusters = [[b for b in found if abs(b[1] - a[1]) <= CLUSTER_S] for a in found]
    winner = max(clusters, key=len)
    offset = float(np.median([b[1] for b in winner]))
    if any(abs(b[1] - offset) > CLUSTER_S for b in found):
        raise NoSync("different parts of the sound match at different offsets, as repeated music or calls would")

    low, high = max(0.0, -offset), min(other.duration, reference.duration - offset)
    if high - low < MIN_OVERLAP_S:
        raise NoSync(f"the two share less than {MIN_OVERLAP_S:.0f} seconds of sound")
    zone = (high - low) / 3
    length = min(WINDOW_MAX_S, max(8.0, zone * 0.6))
    points = []
    for number, name in enumerate(("early", "middle", "late")):
        starts = [low + zone * number + (zone - length) * f for f in (0.2, 0.5, 0.8)]
        start = max(starts, key=lambda s: _activity(sound.read(other, s, length)))
        match = phat_search(whole, sound.read(other, start, length))
        if not match.clear:
            raise NoSync(f"the {name} window has no single clear match")
        points.append((start + length / 2, match.time - start, match.ratio))

    centres = np.array([p[0] for p in points])
    offsets = np.array([p[1] for p in points])
    if centres[-1] - centres[0] >= DRIFT_SPAN_S:
        slope, intercept = (float(v) for v in np.polyfit(centres, offsets, 1))
    else:
        slope, intercept = 0.0, float(np.median(offsets))
    worst = float(np.max(np.abs(offsets - (intercept + slope * centres))))
    limit = WINDOW_RESIDUAL_S if slope else METHOD_TOLERANCE_S
    if worst > limit or abs(slope) * 1e6 > MAX_DRIFT_PPM:
        raise NoSync("the early, middle and late windows disagree")
    return Line(intercept, slope, low, high, points)


# ── method one: trove-ffmpeg sync.py ─────────────────────────────────────────

class EngineCheck:
    """Offsets from the engine on excerpts. Offset is reference minus file time."""

    def __init__(self, sound: Sound, reference: Recording, other: Recording, folder: Path):
        self.sound, self.reference, self.other, self.folder = sound, reference, other, folder

    def measure(self, start: float, length: float, ref_low: float, ref_high: float) -> tuple[float, float]:
        ref_low, ref_high = max(0.0, ref_low), min(self.reference.duration, ref_high)
        if ref_high - ref_low < length / 2:
            return 0.0, 0.0
        first, second = self.folder / "reference.wav", self.folder / "other.wav"
        decode.write_wav(first, self.sound.read(self.reference, ref_low, ref_high - ref_low)[:, None], RATE)
        decode.write_wav(second, self.sound.read(self.other, start, length)[:, None], RATE)
        span = ref_high - ref_low
        result = engine("sync.py", [str(first), str(second), "--max-offset", f"{span:.1f}",
                                    "--analyze-seconds", f"{min(900.0, span + 1):.1f}"], "the sound check")
        if "offset_seconds" not in result:
            raise RoughCutError("trove-ffmpeg/sync.py returned no offset")
        return ref_low + float(result["offset_seconds"]) - start, float(result.get("confidence") or 0.0)

    def overlap(self, offset: float) -> tuple[float, float]:
        return max(0.0, -offset), min(self.other.duration, self.reference.duration - offset)

    def first(self) -> tuple[float, float, float]:
        """``(excerpt centre, offset, confidence)``, found without method two."""
        length = min(ENGINE_EXCERPT_S, self.other.duration, self.reference.duration)
        if self.reference.captured is not None and self.other.captured is not None:
            gap = self.other.captured - self.reference.captured
            # As recorded, then as if one camera was set to another time zone.
            for hours in sorted(range(-14, 15), key=abs):
                low, high = self.overlap(gap + hours * 3600)
                if high - low < MIN_OVERLAP_S:
                    continue
                size = min(length, high - low)
                start = low + min(30.0, (high - low - size) / 2)
                centre = gap + hours * 3600 + start
                offset, confidence = self.measure(start, size, centre - ENGINE_SLACK_S, centre + size + ENGINE_SLACK_S)
                if confidence >= ENGINE_CONFIDENCE:
                    return start + size / 2, offset, confidence
        # Capture time led nowhere: try the whole reference.
        step = ENGINE_TILE_S - length
        tiles = max(1, math.ceil((self.reference.duration - length) / step))
        for fraction in (0.5, 0.0, 1.0):
            start = (self.other.duration - length) * fraction
            found = [self.measure(start, length, i * step, i * step + ENGINE_TILE_S) for i in range(tiles)]
            good = [f for f in found if f[1] >= ENGINE_CONFIDENCE]
            if good:
                offset, confidence = max(good, key=lambda f: f[1])
                if any(abs(f[0] - offset) > ANCHOR_AGREE_S for f in good):
                    raise NoSync("the second method found two different matches")
                return start + length / 2, offset, confidence
        raise NoSync("the second method (trove-ffmpeg sync.py) found no confident match")

    def run(self) -> list[tuple[float, float, float]]:
        centre, offset, confidence = self.first()
        points = [(centre, offset, confidence)]
        low, high = self.overlap(offset)
        if high - low >= DRIFT_SPAN_S:
            # A second excerpt far from the first, so drift is checked too.
            size = min(ENGINE_EXCERPT_S, (high - low) / 2)
            start = high - size if centre < (low + high) / 2 else low
            at = start + offset
            other_offset, other_confidence = self.measure(start, size, at - 30, at + size + 30)
            if other_confidence < ENGINE_CONFIDENCE:
                raise NoSync("the second method found no confident match further along")
            points.append((start + size / 2, other_offset, other_confidence))
        return points


def measure_pair(sound: Sound, reference: Recording, other: Recording) -> tuple[Clock, dict]:
    """``other``'s clock relative to ``reference``, or :class:`NoSync`."""
    if min(reference.duration, other.duration) < MIN_OVERLAP_S:
        raise NoSync(f"shorter than {MIN_OVERLAP_S:.0f} seconds, which is too little to check")
    line = method_two(sound, reference, other)
    with tempfile.TemporaryDirectory(prefix="roughcut-sync-") as folder:
        points = EngineCheck(sound, reference, other, Path(folder)).run()
    difference = max(abs(offset - line.at(centre)) for centre, offset, _ in points)
    if difference > METHOD_TOLERANCE_S:
        raise NoSync(f"the two methods disagree by {difference:.2f} seconds")
    return line.clock, {
        "overlap_s": round(line.high - line.low, 1),
        "windows_offset_s": [round(p[1], 3) for p in line.points],
        "window_match_ratio": [round(min(p[2], 99.0), 1) for p in line.points],
        "engine_confidence": [round(p[2], 2) for p in points],
        "methods_differ_s": round(difference, 3),
    }


# ── anchors ──────────────────────────────────────────────────────────────────

def _find(recordings: list[Recording], name: str) -> tuple[Recording, dict, float]:
    """A recording named by media id, camera letter or camera name."""
    wanted = name.strip()
    for recording in recordings:
        for entry, at in recording.parts:
            if entry["id"] == wanted:
                return recording, entry, at
    own = [r for r in recordings if wanted.upper() == r.label or wanted == r.camera]
    if len(own) == 1:
        return own[0], own[0].parts[0][0], 0.0
    if own:
        names = ", ".join(e["id"] for r in own for e, _ in r.parts)
        raise RoughCutError(f"camera {wanted} has more than one file; name the file in the anchor: {names}")
    known = ", ".join(sorted({f"{r.label} ({r.camera})" for r in recordings}))
    raise RoughCutError(f"no camera or file {wanted!r}; cameras are {known}")


def parse_anchor(text: str, recordings: list[Recording]) -> dict:
    """``A=12:03.4,B=14:10.9``: the same moment as seen in two files."""
    sides = [part.split("=", 1) for part in text.split(",")]
    if len(sides) != 2 or any(len(side) != 2 for side in sides):
        raise RoughCutError(f"an anchor names one moment in two cameras, such as A=12:03.4,B=14:10.9; got {text!r}")
    anchor, seen = {}, []
    for key, (name, value) in zip(("a", "b"), sides):
        recording, entry, _ = _find(recordings, name)
        try:
            time = parse_time_value(value, parse_rate(entry.get("rate") or "30/1"))
        except ValueError as exc:
            raise RoughCutError(f"anchor {text!r}: {exc}") from exc
        if time > parse_fraction(entry["duration"]):
            raise RoughCutError(f"anchor {text!r}: {value} is past the end of {entry['id']}")
        anchor[key] = {"media": entry["id"], "time_s": frac_str(time)}
        seen.append(recording.camera)
    if seen[0] == seen[1]:
        raise RoughCutError(f"anchor {text!r} names the same camera twice")
    return anchor


def anchor_clocks(anchors: list[dict], recordings: list[Recording]) -> list[tuple[Recording, Recording, Clock, str]]:
    """One clock per pair of recordings the user tied together."""
    pairs: dict[tuple[str, str], list[tuple[float, float]]] = {}
    found: dict[str, Recording] = {}
    for anchor in anchors:
        sides = []
        for key in ("a", "b"):
            recording, _, at = _find(recordings, anchor[key]["media"])
            found[recording.key] = recording
            sides.append((recording.key, at + float(parse_fraction(anchor[key]["time_s"]))))
        first, second = sorted(sides)
        pairs.setdefault((first[0], second[0]), []).append((first[1], second[1]))
    out = []
    for (parent, child), moments in pairs.items():
        parent_times = np.array([m[0] for m in moments])
        times = np.array([m[1] for m in moments])
        offsets = parent_times - times
        if len(moments) > 1 and float(np.ptp(times)) >= ANCHOR_SPAN_S:
            slope, intercept = (float(v) for v in np.polyfit(times, parent_times, 1))
            clock = Clock(intercept, 1.0 / slope) if slope > 0 else None
            if clock is None or abs(clock.drift_ppm) > MAX_ANCHOR_DRIFT_PPM:
                raise RoughCutError(f"the anchors between {parent} and {child} disagree too much to be clock drift; check the times")
            note = "offset and drift from your anchors"
        else:
            if float(np.ptp(offsets)) > ANCHOR_AGREE_S:
                raise RoughCutError(f"the anchors between {parent} and {child} disagree; check the times, or use --clear-anchors")
            clock = Clock(float(np.mean(offsets)), 1.0)
            note = "offset from your anchor; drift needs a second anchor at least 5 minutes later"
        out.append((found[parent], found[child], clock, note))
    return out


# ── putting recordings on shared clocks ──────────────────────────────────────

@dataclass
class Placed:
    group: int
    clock: Clock
    status: str
    note: str = ""
    check: Optional[dict] = None


def _nearness(a: Recording, b: Recording) -> tuple[int, float]:
    """How likely the two overlap, going by capture time. Smaller is likelier."""
    if a.captured is None or b.captured is None:
        return (2, 0.0)

    def gap(shift: float) -> float:
        return max(0.0, a.captured - (b.captured + shift + b.duration), (b.captured + shift) - (a.captured + a.duration))

    if gap(0.0) <= 900:
        return (0, gap(0.0))
    hours = min(range(-14, 15), key=lambda h: (gap(h * 3600.0), abs(h)))
    return (1, gap(hours * 3600.0)) if gap(hours * 3600.0) <= 900 else (3, gap(0.0))


def place(recordings: list[Recording], anchors: list[dict], sound: Sound) -> tuple[dict[str, Placed], dict[str, str]]:
    """``(placed by recording key, reason by key for the rest)``."""
    by_key = {r.key: r for r in recordings}
    # Anchored recordings move together.  Each keeps a clock to its cluster's root.
    cluster: dict[str, str] = {r.key: r.key for r in recordings}
    inside: dict[str, tuple[Clock, str]] = {r.key: (Clock(), "") for r in recordings}
    for parent, child, clock, note in anchor_clocks(anchors, recordings):
        keep, move = cluster[parent.key], cluster[child.key]
        child_in_keep = clock.within(inside[parent.key][0])
        if keep == move:
            if abs(child_in_keep.offset - inside[child.key][0].offset) > ANCHOR_AGREE_S:
                raise RoughCutError("your anchors contradict each other; check them, or use --clear-anchors")
            continue
        shift = inside[child.key][0].inverse().within(child_in_keep)     # old root of the moved cluster -> kept root
        for key in [k for k, v in cluster.items() if v == move]:
            cluster[key] = keep
            inside[key] = (inside[key][0].within(shift), note)

    placed: dict[str, Placed] = {}
    reasons: dict[str, tuple[tuple[int, float], str]] = {}
    tried: set[tuple[str, str]] = set()
    group = 0
    roots: dict[int, str] = {}

    def add_cluster(member: str, clock_of_member: Clock, status: str, note: str, check: Optional[dict]) -> None:
        """Place every recording anchored to ``member``."""
        root_clock = inside[member][0].inverse().within(clock_of_member)
        for key, root in cluster.items():
            if root != cluster[member]:
                continue
            if key == member:
                placed[key] = Placed(group, clock_of_member, status, note, check)
            else:
                placed[key] = Placed(group, inside[key][0].within(root_clock), "user-set", inside[key][1])

    order = sorted(recordings, key=lambda r: (-r.duration, r.key))
    for root in order:
        if root.key in placed:
            continue
        group += 1
        roots[group] = root.key
        add_cluster(root.key, Clock(), "verified", "", None)
        while True:
            pairs = [
                (_nearness(by_key[s], u), -by_key[s].duration, s, u.key)
                for s, p in placed.items() if p.group == group
                for u in order
                if u.key not in placed and u.camera != by_key[s].camera and (s, u.key) not in tried
                and _nearness(by_key[s], u)[0] < 3
            ]
            if not pairs:
                break
            near, _, known, new = min(pairs)
            tried.add((known, new))
            a, b = by_key[known], by_key[new]
            reference, other = (a, b) if a.duration >= b.duration else (b, a)
            try:
                clock, check = measure_pair(sound, reference, other)
            except NoSync as exc:
                if new not in reasons or near < reasons[new][0]:
                    reasons[new] = (near, str(exc))
                continue
            if reference is not a:
                clock = clock.inverse()
            status = "user-set" if placed[known].status == "user-set" else "verified"
            note = _capture_note(a, b, clock)
            add_cluster(new, clock.within(placed[known].clock), status, note, check)

    # A recording with no other camera beside it is not synced to anything.
    for number in range(1, group + 1):
        members = [k for k, p in placed.items() if p.group == number]
        if len({by_key[k].camera for k in members}) < 2:
            for key in members:
                del placed[key]
        else:
            if not any(placed[k].status == "verified" for k in members if k != roots[number]):
                placed[roots[number]].status = "user-set"
    missing = {r.key: reasons.get(r.key, ((9, 0.0), "no other camera's sound could be matched to it"))[1]
               for r in recordings if r.key not in placed}
    return placed, missing


def _capture_note(a: Recording, b: Recording, clock: Clock) -> str:
    if a.captured is None or b.captured is None:
        return ""
    error = (b.captured - a.captured) - clock.offset
    return f"capture times were {abs(error):.0f} s apart from what the sound shows" if abs(error) >= 3 else ""


# ── sync.json ────────────────────────────────────────────────────────────────

def build_sync(recordings: list[Recording], placed: dict[str, Placed], missing: dict[str, str], anchors: list[dict]) -> dict:
    cameras = []
    for label in sorted({r.label for r in recordings}):
        own = [r for r in recordings if r.label == label]
        entries = []
        for recording in own:
            state = placed.get(recording.key)
            for entry, at in recording.parts:
                item = {"media": entry["id"], "duration": entry["duration"], "status": "unsynced", "offset_s": None}
                if state is None:
                    item["reason"] = missing[recording.key]
                else:
                    item.update({
                        "status": state.status,
                        "offset_s": frac_str(fraction_from_float(state.clock.to_parent(at))),
                        "drift_ppm": round(state.clock.drift_ppm, 2),
                        "group": state.group,
                    })
                    if state.note:
                        item["note"] = state.note
                    if state.check:
                        item["check"] = state.check
                entries.append(item)
        states = {e["status"] for e in entries}
        status = "unsynced" if "unsynced" in states else "user-set" if "user-set" in states else "verified"
        usable = status != "unsynced"
        cameras.append({
            "id": own[0].camera, "label": label, "status": status,
            "offset_s": entries[0]["offset_s"] if usable else None,
            "drift_ppm": entries[0].get("drift_ppm") if usable else None,
            "recordings": entries,
        })
    return {"schema": 1, "cameras": cameras, "anchors": anchors}


# ── the sheet a person checks ────────────────────────────────────────────────

SHEET_STEPS = (-0.2, 0.0, 0.2)


def _sharpest(sound: np.ndarray) -> float:
    """Seconds of the most sudden sound, such as a hit or a clap."""
    block = RATE // 100
    usable = sound[: len(sound) // block * block].reshape(-1, block)
    if len(usable) < 3:
        return len(sound) / RATE / 2
    level = np.sqrt(np.mean(np.square(usable), axis=1))
    before = np.convolve(level, np.ones(20) / 20)[: len(level)]
    rise = level - np.concatenate([[before[0]], before[:-1]])
    return float(np.argmax(rise[1:]) + 1) * block / RATE


def _frame(job: Job, job_doc: dict, entry: dict, time: float) -> Optional[Image.Image]:
    try:
        original = job.media_path(entry["path"], job_doc)
        source = picture_source(job, entry, job_doc)
        filters, _ = viewing_filters(entry, source, original, job_doc.get("viewing_lut"))
        size = decode.fit(decode.display_size(decode.probe(source)), CELL[0])
        for _, frame in decode.read_frames(source, size, filters=filters, start=time, duration=1.0):
            return to_image(frame, int(entry.get("rotate_fix") or 0))
    except RoughCutError:
        return None
    return None


def sync_sheets(job: Job, job_doc: dict, recordings: list[Recording], placed: dict[str, Placed], sound: Sound) -> list[str]:
    """All cameras side by side at three shared moments, one column per camera."""
    for old in job.sheets_dir.glob("sync-*.jpg"):
        old.unlink()
    written: list[str] = []
    for group in sorted({p.group for p in placed.values()}):
        members = [r for r in recordings if r.key in placed and placed[r.key].group == group]
        columns = sorted({r.label for r in members})[:8]
        spans = [(placed[r.key].clock.to_parent(0.0), placed[r.key].clock.to_parent(r.duration), r) for r in members]
        edges = sorted({edge for low, high, _ in spans for edge in (low, high)})
        pieces = []
        for low, high in zip(edges, edges[1:]):
            here = [r for a, b, r in spans if a <= low and b >= high]
            if len({r.label for r in here}) >= 2 and high - low > 2:
                pieces.append((len({r.label for r in here}), low, high))
        if not pieces:
            continue
        most = max(p[0] for p in pieces)
        shared = [(low, high) for count, low, high in pieces if count == most]
        total = sum(high - low for low, high in shared)
        strips = []
        for number in range(3):
            # The third of the shared time to look in, then its most sudden sound.
            position = total * (number + 0.5) / 3
            for low, high in shared:
                if position <= high - low:
                    break
                position -= high - low
            start = max(low, low + position - 30)
            listener = next(r for a, b, r in spans if a <= low and b >= high)    # covers the whole piece
            heard = sound.read(listener, placed[listener.key].clock.inverse().to_parent(start), min(high - start, 60.0))
            moment = start + _sharpest(heard)
            strip = Strip(f"moment {number + 1}", f"reference time {clock_label(moment)}  group {group}")
            for step in SHEET_STEPS:
                for label in columns:
                    picture, text = None, "not recording"
                    for low_r, high_r, recording in spans:
                        if recording.label != label or not low_r <= moment + step < high_r:
                            continue
                        local = placed[recording.key].clock.inverse().to_parent(moment + step)
                        entry, at = next((e, a) for e, a in reversed(recording.parts) if a <= local)
                        picture = _frame(job, job_doc, entry, local - at)
                        text = f"{entry['id']} {clock_label(local - at)}"
                        break
                    strip.cells.append((f"{label}  {step:+.1f} s  {text}", picture or Image.new("RGB", CELL, (60, 60, 64)), None))
            strips.append(strip)
        where = write_sheets(strips, job.sheets_dir, f"sync-g{group}", len(columns))
        written.extend(sorted({name for pages in where.values() for name, _, _ in pages}))
    return written


# ── the command ──────────────────────────────────────────────────────────────

def _camera_names(values: list[str]) -> dict[str, str]:
    names: dict[str, str] = {}
    for value in values:
        name, _, ids = value.partition("=")
        if not name.strip() or not ids.strip():
            raise RoughCutError(f"--camera takes a name and file ids, such as side=m003,m004; got {value!r}")
        names.update({media_id.strip(): name.strip() for media_id in ids.split(",")})
    return names


def run_sync_command(args) -> dict:
    job = job_from_args(args)
    job_doc = job.load()
    media = load_media(job.media_file)
    old = validate_sync(read_json(job.sync_file)) if job.sync_file.is_file() else {}
    cameras = dict(old.get("camera_names") or {})
    cameras.update(_camera_names(getattr(args, "camera", None) or []))
    unknown = sorted(set(cameras) - set(media_index(media)))
    if unknown:
        raise RoughCutError(f"no media with id {', '.join(unknown)}")
    recordings = collect_recordings(media, cameras)
    if len({r.camera for r in recordings}) < 2:
        raise RoughCutError(
            "sync needs video with sound from two cameras, and these files look like one. "
            "If two cameras of the same model were used, say which files are whose: --camera second=m003,m004"
        )

    anchors = [] if getattr(args, "clear_anchors", False) else list(old.get("anchors") or [])
    for text in getattr(args, "anchor", None) or []:
        anchor = parse_anchor(text, recordings)
        if anchor not in anchors:
            anchors.append(anchor)

    sound = Sound(job, job_doc)
    placed, missing = place(recordings, anchors, sound)
    document = build_sync(recordings, placed, missing, anchors)
    if cameras:
        document["camera_names"] = cameras
    validate_sync(document)
    write_json(job.sync_file, document)
    sheets = sync_sheets(job, job_doc, recordings, placed, sound)

    lines = []
    for camera in document["cameras"]:
        for item in camera["recordings"]:
            text = f"{camera['label']} {camera['id']} {item['media']}: {item['status']}"
            if item["offset_s"] is not None:
                text += f", offset {float(parse_fraction(item['offset_s'])):+.3f} s, drift {item['drift_ppm']:+.1f} ppm"
            extra = item.get("reason") or item.get("note")
            lines.append(text + (f" ({extra})" if extra else ""))
    result = {"command": "sync", "ok": True, "recordings": lines, "sheets": sheets}
    if missing:
        result["next"] = (
            "Unsynced files are never cut in. Find one moment both cameras saw and run: "
            "sync --anchor A=12:03.4,B=14:10.9 (two moments far apart also fix drift)."
        )
    elif sheets:
        result["next"] = "Open the sheets and check that each row shows the same moment in every column."
    return result
