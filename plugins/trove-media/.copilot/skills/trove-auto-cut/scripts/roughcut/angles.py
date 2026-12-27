"""Build a game cut: dead time removed, angles switched, one sound all through.

Experimental. The result is an ordinary ``timeline.json``. What a game adds is
``timeline["game"]`` (the cameras, their sides, the sound source and their
clocks) and tracks marked ``derived: game``, which are rebuilt from the main
shots after every change:

* a sound track from one camera, with the shots under it muted;
* one disabled ``role: camera`` track per camera, in sync, for the editor.

A picture-only shot keeps its place, so trimming, moving or leaving out a shot
works as in any other cut.
"""
from __future__ import annotations

import math
import shlex
from collections import OrderedDict
from dataclasses import dataclass
from fractions import Fraction
from typing import Optional

from . import rally
from .common import (
    Job,
    RoughCutError,
    ceil_frames,
    floor_frames,
    frac_str,
    frames_to_seconds,
    job_from_args,
    parse_fraction,
    parse_rate,
    read_json,
    sibling_script,
    snap_to_frame,
)
from .formats import clip_rate
from .sheets import clock_label
from .sync import clock_between
from .timeline import all_ids, load_media, load_timeline, main_track, media_index, validate_sync

EXPERIMENTAL = "experimental: not yet proven on a real two-camera game; watch every rally before sharing"
SIDES = ("left", "right", "neutral")
HOLD_S = 3          # inside a rally an angle stays at least this long
DERIVED = "game"
SOUND_TRACK = "game-sound"
SYNCED = ("verified", "user-set")


# ── the cameras ──────────────────────────────────────────────────────────────

class Rig:
    """The cameras of one game, and which of their files hold a given moment."""

    def __init__(self, sync: dict, media_doc: dict):
        self.sync = validate_sync(sync)
        self.media = media_index(media_doc)
        self.cameras: OrderedDict[str, dict] = OrderedDict()
        self.by_media: dict[str, str] = {}
        for camera in sorted(sync.get("cameras", []), key=lambda c: str(c.get("label") or c["id"])):
            label = str(camera.get("label") or camera["id"])
            recordings = [r for r in camera.get("recordings") or [] if r["media"] in self.media]
            self.cameras[label] = {"id": camera["id"], "recordings": recordings}
            for recording in recordings:
                self.by_media[recording["media"]] = label

    def label(self, name: str) -> str:
        wanted = str(name).strip().lower()
        for label, camera in self.cameras.items():
            if wanted in (label.lower(), str(camera["id"]).lower()):
                return label
        known = ", ".join(f"{label} ({camera['id']})" for label, camera in self.cameras.items())
        raise RoughCutError(f"there is no camera {name!r}; cameras are {known or 'none: run sync first'}")

    def cover(self, label: str, media_id: str, start: Fraction, frames: int, rate: Fraction,
              *, snap: bool = True) -> list[tuple[int, int, str, Fraction]]:
        """``(first frame, frames, media, in)`` where ``label`` recorded the range.

        The range is ``frames`` programme frames from ``start`` seconds into
        ``media_id``.  A camera that is not synced to that file, or was not
        recording, has no piece there.
        """
        if self.by_media.get(media_id) == label:
            return [(0, frames, media_id, start)]
        pieces = []
        for recording in self.cameras.get(label, {}).get("recordings", []):
            target = recording["media"]
            try:
                shift, scale = clock_between(self.sync, media_id, target)
            except RoughCutError:
                continue
            entry = self.media[target]
            source_rate, duration = parse_rate(entry["rate"]), parse_fraction(entry["duration"])
            first = max(0, math.ceil((-shift / scale - start) * rate - Fraction(1, 2)))
            if first >= frames:
                continue
            begin = max(Fraction(0), shift + (start + first / rate) * scale)
            if snap:
                begin = snap_to_frame(begin, source_rate)
            count = min(frames - first, floor_frames(duration - begin + Fraction(1, 1000), rate))
            if count > 0:
                pieces.append((first, count, target, begin))
        result, end = [], 0
        for first, count, target, begin in sorted(pieces):
            if first < end:  # overlapping files of one camera: keep the earlier one
                count -= end - first
                begin += frames_to_seconds(end - first, rate)
                first = end
            if count > 0:
                result.append((first, count, target, begin))
                end = first + count
        return result

    def full(self, label: str, media_id: str, start: Fraction, frames: int, rate: Fraction,
             *, snap: bool = True) -> Optional[list[tuple[int, int, str, Fraction]]]:
        """:meth:`cover`, or None unless the camera has every frame."""
        pieces = self.cover(label, media_id, start, frames, rate, snap=snap)
        end = 0
        for first, count, _, _ in pieces:
            if first != end:
                return None
            end = first + count
        return pieces if end == frames else None


