"""A film made only of photos: order, pace, moves and transitions.

``photos film`` writes a draft, never a timeline.  The model opens the sheets,
corrects the draft and builds it like any other cut.
"""
from __future__ import annotations

from datetime import timedelta
from math import isfinite
from pathlib import Path
from typing import Optional

import numpy as np

from .common import Job, RoughCutError, read_json, write_json
from .photos import _look, _order, _shape, _sheet, capture_time, group_bursts, likeness, seconds_between
from .picture import MOVE_ZOOM, fills_frame
from .timeline import load_media

DRAFT = "film-draft.json"
SCENE_GAP_S = 3 * 3600
SHORTEST, LONGEST = 1.6, 9.0
PACES = {"calm": 4.6, "normal": 3.4, "quick": 2.3}
READING_S_PER_WORD = 0.3
# (within a scene, between scenes, seconds of one transition)
LOOKS = {
    "calm": (("dissolve", "blur"), ("black", "blur"), 1.2),
    "cinematic": (("dissolve", "zoom", "blur", "wipe-left"), ("light", "black"), 1.0),
    "display": (("slide-left", "zoom", "wipe-left", "slide-up", "blur", "wipe-right"), ("light", "zoom"), 0.8),
}
MOVES = ("push-in", "pan-right", "push-out", "pan-left")
SIZES = {  # long side first
    "4k": (3840, 2160), "1440p": (2560, 1440), "1080p": (1920, 1080),
}


def film_size(sizes: list[tuple[int, int]], shape: Optional[str] = None) -> tuple[list[int], str]:
    """Keep the native frame where possible, allowing up to 6% enlargement at maximum zoom."""
    if not sizes:
        return [1920, 1080], "landscape"
    if shape is None:
        shape = "portrait" if sum(1 if h > w else -1 for w, h in sizes) > 0 else "landscape"

    def enough(frame: tuple[int, int]) -> bool:
        good = 0
        for photo in sizes:
            fit = max if fills_frame(photo, frame) else min
            good += fit(frame[0] / photo[0], frame[1] / photo[1]) * MOVE_ZOOM <= 1.06
        return good * 4 >= len(sizes) * 3

    for long_side, short in SIZES.values():
        frame = {"landscape": (long_side, short), "portrait": (short, long_side), "square": (short, short)}[shape]
        if enough(frame):
            return list(frame), shape
    return list(frame), shape


def _day_part(hour: int) -> str:
    return ("night" if hour < 5 or hour >= 21 else "early morning" if hour < 8 else "morning" if hour < 12
            else "afternoon" if hour < 17 else "evening")


def scenes_of(entries: list[dict], places: Optional[dict]) -> list[dict]:
    """Photos in capture order, split where the place or the day changes, or after a long pause."""
    pins = [p for p in (places or {}).get("places", []) if p.get("name") and p["name"] != "Unnamed place"]
    where = {media_id: pin for pin in pins for media_id in pin.get("media", [])}
    found: list[dict] = []
    last_pin = None
    for entry in sorted(entries, key=_order):
        pin = where.get(entry["id"])
        utc, wall = capture_time(entry)
        when = wall or utc
        previous = found[-1]["photos"][-1] if found else None
        fresh = previous is None
        if previous is not None:
            gap = seconds_between(previous, entry)
            before = capture_time(previous)[1] or capture_time(previous)[0]
            if pin and last_pin and pin["id"] != last_pin["id"]:
                fresh = True
            elif when is None and before is None:
                fresh = Path(previous["path"]).parent != Path(entry["path"]).parent
            else:
                # A party that ends at two in the morning is still the same day.
                night = timedelta(hours=4)
                fresh = (gap is None or gap > SCENE_GAP_S or (when - night).date() != (before - night).date())
        if fresh:
            found.append({"photos": [], "pin": None, "when": when, "folder": Path(entry["path"]).parent.name})
            last_pin = None
        if pin:
            last_pin = pin
            found[-1]["pin"] = found[-1]["pin"] or pin
        found[-1]["photos"].append(entry)
    for number, scene in enumerate(found, 1):
        pin, when = scene["pin"], scene["when"]
        name = pin["name"] if pin and pin.get("visibility") != "hidden" else None
        day = f"{when.day} {when:%B %Y}" if when else None
        if name and day:
            scene["title"] = f"{name}, {day}"
        elif day:
            scene["title"] = f"{day}, {_day_part(when.hour)}"
        else:
            scene["title"] = name or scene["folder"] or f"Part {number}"
    return found


