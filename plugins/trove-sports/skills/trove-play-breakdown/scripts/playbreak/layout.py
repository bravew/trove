"""Measured drawing and layout audit for portrait graphics.

Coordinates are 1080x1920 design units at every output size. `Sheet` records what it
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


def load_masks(platforms: tuple[str, ...], path: Path | None = None) -> tuple[Mask, ...]:
    path = path or DATA / "masks.yaml"
    data = read_yaml(path)
    if type(data.get("version")) is not int or not isinstance(data.get("platforms"), dict):
        raise ConfigError(f"{path}: needs an integer version and platforms")

    def box(value: object, where: str) -> Box:
        if (not isinstance(value, list) or len(value) != 4
                or not all(type(v) in (int, float) and 0 <= v <= 1 for v in value)
                or value[0] >= value[2] or value[1] >= value[3]):
            raise ConfigError(f"{path}: {where} must be [left, top, right, bottom] fractions")
        return value[0] * PW, value[1] * PH, value[2] * PW, value[3] * PH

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


def audit(items: list[Item], contacts: list[Box], masks: tuple[Mask, ...]) -> list[dict]:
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
        if not inside(item.box, (0, 0, PW, PH)):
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

    def __init__(self, pixels: np.ndarray, fonts: dict[str, Font]):
        self.a = pixels
        self.s = pixels.shape[1] / PW
        self.fonts = fonts
        self.items: list[Item] = []
        self.contacts: list[Box] = []
        self._text: list[tuple] = []

    def _xy(self, points: list[Point]) -> np.ndarray:
        return np.rint(np.asarray(points, float) * self.s * 16).astype(np.int32)

    def _px(self, width: float) -> int:
        return max(1, round(width * self.s))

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
                col = np.asarray(color, dtype=np.float32)
                self.a[y0:y1, x0:x1] = np.clip(roi.astype(np.float32) * (1.0 - a) + col * a, 0, 255).astype(np.uint8)
            return
        rw, rh = x1 - x0, y1 - y0
        r = max(1, min(round(radius * self.s), rw // 2, rh // 2))
        mask = np.zeros((rh, rw), dtype=np.uint8)
        cv2.rectangle(mask, (r, 0), (rw - r - 1, rh - 1), 255, -1)
        cv2.rectangle(mask, (0, r), (rw - 1, rh - r - 1), 255, -1)
        for cx, cy in ((r, r), (rw - r - 1, r), (r, rh - r - 1), (rw - r - 1, rh - r - 1)):
            cv2.circle(mask, (cx, cy), r, 255, -1, cv2.LINE_AA)
        weight = (mask.astype(np.float32) / 255.0) * a
        roi = self.a[y0:y1, x0:x1].astype(np.float32)
        col = np.asarray(color, dtype=np.float32)
        self.a[y0:y1, x0:x1] = np.clip(roi * (1.0 - weight[..., None]) + col * weight[..., None], 0, 255).astype(np.uint8)

    def gradient_v(self, box: Box, color: Color, alpha_top: float, alpha_bottom: float) -> None:
        """Smooth vertical alpha gradient (top/bottom broadcast vignette)."""
        h, w = self.a.shape[:2]
        x0 = max(0, round(box[0] * self.s))
        y0 = max(0, round(box[1] * self.s))
        x1 = min(w, round(box[2] * self.s))
        y1 = min(h, round(box[3] * self.s))
        if x1 <= x0 or y1 <= y0:
            return
        ramp = np.linspace(alpha_top, alpha_bottom, y1 - y0, dtype=np.float32)[:, None, None]
        ramp = np.clip(ramp, 0.0, 1.0)
        roi = self.a[y0:y1, x0:x1].astype(np.float32)
        col = np.asarray(color, dtype=np.float32)
        self.a[y0:y1, x0:x1] = np.clip(roi * (1.0 - ramp) + col * ramp, 0, 255).astype(np.uint8)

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
        roi = self.a[y0:y1, x0:x1].astype(np.float32)
        col = np.asarray(color, dtype=np.float32)
        for mult, layer_a in ((2.6, 0.22 * alpha), (1.6, 0.42 * alpha)):
            layer = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
            cv2.polylines(layer, [local_pts], False, 255, self._px(width * mult), cv2.LINE_AA, 4)
            wt = (layer.astype(np.float32) / 255.0) * layer_a
            roi = roi * (1.0 - wt[..., None]) + col * wt[..., None]
        self.a[y0:y1, x0:x1] = np.clip(roi, 0, 255).astype(np.uint8)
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
            wt = (mask.astype(np.float32) / 255.0) * min(max(alpha, 0.0), 1.0)
            roi = self.a[y0:y1, x0:x1].astype(np.float32)
            col = np.asarray(color, dtype=np.float32)
            self.a[y0:y1, x0:x1] = np.clip(roi * (1.0 - wt[..., None]) + col * wt[..., None], 0, 255).astype(np.uint8)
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
        col = np.asarray(color, dtype=np.float32)
        roi = self.a[y0:y1, x0:x1].astype(np.float32)
        if fill_alpha > 1e-4:
            fill_m = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
            cv2.ellipse(fill_m, c_local, axes, 0, 0, 360, 255, -1, cv2.LINE_AA)
            wt = (fill_m.astype(np.float32) / 255.0) * fill_alpha
            roi = roi * (1.0 - wt[..., None]) + col * wt[..., None]
        glow_m = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
        cv2.ellipse(glow_m, c_local, axes, 0, 0, 360, 255, self._px(width * 2.2), cv2.LINE_AA)
        wt_g = (glow_m.astype(np.float32) / 255.0) * 0.28
        roi = roi * (1.0 - wt_g[..., None]) + col * wt_g[..., None]
        self.a[y0:y1, x0:x1] = np.clip(roi, 0, 255).astype(np.uint8)
        cv2.ellipse(self.a, (round(center[0] * self.s), round(center[1] * self.s)), axes, 0, 0, 360,
                    color, self._px(width), cv2.LINE_AA)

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
        wt = (mask.astype(np.float32) / 255.0) * min(max(alpha, 0.0), 1.0)
        roi = self.a[y0:y1, x0:x1].astype(np.float32)
        col = np.asarray(color, dtype=np.float32)
        self.a[y0:y1, x0:x1] = np.clip(roi * (1.0 - wt[..., None]) + col * wt[..., None], 0, 255).astype(np.uint8)

    def glyph(self, p: Point, text: str, size: int, color: Color, *, role: str = "display") -> None:
        """Paint a centered non-layout graphic glyph (such as a jersey number inside a court disc)."""
        path = self.fonts.get(role) or self.fonts.get("display")
        font = _font(path, max(1, round(size * self.s)))
        self._text.append(((text,), font, size * 1.1, (p[0] - size, p[1] - size * 0.6, p[0] + size, p[1] + size * 0.6),
                           0.0, color, None, "center", None, False, 0.0, 1.0, None))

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
             fill_alpha: float = 1.0, accent_bar: Color | None = None) -> Box:
        """Place text at the first candidate clear of contacts and other labels.

        `simpler` gives shorter wordings to try once every position collides. When nothing is
        clear the first choice is still drawn, so the audit can flag it. `lit` colours one
        character range of `text`.
        """
        choice = None
        for wording in (text, *simpler):
            path = self.fonts.get(role)
            if self.fonts.get("unicode") and (_unicode(wording) or not all(_covers(path, c) for c in wording)):
                path = next((p for p in (self.fonts.get("display"), self.fonts["unicode"])
                             if all(_covers(p, c) for c in wording)), self.fonts["unicode"])
            rows, font, used = _fit(" ".join(wording.split()), path, size, width - 2 * pad, lines, minimum, self.s)
            step = used * 1.18
            w = max(font.getlength(row.rstrip()) for row in rows) / self.s + 2 * pad
            h = step * len(rows) + 2 * pad
            for x, y in at:
                left = x - w * {"left": 0, "center": 0.5, "right": 1}[align]
                box = (left, y, left + w, y + h)
                option = (rows, font, step, box)
                choice = choice or option
                if not any(overlap(box, c) for c in self.contacts) and not any(
                        crosses(i.line, box) if i.line else overlap(box, i.box) for i in self.items):
                    choice = option
                    break
            else:
                continue
            break
        rows, font, step, box = choice
        self._text.append((rows, font, step, box, pad, color, fill, align, lit, shadow, radius, fill_alpha, accent_bar))
        self.items.append(Item(name, box, critical))
        return box

    def finish(self) -> Image.Image:
        for *_, box, _, _, fill, _, _, shadow, radius, fill_alpha, accent_bar in self._text:
            if fill:
                if shadow:
                    self.rect_alpha((box[0] + 2, box[1] + 4, box[2] + 2, box[3] + 4), (4, 8, 16), 0.42, radius)
                self.rect_alpha(box, fill, fill_alpha, radius)
                if accent_bar:
                    self.rect_alpha((box[0], box[1], box[0] + 6, box[3]), accent_bar, 1.0, min(radius, 3))
        image = Image.fromarray(self.a)
        d = ImageDraw.Draw(image)
        off = max(1, round(2.5 * self.s))
        for rows, font, step, box, pad, color, _, align, lit, shadow, _, _, _ in self._text:
            begin = 0
            ascent, descent = font.getmetrics()
            for n, row in enumerate(rows):
                free = (box[2] - box[0] - 2 * pad) * self.s - font.getlength(row.rstrip())
                x = (box[0] + pad) * self.s + free * {"left": 0, "center": 0.5, "right": 1}[align]
                y = (box[1] + pad + step * (n + 0.5)) * self.s - (ascent + descent) / 2
                if shadow:
                    d.text((x + off, y + off), row, font=font, fill=(6, 10, 18))
                d.text((x, y), row, font=font, fill=color)
                if lit:
                    a, b = max(lit[0] - begin, 0), min(lit[1] - begin, len(row))
                    if a < b:
                        if shadow:
                            d.text((x + font.getlength(row[:a]) + off, y + off), row[a:b], font=font, fill=(6, 10, 18))
                        d.text((x + font.getlength(row[:a]), y), row[a:b], font=font, fill=lit[2])
                    begin += len(row)
        return image
