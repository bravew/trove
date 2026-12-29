"""An opening title that rises from behind the skyline of a scenery shot.

The sky is found again in every frame, so hills and roofs pass in front of the
letters while the camera moves.  Everything is mixed straight into the clip's
own planes: the picture keeps its bit depth and colour matrix.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Any, Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .common import RoughCutError
from .fonts import Face, bold_for, font_for, has_cjk
from .title_themes import ACCENT, LIGHT_INK, SHADE

MIN_SECONDS = 4.0       # the last line has arrived and can still be read
SKY_LEVEL = 0.53        # luma above this, as a share of white, is sky
MIN_SEEN = 0.5          # less of the title in view than this cannot be read
MAX_CAPTIONS = 3
SOFT = (0.92, 0.94, 0.97)
# Graphic white in HDR film sits well below the peak of the signal (BT.2408).
_WHITE = {"smpte2084": 0.58, "arib-std-b67": 0.75}
_LUMA = {"bt709": (0.2126, 0.0722), "bt601": (0.299, 0.114), "bt2020": (0.2627, 0.0593)}


def _unit(value: float) -> float:
    value = min(1.0, max(0.0, value))
    return value * value * (3 - 2 * value)


def _ease_out(value: float) -> float:
    value = min(1.0, max(0.0, value))
    return 1 - (1 - value) ** 3


def _even(value: float) -> int:
    return max(2, int(round(value / 2)) * 2)


def _runs(text: str, size: int, fonts: Optional[dict], bold: bool) -> list[tuple[str, Any, int]]:
    """``(part, font, outline)`` for one line, in the film's title fonts when it has some."""
    if fonts:
        return [(part, font, 0) for part, font in Face(text, size, fonts).runs(text)]
    if bold:
        font, outline = bold_for(text, size)
        return [(text, font, outline)]
    return [(text, font_for(text, size), 0)]


def _width(text: str, size: int, fonts: Optional[dict], bold: bool, spacing: float) -> float:
    return sum(font.getlength(part) for part, font, _ in _runs(text, size, fonts, bold)) + spacing * max(0, len(text) - 1)


def _fit(text: str, size: int, room: float, fonts: Optional[dict], bold: bool, spacing: float) -> int:
    wide = _width(text, size, fonts, bold, spacing)
    return size if wide <= room else max(8, int(size * room / wide))


def _draw(draw: ImageDraw.ImageDraw, xy: tuple[float, float], text: str, size: int, fonts: Optional[dict], bold: bool,
          spacing: float) -> None:
    """``text`` with its baseline at ``xy``, letter by letter when the letters are spread."""
    x, y = xy
    for part, font, outline in _runs(text, size, fonts, bold):
        for piece in (part if spacing else [part]):
            draw.text((x, y), piece, font=font, fill=255, anchor="ls", stroke_width=outline, stroke_fill=255)
            x += font.getlength(piece) + spacing


def _array(tile: Image.Image) -> np.ndarray:
    return np.asarray(tile, np.float32) / 255


def _quarter(alpha: np.ndarray) -> np.ndarray:
    """Alpha at the size of the colour planes."""
    return (alpha[0::2, 0::2] + alpha[1::2, 0::2] + alpha[0::2, 1::2] + alpha[1::2, 1::2]) / 4


def _place(canvas: np.ndarray, tile: np.ndarray, x: int, y: int) -> None:
    """Adds an alpha tile to an alpha canvas; what hangs over an edge is cut off."""
    height, width = canvas.shape
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(width, x + tile.shape[1]), min(height, y + tile.shape[0])
    if x1 > x0 and y1 > y0:
        canvas[y0:y1, x0:x1] = np.maximum(canvas[y0:y1, x0:x1], tile[y0 - y:y1 - y, x0 - x:x1 - x])


