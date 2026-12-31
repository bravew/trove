"""Project Trove's main picture track into editable OpenFilm clips."""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from typing import Callable
from urllib.parse import quote

from roughcut import color, decode, labels
from roughcut import picture as trove_picture
from roughcut.common import parse_fraction
from roughcut.formats import HDR_TRANSFERS
from roughcut.soundtrack import continues
from roughcut.timeline import GROUPS, items_by_id, main_track


@dataclass(frozen=True)
class _Motion:
    move: str
    board: tuple[int, int]
    point: tuple[float, float] | None
    zoom: float
    base_scale: float
    whole: bool = False  # shown whole over ``--of-fill``; the next three rebuild it as one board
    picture: Path | None = None
    focus: list | None = None
    inset: float = 1.0


@dataclass(frozen=True)
class _Shot:
    item: dict
    src: str
    source_in: Fraction | None = None  # None: a still, whose time starts at zero on each piece
    source_duration: Fraction | None = None
    style: str = ""
    volume: float | None = None
    box: dict | None = None
    motion: _Motion | None = None

    @property
    def end(self) -> int:
        return self.item["at"] + self.item["frames"]


def _ms(seconds: Fraction) -> int:
    return math.floor(1000 * seconds + Fraction(1, 2))


def _signature(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:24]


def _cached(target: Path, write: Callable[[Path], object]) -> Path:
    """Publish a complete asset, even if an encode or copy is interrupted."""
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as work:
            partial = Path(work) / target.name
            write(partial)
            partial.replace(target)
    return target


def _asset(ctx: SimpleNamespace, path: Path) -> str:
    rel = ctx.rel_to_film(path)
    written = getattr(ctx, "assets_written", None)
    if written is not None and rel not in written:
        written.append(rel)
    return rel


def _source(ctx: SimpleNamespace, entry: dict, item: dict, original: Path) -> str:
    if resolver := getattr(ctx, "make_playable", None):
        return resolver(entry, item)
    # The pinned context also works without CP1's optional media resolver.
    root = ctx.project_root or ctx.asset_dir.parent
    resolved, real_root = original.resolve(), root.resolve()
    if resolved.is_relative_to(real_root):
        inside = resolved.relative_to(real_root)
        if not any(part.startswith(".") or any(c in part for c in "#?%") for part in inside.parts):
            # Spell it through the caller's own root: a symlinked root must stay the same root.
            return ctx.rel_to_film(root / inside)
    stat = original.stat()
    name = _signature(original, stat.st_size, stat.st_mtime_ns) + original.suffix.lower()
    return _asset(ctx, _cached(ctx.asset_dir / "media" / name, lambda dest: shutil.copyfile(original, dest)))


def _grader(ctx: SimpleNamespace, job_doc: dict) -> color.Grader | None:
    if not ctx.job.color_file.is_file():
        return None
    try:
        return color.load_grader(ctx.job, job_doc, ctx.media_doc, ctx.timeline)
    except Exception as exc:
        ctx.notes.append(f"Picture colour skipped: {exc}")
        return None


def _grade(ctx: SimpleNamespace, grader: color.Grader | None, item: dict, entry: dict,
           original: Path) -> tuple[Path, str]:
    """Keep SDR video grading editable; use Trove's existing render for other domains."""
    if grader is None:
        return original, ""
    try:
        spec = grader.spec(item, entry)
        if spec is None:
            return original, ""
        if entry["kind"] == "photo":
            copy = color.graded_copy(ctx.job, entry, item, ctx.asset_dir / "looks", codec="h264")
            return copy, ""
        baked = grader.cube(spec)
        if baked is None:
            return original, ""
        hdr = decode.probe(original).get("hdr") or {}
        if spec.profile in {"log", "hdr", "hlg", "pq"} or hdr.get("is_hdr") or hdr.get("transfer") in HDR_TRANSFERS:
            copy = color.graded_copy(ctx.job, entry, item, ctx.asset_dir / "looks", codec="h264")
            return copy, ""
        cube = baked[0]
        target = ctx.asset_dir / "looks" / f"{color.signature_of(cube)[:24]}.cube"
        rel = _asset(ctx, _cached(target, lambda dest: shutil.copyfile(cube, dest)))
        return original, f"--of-lut: url({quote(rel, safe='/')})"
    except Exception as exc:
        ctx.notes.append(f"{item['id']}: colour skipped: {exc}")
        return original, ""


