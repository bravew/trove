"""Stacked coaching views: native footage above a board, estimated flight, detail or advice.

Both panes read one `Frame`, so they cannot show different instants. Observed positions are
solid discs, estimated balls are round markers and suggestions are dashed arrows, each with text.
Nothing here infers a player, a height or a position that the evidence does not supply.

Default layout (1080x1920 design units; `layout_for` re-proportions it for other aspect
ratios, and for the side-by-side horizontal layout): footage 0..800 with captions over its lower gradient, a
segment strip with the live clip clock at 800..884, a title band or X/Y/Z telemetry at
884..990, and a full-bleed analysis canvas at 990..1920. Readable text stays inside both
platform masks; court geometry may run into the masked bottom band.
"""
from __future__ import annotations

import math
from bisect import bisect_right
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import groupby

import cv2
import numpy as np
from PIL import Image

from .captions import Cue
from .config import CLOSING, ConfigError, Project, coach_size, resolve_font
from .layout import PH, PW, Box, Color, Item, Point, Sheet, _unicode, audit, inside, load_masks, overlap
from .panes import Crop
from .portrait import Evidence, Event, Frame, Observation
from .render import _legible, _readable
from .show import GRAPHIC, PRESENTATIONS, Show, requirements

FOOTAGE = (0, 0, PW, 800)
STRIP = (0, 800, PW, 884)
HEADER = (0, 884, PW, 990)
ANALYSIS = (0, 990, PW, 1920)
CAPTION_BASE = 784  # Captions sit on the footage's bottom gradient and grow upwards.
LEFT, RIGHT, BOTTOM = 70, 934, 1524  # Critical content limits inside both platform masks.
LABELS = (LEFT, 1010, RIGHT, 1490)  # Where labelled board positions are kept.
CANVAS = (6, 1000, PW - 6, 1912)  # Where board geometry is fitted; it may run under the masks.
TRAIL_SECONDS = 1.6
OTHER_TRAIL_SECONDS = 0.7
FOOTAGE_TRAIL_SECONDS = 0.75
CAPTION_SIZES = (46, 43, 40, 37, 34)  # Design px, largest first; the smallest is always placed.
FOOTAGE_TRAIL_SMOOTH_SECONDS = 0.1  # Half-width of the time window that smooths detector jitter.
FOOTAGE_TRAIL_ALPHA = 0.55  # Opacity at the head of the footage trail; the tail fades to clear.
FOOTAGE_BALL_FRACTION = 0.02  # Typical ball diameter as a share of source height, for the head gap.
FOOTAGE_TRAIL_GAP = 1.8  # Ball diameters kept clear between the ball centre and the trail head.
FLIGHT_TRAIL_SECONDS = 2.1  # The 3D arc shows the current flight, not the whole rally.
FLOOR = 0.15  # Metres: a ball centre this low has landed.
CONTACT_FRAMES = 3  # Native frames either side of a contact in which hands and ball stay clear.
MAX_BOARD_SCALE = 118.0  # Design units per metre.
PUSH_SECONDS = 1.1  # Board push-in from the whole court to the action.
REVEAL_SECONDS = 1.2  # Suggested routes draw on over this long.

Metres = tuple[float, float, float]


@dataclass(frozen=True)
class Layout:
    """Design canvas and pane boxes for one segment's presentation."""
    width: int
    height: float
    footage: Box
    strip: Box
    header: Box
    analysis: Box
    caption_base: float
    caption_positions: tuple[float, ...]
    column_left: float
    column_right: float
    footage_left: float
    footage_right: float
    analysis_left: float
    analysis_right: float
    analysis_bottom: float
    labels: Box
    canvas: Box
    max_board_scale: float
    camera_box: Box
    minimap_box: Box
    checklist_top: float
    checklist_bottom: float
    band: Box
    kind: str = "portrait"
    presentation: str = "split"


PORTRAIT_LAYOUT = Layout(
    PW, PH, FOOTAGE, STRIP, HEADER, ANALYSIS, CAPTION_BASE,
    (CAPTION_BASE, 400, 420, 560, 380, 375), LEFT, RIGHT, LEFT, RIGHT, LEFT, RIGHT, BOTTOM,
    LABELS, CANVAS, MAX_BOARD_SCALE, (24, 1090, PW - 24, 1840), (40, 1560, PW - 40, 1900),
    HEADER[1] + 14, BOTTOM + 2, (0, STRIP[1], PW, HEADER[3]))

HORIZONTAL_LAYOUT = Layout(
    1920, 1080, (0, 0, 1280, 720), (0, 900, 1280, 964), (0, 964, 1280, 1080), (1280, 0, 1920, 1080),
    886, (886, 860, 840, 820), 40, 1240, 40, 1240, 1316, 1884, 1044,
    (1316, 28, 1884, 1020), (1284, 4, 1916, 1076), 118.0, (1300, 24, 1900, 1056),
    (1300, 800, 1900, 1064), 16, 780, (0, 900, 1280, 1080), "horizontal")

# Checklist card height at the default portrait size; shorter cards scale their type down.
DEFAULT_CARD = (PORTRAIT_LAYOUT.checklist_bottom - PORTRAIT_LAYOUT.checklist_top) / 4
MIN_ANALYSIS = 400  # Design px: the shortest analysis pane a stacked layout may leave.
MIN_CAPTION_BAND = 120  # Design px: room for two caption lines beside the footage.


def _remap(layout: Layout, width: float, height: float, column_y, analysis_y) -> Layout:
    """The same layout with every y re-proportioned: `column_y` for the footage column and its
    title bands, `analysis_y` for boxes inside the analysis pane."""
    def box(b: Box, f) -> Box:
        return (b[0], f(b[1]), b[2], f(b[3]))
    a, c = analysis_y, column_y
    return replace(
        layout, width=width, height=height, footage=box(layout.footage, c), strip=box(layout.strip, c),
        header=box(layout.header, c), analysis=box(layout.analysis, a), caption_base=c(layout.caption_base),
        caption_positions=tuple(c(v) for v in layout.caption_positions),
        analysis_bottom=a(layout.analysis_bottom), labels=box(layout.labels, a), canvas=box(layout.canvas, a),
        camera_box=box(layout.camera_box, a), minimap_box=box(layout.minimap_box, a),
        checklist_top=a(layout.checklist_top), checklist_bottom=a(layout.checklist_bottom),
        band=box(layout.band, c))


def _piecewise(points: Sequence[tuple[float, float]]):
    """Monotone piecewise-linear map through (from, to) knots, extended flat-sloped at the ends."""
    xs, ys = zip(*points)

    def f(v: float) -> float:
        if v <= xs[0]:
            return ys[0] + (v - xs[0])
        if v >= xs[-1]:
            return ys[-1] + (v - xs[-1])
        return float(np.interp(v, xs, ys))
    return f


def _broadcast_layout(height: float, presentation: str) -> Layout:
    base = HORIZONTAL_LAYOUT
    w, h = base.width, height
    if presentation in ("footage", *GRAPHIC):
        empty = (0, 0, 0, 0)
        return replace(base, height=h, presentation=presentation, footage=(0, 0, w, h),
                       strip=(40, h - 96, w - 40, h - 36), header=empty, analysis=empty, band=empty,
                       footage_left=40, footage_right=w - 40,
                       caption_base=h - 120, caption_positions=(h - 120, h - 170, h - 230))
    # The inset preserves a 16:9 camera view. Extra height goes to the board and the notes card.
    edge, left, right = 32, 1344, w - 32
    inset_bottom = edge + (right - left) * 9 / 16
    panel = (edge, edge, left - 24, h - 144)
    x0, y0, x1, y1 = panel
    title_top = inset_bottom + 14
    return replace(base, height=h, presentation=presentation,
                   footage=(left, edge, right, inset_bottom),
                   strip=(left, title_top, right, title_top + 56), header=(left, title_top + 56, right, h - edge),
                   analysis=panel, band=(left, title_top, right, h - edge),
                   caption_base=h - 28, caption_positions=(h - 28,),
                   column_left=left + 22, column_right=right - 22,
                   footage_left=left + 22, footage_right=right - 22,
                   analysis_left=x0 + 30, analysis_right=x1 - 30, analysis_bottom=y1 - 30,
                   labels=(x0 + 102, y0 + 96, x1 - 102, y1 - 96),
                   canvas=(x0 + 16, y0 + 24, x1 - 16, y1 - 24),
                   camera_box=(x0 + 48, y0 + 66, x1 - 48, y1 - 36),
                   minimap_box=(x0 + 40, y0 + 0.72 * (y1 - y0), x1 - 40, y1 - 16),
                   checklist_top=y0 + 16, checklist_bottom=y0 + 0.72 * (y1 - y0) - 8)


def layout_for(kind: str, width: int, height: int, presentation: str = "split") -> Layout:
    """Pane geometry for an output size. Design width is fixed per layout; design height follows
    the aspect ratio, and each region (footage, title bands, analysis) is re-proportioned rather
    than stretched, so text sizes and line weights stay constant across sizes."""
    if kind == "horizontal":
        base = HORIZONTAL_LAYOUT
        if presentation != "split":
            return _broadcast_layout(base.width * height / width, presentation)
        dw = base.width
        dh = round(dw * height / width)
        bands = base.height - base.strip[1]  # Strip and header keep their height.
        footage = min(round(dh * base.footage[3] / base.height), dh - bands - MIN_CAPTION_BAND)
        if footage < 300:
            raise ConfigError(f"output.size {width}x{height} is too wide for the horizontal layout")
        column = _piecewise([(0, 0), (base.footage[3], footage), (base.strip[1], dh - bands),
                             (base.height, dh)])
        return _remap(base, dw, dh, column, lambda v: v * dh / base.height)
    base = PORTRAIT_LAYOUT
    dw = base.width
    dh = round(dw * height / width)
    titles = base.analysis[1] - base.footage[3]  # Strip and header keep their height.
    footage = round(dh * base.footage[3] / base.height)
    if dh - footage - titles < MIN_ANALYSIS:
        footage = dh - titles - MIN_ANALYSIS
    if footage < 360:
        raise ConfigError(f"output.size {width}x{height} is too short for the stacked portrait layout; "
                          "use output.layout: horizontal")
    top = footage + titles
    column = _piecewise([(0, 0), (base.footage[3], footage), (base.analysis[1], top)])
    analysis = _piecewise([(base.footage[3], footage), (base.analysis[1], top), (base.height, dh)])

    def either(v: float) -> float:
        return column(v) if v <= base.analysis[1] else analysis(v)
    return _remap(base, dw, dh, column, either)


def _smoothstep(x: float) -> float:
    u = min(max(x, 0.0), 1.0)
    return u * u * (3.0 - 2.0 * u)


def _smoother(x: float) -> float:
    u = min(max(x, 0.0), 1.0)
    return u * u * u * (u * (6 * u - 15) + 10)


def _clear_of(pt: Point | None, box: Box, margin: float = 48.0) -> bool:
    if pt is None:
        return True
    dx = max(box[0] - pt[0], 0.0, pt[0] - box[2])
    dy = max(box[1] - pt[1], 0.0, pt[1] - box[3])
    return math.hypot(dx, dy) >= margin


def _fade_by_distance(pt: Point | None, box: Box, near: float = 20.0, far: float = 70.0) -> float:
    """1 when a point is well away from a box, 0 when it is on it."""
    if pt is None:
        return 1.0
    d = math.hypot(max(box[0] - pt[0], 0.0, pt[0] - box[2]), max(box[1] - pt[1], 0.0, pt[1] - box[3]))
    return _smoothstep((d - near) / (far - near))


def _partial_polyline(points: list[Point], fraction: float) -> list[Point]:
    """Prefix of a polyline up to `fraction` in (0, 1] of its arc length."""
    if len(points) < 2 or fraction >= 0.999:
        return points
    lengths = [math.dist(a, b) for a, b in zip(points, points[1:])]
    total = sum(lengths)
    if total <= 1e-6:
        return points
    want = max(0.02, min(1.0, fraction)) * total
    out = [points[0]]
    acc = 0.0
    for a, b, length in zip(points, points[1:], lengths):
        if acc + length >= want:
            u = (want - acc) / max(length, 1e-9)
            out.append((a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u))
            break
        out.append(b)
        acc += length
    return out


def _along(points: list[Point], fraction: float) -> Point:
    return _partial_polyline(points, max(fraction, 1e-3))[-1] if fraction > 0 else points[0]


def court_lines(sport: dict) -> list[list[Point]]:
    """Painted lines as floor polylines in metres, length first."""
    court = sport["court"]
    length, width = float(court["length"]), float(court["width"])
    if not all(math.isfinite(v) and v > 0 for v in (length, width)):
        raise ConfigError("court length and width must be finite and positive")
    out = [[(0, 0), (length, 0), (length, width), (0, width), (0, 0)]]
    out += [[(a, b), (c, d)] for a, b, c, d in sport.get("lines") or []]
    out += [[(a, b), (c, b), (c, d), (a, d), (a, b)] for a, b, c, d in sport.get("rects") or []]
    for x, y, r, start, stop in sport.get("arcs") or []:
        steps = max(8, round(abs(stop - start) / 6))
        angles = [math.radians(start + (stop - start) * i / steps) for i in range(steps + 1)]
        out.append([(x + r * math.cos(a), y + r * math.sin(a)) for a in angles])
    if court.get("divider") not in (None, "none"):
        at = float(court.get("divider_at", length / 2))
        out.append([(at, 0), (at, width)])
    return out


