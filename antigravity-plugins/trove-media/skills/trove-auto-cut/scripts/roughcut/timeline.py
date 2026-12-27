"""Versioned schemas, exact time arithmetic and validation for the job files.

Every file carries ``"schema": 1``.  Validation collects every problem it can
find and raises :class:`SchemaError` so a caller fixes them in one pass.
"""
from __future__ import annotations

import re
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterable, Optional

from . import labels, themes
from .common import (
    RoughCutError,
    SchemaError,
    frac_str,
    frames_to_seconds,
    parse_fraction,
    parse_rate,
    read_json,
    write_json,
)
from .transitions import STYLES

SCHEMA_VERSION = 1
ITEM_TYPES = ("clip", "photo", "broll", "map", "title")
TRACK_KINDS = ("video", "audio")
TRACK_ROLES = ("main", "overlay", "camera", "music", "sound")
ITEM_STATUS = ("proposed", "approved")
TRANSITION_KINDS = ("cut", "dissolve")
MEDIA_KINDS = ("video", "photo", "audio")
COLOR_PROFILES = ("normal", "log", "hdr", "unknown")
CONFIDENCES = ("low", "medium", "high")
VISIBILITY = ("exact", "area", "hidden")
SYNC_STATUS = ("verified", "user-set", "unsynced")
BEAT_MODES = ("off", "key-moments", "full-rhythm")
RESOLUTIONS = ("4k", "source")  # the size of the film: enlarged to 4K, or as its footage
UNEVEN_MODES = ("motion", "nearest")  # clips whose rate does not divide evenly
PHOTO_TREATMENTS = ("slideshow", "snapshot", "full-screen", "collage", "gallery")
GROUPS = ("collage", "gallery")  # one item, several photos: the first in "media", the others in "panels"
COLLAGE_LAYOUTS = ("columns", "cards", "wall", "strip", "magazine")
MAX_PANELS = {"collage": 5, "gallery": 11}  # beside the first photo
PHOTO_MOVES = ("none", "push-in", "push-out", "pan-left", "pan-right", "pan-up", "pan-down")
TITLE_STYLES = (*labels.CLASSIC, *labels.STYLES)
GAIN_DB = (-60, 24)
ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")

# A source range may run at most half a timeline frame past a file's end,
# because a whole-frame item can round up from a non-frame-aligned duration.
END_TOLERANCE_FRAMES = Fraction(1, 2)


# ── generic helpers ──────────────────────────────────────────────────────────

def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_id(value: Any, where: str, errors: list[str]) -> None:
    if not isinstance(value, str) or not ID_RE.match(value):
        errors.append(f"{where}: id must be lowercase letters, digits, '-' or '_' (max 32), got {value!r}")


def _check_fraction_field(value: Any, where: str, errors: list[str], *, minimum: Optional[Fraction] = None) -> Optional[Fraction]:
    try:
        parsed = parse_fraction(value, where)
    except ValueError as exc:
        errors.append(str(exc))
        return None
    if minimum is not None and parsed < minimum:
        errors.append(f"{where}: must be >= {minimum}, got {frac_str(parsed)}")
        return None
    return parsed


def _check_rate_field(value: Any, where: str, errors: list[str]) -> Optional[Fraction]:
    try:
        return parse_rate(value, where)
    except ValueError as exc:
        errors.append(str(exc))
        return None


def _check_rel_path(value: Any, where: str, errors: list[str], *, external: bool = False) -> None:
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{where}: path must be a non-empty string")
        return
    raw = value
    if value.startswith("@job/"):
        value = value[len("@job/"):]
        if not value.strip():
            errors.append(f"{where}: @job/ needs a path inside the job folder ({raw!r})")
            return
    parts = Path(value).parts
    if external:
        # A soundtrack can live anywhere; its own full path is how it is found.
        if not Path(value).is_absolute() or ".." in parts:
            errors.append(f"{where}: an external file needs its full path ({value!r})")
        return
    if Path(value).is_absolute() or ".." in parts:
        errors.append(f"{where}: path must be relative to the media root and may not contain '..' ({raw!r})")


def _check_schema(doc: Any, label: str, errors: list[str]) -> bool:
    if not isinstance(doc, dict):
        errors.append(f"{label}: expected a JSON object")
        return False
    schema = doc.get("schema")
    if schema != SCHEMA_VERSION:
        errors.append(f"{label}: schema must be {SCHEMA_VERSION}, got {schema!r}")
    return True


# ── media.json ───────────────────────────────────────────────────────────────

