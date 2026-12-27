"""Optional map pins and map transition clips.

Map pins are off until the user turns them on.  Readings stay in
``media.json`` and ``places.json``; everything that leaves the job -- the
storyboard, ``trip.json``, map renders, exports and command output -- goes
through :func:`public_position`, which keeps a hidden stop out and rounds an
area stop.  A rendered map clip becomes a normal ``map`` timeline item.
"""
from __future__ import annotations

import copy
import shutil
from collections import Counter
from pathlib import Path
from typing import Any, Optional

from .common import (
    Job,
    RoughCutError,
    display_path,
    frac_str,
    frames_to_seconds,
    job_from_args,
    parse_rate,
    read_json,
    round_frames,
    sibling_skill_dir,
    utc_now,
    write_json,
)
from . import logos
from .layout import leave_out, relay
from .places import (
    build_places,
    effective_visibility,
    haversine_km,
    origin_text,
    public_position,
)
from .timeline import (
    all_ids,
    load_media,
    load_timeline,
    main_track,
    media_index,
    new_id,
    shown_media,
    validate_media_doc,
    validate_places,
    validate_timeline,
)

MIN_CHANGE_KM = 1.0
MAP_MODES = ("car", "train", "plane")
OTHER_MODES = ("walk", "cycle", "ferry", "bus", "boat")
ENGINES = ("offline", "maplibre", "google")
STYLES = ("3d-terrain", "classic-terrain", "satellite", "dark", "cartoon")
# The little drawings the cartoon map can put on a stop.
LANDMARKS = (
    "city", "house", "gate", "pagoda", "museum", "tower", "bridge", "station", "airport", "food", "tea",
    "shopping", "panda", "mountain", "beach", "park", "lights",
)
MAP_LOOK_QUESTION = (
    "Which map should the film use? maplibre: a true map from OpenStreetMap with 3D hills, where a 3D car or train "
    "follows the real road or railway; free, no key, but it sends the stops to open map services. cartoon: a drawing "
    "with little pictures, made on this computer; the places are not where they really are. offline: a plain globe "
    "with rough continents, made on this computer, for places far apart. Or no map. Recommend maplibre when viewers should see the real route. "
    "google, only when the user asks for it: the real Google map in 3D; it needs a key, sends the stops to Google, keeps "
    "its logo on screen, and Google's terms may not allow its map in an exported video."
)
GOOGLE_WARNING = (
    "Google's terms may not allow frames of its map in an exported video, and this skill could not confirm that they do. "
    "Tell the user to check https://cloud.google.com/maps-platform/terms before publishing, and offer --engine maplibre."
)
UNNAMED = "Unnamed place"
PINS_MODE = "pins"
MAX_PINS = 12
# The offline map draws each continent from a few dozen points, so closer in than this it shows no coast, river or street.
COARSE_KM = 800.0
COARSE_WARNING = (
    "the offline map only has rough continents. These places are close together, so they stand on an almost empty ground, and one near "
    "a coast can look as if it were in the sea. Tell the user, and offer the true map (--engine maplibre) or the cartoon (--style cartoon)"
)
# The map renderer's own names for what it drew with, and the engine each one belongs to.
DRAWN_WITH = {
    "offline-cartoon": "offline", "offline-fallback": "offline", "maplibre-3d": "maplibre",
    "google-3d": "google", "google-hybrid-classic-terrain": "google",
}
CARTOON_SECONDS = 6.5
MIN_MAP_SECONDS = 3.0
PROJECT_FILES = (
    "trip.json", "route.json", "index.html", "out.mp4", "map.mp4", "preview-1080p.mp4", "out.render.json", "map.render.json",
)

CREDIT_MAPLIBRE = (
    "map data",
    "Map data © OpenStreetMap contributors (openstreetmap.org/copyright). Map tiles: OpenFreeMap © OpenMapTiles.",
    "OpenStreetMap contributors (ODbL 1.0); OpenMapTiles / OpenFreeMap",
)
CREDIT_TERRAIN = (
    "map terrain",
    "Terrain: Terrain Tiles by Mapzen on AWS Open Data; sources: github.com/tilezen/joerd/blob/master/docs/attribution.md",
    "Mapzen / AWS Open Data, attribution required",
)
CREDIT_SATELLITE = (
    "map imagery",
    "EOxCloudless https://cloudless.eox.at by EOX IT Services GmbH (Contains modified Copernicus Sentinel data 2024)",
    "CC BY-NC-SA 4.0",
)
CREDIT_SATELLITE_WARNING = (
    "warning",
    "The satellite map style is licensed for non-commercial use only (CC BY-NC-SA 4.0). Ask before using it in a commercial video.",
    "EOX Sentinel-2 cloudless licence",
)
CREDIT_GOOGLE = (
    "map",
    "Keep Google's on-screen logo and attribution visible. Do not crop, cover or blur them.",
    "Google Maps Platform Terms",
)
CREDIT_ROUTING = (
    "routing",
    "Routing and geocoding data © OpenStreetMap contributors",
    "ODbL 1.0",
)
CREDIT_OFFLINE = (
    "map",
    "Map: built-in offline globe and relief from trove-video-mapview (no map tiles or online service used)",
    "trove-video-mapview, MIT",
)
CREDIT_CARTOON = (
    "map",
    "Map: illustration drawn by trove-video-mapview, not to scale (no map data or online service used)",
    "trove-video-mapview, MIT",
)
CREDIT_SOUNDS = {
    "car": ("sound", '"SB-I-55-Stevenson@68MPH" by Illinois_Roadbuff, CC BY 4.0, via Wikimedia Commons', "CC BY 4.0"),
    "plane": ("sound", '"Airplane, Boeing, Flyby, Right to Left, A" by InspectorJ (www.jshaw.co.uk), CC BY 4.0, via Wikimedia Commons', "CC BY 4.0"),
    "train": ("sound", '"Northern Trains 323239" by TheFrog001, CC0', "CC0 1.0"),
}
CREDIT_GEONAMES = (
    "place names",
    "Place names: GeoNames cities500 (geonames.org), CC BY 4.0",
    "GeoNames cities500, CC BY 4.0",
)


# ── places and public views ──────────────────────────────────────────────────

def _places_for(job: Job, media_doc: dict, *, create: bool = True) -> dict:
    if job.places_file.is_file():
        return validate_places(read_json(job.places_file))
    if not create:
        return {"schema": 1, "enabled": False, "places": []}
    doc = validate_places(build_places(media_doc, enabled=False))
    write_json(job.places_file, doc)
    return doc


def _write_places(job: Job, places: dict) -> dict:
    doc = validate_places(places)
    write_json(job.places_file, doc)
    return doc


def public_pin_view(pin: dict, pins: list[dict]) -> dict:
    """What may appear in command output: no hidden stop, no exact area position."""
    visibility = effective_visibility(pin, pins)
    view: dict[str, Any] = {"id": pin["id"], "visibility": visibility}
    if visibility == "hidden":
        return view
    lat, lng = public_position(pin, pins)
    view.update({
        "name": pin["name"], "lat": lat, "lng": lng, "origin": origin_text(pin),
        "estimated": bool(pin.get("estimated")),
    })
    if visibility == "exact":
        for key in ("accuracy_m", "altitude_m", "heading_deg", "fix_utc"):
            if pin.get(key) is not None:
                view[key] = pin[key]
    if pin.get("airport"):
        view["airport"] = {"lat": pin["airport"]["lat"], "lng": pin["airport"]["lng"]}
    logo = logos.logo_of(pin, pins)
    if logo:
        view["logo"] = {"kind": logo.get("kind"), "source": logo.get("source"), "title": logo.get("title")}
    return view


def _day_questions(media_doc: dict, pins: list[dict]) -> list[dict]:
    """Ask about the first and last stop of each day."""
    media = media_index(media_doc)
    by_id = {p["id"]: p for p in pins}
    days: dict[str, dict[str, str]] = {}
    for pin in pins:
        for media_id in pin.get("media") or []:
            entry = media.get(media_id)
            if not entry:
                continue
            captured = entry.get("captured") or {}
            local = captured.get("local") or captured.get("utc")
            if not local:
                continue
            day = str(local)[:10]
            when = str(captured.get("utc") or local)
            slot = days.setdefault(day, {})
            if pin["id"] not in slot or when < slot[pin["id"]]:
                slot[pin["id"]] = when
    questions: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for day in sorted(days):
        ordered = sorted(days[day].items(), key=lambda pair: (pair[1], pair[0]))
        if not ordered:
            continue
        picks = [("first", ordered[0][0])]
        if len(ordered) == 1:
            picks = [("first and last", ordered[0][0])]
        elif ordered[-1][0] != ordered[0][0]:
            picks.append(("last", ordered[-1][0]))
        for position, pin_id in picks:
            if (day, pin_id) in seen:
                continue
            seen.add((day, pin_id))
            pin = by_id[pin_id]
            visibility = effective_visibility(pin, pins)
            label = pin["name"] if visibility != "hidden" else f"pin {pin_id}"
            questions.append({
                "day": day, "position": position, "place": pin_id, "visibility": visibility,
                "question": f"Day {day}: {label} is the {position} stop. Should its position be exact, shown only as an area, or hidden?",
            })
    return questions


