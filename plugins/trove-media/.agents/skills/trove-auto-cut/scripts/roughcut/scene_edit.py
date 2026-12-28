"""Put a title intro or outro on the main track, replace it or take it off.

The title is an ordinary main-track item with its own scene and a ``bookend``
object.  :func:`edit` returns a new timeline and writes nothing; the caller
commits it.

Music is laid out again around the cut between the two titles.  ``continuous``
plays the body's song under the title, from the same point in the song.
``natural`` leaves the title without music.  ``dedicated`` gives the title its
own song, marked ``bookend`` on the music item so it can be taken off again.
"""
from __future__ import annotations

import copy
from fractions import Fraction
from typing import Optional

from .common import (
    RoughCutError,
    floor_frames,
    frac_str,
    frames_to_seconds,
    parse_fraction,
    parse_rate,
    read_json,
    round_frames,
)
from .layout import host_at, relay
from .music import CUE_FADE_S
from .timeline import all_ids, main_track, media_index, new_id

KINDS = ("intro", "outro")
MUSIC = ("continuous", "natural", "dedicated")


def edit(job, timeline: dict, media: dict, kind: str, spec: Optional[dict], frames: int) -> tuple[dict, list[str]]:
    """``(new timeline, notes)``.  ``spec`` None takes the ``kind`` title off, and ``frames`` is then ignored."""
    if kind not in KINDS:
        raise RoughCutError(f"a title scene is an intro or an outro, not {kind!r}")
    new = copy.deepcopy(timeline)
    main = main_track(new)
    shots = sorted(main["items"], key=lambda i: i["at"])
    marks = _bookends(shots)
    prior = marks.get(kind)
    if spec is None and prior is None:
        return new, [f"there is no {kind} to remove"]
    if new.get("game"):
        raise RoughCutError("title scenes are not supported on a game cut yet: its sound and camera angles follow the main shots")
    if prior is not None and prior.get("locked"):
        raise RoughCutError(f"{prior['id']} is locked; unlock it before changing the {kind}")
    body = [i for i in shots if not i.get("bookend")]
    if not body:
        raise RoughCutError("there are no shots to put a title around; run 'storyboard build' first")
    entries = media_index(media)
    spec = _checked(spec, frames, entries) if spec is not None else None

    rate = parse_rate(new["rate"])
    used = all_ids(new)
    title = None
    if spec is None:
        _refuse_covered(new, shots, prior)
        shots = [i for i in shots if i is not prior]
    else:
        title = _title(new, kind, spec, frames, prior, used)
        rest = [i for i in shots if i is not prior]
        shots = [title, *rest] if kind == "intro" else [*rest, title]
    main["items"] = shots

    delta = (frames if spec else 0) - (prior["frames"] if prior else 0) if kind == "intro" else 0
    if delta:
        _refuse_loose(timeline)
    tracks, notes = _music(timeline, new, marks, kind, spec, frames, entries, used)

    beats = {i["id"]: i["beat"] for i in body if i.get("beat")}
    for track in new["tracks"]:
        if track.get("role") == "music":
            track["items"] = []  # laid out above, so relay must not stretch them
    notes = [n for n in relay(new, timeline, media) if "moved off their beat" not in n] + notes
    for track in new["tracks"]:
        if track["id"] in tracks:
            track["items"] = tracks[track["id"]]
    _keep_beats(timeline, new, beats, rate, notes)

    if delta:
        # relay leaves a marker that sits on no shot where it was.
        old_main = main_track(timeline)["items"]
        loose = [m for m in timeline.get("markers", []) if host_at(old_main, m["at"]) is None]
        for marker in new["markers"]:
            if marker in loose:
                marker["at"] = max(0, marker["at"] + delta)
    if spec is None:
        _drop_scene(new, prior.get("scene"))
    else:
        title["bookend"]["beats"] = _beats(job, new, title, spec, rate, notes)
    if delta and "outro" in marks:
        ending = shots[-1]
        ending["bookend"]["beats"] = _beats(job, new, ending, ending["bookend"], rate, notes)
    return new, notes


# ── the title ────────────────────────────────────────────────────────────────