def usable_sync(job: Job, job_doc: dict, media_doc: dict, sync: dict) -> dict:
    """The part of sync.json a cut may use: synced recordings whose file is there."""
    media = media_index(media_doc)
    cameras = []
    for camera in validate_sync(sync).get("cameras", []):
        keep = [
            {key: r.get(key) for key in ("media", "duration", "status", "offset_s", "drift_ppm", "group")}
            for r in camera.get("recordings") or []
            if r.get("status") in SYNCED and r.get("offset_s") is not None
            and r["media"] in media and job.media_path(media[r["media"]]["path"], job_doc).is_file()
        ]
        if keep:
            cameras.append({"id": camera["id"], "label": camera.get("label"), "status": camera["status"], "recordings": keep})
    return {"schema": 1, "cameras": cameras}


def load_sync(job: Job) -> dict:
    if not job.sync_file.is_file():
        raise RoughCutError("there is no sync.json; run 'sync' first")
    return validate_sync(read_json(job.sync_file))


def _sync_number(value):
    """A sync number as an exact Fraction, or the value unchanged if malformed."""
    if value is None:
        return None
    try:
        if isinstance(value, float):
            return Fraction(str(value))
        return parse_fraction(value)
    except (ValueError, TypeError):
        return value


def _sync_recording(recording: dict) -> dict:
    drift = recording.get("drift_ppm")
    return {
        "media": recording.get("media"),
        "duration": _sync_number(recording.get("duration")),
        "status": recording.get("status"),
        "offset_s": _sync_number(recording.get("offset_s")),
        "drift_ppm": Fraction(0) if drift is None else _sync_number(drift),
        "group": recording.get("group"),
    }


def _sync_view(sync: dict, job: Optional[Job] = None, job_doc: Optional[dict] = None,
               media_doc: Optional[dict] = None) -> dict[str, dict]:
    """The usable part of a sync document, normalised for comparison.

    Missing ``drift_ppm`` and ``0`` mean the same clock.  When ``media_doc``
    is given, only recordings whose file is still there count, as in
    :func:`usable_sync`.
    """
    media = media_index(media_doc) if media_doc is not None else None
    cameras: dict[str, dict] = {}
    for camera in (sync or {}).get("cameras", []) or []:
        keep = []
        for recording in camera.get("recordings") or []:
            if recording.get("status") not in SYNCED or recording.get("offset_s") is None:
                continue
            media_id = recording.get("media")
            if media is not None:
                entry = media.get(media_id)
                if entry is None:
                    continue
                if job is not None and job_doc is not None:
                    try:
                        if not job.media_path(entry["path"], job_doc).is_file():
                            continue
                    except (KeyError, OSError, RoughCutError):
                        continue
            keep.append(_sync_recording(recording))
        if keep:
            camera_id = camera.get("id")
            cameras[str(camera_id)] = {
                "id": camera_id,
                "label": str(camera.get("label") or camera_id),
                "status": camera.get("status"),
                "recordings": {r["media"]: r for r in keep},
            }
    return cameras


def stale_game(job: Job, timeline: dict) -> list[str]:
    """A game cut built on cameras or clocks that sync.json no longer gives."""
    game = timeline.get("game")
    if not game:
        return []
    old = _sync_view(game.get("sync") or {})
    sync = load_sync(job) if job.sync_file.is_file() else {}
    job_doc = media_doc = None
    try:
        job_doc = job.load()
        media_doc = load_media(job.media_file)
    except (RoughCutError, OSError):
        job_doc = media_doc = None
    new = _sync_view(sync, job, job_doc, media_doc)
    changed: set[str] = set()
    for camera_id in sorted(set(old) | set(new)):
        before, after = old.get(camera_id), new.get(camera_id)
        if before is None or after is None:
            camera = after or before
            changed.add(f"camera {camera['label']}")
            continue
        if before["label"] != after["label"]:
            changed.add(f"camera {before['label']} is now {after['label']}")
        if before["status"] != after["status"]:
            changed.add(f"camera {after['label']}")
        for media_id in sorted(set(before["recordings"]) | set(after["recordings"])):
            if before["recordings"].get(media_id) != after["recordings"].get(media_id):
                changed.add(str(media_id))
    if not changed:
        return []
    return [f"sync changed for {', '.join(sorted(changed))} since the game cut was built; run 'angles apply' again"]


