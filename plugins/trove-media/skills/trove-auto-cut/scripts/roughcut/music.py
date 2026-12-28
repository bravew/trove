"""Put a soundtrack under the cut and move cuts onto its beat.

trove-cinetic-studio's rhythm.py finds the pulse in ten-second sections.  Each
beat then moves to the nearest attack in the sound, and a section counts only
when most of its beats have one.  A cut moves a few frames at most, as a roll:
both neighbours change and every frame of picture and sound keeps its place in
the programme, so speech, b-roll and camera sync stay where they were.
"""
from __future__ import annotations

import argparse
import copy
import functools
import importlib.util
import re
import subprocess
import sys
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Optional

import numpy as np

from . import decode, metadata, speech
from .common import (
    Job,
    RoughCutError,
    floor_frames,
    frac_str,
    fraction_from_float,
    frames_to_seconds,
    job_from_args,
    parse_fraction,
    parse_rate,
    read_json,
    round_frames,
    sibling_script,
    write_json,
)
from .layout import host_at, typed_seconds
from .scan import load_flags
from .soundtrack import continues, has_sound
from .storyboard import commit, require_applied
from .timeline import (
    all_ids,
    load_media,
    load_timeline,
    main_track,
    media_index,
    new_id,
    validate_music,
    validate_places,
    visible_tracks,
)

SECTION_S = 10.0
SHORTEST_S = 3.0  # rhythm.py needs this much sound
SUPPORT, PULSE = 0.75, 0.20  # beats with an attack, and how regular the attacks are
HALF_SUPPORT, HALF_PULSE = 0.85, 0.25  # a half section gives less evidence, so it needs more
NEAR_S = 0.10  # how far a beat may move to reach its attack
WINDOW_FRAMES = 6
SHORTEST_SHOT_S = Fraction(1, 2)
FLASH_FRAMES = 6  # the preview reports anything shorter
POINTS, POINT_GAP_S = 6, 3.0
SILENT_LUFS = -60.0
SILENT_RMS = 10 ** (-50 / 20)  # quieter than this, the end of a song file is silence
MATCH_DB = 15  # the most one song is turned up or down to match the first
CUE_FADE_S = Fraction(1)  # one song turns into the next over this long
STILLS = ("photo", "title")

MODES = {"key-moments": "key-moments", "full-rhythm": "full-rhythm", "background": "off", "off": "off"}
MODE_TEXT = {"key-moments": "key moments", "full-rhythm": "full rhythm", "off": "background only"}
QUESTION = (
    "Should the edit follow the music? A. Key moments only (default): scene changes, title cards and the "
    "biggest transitions land on strong beats. B. Full rhythm: most cuts land on beats. "
    "C. Background only: the cuts stay. You can limit A or B to chosen scenes."
)


# ── listening ────────────────────────────────────────────────────────────────

@functools.lru_cache(maxsize=1)
def _rhythm() -> ModuleType:
    path = sibling_script("trove-cinetic-studio", "scripts/rhythm.py")
    spec = importlib.util.spec_from_file_location("trove_rhythm", path)
    module = importlib.util.module_from_spec(spec)
    before, sys.dont_write_bytecode = sys.dont_write_bytecode, True  # leave the sibling skill as it was
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = before
    return module


def find_attacks(flux: np.ndarray, hz: int) -> tuple[np.ndarray, np.ndarray]:
    """``(seconds, strength)`` of the places where the sound starts something new."""
    view = np.lib.stride_tricks.sliding_window_view
    near, around = round(0.05 * hz), round(0.4 * hz)
    peak = view(np.pad(flux, near), 2 * near + 1).max(axis=1)
    usual = np.median(view(np.pad(flux, around, mode="reflect"), 2 * around + 1), axis=1)
    top = max(float(np.percentile(flux, 98.5)), 1e-9)
    found = np.flatnonzero((flux >= peak) & (flux > 2 * usual + 0.05 * top) & (flux > 0.08 * top))
    return found / hz, np.minimum(flux[found] / top, 1.0)


def _regularity(flux: np.ndarray, hz: int, start: float, end: float, period: float) -> float:
    """How alike the attacks are one beat apart, from 0 (noise) to 1."""
    part = flux[int(start * hz):int(end * hz)]
    reach = round(0.08 * hz)
    blur = np.exp(-0.5 * (np.arange(-reach, reach + 1) / (0.02 * hz)) ** 2)
    part = np.convolve(part, blur / blur.sum(), "same")
    part = part - part.mean()
    best = 0.0
    for lag in range(int(period * hz * 0.97), int(np.ceil(period * hz * 1.03)) + 1):
        if 0 < lag < len(part):
            a, b = part[:-lag], part[lag:]
            best = max(best, float(a @ b / max(np.sqrt((a @ a) * (b @ b)), 1e-12)))
    return best


@dataclass
class Section:
    start: float
    end: float
    bpm: float = 0.0
    support: float = 0.0
    pulse: float = 0.0
    beats: tuple = ()  # (seconds, strength of the attack, or 0 when there is none)
    accepted: bool = False