def _hidden_name_warnings(timeline: Optional[dict], places: dict) -> list[str]:
    pins = places.get("places", [])
    hidden = [p for p in pins if effective_visibility(p, pins) == "hidden"]
    if not hidden or not timeline:
        return []
    texts: list[tuple[str, str]] = []
    for scene in timeline.get("scenes", []):
        texts.append((f"scene {scene['id']} title", scene.get("title") or ""))
    for track in timeline.get("tracks", []):
        for item in track.get("items", []):
            for key in ("text", "why", "notes"):
                if item.get(key):
                    texts.append((f"item {item['id']} {key}", str(item[key])))
    warnings = []
    for pin in hidden:
        name = pin["name"].strip().lower()
        if len(name) < 4:
            continue
        for where, text in texts:
            if name in text.lower():
                warnings.append(f"the {where} names a hidden stop; change it before export")
    return warnings


def _assign_scene_places(timeline: dict, places: dict) -> bool:
    """Give scenes without a place the pin that most of their media belong to."""
    owner = {m: pin["id"] for pin in places.get("places", []) for m in pin.get("media", [])}
    changed = False
    for scene in timeline.get("scenes", []):
        if scene.get("place") or scene.get("place_name"):
            continue
        votes: Counter = Counter()
        for track in timeline.get("tracks", []):
            if track.get("role") not in ("main", "overlay"):
                continue
            for item in track.get("items", []):
                if item.get("scene") == scene["id"]:
                    votes.update(owner[media_id] for media_id in shown_media(item) if media_id in owner)
        if votes:
            scene["place"] = votes.most_common(1)[0][0]
            changed = True
    return changed


def _places_shown(record: dict) -> list[str]:
    """Every place a map plan or map record shows. Older ones name only the two ends of a leg."""
    named = record.get("places")
    found = named if isinstance(named, list) and named else [record.get("from"), record.get("to")]
    return [place_id for place_id in found if place_id]


def _scrub_projects(job: Job, changed: set[str]) -> list[str]:
    """Remove coordinates of a changed pin from map projects that used it."""
    removed: list[str] = []
    if not changed or not job.maps_dir.is_dir():
        return removed
    for plan_file in sorted(job.maps_dir.glob("*/plan.json")):
        try:
            plan = read_json(plan_file)
        except (OSError, ValueError):
            continue
        if not changed.intersection(_places_shown(plan)):
            continue
        folder = plan_file.parent
        for name in PROJECT_FILES:
            path = folder / name
            if path.is_file():
                path.unlink()
                removed.append(display_path(path, job.directory))
        for pattern in ("preview*.mp4", "qa/*.json", "qa/*.png", "qa/frames/*.png", "audio/*", "city-icons/logo-p[0-9]*.png"):
            for path in folder.glob(pattern):
                if path.is_file():
                    path.unlink()
                    removed.append(display_path(path, job.directory))
    return removed


def _stale_map_items(timeline: dict, media_doc: dict, places: dict) -> list[str]:
    """Map items whose pins have moved, changed visibility or turned off."""
    media = media_index(media_doc)
    pins = places.get("places", [])
    by_id = {p["id"]: p for p in pins}
    enabled = bool(places.get("enabled"))
    problems: list[str] = []
    for track in timeline.get("tracks", []):
        for item in track.get("items", []):
            entry = media.get(item.get("media") or "")
            record = (entry or {}).get("map")
            if not isinstance(record, dict):
                continue
            reasons: list[str] = []
            if not enabled:
                reasons.append("map pins are off")
            for place_id in _places_shown(record):
                pin = by_id.get(place_id)
                if pin is None:
                    reasons.append(f"pin {place_id} is gone")
                    continue
                if effective_visibility(pin, pins) == "hidden":
                    reasons.append(f"pin {place_id} is hidden")
                    continue
                position = public_position(pin, pins)
                recorded = (record.get("positions") or {}).get(place_id)
                if recorded is None or [float(position[0]), float(position[1])] != [float(recorded[0]), float(recorded[1])]:
                    reasons.append(f"pin {place_id} has moved or changed visibility")
                drawn = ((record.get("logos") or {}).get(place_id) or {}).get("sha256")
                if drawn != (logos.logo_of(pin, pins, record.get("style")) or {}).get("sha256"):
                    reasons.append(f"the logo of pin {place_id} changed")
                if record.get("mode") != "plane":
                    continue  # only a flight is drawn from the airport
                airport = pin.get("airport")
                recorded_airport = (record.get("airports") or {}).get(place_id)
                expected_airport = [airport["lat"], airport["lng"]] if isinstance(airport, dict) else None
                if expected_airport != recorded_airport:
                    reasons.append(f"the airport for {place_id} changed")
            if reasons:
                problems.append(
                    f"{item['id']} uses a map clip that is out of date ({'; '.join(reasons)}); "
                    f"run map plan and map place again, or leave {item['id']} out"
                )
    return problems


def stale_map_items(timeline: dict, media_doc: dict, places: Optional[dict]) -> list[str]:
    """Public check used by preview, export and check before any render."""
    return _stale_map_items(timeline, media_doc, places or {"schema": 1, "enabled": False, "places": []})


def _move_stale_maps_to_left_out(
    job: Job, timeline: dict, media_doc: dict, places: dict, changed: set[str]
) -> tuple[bool, list[str], list[str]]:
    """Left out map items made from a changed pin, and scrub their projects."""
    notes: list[str] = []
    removed: list[str] = []
    if not timeline or not changed:
        return False, notes, removed
    media = media_index(media_doc)
    main = main_track(timeline)
    old = copy.deepcopy(timeline)
    changed_any = False
    for track in timeline.get("tracks", []):
        for item in list(track.get("items", [])):
            entry = media.get(item.get("media") or "")
            record = (entry or {}).get("map")
            if not isinstance(record, dict):
                continue
            if not changed.intersection(_places_shown(record)):
                continue
            if item.get("locked"):
                raise RoughCutError(f"{item['id']} is locked and uses pin {sorted(changed)[0]}; unlock it first")
            if track is main:
                index = track["items"].index(item)
                after = track["items"][index - 1]["id"] if index else None
                leave_out(timeline, item, "The map clip was made before its pin changed", after=after)
            else:
                leave_out(timeline, item, "The map clip was made before its pin changed")
            track["items"].remove(item)
            removed.append(item["id"])
            changed_any = True
    if changed_any:
        relay(timeline, old, media_doc)
        notes.append("map clip(s) moved to Left out: " + ", ".join(removed))
    return changed_any, notes, removed


# ── pins command ─────────────────────────────────────────────────────────────

def _report(job: Job, media_doc: dict, places: dict, action: str, **extra: Any) -> dict:
    pins = places.get("places", [])
    timeline = None
    if job.timeline_file.is_file():
        try:
            timeline = load_timeline(job.timeline_file, media=media_doc, places=places)
        except Exception:  # noqa: BLE001 - a report must not fail on a stale timeline
            timeline = None
    result: dict[str, Any] = {
        "command": "pins", "action": action, "ok": True, "enabled": bool(places.get("enabled")),
        "count": len(pins),
        "stops": [public_pin_view(pin, pins) for pin in pins],
        "ask": _day_questions(media_doc, pins),
        "warnings": _hidden_name_warnings(timeline, places),
    }
    if timeline is not None:
        result["revision"] = timeline.get("revision", 0)
    result.update(extra)
    return result