# ── derived tracks ───────────────────────────────────────────────────────────

def is_derived(track: dict) -> bool:
    return track.get("derived") == DERIVED


def _add(items: list[dict], piece: dict, rate: Fraction) -> None:
    """Append, joining pieces that are one unbroken run of the same file."""
    last = items[-1] if items else None
    if (
        last and last["media"] == piece["media"] and last["at"] + last["frames"] == piece["at"]
        and abs(parse_fraction(last["in"]) + frames_to_seconds(last["frames"], rate) - parse_fraction(piece["in"])) < 1 / rate
    ):
        last["frames"] += piece["frames"]
    else:
        items.append(piece)


def _drift_over_frame(rig: Rig, source_media: str, target_media: str, frames: int) -> Fraction:
    """How far a target camera drifts from its source over ``frames``, in frames."""
    try:
        _, scale = clock_between(rig.sync, source_media, target_media)
    except RoughCutError:
        return Fraction(0)
    return abs(scale - 1) * frames


def rebuild(timeline: dict, media_doc: dict) -> list[str]:
    """Make the sound and angle tracks again from the main shots.  Safe to repeat."""
    game = timeline.get("game")
    if not game:
        return []
    rate = parse_rate(timeline["rate"])
    rig = Rig(game["sync"], media_doc)
    timeline["tracks"] = [t for t in timeline["tracks"] if not is_derived(t)]
    sound: list[dict] = []
    angles: dict[str, list[dict]] = {label: [] for label in rig.cameras}
    own_sound = []
    silent_sound = []
    drift: dict[tuple[str, str], Fraction] = {}

    def watch_drift(source_media: str, target_media: str, source: str, target: str, frames: int) -> None:
        amount = _drift_over_frame(rig, source_media, target_media, frames)
        if amount > 1 and amount > drift.get((source, target), Fraction(0)):
            drift[(source, target)] = amount

    for item in main_track(timeline)["items"]:
        label = rig.by_media.get(item.get("media")) if item["type"] == "clip" else None
        item.pop("mute", None)
        item.pop("camera", None)
        if label is None:
            continue
        item["camera"] = label
        start = parse_fraction(item["in"])

        def piece(first: int, count: int, media_id: str, begin: Fraction) -> dict:
            return {"type": "clip", "media": media_id, "in": frac_str(begin), "at": item["at"] + first,
                    "frames": count, "status": "approved"}

        heard = rig.full(game["sound"], item["media"], start, item["frames"], rate, snap=False) if game["sound"] in rig.cameras else None
        missing_audio = bool(heard) and any(not rig.media[part[2]].get("has_audio") for part in heard)
        if heard and not missing_audio:
            item["mute"] = True
            for part in heard:
                watch_drift(item["media"], part[2], label, game["sound"], part[1])
                _add(sound, piece(*part), rate)
        elif missing_audio:
            silent_sound.append(item["id"])
        else:
            own_sound.append(item["id"])
        for other in rig.cameras:
            if other != label:
                for part in rig.cover(other, item["media"], start, item["frames"], rate):
                    watch_drift(item["media"], part[2], label, other, part[1])
                    _add(angles[other], {**piece(*part), "camera": other}, rate)

    used = all_ids(timeline)

    def number(items: list[dict], prefix: str) -> list[dict]:
        count = 0
        for entry in items:
            count += 1
            while f"{prefix}{count:03d}" in used:
                count += 1
            entry["id"] = f"{prefix}{count:03d}"
            used.add(entry["id"])
        return items

    for label, items in angles.items():
        if items:
            timeline["tracks"].append({
                "id": f"cam-{label}", "kind": "video", "role": "camera", "camera": label, "enabled": False,
                "derived": DERIVED, "items": number(items, f"a{label.lower()}-"),
            })
    if sound:
        track = {"id": SOUND_TRACK, "kind": "audio", "role": "sound", "camera": game["sound"], "enabled": True,
                 "derived": DERIVED, "items": number(sound, "snd-")}
        first_audio = next((i for i, t in enumerate(timeline["tracks"]) if t.get("kind") == "audio"), len(timeline["tracks"]))
        timeline["tracks"].insert(first_audio, track)
    notes = []
    if own_sound:
        notes.append(f"camera {game['sound']} was not recording for all of {', '.join(own_sound)}, so "
                     "those shots keep their own sound")
    if silent_sound:
        notes.append(f"camera {game['sound']} has no sound in {', '.join(silent_sound)}, so "
                     "those shots keep their own sound")
    for (source, target), amount in sorted(drift.items()):
        notes.append(f"camera {target} drifts more than a frame from camera {source} over a shot "
                     f"({float(amount):.1f} frames); sync drift is not corrected")
    return notes


