"""Mark each part of a game recording: before-serve, in-play, dead or uncertain.

Experimental. The signals only suggest. They write ``rallies.json`` with the
evidence for every range, and the user or the agent corrects it after looking
at the sheets. A correction is never overwritten by a new run.

The worst error is a cut into a live rally, so every rule leans to keeping:

* only a calm stretch can be suggested as removable: the picture barely
  changes once camera movement is taken out, the camera holds still and the
  crowd is not loud;
* a whistle alone never ends a rally, because it may come from the next court;
* calm that no whistle explains stays ``uncertain``, and uncertain stays in.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Optional

import numpy as np

from . import decode, jitter
from .common import Job, RoughCutError, frac_str, job_from_args, parse_fraction, parse_time_value, read_json, write_json
from .sheets import CELL, Strip, clock_label, picture_source, to_image, write_sheets
from .timeline import load_media, media_index

EXPERIMENTAL = "experimental: check the ranges on the sheets before cutting"
LABELS = ("before-serve", "in-play", "dead", "uncertain")
REMOVABLE = ("before-serve", "dead")
BEFORE_S = Fraction(2)          # kept before the serve
AFTER_S = Fraction(3, 2)        # kept after the point
MIN_CUT_S = Fraction(2)         # a shorter gap is not worth a jump cut

SOUND_RATE = 16000
WINDOW, HOP = 512, 160          # 32 ms windows, 10 ms apart
WHISTLE_BAND_HZ = (2000.0, 4500.0)
WHISTLE_SHARE = 0.4             # of all sound energy, inside the band
WHISTLE_TONE = 0.55             # of the band energy, around one peak
WHISTLE_ABOVE_DB = 8.0          # over the usual level of the band
WHISTLE_S = (0.12, 2.5)         # longer tones are music or a horn
WHISTLE_WANDER_HZ = 250.0
WHISTLE_JOIN_S = 1.5            # double blasts are one signal

MOTION_FPS = 10
MOTION_SIDE = 192
CHANGED_LEVEL = 20              # grey levels
BIN_S = 0.5
CALM_MOVED = 0.01               # share of the picture that may still change
CALM_PAN = 0.03                 # camera movement per bin, as a share of the width
LOUD_DB = 6.0                   # a crowd this far over its usual level is not calm
ACTIVE_MOVED = 0.025            # a game must move at least this much for calm to mean anything
CALM_MIN_S = 4.0
SERVE_WAIT_S = 9.0              # a serve follows its whistle within eight seconds
WHISTLE_LEAD_S = 2.0            # a whistle just after a calm stretch belongs to it
PRECEDING_S = 90.0              # calm long after the last whistle is not explained
LONG_PLAY_S = 45.0


@dataclass(frozen=True)
class Whistle:
    start: float
    end: float
    hz: float


# ── signals ──────────────────────────────────────────────────────────────────

def whistles(samples: np.ndarray, rate: int = SOUND_RATE) -> list[Whistle]:
    """Short, steady, single tones near 2 to 4.5 kHz."""
    if len(samples) < WINDOW:
        return []
    freqs = np.fft.rfftfreq(WINDOW, 1 / rate)
    band = (freqs >= WHISTLE_BAND_HZ[0]) & (freqs <= WHISTLE_BAND_HZ[1])
    heard = (freqs >= 150) & (freqs <= 7800)
    window = np.hanning(WINDOW).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(samples, WINDOW)[::HOP]
    share, tone, level, pitch = [], [], [], []
    for first in range(0, len(frames), 4096):  # in blocks, to bound memory
        power = np.abs(np.fft.rfft(frames[first:first + 4096] * window, axis=1)) ** 2
        inside = power[:, band]
        total = inside.sum(axis=1)
        peak = np.argmax(inside, axis=1)
        near = np.abs(np.arange(inside.shape[1])[None, :] - peak[:, None]) <= 3
        share.append(total / (power[:, heard].sum(axis=1) + 1e-12))
        tone.append((inside * near).sum(axis=1) / (total + 1e-12))
        level.append(10 * np.log10(total + 1e-12))
        pitch.append(freqs[band][peak])
    share, tone, level, pitch = (np.concatenate(v) for v in (share, tone, level, pitch))
    # A recording that is nearly all silence must not make hiss count as loud.
    floor = max(float(np.median(level)) + WHISTLE_ABOVE_DB, float(level.max()) - 50.0)
    hit = (share > WHISTLE_SHARE) & (tone > WHISTLE_TONE) & (level > floor)

    runs: list[list[int]] = []
    for index in np.flatnonzero(hit):
        if runs and index - runs[-1][-1] <= 8:  # 80 ms: a pea whistle flutters
            runs[-1].append(int(index))
        else:
            runs.append([int(index)])
    found: list[Whistle] = []
    for run in runs:
        start, end = run[0] * HOP / rate, (run[-1] * HOP + WINDOW) / rate
        if not WHISTLE_S[0] <= end - start <= WHISTLE_S[1] or float(np.std(pitch[run])) > WHISTLE_WANDER_HZ:
            continue
        hz = float(np.median(pitch[run]))
        if found and start - found[-1].end <= WHISTLE_JOIN_S:
            merged = Whistle(found[-1].start, end, found[-1].hz)
            if merged.end - merged.start <= WHISTLE_S[1] and abs(hz - found[-1].hz) <= WHISTLE_WANDER_HZ:
                found[-1] = merged
                continue
        found.append(Whistle(start, end, hz))
    return found


def motion(source: Path, size: tuple[int, int], duration: float) -> tuple[np.ndarray, np.ndarray]:
    """Per bin: share of the picture that changed, and how far the camera moved."""
    count = max(1, int(np.ceil(duration / BIN_S)))
    moved: list[list[float]] = [[] for _ in range(count)]
    pan = np.zeros(count)
    previous = None
    for when, frame in decode.read_frames(source, size, filters=(f"fps={MOTION_FPS}",), pix_fmt="gray"):
        current = frame.astype(np.float32)
        if previous is not None:
            dx, dy, _ = jitter.estimate_shift(previous, current)
            dx, dy = int(dx), int(dy)
            height, width = current.shape
            # Compare after undoing the camera's own movement.
            a = previous[max(0, -dy):height - max(0, dy), max(0, -dx):width - max(0, dx)]
            b = current[max(0, dy):height - max(0, -dy), max(0, dx):width - max(0, -dx)]
            index = min(count - 1, int(when / BIN_S))
            moved[index].append(float((np.abs(b - a) > CHANGED_LEVEL).mean()))
            pan[index] += (abs(dx) + abs(dy)) / width
        previous = current
    # A bin with no frames was not looked at, so it counts as moving.
    return np.array([float(np.median(v)) if v else 1.0 for v in moved]), pan


def crowd(samples: Optional[np.ndarray], events: list[Whistle], count: int) -> np.ndarray:
    """Loudness per bin in dB over the usual level.  The whistle itself is left out."""
    level = np.full(count, np.nan)
    if samples is None:
        return np.zeros(count)
    step = round(BIN_S * SOUND_RATE)
    for index in range(count):
        piece = samples[index * step:(index + 1) * step]
        if len(piece) and not any(w.start < (index + 1) * BIN_S and w.end > index * BIN_S for w in events):
            level[index] = 10 * np.log10(float(np.mean(np.square(piece, dtype=np.float64))) + 1e-10)
    if np.all(np.isnan(level)):
        return np.zeros(count)
    return np.nan_to_num(level - np.nanmedian(level))


# ── rules ────────────────────────────────────────────────────────────────────

def calm_runs(moved: np.ndarray, pan: np.ndarray, level: np.ndarray, duration: float) -> list[tuple[float, float]]:
    calm = (moved <= CALM_MOVED) & (pan <= CALM_PAN) & (level <= LOUD_DB)
    runs, start = [], None
    for index, value in enumerate([*calm, False]):
        if value and start is None:
            start = index
        elif not value and start is not None:
            a, b = start * BIN_S, min(duration, index * BIN_S)
            if b - a >= CALM_MIN_S:
                runs.append((a, b))
            start = None
    return runs


def classify(duration: float, events: list[Whistle], moved: np.ndarray, pan: np.ndarray, level: np.ndarray) -> list[dict]:
    """A full partition of the file into labelled ranges, with evidence."""
    pieces: list[tuple[float, float, str, float, str]] = []

    def add(a: float, b: float, label: str, confidence: float, evidence: str) -> None:
        if b > a:
            pieces.append((a, b, label, confidence, evidence))

    calm = calm_runs(moved, pan, level, duration)
    # Where the picture hardly ever changes, stillness says nothing about play.
    if len(moved) and float(np.percentile(moved, 75)) < ACTIVE_MOVED:
        return [_range(Fraction(0), Fraction(duration).limit_denominator(1_000_000), "uncertain", 0.2,
                       "too little movement anywhere to tell play from waiting")]
    for a, b in calm:
        inside = slice(int(a / BIN_S), max(int(a / BIN_S) + 1, int(b / BIN_S)))
        still = f"calm: {100 * float(np.median(moved[inside])):.1f}% of the picture moves, camera still, crowd quiet"
        # A serve follows its whistle within eight seconds and would end the
        # calm.  So only a whistle the calm does not outlast can have a serve
        # after it.
        serve = next((w for w in events if b - SERVE_WAIT_S <= w.start <= b + WHISTLE_LEAD_S), None)
        if serve is not None:
            turn = min(max(serve.start, a), b)
            if turn - a >= 1.0:
                add(a, turn, "before-serve", 0.6, f"{still}; a whistle follows at {clock_label(serve.start)}")
            else:
                turn = a
            add(turn, b, "in-play", 0.5, f"{still}; after the whistle at {clock_label(serve.start)}, when a serve may come")
            continue
        earlier = [w for w in events if w.start < b and a - w.start <= PRECEDING_S]
        later = any(b < w.start <= b + PRECEDING_S for w in events)
        if earlier:
            add(a, b, "dead", 0.7 if later else 0.5,
                f"{still}; no serve followed the whistle at {clock_label(earlier[-1].start)}")
        else:
            add(a, b, "uncertain", 0.3, f"{still}; no whistle explains it")

    edges = [0.0, *(t for run in calm for t in run), duration]
    for c, d in zip(edges[::2], edges[1::2]):
        first = next((w for w in events if c - SERVE_WAIT_S <= w.start < d), None)
        if first is None:
            add(c, d, "uncertain", 0.3, "movement, and no whistle heard near it")
            continue
        start = max(c, first.start)
        add(c, start, "uncertain", 0.3, "movement before the whistle")
        heard = f"movement after the whistle at {clock_label(first.start)}"
        if d - start <= LONG_PLAY_S:
            add(start, d, "in-play", 0.5, heard + "; may include what follows the point")
        else:
            add(start, d, "uncertain", 0.3, heard + ", too long for one rally")

    # Seconds with one decimal are easy to read and to correct by hand.
    total = Fraction(duration).limit_denominator(1_000_000)
    result: list[dict] = []
    position = Fraction(0)
    for a, b, label, confidence, evidence in sorted(pieces):
        start = max(position, Fraction(round(a * 10), 10))
        end = total if b >= duration - 0.05 else min(total, Fraction(round(b * 10), 10))
        if end <= start:
            continue
        if start > position:
            result.append(_range(position, start, "uncertain", 0.3, "too short to judge"))
        if result and result[-1]["label"] == label:
            result[-1]["out"] = frac_str(end)
            result[-1]["confidence"] = min(result[-1]["confidence"], confidence)
            if evidence not in result[-1]["evidence"] and len(result[-1]["evidence"]) < 250:
                result[-1]["evidence"] += f"; then {evidence}"
        else:
            result.append(_range(start, end, label, confidence, evidence))
        position = end
    if position < total:
        result.append(_range(position, total, "uncertain", 0.3, "too short to judge"))
    return result


def _range(start: Fraction, end: Fraction, label: str, confidence: float, evidence: str, by: str = "signals") -> dict:
    return {"in": frac_str(start), "out": frac_str(end), "label": label, "confidence": confidence, "evidence": evidence, "by": by}


# ── spans ────────────────────────────────────────────────────────────────────

Span = tuple[Fraction, Fraction]


def union(spans: list[Span]) -> list[Span]:
    result: list[Span] = []
    for a, b in sorted(spans):
        if result and a <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], b))
        elif b > a:
            result.append((a, b))
    return result


def subtract(spans: list[Span], holes: list[Span]) -> list[Span]:
    result: list[Span] = []
    for a, b in union(spans):
        for low, high in union(holes):
            if high <= a or low >= b:
                continue
            if low > a:
                result.append((a, low))
            a = max(a, high)
        if b > a:
            result.append((a, b))
    return result


def _span(entry: dict) -> Span:
    return parse_fraction(entry["in"]), parse_fraction(entry["out"])


def kept_spans(ranges: list[dict], duration: Fraction, before: Fraction, after: Fraction) -> tuple[list[Span], list[Span]]:
    """``(kept, removed)`` for one file.

    Only before-serve and dead time may go, less the margins next to what
    stays.  Where ranges overlap, the one that keeps the footage wins.  Margins
    cannot overlap: two rallies closer than both margins are one kept span.
    """
    whole = [(Fraction(0), duration)]
    removable = subtract(
        [_span(r) for r in ranges if r["label"] in REMOVABLE],
        [_span(r) for r in ranges if r["label"] not in REMOVABLE],
    )
    removed = []
    for a, b in removable:
        start = a + after if a > 0 else a
        end = b - before if b < duration else duration
        if end - start >= MIN_CUT_S:
            removed.append((start, min(end, duration)))
    return subtract(whole, removed), removed


# ── the file ─────────────────────────────────────────────────────────────────

def rallies_file(job: Job) -> Path:
    return job.directory / "rallies.json"


def load_rallies(job: Job) -> dict:
    """The checked file, with hand edits recognised as the user's."""
    path = rallies_file(job)
    if not path.is_file():
        return {"schema": 1, "before_s": frac_str(BEFORE_S), "after_s": frac_str(AFTER_S), "ranges": [], "suggested": []}
    doc = read_json(path)
    try:
        if doc.get("schema") != 1:
            raise ValueError("schema must be 1")
        for key in ("before_s", "after_s"):
            if parse_fraction(doc[key]) < 0:
                raise ValueError(f"{key} cannot be negative")
        for entry in [*doc["ranges"], *doc.get("suggested", [])]:
            a, b = _span(entry)
            if entry["label"] not in LABELS:
                raise ValueError(f"label {entry['label']!r} is not one of {', '.join(LABELS)}")
            if not 0 <= a < b or not entry["media"]:
                raise ValueError(f"the range {entry['in']} to {entry['out']} is not a range")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise RoughCutError(f"rallies.json: {exc}") from exc
    doc.setdefault("suggested", [])
    _claim_hand_edits(doc)
    return doc