def _photo_size(entry: dict, source: Path, *, rendered: bool) -> tuple[int, int]:
    if rendered or not entry.get("size"):
        # The copy already has EXIF orientation and the explicit correction applied.
        return trove_picture.load_photo(source).size
    w, h = entry["size"]
    swap = int(entry.get("rotation") or 0) % 180 == 90 or entry.get("orientation") in (5, 7)
    return (h, w) if swap else (w, h)


def _photo_look(item: dict, photo: tuple[int, int], stage: tuple[int, int]) -> tuple[str, _Motion | None]:
    cover = trove_picture.fills_frame(photo, stage)
    focus = item.get("focus")
    style = "object-fit: cover" if cover else "object-fit: contain; --of-fill: blur 60"
    if cover and focus:
        position = [start / (1 - share) if share < 1 else 0.5
                    for start, share in trove_picture._fill_window(photo, stage, focus)]
        style += f"; object-position: {position[0]:.6%} {position[1]:.6%}"
    move = item.get("move") or "none"
    if move == "none":
        return style, None
    zoom = trove_picture.focus_zoom(photo, stage, focus) if focus else trove_picture.MOVE_ZOOM
    inset = 2 - zoom if move.startswith("pan") else 1.0
    board = tuple(2 * round(side * zoom / 2) for side in stage)
    point = trove_picture.board_point(photo, stage, focus, zoom, inset) if focus else None
    return style, _Motion(move, board, point, zoom, 1 if cover else inset / zoom, not cover, focus=focus, inset=inset)


def _boarded(ctx: SimpleNamespace, shot: _Shot) -> _Shot:
    """A moving whole photo with its backdrop baked in, for a photo that fades.

    OpenFilm 0.6.1 holds a CSS move still (and draws one ``t`` two ways) while a clip with
    ``--of-fill`` is part transparent, so such a photo shows Trove's own board instead.
    """
    motion = shot.motion
    stat = motion.picture.stat()
    key = _signature(motion.picture, stat.st_size, stat.st_mtime_ns, ctx.size, motion.zoom, motion.focus, motion.inset)

    def write(dest: Path) -> None:
        photo = trove_picture.load_photo(motion.picture)
        trove_picture.photo_board(photo, ctx.size, motion.zoom, motion.focus, motion.inset).save(dest, quality=95)

    board = _cached(ctx.asset_dir / "boards" / f"{key}.jpg", write)
    return replace(shot, src=_asset(ctx, board), style="object-fit: cover", motion=replace(motion, base_scale=1.0))


def _canvas(ctx: SimpleNamespace, timeline: dict, job_doc: dict, grader: color.Grader | None,
            seen: dict[str, tuple[int, int]]) -> trove_picture.Canvas:
    dressed = labels.dress(timeline)
    encoder, _ = decode.film_encoder("h264", 8, ctx.size, fps=ctx.rate)
    if encoder[1] != "libx264":
        encoder += ("-b:v", "20M")
    features = timeline.get("features") or {}
    return trove_picture.Canvas(
        ctx.job, job_doc, ctx.media_index, items_by_id(dressed), ctx.rate, ctx.size, encoder,
        originals=True, grade=grader, photo_grade=grader.photo if grader else None,
        beneath=trove_picture.snapshot_backgrounds(timeline), grounds=labels.card_grounds(dressed),
        seen=seen, title_font=trove_picture.title_font(ctx.job, features), features=features, design=ctx.size,
    )


def _bake(ctx: SimpleNamespace, canvas: trove_picture.Canvas, item: dict) -> _Shot:
    dressed = canvas.items[item["id"]]
    before, after = canvas.seen.get(item["id"], (0, 0))
    start = item["at"] - before
    count = before + item["frames"] + after
    segment = trove_picture.Segment(start, count, item["id"])
    # Include item settings beyond the render segment's own cache key (e.g. custom layout options).
    settings = {k: v for k, v in dressed.items() if k not in {"id", "at", "scene"}}
    # Photos and cards are sRGB values. Chrome, which OpenFilm draws with, lifts a video tagged BT.709,
    # so a bake with no footage in it says sRGB and shows the same as the photos around it.
    stills = all(ctx.media_index[m]["kind"] == "photo" for m in [item.get("media"), *(item.get("panels") or [])] if m)
    key = _signature(trove_picture._key(canvas, segment), settings, stills)

    def render(dest: Path) -> None:
        encoded = dest.with_name(f"encoded{dest.suffix}") if stills else dest
        trove_picture._encode(canvas, trove_picture.item_frames(canvas, item["id"], start, count), encoded)
        if stills:
            # The container and the H.264 stream each carry the tag; a stream copy sets both.
            srgb = ["-color_trc", "iec61966-2-1"]
            subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *srgb, "-i", str(encoded), "-c", "copy",
                            "-bsf:v", "h264_metadata=transfer_characteristics=13", *srgb,
                            "-movflags", "+faststart", str(dest)], check=True)
        if trove_picture.frame_count(dest) != count:
            raise ValueError(f"bake did not render its {count} programme frames")

    path = _cached(ctx.asset_dir / "baked" / f"{key}.mp4", render)
    kind = "bookend" if item.get("bookend") else item.get("treatment") or item["type"]
    ctx.notes.append(f"{item['id']}: {kind} baked as a silent MP4; editable in Cut as a clip, not inside the layout.")
    return _Shot(item, _asset(ctx, path), before / ctx.rate, count / ctx.rate, volume=0)