# ── the rules of a switch ────────────────────────────────────────────────────

def reverses(sides: dict, a: str, b: str) -> bool:
    """True when the cut from ``a`` to ``b`` turns the direction of play around."""
    return {sides.get(a), sides.get(b)} == {"left", "right"}


@dataclass
class Segment:
    """One kept stretch of the wide camera's recording."""

    media: str
    start: Fraction          # source seconds
    frames: int
    rally: bool              # an in-play range overlaps it
    continues: bool = False  # the same play as the segment before, across a file break


def segments(rig: Rig, wide: str, rallies: dict, rate: Fraction) -> tuple[list[Segment], list[tuple[str, Fraction, Fraction, int]]]:
    """``(kept stretches, removed (media, from, to, stretches before it))``."""
    recordings = sorted(rig.cameras[wide]["recordings"], key=lambda r: (str(r.get("group")), parse_fraction(r["offset_s"])))
    before, after = parse_fraction(rallies["before_s"]), parse_fraction(rallies["after_s"])
    found: list[Segment] = []
    removed: list[tuple[str, Fraction, Fraction, int]] = []
    previous = None  # (media, end, ended in play) of a file whose last moment is in the cut
    for recording in recordings:
        media_id = recording["media"]
        entry = rig.media[media_id]
        duration, source_rate = parse_fraction(entry["duration"]), parse_rate(entry["rate"])
        ranges = [r for r in rallies["ranges"] if r["media"] == media_id]
        if not ranges:
            raise RoughCutError(f"{media_id} of the wide camera has no rally ranges; run 'rally mark --media {media_id}' first")
        kept, gone = rally.kept_spans(ranges, duration, before, after)
        playing = rally.union([(parse_fraction(r["in"]), parse_fraction(r["out"])) for r in ranges if r["label"] == "in-play"])
        events = sorted([(a, b, True) for a, b in kept] + [(a, b, False) for a, b in gone])
        ends_kept = False
        previous_play_end = False
        shown = Fraction(0)  # where the shots of this file end so far
        for a, b, keep in events:
            if not keep:
                # Begin and end where the shots do, so restoring it repeats no frame.
                a, b = max(a, shown), b if b >= duration else floor_frames(b, source_rate) / source_rate
                if b > a:
                    removed.append((media_id, a, b, len(found)))
                continue
            start = floor_frames(a, source_rate) / source_rate  # earlier keeps more
            frames = min(ceil_frames(b - start, rate), floor_frames(duration - start + Fraction(1, 1000), rate))
            if frames < 1:
                continue
            starts_playing = any(low <= a < high for low, high in playing)
            ends_playing = any(low < b <= high for low, high in playing)
            joined = False
            if a == 0 and previous and previous[2] and starts_playing:
                shift, scale = clock_between(rig.sync, previous[0], media_id)
                joined = abs(shift + previous[1] * scale) < 1
            found.append(Segment(media_id, start, frames, any(low < b and high > a for low, high in playing), joined))
            ends_kept = b >= duration
            previous_play_end = ends_playing
            shown = start + frames / rate
        previous = (media_id, duration, previous_play_end) if ends_kept else None
    return found, removed


@dataclass
class Shot:
    camera: str
    media: str
    start: Fraction
    frames: int
    segment: int