def _bookends(shots: list[dict]) -> dict[str, dict]:
    marks: dict[str, dict] = {}
    for index, item in enumerate(shots):
        if not item.get("bookend"):
            continue
        kind = item["bookend"].get("kind")
        if kind not in KINDS or kind in marks:
            raise RoughCutError(f"{item['id']} is a second or unknown title scene; leave it out in the storyboard first")
        if index != (0 if kind == "intro" else len(shots) - 1):
            raise RoughCutError(f"the {kind} {item['id']} is no longer at the {'start' if kind == 'intro' else 'end'}; move it back first")
        marks[kind] = item
    return marks


def _checked(spec: dict, frames: int, entries: dict) -> dict:
    spec = copy.deepcopy(spec)
    title = spec.get("title")
    if not isinstance(title, str) or not title.strip():
        raise RoughCutError("a title scene needs a title")
    spec["title"] = " ".join(title.split())
    if not isinstance(frames, int) or isinstance(frames, bool) or frames < 1:
        raise RoughCutError("a title scene lasts a positive whole number of frames")
    spec["music"] = spec.get("music") or "continuous"
    if spec["music"] not in MUSIC:
        raise RoughCutError(f"music is one of {', '.join(MUSIC)}, not {spec['music']!r}")
    if spec["music"] != "dedicated":
        if spec.get("song"):
            raise RoughCutError("a song belongs to music 'dedicated'")
        spec.pop("song", None)
        return spec
    entry = entries.get(spec.get("song"))
    if entry is None or entry.get("kind") != "audio" or entry.get("duration") is None:
        raise RoughCutError(f"dedicated music needs 'song', the id of an audio file in media.json, not {spec.get('song')!r}")
    return spec


def _title(timeline: dict, kind: str, spec: dict, frames: int, prior: Optional[dict], used: set[str]) -> dict:
    """The new item.  A replaced one keeps its id and scene, so what sits on it stays."""
    scenes = timeline.setdefault("scenes", [])
    item = copy.deepcopy(prior) if prior else {"id": new_id("t", used), "type": "title", "at": 0, "status": "approved"}
    used.add(item["id"])
    scene = next((s for s in scenes if s["id"] == item.get("scene")), None)
    if scene is None:
        scene = {"id": new_id("sc", used), "title": spec["title"]}
        used.add(scene["id"])
        scenes.insert(0 if kind == "intro" else len(scenes), scene)
        item["scene"] = scene["id"]
    elif scene["title"] == prior.get("text"):
        scene["title"] = spec["title"]
    item.pop("beat", None)
    item.update(text=spec["title"], frames=frames, bookend={**spec, "kind": kind, "frames": frames, "beats": []})
    return item


def _drop_scene(timeline: dict, scene_id: Optional[str]) -> None:
    if not any(i.get("scene") == scene_id for t in timeline["tracks"] for i in t["items"]):
        timeline["scenes"] = [s for s in timeline.get("scenes", []) if s["id"] != scene_id]


def _followers(timeline: dict) -> list[dict]:
    """What ``relay`` moves with the shot under it: b-roll, overlay titles and extra sound."""
    main = main_track(timeline)
    return [i for t in timeline["tracks"] if t is not main and t.get("role") not in ("music", "camera") for i in t["items"]]


def _refuse_covered(timeline: dict, shots: list[dict], title: dict) -> None:
    over = [i["id"] for i in _followers(timeline) if host_at(shots, i["at"]) is title]
    if over:
        raise RoughCutError(f"{', '.join(over)} sits on {title['id']}; leave it out or move it before removing the title")


def _refuse_loose(timeline: dict) -> None:
    shots = main_track(timeline)["items"]
    loose = [i["id"] for i in _followers(timeline) if host_at(shots, i["at"]) is None]
    if loose:
        raise RoughCutError(f"{', '.join(loose)} sits on no shot, so it cannot move with the cut; move it onto a shot first")


# ── music ────────────────────────────────────────────────────────────────────