def _claim_hand_edits(doc: dict) -> None:
    """Whatever differs from what the signals wrote is the user's.

    A changed, shrunk or added range is marked ``by: user``.  A stretch the
    user deleted comes back as the user's ``uncertain``, so it stays in the
    cut.
    """
    # What the signals last wrote: each suggestion clipped by the ranges that
    # were already the user's.  Any signal range that no longer matches one of
    # these pieces was edited by hand, even when it is still inside the
    # original suggestion.
    taken: dict[str, list[Span]] = {}
    for entry in doc["ranges"]:
        if entry.get("by") == "user":
            taken.setdefault(entry["media"], []).append(_span(entry))
    expected: dict[tuple, int] = {}
    for suggestion in doc["suggested"]:
        media_id = suggestion["media"]
        for a, b in subtract([_span(suggestion)], taken.get(media_id, [])):
            key = (media_id, suggestion["label"], a, b)
            expected[key] = expected.get(key, 0) + 1
    for entry in doc["ranges"]:
        if entry.get("by") == "user":
            continue
        key = (entry["media"], entry["label"], *_span(entry))
        if expected.get(key, 0):
            expected[key] -= 1
        else:
            entry["by"] = "user"
    for media_id in {s["media"] for s in doc["suggested"]}:
        gone = subtract(
            [_span(s) for s in doc["suggested"] if s["media"] == media_id],
            [_span(r) for r in doc["ranges"] if r["media"] == media_id],
        )
        for a, b in gone:
            doc["ranges"].append({"media": media_id, **_range(a, b, "uncertain", 1.0, "removed by hand", "user")})


