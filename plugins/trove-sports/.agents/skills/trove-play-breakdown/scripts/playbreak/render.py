"""Render data-driven broadcast graphics at output resolution over native-source crops."""
from __future__ import annotations

import math
import subprocess
import sys
import tempfile
import unicodedata
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .config import DESIGN_H as H, DESIGN_W as W, ConfigError, Project, resolve_font
from .enhance import Enhancer, Window
from .media import encoder_args, encoder_choices, encoder_pre, need
from .panes import StackedRenderer
from .portrait import Frame, Pane
from .probe import contact_sheet, image_from_bgr, open_source
from .timeline import FOOTAGE, Segment, ease, job_id, lerp, total
from .track import Point, Track

Color = tuple[int, int, int]
KINDS = {"ring", "arrow", "path", "ball", "trail", "label", "callout", "banner", "lower_third",
         "spotlight", "cross", "zone", "marker"}


def _clamp(x: float, lo: float, hi: float) -> float:
    return min(hi, max(lo, x))


def _rgba(color: Color, alpha: float = 1.0) -> tuple[int, int, int, int]:
    return *color, round(255 * _clamp(alpha, 0, 1))


def _out(x: float) -> float:
    return 1 - (1 - _clamp(x, 0, 1)) ** 3


def _box(p: Point, rx: float, ry: float) -> tuple[float, float, float, float]:
    return p[0] - rx, p[1] - ry, p[0] + rx, p[1] + ry


def _luminance(color: Color) -> float:
    return sum(w * ((c / 255 + 0.055) / 1.055) ** 2.4 for c, w in zip(color, (0.2126, 0.7152, 0.0722)))


def _readable(color: Color) -> Color:
    return (14, 26, 43) if _luminance(color) > 0.24 else (255, 255, 255)


def _legible(color: Color, background: Color, fallback: Color) -> Color:
    """Keep a team colour for text only when it stands out from the background (WCAG 3:1)."""
    low, high = sorted((_luminance(color), _luminance(background)))
    return color if (high + 0.05) / (low + 0.05) >= 3 else fallback


def _p(value: list | tuple) -> Point:
    x, y = map(float, value)
    if not math.isfinite(x) or not math.isfinite(y):
        raise ConfigError("overlay points must be finite")
    return x, y


class Draw:
    def __init__(self, image: Image.Image, scale: float):
        self.image, self.s = image, scale
        self.d = ImageDraw.Draw(image)

    def xy(self, value: tuple | list) -> tuple[int, ...]:
        return tuple(round(v * self.s) for v in value)

    def px(self, w: float) -> int:
        return max(1, round(w * self.s))

    def rect(self, box: tuple, color: tuple | None, outline: tuple | None = None, width: float = 1) -> None:
        self.d.rectangle(self.xy(box), fill=color, outline=outline, width=self.px(width))

    def oval(self, bounds: tuple, color: tuple | None, outline: tuple | None = None, width: float = 1) -> None:
        self.d.ellipse(self.xy(bounds), fill=color, outline=outline, width=self.px(width))

    def arc(self, bounds: tuple, start: float, end: float, color: tuple, width: float) -> None:
        self.d.arc(self.xy(bounds), start, end, fill=color, width=self.px(width))

    def line(self, points: list[Point], color: tuple, width: float) -> None:
        if len(points) > 1:
            self.d.line([self.xy(p) for p in points], fill=color, width=self.px(width), joint="curve")

    def poly(self, points: list[Point], color: tuple) -> None:
        self.d.polygon([self.xy(p) for p in points], fill=color)

    def measure(self, text: str, font: ImageFont.ImageFont) -> Point:
        l, t, r, b = self.d.textbbox((0, 0), text, font=font)
        return (r - l) / self.s, (b - t) / self.s

    def text(self, p: Point, text: str, font: ImageFont.ImageFont, color: tuple, align: str = "left") -> None:
        l, t, r, _ = self.d.textbbox((0, 0), text, font=font)
        offset = (r - l) * (0.5 if align == "center" else 1 if align == "right" else 0)
        x, y = self.xy(p)
        self.d.text((x - l - offset, y - t), text, font=font, fill=color, align=align)


def _stroke(d: Draw, points: list[Point], color: tuple, width: float, *,
            progress: float = 1.0, phase: float | None = None, head: bool = False) -> None:
    if len(points) < 2 or progress <= 0:
        return
    lengths = [math.dist(a, b) for a, b in zip(points, points[1:])]
    remaining, used = sum(lengths) * progress, 0.0
    end, origin = points[0], points[0]
    for a, b, length in zip(points, points[1:], lengths):
        if length < 0.01:
            continue
        step = min(remaining, length)
        if step <= 0:
            break
        origin, end = a, tuple(lerp(x, y, step / length) for x, y in zip(a, b))
        if phase is None:
            d.line([a, end], color, width)
        else:
            start = -((used + phase) % 35)
            while start < step:
                l, r = max(0.0, start), min(step, start + 21)
                if r > l:
                    pair = [tuple(lerp(x, y, e / length) for x, y in zip(a, b)) for e in (l, r)]
                    d.line(pair, color, width)
                start += 35
        remaining -= step
        used += step
    if head and used > max(12, 3 * width) and end != origin:
        ang = math.atan2(end[1] - origin[1], end[0] - origin[0])
        size = max(18, 3 * width)
        d.poly([end, *[(end[0] - size * math.cos(ang + da), end[1] - size * math.sin(ang + da))
                      for da in (-0.5, 0.5)]], color)