def _music(
    old: dict, new: dict, marks: dict, kind: str, spec: Optional[dict], frames: int, entries: dict, used: set[str]
) -> tuple[dict[str, list[dict]], list[str]]:
    """The items of the music track after the change, by track id."""
    rate = parse_rate(new["rate"])
    notes: list[str] = []
    tracks = [t for t in new["tracks"] if t.get("role") == "music"]
    filled = [t for t in tracks if t["items"]]
    if len(filled) > 1:
        raise RoughCutError("title scenes work with one music track; merge the soundtracks first")
    track = filled[0] if filled else tracks[0] if tracks else None
    dedicated = bool(spec) and spec["music"] == "dedicated"
    if not filled and not dedicated:
        if spec and spec["music"] == "continuous":
            notes.append(f"there is no soundtrack, so the {kind} is silent")
        return {}, notes
    if track is None:
        taken = {t["id"] for t in new["tracks"]}
        track = {"id": next(f"A{n}" for n in range(1, len(taken) + 2) if f"A{n}" not in taken),
                 "kind": "audio", "role": "music", "enabled": True, "items": []}
        new["tracks"].append(track)
    if not track.get("enabled", True):
        if dedicated and track["items"]:
            raise RoughCutError("the soundtrack is switched off; switch it on before giving a title its own song")
        if dedicated:
            track["enabled"] = True
        else:
            notes.append("the soundtrack is switched off")

    # How the programme is divided now, and how it will be.
    end = max(i["at"] + i["frames"] for i in main_track(old)["items"])
    intro, outro = marks.get("intro"), marks.get("outro")
    start = intro["frames"] if intro else 0
    length = (outro["at"] if outro else end) - start  # the cut between the titles
    before = {k: (i["bookend"].get("music", "continuous"), i["bookend"].get("frames", i["frames"])) for k, i in marks.items()}
    after = dict(before)
    if spec:
        after[kind] = (spec["music"], frames)
    else:
        after.pop(kind)
    (was_in, was_lead), (was_out, _) = before.get("intro", (None, 0)), before.get("outro", (None, 0))
    (now_in, lead), (now_out, tail) = after.get("intro", (None, 0)), after.get("outro", (None, 0))

    def room(item: dict) -> int:
        return floor_frames(parse_fraction(entries[item["media"]]["duration"]) - parse_fraction(item.get("in") or "0/1"), rate)

    def name(item: dict) -> str:
        return str(entries[item["media"]].get("path", item["media"])).rsplit("/", 1)[-1]

    items = sorted(copy.deepcopy(track["items"]), key=lambda i: i["at"])
    own = {i["bookend"]: i for i in items if i.get("bookend")}
    songs = [i for i in items if not i.get("bookend")]
    # Each song of the cut: where it starts after the intro, its length, and whether it plays until something stops it.
    cues = []
    for index, item in enumerate(songs):
        stop = item["at"] + item["frames"]
        limit = songs[index + 1]["at"] if index + 1 < len(songs) else end if was_out == "continuous" else was_lead + length
        fills = stop >= limit or item["frames"] >= room(item)
        begin = max(0, item["at"] - was_lead)
        span = min(stop - was_lead, length) - begin
        if begin >= length or (span < 1 and not (fills and was_in == "continuous")):
            raise RoughCutError(f"{item['id']} plays only under a title; move or remove it first")
        cues.append((item, begin, span, fills))

    if spec and kind == "intro" and spec["music"] == "continuous" and cues and cues[0][1] > 0:
        raise RoughCutError("the music starts after the first shot, so it cannot run on from the intro; use natural or dedicated music")
    if dedicated and any(i["media"] == spec["song"] for i in songs):
        raise RoughCutError("that song already plays under the cut and would be heard twice; use continuous music")

    total = lead + length + tail
    limit_end = total if now_out == "continuous" else lead + length
    starts = [0 if begin == 0 and now_in == "continuous" else lead + begin for _, begin, _, _ in cues]
    if cues and cues[-1][0].get("ends") == "film":  # it keeps its length and moves with the end
        item = cues[-1][0]
        skip = parse_fraction(item.get("in") or "0/1")
        lower = starts[-2] + 1 if len(cues) > 1 else 0
        begin = limit_end - item["frames"]
        if begin < lower:
            item["in"] = frac_str(skip + frames_to_seconds(lower - begin, rate))
            item["frames"] -= lower - begin
            begin = lower
        elif len(cues) == 1 and item["at"] == 0:  # it opened the film too: go further back in the song
            earlier = min(begin, floor_frames(skip, rate))
            item["in"] = frac_str(skip - frames_to_seconds(earlier, rate))
            item["frames"] += earlier
            begin -= earlier
        starts[-1] = begin
    result: list[dict] = []
    for index, (item, begin, span, fills) in enumerate(cues):
        at = starts[index]
        limit = starts[index + 1] if index + 1 < len(cues) else limit_end
        stop = limit if fills else min(lead + begin + span, limit)
        item["at"], item["frames"] = at, min(stop - at, room(item))
        if item["frames"] < 1:
            raise RoughCutError(f"{item['id']} would have no room left")
        if not index:
            item.pop("transition", None)
        if index + 1 == len(cues) and item["at"] + item["frames"] < limit_end:
            gap = float(frames_to_seconds(limit_end - item["at"] - item["frames"], rate))
            notes.append(f"{name(item)} ends {gap:.1f} s before {'the picture does' if limit_end == total else 'the outro'}")
        result.append(item)

    for side in KINDS:
        mode, size = after.get(side, (None, 0))
        if mode != "dedicated":
            continue
        if side == kind and spec:
            item = {"id": own[side]["id"] if side in own else new_id("mu", used), "type": "clip", "media": spec["song"],
                    "in": "0/1", "status": "approved", "bookend": side}
            if side in own and own[side]["media"] == spec["song"] and own[side].get("gain"):
                item["gain"] = own[side]["gain"]  # a volume someone set stays with its song
            used.add(item["id"])
        else:
            item = own.get(side)
            if item is None:
                notes.append(f"the {side}'s own song is no longer on the timeline; replace the {side} to add it again")
                continue
        item["at"] = 0 if side == "intro" else lead + length
        item["frames"] = min(size, room(item))
        if item["frames"] < size:
            notes.append(f"{name(item)} is {float(frames_to_seconds(size - item['frames'], rate)):.1f} s shorter than the {side}")
        result.append(item)

    result.sort(key=lambda i: i["at"])
    for previous, item in zip([None, *result], result):
        joins = previous is not None and previous["at"] + previous["frames"] == item["at"]
        if joins and (previous.get("bookend") or item.get("bookend")):
            item["transition"] = {"kind": "dissolve", "frames": round_frames(CUE_FADE_S, rate)}
        if previous is None:
            item.pop("transition", None)
        elif item.get("transition"):
            item["transition"]["frames"] = min(item["transition"]["frames"], previous["frames"], item["frames"])
    if spec and spec["music"] == "continuous":
        at = 0 if kind == "intro" else lead + length
        if not any(i["at"] < at + frames and i["at"] + i["frames"] > at and not i.get("mute") for i in result):
            notes.append(f"no song reaches the {kind}, so it is silent")
    return {track["id"]: result}, notes