def run_pins_command(args: Any) -> dict:
    job = job_from_args(args)
    if not job.media_file.is_file():
        raise RoughCutError("media.json is missing; run 'roughcut ingest FOLDER --job JOB' first")
    media_doc = load_media(job.media_file)
    action = args.action
    places = _places_for(job, media_doc)
    if action == "list":
        return _report(job, media_doc, places, "list", map_ideas=_map_ideas(job, media_doc, places))

    timeline = None
    if job.timeline_file.is_file():
        from .storyboard import require_applied

        require_applied(job)
        timeline = load_timeline(job.timeline_file, media=media_doc, places=places)

    pins = places.get("places", [])
    by_id = {p["id"]: p for p in pins}
    notes: list[str] = []
    warnings: list[str] = []

    if action == "on":
        changed = False
        if not places.get("enabled"):
            places["enabled"] = True
            changed = True
        _write_places(job, places)
        if timeline is not None:
            timeline_changed = False
            if (timeline.get("features") or {}).get("map_pins") is not True:
                timeline.setdefault("features", {})["map_pins"] = True
                timeline_changed = True
            if _assign_scene_places(timeline, places):
                timeline_changed = True
                notes.append("scenes without a place took the pin of their media")
            if timeline_changed:
                from .storyboard import commit

                commit(job, timeline, media_doc, places)
        return _report(job, media_doc, places, "on", notes=notes, warnings=warnings)

    if action == "off":
        changed = bool(places.get("enabled"))
        places["enabled"] = False
        _write_places(job, places)
        removed: list[str] = []
        if timeline is not None:
            timeline_changed = False
            if (timeline.get("features") or {}).get("map_pins") is not False:
                timeline.setdefault("features", {})["map_pins"] = False
                timeline_changed = True
            main = main_track(timeline)
            old = copy.deepcopy(timeline)
            for track in timeline.get("tracks", []):
                for item in list(track.get("items", [])):
                    if item["type"] != "map":
                        continue
                    if item.get("locked"):
                        raise RoughCutError(f"{item['id']} is locked; unlock it in the storyboard before turning map pins off")
                    if track is main:
                        index = track["items"].index(item)
                        after = track["items"][index - 1]["id"] if index else None
                        leave_out(timeline, item, "Map pins turned off", after=after)
                    else:
                        leave_out(timeline, item, "Map pins turned off")
                    track["items"].remove(item)
                    removed.append(item["id"])
            if removed:
                relay(timeline, old, media_doc)
                timeline_changed = True
                notes.append("map clips moved to Left out: " + ", ".join(removed))
            if timeline_changed:
                from .storyboard import commit

                commit(job, timeline, media_doc, places)
        if changed:
            notes.append("map pins are off; the readings stay in places.json and media.json")
        return _report(job, media_doc, places, "off", removed=removed, notes=notes, warnings=warnings)

    if action not in ("add", "set", "hide"):
        raise RoughCutError(f"unknown pins action {action!r}")
    if action == "add":
        return _add_pin(job, args, media_doc, places, timeline)

    place_id = getattr(args, "place_id", None)
    if not place_id:
        raise RoughCutError(f"pins {action} needs a place id, for example 'pins {action} p03'")
    pin = by_id.get(place_id)
    if pin is None:
        known = ", ".join(sorted(by_id)) or "none"
        raise RoughCutError(f"there is no pin {place_id!r}; pins are {known}")
    changes: list[str] = []
    privacy_changed = False

    visibility = getattr(args, "visibility", None)
    if action == "hide":
        visibility = "hidden"
    if visibility is not None:
        if visibility != pin.get("visibility"):
            changes.append(f"pin {pin['id']} is now {visibility}")
            privacy_changed = True
        elif not pin.get("visibility_by_user"):
            # The same value, but now the user's answer and no longer the default.
            changes.append(f"pin {pin['id']} stays {visibility}, as the user chose")
        pin["visibility"] = visibility
        pin["visibility_by_user"] = True

    name = getattr(args, "name", None)
    if name is not None:
        cleaned = " ".join(str(name).split())
        if not cleaned:
            raise RoughCutError("--name cannot be empty")
        if cleaned != pin["name"]:
            if effective_visibility(pin, pins) == "hidden":
                changes.append(f"pin {pin['id']} was renamed; a hidden stop keeps its name out of the storyboard")
            else:
                changes.append(f"pin {pin['id']} is now named '{cleaned}'")
            if pin.get("logo"):
                notes.append(f"pin {pin['id']} keeps its logo; if this is another venue, run 'logo remove {pin['id']}'")
        pin["name"] = cleaned
        pin["named_by"] = "user"
        pin["edited_by_user"] = True
        pin["auto"] = False

    lat, lng = getattr(args, "lat", None), getattr(args, "lng", None)
    if (lat is None) != (lng is None):
        raise RoughCutError("give both --lat and --lng to move a pin")
    if lat is not None and lng is not None:
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise RoughCutError(f"{lat}, {lng} is not a latitude and longitude")
        if lat != pin["lat"] or lng != pin["lng"]:
            for key in ("accuracy_m", "altitude_m", "heading_deg", "fix_utc", "estimated", "source_media"):
                pin.pop(key, None)
            pin.update(lat=lat, lng=lng, source="user", confidence="high", edited_by_user=True, auto=False)
            changes.append(
                f"pin {pin['id']} moved" + (f" to {lat!r}, {lng!r}" if pin.get("visibility", "exact") == "exact"
                                            and effective_visibility(pin, pins) == "exact" else "")
            )
            privacy_changed = True

    airport_text = getattr(args, "airport", None)
    if airport_text is not None:
        ap_lat, ap_lng = _parse_pair(airport_text, "--airport")
        if not isinstance(pin.get("airport"), dict) or pin["airport"].get("lat") != ap_lat or pin["airport"].get("lng") != ap_lng:
            pin["airport"] = {"lat": ap_lat, "lng": ap_lng}
            if effective_visibility(pin, pins) == "hidden":
                changes.append(f"pin {pin['id']} airport set; a hidden stop keeps it out of trip.json")
            else:
                changes.append(f"pin {pin['id']} airport set to {ap_lat!r}, {ap_lng!r}")
            privacy_changed = True

    for key, value in _map_words(args).items():
        if pin.get(key) != value:
            pin[key] = value
            shown = "" if effective_visibility(pin, pins) == "hidden" else f" is {value!r}"
            changes.append(f"pin {pin['id']} {key.replace('_', ' ')}{shown}")
    if timeline is not None and getattr(args, "scenes", None):
        changes += _give_scenes(timeline, pin["id"], args.scenes)

    if not changes:
        return _report(job, media_doc, places, action, changes=["none"], notes=notes, warnings=warnings)

    _write_places(job, places)
    if privacy_changed:
        changed_set = {pin["id"]}
        scrubbed = _scrub_projects(job, changed_set)
        if scrubbed:
            notes.append("removed old map project files that held the earlier position: " + ", ".join(scrubbed))
        if timeline is not None:
            _, moved_notes, _ = _move_stale_maps_to_left_out(job, timeline, media_doc, places, changed_set)
            notes += moved_notes
    if timeline is not None:
        from .storyboard import commit

        # The storyboard carries the pin's visibility and name, so it follows every change.
        commit(job, timeline, media_doc, places)
    return _report(job, media_doc, places, action, changes=changes, notes=notes, warnings=warnings)


def _map_words(args: Any) -> dict[str, str]:
    """The drawing and the second name a map can put on a stop."""
    words: dict[str, str] = {}
    landmark = getattr(args, "landmark", None)
    if landmark is not None:
        if landmark not in LANDMARKS:
            raise RoughCutError(f"unknown landmark {landmark!r}; choose one of {', '.join(LANDMARKS)}")
        words["landmark"] = landmark
    local = getattr(args, "local_name", None)
    if local is not None:
        cleaned = " ".join(str(local).split())
        if not cleaned:
            raise RoughCutError("--local-name cannot be empty")
        words["local_name"] = cleaned
    return words


def _give_scenes(timeline: dict, place_id: str, wanted: list[str]) -> list[str]:
    """Say that these scenes were filmed at this pin."""
    scenes = {scene["id"]: scene for scene in timeline.get("scenes", [])}
    unknown = [name for name in wanted if name not in scenes]
    if unknown:
        raise RoughCutError(f"there is no scene {', '.join(unknown)}; scenes are {', '.join(scenes) or 'none'}")
    changes = []
    for name in wanted:
        scene = scenes[name]
        if scene.get("place") != place_id or "place_name" in scene:
            scene["place"] = place_id
            scene.pop("place_name", None)
            changes.append(f"scene {name} is at pin {place_id}")
    return changes


def _add_pin(job: Job, args: Any, media_doc: dict, places: dict, timeline: Optional[dict]) -> dict:
    """A stop for footage that recorded no position.  Adding one does not turn pins on."""
    if getattr(args, "place_id", None):
        raise RoughCutError("pins add makes its own id; give --name, --lat and --lng")
    name = " ".join(str(getattr(args, "name", None) or "").split())
    lat, lng = getattr(args, "lat", None), getattr(args, "lng", None)
    if not name or lat is None or lng is None:
        raise RoughCutError("pins add needs --name, --lat and --lng")
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise RoughCutError(f"{lat}, {lng} is not a latitude and longitude")
    if getattr(args, "scenes", None) and timeline is None:
        raise RoughCutError("--scenes needs a timeline; run 'storyboard build' first")
    pins = places.setdefault("places", [])
    twin = next((p for p in pins if p["name"] == name and haversine_km(p["lat"], p["lng"], lat, lng) <= 0.25), None)
    if twin is not None:
        raise RoughCutError(f"pin {twin['id']} is already there; change it with 'pins set {twin['id']}'")
    pin: dict[str, Any] = {
        "id": new_id("p", {p["id"] for p in pins}), "name": name, "lat": lat, "lng": lng,
        "visibility": getattr(args, "visibility", None) or "exact",
        "visibility_by_user": getattr(args, "visibility", None) is not None,
        # A place looked up by name is not a reading, so it never counts as a high-confidence fix.
        "confidence": "medium", "source": "user", "media": [], "named_by": "user",
        "auto": False, "edited_by_user": True, **_map_words(args),
    }
    airport = getattr(args, "airport", None)
    if airport is not None:
        ap_lat, ap_lng = _parse_pair(airport, "--airport")
        pin["airport"] = {"lat": ap_lat, "lng": ap_lng}
    pins.append(pin)
    changes = [f"pin {pin['id']} added"]
    if timeline is not None and getattr(args, "scenes", None):
        changes += _give_scenes(timeline, pin["id"], args.scenes)
    _write_places(job, places)
    if timeline is not None:
        from .storyboard import commit

        commit(job, timeline, media_doc, places)
    notes = [] if places.get("enabled") else ["map pins are off, so this pin is not shown; ask the user, then run 'pins on'"]
    return _report(job, media_doc, places, "add", added=pin["id"], changes=changes, notes=notes)