def validate_media_doc(doc: Any) -> list[str]:
    errors: list[str] = []
    if not _check_schema(doc, "media.json", errors):
        return errors
    files = doc.get("files")
    if not isinstance(files, list):
        errors.append("media.json: 'files' must be a list")
        return errors
    seen: set[str] = set()
    for index, entry in enumerate(files):
        where = f"media.json files[{index}]"
        if not isinstance(entry, dict):
            errors.append(f"{where}: expected an object")
            continue
        entry_id = entry.get("id")
        _check_id(entry_id, where, errors)
        if isinstance(entry_id, str):
            if entry_id in seen:
                errors.append(f"{where}: duplicate id {entry_id!r}")
            seen.add(entry_id)
        if "external" in entry and not isinstance(entry["external"], bool):
            errors.append(f"{where}.external: must be true or false")
        # A soundtrack or b-roll clip can live outside the footage folder.
        external = entry.get("external") is True or entry.get("broll") is not None
        _check_rel_path(entry.get("path"), f"{where}.path", errors, external=external)
        kind = entry.get("kind")
        if kind not in MEDIA_KINDS:
            errors.append(f"{where}.kind: must be one of {', '.join(MEDIA_KINDS)}, got {kind!r}")
        if kind in ("video", "audio"):
            if "duration" not in entry:
                errors.append(f"{where}: {kind} needs a duration")
            else:
                _check_fraction_field(entry.get("duration"), f"{where}.duration", errors, minimum=Fraction(0))
        if kind == "video":
            if "rate" not in entry:
                errors.append(f"{where}: video needs a rate")
            else:
                _check_rate_field(entry.get("rate"), f"{where}.rate", errors)
        if "size" in entry and entry["size"] is not None:
            size = entry["size"]
            if (not isinstance(size, list) or len(size) != 2 or not all(_is_int(v) and v > 0 for v in size)):
                errors.append(f"{where}.size: must be [width, height] of positive integers")
        if "variable_rate" in entry and not isinstance(entry["variable_rate"], bool):
            errors.append(f"{where}.variable_rate: must be true or false")
        if entry.get("average_rate") is not None:
            _check_rate_field(entry["average_rate"], f"{where}.average_rate", errors)
        if "proxy" in entry and entry["proxy"] is not None:
            _check_rel_path(entry["proxy"], f"{where}.proxy", errors)
        if "device" in entry and entry["device"] is not None and not isinstance(entry["device"], str):
            errors.append(f"{where}.device: must be a string")
        if "recording" in entry and entry["recording"] is not None and not isinstance(entry["recording"], str):
            errors.append(f"{where}.recording: must be a string")
        color = entry.get("color")
        if color is not None:
            if not isinstance(color, dict):
                errors.append(f"{where}.color: must be an object")
            else:
                if "profile" in color and color["profile"] not in COLOR_PROFILES:
                    errors.append(f"{where}.color.profile: must be one of {', '.join(COLOR_PROFILES)}")
                if "tag" in color and color["tag"] is not None and not isinstance(color["tag"], str):
                    errors.append(f"{where}.color.tag: must be a string or null")
        captured = entry.get("captured")
        if captured is not None:
            if not isinstance(captured, dict):
                errors.append(f"{where}.captured: must be an object")
            else:
                for key in ("utc", "local"):
                    if captured.get(key) is not None and not isinstance(captured[key], str):
                        errors.append(f"{where}.captured.{key}: must be an ISO time string or null")
                if captured.get("confidence") not in (None, *CONFIDENCES):
                    errors.append(f"{where}.captured.confidence: must be one of {', '.join(CONFIDENCES)}")
        gps = entry.get("gps")
        if gps is not None:
            if not isinstance(gps, dict):
                errors.append(f"{where}.gps: must be an object or null")
            else:
                lat, lng = gps.get("lat"), gps.get("lng")
                if lat is not None and not (isinstance(lat, (int, float)) and -90 <= lat <= 90):
                    errors.append(f"{where}.gps.lat: must be between -90 and 90")
                if lng is not None and not (isinstance(lng, (int, float)) and -180 <= lng <= 180):
                    errors.append(f"{where}.gps.lng: must be between -180 and 180")
                if (lat is None) != (lng is None):
                    errors.append(f"{where}.gps: lat and lng must both be present or both be null")
                if lat == 0 and lng == 0:
                    errors.append(f"{where}.gps: 0,0 is treated as missing and must not be stored as a fix")
        timecode = entry.get("timecode")
        if timecode is not None:
            if not isinstance(timecode, dict) or not isinstance(timecode.get("value"), str):
                errors.append(f"{where}.timecode: must be an object with a 'value' timecode string")
            else:
                _check_rate_field(timecode.get("rate"), f"{where}.timecode.rate", errors)
                if not isinstance(timecode.get("drop_frame"), bool):
                    errors.append(f"{where}.timecode.drop_frame: must be true or false")
    return errors


def validate_media(doc: Any) -> dict:
    errors = validate_media_doc(doc)
    if errors:
        raise SchemaError("media.json", errors)
    return doc


def media_index(media_doc: dict) -> dict[str, dict]:
    return {entry["id"]: entry for entry in media_doc.get("files", [])}


# ── timeline.json ────────────────────────────────────────────────────────────

def group_layouts(treatment: str) -> tuple[str, ...]:
    """The layouts of a collage, or the scenes of a gallery."""
    return themes.SCENES if treatment == "gallery" else COLLAGE_LAYOUTS


def shown_media(item: dict) -> list[str]:
    """Every media id an item shows, its first photo first.  Empty for a title."""
    return [item["media"], *(item.get("panels") or [])] if item.get("media") else []


def galleries_on(timeline: dict) -> bool:
    """Whether several photos in one row become a gallery rather than a collage."""
    return isinstance((timeline.get("features") or {}).get("gallery"), dict)


