"""Change a timeline without breaking what hangs on it.

The main track is a running order.  Everything else follows the shot it sits
on: b-roll, extra sound and markers keep their place over that shot, camera
angles keep their sync, and music ends with the programme.
"""
from __future__ import annotations

import copy
import re
from fractions import Fraction
from typing import Any, Optional

from .common import (
    RoughCutError,
    floor_frames,
    frac_str,
    frames_to_seconds,
    parse_fraction,
    parse_rate,
    parse_time_value,
    round_frames,
    snap_to_frame,
)
from . import labels
from .collage import layout_for
from .formats import upright_size
from .timeline import (
    GAIN_DB, GROUPS, MAX_PANELS, PHOTO_MOVES, PHOTO_TREATMENTS, TITLE_STYLES, all_ids, group_layouts, main_track, media_index, new_id, shown_media,
)
from .transitions import STYLES

PREFIX = {"clip": "s", "photo": "p", "broll": "b", "map": "x", "title": "t"}
TITLE_TRACK = "titles"
DEFAULT_DISSOLVE_S = Fraction(1, 2)
DEFAULT_STILL_S = Fraction(3)


# ── small readers shared by drafts and the storyboard ────────────────────────

def typed_seconds(text: Any, rate: Fraction) -> Fraction:
    """A typed time such as ``4.8``, ``4.8 s`` or ``0:01:05.5``."""
    raw = re.sub(r"\s*(s|sec|secs|seconds?)\.?$", "", str(text).strip(), flags=re.IGNORECASE)
    return parse_time_value(raw, rate)


def parse_transition(text: Any, rate: Fraction) -> Optional[dict]:
    """``cut``, ``dissolve 0.4`` or a style such as ``zoom 0.8``.  A cut is stored as no transition."""
    raw = " ".join(str(text or "cut").lower().split())
    if raw in ("cut", "", "none"):
        return None
    name, _, length = raw.partition(" ")
    if name not in ("dissolve", "crossfade", *STYLES):
        raise ValueError(f"{text!r} is not a transition; write 'cut', 'dissolve 0.4' or one of {', '.join(STYLES)} with its seconds")
    frames = round_frames(typed_seconds(length, rate) if length else DEFAULT_DISSOLVE_S, rate)
    if frames <= 0:
        return None
    return {"kind": "dissolve", "frames": frames, **({"style": name} if name in STYLES else {})}


def transition_text(transition: Optional[dict], rate: Fraction) -> str:
    if not transition or transition.get("kind") != "dissolve":
        return "cut"
    return f"{transition.get('style') or 'dissolve'} {float(transition['frames'] / rate):.1f}"


def find_media(media_doc: dict, name: str) -> dict:
    """Look a source up by id, path or a file name that occurs once."""
    wanted = str(name).strip()
    files = media_doc.get("files", [])
    for key in (lambda e: e["id"], lambda e: e["path"]):
        for entry in files:
            if key(entry) == wanted:
                return entry
    hits = [e for e in files if e["path"].rsplit("/", 1)[-1].lower() == wanted.lower()]
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise ValueError(f"{wanted!r} matches several files: {', '.join(e['path'] for e in hits)}. Use the full path.")
    raise ValueError(f"no source called {wanted!r} in media.json")


def title_style(text: Any) -> str:
    if text not in TITLE_STYLES:
        raise ValueError(f"{text!r} is not a title style; write {', '.join(TITLE_STYLES)}")
    return text


def shot_gain(value: Any) -> float:
    """How much louder or quieter a shot plays, in dB."""
    try:
        gain = round(float(str(value).lower().removesuffix("db").strip()), 1)
    except ValueError:
        raise ValueError(f"{value!r} is not a volume change; write decibels such as -6") from None
    if not GAIN_DB[0] <= gain <= GAIN_DB[1]:
        raise ValueError(f"a volume change goes from {GAIN_DB[0]} to {GAIN_DB[1]} dB")
    return gain


