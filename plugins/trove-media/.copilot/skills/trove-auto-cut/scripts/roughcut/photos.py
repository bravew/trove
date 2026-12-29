"""Photos: bursts, suggested treatments, snapshots and baked clips.

``picture.py`` draws every photo, so a baked clip and the preview are the same
picture.  Exporters call :func:`bake_photo`.  Nothing here drops a photo: a
burst only gets a suggestion.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import Iterator, Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from . import decode
from .common import Job, RoughCutError, frames_to_seconds, job_from_args, parse_fraction, parse_rate, read_json, write_json
from .grouping import GALLERY_UPTO, SOFT
from .layout import show_photos
from .metadata import _register_heif
from .picture import SDR, Segment, layer_over, move_box, render_segment, rgb_to_yuv
from .formats import Space, upright_size
from .preview import film_canvas, output_size
from .sheets import Strip, to_image, write_sheets
from .timeline import (
    GROUPS,
    PHOTO_MOVES,
    PHOTO_TREATMENTS,
    find_item,
    items_by_id,
    iter_items,
    load_media,
    load_timeline,
    main_track,
    media_index,
    shown_media,
)
from .transitions import mix, zoomed

BAKED_DIR = "baked"
MOMENT_GAP_S = 600  # photos further apart than this are separate moments
BURST_GAP_S = 3
DUPLICATE_GAP_S = 60
BURST_ALIKE = 0.75  # picture likeness needed within a few seconds
DUPLICATE_ALIKE = 0.92  # and within a minute
UNTIMED_ALIKE = 0.97  # and when there is no capture time
CLIP_FROM = 3
COLLAGE_UPTO = 4  # more photos than this in one picture are hard to take in
CLOSE_CALL = 0.1  # sharpness this near the best needs a person to look
WIDE = 2.2
# A photo file an editor shows the same way we do, when it also fits the frame.
PLAIN_SUFFIXES = (".jpg", ".jpeg", ".png")


# ── snapshot ─────────────────────────────────────────────────────────────────

def _print_card(photo: Image.Image, size: tuple[int, int]) -> tuple[Image.Image, int]:
    """The photo with a white border, and the border's width."""
    border = max(4, round(min(size) * 0.018))
    picture = ImageOps.contain(photo, (round(size[0] * 0.76), round(size[1] * 0.76)), Image.Resampling.LANCZOS)
    card = Image.new("RGBA", (picture.width + 2 * border, picture.height + 2 * border), (245, 245, 245, 255))
    card.paste(picture, (border, border))
    return card, border