def _clip(entry: dict, holes: list[Span]) -> list[dict]:
    return [{**entry, "in": frac_str(a), "out": frac_str(b)} for a, b in subtract([_span(entry)], holes)]


def put_suggestions(doc: dict, media_id: str, fresh: list[dict]) -> None:
    """New signal ranges around the user's ranges, which stay as they are."""
    fresh = [{"media": media_id, **entry} for entry in fresh]
    mine = [r for r in doc["ranges"] if r["media"] == media_id and r.get("by") == "user"]
    taken = [_span(r) for r in mine]
    others = [r for r in doc["ranges"] if r["media"] != media_id]
    doc["ranges"] = sorted(
        [*others, *mine, *(piece for entry in fresh for piece in _clip(entry, taken))],
        key=lambda r: (r["media"], _span(r)),
    )
    doc["suggested"] = [s for s in doc["suggested"] if s["media"] != media_id] + [
        {key: entry[key] for key in ("media", "in", "out", "label")} for entry in fresh
    ]


def set_range(doc: dict, media_id: str, start: Fraction, end: Fraction, label: str) -> None:
    others = [r for r in doc["ranges"] if r["media"] != media_id]
    mine = [piece for r in doc["ranges"] if r["media"] == media_id for piece in _clip(r, [(start, end)])]
    mine.append({"media": media_id, **_range(start, end, label, 1.0, "set by hand", "user")})
    doc["ranges"] = sorted([*others, *mine], key=lambda r: (r["media"], _span(r)))