class Camera:
    """A pinhole view of the court, scaled to fit `points` into `box`.

    `yaw` orbits the eye around the court centre in degrees, for a slow broadcast move.
    """

    EYES = {"angled": (-0.12, -1.25, 0.62), "side": (0.5, -1.7, 0.22)}  # In court lengths.

    def __init__(self, length: float, width: float, angle: str, points: Sequence[Metres], box: Box,
                 yaw: float = 0.0):
        x, y, z = self.EYES[angle]
        centre = np.array((length / 2, width / 2, 0.0))
        eye = np.array((x * length, y * length, z * length))
        if yaw:
            a = math.radians(yaw)
            rot = np.array(((math.cos(a), -math.sin(a), 0), (math.sin(a), math.cos(a), 0), (0, 0, 1)))
            eye = centre + rot @ (eye - centre)
        self.eye = eye
        ahead = centre - self.eye
        ahead /= np.linalg.norm(ahead)
        right = np.cross(ahead, (0, 0, 1))
        right /= np.linalg.norm(right)
        self.axes = np.array((right, np.cross(ahead, right), ahead))
        flat = np.array([self._flat(p) for p in points])
        low, high = flat.min(axis=0), flat.max(axis=0)
        self.scale = min((box[2] - box[0]) / (high[0] - low[0]), (box[3] - box[1]) / (high[1] - low[1]))
        self.offset = np.array(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)) - (low + high) / 2 * self.scale

    def _flat(self, p: Metres) -> np.ndarray:
        x, y, depth = self.axes @ (np.asarray(p, float) - self.eye)
        return np.array((x, y)) / depth

    def point(self, x: float, y: float, z: float = 0) -> Point:
        u, v = self._flat((x, y, z)) * self.scale + self.offset
        return float(u), float(v)

    def depth(self, x: float, y: float, z: float = 0) -> float:
        return float((self.axes @ (np.array((x, y, z), float) - self.eye))[2])


def smooth_trail(points: Sequence[Point], step: float = 5.0) -> list[Point]:
    """Round the displayed trace within one uninterrupted flight; never alter its evidence.

    Resample at a fixed design-pixel spacing so dense linear interpolations do not preserve
    sharp corners. Three bounded corner-cutting passes produce a quadratic spline inside
    the observed convex hull, with the first and current positions pinned exactly.
    """
    pts = [tuple(p) for i, p in enumerate(points) if i == 0 or math.dist(p, points[i - 1]) > 1e-6]
    if len(pts) < 3:
        return pts
    length = sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))
    n = max(2, math.ceil(length / max(8 * step, 1.0)))
    curve = [pts[0], *[_along(pts, i / n) for i in range(1, n)], pts[-1]]
    for _ in range(3):
        rounded = [curve[0]]
        for a, b in zip(curve, curve[1:]):
            rounded.extend((tuple(0.75 * x + 0.25 * y for x, y in zip(a, b)),
                            tuple(0.25 * x + 0.75 * y for x, y in zip(a, b))))
        curve = [*rounded, curve[-1]]
    return curve


def smooth_track(frames: Sequence[float], points: Sequence[Point], half: float) -> list[Point]:
    """Display positions from noisy per-frame detections: tricube-weighted local quadratics in time.

    A flying ball is close to a parabola over a few tenths of a second, so a local quadratic
    removes detector jitter (blur, partial occlusion) without flattening the arc the way a
    spatial filter does. Used only for drawing; the evidence itself is not changed.
    """
    t = np.asarray(frames, float)
    xy = np.asarray(points, float).reshape(-1, 2)
    if len(t) < 4 or half <= 0:
        return [tuple(map(float, p)) for p in xy]
    out = []
    for f in t:
        d = np.abs(t - f) / (half + 1.0)
        near = d < 1.0
        if near.sum() < 4:
            out.append(tuple(map(float, xy[np.argmin(np.abs(t - f))])))
            continue
        weight = (1.0 - d[near] ** 3) ** 3
        u = t[near] - f
        basis = np.stack((np.ones_like(u), u, u * u), axis=1) * np.sqrt(weight)[:, None]
        coef, *_ = np.linalg.lstsq(basis, xy[near] * np.sqrt(weight)[:, None], rcond=None)
        out.append((float(coef[0, 0]), float(coef[0, 1])))
    return out


def clear_of(points: Sequence[Point], center: Point, radius: float) -> list[Point]:
    """The path cut where it last enters a circle around `center`, so it never touches the ball."""
    pts = [tuple(p) for p in points]
    while pts and math.dist(pts[-1], center) < radius:
        inside = pts.pop()
        if pts and math.dist(pts[-1], center) >= radius:
            a, b = np.asarray(pts[-1], float), np.asarray(inside, float)
            d, f = b - a, a - np.asarray(center, float)
            qa, qb, qc = d @ d, 2 * f @ d, f @ f - radius * radius
            u = (-qb - math.sqrt(max(qb * qb - 4 * qa * qc, 0.0))) / (2 * qa) if qa > 0 else 0.0
            pts.append(tuple(map(float, a + d * min(max(u, 0.0), 1.0))))
            break
    return pts if len(pts) >= 2 else []


def trim_head(points: Sequence[Point], gap: float) -> list[Point]:
    """The path with its last `gap` units of length removed, so a trail stops behind the ball."""
    pts = [tuple(p) for p in points]
    left = gap
    while len(pts) >= 2 and left > 0:
        a, b = pts[-2], pts[-1]
        seg = math.dist(a, b)
        if seg > left:
            u = (seg - left) / seg
            pts[-1] = tuple(p + (q - p) * u for p, q in zip(a, b))
            return pts
        left -= seg
        pts.pop()
    return pts if len(pts) >= 2 else []


def airborne(span: Sequence[Observation], frame: int) -> Sequence[Observation]:
    """The part of a span between the floor touches either side of `frame`, declared or not."""
    floor = [i for i, o in enumerate(span) if o.point[2] <= FLOOR]
    first = max((i for i in floor if span[i].frame <= frame), default=0)
    last = min((i for i in floor if span[i].frame > frame), default=len(span) - 1)
    return span[first:last + 1]


def apex(span: Sequence[Observation]) -> Observation | None:
    """Highest supplied sample of one uninterrupted flight, if it rises to it and falls again."""
    if len(span) < 3:
        return None
    top = max(range(len(span)), key=lambda i: span[i].point[2])
    return span[top] if 0 < top < len(span) - 1 else None


def crossing(span: Sequence[Observation], at: float) -> Observation | None:
    """The interpolated sample where a flight crosses the divider plane `length = at`."""
    for a, b in zip(span, span[1:]):
        if (a.point[0] - at) * (b.point[0] - at) <= 0 and a.point[0] != b.point[0]:
            u = (at - a.point[0]) / (b.point[0] - a.point[0])
            return Observation(round(a.frame + (b.frame - a.frame) * u),
                               tuple(p + (q - p) * u for p, q in zip(a.point, b.point)), a.quality)
    return None


def aim(targets: list[list[Point]], reach: Point, middle: Point, window: int) -> list[Point]:
    """One crop centre per frame: fixed when the action fits in `reach`, else a smoothed follow."""
    points = np.array([p for group in targets for p in group], float)
    if not len(points):
        return [middle] * len(targets)
    low, high = points.min(axis=0), points.max(axis=0)
    out = np.empty((len(targets), 2))
    for axis in (0, 1):
        out[:, axis] = (low[axis] + high[axis]) / 2
        if high[axis] - low[axis] <= reach[axis]:
            continue
        known = [i for i, group in enumerate(targets) if group]
        means = [float(np.mean([p[axis] for p in targets[i]])) for i in known]
        path = np.interp(np.arange(len(targets)), known, means)
        pad = min(window, len(path) - 1)
        padded = np.pad(path, pad, mode="edge")
        kernel = np.ones(2 * pad + 1) / (2 * pad + 1)
        out[:, axis] = np.convolve(padded, kernel, mode="valid")
    return [tuple(map(float, p)) for p in out]


def fit_board(every: list[Point], labelled: list[Point], canvas: Box = CANVAS, labels: Box = LABELS,
              most: float = MAX_BOARD_SCALE) -> tuple[float, float, float]:
    """Largest scale and offsets that keep `every` point on the canvas and `labelled` points
    where their text stays readable, centred on the action as far as both allow."""
    scale = most
    ranges = []
    for axis, (a, b, c, d) in enumerate(((canvas[0], canvas[2], labels[0], labels[2]),
                                         (canvas[1], canvas[3], labels[1], labels[3]))):
        p = [q[axis] for q in every]
        q = [r[axis] for r in labelled]
        p0, p1 = min(p), max(p)
        caps = [(b - a) / max(p1 - p0, 1e-6)]
        if q:
            q0, q1 = min(q), max(q)
            caps.append((d - c) / max(q1 - q0, 1e-6))
            if q1 > p0:
                caps.append((d - a) / (q1 - p0))
            if p1 > q0:
                caps.append((b - c) / (p1 - q0))
        else:
            q0, q1, c, d = p0, p1, a, b  # Nothing labelled: only the canvas bounds apply.
        scale = min(scale, *caps)
        ranges.append((a, b, c, d, p0, p1, q0, q1))
    out = [scale]
    for a, b, c, d, p0, p1, q0, q1 in ranges:
        lo = max(a - scale * p0, c - scale * q0)
        hi = min(b - scale * p1, d - scale * q1)
        want = (a + b) / 2 - scale * (p0 + p1) / 2
        out.append(min(max(want, lo), hi) if lo <= hi else (lo + hi) / 2)
    return out[0], out[1], out[2]


@dataclass(frozen=True)
class Shot:
    """Placement decided once for a run of frames, so graphics do not jitter."""
    view: str
    reason: str  # UI key explaining a fallback, or ''.
    angle: str
    camera: Camera | None
    board: tuple[float, float, float]  # Scale and offsets from metres to design units.
    label: Point | None  # Anchor for the subject's name in a close-up.
    wide: tuple[float, float, float] | None = None  # Board transform the push-in starts from.
    flights: tuple[Metres, ...] = ()  # Flight samples the orbiting camera keeps in frame.
    start: int = 0  # Output frame where this run begins.


