"""Name places offline from GeoNames data and build places.json.

GeoNames city data is CC BY 4.0.  One copy is downloaded to a cache folder and
its hash and download date are recorded beside it.  Names are written as
"near X" because a city centre is only a nearby reference, not the exact spot.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from .common import RoughCutError, utc_now, write_json
from .timeline import new_id, validate_places_doc

GEONAMES_URL = "https://download.geonames.org/export/dump/cities500.zip"
GEONAMES_LICENSE = "CC BY 4.0 (GeoNames cities500)"
DEFAULT_CACHE = Path.home() / ".cache" / "trove-auto-cut" / "geonames"


def cache_directory() -> Path:
    override = os.environ.get("TROVE_ROUGHCUT_CACHE")
    return Path(override) / "geonames" if override else DEFAULT_CACHE


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_gazetteer_text(text: str) -> list[dict]:
    """Parse a GeoNames cities500.txt tab-separated file."""
    entries: list[dict] = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        columns = line.split("\t")
        if len(columns) < 15:
            continue
        try:
            entries.append({
                "geoname_id": int(columns[0]),
                "name": columns[1],
                "ascii_name": columns[2],
                "lat": float(columns[4]),
                "lng": float(columns[5]),
                "country": columns[8],
                "population": int(columns[14] or 0),
            })
        except (ValueError, IndexError):
            continue
    return entries


def _load_file(path: Path, *, source: str, downloaded_at: Optional[str] = None) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    entries = parse_gazetteer_text(text)
    if not entries:
        raise RoughCutError(f"GeoNames file {path} has no usable rows")
    return {
        "entries": entries,
        "source": source,
        "sha256": _sha256_file(path),
        "downloaded_at": downloaded_at or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "license": GEONAMES_LICENSE,
    }


def load_gazetteer(source_path: os.PathLike | str) -> dict:
    path = Path(source_path).expanduser()
    if not path.is_file():
        raise RoughCutError(f"GeoNames file not found: {path}")
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            name = next((n for n in archive.namelist() if n.endswith(".txt")), None)
            if name is None:
                raise RoughCutError(f"no .txt file inside {path.name}")
            text = archive.read(name).decode("utf-8", errors="replace")
        entries = parse_gazetteer_text(text)
        return {
            "entries": entries,
            "source": path.name,
            "sha256": _sha256_file(path),
            "downloaded_at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "license": GEONAMES_LICENSE,
        }
    return _load_file(path, source=path.name)


def download_gazetteer(cache_dir: Optional[Path] = None, timeout: float = 20.0) -> dict:
    """Download one copy of cities500 into the cache and record hash and date."""
    cache = Path(cache_dir or cache_directory())
    cache.mkdir(parents=True, exist_ok=True)
    data_path = cache / "cities500.txt"
    meta_path = cache / "meta.json"
    if data_path.is_file() and meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        return {
            "entries": parse_gazetteer_text(data_path.read_text(encoding="utf-8", errors="replace")),
            "source": "GeoNames cities500",
            "sha256": meta.get("sha256") or _sha256_file(data_path),
            "downloaded_at": meta.get("downloaded_at"),
            "license": GEONAMES_LICENSE,
        }
    try:
        with urllib.request.urlopen(GEONAMES_URL, timeout=timeout) as response:  # noqa: S310 - fixed host
            payload = response.read()
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            name = next(n for n in archive.namelist() if n.endswith("cities500.txt"))
            text = archive.read(name).decode("utf-8", errors="replace")
    except Exception as exc:
        raise RoughCutError(f"could not download GeoNames cities500 ({exc}); pass --geonames FILE to work offline") from exc
    data_path.write_text(text, encoding="utf-8")
    meta = {
        "url": GEONAMES_URL,
        "sha256": _sha256_file(data_path),
        "downloaded_at": utc_now(),
        "license": GEONAMES_LICENSE,
    }
    write_json(meta_path, meta)
    return {
        "entries": parse_gazetteer_text(text),
        "source": "GeoNames cities500",
        "sha256": meta["sha256"],
        "downloaded_at": meta["downloaded_at"],
        "license": GEONAMES_LICENSE,
    }


def ensure_gazetteer(
    source_path: Optional[os.PathLike | str] = None,
    *,
    allow_download: bool = True,
    cache_dir: Optional[Path] = None,
) -> Optional[dict]:
    """Return a gazetteer or None when offline with no cached copy."""
    if source_path:
        return load_gazetteer(source_path)
    try:
        return download_gazetteer(cache_dir)
    except RoughCutError:
        if not allow_download:
            return None
        return None


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    from math import asin, cos, radians, sin, sqrt

    r = 6371.0088
    p1, p2 = radians(lat1), radians(lat2)
    dp = p2 - p1
    dl = radians(lng2 - lng1)
    a = sin(dp / 2) ** 2 + cos(p1) * cos(p2) * sin(dl / 2) ** 2
    return 2 * r * asin(min(1.0, sqrt(a)))


def nearest_place(lat: float, lng: float, gazetteer: dict, max_km: float = 50.0) -> Optional[dict]:
    best = None
    best_km = None
    for entry in gazetteer["entries"]:
        # Cheap bounding box first to avoid the trigonometry on 200k rows.
        if abs(entry["lat"] - lat) > max_km / 100.0 + 0.6:
            continue
        if abs(entry["lng"] - lng) > (max_km / 100.0 + 0.6) / max(0.2, abs(cos_deg(lat))):
            continue
        km = haversine_km(lat, lng, entry["lat"], entry["lng"])
        if best_km is None or km < best_km:
            best, best_km = entry, km
    if best is None or best_km is None or best_km > max_km:
        return None
    return {
        "place_name": best["name"],
        "name": f"near {best['name']}",
        "geoname_id": best["geoname_id"],
        "country": best["country"],
        "distance_km": round(best_km, 1),
        "source": gazetteer.get("source", "GeoNames"),
        "license": gazetteer.get("license", GEONAMES_LICENSE),
    }


def cos_deg(lat: float) -> float:
    from math import cos, radians

    return cos(radians(lat))


def _parse_time(entry: dict) -> Optional[datetime]:
    captured = entry.get("captured") or {}
    for key in ("utc", "local"):
        text = captured.get(key)
        if not text:
            continue
        raw = text.replace("Z", "+00:00")
        try:
            value = datetime.fromisoformat(raw)
        except ValueError:
            continue
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value
    return None


# A pin this close to a hidden or area pin takes the same, stricter visibility,
# so a second stop at the same address cannot reveal what its neighbour hides.
NEARBY_KM = 0.25
# Area pins are rounded to this many decimal places, about 1.1 km of latitude.
AREA_DECIMALS = 2
_VISIBILITY_RANK = {"exact": 0, "area": 1, "hidden": 2}


def reading_tier(gps: dict, kind: Optional[str] = None) -> int:
    """0 user pin, 1 photo or camera-track fix, 2 phone video tag, 3 estimate."""
    source = str(gps.get("source") or "").lower()
    if source == "user" or gps.get("user_set"):
        return 0
    if source.startswith("exif") or "track" in source or "gpmf" in source:
        return 1
    if source.startswith("container") or source.startswith("video"):
        return 2
    return 3


def is_estimated_source(gps: dict) -> bool:
    return reading_tier(gps) == 3


def _reading_rank(entry: dict) -> tuple:
    gps = entry.get("gps") or {}
    confidence = {"high": 0, "medium": 1, "low": 2}.get(gps.get("confidence"), 3)
    accuracy = gps.get("accuracy_m")
    kind = entry.get("kind")
    # A user pin beats a photo or camera track, which beats a phone video tag,
    # which beats an estimate borrowed from another device.
    tier = reading_tier(gps, kind)
    return (tier, confidence, accuracy if accuracy is not None else 1e9, 0 if kind == "photo" else 1, entry.get("id", ""))


def effective_visibility(pin: dict, pins: list[dict]) -> str:
    """The pin's own visibility, or stricter when another pin is within 250 m."""
    result = pin.get("visibility", "exact")
    for other in pins:
        if other is pin or other.get("id") == pin.get("id"):
            continue
        if haversine_km(pin["lat"], pin["lng"], other["lat"], other["lng"]) <= NEARBY_KM:
            if _VISIBILITY_RANK[other.get("visibility", "exact")] > _VISIBILITY_RANK[result]:
                result = other.get("visibility", "exact")
    return result


