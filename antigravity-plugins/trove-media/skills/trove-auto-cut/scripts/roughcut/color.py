"""The optional colour step: convert, balance, match and one film look.

Every step ends in one 3D ``.cube`` per source group or adjusted shot, applied
once in 10-bit from the original file.  The steps are small and bounded on
purpose: night stays dark and sunset stays warm, and nothing is balanced
across different scenes.  Turning the step off restores the earlier output.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

import numpy as np
from PIL import Image, ImageOps

from . import color_math as cm
from . import color_probe, decode
from .common import (
    Job,
    RoughCutError,
    copy_into,
    frac_str,
    frames_to_seconds,
    job_from_args,
    parse_fraction,
    parse_rate,
    read_json,
    sha256_file,
    sibling_script,
    utc_now,
    write_json,
)
from .picture import load_photo
from .sheets import Strip, to_image, write_sheets
from .timeline import load_media, load_timeline, main_track, media_index, validate_color_doc, visible_tracks

SCHEMA = 1
STARTING_LOOK = "cinematic-rec709-soft.cube"  # trove-broll-ingest's own soft look
SAMPLE_LOOKS = ("soft-film", "warm-print", "faded-cool")
CONVERT_KINDS = {"hlg": "hlg-to-rec709", "pq": "pq-to-rec709", "bt2020": "bt2020-to-rec709"}
MATH_VERSION = 4
SAMPLE_WIDTH = 160
SHEET_SIZE = (320, 180)


# ── paths and small helpers ──────────────────────────────────────────────────

def _slug(text: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else "-" for ch in text)
    while "--" in cleaned:
        cleaned = cleaned.replace("--", "-")
    return cleaned.strip("-") or "other"


def _short_hash(text: str, length: int = 10) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:length]


def _empty_doc() -> dict:
    return {"schema": SCHEMA, "enabled": False, "look": None, "groups": [], "shots": {}}


def _group_for_entry(entry: dict) -> tuple[str, str, str, str]:
    """``(key, profile, mode, device)`` of the source group a file belongs to."""
    if entry.get("kind") == "photo":
        return "photos", "photo", "", ""
    color = entry.get("color") or {}
    profile = color.get("profile") or "unknown"
    mode = str(color.get("mode") or "")
    device = str(entry.get("device") or "")
    base = _slug(device) if device else "other"
    label = _slug(mode) if mode else profile
    return f"{base}-{label}", profile, mode, device


def _hdr_transfer(info: dict, mode: str = "") -> Optional[str]:
    """Which HDR conversion a file needs, from its stream tags or the camera's mode."""
    hdr = info.get("hdr") or {}
    transfer = hdr.get("transfer")
    if transfer == "arib-std-b67":
        return "hlg"
    if transfer == "smpte2084":
        return "pq"
    if hdr.get("primaries") == "bt2020":
        return "bt2020"
    lowered = mode.lower()
    if "hlg" in lowered:
        return "hlg"
    if "pq" in lowered or "2084" in lowered or "hdr10" in lowered:
        return "pq"
    return None


def _conversion_step(kind: str):
    return {"hlg-to-rec709": cm.hlg_to_rec709, "pq-to-rec709": cm.pq_to_rec709, "bt2020-to-rec709": cm.bt2020_to_rec709}[kind]


def _read_doc(job: Job) -> Optional[dict]:
    if not job.color_file.is_file():
        return None
    doc = read_json(job.color_file)
    errors = validate_color_doc(doc)
    if errors:
        raise RoughCutError("color.json is not valid:\n" + "\n".join(f"  - {e}" for e in errors))
    return doc


def _write_doc(job: Job, doc: dict) -> None:
    errors = validate_color_doc(doc)
    if errors:
        raise RoughCutError("color.json is not valid:\n" + "\n".join(f"  - {e}" for e in errors))
    write_json(job.color_file, doc)


def _relative_to_color(job: Job, path: Path) -> str:
    return str(Path(path).resolve().relative_to(job.color_dir.resolve()))


# ── timeline revisions ───────────────────────────────────────────────────────

def record_colour(job: Job, timeline: dict) -> None:
    """Stamp a timeline revision with the hash of ``color.json``, or clear it.

    Called by ``storyboard.commit`` for every new revision.  While colour is
    on, a copy of ``color.json`` is kept beside the revision so an export of
    that revision uses the pair that was approved.
    """
    if not job.color_file.is_file():
        timeline.pop("color_hash", None)
        return
    doc = read_json(job.color_file)
    if not doc.get("enabled"):
        timeline.pop("color_hash", None)
        return
    digest = sha256_file(job.color_file)
    timeline["color_hash"] = digest
    folder = job.directory / "revisions"
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy2(job.color_file, folder / f"r{timeline['revision']:03d}.color.json")


def _commit(job: Job) -> Optional[int]:
    """Save the timeline as a new revision when colour is on (or was)."""
    from .storyboard import commit, require_applied
    from .timeline import validate_places

    timeline = read_json(job.timeline_file)
    doc = _read_doc(job)
    wanted = sha256_file(job.color_file) if doc and doc.get("enabled") else None
    if wanted is None and not timeline.get("color_hash"):
        return None
    if wanted is not None and timeline.get("color_hash") == wanted:
        return None
    require_applied(job)
    media = load_media(job.media_file)
    places = validate_places(read_json(job.places_file)) if job.places_file.is_file() else None
    current = load_timeline(job.timeline_file, media=media, places=places)
    commit(job, copy.deepcopy(current), media, places)
    return current["revision"] + 1


def _stale_reason(job: Job, timeline: dict, doc: Optional[dict]) -> Optional[str]:
    """Why this revision cannot be rendered with the current ``color.json``."""
    if doc is None or not doc.get("enabled"):
        if timeline.get("color_hash"):
            return "colour is off now but this revision was recorded with colour on; run 'color on' to record the change"
        return None
    recorded = timeline.get("color_hash")
    if not recorded:
        return "colour is on but this revision was recorded without it; run 'color on' to record the change"
    if recorded != sha256_file(job.color_file):
        return (f"color.json changed after revision {timeline.get('revision', 0)} was recorded; "
                "run 'color on' (or 'color off') to record the change as a new revision")
    return None


# ── frames and photos ────────────────────────────────────────────────────────

def _matrix_for(entry: dict, source: Path) -> str:
    info = decode.probe(source)
    hdr = info.get("hdr") or {}
    return cm.matrix_name(hdr.get("space"), int((info.get("size") or [0, 0])[1] or 0))