def validate_timeline_doc(
    doc: Any,
    media: Optional[dict] = None,
    places: Optional[dict] = None,
) -> list[str]:
    errors: list[str] = []
    if not _check_schema(doc, "timeline.json", errors):
        return errors
    if not _is_int(doc.get("revision")) or doc.get("revision", -1) < 0:
        errors.append("timeline.json: revision must be a non-negative integer")
    if "color_hash" in doc and (not isinstance(doc["color_hash"], str) or not doc["color_hash"]):
        errors.append("timeline.json: color_hash must be a non-empty string when present")
    rate = _check_rate_field(doc.get("rate"), "timeline.json.rate", errors)
    size = doc.get("size")
    if (not isinstance(size, list) or len(size) != 2 or not all(_is_int(v) and v > 0 for v in size)):
        errors.append("timeline.json: size must be [width, height] of positive integers")
    features = doc.get("features", {})
    if not isinstance(features, dict):
        errors.append("timeline.json: features must be an object")
    else:
        if "map_pins" in features and not isinstance(features["map_pins"], bool):
            errors.append("timeline.json.features.map_pins: must be true or false")
        if features.get("gallery") is not None:
            errors += [f"timeline.json.features.gallery: {problem}" for problem in themes.validate(features["gallery"])]
        if features.get("labels") is not None:
            errors += [f"timeline.json.features.labels: {problem}" for problem in labels.validate(features["labels"])]
        if features.get("resolution", "4k") not in RESOLUTIONS:
            errors.append(f"timeline.json.features.resolution: must be one of {', '.join(RESOLUTIONS)}")
        sharpen = features.get("sharpen", 0)
        if isinstance(sharpen, bool) or not isinstance(sharpen, (int, float)) or not 0 <= sharpen <= 1:
            errors.append("timeline.json.features.sharpen: must be a number from 0 to 1")
        if "beat_match" in features and features["beat_match"] not in BEAT_MODES:
            errors.append(f"timeline.json.features.beat_match: must be one of {', '.join(BEAT_MODES)}")
        loop = features.get("loop")
        if loop is not None and not (isinstance(loop, dict) and _is_int(loop.get("frames")) and loop["frames"] > 0
                                     and loop.get("style") in (None, *STYLES)):
            errors.append("timeline.json.features.loop: must hold a positive whole 'frames' and, if any, a known 'style'")
        if features.get("uneven_rates", "motion") not in UNEVEN_MODES:
            errors.append(f"timeline.json.features.uneven_rates: must be one of {', '.join(UNEVEN_MODES)}")
        fonts = features.get("title_font")
        if fonts is not None and not (isinstance(fonts, dict) and (fonts.get("cjk") or fonts.get("latin"))):
            errors.append("timeline.json.features.title_font: must name a 'cjk' or 'latin' font file")
        elif fonts and fonts.get("accent") and not re.fullmatch(r"#[0-9a-fA-F]{6}", str(fonts["accent"])):
            errors.append("timeline.json.features.title_font.accent: must look like '#c42c1e'")

    media_by_id = media_index(media) if media is not None else None
    place_ids = None
    if places is not None:
        place_ids = {p.get("id") for p in places.get("places", []) if isinstance(p, dict)}

    scene_ids: set[str] = set()
    scenes = doc.get("scenes", [])
    if not isinstance(scenes, list):
        errors.append("timeline.json: scenes must be a list")
        scenes = []
    for index, scene in enumerate(scenes):
        where = f"timeline.json scenes[{index}]"
        if not isinstance(scene, dict):
            errors.append(f"{where}: expected an object")
            continue
        _check_id(scene.get("id"), where, errors)
        if isinstance(scene.get("id"), str):
            if scene["id"] in scene_ids:
                errors.append(f"{where}: duplicate scene id {scene['id']!r}")
            scene_ids.add(scene["id"])
        if not isinstance(scene.get("title"), str) or not scene["title"].strip():
            errors.append(f"{where}.title: must be a non-empty string")
        if "place" in scene and scene["place"] is not None:
            if not isinstance(scene["place"], str):
                errors.append(f"{where}.place: must be a place id string or null")
            elif place_ids is not None and scene["place"] not in place_ids:
                errors.append(f"{where}.place: unknown place {scene['place']!r}")

    tracks = doc.get("tracks")
    if not isinstance(tracks, list):
        errors.append("timeline.json: tracks must be a list")
        return errors
    seen_track_ids: set[str] = set()
    seen_item_ids: set[str] = set()
    for t_index, track in enumerate(tracks):
        where = f"timeline.json tracks[{t_index}]"
        if not isinstance(track, dict):
            errors.append(f"{where}: expected an object")
            continue
        track_id = track.get("id")
        if not isinstance(track_id, str) or not track_id:
            errors.append(f"{where}: id must be a non-empty string")
        elif track_id in seen_track_ids:
            errors.append(f"{where}: duplicate track id {track_id!r}")
        else:
            seen_track_ids.add(track_id)
        if track.get("kind") not in TRACK_KINDS:
            errors.append(f"{where}.kind: must be 'video' or 'audio'")
        if "enabled" in track and not isinstance(track["enabled"], bool):
            errors.append(f"{where}.enabled: must be true or false")
        if "role" in track and track["role"] not in TRACK_ROLES:
            errors.append(f"{where}.role: must be one of {', '.join(TRACK_ROLES)}")
        items = track.get("items")
        if not isinstance(items, list):
            errors.append(f"{where}.items: must be a list")
            continue
        previous_end = 0
        previous_id: Optional[str] = None
        for i_index, item in enumerate(items):
            iwhere = f"{where} items[{i_index}]"
            if not isinstance(item, dict):
                errors.append(f"{iwhere}: expected an object")
                continue
            item_id = item.get("id")
            _check_id(item_id, iwhere, errors)
            if isinstance(item_id, str):
                if item_id in seen_item_ids:
                    errors.append(f"{iwhere}: duplicate item id {item_id!r}")
                seen_item_ids.add(item_id)
            kind = item.get("type")
            if "bookend" in item and track.get("kind") == "video":
                spec = item["bookend"]
                if kind != "title" or not isinstance(spec, dict) or spec.get("kind") not in ("intro", "outro"):
                    errors.append(f"{iwhere}.bookend: expected an opening or closing title")
                elif spec.get("edition") == 1:
                    from .scenes import valid_scene
                    if not valid_scene(spec, media_by_id) or (i_index != (0 if spec["kind"] == "intro" else len(items)-1)):
                        errors.append(f"{iwhere}.bookend: invalid scene or position. Reapply with scenes {spec['kind']}.")
            if kind not in ITEM_TYPES:
                errors.append(f"{iwhere}.type: must be one of {', '.join(ITEM_TYPES)}, got {kind!r}")
            at = item.get("at")
            frames = item.get("frames")
            if not _is_int(at) or at < 0:
                errors.append(f"{iwhere}.at: must be a non-negative whole frame")
                at = None
            if not _is_int(frames) or frames <= 0:
                errors.append(f"{iwhere}.frames: must be a positive whole number of frames")
                frames = None
            if at is not None and frames is not None:
                if at < previous_end:
                    errors.append(
                        f"{iwhere}: starts at frame {at}, overlapping {previous_id} which ends at frame {previous_end}"
                    )
                previous_end = at + frames
            previous_id = item_id if isinstance(item_id, str) else previous_id
            if "status" in item and item["status"] not in ITEM_STATUS:
                errors.append(f"{iwhere}.status: must be one of {', '.join(ITEM_STATUS)}")
            if "locked" in item and not isinstance(item["locked"], bool):
                errors.append(f"{iwhere}.locked: must be true or false")
            if "scene" in item and item["scene"] is not None:
                if not isinstance(item["scene"], str):
                    errors.append(f"{iwhere}.scene: must be a scene id string")
                elif scene_ids and item["scene"] not in scene_ids:
                    errors.append(f"{iwhere}.scene: unknown scene {item['scene']!r}")
            if "place" in item and item["place"] is not None:
                if not isinstance(item["place"], str):
                    errors.append(f"{iwhere}.place: must be a place id string or null")
                elif place_ids is not None and item["place"] not in place_ids:
                    errors.append(f"{iwhere}.place: unknown place {item['place']!r}")
            for text_field in ("why", "notes", "scene_title"):
                if text_field in item and item[text_field] is not None and not isinstance(item[text_field], str):
                    errors.append(f"{iwhere}.{text_field}: must be a string")
            media_id = item.get("media")
            source_in: Optional[Fraction] = None
            if kind == "title":
                if not isinstance(item.get("text"), str) or not item.get("text", "").strip():
                    errors.append(f"{iwhere}.text: a title item needs non-empty text")
                if media_id is not None:
                    errors.append(f"{iwhere}: a title item has no media")
            elif kind in ITEM_TYPES:
                if not isinstance(media_id, str) or not media_id:
                    errors.append(f"{iwhere}.media: {kind} item needs a media id")
                elif media_by_id is not None and media_id not in media_by_id:
                    errors.append(f"{iwhere}.media: unknown media {media_id!r}")
                if kind in ("clip", "broll", "map"):
                    if "in" not in item:
                        errors.append(f"{iwhere}.in: {kind} item needs a source in point")
                    else:
                        source_in = _check_fraction_field(item.get("in"), f"{iwhere}.in", errors, minimum=Fraction(0))
                elif "in" in item and item["in"] is not None:
                    source_in = _check_fraction_field(item.get("in"), f"{iwhere}.in", errors, minimum=Fraction(0))
                else:
                    source_in = Fraction(0)
            if kind in ("clip", "broll", "map") and media_by_id is not None and isinstance(media_id, str) and media_id in media_by_id:
                entry = media_by_id[media_id]
                allowed_kinds = ("video", "audio") if (kind == "clip" and track.get("kind") == "audio") else ("video",)
                if entry.get("kind") not in allowed_kinds:
                    errors.append(
                        f"{iwhere}.media: {kind} item needs {' or '.join(allowed_kinds)} media, "
                        f"{media_id!r} is {entry.get('kind')}"
                    )
                if source_in is not None and frames is not None and rate is not None:
                    duration = parse_fraction(entry["duration"]) if entry.get("duration") is not None else None
                    if duration is not None:
                        end = source_in + frames_to_seconds(frames, rate)
                        tolerance = END_TOLERANCE_FRAMES / rate
                        if end > duration + tolerance:
                            errors.append(
                                f"{iwhere}: source range ends at {float(end):.6f}s, past the end of {media_id} "
                                f"({float(duration):.6f}s)"
                            )
            if kind == "photo" and media_by_id is not None and isinstance(media_id, str) and media_id in media_by_id:
                entry = media_by_id[media_id]
                if entry.get("kind") != "photo":
                    errors.append(f"{iwhere}.media: photo item needs photo media, {media_id!r} is {entry.get('kind')}")
            if kind == "photo":
                if "treatment" in item and item["treatment"] not in PHOTO_TREATMENTS:
                    errors.append(f"{iwhere}.treatment: must be one of {', '.join(PHOTO_TREATMENTS)}")
                if "move" in item and item["move"] not in PHOTO_MOVES:
                    errors.append(f"{iwhere}.move: must be one of {', '.join(PHOTO_MOVES)}")
                focus = item.get("focus")
                if focus is not None and not (
                    isinstance(focus, list) and len(focus) == 2
                    and all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1 for v in focus)
                ):
                    errors.append(f"{iwhere}.focus: must be [x, y], each between 0 and 1")
                panels = item.get("panels")
                group = item.get("treatment")
                if group in GROUPS:
                    if not (isinstance(panels, list) and 1 <= len(panels) <= MAX_PANELS[group] and all(isinstance(v, str) for v in panels)):
                        errors.append(f"{iwhere}.panels: a {group} needs 1 to {MAX_PANELS[group]} more photos")
                    elif media_by_id is not None:
                        for media_id_ in panels:
                            if (media_by_id.get(media_id_) or {}).get("kind") != "photo":
                                errors.append(f"{iwhere}.panels: {media_id_!r} is not a photo in media.json")
                    if group == "gallery" and isinstance(panels, list) and len({str(v) for v in (media_id, *panels)}) <= len(panels):
                        errors.append(f"{iwhere}.panels: a photo is in the gallery twice")
                    if item.get("layout") is not None and item["layout"] not in group_layouts(group):
                        errors.append(f"{iwhere}.layout: must be one of {', '.join(group_layouts(group))}")
                elif panels is not None:
                    errors.append(f"{iwhere}.panels: only a collage or a gallery has panels")
            if kind == "title" and item.get("style", "plain") not in TITLE_STYLES:
                errors.append(f"{iwhere}.style: a title can be {', '.join(TITLE_STYLES)}")
            elif kind == "title":
                errors += [f"{iwhere}: {problem}" for problem in labels.validate_item(item)]
            gain = item.get("gain")
            if gain is not None and not (isinstance(gain, (int, float)) and not isinstance(gain, bool) and GAIN_DB[0] <= gain <= GAIN_DB[1]):
                errors.append(f"{iwhere}.gain: must be from {GAIN_DB[0]} to {GAIN_DB[1]} dB")
            if "solo" in item and (kind != "photo" or not isinstance(item["solo"], bool)):
                errors.append(f"{iwhere}.solo: only a photo is solo, true or false")
            if "mute" in item and not isinstance(item["mute"], bool):
                errors.append(f"{iwhere}.mute: must be true or false")
            if "sound" in item and item["sound"] not in ("lead", "under"):
                errors.append(f"{iwhere}.sound: must be lead or under")
            transition = item.get("transition")
            if transition is not None:
                if not isinstance(transition, dict):
                    errors.append(f"{iwhere}.transition: must be an object")
                else:
                    tkind = transition.get("kind")
                    if transition.get("style") is not None and (tkind != "dissolve" or transition["style"] not in STYLES):
                        errors.append(f"{iwhere}.transition.style: a dissolve can have one of {', '.join(STYLES)}")
                    if tkind not in TRANSITION_KINDS:
                        errors.append(f"{iwhere}.transition.kind: must be 'cut' or 'dissolve'")
                    tframes = transition.get("frames", 0)
                    if not _is_int(tframes) or tframes < 0:
                        errors.append(f"{iwhere}.transition.frames: must be a non-negative whole frame count")
                    elif tkind == "dissolve":
                        if tframes <= 0:
                            errors.append(f"{iwhere}.transition.frames: a dissolve needs at least one frame")
                        else:
                            if i_index == 0:
                                errors.append(f"{iwhere}.transition: a dissolve needs a previous item on the track")
                            elif frames is not None:
                                prev = items[i_index - 1]
                                prev_frames = prev.get("frames") if isinstance(prev, dict) else None
                                if _is_int(prev_frames) and tframes > min(frames, prev_frames):
                                    errors.append(
                                        f"{iwhere}.transition.frames: dissolve of {tframes} frames is longer than "
                                        f"the shorter neighbouring item ({min(frames, prev_frames)} frames)"
                                    )
            beat = item.get("beat")
            if beat is not None:
                if not isinstance(beat, dict) or not _is_int(beat.get("n")) or beat.get("n", -1) < 0:
                    errors.append(f"{iwhere}.beat: must be an object with a non-negative whole beat number")
                elif "error_frames" in beat and not _is_int(beat["error_frames"]):
                    errors.append(f"{iwhere}.beat.error_frames: must be a whole number of frames")

    markers = doc.get("markers", [])
    if not isinstance(markers, list):
        errors.append("timeline.json: markers must be a list")
    else:
        for index, marker in enumerate(markers):
            where = f"timeline.json markers[{index}]"
            if not isinstance(marker, dict):
                errors.append(f"{where}: expected an object")
                continue
            if "id" in marker:
                _check_id(marker["id"], where, errors)
            if not _is_int(marker.get("at")) or marker.get("at", -1) < 0:
                errors.append(f"{where}.at: must be a non-negative whole frame")
            if not isinstance(marker.get("label"), str) or not marker.get("label", "").strip():
                errors.append(f"{where}.label: must be a non-empty string")

    rejected = doc.get("rejected", [])
    if not isinstance(rejected, list):
        errors.append("timeline.json: rejected must be a list")
    else:
        for index, entry in enumerate(rejected):
            where = f"timeline.json rejected[{index}]"
            if not isinstance(entry, dict):
                errors.append(f"{where}: expected an object")
                continue
            entry_id = entry.get("id")
            if entry_id is not None:
                _check_id(entry_id, where, errors)
                if isinstance(entry_id, str):
                    if entry_id in seen_item_ids:
                        errors.append(f"{where}: duplicate id {entry_id!r}")
                    seen_item_ids.add(entry_id)
            media_id = entry.get("media")
            if media_id is None and (entry.get("item") or {}).get("type") == "title":
                pass  # a left-out title has no media
            elif not isinstance(media_id, str) or not media_id:
                errors.append(f"{where}.media: must be a media id")
            elif media_by_id is not None and media_id not in media_by_id:
                errors.append(f"{where}.media: unknown media {media_id!r}")
            start = _check_fraction_field(entry.get("in"), f"{where}.in", errors, minimum=Fraction(0))
            end = _check_fraction_field(entry.get("out"), f"{where}.out", errors, minimum=Fraction(0))
            if start is not None and end is not None and end <= start:
                errors.append(f"{where}: out must be after in")
            if not isinstance(entry.get("reason"), str) or not entry.get("reason", "").strip():
                errors.append(f"{where}.reason: must be a non-empty string")
    return errors