def _parse_pair(text: str, what: str) -> tuple[float, float]:
    parts = [p.strip() for p in str(text).replace(";", ",").split(",")]
    if len(parts) != 2:
        raise RoughCutError(f"{what} needs LAT,LNG such as 45.4705,-73.7408")
    try:
        lat, lng = float(parts[0]), float(parts[1])
    except ValueError as exc:
        raise RoughCutError(f"{what} needs numbers: LAT,LNG") from exc
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise RoughCutError(f"{what}: {lat}, {lng} is not a latitude and longitude")
    return lat, lng


# ── map command ──────────────────────────────────────────────────────────────

def _is_pin_map(item: dict, media: dict[str, dict]) -> bool:
    entry = media.get(item.get("media") or "") or {}
    return (entry.get("map") or {}).get("mode") == PINS_MODE


def _breaks(timeline: dict, places: dict, media_doc: Optional[dict] = None) -> list[dict]:
    pins = places.get("places", [])
    by_id = {p["id"]: p for p in pins}
    scenes = timeline.get("scenes", [])
    media = media_index(media_doc) if media_doc else {}
    map_by_scene = {
        item.get("scene"): item["id"]
        for track in timeline.get("tracks", [])
        for item in track.get("items", [])
        if item["type"] == "map" and item.get("scene") and not _is_pin_map(item, media)
    }
    breaks: list[dict] = []
    for index in range(len(scenes) - 1):
        first, second = scenes[index], scenes[index + 1]
        # Many cameras record no position. A leg starts at the last scene whose place is known.
        known = next((n for n in range(index, -1, -1) if scenes[n].get("place")), index)
        between = [s["id"] for s in scenes[known + 1:index + 1]] if second.get("place") else []
        from_id = scenes[known].get("place") if second.get("place") else first.get("place")
        to_id = second.get("place")
        record: dict[str, Any] = {
            "from_scene": first["id"], "to_scene": second["id"],
            "from_place": from_id, "to_place": to_id,
            "map_item": next((map_by_scene[s["id"]] for s in reversed(scenes[known + 1:index + 2])
                              if s["id"] in map_by_scene), None) if second.get("place") else map_by_scene.get(second["id"]),
            "suggested": False,
        }
        if between:
            record["may_go_before"] = [*between, second["id"]]
            record["note"] = f"{', '.join(between)} in between: place unknown. Ask whether the trip went straight there"
        if not from_id or not to_id:
            record["reason"] = f"scene {first['id'] if not from_id else second['id']} has no place"
            breaks.append(record)
            continue
        from_pin, to_pin = by_id.get(from_id), by_id.get(to_id)
        if from_pin is None or to_pin is None:
            record["reason"] = "a pin is missing from places.json"
            breaks.append(record)
            continue
        if from_id == to_id:
            record["reason"] = "same place"
            breaks.append(record)
            continue
        from_vis, to_vis = effective_visibility(from_pin, pins), effective_visibility(to_pin, pins)
        if "hidden" in (from_vis, to_vis):
            record["reason"] = "a stop is hidden"
            breaks.append(record)
            continue
        from_pos, to_pos = public_position(from_pin, pins), public_position(to_pin, pins)
        distance = haversine_km(from_pos[0], from_pos[1], to_pos[0], to_pos[1])
        record.update({
            "from_name": from_pin["name"], "to_name": to_pin["name"],
            "from_position": [from_pos[0], from_pos[1]], "to_position": [to_pos[0], to_pos[1]],
            "distance_km": round(distance, 1),
        })
        if distance < MIN_CHANGE_KM:
            record["reason"] = f"places are {distance:.2f} km apart, which is not a real change"
        else:
            record["suggested"] = True
        breaks.append(record)
    return breaks


def _visit_order(timeline: Optional[dict], places: dict) -> list[dict]:
    """The pins in the order the film shows them, or in the order they were found when no scene has one."""
    by_id = {p["id"]: p for p in places.get("places", [])}
    seen = dict.fromkeys(s["place"] for s in (timeline or {}).get("scenes", []) if s.get("place") in by_id)
    return [by_id[place_id] for place_id in seen] if seen else list(by_id.values())


def _pin_questions(shown: list[dict], pins: list[dict]) -> list[dict]:
    """What the user still has to say before these places may appear on a map."""
    questions: list[dict] = []
    for pin in shown:
        if effective_visibility(pin, pins) == "hidden":
            continue
        if pin["name"] == UNNAMED:
            lat, lng = public_position(pin, pins)
            questions.append({
                "place": pin["id"], "ask": "name",
                "question": f"What is the place at {lat:.2f}, {lng:.2f} called? The map shows its name.",
                "then": f"pins set {pin['id']} --name NAME",
            })
        if not pin.get("visibility_by_user"):
            label = f"{pin['id']} (no name yet)" if pin["name"] == UNNAMED else pin["name"]
            questions.append({
                "place": pin["id"], "ask": "visibility",
                "question": f"May the map show {label} at its exact position, only as a rough area, or not at all?",
                "then": f"pins set {pin['id']} --visibility exact|area|hidden",
            })
    return questions


def _pin_clip_idea(timeline: Optional[dict], places: dict) -> dict:
    """Whether a map of pins is worth offering, and what must be asked first."""
    pins = places.get("places", [])
    visible = [p for p in _visit_order(timeline, places) if effective_visibility(p, pins) != "hidden"]
    if not visible:
        return {"suggested": False, "reason": "every place is hidden" if pins else "no place is known"}
    shown = visible[:MAX_PINS]
    idea: dict[str, Any] = {
        "suggested": True, "places": [p["id"] for p in shown], "names": [p["name"] for p in shown],
        "ask": _pin_questions(shown, pins),
        "plan": "map plan --places " + " ".join(p["id"] for p in shown),
    }
    no_logo = [p["id"] for p in shown if logos.wants_logo(p, pins)]
    if no_logo:
        idea["logos"] = {"places": no_logo, "then": "logo find ID",
                         "question": "Should these places show their official logo instead of a plain pin? The user can give a file "
                                     "(PNG with a transparent background, or SVG), or Wikimedia is searched by the venue's name."}
    if len(visible) > len(shown):
        idea["note"] = f"{len(visible) - len(shown)} more place(s) do not fit on one map; choose the ones that matter"
    return idea


def _map_ideas(job: Job, media_doc: dict, places: dict) -> dict:
    """What maps the known positions allow. It is a report for the interview: nothing is shown, sent or written."""
    timeline = None
    if job.timeline_file.is_file():
        try:
            timeline = load_timeline(job.timeline_file, media=media_doc, places=places)
        except Exception:  # noqa: BLE001 - a report must not fail on a stale timeline
            timeline = None
    pins = places.get("places", [])
    order = _visit_order(timeline, places)
    legs = []
    for first, second in zip(order, order[1:]):
        # A hidden stop breaks the chain. A leg over it would hint that something was left out there.
        if "hidden" in (effective_visibility(first, pins), effective_visibility(second, pins)):
            continue
        distance = haversine_km(*public_position(first, pins), *public_position(second, pins))
        if distance >= MIN_CHANGE_KM:
            legs.append({"from": first["id"], "to": second["id"], "from_name": first["name"], "to_name": second["name"],
                         "distance_km": round(distance, 1)})
    return {"pin_clip": _pin_clip_idea(timeline, places), "routes": legs}


def _airport_of(pin: dict) -> Optional[dict]:
    airport = pin.get("airport")
    if isinstance(airport, dict) and isinstance(airport.get("lat"), (int, float)) and isinstance(airport.get("lng"), (int, float)):
        return {"lat": airport["lat"], "lng": airport["lng"]}
    return None