class _Listener:
    def __init__(self, path: Path):
        self.path, self.rhythm = path, _rhythm()
        try:
            sound = self.rhythm.decode(path, 0, None)
            self.flux = self.rhythm.features(sound)[0] if len(sound) >= 16000 * SHORTEST_S else np.zeros(1)
        except (ValueError, subprocess.CalledProcessError, FileNotFoundError) as exc:
            raise RoughCutError(f"could not read the sound of {path.name}: {exc}") from exc
        self.sound, self.length = sound, len(sound) / 16000
        self.times, self.strengths = find_attacks(self.flux, self.rhythm.HZ) if len(self.flux) > 1 else (np.zeros(0), np.zeros(0))

    def fit(self, start: float, end: float, bpm: Optional[float] = None, half: bool = False) -> Section:
        try:
            found = self.rhythm.analyze(self.path, start, end - start, bpm, None, 100)
        except ValueError:  # silence, or no whole beat
            return Section(start, end)
        period = 60 / found["bpm"]
        beats, offsets = [], []
        for row in found["rows"]:
            when = row["source_s"]
            index = int(np.argmin(np.abs(self.times - when))) if len(self.times) else -1
            if index >= 0 and abs(self.times[index] - when) <= min(NEAR_S, 0.3 * period):
                beats.append((float(self.times[index]), float(self.strengths[index])))
                offsets.append(index)
            else:
                beats.append((when, 0.0))
        support = len(offsets) / max(1, len(beats))
        pulse = _regularity(self.flux, self.rhythm.HZ, start, end, period)
        need_support, need_pulse = (HALF_SUPPORT, HALF_PULSE) if half else (SUPPORT, PULSE)
        accepted = len(offsets) >= 4 and support >= need_support and pulse >= need_pulse
        return Section(start, end, found["bpm"], support, pulse, tuple(beats), accepted)

    def sections(self) -> list[Section]:
        if self.length < SHORTEST_S:
            return [Section(0.0, self.length)]
        edges = [float(s) for s in np.arange(0, self.length, SECTION_S)]
        if len(edges) > 1 and self.length - edges[-1] < SHORTEST_S:
            edges.pop()
        edges.append(self.length)
        fitted = [self.fit(a, b) for a, b in zip(edges, edges[1:])]
        # Half or double time in one section is the same pulse counted twice or half.
        usual = [s.bpm for s in fitted if s.accepted]
        usual = float(np.median(usual)) if usual else 0.0
        for index, section in enumerate(fitted):
            for factor in (2.0, 0.5):
                if usual and section.bpm and abs(section.bpm / usual / factor - 1) < 0.06:
                    other = self.fit(section.start, section.end, section.bpm / factor)
                    if other.accepted:
                        fitted[index] = other
        # A tempo change inside a section spoils its grid, so try each half.
        result: list[Section] = []
        for section in fitted:
            length = section.end - section.start
            if length >= 2 * SHORTEST_S and (not section.accepted or section.support < 0.9):
                middle = section.start + length / 2
                halves = [self.fit(section.start, middle, half=True), self.fit(middle, section.end, half=True)]
                good = sum(h.accepted for h in halves)
                better = good == 2 and (halves[0].support + halves[1].support) / 2 > section.support
                if better or (good and not section.accepted):
                    result += halves
                    continue
            result.append(section)
        return result

    def points(self, stretches: list[tuple[float, float]]) -> list[float]:
        """The biggest changes in stretches without a beat, for a person to judge by ear."""
        step = 320  # 20 ms
        count = len(self.sound) // step
        level = 10 * np.log10(np.mean(np.square(self.sound[: count * step].reshape(count, step)), axis=1) + 1e-9)
        total = np.concatenate([[0.0], np.cumsum(level)])
        span = 20  # 0.4 s on each side
        score = np.zeros(count)
        if count > 2 * span:
            after = total[2 * span:count] - total[span:count - span]
            before = total[span:count - span] - total[:count - 2 * span]
            score[span:count - span] = (after - before) / span / 6
        for when, strength in zip(self.times, self.strengths):
            index = min(count - 1, int(when * 50))
            score[index] = max(score[index], strength)
        chosen: list[float] = []
        for index in np.argsort(-score, kind="stable"):
            when = index * step / 16000
            if score[index] <= 0 or len(chosen) >= POINTS:
                break
            inside = any(a + 0.5 <= when < b - 0.5 for a, b in stretches)
            if inside and all(abs(when - other) >= POINT_GAP_S for other in chosen):
                chosen.append(float(when))
        return sorted(round(t, 2) for t in chosen)


def analyze_track(path: Path) -> dict:
    """Beats, sections and, where there is no beat, points worth listening to."""
    listener = _Listener(path)
    sections = listener.sections()
    beats: list[tuple[float, float]] = []
    for section in (s for s in sections if s.accepted):
        for when, strength in section.beats:
            if beats and when - beats[-1][0] < 0.45 * 60 / section.bpm:
                if strength > beats[-1][1]:
                    beats[-1] = (when, strength)
                continue
            beats.append((when, strength))
    rejected = [(s.start, s.end) for s in sections if not s.accepted]
    tempos = [s.bpm for s in sections if s.accepted]
    return {
        "length": listener.length,
        "bpm": round(float(np.median(tempos)), 2) if tempos else None,
        "sections": sections,
        "beats": beats,
        "points": listener.points(rejected) if rejected else [],
    }


# ── beats ────────────────────────────────────────────────────────────────────

def beat_list(analysis: dict, picked: list[float], beat_one: Optional[float]) -> list[dict]:
    """The beats of the song, with hand-picked points and, once heard, the bars."""
    rows = [{"at": t, "strength": s, "picked": False} for t, s in analysis["beats"]]
    for point in picked:
        rows = [r for r in rows if abs(r["at"] - point) > 0.1]
        rows.append({"at": point, "strength": 1.0, "picked": True})
    rows.sort(key=lambda r: r["at"])
    if beat_one is None:
        return rows
    measured = [r for r in rows if not r["picked"]]
    if not measured:
        raise RoughCutError("--beat-one needs measured beats, and this soundtrack has none that were accepted")
    first = min(range(len(measured)), key=lambda i: abs(measured[i]["at"] - beat_one))
    if abs(measured[first]["at"] - beat_one) > 0.25:
        raise RoughCutError(f"there is no beat near --beat-one {beat_one:.2f} s; the nearest is {measured[first]['at']:.2f} s")
    # Counting only holds while the beats run on without a gap.
    usual = float(np.median(np.diff([r["at"] for r in measured]))) if len(measured) > 1 else 0.5
    low = high = first
    while low > 0 and measured[low]["at"] - measured[low - 1]["at"] < 1.6 * usual:
        low -= 1
    while high + 1 < len(measured) and measured[high + 1]["at"] - measured[high]["at"] < 1.6 * usual:
        high += 1
    for index in range(first, high + 1):
        measured[index]["bar"] = (index - first) // 4 + 1
        measured[index]["beat"] = (index - first) % 4 + 1
    return rows


def strong_beats(beats: list[dict]) -> set[int]:
    """Bar lines where they are known, else the louder attacks among the neighbours."""
    strong = set()
    for index, beat in enumerate(beats):
        if beat["picked"]:
            strong.add(index)
        elif "beat" in beat:
            if beat["beat"] == 1:
                strong.add(index)
        elif beat["strength"] > 0:
            around = [b["strength"] for b in beats[max(0, index - 4):index + 5] if b["strength"] > 0]
            if beat["strength"] >= float(np.median(around)):
                strong.add(index)
    return strong


# ── cuts ─────────────────────────────────────────────────────────────────────