def _prepare(ctx: SimpleNamespace, job_doc: dict, grader: color.Grader | None, item: dict) -> _Shot:
    entry = ctx.media_index[item["media"]]
    original = ctx.job.media_path(entry["path"], job_doc)
    if not original.is_file():
        raise ValueError(f"source file missing ({entry['id']})")
    source, lut = _grade(ctx, grader, item, entry, original)
    rotate = int(entry.get("rotate_fix") or 0) % 360
    if item["type"] == "photo":
        if source == original and (rotate or (original.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"}
                                              and not getattr(ctx, "make_playable", None))):
            stat = original.stat()
            name = _signature(original, stat.st_size, stat.st_mtime_ns, rotate) + ".jpg"
            source = _cached(ctx.asset_dir / "media" / name,
                             lambda dest: trove_picture.load_photo(original, rotate).save(dest, quality=95))
        style, motion = _photo_look(item, _photo_size(entry, source, rendered=source != original), ctx.size)
        rel = _asset(ctx, source) if source != original else _source(ctx, entry, item, original)
        return _Shot(item, rel, style=style, motion=motion and replace(motion, picture=source))
    source_in = parse_fraction(item.get("in", "0/1"))
    duration = parse_fraction(entry["duration"]) if entry.get("duration") is not None else None
    if source_in < 0 or (duration is not None and source_in >= duration):
        raise ValueError("source in point is outside the file")
    if duration is not None and source_in + item["frames"] / ctx.rate > duration + Fraction(1, 1000):
        raise ValueError("source is shorter than the item's trim")
    gain = float(item.get("gain") or 0)
    if not math.isfinite(gain):
        raise ValueError("invalid camera sound gain")
    volume = 0 if item.get("mute") else round(10 ** (gain / 20), 4)
    style = "object-fit: contain; --of-fill: #000000"
    if lut:
        style += f"; {lut}"
    w, h = ctx.size
    rw, rh = (h, w) if rotate in (90, 270) else (w, h)
    box = {"x": (w - rw) / 2, "y": (h - rh) / 2, "w": rw, "h": rh, "r": rotate} if rotate else None
    rel = _asset(ctx, source) if source != original else _source(ctx, entry, item, original)
    return _Shot(item, rel, source_in, duration, style, volume, box)


def _dissolve(item: dict) -> int:
    transition = item.get("transition") or {}
    if not isinstance(transition, dict):
        raise ValueError("invalid transition")
    if transition.get("kind") != "dissolve":
        return 0
    length = transition.get("frames")
    if type(length) is not int or length < 1:
        raise ValueError("invalid dissolve frame count")
    return length


def _slots(items: list[dict], ctx: SimpleNamespace) -> list[dict]:
    valid = []
    for item in items:
        try:
            if not re.fullmatch(r"[a-z0-9_-]{1,32}", item["id"]):
                raise ValueError("invalid item id")
            if item["type"] not in {"clip", "broll", "photo", "title", "map"}:
                raise ValueError(f"unsupported picture type {item['type']!r}")
            if type(item["at"]) is not int or type(item["frames"]) is not int or item["at"] < 0 or item["frames"] <= 0:
                raise ValueError("invalid programme range")
            _dissolve(item)
            valid.append(item)
        except Exception as exc:
            ctx.notes.append(f"{item.get('id', '?') if isinstance(item, dict) else '?'}: picture skipped: {exc}")
    slots, ids, end = [], set(), 0
    for item in sorted(valid, key=lambda slot: slot["at"]):
        clip_id = item["id"]
        if clip_id in ids or item["at"] < end:
            ctx.notes.append(f"{clip_id}: picture skipped: duplicate id or overlapping programme range")
            continue
        slots.append(item)
        ids.add(clip_id)
        end = item["at"] + item["frames"]
    return slots