def _engine_choice(args: Any) -> tuple[str, Optional[str], list[str], list[str]]:
    engine = getattr(args, "engine", None) or "offline"
    style = getattr(args, "style", None)
    warnings: list[str] = []
    if engine not in ENGINES:
        raise RoughCutError(f"unknown map engine {engine!r}; choose offline, maplibre or google")
    if style is not None and style not in STYLES:
        raise RoughCutError(f"unknown map style {style!r}; choose one of {', '.join(STYLES)}")
    if style == "cartoon":
        if engine != "offline":
            raise RoughCutError(f"the cartoon map is drawn on this computer; leave out --engine {engine}")
        return engine, style, warnings, []
    if engine == "offline":
        if style not in (None, "3d-terrain", "classic-terrain", "dark"):
            warnings.append("the offline engine draws its own globe and relief; --style is ignored")
        style = None
    else:
        style = style or ("3d-terrain" if engine == "maplibre" else None)
    return engine, style, warnings, []


def _online_error() -> RoughCutError:
    return RoughCutError(
        "Online map services send stop names and positions to Google, MapLibre tiles or a routing service. "
        "Tell the user before any stop is sent, offer the offline map, and pass --online-approved only after they agree."
    )


def _leg_timing(args: Any, style: Optional[str]) -> dict[str, float]:
    """Seconds before, during and after the travel, so that the clip has the wanted length."""
    seconds = getattr(args, "seconds", None)
    if seconds is None:
        if style != "cartoon":
            return {}
        seconds = CARTOON_SECONDS
    if not MIN_MAP_SECONDS <= seconds <= 60:
        raise RoughCutError(f"--seconds is between {MIN_MAP_SECONDS:g} and 60; a shorter map cannot be read")
    intro, outro = min(0.9, seconds * 0.16), min(1.2, seconds * 0.22)
    return {"intro": round(intro, 2), "outro": round(outro, 2), "leg": round(seconds - round(intro, 2) - round(outro, 2), 2)}


def _map_resolution(timeline: dict, style: Optional[str], engine: str = "offline", asked: Optional[str] = None) -> str:
    """4K for a larger film. The plain relief gains nothing from it, and paid Google frames wait for the user's yes."""
    if asked:
        return asked
    return "4k" if style and engine != "google" and max(timeline.get("size") or [0]) > 1920 else "1080p"


def _render_commands(
    skill_dir: Path, project: Path, engine: str, style: Optional[str], resolution: str = "1080p"
) -> list[list[str]]:
    scripts = skill_dir / "scripts"
    route_args = ["node", str(scripts / "route.mjs"), "--trip", str(project / "trip.json"), "--out", str(project)]
    engine_args = ["--engine", engine]
    if engine == "offline":
        route_args.append("--offline")
    else:
        # The routing step looks up roads too, so it must respect the service the user chose.
        route_args += engine_args
    if style:
        route_args += ["--style", style]
        engine_args += ["--style", style]
    render_args = [
        "node", str(scripts / "render.mjs"), "--dir", str(project), *engine_args,
        "--res", resolution, "--codec", "h264", "--profile", "high", "--no-audio", "--out", str(project / "map.mp4"),
    ]
    qa_args = [
        "node", str(scripts / "qa.mjs"), "--dir", str(project), "--video", str(project / "map.mp4"),
        *engine_args, "--res", resolution, "--codec", "h264", "--no-audio", "--out", str(project / "qa"),
    ]
    return [route_args, render_args, qa_args]


def _command_text(argv: list[str]) -> str:
    import shlex

    return " ".join(shlex.quote(part) for part in argv)


def _places_credit(job: Job, places: Optional[dict]) -> list[tuple[str, str, str]]:
    if not places:
        return []
    attribution = places.get("attribution") or {}
    named = any(pin.get("named_from") for pin in places.get("places", []))
    if attribution.get("gazetteer") or named:
        return [CREDIT_GEONAMES]
    return []


def _credit_rows_for(
    engine: str,
    style: Optional[str],
    modes: list[str],
    has_audio: bool,
    routing_sources: list[str],
    places: Optional[dict] = None,
    job: Optional[Job] = None,
) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    if engine == "offline":
        rows.append(CREDIT_CARTOON if style == "cartoon" else CREDIT_OFFLINE)
    elif engine == "google":
        rows.append(CREDIT_GOOGLE)
    elif engine == "maplibre":
        rows.append(CREDIT_MAPLIBRE)
        if style and style != "satellite":
            rows.append(CREDIT_TERRAIN)
        if style == "satellite":
            rows.append(CREDIT_SATELLITE)
            rows.append(CREDIT_SATELLITE_WARNING)
        if any(source in ("osrm-drive", "brouter-rail", "nominatim", "nominatim-airport") for source in routing_sources):
            rows.append(CREDIT_ROUTING)
    if has_audio:
        for mode in modes:
            credit = CREDIT_SOUNDS.get(mode)
            if credit:
                rows.append(credit)
    if job is not None:
        rows += _places_credit(job, places)
    unique: list[tuple[str, str, str]] = []
    for row in rows:
        if row not in unique:
            unique.append(row)
    return unique


def credit_rows(job: Job) -> list[tuple[str, str, str]]:
    """Credit rows ``(kind, text, source)`` for the maps and sounds in the cut."""
    media_doc = read_json(job.media_file) if job.media_file.is_file() else {"files": []}
    places = validate_places(read_json(job.places_file)) if job.places_file.is_file() else None
    media = media_index(media_doc)
    entries: list[dict] = []
    if job.timeline_file.is_file():
        try:
            timeline = read_json(job.timeline_file)
        except (OSError, ValueError):
            timeline = {}
        for track in timeline.get("tracks", []):
            for item in track.get("items", []):
                entry = media.get(item.get("media") or "")
                if entry and isinstance(entry.get("map"), dict) and entry not in entries:
                    entries.append(entry)
    else:
        entries = [e for e in media_doc.get("files", []) if isinstance(e.get("map"), dict)]
    rows: list[tuple[str, str, str]] = []
    for entry in entries:
        record = entry["map"]
        routing: list[str] = []
        project = _project_of_entry(job, entry)
        route_file = project / "route.json" if project else None
        if route_file and route_file.is_file():
            try:
                route = read_json(route_file)
                routing = [leg.get("routingSource") for leg in route.get("legs", []) if leg.get("routingSource")]
            except (OSError, ValueError):
                routing = []
        rows += _credit_rows_for(
            record.get("engine", "offline"), record.get("style"), [record.get("mode")],
            bool(entry.get("has_audio")), routing, places=places, job=job,
        )
        rows += [(logo["kind"], logo["text"], logo.get("source", "")) for logo in (record.get("logos") or {}).values() if logo.get("text")]
    rows += _places_credit(job, places)
    unique: list[tuple[str, str, str]] = []
    for row in rows:
        if row not in unique:
            unique.append(row)
    return unique


def _project_of_entry(job: Job, entry: dict) -> Optional[Path]:
    path = str(entry.get("path") or "")
    if not path.startswith("@job/"):
        return None
    return (job.directory / path[len("@job/"):]).parent


def _check_trip_privacy(trip: dict, pins: list[dict]) -> None:
    waypoints = [w for leg in trip.get("legs", []) for w in leg.get("waypoints") or [] if isinstance(w, dict)]
    for stop in [*trip.get("stops", []), *waypoints]:
        lat, lng = stop.get("lat"), stop.get("lng")
        if not isinstance(lat, (int, float)) or not isinstance(lng, (int, float)):
            continue
        for pin in pins:
            visibility = effective_visibility(pin, pins)
            if visibility == "hidden" and abs(pin["lat"] - lat) < 1e-6 and abs(pin["lng"] - lng) < 1e-6:
                raise RoughCutError("trip.json holds the exact position of a hidden stop; run 'map plan' again")
            if visibility == "area" and pin["lat"] == lat and pin["lng"] == lng:
                public = public_position(pin, pins)
                if public != (lat, lng):
                    raise RoughCutError("trip.json holds the exact position of an area stop; run 'map plan' again")
            airport = _airport_of(pin)
            if visibility == "hidden" and airport and abs(airport["lat"] - lat) < 1e-6 and abs(airport["lng"] - lng) < 1e-6:
                raise RoughCutError("trip.json holds the airport of a hidden stop; run 'map plan' again")