def validate_timeline(doc: Any, media: Optional[dict] = None, places: Optional[dict] = None) -> dict:
    errors = validate_timeline_doc(doc, media=media, places=places)
    if errors:
        raise SchemaError("timeline.json", errors)
    return doc


# ── places.json ──────────────────────────────────────────────────────────────

def validate_places_doc(doc: Any) -> list[str]:
    errors: list[str] = []
    if not _check_schema(doc, "places.json", errors):
        return errors
    if "enabled" in doc and not isinstance(doc["enabled"], bool):
        errors.append("places.json: enabled must be true or false")
    places = doc.get("places")
    if not isinstance(places, list):
        errors.append("places.json: 'places' must be a list")
        return errors
    seen: set[str] = set()
    for index, pin in enumerate(places):
        where = f"places.json places[{index}]"
        if not isinstance(pin, dict):
            errors.append(f"{where}: expected an object")
            continue
        _check_id(pin.get("id"), where, errors)
        if isinstance(pin.get("id"), str):
            if pin["id"] in seen:
                errors.append(f"{where}: duplicate id {pin['id']!r}")
            seen.add(pin["id"])
        if not isinstance(pin.get("name"), str) or not pin.get("name", "").strip():
            errors.append(f"{where}.name: must be a non-empty string")
        lat, lng = pin.get("lat"), pin.get("lng")
        if not isinstance(lat, (int, float)) or isinstance(lat, bool) or not -90 <= lat <= 90:
            errors.append(f"{where}.lat: must be a number between -90 and 90")
        if not isinstance(lng, (int, float)) or isinstance(lng, bool) or not -180 <= lng <= 180:
            errors.append(f"{where}.lng: must be a number between -180 and 180")
        for numeric in ("altitude_m", "accuracy_m", "heading_deg"):
            value = pin.get(numeric)
            if value is not None and (not isinstance(value, (int, float)) or isinstance(value, bool)):
                errors.append(f"{where}.{numeric}: must be a number or null")
        if pin.get("heading_deg") is not None and not 0 <= pin["heading_deg"] <= 360:
            errors.append(f"{where}.heading_deg: must be between 0 and 360")
        if pin.get("accuracy_m") is not None and pin["accuracy_m"] < 0:
            errors.append(f"{where}.accuracy_m: must not be negative")
        if pin.get("visibility") not in VISIBILITY:
            errors.append(f"{where}.visibility: must be one of {', '.join(VISIBILITY)}")
        if pin.get("confidence") not in (None, *CONFIDENCES):
            errors.append(f"{where}.confidence: must be one of {', '.join(CONFIDENCES)}")
        if "source" in pin and not isinstance(pin["source"], (str, dict)):
            errors.append(f"{where}.source: must be a string or an object")
        if "media" in pin and not (isinstance(pin["media"], list) and all(isinstance(m, str) for m in pin["media"])):
            errors.append(f"{where}.media: must be a list of media ids")
    return errors


