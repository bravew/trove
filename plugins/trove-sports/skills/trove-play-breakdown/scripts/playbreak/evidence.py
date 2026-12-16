"""Import a reviewed evidence bundle and answer the portrait ``Evidence`` protocol.

A bundle is data only: one JSON manifest plus the JSON/CSV tracks it declares,
all inside the manifest's directory. Invalid supplied data raises
``EvidenceError``; absent optional data is listed by ``Bundle.report()``.
references/tracking.md documents the format.
"""
from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import math
from bisect import bisect_right
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path, PurePosixPath, PureWindowsPath

import numpy as np

from .config import ConfigError, Project
from .media import probe
from .portrait import Event, Observation

# Required coordinate columns and default sample quality for each track.
TRACKS = {
    "ball": (("x", "y"), "raw"),
    "subjects": (("x", "y"), "raw"),
    "players": (("x", "y"), "estimate"),
    "flight": (("x", "y", "z"), "estimate"),
    # Optional per-frame court-to-image transform: court metres (length, width, 1) to native
    # pixels, row-major. Moving cameras need one per frame; it is interpolated like a track.
    "homography": (("h11", "h12", "h13", "h21", "h22", "h23", "h31", "h32", "h33"), "estimate"),
}
OPTIONAL = ("homography",)  # Never reported as missing.
NAMED = ("players", "subjects")  # One sparse series per subject ID.
COURT = ("players", "flight")  # Court metres; everything else is native pixels.
BALL = ("ball", "flight")  # Paths end at contacts and bounces.
QUALITIES = ("raw", "fitted", "estimate")  # Proposed routes belong to the storyboard.
REVIEWS = ("confirmed", "uncertain", "candidate", "rejected")
UNITS = {"m": 1.0, "cm": 0.01, "ft": 0.3048, "yd": 0.9144}
CALIBRATION = ("good", "fair", "poor", "invalid")  # The last two are never projected.
MAX_GAP = 8  # Frames; the same continuity limit as seeded tracking.
TOLERANCE = 0.25  # Frames a timestamp in seconds may sit off the native grid.
MAX_BYTES = 64 * 1024 * 1024
NEUTRAL = dict(evidence="Not confirmed in native footage.", consequence="Contact and outcome not confirmed.",
               uncertainty="Actor unknown.")
MANIFEST_KEYS = ("version", "source", "time", "court", "provenance", "tracks", "cuts", "bounces", "gaps",
                 "calibration", "events")
EVENT_KEYS = ("id", "possession", "order", "window", "t", "evidence", "actor", "review", "consequence",
              "uncertainty")

Span = tuple[Observation, ...]
Ranges = list[tuple[int, int]]  # Half-open native frames.


class EvidenceError(ConfigError):
    """Supplied evidence is invalid, as opposed to optional data being absent."""

    def __init__(self, errors: list[str] | str) -> None:
        self.errors = [errors] if isinstance(errors, str) else list(errors)
        more = f"; and {len(self.errors) - 8} more" if len(self.errors) > 8 else ""
        super().__init__("invalid evidence: " + "; ".join(self.errors[:8]) + more)

    def report(self) -> dict:
        return {"status": "invalid", "errors": list(self.errors)}


@dataclass(frozen=True)
class Bundle:
    events: dict[str, Event] = field(default_factory=dict)
    players: tuple[str, ...] = ()
    spans: dict[tuple[str, str], tuple[Span, ...]] = field(default_factory=dict)
    summary: dict = field(default_factory=lambda: {"status": "absent", "missing": ["manifest"],
                                                   "tracks": {}, "events": []})
    cuts: tuple[int, ...] = ()  # Sorted native frames where a new shot starts.

    def path(self, track: str, frame: int, subject: str = "") -> Span:
        spans = self.spans.get((track, subject), ())
        i = bisect_right(spans, frame, key=lambda span: span[0].frame) - 1
        return spans[i] if i >= 0 and frame <= spans[i][-1].frame else ()

    def point(self, track: str, frame: int, subject: str = "") -> tuple[float, ...] | None:
        span = self.path(track, frame, subject)
        if not span:
            return None
        i = bisect_right(span, frame, key=lambda o: o.frame) - 1
        a = span[i]
        if a.frame == frame:
            return a.point
        b = span[i + 1]
        u = (frame - a.frame) / (b.frame - a.frame)
        return tuple(x + (y - x) * u for x, y in zip(a.point, b.point))

    def report(self) -> dict:
        return copy.deepcopy(self.summary)


