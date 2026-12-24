"""Flatten the visible picture into segments and render each one once.

A segment is a run of frames that shows the same thing: one shot, one dissolve
or one gap.  Every segment has an exact frame count and the same encoder
settings, so trove-ffmpeg joins them without encoding again.
"""
from __future__ import annotations

import functools
import hashlib
import io
import json
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Iterator, Optional

import numpy as np
from PIL import Image, ImageCms, ImageDraw, ImageFilter, ImageOps

from . import decode
from .common import Job, RoughCutError, frames_to_seconds, parse_fraction
from .fonts import font_for
from .metadata import _register_heif
from .sheets import picture_source, viewing_filters
from .timeline import main_track, visible_tracks

RENDERER = 1  # raise it when the same input would give a different picture
WORKERS = 3


@dataclass(frozen=True)
class Segment:
    """``frames`` programme frames from ``start`` showing ``a``, or a dissolve from ``a`` to ``b``."""

    start: int
    frames: int
    a: Optional[str]
    b: Optional[str] = None
    fade_start: int = 0
    fade_frames: int = 0
    texts: tuple[str, ...] = ()

    @property
    def end(self) -> int:
        return self.start + self.frames


def _track_spans(track: dict, *, base: bool) -> tuple[list[tuple], list[tuple]]:
    """``(picture spans, text spans)`` of one track, with dissolves centred on their cut."""
    pictures: list[tuple] = []
    texts: list[tuple] = []
    previous = None
    for item in track.get("items", []):
        if item["type"] == "title" and not base:
            texts.append((item["at"], item["at"] + item["frames"], item["id"]))
            continue
        start, end = item["at"], item["at"] + item["frames"]
        transition = item.get("transition") or {}
        length = transition.get("frames", 0) if transition.get("kind") == "dissolve" else 0
        if length and previous and previous["at"] + previous["frames"] == start:
            before = length // 2
            last = pictures[-1]
            pictures[-1] = (last[0], start - before, *last[2:])
            pictures.append((start - before, start - before + length, previous["id"], item["id"], start - before, length))
            start = start - before + length
        pictures.append((start, end, item["id"], None, 0, 0))
        previous = item
    return [span for span in pictures if span[1] > span[0]], texts


def flatten(timeline: dict, first: int = 0, last: Optional[int] = None) -> list[Segment]:
    """What the viewer sees, frame by frame, as the fewest possible segments.

    Later tracks cover earlier ones.  A title on an upper track is drawn over
    the picture; on the main track it is a card of its own.
    """
    base = main_track(timeline)
    layers = []
    text_spans: list[tuple] = []
    for track in visible_tracks(timeline, "video"):
        pictures, texts = _track_spans(track, base=track is base)
        layers.append(pictures)
        text_spans += texts
    end = max([span[1] for layer in layers for span in layer] + [span[1] for span in text_spans] + [0])
    last = end if last is None else min(last, end)
    edges = {first, last}
    for span in [s for layer in layers for s in layer] + text_spans:
        edges.update(edge for edge in span[:2] if first < edge < last)
    ordered = sorted(edges)
    segments: list[Segment] = []
    for start, stop in zip(ordered, ordered[1:]):
        shown = next((s for layer in reversed(layers) for s in layer if s[0] <= start < s[1]), None)
        texts = tuple(s[2] for s in text_spans if s[0] <= start < s[1])
        what = (shown[2], shown[3], shown[4], shown[5], texts) if shown else (None, None, 0, 0, texts)
        previous = segments[-1] if segments else None
        if previous and (previous.a, previous.b, previous.fade_start, previous.fade_frames, previous.texts) == what:
            segments[-1] = Segment(previous.start, previous.frames + stop - start, *what)
        else:
            segments.append(Segment(start, stop - start, *what))
    return segments


# ── pictures in planar 4:2:0 ─────────────────────────────────────────────────