def plan_shots(rig: Rig, wide: str, sides: dict, cuts: list[Segment], moments: list[tuple[str, Fraction, Optional[str]]],
               rate: Fraction) -> tuple[list[Shot], list[str]]:
    """Choose a camera for every frame.  When in doubt, the wide camera stays."""
    cycle = [wide, *(label for label in rig.cameras if label != wide)]
    hold = ceil_frames(Fraction(HOLD_S), rate)
    shots: list[Shot] = []
    notes: list[str] = []
    crossed: list[str] = []
    used: set[int] = set()
    turn = 0
    previous: Optional[str] = None
    for number, cut in enumerate(cuts):
        when = f"{cut.media} at {clock_label(float(cut.start))}"

        def has(label: str, first: int = 0) -> bool:
            return rig.full(label, cut.media, cut.start + first / rate, cut.frames - first, rate) is not None

        if cut.continues and previous:
            current = previous
        elif cut.rally:
            current = cycle[turn % len(cycle)]
            turn += 1
        else:
            current = wide
        if not has(current):
            notes.append(f"camera {current} was not recording for all of the stretch from {when}; the wide camera is used")
            current = wide
        if previous and current != previous:
            if cut.continues and reverses(sides, previous, current):
                current = previous if has(previous) else wide
            elif cut.frames < hold and has(previous):
                current = previous
            if reverses(sides, previous, current):
                crossed.append(clock_label(float(cut.start)))
        changes = [(0, current)]
        for index, (media_id, at, asked) in enumerate(moments):
            if media_id != cut.media:
                continue
            # Halves go one way: banker's rounding would shorten some 3 s holds by a frame.
            offset = math.floor((at - cut.start) * rate + Fraction(1, 2))
            if not 0 <= offset < cut.frames:
                continue
            used.add(index)
            where = f"moment {clock_label(float(at))}"
            if offset - changes[-1][0] < hold or cut.frames - offset < hold:
                notes.append(f"{where}: not switched, an angle would be held for less than {HOLD_S} s")
                continue
            if asked is None:
                after = cycle[cycle.index(current) + 1:] + cycle[:cycle.index(current)]
                target = next((c for c in after if not reverses(sides, current, c) and has(c, offset)), None)
                if target is None:
                    notes.append(f"{where}: not switched, no other camera can take over there")
                    continue
            else:
                target = asked
                if not has(target, offset):
                    notes.append(f"{where}: camera {target} is not synced or not recording there; using the wide camera")
                    target = wide
            if target == current:
                continue
            if reverses(sides, current, target):
                notes.append(f"{where}: not switched, going from {current} to {target} would reverse the direction of play")
                continue
            changes.append((offset, target))
            current = target
        for position, (offset, label) in enumerate(changes):
            end = changes[position + 1][0] if position + 1 < len(changes) else cut.frames
            for first, count, media_id, begin in rig.full(label, cut.media, cut.start + offset / rate, end - offset, rate):
                shots.append(Shot(label, media_id, begin, count, number))
        previous = current
    if crossed:
        notes.append(f"{len(crossed)} switch(es) between rallies cross the line of play, at {', '.join(crossed[:12])}"
                     + (" and more" if len(crossed) > 12 else ""))
    missed = len(moments) - len(used)
    if missed:
        notes.append(f"{missed} moment(s) fall in removed time or outside the wide camera's files")
    return shots, notes


def violations(timeline: dict, sides: dict, rig: Rig) -> set[tuple]:
    """Short angles and reversed directions inside stretches of unbroken play."""
    rate = parse_rate(timeline["rate"])
    items = main_track(timeline)["items"]

    def unbroken(a: dict, b: dict) -> bool:
        if a["at"] + a["frames"] != b["at"] or not a.get("camera") or not b.get("camera"):
            return False
        try:
            shift, scale = clock_between(rig.sync, a["media"], b["media"])
        except RoughCutError:
            return False
        end = parse_fraction(a["in"]) + frames_to_seconds(a["frames"], rate)
        return abs(shift + end * scale - parse_fraction(b["in"])) < Fraction(1, 2) / rate

    blocks: list[list[list[dict]]] = []  # block -> run of one camera -> shots
    for index, item in enumerate(items):
        if index and unbroken(items[index - 1], item):
            if item["camera"] == items[index - 1]["camera"]:
                blocks[-1][-1].append(item)
            else:
                blocks[-1].append([item])
        else:
            blocks.append([[item]])
    found: set[tuple] = set()
    hold = ceil_frames(Fraction(HOLD_S), rate)
    for runs in blocks:
        if len(runs) < 2:
            continue
        for run in runs:
            if sum(i["frames"] for i in run) < hold:
                found.add(("short", run[0]["id"]))
        for a, b in zip(runs, runs[1:]):
            if reverses(sides, a[0]["camera"], b[0]["camera"]):
                found.add(("reversed", a[-1]["id"], b[0]["id"]))
    return found


# ── commands ─────────────────────────────────────────────────────────────────

def _pairs(values: list[str], rig: Rig) -> dict[str, str]:
    sides = {}
    for value in values:
        name, _, side = value.partition("=")
        side = side.strip().lower()
        side = "neutral" if side in ("end", "wide") else side
        if side not in SIDES:
            raise RoughCutError(f"--side {value!r}: write CAMERA=left, right or neutral (end-line)")
        sides[rig.label(name)] = side
    return sides