def source_rate(entry: Optional[dict], fallback: Fraction) -> Fraction:
    return parse_rate(entry["rate"]) if entry and entry.get("rate") else fallback


def fit_source(item: dict, entry: Optional[dict], rate: Fraction) -> None:
    """Refuse a range that is empty or runs past the end of its file."""
    if item["frames"] < 1:
        raise ValueError("the range is shorter than one frame")
    if entry is None or entry.get("kind") == "photo" or entry.get("duration") is None:
        return
    start, duration = parse_fraction(item["in"]), parse_fraction(entry["duration"])
    over = start + frames_to_seconds(item["frames"], rate) - duration
    if start >= duration:
        raise ValueError(f"In {float(start):.2f} is past the end of the file ({float(duration):.2f} s)")
    if over > Fraction(1, 2) / rate:
        # Two decimals can round the end of a file up, so forgive that much.
        if over > Fraction(1, 100) + 1 / rate:
            raise ValueError(f"Out {float(duration + over):.2f} is past the end of the file ({float(duration):.2f} s)")
        item["frames"] = floor_frames(duration - start, rate)


def show_photos(item: dict, shown: list[dict], treatment: str, layout: Optional[str] = None) -> None:
    """Make a photo item show these photos, in viewing order, as one collage or gallery."""
    if any(photo["kind"] != "photo" for photo in shown):
        raise ValueError(f"a {treatment} holds photos only")
    if len(shown) < 2:
        raise ValueError(f"a {treatment} needs 'panels': the photos beside the first one")
    if len(shown) > MAX_PANELS[treatment] + 1:
        more = "; make several" if treatment == "gallery" else f"; a gallery holds up to {MAX_PANELS['gallery'] + 1}"
        raise ValueError(f"a {treatment} holds up to {MAX_PANELS[treatment] + 1} photos, not {len(shown)}{more}")
    if treatment == "gallery" and len({photo["id"] for photo in shown}) < len(shown):
        raise ValueError("a photo is in the gallery twice")
    if layout and layout not in group_layouts(treatment):
        raise ValueError(f"a {treatment} is {' or '.join(group_layouts(treatment))}")
    item.pop("solo", None)
    item["treatment"], item["media"], item["panels"] = treatment, shown[0]["id"], [photo["id"] for photo in shown[1:]]
    # A gallery without a scene follows the film's theme, also when that changes later.
    layout = layout or (layout_for([upright_size(photo) for photo in shown]) if treatment == "collage" else None)
    if layout:
        item["layout"] = layout
    else:
        item.pop("layout", None)


def _usual_gallery(spec: dict, count: int, timeline: dict) -> Fraction:
    """How long a gallery stays on screen when nobody says."""
    from . import themes
    from .photoclip import usual_length

    settings = themes.resolve((timeline.get("features") or {}).get("gallery"))
    return Fraction(str(usual_length(spec.get("layout") or "gallery", count, settings["motion"]["pace"])))