def busyness(thumb) -> float:
    """How much there is to look at: the share of the picture with visible edges."""
    grey = np.asarray(thumb.convert("L"), dtype=np.float32)
    across, down = np.abs(np.diff(grey, axis=1))[:-1], np.abs(np.diff(grey, axis=0))[:, :-1]
    return float((np.maximum(across, down) > 14).mean()) if across.size and down.size else 0.0


def seconds_for(entries: list[dict], measured: dict[str, dict], first: set[str], pace: str, target: Optional[float]) -> dict[str, tuple[float, str]]:
    """Seconds on screen for each photo, and why."""
    busy = {e["id"]: busyness(measured[e["id"]]["thumb"]) for e in entries}
    ranks = {key: index / max(1, len(busy) - 1) for index, key in enumerate(sorted(busy, key=busy.get))}
    result: dict[str, tuple[float, str]] = {}
    previous = None
    for index, entry in enumerate(entries):
        key = entry["id"]
        length, why = PACES[pace], []
        if len(entries) > 2:
            length *= 0.88 + 0.3 * ranks[key]
            why.append("much to see" if ranks[key] > 0.7 else "simple picture" if ranks[key] < 0.3 else "")
        if key in first:
            length *= 1.2
            why.append("opens a scene")
        if _shape(measured[key]["size"]) == "panorama":
            length *= 1.35
            why.append("panorama")
        if previous and likeness(measured[previous]["signature"], measured[key]["signature"]) > 0.6:
            length *= 0.75
            why.append(f"much like {previous}")
        if index == len(entries) - 1:
            length *= 1.2
            why.append("last picture")
        result[key] = (length, ", ".join(w for w in why if w) or "average picture")
        previous = key
    if target:
        # Some lengths reach a limit, so the rest are scaled again.
        scale = target / sum(length for length, _ in result.values())
        for _ in range(8):
            total = sum(min(LONGEST, max(SHORTEST, length * scale)) for length, _ in result.values())
            scale *= target / total
        result = {key: (length * scale, why) for key, (length, why) in result.items()}
    return {key: (round(min(LONGEST, max(SHORTEST, length)), 1), why) for key, (length, why) in result.items()}


def _move(entry: dict, measured: dict, turn: int, style: Optional[str]) -> str:
    if _shape(measured["size"]) == "panorama":
        return ("pan-right", "pan-left")[turn % 2]
    # After a sideways transition the eye still moves, so the picture goes on that way.
    if style in ("slide-left", "wipe-left"):
        return "pan-right"
    if style in ("slide-right", "wipe-right"):
        return "pan-left"
    return MOVES[turn % len(MOVES)]