def run_map_command(args: Any) -> dict:
    job = job_from_args(args)
    action = args.action
    if action == "credits":
        rows = credit_rows(job)
        return {
            "command": "map", "action": "credits", "ok": True,
            "credits": [{"kind": kind, "text": text, "source": source} for kind, text, source in rows],
        }
    if not job.media_file.is_file():
        raise RoughCutError("media.json is missing; run 'roughcut ingest FOLDER --job JOB' first")
    media_doc = load_media(job.media_file)
    places = _places_for(job, media_doc)
    if not places.get("enabled"):
        raise RoughCutError("Map pins are off. Ask the user first, then run 'pins on'.")
    if not job.timeline_file.is_file():
        raise RoughCutError("timeline.json is missing; run 'storyboard build' first")
    timeline = load_timeline(job.timeline_file, media=media_doc, places=places)
    pins = places.get("places", [])
    by_id = {p["id"]: p for p in pins}

    if action == "plan":
        breaks = _breaks(timeline, places, media_doc)
        from_id, to_id = getattr(args, "from_place", None), getattr(args, "to_place", None)
        if getattr(args, "places", None):
            return _plan_pins(job, args, timeline, places)
        if not from_id and not to_id:
            listing = {"command": "map", "action": "plan", "ok": True, "breaks": breaks,
                       "pin_clip": _pin_clip_idea(timeline, places),
                       "next": "Choose a break and a travel mode (car, train or plane), then pass --from-place and --to-place. "
                               "For a map of pins without a route, pass --places."}
            if not getattr(args, "style", None) and not getattr(args, "engine", None):
                listing["question"] = MAP_LOOK_QUESTION
            return listing
        if not from_id or not to_id:
            raise RoughCutError("give both --from-place and --to-place")
        match = next((b for b in breaks if b.get("from_place") == from_id and b.get("to_place") == to_id), None)
        if match is None:
            offered = [f"{b.get('from_place')} -> {b.get('to_place')} ({b.get('from_scene')} to {b.get('to_scene')})" for b in breaks if b.get("from_place") and b.get("to_place")]
            raise RoughCutError(
                f"there is no scene break from {from_id} to {to_id}; breaks are: " + (", ".join(offered) or "none")
            )
        if not match["suggested"]:
            return {"command": "map", "action": "plan", "ok": True, "suggested": False, "break": match,
                    "message": f"No map clip is suggested here: {match['reason']}."}
        mode = getattr(args, "mode", None)
        if not mode:
            return {"command": "map", "action": "plan", "ok": True, "break": match, "suggested": True,
                    "next": "Choose the travel mode: car, train or plane."}
        if mode in OTHER_MODES or mode not in MAP_MODES:
            return {
                "command": "map", "action": "plan", "ok": True, "suggested": False, "excluded": True, "break": match,
                "mode": mode, "pins_instead": f"map plan --places {from_id} {to_id}",
                "message": (
                    f"A {mode} leg is left out: the map renderer animates only car, train and plane. "
                    + ("Show both places as pins instead (pins_instead); a car would be wrong." if mode == "walk" else
                       "Offer both places as pins (pins_instead), or ask whether to draw it as a car, train or plane.")
                ),
            }
        before_scene = _scene_for_map(args, match)
        from_pin, to_pin = by_id[from_id], by_id[to_id]
        nameless = [q for q in _pin_questions([from_pin, to_pin], pins) if q["ask"] == "name"]
        if nameless:
            return {"command": "map", "action": "plan", "ok": True, "suggested": True, "planned": False, "break": match,
                    "ask": nameless, "next": "The map writes each place's name. Ask, run the 'then' command, and plan again."}
        stops = []
        for pin in (from_pin, to_pin):
            stop = _stop_of(pin, pins)
            if mode == "plane":
                airport = _airport_of(pin)
                if airport is None:
                    raise RoughCutError(
                        f"pin {pin['id']} has no airport. Run 'pins set {pin['id']} --airport LAT,LNG' so the "
                        "flight starts at the airport and the scene pin stays where it is."
                    )
                stop["airport"] = airport
            stops.append(stop)
        engine, style, warnings = _approved_engine(args)
        width, height = timeline.get("size", [1920, 1080])
        trip = {
            "title": f"{from_pin['name']} to {to_pin['name']}",
            "aspect": "16:9" if width >= height else "9:16",
            "language": "en",
            "stops": stops,
            "legs": [{"from": from_id, "to": to_id, "mode": mode}],
        }
        if any(stop.get("localName") for stop in stops):
            trip["bilingual"] = True
        timing = _leg_timing(args, style)
        if timing:
            trip.update(introDurationSec=timing["intro"], outroDurationSec=timing["outro"])
            trip["legs"][0]["durationSec"] = timing["leg"]
        project = job.maps_dir / f"{from_id}-{to_id}-{mode}"
        project.mkdir(parents=True, exist_ok=True)
        trip_file = project / "trip.json"
        # Changes made by hand stay: towns the real line passes through, the panel, and drawn rivers.
        earlier = read_json(trip_file) if trip_file.is_file() else {}
        waypoints = ((earlier.get("legs") or [{}])[0] or {}).get("waypoints")
        if isinstance(waypoints, list) and waypoints:
            trip["legs"][0]["waypoints"] = waypoints
            _check_trip_privacy(trip, pins)
        plan = {
            "schema": 1, "from": from_id, "to": to_id, "places": [from_id, to_id], "mode": mode,
            "from_scene": match["from_scene"], "to_scene": before_scene,
        }
        result = _write_plan(job, args, timeline, places, project, trip, earlier, plan, engine, style, warnings)
        return {**result, "from_place": from_id, "to_place": to_id}

    if action == "place":
        return _place_map(job, args, timeline, media_doc, places)

    raise RoughCutError(f"unknown map action {action!r}")


def _stop_of(pin: dict, pins: list[dict]) -> dict[str, Any]:
    """A stop of trip.json, at the position that may be shown."""
    lat, lng = public_position(pin, pins)
    stop: dict[str, Any] = {"id": pin["id"], "name": pin["name"], "lat": lat, "lng": lng}
    if pin.get("landmark"):
        stop["landmark"] = pin["landmark"]
    if pin.get("local_name"):
        stop["localName"] = pin["local_name"]
    return stop


def _approved_engine(args: Any) -> tuple[str, Optional[str], list[str]]:
    engine, style, warnings, _ = _engine_choice(args)
    if engine != "offline" and not getattr(args, "online_approved", False):
        raise _online_error()
    if style == "satellite":
        warnings.append(CREDIT_SATELLITE_WARNING[1])
    if engine == "google":
        warnings.append(GOOGLE_WARNING)
    return engine, style, warnings


def _write_plan(
    job: Job, args: Any, timeline: dict, places: dict, project: Path, trip: dict, earlier: dict, plan: dict,
    engine: str, style: Optional[str], warnings: list[str],
) -> dict:
    """Write trip.json and plan.json, and return the commands that draw the clip."""
    # The film has its own titles, so the route panel stays off unless trip.json asks for it.
    trip["hud"] = earlier.get("hud") is True
    if style == "cartoon":
        trip["mapStyle"] = "cartoon"
        if isinstance(earlier.get("cartoon"), dict):
            trip["cartoon"] = earlier["cartoon"]
    pins = places.get("places", [])
    warnings += logos.put_on_map(job, project, trip["stops"], pins, style)
    spots = [(stop["lat"], stop["lng"]) for stop in trip["stops"]]
    if engine == "offline" and style is None and max(haversine_km(*a, *b) for a in spots for b in spots) < COARSE_KM:
        warnings.append(COARSE_WARNING)
    trip_file = project / "trip.json"
    write_json(trip_file, trip)
    plan = {**plan, "engine": engine, "created": utc_now()}
    if style:
        plan["style"] = style
    write_json(project / "plan.json", plan)
    asked = getattr(args, "resolution", None)
    if engine == "google" and not asked and max(timeline.get("size") or [0]) > 1920:
        warnings.append("this map is drawn at 1080p and the film is larger. Google's map data is a paid service, so ask the user "
                        "before drawing it in 4K with --resolution 4k")
    commands = _render_commands(
        sibling_skill_dir("trove-video-mapview"), project, engine, style, _map_resolution(timeline, style, engine, asked),
    )
    rows = _credit_rows_for(engine, style, [plan["mode"]], False, [], places=places, job=job)
    with_logo = {stop["id"] for stop in trip["stops"] if stop.get("logo")}
    rows += [row for row in (logos.credit(pin) for pin in pins if pin["id"] in with_logo) if row]
    return {
        "command": "map", "action": "plan", "ok": True, "suggested": True,
        "mode": plan["mode"], "engine": engine, "style": style, "project": display_path(project, job.directory),
        "trip": display_path(trip_file, job.directory), "stops": trip["stops"],
        "commands": [_command_text(argv) for argv in commands],
        "argv": commands, "warnings": warnings,
        "credits": [{"kind": k, "text": t, "source": s} for k, t, s in rows],
        "next": "Run the commands in order, look at qa/contact-sheet.png, then run 'map place --clip <project>/map.mp4'.",
    }


def _shown_pins(wanted: list[str], places: dict) -> list[dict]:
    """The pins of a map without a route, in the order they arrive. A hidden one is refused."""
    pins = places.get("places", [])
    by_id = {p["id"]: p for p in pins}
    ids = list(dict.fromkeys(wanted))
    unknown = [place_id for place_id in ids if place_id not in by_id]
    if unknown:
        raise RoughCutError(f"there is no pin {', '.join(unknown)}; pins are {', '.join(sorted(by_id)) or 'none'}")
    if len(ids) > MAX_PINS:
        raise RoughCutError(f"one map can show at most {MAX_PINS} pins, not {len(ids)}; choose the places that matter")
    hidden = [place_id for place_id in ids if effective_visibility(by_id[place_id], pins) == "hidden"]
    if hidden:
        raise RoughCutError(f"pin {', '.join(hidden)} is hidden, so it cannot be in a map clip")
    return [by_id[place_id] for place_id in ids]