def _timeline_for_bakes(timeline: dict, slots: list[dict]) -> dict:
    base = main_track(timeline)
    return {**timeline, "tracks": [{**track, "items": slots} if track is base else track for track in timeline["tracks"]]}


def _schedule(shots: list[_Shot], slots: list[dict], ctx: SimpleNamespace) -> tuple[dict, dict, dict]:
    """Allocate each centred dissolve in order, reserving a frame of the incoming main clip."""
    ids = {item["id"] for item in slots}
    map_ends = {item["at"] + item["frames"] for item in slots if item["type"] == "map"}
    head, tail, fade = {}, {}, {}
    previous = None
    for shot in shots:
        item = shot.item
        clip_id, start = item["id"], item["at"]
        requested = _dissolve(item)
        if requested and previous is not None and previous.end == start:
            prev_id = previous.item["id"]
            free = previous.item["frames"] - head.get(prev_id, (0, 0))[1]
            # before = floor(N/2), after = ceil(N/2). The former may use all
            # remaining frames before the cut; the latter must leave a main piece.
            limit = min(requested, 2 * free + 1, 2 * (item["frames"] - 1))
            if shot.source_in is not None:
                limit = min(limit, 2 * math.floor(shot.source_in * ctx.rate) + 1)
            if previous.source_in is not None:
                available = previous.source_duration - previous.source_in if previous.source_duration is not None else Fraction(0)
                limit = min(limit, 2 * max(0, math.floor(available * ctx.rate) - previous.item["frames"]))
            if f"{clip_id}-h" in ids:
                limit = 0
                ctx.notes.append(f"{clip_id}: dissolve head id collides with a timeline item")
            if limit:
                before = limit // 2
                head[clip_id] = before, limit - before
                tail[prev_id] = limit - before
            if limit < requested:
                ctx.notes.append(f"{clip_id}: dissolve shortened from {requested} to {limit} frames to fit source handles or picture spans.")
        elif requested and start not in map_ends:
            fade[clip_id] = min(requested, item["frames"])
            ctx.notes.append(f"{clip_id}: no preceding picture at the cut; used a fade in from black.")
        elif requested:
            ctx.notes.append(f"{clip_id}: dissolve from a separately placed map became a hard cut.")
        if requested and (style := item["transition"].get("style")) and (clip_id in head or clip_id in fade):
            ctx.notes.append(f"{clip_id}: Trove's {style} transition is approximated by an OpenFilm opacity fade.")
        previous = shot
    return head, tail, fade


def _animate(ctx: SimpleNamespace, motion: _Motion, clip_id: str, start: int, end: int,
             first: int, last: int, duration_ms: int, *, glide: bool) -> str:
    w, h = ctx.size
    bw, bh = motion.board
    scale, translate = [], []
    for i in range(11):
        frame = start + (end - start) * i / 10
        progress = min(1, (frame - first) / max(1, last - first - 1))
        x0, y0, x1, y1 = trove_picture.move_box(motion.move, progress, motion.board, motion.point, motion.zoom, glide=glide)
        dx, dy = x1 - x0, y1 - y0
        zoom = bw / dx
        x = (bw - x0 - x1) * w / (2 * dx)
        y = (bh - y0 - y1) * h / (2 * dy)
        scale.append(f"{10 * i}% {{ scale: {zoom * motion.base_scale:.6f} }}")
        translate.append(f"{10 * i}% {{ translate: {x:.4f}px {y:.4f}px }}")
    # Trove IDs normally start with a letter; OpenFilm's CSS names must be identifiers.
    stem = clip_id if re.match(r"^-?[a-z_]", clip_id) else f"trove-{clip_id}"
    names = [f"{stem}--scale", f"{stem}--translate"]
    ctx.keyframe_dict.update(zip(names, (" ".join(scale), " ".join(translate))))
    return "animation: " + ", ".join(f"{name} {duration_ms / 1000:g}s linear both" for name in names)