def _print_layer(card: Image.Image, border: int, size: tuple[int, int], scale: float) -> Image.Image:
    if scale != 1:
        card = card.resize((round(card.width * scale), round(card.height * scale)), Image.Resampling.BICUBIC)
    left, top = (size[0] - card.width) // 2, (size[1] - card.height) // 2
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rectangle(
        [left + border // 2, top + border, left + card.width + border // 2, top + card.height + border], fill=(0, 0, 0, 150))
    layer = layer.filter(ImageFilter.GaussianBlur(border))
    layer.alpha_composite(card, (max(0, left), max(0, top)))
    return layer


def _dim(frame: np.ndarray, size: tuple[int, int], keep: float) -> np.ndarray:
    middle = np.full(frame.shape, 128, dtype=np.float32)
    middle[: size[0] * size[1]] = 16
    if frame.dtype == np.uint16:
        middle *= 4
    return (middle + (frame - middle) * keep).round().astype(frame.dtype)


def snapshot_frames(
    photo: Image.Image, under: Optional[np.ndarray], size: tuple[int, int], item: dict, first: int, count: int, rate: Fraction,
    space: Space = SDR,
) -> Iterator[np.ndarray]:
    """A flash, then the photo lands as a print on the held picture of the clip.

    ``under`` is that held frame.  Without one, a blurred copy of the photo is
    used.  Frames before the item show the held picture, for a dissolve.
    """
    if under is None:
        small = photo.resize((max(2, size[0] // 8), max(2, size[1] // 8)), Image.Resampling.BILINEAR)
        under = rgb_to_yuv(small.filter(ImageFilter.GaussianBlur(max(2, size[1] // 200))).resize(size, Image.Resampling.BICUBIC), space)
    flash = max(2, round(rate / 5))
    land = max(flash, round(rate * 2 / 5))
    white = rgb_to_yuv(Image.new("RGB", size, "white"), space)
    card, border = _print_card(photo, size)
    move = item.get("move") or "none"
    last = max(1, item["frames"] - 1)
    settled = None
    for index in range(first, first + count):
        if index < 0:
            yield under
            continue
        if index >= land and settled is not None:
            frame = settled
        else:
            eased = 1 - (1 - min(1.0, index / land)) ** 3
            frame = layer_over(_print_layer(card, border, size, 1 + 0.15 * (1 - eased)), space)(_dim(under, size, 1 - 0.5 * eased))
            if index >= land:
                settled = frame
            if index < flash:
                frame = mix(frame, white, 0.95 * (1 - index / flash))
        if move != "none":
            frame = zoomed(frame, size, move_box(move, min(1.0, index / last), size))
        yield frame


# ── baked clips ──────────────────────────────────────────────────────────────

def bake_photo(
    job: Job, timeline: dict, item: dict | str, media: dict, out_dir: Path,
    *, head: int = 0, tail: int = 0, size: Optional[tuple[int, int]] = None,
) -> Path:
    """Render one photo item as a silent clip in the film's format and return its path.

    ``item`` is the timeline item or its id and ``media`` the media.json
    document.  The clip has exactly ``head + item["frames"] + tail`` frames at
    the timeline's rate and size (or ``size``).  Frame ``head`` is the item's
    first frame; ``head`` and ``tail`` are spare frames for a dissolve, see
    :func:`dissolve_handles`.  The file name holds a key of everything that
    decides the picture, so an unchanged photo is not rendered again.
    """
    item = items_by_id(timeline)[item] if isinstance(item, str) else item
    if item.get("type") != "photo":
        raise RoughCutError(f"{item.get('id')} is not a photo")
    size = size or output_size(timeline, None)
    canvas, _ = film_canvas(job, timeline, media, size)
    canvas.items[item["id"]] = item
    canvas.photos(item)  # stops on a missing file
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    segment = Segment(item["at"] - head, head + item["frames"] + tail, item["id"])
    path, _ = render_segment(canvas, segment, out_dir, prefix=f"{item['id']}-")
    return path


def dissolve_handles(timeline: dict, item_id: str) -> tuple[int, int]:
    """``(head, tail)``: frames a clip needs beyond its range for the dissolves on it."""
    track, item = find_item(timeline, item_id)
    items = sorted(track["items"], key=lambda entry: entry["at"])
    index = items.index(item)

    def half(entry: Optional[dict]) -> int:
        transition = (entry or {}).get("transition") or {}
        return (transition.get("frames", 0) + 1) // 2 if transition.get("kind") == "dissolve" else 0

    return half(item), half(items[index + 1] if index + 1 < len(items) else None)


def needs_bake(path: Path, item: dict, entry: dict, size: tuple[int, int]) -> bool:
    """False only when an editor would show the plain still as the preview does."""
    if (item.get("move") or "none") != "none" or item.get("treatment") in ("snapshot", *GROUPS) or entry.get("rotate_fix"):
        return True
    if path.suffix.lower() not in PLAIN_SUFFIXES:
        return True
    _register_heif()
    try:
        with Image.open(path) as image:
            turned = image.getexif().get(0x0112, 1) not in (0, 1)
            width, height = image.size
    except (OSError, ValueError) as exc:
        raise RoughCutError(f"could not read the photo {path.name}: {exc}") from exc
    wanted = size[0] / size[1]
    return turned or abs(width / height - wanted) > wanted * 0.005


def bake_for_export(job: Job, timeline: dict, media: dict) -> dict[str, dict]:
    """Clips for every photo an editor could not show as the preview does.

    Returns ``{item id: {"path", "head", "frames", "source"}}`` for
    ``export_otio.export_file``.
    """
    entries, job_doc = media_index(media), job.load()
    size = output_size(timeline, None)
    wanted = []
    for _, item in iter_items(timeline):
        if item["type"] != "photo":
            continue
        for entry in (entries[media_id] for media_id in reversed(shown_media(item))):
            path = job.media_path(entry["path"], job_doc)
            if not path.is_file():
                raise RoughCutError(f"{entry['id']} is missing: {entry['path']}")
        if needs_bake(path, item, entry, size):
            wanted.append((item, entry))

    def one(pair: tuple[dict, dict]) -> tuple[str, dict]:
        item, entry = pair
        head, tail = dissolve_handles(timeline, item["id"])
        path = bake_photo(job, timeline, item, media, job.directory / BAKED_DIR, head=head, tail=tail)
        return item["id"], {"path": str(path), "head": head, "frames": head + item["frames"] + tail, "source": entry["path"]}

    with ThreadPoolExecutor(2) as pool:
        return dict(pool.map(one, wanted))


# ── looking at the photos ────────────────────────────────────────────────────

def capture_time(entry: dict) -> tuple[Optional[datetime], Optional[datetime]]:
    """``(UTC, wall clock)``; either may be unknown."""
    captured = entry.get("captured") or {}

    def read(text: Optional[str]) -> Optional[datetime]:
        if not text:
            return None
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            return None

    return read(captured.get("utc")), read(captured.get("local"))


def seconds_between(earlier: dict, later: dict) -> Optional[float]:
    """Seconds from one file's capture to another's, when their clocks can be compared."""
    for a, b in zip(capture_time(earlier), capture_time(later)):
        if a is not None and b is not None:
            return (b - a).total_seconds()
    return None


def _order(entry: dict) -> tuple:
    utc, wall = capture_time(entry)
    when = utc or wall
    return (when is None, when or datetime.min, entry["path"])


def sharpness(picture: Image.Image) -> float:
    """Variance of the Laplacian.  Compare it only between near-equal pictures."""
    grey = picture.convert("L")
    grey.thumbnail((1024, 1024))
    g = np.asarray(grey, dtype=np.float32)
    edges = g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:] - 4 * g[1:-1, 1:-1]
    return float(edges.var()) if edges.size else 0.0


def likeness(a: np.ndarray, b: np.ndarray) -> float:
    """1 for the same picture, near 0 for unrelated ones, whatever the exposure."""
    x, y = a - a.mean(), b - b.mean()
    spread = float(np.sqrt((x * x).sum() * (y * y).sum()))
    if min(a.std(), b.std()) < 4:  # a flat picture has no pattern to compare
        return max(0.0, 1 - float(np.abs(a - b).mean()) / 32) if max(a.std(), b.std()) < 4 else 0.0
    return float((x * y).sum() / spread)


def measure(job: Job, job_doc: dict, entry: dict) -> dict:
    """What the choices need: displayed size, sharpness, a signature and a thumbnail."""
    _register_heif()
    with Image.open(job.media_path(entry["path"], job_doc)) as image:
        width, height = image.size
        if image.getexif().get(0x0112, 1) in (5, 6, 7, 8):
            width, height = height, width
        image.draft("RGB", (1024, 1024))
        picture = ImageOps.exif_transpose(image).convert("RGB")
    picture.thumbnail((1024, 1024))
    turn = int(entry.get("rotate_fix") or 0)
    if turn:
        picture = picture.rotate(-turn, expand=True)
        if turn % 180:
            width, height = height, width
    thumb = picture.copy()
    thumb.thumbnail((320, 320))
    return {
        "size": (width, height),
        "sharpness": sharpness(picture),
        "signature": np.asarray(picture.convert("L").resize((32, 32), Image.Resampling.BOX), dtype=np.float32),
        "thumb": thumb,
    }


def group_bursts(entries: list[dict], measured: dict[str, dict]) -> list[dict]:
    """Bursts and near duplicates, each with the sharpest one suggested."""
    groups: list[list[dict]] = []
    for entry in sorted(entries, key=_order):
        home = None
        for group in reversed(groups):
            for other in reversed(group):
                gap = seconds_between(other, entry)
                if gap is None:
                    needed = UNTIMED_ALIKE
                elif abs(gap) <= DUPLICATE_GAP_S:
                    needed = BURST_ALIKE if abs(gap) <= BURST_GAP_S else DUPLICATE_ALIKE
                else:
                    continue
                if likeness(measured[other["id"]]["signature"], measured[entry["id"]]["signature"]) >= needed:
                    home = group
                    break
            if home is not None:
                break
        if home is None:
            groups.append([entry])
        else:
            home.append(entry)
    result = []
    for group in groups:
        if len(group) < 2:
            continue
        scores = {e["id"]: round(measured[e["id"]]["sharpness"], 1) for e in group}
        ranked = sorted(scores, key=scores.get, reverse=True)
        gaps = [seconds_between(a, b) for a, b in zip(group, group[1:])]
        result.append({
            "photos": [e["id"] for e in group],
            "kind": "burst" if all(g is not None and abs(g) <= BURST_GAP_S for g in gaps) else "near duplicates",
            "suggested": ranked[0],
            "close_call": scores[ranked[1]] >= scores[ranked[0]] * (1 - CLOSE_CALL),
            "sharpness": scores,
        })
    return result


def moments(entries: list[dict]) -> list[list[dict]]:
    """Photos taken close together, in capture order."""
    found: list[list[dict]] = []
    for entry in sorted(entries, key=_order):
        gap = seconds_between(found[-1][-1], entry) if found else None
        if gap is not None and abs(gap) <= MOMENT_GAP_S:
            found[-1].append(entry)
        else:
            found.append([entry])
    return found


def taken_during(photo: dict, videos: list[dict]) -> Optional[tuple[dict, float]]:
    """The recording that was running when the photo was taken, and how far in."""
    for video in videos:
        gap = seconds_between(video, photo)
        if gap is not None and 0 <= gap < float(parse_fraction(video["duration"])):
            return video, gap
    return None


def _shot_at(timeline: Optional[dict], media_id: str, seconds: float) -> Optional[tuple[str, float]]:
    """The main shot that shows this moment of a recording."""
    if timeline is None:
        return None
    rate = parse_rate(timeline["rate"])
    for item in main_track(timeline)["items"]:
        if item["type"] != "clip" or item["media"] != media_id:
            continue
        offset = seconds - float(parse_fraction(item["in"]))
        if 0 <= offset < float(frames_to_seconds(item["frames"], rate)):
            return item["id"], offset
    return None


def _shape(size: tuple[int, int]) -> str:
    ratio = size[0] / size[1]
    return "portrait" if ratio < 1 else "panorama" if ratio >= WIDE else "landscape"


def shares(photos: list[dict], upto: int = COLLAGE_UPTO) -> list[list[dict]]:
    """The photos in order, in groups of up to ``upto`` that differ by one at most."""
    groups = -(-len(photos) // upto)
    small, extra = divmod(len(photos), groups)
    parts, start = [], 0
    for index in range(groups):
        end = start + small + (index < extra)
        parts.append(photos[start:end])
        start = end
    return parts


def _clip_offer(number: int, loose: list[dict]) -> list[dict]:
    """The same photos as one animated clip, when there are enough of them."""
    from .photoclip import MOST, look_for

    if len(loose) < CLIP_FROM:
        return []
    shown = loose[:MOST]
    look = look_for([width / max(1, height) for width, height in map(upright_size, shown)])
    names = [entry["id"] for entry in shown]
    return [{"moment": number, "treatment": "clip", "photos": names, "look": look,
             "command": f"photos clip --photos {' '.join(names)} --look {look} --stills"}]


def suggest(entries: list[dict], measured: dict[str, dict], groups: list[dict], videos: list[dict],
            timeline: Optional[dict]) -> list[dict]:
    """One offer per moment, with entries ready to copy into a draft."""
    from .photoclip import usual_length

    spare = {i for g in groups for i in g["photos"] if i != g["suggested"]}
    offers: list[dict] = []
    for number, moment in enumerate(moments([e for e in entries if e["id"] not in spare]), 1):
        loose = []
        for entry in moment:
            hit = taken_during(entry, videos)
            if hit is None:
                loose.append(entry)
                continue
            video, seconds = hit
            offer = {"moment": number, "treatment": "snapshot", "photo": entry["id"], "during": video["id"],
                     "at_source_s": round(seconds, 1),
                     "clock": "UTC" if capture_time(entry)[0] and capture_time(video)[0] else "wall clock; check the picture",
                     "spec": {"media": entry["id"], "treatment": "snapshot", "over": True, "length": "2.5"}}
            shot = _shot_at(timeline, video["id"], seconds)
            if shot:
                offer["over_shot"], offer["spec"]["offset"] = shot[0], f"{shot[1]:.1f}"
            offers.append(offer)
        together = [entry for entry in loose if _shape(measured[entry["id"]]["size"]) != "panorama"]
        if len(together) > 1:
            for part in shares(together, GALLERY_UPTO):
                # The same grouping that 'storyboard build' makes from single photos.
                kind = "gallery" if len(part) > 2 else "collage"
                offers.append({"moment": number, "treatment": kind, "photos": [entry["id"] for entry in part],
                               "spec": {"media": part[0]["id"], "treatment": kind, "panels": [entry["id"] for entry in part[1:]],
                                        "length": f"{usual_length('gallery', len(part)) if len(part) > 2 else 5:g}", "transition": SOFT}})
            offers += _clip_offer(number, together)
            loose = [entry for entry in loose if entry not in together]
        for entry in loose:
            shape = _shape(measured[entry["id"]]["size"])
            offers.append({"moment": number, "treatment": "full-screen", "photo": entry["id"], "shape": shape,
                           "spec": {"media": entry["id"], "treatment": "full-screen",
                                    "move": "pan-right" if shape == "panorama" else "push-in", "length": "4"}})
    return offers


def _sheet(job: Job, entries: list[dict], measured: dict[str, dict], groups: list[dict], prefix: str) -> list[str]:
    """One strip for each moment, with the burst choice written under each photo."""
    best = {g["suggested"] for g in groups}
    spare = {i: g["suggested"] for g in groups for i in g["photos"] if i != g["suggested"]}
    strips = []
    for number, moment in enumerate(moments(entries), 1):
        utc, wall = capture_time(moment[0])
        when = wall or utc
        strip = Strip(f"moment {number}", when.strftime("%Y-%m-%d %H:%M") if when else "no capture time")
        for entry in moment:
            key = entry["id"]
            notes = [_shape(measured[key]["size"])]
            if key in best:
                notes.append("sharpest")
            if key in spare:
                notes.append(f"like {spare[key]}")
            strip.cells.append((f"{key}  {'  '.join(notes)}", measured[key]["thumb"], None))
        strips.append(strip)
    where = write_sheets(strips, job.sheets_dir, prefix)
    return sorted({name for places in where.values() for name, _, _ in places})


def _look(job: Job, media: dict, *, include_tiles: bool = False) -> tuple[list[dict], dict[str, dict], list[dict]]:
    job_doc = job.load()
    entries, measured, unreadable = [], {}, []
    for entry in media["files"]:
        if entry["kind"] != "photo" or (entry.get("panorama_tile") and not include_tiles):
            continue
        try:
            measured[entry["id"]] = measure(job, job_doc, entry)
        except Exception as exc:  # noqa: BLE001 - one bad photo must not stop the rest
            unreadable.append({"id": entry["id"], "path": entry["path"], "reason": str(exc)})
            continue
        entries.append(entry)
    return entries, measured, unreadable


def _plan(job: Job, action: str) -> dict:
    media = load_media(job.media_file)
    entries, measured, unreadable = _look(job, media)
    groups = group_bursts(entries, measured)
    result = {"command": "photos", "action": action, "ok": True, "photos": len(entries), "groups": groups}
    if unreadable:
        result["unreadable"] = unreadable
    if action == "plan":
        timeline = load_timeline(job.timeline_file, media=media) if job.timeline_file.is_file() else None
        videos = [e for e in media["files"] if e["kind"] == "video"]
        result["offers"] = suggest(entries, measured, groups, videos, timeline)
    result["sheets"] = _sheet(job, entries, measured, groups, f"photos-{action}") if entries else []
    saved = job.directory / "photos.json"
    before = read_json(saved) if saved.is_file() else {}
    write_json(saved, {**before, "schema": 1, **{k: result[k] for k in ("groups", "offers") if k in result}})
    return result


# ── baking and changing items ────────────────────────────────────────────────

def _bake(job: Job, wanted: Optional[str]) -> dict:
    media = load_media(job.media_file)
    timeline = load_timeline(job.timeline_file, media=media)
    photos = [item for _, item in iter_items(timeline) if item["type"] == "photo"]
    if wanted:
        photos = [item for item in photos if item["id"] == wanted]
        if not photos:
            raise RoughCutError(f"there is no photo item {wanted!r} in the timeline")
    clips, strips = [], []
    for item in photos:
        head, tail = dissolve_handles(timeline, item["id"])
        path = bake_photo(job, timeline, item, media, job.directory / BAKED_DIR, head=head, tail=tail)
        clips.append({"item": item["id"], "clip": str(path.relative_to(job.directory)), "head": head,
                      "frames": item["frames"], "tail": tail})
        # The first, an early and the last frame show where the move starts and ends.
        shown = {head: "start", head + round(parse_rate(timeline["rate"]) / 2): "0.5 s", head + item["frames"] - 1: "end"}
        size = decode.fit(output_size(timeline, None), 320)
        strip = Strip(item["id"], f"{item.get('treatment', 'full-screen')}, {item.get('move', 'none')}")
        for index, (_, frame) in enumerate(decode.read_frames(path, size)):
            if index in shown:
                strip.cells.append((shown[index], to_image(frame.copy()), None))
        strips.append(strip)
    sheets = write_sheets(strips, job.sheets_dir, "photos-baked") if strips else {}
    return {"command": "photos", "action": "bake", "ok": True, "clips": clips,
            "sheets": sorted({name for places in sheets.values() for name, _, _ in places})}


def _read_focus(text: str) -> Optional[list[float]]:
    if text.strip().lower() == "none":
        return None
    try:
        x, y = (float(part) for part in text.split(","))
    except ValueError:
        x = y = -1.0
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise RoughCutError(f"--focus {text!r}: write x,y with both between 0 and 1, such as 0.3,0.4, or 'none'")
    return [round(x, 3), round(y, 3)]


def _set(job: Job, args: argparse.Namespace) -> dict:
    """Change one photo's treatment, move or focus as a new revision."""
    from .storyboard import commit, require_applied

    if not args.item:
        raise RoughCutError("set needs --item, for example --item p001")
    if args.treatment is None and args.move is None and args.focus is None and args.layout is None:
        raise RoughCutError("set needs --treatment, --move, --focus or --layout")
    for value, allowed, name in ((args.treatment, PHOTO_TREATMENTS, "--treatment"), (args.move, PHOTO_MOVES, "--move")):
        if value is not None and value not in allowed:
            raise RoughCutError(f"{name} {value!r}: use one of {', '.join(allowed)}")
    waiting = require_applied(job)
    media = load_media(job.media_file)
    places = read_json(job.places_file) if job.places_file.is_file() else None
    timeline = load_timeline(job.timeline_file, media=media, places=places)
    _, item = find_item(timeline, args.item)
    if item["type"] != "photo":
        raise RoughCutError(f"{args.item} is not a photo")
    if item.get("locked"):
        raise RoughCutError(f"{args.item} is locked; set Keep to yes in the storyboard first")
    if args.treatment in GROUPS or (args.layout is not None and item.get("treatment") in GROUPS and not args.treatment):
        if not item.get("panels"):
            raise RoughCutError(f"{args.item} shows one photo; write the others in its Source cell first, such as a.jpg + b.jpg")
        entries = media_index(media)
        treatment = args.treatment or item["treatment"]
        layout = args.layout or (item.get("layout") if treatment == item.get("treatment") else None)
        try:
            show_photos(item, [entries[media_id] for media_id in shown_media(item)], treatment, None if layout == "theme" else layout)
        except ValueError as exc:
            raise RoughCutError(str(exc)) from exc
    elif args.layout is not None:
        raise RoughCutError(f"{args.item} shows one photo, so it has no layout")
    elif args.treatment is not None:
        if item.get("panels"):
            raise RoughCutError(f"{args.item} shows {1 + len(item['panels'])} photos; leave one in its Source cell to show it alone")
        item["treatment"] = args.treatment
    if args.move is not None:
        item["move"] = args.move
    if args.focus is not None:
        item.pop("focus", None)
        focus = _read_focus(args.focus)
        if focus:
            item["focus"] = focus
    timeline["requests"] = waiting.requests if waiting else timeline.get("requests", [])
    commit(job, timeline, media, places)
    result = {"command": "photos", "action": "set", "ok": True, "revision": timeline["revision"], "item": item["id"],
              **{key: item[key] for key in ("treatment", "move", "focus", "layout") if key in item}}
    opposite = {"pan-right": (0, 0.4, "pan-left"), "pan-left": (0, 0.6, "pan-right"),
                "pan-down": (1, 0.4, "pan-up"), "pan-up": (1, 0.6, "pan-down")}
    if item.get("focus") and item.get("move") in opposite:
        axis, limit, other = opposite[item["move"]]
        short = item["focus"][axis] < limit if item["move"] in ("pan-right", "pan-down") else item["focus"][axis] > limit
        if short:
            result["note"] = f"{item['move']} starts too near the subject to travel far; {other} would end on it"
    return result


def run_photos_command(args: argparse.Namespace) -> dict:
    job = job_from_args(args)
    if args.action in ("plan", "bursts"):
        return _plan(job, args.action)
    if args.action == "film":
        from .photofilm import plan

        return plan(job, look=args.look or "cinematic", pace=args.pace or "normal", length=args.length, loop=args.loop, captions=args.captions,
                    shape=args.shape, replace=args.replace, best_of_burst=args.best_of_burst)
    if args.action == "bake":
        return _bake(job, args.item)
    if args.action == "clip":
        from .photoclip import make_clip

        return make_clip(args)
    if args.action == "theme":
        from .photoclip import theme_command

        return theme_command(args)
    return _set(job, args)