class Skyline:
    """Draws the title and its captions over planar Y'CbCr frames, one at a time."""

    def __init__(self, spec: dict, size: tuple[int, int], depth: int, transfer: str, matrix: str,
                 rate: Fraction, frames: int):
        width, height = size
        if frames / rate < MIN_SECONDS:
            raise RoughCutError(f"a title needs at least {MIN_SECONDS:g} seconds of picture to arrive and be read")
        self.size, self.rate, self.frames = size, float(rate), frames
        self.front, self.fonts = bool(spec["front"]), spec.get("font")
        self.caption_fonts = spec.get("caption_font") or self.fonts
        scale = min(width, height) / 2160
        self.scale = scale
        step = 1 << (depth - 8)
        self.black, self.span, self.middle, self.chroma = 16 * step, 219 * step, 128 * step, 224 * step
        self.top = 256 * step - 1
        self.white = _WHITE.get(transfer, 1.0)
        self.sky_level = spec["sky"] * self.white
        self.matrix = matrix
        def parts(colour: str) -> tuple[float, float, float]:
            return tuple(int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))

        ink = spec.get("ink") or LIGHT_INK
        self.shade = SHADE if spec.get("shade") is None else float(spec["shade"])
        self.dark_ink = sum(parts(ink)) < 1.5
        self.colours = {name: self._colour(rgb) for name, rgb in (
            ("ink", parts(ink)), ("soft", SOFT), ("accent", parts(spec.get("accent") or ACCENT)), ("light", parts(LIGHT_INK)))}
        self.band = _even(height * 0.6)  # the title and the sky are only looked for up here
        self.letters, self.arrived = self._letters(spec["text"], spec["place"])
        self.lines, self.rule = self._captions(spec["captions"])
        self.seen: list[float] = []

    def _colour(self, rgb: tuple[float, float, float]) -> tuple[float, float, float]:
        kr, kb = _LUMA[self.matrix]
        r, g, b = (value * self.white for value in rgb)
        y = kr * r + (1 - kr - kb) * g + kb * b
        return (self.black + self.span * y, self.middle + self.chroma * (b - y) / (2 * (1 - kb)),
                self.middle + self.chroma * (r - y) / (2 * (1 - kr)))

    def _letters(self, text: str, place: tuple[float, float]) -> tuple[list[tuple], float]:
        """One tile for each letter of a CJK title, or each word of another, and when the last has arrived."""
        width, height = self.size
        units = list(text) if has_cjk(text) else text.split()
        gap_text = "" if has_cjk(text) else " "
        spacing = 14 * self.scale
        size = max(8, round(330 * self.scale))
        size = _fit(text, size, width * 0.86, self.fonts, True, spacing if has_cjk(text) else 0)
        gap = spacing if has_cjk(text) else _width(gap_text, size, self.fonts, True, 0) or size * 0.3
        widths = [_width(unit, size, self.fonts, True, 0) for unit in units]
        x = place[0] * width - (sum(widths) + gap * (len(units) - 1)) / 2
        x = min(max(x, width * 0.02), max(width * 0.02, width * 0.98 - sum(widths) - gap * (len(units) - 1)))
        baseline = place[1] * height
        pad = max(4, round(size * 0.22))
        pause = min(0.14, 1.4 / len(units))
        made = []
        for number, (unit, wide) in enumerate(zip(units, widths)):
            tile = Image.new("L", (int(wide) + 2 * pad, int(size * 1.3) + 2 * pad), 0)
            _draw(ImageDraw.Draw(tile), (pad, pad + size), unit, size, self.fonts, True, 0)
            shadow = tile.filter(ImageFilter.GaussianBlur(max(1.0, size * 0.055)))
            made.append((_array(tile), _array(shadow), int(x) - pad, int(baseline - size) - pad, 0.55 + number * pause))
            x += wide + gap
        return made, made[-1][4] + 1.15

    def _captions(self, texts: list[str]) -> tuple[list[tuple], Optional[tuple[int, int, int, int]]]:
        """Lines in the lower left as alpha tiles, and the box of the rule over them."""
        if not texts:
            return [], None
        width, height = self.size
        left, spacing = round(width * 0.052), 8 * self.scale
        baseline = height * 0.919 - (len(texts) - 1) * 105 * self.scale
        rule_y = _even(baseline - 128 * self.scale) - 2
        made = []
        for number, text in enumerate(texts):
            size = max(8, round((82 if number == 0 else 52) * self.scale))
            size = _fit(text, size, width * 0.8, self.caption_fonts, False, spacing)
            wide = int(_width(text, size, self.caption_fonts, False, spacing)) + size
            tile = Image.new("L", (_even(min(width - left, wide)), _even(size * 1.5)), 0)
            _draw(ImageDraw.Draw(tile), (size * 0.2, size * 1.1), text, size, self.caption_fonts, False, spacing)
            y = int(baseline + number * 105 * self.scale - size * 1.1) // 2 * 2
            made.append((_array(tile), (left - int(size * 0.2)) // 2 * 2, y, 2.5 + number * 0.35))
        thick = _even(10 * self.scale)
        return made, (left // 2 * 2, max(0, rule_y), _even(620 * self.scale), thick)

    def sky(self, luma: np.ndarray) -> np.ndarray:
        """1 where the pixel is sky: scanned down each column until the skyline."""
        width = self.size[0]
        if self.front:
            return np.ones((self.band, width), np.float32)
        small = (luma[:self.band:2, ::2] - self.black) / self.span
        ground = small <= self.sky_level
        run = ground.copy()
        # A few dark pixels, such as a bird or a wire, are not yet the ground.
        for k in range(1, max(2, round(7 * self.scale))):
            run[:-k] &= ground[k:]
        first = np.where(run.any(0), run.argmax(0), ground.shape[0])
        # Snow on a summit lets a few columns run down into it: take the higher line of the neighbours.
        half = max(1, round(20 * self.scale))
        window = np.lib.stride_tricks.sliding_window_view(np.pad(first, half, mode="edge"), 2 * half + 1)
        first = np.minimum(np.median(window, axis=1), first)
        rows = np.arange(small.shape[0])[:, None]
        mask = Image.fromarray(((rows < first) * 255).astype(np.uint8))
        mask = mask.filter(ImageFilter.GaussianBlur(0.8)).resize((width, self.band), Image.Resampling.BILINEAR)
        return _array(mask)

    def _mix(self, planes: list[np.ndarray], alpha: np.ndarray, x: int, y: int, colour: tuple) -> None:
        """Lays ``colour`` over the planes through ``alpha``, whose top left corner is at ``x, y``."""
        width, height = self.size
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(width, x + alpha.shape[1]) // 2 * 2, min(height, y + alpha.shape[0]) // 2 * 2
        if x1 <= x0 or y1 <= y0:
            return
        alpha = alpha[y0 - y:y1 - y, x0 - x:x1 - x]
        for number, plane in enumerate(planes):
            part = alpha if number == 0 else _quarter(alpha)
            region = plane[y0:y1, x0:x1] if number == 0 else plane[y0 // 2:y1 // 2, x0 // 2:x1 // 2]
            region += (colour[number] - region) * part

    def apply(self, index: int, frame: np.ndarray) -> np.ndarray:
        width, height = self.size
        now = index / self.rate
        luma, half = width * height, (width // 2) * (height // 2)
        planes = [frame[:luma].reshape(height, width).astype(np.float32),
                  frame[luma:luma + half].reshape(height // 2, width // 2).astype(np.float32),
                  frame[luma + half:].reshape(height // 2, width // 2).astype(np.float32)]
        sky = self.sky(planes[0])
        dark = (self.black, self.middle, self.middle)

        # A graduated filter over the top, so light lettering stands out against cloud.
        # Dark lettering needs none.
        rows = _even(height * 0.35)
        ramp = np.linspace(0, 1, rows, dtype=np.float32)[:, None]
        shade = _unit(now / 1.4) * self.shade * (1 - ramp * ramp * (3 - 2 * ramp))
        self._mix(planes, np.broadcast_to(shade, (rows, width)), 0, 0, dark)

        ink = np.zeros((self.band, width), np.float32)
        shadow = np.zeros((self.band, width), np.float32)
        offset = max(1, round(8 * self.scale))
        for tile, soft, x, y, start in self.letters:
            age = (now - start) / 1.15
            if age <= 0:
                continue
            rise = int(round((1 - _ease_out(age)) * height * 0.14))
            shown = _unit(age * 2.2)
            _place(ink, tile * shown, x, y + rise)
            _place(shadow, soft * shown, x + offset, y + rise + offset)
        if self.dark_ink:  # a soft light edge lifts dark letters off the cloud
            self._mix(planes, shadow * sky * 0.35, -offset, -offset, self.colours["light"])
        else:
            self._mix(planes, shadow * sky * 0.55, 0, 0, dark)
        self._mix(planes, ink * sky, 0, 0, self.colours["ink"])
        if now >= self.arrived and ink.sum() > 0:
            self.seen.append(float((ink * sky).sum() / ink.sum()))

        if self.lines:
            rule_x, rule_y, rule_width, thick = self.rule
            shown = _unit((now - 2.3) / 0.9)
            if shown > 0:
                top = max(0, rule_y - _even(90 * self.scale))
                wide = _even(width * 0.8)
                down = np.linspace(0, 1, height - top, dtype=np.float32)[:, None]
                across = np.clip((wide - np.arange(wide, dtype=np.float32)) / (wide * 0.45), 0, 1)[None, :]
                self._mix(planes, down * across * 0.72 * shown, 0, top, dark)
                for number, (tile, x, y, start) in enumerate(self.lines):
                    here = _unit((now - start) / 0.8)
                    slide = int(round((1 - here) * 60 * self.scale)) // 2 * 2
                    self._mix(planes, tile * here, x - slide, y, self.colours["light" if number == 0 else "soft"])
            drawn = _even(rule_width * _unit((now - 2.3) / 1.0)) if now > 2.3 else 0
            if drawn:
                self._mix(planes, np.ones((thick, drawn), np.float32), rule_x, rule_y, self.colours["accent"])

        fade = _unit(now / 0.7)
        if fade < 1:
            for plane, base in zip(planes, dark):
                plane -= base
                plane *= fade
                plane += base
        return np.concatenate([plane.ravel() for plane in planes]).round().clip(0, self.top).astype(frame.dtype)

    def in_view(self) -> float:
        """How much of the arrived title the skyline left in view, as a share."""
        return float(np.mean(self.seen)) if self.seen else 0.0