def _moments(path: str, rig: Rig, names: Rig, wide: str) -> list[tuple[str, Fraction, Optional[str]]]:
    """``[{"media"?, "at": seconds, "camera"?}]`` as times in the wide camera's files."""
    doc = read_json(path)
    wide_files = [r["media"] for r in rig.cameras[wide]["recordings"]]
    if not isinstance(doc, list):
        raise RoughCutError('--moments needs a list such as [{"at": "12.4", "camera": "B"}]')
    result = []
    for number, entry in enumerate(doc, 1):
        try:
            media_id = entry.get("media") or (wide_files[0] if len(wide_files) == 1 else None)
            if media_id is None:
                raise ValueError("say which file with 'media'; the wide camera has several")
            at = parse_fraction(str(entry["at"]))
            camera = names.label(entry["camera"]) if entry.get("camera") else None
            if media_id not in wide_files:  # a time from another camera
                for target in wide_files:
                    shift, scale = clock_between(rig.sync, media_id, target)
                    moved = shift + at * scale
                    if 0 <= moved < parse_fraction(rig.media[target]["duration"]):
                        media_id, at = target, moved
                        break
            result.append((media_id, at, camera))
        except (ValueError, KeyError, TypeError, AttributeError, RoughCutError) as exc:
            raise RoughCutError(f"moment {number}: {exc}") from exc
    return sorted(result, key=lambda m: (m[0], m[1]))


def _plan(job: Job, job_doc: dict, media_doc: dict) -> dict:
    """What there is to choose from.  Writes nothing."""
    sync = load_sync(job)
    rig = Rig(usable_sync(job, job_doc, media_doc, sync), media_doc)
    everything = Rig(sync, media_doc)
    rallies = rally.load_rallies(job)
    marked = {r["media"] for r in rallies["ranges"]}
    cameras = []
    for label, camera in everything.cameras.items():
        usable = rig.cameras.get(label, {}).get("recordings", [])
        cameras.append({
            "camera": label, "id": camera["id"],
            "files": [r["media"] for r in camera["recordings"]],
            "synced_s": round(float(sum(parse_fraction(r["duration"]) for r in usable)), 1),
            "not_usable": [r["media"] for r in camera["recordings"] if r["media"] not in {u["media"] for u in usable}],
            "rallies_marked": [r["media"] for r in usable if r["media"] in marked],
        })
    best = max(cameras, key=lambda c: c["synced_s"], default=None)
    return {
        "cameras": cameras,
        "suggested_wide": best["camera"] if best and best["synced_s"] else None,
        "next": "The suggestion is only the camera with the most synced footage. Look at the sheets, ask the user which "
                "camera is the safe wide one and which side of the court each is on, then run "
                "'angles apply --wide CAM --side CAM=left|right|neutral' for every camera.",
    }


def _dec(value: Fraction) -> str:
    return f"{float(value):.6f}"


