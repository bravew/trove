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
import os
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from .progress import update as report_progress
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path
from typing import Iterator, Optional

import numpy as np
from PIL import Image, ImageCms, ImageColor, ImageDraw, ImageFilter, ImageOps

from . import color_math as cm
from . import decode
from .collage import COLLAGE_RENDERER, collage_frames, gallery_frames
from .color_probe import filter_value
from .common import Job, RoughCutError, frames_to_seconds, parse_fraction
from .fonts import TITLE_FONT_FILES, Face, bold_for, font_for, has_cjk, title_font_stamp
from .formats import HDR_TRANSFERS, TRANSFER_NAMES, Space, clip_rate, conversion, enlargement
from .metadata import _register_heif
from .sheets import picture_source, viewing_filters
from .timeline import GROUPS, main_track, shown_media, visible_tracks
from .transitions import blend

RENDERER = 4  # raise it when the same input would give a different picture
WORKERS = 3
# Each gallery is drawn by its own browser, one screenshot at a time, which leaves most cores idle.
GALLERY_WORKERS = max(1, min(6, (os.cpu_count() or 2) // 2))


@dataclass(frozen=True)
class Segment:
    """``frames`` programme frames from ``start`` showing ``a``, or a dissolve from ``a`` to ``b``."""

    start: int
    frames: int
    a: Optional[str]
    b: Optional[str] = None
    fade_start: int = 0
    fade_frames: int = 0
    style: Optional[str] = None  # see transitions.py
    # In a loop, the last shot is seen again at the start and the first at the end.
    shift_a: int = 0
    shift_b: int = 0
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
            pictures.append((start - before, start - before + length, previous["id"], item["id"], start - before, length,
                             transition.get("style"), 0, 0))
            start = start - before + length
        pictures.append((start, end, item["id"], None, 0, 0, None, 0, 0))
        previous = item
    return [span for span in pictures if span[1] > span[0]], texts


def _closed(pictures: list[tuple], loop: dict) -> list[tuple]:
    """The spans of a film whose last picture turns into its first, half at each end."""
    end, length = pictures[-1][1], loop["frames"]
    before = length // 2
    after = length - before
    first, last = pictures[0][2], pictures[-1][2]
    opened = [(max(after, span[0]), *span[1:]) if span[0] < after else span for span in pictures]
    opened = [(span[0], min(end - before, span[1]), *span[2:]) if span[1] > end - before else span for span in opened]
    return [
        (0, after, last, first, -before, length, loop.get("style"), end, 0),
        *(span for span in opened if span[1] > span[0]),
        (end - before, end, last, first, end - before, length, loop.get("style"), 0, -end),
    ]


def reach(timeline: dict) -> dict[str, tuple[int, int]]:
    """Frames each item is seen before and after its own range, because of a dissolve or the loop."""
    found: dict[str, list[int]] = {}
    for track in visible_tracks(timeline, "video"):
        previous = None
        for item in track.get("items", []):
            transition = item.get("transition") or {}
            length = transition.get("frames", 0) if transition.get("kind") == "dissolve" else 0
            found[item["id"]] = [0, 0]
            if length and previous and previous["at"] + previous["frames"] == item["at"]:
                found[item["id"]][0] = length // 2
                found[previous["id"]][1] = length - length // 2
            previous = item
    loop, main = (timeline.get("features") or {}).get("loop"), main_track(timeline)["items"]
    if loop and main:
        found[main[0]["id"]][0] = loop["frames"] // 2
        found[main[-1]["id"]][1] = loop["frames"] - loop["frames"] // 2
    return {key: (head, tail) for key, (head, tail) in found.items()}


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
        loop = (timeline.get("features") or {}).get("loop") if track is base else None
        if loop and pictures:
            pictures = _closed(pictures, loop)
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
        what = (*shown[2:], texts) if shown else (None, None, 0, 0, None, 0, 0, texts)
        previous = segments[-1] if segments else None
        if previous and (previous.a, previous.b, previous.fade_start, previous.fade_frames, previous.style,
                         previous.shift_a, previous.shift_b, previous.texts) == what:
            segments[-1] = Segment(previous.start, previous.frames + stop - start, *what)
        else:
            segments.append(Segment(start, stop - start, *what))
    return segments


def without_texts(segments: list[Segment]) -> list[Segment]:
    """The same picture with a title or subtitle no longer splitting it, for checks of the picture itself."""
    joined: list[Segment] = []
    for segment in segments:
        segment = replace(segment, texts=())
        if joined and replace(joined[-1], start=0, frames=0) == replace(segment, start=0, frames=0):
            joined[-1] = replace(joined[-1], frames=joined[-1].frames + segment.frames)
        else:
            joined.append(segment)
    return joined


# ── pictures in planar 4:2:0 ─────────────────────────────────────────────────

SDR = Space()


def frame_values(space: Space) -> tuple[int, type]:
    """``(steps per 8-bit step, array type)`` of planar frames."""
    return (1, np.uint8) if space.depth == 8 else (4, np.uint16)


def rgb_to_yuv(image: Image.Image, space: Space = SDR) -> np.ndarray:
    """Limited range, planar 4:2:0, in the layout of ``space.planar``.

    In an HDR film, white in a photo or a title becomes HDR reference white,
    the level that ordinary subjects have in HDR footage.
    """
    y, u, v = _to_planes(image, space)
    steps, kind = frame_values(space)
    planes = [plane.ravel() for plane in (y, u, v)]
    return (np.concatenate(planes) * steps).round().clip(0, 256 * steps - 1).astype(kind)


def _to_planes(image: Image.Image, space: Space) -> list[np.ndarray]:
    """Brightness and half-size colour planes as exact numbers on the 8-bit scale."""
    rgb = np.asarray(image.convert("RGB"), dtype=np.float32) / 255
    kr, kb = 0.2126, 0.0722
    if space.hdr:
        shape = rgb.shape
        rgb = cm.from_rec709(space.transfer)(rgb.reshape(-1, 3)).astype(np.float32).reshape(shape)
        kr, kb = 0.2627, 0.0593
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    y = kr * r + (1 - kr - kb) * g + kb * b
    height, width = y.shape

    def half(plane: np.ndarray) -> np.ndarray:
        return plane.reshape(height // 2, 2, width // 2, 2).mean(axis=(1, 3))

    u, v = half((b - y) / (2 - 2 * kb)), half((r - y) / (2 - 2 * kr))
    return [16 + 219 * y, 128 + 224 * u, 128 + 224 * v]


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


PHOTO_RENDERER = 5  # like RENDERER, for photos only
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
    board_size = tuple(2 * round(side * margin / 2) for side in size)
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


def move_box(move: str, progress: float, board: tuple[int, int], point=None, zoom: float = MOVE_ZOOM,
             *, glide: bool = False) -> tuple[float, float, float, float]:
    """The part of the board in view.  ``progress`` runs from 0 to 1 with a soft start and stop.

    With ``glide`` the picture is already moving when a transition brings it in
    and still moving when the next one takes it away.

    With a ``point``, a push-in ends on it, a push-out starts on it and a pan
    stops there.
    """
    eased = progress * progress * (3 - 2 * progress)
    if glide:
        eased = 0.7 * progress + 0.3 * eased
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


def photo_frames(photo: Image.Image, size: tuple[int, int], item: dict, first: int, count: int, space: Space = SDR,
                 seen: tuple[int, int] = (0, 0)) -> Iterator[np.ndarray]:
    """``seen`` is how long a transition shows the photo before and after its own range; the move covers that too."""
    move = item.get("move") or "none"
    focus = item.get("focus")
    if move == "none":
        still = rgb_to_yuv(photo_board(photo, size, focus=focus), space)
        for _ in range(count):
            yield still
        return
    zoom = focus_zoom(photo.size, size, focus) if focus else MOVE_ZOOM
    # A pan slides the view, so a whole photo needs a border to slide into.
    inset = 2 - zoom if move.startswith("pan") else 1.0
    board = photo_board(photo, size, zoom, focus, inset)
    point = board_point(photo.size, size, focus, zoom, inset) if focus else None
    head, tail = seen
    last = max(1, item["frames"] + head + tail - 1)
    steps, kind = frame_values(space)
    # The board is converted once and only then moved, in exact numbers.
    planes = [Image.fromarray(plane * steps) for plane in _to_planes(board, space)]
    for index in range(first + head, first + head + count):
        box = move_box(move, min(1.0, max(0.0, index / last)), board.size, point, zoom, glide=bool(head or tail))
        parts = [np.asarray(plane.resize(size if n == 0 else (size[0] // 2, size[1] // 2), Image.Resampling.BICUBIC,
                                         box=box if n == 0 else tuple(edge / 2 for edge in box))).ravel()
                 for n, plane in enumerate(planes)]
        yield np.concatenate(parts).round().clip(0, 256 * steps - 1).astype(kind)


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


def layer_over(layer: Image.Image, space: Space = SDR):
    """A function that lays an RGBA picture over a planar frame.  Only the part with something on it is touched."""
    box = layer.getchannel("A").getbbox()
    if box is None:
        return lambda frame: frame
    width, height = layer.size
    left, top, right, bottom = box[0] // 2 * 2, box[1] // 2 * 2, -(-box[2] // 2) * 2, -(-box[3] // 2) * 2
    part = layer.crop((left, top, right, bottom))
    wide, high = part.size
    alpha = np.asarray(part.getchannel("A"), dtype=np.float32) / 255
    small = alpha.reshape(high // 2, 2, wide // 2, 2).mean(axis=(1, 3))
    colour = rgb_to_yuv(part.convert("RGB"), space).astype(np.float32)
    luma, chroma = wide * high, wide * high // 4
    patches = []
    for offset, columns, half_size, weight, plane in (
        (0, width, 1, alpha, colour[:luma]),
        (width * height, width // 2, 2, small, colour[luma:luma + chroma]),
        (width * height * 5 // 4, width // 2, 2, small, colour[luma + chroma:]),
    ):
        rows = height // half_size
        patches.append((slice(offset, offset + rows * columns), (rows, columns), slice(top // half_size, bottom // half_size),
                        slice(left // half_size, right // half_size), 1 - weight, plane.reshape(weight.shape) * weight))
    kind = frame_values(space)[1]

    def over(frame: np.ndarray) -> np.ndarray:
        frame = frame.astype(kind)  # a copy: the same frame can be shown again
        for where, shape, rows, columns, keep, add in patches:
            plane = frame[where].reshape(shape)
            plane[rows, columns] = (plane[rows, columns] * keep + add).round()
        return frame

    return over


def _length(draw: ImageDraw.ImageDraw, text: str, font) -> float:
    return font.getlength(text) if isinstance(font, Face) else draw.textlength(text, font=font)


def _draw_text(draw: ImageDraw.ImageDraw, xy, text: str, font, **style) -> None:
    if isinstance(font, Face):
        font.draw(draw, xy, text, **style)
    else:
        draw.text(xy, text, font=font, **style)


def title_font(job: Job, features: dict) -> Optional[dict]:
    """``features.title_font`` with its font files found, beside the job or anywhere."""
    spec = features.get("title_font")
    if not spec:
        return None
    spec = dict(spec)
    for name in TITLE_FONT_FILES:
        if spec.get(name):
            path = Path(spec[name]).expanduser()
            path = path if path.is_absolute() else job.directory / path
            if not path.is_file():
                raise RoughCutError(f"title font is missing: {spec[name]}")
            spec[name] = str(path)
    return spec


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int) -> list[str]:
    lines: list[str] = []
    # Chinese and Japanese have no spaces, so those texts wrap by character.
    spaced = " " in text or text.isascii()
    parts = text.split() if spaced else list(text)
    for part in parts:
        trial = (f"{lines[-1]} {part}" if spaced else lines[-1] + part) if lines else part
        if lines and _length(draw, trial, font) <= width:
            lines[-1] = trial
        else:
            lines.append(part)
    return lines


TITLE_BREAK = " // "  # between the main line of a title and its second line
ACCENT = (255, 196, 61, 255)
FADES_S = {"big": (Fraction(1, 5), Fraction(1, 5)), "poster": (Fraction(1, 10), Fraction(1, 5)), "label": (Fraction(3, 10), Fraction(3, 10))}
LANDS = ("big", "poster")  # styles that arrive with a small zoom
TITLE_RENDERER = 4  # raise it when styled text is drawn differently, so no old picture is reused


def _fit(draw: ImageDraw.ImageDraw, text: str, points: int, box: tuple[int, int], bold: bool,
         fonts: Optional[dict] = None) -> tuple[list[str], object, int, int]:
    """``(lines, font, outline, points)`` of a text made smaller until it fits."""
    if fonts and not has_cjk(text):
        points = round(points * float(fonts.get("latin_scale") or 1))
    while True:
        if fonts:
            font, outline = Face(text, points, fonts), 0
        else:
            font, outline = bold_for(text, points) if bold else (font_for(text, points), 0)
        lines = _wrap(draw, text, font, box[0])
        if points <= 12 or (points * 1.25 * len(lines) <= box[1] and max(_length(draw, line, font) for line in lines) <= box[0]):
            return lines, font, outline, points
        points = round(points * 0.9)


def _styled_title(text: str, size: tuple[int, int], style: str, over: bool, raised: bool = False,
                  fonts: Optional[dict] = None) -> Image.Image:
    """``big`` in the middle, ``label`` at the top left, ``poster`` large and low, ``subtitle`` at the bottom."""
    width, height = size
    side = min(size)
    accent = (*ImageColor.getrgb(fonts["accent"]), 255) if fonts and fonts.get("accent") else ACCENT
    parts = [part for part in (text.split("\n") if style == "subtitle" else text.split(TITLE_BREAK)) if part.strip()]
    probe = ImageDraw.Draw(Image.new("L", (1, 1)))
    scales = {"big": (0.15, 0.062), "label": (0.066, 0.046), "poster": (0.2, 0.062), "subtitle": (0.052, 0.048)}[style]
    room = (round(width * (0.86 if style != "label" else 0.6)), round(height * {"big": 0.45, "poster": 0.26}.get(style, 0.2)))
    rows = []  # (line, font, outline, points, part number)
    for number, part in enumerate(parts):
        lines, font, outline, points = _fit(probe, part, round(side * scales[min(number, 1)]), room, style == "subtitle" or number == 0, fonts)
        rows += [(line, font, outline, points, number) for line in lines]
    tall = [round(points * 1.25) for *_, points, _ in rows]
    if style == "big":
        top = (height - sum(tall)) // 2
    elif style == "label":
        top = round(height * 0.08)
    else:
        top = round(height * (0.82 if raised and style == "poster" else 0.955)) - sum(tall)
    margin = round(width * 0.05)
    places, y = [], top
    for (line, font, outline, points, number), step in zip(rows, tall):
        x = margin + round(side * 0.022) if style == "label" else (width - _length(probe, line, font)) / 2
        places.append((x, y, line, font, outline, points, number))
        y += step
    canvas = Image.new("RGBA", size, (0, 0, 0, 0) if over else (12, 12, 14, 255))
    if over:
        shadow = Image.new("RGBA", size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(shadow)
        for x, y_at, line, font, outline, points, _ in places:
            _draw_text(draw, (x, y_at), line, font, fill=(0, 0, 0, 230), stroke_width=outline + max(1, points // 14), stroke_fill=(0, 0, 0, 230))
        canvas = shadow.filter(ImageFilter.GaussianBlur(max(1, side / (260 if style == "subtitle" else 130))))
    draw = ImageDraw.Draw(canvas)
    if style == "label":
        draw.rectangle((margin, top + round(side * 0.008), margin + max(2, round(side * 0.006)), y - round(side * 0.004)), fill=accent)
    for x, y_at, line, font, outline, points, number in places:
        # The second language has its own colour, so the eye finds its line.
        fill = (255, 226, 150, 255) if style == "subtitle" and number else accent if style == "poster" and not number else (250, 250, 250, 255)
        if over:  # a hard dark edge keeps small or bright text readable on grass and lights
            # A brush or serif face has fine strokes, which a heavy edge would swallow.
            edge = outline + max(1, round(points * (0.025 if fonts else 0.05 if style == "poster" else 0.06)))
            _draw_text(draw, (x, y_at), line, font, fill=(10, 10, 12, 255), stroke_width=edge, stroke_fill=(10, 10, 12, 255))
        _draw_text(draw, (x, y_at), line, font, fill=fill, stroke_width=outline, stroke_fill=fill)
    return canvas


def draw_title(text: str, size: tuple[int, int], *, over: bool, style: str = "plain", raised: bool = False,
               fonts: Optional[dict] = None) -> Image.Image:
    """A title: centred on a card, or low on the picture with a soft shadow.  See ``_styled_title`` for the others.

    ``raised`` leaves room for subtitles below a title that stands low.
    """
    if style != "plain":
        return _styled_title(text, size, style, over, raised, fonts)
    text = text.replace(TITLE_BREAK, " · ")
    width, height = size
    canvas = Image.new("RGBA", size, (0, 0, 0, 0) if over else (12, 12, 14, 255))
    draw = ImageDraw.Draw(canvas)
    points = round(min(width, height) * (0.06 if over else 0.085))
    while True:
        font = Face(text, points, fonts) if fonts else font_for(text, points)
        lines = _wrap(draw, text, font, round(width * 0.8))
        step = round(points * 1.3)
        if points <= 12 or (step * len(lines) <= height * 0.7 and max(_length(draw, l, font) for l in lines) <= width * 0.9):
            break
        points = round(points * 0.9)
    top = round(height * (0.78 if raised else 0.88)) - step * len(lines) if over else (height - step * len(lines)) // 2
    if over:
        shadow = Image.new("RGBA", size, (0, 0, 0, 0))
        shadow_draw = ImageDraw.Draw(shadow)
        for index, line in enumerate(lines):
            x = (width - _length(shadow_draw, line, font)) / 2
            _draw_text(shadow_draw, (x, top + index * step), line, font, fill=(0, 0, 0, 220), stroke_width=max(1, points // 16), stroke_fill=(0, 0, 0, 220))
        canvas = shadow.filter(ImageFilter.GaussianBlur(points / 14))
        draw = ImageDraw.Draw(canvas)
    for index, line in enumerate(lines):
        x = (width - _length(draw, line, font)) / 2
        _draw_text(draw, (x, top + index * step), line, font, fill=(245, 245, 245, 255))
    return canvas


def title_state(item: dict, frame: int, rate: Fraction) -> tuple[float, float]:
    """``(opacity, size)`` of a title on one of its frames.  Styled titles fade, and a large one lands with a small zoom."""
    fades = FADES_S.get(item.get("style", "plain"))
    if fades is None:
        return 1.0, 1.0
    head, tail = (max(1, min(item["frames"] // 3, round(rate * seconds))) for seconds in fades)
    come, go = min(1.0, (frame + 1) / head), min(1.0, (item["frames"] - frame) / tail)
    ease = 1 - (1 - come) ** 3
    return round(min(ease, go), 4), round(1 + 0.18 * (1 - ease), 4) if item["style"] in LANDS else 1.0


def label_state(item: dict, frame: int, rate: Fraction):
    """What a title shows on one of its frames: the number of a label's picture, or see ``title_state``."""
    if item.get("look"):
        from .labelfilm import picture_number

        return picture_number(item, frame, rate)
    return title_state(item, frame, rate)


def label_picture(names: list[Path], number: Optional[int]) -> Optional[Image.Image]:
    if number is None:
        return None
    with Image.open(names[number]) as picture:
        return picture.convert("RGBA")


def title_layer(art: Image.Image, opacity: float, zoom: float) -> Image.Image:
    """The drawn title at the opacity and size of one frame."""
    if zoom != 1:
        width, height = art.size
        wide, high = round(width * zoom), round(height * zoom)
        left, top = (wide - width) // 2, (high - height) // 2
        art = art.resize((wide, high), Image.Resampling.BICUBIC).crop((left, top, left + width, top + height))
    if opacity < 1:
        art = art.copy()
        art.putalpha(art.getchannel("A").point(lambda value: round(value * opacity)))
    return art


def _with_texts(canvas: Canvas, segment: Segment, shown: Iterator[np.ndarray]) -> Iterator[np.ndarray]:
    items = [canvas.items[text_id] for text_id in segment.texts]
    raised = any(item.get("style") == "subtitle" for item in items)
    art = [canvas.label(item) if item.get("look") else
           draw_title(item["text"], canvas.size, over=True, style=item.get("style", "plain"), raised=raised, fonts=canvas.title_font)
           for item in items]
    state, over = None, None
    for index, frame in enumerate(shown):
        now = [label_state(item, segment.start + index - item["at"], canvas.rate) for item in items]
        if now != state:
            layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
            for item, picture, at in zip(items, art, now):
                part = label_picture(picture, at) if item.get("look") else title_layer(picture, *at)
                layer = layer if part is None else Image.alpha_composite(layer, part)
            state, over = now, layer_over(layer, canvas.space)
        yield over(frame)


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
    grounds: dict[str, tuple[str, int]] = field(default_factory=dict)  # see labels.card_grounds
    seen: dict[str, tuple[int, int]] = field(default_factory=dict)  # see reach
    space: Space = SDR
    film: bool = False  # a finished film, not a preview: footage keeps its own colours and the finest scaler
    uneven: str = "motion"  # how a clip whose rate does not divide evenly is converted
    title_font: Optional[dict] = None  # the fonts titles are drawn with; see title_font()
    features: Optional[dict] = None  # the timeline's, for the gallery theme
    design: Optional[tuple[int, int]] = None  # the film's own size: a gallery is laid out for it and drawn at ``size``

    @property
    def notes(self) -> list[str]:
        """One line for each way of showing colour, not one for each clip."""
        return [f"{', '.join(sorted(ids))}: {note}" for note, ids in list(self.looks.items())]

    def photos(self, item: dict) -> list[tuple[dict, Path]]:
        """Every photo of an item with its file, in viewing order."""
        found = [(self.media[media_id], self.job.media_path(self.media[media_id]["path"], self.job_doc)) for media_id in shown_media(item)]
        for entry, path in found:
            if not path.is_file():
                raise RoughCutError(f"{entry['id']} is missing: {entry['path']}")
        return found

    def label(self, item: dict) -> list[Path]:
        """The drawn pictures of a label at this size."""
        from .labelfilm import pictures

        return pictures(self.job, item, self.size, self.design or self.size, self.rate, self.title_font)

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
            if self.film and (entry.get("color") or {}).get("profile") == "log":
                filters, note = (), "log footage as recorded, so it looks flat; turn the colour step on to convert it"
            else:
                filters, note = _viewing(self.job, self.job_doc, entry, source)
            transfer = (decode.probe(source).get("hdr") or {}).get("transfer")
            if transfer in HDR_TRANSFERS or self.space.hdr:
                filters, note = _between(self.job, filters, note, transfer, self.space, source)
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


_CUBES = threading.Lock()


def _between(job: Job, filters: tuple[str, ...], note: Optional[str], transfer: Optional[str], space: Space, source: Path):
    """Bring HDR and SDR video into the film's own space."""
    if transfer == space.transfer:
        return (), None
    steps, name = [], []
    if transfer in HDR_TRANSFERS:
        filters = ()
        steps.append(cm.to_rec709(transfer))
        name.append(TRANSFER_NAMES[transfer].lower())
        note = f"{TRANSFER_NAMES[transfer]} brought to {'the HDR of this film' if space.hdr else 'Rec.709'}"
    if space.hdr:
        steps.append(cm.from_rec709(space.transfer))
        name += ["rec709", TRANSFER_NAMES[space.transfer].lower()]
        note = note or "Rec.709 placed in the HDR film at normal brightness"
    path = job.color_dir / "cubes" / f"space-{'-'.join(name)}.cube"
    with _CUBES:
        if not path.is_file():
            cm.write_cube(path, cm.build_cube(cm.chain(steps))[0], f"trove-auto-cut {path.stem}")
    info = decode.probe(source)
    matrix = cm.matrix_name((info.get("hdr") or {}).get("space"), int(info["size"][1]))
    return (*filters, f"scale=in_color_matrix={matrix}:flags=bicubic,format=rgb48le,"
            f"lut3d=file={filter_value(str(path))}:interp=tetrahedral,scale=out_color_matrix={space.matrix}:out_range=tv,"
            "format=yuv420p10le"), note


_TURNS = {90: ("transpose=1",), 180: ("hflip", "vflip"), 270: ("transpose=2",)}


def _inside(picture: tuple[int, int], frame: tuple[int, int]) -> tuple[int, int]:
    """The even size of a whole picture inside the frame."""
    scale = min(frame[0] / picture[0], frame[1] / picture[1])
    return tuple(max(2, min(side, round(own * scale / 2) * 2)) for own, side in zip(picture, frame))


def _new_frames(start: Fraction, source_frame: Fraction, rate: Fraction, small: list[str], space: Space) -> tuple[Fraction, list[str]]:
    """Seek time and filters that make in-between frames from the motion.

    The filter needs a few recorded frames on both sides of a new one, so
    reading starts early.  Its output grid begins at time 0; the In point is
    put on that grid, and what comes before it is cut off.
    """
    seek = max(Fraction(0), start - source_frame * 7 / 2)
    ahead = -(-(start - seek) * rate // 1)  # whole programme frames before the In point
    fps = f"{rate.numerator}/{rate.denominator}"
    return seek, [
        *small, "settb=1/240000", f"setpts=PTS+{float(ahead / rate - (start - seek)):.9f}/TB",
        # The filter works on 8-bit frames only.
        "format=yuv420p", f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1",
        f"fps={fps}:start_time={float(ahead / rate):.9f}:round=near", f"setpts=PTS-{float(ahead / rate):.9f}/TB",
    ]


def _whole(canvas: Canvas, entry: dict, info: dict) -> tuple[int, int]:
    """The size a clip is shown at, before a turn that the user asked for."""
    width, height = canvas.size
    turned = int(entry.get("rotate_fix") or 0) % 180 == 90
    return _inside(decode.display_size(info), (height, width) if turned else (width, height))


def enlarging(canvas: Canvas, entry: dict, source: Path) -> Optional[tuple[str, ...]]:
    """Scaler flags and, after them, the sharpening filter of footage that has to grow; None for all other footage.

    A timeline without ``sharpen`` was made before this existed and keeps its picture.
    A preview made of small proxies is left alone, since the film is not made of them.
    """
    strength = (canvas.features or {}).get("sharpen")
    if strength is None or not canvas.originals:
        return None
    info = decode.probe(source)
    if enlargement(decode.display_size(info), _whole(canvas, entry, info)) == 1:
        return None
    flags = "lanczos+accurate_rnd"
    if not strength:
        return (flags,)
    if not decode.can_sharpen():
        ids = canvas.looks.setdefault("enlarged without sharpening, because this ffmpeg has no 'cas' filter", [])
        if entry["id"] not in ids:
            ids.append(entry["id"])
        return (flags,)
    return flags, f"cas=strength={strength:g}"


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
    shown = _whole(canvas, entry, info)
    scaler, *sharpen = enlarging(canvas, entry, source) or ("bicubic",)
    # A preview shrinks the frames before anything else touches them.  A film
    # keeps the finer scaler, and most of its clips need no scaling at all.
    shrink = None if canvas.film else decode.gpu_scale(source, shown)
    how = conversion(clip_rate(entry), rate, canvas.uneven)
    small = [shrink[1]] if shrink else []
    if not shrink and shown[0] < decode.display_size(info)[0]:
        small = [f"scale={shown[0]}:{shown[1]}:flags=bicubic"]
    if how == "motion":
        seek, timing = _new_frames(start, source_frame, rate, small, canvas.space)
    else:
        early = source_frame / 2 if how == "nearest" and clip_rate(entry) >= 2 * rate else source_frame / 4
        timing = [f"setpts=PTS-{float(start - seek + early):.9f}/TB",
                  f"fps={rate.numerator}/{rate.denominator}:start_time=0:round=up", *small]
    looks = canvas.look(item, entry, source)
    stated = ""
    # Without a name in the file, the scaler takes YUV for BT.601 and shifts the colours of HD footage.
    # Frames that a grade or LUT has made already say what they are.
    if not looks and (info.get("hdr") or {}).get("space") in (None, "unknown"):
        stated = f":in_color_matrix={cm.matrix_name(None, int(info['size'][1]))}"
    chain = [
        *timing,
        *_TURNS.get(int(entry.get("rotate_fix") or 0) % 360, ()),
        *looks,
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags={scaler}"
        f"{stated}:out_color_matrix={canvas.space.matrix}:out_range=tv",
        f"format={canvas.space.planar}",
        *sharpen,
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
        f"tpad=start={lead}:start_mode=clone:stop=-1:stop_mode=clone",
        canvas.space.tags,
    ]
    return [*(shrink[0] if shrink else decode.hwaccel_args()), "-ss", f"{float(seek):.6f}", "-i", str(source)], ",".join(chain)


# A file whose picture stops a few frames before its stated length holds its last frame for them.
MAX_HELD_FRAMES = 6


def _raw_frames(command: list[str], samples: int, count: int, name: str, kind: type = np.uint8) -> Iterator[np.ndarray]:
    """``count`` frames from an ffmpeg command, read again in software if the hardware decoder gives up."""
    frame_bytes = samples * np.dtype(kind).itemsize
    software = decode.software_command(command)
    attempts = [command] if software == command else [command, software]
    done, last, tail = 0, None, []
    for attempt in attempts:
        with tempfile.TemporaryFile() as log:
            process = subprocess.Popen(attempt, stdout=subprocess.PIPE, stderr=log)
            try:
                for index in range(count):
                    data = process.stdout.read(frame_bytes)
                    if len(data) < frame_bytes:
                        process.wait()
                        log.seek(0)
                        tail = log.read().decode("utf-8", "replace").strip().splitlines()[-3:]
                        break
                    if index >= done:  # frames the first attempt already gave are read past
                        done, last = index + 1, data
                        yield np.frombuffer(data, dtype=kind)
            finally:
                process.kill()
                process.wait()
        if done == count:
            return
    if last is None or count - done > MAX_HELD_FRAMES:
        raise RoughCutError(f"could not read {name}: {' | '.join(tail) or 'it ended early'}")
    print(f"warning: {name} ended {count - done} frame(s) early; its last frame is held", file=sys.stderr)
    for _ in range(count - done):
        yield np.frombuffer(last, dtype=kind)


def _gallery_frames(canvas: Canvas, item: dict, first: int, count: int) -> Iterator[np.ndarray]:
    """Frames of a gallery out of the video its page was drawn to."""
    from .photoclip import gallery_film

    if item.get("bookend"):
        from .scene_film import scene_film

        path, handle = scene_film(canvas, item)
        first = min(first, item["frames"] - 1)
    else:
        path, handle = gallery_film(canvas, item)
    width, height = canvas.size
    begin = max(0, handle + first)
    # Half a frame early, so rounding never lands on the next picture.
    seek = max(Fraction(0), frames_to_seconds(begin, canvas.rate) - 1 / (2 * canvas.rate))
    pixels = "rgb24" if canvas.space.hdr else canvas.space.planar
    chain = f"scale=in_color_matrix=bt709:in_range=tv:out_range=pc:flags=accurate_rnd+full_chroma_int,format={pixels}" if canvas.space.hdr else f"format={pixels}"
    if item.get("bookend") and (first < 0 or first + count > item["frames"]):
        # The same held edges as Remotion when a transition reaches past the scene.
        chain += f",tpad=start={max(0, -first)}:start_mode=clone:stop=-1:stop_mode=clone"
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", *decode.hwaccel_args(), *([] if begin == 0 else ["-ss", f"{float(seek):.6f}"]), "-i", str(path),
               "-map", "0:v:0", "-vf", chain, "-frames:v", str(count), "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"]
    if canvas.space.hdr:
        for frame in _raw_frames(command, width * height * 3, count, item["id"]):
            yield rgb_to_yuv(Image.fromarray(frame.reshape(height, width, 3)), canvas.space)
    else:
        yield from _raw_frames(command, width * height * 3 // 2, count, item["id"], frame_values(canvas.space)[1])


def _label_card(canvas: Canvas, item: dict, first: int, count: int) -> Iterator[np.ndarray]:
    """A label on a card of its own, over a dark and soft view of the shot beside it."""
    from .labelfilm import card_ground

    under = None
    if item["id"] in canvas.grounds:
        frames = item_frames(canvas, *canvas.grounds[item["id"]], 1)
        under = next(frames)
        frames.close()
    ground = card_ground(under, canvas.size, canvas.space)
    names, state, shown = canvas.label(item), -1, ground
    for frame in range(first, first + count):
        now = label_state(item, frame, canvas.rate)
        if now != state:
            part = label_picture(names, now)
            state, shown = now, ground if part is None else layer_over(part, canvas.space)(ground)
        yield shown


def item_frames(canvas: Canvas, item_id: Optional[str], start: int, count: int) -> Iterator[np.ndarray]:
    """Frames of one item for a programme range that may reach past its edges."""
    width, height = canvas.size
    if item_id is None:
        black = rgb_to_yuv(Image.new("RGB", canvas.size), canvas.space)
        for _ in range(count):
            yield black
        return
    item = canvas.items[item_id]
    first = start - item["at"]
    if item.get("bookend"):
        yield from _gallery_frames(canvas, item, first, count)
        return
    if item["type"] == "title" and item.get("look"):
        yield from _label_card(canvas, item, first, count)
        return
    if item["type"] == "title":
        card = rgb_to_yuv(draw_title(item["text"], canvas.size, over=False, style=item.get("style", "plain"),
                                     fonts=canvas.title_font), canvas.space)
        for _ in range(count):
            yield card
        return
    entry = canvas.media[item["media"]]
    if item["type"] == "photo" and item.get("treatment") in GROUPS:
        from .photoclip import can_draw

        if item["treatment"] == "gallery" and can_draw():
            yield from _gallery_frames(canvas, item, first, count)
            return
        photos = []
        for panel, path in canvas.photos(item):
            photo = canvas.photo_grade(item, panel, path) if canvas.photo_grade is not None else None
            photos.append(photo if photo is not None else load_photo(path, int(panel.get("rotate_fix") or 0)))
        draw = gallery_frames if item["treatment"] == "gallery" else collage_frames
        for frame in draw(photos, canvas.size, item, first, count, canvas.rate, canvas.seen.get(item_id, (0, 0))):
            yield rgb_to_yuv(frame, canvas.space)
        return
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
            yield from snapshot_frames(photo, under, canvas.size, item, first, count, canvas.rate, canvas.space)
            return
        yield from photo_frames(photo, canvas.size, item, first, count, canvas.space, canvas.seen.get(item_id, (0, 0)))
        return
    source = canvas.source(entry)
    options, chain = clip_chain(canvas, item, entry, source, first)
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", *options, "-map", "0:v:0", "-vf", chain,
               "-frames:v", str(count), "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"]
    yield from _raw_frames(command, width * height * 3 // 2, count, entry["path"], frame_values(canvas.space)[1])


def _output_args(canvas: Canvas, out: Path) -> list[str]:
    rate = canvas.rate
    scale = rate.numerator if rate.numerator >= 10000 else rate.numerator * 1000
    pixels = [] if "-pix_fmt" in canvas.encoder else ["-pix_fmt", canvas.space.planar]
    return [*canvas.encoder, "-bf", "0", "-g", str(max(1, round(rate) * 2)), *pixels, *canvas.space.options,
            "-video_track_timescale", str(scale), "-an", "-map_metadata", "-1", "-f", "mp4", str(out)]


def _encode(canvas: Canvas, frames: Iterator[np.ndarray], out: Path) -> None:
    width, height = canvas.size
    rate = canvas.rate
    command = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", canvas.space.planar,
               "-s", f"{width}x{height}", "-r", f"{rate.numerator}/{rate.denominator}",
               *canvas.space.options, "-i", "pipe:0", "-vf", canvas.space.tags, *_output_args(canvas, out)]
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
    shown = item_frames(canvas, segment.a, segment.start + segment.shift_a, segment.frames)
    if segment.b is not None:
        incoming = item_frames(canvas, segment.b, segment.start + segment.shift_b, segment.frames)
        offset = segment.start - segment.fade_start
        white = float(rgb_to_yuv(Image.new("RGB", (2, 2), "white"), canvas.space)[0])

        def blended(a_frames, b_frames):
            for index, (a, b) in enumerate(zip(a_frames, b_frames)):
                yield blend(segment.style, a, b, (offset + index + 0.5) / segment.fade_frames, canvas.size, white)

        shown = blended(shown, incoming)
    yield from _with_texts(canvas, segment, shown) if segment.texts else shown


def frame_count(path: Path) -> int:
    completed = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries", "stream=nb_read_packets",
         "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    text = completed.stdout.strip().strip(",")
    return int(text) if text.isdigit() else -1


def _key(canvas: Canvas, segment: Segment) -> str:
    """Everything that decides the picture.  A moved but unchanged shot keeps its key."""
    parts: list = [RENDERER, segment.frames, canvas.size, str(canvas.rate), canvas.encoder, canvas.space.depth, canvas.space.transfer]
    for item_id, shift in ((segment.a, segment.shift_a), (segment.b, segment.shift_b)):
        if item_id is None:
            parts.append(None)
            continue
        item = canvas.items[item_id]
        part = {k: item.get(k) for k in ("type", "in", "text", "treatment", "move", "layout", "focus")}
        if item["type"] == "title":
            part["style"] = [item.get("style", "plain"), TITLE_RENDERER]
            if item.get("bookend"):
                from .scene_film import scene_name

                part["bookend"] = scene_name(canvas, item)
        if item.get("look"):
            from .labelfilm import CARD_RENDERER, label_name

            part["label"] = [CARD_RENDERER, label_name(canvas, item), item["frames"]]
            if item_id in canvas.grounds:
                other, frame = canvas.grounds[item_id]
                part["ground"] = _key(canvas, Segment(frame, 1, other))
        if item["type"] == "title" and canvas.title_font:
            part["font"] = title_font_stamp(canvas.title_font)
        part["first"] = segment.start + shift - item["at"]
        if item["type"] == "photo":
            part["length"] = item["frames"]
            part["photo_renderer"] = PHOTO_RENDERER
            part["seen"] = canvas.seen.get(item_id, (0, 0))
            if item.get("treatment") == "snapshot" and item_id in canvas.beneath:
                other, frame = canvas.beneath[item_id]
                part["beneath"] = _key(canvas, Segment(frame, 1, other))
            if item.get("treatment") == "gallery":
                from .photoclip import gallery_name

                part["gallery"] = gallery_name(canvas, item)
            if item.get("treatment") in GROUPS:
                part["panels"] = [COLLAGE_RENDERER]
                for panel, path in canvas.photos(item)[1:]:
                    stat = path.stat()
                    look = canvas.grade.key(item, panel) if canvas.grade is not None and canvas.photo_grade is not None else None
                    part["panels"].append([str(path), stat.st_size, stat.st_mtime_ns, panel.get("rotate_fix"), look])
        if item.get("media"):
            entry = canvas.media[item["media"]]
            source = canvas.job.media_path(entry["path"], canvas.job_doc) if entry["kind"] == "photo" else canvas.source(entry)
            stat = source.stat()
            part["source"] = [str(source), stat.st_size, stat.st_mtime_ns, entry.get("rotate_fix")]
            if entry["kind"] == "video":
                part["look"] = list(canvas.look(item, entry, source))
                part["rate"] = conversion(clip_rate(entry), canvas.rate, canvas.uneven)
                grown = enlarging(canvas, entry, source)
                if grown:
                    part["enlarged"] = grown
            elif canvas.grade is not None and canvas.photo_grade is not None:
                part["look"] = canvas.grade.key(item, entry)
        parts.append(part)
    parts.append([segment.start - segment.fade_start, segment.fade_frames, segment.style] if segment.b else None)
    for item in (canvas.items[i] for i in segment.texts):
        style = item.get("style", "plain")
        if item.get("look"):
            from .labelfilm import label_name

            parts.append([label_name(canvas, item), segment.start - item["at"], item["frames"]])
            continue
        parts.append([item["text"], style, TITLE_RENDERER, *([segment.start - item["at"], item["frames"]] if style in FADES_S else []),
                      *([title_font_stamp(canvas.title_font)] if canvas.title_font else [])])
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


def _draw_galleries(canvas: Canvas, segments: list[Segment], folder: Path) -> None:
    """Draw the galleries that these segments still need, several at a time.

    A gallery spans neighbouring segments, so segment workers that draw it on
    demand wait for one another and mostly one browser runs at a time.
    """
    from .photoclip import can_draw, gallery_film

    wanted: dict[str, dict] = {}
    for segment in segments:
        shown = [canvas.items[i] for i in (segment.a, segment.b) if i is not None]
        galleries = [item for item in shown
                     if item["type"] == "photo" and item.get("treatment") == "gallery" and not item.get("bookend")]
        if galleries and not (folder / f"{_key(canvas, segment)}.mp4").is_file():
            wanted.update((item["id"], item) for item in galleries)
    if not wanted or not can_draw():
        return

    def draw(item: dict) -> None:
        try:
            gallery_film(canvas, item)
        except (OSError, RoughCutError):
            pass  # Its segment draws it again, with fewer browsers running, and reports the error.

    report_progress("galleries", galleries_done=0, galleries_total=len(wanted))
    with ThreadPoolExecutor(GALLERY_WORKERS) as pool:
        for done, future in enumerate(as_completed([pool.submit(draw, item) for item in wanted.values()]), 1):
            future.result()
            report_progress("galleries", galleries_done=done)


def render_all(canvas: Canvas, segments: list[Segment], folder: Path) -> tuple[list[Path], int]:
    """Render every segment in order.  Returns the files and how many were reused."""
    folder.mkdir(parents=True, exist_ok=True)
    _draw_galleries(canvas, segments, folder)
    frames = reused = 0
    report_progress("picture", frames_done=0, segments_done=0, segments_total=len(segments), reused=0)
    with ThreadPoolExecutor(WORKERS) as pool:
        futures = {pool.submit(render_segment, canvas, s, folder): s for s in segments}
        for done, future in enumerate(as_completed(futures), 1):
            _, cached = future.result()
            reused += cached
            frames += futures[future].frames
            report_progress("picture", frames_done=frames, segments_done=done, reused=reused)
    # Dict insertion order preserves the timeline even when later shots finish first.
    return [future.result()[0] for future in futures], reused


def shallow_shots(canvas: Canvas, segments: list[Segment]) -> list[str]:
    """Shots that lose bit depth in a deep film, because the motion filter works in 8-bit."""
    if canvas.space.depth <= 8:
        return []
    shots = []
    for item_id in dict.fromkeys(i for segment in segments for i in (segment.a, segment.b) if i is not None):
        item = canvas.items[item_id]
        if item["type"] not in ("clip", "broll", "map"):
            continue
        entry = canvas.media[item["media"]]
        depth = (decode.probe(canvas.source(entry)).get("hdr") or {}).get("bit_depth") or 8
        if depth > 8 and conversion(clip_rate(entry), canvas.rate, canvas.uneven) == "motion":
            shots.append(item_id)
    if not shots:
        return []
    return [f"{', '.join(shots)}: new frames were made from the motion in 8-bit, so fine shades are lost there; "
            "'storyboard build --uneven-rates nearest' keeps the depth, but movement can stutter"]


def held_frames(canvas: Canvas, segments: list[Segment]) -> list[str]:
    """Places where a file has too little picture, so a frame stands still."""
    notes = []
    for segment in segments:
        for item_id, shift in ((segment.a, segment.shift_a), (segment.b, segment.shift_b)):
            if item_id is None:
                continue
            item = canvas.items[item_id]
            if item["type"] not in ("clip", "broll", "map"):
                continue
            entry = canvas.media[item["media"]]
            start = parse_fraction(item["in"]) + frames_to_seconds(segment.start + shift - item["at"], canvas.rate)
            end = start + frames_to_seconds(segment.frames, canvas.rate)
            short = max(-start, end - parse_fraction(entry["duration"]))
            if short > Fraction(3, 2) / canvas.rate:
                notes.append(
                    f"{item_id}: the file has no picture for {float(short):.2f} s of the "
                    f"{'dissolve' if segment.b else 'shot'}, so a frame stands still there"
                )
    return notes
