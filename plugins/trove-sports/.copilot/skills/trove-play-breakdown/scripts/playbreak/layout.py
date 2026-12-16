"""Measured drawing and layout audit for portrait graphics.

Coordinates are design units: a fixed design width per layout (1080 portrait, 1920
horizontal) and a design height that follows the output aspect ratio. `Sheet` records what it
draws; `audit` judges those records alone, so a placement bug cannot excuse itself.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .config import DATA, ConfigError, read_yaml

PW, PH = 1080, 1920
Box = tuple[float, float, float, float]
Point = tuple[float, float]
Color = tuple[int, int, int]
Font = tuple[str, int] | None
# Scripts without spaces may break after any character.
_WRAP = re.compile(r"[぀-ヿ㐀-鿿＀-￯、。]\s*|[^\s぀-ヿ㐀-鿿＀-￯、。]+\s*")


@dataclass(frozen=True)
class Mask:
    name: str
    version: int
    safe: Box
    blocked: tuple[Box, ...]


@dataclass(frozen=True)
class Item:
    name: str
    box: Box
    critical: bool = True
    line: tuple[Point, Point] | None = None  # A leader is tested along its length, not by its box.


def load_masks(platforms: tuple[str, ...], path: Path | None = None,
               design: tuple[float, float] = (PW, PH)) -> tuple[Mask, ...]:
    path = path or DATA / "masks.yaml"
    data = read_yaml(path)
    if type(data.get("version")) is not int or not isinstance(data.get("platforms"), dict):
        raise ConfigError(f"{path}: needs an integer version and platforms")

    def box(value: object, where: str) -> Box:
        if (not isinstance(value, list) or len(value) != 4
                or not all(type(v) in (int, float) and 0 <= v <= 1 for v in value)
                or value[0] >= value[2] or value[1] >= value[3]):
            raise ConfigError(f"{path}: {where} must be [left, top, right, bottom] fractions")
        return value[0] * design[0], value[1] * design[1], value[2] * design[0], value[3] * design[1]

    masks = []
    for name in platforms:
        entry = data["platforms"].get(name)
        if not isinstance(entry, dict):
            raise ConfigError(f"{path}: no mask for {name}")
        masks.append(Mask(name, data["version"], box(entry.get("safe"), f"{name}.safe"),
                          tuple(box(b, f"{name}.blocked") for b in entry.get("blocked") or [])))
    return tuple(masks)


def overlap(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def inside(a: Box, b: Box) -> bool:
    return a[0] >= b[0] - 0.5 and a[1] >= b[1] - 0.5 and a[2] <= b[2] + 0.5 and a[3] <= b[3] + 0.5


def crosses(line: tuple[Point, Point], box: Box) -> bool:
    """Whether a segment passes through the interior of a box (Liang-Barsky)."""
    (x0, y0), (x1, y1) = line
    near, far = 0.0, 1.0
    for start, delta, low, high in ((x0, x1 - x0, box[0], box[2]), (y0, y1 - y0, box[1], box[3])):
        if abs(delta) < 1e-9:
            if not low < start < high:
                return False
            continue
        a, b = sorted(((low - start) / delta, (high - start) / delta))
        near, far = max(near, a), min(far, b)
    return far - near > 1e-6


def audit(items: list[Item], contacts: list[Box], masks: tuple[Mask, ...],
          size: tuple[float, float] = (PW, PH)) -> list[dict]:
    """Every unresolved collision. `contacts` are the hands-and-ball regions to keep clear."""
    found = []

    def report(problem: str, item: Item, other: str = "") -> None:
        found.append({"problem": problem, "item": item.name, "other": other, "critical": item.critical})

    def hits(item: Item, box: Box) -> bool:
        return crosses(item.line, box) if item.line else overlap(item.box, box)

    for i, item in enumerate(items):
        for mask in masks if item.critical else ():
            if not inside(item.box, mask.safe) or any(hits(item, b) for b in mask.blocked):
                report("outside safe area", item, mask.name)
        if not inside(item.box, (0, 0, *size)):
            report("off canvas", item)
        if any(hits(item, box) for box in contacts):
            report("covers contact", item)
        for other in items[i + 1:]:
            if item.line and other.line:
                continue
            first, second = (other, item) if other.line else (item, other)
            if hits(first, second.box) and not (first.line and first.name.split(":")[-1] == second.name):
                report("labels collide", item if item.critical else other, (other if item.critical else item).name)
    return found


def mask_overlay(image: Image.Image, mask: Mask) -> Image.Image:
    """Dim what a platform may cover, for visual review."""
    s = image.width / PW
    shade = Image.new("RGBA", image.size, (196, 24, 58, 120))
    shade.paste((0, 0, 0, 0), tuple(round(v * s) for v in mask.safe))
    for box in mask.blocked:
        shade.paste((196, 24, 58, 170), tuple(round(v * s) for v in box))
    return Image.alpha_composite(image.convert("RGBA"), shade).convert("RGB")


@lru_cache(maxsize=256)
def _font(path: Font, size: int) -> ImageFont.ImageFont:
    return ImageFont.truetype(path[0], size, index=path[1]) if path else ImageFont.load_default(size=size)


@lru_cache(maxsize=512)
def _covers(path: Font, char: str) -> bool:
    """Whether a font draws a character as anything but its missing-glyph box."""
    font = _font(path, 32)
    return char.isspace() or bytes(font.getmask(char)) != bytes(font.getmask("\U0010fffd"))


def _unicode(text: str) -> bool:
    return any(ord(c) >= 0x100 and not unicodedata.name(c, "").startswith("LATIN") for c in text
               if unicodedata.category(c)[0] in "LM")


def _wrap(text: str, font: ImageFont.ImageFont, width: float) -> tuple[str, ...]:
    lines = [""]
    for word in _WRAP.findall(text):
        if lines[-1] and font.getlength((lines[-1] + word).rstrip()) > width:
            lines.append("")
        lines[-1] += word
    return tuple(lines)  # Trailing spaces stay, so character offsets match the source text.


@lru_cache(maxsize=2048)
def _fit(text: str, path: Font, size: int, width: float, count: int, minimum: int,
         s: float) -> tuple[tuple[str, ...], ImageFont.ImageFont, int]:
    """Largest size that fits `count` lines. At the minimum it overflows and the audit reports it."""
    while True:
        font = _font(path, max(1, round(size * s)))
        lines = _wrap(text, font, width * s)
        if size <= minimum or (len(lines) <= count and all(font.getlength(line.rstrip()) <= width * s for line in lines)):
            return lines, font, size
        size = max(minimum, size - 2)


class Sheet:
    """Antialiased shapes on an RGB array, with measured text painted last."""

    def __init__(self, pixels: np.ndarray, fonts: dict[str, Font],
                 design_width: float = PW, design_height: float = PH):
        self.a = pixels
        self.dw, self.dh = design_width, design_height
        self.s = pixels.shape[1] / design_width
        self.fonts = fonts
        self.items: list[Item] = []
        self.contacts: list[Box] = []
        self.safe: Box | None = None  # Critical text prefers positions inside this box...
        self.keepout: list[Box] = []  # ...and outside these platform controls.
        self._text: list[tuple] = []

    def replay_icon(self, box: Box, ink: Color, background: Color, alpha: float = 0.64) -> None:
        """Compact circular-return replay bug; one translucent plate, no provider label."""
        x0, y0, x1, y1 = box
        self.rect_alpha(box, background, alpha, radius=4)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        r = min(x1 - x0, y1 - y0) * 0.29
        arc = [(cx + r * math.cos(a), cy + r * math.sin(a))
               for a in np.linspace(-0.8, 4.1, 32)]
        self.line(arc, ink, 2.0)
        tip = arc[-1]
        self.poly([tip, (tip[0] + r * 0.7, tip[1] - r * 0.15),
                   (tip[0] + r * 0.15, tip[1] + r * 0.65)], ink)
        self.items.append(Item("replay_tag", box, False))

    def _xy(self, points: list[Point]) -> np.ndarray:
        return np.rint(np.asarray(points, float) * self.s * 16).astype(np.int32)

    def _px(self, width: float) -> int:
        return max(1, round(width * self.s))

    def _blend(self, y0: int, y1: int, x0: int, x1: int, color: Color, weight: np.ndarray) -> None:
        """Mix `color` into a region with a per-pixel weight in 0..1 (zero weight leaves pixels exact)."""
        roi = self.a[y0:y1, x0:x1]
        weight = np.ascontiguousarray(weight, np.float32)
        fill = np.empty_like(roi)
        fill[:] = color
        self.a[y0:y1, x0:x1] = cv2.blendLinear(roi, fill, 1.0 - weight, weight)

    def line(self, points: list[Point], color: Color, width: float, *, closed: bool = False) -> None:
        if len(points) > 1:
            cv2.polylines(self.a, [self._xy(points)], closed, color, self._px(width), cv2.LINE_AA, 4)

    def dashes(self, points: list[Point], color: Color, width: float, *, dash: float = 22, gap: float = 14) -> None:
        at = 0.0
        for a, b in zip(points, points[1:]):
            length = math.dist(a, b)
            if not length:
                continue
            start = -(at % (dash + gap))
            while start < length:
                u, v = max(0.0, start) / length, min(length, start + dash) / length
                if v > u:
                    self.line([tuple(p + (q - p) * t for p, q in zip(a, b)) for t in (u, v)], color, width)
                start += dash + gap
            at += length

    def poly(self, points: list[Point], color: Color, outline: Color | None = None, width: float = 3) -> None:
        cv2.fillPoly(self.a, [self._xy(points)], color, cv2.LINE_AA, 4)
        if outline:
            self.line(points, outline, width, closed=True)

    def disc(self, p: Point, radius: float, color: Color | None, outline: Color | None = None, width: float = 4) -> None:
        center, r = tuple(int(v) for v in self._xy([p])[0]), round(radius * self.s * 16)
        if color:
            cv2.circle(self.a, center, r, color, -1, cv2.LINE_AA, 4)
        if outline:
            cv2.circle(self.a, center, r, outline, self._px(width), cv2.LINE_AA, 4)

    def rect(self, box: Box, color: Color) -> None:
        x0, y0, x1, y1 = (round(v * self.s) for v in box)
        self.a[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = color

    def poly_alpha(self, points: list[Point], color: Color, alpha: float) -> None:
        """A translucent surface that preserves the drawing behind it."""
        if len(points) < 3 or alpha <= 0:
            return
        h, w = self.a.shape[:2]
        x0 = max(0, math.floor(min(p[0] for p in points) * self.s) - 2)
        y0 = max(0, math.floor(min(p[1] for p in points) * self.s) - 2)
        x1 = min(w, math.ceil(max(p[0] for p in points) * self.s) + 2)
        y1 = min(h, math.ceil(max(p[1] for p in points) * self.s) + 2)
        if x1 <= x0 or y1 <= y0:
            return
        mask = np.zeros((y1 - y0, x1 - x0), np.uint8)
        pts = self._xy(points) - np.array([x0 * 16, y0 * 16], np.int32)
        cv2.fillPoly(mask, [pts], 255, cv2.LINE_AA, 4)
        self._blend(y0, y1, x0, x1, color, mask.astype(np.float32) * (min(alpha, 1.0) / 255.0))

    def rect_alpha(self, box: Box, color: Color, alpha: float, radius: float = 0) -> None:
        """Alpha-blended solid or rounded rectangle on the RGB array."""
        a = min(max(float(alpha), 0.0), 1.0)
        if a <= 1e-4:
            return
        h, w = self.a.shape[:2]
        x0 = max(0, round(box[0] * self.s))
        y0 = max(0, round(box[1] * self.s))
        x1 = min(w, round(box[2] * self.s))
        y1 = min(h, round(box[3] * self.s))
        if x1 <= x0 or y1 <= y0:
            return
        if radius <= 0.5:
            if a >= 0.999:
                self.a[y0:y1, x0:x1] = color
            else:
                roi = self.a[y0:y1, x0:x1]
                fill = np.empty_like(roi)
                fill[:] = color
                self.a[y0:y1, x0:x1] = cv2.addWeighted(roi, 1.0 - a, fill, a, 0.0)
            return
        rw, rh = x1 - x0, y1 - y0
        r = max(1, min(round(radius * self.s), rw // 2, rh // 2))
        mask = np.zeros((rh, rw), dtype=np.uint8)
        cv2.rectangle(mask, (r, 0), (rw - r - 1, rh - 1), 255, -1)
        cv2.rectangle(mask, (0, r), (rw - 1, rh - r - 1), 255, -1)
        for cx, cy in ((r, r), (rw - r - 1, r), (r, rh - r - 1), (rw - r - 1, rh - r - 1)):
            cv2.circle(mask, (cx, cy), r, 255, -1, cv2.LINE_AA)
        self._blend(y0, y1, x0, x1, color, mask.astype(np.float32) * (a / 255.0))

    def gradient_v(self, box: Box, color: Color, alpha_top: float, alpha_bottom: float) -> None:
        """Smooth vertical alpha gradient (top/bottom broadcast vignette)."""
        h, w = self.a.shape[:2]
        x0 = max(0, round(box[0] * self.s))
        y0 = max(0, round(box[1] * self.s))
        x1 = min(w, round(box[2] * self.s))
        y1 = min(h, round(box[3] * self.s))
        if x1 <= x0 or y1 <= y0:
            return
        key = (y1 - y0, x1 - x0, tuple(color), round(alpha_top, 4), round(alpha_bottom, 4))
        parts = Sheet._ramps.get(key)
        if parts is None:  # The same vignette repeats on every frame.
            ramp = np.clip(np.linspace(alpha_top, alpha_bottom, y1 - y0, dtype=np.float32), 0.0, 1.0)
            weight = np.ascontiguousarray(np.broadcast_to(ramp[:, None], (y1 - y0, x1 - x0)))
            fill = np.empty((y1 - y0, x1 - x0, 3), np.uint8)
            fill[:] = color
            if len(Sheet._ramps) > 64:
                Sheet._ramps.clear()
            parts = Sheet._ramps[key] = (1.0 - weight, weight, fill)
        self.a[y0:y1, x0:x1] = cv2.blendLinear(self.a[y0:y1, x0:x1], parts[2], parts[0], parts[1])

    def glow_line(self, points: list[Point], color: Color, width: float, alpha: float = 1.0) -> None:
        """Layered broadcast glow stroke using subpixel antialiased OpenCV polylines."""
        if len(points) < 2 or alpha <= 1e-4:
            return
        pts = self._xy(points)
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        pad = width * 2.5 + 8
        h, w = self.a.shape[:2]
        x0 = max(0, round((min(xs) - pad) * self.s))
        y0 = max(0, round((min(ys) - pad) * self.s))
        x1 = min(w, round((max(xs) + pad) * self.s))
        y1 = min(h, round((max(ys) + pad) * self.s))
        if x1 <= x0 or y1 <= y0:
            return
        local_pts = pts.copy()
        local_pts[:, 0] -= x0 * 16
        local_pts[:, 1] -= y0 * 16
        for mult, layer_a in ((2.6, 0.22 * alpha), (1.6, 0.42 * alpha)):
            layer = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
            cv2.polylines(layer, [local_pts], False, 255, self._px(width * mult), cv2.LINE_AA, 4)
            self._blend(y0, y1, x0, x1, color, layer.astype(np.float32) * (layer_a / 255.0))
        self.line(points, color, width)

    def disc_alpha(self, p: Point, radius: float, color: Color | None, alpha: float = 1.0,
                   outline: Color | None = None, width: float = 3) -> None:
        """Translucent filled disc with optional crisp antialiased outline."""
        h, w = self.a.shape[:2]
        pad = radius + width + 4
        x0 = max(0, round((p[0] - pad) * self.s))
        y0 = max(0, round((p[1] - pad) * self.s))
        x1 = min(w, round((p[0] + pad) * self.s))
        y1 = min(h, round((p[1] + pad) * self.s))
        if x1 <= x0 or y1 <= y0:
            return
        center = (round((p[0] * self.s - x0) * 16), round((p[1] * self.s - y0) * 16))
        r = max(1, round(radius * self.s * 16))
        if color and alpha > 1e-4:
            mask = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
            cv2.circle(mask, center, r, 255, -1, cv2.LINE_AA, 4)
            self._blend(y0, y1, x0, x1, color, mask.astype(np.float32) * (min(max(alpha, 0.0), 1.0) / 255.0))
        if outline:
            self.disc(p, radius, None, outline, width)

    def ring_ellipse(self, center: Point, rx: float, ry: float, color: Color, width: float = 4,
                     fill_alpha: float = 0.14) -> None:
        """Perspective floor ring around a player on native footage."""
        h, w = self.a.shape[:2]
        pad = max(rx, ry) + width + 6
        x0 = max(0, round((center[0] - pad) * self.s))
        y0 = max(0, round((center[1] - pad) * self.s))
        x1 = min(w, round((center[0] + pad) * self.s))
        y1 = min(h, round((center[1] + pad) * self.s))
        if x1 <= x0 or y1 <= y0:
            return
        c_local = (round(center[0] * self.s - x0), round(center[1] * self.s - y0))
        axes = (max(1, round(rx * self.s)), max(1, round(ry * self.s)))
        if fill_alpha > 1e-4:
            fill_m = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
            cv2.ellipse(fill_m, c_local, axes, 0, 0, 360, 255, -1, cv2.LINE_AA)
            self._blend(y0, y1, x0, x1, color, fill_m.astype(np.float32) * (fill_alpha / 255.0))
        edge = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
        cv2.ellipse(edge, c_local, axes, 0, 0, 360, 255, self._px(width), cv2.LINE_AA)
        self._blend(y0, y1, x0, x1, color, edge.astype(np.float32) * (0.42 / 255.0))

    def chevron(self, tip: Point, color: Color, size: float = 14) -> None:
        """Broadcast downward chevron marker above a player's head."""
        x, y = tip
        shadow_pts = [(x - size, y - size * 1.3 + 2), (x + size, y - size * 1.3 + 2), (x, y + 2)]
        self.poly(shadow_pts, (12, 16, 24))
        self.poly([(x - size * 0.9, y - size * 1.3), (x + size * 0.9, y - size * 1.3), (x, y)], color)

    def line_alpha(self, points: list[Point], color: Color, width: float, alpha: float, *, closed: bool = False) -> None:
        if len(points) < 2 or alpha <= 1e-4:
            return
        if alpha >= 0.999:
            self.line(points, color, width, closed=closed)
            return
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        pad = width + 4
        h, w = self.a.shape[:2]
        x0 = max(0, round((min(xs) - pad) * self.s))
        y0 = max(0, round((min(ys) - pad) * self.s))
        x1 = min(w, round((max(xs) + pad) * self.s))
        y1 = min(h, round((max(ys) + pad) * self.s))
        if x1 <= x0 or y1 <= y0:
            return
        pts = self._xy(points)
        pts[:, 0] -= x0 * 16
        pts[:, 1] -= y0 * 16
        mask = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
        cv2.polylines(mask, [pts], closed, 255, self._px(width), cv2.LINE_AA, 4)
        self._blend(y0, y1, x0, x1, color, mask.astype(np.float32) * (min(max(alpha, 0.0), 1.0) / 255.0))

    def fade_line(self, points: list[Point], color: Color, width: float, tail: float, head: float,
                  *, pieces: int = 12) -> None:
        """Translucent stroke whose opacity ramps from `tail` (first point) to `head` (last).

        Pieces are combined by maximum in one mask, so joints never double their opacity.
        """
        if len(points) < 2 or max(tail, head) <= 1e-4:
            return
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        pad = width + 4
        h, w = self.a.shape[:2]
        x0 = max(0, round((min(xs) - pad) * self.s))
        y0 = max(0, round((min(ys) - pad) * self.s))
        x1 = min(w, round((max(xs) + pad) * self.s))
        y1 = min(h, round((max(ys) + pad) * self.s))
        if x1 <= x0 or y1 <= y0:
            return
        # Split by arc length, so the ramp does not depend on how densely the path is sampled.
        src = np.asarray(points, float)
        run = np.concatenate(([0.0], np.cumsum(np.hypot(*np.diff(src, axis=0).T))))
        if run[-1] <= 1e-6:
            return
        cuts = np.linspace(0.0, run[-1], pieces + 1)
        mask = np.zeros((y1 - y0, x1 - x0), np.uint8)
        piece = np.zeros_like(mask)
        shift = np.array([x0 * 16, y0 * 16], np.int32)
        for k, (a, b) in enumerate(zip(cuts, cuts[1:])):
            inner = [tuple(p) for p, r in zip(src, run) if a < r < b]
            ends = [tuple(np.interp(v, run, src[:, axis]) for axis in (0, 1)) for v in (a, b)]
            level = tail + (head - tail) * (k + 1) / pieces
            piece[:] = 0
            cv2.polylines(piece, [self._xy([ends[0], *inner, ends[1]]) - shift], False,
                          round(255 * min(max(level, 0.0), 1.0)), self._px(width), cv2.LINE_AA, 4)
            np.maximum(mask, piece, out=mask)
        self._blend(y0, y1, x0, x1, color, mask.astype(np.float32) / 255.0)

    def lines_alpha(self, lines: list[list[Point]], color: Color, width: float, alpha: float) -> None:
        """Several translucent polylines blended once, so overlaps do not double up (court grids)."""
        lines = [ln for ln in lines if len(ln) >= 2]
        if not lines or alpha <= 1e-4:
            return
        xs = [p[0] for ln in lines for p in ln]
        ys = [p[1] for ln in lines for p in ln]
        pad = width + 4
        h, w = self.a.shape[:2]
        x0 = max(0, round((min(xs) - pad) * self.s))
        y0 = max(0, round((min(ys) - pad) * self.s))
        x1 = min(w, round((max(xs) + pad) * self.s))
        y1 = min(h, round((max(ys) + pad) * self.s))
        if x1 <= x0 or y1 <= y0:
            return
        shift = np.array([x0 * 16, y0 * 16], np.int32)
        mask = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
        cv2.polylines(mask, [self._xy(ln) - shift for ln in lines], False, 255, self._px(width), cv2.LINE_AA, 4)
        self._blend(y0, y1, x0, x1, color, mask.astype(np.float32) * (min(alpha, 1.0) / 255.0))

    _shadows: dict[tuple, np.ndarray] = {}
    _ramps: dict[tuple, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}

    def soft_shadow(self, box: Box, radius: float = 8, alpha: float = 0.45, blur: float = 9,
                    offset: Point = (0, 5)) -> None:
        """Gaussian drop shadow under a rounded box, the way broadcast plates sit on footage.

        The blurred sprite depends only on size, radius, blur and strength, so it is made once and reused."""
        if alpha <= 1e-4:
            return
        h, w = self.a.shape[:2]
        gx0, gy0 = round((box[0] + offset[0]) * self.s), round((box[1] + offset[1]) * self.s)
        bw, bh = round((box[2] + offset[0]) * self.s) - gx0, round((box[3] + offset[1]) * self.s) - gy0
        if bw <= 0 or bh <= 0:
            return
        pad = math.ceil((blur * 3 + 2) * self.s)
        r = max(0, round(radius * self.s))
        sigma = max(0.5, blur * self.s * 0.6)
        key = (bw, bh, r, round(sigma, 3), round(alpha, 4), pad)
        sprite = Sheet._shadows.get(key)
        if sprite is None:
            sprite = np.zeros((bh + 2 * pad, bw + 2 * pad), np.float32)
            bx0, by0, bx1, by1 = pad, pad, pad + bw, pad + bh
            cv2.rectangle(sprite, (bx0 + r, by0), (bx1 - r, by1), 1.0, -1)
            cv2.rectangle(sprite, (bx0, by0 + r), (bx1, by1 - r), 1.0, -1)
            for cx, cy in ((bx0 + r, by0 + r), (bx1 - r, by0 + r), (bx0 + r, by1 - r), (bx1 - r, by1 - r)):
                cv2.circle(sprite, (cx, cy), r, 1.0, -1, cv2.LINE_AA)
            sprite = cv2.GaussianBlur(sprite, (0, 0), sigma) * alpha
            sprite[sprite < 0.01] = 0
            if len(Sheet._shadows) > 512:
                Sheet._shadows.clear()
            Sheet._shadows[key] = sprite
        sx0, sy0 = gx0 - pad, gy0 - pad
        x0, y0 = max(0, sx0), max(0, sy0)
        x1, y1 = min(w, sx0 + sprite.shape[1]), min(h, sy0 + sprite.shape[0])
        if x1 <= x0 or y1 <= y0:
            return
        self._blend(y0, y1, x0, x1, (0, 0, 0), sprite[y0 - sy0:y1 - sy0, x0 - sx0:x1 - sx0])

    def outline(self, box: Box, color: Color, width: float = 1.5, radius: float = 6, alpha: float = 1.0) -> None:
        """Thin rounded border, for outlined broadcast chips."""
        x0, y0, x1, y1 = box
        r = min(radius, (x1 - x0) / 2, (y1 - y0) / 2)
        pts: list[Point] = []
        for cx, cy, a0 in ((x1 - r, y0 + r, -90), (x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180)):
            pts += [(cx + r * math.cos(math.radians(a0 + k * 15)), cy + r * math.sin(math.radians(a0 + k * 15)))
                    for k in range(7)]
        self.line_alpha(pts, color, width, alpha, closed=True)

    def glyph(self, p: Point, text: str, size: int, color: Color, *, role: str = "display",
              immediate: bool = False) -> None:
        """Paint a centered non-layout graphic glyph (such as a jersey number inside a court disc)."""
        path = self.fonts.get(role) or self.fonts.get("display")
        font = _font(path, max(1, round(size * self.s)))
        entry = dict(rows=(text,), font=font, step=size * 1.1, pad=0.0, color=color, align="center",
                     box=(p[0] - size, p[1] - size * 0.6, p[0] + size, p[1] + size * 0.6))
        if immediate:
            # 3D jersey numbers must be painted before foreground surfaces such as the net.
            h, w = self.a.shape[:2]
            x0, y0 = max(0, round((p[0] - size * 2) * self.s)), max(0, round((p[1] - size * 2) * self.s))
            x1, y1 = min(w, round((p[0] + size * 2) * self.s)), min(h, round((p[1] + size * 2) * self.s))
            if x1 > x0 and y1 > y0:
                image = Image.fromarray(self.a[y0:y1, x0:x1])
                draw = ImageDraw.Draw(image)
                for x, y, row, _ in self._rows(entry):
                    draw.text((x - x0, y - y0), row, font=font, fill=color)
                self.a[y0:y1, x0:x1] = np.asarray(image)
        else:
            self._text.append(entry)

    def arrow(self, tip: Point, toward: Point, color: Color, size: float) -> None:
        angle = math.atan2(tip[1] - toward[1], tip[0] - toward[0])
        self.poly([tip, *((tip[0] - size * math.cos(angle + d), tip[1] - size * math.sin(angle + d))
                          for d in (-0.5, 0.5))], color)

    def leader(self, start: Point, end: Point, color: Color, owner: str) -> None:
        self.line([start, end], (10, 14, 24), 7)
        self.line([start, end], color, 4)
        self.items.append(Item(f"leader:{owner}", (min(start[0], end[0]), min(start[1], end[1]),
                                                   max(start[0], end[0]), max(start[1], end[1])), True, (start, end)))

    def note(self, name: str, text: str, at: list[Point], size: int, width: float, color: Color, *,
             role: str = "display", lines: int = 1, align: str = "left", fill: Color | None = None,
             pad: float = 0, minimum: int = 26, critical: bool = True, simpler: tuple[str, ...] = (),
             lit: tuple[int, int, Color] | None = None, shadow: bool = False, radius: float = 0.0,
             fill_alpha: float = 1.0, accent_bar: Color | None = None, border: Color | None = None,
             anchor: str = "top", optional: bool = False) -> Box | None:
        """Place text at the first candidate clear of contacts and other labels.

        `simpler` gives shorter wordings to try once every position collides. When nothing is
        clear the first choice is still drawn, so the audit can flag it. `lit` colours one
        character range of `text`. `anchor="bottom"` treats each candidate y as the box bottom,
        so a caption that wraps grows upwards. `border` outlines the plate. An `optional`
        note is dropped, and None returned, when no position is clear.
        """
        choice = None
        clear = False
        for wording in (text, *simpler):
            path = self.fonts.get(role) or self.fonts.get("display")
            if self.fonts.get("unicode") and (_unicode(wording) or not all(_covers(path, c) for c in wording)):
                path = next((p for p in (self.fonts.get("display"), self.fonts["unicode"])
                             if all(_covers(p, c) for c in wording)), self.fonts["unicode"])
            rows, font, used = _fit(" ".join(wording.split()), path, size, width - 2 * pad, lines, minimum, self.s)
            step = used * 1.18
            w = max(font.getlength(row.rstrip()) for row in rows) / self.s + 2 * pad
            h = step * len(rows) + 2 * pad
            for x, y in at:
                left = x - w * {"left": 0, "center": 0.5, "right": 1}[align]
                y = y - h if anchor == "bottom" else y
                box = (left, y, left + w, y + h)
                option = (rows, font, step, box)
                choice = choice or option
                masked = not inside(box, (0, 0, self.dw, self.dh)) or critical and (
                    (self.safe and not inside(box, self.safe)) or any(overlap(box, k) for k in self.keepout))
                if not masked and not any(overlap(box, c) for c in self.contacts) and not any(
                        crosses(i.line, box) if i.line else overlap(box, i.box) for i in self.items):
                    choice = option
                    clear = True
                    break
            else:
                continue
            break
        if optional and not clear:
            return None
        rows, font, step, box = choice
        self._text.append(dict(rows=rows, font=font, step=step, box=box, pad=pad, color=color, fill=fill,
                               align=align, lit=lit, shadow=shadow, radius=radius, fill_alpha=fill_alpha,
                               accent_bar=accent_bar, border=border))
        self.items.append(Item(name, box, critical))
        return box

    def _rows(self, t: dict):
        """(x, y, row, begin) for each painted line of one text entry, in pixels."""
        font, box, pad, step = t["font"], t["box"], t.get("pad", 0.0), t["step"]
        ascent, descent = font.getmetrics()
        begin = 0
        for n, row in enumerate(t["rows"]):
            free = (box[2] - box[0] - 2 * pad) * self.s - font.getlength(row.rstrip())
            x = (box[0] + pad) * self.s + free * {"left": 0, "center": 0.5, "right": 1}[t.get("align", "left")]
            y = (box[1] + pad + step * (n + 0.5)) * self.s - (ascent + descent) / 2
            yield x, y, row, begin
            begin += len(row)

    def _text_shadow(self, t: dict) -> None:
        """A soft blurred shadow under unplated text, so it reads on any footage."""
        box = t["box"]
        h, w = self.a.shape[:2]
        pad = 14
        x0, y0 = max(0, round((box[0] - pad) * self.s)), max(0, round((box[1] - pad) * self.s))
        x1, y1 = min(w, round((box[2] + pad) * self.s)), min(h, round((box[3] + pad) * self.s))
        if x1 <= x0 or y1 <= y0:
            return
        layer = Image.new("L", (x1 - x0, y1 - y0), 0)
        d = ImageDraw.Draw(layer)
        off = 2.5 * self.s
        for x, y, row, _ in self._rows(t):
            d.text((x - x0 + off, y - y0 + off * 1.3), row, font=t["font"], fill=255)
        mask = cv2.GaussianBlur(np.asarray(layer, np.float32) / 255.0, (0, 0), max(0.6, 3.2 * self.s)) * 0.9
        mask = np.clip(mask * 1.6, 0, 0.92)
        mask[mask < 0.02] = 0  # Leave pixels the shadow barely reaches untouched.
        self._blend(y0, y1, x0, x1, (6, 6, 6), mask)

    def finish(self) -> Image.Image:
        for t in self._text:
            box, fill, radius = t["box"], t.get("fill"), t.get("radius", 0.0)
            if fill:
                if t.get("shadow"):
                    self.soft_shadow(box, radius, 0.5, 8, (0, 4))
                self.rect_alpha(box, fill, t.get("fill_alpha", 1.0), radius)
                if t.get("accent_bar"):
                    self.rect_alpha((box[0], box[1], box[0] + 6, box[3]), t["accent_bar"], 1.0, min(radius, 3))
                if t.get("border"):
                    self.outline((box[0] + 0.75, box[1] + 0.75, box[2] - 0.75, box[3] - 0.75), t["border"], 1.6,
                                 radius, 0.9)
            elif t.get("shadow"):
                self._text_shadow(t)
        image = Image.fromarray(self.a)
        d = ImageDraw.Draw(image)
        for t in self._text:
            font, lit = t["font"], t.get("lit")
            for x, y, row, begin in self._rows(t):
                d.text((x, y), row, font=font, fill=t["color"])
                if lit:
                    a, b = max(lit[0] - begin, 0), min(lit[1] - begin, len(row))
                    if a < b:
                        d.text((x + font.getlength(row[:a]), y), row[a:b], font=font, fill=lit[2])
        return image
