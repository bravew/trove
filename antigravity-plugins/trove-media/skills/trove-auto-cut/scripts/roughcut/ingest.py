"""Build or refresh media.json and places.json from a media folder (read only)."""
from __future__ import annotations

import hashlib
import os
import re
import time
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any, Optional

from . import metadata
from .color_probe import detect_profile
from .common import (
    Job,
    job_from_args,
    RoughCutError,
    SchemaError,
    frac_str,
    fraction_from_float,
    parse_fraction,
    utc_now,
    write_json,
)
from .places import build_places, ensure_gazetteer
from .timeline import load_media, validate_media_doc

PANORAMA_TILE_RE = re.compile(r"^PANO_\d+\.(?:jpe?g|dng|tiff?|png)$", re.IGNORECASE)
GOPRO_SPLIT_RE = re.compile(r"^(G[XH])(\d{2})(\d{4})\.(?:mp4|360)$", re.IGNORECASE)


def _fingerprint(path: Path) -> str:
    """Hash of the size and both ends, so a trip of 4K files takes seconds."""
    size = path.stat().st_size
    digest = hashlib.sha256(str(size).encode())
    with path.open("rb") as handle:
        digest.update(handle.read(1 << 20))
        if size > 1 << 21:
            handle.seek(-(1 << 20), os.SEEK_END)
        digest.update(handle.read(1 << 20))
    return digest.hexdigest()


def _proxy_stem(stem: str) -> str:
    """GoPro names the preview of GX010001 GL010001; DJI keeps the name."""
    return re.sub(r"^g[xhl](?=\d{6}$)", "g", stem.lower())