# ------------------------------------------------------------------ values and files
def _fail(where: str, message: str) -> EvidenceError:
    return EvidenceError(f"{where}: {message}")


def _mapping(value: object, where: str, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict:
    """Unknown keys are errors, so a misspelled gap or cut cannot be silently ignored."""
    if not isinstance(value, dict):
        raise _fail(where, "expected an object")
    missing = [k for k in required if k not in value]
    unknown = sorted(set(value) - set(required) - set(optional))
    if missing or unknown:
        raise _fail(where, ", ".join([f"missing {k}" for k in missing] + [f"unknown key {k}" for k in unknown]))
    return value


def _list(value: object, where: str) -> list:
    if not isinstance(value, list):
        raise _fail(where, "expected a list")
    return value


def _text(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _fail(where, "expected nonempty text")
    return value


def _number(value: object, where: str) -> float:
    if type(value) not in (int, float):
        raise _fail(where, "expected a number")
    try:
        number = float(value)
    except OverflowError:
        number = math.inf
    if not math.isfinite(number):
        raise _fail(where, "nonfinite value")
    return number


def _declared(base: Path, value: object, suffixes: tuple[str, ...], where: str) -> Path:
    """A regular file named relative to `base` that still lies inside it after following symlinks."""
    name = _text(value, where)
    parts = PureWindowsPath(name).parts
    if (PurePosixPath(name).is_absolute() or PureWindowsPath(name).anchor or ".." in parts
            or PurePosixPath(name).suffix.lower() not in suffixes):
        raise _fail(where, f"{name!r} must be a relative {' or '.join(suffixes)} file inside the job")
    try:
        path = (base / name).resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise _fail(where, f"declared file {name!r} cannot be read") from exc
    if not path.is_relative_to(base):
        raise _fail(where, f"{name!r} resolves outside the evidence directory")
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise _fail(where, f"{name!r} must be a regular file of at most {MAX_BYTES >> 20} MB")
    return path


def _unique_keys(pairs: list[tuple[str, object]]) -> dict:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("duplicate object key")
    return out


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise _fail(path.name, "not readable UTF-8 text") from exc


def _json(path: Path) -> object:
    try:
        return json.loads(_read(path), object_pairs_hook=_unique_keys)
    except (ValueError, RecursionError) as exc:
        raise _fail(path.name, f"malformed JSON ({exc})") from exc


def _rows(path: Path, columns: tuple[str, ...]) -> list:
    """Rows as mappings. CSV fields become numbers, and blank coordinates become None."""
    if path.suffix.lower() == ".json":
        return _list(_json(path), path.name)
    try:
        reader = csv.DictReader(io.StringIO(_read(path), newline=""), strict=True)
        header = reader.fieldnames or []
        if len(set(header)) != len(header) or not set(columns) <= set(header):
            raise _fail(path.name, f"CSV header needs unique columns {','.join(columns)}")
        rows = []
        for row in reader:
            if None in row or None in row.values():
                raise _fail(path.name, f"line {reader.line_num}: wrong number of fields")
            for key in columns:
                if key != "id":
                    try:
                        row[key] = float(row[key]) if row[key].strip() else None
                    except ValueError:
                        pass  # Left as text, so _number reports it against its record.
            if not row.get("quality"):
                row.pop("quality", None)
            rows.append(row)
        return rows
    except csv.Error as exc:
        raise _fail(path.name, f"malformed CSV ({exc})") from exc


# ------------------------------------------------------------------ manifest sections
@dataclass(frozen=True)
class _Clock:
    """Maps declared times to native zero-based frames. `origin` is the time of frame 0."""
    unit: str
    origin: float
    fps: Fraction
    frames: int

    def _position(self, value: object, where: str) -> float:
        t = _number(value, where) - self.origin
        x = t * float(self.fps) if self.unit == "seconds" else t
        if not math.isfinite(x):
            raise _fail(where, f"time {value} is outside the {self.frames}-frame source")
        return x

    @property
    def tolerance(self) -> float:
        return TOLERANCE if self.unit == "seconds" else 1e-6

    def frame(self, value: object, where: str) -> tuple[int, float]:
        """One instant: it must land on the native grid. Returns the frame and its drift."""
        x = self._position(value, where)
        n = round(x)
        if not 0 <= n < self.frames:
            raise _fail(where, f"time {value} is outside the {self.frames}-frame source")
        if abs(x - n) > self.tolerance:
            raise _fail(where, f"timebase drift: time {value} is {abs(x - n):.2f} frames off the source grid")
        return n, abs(x - n)

    def span(self, start: object, end: object, where: str) -> tuple[int, int]:
        """A half-open range, widened to whole frames when it falls between them."""
        a = math.floor(self._position(start, where) + self.tolerance)
        b = math.ceil(self._position(end, where) - self.tolerance)
        if not 0 <= a < b <= self.frames:
            raise _fail(where, f"range [{start}, {end}) must be increasing and inside the source")
        return a, b


def _source(value: object, proj: Project) -> dict:
    meta = _mapping(value, "source", ("sha256", "width", "height", "fps", "frames"))
    for key in ("width", "height", "frames"):
        if type(meta[key]) is not int or meta[key] < 1:
            raise _fail(f"source.{key}", "expected a positive integer")
    try:
        fps = Fraction(str(meta["fps"]))
        if not 0 < fps <= 1000:
            raise ValueError
    except (ValueError, ZeroDivisionError) as exc:
        raise _fail("source.fps", "expected a positive rate such as 30 or '60000/1001'") from exc
    if not proj.source.is_file():
        raise _fail("source", f"project source {proj.source.name!r} not found, so it cannot be matched")
    with proj.source.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    info = probe(str(proj.source))
    wrong = [key for key, same in (
        ("sha256", meta["sha256"] == digest), ("width", meta["width"] == info.width),
        ("height", meta["height"] == info.height), ("frames", meta["frames"] == info.frames),
        ("fps", math.isclose(float(fps), info.fps, rel_tol=1e-5))) if not same]
    if wrong:
        raise _fail("source", f"does not match the project video: {', '.join(wrong)}")
    return {**meta, "fps": fps}


def _court(value: object) -> tuple[dict, list[int], list[float]]:
    """Validated declaration, the data column feeding (length, width) and each column's sign."""
    court = _mapping(value, "court", ("unit", "axes", "origin", "orientation"))
    if court["unit"] not in tuple(UNITS):
        raise _fail("court.unit", f"expected one of {', '.join(UNITS)}")
    axes = court["axes"]
    if axes not in (["length", "width"], ["width", "length"]):
        raise _fail("court.axes", "must name what x and y measure: length and width")
    for key in ("origin", "orientation"):
        if len(_list(court[key], f"court.{key}")) != 2:
            raise _fail(f"court.{key}", "expected one value for x and one for y")
        for i, v in enumerate(court[key]):
            _number(v, f"court.{key}[{i}]")
    if any(v not in (1, -1) for v in court["orientation"]):
        raise _fail("court.orientation", "each sign must be 1 or -1")
    return court, [axes.index("length"), axes.index("width")], court["orientation"]


def _calibration(value: object, clock: _Clock) -> tuple[Ranges, set[int], list[str]]:
    """Frames where court positions are unsafe, shot boundaries and broken transforms."""
    shots, broken, bad = [], [], []
    for i, item in enumerate(_list(value, "calibration")):
        where = f"calibration[{i}]"
        shot = _mapping(item, where, ("start", "end", "quality"), ("matrix", "invalid"))
        a, b = clock.span(shot["start"], shot["end"], where)
        if shot["quality"] not in CALIBRATION:
            raise _fail(f"{where}.quality", f"expected one of {', '.join(CALIBRATION)}")
        usable = shot["quality"] in ("good", "fair")
        if "matrix" in shot:
            try:
                matrix = np.array(shot["matrix"], dtype=float)
                sound = matrix.shape == (3, 3) and np.isfinite(matrix).all() and np.linalg.matrix_rank(matrix) == 3
            except (TypeError, ValueError, OverflowError, np.linalg.LinAlgError):
                sound = False
            if not sound:
                broken.append(f"{where}.matrix is not a finite invertible 3x3 transform; "
                              f"court projection suppressed for frames [{a}, {b})")
                usable = False
        if not usable:
            bad.append((a, b))
        for j, gap in enumerate(_list(shot.get("invalid", []), f"{where}.invalid")):
            r = _mapping(gap, f"{where}.invalid[{j}]", ("start", "end"))
            c, d = clock.span(r["start"], r["end"], f"{where}.invalid[{j}]")
            if not a <= c < d <= b:
                raise _fail(f"{where}.invalid[{j}]", "must lie inside its shot")
            bad.append((c, d))
        shots.append((a, b))
    cursor = 0
    for a, b in sorted(shots):
        if a < cursor:
            raise _fail("calibration", "shot ranges overlap")
        if a > cursor:
            bad.append((cursor, a))  # No calibration is declared for this stretch.
        cursor = b
    if cursor < clock.frames:
        bad.append((cursor, clock.frames))
    return bad, {a for a, _ in shots}, broken


def _gaps(value: object, clock: _Clock) -> list[tuple[str | None, str | None, int, int]]:
    out = []
    for i, item in enumerate(_list(value, "gaps")):
        where = f"gaps[{i}]"
        gap = _mapping(item, where, ("start", "end"), ("track", "id"))
        track, ident = gap.get("track"), gap.get("id")
        if track is not None and track not in tuple(TRACKS):
            raise _fail(f"{where}.track", f"expected one of {', '.join(TRACKS)}")
        if ident is not None and (track not in NAMED or not isinstance(ident, str)):
            raise _fail(f"{where}.id", "a subject ID applies only to players or subjects")
        out.append((track, ident, *clock.span(gap["start"], gap["end"], where)))
    return out


def _events(value: object, clock: _Clock, subjects: set[str]) -> dict[str, Event]:
    events: dict[str, Event] = {}
    orders: set[tuple[str, int]] = set()
    for i, item in enumerate(_list(value, "events")):
        where = f"events[{i}]"
        row = _mapping(item, where, EVENT_KEYS)
        ident, possession = _text(row["id"], f"{where}.id"), _text(row["possession"], f"{where}.possession")
        order, review = row["order"], row["review"]
        if ident in events:
            raise _fail(f"{where}.id", f"duplicate event ID {ident!r}")
        if type(order) is not int or order < 1 or (possession, order) in orders:
            raise _fail(f"{where}.order", "touch order must be a positive integer, unique in its possession")
        if review not in REVIEWS:
            raise _fail(f"{where}.review", f"expected one of {', '.join(REVIEWS)}")
        if len(_list(row["window"], f"{where}.window")) != 2:
            raise _fail(f"{where}.window", "expected [start, end)")
        window = clock.span(*row["window"], f"{where}.window")
        frame, _ = clock.frame(row["t"], f"{where}.t")
        if not window[0] <= frame < window[1]:
            raise _fail(f"{where}.t", "must lie inside the source window")
        actor = row["actor"] if row["actor"] is None else _text(row["actor"], f"{where}.actor")
        if not isinstance(row["uncertainty"], str):
            raise _fail(f"{where}.uncertainty", "expected text")
        text = {key: _text(row[key], f"{where}.{key}") for key in ("evidence", "consequence")}
        text["uncertainty"] = row["uncertainty"]
        if review != "confirmed":
            actor, text = None, NEUTRAL  # Unreviewed wording may itself name somebody.
        elif actor is not None and subjects and actor not in subjects:
            raise _fail(f"{where}.actor", f"{actor!r} is not a tracked subject ID")
        orders.add((possession, order))
        events[ident] = Event(ident, possession, order, window, frame, actor=actor, review=review, **text)
    return events


# ------------------------------------------------------------------ tracks
def _samples(path: Path, name: str, default: str, clock: _Clock, size: tuple[int, int],
             court: tuple[dict, list[int], list[float]] | None) -> tuple[dict, float, list[str]]:
    """{subject: {frame: Observation or None for an explicit dropout}}, drift and record errors."""
    coords = TRACKS[name][0]
    columns = ("t", *(("id",) if name in NAMED else ()), *coords)
    series: dict[str, dict[int, Observation | None]] = {}
    errors: list[str] = []
    drift = 0.0
    for i, row in enumerate(_rows(path, columns)):
        where = f"{path.name} record {i + 1}"
        try:
            if not isinstance(row, dict) or not set(columns) <= set(row):
                raise _fail(where, f"malformed record; needs {','.join(columns)}")
            ident = _text(row["id"], f"{where} id") if name in NAMED else ""
            frame, off = clock.frame(row["t"], where)
            drift = max(drift, off)
            samples = series.setdefault(ident, {})
            if frame in samples:
                raise _fail(where, f"duplicate time at frame {frame}" + (f" for subject {ident!r}" if ident else ""))
            quality = row.get("quality", default)
            if quality not in QUALITIES or (name == "flight" and quality == "raw"):
                raise _fail(where, f"unsupported quality {quality!r} for {name}")
            if all(row[key] is None for key in coords):
                samples[frame] = None
                continue
            values = [_number(row[key], f"{where} {key}") for key in coords]
            if name == "homography":
                matrix = np.array(values, float).reshape(3, 3)
                if abs(matrix[2, 2]) > 1e-12:
                    matrix = matrix / matrix[2, 2]  # One scale, so neighbouring samples interpolate.
                if not np.isfinite(matrix).all() or abs(np.linalg.det(matrix)) < 1e-12:
                    raise _fail(where, "homography is not a finite invertible 3x3 transform")
                samples[frame] = Observation(frame, tuple(float(v) for v in matrix.ravel()), quality)
                continue
            if court:
                decl, order, signs = court
                scale = UNITS[decl["unit"]]
                floor = [(values[k] - decl["origin"][k]) * signs[k] * scale for k in range(2)]
                point = (floor[order[0]], floor[order[1]], *(v * scale for v in values[2:]))
                if not all(map(math.isfinite, point)):
                    raise _fail(where, "nonfinite court position")
                if name == "flight" and point[2] < -0.1:
                    raise _fail(where, "height is below the floor")
            else:
                point = tuple(values)
                if not all(0 <= v <= limit for v, limit in zip(point, size)):
                    raise _fail(where, f"image position lies outside the {size[0]}x{size[1]} source")
            samples[frame] = Observation(frame, point, quality)
        except EvidenceError as exc:
            errors += exc.errors
    if not series and not errors:
        errors.append(f"{path.name}: declared track has no samples")
    return series, drift, errors


def _spans(samples: dict[int, Observation | None], blocked: Ranges, breaks: set[int], max_gap: int) -> tuple[Span, ...]:
    """Uninterrupted runs. A break frame starts a new run; a blocked range separates its neighbours."""
    blocked = sorted([*blocked, *((f, f + 1) for f, obs in samples.items() if obs is None)])
    edges = sorted({*breaks, *(edge for r in blocked for edge in r)})
    inside = sorted(samples.items())
    out: list[list[Observation]] = []
    previous, i, until = None, 0, 0
    for frame, obs in inside:
        while i < len(blocked) and blocked[i][0] <= frame:
            until = max(until, blocked[i][1])
            i += 1
        if obs is None or frame < until:
            continue
        if (previous is None or frame - previous > max_gap
                or bisect_right(edges, previous) < bisect_right(edges, frame)):
            out.append([])
        out[-1].append(obs)
        previous = frame
    return tuple(map(tuple, out))


def _covered(frame: int, ranges: Ranges) -> bool:
    return any(a <= frame < b for a, b in ranges)


# ------------------------------------------------------------------ load
def load(proj: Project) -> Bundle:
    """The declared bundle, or an empty one when the job declares no manifest."""
    declared = proj.portrait.evidence if proj.portrait else None
    if declared is None:
        _references(proj, {})
        return Bundle()
    manifest = _declared(proj.root, declared, (".json",), "portrait.evidence")
    base = (proj.root / declared).parent.resolve()
    if not base.is_relative_to(proj.root):
        raise _fail("portrait.evidence", "its directory resolves outside the job")
    data = _mapping(_json(manifest), manifest.name,
                    ("version", "source", "time", "provenance", "tracks", "events"),
                    MANIFEST_KEYS)
    if type(data["version"]) is not int or data["version"] != 1:
        raise _fail("version", "must be 1")
    provenance = _text(data["provenance"], "provenance")
    source = _source(data["source"], proj)
    time = _mapping(data["time"], "time", ("unit", "origin"))
    if time["unit"] not in ("frames", "seconds"):
        raise _fail("time.unit", "expected frames or seconds")
    clock = _Clock(time["unit"], _number(time["origin"], "time.origin"), source["fps"], source["frames"])

    tracks = _mapping(data["tracks"], "tracks", (), tuple(TRACKS))
    court = None
    if "court" in data:
        court = _court(data["court"])
    elif any(name in tracks for name in COURT):
        raise _fail("court", "players and flight need court unit, axes, origin and orientation")

    cuts = {clock.frame(t, "cuts")[0] for t in _list(data.get("cuts", []), "cuts")}
    bounces = {clock.frame(t, "bounces")[0] for t in _list(data.get("bounces", []), "bounces")}
    gaps = _gaps(data.get("gaps", []), clock)
    unsafe, shots, broken = [], set(), []
    if "calibration" in data:
        unsafe, shots, broken = _calibration(data["calibration"], clock)

    series, info, errors = {}, {}, []
    for name in (n for n in TRACKS if n in tracks):
        entry = tracks[name] if isinstance(tracks[name], dict) else {"file": tracks[name]}
        entry = _mapping(entry, f"tracks.{name}", ("file",), ("quality", "max_gap"))
        max_gap = entry.get("max_gap", MAX_GAP)
        default = entry.get("quality", TRACKS[name][1])
        if type(max_gap) is not int or max_gap < 1 or default not in QUALITIES:
            raise _fail(f"tracks.{name}", "max_gap must be a positive integer and quality raw, fitted or estimate")
        path = _declared(base, entry["file"], (".json", ".csv"), f"tracks.{name}")
        series[name], drift, bad = _samples(path, name, default, clock, (source["width"], source["height"]),
                                            court if name in COURT else None)
        errors += bad
        info[name] = dict(file=entry["file"], max_gap=max_gap, default_quality=default, max_drift_frames=round(drift, 4))
    if errors:
        raise EvidenceError(errors)

    subjects = {ident for name in NAMED for ident in series.get(name, {})}
    events = _events(data["events"], clock, subjects)
    _references(proj, events)
    contacts = {e.frame for e in events.values() if e.review != "rejected"} | bounces

    # An image dropout also withdraws the floor/height estimate drawn from that ball.
    dropouts = [(a, b) for track, _, a, b in gaps if track == "ball"]
    dropouts += [(f, f + 1) for f, obs in series.get("ball", {}).get("", {}).items() if obs is None]
    spans: dict[tuple[str, str], tuple[Span, ...]] = {}
    for name, subjects_of in series.items():
        projected = name in COURT or name == "homography"
        breaks = cuts | (contacts if name in BALL else set()) | (shots if projected else set())
        counts = dict.fromkeys(("declared_gap", "uncalibrated", "unsupported"), 0)
        qualities: dict[str, int] = {}
        for ident, samples in subjects_of.items():
            own = [(a, b) for track, who, a, b in gaps if track in (None, name) and who in (None, ident)]
            blocked = own + (unsafe if projected else []) + (dropouts if name == "flight" else [])
            spans[name, ident] = runs = _spans(samples, blocked, breaks, info[name]["max_gap"])
            kept = {o.frame for run in runs for o in run}
            for f, obs in samples.items():
                if obs is not None and f not in kept:
                    reason = ("declared_gap" if _covered(f, own) else
                              "uncalibrated" if name in COURT and _covered(f, unsafe) else "unsupported")
                    counts[reason] += 1
            for run in runs:
                for obs in run:
                    qualities[obs.quality] = qualities.get(obs.quality, 0) + 1
        info[name].update(samples=sum(qualities.values()), qualities=qualities, suppressed=counts,
                          spans=sum(len(spans[name, ident]) for ident in subjects_of))
        if name in NAMED:
            info[name]["subjects"] = sorted(subjects_of)

    missing = [name for name in TRACKS if name not in tracks and name not in OPTIONAL]
    if "calibration" not in data and any(name in tracks for name in COURT):
        missing.append("calibration")
    limits = ["No automatic actor attribution; only confirmed ledger entries name an actor."]
    if any(info.get("flight", {}).get("qualities", {}).values()):
        limits.append("Flight is an estimate and cannot establish exact clearance.")
    else:
        limits.append(f"No usable depth: use supported 2D analysis or a marked illustration "
                      f"(fallback: {proj.portrait.fallback}).")
    if "court" in data and "calibration" not in data:
        limits.append("Court positions are accepted as supplied; no calibration quality was recorded.")
    summary = dict(
        status="loaded", manifest=declared, provenance=provenance,
        source={**source, "fps": str(source["fps"])}, timebase=dict(time),
        court=dict(court[0], normalized="metres, length first") if court else None,
        tracks=info, missing=missing, invalid=broken, limits=limits, cuts=sorted(cuts), bounces=sorted(bounces),
        events=[dict(id=e.id, possession=e.possession, order=e.order, window=list(e.window), frame=e.frame,
                     review=e.review, actor=e.actor, evidence=e.evidence, consequence=e.consequence,
                     uncertainty=e.uncertainty)
                for e in sorted(events.values(), key=lambda e: (e.frame, e.order))])
    return Bundle(events, tuple(sorted(subjects)), spans, summary, tuple(sorted(cuts)))


def _references(proj: Project, events: dict[str, Event]) -> None:
    """Every storyboard event ID must name a ledger entry that review did not reject."""
    errors = []
    for i, seg in enumerate(proj.spec.get("segments") or []):
        ref = seg.get("event") if proj.portrait else None
        if ref is None:
            continue
        if ref not in events:
            errors.append(f"segments[{i}].event: {ref!r} is not in the evidence ledger")
        elif events[ref].review == "rejected":
            errors.append(f"segments[{i}].event: {ref!r} was rejected in review")
    if errors:
        raise EvidenceError(errors)