def make_item(spec: dict, media_doc: dict, timeline: dict, used: set[str]) -> dict:
    """Build one timeline item from typed values.  ``at`` is set by :func:`relay`."""
    rate = parse_rate(timeline["rate"])
    kind = spec.get("type")
    entry = find_media(media_doc, spec["media"]) if spec.get("media") else None
    if entry is None and kind not in (None, "title"):
        raise ValueError(f"a {kind} needs a source")
    if kind is None:
        kind = "title" if entry is None else "photo" if entry["kind"] == "photo" else "broll" if spec.get("over") else "clip"
    if kind not in PREFIX:
        raise ValueError(f"unknown item type {kind!r}")
    item: dict = {"id": spec.get("id") or new_id(PREFIX[kind], used), "type": kind}
    if entry is not None:
        item["media"] = entry["id"]
    length = typed_seconds(spec["length"], rate) if spec.get("length") not in (None, "") else None
    out = spec.get("out") if spec.get("out") not in (None, "") else None
    made = (entry or {}).get("photo_clip")
    if made and out is None and length is None and spec.get("in") in (None, ""):
        # The spare picture at both ends is there for transitions only.
        spec = {**spec, "in": str(float(parse_fraction(made["use"][0])))}
        length = parse_fraction(made["use"][1]) - parse_fraction(made["use"][0])
    if kind in ("photo", "title"):
        if length is None and spec.get("treatment") == "gallery" and spec.get("layout") in (None, "", *group_layouts("gallery")):
            length = _usual_gallery(spec, 1 + len(spec.get("panels") or []), timeline)
        item["frames"] = round_frames(length if length is not None else DEFAULT_STILL_S, rate)
    else:
        start = snap_to_frame(typed_seconds(spec.get("in") or "0", rate), source_rate(entry, rate))
        if out is None and length is None:
            raise ValueError(f"{entry['path']}: give an Out or a Length")
        end = typed_seconds(out, rate) if out is not None else None
        if end is not None and length is not None and abs(end - start - length) > Fraction(1, 20) + 1 / rate:
            raise ValueError(f"{entry['path']}: Length and Out do not agree")
        item["in"] = frac_str(start)
        item["frames"] = round_frames((end - start) if end is not None else length, rate)
    item["at"] = 0
    text = " ".join(str(spec.get("what") or spec.get("why") or "").split())
    if kind == "title":
        item["text"] = " ".join(str(spec.get("text") or text).split())
        if not item["text"]:
            raise ValueError("a title needs text")
        wanted = {key: spec[key] for key in labels.KEYS if spec.get(key) not in (None, "")}
        if wanted.get("style"):
            title_style(wanted["style"])
        if wanted.get("style") == "plain" and not (timeline.get("features") or {}).get("labels"):
            wanted.pop("style")  # what a title is anyway
        labels.give(timeline, item, wanted, card=not spec.get("over"))
    elif text:
        item["why"] = text
    if spec.get("notes"):
        item["notes"] = " ".join(str(spec["notes"]).split())
    if kind == "photo":
        item["treatment"] = spec.get("treatment", "full-screen")
        item["move"] = spec.get("move", "none")
        if item["treatment"] not in PHOTO_TREATMENTS or item["move"] not in PHOTO_MOVES:
            raise ValueError(f"unknown photo treatment or move: {item['treatment']}, {item['move']}")
        if spec.get("solo"):
            item["solo"] = True
        if spec.get("focus") is not None:
            item["focus"] = list(spec["focus"])
        if item["treatment"] in GROUPS:
            show_photos(item, [entry, *(find_media(media_doc, name) for name in spec.get("panels") or [])], item["treatment"], spec.get("layout"))
    if entry is not None and entry.get("has_audio") and not spec.get("over"):
        if spec.get("gain") not in (None, "", 0):
            item["gain"] = shot_gain(spec["gain"])
        if spec.get("mute"):
            item["mute"] = True
        if spec.get("sound"):
            if spec["sound"] not in ("lead", "under"):
                raise ValueError("a shot's sound is lead or under; leave it out to let the words decide")
            item["sound"] = spec["sound"]
    transition = parse_transition(spec.get("transition"), rate)
    if transition:
        item["transition"] = transition
    # Web b-roll and maps wait for the user's yes.  Their own footage does not.
    # Web b-roll stays proposed wherever it is placed, until the user keeps it.
    from_web = any((find_media(media_doc, media_id).get("broll") or {}).get("source") in ("pexels", "pixabay", "commons", "youtube")
                   for media_id in shown_media(item))
    item["status"] = spec.get("status") or ("proposed" if kind in ("broll", "map") or from_web else "approved")
    if spec.get("locked"):
        item["locked"] = True
    fit_source(item, entry, rate)
    used.add(item["id"])
    return item


# ── leaving out and putting back ─────────────────────────────────────────────