def validate_places(doc: Any) -> dict:
    errors = validate_places_doc(doc)
    if errors:
        raise SchemaError("places.json", errors)
    return doc


# ── sync.json ────────────────────────────────────────────────────────────────

def validate_sync_doc(doc: Any) -> list[str]:
    errors: list[str] = []
    if not _check_schema(doc, "sync.json", errors):
        return errors
    cameras = doc.get("cameras")
    if not isinstance(cameras, list):
        errors.append("sync.json: 'cameras' must be a list")
        return errors
    for index, camera in enumerate(cameras):
        where = f"sync.json cameras[{index}]"
        if not isinstance(camera, dict):
            errors.append(f"{where}: expected an object")
            continue
        if not isinstance(camera.get("id"), str) or not camera.get("id"):
            errors.append(f"{where}.id: must be a non-empty string")
        if camera.get("status") not in SYNC_STATUS:
            errors.append(f"{where}.status: must be one of {', '.join(SYNC_STATUS)}")
        if "offset_s" in camera and camera["offset_s"] is not None:
            _check_fraction_field(camera["offset_s"], f"{where}.offset_s", errors)
        if "drift_ppm" in camera and camera["drift_ppm"] is not None and not isinstance(camera["drift_ppm"], (int, float)):
            errors.append(f"{where}.drift_ppm: must be a number or null")
        recordings = camera.get("recordings")
        if recordings is not None:
            if not isinstance(recordings, list):
                errors.append(f"{where}.recordings: must be a list")
            else:
                for r_index, recording in enumerate(recordings):
                    rwhere = f"{where}.recordings[{r_index}]"
                    if not isinstance(recording, dict):
                        errors.append(f"{rwhere}: expected an object")
                        continue
                    if "offset_s" in recording and recording["offset_s"] is not None:
                        _check_fraction_field(recording["offset_s"], f"{rwhere}.offset_s", errors)
                    if "status" in recording and recording["status"] not in SYNC_STATUS:
                        errors.append(f"{rwhere}.status: must be one of {', '.join(SYNC_STATUS)}")
    return errors