@dataclass
class Cut:
    """Where ``after`` starts.  ``before`` ends there, or is None after a gap."""

    track: dict
    after: dict
    before: Optional[dict]

    @property
    def at(self) -> int:
        return self.after["at"]

    @property
    def main(self) -> bool:
        return self.track.get("role") != "overlay"


def picture_cuts(timeline: dict) -> list[Cut]:
    """Every place where a new shot, photo, b-roll or title comes on screen."""
    main = main_track(timeline)
    cuts = []
    for track in visible_tracks(timeline, "video"):
        if track is not main and track.get("role") != "overlay":
            continue
        items = sorted(track["items"], key=lambda i: i["at"])
        for index, item in enumerate(items):
            previous = items[index - 1] if index else None
            joined = previous if previous and previous["at"] + previous["frames"] == item["at"] else None
            if track is main and joined is None:
                continue  # the first frame and gaps do not move
            cuts.append(Cut(track, item, joined))
    return sorted(cuts, key=lambda c: (c.at, not c.main))


def move(cut: Cut, frames: int, rate: Fraction) -> None:
    """Roll the cut: the shot before gains what the shot after loses."""
    if cut.before is not None:
        cut.before["frames"] += frames
    item = cut.after
    item["at"] += frames
    item["frames"] -= frames
    if item["type"] not in STILLS:
        item["in"] = frac_str(parse_fraction(item["in"]) + frames_to_seconds(frames, rate))


def _dissolve(track: dict, item: Optional[dict]) -> int:
    transition = (item or {}).get("transition") or {}
    if transition.get("kind") != "dissolve":
        return 0
    joined = any(i["at"] + i["frames"] == item["at"] for i in track["items"])
    return transition.get("frames", 0) if joined else 0