def leave_out(
    timeline: dict, item: dict, reason: str, *, after: Optional[str] = None, over: Optional[dict] = None
) -> dict:
    """Move an item to the left-out list with everything needed to restore it.

    ``after`` names the main shot before it.  ``over`` is the shot it covered.
    """
    rate = parse_rate(timeline["rate"])
    start = parse_fraction(item.get("in") or "0/1")
    kept = {key: value for key, value in item.items() if key != "beat"}
    entry = {
        "id": item["id"],
        "in": frac_str(start),
        "out": frac_str(start + frames_to_seconds(item["frames"], rate)),
        "reason": reason,
        "item": kept,
    }
    if item.get("media"):
        entry["media"] = item["media"]
    if after:
        entry["after"] = after
    if over:
        entry["over"], entry["offset"] = over["id"], item["at"] - over["at"]
    timeline.setdefault("rejected", []).append(entry)
    return entry


def host_at(items: list[dict], at: int) -> Optional[dict]:
    """The main item on screen at a programme frame."""
    return next((i for i in items if i["at"] <= at < i["at"] + i["frames"]), None)


def overlay_track(timeline: dict, kind: str = "broll") -> dict:
    """The track for b-roll laid over the main picture, made when missing.

    Titles have one of their own on top, so a title can stand on b-roll.
    """
    if kind == "title":
        for track in timeline["tracks"]:
            if track["id"] == TITLE_TRACK:
                return track
        track = {"id": TITLE_TRACK, "kind": "video", "role": "overlay", "enabled": True, "items": []}
        last = max(i for i, t in enumerate(timeline["tracks"]) if t.get("kind") == "video")
        timeline["tracks"].insert(last + 1, track)
        return track
    for track in timeline["tracks"]:
        if track.get("role") == "overlay" and track["id"] != TITLE_TRACK:
            return track
    taken = {track["id"] for track in timeline["tracks"]}
    number = 2
    while f"V{number}" in taken:
        number += 1
    track = {"id": f"V{number}", "kind": "video", "role": "overlay", "enabled": True, "items": []}
    timeline["tracks"].insert(timeline["tracks"].index(main_track(timeline)) + 1, track)
    return track


# ── ripple ───────────────────────────────────────────────────────────────────