def _heard(timeline: dict, at: int, rate: Fraction) -> Optional[tuple]:
    """Which song plays at a programme frame, and where in it."""
    for track in timeline["tracks"]:
        if track.get("role") == "music" and track.get("enabled", True):
            for item in track["items"]:
                if item["at"] <= at < item["at"] + item["frames"]:
                    return item["media"], parse_fraction(item.get("in") or "0/1") + frames_to_seconds(at - item["at"], rate)
    return None


def _keep_beats(old: dict, new: dict, beats: dict, rate: Fraction, notes: list[str]) -> None:
    """``relay`` drops the beat mark of every shot that moved.  Put it back where the song moved too."""
    was = {i["id"]: i["at"] for i in main_track(old)["items"]}
    lost = 0
    for item in main_track(new)["items"]:
        if item["id"] not in beats:
            continue
        then = _heard(old, was[item["id"]], rate)
        if then == _heard(new, item["at"], rate):
            item["beat"] = beats[item["id"]]
        else:
            item.pop("beat", None)
            lost += 1
    if lost:
        notes.append(f"{lost} cut(s) are no longer on their beat")


def _beats(job, timeline: dict, title: dict, spec: dict, rate: Fraction, notes: list[str]) -> list[int]:
    """The soundtrack's beats under the title, in frames from its first frame."""
    if spec["music"] == "natural" or not job.music_file.is_file():
        return []
    stored = read_json(job.music_file)
    if stored.get("cues"):
        # With several songs music.json holds programme times, which the change may have moved.
        notes.append("the title has no beat marks: the beats of several songs are not kept in song time")
        return []
    found: set[int] = set()
    for track in timeline["tracks"]:
        if track.get("role") != "music" or not track.get("enabled", True):
            continue
        for song in track["items"]:
            if song["media"] != stored.get("media") or song.get("mute"):
                continue
            offset = frames_to_seconds(song["at"], rate) - parse_fraction(song.get("in") or "0/1")
            for beat in stored.get("beats", []):
                if beat.get("strength", 1) <= 0:
                    continue
                at = round_frames(offset + parse_fraction(beat["t"]), rate)
                local = at - title["at"]
                if song["at"] <= at < song["at"] + song["frames"] and 0 <= local < title["frames"]:
                    found.add(local)
    return sorted(found)