def validate_sync(doc: Any) -> dict:
    errors = validate_sync_doc(doc)
    if errors:
        raise SchemaError("sync.json", errors)
    return doc


# ── music.json ───────────────────────────────────────────────────────────────

def validate_music_doc(doc: Any) -> list[str]:
    errors: list[str] = []
    if not _check_schema(doc, "music.json", errors):
        return errors
    if not isinstance(doc.get("track"), str) or not doc.get("track"):
        errors.append("music.json: track must be a path string")
    if doc.get("mode") not in BEAT_MODES:
        errors.append(f"music.json: mode must be one of {', '.join(BEAT_MODES)}")
    cues = doc.get("cues", [])
    if not isinstance(cues, list):
        errors.append("music.json: cues must be a list")
    else:
        for index, cue in enumerate(cues):
            where = f"music.json cues[{index}]"
            if not isinstance(cue, dict) or not all(isinstance(cue.get(k), str) and cue[k] for k in ("track", "scene")):
                errors.append(f"{where}: needs a track and a scene")
            else:
                _check_fraction_field(cue.get("skip", "0/1"), f"{where}.skip", errors, minimum=Fraction(0))
    beats = doc.get("beats", [])
    if not isinstance(beats, list):
        errors.append("music.json: beats must be a list")
    else:
        last: Optional[Fraction] = None
        for index, beat in enumerate(beats):
            where = f"music.json beats[{index}]"
            if not isinstance(beat, dict):
                errors.append(f"{where}: expected an object")
                continue
            value = _check_fraction_field(beat.get("t"), f"{where}.t", errors, minimum=Fraction(0))
            if value is not None:
                if last is not None and value <= last:
                    errors.append(f"{where}.t: beats must be in ascending order")
                last = value
    return errors