def public_position(pin: dict, pins: list[dict]) -> Optional[tuple[float, float]]:
    """Position that may leave the job: full, rounded to an area, or None."""
    visibility = effective_visibility(pin, pins)
    if visibility == "hidden":
        return None
    lat, lng = pin["lat"], pin["lng"]
    if visibility == "area":
        lat, lng = round(lat, AREA_DECIMALS), round(lng, AREA_DECIMALS)
    return (0.0 if lat == 0 else lat, 0.0 if lng == 0 else lng)


def origin_text(pin: dict) -> str:
    """Plain words for where a pin's reading came from."""
    source = pin.get("source")
    if isinstance(source, dict):
        source = source.get("field") or source.get("media")
    text = str(source or "")
    if pin.get("edited_by_user") and text == "user":
        return "set by you"
    if pin.get("edited_by_user") and pin.get("named_by") == "user" and text not in ("user", "exif.gps", "container.location"):
        return "set by you"
    if pin.get("estimated") or is_estimated_source({"source": text}):
        return "estimated from another device"
    if text.startswith("exif"):
        return "from the photo" if pin.get("source_media") or pin.get("media") else "from a photo"
    if "track" in text or "gpmf" in text:
        return "from a camera track"
    if text.startswith("container"):
        return "from the video"
    if text == "user":
        return "set by you"
    return f"from {text}" if text else "origin unknown"