def _scene_for_pins(args: Any, timeline: dict, ids: list[str]) -> str:
    """The scene a map of pins goes in front of: the first one filmed at one of its places."""
    scenes = timeline.get("scenes", [])
    wanted = getattr(args, "scene", None)
    if wanted is not None:
        if wanted not in {s["id"] for s in scenes}:
            raise RoughCutError(f"there is no scene {wanted}; scenes are {', '.join(s['id'] for s in scenes) or 'none'}")
        return wanted
    first = next((s["id"] for s in scenes if s.get("place") in ids), None)
    if first is None:
        raise RoughCutError("no scene was filmed at these places; say where the map goes with --scene")
    return first


def _plan_pins(job: Job, args: Any, timeline: dict, places: dict) -> dict:
    """A map of pins without a route: one place, a walk, or all the places of the film."""
    if getattr(args, "from_place", None) or getattr(args, "to_place", None) or getattr(args, "mode", None):
        raise RoughCutError("--places draws pins without a route; leave out --from-place, --to-place and --mode")
    pins = places.get("places", [])
    shown = _shown_pins(args.places, places)
    ids = [p["id"] for p in shown]
    questions = _pin_questions(shown, pins)
    if questions:
        return {"command": "map", "action": "plan", "ok": True, "suggested": True, "planned": False, "places": ids,
                "ask": questions, "next": "Nothing was written. Ask the user, run each 'then' command with the answer, and plan again."}
    scene = _scene_for_pins(args, timeline, ids)
    engine, style, warnings = _approved_engine(args)
    width, height = timeline.get("size", [1920, 1080])
    trip: dict[str, Any] = {
        "aspect": "16:9" if width >= height else "9:16", "language": "en",
        "stops": [_stop_of(pin, pins) for pin in shown],
    }
    if any(stop.get("localName") for stop in trip["stops"]):
        trip["bilingual"] = True
    seconds = getattr(args, "seconds", None)
    if seconds is not None:
        if not MIN_MAP_SECONDS <= seconds <= 60:
            raise RoughCutError(f"--seconds is between {MIN_MAP_SECONDS:g} and 60; a shorter map cannot be read")
        trip["durationSec"] = seconds
    project = job.maps_dir / _pins_folder(ids)
    project.mkdir(parents=True, exist_ok=True)
    trip_file = project / "trip.json"
    earlier = read_json(trip_file) if trip_file.is_file() else {}
    if isinstance(earlier.get("pinRangeM"), (int, float)):
        trip["pinRangeM"] = earlier["pinRangeM"]
    plan = {"schema": 1, "places": ids, "mode": PINS_MODE, "to_scene": scene}
    result = _write_plan(job, args, timeline, places, project, trip, earlier, plan, engine, style, warnings)
    return {**result, "places": ids, "before_scene": scene}


def _pins_folder(ids: list[str]) -> str:
    return "pins-" + "-".join(ids)


def _drawn_with(clip: Path, plan: dict) -> tuple[str, Optional[str], list[str]]:
    """The engine and style that really drew a clip. The renderer falls back when a service fails, and says so beside the clip."""
    planned, style = plan.get("engine", "offline"), plan.get("style")
    record_file = clip.with_suffix(".render.json")
    try:
        drawn = read_json(record_file) if record_file.is_file() else {}
    except (OSError, ValueError):
        drawn = {}
    engine = DRAWN_WITH.get(str(drawn.get("engine")))
    if engine is None or engine == planned:
        return planned, style, []
    if engine == "offline":
        style = "cartoon" if drawn.get("engine") == "offline-cartoon" else None
    elif engine == "maplibre":
        style = drawn.get("style") if drawn.get("style") in STYLES else "3d-terrain"
    else:
        style = None
    return engine, style, [
        f"the map was planned with {planned} but drawn with {engine}, because {planned} could not be used. "
        "Look at the clip and tell the user; the credits name what was really used"
    ]


def _scene_for_map(args: Any, match: dict) -> str:
    """The scene the clip goes in front of: the arrival, or a scene on the way such as the train ride."""
    wanted = getattr(args, "scene", None)
    allowed = match.get("may_go_before") or [match["to_scene"]]
    if wanted is None:
        return match["to_scene"]
    if wanted not in allowed:
        raise RoughCutError(f"this map can go before {', '.join(allowed)}, not before {wanted}")
    return wanted


def _place_map(job: Job, args: Any, timeline: dict, media_doc: dict, places: dict) -> dict:
    raw_clip = getattr(args, "clip", None)
    if not raw_clip:
        raise RoughCutError("map place needs --clip with the rendered map video")
    clip = Path(raw_clip).expanduser()
    if not clip.is_absolute():
        clip = (Path.cwd() / clip) if (Path.cwd() / clip).is_file() else (job.directory / clip)
    clip = clip.resolve()
    if not clip.is_file():
        raise RoughCutError(f"map clip not found: {raw_clip}")
    project = clip.parent
    plan_file = project / "plan.json"
    plan = read_json(plan_file) if plan_file.is_file() else {}
    if getattr(args, "places", None) or plan.get("mode") == PINS_MODE:
        return _place_pins(job, args, clip, plan, timeline, media_doc, places)
    from_id = getattr(args, "from_place", None) or plan.get("from")
    to_id = getattr(args, "to_place", None) or plan.get("to")
    mode = getattr(args, "mode", None) or plan.get("mode")
    if not (from_id and to_id and mode):
        raise RoughCutError("map place needs --from-place, --to-place and --mode (or a clip inside a planned map project)")
    if plan and (plan.get("from"), plan.get("to"), plan.get("mode")) != (from_id, to_id, mode):
        raise RoughCutError("the clip's plan.json is for another leg; pass the matching --from-place, --to-place and --mode")
    if mode not in MAP_MODES:
        raise RoughCutError(f"map place only accepts car, train or plane, not {mode!r}")
    pins = places.get("places", [])
    by_id = {p["id"]: p for p in pins}
    from_pin, to_pin = by_id.get(from_id), by_id.get(to_id)
    if from_pin is None or to_pin is None:
        raise RoughCutError(f"pins {from_id} and {to_id} must both exist")
    for pin in (from_pin, to_pin):
        if effective_visibility(pin, pins) == "hidden":
            raise RoughCutError(f"pin {pin['id']} is hidden, so it cannot be in a map clip")
    from_pos, to_pos = public_position(from_pin, pins), public_position(to_pin, pins)
    if not project.is_relative_to(job.maps_dir):
        project = job.maps_dir / f"{from_id}-{to_id}-{mode}"
        project.mkdir(parents=True, exist_ok=True)
    trip_file = project / "trip.json"
    if not trip_file.is_file():
        raise RoughCutError(f"{display_path(trip_file, job.directory)} is missing; run 'map plan' first")
    trip = read_json(trip_file)
    stops = {stop.get("id"): stop for stop in trip.get("stops", [])}
    for pin, position in ((from_pin, from_pos), (to_pin, to_pos)):
        stop = stops.get(pin["id"]) or {}
        if stop.get("lat") != position[0] or stop.get("lng") != position[1] or stop.get("name") != pin["name"]:
            raise RoughCutError(
                f"trip.json does not match pin {pin['id']} now; run 'map plan' and render the clip again"
            )
        airport = _airport_of(pin) if mode == "plane" else None
        if mode == "plane" and stop.get("airport") != airport:
            raise RoughCutError("trip.json does not match the airports now; run 'map plan' again")
    _check_trip_privacy(trip, pins)
    if clip.stat().st_mtime + 1.0 < trip_file.stat().st_mtime:
        raise RoughCutError("the map clip is older than trip.json; render it again before placing it")
    shown_logos = logos.on_map(project, trip["stops"], pins, trip.get("mapStyle"))
    clip, engine, style, warnings = _take_clip(clip, project, plan)
    record = {
        "from": from_id, "to": to_id, "places": [from_id, to_id], "mode": mode, "engine": engine, "style": style,
        "positions": {from_id: [from_pos[0], from_pos[1]], to_id: [to_pos[0], to_pos[1]]},
        "airports": {
            from_id: ([from_pin["airport"]["lat"], from_pin["airport"]["lng"]] if mode == "plane" else None),
            to_id: ([to_pin["airport"]["lat"], to_pin["airport"]["lng"]] if mode == "plane" else None),
        },
        "logos": shown_logos,
    }
    entry, frames = _add_map_media(job, media_doc, project, clip, record, parse_rate(timeline["rate"]))

    from .storyboard import require_applied

    require_applied(job)
    timeline = load_timeline(job.timeline_file, media=media_doc, places=places)
    scenes = timeline.get("scenes", [])
    from_scene, to_scene = plan.get("from_scene"), plan.get("to_scene")
    match = next((b for b in _breaks(timeline, places, media_doc) if (b["from_place"], b["to_place"]) == (from_id, to_id)), None)
    if getattr(args, "scene", None) and match:
        from_scene, to_scene = match["from_scene"], _scene_for_map(args, match)
    if not (from_scene and to_scene and any(s["id"] == from_scene for s in scenes) and any(s["id"] == to_scene for s in scenes)):
        from_scene = to_scene = None
        if match:
            from_scene, to_scene = match["from_scene"], match["to_scene"]
    if not (from_scene and to_scene):
        raise RoughCutError(f"no scene break goes from pin {from_id} to pin {to_id} in the timeline")
    media = media_index(media_doc)
    same_leg = {to_scene, *((match or {}).get("may_go_before") or [])}
    return _insert_map(
        job, timeline, media_doc, places, entry, frames, clip, to_scene, to_id,
        f"Map: {from_pin['name']} to {to_pin['name']}",
        lambda item: item.get("scene") in same_leg and not _is_pin_map(item, media), warnings,
    )