def rgb_to_yuv(image: Image.Image) -> np.ndarray:
    """BT.709 limited range, planar 4:2:0, in the layout ffmpeg calls yuv420p."""
    rgb = np.asarray(image.convert("RGB"), dtype=np.float32) / 255
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    height, width = y.shape

    def half(plane: np.ndarray) -> np.ndarray:
        return plane.reshape(height // 2, 2, width // 2, 2).mean(axis=(1, 3))

    u, v = half((b - y) / 1.8556), half((r - y) / 1.5748)
    planes = [(16 + 219 * y).ravel(), (128 + 224 * u).ravel(), (128 + 224 * v).ravel()]
    return np.concatenate(planes).round().clip(0, 255).astype(np.uint8)


def mix(a: np.ndarray, b: np.ndarray, weight: float) -> np.ndarray:
    share = round(weight * 256)
    return ((a.astype(np.uint16) * (256 - share) + b.astype(np.uint16) * share + 128) >> 8).astype(np.uint8)


def load_photo(path: Path, rotate: int = 0, *, use_profile: bool = True) -> Image.Image:
    """The photo upright and in sRGB, converted from its own embedded colour profile."""
    _register_heif()
    try:
        with Image.open(path) as image:
            picture = ImageOps.exif_transpose(image)
            picture.load()
    except (OSError, ValueError) as exc:
        raise RoughCutError(f"could not read the photo {Path(path).name}: {exc}") from exc
    profile = picture.info.get("icc_profile") if use_profile else None
    if profile:
        if picture.mode not in ("RGB", "L", "CMYK"):
            picture = picture.convert("RGB")
        try:
            picture = ImageCms.profileToProfile(
                picture, ImageCms.ImageCmsProfile(io.BytesIO(profile)), ImageCms.createProfile("sRGB"), outputMode="RGB")
        except (ImageCms.PyCMSError, OSError, ValueError):
            pass  # a broken or mismatched profile: show the pixels as they are
    picture = picture.convert("RGB")
    return picture.rotate(-rotate, expand=True) if rotate else picture


PHOTO_RENDERER = 3  # like RENDERER, for photos only
# A photo keeps at least this share of itself when it fills the frame.
FILL_SHARE = 0.72
MOVE_ZOOM = 1.12
FOCUS_ZOOM = 1.3  # the most a move zooms to bring a subject towards the middle


def fills_frame(photo: tuple[int, int], size: tuple[int, int]) -> bool:
    a, b = photo[0] / photo[1], size[0] / size[1]
    return min(a, b) / max(a, b) >= FILL_SHARE


def _fill_window(photo: tuple[int, int], size: tuple[int, int], focus) -> list[tuple[float, float]]:
    """``(start, length)`` of the filled crop on each axis, as shares of the photo, kept near the subject."""
    ratio = (size[0] / size[1]) / (photo[0] / photo[1])
    shares = (min(1.0, ratio), min(1.0, 1 / ratio))
    return [(min(1 - share, max(0.0, at - share / 2)), share) for share, at in zip(shares, focus or (0.5, 0.5))]


def board_point(photo: tuple[int, int], size: tuple[int, int], focus, margin: float = 1.0, inset: float = 1.0) -> tuple[float, float]:
    """Where a point of the photo lands on its board, as shares of the board."""
    if fills_frame(photo, size):
        x, y = (min(1.0, max(0.0, (at - start) / share)) for at, (start, share) in zip(focus, _fill_window(photo, size, focus)))
        return x, y
    scale = min(size[0] * inset / photo[0], size[1] * inset / photo[1])
    x, y = (0.5 + (at - 0.5) * side * scale / (frame * margin) for at, side, frame in zip(focus, photo, size))
    return x, y


def photo_board(photo: Image.Image, size: tuple[int, int], margin: float = 1.0, focus=None, inset: float = 1.0) -> Image.Image:
    """The photo filling the frame, or whole on a blurred copy when its shape differs a lot.

    ``margin`` makes the board larger than the frame, so a move has room.  A
    whole photo stays the size of the frame (times ``inset``), so the move
    never cuts its edges off.
    """
    board_size = round(size[0] * margin), round(size[1] * margin)
    if fills_frame(photo.size, size):
        centering = [start / (1 - share) if share < 1 else 0.5 for start, share in _fill_window(photo.size, size, focus)]
        return ImageOps.fit(photo, board_size, Image.Resampling.LANCZOS, centering=tuple(centering))
    small = ImageOps.fit(photo, (max(2, board_size[0] // 8), max(2, board_size[1] // 8)), Image.Resampling.BILINEAR)
    small = small.filter(ImageFilter.GaussianBlur(max(2, board_size[1] // 200))).point(lambda value: int(value * 0.6))
    board = small.resize(board_size, Image.Resampling.BICUBIC)
    whole = ImageOps.contain(photo, (round(size[0] * inset), round(size[1] * inset)), Image.Resampling.LANCZOS)
    board.paste(whole, ((board_size[0] - whole.width) // 2, (board_size[1] - whole.height) // 2))
    return board


def focus_zoom(photo: tuple[int, int], size: tuple[int, int], focus) -> float:
    """Just enough zoom to put the subject in the middle, within limits."""
    x, y = board_point(photo, size, focus)
    if fills_frame(photo, size):
        needed = max(0.5 / max(1e-6, min(at, 1 - at)) for at in (x, y))
    else:
        needed = 1 + 2 * max(abs(x - 0.5), abs(y - 0.5))
    return min(FOCUS_ZOOM, max(MOVE_ZOOM, needed))


def move_box(move: str, progress: float, board: tuple[int, int], point=None, zoom: float = MOVE_ZOOM) -> tuple[float, float, float, float]:
    """The part of the board in view.  ``progress`` runs from 0 to 1 with a soft start and stop.

    With a ``point``, a push-in ends on it, a push-out starts on it and a pan
    stops there.
    """
    eased = progress * progress * (3 - 2 * progress)
    full, x, y = zoom, 0.5, 0.5  # x and y are the middle of the view
    low, high = 0.5 / full, 1 - 0.5 / full
    target = [min(high, max(low, at)) for at in point or (0.5, 0.5)]
    if move in ("push-in", "push-out"):
        share = eased if move == "push-in" else 1 - eased
        zoom = 1 + (full - 1) * share
        x, y = (0.5 + (at - 0.5) * share for at in target)
    elif move in ("pan-left", "pan-right"):
        start = low if move == "pan-right" else high
        end = target[0] if point else 1 - start
        x, y = start + (end - start) * eased, target[1]
    elif move in ("pan-up", "pan-down"):
        start = low if move == "pan-down" else high
        end = target[1] if point else 1 - start
        x, y = target[0], start + (end - start) * eased
    else:
        zoom = 1.0
    width, height = board[0] / zoom, board[1] / zoom
    left, top = board[0] * x - width / 2, board[1] * y - height / 2
    # Rounding can push an edge a hair outside the board, which resize refuses.
    return max(0.0, left), max(0.0, top), min(float(board[0]), left + width), min(float(board[1]), top + height)


def photo_frames(photo: Image.Image, size: tuple[int, int], item: dict, first: int, count: int) -> Iterator[np.ndarray]:
    move = item.get("move") or "none"
    focus = item.get("focus")
    if move == "none":
        still = rgb_to_yuv(photo_board(photo, size, focus=focus))
        for _ in range(count):
            yield still
        return
    zoom = focus_zoom(photo.size, size, focus) if focus else MOVE_ZOOM
    # A pan slides the view, so a whole photo needs a border to slide into.
    inset = 2 - zoom if move.startswith("pan") else 1.0
    board = photo_board(photo, size, zoom, focus, inset)
    point = board_point(photo.size, size, focus, zoom, inset) if focus else None
    last = max(1, item["frames"] - 1)
    for index in range(first, first + count):
        box = move_box(move, min(1.0, max(0.0, index / last)), board.size, point, zoom)
        yield rgb_to_yuv(board.resize(size, Image.Resampling.BICUBIC, box=box))


def snapshot_backgrounds(timeline: dict) -> dict[str, tuple[str, int]]:
    """For each snapshot, the main shot and programme frame that freeze behind it."""
    main = main_track(timeline)["items"]
    found: dict[str, tuple[str, int]] = {}
    for track in timeline.get("tracks", []):
        for item in track.get("items", []):
            if item.get("type") != "photo" or item.get("treatment") != "snapshot":
                continue
            at = item["at"]
            under = next(((m, at) for m in main if m is not item and m["at"] <= at < m["at"] + m["frames"]), None)
            # Between two shots it is the last picture of the one before.
            under = under or next(((m, at - 1) for m in main if m["at"] + m["frames"] == at), None)
            if under:
                found[item["id"]] = (under[0]["id"], under[1])
    return found


def layer_over(layer: Image.Image):
    """A function that lays an RGBA picture over a planar frame."""
    alpha = np.asarray(layer.getchannel("A"), dtype=np.float32) / 255
    height, width = alpha.shape
    small = alpha.reshape(height // 2, 2, width // 2, 2).mean(axis=(1, 3)).ravel()
    weight = np.concatenate([alpha.ravel(), small, small])
    colour = rgb_to_yuv(layer.convert("RGB")).astype(np.float32) * weight
    keep = 1 - weight
    return lambda frame: (frame * keep + colour).round().astype(np.uint8)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int) -> list[str]:
    lines: list[str] = []
    # Chinese and Japanese have no spaces, so those texts wrap by character.
    spaced = " " in text or text.isascii()
    parts = text.split() if spaced else list(text)
    for part in parts:
        trial = (f"{lines[-1]} {part}" if spaced else lines[-1] + part) if lines else part
        if lines and draw.textlength(trial, font=font) <= width:
            lines[-1] = trial
        else:
            lines.append(part)
    return lines


def draw_title(text: str, size: tuple[int, int], *, over: bool) -> Image.Image:
    """A plain title: centred on a card, or low on the picture with a soft shadow."""
    width, height = size
    canvas = Image.new("RGBA", size, (0, 0, 0, 0) if over else (12, 12, 14, 255))
    draw = ImageDraw.Draw(canvas)
    points = round(min(width, height) * (0.06 if over else 0.085))
    while True:
        font = font_for(text, points)
        lines = _wrap(draw, text, font, round(width * 0.8))
        step = round(points * 1.3)
        if points <= 12 or (step * len(lines) <= height * 0.7 and max(draw.textlength(l, font=font) for l in lines) <= width * 0.9):
            break
        points = round(points * 0.9)
    top = round(height * 0.88) - step * len(lines) if over else (height - step * len(lines)) // 2
    if over:
        shadow = Image.new("RGBA", size, (0, 0, 0, 0))
        shadow_draw = ImageDraw.Draw(shadow)
        for index, line in enumerate(lines):
            x = (width - shadow_draw.textlength(line, font=font)) / 2
            shadow_draw.text((x, top + index * step), line, font=font, fill=(0, 0, 0, 220), stroke_width=max(1, points // 16), stroke_fill=(0, 0, 0, 220))
        canvas = shadow.filter(ImageFilter.GaussianBlur(points / 14))
        draw = ImageDraw.Draw(canvas)
    for index, line in enumerate(lines):
        x = (width - draw.textlength(line, font=font)) / 2
        draw.text((x, top + index * step), line, font=font, fill=(245, 245, 245, 255))
    return canvas


# ── rendering ────────────────────────────────────────────────────────────────

@dataclass
class Canvas:
    """Everything needed to render one timeline at one size."""

    job: Job
    job_doc: dict
    media: dict[str, dict]
    items: dict[str, dict]
    rate: Fraction
    size: tuple[int, int]
    encoder: tuple[str, ...]
    originals: bool = False
    grade: Optional[object] = None  # (item, entry, source) -> (filters, note); set by the colour step
    photo_grade: Optional[object] = None  # (item, entry, path) -> graded picture; set by the colour step
    looks: dict[str, list[str]] = field(default_factory=dict)  # note -> media ids
    beneath: dict[str, tuple[str, int]] = field(default_factory=dict)  # see snapshot_backgrounds

    @property
    def notes(self) -> list[str]:
        """One line for each way of showing colour, not one for each clip."""
        return [f"{', '.join(sorted(ids))}: {note}" for note, ids in list(self.looks.items())]

    def source(self, entry: dict) -> Path:
        original = self.job.media_path(entry["path"], self.job_doc)
        graded = self.grade is not None and getattr(self.grade, "needs_original", None) is not None and self.grade.needs_original(entry)
        path = original if self.originals or graded else picture_source(self.job, entry, self.job_doc)
        if not path.is_file():
            raise RoughCutError(f"{entry['id']} is missing: {entry['path']}")
        return path

    def look(self, item: dict, entry: dict, source: Path) -> tuple[str, ...]:
        if self.grade is not None:
            filters, note = self.grade(item, entry, source)
        else:
            filters, note = _viewing(self.job, self.job_doc, entry, source)
        if note:
            ids = self.looks.setdefault(note, [])
            if entry["id"] not in ids:
                ids.append(entry["id"])
        return filters


def _viewing(job: Job, job_doc: dict, entry: dict, source: Path) -> tuple[tuple[str, ...], Optional[str]]:
    return _viewing_cached(
        json.dumps(entry.get("color") or {}, sort_keys=True), str(source),
        str(job.media_path(entry["path"], job_doc)), job_doc.get("viewing_lut"),
    )


@functools.lru_cache(maxsize=1024)
def _viewing_cached(color: str, source: str, original: str, lut: Optional[str]):
    return viewing_filters({"color": json.loads(color)}, Path(source), Path(original), lut)


# Every segment must carry the same tags, or the engine refuses to join them.
_TAGS = "setsar=1,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"

_TURNS = {90: ("transpose=1",), 180: ("hflip", "vflip"), 270: ("transpose=2",)}


def clip_chain(canvas: Canvas, item: dict, entry: dict, source: Path, first: int) -> tuple[list[str], str]:
    """Input options and filters that put programme frame ``first`` of an item at time 0.

    Reading starts half a source frame early, so a frame that begins on the In
    point is never lost to rounding.  Every output frame then shows the newest
    source frame that has started, with a quarter frame of tolerance for jitter.
    """
    rate = canvas.rate
    info = decode.probe(source)
    start = parse_fraction(item.get("in") or "0/1") + frames_to_seconds(first, rate)
    lead = 0
    if start < 0:  # a dissolve that needs picture from before the file starts
        lead = -int(start * rate // 1)
        start += frames_to_seconds(lead, rate)
        start = max(start, Fraction(0))
    # A dissolve may run past the end of the file.  Its last frame then stands still.
    start = min(start, max(Fraction(0), parse_fraction(entry["duration"]) - 2 / Fraction(info["rate"])))
    source_frame = 1 / Fraction(info["rate"])
    seek = max(Fraction(0), start - source_frame / 2)
    width, height = canvas.size
    chain = [
        f"setpts=PTS-{float(start - seek + source_frame / 4):.9f}/TB",
        f"fps={rate.numerator}/{rate.denominator}:start_time=0:round=up",
        *_TURNS.get(int(entry.get("rotate_fix") or 0) % 360, ()),
        *canvas.look(item, entry, source),
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=bicubic"
        ":out_color_matrix=bt709:out_range=tv",
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
        "format=yuv420p",
        f"tpad=start={lead}:start_mode=clone:stop=-1:stop_mode=clone",
        _TAGS,
    ]
    return [*decode.hwaccel_args(), "-ss", f"{float(seek):.6f}", "-i", str(source)], ",".join(chain)


def _raw_frames(command: list[str], frame_bytes: int, count: int, name: str) -> Iterator[np.ndarray]:
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=log)
        try:
            for _ in range(count):
                data = process.stdout.read(frame_bytes)
                if len(data) < frame_bytes:
                    process.wait()
                    log.seek(0)
                    tail = log.read().decode("utf-8", "replace").strip().splitlines()[-3:]
                    raise RoughCutError(f"could not read {name}: {' | '.join(tail) or 'it ended early'}")
                yield np.frombuffer(data, dtype=np.uint8)
        finally:
            process.kill()
            process.wait()


def item_frames(canvas: Canvas, item_id: Optional[str], start: int, count: int) -> Iterator[np.ndarray]:
    """Frames of one item for a programme range that may reach past its edges."""
    width, height = canvas.size
    if item_id is None:
        black = rgb_to_yuv(Image.new("RGB", canvas.size))
        for _ in range(count):
            yield black
        return
    item = canvas.items[item_id]
    first = start - item["at"]
    if item["type"] == "title":
        card = rgb_to_yuv(draw_title(item["text"], canvas.size, over=False))
        for _ in range(count):
            yield card
        return
    entry = canvas.media[item["media"]]
    if item["type"] == "photo":
        path = canvas.job.media_path(entry["path"], canvas.job_doc)
        rotate = int(entry.get("rotate_fix") or 0)
        photo = canvas.photo_grade(item, entry, path) if canvas.photo_grade is not None else None
        photo = photo if photo is not None else load_photo(path, rotate)
        if item.get("treatment") == "snapshot":
            from .photos import snapshot_frames

            under = None
            if item_id in canvas.beneath:
                frames = item_frames(canvas, *canvas.beneath[item_id], 1)
                under = next(frames)
                frames.close()
            yield from snapshot_frames(photo, under, canvas.size, item, first, count, canvas.rate)
            return
        yield from photo_frames(photo, canvas.size, item, first, count)
        return
    source = canvas.source(entry)
    options, chain = clip_chain(canvas, item, entry, source, first)
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", *options, "-map", "0:v:0", "-vf", chain,
               "-frames:v", str(count), "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"]
    yield from _raw_frames(command, width * height * 3 // 2, count, entry["path"])


def _output_args(canvas: Canvas, out: Path) -> list[str]:
    rate = canvas.rate
    scale = rate.numerator if rate.numerator >= 10000 else rate.numerator * 1000
    return [*canvas.encoder, "-bf", "0", "-g", str(max(1, round(rate) * 2)), "-pix_fmt", "yuv420p",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
            "-video_track_timescale", str(scale), "-an", "-map_metadata", "-1", "-f", "mp4", str(out)]


def _encode(canvas: Canvas, frames: Iterator[np.ndarray], out: Path) -> None:
    width, height = canvas.size
    rate = canvas.rate
    command = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p",
               "-s", f"{width}x{height}", "-r", f"{rate.numerator}/{rate.denominator}",
               "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
               "-i", "pipe:0", "-vf", _TAGS, *_output_args(canvas, out)]
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=log)
        try:
            for frame in frames:
                process.stdin.write(frame.tobytes())
        except BrokenPipeError:
            pass
        finally:
            try:
                process.stdin.close()
            except BrokenPipeError:
                pass
            process.wait()
        if process.returncode != 0:
            log.seek(0)
            tail = log.read().decode("utf-8", "replace").strip().splitlines()[-3:]
            raise RoughCutError(f"encoding the preview failed: {' | '.join(tail)}")


def _composite(canvas: Canvas, segment: Segment) -> Iterator[np.ndarray]:
    shown = item_frames(canvas, segment.a, segment.start, segment.frames)
    if segment.b is not None:
        incoming = item_frames(canvas, segment.b, segment.start, segment.frames)
        offset = segment.start - segment.fade_start

        def blended(a_frames, b_frames):
            for index, (a, b) in enumerate(zip(a_frames, b_frames)):
                yield mix(a, b, (offset + index + 0.5) / segment.fade_frames)

        shown = blended(shown, incoming)
    if not segment.texts:
        yield from shown
        return
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    for text_id in segment.texts:
        layer = Image.alpha_composite(layer, draw_title(canvas.items[text_id]["text"], canvas.size, over=True))
    over = layer_over(layer)
    for frame in shown:
        yield over(frame)


def frame_count(path: Path) -> int:
    completed = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries", "stream=nb_read_packets",
         "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    text = completed.stdout.strip().strip(",")
    return int(text) if text.isdigit() else -1


def _key(canvas: Canvas, segment: Segment) -> str:
    """Everything that decides the picture.  A moved but unchanged shot keeps its key."""
    parts: list = [RENDERER, segment.frames, canvas.size, str(canvas.rate), canvas.encoder]
    for item_id in (segment.a, segment.b):
        if item_id is None:
            parts.append(None)
            continue
        item = canvas.items[item_id]
        part = {k: item.get(k) for k in ("type", "in", "text", "treatment", "move", "layout", "focus")}
        part["first"] = segment.start - item["at"]
        if item["type"] == "photo":
            part["length"] = item["frames"]
            part["photo_renderer"] = PHOTO_RENDERER
            if item.get("treatment") == "snapshot" and item_id in canvas.beneath:
                other, frame = canvas.beneath[item_id]
                part["beneath"] = _key(canvas, Segment(frame, 1, other))
        if item.get("media"):
            entry = canvas.media[item["media"]]
            source = canvas.job.media_path(entry["path"], canvas.job_doc) if entry["kind"] == "photo" else canvas.source(entry)
            stat = source.stat()
            part["source"] = [str(source), stat.st_size, stat.st_mtime_ns, entry.get("rotate_fix")]
            if entry["kind"] == "video":
                part["look"] = list(canvas.look(item, entry, source))
            elif canvas.grade is not None and canvas.photo_grade is not None:
                part["look"] = canvas.grade.key(item, entry)
        parts.append(part)
    parts.append([segment.start - segment.fade_start, segment.fade_frames] if segment.b else None)
    parts.append([canvas.items[i]["text"] for i in segment.texts])
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:24]


def render_segment(canvas: Canvas, segment: Segment, folder: Path, prefix: str = "") -> tuple[Path, bool]:
    """Render one segment unless the same picture is already on disk.  Returns (path, was cached)."""
    out = folder / f"{prefix}{_key(canvas, segment)}.mp4"
    if out.is_file():
        return out, True
    partial = out.with_suffix(f".{segment.start}.part")
    item = canvas.items.get(segment.a) if segment.a else None
    plain = item is not None and segment.b is None and not segment.texts and item["type"] in ("clip", "broll", "map")
    try:
        if plain:
            entry = canvas.media[item["media"]]
            options, chain = clip_chain(canvas, item, entry, canvas.source(entry), segment.start - item["at"])
            decode.run_ffmpeg([*options, "-map", "0:v:0", "-vf", chain, "-frames:v", str(segment.frames),
                               "-fps_mode", "passthrough", *_output_args(canvas, partial)], f"rendering {item['id']}")
        else:
            _encode(canvas, _composite(canvas, segment), partial)
        count = frame_count(partial)
        if count != segment.frames:
            name = segment.a or "a gap"
            raise RoughCutError(f"{name} rendered {count} frames instead of {segment.frames}; its source may be damaged there")
        partial.replace(out)
    finally:
        partial.unlink(missing_ok=True)
    return out, False


def render_all(canvas: Canvas, segments: list[Segment], folder: Path, progress=None) -> tuple[list[Path], int]:
    """Render every segment in order.  Returns the files and how many were reused."""
    folder.mkdir(parents=True, exist_ok=True)
    done = 0
    files: list[Path] = []
    reused = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        for path, cached in pool.map(lambda s: render_segment(canvas, s, folder), segments):
            files.append(path)
            reused += cached
            done += 1
            if progress:
                progress(done, len(segments))
    return files, reused


def held_frames(canvas: Canvas, segments: list[Segment]) -> list[str]:
    """Places where a file has too little picture, so a frame stands still."""
    notes = []
    for segment in segments:
        for item_id in filter(None, (segment.a, segment.b)):
            item = canvas.items[item_id]
            if item["type"] not in ("clip", "broll", "map"):
                continue
            entry = canvas.media[item["media"]]
            start = parse_fraction(item["in"]) + frames_to_seconds(segment.start - item["at"], canvas.rate)
            end = start + frames_to_seconds(segment.frames, canvas.rate)
            short = max(-start, end - parse_fraction(entry["duration"]))
            if short > Fraction(3, 2) / canvas.rate:
                notes.append(
                    f"{item_id}: the file has no picture for {float(short):.2f} s of the "
                    f"{'dissolve' if segment.b else 'shot'}, so a frame stands still there"
                )
    return notes