def validate_music(doc: Any) -> dict:
    errors = validate_music_doc(doc)
    if errors:
        raise SchemaError("music.json", errors)
    return doc


# ── color.json ───────────────────────────────────────────────────────────────

def validate_color_doc(doc: Any) -> list[str]:
    errors: list[str] = []
    if not _check_schema(doc, "color.json", errors):
        return errors
    if not isinstance(doc.get("enabled"), bool):
        errors.append("color.json: enabled must be true or false")
    look = doc.get("look")
    if look is not None:
        if not isinstance(look, dict):
            errors.append("color.json: look must be an object or null")
        else:
            if not isinstance(look.get("lut"), str) or not look.get("lut"):
                errors.append("color.json.look.lut: must be a path string")
            strength = look.get("strength", 1.0)
            if not isinstance(strength, (int, float)) or not 0 <= strength <= 1:
                errors.append("color.json.look.strength: must be between 0 and 1")
    groups = doc.get("groups", [])
    if not isinstance(groups, list):
        errors.append("color.json: groups must be a list")
    else:
        seen: set[str] = set()
        for index, group in enumerate(groups):
            where = f"color.json groups[{index}]"
            if not isinstance(group, dict):
                errors.append(f"{where}: expected an object")
                continue
            if not isinstance(group.get("id"), str) or not group.get("id"):
                errors.append(f"{where}.id: must be a non-empty string")
            elif group["id"] in seen:
                errors.append(f"{where}: duplicate group id {group['id']!r}")
            else:
                seen.add(group["id"])
            if group.get("convert") is not None and not isinstance(group["convert"], str):
                errors.append(f"{where}.convert: must be a path string or null")
            if "trim" in group and not isinstance(group["trim"], dict):
                errors.append(f"{where}.trim: must be an object")
            if "look_strength" in group and (
                not isinstance(group["look_strength"], (int, float)) or not 0 <= group["look_strength"] <= 1
            ):
                errors.append(f"{where}.look_strength: must be between 0 and 1")
    shots = doc.get("shots", {})
    if not isinstance(shots, dict):
        errors.append("color.json: shots must be an object keyed by item id")
    return errors