def _apply(job: Job, job_doc: dict, media_doc: dict, args) -> dict:
    from .storyboard import _load_places, commit, from_draft, require_applied

    waiting = require_applied(job)
    sync = load_sync(job)
    rig = Rig(usable_sync(job, job_doc, media_doc, sync), media_doc)
    names = Rig(sync, media_doc)  # every camera, also the ones a cut may not use
    if not args.wide:
        raise RoughCutError("say which camera is the safe wide one with --wide; 'angles plan' lists them")

    def usable(name: str) -> str:
        label = names.label(name)
        if label not in rig.cameras:
            raise RoughCutError(f"camera {label} is not synced, or its files are missing, so it cannot be used here")
        return label

    wide = usable(args.wide)
    sides = _pairs(args.side or [], names)
    missing = [label for label in rig.cameras if label not in sides]
    if missing:
        raise RoughCutError("say which side of the court each camera is on: "
                            + " ".join(f"--side {label}=left|right|neutral" for label in missing))
    sound = usable(args.sound) if args.sound else wide
    if not any(rig.media[r["media"]].get("has_audio") for r in rig.cameras[sound]["recordings"]):
        raise RoughCutError(f"camera {sound} has no sound; choose another with --sound")
    rallies = rally.load_rallies(job)
    places = _load_places(job)
    previous = None
    if job.timeline_file.is_file():
        previous = load_timeline(job.timeline_file, media=media_doc, places=places)
        previous = {**previous, "rejected": [e for e in previous.get("rejected", []) if not e.get("game")]}

    # The timeline's rate is needed before the shots can be counted in frames.
    wide_entry = rig.media[rig.cameras[wide]["recordings"][0]["media"]]
    rate = clip_rate(wide_entry)
    cuts, removed = segments(rig, wide, rallies, rate)
    moments = _moments(args.moments, rig, names, wide) if args.moments else []
    shots, notes = plan_shots(rig, wide, sides, cuts, moments, rate)
    notes += [f"camera {label} is not synced, or its files are missing, so it is not used"
              for label in names.cameras if label not in rig.cameras]
    if not shots:
        raise RoughCutError("nothing is left to show; correct the rally ranges with 'rally set'")

    scenes: list[dict] = []
    titles: dict[int, str] = {}
    for number, cut in enumerate(cuts):
        kind = "Rally" if cut.rally else "Unmarked play"
        titles[number] = f"{kind} {sum(1 for c in cuts[:number + 1] if c.rally == cut.rally)}"
    for index, shot in enumerate(shots, 1):
        if not scenes or shot.segment != shots[index - 2].segment:
            scenes.append({"title": titles[shot.segment], "items": []})
        scenes[-1]["items"].append({"id": f"g{index:03d}", "type": "clip", "media": shot.media,
                                    "in": _dec(shot.start), "length": _dec(shot.frames / rate)})
    left_out = [
        {"id": f"dead{index:03d}", "media": media_id, "in": _dec(a), "out": _dec(b), "reason": "dead time between rallies"}
        for index, (media_id, a, b, _) in enumerate(removed, 1)
    ]
    size = wide_entry.get("size")
    draft = {
        "title": "Game cut (experimental)", "rate": frac_str(rate), "scenes": scenes, "left_out": left_out,
        "assumptions": [f"Experimental game cut. Camera {wide} is the safe wide one; the sound is from camera {sound}."],
    }
    if size and size[0] > size[1]:
        draft["size"] = [size[0] // 2 * 2, size[1] // 2 * 2]
        chosen = ((previous or {}).get("features") or {}).get("resolution")
        if chosen:  # with 'storyboard size'; a new game cut keeps the camera's size
            draft["resolution"] = chosen
    timeline = from_draft(draft, media_doc, places, previous)
    # Where each removed stretch was, so that 'storyboard restore' puts it back there.
    ids = [item["id"] for item in main_track(timeline)["items"]]
    by_id = {entry["id"]: entry for entry in timeline["rejected"]}
    for index, (_, _, _, before) in enumerate(removed, 1):
        entry = by_id.get(f"dead{index:03d}")
        shown = sum(1 for shot in shots if shot.segment < before)
        if entry:
            entry["game"] = True
            if shown:
                entry["after"] = ids[shown - 1]
    timeline["game"] = {"wide": wide, "sound": sound, "sides": sides, "sync": rig.sync}
    notes += rebuild(timeline, media_doc)
    if waiting is not None:
        timeline["requests"] = waiting.requests
    commit(job, timeline, media_doc, places)

    result = {
        "revision": timeline["revision"], "wide": wide, "sound": sound, "sides": sides,
        "rallies": sum(1 for c in cuts if c.rally), "shots": len(shots),
        "switches": sum(1 for a, b in zip(shots, shots[1:]) if a.camera != b.camera),
        "removed_s": round(float(sum(b - a for _, a, b, _ in removed)), 1),
        "length_s": round(float(sum(s.frames for s in shots) / rate), 1),
        "notes": notes, "storyboard": "storyboard.md",
        "next": "Run 'preview' and watch every rally. Change one shot with 'angles switch SHOT CAMERA'; "
                "restore removed time with 'storyboard restore --id deadNNN'.",
    }
    result.update(_multicam_list(job, job_doc, rig, wide, shots, cuts, rate))
    return result


def _multicam_list(job: Job, job_doc: dict, rig: Rig, wide: str, shots: list[Shot], cuts: list[Segment], rate: Fraction) -> dict:
    """A switch list for trove-ffmpeg's multicam.py, for a quick look at the angles.

    That script measures its own offsets and fills every gap with its first
    camera, so dead time stays in what it renders.  'preview' is the true cut.
    """
    path = job.directory / "multicam-switch.txt"
    path.unlink(missing_ok=True)
    if any(len(camera["recordings"]) != 1 for camera in rig.cameras.values()):
        return {}  # it takes one file per camera
    order = [wide, *(label for label in rig.cameras if label != wide)]
    ranges, shot_index = [], 0
    for number, cut in enumerate(cuts):
        position = 0
        while shot_index < len(shots) and shots[shot_index].segment == number:
            shot = shots[shot_index]
            start = cut.start + position / rate
            ranges.append(f"{_dec(start)}-{_dec(start + shot.frames / rate)}:{order.index(shot.camera)}")
            position += shot.frames
            shot_index += 1
    path.write_text(",".join(ranges) + "\n", encoding="utf-8")
    files = [str(job.media_path(rig.media[rig.cameras[label]["recordings"][0]["media"]]["path"], job_doc)) for label in order]
    quoted = " ".join(shlex.quote(f) for f in files)
    script = shlex.quote(str(sibling_script("trove-ffmpeg", "scripts/multicam.py")))
    return {"quick_look": f'python3 {script} {quoted} --switch "$(cat {shlex.quote(str(path))})" '
                          f"-o {shlex.quote(str(job.directory / 'multicam-look.mp4'))}"}


def _switch(job: Job, job_doc: dict, media_doc: dict, args) -> dict:
    from .storyboard import _load_places, commit, require_applied

    if not args.shot or not args.camera:
        raise RoughCutError("say which shot and which camera: angles switch g004 B")
    waiting = require_applied(job)
    places = _load_places(job)
    timeline = load_timeline(job.timeline_file, media=media_doc, places=places)
    game = timeline.get("game")
    if not game:
        raise RoughCutError("this timeline is not a game cut; run 'angles apply' first")
    stale = stale_game(job, timeline)
    if stale:
        raise RoughCutError(stale[0])
    rate = parse_rate(timeline["rate"])
    rig = Rig(usable_sync(job, job_doc, media_doc, game["sync"]), media_doc)
    everything = Rig(game["sync"], media_doc)
    label = everything.label(args.camera)
    items = main_track(timeline)["items"]
    index = next((i for i, item in enumerate(items) if item["id"] == args.shot), None)
    if index is None or not items[index].get("camera"):
        raise RoughCutError(f"{args.shot} is not a camera shot of this cut")
    shot = items[index]
    if shot.get("locked"):
        raise RoughCutError(f"{args.shot} is locked")
    if shot["camera"] == label:
        raise RoughCutError(f"{args.shot} already shows camera {label}")
    pieces = None
    if label in rig.cameras:
        pieces = rig.full(label, shot["media"], parse_fraction(shot["in"]), shot["frames"], rate)
    if pieces is None:
        raise RoughCutError(f"camera {label} is not synced, or was not recording, for the whole of {args.shot}")
    if len(pieces) > 1:
        raise RoughCutError(f"camera {label} starts a new file inside {args.shot}; it cannot be one shot")
    before = violations(timeline, game["sides"], everything)
    old = shot["camera"]
    _, _, media_id, begin = pieces[0]
    shot.update(media=media_id, **{"in": frac_str(begin)}, camera=label)
    new = violations(timeline, game["sides"], everything) - before
    if any(v[0] == "reversed" for v in new):
        raise RoughCutError(f"camera {label} is across the line from the angle next to it, inside a rally; "
                            "go through a neutral or wide angle")
    if new:
        raise RoughCutError(f"inside a rally every angle stays at least {HOLD_S} s; this switch would break that")
    notes = [
        f"the cut between {a['id']} and {b['id']} now crosses the line of play"
        for a, b in zip(items, items[1:])
        if args.shot in (a["id"], b["id"]) and a.get("camera") and b.get("camera")
        and reverses(game["sides"], a["camera"], b["camera"])
    ]
    notes += rebuild(timeline, media_doc)
    if waiting is not None:
        timeline["requests"] = waiting.requests
    commit(job, timeline, media_doc, places)
    return {"revision": timeline["revision"], "changes": [f"{args.shot} now shows camera {label} instead of {old}"], "notes": notes}


def run_angles_command(args) -> dict:
    job = job_from_args(args)
    job_doc = job.load()
    media_doc = load_media(job.media_file)
    result = {"command": "angles", "action": args.action, "ok": True, "mode": EXPERIMENTAL}
    if args.action == "plan":
        return {**result, **_plan(job, job_doc, media_doc)}
    if args.action == "apply":
        return {**result, **_apply(job, job_doc, media_doc, args)}
    return {**result, **_switch(job, job_doc, media_doc, args)}