# ── one file ─────────────────────────────────────────────────────────────────

def _video(entries: dict, media_id: str) -> dict:
    entry = entries.get(media_id)
    if entry is None or entry.get("kind") != "video":
        raise RoughCutError(f"{media_id} is not a video in media.json")
    return entry


def _source(job: Job, entry: dict, job_doc: dict) -> Path:
    source = picture_source(job, entry, job_doc)
    if not source.is_file():
        raise RoughCutError(f"the file of {entry['id']} is missing")
    return source


def analyse(job: Job, entry: dict, job_doc: dict) -> tuple[list[dict], list[Whistle]]:
    duration = float(parse_fraction(entry["duration"]))
    source = _source(job, entry, job_doc)
    info = decode.probe(source)
    samples = None
    if info.get("has_audio"):
        wav = job.audio_dir / f"{entry['id']}.wav"  # the full scan writes this one
        if not wav.is_file():
            decode.extract_audio(source, wav)
        samples, _ = decode.read_wav(wav)
    events = whistles(samples) if samples is not None else []
    moved, pan = motion(source, decode.fit(decode.display_size(info), MOTION_SIDE), duration)
    return classify(duration, events, moved, pan, crowd(samples, events, len(moved))), events


def draw_sheets(job: Job, entry: dict, job_doc: dict, ranges: list[dict], events: list[Whistle],
                step: float, start: float = 0.0, end: Optional[float] = None, prefix: Optional[str] = None) -> list[str]:
    duration = float(parse_fraction(entry["duration"]))
    end = min(duration, end if end is not None else duration)
    if end <= start or step <= 0:
        raise RoughCutError("that range or step shows nothing")
    source = _source(job, entry, job_doc)
    size = decode.fit(decode.display_size(decode.probe(source)), CELL[0])
    strip = Strip(entry["id"], f"{entry['path']}  rally ranges (experimental)")
    # round=up makes each picture the frame at its own label, not half a step later.
    for when, frame in decode.read_frames(source, size, filters=(f"fps=fps={1 / step:.6f}:round=up",), start=start, duration=end - start):
        here = [r for r in ranges if _span(r)[0] <= Fraction(when).limit_denominator(1000) < _span(r)[1]]
        label = here[0]["label"] if here else "unmarked"
        if any(when - step < w.start <= when for w in events):
            label += " +whistle"
        flag = label if here and here[0]["label"] in REMOVABLE else None
        text = clock_label(when) if flag else f"{clock_label(when)} {label}"
        strip.cells.append((text, to_image(frame, int(entry.get("rotate_fix") or 0)), flag))
    where = write_sheets([strip], job.sheets_dir, prefix or f"rally-{entry['id']}", columns=6)
    return [name for name, _, _ in where.get(entry["id"], [])]