def relay(
    timeline: dict,
    old: dict,
    media_doc: dict,
    *,
    anchors: Optional[dict[str, tuple[str, int]]] = None,
) -> list[str]:
    """Recalculate every programme position after the main track changed.

    ``old`` is the timeline before the change.  ``anchors`` puts an overlay on
    a named main item at a frame offset.  Returns notes about side effects.
    """
    rate = parse_rate(timeline["rate"])
    media = media_index(media_doc)
    anchors = anchors or {}
    notes: list[str] = []
    main = main_track(timeline)["items"]
    old_main = main_track(old)["items"]
    if timeline.get("game"):  # a game cut makes its sound and angle tracks again below
        from .angles import is_derived, rebuild

        timeline["tracks"] = [track for track in timeline["tracks"] if not is_derived(track)]
    old_by, new_by = ({i["id"]: i for i in items} for items in (old_main, main))
    old_end = old_main[-1]["at"] + old_main[-1]["frames"] if old_main else 0

    gaps, end = {}, 0
    for item in old_main:
        gaps[item["id"]] = item["at"] - end
        end = item["at"] + item["frames"]
    cursor = lost_beats = 0
    previous = None
    for item in main:
        cursor += gaps.get(item["id"], 0)
        if item["at"] != cursor and item.pop("beat", None):
            lost_beats += 1
        item["at"] = cursor
        cursor += item["frames"]
        transition = item.get("transition")
        if transition and transition.get("kind") == "dissolve":
            limit = min(item["frames"], previous["frames"]) if previous else 0
            if limit == 0:
                item.pop("transition")
                notes.append(f"{item['id']} is now first, so its dissolve became a cut")
            elif transition["frames"] > limit:
                transition["frames"] = limit
                notes.append(f"{item['id']}: the dissolve was shortened to fit the shorter shot")
        previous = item
    loop = (timeline.get("features") or {}).get("loop")
    if loop and main:
        # The first and last shots also carry their own transitions.
        room = min(end["frames"] - (((other or {}).get("transition") or {}).get("frames", 0) + 1) // 2
                   for end, other in ((main[0], main[1] if len(main) > 1 else None), (main[-1], main[-1])))
        if room < 2:
            timeline["features"].pop("loop")
            notes.append("the first or last shot is too short for the loop, so the film ends with a cut")
        elif loop["frames"] > room:
            loop["frames"] = room
            notes.append("the loop's transition was shortened to fit the first and last shots")
    if lost_beats:
        notes.append(f"{lost_beats} cut(s) moved off their beat; run 'music --apply' again")

    def follow(item_id: str, at: int) -> Optional[int]:
        if item_id in anchors:
            host_id, offset = anchors[item_id]
        else:
            host = host_at(old_main, at)
            if host is None:
                return at
            host_id, offset = host["id"], at - host["at"]
        new, was = new_by.get(host_id), old_by.get(host_id)
        if new is None:
            return None
        if item_id not in anchors and was and was.get("in") and new.get("in"):
            offset -= round_frames(parse_fraction(new["in"]) - parse_fraction(was["in"]), rate)
        fitted = min(max(offset, 0), new["frames"] - 1)
        if fitted != offset and item_id not in anchors and item_id in all_ids(timeline):
            notes.append(
                f"{item_id}: the moment it sat on was trimmed away, so it now starts "
                f"{float(fitted / rate):.1f} s into {host_id}"
            )
        return new["at"] + fitted

    for track in timeline["tracks"]:
        role = track.get("role")
        if track.get("items") is main:
            continue
        if role == "camera":
            track["items"] = _follow_angle(track["items"], old_main, new_by, media, rate, all_ids(timeline))
        elif role == "music":
            last = main[-1].get("bookend", {}) if main else {}
            if last.get("kind") == "outro" and last.get("music") == "natural":
                track["items"] = _fit_music(track["items"], media, rate, old_main[-1]["at"], main[-1]["at"], notes)
            elif old_end != cursor and any(i.get("bookend") == "outro" for i in track["items"]):
                raise RoughCutError("Remove the dedicated outro before changing the film length, then reapply it.")
            else:
                track["items"] = _fit_music(track["items"], media, rate, old_end, cursor, notes)
        else:
            kept = []
            for item in track["items"]:
                at = follow(item["id"], item["at"])
                if at is None or at >= cursor:
                    if item.get("locked"):
                        raise RoughCutError(f"{item['id']} is locked, and the shot under it was left out")
                    leave_out(timeline, item, "The shot under it was left out", over=host_at(old_main, item["at"]))
                    notes.append(f"{item['id']} moved to Left out, because the shot under it is gone")
                    continue
                item["at"] = at
                kept.append(item)
            kept.sort(key=lambda i: i["at"])
            for index, item in enumerate(kept):
                limit = kept[index + 1]["at"] if index + 1 < len(kept) else cursor
                if item["at"] + item["frames"] > limit:
                    if limit <= item["at"]:
                        raise RoughCutError(f"{item['id']} and {kept[index + 1]['id']} now start on the same frame")
                    if item.get("locked"):
                        raise RoughCutError(f"{item['id']} is locked and no longer fits")
                    item["frames"] = limit - item["at"]
                    notes.append(f"{item['id']} was trimmed to {float(item['frames'] / rate):.1f} s to fit")
            track["items"] = kept
    markers = []
    for index, marker in enumerate(timeline.get("markers", [])):
        at = follow(marker.get("id") or f"marker {index}", marker["at"])
        if at is None:
            notes.append(f"marker '{marker['label']}' was on a shot that is gone")
        else:
            markers.append({**marker, "at": at})
    timeline["markers"] = markers
    if timeline.get("game"):
        notes += rebuild(timeline, media_doc)
    return notes


