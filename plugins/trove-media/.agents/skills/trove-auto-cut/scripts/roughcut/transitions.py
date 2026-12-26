"""Ways one picture can turn into the next.

Every style is a dissolve in the timeline: same length, same sound cross fade,
same place in editor exports.  Only the picture in between differs.  Frames are
planar 4:2:0 in 8 or 10 bits and each style starts exactly on the outgoing
picture and ends exactly on the incoming one, so nothing jumps at its edges.
"""
from __future__ import annotations

import math

import numpy as np
from PIL import Image

STYLES = ("blur", "zoom", "wipe-left", "wipe-right", "slide-left", "slide-right", "slide-up", "light", "black")
WIPE_EDGE = 0.35  # width of a wipe's soft edge, as a share of the frame
ZOOM = 0.35  # how far the outgoing picture flies in
SETTLE = 0.18  # and how far the incoming one still has to settle


def smooth(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


def planes(frame: np.ndarray, size: tuple[int, int]) -> list[np.ndarray]:
    """Views of the brightness and the two colour planes."""
    width, height = size
    luma, chroma = width * height, width * height // 4
    return [frame[:luma].reshape(height, width),
            frame[luma:luma + chroma].reshape(height // 2, width // 2),
            frame[luma + chroma:].reshape(height // 2, width // 2)]


def _top(kind: np.dtype) -> int:
    return 255 if kind == np.uint8 else 1023


def _join(parts: list[np.ndarray], kind: np.dtype) -> np.ndarray:
    return np.concatenate([np.rint(part).clip(0, _top(kind)).astype(kind).ravel() for part in parts])


def _resize(plane: np.ndarray, size: tuple[int, int], how, box=None) -> np.ndarray:
    return np.asarray(Image.fromarray(plane.astype(np.float32)).resize(size, how, box=box))


def zoomed(frame: np.ndarray, size: tuple[int, int], box: tuple[float, float, float, float]) -> np.ndarray:
    """The part of a frame inside ``box`` (in brightness pixels), filling the frame."""
    parts = []
    for index, plane in enumerate(planes(frame, size)):
        part = box if index == 0 else tuple(edge / 2 for edge in box)
        parts.append(_resize(plane, plane.shape[::-1], Image.Resampling.BICUBIC, part))
    return _join(parts, frame.dtype)


def _closer(frame: np.ndarray, size: tuple[int, int], zoom: float) -> np.ndarray:
    if zoom <= 1.0005:
        return frame
    width, height = size
    left, top = width * (1 - 1 / zoom) / 2, height * (1 - 1 / zoom) / 2
    return zoomed(frame, size, (left, top, width - left, height - top))


def mix(a: np.ndarray, b: np.ndarray, share: float) -> np.ndarray:
    """A plain cross fade."""
    # Whole numbers with 16 bits of fraction: fast, and no steps in a slow fade.
    part = round(share * 65536)
    wide = a.astype(np.int64 if a.dtype == np.uint16 else np.int32)
    return (wide + ((b.astype(wide.dtype) - wide) * part + 32768 >> 16)).astype(a.dtype)


def _soft(frame: np.ndarray, size: tuple[int, int], amount: float) -> np.ndarray:
    """Out of focus by ``amount``, 0 to 1.  Blends between fixed blurs, so it never flickers."""
    if amount <= 0:
        return frame
    levels = [1, 4, 10, 24]  # shares of a 1080-line frame, in pixels
    place = min(len(levels) - 1.0001, amount * (len(levels) - 1))
    low = int(place)
    parts = []
    for plane in planes(frame, size):
        height, width = plane.shape

        def at(level: int) -> np.ndarray:
            if level == 1:
                return plane.astype(np.float32)
            step = max(1.0, level * size[1] / 1080 * (height / size[1]))
            small = _resize(plane, (max(2, round(width / step)), max(2, round(height / step))), Image.Resampling.BILINEAR)
            return _resize(small, (width, height), Image.Resampling.BICUBIC)

        first, second = at(levels[low]), at(levels[low + 1])
        parts.append(first + (second - first) * (place - low))
    return _join(parts, frame.dtype)


def _wipe(a: np.ndarray, b: np.ndarray, t: float, size: tuple[int, int], towards_left: bool) -> np.ndarray:
    edge = smooth(t) * (1 + WIPE_EDGE)
    parts = []
    for old, new in zip(planes(a, size), planes(b, size)):
        across = (np.arange(old.shape[1], dtype=np.float32) + 0.5) / old.shape[1]
        if towards_left:
            across = 1 - across
        share = np.clip((edge - across) / WIPE_EDGE, 0, 1)
        share = share * share * (3 - 2 * share)
        parts.append(old + (new.astype(np.float32) - old) * share)
    return _join(parts, a.dtype)


def _slide(a: np.ndarray, b: np.ndarray, t: float, size: tuple[int, int], direction: str) -> np.ndarray:
    """The incoming picture slides over the outgoing one, which moves away more slowly."""
    upright = direction == "up"
    length = size[1] if upright else size[0]
    moved = 2 * round(smooth(t) * length / 2)
    drift = 2 * round(moved * 0.35 / 2)
    parts = []
    for index, (old, new) in enumerate(zip(planes(a, size), planes(b, size))):
        if upright:
            old, new = old.T, new.T
        if direction == "right":
            old, new = old[:, ::-1], new[:, ::-1]
        half = 1 if index == 0 else 2
        shown, shift = moved // half, drift // half
        width = old.shape[1]
        out = np.empty(old.shape, np.float32)
        left = width - shown
        out[:, :left] = old[:, shift:shift + left]
        out[:, left:] = new[:, :shown]
        # A soft shadow under the edge gives the two pictures some depth.
        reach = min(left, max(1, width // 16))
        if shown and reach:
            shade = 1 - 0.45 * smooth(min(1.0, 4 * (1 - t))) * np.linspace(0, 1, reach, dtype=np.float32) ** 2
            floor = (16 if index == 0 else 128) * (1 if old.dtype == np.uint8 else 4)
            out[:, left - reach:left] = floor + (out[:, left - reach:left] - floor) * shade
        if direction == "right":
            out = out[:, ::-1]
        parts.append(out.T if upright else out)
    return _join(parts, a.dtype)


def _light(a: np.ndarray, b: np.ndarray, t: float, size: tuple[int, int], white: float) -> np.ndarray:
    """A warm band of light crosses the frame while one picture turns into the other."""
    parts = []
    strength = math.sin(math.pi * t) ** 1.5 * 0.85
    middle = -0.3 + 1.6 * smooth(t)
    share = smooth((t - 0.2) / 0.6)
    steps = 1 if a.dtype == np.uint8 else 4
    for index, (old, new) in enumerate(zip(planes(a, size), planes(b, size))):
        height, width = old.shape
        across = (np.arange(width, dtype=np.float32) + 0.5) / width
        down = (np.arange(height, dtype=np.float32)[:, None] + 0.5) / height
        glow = strength * np.exp(-(((across + 0.25 * (down - 0.5)) - middle) / 0.28) ** 2)
        mixed = old + (new.astype(np.float32) - old) * share
        if index == 0:
            mixed += np.maximum(white - mixed, 0) * glow
        else:
            mixed += ((128 + (-14 if index == 1 else 12)) * steps - mixed) * glow
        parts.append(mixed)
    return _join(parts, a.dtype)


def _black(a: np.ndarray, b: np.ndarray, t: float, size: tuple[int, int]) -> np.ndarray:
    shown, keep = (a, smooth(1 - 2 * t)) if t < 0.5 else (b, smooth(2 * t - 1))
    steps = 1 if a.dtype == np.uint8 else 4
    return _join([floor * steps + (plane - np.float32(floor * steps)) * keep
                  for floor, plane in zip((16, 128, 128), planes(shown, size))], a.dtype)


def blend(style: str | None, a: np.ndarray, b: np.ndarray, t: float, size: tuple[int, int], white: float = 235) -> np.ndarray:
    """The picture at ``t`` (0 to 1) between ``a`` and ``b``.  ``white`` is the brightness value of white."""
    if not style:
        return mix(a, b, t)
    if style == "blur":
        amount = math.sin(math.pi * t)
        return mix(_soft(a, size, amount), _soft(b, size, amount), smooth((t - 0.2) / 0.6))
    if style == "zoom":
        share = smooth((t - 0.15) / 0.6)
        old = _closer(a, size, 1 + ZOOM * t * t) if share < 1 else a
        new = _closer(b, size, 1 + SETTLE * (1 - t) ** 2) if share > 0 else b
        return mix(old, new, share)
    if style.startswith("wipe-"):
        return _wipe(a, b, t, size, style == "wipe-left")
    if style.startswith("slide-"):
        return _slide(a, b, t, size, style.removeprefix("slide-"))
    if style == "light":
        return _light(a, b, t, size, white)
    if style == "black":
        return _black(a, b, t, size)
    raise ValueError(f"unknown transition style {style!r}")