def _place_pins(job: Job, args: Any, clip: Path, plan: dict, timeline: dict, media_doc: dict, places: dict) -> dict:
    """Put a map of pins in front of the scene it was planned for."""
    if getattr(args, "from_place", None) or getattr(args, "to_place", None) or getattr(args, "mode", None):
        raise RoughCutError("this is a map of pins; leave out --from-place, --to-place and --mode")
    planned = _places_shown(plan)
    wanted = list(dict.fromkeys(getattr(args, "places", None) or planned))
    if plan and wanted != planned:
        raise RoughCutError(f"the clip's plan.json is for {' '.join(planned) or 'another map'}; pass the matching --places")
    pins = places.get("places", [])
    shown = _shown_pins(wanted, places)
    project = clip.parent
    if not project.is_relative_to(job.maps_dir):
        project = job.maps_dir / _pins_folder(wanted)
        plan_file = project / "plan.json"
        plan = plan or (read_json(plan_file) if plan_file.is_file() else {})
    trip_file = project / "trip.json"
    if not trip_file.is_file():
        raise RoughCutError(f"{display_path(trip_file, job.directory)} is missing; run 'map plan' first")
    trip = read_json(trip_file)
    if trip.get("legs") or [s.get("id") for s in trip.get("stops", [])] != wanted:
        raise RoughCutError("trip.json is not the map of these pins; run 'map plan' and render the clip again")
    for pin, stop in zip(shown, trip["stops"]):
        now = _stop_of(pin, pins)
        if any(stop.get(key) != now[key] for key in ("name", "lat", "lng")):
            raise RoughCutError(f"trip.json does not match pin {pin['id']} now; run 'map plan' and render the clip again")
    _check_trip_privacy(trip, pins)
    if clip.stat().st_mtime + 1.0 < trip_file.stat().st_mtime:
        raise RoughCutError("the map clip is older than trip.json; render it again before placing it")

    from .storyboard import require_applied

    require_applied(job)
    scene_ids = {s["id"] for s in timeline.get("scenes", [])}
    asked = getattr(args, "scene", None)
    shown_logos = logos.on_map(project, trip["stops"], pins, trip.get("mapStyle"))
    scene = plan.get("to_scene") if asked is None and plan.get("to_scene") in scene_ids else _scene_for_pins(args, timeline, wanted)
    clip, engine, style, warnings = _take_clip(clip, project, plan)
    record = {
        "places": wanted, "mode": PINS_MODE, "engine": engine, "style": style,
        "positions": {pin["id"]: list(public_position(pin, pins)) for pin in shown},
        "logos": shown_logos,
    }
    entry, frames = _add_map_media(job, media_doc, project, clip, record, parse_rate(timeline["rate"]))
    timeline = load_timeline(job.timeline_file, media=media_doc, places=places)
    media = media_index(media_doc)
    here = next((s.get("place") for s in timeline["scenes"] if s["id"] == scene), None)
    names = [pin["name"] for pin in shown]
    said = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    return _insert_map(
        job, timeline, media_doc, places, entry, frames, clip, scene, here if here in wanted else wanted[0],
        f"Map: {said}",
        lambda item: _is_pin_map(item, media) and (item.get("scene") == scene or item.get("media") == entry["id"]), warnings,
    )


def _take_clip(clip: Path, project: Path, plan: dict) -> tuple[Path, str, Optional[str], list[str]]:
    """Copy the clip into its project, and say what drew it."""
    engine, style, warnings = _drawn_with(clip, plan)
    destination = project / "map.mp4"
    if clip != destination:
        shutil.copy2(clip, destination)
        drawn, kept = clip.with_suffix(".render.json"), destination.with_suffix(".render.json")
        if drawn.is_file():
            shutil.copy2(drawn, kept)
        elif kept.is_file():
            kept.unlink()  # it described the clip that was here before
    if style == "satellite":
        warnings.append(CREDIT_SATELLITE_WARNING[1])
    if engine == "google":
        warnings.append(GOOGLE_WARNING)
    return destination, engine, style, warnings


def _add_map_media(job: Job, media_doc: dict, project: Path, clip: Path, record: dict, rate: Any) -> tuple[dict, int]:
    """The clip's entry in media.json, new or updated, and its length in frames."""
    from . import decode

    info = decode.probe(clip)
    frames = round_frames(info["duration"], rate)
    if frames < 1:
        raise RoughCutError("the map clip is shorter than one frame")
    duration = frac_str(info["duration"])
    rel = f"@job/{project.relative_to(job.directory).as_posix()}/map.mp4"
    existing = next((e for e in media_doc.get("files", []) if e.get("path") == rel), None)
    if existing is None:
        entry = {
            "id": new_id("m", {e["id"] for e in media_doc.get("files", [])}), "path": rel, "kind": "video", "origin": "map",
            "duration": duration, "rate": frac_str(info["rate"]), "variable_rate": False,
            "size": list(info["size"]), "rotation": 0, "has_audio": bool(info.get("has_audio")),
            "color": {"tag": "bt709", "profile": "normal", "source": "probe"},
            "map": record,
        }
        media_doc["files"].append(entry)
    else:
        existing.update({
            "duration": duration, "rate": frac_str(info["rate"]), "size": list(info["size"]),
            "has_audio": bool(info.get("has_audio")), "map": record,
        })
        entry = existing
    errors = validate_media_doc(media_doc)
    if errors:
        from .common import SchemaError

        raise SchemaError("media.json", errors)
    write_json(job.media_file, media_doc)
    return entry, frames


def _insert_map(
    job: Job, timeline: dict, media_doc: dict, places: dict, entry: dict, frames: int, clip: Path,
    to_scene: str, place_id: str, why: str, replaces: Any, warnings: list[str],
) -> dict:
    """Put a map item in front of a scene, in place of the earlier map that ``replaces`` picks out."""
    from .storyboard import commit

    main = main_track(timeline)
    old = copy.deepcopy(timeline)
    notes: list[str] = []
    replaced: list[str] = []
    for item in list(main["items"]):
        if item["type"] == "map" and replaces(item):
            if item.get("locked"):
                raise RoughCutError(f"{item['id']} is locked; unlock it before replacing the map clip")
            index = main["items"].index(item)
            after = main["items"][index - 1]["id"] if index else None
            leave_out(timeline, item, "Replaced by a new map clip", after=after)
            main["items"].remove(item)
            replaced.append(item["id"])
    if replaced:
        notes.append("replaced map clip(s): " + ", ".join(replaced))
    target_index = next((i for i, item in enumerate(main["items"]) if item.get("scene") == to_scene), None)
    if target_index is None:
        raise RoughCutError(f"scene {to_scene} has no main shots to put the map clip in front of")
    item_id = new_id("x", all_ids(timeline))
    item = {
        "id": item_id, "type": "map", "media": entry["id"], "in": "0/1", "at": 0, "frames": frames,
        "scene": to_scene, "place": place_id, "why": why, "status": "proposed",
    }
    main["items"].insert(target_index, item)
    relay(timeline, old, media_doc)
    validate_timeline(timeline, media=media_doc, places=places)
    commit(job, timeline, media_doc, places)
    record = entry["map"]
    rows = _credit_rows_for(record["engine"], record["style"], [record["mode"]], bool(entry.get("has_audio")), [], places=places, job=job)
    return {
        "command": "map", "action": "place", "ok": True, "revision": timeline.get("revision", 0),
        "item": item_id, "media": entry["id"], "frames": frames, "engine": record["engine"],
        "seconds": round(float(frames_to_seconds(frames, parse_rate(timeline["rate"]))), 3),
        "clip": display_path(clip, job.directory), "project": display_path(clip.parent, job.directory),
        "replaced": replaced, "notes": notes, "warnings": warnings,
        "credits": [{"kind": k, "text": t, "source": s} for k, t, s in rows],
        "next": "Approve or trim the map row in storyboard.md, then run preview.",
    }