def plan(job: Job, *, look: str, pace: str, length: Optional[float], loop: bool, captions: bool, shape: Optional[str], replace: bool, best_of_burst: bool = False) -> dict:
    """Write ``film-draft.json`` for all photos of the job."""
    if look not in LOOKS:
        raise RoughCutError(f"--look {look}: a photo film is {', '.join(LOOKS)}")
    if length is not None and (not isfinite(length) or length <= 0):
        raise RoughCutError("give a positive length in seconds")
    path = job.directory / DRAFT
    if path.is_file() and not replace:
        raise RoughCutError(f"{DRAFT} exists and may hold your changes; pass --replace to write a new one")
    media = load_media(job.media_file)
    entries, measured, unreadable = _look(job, media)
    if len(entries) < 2:
        raise RoughCutError("a photo film needs at least two readable photos")
    places = read_json(job.places_file) if job.places_file.is_file() else None
    groups = group_bursts(entries, measured)
    spare = {i: g["suggested"] for g in groups for i in g["photos"] if best_of_burst and i != g["suggested"]}
    kept = [e for e in entries if e["id"] not in spare]
    if len(kept) < 2:
        raise RoughCutError("only one picture remains; omit --best-of-burst")
    scenes = scenes_of(kept, places)
    ordered = [entry for scene in scenes for entry in scene["photos"]]
    opening = {scene["photos"][0]["id"] for scene in scenes}
    times = seconds_for(ordered, measured, opening, pace, length)
    size, shape = film_size([measured[e["id"]]["size"] for e in ordered], shape)
    inside, between, slow = LOOKS[look]

    draft_scenes, turn, used_inside, used_between = [], 0, 0, 0
    previous = None
    for scene in scenes:
        items = []
        for entry in scene["photos"]:
            key = entry["id"]
            seconds, why = times[key]
            style = None
            spec: dict = {"media": key, "treatment": "full-screen", "length": f"{seconds:g}"}
            if previous is not None:
                if key in opening:
                    style = between[used_between % len(between)]
                    used_between += 1
                else:
                    style = inside[used_inside % len(inside)]
                    used_inside += 1
                fade = min(slow, 0.4 * min(seconds, previous))
                spec["transition"] = f"{style} {fade:.1f}"
            spec["move"] = _move(entry, measured[key], turn, style)
            spec["what"] = entry.get("description") or ""
            spec["notes"] = f"{seconds:g} s: {why}"
            items.append({k: v for k, v in spec.items() if v != ""})
            if captions and entry.get("description"):
                words = len(entry["description"].split())
                items.append({"type": "title", "text": entry["description"], "over": True, "offset": "0.6",
                              "length": f"{min(max(1.0, seconds - 1.2), max(2.0, words * READING_S_PER_WORD)):.1f}"})
            previous = seconds
            turn += 1
        draft_scenes.append({"title": scene["title"], "items": items})
    untimed = [e["id"] for e in ordered if capture_time(e) == (None, None)]
    assumptions = [f"photos in capture order, {pace} pace, {look} transitions", f"{size[0]}×{size[1]}, from the size and shape of the photos"]
    if untimed:
        assumptions.append(f"{len(untimed)} photo(s) have no capture time, so they come last in file order")
    # Every picture of a display film stands on its own, and its captions stay quiet.
    draft: dict = {"gallery": "off", "labels": "lower-third", "assumptions": assumptions, "size": size, "size_reason": "from the size and shape of the photos",
                   "length_reason": f"you asked for {length:g} seconds" if length else f"{len(ordered)} photos at a {pace} pace",
                   "scenes": draft_scenes,
                   "left_out": [{"media": key, "reason": f"nearly the same picture as {best}, which is sharper"} for key, best in spare.items()]}
    if loop:
        draft["loop"] = f"{inside[0]} {min(slow, 0.4 * times[ordered[0]['id']][0], 0.4 * times[ordered[-1]['id']][0]):.1f}"
    write_json(path, draft)
    total = sum(times[e["id"]][0] for e in ordered)
    result = {
        "command": "photos", "action": "film", "ok": True, "draft": DRAFT, "photos": len(ordered), "scenes": [s["title"] for s in scenes],
        "seconds": round(total, 1), "size": size, "look": look, "loop": loop, "left_out": spare, "untimed": untimed,
        "described": sum(1 for e in ordered if e.get("description")),
        "sheets": _sheet(job, entries, measured, groups, "photos-film"),
        "next": f"Open the sheets. Then edit {DRAFT}: drop weak pictures, put the subject in 'focus', "
                "and write what each picture shows. Build it with 'storyboard build --from'.",
    }
    if unreadable:
        result["unreadable"] = unreadable
    small = [e["id"] for e in ordered if max(measured[e["id"]]["size"]) * 1.5 < max(size)]
    if small:
        result["small"] = small
    if length and abs(total - length) > max(2.0, 0.05 * length):
        side = "leave some out" if total > length else "add some"
        result["note"] = f"{len(ordered)} photos take {total:.0f} s at a readable pace, not {length:g} s; {side} to get there"
    return result