def _read_frame(path: Path, at: float, matrix: str, size: tuple[int, int], rotate: int = 0) -> np.ndarray:
    """One full-range RGB frame at ``at`` seconds, float64 0..1."""
    width, height = size
    vf = f"scale={width}:{height}:in_color_matrix={matrix}:flags=area,format=rgb48le"
    command = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, at):.6f}", "-i", str(path),
               "-frames:v", "1", "-vf", vf, "-f", "rawvideo", "pipe:1"]
    completed = subprocess.run(command, capture_output=True)
    wanted = width * height * 6
    if completed.returncode != 0 or len(completed.stdout) < wanted:
        tail = completed.stderr.decode("utf-8", "replace").strip().splitlines()[-2:]
        raise RoughCutError(f"could not read a frame of {Path(path).name} for the colour sheet: {' | '.join(tail) or 'no picture'}")
    frame = np.frombuffer(completed.stdout[:wanted], dtype="<u2").reshape(height, width, 3).astype(np.float64) / 65535
    if rotate:
        frame = np.rot90(frame, k=-(int(rotate) // 90))
    return frame


def _apply_cube_image(picture: Image.Image, cube: cm.Cube) -> Image.Image:
    """Apply a 3D cube to a Pillow image (trilinear, as Pillow's own 3D LUT filter)."""
    from PIL import ImageFilter

    # Pillow reads the table channels first, then the red axis, then green, then blue.
    table = cube.table.reshape(-1)  # already [blue, green, red, channel], red varies fastest
    if cube.size > 65:  # Pillow's table limit; 65 is the largest cube this tool bakes
        raise RoughCutError("Pillow cannot apply a cube larger than 65 points to a photo")
    lut = ImageFilter.Color3DLUT(cube.size, table.tolist(), channels=3)
    return picture.filter(lut)


def _photo_to_pixels(picture: Image.Image) -> np.ndarray:
    return np.asarray(picture, dtype=np.float64).reshape(-1, 3) / 255.0


def _pixels_to_photo(pixels: np.ndarray, size: tuple[int, int]) -> Image.Image:
    data = np.clip(pixels * 255 + 0.5, 0, 255).astype(np.uint8).reshape(size[1], size[0], 3)
    return Image.fromarray(data, "RGB")


# ── the colour document and its groups ───────────────────────────────────────

def _used_items(timeline: Optional[dict]) -> list[dict]:
    if not timeline:
        return []
    items = []
    for track in visible_tracks(timeline, "video"):
        items += [i for i in track.get("items", []) if i.get("media")]
    items += [i for i in timeline.get("rejected", []) if isinstance(i, dict) and i.get("media")]
    return items


def _used_media(timeline: Optional[dict], media_doc: dict) -> list[str]:
    if timeline:
        ids = []
        kept = {i["media"] for track in timeline["tracks"] for i in track.get("items", []) if i.get("media")}
        # Moving a pin deletes the map drawn for it, and only its row under Left out remains.
        gone = {e["id"] for e in media_doc["files"] if e.get("origin") == "map"} - kept
        for item in _used_items(timeline):
            for media_id in (item["media"], *(item.get("panels") or (item.get("item") or {}).get("panels") or [])):
                if media_id not in ids and media_id not in gone:
                    ids.append(media_id)
        return ids
    return [e["id"] for e in media_doc["files"] if e["kind"] in ("video", "photo")]


def _sample_times(item: Optional[dict], entry: dict, timeline: Optional[dict]) -> list[float]:
    if entry["kind"] == "photo":
        return [0.0]
    duration = float(parse_fraction(entry["duration"]))
    start, length = 0.0, duration
    if item is not None and timeline is not None and entry["kind"] == "video":
        rate = parse_rate(timeline["rate"])
        start = float(parse_fraction(item.get("in") or "0/1"))
        if item.get("frames") is not None:
            length = float(frames_to_seconds(item["frames"], rate))
        elif item.get("out") is not None:
            length = float(parse_fraction(item["out"])) - start
        else:
            length = duration - start
        length = min(length, max(0.0, duration - start))
    if length <= 0:
        return [max(0.0, min(duration - 0.05, start))]
    return [start + length * share for share in (0.25, 0.5, 0.75)]


def _converted_pixels(entry: dict, job: Job, job_doc: dict, group: dict, pixels: np.ndarray) -> np.ndarray:
    """Apply only the conversion of a group to pixels, for measuring and sheets."""
    convert = group.get("convert")
    if not convert:
        return pixels
    if convert in CONVERT_KINDS.values():
        return _conversion_step(convert)(pixels)
    if convert == "icc-to-rec709":
        return pixels  # already in sRGB
    cube = cm.read_cube(job.color_dir / convert)
    return cm.lut_step(cube)(pixels)


def _stats(pixels: np.ndarray) -> dict:
    luma = pixels @ cm.LUMA
    p5, p50, p95 = np.percentile(luma, [5, 50, 95])
    maximum = pixels.max(axis=1)
    minimum = pixels.min(axis=1)
    saturation = np.where(maximum > 1e-4, (maximum - minimum) / np.maximum(maximum, 1e-4), 0.0)
    red, blue = pixels[:, 0].mean(), pixels[:, 2].mean()
    warmth = float((red - blue) / max(red + blue, 1e-3))
    return {
        "luma": round(float(p50), 4),
        "contrast": round(float(p95 - p5), 4),
        "saturation": round(float(saturation.mean()), 4),
        "warmth": round(warmth, 4),
        "clip_hi": round(float((maximum >= 0.985).mean()), 4),
        "clip_lo": round(float((luma <= 0.02).mean()), 4),
    }


def _measure_media(entry: dict, job: Job, job_doc: dict, times: list[float], *, width: int = SAMPLE_WIDTH,
                   profile: bool = False) -> np.ndarray:
    """Pixels of one file at ``times`` (or one still for a photo), as recorded.

    A photo is measured in sRGB from its own colour profile when ``profile`` is
    true, because that is its converted state.
    """
    path = job.media_path(entry["path"], job_doc)
    if not path.is_file():
        raise RoughCutError(f"{entry['id']} is missing: {entry['path']}")
    if entry["kind"] == "photo":
        picture = load_photo(path, int(entry.get("rotate_fix") or 0), use_profile=profile)
        height = max(2, round(width * picture.height / picture.width / 2) * 2)
        small = picture.resize((width, height), Image.Resampling.BOX)
        return _photo_to_pixels(small)
    info = decode.probe(path)
    matrix = cm.matrix_name((info.get("hdr") or {}).get("space"), int(info["size"][1]))
    rotate = int(entry.get("rotate_fix") or 0)
    frames = []
    for at in times:
        display = decode.display_size(info)
        height = max(2, round(width * display[1] / display[0] / 2) * 2)
        frames.append(_read_frame(path, at, matrix, (width, height), rotate).reshape(-1, 3))
    return np.concatenate(frames)


def _group_measurements(doc: dict, job: Job, job_doc: dict, media_doc: dict, timeline: Optional[dict]) -> dict:
    """Per item and per group statistics after conversion, from the files themselves."""
    entries = media_index(media_doc)
    by_item: dict[str, dict] = {}
    used = _used_items(timeline)
    first_item: dict[str, dict] = {}
    for item in used:
        first_item.setdefault(item["media"], item)
    group_of_media: dict[str, str] = {}
    for group in doc["groups"]:
        for media_id in group.get("media", []):
            group_of_media[media_id] = group["id"]
    per_group: dict[str, list[np.ndarray]] = {}
    left_out = {i.get("id") for i in (timeline or {}).get("rejected", []) if isinstance(i, dict)}
    for item in used:
        entry = entries.get(item["media"])
        if entry is None or entry["kind"] not in ("video", "photo"):
            continue
        group = next((g for g in doc["groups"] if g["id"] == group_of_media.get(entry["id"])), None)
        if group is None:
            continue
        try:
            raw = _measure_media(entry, job, job_doc, _sample_times(item, entry, timeline),
                                 profile=entry["kind"] == "photo" and group.get("convert") == "icc-to-rec709")
        except RoughCutError:
            # Shots are often left out because they are damaged; that must not stop the plan.
            if item["id"] not in left_out:
                raise
            continue
        converted = _converted_pixels(entry, job, job_doc, group, raw)
        by_item[item["id"]] = {"group": group["id"], "kind": item.get("type") or "rejected", "stats": _stats(converted)}
        per_group.setdefault(group["id"], []).append(converted)
    # Media used in the timeline only for maps stay ungraded, so leave them out of the statistics.
    measured = {}
    for group in doc["groups"]:
        chunks = per_group.get(group["id"])
        if chunks:
            measured[group["id"]] = _stats(np.concatenate(chunks))
    return {"items": by_item, "groups": measured}


def _round(value: float, step: float) -> float:
    return round(round(value / step) * step, 6)


def _suggestions(doc: dict, measured: dict, timeline: Optional[dict], media_doc: dict) -> list[dict]:
    """Small, explainable balance and match suggestions.  Nothing is applied here."""
    suggestions: list[dict] = []
    group_stats = measured["groups"]
    items = measured["items"]
    entries = media_index(media_doc)
    # Log and HDR groups are measured only after their conversion is known.
    unconverted = {g["id"] for g in doc["groups"] if g.get("profile") in ("log", "hdr") and not g.get("convert")}
    # Balance: one group per camera and mode, against a log group when there is one.
    video_groups = [g for g in doc["groups"] if g["kind"] == "video" and g["id"] in group_stats and g["id"] not in unconverted]
    if len(video_groups) > 1:
        # The camera's own normal Rec.709 mode is the reference; a converted
        # log group is next best.
        reference = next((g for g in video_groups if g["profile"] == "normal"), None)
        if reference is None:
            reference = next((g for g in video_groups if g["profile"] == "log" and g.get("convert")), None)
        if reference is None:
            reference = max(video_groups, key=lambda g: sum(1 for m in items.values() if m["group"] == g["id"]))
        ref = group_stats[reference["id"]]
        for group in video_groups:
            if group is reference or group.get("trim"):
                continue
            stats = group_stats[group["id"]]
            trim: dict = {}
            sat_ratio = ref["saturation"] / max(stats["saturation"], 1e-3)
            if abs(sat_ratio - 1) >= 0.05:
                value = _round(float(np.clip(1 + 0.5 * (sat_ratio - 1), *cm.BALANCE_LIMITS["saturation"][:2])), 0.01)
                if value != 1:
                    trim["saturation"] = value
            con_ratio = ref["contrast"] / max(stats["contrast"], 1e-3)
            if abs(con_ratio - 1) >= 0.05:
                value = _round(float(np.clip(1 + 0.5 * (con_ratio - 1), *cm.BALANCE_LIMITS["contrast"][:2])), 0.01)
                if value != 1:
                    trim["contrast"] = value
            if trim:
                suggestions.append({
                    "kind": "balance", "group": group["id"], "trim": trim,
                    "reason": f"closer to {reference['id']} (saturation {stats['saturation']:.2f} vs {ref['saturation']:.2f}, "
                              f"contrast {stats['contrast']:.2f} vs {ref['contrast']:.2f})",
                })
    # Match: neighbouring shots inside one scene only.
    if timeline:
        main = main_track(timeline)
        rate = parse_rate(timeline["rate"])
        for scene in timeline.get("scenes", []):
            shots = [i for i in main["items"] if i.get("scene") == scene["id"] and i["id"] in items and i.get("media")
                     and entries.get(i["media"], {}).get("kind") == "video"
                     and items[i["id"]]["group"] not in unconverted]
            if len(shots) < 2:
                continue
            lumas = np.array([items[i["id"]]["stats"]["luma"] for i in shots])
            warms = np.array([items[i["id"]]["stats"]["warmth"] for i in shots])
            ref_luma = float(np.median(lumas))
            ref_warm = float(np.median(warms))
            for index, item in enumerate(shots):
                if item["id"] in doc.get("shots", {}):
                    continue
                stats = items[item["id"]]["stats"]
                change: dict = {}
                ev = math.log2((stats["luma"] + 0.02) / (ref_luma + 0.02))
                night = stats["luma"] < 0.12 and ref_luma > 0.22
                if not night and 0.08 <= abs(ev) <= 0.6:
                    value = _round(float(np.clip(-0.5 * ev, *cm.MATCH_LIMITS["exposure"][:2])), 0.05)
                    if value:
                        change["exposure"] = value
                warm_gap = stats["warmth"] - ref_warm
                sunset = max(stats["warmth"], ref_warm) > 0.12
                if not sunset and min(stats["luma"], ref_luma) > 0.15 and abs(warm_gap) >= 0.04:
                    value = _round(float(np.clip(-warm_gap * 100 * 0.5, *cm.MATCH_LIMITS["temperature"][:2])), 1.0)
                    if value:
                        change["temperature"] = value
                if change:
                    parts = []
                    if "exposure" in change:
                        parts.append(f"{ev:+.2f} stops from the scene's median brightness")
                    if "temperature" in change:
                        parts.append(f"white balance differs from the scene by {warm_gap * 100:+.0f}%")
                    suggestions.append({
                        "kind": "match", "item": item["id"], "scene": scene["id"], "values": change,
                        "reason": "; ".join(parts),
                        "from": frac_str(frames_to_seconds(item["at"], rate)),
                    })
    return suggestions


def _build_doc(job: Job, media_doc: dict, timeline: Optional[dict], existing: Optional[dict]) -> dict:
    """Group the media that the timeline uses, keeping settings the user already made."""
    doc = copy.deepcopy(existing) if existing else _empty_doc()
    doc.setdefault("look", None)
    doc.setdefault("shots", {})
    entries = media_index(media_doc)
    used_ids = _used_media(timeline, media_doc)
    old = {g["id"]: g for g in doc.get("groups", [])}
    buckets: dict[str, dict] = {}
    for media_id in used_ids:
        entry = entries.get(media_id)
        if entry is None or entry["kind"] not in ("video", "photo"):
            continue
        key, profile, mode, device = _group_for_entry(entry)
        bucket = buckets.setdefault(key, {"key": key, "profile": profile, "mode": mode, "device": device,
                                           "kind": entry["kind"], "media": []})
        bucket["media"].append(media_id)
    groups = []
    seen_ids: set[str] = set()
    for key, bucket in buckets.items():
        group_id = key
        suffix = 2
        while group_id in seen_ids:
            group_id = f"{key}-{suffix}"
            suffix += 1
        seen_ids.add(group_id)
        previous = old.get(group_id) or next((g for g in old.values() if g.get("key") == key), None)
        if previous and previous.get("key") == key:
            group = copy.deepcopy(previous)
            group["id"] = group_id
            group["media"] = bucket["media"]
        else:
            group = {"id": group_id, "key": key, "kind": bucket["kind"], "profile": bucket["profile"],
                     "mode": bucket["mode"], "device": bucket["device"], "convert": None, "trim": {},
                     "look_strength": 1.0, "maps": False, "media": bucket["media"]}
            if bucket["kind"] == "photo":
                group["profile"] = "photo"
                group["convert"] = "icc-to-rec709"
            elif bucket["profile"] == "hdr":
                entry = entries[bucket["media"][0]]
                path = job.media_path(entry["path"], job.load())
                kind = _hdr_transfer(decode.probe(path), bucket["mode"])
                group["convert"] = CONVERT_KINDS.get(kind) if kind else None
                if kind is None:
                    group["note"] = "HDR mode not recognised; shown as recorded"
            elif bucket["profile"] == "log":
                group["convert"] = None
                group["note"] = "needs the camera maker's LUT for this mode"
        groups.append(group)
    doc["groups"] = groups
    # Drop shots that are no longer on the timeline.
    used_items = {i["id"] for i in _used_items(timeline)} if timeline else None
    if used_items is not None:
        doc["shots"] = {k: v for k, v in doc.get("shots", {}).items() if k in used_items}
    return doc


# ── the grader: steps, cubes and the preview hook ────────────────────────────

@dataclass
class GradeSpec:
    item_id: str
    group_id: str
    kind: str  # "video", "photo", "map"
    convert: Optional[str]
    trim: dict
    look: Optional[dict]
    look_strength: float
    profile: str
    note: Optional[str]
    shot_ids: tuple = ()

    def signature(self) -> str:
        return json.dumps([MATH_VERSION, self.group_id, self.item_id if self.item_id in self.shot_ids else None,
                           self.kind, self.convert, self.trim, self.look, self.look_strength], sort_keys=True)


class Grader:
    """Decides what colour work each item needs and keeps one baked cube per result."""

    def __init__(self, job: Job, job_doc: dict, doc: dict, media: dict[str, dict], items: dict[str, dict],
                 timeline: Optional[dict] = None):
        self.job = job
        self.job_doc = job_doc
        self.doc = doc
        self.media = media
        self.items = items
        self.timeline = timeline
        self.groups = {g["id"]: g for g in doc.get("groups", [])}
        self._cubes: dict[str, tuple[Path, dict]] = {}
        self._specs: dict[tuple, Optional[GradeSpec]] = {}
        self._lock = threading.Lock()

    # which group an item belongs to
    def _group_of(self, item: dict, entry: dict) -> Optional[dict]:
        for group in self.groups.values():
            if entry["id"] in group.get("media", []):
                return group
        key, profile, _, _ = _group_for_entry(entry)
        for group in self.groups.values():
            if group.get("key") == key:
                return group
        return None

    def spec(self, item: dict, entry: dict) -> Optional[GradeSpec]:
        key = (item["id"], (entry or {}).get("id"))  # the photos of one collage can come from several cameras
        if key in self._specs:
            return self._specs[key]
        spec = self._make_spec(item, entry)
        self._specs[key] = spec
        return spec

    def _make_spec(self, item: dict, entry: dict) -> Optional[GradeSpec]:
        if item.get("type") == "title" or entry is None:
            return None
        group = self._group_of(item, entry)
        if group is None:
            return None
        if item.get("type") == "map" and not group.get("maps"):
            return None
        shot = self.doc.get("shots", {}).get(item["id"]) or {}
        trim = dict(group.get("trim") or {})
        for name in ("exposure", "temperature", "tint"):
            if name in shot and shot[name] is not None:
                trim[name] = shot[name]
        look = self.doc.get("look")
        strength = 0.0
        if look:
            strength = float(look.get("strength", 1.0)) * float(group.get("look_strength", 1.0))
            if shot.get("look_strength") is not None:
                strength *= float(shot["look_strength"])
        kind = "photo" if entry["kind"] == "photo" else ("map" if item.get("type") == "map" else "video")
        convert = group.get("convert")
        if kind == "photo" and convert != "icc-to-rec709":
            convert = "icc-to-rec709"
        note = None
        if group.get("profile") == "unknown" and not convert and not trim and not look:
            note = "colour profile unknown; shown as recorded"
        if group.get("profile") == "log" and not convert:
            note = "log clip shown without conversion"
        trim = {k: v for k, v in trim.items() if v is not None and v != (1.0 if k in ("saturation", "contrast") else 0.0)}
        return GradeSpec(item["id"], group["id"], kind, convert, trim,
                         look, round(strength, 4), group.get("profile", "normal"), note,
                         tuple(sorted(self.doc.get("shots", {}))))

    def steps(self, spec: GradeSpec) -> list:
        steps = []
        if spec.convert in CONVERT_KINDS.values():
            steps.append(_conversion_step(spec.convert))
        elif spec.convert and spec.convert != "icc-to-rec709":
            steps.append(cm.lut_step(cm.read_cube(self.job.color_dir / spec.convert)))
        if spec.trim:
            values = dict(spec.trim)
            steps.append(lambda rgb, v=values: cm.trim(rgb, v))
        if spec.look and spec.look_strength > 0:
            look_path = self.job.color_dir / spec.look["lut"]
            steps.append(cm.look_step(cm.read_cube(look_path), spec.look_strength))
        return steps

    def cube(self, spec: GradeSpec, pixels: Optional[np.ndarray] = None) -> Optional[tuple[Path, dict]]:
        """The baked cube for this spec, written once under ``color/cubes``."""
        if not spec.convert and not spec.trim and not (spec.look and spec.look_strength > 0):
            return None
        signature = spec.signature()
        with self._lock:
            if signature in self._cubes:
                return self._cubes[signature]
            name = f"{spec.group_id if not self.doc.get('shots', {}).get(spec.item_id) else spec.item_id}-{_short_hash(signature, 12)}"
            cube_path = self.job.color_dir / "cubes" / f"{name}.cube"
            info_path = cube_path.with_suffix(".json")
            if cube_path.is_file() and info_path.is_file():
                report = read_json(info_path)
                if report.get("signature") == signature:
                    self._cubes[signature] = (cube_path, report)
                    return self._cubes[signature]
            steps = self.steps(spec)
            function = cm.chain(steps)
            cube, report = cm.build_cube(function, pixels)
            cm.write_cube(cube_path, cube, f"trove-auto-cut {name}")
            report = {"signature": signature, "cube": cube_path.name, **report, "steps": _describe_spec(spec),
                      "created": utc_now()}
            write_json(info_path, report)
            self._cubes[signature] = (cube_path, report)
            return self._cubes[signature]

    # preview hook: Canvas.grade(item, entry, source) -> (filters, note)
    def __call__(self, item: dict, entry: dict, source: Path) -> tuple[tuple[str, ...], Optional[str]]:
        spec = self.spec(item, entry)
        if spec is None:
            return (), None
        baked = self.cube(spec)
        if baked is None:
            return (), spec.note
        cube_path, _ = baked
        info = decode.probe(source)
        matrix = cm.matrix_name((info.get("hdr") or {}).get("space"), int(info["size"][1]))
        path = color_probe.filter_value(str(cube_path))
        chain = (f"scale=in_color_matrix={matrix}:flags=bicubic,format=rgb48le,"
                 f"lut3d=file={path}:interp=tetrahedral,scale=out_color_matrix=bt709:out_range=tv,format=yuv420p10le")
        return (chain,), spec.note

    def needs_original(self, entry: dict) -> bool:
        """Graded video must be read from the original, never from a camera preview."""
        if entry.get("kind") != "video":
            return False
        for item in self.items.values():
            if item.get("media") == entry["id"] and self.spec(item, entry) is not None:
                return True
        return False

    def key(self, item: dict, entry: dict) -> list:
        spec = self.spec(item, entry)
        if spec is None:
            return []
        baked = self.cube(spec)
        return [str(baked[0]) if baked else None, spec.convert, spec.trim, spec.look_strength]

    def photo(self, item: dict, entry: dict, path: Path) -> Optional[Image.Image]:
        spec = self.spec(item, entry)
        if spec is None or entry.get("kind") != "photo":
            return None
        picture = load_photo(path, int(entry.get("rotate_fix") or 0))
        baked = self.cube(spec)
        if baked is not None:
            picture = _apply_cube_image(picture, cm.read_cube(baked[0]))
        return picture


def _describe_spec(spec: GradeSpec) -> list[str]:
    parts = []
    if spec.convert:
        parts.append(f"convert {spec.convert}")
    if spec.trim:
        parts.append("trim " + ", ".join(f"{k} {v:+g}" if k in ("exposure", "temperature", "tint") else f"{k} {v:g}"
                                         for k, v in sorted(spec.trim.items())))
    if spec.look:
        parts.append(f"look {spec.look.get('name') or Path(spec.look['lut']).stem} at {spec.look_strength:g}")
    return parts


def load_grader(job: Job, job_doc: dict, media_doc: dict, timeline: Optional[dict]) -> Optional[Grader]:
    """The grader for the current revision, or None when colour is off."""
    doc = _read_doc(job)
    if timeline is not None:
        reason = _stale_reason(job, timeline, doc)
        if reason:
            raise RoughCutError(reason)
    if doc is None or not doc.get("enabled"):
        return None
    from .timeline import items_by_id

    items = items_by_id(timeline) if timeline else {}
    return Grader(job, job_doc, doc, media_index(media_doc), items, timeline)


def attach_grade(canvas, timeline: dict) -> Optional[Grader]:
    """Give a preview or export canvas the colour step for this revision."""
    grader = load_grader(canvas.job, canvas.job_doc, {"files": list(canvas.media.values())}, timeline)
    if grader is None:
        return None
    canvas.grade = grader
    canvas.photo_grade = grader.photo
    return grader


# ── graded copies for other exporters ────────────────────────────────────────

def _source_id(path: Path) -> str:
    size = path.stat().st_size
    digest = hashlib.sha256(str(size).encode())
    with path.open("rb") as handle:
        digest.update(handle.read(1 << 20))
        if size > 1 << 21:
            handle.seek(-(1 << 20), 2)
        digest.update(handle.read(1 << 20))
    return digest.hexdigest()[:16]


def _run_engine(args: list[str], what: str) -> dict:
    script = sibling_script("trove-ffmpeg", "scripts/color.py")
    completed = subprocess.run([sys.executable, str(script), *args, "--overwrite", "--json-brief"],
                               capture_output=True, text=True)
    if completed.returncode != 0:
        tail = [line for line in (completed.stderr or completed.stdout).strip().splitlines() if line.strip()][-4:]
        raise RoughCutError(f"{what} failed in trove-ffmpeg/color.py: {' | '.join(tail) or 'no reason given'}")
    try:
        return json.loads(completed.stdout[completed.stdout.index("{"):])
    except ValueError:
        return {}


def _source_transfer(info: dict, entry: dict) -> Optional[str]:
    hdr = info.get("hdr") or {}
    if hdr.get("is_hdr"):
        return hdr.get("transfer") or "smpte2084"
    return None


def _entry_of(media: Any, item: dict) -> dict:
    if isinstance(media, dict) and "path" in media and "id" in media:
        return media
    files = media["files"] if isinstance(media, dict) and "files" in media else media
    for entry in files:
        if entry["id"] == item.get("media"):
            return entry
    raise RoughCutError(f"no media entry {item.get('media')!r} for item {item.get('id')!r}")


def graded_copy(job: Job, media: Any, item: dict, out_dir: Path, *, codec: str = "hevc", quality: int = 16) -> Path:
    """A frame-exact graded copy of the file behind ``item``, or the original when no grade applies.

    ``media`` is ``media.json``'s document (or a single media entry).  The copy
    is cached by the source content, the cube and the codec.  Other exporters
    (CapCut, Remotion) call this instead of building their own filter.
    """
    from .timeline import load_timeline

    job_doc = job.load()
    entry = _entry_of(media, item)
    original = job.media_path(entry["path"], job_doc)
    if not job.timeline_file.is_file():
        raise RoughCutError("graded_copy needs a timeline; run 'storyboard build' first")
    timeline = load_timeline(job.timeline_file)
    if not timeline.get("color_hash"):
        return original
    grader = load_grader(job, job_doc, {"files": [entry]}, timeline)
    if grader is None:
        return original
    spec = grader.spec(item, entry)
    if spec is None:
        return original
    baked = grader.cube(spec)
    if baked is None:
        return original
    cube_path = baked[0]
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cube_hash = _short_hash(signature_of(cube_path) + _source_id(original), 10)
    if entry["kind"] == "photo":
        out = out_dir / f"{entry['id']}-{cube_hash}-rgb.jpg"
        if out.is_file():
            return out
        picture = grader.photo(item, entry, original)
        if picture is None:
            return original
        partial = out.with_name(out.stem + ".part.jpg")
        picture.save(partial, quality=95)
        partial.replace(out)
        return out
    if codec not in ("hevc", "prores", "h264"):
        raise RoughCutError(f"graded_copy: unsupported codec {codec!r}; use hevc, prores or h264")
    extension = ".mov" if codec == "prores" else ".mp4"
    out = out_dir / f"{entry['id']}-{cube_hash}-{codec}{extension}"
    if out.is_file() and _frame_count(out) == _frame_count(original):
        return out
    info = decode.probe(original)
    partial = out.with_name(out.stem + ".part" + extension)
    args = [str(original), "--lut", str(cube_path), "-o", str(partial), "--codec", codec, "--quality", str(quality)]
    if codec in ("hevc", "prores"):
        args.append("--10bit")
    if _source_transfer(info, entry):
        args.append("--force")  # the cube already carries the HDR to Rec.709 conversion
    _run_engine(args, f"grading {entry['id']}")
    if _frame_count(partial) != _frame_count(original):
        partial.unlink(missing_ok=True)
        raise RoughCutError(f"graded copy of {entry['id']} does not have the same frame count as the original")
    partial.replace(out)
    return out


def signature_of(path: Path) -> str:
    return sha256_file(path)


def _frame_count(path: Path) -> int:
    from .picture import frame_count

    return frame_count(path)


# ── exports: cubes and a list of which goes where ────────────────────────────

def export_grade(
    job: Job, timeline: dict, media_doc: dict, out_dir: Path, target: str, *, skip: Iterable[str] = (),
) -> tuple[dict[str, dict], Optional[dict]]:
    """Write the cubes and a list for Resolve, Premiere or OTIO.  Photos become graded copies.

    Returns ``{item id: {"path", "source"}}`` for the photos, as
    ``export_otio.export_file`` takes them, and the report; the report is None
    when colour is off.  ``skip`` names items whose picture already has its
    colour, such as baked photos.
    """
    from .timeline import items_by_id

    job_doc = job.load()
    grader = load_grader(job, job_doc, media_doc, timeline)
    if grader is None:
        return {}, None
    out_dir = Path(out_dir)
    luts_dir = out_dir / "luts"
    luts_dir.mkdir(parents=True, exist_ok=True)
    entries = media_index(media_doc)
    items = {k: v for k, v in items_by_id(timeline).items() if v.get("media") in entries}
    stills: dict[str, dict] = {}
    finished: list[dict] = []
    pool: dict[str, dict] = {}
    clip_luts: list[dict] = []
    photos: list[dict] = []
    for item in items.values():
        entry = entries[item["media"]]
        spec = grader.spec(item, entry)
        if spec is None:
            continue
        if item["id"] in skip:
            finished.append({"item": item["id"], "media": entry["path"]})
            continue
        baked = grader.cube(spec)
        if baked is None:
            continue
        cube_path = baked[0]
        name = cube_path.name
        copied = luts_dir / name
        if not copied.is_file():
            copy_into(cube_path, copied)
        if entry["kind"] == "photo":
            original = job.media_path(entry["path"], job_doc)
            graded = graded_copy(job, media_doc, item, out_dir / "photos")
            if graded != original:
                stills[item["id"]] = {"path": str(graded), "source": entry["path"]}
                photos.append({"item": item["id"], "media": entry["id"], "copy": str(graded.relative_to(out_dir)),
                               "lut": f"luts/{name}", "original": entry["path"]})
            continue
        if grader.doc.get("shots", {}).get(item["id"]):
            clip_luts.append({"item": item["id"], "media": entry["path"], "group": spec.group_id, "lut": f"luts/{name}",
                              "from": item.get("in", "0/1"), "reason": "; ".join(_describe_spec(spec)) or "own correction"})
            continue
        bucket = pool.setdefault(spec.group_id, {"lut": f"luts/{name}", "cube": name, "group": spec.group_id, "clips": []})
        if entry["path"] not in bucket["clips"]:
            bucket["clips"].append(entry["path"])
    for row in clip_luts:
        row["replaces_media_pool"] = row["group"] in pool
    pool_list = [bucket for bucket in pool.values() if bucket["clips"]]
    report = {
        "schema": 1, "created": utc_now(), "revision": timeline.get("revision", 0), "color_hash": timeline.get("color_hash"),
        "target": target, "look": grader.doc.get("look"),
        "media_pool": pool_list, "clip_luts": clip_luts, "photos": photos, "already_graded": finished,
    }
    write_json(out_dir / "grade.json", report)
    lines = [
        f"# Colour for revision {report['revision']}",
        "",
        "The edit uses the original clips. Each cube combines the conversion, balance, match and look steps,",
        "so apply it once. Put the `.cube` files in Resolve's LUT folder (or point the LUT browser at `luts/`)",
        "and refresh the list.",
        "",
    ]
    if pool_list:
        lines += ["## Media Pool LUT", "",
                  "Select the clips below in the Media Pool and choose the 3D LUT. It covers the whole source.", ""]
        for bucket in pool_list:
            lines += [f"### `{bucket['lut']}` (group {bucket['group']})", ""]
            lines += [f"- `{clip}`" for clip in bucket["clips"]]
            lines.append("")
    if clip_luts:
        lines += ["## Shots with their own correction", "",
                  "Apply these to the timeline clip on the Color page, not the Media Pool.", ""]
        for row in clip_luts:
            replaces = " Replaces the Media Pool LUT for this clip." if row["replaces_media_pool"] else ""
            lines.append(f"- `{row['item']}` ({row['media']}, from {row['from']} s): `{row['lut']}` ({row['reason']}).{replaces}")
        lines.append("")
    if photos:
        lines += ["## Photos", "",
                  "These are graded copies with the colour profile already converted; link them in place of the originals.", ""]
        for row in photos:
            lines.append(f"- `{row['item']}` ({row['media']}): `{row['copy']}` (LUT `{row['lut']}`)")
        lines.append("")
    if finished:
        lines += ["## No LUT needed", "",
                  "These photos are video clips in the edit and already carry their colour.", ""]
        lines += [f"- `{row['item']}` ({row['media']})" for row in finished]
        lines.append("")
    if not (pool_list or clip_luts or photos or finished):
        lines += ["No clip needs grading in this revision.", ""]
    (out_dir / "grade.md").write_text("\n".join(lines), encoding="utf-8")
    return stills, report


# ── commands ─────────────────────────────────────────────────────────────────

def _load_context(job: Job) -> tuple[dict, dict, Optional[dict]]:
    job_doc = job.load()
    media_doc = load_media(job.media_file)
    timeline = load_timeline(job.timeline_file, media=media_doc) if job.timeline_file.is_file() else None
    return job_doc, media_doc, timeline


def _plan(job: Job, job_doc: dict, media_doc: dict, timeline: Optional[dict], *, save: bool = True) -> tuple[dict, dict, list[dict]]:
    existing = _read_doc(job)
    doc = _build_doc(job, media_doc, timeline, existing)
    measured = _group_measurements(doc, job, job_doc, media_doc, timeline)
    suggestions = _suggestions(doc, measured, timeline, media_doc)
    # A b-roll group that already has a strong grade takes less of a look.
    for group in doc["groups"]:
        kinds = [m["kind"] for m in measured["items"].values() if m["group"] == group["id"] and m["kind"] != "rejected"]
        stats = measured["groups"].get(group["id"])
        if kinds and all(k == "broll" for k in kinds) and stats and (stats["saturation"] >= 0.35 or stats["contrast"] >= 0.55):
            group["look_strength"] = 0.6
            group["note"] = "already strongly graded; the look is applied at 60%"
    if save:
        _write_doc(job, doc)
    return doc, measured, suggestions


def _plan_report(doc: dict, measured: dict, suggestions: list[dict], job: Job) -> dict:
    groups = []
    for group in doc["groups"]:
        stats = measured["groups"].get(group["id"])
        groups.append({
            "id": group["id"], "kind": group["kind"], "profile": group["profile"], "mode": group.get("mode") or None,
            "device": group.get("device") or None, "convert": group.get("convert"), "trim": group.get("trim") or {},
            "media": len(group.get("media", [])), "look_strength": group.get("look_strength", 1.0),
            "maps": bool(group.get("maps")), "measured": stats, **({"note": group["note"]} if group.get("note") else {}),
        })
    return {"command": "color", "action": "plan", "ok": True, "enabled": bool(doc.get("enabled")),
            "look": doc.get("look"), "groups": groups, "suggestions": suggestions}


def _need_doc(job: Job, job_doc: dict, media_doc: dict, timeline: Optional[dict]) -> dict:
    doc = _read_doc(job)
    if doc is None:
        doc, _, _ = _plan(job, job_doc, media_doc, timeline)
    return doc


def _action_plan(job: Job, args) -> dict:
    job_doc, media_doc, timeline = _load_context(job)
    doc, measured, suggestions = _plan(job, job_doc, media_doc, timeline)
    revision = _commit(job) if doc.get("enabled") else None
    report = _plan_report(doc, measured, suggestions, job)
    if revision:
        report["revision"] = revision
    return report


def _find_group(doc: dict, group_id: str) -> dict:
    for group in doc.get("groups", []):
        if group["id"] == group_id:
            return group
    known = ", ".join(g["id"] for g in doc.get("groups", [])) or "none"
    raise RoughCutError(f"no colour group {group_id!r}; groups are {known}")


def _store_lut(job: Job, path: str, folder: str) -> tuple[str, str]:
    source = color_probe.require_lut(path)
    if source.suffix.lower() != ".cube":
        raise RoughCutError(f"{source.name}: only a 3D .cube LUT can be combined with the other steps; export the LUT as .cube")
    digest = sha256_file(source)
    destination = job.color_dir / folder / f"{_slug(source.stem)}-{digest[:8]}.cube"
    if not destination.is_file():
        copy_into(source, destination)
    return _relative_to_color(job, destination), digest


def _values_from_args(args, limits: dict) -> dict:
    raw = {name: getattr(args, name, None) for name in limits}
    return cm.check_limits(raw, limits, "group balance" if limits is cm.BALANCE_LIMITS else "shot match")


def _apply_set(doc: dict, job: Job, args, job_doc: dict) -> tuple[dict, dict]:
    if args.item and args.group:
        raise RoughCutError("choose either --group (one camera and mode) or --item (one shot), not both")
    if not args.item and not args.group:
        raise RoughCutError("name a --group to balance, or an --item to match one shot")
    if args.item:
        shot = doc.get("shots", {}).get(args.item)
        group_id = args.group or (shot or {}).get("group")
        if not group_id:
            item = next((i for i in _used_items_from_doc(doc, job) if i["id"] == args.item), None)
            if item is None:
                raise RoughCutError(f"no item {args.item!r} with media in the timeline")
            entry = next((e for g in doc["groups"] for e in g.get("media", []) if e == item["media"]), None)
            if entry is None:
                raise RoughCutError(f"{args.item} is not in any colour group; run 'color plan' first")
            group_id = next(g["id"] for g in doc["groups"] if item["media"] in g.get("media", []))
        group = _find_group(doc, group_id)
        if args.lut:
            raise RoughCutError("--lut sets a conversion for a whole --group, not one shot")
        if args.saturation is not None or args.contrast is not None:
            raise RoughCutError("saturation and contrast belong to a group; a shot takes only exposure, temperature and tint")
        if args.reset:
            doc.get("shots", {}).pop(args.item, None)
            return {"item": args.item, "reset": True, "group": group["id"]}, group
        values = _values_from_args(args, cm.MATCH_LIMITS)
        if not values and not args.reason:
            raise RoughCutError("nothing to change: give --exposure, --temperature or --tint, or --reset")
        if values and not args.reason:
            raise RoughCutError("add --reason saying what this shot is matched to, e.g. --reason \"Darker than s013\"")
        entry = {"group": group["id"], **{k: v for k, v in values.items() if v is not None}}
        if args.reason:
            entry["reason"] = args.reason
        doc.setdefault("shots", {})[args.item] = entry
        return {"item": args.item, "group": group["id"], "values": {k: v for k, v in values.items() if v is not None},
                "reason": args.reason}, group
    group = _find_group(doc, args.group)
    if args.reset:
        group["trim"] = {}
        group["look_strength"] = 1.0
        return {"group": group["id"], "reset": True}, group
    changed: dict = {}
    if args.lut:
        profile = args.profile or group.get("profile")
        if profile not in ("log", "unknown"):
            raise RoughCutError(
                f"group {group['id']} is {profile} footage, and a log LUT must never be applied to it. "
                "If the camera recorded log in this mode, say so with --profile log."
            )
        rel, digest = _store_lut(job, args.lut, "luts")
        group["convert"] = rel
        group["lut_hash"] = digest
        group["profile"] = "log"
        group.pop("note", None)
        changed["lut"] = rel
    if args.profile:
        if args.profile == "log" and not group.get("convert"):
            raise RoughCutError("--profile log needs --lut FILE with the camera maker's LUT for this mode")
        if args.profile == "normal" and group.get("profile") in ("log", "unknown") and not args.lut:
            group["profile"] = "normal"
            group["convert"] = None
            changed["profile"] = "normal"
        elif args.profile == "log":
            group["profile"] = "log"
            changed["profile"] = "log"
    values = _values_from_args(args, cm.BALANCE_LIMITS)
    if values:
        trim = dict(group.get("trim") or {})
        for name, value in values.items():
            if value is None:
                trim.pop(name, None)
            else:
                trim[name] = value
        group["trim"] = trim
        changed["trim"] = trim
    if args.look_strength is not None:
        if not 0 <= args.look_strength <= 1:
            raise RoughCutError("--look-strength must be between 0 and 1")
        group["look_strength"] = float(args.look_strength)
        changed["look_strength"] = group["look_strength"]
    if args.maps is not None:
        group["maps"] = bool(args.maps)
        changed["maps"] = group["maps"]
    if not changed:
        raise RoughCutError("nothing to change: give --lut, --exposure, --temperature, --tint, --saturation, --contrast, --look-strength or --reset")
    return {"group": group["id"], **changed}, group


def _used_items_from_doc(doc: dict, job: Job) -> list[dict]:
    if not job.timeline_file.is_file():
        return []
    return _used_items(read_json(job.timeline_file))


def _action_set(job: Job, args) -> dict:
    job_doc, media_doc, timeline = _load_context(job)
    doc = _need_doc(job, job_doc, media_doc, timeline)
    from .storyboard import require_applied

    require_applied(job)
    summary, group = _apply_set(doc, job, args, job_doc)
    _write_doc(job, doc)
    revision = _commit(job)
    return {"command": "color", "action": "set", "ok": True, "changed": summary,
            "revision": revision if revision is not None else (timeline or {}).get("revision")}


def _action_on(job: Job, args) -> dict:
    job_doc, media_doc, timeline = _load_context(job)
    doc, measured, _ = _plan(job, job_doc, media_doc, timeline)
    missing = []
    for group in doc["groups"]:
        if group["kind"] != "video" or not group.get("media"):
            continue
        if group.get("profile") == "log" and not group.get("convert"):
            mode = group.get("mode") or "log"
            missing.append(f"{group['id']} ({mode})")
    if missing:
        raise RoughCutError(
            "These groups are log footage with no LUT: " + ", ".join(missing) + ". "
            "Get the camera maker's LUT for each mode (Trove ships no camera maker's LUTs), then run "
            "'color set --group GROUP --lut FILE' for each one, and 'color on' again."
        )
    doc["enabled"] = True
    _write_doc(job, doc)
    revision = _commit(job)
    unknown = [g["id"] for g in doc["groups"] if g.get("profile") == "unknown" and not g.get("convert") and not g.get("trim")]
    return {"command": "color", "action": "on", "ok": True, "revision": revision,
            "groups": len(doc["groups"]), "look": doc.get("look"),
            **({"shown_as_recorded": unknown} if unknown else {})}


def _action_off(job: Job, args) -> dict:
    job_doc, media_doc, timeline = _load_context(job)
    doc = _read_doc(job)
    if doc is None:
        raise RoughCutError("colour is not set up in this job; nothing to turn off")
    doc["enabled"] = False
    _write_doc(job, doc)
    revision = _commit(job)
    return {"command": "color", "action": "off", "ok": True, "revision": revision,
            "next": "previews and exports now match the cut without grading"}


# ── sample looks and approval sheets ─────────────────────────────────────────

def _look_cubes(job: Job) -> dict[str, Path]:
    """The sample looks, generated or copied from Trove's own assets.  Never camera makers' LUTs."""
    folder = job.color_dir / "looks"
    folder.mkdir(parents=True, exist_ok=True)
    cubes: dict[str, Path] = {}
    asset = sibling_script("trove-broll-ingest", f"assets/luts/{STARTING_LOOK}")
    destination = folder / f"soft-film-{sha256_file(asset)[:8]}.cube"
    if not destination.is_file():
        copy_into(asset, destination)
    cubes["soft-film"] = destination
    for name, function in cm.LOOKS.items():
        signature = f"{MATH_VERSION}:{name}"
        path = folder / f"{name}-{_short_hash(signature, 8)}.cube"
        if not path.is_file():
            cube, report = cm.build_cube(function)
            cm.write_cube(path, cube, f"trove-auto-cut look {name}")
            write_json(path.with_suffix(".json"), {"look": name, **report, "created": utc_now()})
        cubes[name] = path
    return cubes


def _item_label(item: dict, entry: dict) -> str:
    profile = "photo" if entry["kind"] == "photo" else entry.get("color", {}).get("profile", entry["kind"])
    return f"{item['id']}  {entry['path']}  ({profile})"


def _pick_samples(grader: Grader, timeline: dict, media_doc: dict, wanted: list[str]) -> list[tuple[dict, dict]]:
    entries = media_index(media_doc)
    items = [i for i in main_track(timeline)["items"] if i.get("media") in entries]
    overlays = [i for t in timeline["tracks"] if t.get("role") == "overlay" for i in t["items"] if i.get("media") in entries]
    chosen: list[tuple[dict, dict]] = []
    seen: set[str] = set()
    for item_id in wanted:
        item = next((i for i in items + overlays if i["id"] == item_id), None)
        if item is None:
            raise RoughCutError(f"no item {item_id!r} with media in the timeline")
        chosen.append((item, entries[item["media"]]))
        seen.add(item_id)
    kinds: dict[str, tuple[dict, dict]] = {}
    for item in items + overlays:
        entry = entries[item["media"]]
        profile = (entry.get("color") or {}).get("profile", entry["kind"])
        label = "broll" if item.get("type") == "broll" else "photo" if entry["kind"] == "photo" else profile
        kinds.setdefault(label, (item, entry))
    for label in ("log", "hdr", "normal", "photo", "broll"):
        if label in kinds and kinds[label][0]["id"] not in seen:
            chosen.append(kinds[label])
            seen.add(kinds[label][0]["id"])
    if not chosen:
        raise RoughCutError("the timeline has no footage to show in look samples; run 'storyboard build' first")
    return chosen


def _row_pixels(item: dict, entry: dict, grader: Grader, timeline: dict, size: tuple[int, int]) -> np.ndarray:
    """Recorded RGB pixels for an item, scaled to ``size``."""
    job = grader.job
    path = job.media_path(entry["path"], grader.job_doc)
    if entry["kind"] == "photo":
        picture = load_photo(path, int(entry.get("rotate_fix") or 0))
        return _photo_to_pixels(picture.resize(size, Image.Resampling.LANCZOS)).reshape(size[1], size[0], 3)
    rate = parse_rate(timeline["rate"])
    start = float(parse_fraction(item.get("in") or "0/1"))
    length = float(frames_to_seconds(item["frames"], rate))
    at = start + length / 2
    info = decode.probe(path)
    matrix = cm.matrix_name((info.get("hdr") or {}).get("space"), int(info["size"][1]))
    return _read_frame(path, at, matrix, size, int(entry.get("rotate_fix") or 0))


def _to_photo(pixels: np.ndarray, size: tuple[int, int]) -> Image.Image:
    return _pixels_to_photo(pixels, size)


def _sheet_image(picture: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Fit a picture into a sheet cell without stretching it."""
    fitted = ImageOps.contain(picture, size, Image.Resampling.LANCZOS)
    cell = Image.new("RGB", size, (16, 16, 18))
    cell.paste(fitted, ((size[0] - fitted.width) // 2, (size[1] - fitted.height) // 2))
    return cell


def _skin_check(converted: np.ndarray, final: np.ndarray) -> Optional[dict]:
    """How skin-like pixels shift in hue and chroma between converted and final."""
    def chroma(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        luma = rgb @ cm.LUMA
        cb = (rgb[:, 2] - luma) / 1.8556
        cr = (rgb[:, 0] - luma) / 1.5748
        return luma, cb, cr

    luma, cb, cr = chroma(converted)
    mask = (cr > 0.04) & (cr < 0.25) & (cb > -0.10) & (cb < 0.05) & (luma > 0.15) & (luma < 0.95)
    share = float(mask.mean())
    if share < 0.005:
        return None
    _, cb2, cr2 = chroma(final)
    hue_before = np.degrees(np.arctan2(cr[mask], cb[mask]))
    hue_after = np.degrees(np.arctan2(cr2[mask], cb2[mask]))
    shift = np.degrees(np.angle(np.exp(1j * np.radians(hue_after - hue_before)).mean()))
    chroma_before = float(np.hypot(cb[mask], cr[mask]).mean())
    chroma_after = float(np.hypot(cb2[mask], cr2[mask]).mean())
    return {
        "share": round(share, 4),
        "hue_shift_deg": round(float(shift), 1),
        "chroma_before": round(chroma_before, 4),
        "chroma_after": round(chroma_after, 4),
        "chroma_ratio": round(chroma_after / max(chroma_before, 1e-6), 3),
    }


def _row_checks(converted: np.ndarray, final: np.ndarray) -> dict:
    def clipping(rgb: np.ndarray) -> dict:
        luma = rgb @ cm.LUMA
        return {
            "clip_hi": round(float((rgb.max(axis=1) >= 0.985).mean()), 4),
            "crushed": round(float((luma <= 0.02).mean()), 4),
        }

    before, after = clipping(converted), clipping(final)
    return {
        "converted": before, "final": after,
        "clip_hi_change": round(after["clip_hi"] - before["clip_hi"], 4),
        "crushed_change": round(after["crushed"] - before["crushed"], 4),
        "skin": _skin_check(converted, final),
    }


def _action_look(job: Job, args) -> dict:
    job_doc, media_doc, timeline = _load_context(job)
    if timeline is None:
        raise RoughCutError("no timeline yet; run 'storyboard build' first")
    from .storyboard import require_applied

    require_applied(job)
    doc = _need_doc(job, job_doc, media_doc, timeline)
    if args.pick is not None:
        picked = args.pick.strip()
        if picked.lower() in ("none", "off", "no", "no-look"):
            doc["look"] = None
            changed = "none"
        else:
            cubes = _look_cubes(job)
            source = Path(picked).expanduser()
            if picked in cubes:
                path, name = cubes[picked], picked
                rel, digest = _relative_to_color(job, path), sha256_file(path)
            elif source.is_file():
                path = source
                name = source.stem
                rel, digest = _store_lut(job, str(path), "looks")
            else:
                known = ", ".join([*cubes, "none"])
                raise RoughCutError(f"unknown look {picked!r}; choose one of {known}, or give a path to a .cube file")
            strength = 1.0 if args.strength is None else float(args.strength)
            if not 0 <= strength <= 1:
                raise RoughCutError("--strength must be between 0 and 1")
            doc["look"] = {"name": name, "lut": rel, "lut_hash": digest, "strength": strength}
            changed = name
        _write_doc(job, doc)
        revision = _commit(job)
        return {"command": "color", "action": "look", "ok": True, "picked": changed, "look": doc.get("look"),
                "enabled": bool(doc.get("enabled")), "revision": revision}
    # Render samples: no look and each sample look, on the user's own frames.
    grader = Grader(job, job_doc, doc, media_index(media_doc), {}, timeline)
    grader.doc = {**doc, "look": None}
    looks = _look_cubes(job)
    chosen = _pick_samples(grader, timeline, media_doc, list(getattr(args, "samples", None) or []))
    strips = []
    for item, entry in chosen:
        pixels = _row_pixels(item, entry, grader, timeline, SHEET_SIZE)
        spec = grader.spec(item, entry)
        base = cm.chain(grader.steps(spec))(pixels.reshape(-1, 3)).reshape(pixels.shape) if spec and grader.steps(spec) else pixels
        strip = Strip(item["id"], f"{_item_label(item, entry)}  [samples only, nothing applied]")
        strip.cells.append(("no look", to_image(np.clip(base * 255 + 0.5, 0, 255).astype(np.uint8)), None))
        strength = float(doc.get("look", {}).get("strength", 1.0)) if doc.get("look") else 1.0
        group_strength = 1.0
        if spec is not None:
            group = grader.groups.get(spec.group_id) or {}
            group_strength = float(group.get("look_strength", 1.0))
        used = round(strength * group_strength, 2)
        for name in SAMPLE_LOOKS:
            look_cube = cm.read_cube(looks[name])
            look_step = cm.look_step(look_cube, used)
            final = look_step(base.reshape(-1, 3)).reshape(pixels.shape)
            strip.cells.append((f"{name} {round(used * 100)}%", to_image(np.clip(final * 255 + 0.5, 0, 255).astype(np.uint8)), None))
        strips.append(strip)
    where = write_sheets(strips, job.sheets_dir, "color-looks", columns=1 + len(SAMPLE_LOOKS))
    sheets = sorted({name for places in where.values() for name, _, _ in places})
    return {"command": "color", "action": "look", "ok": True, "samples": SAMPLE_LOOKS, "looks": list(SAMPLE_LOOKS),
            "items": [item["id"] for item, _ in chosen], "sheets": sheets,
            "next": "Read the sheet, then pick with 'color look --pick NAME --strength 0.6' (or --pick none, or a path to a .cube). Nothing is applied until you pick."}


def _action_sheet(job: Job, args) -> dict:
    job_doc, media_doc, timeline = _load_context(job)
    if timeline is None:
        raise RoughCutError("no timeline yet; run 'storyboard build' first")
    doc = _need_doc(job, job_doc, media_doc, timeline)
    entries = media_index(media_doc)
    grader = Grader(job, job_doc, doc, entries, {}, timeline)
    main = main_track(timeline)["items"]
    # One row per scene and source group, plus each shot with its own correction.
    rows: list[tuple[str, dict, dict]] = []
    seen: set[tuple] = set()
    scenes = timeline.get("scenes", [])
    for scene in scenes:
        here = [i for i in main if i.get("scene") == scene["id"] and i.get("media") in entries]
        groups_here: list[str] = []
        for item in here:
            spec = grader.spec(item, entries[item["media"]])
            gid = spec.group_id if spec else "ungraded"
            if gid not in groups_here:
                groups_here.append(gid)
        for gid in groups_here:
            pick = max((i for i in here if ((grader.spec(i, entries[i["media"]]).group_id if grader.spec(i, entries[i["media"]]) else "ungraded") == gid)),
                       key=lambda i: i["frames"])
            if ("scene", scene["id"], gid) not in seen:
                seen.add(("scene", scene["id"], gid))
                rows.append((f"{scene['id']} {gid}", pick, entries[pick["media"]]))
    for item in main:
        if item["id"] in doc.get("shots", {}) and item.get("media") in entries:
            if ("shot", item["id"]) not in seen:
                seen.add(("shot", item["id"]))
                rows.append((f"match {item['id']}", item, entries[item["media"]]))
    if not rows:
        raise RoughCutError("the timeline has no footage to show; run 'storyboard build' first")
    strips = []
    report_rows = []
    for label, item, entry in rows:
        spec = grader.spec(item, entry)
        pixels = _row_pixels(item, entry, grader, timeline, SHEET_SIZE)
        recorded = pixels
        if entry["kind"] == "photo":
            path = job.media_path(entry["path"], job_doc)
            converted_picture = load_photo(path, int(entry.get("rotate_fix") or 0))
            recorded_picture = load_photo(path, int(entry.get("rotate_fix") or 0), use_profile=False)
            recorded = _photo_to_pixels(recorded_picture.resize(SHEET_SIZE, Image.Resampling.LANCZOS)).reshape(pixels.shape)
            converted = _photo_to_pixels(converted_picture.resize(SHEET_SIZE, Image.Resampling.LANCZOS)).reshape(pixels.shape)
        else:
            conversion = _split_steps(grader, spec)[0] if spec else []
            converted = cm.chain(conversion)(pixels.reshape(-1, 3)).reshape(pixels.shape) if conversion else pixels
        flat = converted.reshape(-1, 3)
        # matched: the trims without the look.  final: the one baked cube, which
        # includes the conversion, so a video is fed its recorded pixels; a
        # photo is fed its sRGB pixels because the cube has no ICC step.
        source_flat = flat if entry["kind"] == "photo" else pixels.reshape(-1, 3)
        if spec is not None:
            trim_only = _split_steps(grader, spec)[1]
            matched = cm.chain(trim_only)(flat).reshape(pixels.shape) if trim_only else converted
            baked = grader.cube(spec)
            if baked is not None:
                final_flat = cm.read_cube(baked[0])(source_flat)
                final = final_flat.reshape(pixels.shape)
                error = float(np.abs(final_flat - cm.chain(grader.steps(spec))(source_flat)).max() * 255)
            else:
                final = matched
                error = 0.0
        else:
            matched = final = converted
            error = 0.0
        checks = _row_checks(converted.reshape(-1, 3), final.reshape(-1, 3))
        checks["combined_lut_max_error_255"] = round(error, 2)
        strip = Strip(item["id"], f"{label}  {_item_label(item, entry)}")
        for name, picture in (("recorded", recorded), ("converted", converted), ("matched", matched), ("final", final)):
            strip.cells.append((name, to_image(np.clip(picture * 255 + 0.5, 0, 255).astype(np.uint8)), None))
        strips.append(strip)
        report_rows.append({"row": label, "item": item["id"], "media": entry["id"], "group": spec.group_id if spec else None,
                            "checks": checks, "cube": grader.cube(spec)[1] if spec and grader.cube(spec) else None})
    where = write_sheets(strips, job.sheets_dir, "color-approval", columns=4)
    sheets = sorted({name for places in where.values() for name, _, _ in places})
    problems = []
    for row in report_rows:
        checks = row["checks"]
        if checks["clip_hi_change"] > 0.02:
            problems.append(f"{row['row']}: clipping grows by {checks['clip_hi_change'] * 100:.1f}% of the frame")
        if checks["crushed_change"] > 0.02:
            problems.append(f"{row['row']}: crushed shadows grow by {checks['crushed_change'] * 100:.1f}% of the frame")
        skin = checks["skin"]
        if skin and (abs(skin["hue_shift_deg"]) > 8 or abs(skin["chroma_ratio"] - 1) > 0.2):
            problems.append(f"{row['row']}: skin hue shifts {skin['hue_shift_deg']:+.1f} deg and chroma x{skin['chroma_ratio']:.2f}")
    return {"command": "color", "action": "sheet", "ok": True, "sheets": sheets, "rows": report_rows,
            "problems": problems, "enabled": bool(doc.get("enabled"))}


def _split_steps(grader: Grader, spec: GradeSpec) -> tuple[list, list]:
    """The conversion step and the trim step, each as a list that may be empty."""
    conversion, trim = [], []
    if spec.convert in CONVERT_KINDS.values():
        conversion.append(_conversion_step(spec.convert))
    elif spec.convert and spec.convert != "icc-to-rec709":
        conversion.append(cm.lut_step(cm.read_cube(grader.job.color_dir / spec.convert)))
    if spec.trim:
        values = dict(spec.trim)
        trim.append(lambda rgb, v=values: cm.trim(rgb, v))
    return conversion, trim


def run_color_command(args) -> dict:
    job = job_from_args(args)
    action = args.action
    if action == "plan":
        return _action_plan(job, args)
    if action == "set":
        return _action_set(job, args)
    if action == "on":
        return _action_on(job, args)
    if action == "off":
        return _action_off(job, args)
    if action == "look":
        return _action_look(job, args)
    if action == "sheet":
        return _action_sheet(job, args)
    raise RoughCutError(f"unknown colour action {action!r}")
