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

    def arrow(self, tip: Point, toward: Point, color: Color, size: float) -> None:
        angle = math.atan2(tip[1] - toward[1], tip[0] - toward[0])
        self.poly([tip, *((tip[0] - size * math.cos(angle + d), tip[1] - size * math.sin(angle + d))
                          for d in (-0.5, 0.5))], color)

    def leader(self, start: Point, end: Point, color: Color, owner: str) -> None:
        self.line([start, end], color, 4)
        self.items.append(Item(f"leader:{owner}", (min(start[0], end[0]), min(start[1], end[1]),
                                                   max(start[0], end[0]), max(start[1], end[1])), True, (start, end)))

    def note(self, name: str, text: str, at: list[Point], size: int, width: float, color: Color, *,
             role: str = "display", lines: int = 1, align: str = "left", fill: Color | None = None,
             pad: float = 0, minimum: int = 26, critical: bool = True, simpler: tuple[str, ...] = (),
             lit: tuple[int, int, Color] | None = None) -> Box:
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
        self._text.append((rows, font, step, box, pad, color, fill, align, lit))
        self.items.append(Item(name, box, critical))
        return box

    def finish(self) -> Image.Image:
        for *_, box, _, _, fill, _, _ in self._text:
            if fill:
                self.rect(box, fill)
        image = Image.fromarray(self.a)
        d = ImageDraw.Draw(image)
        for rows, font, step, box, pad, color, _, align, lit in self._text:
            begin = 0
            ascent, descent = font.getmetrics()
            for n, row in enumerate(rows):
                free = (box[2] - box[0] - 2 * pad) * self.s - font.getlength(row.rstrip())
                x = (box[0] + pad) * self.s + free * {"left": 0, "center": 0.5, "right": 1}[align]
                y = (box[1] + pad + step * (n + 0.5)) * self.s - (ascent + descent) / 2
                d.text((x, y), row, font=font, fill=color)
                if lit:
                    a, b = max(lit[0] - begin, 0), min(lit[1] - begin, len(row))
                    if a < b:
                        d.text((x + font.getlength(row[:a]), y), row[a:b], font=font, fill=lit[2])
                    begin += len(row)
        return image