def build_places(
    media_doc: dict,
    *,
    existing: Optional[dict] = None,
    gazetteer: Optional[dict] = None,
    enabled: Optional[bool] = None,
    max_km: float = 50.0,
) -> dict:
    """Group media GPS fixes into places without averaging coordinates."""
    existing_places = {p["id"]: p for p in (existing or {}).get("places", []) if isinstance(p, dict)}
    candidates = []
    for entry in media_doc.get("files", []):
        gps = entry.get("gps")
        if not gps or gps.get("lat") is None or gps.get("lng") is None:
            continue
        if entry.get("panorama_tile"):
            continue
        candidates.append(entry)
    candidates.sort(key=lambda e: (_parse_time(e) or datetime.max, e.get("id", "")))

    groups: list[dict] = []
    for entry in candidates:
        gps = entry["gps"]
        when = _parse_time(entry)
        placed = False
        for group in groups:
            if haversine_km(gps["lat"], gps["lng"], group["lat"], group["lng"]) <= 0.25:
                last_time = group.get("last_time")
                if when is not None and last_time is not None and abs(when - last_time) > timedelta(hours=6):
                    continue
                group["media"].append(entry)
                group["last_time"] = when or last_time
                placed = True
                break
        if not placed:
            groups.append({"lat": gps["lat"], "lng": gps["lng"], "media": [entry], "last_time": when})

    used_ids = set(existing_places)
    places: list[dict] = []
    assigned_ids: set[str] = set()
    for group in groups:
        media_entries = group["media"]
        best = sorted(media_entries, key=_reading_rank)[0]
        gps = best["gps"]
        matched = None
        for pin in existing_places.values():
            if pin["id"] in assigned_ids:
                continue
            overlap = set(pin.get("media") or []) & {m["id"] for m in media_entries}
            if overlap or (haversine_km(pin["lat"], pin["lng"], gps["lat"], gps["lng"]) <= 0.25):
                matched = pin
                break
        if matched is not None:
            place_id = matched["id"]
            assigned_ids.add(place_id)
        else:
            place_id = new_id("p", used_ids)
            used_ids.add(place_id)
            assigned_ids.add(place_id)
        user_edited = bool(matched and matched.get("edited_by_user"))
        if matched is not None and user_edited:
            name = matched["name"]
            lat, lng = matched["lat"], matched["lng"]
            visibility = matched.get("visibility", "exact")
            named_by = matched.get("named_by", "user")
        else:
            lat, lng = gps["lat"], gps["lng"]
            visibility = (matched or {}).get("visibility", "exact")
            named_by = "geonames" if gazetteer else "unavailable"
            name = None
            if gazetteer is not None:
                near = nearest_place(lat, lng, gazetteer, max_km=max_km)
                if near:
                    name = near["name"]
            if not name:
                name = "Unnamed place"
        pin: dict[str, Any] = {
            "id": place_id,
            "name": name,
            "lat": lat,
            "lng": lng,
            "visibility": visibility,
            "confidence": (matched or {}).get("confidence", gps.get("confidence", "low")) if user_edited else gps.get("confidence", "low"),
            "source": (matched or {}).get("source", gps.get("source", "unknown")) if user_edited else gps.get("source", "unknown"),
            "media": [m["id"] for m in media_entries],
            "named_by": named_by,
            "auto": not user_edited,
        }
        if not user_edited:
            pin["source_media"] = best["id"]
            if reading_tier(gps, best.get("kind")) >= 3:
                pin["estimated"] = True
            for key in ("altitude_m", "accuracy_m", "heading_deg", "fix_utc"):
                if gps.get(key) is not None:
                    pin[key] = gps[key]
            if gazetteer is not None:
                near = nearest_place(lat, lng, gazetteer, max_km=max_km)
                if near:
                    pin["geoname_id"] = near["geoname_id"]
                    pin["country"] = near["country"]
                    pin["distance_km"] = near["distance_km"]
                    pin["named_from"] = {
                        "source": near["source"],
                        "license": near["license"],
                        "sha256": gazetteer.get("sha256"),
                        "downloaded_at": gazetteer.get("downloaded_at"),
                    }
        else:
            for key in ("altitude_m", "accuracy_m", "heading_deg", "fix_utc", "geoname_id", "country", "distance_km",
                        "named_from", "source_media", "estimated", "visibility_by_user", "airport", "landmark", "local_name", "logo"):
                if key in matched:
                    pin[key] = matched[key]
        for key in ("visibility_by_user", "airport", "landmark", "local_name", "logo"):
            if key in (matched or {}):
                pin[key] = matched[key]
        if user_edited and matched and matched.get("edited_by_user"):
            pin["edited_by_user"] = True
        places.append(pin)

    # Pins the user hid, set or gave an airport to stay when their footage is
    # regrouped, so a privacy choice is never undone by a refresh.
    placed_ids = {pin["id"] for pin in places}
    for pin in existing_places.values():
        if pin["id"] in placed_ids:
            continue
        if pin.get("edited_by_user") or pin.get("visibility_by_user") or pin.get("airport") or pin.get("landmark") or pin.get("local_name") or pin.get("logo"):
            kept = dict(pin)
            kept["auto"] = False
            places.append(kept)

    if enabled is None:
        enabled = bool((existing or {}).get("enabled", False))
    doc: dict[str, Any] = {
        "schema": 1,
        "enabled": bool(enabled),
        "places": places,
        "attribution": {
            "gazetteer": (gazetteer or {}).get("source"),
            "license": (gazetteer or {}).get("license"),
            "sha256": (gazetteer or {}).get("sha256"),
            "downloaded_at": (gazetteer or {}).get("downloaded_at"),
        },
    }
    errors = validate_places_doc(doc)
    if errors:
        from .common import SchemaError

        raise SchemaError("places.json", errors)
    return doc