class Composer:
    def __init__(self, proj: Project, evidence: Evidence, plan: tuple[Frame, ...], native: tuple[int, int],
                 captions: Sequence[Cue] = ()):
        self.proj, self.settings, self.evidence, self.plan = proj, proj.portrait, evidence, plan
        self.native = native  # Width, height.
        self.captions, self.caption_starts = captions, [c.start for c in captions]
        self.colors = proj.theme["colors"]
        self.pal = self._palette(self.colors)
        self.style = proj.theme.get("style") or {}
        self.fonts = {k: resolve_font(v) for k, v in proj.theme.get("fonts", {}).items()}
        self.fonts["headline"] = self.fonts.get("headline") or self.fonts.get("display")
        self.fonts["caption"] = self.fonts.get("caption") or self.fonts["headline"]
        kind = self.settings.layout
        size = coach_size(self.settings.size, kind)
        base = layout_for(kind, *size)
        broadcast = self.settings.presentation == "broadcast"
        modes = ({mode: layout_for(kind, *size, mode) for mode in PRESENTATIONS if mode != "split"}
                 if broadcast else {})
        modes["split"] = base
        self.layouts: dict[int, Layout] = {}
        self.L = base
        path = self.settings.masks
        self.masks = (() if self.L.kind == "horizontal"
                      else load_masks(proj.portrait.platforms, proj.path(path) if path else None,
                                      (self.L.width, self.L.height)))
        self.court = proj.sport["court"]
        self.length, self.width = float(self.court["length"]), float(self.court["width"])
        self._courts: dict[tuple, tuple[np.ndarray, np.ndarray]] = {}  # Drawn courts, see _court.
        self.lines = court_lines(proj.sport)
        self.fallbacks: list[dict] = []
        self.problems: dict[tuple, dict] = {}
        self.sheet: Sheet | None = None
        self.times: dict[tuple[int, str], float] = {}
        self.shots: list[Shot] = [None] * len(plan)
        self.crops: list[tuple[Point, Point, float, float]] = [None] * len(plan)
        self.show = Show(self) if broadcast else None
        self._native: np.ndarray | None = None
        for (index, _), run in groupby(plan, key=lambda f: (f.segment.index, self._shot(f.source))):
            frames = list(run)
            if index not in self.layouts:
                seg = frames[0].segment
                default = "footage" if seg.type == "live" or seg.spec["pane"]["view"] == "detail" else "analysis"
                mode = seg.spec.get("presentation", default) if broadcast else "split"
                if not isinstance(mode, str) or mode not in modes:
                    raise ConfigError(f"segments[{index}].presentation must be one of {', '.join(PRESENTATIONS)}")
                if self.show:
                    requirements(proj, self.show.programme, mode, f"segments[{index}]")
                self.layouts[index] = modes[mode]
            self.L = self.layout_at(frames[0])
            self._prepare(frames)
        if plan:
            self.L = self.layout_at(plan[0])

    def layout_at(self, frame: Frame) -> Layout:
        """The crop and analysis geometry for this frame, regardless of draw order."""
        return self.layouts[frame.segment.index]

    @staticmethod
    def _palette(colors: dict) -> dict[str, Color]:
        """Portrait roles, each falling back to a long-standing theme key."""
        def pick(key: str, fallback: str) -> Color:
            return tuple(colors.get(key, colors[fallback]))
        return {"pane": pick("pane", "diagram_bg"), "board": pick("board", "court"),
                "zone": pick("board_zone", "board" if "board" in colors else "court"),
                "line": pick("board_line", "court_line"), "strip": pick("strip", "primary"),
                "ink": pick("ink", "primary"), "focus": pick("focus", "highlight"),
                "ball": pick("ball", "highlight"), "home": pick("home", "primary"),
                "away": pick("away", "accent"), "route": pick("route", "positive"),
                "lit": pick("caption_lit", "highlight"),
                "caption": tuple(colors.get("caption", (255, 255, 255)))}  # Always over dark footage.

    # -------------------------------------------------------------- evidence
    def _shot(self, source: int) -> int:
        return bisect_right(getattr(self.evidence, "cuts", ()), source)

    def ui(self, key: str) -> str:
        return str(self.proj.strings.get(key, key))

    def event(self, frame: Frame) -> Event | None:
        return self.evidence.events.get(frame.segment.spec.get("event"))

    def subject(self, frame: Frame) -> str:
        event = self.event(frame)
        return (frame.segment.spec["pane"].get("subject") or (event.actor if event else None)
                or self.settings.focus or "")

    def confirmed(self, frame: Frame) -> bool:
        """Only a reviewed event naming this subject identifies the player in a close-up."""
        event = self.event(frame)
        return bool(event and event.review == "confirmed" and event.actor and event.actor == self.subject(frame))

    def name(self, subject: str) -> str:
        """The approved focus name in the job's script; every other player stays unnamed."""
        names = self.settings.names.get(subject, ()) if subject == self.settings.focus else ()
        native = self.proj.language.split("-")[0] in ("zh", "ja")
        return next((n for n in names if _unicode(n) == native), names[0] if names else "")

    def jersey(self, subject: str) -> str:
        jerseys = getattr(self.settings, "jerseys", None) or {}
        return str(jerseys.get(subject, ""))

    def team(self, subject: str) -> str:
        teams = getattr(self.settings, "teams", None) or {}
        return str(teams.get(subject, ""))

    def at_contact(self, source: int) -> list[Event]:
        shot = self._shot(source)
        return [e for e in self.evidence.events.values()
                if e.review == "confirmed" and e.actor and abs(e.frame - source) <= CONTACT_FRAMES
                and self._shot(e.frame) == shot]

    def _action(self, source: int) -> list[Box]:
        """Native boxes around the hands, ball and body at a reviewed contact."""
        pad = self.native[1] * 0.045
        boxes = []
        for event in self.at_contact(source):
            points = [p for p in (self.evidence.point("ball", source),
                                  self.evidence.point("subjects", source, event.actor)) if p]
            if points:
                xs, ys = zip(*points)
                boxes.append((min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad))
        return boxes

    def _phase(self, frame: Frame) -> dict | None:
        phases = frame.segment.spec["pane"].get("phases") or []
        if not phases:
            return None
        chosen = phases[0]
        now = self._local(frame)
        for i, entry in enumerate(phases):
            at = entry["at"]
            if (frame.source >= at) if type(at) in (int, float) else (now >= self.when(frame, f"phase{i}")):
                chosen = entry
        return chosen

    def _beat_accent(self, frame: Frame, shot: Shot) -> Color:
        beat = frame.segment.spec.get("beat")
        if beat == "drill":
            return self.pal["ball"]
        if beat in CLOSING or frame.segment.spec["pane"].get("route"):
            return self.pal["route"]
        if beat == "outcome" or shot.view == "flight":
            return self.pal["ball"]
        return self.pal["focus"]

    # -------------------------------------------------------------- word cues
    @staticmethod
    def _local(frame: Frame) -> float:
        return float(frame.local / frame.fps)

    def _voiced(self, seg) -> tuple[float, float]:
        """Start and end of the segment's narration, in segment seconds."""
        clips = [c for c in seg.clips if c.length > 0]
        if not clips:
            return 0.0, seg.dur
        return min(c.at for c in clips), max(c.end for c in clips)

    def _cue(self, seg, expr, default: float) -> float:
        """Segment seconds for a cue (`1.2`, `'@word'`, `'@word#2-0.1'`, `'vo_end'`), or `default`."""
        if expr is None:
            return default
        try:
            value = seg.cue(expr)
        except ConfigError as exc:
            raise ConfigError(f"segments[{seg.index}].pane: {exc}") from exc
        return min(max(value, 0.0), seg.dur)

    def _resolve_cues(self, seg) -> None:
        """Every word-locked reveal, resolved once so a missing word fails before rendering."""
        if (seg.index, "ready") in self.times:
            return
        pane, put = seg.spec["pane"], self.times.__setitem__
        start, end = self._voiced(seg)
        span = max(end - start, 0.5)
        put((seg.index, "reveal"), self._cue(seg, pane.get("reveal"), min(start + 0.35, seg.dur * 0.3)))
        for i, phase in enumerate(pane.get("phases") or ()):
            if isinstance(phase.get("at"), str):
                put((seg.index, f"phase{i}"), self._cue(seg, phase["at"], 0.0))
        tosses = pane.get("tosses") or ()
        for i, toss in enumerate(tosses):
            put((seg.index, f"toss{i}"), self._cue(seg, toss.get("at"), start + 0.05 * span + i * 0.12 * span))
        steps = pane.get("steps") or ()
        for i, step in enumerate(steps):
            at = step.get("at") if isinstance(step, dict) else None
            put((seg.index, f"step{i}"), self._cue(seg, at, start + span * (0.12 + 0.5 * i / max(1, len(steps)))))
        last = self.times.get((seg.index, f"step{len(steps) - 1}"), start + 0.55 * span) if steps else start + 0.4 * span
        partner = pane.get("partner") or {}
        pair = self._cue(seg, partner.get("at"), min(last + 0.7, seg.dur * 0.82))
        put((seg.index, "pair"), pair)
        put((seg.index, "call"), self._cue(seg, partner.get("call_at"), min(pair + 0.5, seg.dur * 0.9)))
        put((seg.index, "ready"), 0.0)

    def when(self, frame: Frame, key: str) -> float:
        return self.times[(frame.segment.index, key)]

    # -------------------------------------------------------------- placement
    def _resolve(self, run: list[Frame]) -> tuple[str, str]:
        seg = run[0].segment
        view = seg.spec["pane"]["view"]
        if view != "flight" or any(self.evidence.point("flight", f.source) for f in run):
            return view, ""
        if self.settings.fallback == "error":
            raise ConfigError(f"segments[{seg.index}].pane.view: no flight evidence for '{seg.id}'")
        self.fallbacks.append({"segment": seg.id, "requested": view, "shown": self.settings.fallback,
                               "reason": "no flight evidence"})
        return self.settings.fallback, "no_depth"

    def _prepare(self, run: list[Frame]) -> None:
        first, spec = run[0], run[0].segment.spec
        L = self.L
        view, reason = (spec["pane"]["view"], "") if L.presentation == "footage" else self._resolve(run)
        self._resolve_cues(first.segment)
        pane = spec["pane"]
        blank = np.empty((self.native[1], self.native[0], 0))
        middle = (self.native[0] / 2, self.native[1] / 2)
        window = round(0.6 * first.fps)
        subject = self.subject(first)
        point = self.evidence.point

        fzoom = float(spec.get("footage_zoom", 1.0))
        top = Crop.cover(blank, (int(L.footage[2] - L.footage[0]), int(L.footage[3] - L.footage[1])), zoom=fzoom)
        targets = [[p for p in (point("ball", f.source),
                                point("subjects", f.source, subject)) if p] for f in run]
        wide = ([tuple(spec["crop"])] * len(run) if spec.get("crop")
                else aim(targets, (top.width * 0.84, top.height * 0.84), middle, window))
        if L.presentation in ("footage", *GRAPHIC):
            shot = Shot(view, reason, "", None, (0, 0, 0), None, start=first.index)
            if L.presentation in GRAPHIC:  # A steady full frame behind the softened card backdrop.
                wide, fzoom = [middle] * len(run), 1.0
            for f, center in zip(run, wide):
                self.crops[f.index] = (center, center, fzoom, fzoom)
                self.shots[f.index] = shot
            return

        zoom = float(pane.get("zoom", 2.2))
        zoom_end = float(pane.get("zoom_end", zoom))
        low = Crop.cover(blank, (int(L.analysis[2] - L.analysis[0]), int(L.analysis[3] - L.analysis[1])),
                         zoom=max(zoom, zoom_end))
        close = aim([[p for p in (point("subjects", f.source, subject),) if p] or
                     [p for p in (point("ball", f.source),) if p] for f in run],
                    (low.width * 0.3, low.height * 0.3), middle, window)
        # Put the subject at the middle of the visible part of the pane, clear of platform controls.
        aw, ah = L.analysis[2] - L.analysis[0], L.analysis[3] - L.analysis[1]
        shift = (0.5 - ((L.analysis_left + L.analysis_right) / 2 - L.analysis[0]) / aw,
                 0.5 - ((L.analysis[1] + L.analysis_bottom) / 2 - L.analysis[1]) / ah)
        close = [(x + shift[0] * low.width, y + shift[1] * low.height) for x, y in close]
        count = max(1, len(run) - 1)
        for idx, (f, a, b) in enumerate(zip(run, wide, close)):
            z = zoom + (zoom_end - zoom) * _smoothstep(idx / count) if zoom_end != zoom else zoom
            self.crops[f.index] = (a, b, fzoom, z)

        board, start = self._board_shot(run, view)
        angle = pane.get("angle", "angled")
        flights = ()
        camera = None
        if view == "flight":
            reach = round(FLIGHT_TRAIL_SECONDS * first.source_fps)
            low_f, high_f = min(f.source for f in run) - reach, max(f.source for f in run)
            spans = {id(s): s for f in run if (s := self.evidence.path("flight", f.source))}
            flights = tuple(o.point for span in spans.values() for o in span if low_f <= o.frame <= high_f)
            camera = self._camera(run, angle, flights, 0.0)
        label = self._name_anchor(run) if view == "detail" else None
        shot = Shot(view, reason, angle, camera, board, label, start, flights, run[0].index)
        for f in run:
            self.shots[f.index] = shot

    def _active(self, run: list[Frame], view: str) -> tuple[list[Point], list[Point]]:
        """(points the board must show, points whose labels must stay readable), in metres."""
        pane = run[0].segment.spec["pane"]
        point = self.evidence.point
        focus = self.settings.focus or self.subject(run[0])
        drawn = [tuple(p) for p in (*(pane.get("route") or ()), *(pane.get("partner_route") or ()))]
        if pane.get("target_zone"):
            x, y, r = pane["target_zone"]
            drawn += [(x - r, y - r), (x + r, y + r)]
        if view == "drill":
            if pane.get("coach"):
                drawn.append(tuple(pane["coach"]))
            drawn += [tuple(t["to"]) for t in pane.get("tosses") or ()]
            if pane.get("partner"):
                drawn += [tuple(pane["partner"]["start"]), tuple(pane["partner"]["to"])]
            return drawn, []  # Drill chips are decorative; the diagram may use the whole canvas.
        own = [p[:2] for f in run if (p := point("players", f.source, focus))]
        ball = [p[:2] for f in run if (p := point("flight", f.source))]
        pair = pane.get("spacing") or ()
        spaced = [p[:2] for f in run for i in pair if (p := point("players", f.source, i))]
        seen = [p[:2] for f in run[::max(1, len(run) // 12)] for i in self.evidence.players
                if (p := point("players", f.source, i))]
        core = [*own, *ball, *spaced, *drawn]
        if core:
            cx = float(np.mean([p[0] for p in core]))
            near = [p for p in seen if abs(p[0] - cx) <= 0.42 * self.length]
        else:
            near = seen
        return [*core, *near], [*own, *spaced]  # Only critical labels need the readable band.

    def _board_shot(self, run: list[Frame], view: str) -> tuple[tuple[float, float, float], tuple | None]:
        """Board transform for a run: the action, never cropped, in the full-bleed canvas."""
        every, labelled = self._active(run, view)
        if not every:
            every = [(0.0, 0.0), (self.length, self.width)]
        xs = [p[0] for p in every]
        cx = (min(xs) + max(xs)) / 2
        span = max(max(xs) - min(xs) + 2.4, 0.55 * self.length if view != "drill" else 0.5 * self.length)
        span = min(span, self.length + 2.0)
        x0 = min(max(cx - span / 2, -1.0), self.length + 1.0 - span)
        frame = [(x0, -0.6), (x0 + span, self.width + 0.6)]
        board = fit_board([*every, *frame], labelled, self.L.canvas, self.L.labels, self.L.max_board_scale)
        whole = fit_board([(-0.8, -0.6), (self.length + 0.8, self.width + 0.6)], labelled,
                          self.L.canvas, self.L.labels, self.L.max_board_scale)
        push = run[0].segment.spec["pane"].get("push", view == "board")
        wide = whole if push and abs(whole[0] - board[0]) > 2 else None
        return board, wide

    def _board_at(self, frame: Frame, shot: Shot) -> tuple[float, float, float]:
        if not shot.wide:
            return shot.board
        u = _smoother(self._local(frame) / PUSH_SECONDS)
        return tuple(a + (b - a) * u for a, b in zip(shot.wide, shot.board))

    def _camera(self, run: list[Frame], angle: str, flights: Sequence[Metres], yaw: float) -> Camera:
        net = max(self._net(), 0.08 * self.length)
        at = float(self.court.get("divider_at", self.length / 2))
        # Frame the half where the ball flies, up to the net; the far half may leave the canvas.
        middle = float(np.mean([p[0] for p in flights])) if flights else self.length / 2
        if not flights or self.court.get("divider") in (None, "none"):
            ends = (0.0, self.length)
        else:
            ends = (0.0, at + 1.0) if middle < at else (at - 1.0, self.length)
        corners = [(x, y, 0.0) for x in ends for y in (0, self.width)]
        tops = [(at, 0.0, net * 1.1), (at, self.width, net * 1.1)]
        lifted = [(x, y, z * 1.08 + 0.3) for x, y, z in flights]
        return Camera(self.length, self.width, angle, [*corners, *tops, *lifted, *((x, y, 0) for x, y, _ in flights)],
                      self.L.camera_box, yaw)

    def _camera_at(self, frame: Frame, shot: Shot) -> Camera:
        orbit = float(frame.segment.spec["pane"].get("orbit", 26))
        if not orbit:
            return shot.camera
        u = _smoother(self._local(frame) / max(frame.segment.dur, 1e-6))
        return self._camera([frame], shot.angle, shot.flights, orbit * (u - 0.5))

    def _net(self) -> float:
        return float(self.court.get("divider_height") or 0) if self.court.get("divider") == "net" else 0.0

    def _name_anchor(self, run: list[Frame]) -> Point:
        """The corner that stays clear of the action for the longest part of the shot."""
        L = self.L
        busy = []
        for f in run:
            crop = self._crop(f, L.analysis)
            points = [p for p in (self.evidence.point("ball", f.source),
                                  self.evidence.point("subjects", f.source, self.subject(f))) if p]
            busy += [self._to_design(crop, L.analysis, (x - 30, y - 30, x + 30, y + 30)) for x, y in points]
        low = L.analysis_bottom - (194 if run[0].segment.spec.get("instruction") else 114)
        top = L.analysis[1] + 22
        corners = [(L.analysis_left, top), (L.analysis_right - 300, top),
                   (L.analysis_left, low), (L.analysis_right - 300, low)]
        return min(corners, key=lambda c: sum(overlap((c[0], c[1], c[0] + 300, c[1] + 70), b) for b in busy))

    def _crop(self, frame: Frame, pane: Box) -> Crop:
        wide, close, fzoom, zoom = self.crops[frame.index]
        blank = np.empty((self.native[1], self.native[0], 0))
        size = (int(pane[2] - pane[0]), int(pane[3] - pane[1]))
        return (Crop.cover(blank, size, wide, fzoom) if pane == self.layout_at(frame).footage
                else Crop.cover(blank, size, close, zoom))

    @staticmethod
    def _to_design(crop: Crop, pane: Box, box: Box) -> Box:
        (x0, y0), (x1, y1) = crop.point(*box[:2]), crop.point(*box[2:])
        return x0 + pane[0], y0 + pane[1], x1 + pane[0], y1 + pane[1]

    @staticmethod
    def _clip_pane(box: Box, pane: Box) -> Box | None:
        x0, y0 = max(box[0], pane[0]), max(box[1], pane[1])
        x1, y1 = min(box[2], pane[2]), min(box[3], pane[3])
        return (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else None

    def _floor_to_native(self, source: int, points: Sequence[Point]) -> list[Point] | None:
        """Court metres to native pixels through the evidence homography, when one is supplied."""
        h = self.evidence.point("homography", source)
        if not h:
            return None
        matrix = np.array(h, float).reshape(3, 3)
        out = []
        for x, y in points:
            u, v, w = matrix @ (x, y, 1.0)
            if w <= 1e-9:
                return None
            out.append((u / w, v / w))
        return out

    # -------------------------------------------------------------- drawing
    @staticmethod
    @lru_cache(maxsize=4)
    def _backdrop(w: int, h: int, pane: Color) -> np.ndarray:
        """Analysis canvas: the theme surface with a soft vignette, built once per size."""
        rows, cols = h, w
        yy, xx = np.mgrid[0:rows, 0:cols].astype(np.float32)
        glow = np.exp(-(((xx / cols - 0.5) / 0.7) ** 2 + ((yy / rows - 0.32) / 0.75) ** 2))
        base = np.asarray(pane, np.float32)
        image = base * (0.72 + 0.34 * glow[..., None])
        return np.clip(image, 0, 255).astype(np.uint8)

    def draw(self, frame: Frame, native: np.ndarray, size: tuple[int, int]) -> Image.Image:
        w, h = size
        L = self.L = self.layout_at(frame)
        s = w / L.width
        shot = self.shots[frame.index]
        accent = self._beat_accent(frame, shot)
        pixels = np.empty((h, w, 3), np.uint8)
        pixels[:] = self.pal["pane"]
        sheet = self.sheet = Sheet(pixels, self.fonts, L.width, L.height)
        if self.masks:
            sheet.safe = (max(m.safe[0] for m in self.masks), max(m.safe[1] for m in self.masks),
                          min(m.safe[2] for m in self.masks), min(m.safe[3] for m in self.masks))
            sheet.keepout = [b for m in self.masks for b in m.blocked]
        else:
            sheet.safe = (0, 0, L.width, L.height)
            sheet.keepout = []
        self._native = native
        if L.presentation in GRAPHIC:
            self._paste(pixels, native, self._crop(frame, L.footage), (0, 0, L.width, h / s), s)
            self.show.backdrop(sheet)
            self.show.card(sheet, frame, L.presentation)
        elif L.presentation == "analysis":
            self._broadcast_analysis(sheet, frame, shot, native, accent)
        else:
            # A downscaled preview can round its height by a pixel; a replay still fills it.
            dest = (0, 0, L.width, h / s) if L.presentation == "footage" else L.footage
            self._paste(pixels, native, self._crop(frame, L.footage), dest, s)
            self._footage_overlays(sheet, frame, shot)
            if L.presentation == "footage":
                self._lower_third(sheet, frame, accent)
            else:
                self._split_view(sheet, frame, shot, native, accent)
        self._caption(sheet, frame)
        image = sheet.finish()
        self._record(frame, sheet)
        phase = self.show.stinger_phase(frame) if self.show else None
        if phase is not None:
            pixels = np.asarray(image).copy()
            self.show.stinger(pixels, phase)
            image = Image.fromarray(pixels)
        return image

    def _split_view(self, sheet: Sheet, frame: Frame, shot: Shot, native: np.ndarray, accent: Color) -> None:
        L = self.L
        pixels, s = sheet.a, sheet.s
        # Titles first, so labels in the view avoid them; their band is restored over any overflow.
        self._strip(sheet, frame, shot, accent)
        if shot.view != "checklist" or L.kind == "horizontal":
            self._header(sheet, frame, shot, accent)
        else:
            sheet.rect(L.header, self.pal["ink"])
        bx0, by0, bx1, by1 = (round(v * s) for v in L.band)
        titles = pixels[by0:by1, bx0:bx1].copy()
        ax0, ay0, ax1, ay1 = (round(v * s) for v in L.analysis)
        # A board zoomed on the action may run past its pane. Full-width portrait panes lose
        # that overflow at the frame edge; a side column must not paint over the footage.
        beside = L.analysis[0] > 0 or L.analysis[2] < L.width
        outside = pixels.copy() if beside else None
        self._draw_view(sheet, frame, shot, native)
        if outside is not None:
            inside = pixels[ay0:ay1, ax0:ax1].copy()
            pixels[:] = outside
            pixels[ay0:ay1, ax0:ax1] = inside
        pixels[by0:by1, bx0:bx1] = titles

    def _draw_view(self, sheet: Sheet, frame: Frame, shot: Shot, native: np.ndarray) -> None:
        box, s = self.L.analysis, sheet.s
        if shot.view == "detail":
            self._paste(sheet.a, native, self._crop(frame, box), box, s)
            sheet.gradient_v((box[0], box[1], box[2], box[1] + 90), (4, 8, 18), 0.45, 0.0)
        else:
            x0, y0, x1, y1 = (round(v * s) for v in box)
            sheet.a[y0:y1, x0:x1] = self._backdrop(x1 - x0, y1 - y0, self.pal["pane"])
        getattr(self, f"_{shot.view}")(sheet, frame, shot)

    def _broadcast_analysis(self, sheet: Sheet, frame: Frame, shot: Shot,
                            native: np.ndarray, accent: Color) -> None:
        L = self.L
        panel = Sheet(sheet.a, self.fonts, L.width, L.height)
        panel.safe = L.analysis
        self._draw_view(panel, frame, shot, native)
        x0, y0, x1, y1 = (round(v * sheet.s) for v in L.analysis)
        # Mask both the geometry and the deferred type to the board, not just the court pixels.
        rendered = np.asarray(panel.finish())
        sheet.a[:] = self.pal["pane"]
        sheet.a[y0:y1, x0:x1] = rendered[y0:y1, x0:x1]
        for item in panel.items:
            if inside(item.box, L.analysis):
                sheet.items.append(item)
            elif item.critical:
                self._problem(frame, "outside analysis pane", item.name, "", True)
        sheet.contacts.extend(panel.contacts)
        sheet.outline(L.analysis, self.pal["line"], 1.5, 0, 0.36)
        crop = self._crop(frame, L.footage)
        self._paste(sheet.a, native, crop, L.footage, sheet.s)
        sheet.contacts.extend(c for box in self._action(frame.source)
                              if (c := self._clip_pane(self._to_design(crop, L.footage, box), L.footage)))
        self._analysis_card(sheet, frame, shot, accent)

    @staticmethod
    def _paste(pixels: np.ndarray, native: np.ndarray, crop: Crop, pane: Box, s: float) -> None:
        x0, y0, x1, y1 = (round(v * s) for v in pane)
        roi = native[crop.top:crop.top + crop.height, crop.left:crop.left + crop.width]
        mode = cv2.INTER_AREA if crop.width > x1 - x0 else cv2.INTER_CUBIC
        pixels[y0:y1, x0:x1] = cv2.cvtColor(cv2.resize(roi, (x1 - x0, y1 - y0), interpolation=mode),
                                           cv2.COLOR_BGR2RGB)

    def _chip(self, sheet: Sheet, name: str, text: str, at: list[Point], color: Color, *, size: int = 26,
              align: str = "left", filled: bool = True, critical: bool = True, anchor: str = "top", opacity: float | None = None) -> Box | None:
        """Broadcast chip: a filled plate with dark ink, or a dark plate outlined in `color`.

        A decorative (non-critical) chip is left out when every position collides; a critical
        one is still drawn at its first position, so the audit reports it.
        """
        return sheet.note(name, text, at, size, 600, _readable(color) if filled else self.colors["text"],
                          role="headline", align=align, fill=color if filled else self.pal["strip"],
                          fill_alpha=opacity if opacity is not None else (1.0 if filled else 0.88), border=None if filled else color,
                          pad=size * 0.42, minimum=max(16, size - 10), radius=5, shadow=True,
                          critical=critical, anchor=anchor, optional=not critical)

    def _footage_overlays(self, sheet: Sheet, frame: Frame, shot: Shot) -> None:
        """Broadcast telestration on top native footage, keeping contacts and patches clear."""
        L = self.L
        fx0, fy0, fx1, fy1 = L.footage
        crop = self._crop(frame, L.footage)
        source = frame.source
        sheet.gradient_v((fx0, fy0, fx1, fy0 + 260), (4, 8, 18), 0.5, 0.0)
        sheet.gradient_v((fx0, fy1 - 330, fx1, fy1), (4, 8, 18), 0.0, 0.9)
        contacts = [c for box in self._action(source)
                    if (c := self._clip_pane(self._to_design(crop, L.footage, box), L.footage))]
        sheet.contacts += contacts
        ball_raw = self.evidence.point("ball", source)
        ball_pt = crop.point(*ball_raw) if ball_raw else None
        if ball_pt and not (fx0 <= ball_pt[0] <= fx1 and fy0 <= ball_pt[1] <= fy1):
            ball_pt = None

        # A quiet comet tail from one uninterrupted run of observed detections: smoothed in time,
        # fading towards its tail, and ending a ball-width behind the ball so the ball stays clear.
        ball_span = self.evidence.path("ball", source) if self.settings.footage_trail != "off" else ()
        if ball_span:
            half = max(2.0, FOOTAGE_TRAIL_SMOOTH_SECONDS * frame.source_fps)
            begin = source - round(FOOTAGE_TRAIL_SECONDS * frame.source_fps)
            window = [o for o in ball_span if begin - half <= o.frame <= source]
            if len(window) >= 2:
                smoothed = smooth_track([o.frame for o in window], [o.point[:2] for o in window], half)
                pts = [crop.point(*p) for o, p in zip(window, smoothed) if o.frame >= begin]
                pts = [(x, y) for x, y in pts if fx0 <= x <= fx1 and fy0 <= y <= fy1]
                ball_d = FOOTAGE_BALL_FRACTION * self.native[1] * crop.size[1] / crop.height
                gap = max(16.0, FOOTAGE_TRAIL_GAP * ball_d)
                pts = smooth_trail(pts) if len(pts) >= 2 else []
                pts = clear_of(pts, ball_pt, gap) if ball_pt else trim_head(pts, gap)
                if len(pts) >= 2:
                    sheet.fade_line(pts, self.pal["ball"], 4.0, 0.0, FOOTAGE_TRAIL_ALPHA)

        spec = frame.segment.spec
        focus = self.settings.focus or ""
        show_focus = bool(focus and (self.confirmed(frame) or spec.get("earlier") or spec.get("beat") in CLOSING))
        spot = self.evidence.point("subjects", source, focus) if show_focus else None
        floor = self.evidence.point("players", source, focus) if focus else None
        projected = self._floor_to_native(source, [floor[:2]]) if floor and spot else None
        self._route_on_footage(sheet, frame, crop)
        if spot:
            fx, fy = crop.point(*spot)
            scale_y = crop.size[1] / crop.height
            body_h = self.native[1] * 0.068 * scale_y
            if projected:
                # Floor ring through the court homography: a true circle on the gym floor.
                (gx, gy), = projected
                ring = self._floor_to_native(source, [(floor[0] + 0.22 * math.cos(a), floor[1] + 0.22 * math.sin(a))
                                                      for a in np.linspace(0, 2 * math.pi, 40)])
                ring = [crop.point(*p) for p in ring] if ring else None
                if ring:
                    xs, ys = zip(*ring)
                    box = (min(xs), min(ys), max(xs), max(ys))
                    head_room = max(1.0, box[3] - fy)
                    body_h = max(body_h * 0.6, min(body_h * 1.6, head_room * 1.05))
                    if (fx0 < box[0] and box[2] < fx1 and fy0 + 60 < box[1] and box[3] < fy1 - 8
                            and not any(overlap(box, c) for c in contacts)):
                        sheet.line_alpha(ring, self.pal["focus"], 2.5, 0.42, closed=True)
            else:
                ring_center = (fx, fy + body_h * 0.85)
                ring_rx = max(10.0, min(23.0, body_h * 0.21))
                ring_ry = ring_rx * 0.36
                ring_box = (ring_center[0] - ring_rx, ring_center[1] - ring_ry,
                            ring_center[0] + ring_rx, ring_center[1] + ring_ry)
                if (fx0 < ring_center[0] < fx1 and fy0 + 60 < ring_center[1] < fy1 - 12
                        and not any(overlap(ring_box, c) for c in contacts)):
                    sheet.ring_ellipse(ring_center, ring_rx, ring_ry, self.pal["focus"], width=2.5, fill_alpha=0.0)
            self._focus_tag(sheet, frame, (fx, fy), body_h, ball_pt, contacts)

        # Broadcast identity bug and replay tag (inside both masks; both dodge the ball).
        badge_text = getattr(self.settings, "badge", None)
        fl, fr = L.footage_left, L.footage_right
        below_bug = 54 if self.show and self.show.home and L.presentation == "footage" else 0
        badge_y, tag_y = fy0 + 162 + below_bug, fy0 + 168
        if badge_text:
            badge_box = (fl, badge_y, fl + 330, badge_y + 60)
            if _clear_of(ball_pt, badge_box, 56.0) and not any(overlap(badge_box, c) for c in contacts):
                mark = badge_text.find("#")
                lit = (mark, len(badge_text), self.pal["focus"]) if mark >= 0 else None
                sheet.note("badge", badge_text, [(fl, badge_y)], 38, 360, self.colors["text"], role="headline",
                           fill=self.pal["strip"], pad=11, minimum=24, critical=False, shadow=True, radius=8,
                           fill_alpha=0.64, accent_bar=self.pal["focus"], lit=lit)
        # Replay status is a quiet symbol, independent of who or what voiced the commentary.
        tag_box = (fr - 48, tag_y, fr, tag_y + 40)
        if (frame.segment.type != "live" and _clear_of(ball_pt, tag_box, 48.0)
                and not any(overlap(tag_box, c) for c in contacts)):
            sheet.replay_icon(tag_box, self.colors["text"], self.pal["strip"])

    def _focus_tag(self, sheet: Sheet, frame: Frame, at: Point, body_h: float, ball: Point | None,
                   contacts: list[Box]) -> None:
        """Bobbing chevron and name above the focus player; a shoulder leader while the ball is near."""
        fx, fy = at
        L = self.L
        name = self.name(self.settings.focus or "")
        bob = 3.0 * math.sin(frame.seconds * 5.0)
        tip = (fx, fy - body_h * 1.05 - bob)
        head = (tip[0] - 46, tip[1] - 76, tip[0] + 46, tip[1] + 4)
        clear = _fade_by_distance(ball, head, 14, 56)
        fy0, fy1 = L.footage[1], L.footage[3]
        inside = L.footage_left <= tip[0] <= L.footage_right and fy0 + 236 <= tip[1] <= fy1 - 40
        if inside and clear > 0.5 and not any(overlap(head, c) for c in contacts):
            sheet.chevron(tip, self.pal["focus"], size=12)
            if name:
                self._chip(sheet, "focus_tag", name.upper(), [(tip[0], tip[1] - 70)], self.pal["focus"], size=24,
                           align="center", critical=False)
            return
        if not name or not (L.footage_left + 150 <= fx <= L.footage_right - 150
                            and fy0 + 200 <= fy <= fy1 - 60):
            return
        # The ball is at the head: point at the shoulder from the side away from the ball.
        side = -1 if ball is None or ball[0] >= fx else 1
        shoulder = (fx + side * 14, fy - body_h * 0.62)
        end = (shoulder[0] + side * 70, shoulder[1] - 8)
        if any(overlap((min(shoulder[0], end[0]), end[1] - 4, max(shoulder[0], end[0]), shoulder[1] + 4), c)
               for c in contacts):
            return
        sheet.line([shoulder, end], (10, 14, 24), 7)
        sheet.line([shoulder, end], self.pal["focus"], 4)
        sheet.disc(shoulder, 6, self.pal["focus"])
        self._chip(sheet, "focus_tag", name.upper(), [(end[0], end[1] - 22)], self.pal["focus"], size=24,
                   align="right" if side < 0 else "left", critical=False)

    def _route_on_footage(self, sheet: Sheet, frame: Frame, crop: Crop) -> None:
        """The suggested route drawn on the real floor, only through a supplied homography."""
        route = frame.segment.spec["pane"].get("route")
        if not route or frame.segment.spec["pane"].get("view") == "drill":
            return
        k = _smoothstep((self._local(frame) - self.when(frame, "reveal")) / REVEAL_SECONDS)
        if k <= 0:
            return
        dense = [(a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u)
                 for a, b in zip(route, route[1:]) for u in np.linspace(0, 1, 12, endpoint=False)] + [tuple(route[-1])]
        native = self._floor_to_native(frame.source, dense)
        if not native:
            return
        pts = [crop.point(*p) for p in native]
        fx0, fy0, fx1, fy1 = self.L.footage
        if not all(fx0 - 40 <= x <= fx1 + 40 and fy0 <= y <= fy1 for x, y in pts):
            return
        drawn = _partial_polyline(pts, k)
        if len(drawn) >= 2:
            sheet.line(drawn, (10, 14, 24), 13)
            sheet.glow_line(drawn, self.pal["route"], 8, alpha=0.95)
            if k > 0.2:
                sheet.arrow(drawn[-1], drawn[-2], self.pal["route"], 28)

    def _record(self, frame: Frame, sheet: Sheet) -> None:
        for found in audit(sheet.items, sheet.contacts, self.masks, (self.L.width, self.L.height)):
            self._problem(frame, **found)
        for box in self._action(frame.source):
            # The viewer must be able to see a scored contact in the native pane.
            if not self._visible(self._to_design(self._crop(frame, self.L.footage), self.L.footage, box),
                                 self.L.footage):
                self._problem(frame, "contact outside crop", "footage", "", True)

    @staticmethod
    def _visible(box: Box, pane: Box) -> bool:
        x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        return pane[0] < x < pane[2] and pane[1] < y < pane[3]

    def _problem(self, frame: Frame, problem: str, item: str, other: str, critical: bool) -> None:
        entry = self.problems.setdefault((frame.segment.id, problem, item, other), {
            "segment": frame.segment.id, "problem": problem, "item": item, "other": other,
            "critical": critical, "first_frame": frame.index, "frames": 0})
        entry["frames"] += 1

    def _caption(self, sheet: Sheet, frame: Frame) -> None:
        """Bold two-line caption over the footage gradient; it moves up only to clear a contact."""
        i = bisect_right(self.caption_starts, frame.index) - 1
        if i < 0 or frame.index >= self.captions[i].end:
            return
        cue = self.captions[i]
        raw = " ".join(cue.text.split())
        upper_mode = self.style.get("caption_case", self.style.get("label_case")) == "upper"
        text = raw.upper() if upper_mode and len(raw.upper()) == len(raw) else raw
        lit, at = None, 0
        for start, end, word in cue.words:
            match_w = word.upper() if text is not raw and len(word.upper()) == len(word) else word
            at = text.find(match_w, at)  # By position, so a repeated word lights the right copy.
            if at < 0:
                break
            if start <= frame.index < end:
                lit = (at, at + len(match_w), self.pal["lit"])
            at += len(match_w)
        L = self.L
        left, right = ((L.analysis_left, L.analysis_right) if L.presentation == "analysis"
                       else (L.footage_left, L.footage_right))
        positions = [((left + right) / 2, y) for y in L.caption_positions]
        width = right - left
        # Broadcast subtitle scale: legible on a phone without competing with the picture.
        for size in CAPTION_SIZES:
            placed = sheet.note("caption", text, positions, size, width, self.pal["caption"],
                                role="caption", align="center", lines=2, minimum=CAPTION_SIZES[-1],
                                lit=lit, shadow=True, anchor="bottom", optional=size > CAPTION_SIZES[-1])
            if placed is not None:
                break

    def _view_label(self, frame: Frame, shot: Shot) -> str:
        spec = frame.segment.spec
        beat = spec.get("beat")
        titles = {"board": "tactical_view", "flight": "flight_view", "detail": "detail_view",
                  "drill": "drill_view", "checklist": "checklist_title"}
        return spec["pane"].get("title") or self.ui(f"beat_{beat}" if beat in CLOSING else titles[shot.view])

    def _chapter(self, frame: Frame) -> str | None:
        title = frame.segment.spec.get("chapter")
        return title.strip() if isinstance(title, str) and self._local(frame) < 2.0 else None

    def _lower_third(self, sheet: Sheet, frame: Frame, accent: Color) -> None:
        """Compact title and source clock without replacing any of the native picture."""
        left, top, right, bottom = self.L.strip
        spec = frame.segment.spec
        pane, beat = spec["pane"], spec.get("beat")
        label = f"beat_{beat}" if beat in CLOSING else ("live" if frame.segment.type == "live" else "replay")
        title = pane.get("title") or pane.get("subtitle") or self.ui(label)
        ink = self.pal["caption"]
        plate = dict(role="headline", fill=self.colors["dark"], fill_alpha=0.76, pad=9, radius=5,
                     shadow=True, anchor="bottom", optional=True)
        sheet.note("title", title, [(left, bottom), (left, top - 8)], 32, 700, ink,
                   minimum=22, accent_bar=accent, **plate)
        sheet.note("clock", f"{self.ui('clip')}  {frame.seconds:05.2f} s", [(right, bottom), (right, top - 8)],
                   26, 260, ink, minimum=20, align="right", **plate)
        bug = self.show.bug(sheet, frame, (left, 32)) if self.show else None
        lift = 40 if bug is None else bug[3] + 18
        if chapter := self._chapter(frame):
            slide = _smoothstep(self._local(frame) / 0.32)
            sheet.note("chapter", chapter, [(left, lift + 30 * (1 - slide)), (right - 720, lift)],
                       44, 680, ink, minimum=26, lines=2, role="headline", fill=self.colors["dark"],
                       pad=13, radius=6, fill_alpha=0.78, shadow=True, accent_bar=accent, optional=True)
        callout = pane.get("callout")
        if callout:
            self._chip(sheet, "callout", callout, [(left, top - 142), (right - 560, top - 142)],
                       accent, size=28, critical=False)

    def _analysis_card(self, sheet: Sheet, frame: Frame, shot: Shot, accent: Color) -> None:
        """An inset clock, headline, and explanation, all beside (never over) the board."""
        L = self.L
        left, right = L.column_left, L.column_right
        top = L.strip[1]
        sheet.rect(L.strip, self.pal["strip"])
        sheet.rect(L.header, self.pal["ink"])
        sheet.rect((L.header[0], L.header[1], L.header[0] + 5, L.header[3]), accent)
        clock = sheet.note("clock", f"{frame.seconds:05.2f} s", [(right, top + 10)], 29, 150,
                           _legible(accent, self.pal["strip"], self.colors["text"]),
                           role="display", minimum=20, align="right")
        sheet.note("state", self._state(frame), [(left, top + 15)], 22, clock[0] - left - 16,
                   self.colors["text"], role="headline", minimum=16)
        spec, phase = frame.segment.spec, self._phase(frame)
        beat, pane = spec.get("beat"), spec["pane"]
        kind = shot.reason or ("practice" if beat == "drill" else "recommendation" if beat in CLOSING else
                               "estimated" if shot.view in ("board", "flight") else "")
        y = L.header[1] + 24
        if kind:
            label = sheet.note("tag", self.ui(kind), [(left, y)], 22, right - left,
                               _legible(accent, self.pal["ink"], self.colors["text"]), role="headline", minimum=16)
            y = label[3] + 10
        title = phase["label"] if phase else self._view_label(frame, shot)
        chapter = self._chapter(frame)
        head = sheet.note("chapter" if chapter else "title", chapter or title, [(left, y)], 44, right - left,
                          self.colors["text"], role="headline", lines=2, minimum=27)
        y = head[3] + 14
        note = (phase.get("note") if phase else None) or spec.get("instruction") or pane.get("subtitle")
        if note and note != (chapter or title):
            body = sheet.note("explanation", note, [(left, y)], 31, right - left, self.colors["text"],
                              role="text", lines=3, minimum=21)
            y = body[3] + 18
        ball = self.evidence.point("flight", frame.source) if shot.view == "flight" else None
        if ball:
            at = float(self.court.get("divider_at", self.length / 2))
            meters = f"X {ball[1]:.1f} m    Y {abs(ball[0] - at):.1f} m    Z {ball[2]:.1f} m"
            sheet.note("telemetry", meters, [(left, y)], 27, right - left,
                       _legible(accent, self.pal["ink"], self.colors["text"]), role="display", minimum=20)

    def _strip(self, sheet: Sheet, frame: Frame, shot: Shot, accent: Color) -> None:
        """Segment divider: what this beat is, and where the clip clock stands."""
        L = self.L
        strip = L.strip
        k = (strip[3] - strip[1]) / 84.0
        sheet.rect(strip, self.pal["strip"])
        sheet.rect((strip[0], strip[1], strip[0] + 12, strip[3]), accent)
        label = self._view_label(frame, shot)
        clock = sheet.note("clock", f"{frame.seconds:05.2f} s", [(L.column_right, strip[1] + 14 * k)],
                           max(28, round(48 * k)), 220, accent, role="display",
                           align="right", minimum=24, critical=False)
        word = sheet.note("clock_label", self.ui("clip"), [(clock[0] - 14, strip[1] + 26 * k)],
                          max(18, round(26 * k)), 120, self.colors["muted"],
                          role="headline", align="right", minimum=16, critical=False)
        sheet.disc((word[0] - 18, strip[1] + 42 * k), 8 * k, accent)
        sheet.note("label", label, [(L.column_left - 4, strip[1] + 10 * k)],
                   max(28, round(50 * k)), max(200.0, word[0] - 46 - L.column_left), self.colors["text"],
                   role="headline", minimum=24)

    def _header(self, sheet: Sheet, frame: Frame, shot: Shot, accent: Color) -> None:
        """Title band between the pictures, or live X / Y / Z for an estimated flight."""
        L = self.L
        header = L.header
        sheet.rect(header, self.pal["ink"])
        sheet.line_alpha([(header[0], header[1] + 1), (header[2], header[1] + 1)], (255, 255, 255), 2, 0.16)
        if shot.view == "flight" and self._telemetry(sheet, frame):
            return
        spec = frame.segment.spec
        pane = spec["pane"]
        beat = spec.get("beat")
        phase = self._phase(frame)
        title = phase["label"] if phase else pane.get("subtitle") or pane.get("title") or self._state(frame)
        if phase and phase.get("note"):
            sub = phase["note"]
        elif beat in CLOSING and spec.get("instruction") and shot.view != "drill":
            sub = spec["instruction"]
        elif shot.view == "drill" and spec.get("instruction"):
            sub = spec["instruction"]
        else:
            sub = self._state(frame)
        if shot.reason:
            tag, filled, color = self.ui(shot.reason), True, self.pal["ball"]
        elif beat in CLOSING:
            tag, filled, color = self.ui("practice" if beat == "drill" else "recommendation"), True, accent
        elif shot.view in ("board", "flight"):
            tag, filled, color = self.ui("estimated"), False, self.colors["text"]
        else:
            tag, filled, color = "", False, accent
        left, right = L.column_left, L.column_right
        sheet.rect((left - 16, header[1] + 16, left - 10, header[3] - 16), accent)
        if tag:
            box = self._chip(sheet, "tag", tag, [(right, header[1] + 11)], color, size=22, align="right",
                             filled=filled)
            right = box[0] - 16
        sheet.note("title", title, [(left + 4, header[1] + 8)], 44, max(200.0, right - left - 4),
                   self.colors["text"], role="headline", minimum=26)
        sheet.note("state", sub, [(left + 4, header[1] + 62)], 27, L.column_right - left - 4,
                   self.colors["text"], role="text", minimum=18)

    def _telemetry(self, sheet: Sheet, frame: Frame) -> bool:
        ball = self.evidence.point("flight", frame.source)
        if not ball:
            return False
        net_x = float(self.court.get("divider_at", self.length / 2))
        values = (("X", ball[1], "axis_across", self.pal["focus"]),
                  ("Y", abs(ball[0] - net_x), "axis_net", self.pal["focus"]),
                  ("Z", ball[2], "axis_height", self.pal["ball"]))
        L = self.L
        left, right = L.column_left, L.column_right
        room = (right - left) / 3
        top = L.header[1]
        for i, (axis, value, key, color) in enumerate(values):
            x = left + i * room
            letter = sheet.note(f"telemetry:{axis}", axis, [(x, top + 18)], 46, 40, color, role="display",
                                minimum=30)
            number = sheet.note(f"telemetry:{axis}:value", f"{value:.1f} m", [(letter[2] + 8, top + 10)], 62, 150,
                                self.pal["ball"] if axis == "Z" else self.colors["text"], role="display",
                                minimum=36)
            sheet.note(f"telemetry:{axis}:name", self.ui(key), [(number[2] + 8, top + 34)], 22,
                       max(40.0, x + room - number[2] - 14), self.colors["muted"], role="headline", minimum=14,
                       critical=False)
        return True

    def _state(self, frame: Frame) -> str:
        spec = frame.segment.spec
        if spec.get("earlier"):
            return self.ui("earlier")
        # Rate from the time map: slow motion also repeats native frames, but it is not a hold.
        t, step = float(frame.local / frame.fps), min(1 / float(frame.fps), frame.segment.dur)
        t = min(t, frame.segment.dur - step)
        rate = (frame.segment.src_at(t + step) - frame.segment.src_at(t)) / step
        if abs(rate) < 1e-6:
            return self.ui("freeze" if any(e.frame == frame.source for e in self.at_contact(frame.source)) else "hold")
        return self.ui("slomo" if rate < 0.95 else "current")

    def _player_colors(self, ident: str, focus: str) -> tuple[Color, Color, Color]:
        """(fill, outline, glyph_ink) for a court disc."""
        if ident == focus:
            return self.pal["focus"], self.colors["text"], _readable(self.pal["focus"])
        if self.team(ident) == "away":
            return self.pal["away"], self.colors["text"], _readable(self.pal["away"])
        if self.jersey(ident):
            return self.pal["home"], self.colors["text"], self.colors["text"]
        return self.colors["secondary"], self.colors["text"], _readable(self.colors["secondary"])

    # ---- court surfaces
    def _court(self, sheet: Sheet, to, *, grid: bool = True, net: bool = True) -> None:
        """Dark broadcast court: surface, attack zones, faint metre grid, crisp lines and net.

        A held board redraws the same court over the same backdrop on every frame, so the
        finished pixels are reused whenever the projection and the pixels beneath both match."""
        at = float(self.court.get("divider_at", self.length / 2))
        probes = [to(p) for p in ((0, 0), (self.length, 0), (self.length, self.width), (0, self.width),
                                  (at, -0.5), (at, self.width + 0.5), (self.length / 2, self.width / 2))]
        xs, ys = [c[0] for c in probes], [c[1] for c in probes]
        h, w = sheet.a.shape[:2]
        box = (max(0, math.floor((min(xs) - 60) * sheet.s)), max(0, math.floor((min(ys) - 60) * sheet.s)),
               min(w, math.ceil((max(xs) + 60) * sheet.s)), min(h, math.ceil((max(ys) + 60) * sheet.s)))
        if box[2] <= box[0] or box[3] <= box[1]:
            return
        key = (sheet.a.shape, sheet.s, grid, net, tuple(round(v * 16) for c in probes for v in c))
        region = (slice(box[1], box[3]), slice(box[0], box[2]))
        cached = self._courts.get(key)
        if cached is not None and np.array_equal(sheet.a[region], cached[0]):
            sheet.a[region] = cached[1]
            return
        before = sheet.a[region].copy()
        self._draw_court(sheet, to, grid=grid, net=net)
        if len(self._courts) > 8:
            self._courts.clear()
        self._courts[key] = (before, sheet.a[region].copy())

    def _draw_court(self, sheet: Sheet, to, *, grid: bool, net: bool) -> None:
        corners = [to(p) for p in ((0, 0), (self.length, 0), (self.length, self.width), (0, self.width))]
        xs, ys = [c[0] for c in corners], [c[1] for c in corners]
        sheet.soft_shadow((min(xs), min(ys), max(xs), max(ys)), 6, 0.45, 14, (0, 8))
        sheet.poly(corners, self.pal["board"])
        divider = self.court.get("divider") not in (None, "none")
        at = float(self.court.get("divider_at", self.length / 2))
        across = sorted(a for a, b, c, d in self.proj.sport.get("lines") or () if a == c and 0 < a < self.length)
        if divider and across:
            below = max((a for a in across if a < at), default=None)
            above = min((a for a in across if a > at), default=None)
            if below is not None and above is not None:
                sheet.poly([to(p) for p in ((below, 0), (above, 0), (above, self.width), (below, self.width))],
                           self.pal["zone"])
        if grid:
            sheet.lines_alpha([[to((x, 0)), to((x, self.width))] for x in range(1, math.ceil(self.length))]
                              + [[to((0, y)), to((self.length, y))] for y in range(1, math.ceil(self.width))],
                              (255, 255, 255), 1.2, 0.085)
        sheet.lines_alpha([[to(p) for p in line] for line in self.lines
                           if not (divider and len(line) == 2 and line[0][0] == line[1][0] == at)],
                          self.pal["line"], 3, 0.88)
        if divider and net:
            a, b = to((at, -0.5)), to((at, self.width + 0.5))
            sheet.line_alpha([a, b], (0, 0, 0), 10, 0.35)
            sheet.line([a, b], self.pal["line"], 5)
            for p in (a, b):
                sheet.disc(p, 7, self.pal["line"])

    def _disc(self, sheet: Sheet, p: Point, ident: str, focus: str, radius: float) -> None:
        fill, outline, ink = self._player_colors(ident, focus)
        sheet.soft_shadow((p[0] - radius, p[1] - radius, p[0] + radius, p[1] + radius), radius, 0.45, 6, (0, 4))
        if ident == focus:
            sheet.disc(p, radius * 1.45, None, self.pal["focus"], 3)
        sheet.disc(p, radius, fill, outline, max(2.0, radius * 0.1))
        num = self.jersey(ident)
        if num:
            sheet.glyph(p, num, round(radius * 1.15), ink)

    def _ball_marker(self, sheet: Sheet, p: Point, glow: bool = True) -> None:
        """Round panelled ball for estimated court views; footage keeps only the observed trail."""
        if glow:
            sheet.disc_alpha(p, 21, self.pal["ball"], 0.12)
        x, y = p
        sheet.disc(p, 13, (246, 245, 225), self.colors["dark"], 2)
        sheet.line([(x - 10, y - 6), (x - 2, y - 3), (x + 3, y + 3), (x + 4, y + 11)],
                   self.pal["ball"], 4)
        sheet.line([(x - 2, y - 12), (x + 3, y - 3), (x + 11, y + 1)],
                   self.colors["dark"], 2)
        sheet.line([(x - 11, y + 5), (x - 2, y + 2), (x + 3, y - 3)],
                   self.colors["dark"], 2)

    # ---- board
    def _board(self, sheet: Sheet, frame: Frame, shot: Shot) -> None:
        scale, ox, oy = self._board_at(frame, shot)

        def to(p: Sequence[float]) -> Point:
            return p[0] * scale + ox, p[1] * scale + oy

        self._court(sheet, to)
        source, point = frame.source, self.evidence.point
        pane = frame.segment.spec["pane"]
        # One highlighted player for the whole video: colour must not change meaning between shots.
        focus = self.settings.focus or self.subject(frame)
        tz = pane.get("target_zone")
        if tz:
            sheet.disc_alpha(to(tz[:2]), tz[2] * scale, self.pal["ball"], 0.12, outline=self.pal["ball"], width=3)

        ball = point("flight", source)
        if ball:
            fspan = self.evidence.path("flight", source)
            begin_b = source - round(TRAIL_SECONDS * frame.source_fps)
            btrail = [to(o.point[:2]) for o in fspan if begin_b <= o.frame <= source]
            if btrail:
                sheet.dashes([*btrail, to(ball[:2])], self.pal["ball"], 5, dash=13, gap=7)

        orders = self._order(frame)
        if len(orders) >= 2 and not ball:
            sheet.dashes([to(spot) for _, spot in orders], self.colors["accent"], 4.5, dash=12, gap=8)

        spots = {i: point("players", source, i) for i in self.evidence.players}
        radius = min(max(0.36 * scale, 17.0), 26.0)
        if ball:
            sheet.disc_alpha(to(ball), 26, self.pal["ball"], 0.22)  # Under the discs, so it never tints them.
        for ident, spot in spots.items():
            if not spot:
                continue
            seconds = TRAIL_SECONDS if ident == focus else OTHER_TRAIL_SECONDS
            begin = source - round(seconds * frame.source_fps)
            trail = [to(o.point) for o in self.evidence.path("players", source, ident) if begin <= o.frame <= source]
            if ident == focus:
                sheet.glow_line([*trail, to(spot)], self.pal["focus"], 6, alpha=0.9)
            else:
                sheet.line_alpha([*trail, to(spot)], (255, 255, 255), 4, 0.45)
        for _, spot in orders:  # Where contacts happened: floor marks, under the players.
            sheet.disc(to(spot), radius + 8, None, self.colors["accent"], 4)
        for ident, spot in sorted(spots.items(), key=lambda kv: kv[0] == focus):
            if spot:
                self._disc(sheet, to(spot), ident, focus, radius)

        if ball:
            self._ball_marker(sheet, to(ball), glow=False)

        for order, spot in orders:
            x, y = to(spot)
            # Contacts stay where they happened while the players move on.
            sheet.note(f"contact:{order}", str(order),
                       [(x + radius, y - radius - 40), (x - radius - 36, y - radius - 40),
                        (x + radius, y + radius + 4), (x - radius - 36, y + radius + 4)],
                       28, 60, _readable(self.colors["accent"]), role="headline", fill=self.colors["accent"],
                       pad=5, critical=False, radius=5)

        k = _smoothstep((self._local(frame) - self.when(frame, "reveal")) / REVEAL_SECONDS)
        route = pane.get("route")
        if route and k > 0:
            self._route(sheet, [to(p) for p in route], progress=k)
        partner_route = pane.get("partner_route")
        if partner_route:
            u = _smoothstep((self._local(frame) - self.when(frame, "reveal") - 0.3) / REVEAL_SECONDS)
            pts = _partial_polyline([to(p) for p in partner_route], u)
            if u > 0 and len(pts) >= 2:
                sheet.dashes(pts, self.colors["dark"], 10, dash=12, gap=8)
                sheet.dashes(pts, self.colors["text"], 5, dash=12, gap=8)
                if u > 0.25:
                    sheet.arrow(pts[-1], pts[-2], self.colors["text"], 22)

        self._spacing(sheet, frame, spots, to)
        named = spots.get(focus) and self.name(focus)
        if named:
            x, y = to(spots[focus])
            off = radius * 1.45 + 10
            # Sides first, then diagonals and a farther lift for tightly packed (shorter) boards.
            sheet.note("name", named.upper(), [(x, y - off - 44), (x, y + off), (x - off - 70, y - 20),
                                               (x + off + 70, y - 20), (x - off - 60, y - off - 40),
                                               (x + off + 60, y - off - 40), (x - off - 60, y + off),
                                               (x + off + 60, y + off), (x, y - off - 100), (x, y + off + 56)],
                       32, 240, self.pal["focus"], role="headline", align="center", minimum=22, shadow=True)
        L = self.L
        al, ar, top, ab = L.analysis_left, L.analysis_right, L.analysis[1] + 22, L.analysis_bottom
        if not all(spots.values()) or not spots:
            sheet.note("missing", self.ui("not_visible"), [(ar, top), (al + 260, top), (ar, ab - 214)], 30,
                       420, self.colors["text"], role="headline", align="right", fill=self.colors["accent"], pad=8,
                       radius=5, shadow=True)
        net = to((float(self.court.get("divider_at", self.length / 2)), self.width))
        if self.court.get("divider") == "net" and al + 40 < net[0] < ar - 40:
            self._chip(sheet, "net", self.ui("net"), [(net[0], min(ab - 40, max(top + 18, net[1] + 16)))],
                       self.colors["text"], size=20, align="center", filled=False, critical=False)

    def _order(self, frame: Frame) -> list[tuple[int, Point]]:
        """Reviewed contacts already played in this possession, at the actor's floor position."""
        event = self.event(frame)
        if not event:
            return []
        out = []
        for e in self.evidence.events.values():
            if (e.possession == event.possession and e.review == "confirmed" and e.actor and e.frame <= frame.source
                    and self._shot(e.frame) == self._shot(frame.source)):
                spot = self.evidence.point("players", e.frame, e.actor)
                if spot:
                    out.append((e.order, spot[:2]))
        return sorted(out)

    def _route(self, sheet: Sheet, points: list[Point], *, progress: float = 1.0) -> None:
        color = self.pal["route"]
        drawn = _partial_polyline(points, progress)
        if len(drawn) < 2:
            return
        (a, b), reach = drawn[-2:], math.dist(*drawn[-2:])
        neck = max(0.0, 1 - 26 / reach) if reach else 0.0  # Stop the shaft inside the arrowhead.
        shaft = [*drawn[:-1], (a[0] + (b[0] - a[0]) * neck, a[1] + (b[1] - a[1]) * neck)]
        sheet.dashes(shaft, self.colors["dark"], 14, dash=16, gap=9)
        sheet.dashes(shaft, color, 8, dash=16, gap=9)
        if progress > 0.15:
            sheet.arrow(drawn[-1], drawn[-2], color, 32)
        if progress >= 0.999:
            x, y = points[-1]
            self._chip(sheet, "route", self.ui("suggested"),
                       [(x, y + 34), (x, y - 76), (x - 150, y - 20), (x + 150, y - 20)], color, size=22,
                       align="center", critical=False)

    def _spacing(self, sheet: Sheet, frame: Frame, spots: dict, to) -> None:
        pair = frame.segment.spec["pane"].get("spacing") or ()
        ends = [spots.get(i) for i in pair]
        if len(ends) != 2 or not all(ends):
            return  # Asked for, but both players are not located at this instant.
        a, b = map(to, ends)
        sheet.dashes([a, b], self.colors["dark"], 6, dash=9, gap=6)
        sheet.dashes([a, b], self.colors["text"], 3, dash=9, gap=6)
        ang = math.atan2(b[1] - a[1], b[0] - a[0]) + math.pi / 2
        tx, ty = 9 * math.cos(ang), 9 * math.sin(ang)
        for p in (a, b):
            sheet.line([(p[0] - tx, p[1] - ty), (p[0] + tx, p[1] + ty)], self.colors["text"], 3)
        x, y = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        self._chip(sheet, "spacing", f"≈ {math.dist(*ends):.1f} m", [(x, y - 62), (x, y + 24), (x, y - 120)],
                   self.colors["text"], size=26, align="center", opacity=0.38)

    # ---- flight
    def _flight(self, sheet: Sheet, frame: Frame, shot: Shot) -> None:
        L = self.L
        al, ar, atop = L.analysis_left, L.analysis_right, L.analysis[1]
        camera, source = self._camera_at(frame, shot), frame.source
        self._floor3d(sheet, camera)
        focus = self.settings.focus or self.subject(frame)
        people = [(i, p) for i in self.evidence.players if (p := self.evidence.point("players", source, i))]
        net_x = float(self.court.get("divider_at", self.length / 2))
        def behind(spot):
            return (spot[0] - net_x) * (camera.eye[0] - net_x) < 0
        ordered = sorted(people, key=lambda q: (not behind(q[1]), -camera.depth(q[1][0], q[1][1])))
        net_drawn = False
        for ident, spot in ordered:
            if not behind(spot) and not net_drawn:
                self._posts(sheet, camera)
                net_drawn = True
            fill, outline, ink = self._player_colors(ident, focus)
            base = camera.point(spot[0], spot[1], 0.0)
            torso = camera.point(spot[0], spot[1], 0.95)
            ring = [camera.point(spot[0] + 0.42 * math.cos(a), spot[1] + 0.42 * math.sin(a))
                    for a in np.linspace(0, 2 * math.pi, 28)]
            sheet.poly(ring, tuple(int(c * 0.6) for c in fill))
            sheet.line(ring, self.pal["focus"] if ident == focus else outline, 2, closed=True)
            sheet.line([base, torso], fill if ident == focus else self.colors["muted"], 3)
            r = 17 if ident == focus else 13
            sheet.disc(torso, r, fill, outline, 2.5)
            num = self.jersey(ident)
            if num:
                sheet.glyph(torso, num, r + 3, ink, immediate=True)
            if ident == focus and self.name(focus):
                sheet.note("name", self.name(focus).upper(), [(torso[0] - r - 12, torso[1] - 20),
                                                              (torso[0] + r + 130, torso[1] - 20)],
                           30, 220, self.pal["focus"], role="headline", align="right", minimum=20,
                           shadow=True, critical=False, optional=True)

        if not net_drawn:
            self._posts(sheet, camera)

        span = airborne(self.evidence.path("flight", source), source)
        ball = self.evidence.point("flight", source)
        self._chip(sheet, "tag", self.ui("single_camera"), [(al, atop + 16)], self.colors["text"], size=21,
                   filled=False)
        if not ball:
            sheet.note("missing", self.ui("no_depth"), [(al, atop + 70)], 30, 420, self.colors["text"],
                       role="headline", fill=self.colors["accent"], pad=8, radius=5, shadow=True)
            return
        since = source - round(FLIGHT_TRAIL_SECONDS * frame.source_fps)
        flown = [o.point for o in span if since <= o.frame <= source]
        ground = smooth_trail([camera.point(x, y) for x, y, _ in (*flown, ball)])
        sheet.dashes(ground, self.pal["ball"], 3, dash=9, gap=9)
        sheet.glow_line(smooth_trail([camera.point(*p) for p in (*flown, ball)]), self.pal["ball"], 7, alpha=0.95)
        now = camera.point(*ball)
        sheet.dashes([now, ground[-1]], self.pal["ball"], 2.5, dash=7, gap=8)
        sheet.disc(ground[-1], 9, None, self.pal["ball"], 2.5)
        top = apex(span)
        if top and since <= top.frame <= source:
            x, y = camera.point(*top.point)
            sheet.disc((x, y), 22, None, self.pal["focus"], 4)
            sheet.line([(x + 22, y - 4), (x + 60, y - 22), (x + 104, y - 22)], self.pal["focus"], 3.5)
            self._chip(sheet, "apex", f"{self.ui('peak').upper()}  ≈ {top.point[2]:.1f} m",
                       [(x + 106, y - 44), (x - 106, y - 44), (x, y - 96), (x, y + 30)], self.pal["focus"],
                       size=26, opacity=0.38)
        net_h = self._net()
        net_x = float(self.court.get("divider_at", self.length / 2))
        cross = crossing(span, net_x) if net_h else None
        if cross and since <= cross.frame <= source:
            gap = cross.point[2] - net_h
            p = camera.point(*cross.point)
            q = camera.point(cross.point[0], cross.point[1], net_h)
            sheet.line([p, q], self.pal["focus"], 4)
            for e in (p, q):
                sheet.line([(e[0] - 12, e[1]), (e[0] + 12, e[1])], self.pal["focus"], 4)
            text = (self.ui("net_clear") if gap >= 0 else self.ui("net_short")).format(d=f"{abs(gap):.1f}")
            mid = (p[1] + q[1]) / 2 - 18
            self._chip(sheet, "clearance", text, [(q[0] + 24, mid), (q[0] - 24, mid), (q[0] + 24, max(p[1], q[1]) + 16),
                                                  (q[0] + 24, min(p[1], q[1]) - 56), (ar, atop + 70)],
                       self.pal["focus"], size=24, filled=False, critical=False, opacity=0.38)
        sheet.disc_alpha(now, 30, self.pal["ball"], 0.3)
        self._ball_marker(sheet, now)

    def _floor3d(self, sheet: Sheet, camera: Camera) -> None:
        """Perspective court on a faint floor grid that extends past the lines."""
        for q in np.arange(-6.0, self.length + 6.01, 1.5):
            sheet.line_alpha([camera.point(q, -4), camera.point(q, self.width + 4)], (110, 170, 220), 1, 0.12)
        for q in np.arange(-4.0, self.width + 4.01, 1.5):
            sheet.line_alpha([camera.point(-6, q), camera.point(self.length + 6, q)], (110, 170, 220), 1, 0.12)
        self._court(sheet, lambda p: camera.point(*p), grid=False, net=False)

    def _posts(self, sheet: Sheet, camera: Camera) -> None:
        color = self.pal["line"]
        net = self._net()
        if net:
            at = float(self.court.get("divider_at", self.length / 2))
            low = net * 0.42
            sheet.poly_alpha([camera.point(at, 0, low), camera.point(at, self.width, low),
                              camera.point(at, self.width, net), camera.point(at, 0, net)],
                             color, 0.20)
            for i in range(31):
                y = self.width * i / 30
                sheet.line_alpha([camera.point(at, y, low), camera.point(at, y, net)], color, 1, 0.3)
            for z in np.arange(low, net, 0.2):
                sheet.line_alpha([camera.point(at, 0, z), camera.point(at, self.width, z)], color, 1, 0.3)
            sheet.line([camera.point(at, 0, net), camera.point(at, self.width, net)], color, 5)
            for y in (-0.5, self.width + 0.5):
                sheet.line([camera.point(at, y), camera.point(at, y, net + 0.1)], (170, 190, 210), 6)
        # Height reference at the near-left corner: the smallest round step giving at most four marks.
        ceiling = max(net, 0.08 * self.length)
        step = next(s for s in (0.1, 0.25, 0.5, 1, 2, 5, 10, 20) if ceiling / s <= 4)
        marks = [step * i for i in range(1, int(ceiling / step + 1e-9) + 1)]
        sheet.line([camera.point(0, 0), camera.point(0, 0, marks[-1])], color, 3)
        for z in marks:
            x, y = camera.point(0, 0, z)
            sheet.line([(x - 10, y), (x, y)], color, 3)
        sheet.note("scale", f"{marks[-1]:g} m", [(x, y - 40)], 24, 110, color, role="headline", align="center",
                   critical=False, optional=True)

    # ---- close-up
    def _detail(self, sheet: Sheet, frame: Frame, shot: Shot) -> None:
        L = self.L
        analysis = L.analysis
        al, ar, top, ab = L.analysis_left, L.analysis_right, analysis[1] + 22, L.analysis_bottom
        crop = self._crop(frame, analysis)
        sheet.contacts += [c for box in self._action(frame.source)
                           if (c := self._clip_pane(self._to_design(crop, analysis, box), analysis))]
        subject = self.subject(frame)
        spot = self.evidence.point("subjects", frame.source, subject)
        if not self.confirmed(frame):
            sheet.note("missing", self.ui("unconfirmed"), [(al, top), (al, ab - 84)], 32, 600, self.colors["text"],
                       role="headline", fill=self.colors["accent"], pad=8, radius=5, shadow=True)
            return
        if not spot:
            sheet.note("missing", self.ui("not_visible"), [(al, top), (al, ab - 84)], 32, 600, self.colors["text"],
                       role="headline", fill=self.colors["accent"], pad=8, radius=5, shadow=True)
            return
        x, y = crop.point(*spot)
        x += analysis[0]
        y += analysis[1]
        reach = crop.size[1] / crop.height * self.native[1] * 0.12
        body = [(x - reach * 0.6, y - reach, x + reach * 0.6, y + reach), *sheet.contacts]
        ring_y = y + reach * 0.92
        ring_rx = max(14.0, min(35.0, reach * 0.25))
        ring_ry = ring_rx * 0.36
        ring_box = (x - ring_rx, ring_y - ring_ry, x + ring_rx, ring_y + ring_ry)
        if analysis[1] + 20 < ring_y < analysis[3] - 20 and not any(overlap(ring_box, c) for c in sheet.contacts):
            sheet.ring_ellipse((x, ring_y), ring_rx, ring_ry, self.pal["focus"], width=2.5, fill_alpha=0.0)

        label = (self.name(subject) or self.ui("beat_player")).upper()
        box = self._chip(sheet, "name", label, [shot.label], self.pal["focus"], size=38)
        start = (min(max(x, box[0]), box[2]), box[3] if y > box[3] else box[1])
        if al <= x <= ar and analysis[1] < y < ab:
            end = self._stop(start, (x, y), body)
            if math.dist(start, end) > 12:
                sheet.leader(start, end, self.pal["focus"], "name")
                sheet.disc(end, 9, None, self.pal["focus"], 4)
                sheet.disc(end, 3, self.pal["focus"])
        callout = frame.segment.spec["pane"].get("callout")
        if callout:
            candidates = [(box[0], box[3] + 12), (box[2] + 14, box[1]), (box[0], box[1] - 62),
                          (al, top), (ar - 320, top), (al, ab - 204), (ar - 320, ab - 204)]
            self._chip(sheet, "callout", callout, candidates, self.pal["ball"], size=30)

    @staticmethod
    def _stop(start: Point, goal: Point, boxes: list[Box]) -> Point:
        """Walk towards the player and stop before the body, hands or ball."""
        steps = max(1, round(math.dist(start, goal) / 4))
        last = start
        for i in range(1, steps + 1):
            p = tuple(a + (b - a) * i / steps for a, b in zip(start, goal))
            if any(b[0] - 8 < p[0] < b[2] + 8 and b[1] - 8 < p[1] < b[3] + 8 for b in boxes):
                break
            last = p
        return last

    # ---- advice
    def _drill(self, sheet: Sheet, frame: Frame, shot: Shot) -> None:
        """Illustrative half-court drill whose steps appear on the words that name them."""
        scale, ox, oy = shot.board

        def to(p: Sequence[float]) -> Point:
            return p[0] * scale + ox, p[1] * scale + oy

        self._court(sheet, to)
        L = self.L
        al, ar, top, ab = L.analysis_left, L.analysis_right, L.analysis[1] + 22, L.analysis_bottom
        spec = frame.segment.spec
        pane = spec["pane"]
        now = self._local(frame)
        route = [to(p) for p in pane["route"]]
        partner = pane.get("partner")
        pair = _smoothstep((now - self.when(frame, "pair")) / 0.45) if partner else 0.0

        coach = pane.get("coach")
        if coach:
            cp = to(coach)
            for idx, toss in enumerate(pane.get("tosses") or ()):
                k = _smoothstep((now - self.when(frame, f"toss{idx}")) / 0.5)
                if k <= 0:
                    continue
                tp = to(toss["to"])
                mid = ((cp[0] + tp[0]) / 2, (cp[1] + tp[1]) / 2 - 0.18 * math.dist(cp, tp))
                arc = [((1 - u) ** 2 * cp[0] + 2 * (1 - u) * u * mid[0] + u ** 2 * tp[0],
                        (1 - u) ** 2 * cp[1] + 2 * (1 - u) * u * mid[1] + u ** 2 * tp[1])
                       for u in np.linspace(0.0, k, 24)]
                dim = 1 - 0.55 * pair
                sheet.dashes(arc, self.pal["ball"], 4.5, dash=13, gap=8)
                if k > 0.95:
                    sheet.disc_alpha(tp, 0.9 * scale, self.pal["ball"], 0.14 * dim, outline=self.pal["ball"], width=3)
                    if toss.get("label"):
                        self._chip(sheet, f"toss:{idx}", toss["label"],
                                   [(tp[0], tp[1] - 0.9 * scale - 46), (tp[0], tp[1] + 0.9 * scale + 8)],
                                   self.pal["ball"] if dim > 0.7 else self.colors["text"], size=22, align="center",
                                   filled=dim > 0.7, critical=False)
            sheet.soft_shadow((cp[0] - 28, cp[1] - 28, cp[0] + 28, cp[1] + 28), 28, 0.45, 6, (0, 4))
            sheet.disc(cp, 28, self.pal["ball"], self.colors["text"], 3)
            sheet.glyph(cp, "C", 30, _readable(self.pal["ball"]))
            self._chip(sheet, "coach", self.ui("coach"), [(cp[0], cp[1] + 40), (cp[0], cp[1] - 84)],
                       self.colors["text"], size=21, align="center", filled=False, critical=False)

        # The runner moves between the first and the last spoken step.
        steps = pane.get("steps") or []
        times = [self.when(frame, f"step{i}") for i in range(len(steps))]
        begin = times[0] if times else self.when(frame, "reveal")
        end = (times[-1] + 0.5) if times else begin + 2.4
        run = _smoother((now - begin) / max(end - begin, 0.3))
        here = _along(route, run)
        sheet.dashes(route, self.pal["focus"], 3, dash=8, gap=10)
        if run > 0:
            travelled = _partial_polyline(route, run)
            sheet.line(travelled, self.colors["dark"], 10)
            sheet.line(travelled, self.pal["focus"], 6)
        focus = self.settings.focus or ""
        self._disc(sheet, here, focus or "_runner", focus or "_runner", 24)

        done = [label for t, label in zip(times, steps) if now >= t - 0.04]
        if done and pair < 0.5:
            step = done[-1]["text"] if isinstance(done[-1], dict) else done[-1]
            self._chip(sheet, "step", step, [(here[0], here[1] + 40), (here[0], here[1] - 96),
                                             (max(al + 120, here[0]), top)],
                       self.pal["focus"], size=32, align="center", critical=False)

        if partner and pair > 0:
            go = _smoothstep((now - self.when(frame, "pair")) / 0.9)
            pa, pb = to(partner["start"]), to(partner["to"])
            px, py = pa[0] + (pb[0] - pa[0]) * go, pa[1] + (pb[1] - pa[1]) * go
            sheet.dashes([pa, (px, py)], self.colors["text"], 5, dash=11, gap=8)
            sheet.disc((px, py), 24, self.pal["home"], self.colors["text"], 3)
            sheet.glyph((px, py), "P", 26, self.colors["text"])
            label = partner.get("label") or self.ui("partner")
            self._chip(sheet, "partner", label, [(px, py + 34), (px, py - 80), (ar - 140, top)],
                       self.colors["text"], size=22, align="center", filled=False, critical=False)
            if partner.get("call") and now >= self.when(frame, "call"):
                said = str(partner["call"]).strip("“”\"' ")
                self._chip(sheet, "call", f"“{said}”",
                           [(here[0], here[1] + 40), (here[0], here[1] - 100), (al + 120, top)],
                           self.pal["focus"], size=34, align="center", critical=False)

        if spec.get("reps"):
            self._chip(sheet, "target", self.target(spec), [(ar, top), (ar, ab - 84)], self.pal["ball"],
                       size=26, align="right")
        net = to((float(self.court.get("divider_at", self.length / 2)), self.width))
        if self.court.get("divider") == "net" and al + 40 < net[0] < ar - 40:
            self._chip(sheet, "net", self.ui("net"), [(net[0], min(ab - 40, max(top + 18, net[1] + 16)))],
                       self.colors["text"], size=20, align="center", filled=False, critical=False)

    def target(self, spec: dict) -> str:
        return self.ui("drill_target").format(target=spec["target"], reps=spec["reps"])

    def _checklist(self, sheet: Sheet, frame: Frame, shot: Shot) -> None:
        """All closing takeaways as equal cards, the spoken one lit, over a live minimap."""
        segs = {s.get("beat"): s for s in self.proj.spec["segments"] if s.get("beat") in CLOSING}
        rows = [(beat, segs[beat]) for beat in CLOSING if beat in segs]
        cur_beat = frame.segment.spec.get("beat")
        accents = {"team": self.colors["text"], "player": self.pal["focus"], "drill": self.pal["ball"],
                   "cue": self.pal["route"]}
        L = self.L
        al, ar = L.analysis_left, L.analysis_right
        top, bottom = L.checklist_top, L.checklist_bottom
        height = (bottom - top) / max(1, len(rows))
        for i, (beat, spec) in enumerate(rows):
            y = top + i * height
            now = beat == cur_beat
            accent = accents.get(beat, self.pal["ball"])
            card = (al - 16, y, ar + 16, y + height - 12)
            sheet.soft_shadow(card, 10, 0.4, 10, (0, 5))
            sheet.rect_alpha(card, self.pal["strip"], 0.96, radius=10)
            if now:
                sheet.rect_alpha(card, accent, 0.14, radius=10)
                sheet.outline(card, accent, 2, 10, 0.75)
            sheet.rect_alpha((card[0], card[1], card[0] + 8, card[3]), accent, 1.0 if now else 0.55, radius=4)
            label = self.ui(f"beat_{beat}")
            if beat == "drill" and spec.get("reps"):
                label += f"  ·  {self.target(spec)}"
            ink = self.colors["text"] if now or cur_beat not in CLOSING else self.colors["muted"]
            # Text follows the card: a shorter canvas (4:5, 1:1) gets smaller type, not overflow.
            fit = min(1.0, height / DEFAULT_CARD)
            head = sheet.note(f"row:{beat}", label.upper(), [(al + 14, y + 10 * fit)], round(25 * max(fit, 0.72)),
                              ar - al - 20, _legible(accent, self.pal["strip"], self.colors["text"]),
                              role="headline", minimum=16)
            body_size = max(18, min(40, math.floor((card[3] - head[3] - 6) / (2 * 1.18))))
            body = sheet.note(f"advice:{beat}", spec["instruction"], [(al + 14, head[3] + 2)], body_size,
                              ar - al - 20, ink, role="headline", lines=2, minimum=min(24, body_size))
            sub = (spec.get("pane") or {}).get("subtitle")
            if sub and body[3] + 34 <= card[3] - 4:
                sheet.note(f"detail:{beat}", sub, [(al + 14, body[3] + 2)], 25, ar - al - 20,
                           self.colors["muted"], role="text", minimum=18)
        if frame.segment.spec["pane"].get("minimap", True) and self.evidence.players:
            self._minimap(sheet, frame)

    def _minimap(self, sheet: Sheet, frame: Frame) -> None:
        """Whole court on the clip clock in the masked bottom band. Nothing here has to be read."""
        box = self.L.minimap_box
        scale, ox, oy = fit_board([(-0.4, -0.4), (self.length + 0.4, self.width + 0.4)], [], box, box, 200)

        def to(p: Sequence[float]) -> Point:
            return p[0] * scale + ox, p[1] * scale + oy

        self._court(sheet, to, grid=False)
        source = frame.source
        focus = self.settings.focus or self.subject(frame)
        people = [(i, p) for i in self.evidence.players if (p := self.evidence.point("players", source, i))]
        for ident, spot in sorted(people, key=lambda q: q[0] == focus):
            self._disc(sheet, to(spot), ident, focus, 15 if ident == focus else 12)
        ball = self.evidence.point("flight", source)
        if ball:
            bp = to(ball[:2])
            sheet.disc_alpha(bp, 14, self.pal["ball"], 0.35)
            sheet.disc(bp, 7, self.pal["ball"], self.colors["dark"], 2)

    # -------------------------------------------------------------- review
    def samples(self) -> list[int]:
        """Output frames worth inspecting: segment edges, caption starts and each scored contact."""
        wanted = set(self.caption_starts)
        for _, run in groupby(self.plan, key=lambda f: f.segment.index):
            frames = [f.index for f in run]
            wanted.update((frames[0], frames[len(frames) // 2], frames[-1]))
        contacts = {e.frame + d for e in self.evidence.events.values() for d in (-CONTACT_FRAMES, 0, CONTACT_FRAMES)}
        wanted.update(f.index for f in self.plan if f.source in contacts
                      and (not f.local or self.plan[f.index - 1].source != f.source))
        return sorted(i for i in wanted if i < len(self.plan))

    def preflight(self, size: tuple[int, int]) -> list[dict]:
        """Measure the layout ten times a second and at every sample, without decoding video."""
        self.problems.clear()
        blank = np.zeros((self.native[1], self.native[0], 3), np.uint8)
        for i in sorted({*self.samples(), *range(0, len(self.plan), max(1, round(self.settings.fps / 10)))}):
            self.draw(self.plan[i], blank, size)
        return self.report()["problems"]

    def report(self) -> dict:
        problems = sorted(self.problems.values(), key=lambda p: (not p["critical"], p["first_frame"]))
        return {"masks": {m.name: m.version for m in self.masks}, "problems": problems,
                "unresolved": sum(p["critical"] for p in problems), "fallbacks": self.fallbacks,
                "views": dict(Counter(self.shots[f.index].view for f in self.plan if not f.local))}


__all__ = ["Camera", "Composer", "Item", "Shot", "aim", "apex", "court_lines", "crossing", "fit_board"]