def _clip(ctx: SimpleNamespace, shot: _Shot, start: int, end: int, first: int, last: int,
          *, head: bool = False, linked: bool = False, fade: int = 0,
          sound_out: list[list[float]] | None = None) -> dict:
    item = shot.item
    item_id = item["id"]
    clip_id = f"{item_id}-h" if head else item_id
    at = _ms(start / ctx.rate)
    length = _ms(end / ctx.rate) - at
    # Quantise against the same programme boundaries on both tracks. Independent
    # rounding of source in/out would put some cuts a millisecond apart at NTSC rates.
    t_in = 0 if shot.source_in is None else _ms(shot.source_in + (start - item["at"]) / ctx.rate)
    attrs = {"data-trove": item_id}
    if linked:
        attrs["data-link"] = item_id
    if item.get("scene") is not None:
        attrs["data-trove-scene"] = str(item["scene"])
    clip = {"id": clip_id, "src": shot.src, "at": at / 1000, "time": [t_in / 1000, (t_in + length) / 1000], "attrs": attrs}
    if shot.volume is not None:
        clip["volume"] = shot.volume
    if shot.box is not None:
        clip["box"] = shot.box
    style = shot.style
    if shot.motion is not None:
        glide = first < item["at"] or last > shot.end
        style += "; " + _animate(ctx, shot.motion, clip_id, start, end, first, last, length, glide=glide)
    if style:
        clip["style"] = style
    override = {}
    if head or fade:
        fade_ms = length if head else _ms((start + fade) / ctx.rate) - at
        override["fade"] = [fade_ms / 1000, 0]
    if sound_out:
        override["volume"] = sound_out
    if override:
        clip["overrides"] = [override]
    return clip


def _sound_out(ctx: SimpleNamespace, shot: _Shot, following: dict, start: int, end: int) -> list[list[float]] | None:
    """Cross the outgoing camera sound out while the dissolve head fades the incoming one in.

    Points multiply the clip's volume and are in source seconds. As Trove's own
    mix does: equal power for two sounds, linear where one recording flows on.
    """
    entry = ctx.media_index[shot.item["media"]] if shot.source_in is not None else {}
    if not shot.volume or entry.get("has_audio") is False:
        return None
    flows = continues(shot.item, following, ctx.rate)
    points = []
    for step in range(5):
        share = step / 4
        at = shot.source_in + (start + Fraction(end - start) * Fraction(step, 4) - shot.item["at"]) / ctx.rate
        level = 1 - share if flows else math.cos(share * math.pi / 2)
        points.append([_ms(at) / 1000, round(max(0.0, level), 4)])
    return points


def build_main_track(items: list[dict], ctx: SimpleNamespace) -> dict:
    """Build the main and dissolve-head tracks. Maps are placed separately by CP1/CP4."""
    tracks: dict[str, list[dict]] = {"main": [], "heads": []}
    slots = _slots(items, ctx)
    if not any(item["type"] != "map" for item in slots):
        return tracks
    job_doc = ctx.job.load()
    grader = _grader(ctx, job_doc)
    canvas = None
    shots = []
    for item in slots:
        kind = item["type"]
        if kind == "map":
            continue
        try:
            treatment = item.get("treatment")
            if kind == "title" or item.get("bookend") or treatment in (*GROUPS, "snapshot") or item.get("panels"):
                if canvas is None:
                    timeline = _timeline_for_bakes(ctx.timeline, slots)
                    # The loop boundary is not a dissolve head on these tracks.
                    features = {k: v for k, v in (timeline.get("features") or {}).items() if k != "loop"}
                    seen = trove_picture.reach({**timeline, "features": features})
                    seen = {i["id"]: tuple(min(i["frames"], n) for n in seen.get(i["id"], (0, 0))) for i in slots}
                    canvas = _canvas(ctx, timeline, job_doc, grader, seen)
                if item.get("panels") and treatment not in GROUPS:
                    raise ValueError("panels require a gallery or collage treatment")
                shot = _bake(ctx, canvas, item)
            else:
                shot = _prepare(ctx, job_doc, grader, item)
            shots.append(shot)
        except Exception as exc:
            ctx.notes.append(f"{item['id']}: picture skipped: {exc}")

    head, tail, fade = _schedule(shots, slots, ctx)
    for index, shot in enumerate(shots):
        item = shot.item
        clip_id, at = item["id"], item["at"]
        before, after = head.get(clip_id, (0, 0))
        first, split, last = at - before, at + after, shot.end + tail.get(clip_id, 0)
        if (after or fade.get(clip_id)) and shot.motion is not None and shot.motion.whole:
            try:
                shot = _boarded(ctx, shot)  # both pieces, so nothing changes at the cut between them
            except Exception as exc:
                ctx.notes.append(f"{clip_id}: backdrop not baked, its move may hold still while it fades: {exc}")
        if after:
            tracks["heads"].append(_clip(ctx, shot, first, split, first, last, head=True, linked=True))
        sound_out = None
        if clip_id in tail:
            following = shots[index + 1].item
            in_before, in_after = head[following["id"]]
            sound_out = _sound_out(ctx, shot, following, following["at"] - in_before, following["at"] + in_after)
        tracks["main"].append(_clip(ctx, shot, split, last, first, last, linked=bool(after), fade=fade.get(clip_id, 0),
                                    sound_out=sound_out))
    return tracks