class Guard:
    """Says why a cut may not move.  Speech, action and locked rows outrank the beat."""

    def __init__(self, job: Job, timeline: dict, media_doc: dict, protect: list[str]):
        self.job, self.timeline = job, timeline
        self.job_doc = job.load()
        self.media = media_index(media_doc)
        self.rate = parse_rate(timeline["rate"])
        self.held: set[str] = set()
        self.windows: dict[str, list[tuple[float, float]]] = {}
        known = {i["id"] for t in timeline["tracks"] for i in t["items"]}
        for entry in protect:
            item_id, _, span = entry.partition("=")
            if item_id not in known:
                raise RoughCutError(f"--protect {entry}: there is no item {item_id}")
            if not span:
                self.held.add(item_id)
                continue
            start, dash, end = span.partition("-")
            try:
                low, high = float(typed_seconds(start, self.rate)), float(typed_seconds(end, self.rate))
                if not dash or high < low:
                    raise ValueError("write the start before the end")
            except ValueError as exc:
                raise RoughCutError(f"--protect {entry}: write ITEM or ITEM=START-END in source seconds ({exc})") from exc
            self.windows.setdefault(item_id, []).append((low, high))

    def why_not(self, cut: Cut, frames: int) -> Optional[str]:
        sides = [i for i in (cut.before, cut.after) if i is not None]
        for item in sides:
            if item.get("locked"):
                return f"{item['id']} is locked"
            if item["id"] in self.held:
                return f"{item['id']} is protected"
        return (self._shape(cut, frames) or self._neighbours(cut, frames)
                or next(filter(None, (self._footage(cut, item, frames) for item in sides)), None))

    def _shape(self, cut: Cut, frames: int) -> Optional[str]:
        """Lengths, dissolves and the ends of the files."""
        rate, track = self.rate, cut.track
        items = track["items"]
        following = next((i for i in items if i["at"] == cut.after["at"] + cut.after["frames"]), None)
        own, earlier, later = (_dissolve(track, i) for i in (cut.after, cut.before, following))
        sides = [(cut.after, -frames, own - own // 2 + later // 2, max(own, later))]
        if cut.before is not None:
            sides.append((cut.before, frames, earlier - earlier // 2 + own // 2, max(earlier, own)))
        shortest = round_frames(SHORTEST_SHOT_S, rate)
        for item, change, blended, longest in sides:
            length = item["frames"] + change
            if length < min(item["frames"], shortest):
                return f"{item['id']} would get shorter than {float(SHORTEST_SHOT_S)} s"
            if change < 0 and (length < blended or length < longest):
                return f"{item['id']} has no room for its dissolve"
        half = Fraction(1, 2) / rate
        item = cut.after
        if item["type"] not in STILLS:
            start = parse_fraction(item["in"])
            head = frames_to_seconds(own // 2, rate)
            moved = start + frames_to_seconds(frames, rate)  # its source rolls with the cut, as in move()
            if moved < 0 or (moved - head < 0 and moved - head < start - head):
                return f"the file of {item['id']} starts there"
        item = cut.before
        if item is not None and item["type"] not in STILLS:
            duration = parse_fraction(self.media[item["media"]]["duration"])
            end = parse_fraction(item["in"]) + frames_to_seconds(item["frames"] + own - own // 2, rate)
            if end + frames_to_seconds(frames, rate) - duration > max(end - duration, half):
                return f"the file of {item['id']} ends there"
        return None

    def _neighbours(self, cut: Cut, frames: int) -> Optional[str]:
        """B-roll stays on its shot, and no sliver of a shot flashes up."""
        new = cut.at + frames
        low, high = sorted((cut.at, new))
        main = main_track(self.timeline)["items"]
        if cut.main:
            for track in visible_tracks(self.timeline, "video"):
                if track.get("role") != "overlay":
                    continue
                for over in track["items"]:
                    for edge in (over["at"], over["at"] + over["frames"]):
                        if low <= edge <= high or 0 < abs(edge - new) < FLASH_FRAMES:
                            return f"{over['id']} starts or ends there"
            return None
        for item in main[1:]:
            if item["at"] == cut.at or low < item["at"] < high or 0 < abs(item["at"] - new) < FLASH_FRAMES:
                return f"the cut to {item['id']} is right there"
        if host_at(main, new) is not host_at(main, cut.at):
            return f"{cut.after['id']} would move onto another shot"
        if cut.before is None:
            for other in cut.track["items"]:
                end = other["at"] + other["frames"]
                if other is not cut.after and other["at"] < cut.at and (new < end or 0 < new - end < FLASH_FRAMES):
                    return f"{other['id']} is right before it"
        return None

    def _footage(self, cut: Cut, item: dict, frames: int) -> Optional[str]:
        """What the roll takes away from this side of the cut, or brings into view."""
        if item["type"] in STILLS:
            return None
        leaving = item is cut.before
        start = parse_fraction(item["in"])
        step = float(frames_to_seconds(frames, self.rate))
        old = float(start + frames_to_seconds(item["frames"], self.rate) if leaving else start)
        new = old + step  # both sides roll the same way, as in move()
        span = (min(old, new), max(old, new))
        loses = new < old if leaving else new > old
        for low, high in self.windows.get(item["id"], []):
            if low < new < high or (loses and low < span[1] and high > span[0]):
                return f"{item['id']} is protected from {low:.2f} to {high:.2f} s"
        entry = self.media[item["media"]]
        half = 0.5 / float(self.rate)
        if not loses:
            marked = [(f["in"], f["out"], f["flag"].replace("_", " ")) for f in load_flags(self.job, entry["id"])]
            marked += [(r["in"], r["out"], f"left out as {r['id']}") for r in self.timeline.get("rejected", [])
                       if r.get("media") == entry["id"] and "item" not in r]
            for first, last, name in marked:
                if min(span[1], float(parse_fraction(last))) - max(span[0], float(parse_fraction(first))) > half:
                    return f"{item['id']} would show footage marked {name}"
        # B-roll laid over the picture is silent.
        if not cut.main or not has_sound(SimpleNamespace(job=self.job, job_doc=self.job_doc), entry):
            return None
        path = self.job.media_path(entry["path"], self.job_doc)
        duration = float(parse_fraction(entry["duration"]))
        ranges, _ = speech.ranges_near(self.job, entry, path, max(0.0, span[0] - 6), min(duration, span[1] + 6))
        if speech.cut_in_speech(ranges, new) is not None:
            return f"it would cut into speech in {item['id']}"
        if loses and any(a < span[1] - speech.EDGE_S and b > span[0] + speech.EDGE_S for a, b in ranges):
            return f"it would cut words off {item['id']}"
        return None


def key_reason(cut: Cut) -> Optional[str]:
    """Why a cut is a key moment: a new scene, a title card or a big transition."""
    after, before = cut.after, cut.before
    if not cut.main:
        return "title" if after["type"] == "title" else None
    if after["type"] == "title" or before["type"] == "title":
        return "title card"
    if after.get("scene") != before.get("scene"):
        return "new scene"
    if "map" in (after["type"], before["type"]):
        return "map"
    if (after.get("transition") or {}).get("kind") == "dissolve":
        return "dissolve"
    if after["type"] == "photo" and before["type"] != "photo":
        return "first photo"
    return None


def _hidden(timeline: dict, cut: Cut) -> Optional[str]:
    """What covers the cut, so that nobody sees it happen."""
    tracks = visible_tracks(timeline, "video")
    above = [t for t in tracks if t.get("role") == "overlay"]
    if not cut.main:
        above = above[above.index(cut.track) + 1:]
    for track in above:
        for over in track["items"]:
            if over["type"] != "title" and over["at"] < cut.at < over["at"] + over["frames"]:
                return over["id"]
    return None


def match(
    job: Job, timeline: dict, media_doc: dict, beats: list[dict], song_at: Fraction, *,
    mode: str, scenes: list[str], protect: list[str], window: int,
) -> tuple[list[dict], list[str]]:
    """Move cuts in ``timeline`` onto beats.  ``song_at`` is the programme time of the song's start.

    Returns the matched cuts and one line for each cut that stayed off the beat.
    """
    rate = parse_rate(timeline["rate"])
    guard = Guard(job, timeline, media_doc, protect)
    main = main_track(timeline)["items"]
    strong = strong_beats(beats)
    placed = [(n, song_at + fraction_from_float(b["at"]), b) for n, b in enumerate(beats) if b["strength"] > 0]
    used: set[int] = set()
    matched: list[dict] = []
    left: list[str] = []
    for cut in picture_cuts(timeline):
        item = cut.after
        item.pop("beat", None)
        host = item if cut.main else host_at(main, cut.at)
        if scenes and (host or {}).get("scene") not in scenes:
            continue
        reason = key_reason(cut)
        if mode == "key-moments" and reason is None:
            continue
        dissolving = _dissolve(cut.track, item)
        if cut.main and not dissolving and continues(cut.before, item, rate):
            left.append(f"{item['id']}: one unbroken take runs through this cut, so it cannot be seen")
            continue
        covered = _hidden(timeline, cut)
        if covered:
            left.append(f"{item['id']}: {covered} covers this cut")
            continue
        choices = [
            (n, when, b, round_frames(when, rate) - cut.at) for n, when, b in placed
            if n not in used and (mode != "key-moments" or n in strong)
        ]
        if not choices:
            left.append(f"{item['id']}: no beat is free")
            continue
        near = [c for c in choices if abs(c[3]) <= window]
        if not near:
            gap = min(choices, key=lambda c: abs(c[3]))[3]
            kind = "strong beat" if mode == "key-moments" else "beat"
            left.append(f"{item['id']}: the nearest {kind} is {abs(gap)} frames {'later' if gap > 0 else 'earlier'}")
            continue
        near.sort(key=lambda c: (c[2].get("beat") != 1, abs(c[3]), -c[2]["strength"]))
        refused = None
        for n, when, beat, frames in near:
            problem = guard.why_not(cut, frames) if frames else None
            if problem:
                refused = refused or problem
                continue
            move(cut, frames, rate)
            error = cut.at - round_frames(when, rate)
            record = {"n": n, "error_frames": error}
            if beat.get("beat") == 1:
                record["bar"] = beat["bar"]
            item["beat"] = record
            used.add(n)
            matched.append({
                "item": item["id"], "beat": n, "error_frames": error, "moved": frames,
                "error_ms": round(float(frames_to_seconds(cut.at, rate) - when) * 1000, 1),
                **({"why": reason} if reason else {}),
            })
            break
        else:
            left.append(f"{item['id']}: stays off the beat, because {refused}")
    return matched, left


# ── undoing an earlier match ─────────────────────────────────────────────────

def _state(timeline: dict, item_id: str) -> Optional[list]:
    """The two sides of an item's cut, to tell whether anyone changed them since."""
    for cut in picture_cuts(timeline):
        if cut.after["id"] == item_id:
            return [[i["id"], i["at"], i["frames"], i.get("in")] for i in (cut.before, cut.after) if i]
    return None


def undo(timeline: dict, moves: list[dict]) -> list[str]:
    """Put back the cuts an earlier run moved, unless somebody has edited them since."""
    rate = parse_rate(timeline["rate"])
    same = [m for m in moves if _state(timeline, m["item"]) == m["state"] and not any(
        i.get("locked") for i in (c for cut in picture_cuts(timeline) if cut.after["id"] == m["item"]
                                  for c in (cut.before, cut.after) if c))]
    cuts = {cut.after["id"]: cut for cut in picture_cuts(timeline)}
    for entry in same:
        move(cuts[entry["item"]], -entry["frames"], rate)
        cuts[entry["item"]].after.pop("beat", None)
    return [m["item"] for m in moves if m not in same]


# ── the soundtrack on the timeline ───────────────────────────────────────────

def _resolve(job: Job, job_doc: dict, stored: str) -> Path:
    return job.media_path(stored, job_doc)


def media_entry(job: Job, media_doc: dict, path: Path) -> dict:
    """The soundtrack's line in media.json.  A file from outside is listed with its full path."""
    job_doc = job.load()
    for entry in media_doc["files"]:
        if entry["kind"] == "audio" and _resolve(job, job_doc, entry["path"]).resolve() == path:
            return entry
    info = metadata.probe_audio(path)
    taken = {e["id"] for e in media_doc["files"]}
    entry = {"id": new_id("snd", taken), "path": str(path), "kind": "audio",
             "duration": frac_str(info["duration"]), "external": True}
    media_doc["files"].append(entry)
    return entry


def audible_seconds(path: Path, duration: Fraction) -> Fraction:
    """Where the sound of a song ends.  Many files run on in silence."""
    total, window = float(duration), 800  # a tenth of a second at 8 kHz
    for back in (min(60.0, total), total):
        start = total - back
        samples = decode.read_sound(path, start, back, 8000, 1)[:, 0]
        samples = np.pad(samples, (0, -len(samples) % window)).reshape(-1, window)
        loud = np.flatnonzero(np.sqrt(np.mean(np.square(samples), axis=1)) > SILENT_RMS)
        if loud.size:
            return min(duration, fraction_from_float(start + (int(loud[-1]) + 1) / 10))
        if start <= 0:
            break
    return duration  # silent throughout: leave it as it is


def _silent_tail(name: str, frames: int, skip: Fraction, audible: Optional[Fraction], rate: Fraction) -> Optional[str]:
    """What to say when a song is placed with more than a second of silence at its end."""
    if audible is None:
        return None
    silent = frames - max(0, floor_frames(audible - skip, rate))
    if silent <= rate:
        return None
    return (f"{name} falls silent {float(frames_to_seconds(silent, rate)):.1f} s before it stops; "
            "--cue SONG@end times the last sound of a song to the end of the film")


def place(timeline: dict, entry: dict, audible: Optional[Fraction] = None) -> list[str]:
    """One music item over the whole programme, as far as the song reaches."""
    rate = parse_rate(timeline["rate"])
    length = max((i["at"] + i["frames"] for t in visible_tracks(timeline, "video") for i in t["items"]), default=0)
    if not length:
        raise RoughCutError("the timeline is empty; run 'storyboard build' first")
    track = next((t for t in timeline["tracks"] if t.get("role") == "music"), None)
    if track is None:
        taken = {t["id"] for t in timeline["tracks"]}
        track = {"id": next(f"A{n}" for n in range(1, len(taken) + 2) if f"A{n}" not in taken),
                 "kind": "audio", "role": "music", "enabled": True, "items": []}
        timeline["tracks"].append(track)
    old = next((i for i in track["items"] if i.get("media") == entry["id"]), None)
    start = parse_fraction((old or {}).get("in") or "0/1")
    frames = min(length, floor_frames(parse_fraction(entry["duration"]) - start, rate))
    if frames < 1:
        raise RoughCutError("the soundtrack has no sound left after its start point")
    item_id = old["id"] if old else new_id("mu", all_ids(timeline))
    item = {"id": item_id, "type": "clip", "media": entry["id"], "in": frac_str(start),
            "at": 0, "frames": frames, "status": "approved"}
    if old and old.get("gain"):
        item["gain"] = old["gain"]
    track.update(enabled=True, items=[item])
    notes = []
    if frames < length:
        notes.append(f"the song ends {float(frames_to_seconds(length - frames, rate)):.1f} s before the picture and fades out there")
    silent = _silent_tail(Path(entry["path"]).name, frames, start, audible, rate)
    return notes + ([silent] if silent else [])


def place_cues(timeline: dict, cues: list[dict]) -> tuple[list[dict], list[str]]:
    """One music item for each cue, from its scene to the next cue or the end of the song.

    ``cues`` hold a media ``entry``, a ``scene`` id and ``skip`` seconds into the song, and may say how many
    seconds of the song are ``audible``.  The scene ``end`` puts the last sound of the song on the last frame.
    Returns the items in cue order and what the user should know.
    """
    rate = parse_rate(timeline["rate"])
    length = max((i["at"] + i["frames"] for t in visible_tracks(timeline, "video") for i in t["items"]), default=0)
    if not length:
        raise RoughCutError("the timeline is empty; run 'storyboard build' first")
    starts: dict[str, int] = {}
    for item in main_track(timeline)["items"]:
        starts.setdefault(item.get("scene") or "", item["at"])
    if any(c["scene"] == "end" for c in cues[:-1]):
        raise RoughCutError("only the last cue can be at the end")
    ending = cues[-1] if cues[-1]["scene"] == "end" else None
    scened = cues[:-1] if ending else cues
    unknown = [c["scene"] for c in scened if c["scene"] not in starts]
    if unknown:
        raise RoughCutError(f"there is no scene {', '.join(unknown)} with a shot in it; see the storyboard for the scene order")
    at = [starts[c["scene"]] for c in scened]
    if any(b <= a for a, b in zip(at, at[1:])):
        raise RoughCutError("give the cues in the order of the film, one for each scene")
    if ending:
        heard = floor_frames(ending.get("audible", parse_fraction(ending["entry"]["duration"])) - ending["skip"], rate)
        name = Path(ending["entry"]["path"]).name
        if heard < 1:
            raise RoughCutError(f"{name} has no sound left {float(ending['skip']):g} s into the song")
        begin = length - heard
        if at and begin <= at[-1]:
            raise RoughCutError(
                f"{name} has {float(frames_to_seconds(heard, rate)):.0f} s of sound, more than is left after "
                f"{scened[-1]['scene']}; start it later in the song with @end+SECONDS")
        if begin < 0:  # longer than the film: join it partway through
            cues = [*scened, {**ending, "skip": ending["skip"] + frames_to_seconds(-begin, rate)}]
            begin = 0
        at.append(begin)
    track = next((t for t in timeline["tracks"] if t.get("role") == "music"), None)
    if track is None:
        taken = {t["id"] for t in timeline["tracks"]}
        track = {"id": next(f"A{n}" for n in range(1, len(taken) + 2) if f"A{n}" not in taken),
                 "kind": "audio", "role": "music", "enabled": True, "items": []}
        timeline["tracks"].append(track)
    spare = list(track["items"])
    track.update(enabled=True, items=[])
    taken_ids = all_ids(timeline) | {i["id"] for i in spare}
    notes: list[str] = []
    for index, cue in enumerate(cues):
        entry, name = cue["entry"], Path(cue["entry"]["path"]).name
        end = at[index + 1] if index + 1 < len(cues) else length
        room = floor_frames(parse_fraction(entry["duration"]) - cue["skip"], rate)
        if room < 1:
            raise RoughCutError(f"{name} has no sound left {float(cue['skip']):g} s into the song")
        frames = min(end - at[index], room)
        old = next((i for i in spare if i.get("media") == entry["id"]), None)
        if old:
            spare.remove(old)
        item = {"id": old["id"] if old else new_id("mu", taken_ids), "type": "clip", "media": entry["id"],
                "in": frac_str(cue["skip"]), "at": at[index], "frames": frames, "status": "approved"}
        taken_ids.add(item["id"])
        if old and old.get("gain"):
            item["gain"] = old["gain"]
        if cue["scene"] == "end":
            item["ends"] = "film"  # scenes added later move it, so that it still ends the film
        before = track["items"][-1] if track["items"] else None
        if before and before["at"] + before["frames"] == item["at"]:
            fade = min(round_frames(CUE_FADE_S, rate), before["frames"], frames)
            item["transition"] = {"kind": "dissolve", "frames": fade}
        if at[index] + frames < end:
            gap = float(frames_to_seconds(end - at[index] - frames, rate))
            what = "the next song" if index + 1 < len(cues) else "the picture does"
            notes.append(f"{name} ends {gap:.1f} s before {what}")
        silent = _silent_tail(name, frames, cue["skip"], cue.get("audible"), rate)
        if silent:
            notes.append(silent)
        track["items"].append(item)
    if at[0] > 0:
        notes.append(f"there is no music for the first {float(frames_to_seconds(at[0], rate)):.1f} s")
    return track["items"], notes


def song_loudness(track: Path, start: Fraction, seconds: Fraction) -> Optional[float]:
    """The loudness of one stretch of a song in LUFS, or None when it is silent."""
    done = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-nostdin", "-ss", f"{float(start):.3f}", "-t", f"{float(seconds):.3f}",
         "-i", str(track), "-map", "0:a:0", "-vn", "-af", "ebur128", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    found = re.findall(r"^\s+I:\s+(-?[\d.]+) LUFS", done.stderr, re.M)
    if done.returncode != 0 or not found:
        raise RoughCutError(f"could not measure the loudness of {track.name}")
    return float(found[-1]) if float(found[-1]) > SILENT_LUFS else None


def match_loudness(items: list[dict], tracks: list[Path], rate: Fraction) -> list[str]:
    """Play every song as loud as the first one.  A volume that is already set stays."""
    if len(set(tracks)) < 2:
        return []
    notes: list[str] = []
    heard = [song_loudness(t, parse_fraction(i["in"]), frames_to_seconds(i["frames"], rate)) for t, i in zip(tracks, items)]
    if heard[0] is None:
        return []
    for item, track, loud in zip(items[1:], tracks[1:], heard[1:]):
        # Two parts of one song keep the balance its makers gave them.
        if loud is None or item.get("gain") or track == tracks[0]:
            continue
        change = round(min(max(heard[0] + (items[0].get("gain") or 0) - loud, -MATCH_DB), MATCH_DB), 1)
        if abs(change) >= 1:
            item["gain"] = change
            notes.append(f"{track.name} plays {abs(change):g} dB {'louder' if change > 0 else 'quieter'} to match {tracks[0].name}")
    return notes


def cue_beats(items: list[dict], lists: list[list[dict]], rate: Fraction) -> list[dict]:
    """The beats of several songs in programme seconds, only where each song is heard."""
    rows: list[dict] = []
    for item, beats in zip(items, lists):
        start, begin = frames_to_seconds(item["at"], rate), parse_fraction(item["in"])
        for beat in beats:
            when = fraction_from_float(beat["at"]) - begin
            if 0 <= when < frames_to_seconds(item["frames"], rate) and (not rows or float(start + when) > rows[-1]["at"]):
                rows.append({**beat, "at": float(start + when)})
    return rows


def _photo_note(timeline: dict) -> list[str]:
    """trove-beat-sync: not every beat may be a zoom."""
    run = longest = 0
    for item in main_track(timeline)["items"]:
        zooms = item["type"] == "photo" and item.get("move") in ("push-in", "push-out") and item.get("beat")
        run = run + 1 if zooms else 0
        longest = max(longest, run)
    return [f"{longest} photos in a row zoom on the beat; keep the zoom on one or two of them"] if longest > 2 else []


# ── the command ──────────────────────────────────────────────────────────────

def _cues(args: argparse.Namespace, stored: dict, job: Job, job_doc: dict) -> list[dict]:
    """The songs and where each starts: what was asked now, or else what was asked before."""
    if args.cue is None:
        if args.track:
            return []
        return [{"track": _resolve(job, job_doc, c["track"]).resolve(), "scene": c["scene"],
                 "skip": parse_fraction(c.get("skip", "0/1"))} for c in stored.get("cues", [])]
    if args.track:
        raise RoughCutError("give one soundtrack, or a --cue for each song, not both")
    cues = []
    for text in args.cue:
        song, _, spot = text.rpartition("@")
        scene, plus, skip = spot.partition("+")
        if not song or not scene:
            raise RoughCutError(f"--cue needs SONG@SCENE or SONG@SCENE+SECONDS, not {text!r}")
        try:
            begin = fraction_from_float(float(skip)) if plus else Fraction(0)
        except ValueError as exc:
            raise RoughCutError(f"{skip!r} is not a number of seconds in {text!r}") from exc
        if begin < 0:
            raise RoughCutError(f"a song cannot start before its beginning: {text!r}")
        cues.append({"track": Path(song).expanduser().resolve(), "scene": scene, "skip": begin})
    return cues


def _settings(args: argparse.Namespace, stored: dict) -> dict:
    """What was asked now, on top of what was asked before for this soundtrack."""
    job = job_from_args(args)
    job_doc = job.load()
    cues = _cues(args, stored, job, job_doc)
    if cues and (args.points is not None or args.beat_one is not None):
        raise RoughCutError("--points and --beat-one belong to one song; they cannot be used with --cue")
    missing = [str(c["track"]) for c in cues if not c["track"].is_file()]
    if missing:
        raise RoughCutError(f"there is no soundtrack at {', '.join(missing)}")
    track = Path(args.track).expanduser().resolve() if args.track else (cues[0]["track"] if cues else None)
    if track is None:
        if not stored.get("track"):
            raise RoughCutError("name the soundtrack: music SONG --job JOB")
        track = _resolve(job, job_doc, stored["track"]).resolve()
    if not track.is_file():
        raise RoughCutError(f"there is no soundtrack at {track}")
    same = not cues and not stored.get("cues") and bool(stored.get("track")) and _resolve(job, job_doc, stored["track"]).resolve() == track
    kept = stored if same else {}
    rate = Fraction(30000, 1001)

    def seconds(text: str) -> float:
        try:
            return float(typed_seconds(text, rate))
        except ValueError as exc:
            raise RoughCutError(f"{text!r} is not a time in the song: {exc}") from exc

    window = args.window if args.window is not None else stored.get("window", WINDOW_FRAMES)
    if not 0 <= window <= 30:
        raise RoughCutError("--window is between 0 and 30 frames")
    picked = kept.get("picked", []) if args.points is None else [seconds(t) for t in args.points]
    beat_one = kept.get("beat_one") if args.beat_one is None else seconds(args.beat_one)
    return {
        "track": track,
        "cues": cues,
        "mode": MODES[args.mode] if args.mode else stored.get("mode", "key-moments"),
        "mode_chosen": bool(args.mode) or bool(stored.get("mode_chosen")),
        "scenes": stored.get("scenes", []) if args.scenes is None else list(args.scenes),
        "protect": stored.get("protect", []) if args.protect is None else list(args.protect),
        "window": window,
        "picked": sorted(picked),
        "beat_one": beat_one,
    }


def _summary(section: Section) -> str:
    span = f"{section.start:.0f} to {section.end:.0f} s"
    if section.accepted:
        return f"{span}: {section.bpm:g} BPM, {section.support:.0%} of beats on an attack"
    return f"{span}: no steady beat ({section.support:.0%} of beats on an attack)"


def _run_cues(args: argparse.Namespace, job: Job, stored: dict, settings: dict) -> dict:
    """Several songs, each from its own scene.  Beats are matched in programme time."""
    cues, mode = settings["cues"], settings["mode"]
    if not job.timeline_file.is_file():
        raise RoughCutError("a --cue starts at a scene, so run 'storyboard build' first")
    analyses = {track: analyze_track(track) for track in dict.fromkeys(c["track"] for c in cues)}
    media_doc = load_media(job.media_file)
    places = validate_places(read_json(job.places_file)) if job.places_file.is_file() else None
    waiting = require_applied(job) if args.apply else None
    current = load_timeline(job.timeline_file, media=media_doc, places=places)
    timeline = copy.deepcopy(current)
    rate = parse_rate(timeline["rate"])
    notes: list[str] = []
    if not settings["mode_chosen"]:
        notes.append("nobody chose yet, so key moments (A) is assumed; ask the user")
    edited = undo(timeline, stored.get("moves", []))
    if edited:
        notes.append(f"changed since the last match, so left where they are: {', '.join(edited)}")
    wanted = [{**c, "entry": media_entry(job, media_doc, c["track"])} for c in cues]
    for cue in wanted:
        cue["audible"] = audible_seconds(cue["track"], parse_fraction(cue["entry"]["duration"]))
    items, said = place_cues(timeline, wanted)
    notes += said + match_loudness(items, [c["track"] for c in cues], rate)
    unknown = [s for s in settings["scenes"] if s not in {x["id"] for x in timeline.get("scenes", [])}]
    if unknown:
        raise RoughCutError(f"there is no scene {', '.join(unknown)}; see the storyboard for the scene order")
    beats = cue_beats(items, [beat_list(analyses[c["track"]], [], None) for c in cues], rate)
    matched, left = [], []
    if mode == "off" or not beats:
        for cut in picture_cuts(timeline):
            cut.after.pop("beat", None)
    else:
        matched, left = match(job, timeline, media_doc, beats, Fraction(0), mode=mode, scenes=settings["scenes"],
                              protect=settings["protect"], window=settings["window"])
        notes += _photo_note(timeline)
    timeline.setdefault("features", {})["beat_match"] = mode if beats else "off"
    heard = [
        {"song": c["track"].name, "scene": c["scene"], "item": i["id"], "bpm": analyses[c["track"]]["bpm"],
         "from": round(float(frames_to_seconds(i["at"], rate)), 2),
         "to": round(float(frames_to_seconds(i["at"] + i["frames"], rate)), 2)}
        for c, i in zip(cues, items)
    ]
    result = {"command": "music", "ok": True, "cues": heard, "mode": MODE_TEXT[mode], "beats": len(beats),
              "matched" if args.apply else "would_match": matched, "off_beat": left}
    if not settings["mode_chosen"]:
        result["question"] = QUESTION
    moves = stored.get("moves", [])
    if args.apply:
        write_json(job.media_file, media_doc)
        if waiting is not None and waiting.requests != timeline.get("requests", []):
            timeline["requests"] = waiting.requests
        if timeline != current or not job.storyboard_file.is_file():
            commit(job, timeline, media_doc, places)
        result["revision"] = timeline["revision"]
        moves = [{"item": m["item"], "frames": m["moved"], "state": _state(timeline, m["item"])}
                 for m in matched if m["moved"]]
    else:
        matched = stored.get("matched", [])
        notes.append("nothing changed yet; run 'music --apply' to place the songs and move these cuts")
    first = analyses[cues[0]["track"]]
    write_json(job.music_file, validate_music({
        "schema": 1, "track": str(cues[0]["track"]), "media": items[0]["media"], "mode": mode,
        "mode_chosen": settings["mode_chosen"], "bpm": first["bpm"],
        "cues": [{"track": str(c["track"]), "scene": c["scene"], "skip": frac_str(c["skip"])} for c in cues],
        # With cues the beats are in programme seconds, not song seconds.
        "beats": [{"t": frac_str(fraction_from_float(b["at"])), "strength": round(b["strength"], 3)} for b in beats],
        "sections": [], "points": [], "picked": [], "beat_one": None,
        "scenes": settings["scenes"], "protect": settings["protect"], "window": settings["window"],
        "matched": matched, "moves": moves,
    }))
    result["notes"] = notes
    return result


def run_music_command(args: argparse.Namespace) -> dict:
    job = job_from_args(args)
    if args.apply and job.timeline_file.is_file() and any(
        item.get("bookend") for item in main_track(read_json(job.timeline_file))["items"]
    ):
        raise RoughCutError("Remove opening and ending scenes before replacing music, then reapply them to sync the new beats.")
    stored = read_json(job.music_file) if job.music_file.is_file() else {}
    settings = _settings(args, stored)
    track, mode = settings["track"], settings["mode"]
    cues = settings["cues"]
    if cues:
        return _run_cues(args, job, stored, settings)
    analysis = analyze_track(track)
    beats = beat_list(analysis, settings["picked"], settings["beat_one"])
    accepted = [s for s in analysis["sections"] if s.accepted]
    result: dict = {
        "command": "music", "ok": True, "track": track.name, "mode": MODE_TEXT[mode],
        "bpm": analysis["bpm"], "beats": len(beats), "sections": [_summary(s) for s in analysis["sections"]],
    }
    notes: list[str] = []
    if not settings["mode_chosen"]:
        result["question"] = QUESTION
        notes.append("nobody chose yet, so key moments (A) is assumed; ask the user")
    if len(accepted) < len(analysis["sections"]):
        where = "the whole soundtrack" if not accepted else "parts of the soundtrack"
        result["no_beat"] = (
            f"There is no steady beat in {where}. These are the biggest changes there, in song seconds. "
            "Listen, then give the ones you want with --points."
        )
        result["points"] = analysis["points"]
    if beats and settings["beat_one"] is None:
        notes.append("bars are not numbered: listen for a first beat of a bar and pass it as --beat-one SECONDS")

    media_doc = load_media(job.media_file)
    places = validate_places(read_json(job.places_file)) if job.places_file.is_file() else None
    moves, matched = stored.get("moves", []), []
    media_id = stored.get("media")
    built = job.timeline_file.is_file()
    if args.apply and not built:
        raise RoughCutError("there is no timeline yet; run 'storyboard build' first, then 'music --apply'")
    if built:
        waiting = require_applied(job) if args.apply else None
        current = load_timeline(job.timeline_file, media=media_doc, places=places)
        timeline = copy.deepcopy(current)
        edited = undo(timeline, moves)
        if edited:
            notes.append(f"changed since the last match, so left where they are: {', '.join(edited)}")
        entry = media_entry(job, media_doc, track)
        media_id = entry["id"]
        notes += place(timeline, entry, audible_seconds(track, parse_fraction(entry["duration"])))
        rate = parse_rate(timeline["rate"])
        song = next(i for t in timeline["tracks"] if t.get("role") == "music" for i in t["items"])
        song_at = frames_to_seconds(song["at"], rate) - parse_fraction(song["in"])
        unknown = [s for s in settings["scenes"] if s not in {x["id"] for x in timeline.get("scenes", [])}]
        if unknown:
            raise RoughCutError(f"there is no scene {', '.join(unknown)}; see the storyboard for the scene order")
        left: list[str] = []
        if mode == "off" or not beats:
            for cut in picture_cuts(timeline):
                cut.after.pop("beat", None)
        else:
            matched, left = match(job, timeline, media_doc, beats, song_at, mode=mode, scenes=settings["scenes"],
                                  protect=settings["protect"], window=settings["window"])
            notes += _photo_note(timeline)
        timeline.setdefault("features", {})["beat_match"] = mode if beats else "off"
        result["matched" if args.apply else "would_match"] = matched
        result["off_beat"] = left
        if args.apply:
            write_json(job.media_file, media_doc)
            if waiting is not None and waiting.requests != timeline.get("requests", []):
                timeline["requests"] = waiting.requests
            if timeline != current or not job.storyboard_file.is_file():
                commit(job, timeline, media_doc, places)
            result["revision"] = timeline["revision"]
            moves = [{"item": m["item"], "frames": m["moved"], "state": _state(timeline, m["item"])}
                     for m in matched if m["moved"]]
        else:
            matched = stored.get("matched", [])
            notes.append("nothing changed yet; run 'music --apply' to place the soundtrack and move these cuts")
    elif mode != "off":
        notes.append("build the storyboard, then run 'music --apply'")

    document = {
        "schema": 1, "track": str(track), "media": media_id, "mode": mode, "mode_chosen": settings["mode_chosen"],
        "bpm": analysis["bpm"],
        "beats": [
            {"t": frac_str(fraction_from_float(b["at"])), "strength": round(b["strength"], 3),
             **({"picked": True} if b["picked"] else {}), **{k: b[k] for k in ("bar", "beat") if k in b}}
            for b in beats
        ],
        "sections": [
            {"start": frac_str(fraction_from_float(s.start)), "end": frac_str(fraction_from_float(s.end)),
             "accepted": s.accepted, "bpm": s.bpm, "support": round(s.support, 3), "regularity": round(s.pulse, 3)}
            for s in analysis["sections"]
        ],
        "points": analysis["points"], "picked": settings["picked"], "beat_one": settings["beat_one"],
        "scenes": settings["scenes"], "protect": settings["protect"], "window": settings["window"],
        "matched": matched, "moves": moves,
    }
    write_json(job.music_file, validate_music(document))
    result["notes"] = notes
    return result