def validate_color(doc: Any) -> dict:
    errors = validate_color_doc(doc)
    if errors:
        raise SchemaError("color.json", errors)
    return doc


# ── loading and saving ───────────────────────────────────────────────────────

def load_media(path: Path) -> dict:
    if not Path(path).is_file():
        raise SchemaError("media.json", [f"{path} does not exist; run ingest first"])
    return validate_media(read_json(path))


def load_timeline(path: Path, media: Optional[dict] = None, places: Optional[dict] = None) -> dict:
    if not Path(path).is_file():
        raise SchemaError("timeline.json", [f"{path} does not exist; run storyboard build first"])
    return validate_timeline(read_json(path), media=media, places=places)


def save_timeline(path: Path, doc: dict) -> None:
    validate_timeline(doc)
    write_json(path, doc)


# ── timeline queries ─────────────────────────────────────────────────────────

def iter_items(timeline: dict) -> Iterable[tuple[dict, dict]]:
    for track in timeline.get("tracks", []):
        for item in track.get("items", []):
            yield track, item


def items_by_id(timeline: dict) -> dict[str, dict]:
    return {item["id"]: item for _, item in iter_items(timeline)}


def find_item(timeline: dict, item_id: str) -> tuple[dict, dict]:
    for track, item in iter_items(timeline):
        if item["id"] == item_id:
            return track, item
    raise RoughCutError(f"no item with id {item_id!r}")


def visible_tracks(timeline: dict, kind: Optional[str] = None) -> list[dict]:
    tracks = [t for t in timeline.get("tracks", []) if t.get("enabled", True)]
    if kind is not None:
        tracks = [t for t in tracks if t.get("kind") == kind]
    return tracks


def main_track(timeline: dict) -> dict:
    tracks = visible_tracks(timeline, "video")
    for track in tracks:
        if track.get("role") == "main":
            return track
    for track in tracks:
        if not track.get("role") or track.get("role") == "main":
            return track
    raise RoughCutError("timeline has no enabled main video track")


def timeline_length_frames(timeline: dict) -> int:
    """The last visible frame sets the cut length, not unused music beyond it."""
    return max((item["at"] + item["frames"] for track in visible_tracks(timeline, "video")
                for item in track.get("items", [])), default=0)


def programme_ranges(timeline: dict) -> dict[str, tuple[int, int]]:
    return {item["id"]: (item["at"], item["at"] + item["frames"]) for _, item in iter_items(timeline)}


def new_id(prefix: str, existing: Iterable[str], width: int = 3) -> str:
    """Next free id such as ``s015``.  IDs are never reused."""
    taken = set(existing)
    highest = 0
    pattern = re.compile(rf"^{re.escape(prefix)}(\d+)$")
    for value in taken:
        match = pattern.match(value)
        if match:
            highest = max(highest, int(match.group(1)))
    number = highest + 1
    while True:
        candidate = f"{prefix}{number:0{width}d}"
        if candidate not in taken:
            return candidate
        number += 1


def all_ids(timeline: dict) -> set[str]:
    ids = {item["id"] for _, item in iter_items(timeline)}
    ids.update(entry.get("id") for entry in timeline.get("rejected", []) if entry.get("id"))
    ids.update(scene.get("id") for scene in timeline.get("scenes", []) if scene.get("id"))
    return ids


def source_range_seconds(item: dict, rate: Fraction) -> tuple[Fraction, Fraction]:
    """(source in, source duration) in exact seconds for a video-like item."""
    start = parse_fraction(item.get("in", "0/1"))
    duration = frames_to_seconds(item["frames"], rate)
    return start, duration


def normalize_item(doc: dict, item: dict) -> dict:
    """Canonicalise fractions on an item (in place) and return it."""
    if "in" in item and item["in"] is not None:
        item["in"] = frac_str(parse_fraction(item["in"]))
    return item


def empty_timeline(rate: str, size: list[int], *, title: Optional[str] = None) -> dict:
    doc: dict = {
        "schema": SCHEMA_VERSION,
        "revision": 0,
        "rate": frac_str(parse_rate(rate)),
        "size": list(size),
        "features": {"map_pins": False, "beat_match": "off"},
        "scenes": [],
        "tracks": [
            {"id": "V1", "kind": "video", "role": "main", "enabled": True, "items": []},
        ],
        "rejected": [],
        "markers": [],
    }
    if title:
        doc["title"] = title
    return doc