def _fit_music(items: list[dict], media: dict, rate: Fraction, old_end: int, end: int, notes: list[str]) -> list[dict]:
    kept = []
    for item in items:
        if item["at"] >= end:
            notes.append(f"{item['id']} started after the new end and was removed")
            continue
        finish = item["at"] + item["frames"]
        if finish > end or finish == old_end:
            duration = parse_fraction(media[item["media"]]["duration"])
            available = floor_frames(duration - parse_fraction(item.get("in") or "0/1"), rate)
            item["frames"] = min(end - item["at"], max(available, item["frames"] if finish > end else 0))
            if item["at"] + item["frames"] < end:
                notes.append(f"{item['id']} ends {float((end - item['at'] - item['frames']) / rate):.1f} s before the picture")
        kept.append(item)
    return kept


def _follow_angle(
    items: list[dict], old_main: list[dict], new_by: dict, media: dict, rate: Fraction, taken: set[str]
) -> list[dict]:
    """Keep a camera angle in sync with each main shot, extending into its file."""
    old_by = {i["id"]: i for i in old_main}
    used = {i["id"] for i in items}
    taken = set(taken) | used
    result: list[dict] = []
    given: set[str] = set()
    for shot in sorted(new_by.values(), key=lambda i: i["at"]):
        was = old_by.get(shot["id"])
        if was is None or shot["type"] != "clip":
            continue
        first = was["at"] + round_frames(parse_fraction(shot["in"]) - parse_fraction(was["in"]), rate)
        for angle in items:
            low, high = angle["at"], angle["at"] + angle["frames"]
            if high <= was["at"] or low >= was["at"] + was["frames"]:
                continue
            start = parse_fraction(angle["in"])
            if low <= was["at"]:
                low = angle["at"] - floor_frames(start, rate)
            if high >= was["at"] + was["frames"]:
                high = angle["at"] + floor_frames(parse_fraction(media[angle["media"]]["duration"]) - start, rate)
            begin, stop = max(first, low), min(first + shot["frames"], high)
            if stop <= begin:
                continue
            piece = copy.deepcopy(angle)
            piece["in"] = frac_str(start + frames_to_seconds(begin - angle["at"], rate))
            piece["at"], piece["frames"] = shot["at"] + begin - first, stop - begin
            last = result[-1] if result else None
            if (
                last
                and last["media"] == piece["media"]
                and last["at"] + last["frames"] == piece["at"]
                and abs(parse_fraction(last["in"]) + frames_to_seconds(last["frames"], rate) - parse_fraction(piece["in"]))
                < Fraction(1, 2) / rate
            ):
                last["frames"] += piece["frames"]
                continue
            if piece["id"] in given:
                piece["id"] = new_id("c", taken)
                taken.add(piece["id"])
            given.add(piece["id"])
            result.append(piece)
    return result


# ── checks a reader would want ───────────────────────────────────────────────

def footage_notes(timeline: dict, media_doc: dict) -> list[str]:
    """Repeated footage, and shots that use a range marked as left out."""
    rate = parse_rate(timeline["rate"])
    media = media_index(media_doc)
    ranges = []
    for track in timeline["tracks"]:
        if track.get("role") not in ("main", "overlay") or not track.get("enabled", True):
            continue
        for item in track["items"]:
            if item.get("media") and item["type"] in ("clip", "broll"):
                start = parse_fraction(item["in"])
                ranges.append((item["id"], item["media"], start, start + frames_to_seconds(item["frames"], rate)))
    notes = []
    for index, (a, source, start, end) in enumerate(ranges):
        for b, other, low, high in ranges[index + 1:]:
            if source == other and min(end, high) - max(start, low) > Fraction(1, 5):
                notes.append(f"{a} and {b} show the same footage from {media[source]['path']}")
        for entry in timeline.get("rejected", []):
            if entry.get("media") != source or "item" in entry:
                continue
            low, high = parse_fraction(entry["in"]), parse_fraction(entry["out"])
            if min(end, high) - max(start, low) > Fraction(1, 5):
                notes.append(f"{a} uses {float(max(start, low)):.1f} to {float(min(end, high)):.1f} s, left out as {entry['id']}: {entry['reason']}")
    return notes