def _trail(draw: Draw, path: list[Point], color: Color, opacity: float, width: float) -> None:
    if len(path) < 2:
        return
    points = np.asarray(path) * draw.s
    pad = math.ceil(width * draw.s) + 3
    x0, y0 = np.maximum(0, np.floor(points.min(axis=0)).astype(int) - pad)
    x1, y1 = np.minimum(draw.image.size, np.ceil(points.max(axis=0)).astype(int) + pad + 1)
    if x0 >= x1 or y0 >= y1:
        return
    mask = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
    coords = np.rint((points - [x0, y0]) * 16).astype(np.int32)
    for i, (a, b) in enumerate(zip(coords, coords[1:]), 1):
        u = i / (len(coords) - 1)
        cv2.line(mask, tuple(a), tuple(b), round(255 * opacity * (0.2 + u * 0.75)),
                 draw.px(width * (0.3 + 0.7 * u)), cv2.LINE_AA, 4)
    layer = Image.new("RGBA", (x1 - x0, y1 - y0), color)
    layer.putalpha(Image.fromarray(mask))
    draw.image.alpha_composite(layer, (int(x0), int(y0)))


class Renderer:
    TRANSITIONS: tuple[str, ...] = ("cut", "flash", "stinger")

    def __init__(self, proj: Project, segs: list[Segment], size: tuple[int, int], hwaccel: str = "auto"):
        self.proj, self.segs, self.size = proj, segs, size
        self.s = size[0] / W
        self.starts = [s.start for s in segs]
        self.style = proj.theme.get("style", {})
        self.palette = proj.theme["colors"]
        self.fonts = {k: resolve_font(v) for k, v in proj.theme.get("fonts", {}).items()}
        self.tracks: dict[str, Track] = {}
        self.operations = {s.id: self._overlays(s) for s in segs}
        self.base_cache: tuple[tuple, Image.Image] | None = None
        self.boards: dict[str, Image.Image] = {}
        self.enhancers: dict[str, Enhancer] = {}
        self.src = open_source(str(proj.source), hwaccel)
        try:
            duration = self.src.info.duration
            for seg in segs:
                if any(src > duration + 0.5 / self.src.fps for _, src in seg.time_keys):
                    raise ConfigError(f"segment '{seg.id}': time map extends beyond the {duration:.3f}s source")
        except ConfigError:
            self.close()
            raise

    def close(self) -> None:
        self.src.close()
        self.font.cache_clear()

    def _canvas(self, color: tuple = (0, 0, 0, 0)) -> Image.Image:
        return Image.new("RGBA", self.size, color)

    def ui(self, key: str) -> str:
        return str(self.proj.strings.get(key, key))

    def caps(self, text: str) -> str:
        return text.upper() if self.style.get("label_case", "upper") == "upper" else text

    @lru_cache(maxsize=192)
    def font(self, role: str, size: int, use_unicode: bool = False) -> ImageFont.ImageFont:
        path = (self.fonts.get("unicode") if use_unicode else None) or self.fonts.get(role)
        if path:
            return ImageFont.truetype(path[0], max(1, round(size * self.s)), index=path[1])
        return ImageFont.load_default(size=max(1, round(size * self.s)))

    def _fit_text(self, d: Draw, text: str, size: int, max_w: float,
                  role: str = "display") -> tuple[str, ImageFont.ImageFont, float, float]:
        text = " ".join(str(text).split())
        unicode = any(ord(c) >= 0x100 and not unicodedata.name(c, "").startswith("LATIN") for c in text)
        font = self.font(role, size, unicode)
        w, h = d.measure(text, font)
        if w > max_w:
            size = max(16, int(size * max_w / w))
            font = self.font(role, size, unicode)
            w, h = d.measure(text, font)
            if w > max_w:
                while len(text) > 1 and w > max_w:
                    text = text[:-2].rstrip() + "…"
                    w, h = d.measure(text, font)
        return text, font, w, h

    def _write(self, d: Draw, p: Point, text: str, size: int, width: float,
               *, color: Color | None = None, role: str = "display", align: str = "left", a: float = 1) -> None:
        txt, font, _, _ = self._fit_text(d, text, size, width, role)
        d.text(p, txt, font, _rgba(color or self.palette["text"], a), align)

    def _label(self, d: Draw, p: Point, text: str, *, size: int = 43, max_w: float = 780,
               color: Color | None = None, sub: str = "", number: str = "", align: str = "left", a: float = 1,
               fill: Color | None = None) -> tuple[float, float, float, float]:
        accent = color or self.palette["highlight"]
        inset = 90 if number else 24
        txt, font, width, height = self._fit_text(d, self.caps(text), size, max_w - inset - 22)
        sub, fs, sw, sh = self._fit_text(d, sub, 27, max_w - inset - 22, "text")
        bw, bh = max(width, sw) + inset + 22, max(64, height + 30 + (sh + 12 if sub else 0))
        x, y = p
        x -= bw * (0.5 if align == "center" else 1 if align == "right" else 0)
        x, y = _clamp(x, 26, W - 26 - bw), _clamp(y, 26, H - 26 - bh)
        d.rect((x, y, x + bw, y + bh), _rgba(fill or self.palette["primary"], a * float(self.style.get("panel_opacity", 0.8))))
        d.rect((x, y, x + (70 if number else 6), y + bh), _rgba(accent, a))
        if number:
            self._write(d, (x + 35, y + (bh - size * 0.72) / 2), number, size, 57,
                        color=_readable(accent), align="center", a=a)
        tint = _readable(fill) if fill else self.palette["text"]
        d.text((x + inset, y + 15 if sub else y + (bh - height) / 2), txt, font, _rgba(tint, a))
        if sub:
            d.text((x + inset, y + 25 + height), sub, fs, _rgba(tint if fill else self.palette["muted"], a))
        return x, y, x + bw, y + bh

    def _composite(self, base: Image.Image, layer: Image.Image, *, glow: bool = False) -> None:
        bounds = layer.getbbox()
        if bounds is None:
            return
        blur = max(0.0, float(self.style.get("shadow_blur", 5))) * self.s
        shadow = _clamp(float(self.style.get("shadow", 0.6)), 0, 1)
        if shadow or glow:
            pad = round(blur * 4 + 4)
            x0, y0, x1, y1 = bounds
            origin = x0 - pad, y0 - pad
            cropped = layer.crop((x0 - pad, y0 - pad, x1 + pad, y1 + pad))
            if shadow:
                mask = cropped.getchannel("A").filter(ImageFilter.GaussianBlur(blur))
                mask = mask.point([round(i * shadow) for i in range(256)])
                shade = Image.new("RGBA", cropped.size)
                shade.putalpha(mask)
                ox, oy = self.style.get("shadow_offset", (6, 8))
                base.alpha_composite(shade, (origin[0] + round(ox * self.s), origin[1] + round(oy * self.s)))
            if glow:
                fuzzy = cropped.filter(ImageFilter.GaussianBlur(max(2, blur)))
                base.alpha_composite(fuzzy, origin)
        base.alpha_composite(layer)

    def _overlays(self, seg: Segment) -> list[tuple[float, float, dict]]:
        diagram = seg.spec.get("diagram") or {}
        raw = list(seg.spec.get("overlays") or []) + list(diagram.get("overlays") or [])
        for player in diagram.get("players") or []:
            marker = {"type": "marker", "space": "court", **player}
            if isinstance(marker.get("at"), (tuple, list)):
                marker["target"] = marker.pop("at")
            raw.append(marker)
        ops = []
        for entry in raw:
            if not isinstance(entry, dict) or entry.get("type") not in KINDS:
                raise ConfigError(f"segment '{seg.id}': unknown overlay {entry!r}; choose {', '.join(sorted(KINDS))}")
            if entry.get("space", "source") not in ("source", "screen", "court"):
                raise ConfigError(f"segment '{seg.id}': overlay space must be source, screen, or court")
            kind = entry["type"]
            needs_text = kind in ("label", "callout", "banner", "lower_third")
            needs_target = kind in ("ring", "cross", "marker", "spotlight", "callout", "ball", "trail")
            if needs_text and not str(entry.get("text", "")).strip():
                raise ConfigError(f"segment '{seg.id}': {kind} overlay needs text")
            if needs_target and not any(k in entry for k in ("target", "track", "position", "pos")):
                raise ConfigError(f"segment '{seg.id}': {kind} overlay needs a target or track")
            if kind in ("arrow", "path", "zone") and not (entry.get("points") or (entry.get("from") and entry.get("to"))):
                raise ConfigError(f"segment '{seg.id}': {kind} overlay needs points or from/to")
            a, b = seg.cue(entry.get("at"), 0.0), seg.cue(entry.get("until"), seg.dur)
            if not all(math.isfinite(t) for t in (a, b)) or a >= b or b <= 0 or a >= seg.dur:
                raise ConfigError(f"segment '{seg.id}': overlay {entry['type']} has no visible interval ({a:g}–{b:g})")
            ops.append((a, b, entry))
        return ops

    def _track(self, name: str) -> Track:
        if name not in self.tracks:
            job_id(name)
            self.tracks[name] = Track(self.proj.path("tracks", f"{name}.json"), self.proj.path("tracks", f"{name}.fit.json"))
        return self.tracks[name]

    def _court(self, p: Point) -> Point:
        court = self.proj.sport["court"]
        length, width = float(court["length"]), float(court["width"])
        if not (math.isfinite(length) and math.isfinite(width) and length > 0 and width > 0):
            raise ConfigError("court length and width must be finite and positive")
        s = min(1600 / length, 730 / width)
        return W / 2 + (p[0] - length / 2) * s, 544 + (p[1] - width / 2) * s

    def _target(self, value: list | tuple | str | dict | None, space: str, window: Window,
                frame: float) -> Point | None:
        if value is None:
            return None
        if isinstance(value, str):
            space, p = "source", self._track(value).at(frame)
        elif isinstance(value, dict) and value.get("track"):
            space, p = "source", self._track(value["track"]).at(float(value.get("frame", frame)))
            if p is not None and value.get("offset"):
                p = tuple(a + b for a, b in zip(p, _p(value["offset"])))
        else:
            p = _p(value)
        if p is None:
            return None
        return self._court(p) if space == "court" else window.T(p) if space == "source" else p

    def _ring(self, draw: Draw, p: Point, rx: float, ry: float, color: Color, age: float,
              opacity: float, width: float, fill: float = 0.16) -> None:
        if rx <= 0 or ry <= 0:
            raise ConfigError("ring radii must be positive")
        on = _out(age / 0.46)
        bounds = _box(p, rx, ry)
        if fill:
            draw.oval(bounds, _rgba(color, opacity * fill))
        draw.arc(bounds, -90, -90 + 360 * on, _rgba(color, opacity), width)
        if self.style.get("ring_halo", True):
            bounds = _box(p, rx * 1.27, ry * 1.3)
            for i in range(12):
                degrees = (age * 74 + 30 * i) % 360
                draw.arc(bounds, degrees, degrees + 13, _rgba(color, opacity * 0.6), width * 0.55)
        if self.style.get("ring_pulse", True):
            phase = age / 1.3 % 1
            r = 1 + 0.65 * _out(phase)
            draw.oval(_box(p, rx * r, ry * r), None, _rgba(color, opacity * (1 - phase) * 0.6), width * 0.42)

    def _spotlight(self, image: Image.Image, p: Point, radius: float, a: float) -> None:
        if radius <= 0:
            raise ConfigError("spotlight radius must be positive")
        dim = float(self.style.get("spotlight_dim", 0.38))
        level = round(255 * _clamp((1 - dim) * a, 0, 1))
        scale = self.s / 4
        mask = Image.new("L", (max(1, image.width // 4), max(1, image.height // 4)), level)
        draw = ImageDraw.Draw(mask)
        draw.ellipse(tuple(round(v * scale) for v in _box(p, radius, radius)), fill=0)
        mask = mask.filter(ImageFilter.GaussianBlur(max(2, round(22 * scale)))).resize(image.size, Image.Resampling.BILINEAR)
        image.paste((0, 0, 0, 255), mask=mask)

    def _banner(self, d: Draw, title: str, sub: str, color: Color, y: float, a: float) -> None:
        t, f, tw, th = self._fit_text(d, self.caps(title), 102, 1510)
        skew = _clamp(float(self.style.get("banner_skew", 40)), -90, 90)
        y = _clamp(y, 36, H - (220 if sub else 150))
        panel_h = max(115, th + 40)
        x = W / 2 - tw / 2 - 60
        d.poly([(x - skew, y + panel_h), (x + skew, y), (W - x + skew, y), (W - x - skew, y + panel_h)], _rgba(color, a * 0.92))
        d.line([(x + skew - 16, y + 4), (x - skew - 16, y + panel_h - 4)], _rgba(self.palette["text"], a), 8)
        d.text((W / 2, y + (panel_h - th) / 2), t, f, _rgba(_readable(color), a), "center")
        if sub:
            self._label(d, (W / 2, y + panel_h + 10), sub, size=34, align="center", a=a)

    def _overlay(self, base: Image.Image, g: Draw, labels: Draw, seg: Segment, t: float, start: float, stop: float,
                 op: dict, window: Window, frame: float) -> None:
        kind = op["type"]
        space = op.get("space", "court" if seg.type == "diagram" else "source" if seg.type in FOOTAGE else "screen")
        age = t - start
        a = _out(age / 0.28) * (1 - ease((t - stop + 0.18) / 0.18) if stop < seg.dur else 1)
        a *= _clamp(float(op.get("opacity", 1)), 0, 1)
        color = self.proj.color(op.get("color", "highlight"))
        width = max(1.0, float(op.get("width", 7)) * float(self.style.get("line_width", 1)))
        target = op.get("target", op.get("track", op.get("position", op.get("pos"))))
        point = self._target(target, space, window, frame)
        text = str(op.get("text", op.get("label", "")))
        sub = str(op.get("sub", op.get("subtitle", "")))
        number = str(op.get("n", op.get("number", "")))
        if kind == "spotlight":
            if point is not None:
                self._spotlight(base, point, float(op.get("radius", 280)), a)
        elif kind in ("ring", "cross", "marker", "ball", "trail"):
            if kind in ("ball", "trail") and isinstance(target, (dict, str)) and op.get("tail", kind == "trail"):
                name = target if isinstance(target, str) else target["track"]
                seconds = float(op.get("trail_seconds", op.get("tail_seconds", 0.75)))
                if seconds <= 0 or not math.isfinite(seconds):
                    raise ConfigError("trail_seconds must be finite and positive")
                for path in self._track(name).paths(frame - seconds * self.src.fps, frame):
                    _trail(g, [window.T(p) for p in path], color, a, width)
            if point is None:
                return
            radius = float(op.get("radius", 26 if kind == "marker" else 40 if kind == "ring" else 21))
            if radius <= 0 or not math.isfinite(radius):
                raise ConfigError("overlay radius must be finite and positive")
            if kind == "ring":
                rx, ry = op.get("radii", (radius, radius * 0.38))
                zoom = window.z if space == "source" else 1
                # A tinted interior hides the ball, so rings that follow a ball track are open by default.
                name = target.get("track") if isinstance(target, dict) else target
                fill = op.get("fill", not (isinstance(name, str) and self._track(name).kind == "ball"))
                fill = 0.16 if fill is True else float(fill)
                if not 0 <= fill <= 1:
                    raise ConfigError("ring fill must be true, false, or 0..1")
                self._ring(g, point, float(rx) * zoom, float(ry) * zoom, color, age, a, width, fill)
            elif kind == "cross":
                x, y = point
                for sign in (-1, 1):
                    g.line([(x - radius, y - sign * radius), (x + radius, y + sign * radius)], _rgba(color, a), width)
            elif kind == "marker":
                g.oval(_box(point, radius, radius), _rgba(color, a), _rgba(self.palette["text"], a), 3)
                self._write(labels, (point[0], point[1] - radius * 0.38), text, round(radius), radius * 1.6,
                            color=_readable(color), align="center", a=a)
            elif op.get("head", kind == "ball"):  # a trail leaves the ball itself uncovered
                g.oval(_box(point, radius * 0.36, radius * 0.36), _rgba((255, 255, 255), a))
                pulse = age * 2 % 1
                r = radius * (1 + pulse * 0.6)
                g.oval(_box(point, r, r), None, _rgba(color, a * (1 - pulse * 0.8)), width * 0.55)
        elif kind in ("arrow", "path", "zone"):
            raw = op.get("points", [op.get("from"), op.get("to")])
            pts = [self._target(p, space, window, frame) for p in raw]
            if len(pts) < 2 or any(p is None for p in pts):
                return
            if kind == "zone":
                if len(pts) == 2:
                    (x0, y0), (x1, y1) = pts
                    g.rect((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), _rgba(color, a * 0.24), _rgba(color, a), width)
                else:
                    g.poly(pts, _rgba(color, a * 0.24))
                    g.line([*pts, pts[0]], _rgba(color, a), width)
            else:
                if op.get("arc") and len(pts) == 2:
                    p0, p1 = pts
                    pts = [(lerp(p0[0], p1[0], u), lerp(p0[1], p1[1], u) - math.sin(math.pi * u) * float(op["arc"]))
                           for u in (i / 32 for i in range(33))]
                draw_time = float(op.get("draw", 0.55))
                if not math.isfinite(draw_time) or draw_time <= 0:
                    raise ConfigError("overlay draw time must be finite and positive")
                _stroke(g, pts, _rgba(color, a), width, progress=_out(age / draw_time),
                        phase=age * 72 if op.get("dashed") else None, head=op.get("head", kind == "arrow"))
        elif kind == "banner":
            self._banner(labels, text, sub, color, float(op.get("y", _p(op["box"])[1] if "box" in op else 840)), a)
        else:
            if kind == "callout" and point is None:
                return
            xy = _p(op["box"]) if "box" in op else (point[0] + 18, point[1] - 85) if point else (42, 830 if kind == "lower_third" else 146)
            x0, y0, x1, y1 = self._label(labels, (xy[0], xy[1] + 12 * (1 - a)), text, sub=sub, color=color,
                                         size=int(op.get("size", 58 if kind == "lower_third" else 44)),
                                         number=number, align=op.get("align", "left"), a=a)
            if kind == "callout" and point is not None:
                end = (x0 if abs(point[0] - x0) < abs(point[0] - x1) else x1, (y0 + y1) / 2)
                _stroke(g, [end, point], _rgba(color, a), width * 0.65, progress=_out(age / 0.5))
                if age > 0.32:
                    g.oval(_box(point, 8, 8), _rgba(color, a))

    def _teams(self) -> list[dict]:
        teams = self.proj.spec.get("teams") or {}
        return [v if isinstance(v, dict) else {"name": str(v)} for v in teams.values()][:2]

    def _hud(self, d: Draw, seg: Segment, t: float) -> None:
        hud = self.proj.theme.get("bug", {})
        if hud.get("show", True) and seg.spec.get("bug", True):
            a, panel = self.palette["accent"], self.palette["primary"]
            d.rect((40, 34, 254, 99), _rgba(a))
            self._write(d, (147, 52), self.ui("analysis"), 44, 186, color=_readable(a), align="center")
            teams = self._teams()
            x = 254
            for i, team in enumerate(teams):
                if i:
                    d.rect((x, 34, x + 56, 99), _rgba(panel, 0.86))
                    self._write(d, (x + 28, 55), self.ui("vs"), 28, 45, color=self.palette["muted"], align="center")
                    x += 56
                txt, font, w, h = self._fit_text(d, self.caps(team.get("short", team.get("name", ""))), 38, 286)
                c = self.proj.color(team.get("color", "highlight" if i == 0 else "secondary"))
                d.rect((x, 34, x + w + 71, 99), _rgba(panel, 0.86))
                d.rect((x + 14, 50, x + 42, 81), _rgba(c), _rgba(self.palette["text"], 0.8), 2)
                d.text((x + 53, 66.5 - h / 2), txt, font, _rgba(self.palette["text"]))
                x += w + 71
        if hud.get("tag", True) and seg.spec.get("tag", True) is not False:
            default = {"live": "live", "diagram": "tactical_view", "breakdown": "replay", "footage": "replay"}.get(seg.type)
            if seg.spec.get("freeze") is not None:
                default = "freeze"
            tag = seg.spec.get("tag", default)
            if tag and tag is not True:
                col = self.palette["accent" if tag == "live" else "highlight"]
                self._label(d, (W - 40, 34), self.ui(str(tag)), color=col, align="right", max_w=590, size=42)
        if seg.chapter_no is not None:
            chapter = seg.spec.get("chapter")
            title = chapter.get("title", seg.spec.get("title", seg.id)) if isinstance(chapter, dict) else seg.spec.get("title", chapter if isinstance(chapter, str) else seg.id)
            a = _out(t / 0.45)
            self._label(d, (40 + 46 * (1 - a), H - 125), title, number=f"{seg.chapter_no:02}", size=53, max_w=1040, a=a)

    def _board(self, seg: Segment) -> Image.Image:
        if seg.id in self.boards:
            return self.boards[seg.id].copy()
        image = self._canvas(_rgba(self.palette["diagram_bg"]))
        d = Draw(image, self.s)
        for x in range(-80, W + 580, 85):
            d.line([(x, 0), (x - 480, H)], _rgba(self.palette["diagram_stripe"]), 27)
        if seg.type == "diagram":
            spec = seg.spec.get("diagram") or {}
            profile = self.proj.sport
            court = profile["court"]
            length, width = float(court["length"]), float(court["width"])
            origin, end = self._court((0, 0)), self._court((length, width))
            line = _rgba(self.palette["court_line"])
            pg = self._canvas()
            c = Draw(pg, self.s)
            c.rect((*origin, *end), _rgba(self.palette["court"]), line, 5)
            for x0, y0, x1, y1 in profile.get("lines") or []:
                c.line([self._court((x0, y0)), self._court((x1, y1))], line, 4)
            for x0, y0, x1, y1 in profile.get("rects") or []:
                c.rect((*self._court((min(x0, x1), min(y0, y1))), *self._court((max(x0, x1), max(y0, y1)))), None, line, 4)
            for x, y, r, a, b in profile.get("arcs") or []:
                c.arc((*self._court((x - r, y - r)), *self._court((x + r, y + r))), a, b, line, 4)
            clip = c.xy((*origin, *end))
            image.alpha_composite(pg.crop(clip), (clip[0], clip[1]))
            if court.get("divider") not in (None, "none"):
                x = self._court((float(court.get("divider_at", length / 2)), 0))[0]
                if court["divider"] == "net":
                    d.line([(x, origin[1] - 15), (x, end[1] + 15)], _rgba(self.palette["dark"]), 13)
                    self._write(d, (x, origin[1] - 37), self.ui("net"), 29, 160, align="center")
                else:
                    d.line([(x, origin[1]), (x, end[1])], line, 5)
            for i, team in enumerate(self._teams()):
                x = origin[0] + 5 if i == 0 else end[0] - 5
                y = origin[1] - 42
                self._write(d, (x, y), self.caps(team.get("short", team.get("name", ""))), 35, 610,
                            align="left" if i == 0 else "right",
                            color=_legible(self.proj.color(team.get("color", "text")),
                                           self.palette["diagram_bg"], self.palette["text"]))
            note = spec.get("note", seg.spec.get("note", self.ui("diagram_note")))
            if note:
                self._write(d, (origin[0] + 5, end[1] + 20), str(note), 26, end[0] - origin[0] - 10,
                            role="text", color=self.palette["muted"])
        self.boards[seg.id] = image
        return image.copy()

    def _footage(self, seg: Segment, source_time: float, window: Window) -> Image.Image:
        cfg = {**(self.proj.spec.get("enhance") or {}), **(seg.spec.get("enhance") or {})}
        key = (seg.id, source_time, window.x0, window.y0, window.z)
        if self.base_cache and self.base_cache[0] == key:
            return self.base_cache[1].copy()
        if seg.id not in self.enhancers:
            self.enhancers[seg.id] = Enhancer(cfg, self.src.info.fit, self.s)
        frame = self.enhancers[seg.id].render(self.src, source_time, window, *self.size)
        image = image_from_bgr(frame).convert("RGBA")
        self.base_cache = key, image
        return image.copy()

    def _title(self, d: Draw, seg: Segment, t: float) -> None:
        a = 0.25 + 0.75 * _out(t / 0.55)
        x, y = 118.0, 370.0 + 22 * (1 - a)
        if seg.spec.get("background") is not None:
            d.rect((76, 285, W - 78, 757), _rgba(self.palette["diagram_bg"], 0.86))
        d.rect((x, y - 55, x + 142 * a, y - 44), _rgba(self.palette["accent"], a))
        label = seg.spec.get("eyebrow", self.proj.sport.get("label", self.ui("analysis")))
        self._write(d, (x, y - 24), self.caps(str(label)), 36, 1500, color=self.palette["highlight"], a=a)
        title = seg.spec.get("title", self.ui("play_breakdown"))
        self._write(d, (x, y + 58), self.caps(str(title)), 146, 1670, a=a)
        sub = seg.spec.get("subtitle")
        if sub:
            self._write(d, (x + 4, y + 224), str(sub), 50, 1660, color=self.palette["muted"], role="text", a=a)

    def _keys(self, d: Draw, seg: Segment, t: float) -> None:
        self._write(d, (78, 168), self.caps(str(seg.spec.get("title", self.ui("keys_title")))), 85, 1740)
        items = seg.spec.get("items") or []
        if not items:
            raise ConfigError(f"segment '{seg.id}': keys requires items with a title and optional text")
        if len(items) > 8:
            raise ConfigError(f"segment '{seg.id}': use no more than eight items on a keys card")
        cols = 1 if len(items) <= 3 else 2
        rows = math.ceil(len(items) / cols)
        w, h = (1764 - (cols - 1) * 28) / cols, min(178, (700 - (rows - 1) * 20) / rows)
        for i, item in enumerate(items):
            item = {"title": item} if isinstance(item, str) else item
            if not isinstance(item, dict) or not str(item.get("title", "")).strip():
                raise ConfigError(f"segment '{seg.id}': keys item {i + 1} needs a title")
            a = _out((t - seg.cue(item.get("at"), min(i * 0.16, seg.dur * 0.35))) / 0.36)
            if a <= 0:
                continue
            x, y = 78 + i % cols * (w + 28) + (1 - a) * 18, 286 + i // cols * (h + 20)
            color = self.proj.color(item.get("color", "highlight"))
            d.rect((x, y, x + w, y + h), _rgba(self.palette["primary"], a * 0.92))
            d.rect((x, y, x + 100, y + h), _rgba(color, a))
            self._write(d, (x + 50, y + h * 0.31), f"{i + 1:02}", 61, 88, align="center", color=_readable(color), a=a)
            self._write(d, (x + 130, y + h * 0.20), self.caps(str(item["title"])), 51, w - 162, a=a)
            if item.get("text"):
                self._write(d, (x + 130, y + h * 0.63), item["text"], 33, w - 162,
                            role="text", color=self.palette["muted"], a=a)

    def _card(self, base: Image.Image, d: Draw, seg: Segment, t: float) -> None:
        """Paint a segment type added through `timeline.build(extra_types=...)`."""

    def _base(self, seg: Segment, local: float, source_time: float, window: Window) -> Image.Image:
        if seg.type in FOOTAGE:
            return self._footage(seg, source_time, window)
        if seg.spec.get("background") is not None:
            second = float(seg.spec["background"])
            if not 0 <= second <= self.src.info.duration:
                raise ConfigError(f"segment '{seg.id}': background source time is outside the video")
            return self._footage(seg, second, window)
        return self._board(seg)

    def frame(self, t: float, transitions: bool = True) -> Image.Image:
        i = max(0, bisect_right(self.starts, t + 1e-8) - 1)
        seg = self.segs[i]
        local = _clamp(t - seg.start, 0.0, seg.dur)
        source_time = seg.src_at(local)
        window = Window.of(*seg.view_at(local))
        base = self._base(seg, local, source_time, window)
        graphics, labels = self._canvas(), self._canvas()
        g, d = Draw(graphics, self.s), Draw(labels, self.s)
        if seg.type in ("title", "outro"):
            self._title(d, seg, local)
        elif seg.type == "keys":
            self._keys(d, seg, local)
        else:
            self._card(base, d, seg, local)
        if seg.type not in ("title", "outro"):
            self._hud(d, seg, local)
        for start, stop, op in self.operations[seg.id]:
            if start < local < stop:
                self._overlay(base, g, d, seg, local, start, stop, op, window, source_time * self.src.fps)
        self._composite(base, graphics, glow=bool(self.style.get("glow", True)))
        self._composite(base, labels)
        if transitions:
            self._transition(base, i, t)
        return base

    def transition_config(self, j: int) -> dict:
        """Resolved transition for the boundary entering segment j (type and duration)."""
        spec = self.segs[j].spec.get("transition", {})
        spec = {"type": spec} if isinstance(spec, str) else (spec or {})
        cfg = {**self.proj.theme.get("transition", {}), **spec}
        cfg.setdefault("type", "cut")
        cfg["duration"] = float(cfg.get("duration", 0.5))
        if cfg["type"] not in self.TRANSITIONS:
            raise ConfigError(f"unknown transition {cfg['type']!r}; choose {', '.join(self.TRANSITIONS)}")
        return cfg

    def _transition(self, image: Image.Image, i: int, t: float) -> None:
        nearby = [j for j in (i, i + 1) if 0 < j < len(self.segs)]
        if not nearby:
            return
        j = min(nearby, key=lambda j: abs(t - self.starts[j]))
        cfg = self.transition_config(j)
        if cfg["type"] == "cut" or cfg["duration"] <= 0:
            return
        u = 2 * (t - self.starts[j]) / cfg["duration"]
        if abs(u) < 1:
            self._paint_transition(image, j, u, cfg)

    def _paint_transition(self, image: Image.Image, j: int, u: float, cfg: dict) -> None:
        """Draw one transition frame; u runs from -1 to 1 and is 0 on the cut."""
        if cfg["type"] == "flash":
            image.alpha_composite(self._canvas((255, 255, 255, round(185 * ease(1 - abs(u))))))
            return
        d = Draw(image, self.s)
        x = W / 2 + u * 2550
        for offset, width, color in ((-1260, 2520, "accent"), (-1140, 2280, "primary")):
            a, b = x + offset, x + offset + width
            d.poly([(a + 430, 0), (b + 430, 0), (b - 430, H), (a - 430, H)], _rgba(self.palette[color]))
        self._write(d, (x, 479), self.caps(self.ui(cfg.get("text_key", "play_breakdown"))), 132, 1710, align="center")


def frame_count(segs: list[Segment], fps: float) -> int:
    return max(1, math.ceil(total(segs) * fps - 1e-8))


def preview(proj: Project, segs: list[Segment], size: tuple[int, int] = (960, 540), hwaccel: str = "auto",
            renderer_cls: type[Renderer] = Renderer, *, plan: tuple[Frame, ...] = (), pane: Pane | None = None) -> Path:
    renderer = (StackedRenderer(str(proj.source), segs, size, hwaccel, plan, pane) if pane else
                renderer_cls(proj, segs, size, hwaccel))
    folder = proj.path("build", "preview")
    folder.mkdir(exist_ok=True)
    try:
        def tiles():
            for seg in segs:
                times = [0.62 * seg.dur]
                for start, stop, _ in renderer.operations[seg.id]:
                    begin, end = max(0.0, start), min(seg.dur, stop)
                    moment = min(end - (end - begin) * 0.25, begin + 0.62)
                    if not any(abs(prev - moment) < 0.12 and begin < prev < end for prev in times):
                        times.append(moment)
                for n, local in enumerate(sorted(times), 1):
                    image = renderer.frame(seg.start + local, transitions=False).convert("RGB")
                    image.save(folder / f"{seg.index + 1:02d}-{seg.id}-{n:02d}.png")
                    yield image, f"{seg.id}  /  +{local:.2f}s"
        return contact_sheet(tiles(), proj.path("build", "preview.jpg"))
    finally:
        renderer.close()


class EncodeError(ConfigError):
    """FFmpeg exited while encoding an otherwise valid frame stream."""


def encode(renderer: Renderer | StackedRenderer, out: Path, encoder: str, fps: float, quality: str,
           frames: range | None = None) -> None:
    """Pipe frames (the whole timeline, or one range of it) into an FFmpeg encoder."""
    w, h = renderer.size
    source = getattr(getattr(renderer, "src", None), "info", None)
    args = encoder_args(encoder, w, h, fps, quality,
                        upscale=source is not None and w * h > source.width * source.height)
    rate = f"{fps:.12g}"
    if isinstance(renderer, StackedRenderer):
        rate = str(renderer.frames[0].fps)
        # Convert RGB values as well as signalling the matrix. Keep VAAPI upload last.
        filters = ('scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,'
                   'setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709')
        if '-vf' in args:
            i = args.index('-vf') + 1
            args[i] = filters + ',' + args[i]
        else:
            args = ['-vf', filters, *args]
        args = [*args, '-color_range', 'tv', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709']
    cmd = [need("ffmpeg"), "-v", "error", "-y", *encoder_pre(encoder), "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-video_size", f"{w}x{h}", "-framerate", rate, "-i", "-", "-an",
           *args, "-movflags", "+faststart", str(out)]
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=log)
        try:
            try:
                count = len(renderer.frames) if isinstance(renderer, StackedRenderer) else frame_count(renderer.segs, fps)
                for i in frames if frames is not None else range(count):
                    proc.stdin.write(renderer.frame(i / fps).convert("RGB").tobytes())
                proc.stdin.close()
            except BrokenPipeError:
                pass  # FFmpeg's error is reported below.
            if proc.wait() != 0:
                log.seek(0)
                raise EncodeError(f"{encoder} encode failed: {log.read().decode(errors='replace').strip()[-900:]}")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if not proc.stdin.closed:
                try:
                    proc.stdin.close()
                except BrokenPipeError:
                    pass


def render(proj: Project, segs: list[Segment], *, size: tuple[int, int], fps: float,
           encoder: str = "auto", hwaccel: str = "auto", codec: str | None = None, quality: str = "high",
           output: Path | None = None, plan: tuple[Frame, ...] = (), pane: Pane | None = None) -> Path:
    if not math.isfinite(fps) or not 1 <= fps <= 120:
        raise ConfigError("output fps must be between 1 and 120")
    out = output or proj.path("build", "video-silent.mp4")
    if out.resolve() == proj.source.resolve():
        raise ConfigError("refusing to overwrite the source video")
    out.parent.mkdir(parents=True, exist_ok=True)
    choices = encoder_choices(encoder, codec)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        temp_out = Path(tmp) / "video.mp4"
        for n, enc in enumerate(choices):
            renderer = (StackedRenderer(str(proj.source), segs, size, hwaccel, plan, pane) if pane else
                        Renderer(proj, segs, size, hwaccel))
            try:
                print(f"Rendering {frame_count(segs, fps)} frames at {size[0]}x{size[1]} / {fps:g} fps using {enc}", file=sys.stderr)
                encode(renderer, temp_out, enc, fps, quality)
            except EncodeError as exc:
                if n == len(choices) - 1:
                    raise
                print(f"{exc}; retrying with {choices[n + 1]}.", file=sys.stderr)
                continue
            finally:
                renderer.close()
            temp_out.replace(out)
            return out
    raise ConfigError("no working encoder")