# ── command ──────────────────────────────────────────────────────────────────

def summary(doc: dict, media_id: str, duration: Fraction) -> dict:
    ranges = [r for r in doc["ranges"] if r["media"] == media_id]
    kept, removed = kept_spans(ranges, duration, parse_fraction(doc["before_s"]), parse_fraction(doc["after_s"]))
    seconds = {label: round(float(sum(b - a for a, b in union([_span(r) for r in ranges if r["label"] == label]))), 1)
               for label in LABELS}
    return {
        "media": media_id,
        "seconds": round(float(duration), 1),
        "labelled_s": seconds,
        "removed_s": round(float(sum(b - a for a, b in removed)), 1),
        "cuts": len(removed),
        "by_user": sum(1 for r in ranges if r.get("by") == "user"),
    }


def _time(text: str, entry: dict) -> Fraction:
    try:
        return parse_time_value(text, parse_fraction(entry["rate"]))
    except ValueError as exc:
        raise RoughCutError(str(exc)) from exc


def run_rally_command(args) -> dict:
    job = job_from_args(args)
    job_doc = job.load()
    entries = media_index(load_media(job.media_file))
    doc = load_rallies(job)
    result: dict = {"command": "rally", "action": args.action, "ok": True, "mode": EXPERIMENTAL}
    for key, given in (("before_s", args.before), ("after_s", args.after)):
        if given is not None:
            if given < 0:
                raise RoughCutError("the margins cannot be negative")
            doc[key] = frac_str(Fraction(str(given)))
    chosen = args.media or ([r["media"] for r in doc["ranges"]] if args.action == "list" else [])
    chosen = list(dict.fromkeys(chosen))

    if args.action == "mark":
        chosen = chosen or [e["id"] for e in entries.values() if e.get("kind") == "video"]
        files = []
        for media_id in chosen:
            entry = _video(entries, media_id)
            fresh, events = analyse(job, entry, job_doc)
            put_suggestions(doc, media_id, fresh)
            write_json(rallies_file(job), doc)  # after each file: a long game takes a while
            mine = [r for r in doc["ranges"] if r["media"] == media_id]
            sheets = draw_sheets(job, entry, job_doc, mine, events, args.step or 2.0)
            files.append({**summary(doc, media_id, parse_fraction(entry["duration"])), "whistles": len(events), "sheets": sheets})
        if not files:
            raise RoughCutError("there is no video to mark; run ingest first")
        result["files"] = files
        result["next"] = "Look at the sheets, then correct ranges with 'rally set'. Uncertain ranges stay in the cut."
    elif args.action == "set":
        given = [bool(chosen), args.start is not None, args.end is not None, args.label is not None]
        margins_only = not any(given) and (args.before is not None or args.after is not None)
        if not margins_only:
            if not all(given) or len(chosen) != 1:
                raise RoughCutError("rally set needs one --media with --from, --to and --label (or only new margins)")
            entry = _video(entries, chosen[0])
            start, end = _time(args.start, entry), min(_time(args.end, entry), parse_fraction(entry["duration"]))
            if not 0 <= start < end:
                raise RoughCutError("--from must be before --to and inside the file")
            set_range(doc, chosen[0], start, end, args.label)
            result["files"] = [summary(doc, chosen[0], parse_fraction(entry["duration"]))]
        write_json(rallies_file(job), doc)
    elif args.action == "list":
        if not doc["ranges"]:
            raise RoughCutError("nothing is marked yet; run 'rally mark'")
        result["files"] = [summary(doc, m, parse_fraction(_video(entries, m)["duration"])) for m in chosen]
        result["ranges"] = [
            {"media": r["media"], "from": clock_label(float(_span(r)[0])), "to": clock_label(float(_span(r)[1])),
             "label": r["label"], "confidence": r.get("confidence"), "by": r.get("by"), "evidence": r.get("evidence")}
            for r in doc["ranges"] if r["media"] in chosen
        ]
    else:  # sheet
        if len(chosen) != 1:
            raise RoughCutError("rally sheet needs one --media")
        entry = _video(entries, chosen[0])
        start = float(_time(args.start, entry)) if args.start is not None else 0.0
        end = float(_time(args.end, entry)) if args.end is not None else None
        mine = [r for r in doc["ranges"] if r["media"] == chosen[0]]
        wav = job.audio_dir / f"{entry['id']}.wav"  # whistles help to place a correction
        events = whistles(decode.read_wav(wav)[0]) if wav.is_file() else []
        result["sheets"] = draw_sheets(job, entry, job_doc, mine, events, args.step or 1.0, start, end,
                                       f"rally-{chosen[0]}-{int(start * 1000):07d}")
    result["margins_s"] = {"before_serve": float(parse_fraction(doc["before_s"])), "after_point": float(parse_fraction(doc["after_s"]))}
    return result