def _iso_mtime(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _relative(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


OUTPUT_MARKER = ".trove-openfilm-output"


def _media_candidates(folder: Path, job_dir: Path) -> list[Path]:
    found: list[Path] = []
    job_resolved = job_dir.resolve()
    for dirpath, dirnames, filenames in os.walk(folder):
        if OUTPUT_MARKER in filenames:
            dirnames.clear()
            continue
        current = Path(dirpath)
        dirnames[:] = sorted(
            name for name in dirnames
            if not name.startswith(".") and (current / name).resolve() != job_resolved
        )
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            path = current / name
            if not path.is_file():
                continue
            suffix = path.suffix.lower()
            if suffix in metadata.PROXY_EXTENSIONS or suffix in metadata.SIDECAR_EXTENSIONS:
                continue
            if metadata.kind_for_suffix(suffix) is not None:
                found.append(path)
    return found


def wait_for_stable(paths: list[Path], timeout: float, poll: float = 0.25) -> tuple[list[Path], list[Path]]:
    """Wait while any file is still growing; return (stable, still_growing)."""
    def snapshot() -> dict[Path, int]:
        sizes = {}
        for path in paths:
            try:
                sizes[path] = path.stat().st_size
            except OSError:
                sizes[path] = -1
        return sizes

    if not paths or timeout <= 0:
        return list(paths), []
    start = time.monotonic()
    previous = snapshot()
    growing: set[Path] = set()
    while True:
        time.sleep(min(poll, max(0.01, timeout - (time.monotonic() - start))))
        current = snapshot()
        changed = {p for p in paths if current.get(p) != previous.get(p)}
        growing = changed
        if not changed:
            return list(paths), []
        previous = current
        if time.monotonic() - start >= timeout:
            return [p for p in paths if p not in growing], sorted(growing)


def _friendly_device_names(keys: list[str]) -> dict[str, str]:
    bases: dict[str, str] = {}
    for key in keys:
        head = key.split(":", 1)[0]
        if head == "dji-pocket":
            base = "pocket"
        elif head == "dji":
            base = "dji"
        elif head == "phone":
            base = "phone"
        elif head == "gopro":
            base = "gopro"
        elif head == "camera":
            base = "camera"
        elif head == "serial":
            base = "camera"
        else:
            base = re.sub(r"[^a-z0-9]+", "-", head.lower()).strip("-") or "camera"
        bases[key] = base
    counters: dict[str, int] = {}
    names: dict[str, str] = {}
    for key in keys:
        if key in names:
            continue
        base = bases[key]
        index = counters.get(base, 0)
        counters[base] = index + 1
        names[key] = f"{base}-{chr(ord('a') + index)}"
    return names


def _audio_capture(info: dict, path: Path) -> dict:
    tags = (info.get("raw") or {}).get("format_tags") or {}
    creation = metadata.parse_iso_time(tags.get("creation_time"))
    return metadata.interpret_capture(creation, metadata.filename_datetime(path.name), source="filename+creation_time")


def _probe_proxy(path: Path) -> Optional[dict]:
    try:
        info = metadata.probe_video(path)
    except RoughCutError:
        return None
    return {
        "duration": float(info["duration"]),
        "rate": frac_str(info["rate"]),
        "size": info["size"],
    }


def _detect_panoramas(entries: list[dict], root: Path) -> list[dict]:
    by_dir: dict[str, list[dict]] = {}
    for entry in entries:
        if entry["kind"] != "photo":
            continue
        parent = str(Path(entry["path"]).parent)
        by_dir.setdefault(parent, []).append(entry)
    panoramas: list[dict] = []
    for parent, photos in sorted(by_dir.items()):
        if len(photos) < 4:
            continue
        tiles = [p for p in photos if PANORAMA_TILE_RE.match(Path(p["path"]).name)]
        if len(tiles) < 4:
            square = [p for p in photos if p.get("size") and p["size"][0] == p["size"][1]]
            if len(square) >= 4 and len(square) >= len(photos) - 1:
                tiles = square
            else:
                continue
        tile_ids = {t["id"] for t in tiles}
        stitched = [p for p in photos if p["id"] not in tile_ids]
        pano_id = f"pano{len(panoramas) + 1:03d}"
        for tile in tiles:
            tile["panorama_tile"] = True
            tile["panorama"] = pano_id
        for image in stitched:
            image["panorama"] = pano_id
            image["panorama_stitched"] = True
        panoramas.append({
            "id": pano_id,
            "dir": parent,
            "tiles": [t["id"] for t in tiles],
            "stitched": stitched[0]["id"] if stitched else None,
        })
    return panoramas


def _detect_split_recordings(entries: list[dict]) -> list[dict]:
    groups: dict[tuple[str, str, str], list[tuple[int, dict]]] = {}
    for entry in entries:
        if entry["kind"] != "video":
            continue
        match = GOPRO_SPLIT_RE.match(Path(entry["path"]).name)
        if not match:
            continue
        prefix, chapter, file_id = match.group(1).upper(), int(match.group(2)), match.group(3)
        groups.setdefault((entry.get("device") or "unknown", prefix, file_id), []).append((chapter, entry))
    recordings: list[dict] = []
    for (device, prefix, file_id), members in sorted(groups.items()):
        if len(members) < 2:
            continue
        members.sort(key=lambda pair: pair[0])
        chapters = [chapter for chapter, _ in members]
        if chapters != list(range(chapters[0], chapters[0] + len(chapters))):
            continue
        joined: list[dict] = []
        previous: Optional[dict] = None
        for _, entry in members:
            if previous is not None:
                prev_start, this_start = _start_seconds(previous), _start_seconds(entry)
                if prev_start is None or this_start is None:
                    break
                if abs(this_start - prev_start - float(parse_fraction(previous["duration"]))) > 2.5:
                    break
            joined.append(entry)
            previous = entry
        if len(joined) < 2:
            continue
        recording_id = f"rec{len(recordings) + 1:03d}"
        for index, entry in enumerate(joined):
            entry["recording"] = recording_id
            entry["split_index"] = index
            entry["split_total"] = len(joined)
        recordings.append({
            "id": recording_id,
            "media": [e["id"] for e in joined],
            "joined": True,
            "reason": "device, sequence and timing agree",
        })
    return recordings


def _start_seconds(entry: dict) -> Optional[float]:
    captured = entry.get("captured") or {}
    text = captured.get("utc") or captured.get("local")
    if not text:
        return None
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


def _clock_suggestions(entries: list[dict]) -> list[dict]:
    """Suggest a correction for a device whose clock disagrees with another's."""
    timed = []
    for entry in entries:
        captured = entry.get("captured") or {}
        utc_text = captured.get("utc")
        local = metadata.filename_datetime(Path(entry["path"]).name)
        if not utc_text or local is None:
            continue
        try:
            utc = datetime.fromisoformat(utc_text.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            continue
        timed.append((entry, local, utc))
    pairs: dict[tuple[str, str], list[float]] = {}
    examples: dict[tuple[str, str], tuple[str, str]] = {}
    for i, (entry_a, local_a, utc_a) in enumerate(timed):
        for entry_b, local_b, utc_b in timed[i + 1:]:
            dev_a, dev_b = entry_a.get("device"), entry_b.get("device")
            if not dev_a or not dev_b or dev_a == dev_b:
                continue
            if abs((local_a - local_b).total_seconds()) > 60:
                continue
            delta = (utc_a - utc_b).total_seconds()
            if abs(delta) < 1.0 or abs(delta) > 6 * 3600:
                continue
            pairs.setdefault((dev_a, dev_b), []).append(delta)
            examples.setdefault((dev_a, dev_b), (entry_a["id"], entry_b["id"]))
    suggestions: list[dict] = []
    for (dev_a, dev_b), deltas in sorted(pairs.items()):
        if len(deltas) < 1:
            continue
        median = sorted(deltas)[len(deltas) // 2]
        # If A's clock is ahead by `median`, A needs -median; B needs +median.
        for device, other, offset, sign in (
            (dev_a, dev_b, -median, "ahead of"),
            (dev_b, dev_a, median, "behind"),
        ):
            suggestions.append({
                "device": device,
                "relative_to": other,
                "suggested_offset_s": frac_str(fraction_from_float(round(offset, 1))),
                "samples": len(deltas),
                "media": list(examples[(dev_a, dev_b)]),
                "reason": (
                    f"{device} is {abs(median):.1f} s {sign} {other} when file-name times are within 60 s; "
                    "confirm before applying with 'autocut clock DEVICE --offset'"
                ),
            })
    return suggestions


def _unreadable_entry(path: Path, root: Path, reason: str) -> dict:
    return {"path": _relative(path, root), "reason": reason}


def ingest_folder(args) -> dict:
    folder = Path(args.folder).expanduser().resolve()
    if not folder.is_dir():
        raise RoughCutError(f"media folder not found: {args.folder}")
    if getattr(args, "job", None):
        job_dir = Path(args.job).expanduser().resolve()
    else:
        job_dir = folder.parent / f"{folder.name}-autocut"
        legacy = folder.parent / f"{folder.name}-roughcut"
        if not job_dir.exists() and (legacy / "job.json").is_file():
            job_dir = legacy
    if job_dir == folder:
        raise RoughCutError("the job folder must be separate from the media folder; the media folder is never written to")
    job_dir.mkdir(parents=True, exist_ok=True)
    job = Job(job_dir)

    job_doc: dict = {}
    if job.job_file.is_file():
        job_doc = job.load()
    existing_media: dict[str, dict] = {}
    if job.media_file.is_file():
        try:
            old = load_media(job.media_file)
            existing_media = {entry["path"]: entry for entry in old.get("files", [])}
        except SchemaError:
            existing_media = {}

    candidates = _media_candidates(folder, job_dir)
    stable, growing = wait_for_stable(candidates, float(getattr(args, "wait", 30.0) or 0))
    # Files that finished copying may have changed the folder; look once more.
    final_candidates = _media_candidates(folder, job_dir)
    stable_set = set(stable)
    growing_set = set(growing)
    for path in final_candidates:
        if path not in stable_set and path not in growing_set:
            stable_set.add(path)

    proxies_by_stem: dict[tuple[Path, str], Path] = {}
    for dirpath, dirnames, filenames in os.walk(folder):
        current = Path(dirpath)
        if OUTPUT_MARKER in filenames or current.resolve() == job_dir:
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            path = current / name
            if path.suffix.lower() in metadata.PROXY_EXTENSIONS:
                proxies_by_stem.setdefault((current, _proxy_stem(path.stem)), path)

    # A soundtrack added from outside the folder keeps its line and its id.
    external = [e for e in existing_media.values() if e.get("external") is True]
    external_by_file = {Path(e["path"]).resolve(): e for e in external}
    used_ids = {entry["id"] for entry in existing_media.values()}
    entries: list[dict] = []
    unreadable: list[dict] = []
    warnings: list[str] = []
    growing_entries: list[dict] = []
    device_keys_seen: list[str] = []
    pending_device: list[tuple[dict, str]] = []

    for path in sorted(stable_set | growing_set):
        relative = _relative(path, folder)
        kind = metadata.kind_for_suffix(path.suffix)
        if kind is None:
            continue
        try:
            info = metadata.probe_media(path, kind)
        except Exception as exc:  # noqa: BLE001 - unreadable files are reported, not fatal
            unreadable.append(_unreadable_entry(path, folder, str(exc)))
            if path in growing_set:
                growing_entries.append({"id": None, "path": relative, "reason": "still being copied"})
            continue
        previous = existing_media.get(relative) or external_by_file.get(path.resolve())
        if previous is not None and isinstance(previous.get("id"), str):
            entry_id = previous["id"]
            if previous.get("external"):
                external.remove(previous)
        else:
            entry_id = _new_media_id(used_ids)
            used_ids.add(entry_id)
        key = metadata.device_key(info, path)
        if key not in device_keys_seen:
            device_keys_seen.append(key)
        entry: dict[str, Any] = {
            "id": entry_id,
            "path": relative,
            "kind": kind,
            "bytes": path.stat().st_size,
            "fingerprint": _fingerprint(path),
            "mtime": _iso_mtime(path),
        }
        if kind == "video":
            entry["duration"] = frac_str(info["duration"])
            entry["rate"] = frac_str(info["rate"])
            entry["variable_rate"] = bool(info["variable_rate"])
            if entry["variable_rate"]:
                entry["average_rate"] = frac_str(info["average_rate"])
            entry["size"] = info["size"]
            entry["rotation"] = info["rotation"]
            entry["has_audio"] = info["has_audio"]
            entry["color"] = detect_profile(info, path)
            entry["timecode"] = info["timecode"]
            entry["gps"] = info["gps"]
            entry["captured"] = info["captured"]
        elif kind == "photo":
            entry["size"] = info["size"]
            entry["rotation"] = info["rotation"]
            entry["gps"] = info["gps"]
            entry["captured"] = info["captured"]
            if info.get("description"):
                entry["description"] = info["description"]
            entry["color"] = {
                "profile": "normal",
                "tag": None,
                "evidence": ["still photo" + (" with embedded ICC profile" if info.get("has_icc") else "")],
                "source": "metadata",
                "confidence": "medium",
            }
        else:
            entry["duration"] = frac_str(info["duration"])
            entry["captured"] = _audio_capture(info, path)
        entry["raw"] = info.get("raw") or {}
        if info.get("void_gps"):
            entry["void_gps"] = True
        if previous is not None and previous.get("rotate_fix"):
            entry["rotate_fix"] = previous["rotate_fix"]
        if path in growing_set:
            entry["copying"] = True
            growing_entries.append({"id": entry_id, "path": relative})
        entries.append(entry)
        pending_device.append((entry, key))

        if kind == "video":
            proxy = proxies_by_stem.get((path.parent, _proxy_stem(path.stem)))
            if proxy is not None:
                proxy_info = _probe_proxy(proxy)
                duration = float(info["duration"])
                if proxy_info is None:
                    warnings.append(f"proxy for {relative} ({proxy.name}) could not be read; original used")
                elif abs(proxy_info["duration"] - duration) > max(0.5, 0.02 * duration):
                    warnings.append(
                        f"proxy {proxy.name} is {proxy_info['duration']:.2f} s but {relative} is {duration:.2f} s; not paired"
                    )
                else:
                    entry["proxy"] = _relative(proxy, folder)
                    entry["proxy_info"] = proxy_info

    entries += [e for e in external if e["id"] not in {x["id"] for x in entries}]
    device_names = _friendly_device_names(device_keys_seen)
    for entry, key in pending_device:
        entry["device"] = device_names[key]
        entry["device_key"] = key
    # Corrections the user already made survive a refresh of the folder.  They
    # are stored by physical device, because names can shift when files arrive.
    for clock in (job_doc.get("clocks") or {}).values():
        ids = clock.get("media")
        # Only scanned files have camera clocks, never retained soundtracks or generated clips.
        affected = [e for e, key in pending_device if (e["id"] in ids if ids else key == clock.get("device_key"))]
        if clock.get("utc_offset"):
            _apply_utc_offset(affected, clock["utc_offset"])
        if clock.get("offset_s"):
            _apply_clock(affected, parse_fraction(clock["offset_s"]))

    # Rendered map clips live in the job folder, not the footage folder, so a
    # refresh keeps their media entries instead of scanning for them.
    for path, previous in existing_media.items():
        if str(path).startswith("@job/") and previous.get("id") not in {e["id"] for e in entries}:
            kept = dict(previous)
            kept.pop("copying", None)
            entries.append(kept)
    entries.sort(key=lambda e: e["id"])

    panoramas = _detect_panoramas(entries, folder)
    recordings = _detect_split_recordings(entries)

    # B-roll added by 'autocut broll' lives outside the folder; it stays in media.json.
    kept_broll = [e for e in existing_media.values() if isinstance(e, dict) and e.get("broll")]
    entries += kept_broll

    media_doc: dict[str, Any] = {
        "schema": 1,
        "generated_at": utc_now(),
        "files": entries,
        "panoramas": panoramas,
        "recordings": recordings,
    }
    errors = validate_media_doc(media_doc)
    if errors:
        raise SchemaError("media.json", errors)
    write_json(job.media_file, media_doc)

    # places.json
    existing_places = None
    if job.places_file.is_file():
        try:
            from .common import read_json

            existing_places = read_json(job.places_file)
        except Exception:  # noqa: BLE001
            existing_places = None
    places_doc = None
    place_error = None
    if not getattr(args, "no_places", False):
        gazetteer = None
        try:
            gazetteer = ensure_gazetteer(getattr(args, "geonames", None))
        except RoughCutError as exc:
            place_error = str(exc)
        enabled = None
        if existing_places is not None:
            enabled = existing_places.get("enabled")
        elif job.timeline_file.is_file():
            try:
                from .common import read_json

                timeline_doc = read_json(job.timeline_file)
                enabled = bool((timeline_doc.get("features") or {}).get("map_pins", False))
            except Exception:  # noqa: BLE001
                enabled = None
        places_doc = build_places(media_doc, existing=existing_places, gazetteer=gazetteer, enabled=enabled)
        write_json(job.places_file, places_doc)
        if gazetteer is None and any(e.get("gps") for e in entries):
            warnings.append(
                "GeoNames data was not available, so places are named 'Unnamed place'; "
                "pass --geonames FILE or connect once to name them"
            )

    # job.json
    try:
        media_root_value = os.path.relpath(folder, job_dir)
    except ValueError:
        media_root_value = str(folder)
    job_doc.update({
        "schema": 1,
        "media_root": media_root_value,
        "title": job_doc.get("title") or folder.name,
        "ingested_at": utc_now(),
        "clocks": job_doc.get("clocks", {}),
    })
    job.save(job_doc)

    missing_offset = [
        {"id": e["id"], "path": e["path"], "device": e.get("device"), "local": (e.get("captured") or {}).get("local")}
        for e in entries
        if (e.get("captured") or {}).get("needs_offset")
    ]
    void_gps = [e["id"] for e in entries if e.get("void_gps")]
    questions = [
        {"id": e["id"], "path": e["path"], "question": e["color"]["question"]}
        for e in entries
        if isinstance(e.get("color"), dict) and e["color"].get("question")
    ]
    counts = {kind: sum(1 for e in entries if e["kind"] == kind) for kind in ("video", "photo", "audio")}
    return {
        "command": "ingest",
        "ok": True,
        "job": str(job_dir),
        "media_root": str(folder),
        "files": len(entries),
        "videos": counts["video"],
        "photos": counts["photo"],
        "audio": counts["audio"],
        "proxies_paired": sum(1 for e in entries if e.get("proxy")),
        "panoramas": len(panoramas),
        "recordings": len(recordings),
        "places": len(places_doc["places"]) if places_doc else 0,
        "places_enabled": bool(places_doc and places_doc.get("enabled")),
        "unreadable": unreadable,
        "still_copying": growing_entries,
        "missing_offset": missing_offset,
        "void_gps": void_gps,
        "colour_questions": questions,
        "clock_suggestions": _clock_suggestions(entries),
        "place_error": place_error,
        "warnings": warnings,
        "media_json": str(job.media_file),
        "places_json": str(job.places_file) if places_doc else None,
    }


def _new_media_id(used: set[str]) -> str:
    index = 1
    while True:
        candidate = f"m{index:03d}"
        if candidate not in used:
            return candidate
        index += 1


_OFFSET_PART_RE = re.compile(r"(\d+(?:\.\d+)?)(h|ms|m|s)")
_OFFSET_FULL_RE = re.compile(r"^([+-]?)(?:(\d+(?:\.\d+)?)h)?(?:(\d+(?:\.\d+)?)m(?!s))?(?:(\d+(?:\.\d+)?)s)?(?:(\d+(?:\.\d+)?)ms)?$")


def parse_offset(text: str) -> Fraction:
    """Parse '+1h', '-3.2s', '2m', '+1h2m3.5s' into exact seconds."""
    raw = text.strip().lower().replace(" ", "")
    if not raw:
        raise RoughCutError("clock offset is empty")
    if re.match(r"^[+-]?\d+/\d+$", raw):
        return Fraction(raw)
    match = _OFFSET_FULL_RE.match(raw)
    if not match or not any(match.group(i) for i in (2, 3, 4, 5)):
        raise RoughCutError(f"could not read clock offset {text!r}; use forms like -3.2s, +1h or 2m")
    sign = -1 if match.group(1) == "-" else 1
    total = Fraction(0)
    if match.group(2):
        total += Fraction(match.group(2)) * 3600
    if match.group(3):
        total += Fraction(match.group(3)) * 60
    if match.group(4):
        total += Fraction(match.group(4))
    if match.group(5):
        total += Fraction(match.group(5)) / 1000
    return total * sign


def _shift_iso(text: str, seconds: Fraction) -> str:
    raw = text.replace("Z", "+00:00")
    value = datetime.fromisoformat(raw)
    value = value + timedelta(seconds=float(seconds))
    if text.endswith("Z"):
        return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if value.tzinfo is None:
        return value.isoformat(timespec="seconds")
    return value.isoformat(timespec="seconds")


def _apply_utc_offset(affected: list[dict], text: str) -> list[str]:
    """Label local times that came without a zone.  Known offsets are kept."""
    match = re.match(r"^([+-])(\d{1,2}):?(\d{2})$", text.strip())
    if not match:
        raise RoughCutError(f"could not read UTC offset {text!r}; use a form like +08:00")
    zone = timedelta(hours=int(match.group(2)), minutes=int(match.group(3))) * (1 if match.group(1) == "+" else -1)
    updated = []
    for entry in affected:
        captured = entry.get("captured") or {}
        if not captured.get("needs_offset") or not captured.get("local"):
            continue
        fixed = metadata.interpret_capture(
            None, None, datetime.fromisoformat(captured["local"]), zone, source=f"{captured.get('source')}+user_offset"
        )
        captured.pop("needs_offset")
        captured.update(fixed)
        updated.append(entry["id"])
    return updated


def _apply_clock(affected: list[dict], offset: Fraction) -> tuple[list[str], list[dict]]:
    updated: list[str] = []
    skipped: list[dict] = []
    for entry in affected:
        captured = entry.get("captured")
        if not isinstance(captured, dict):
            skipped.append({"id": entry["id"], "reason": "no capture time"})
            continue
        if captured.get("utc"):
            captured["utc"] = _shift_iso(captured["utc"], offset)
            if captured.get("local"):
                if captured.get("offset"):
                    # Re-express UTC in the recorded local offset.
                    match = re.match(r"^([+-])(\d{2}):(\d{2})$", str(captured["offset"]))
                    if match:
                        sign = 1 if match.group(1) == "+" else -1
                        zone = timezone(sign * timedelta(hours=int(match.group(2)), minutes=int(match.group(3))))
                        captured["local"] = (
                            datetime.fromisoformat(captured["utc"].replace("Z", "+00:00"))
                            .astimezone(zone)
                            .isoformat(timespec="seconds")
                        )
                else:
                    captured["local"] = _shift_iso(captured["local"], offset)
            gps = entry.get("gps")
            if isinstance(gps, dict) and gps.get("fix_utc"):
                gps["fix_utc"] = _shift_iso(gps["fix_utc"], offset)
        elif captured.get("local"):
            captured["local"] = _shift_iso(captured["local"], offset)
        else:
            skipped.append({"id": entry["id"], "reason": "no capture time"})
            continue
        captured["clock_offset_s"] = frac_str(offset)
        captured["source"] = f"{captured.get('source', 'unknown')}+clock"
        captured["confidence"] = "high" if captured.get("utc") else captured.get("confidence", "low")
        captured.pop("needs_offset", None) if captured.get("utc") else None
        updated.append(entry["id"])
    return updated, skipped


def clock_correction(args) -> dict:
    job = job_from_args(args)
    job_doc = job.load()
    media_doc = load_media(job.media_file)
    target = args.device
    entries = media_doc.get("files", [])
    devices = sorted({e.get("device") for e in entries if e.get("device")})
    if target not in devices:
        matches = [e for e in entries if e["id"] == target]
        if not matches:
            raise RoughCutError(f"unknown device or media id {target!r}; devices are: {', '.join(devices) or '(none)'}")
        device_id = matches[0].get("device")
        affected = matches
    else:
        device_id = target
        affected = [e for e in entries if e.get("device") == device_id]

    source = "user"
    zone = getattr(args, "utc_offset", None)
    if zone:
        labelled = _apply_utc_offset(affected, zone)
        clocks = job_doc.setdefault("clocks", {})
        clocks.setdefault(target, {"device_key": affected[0].get("device_key"),
                                   "media": [e["id"] for e in affected] if target != device_id else None})["utc_offset"] = zone
        write_json(job.media_file, media_doc)
        job.save(job_doc)
        if not getattr(args, "offset", None) and not getattr(args, "from_media", None):
            return {"command": "clock", "ok": True, "device": device_id, "utc_offset": zone, "updated": labelled}
    if getattr(args, "from_media", None):
        truth_entry = next((e for e in entries if e["id"] == args.from_media), None)
        if truth_entry is None:
            raise RoughCutError(f"no media with id {args.from_media!r}")
        truth_utc = (truth_entry.get("captured") or {}).get("utc")
        if not truth_utc:
            raise RoughCutError(f"media {args.from_media} has no UTC capture time to use as truth")
        truth = datetime.fromisoformat(truth_utc.replace("Z", "+00:00"))
        candidates = []
        for entry in affected:
            utc_text = (entry.get("captured") or {}).get("utc")
            if not utc_text:
                continue
            utc = datetime.fromisoformat(utc_text.replace("Z", "+00:00"))
            candidates.append((abs((utc - truth).total_seconds()), utc))
        if not candidates:
            raise RoughCutError(f"device {device_id} has no UTC capture time to correct from {args.from_media}")
        candidates.sort(key=lambda pair: pair[0])
        offset = fraction_from_float((truth - candidates[0][1]).total_seconds())
        source = f"from_media:{args.from_media}"
    else:
        if not getattr(args, "offset", None):
            raise RoughCutError("give --offset like -3.2s, or --from-media to take the time from another file")
        offset = parse_offset(args.offset)

    updated, skipped = _apply_clock(affected, offset)

    errors = validate_media_doc(media_doc)
    if errors:
        raise SchemaError("media.json", errors)
    write_json(job.media_file, media_doc)
    clocks = job_doc.setdefault("clocks", {})
    # Corrections add up: a second one is measured on the corrected time.
    key = device_id if target == device_id else target
    earlier = clocks.get(key)
    total = offset + (parse_fraction(earlier["offset_s"]) if earlier and earlier.get("offset_s") else 0)
    clocks[key] = {
        **(earlier or {}),
        "offset_s": frac_str(total),
        "device_key": affected[0].get("device_key"),
        "media": [e["id"] for e in affected] if target != device_id else None,
        "source": source,
        "corrected_at": utc_now(),
        "updated_media": updated,
    }
    job.save(job_doc)

    # Refresh places so fix times and grouping follow the corrected clock.
    if job.places_file.is_file():
        try:
            from .common import read_json

            existing_places = read_json(job.places_file)
            places_doc = build_places(media_doc, existing=existing_places)
            write_json(job.places_file, places_doc)
        except Exception as exc:  # noqa: BLE001
            return {
                "command": "clock", "ok": True, "device": device_id, "offset_s": frac_str(offset),
                "updated": updated, "skipped": skipped, "warning": f"places.json not refreshed: {exc}",
            }

    return {
        "command": "clock",
        "ok": True,
        "device": device_id,
        "offset_s": frac_str(offset),
        "source": source,
        "updated": updated,
        "skipped": skipped,
    }
