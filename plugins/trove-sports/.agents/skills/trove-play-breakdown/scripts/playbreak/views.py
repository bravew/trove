"""Stacked coaching views: native footage above a board, estimated flight, detail or advice.

Both panes read one `Frame`, so they cannot show different instants. Observed positions are
solid discs, estimates are hollow diamonds and suggestions are dashed arrows, each with text.
Nothing here infers a player, a height or a position that the evidence does not supply.
"""
from __future__ import annotations

import math
from bisect import bisect_right
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import groupby

import cv2
import numpy as np
from PIL import Image

from .captions import Cue
from .config import CLOSING, ConfigError, Project, resolve_font
from .layout import PW, Box, Color, Item, Point, Sheet, _unicode, audit, load_masks, overlap
from .panes import Crop
from .portrait import Evidence, Event, Frame, Observation
from .render import _legible, _readable

FOOTAGE = (0, 0, PW, 800)
CAPTION = (0, 800, PW, 884)
HEADER = (0, 884, PW, 990)
ANALYSIS = (0, 990, PW, 1920)
LEFT, RIGHT, BOTTOM = 70, 934, 1524  # Critical content limits inside both platform masks.
TRAIL_SECONDS = 1.6
FOOTAGE_TRAIL_SECONDS = 0.75
FLOOR = 0.15  # Metres: a ball centre this low has landed.
CONTACT_FRAMES = 3  # Native frames either side of a contact in which hands and ball stay clear.

Metres = tuple[float, float, float]


def _smoothstep(x: float) -> float:
    u = min(max(x, 0.0), 1.0)
    return u * u * (3.0 - 2.0 * u)


def _clear_of(pt: Point | None, box: Box, margin: float = 48.0) -> bool:
    if pt is None:
        return True
    dx = max(box[0] - pt[0], 0.0, pt[0] - box[2])
    dy = max(box[1] - pt[1], 0.0, pt[1] - box[3])
    return math.hypot(dx, dy) >= margin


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
    """A fixed pinhole view of the court, scaled to fit `points` into `box`."""

    EYES = {"angled": (-0.12, -1.25, 0.62), "side": (0.5, -1.7, 0.22)}  # In court lengths.

    def __init__(self, length: float, width: float, angle: str, points: Sequence[Metres], box: Box):
        x, y, z = self.EYES[angle]
        self.eye = np.array((x * length, y * length, z * length))
        ahead = np.array((length / 2, width / 2, 0)) - self.eye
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


@dataclass(frozen=True)
class Shot:
    """Placement decided once for a run of frames, so graphics do not jitter."""
    view: str
    reason: str  # UI key explaining a fallback, or ''.
    angle: str
    camera: Camera | None
    board: tuple[float, float, float]  # Scale and offsets from metres to design units.
    label: Point | None  # Anchor for the subject's name in a close-up.


class Composer:
    def __init__(self, proj: Project, evidence: Evidence, plan: tuple[Frame, ...], native: tuple[int, int],
                 captions: Sequence[Cue] = ()):
        self.proj, self.settings, self.evidence, self.plan = proj, proj.portrait, evidence, plan
        self.native = native  # Width, height.
        self.captions, self.caption_starts = captions, [c.start for c in captions]
        self.colors = proj.theme["colors"]
        self.style = proj.theme.get("style") or {}
        self.fonts = {k: resolve_font(v) for k, v in proj.theme.get("fonts", {}).items()}
        path = proj.portrait.masks
        self.masks = load_masks(proj.portrait.platforms, proj.path(path) if path else None)
        self.court = proj.sport["court"]
        self.length, self.width = float(self.court["length"]), float(self.court["width"])
        self.lines = court_lines(proj.sport)
        self.fallbacks: list[dict] = []
        self.problems: dict[tuple, dict] = {}
        self.sheet: Sheet | None = None
        self.shots: list[Shot] = [None] * len(plan)
        self.crops: list[tuple[Point, Point, float, float]] = [None] * len(plan)
        for _, run in groupby(plan, key=lambda f: (f.segment.index, self._shot(f.source))):
            self._prepare(list(run))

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
        for entry in phases:
            if frame.source >= entry["at"]:
                chosen = entry
        return chosen

    def _beat_accent(self, frame: Frame, shot: Shot) -> Color:
        beat = frame.segment.spec.get("beat")
        if beat == "drill":
            return self.colors["highlight"]
        if beat in CLOSING:
            return self.colors["positive"]
        if beat == "outcome" or shot.view in ("detail", "flight"):
            return self.colors["highlight"]
        return self.colors["secondary"]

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
        view, reason = self._resolve(run)
        first, spec = run[0], run[0].segment.spec
        pane = spec["pane"]
        blank = np.empty((self.native[1], self.native[0], 0))
        middle = (self.native[0] / 2, self.native[1] / 2)
        window = round(0.6 * first.fps)
        subject = self.subject(first)
        point = self.evidence.point

        fzoom = float(spec.get("footage_zoom", 1.0))
        top = Crop.cover(blank, (PW, FOOTAGE[3]), zoom=fzoom)
        targets = [[p for p in (point("ball", f.source),
                                point("subjects", f.source, subject)) if p] for f in run]
        wide = ([tuple(spec["crop"])] * len(run) if spec.get("crop")
                else aim(targets, (top.width * 0.84, top.height * 0.84), middle, window))

        zoom = float(pane.get("zoom", 2.2))
        zoom_end = float(pane.get("zoom_end", zoom))
        low = Crop.cover(blank, (PW, ANALYSIS[3] - ANALYSIS[1]), zoom=max(zoom, zoom_end))
        close = aim([[p for p in (point("subjects", f.source, subject),) if p] or
                     [p for p in (point("ball", f.source),) if p] for f in run],
                    (low.width * 0.3, low.height * 0.3), middle, window)
        # Put the subject at the middle of the visible part of the pane, clear of platform controls.
        shift = (0.5 - (LEFT + RIGHT) / 2 / PW,
                 0.5 - ((ANALYSIS[1] + BOTTOM) / 2 - ANALYSIS[1]) / (ANALYSIS[3] - ANALYSIS[1]))
        close = [(x + shift[0] * low.width, y + shift[1] * low.height) for x, y in close]
        count = max(1, len(run) - 1)
        for idx, (f, a, b) in enumerate(zip(run, wide, close)):
            z = zoom + (zoom_end - zoom) * _smoothstep(idx / count) if zoom_end != zoom else zoom
            self.crops[f.index] = (a, b, fzoom, z)

        ids = self.evidence.players
        floor = [p[:2] for f in run for p in (*(point("players", f.source, i) for i in ids),
                                             point("flight", f.source)) if p]
        extra_pts: list[Point] = [*(tuple(p) for p in pane.get("route") or ()),
                                  *(tuple(p) for p in pane.get("partner_route") or ())]
        if pane.get("coach"):
            extra_pts.append(tuple(pane["coach"]))
        for toss in pane.get("tosses") or ():
            extra_pts.append(tuple(toss["to"]))
        if pane.get("partner"):
            extra_pts.extend([tuple(pane["partner"]["start"]), tuple(pane["partner"]["to"])])
        floor = [(0, 0), (self.length, self.width), *extra_pts, *(() if view == "drill" else floor)]
        box = (LEFT, 1008, RIGHT, 1372 if view == "drill" else (1348 if spec.get("instruction") else 1444))
        angle = pane.get("angle", "angled")
        shot = Shot(view, reason, angle, self._camera(run, angle) if view == "flight" else None,
                    self._board_fit(floor, box), None)
        if view == "detail":
            shot = Shot(view, reason, angle, None, shot.board, self._name_anchor(run))
        for f in run:
            self.shots[f.index] = shot

    def _board_fit(self, floor: list[Point], box: Box) -> tuple[float, float, float]:
        margin = 0.03 * self.length
        xs, ys = zip(*floor)
        x0, y0, x1, y1 = min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin
        scale = min((box[2] - box[0]) / (x1 - x0), (box[3] - box[1]) / (y1 - y0))
        return (scale, (box[0] + box[2]) / 2 - (x0 + x1) / 2 * scale, (box[1] + box[3]) / 2 - (y0 + y1) / 2 * scale)

    def _camera(self, run: list[Frame], angle: str) -> Camera:
        spans = {id(s): s for f in run if (s := self.evidence.path("flight", f.source))}
        flights = [o.point for span in spans.values() for o in span]
        height = max([self._net() * 1.15, 0.08 * self.length, *(p[2] * 1.12 for p in flights)])
        corners = [(x, y, z) for x in (0, self.length) for y in (0, self.width) for z in (0, height)]
        bottom = 1344 if run[0].segment.spec.get("instruction") else 1408
        return Camera(self.length, self.width, angle, [*corners, *flights, *((x, y, 0) for x, y, _ in flights)],
                      (LEFT + 70, 1018, RIGHT, bottom))

    def _net(self) -> float:
        return float(self.court.get("divider_height") or 0) if self.court.get("divider") == "net" else 0.0

    def _name_anchor(self, run: list[Frame]) -> Point:
        """The corner that stays clear of the action for the longest part of the shot."""
        busy = []
        for f in run:
            crop = self._crop(f, ANALYSIS)
            points = [p for p in (self.evidence.point("ball", f.source),
                                  self.evidence.point("subjects", f.source, self.subject(f))) if p]
            busy += [self._to_design(crop, ANALYSIS, (x - 30, y - 30, x + 30, y + 30)) for x, y in points]
        low = 1330 if run[0].segment.spec.get("instruction") else 1410
        corners = [(LEFT, 1012), (RIGHT - 300, 1012), (LEFT, low), (RIGHT - 300, low)]
        return min(corners, key=lambda c: sum(overlap((c[0], c[1], c[0] + 300, c[1] + 70), b) for b in busy))

    def _crop(self, frame: Frame, pane: Box) -> Crop:
        wide, close, fzoom, zoom = self.crops[frame.index]
        blank = np.empty((self.native[1], self.native[0], 0))
        return (Crop.cover(blank, (PW, int(pane[3] - pane[1])), wide, fzoom) if pane is FOOTAGE
                else Crop.cover(blank, (PW, int(pane[3] - pane[1])), close, zoom))

    @staticmethod
    def _to_design(crop: Crop, pane: Box, box: Box) -> Box:
        (x0, y0), (x1, y1) = crop.point(*box[:2]), crop.point(*box[2:])
        return x0, y0 + pane[1], x1, y1 + pane[1]

    @staticmethod
    def _clip_pane(box: Box, pane: Box) -> Box | None:
        x0, y0 = max(box[0], pane[0]), max(box[1], pane[1])
        x1, y1 = min(box[2], pane[2]), min(box[3], pane[3])
        return (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else None

    # -------------------------------------------------------------- drawing
    def draw(self, frame: Frame, native: np.ndarray, size: tuple[int, int]) -> Image.Image:
        w, h = size
        s = w / PW
        shot = self.shots[frame.index]
        accent = self._beat_accent(frame, shot)
        pixels = np.empty((h, w, 3), np.uint8)
        sheet = self.sheet = Sheet(pixels, self.fonts)
        self._paste(pixels, native, self._crop(frame, FOOTAGE), FOOTAGE, s)
        self._footage_overlays(sheet, frame, shot, accent)
        sheet.rect(CAPTION, (10, 15, 28))
        sheet.rect((0, CAPTION[1], PW, CAPTION[1] + 2), accent)
        sheet.rect(HEADER, self.colors["primary"])
        sheet.rect((0, HEADER[1], PW, HEADER[1] + 4), accent)
        sheet.rect((0, HEADER[1], 12, HEADER[3]), accent)
        if shot.view == "detail":
            self._paste(pixels, native, self._crop(frame, ANALYSIS), ANALYSIS, s)
        else:
            sheet.rect(ANALYSIS, self.colors["diagram_bg"])
            for y in range(ANALYSIS[1], ANALYSIS[3], 96):
                sheet.rect((0, y, PW, y + 48), self.colors["diagram_stripe"])
        self._caption(sheet, frame)
        self._header(sheet, frame, shot, accent)
        getattr(self, f"_{shot.view}")(sheet, frame, shot)
        if frame.segment.spec.get("beat") in ("team", "player") and frame.segment.spec.get("instruction"):
            sheet.note("instruction", frame.segment.spec["instruction"], [(LEFT, 1392), (LEFT, 1012)], 44,
                       RIGHT - LEFT, self.colors["text"], lines=2, fill=self.colors["primary"], pad=12, minimum=30,
                       shadow=True, radius=8, fill_alpha=0.94, accent_bar=accent)
        image = sheet.finish()
        self._record(frame, sheet)
        return image

    @staticmethod
    def _paste(pixels: np.ndarray, native: np.ndarray, crop: Crop, pane: Box, s: float) -> None:
        y0, y1 = round(pane[1] * s), round(pane[3] * s)
        roi = native[crop.top:crop.top + crop.height, crop.left:crop.left + crop.width]
        mode = cv2.INTER_AREA if crop.width > pixels.shape[1] else cv2.INTER_CUBIC
        pixels[y0:y1] = cv2.cvtColor(cv2.resize(roi, (pixels.shape[1], y1 - y0), interpolation=mode), cv2.COLOR_BGR2RGB)

    def _footage_overlays(self, sheet: Sheet, frame: Frame, shot: Shot, accent: Color) -> None:
        """Broadcast telestration on top native footage, keeping contacts and patches clear."""
        crop = self._crop(frame, FOOTAGE)
        source = frame.source
        sheet.gradient_v((0, FOOTAGE[3] - 110, PW, FOOTAGE[3]), (4, 8, 18), 0.0, 0.58)
        contacts = [c for box in self._action(source)
                    if (c := self._clip_pane(self._to_design(crop, FOOTAGE, box), FOOTAGE))]
        ball_raw = self.evidence.point("ball", source)
        ball_pt = crop.point(*ball_raw) if ball_raw else None
        if ball_pt and not (0 <= ball_pt[0] <= PW and 0 <= ball_pt[1] <= FOOTAGE[3]):
            ball_pt = None

        # Glowing ball trail directly from uninterrupted observed ball detections.
        ball_span = self.evidence.path("ball", source)
        if ball_span:
            begin = source - round(FOOTAGE_TRAIL_SECONDS * frame.source_fps)
            pts = [crop.point(*o.point) for o in ball_span if begin <= o.frame <= source]
            if ball_pt:
                pts.append(ball_pt)
            pts = [(x, y) for x, y in pts if 0 <= x <= PW and 0 <= y <= FOOTAGE[3]]
            if len(pts) >= 2:
                sheet.glow_line(pts, self.colors["highlight"], 5.5, alpha=0.82)
            if ball_pt and not self.at_contact(source):
                sheet.disc(ball_pt, 16, None, self.colors["highlight"], 3.5)

        # Highlight focus player with a subtle floor ellipse + bobbing chevron when confirmed/active.
        focus = self.settings.focus or ""
        spec = frame.segment.spec
        show_focus = bool(focus and (self.confirmed(frame) or spec.get("earlier") or spec.get("beat") in CLOSING))
        spot = self.evidence.point("subjects", source, focus) if show_focus else None
        if spot:
            fx, fy = crop.point(*spot)
            scale_y = crop.size[1] / crop.height
            # Estimate foot and head vertical offsets proportionally to native resolution.
            body_h = self.native[1] * 0.068 * scale_y
            ring_center = (fx, fy + body_h * 0.85)
            ring_rx = max(22.0, min(56.0, body_h * 0.52))
            ring_ry = ring_rx * 0.36
            ring_box = (ring_center[0] - ring_rx, ring_center[1] - ring_ry,
                        ring_center[0] + ring_rx, ring_center[1] + ring_ry)
            if (0 < ring_center[0] < PW and 60 < ring_center[1] < FOOTAGE[3] - 12
                    and not any(overlap(ring_box, c) for c in contacts)):
                sheet.ring_ellipse(ring_center, ring_rx, ring_ry, self.colors["secondary"], width=4.0, fill_alpha=0.14)
            bob = 3.0 * math.sin(frame.seconds * 5.0)
            tip = (fx, fy - body_h * 1.05 - bob)
            chev_box = (tip[0] - 16, tip[1] - 24, tip[0] + 16, tip[1] + 4)
            if (LEFT <= tip[0] <= RIGHT and 175 <= tip[1] <= FOOTAGE[3] - 40
                    and _clear_of(ball_pt, chev_box, 42.0) and not any(overlap(chev_box, c) for c in contacts)):
                sheet.chevron(tip, self.colors["secondary"], size=12)

        # Optional broadcast identity bug (strictly inside Reels/LinkedIn safe zone, dodges ball).
        badge_text = getattr(self.settings, "badge", None)
        if badge_text:
            badge_box = (LEFT, 162, LEFT + 300, 222)
            if _clear_of(ball_pt, badge_box, 64.0) and not any(overlap(badge_box, c) for c in contacts):
                sheet.note("badge", badge_text, [(LEFT, 162)], 34, 340, self.colors["text"],
                           fill=self.colors["primary"], pad=10, minimum=24, critical=False,
                           shadow=True, radius=8, fill_alpha=0.90, accent_bar=self.colors["secondary"])

    def _record(self, frame: Frame, sheet: Sheet) -> None:
        for found in audit(sheet.items, sheet.contacts, self.masks):
            self._problem(frame, **found)
        for box in self._action(frame.source):
            # The viewer must be able to see a scored contact in the native pane.
            if not self._visible(self._to_design(self._crop(frame, FOOTAGE), FOOTAGE, box), FOOTAGE):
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
        i = bisect_right(self.caption_starts, frame.index) - 1
        if i < 0 or frame.index >= self.captions[i].end:
            return
        cue = self.captions[i]
        raw = " ".join(cue.text.split())
        upper_mode = self.style.get("label_case") == "upper"
        text = raw.upper() if upper_mode and len(raw.upper()) == len(raw) else raw
        lit, at = None, 0
        for start, end, word in cue.words:
            match_w = word.upper() if text is not raw and len(word.upper()) == len(word) else word
            at = text.find(match_w, at)  # By position, so a repeated word lights the right copy.
            if at < 0:
                break
            if start <= frame.index < end:
                lit = (at, at + len(match_w), self.colors["highlight"])
            at += len(match_w)
        sheet.note("caption", text, [((LEFT + RIGHT) / 2, 808)], 58, RIGHT - LEFT, self.colors["text"],
                   align="center", minimum=34, lit=lit, shadow=True)

    def _header(self, sheet: Sheet, frame: Frame, shot: Shot, accent: Color) -> None:
        spec = frame.segment.spec
        pane = spec["pane"]
        beat = spec.get("beat")
        advice = beat in CLOSING
        titles = {"board": "tactical_view", "flight": "flight_view", "detail": "detail_view",
                  "drill": "drill_view", "checklist": "checklist_title"}
        phase = self._phase(frame)
        if phase:
            title = phase["label"]
        elif pane.get("title"):
            title = pane["title"]
        else:
            title = self.ui(f"beat_{beat}" if advice else titles[shot.view])
        if shot.reason:
            tag = self.ui(shot.reason)
            tag_fill = self.colors["highlight"]
        elif advice:
            tag = self.ui("practice" if beat == "drill" else "recommendation")
            tag_fill = self.colors["highlight"] if beat == "drill" else accent
        elif shot.view in ("board", "flight"):
            tag = self.ui("estimated")
            tag_fill = self.colors["highlight"]
        else:
            tag = ""
            tag_fill = self.colors["highlight"]
        left = LEFT
        right_edge = RIGHT
        if tag:
            box = sheet.note("tag", tag, [(RIGHT, 898)], 30, 360, _readable(tag_fill), align="right",
                             fill=tag_fill, pad=8, minimum=22, radius=6, shadow=True)
            right_edge = box[0] - 18
        clip_label = f"{frame.seconds:05.2f} s"
        clip_box = sheet.note("clock", clip_label, [(RIGHT, 952)], 26, 200, accent, role="display",
                              align="right", minimum=20, critical=False)
        title_room = max(200.0, right_edge - left)
        sub_room = max(200.0, min(right_edge, clip_box[0] - 14) - left)
        sheet.note("title", title, [(left, 890)], 46, title_room, self.colors["text"], minimum=26, shadow=True)
        sub_text = (phase.get("note") if phase and phase.get("note") else pane.get("subtitle") or self._state(frame))
        sheet.note("state", sub_text, [(left, 950)], 27, sub_room, self.colors["muted"], role="text", minimum=22)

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
            return self.colors["highlight"], self.colors["dark"], _readable(self.colors["highlight"])
        if self.team(ident) == "away":
            return self.colors["accent"], self.colors["text"], _readable(self.colors["accent"])
        if self.jersey(ident):
            return (16, 36, 62), self.colors["text"], self.colors["text"]
        return self.colors["secondary"], self.colors["dark"], _readable(self.colors["secondary"])

    # ---- board
    def _board(self, sheet: Sheet, frame: Frame, shot: Shot) -> None:
        scale, ox, oy = shot.board

        def to(p: Sequence[float]) -> Point:
            return p[0] * scale + ox, p[1] * scale + oy

        self._floor(sheet, to, grid=True)
        source, point = frame.source, self.evidence.point
        pane = frame.segment.spec["pane"]
        # One highlighted player for the whole video: colour must not change meaning between shots.
        focus = self.settings.focus or self.subject(frame)
        legend: list[tuple[str, str]] = []

        # Optional landing target zone circle.
        tz = pane.get("target_zone")
        if tz:
            tx, ty = to(tz[:2])
            sheet.disc_alpha((tx, ty), tz[2] * scale, self.colors["highlight"], 0.16,
                             outline=self.colors["highlight"], width=3)

        # Dashed ground ball trail from flight when available.
        ball = point("flight", source)
        if ball:
            fspan = self.evidence.path("flight", source)
            begin_b = source - round(TRAIL_SECONDS * frame.source_fps)
            btrail = [to(o.point[:2]) for o in fspan if begin_b <= o.frame <= source]
            if btrail:
                sheet.dashes([*btrail, to(ball[:2])], self.colors["highlight"], 4.5, dash=14, gap=8)

        # Confirmed contact order rings and possession sequence connector.
        orders = self._order(frame)
        if len(orders) >= 2 and not ball:
            sheet.dashes([to(spot) for _, spot in orders], self.colors["accent"], 4.5, dash=12, gap=8)

        spots = {i: point("players", source, i) for i in self.evidence.players}
        for ident, spot in spots.items():
            if not spot:
                continue
            fill, outline, ink = self._player_colors(ident, focus)
            trail_col = self.colors["highlight"] if ident == focus else (
                self.colors["accent"] if self.team(ident) == "away" else self.colors["secondary"])
            begin = source - round(TRAIL_SECONDS * frame.source_fps)
            trail = [to(o.point) for o in self.evidence.path("players", source, ident) if begin <= o.frame <= source]
            if ident == focus:
                sheet.glow_line([*trail, to(spot)], trail_col, 7, alpha=0.85)
            else:
                sheet.line([*trail, to(spot)], trail_col, 5.5)
            pos_px = to(spot)
            radius = 22 if ident == focus else 17
            if ident == focus:
                sheet.disc(pos_px, radius + 7, None, self.colors["highlight"], 3)
            sheet.disc(pos_px, radius, fill, outline, 3.5)
            num = self.jersey(ident)
            if num:
                sheet.glyph(pos_px, num, 22 if ident == focus else 18, ink)
        if any(spots.values()):
            legend.append(("disc", self.ui("observed")))

        if ball:
            self._estimate(sheet, to(ball))
            legend.append(("diamond", self.ui("ball_estimate")))

        for order, spot in orders:
            x, y = to(spot)
            # Contacts stay where they happened while the players move on.
            sheet.disc((x, y), 27, None, self.colors["accent"], 4)
            sheet.note(f"contact:{order}", str(order),
                       [(x + 24, y - 58), (x - 60, y - 58), (x + 24, y + 22), (x - 60, y + 22)],
                       30, 60, _readable(self.colors["accent"]), fill=self.colors["accent"], pad=5,
                       critical=False, radius=5)

        progress = _smoothstep(float(frame.local / frame.fps) / 1.1)
        route = pane.get("route")
        if route:
            self._route(sheet, [to(p) for p in route], frame, progress=progress)
            legend.append(("route", self.ui("suggested_route")))
        partner_route = pane.get("partner_route")
        if partner_route:
            pts = _partial_polyline([to(p) for p in partner_route], progress)
            if len(pts) >= 2:
                sheet.dashes(pts, self.colors["dark"], 11, dash=14, gap=9)
                sheet.dashes(pts, self.colors["text"], 6, dash=14, gap=9)
                if progress > 0.25:
                    sheet.arrow(pts[-1], pts[-2], self.colors["text"], 26)

        self._spacing(sheet, frame, spots, to)
        named = spots.get(focus) and self.name(focus)
        if named:
            x, y = to(spots[focus])
            sheet.note("name", named, [(x, y + 28), (x, y - 72), (x + 115, y - 20), (x - 115, y - 20)], 34, 240,
                       self.colors["text"], align="center", fill=self.colors["primary"], pad=7,
                       radius=6, shadow=True)
        if not all(spots.values()) or not spots:
            sheet.note("missing", self.ui("not_visible"), [(RIGHT, 1012), (LEFT + 260, 1012), (RIGHT, 1310)], 32, 420,
                       self.colors["text"], align="right", fill=self.colors["accent"], pad=8, radius=6)
        self._legend(sheet, legend, 1356 if frame.segment.spec.get("instruction") else 1472)

    def _estimate(self, sheet: Sheet, p: Point) -> None:
        x, y = p
        diamond = [(x, y - 17), (x + 17, y), (x, y + 17), (x - 17, y)]
        sheet.line(diamond, self.colors["dark"], 10, closed=True)
        sheet.line(diamond, self.colors["text"], 5, closed=True)

    def _floor(self, sheet: Sheet, to, *, grid: bool = False) -> None:
        corners = [to(p) for p in ((0, 0), (self.length, 0), (self.length, self.width), (0, self.width))]
        xs, ys = [c[0] for c in corners], [c[1] for c in corners]
        sheet.rect_alpha((min(xs) - 4, min(ys) + 4, max(xs) + 4, max(ys) + 10), (4, 8, 16), 0.38, radius=8)
        sheet.poly(corners, self.colors["court"])
        if grid:
            step = 3.0 if self.length >= 16 else 2.0
            x = step
            while x < self.length - 0.1:
                sheet.line_alpha([to((x, 0)), to((x, self.width))], self.colors["court_line"], 1.5, 0.18)
                x += step
            y = step
            while y < self.width - 0.1:
                sheet.line_alpha([to((0, y)), to((self.length, y))], self.colors["court_line"], 1.5, 0.18)
                y += step
        for line in self.lines:
            sheet.line([to(p) for p in line], self.colors["court_line"], 4)
        if self.court.get("divider") not in (None, "none"):
            at = float(self.court.get("divider_at", self.length / 2))
            for edge_y in (0.0, self.width):
                sheet.disc(to((at, edge_y)), 6, self.colors["court_line"], self.colors["dark"], 2)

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

    def _route(self, sheet: Sheet, points: list[Point], frame: Frame, *, progress: float = 1.0) -> None:
        color = self.colors["positive"]
        drawn = _partial_polyline(points, progress)
        if len(drawn) < 2:
            return
        (a, b), reach = drawn[-2:], math.dist(*drawn[-2:])
        neck = max(0.0, 1 - 30 / reach) if reach else 0.0  # Stop the shaft inside the arrowhead.
        shaft = [*drawn[:-1], (a[0] + (b[0] - a[0]) * neck, a[1] + (b[1] - a[1]) * neck)]
        sheet.dashes(shaft, self.colors["dark"], 15)
        sheet.dashes(shaft, color, 8.5)
        if progress > 0.15:
            sheet.arrow(drawn[-1], drawn[-2], color, 36)
        x, y = points[-1]
        sheet.note("route", self.ui("suggested"), [(x, y + 24), (x, y - 72), (x - 130, y - 20), (x + 130, y - 20)], 28,
                   260, _readable(color), align="center", fill=color, pad=6, radius=6, shadow=True)

    def _spacing(self, sheet: Sheet, frame: Frame, spots: dict, to) -> None:
        pair = frame.segment.spec["pane"].get("spacing") or ()
        ends = [spots.get(i) for i in pair]
        if len(ends) != 2 or not all(ends):
            return  # Asked for, but both players are not located at this instant.
        a, b = map(to, ends)
        sheet.dashes([a, b], self.colors["dark"], 6, dash=7, gap=7)
        sheet.dashes([a, b], self.colors["text"], 3, dash=7, gap=7)
        # Small perpendicular ticks at both ends for broadcast measurement feel.
        ang = math.atan2(b[1] - a[1], b[0] - a[0]) + math.pi / 2
        tx, ty = 9 * math.cos(ang), 9 * math.sin(ang)
        for p in (a, b):
            sheet.line([(p[0] - tx, p[1] - ty), (p[0] + tx, p[1] + ty)], self.colors["text"], 3)
        x, y = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        sheet.note("spacing", f"≈ {math.dist(*ends):.1f} m", [(x, y - 62), (x, y + 24), (x, y - 120)], 32, 200,
                   self.colors["text"], align="center", fill=self.colors["dark"], pad=7, radius=6, shadow=True)

    def _legend(self, sheet: Sheet, entries: list[tuple[str, str]], y: float) -> None:
        x, room = LEFT, (RIGHT - LEFT) / max(1, len(entries))
        for shape, text in entries:
            if shape == "disc":
                sheet.disc((x + 14, y + 17), 11, self.colors["highlight"])
            elif shape == "diamond":
                sheet.line([(x + 14, y + 4), (x + 27, y + 17), (x + 14, y + 30), (x + 1, y + 17)], self.colors["text"], 4,
                           closed=True)
            else:
                sheet.dashes([(x, y + 17), (x + 30, y + 17)], self.colors["positive"], 7, dash=10, gap=6)
            sheet.note(f"legend:{shape}", text, [(x + 38, y)], 28, room - 50, self.colors["text"], role="text", minimum=20)
            x += room

    # ---- flight
    def _flight(self, sheet: Sheet, frame: Frame, shot: Shot) -> None:
        camera, source = shot.camera, frame.source
        self._floor(sheet, lambda p: camera.point(*p))
        self._posts(sheet, camera)
        focus = self.settings.focus or self.subject(frame)
        # Render observed player positions on the 3D court floor for spatial grounding.
        for ident in self.evidence.players:
            spot = self.evidence.point("players", source, ident)
            if not spot:
                continue
            fill, outline, ink = self._player_colors(ident, focus)
            base = camera.point(spot[0], spot[1], 0.0)
            torso = camera.point(spot[0], spot[1], 0.95)
            sheet.disc_alpha(base, 14 if ident == focus else 10, fill, 0.35, outline=outline, width=2)
            sheet.line([base, torso], fill if ident == focus else self.colors["muted"], 3)
            sheet.disc(torso, 15 if ident == focus else 11, fill, outline, 2.5)
            num = self.jersey(ident)
            if num:
                sheet.glyph(torso, num, 18 if ident == focus else 14, ink)

        span = airborne(self.evidence.path("flight", source), source)
        ball = self.evidence.point("flight", source)
        if not ball:
            sheet.note("missing", self.ui("no_depth"), [(LEFT, 1014)], 34, 420, self.colors["text"],
                       fill=self.colors["accent"], pad=8, radius=6)
        else:
            flown = [o.point for o in span if o.frame <= source]
            ground = [camera.point(x, y) for x, y, _ in (*flown, ball)]
            sheet.dashes(ground, self.colors["muted"], 4, dash=8, gap=8)
            sheet.glow_line([camera.point(*p) for p in (*flown, ball)], self.colors["highlight"], 8, alpha=0.95)
            top = apex(span)
            if top and top.frame <= source:
                x, y = camera.point(*top.point)
                sheet.disc((x, y), 18, None, self.colors["secondary"], 4)
                sheet.line([(x - 22, y), (x + 22, y)], self.colors["text"], 3.5)
                sheet.note("apex", f"{self.ui('peak')} ≈ {top.point[2]:.1f} m",
                           [(x, y - 62), (x + 140, y - 34), (x - 140, y - 34), (x, y + 40)], 32, 300,
                           self.colors["text"], align="center", fill=self.colors["dark"], pad=7,
                           radius=6, shadow=True)
                net_h = self._net()
                if net_h:
                    net_x = float(self.court.get("divider_at", self.length / 2))
                    sheet.dashes([camera.point(net_x, top.point[1], net_h),
                                  camera.point(top.point[0], top.point[1], net_h)],
                                 self.colors["text"], 2.5, dash=10, gap=8)
            now = camera.point(*ball)
            sheet.line([now, ground[-1]], self.colors["text"], 3)
            sheet.disc(ground[-1], 7, self.colors["muted"])
            sheet.disc_alpha(now, 22, self.colors["highlight"], 0.35)
            self._estimate(sheet, now)
            # Compact live X/Y/Z telemetry readout (non-critical decorative estimate readout).
            net_x = float(self.court.get("divider_at", self.length / 2))
            telem_y = 1316 if frame.segment.spec.get("instruction") else 1420
            telem = f"X {ball[1]:.1f} m   ·   {abs(ball[0] - net_x):.1f} m   ·   Z {ball[2]:.1f} m"
            sheet.note("telemetry", telem, [((LEFT + RIGHT) / 2, telem_y)], 26, RIGHT - LEFT,
                       self.colors["highlight"], role="display", align="center", fill=self.colors["primary"],
                       pad=6, minimum=20, critical=False, radius=6, fill_alpha=0.88)
        self._legend(sheet, [("diamond", self.ui("ball_estimate"))],
                     1358 if frame.segment.spec.get("instruction") else 1474)

    def _posts(self, sheet: Sheet, camera: Camera) -> None:
        color = self.colors["court_line"]
        net = self._net()
        if net:
            at = float(self.court.get("divider_at", self.length / 2))
            for i in range(19):
                y = self.width * i / 18
                sheet.line_alpha([camera.point(at, y), camera.point(at, y, net)], self.colors["court_line"], 1.5, 0.32)
            for z in (net * 0.45, net * 0.65, net * 0.82, net):
                sheet.line([camera.point(at, 0, z), camera.point(at, self.width, z)], color, 5 if z == net else 2)
            for y in (0, self.width):
                sheet.line([camera.point(at, y), camera.point(at, y, net)], color, 6)
        # Height reference at the near-left corner: the smallest round step giving at most four marks.
        ceiling = max(net, 0.08 * self.length)
        step = next(s for s in (0.1, 0.25, 0.5, 1, 2, 5, 10, 20) if ceiling / s <= 4)
        marks = [step * i for i in range(1, int(ceiling / step + 1e-9) + 1)]
        sheet.line([camera.point(0, 0), camera.point(0, 0, marks[-1])], color, 4)
        for z in marks:
            x, y = camera.point(0, 0, z)
            sheet.line([(x - 10, y), (x, y)], color, 4)
        sheet.note("scale", f"{marks[-1]:g} m", [(x, y - 44)], 28, 110, color, role="text", align="center", critical=False)

    # ---- close-up
    def _detail(self, sheet: Sheet, frame: Frame, shot: Shot) -> None:
        crop = self._crop(frame, ANALYSIS)
        sheet.contacts += [c for box in self._action(frame.source)
                           if (c := self._clip_pane(self._to_design(crop, ANALYSIS, box), ANALYSIS))]
        subject = self.subject(frame)
        spot = self.evidence.point("subjects", frame.source, subject)
        if not self.confirmed(frame):
            sheet.note("missing", self.ui("unconfirmed"), [(LEFT, 1012), (LEFT, 1440)], 34, 600, self.colors["text"],
                       fill=self.colors["accent"], pad=8, radius=6)
            return
        if not spot:
            sheet.note("missing", self.ui("not_visible"), [(LEFT, 1012), (LEFT, 1440)], 34, 600, self.colors["text"],
                       fill=self.colors["accent"], pad=8, radius=6)
            return
        x, y = crop.point(*spot)
        y += ANALYSIS[1]
        reach = crop.size[1] / crop.height * self.native[1] * 0.12
        body = [(x - reach * 0.6, y - reach, x + reach * 0.6, y + reach), *sheet.contacts]
        # Subtle perspective floor ring under the focus player when safely clear of contacts.
        ring_y = y + reach * 0.92
        ring_rx = max(34.0, min(88.0, reach * 0.62))
        ring_ry = ring_rx * 0.36
        ring_box = (x - ring_rx, ring_y - ring_ry, x + ring_rx, ring_y + ring_ry)
        if ANALYSIS[1] + 20 < ring_y < ANALYSIS[3] - 20 and not any(overlap(ring_box, c) for c in sheet.contacts):
            sheet.ring_ellipse((x, ring_y), ring_rx, ring_ry, self.colors["secondary"], width=4.5, fill_alpha=0.14)

        label = self.name(subject) or self.ui("beat_player")
        box = sheet.note("name", label, [shot.label], 44, 300, _readable(self.colors["highlight"]),
                         fill=self.colors["highlight"], pad=10, radius=8, shadow=True)
        start = (min(max(x, box[0]), box[2]), box[3] if y > box[3] else box[1])
        if LEFT <= x <= RIGHT and ANALYSIS[1] < y < BOTTOM:
            end = self._stop(start, (x, y), body)
            if math.dist(start, end) > 12:
                sheet.leader(start, end, self.colors["highlight"], "name")
                sheet.disc(end, 8, self.colors["highlight"], self.colors["dark"], 2)
        callout = frame.segment.spec["pane"].get("callout")
        if callout:
            candidates = [(box[2] + 14, box[1] + 4), (box[0], box[3] + 10), (box[0], box[1] - 66),
                          (LEFT, 1012), (RIGHT - 320, 1012), (LEFT, 1320), (RIGHT - 320, 1320)]
            sheet.note("callout", callout, candidates, 32, 340, self.colors["text"],
                       fill=self.colors["primary"], pad=8, minimum=24, radius=6, shadow=True,
                       fill_alpha=0.94, accent_bar=self.colors["highlight"])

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
        scale, ox, oy = shot.board

        def to(p: Sequence[float]) -> Point:
            return p[0] * scale + ox, p[1] * scale + oy

        self._floor(sheet, to, grid=True)
        spec = frame.segment.spec
        pane = spec["pane"]
        elapsed = float(frame.local / frame.fps)
        seg_frac = elapsed / max(frame.segment.dur, 1e-6)
        route = [to(p) for p in pane["route"]]

        # Optional coach marker + dashed toss arcs.
        coach = pane.get("coach")
        if coach:
            cp = to(coach)
            for idx, toss in enumerate(pane.get("tosses") or ()):
                tp = to(toss["to"])
                mid = ((cp[0] + tp[0]) / 2, (cp[1] + tp[1]) / 2 - 26)
                arc = [((1 - s) ** 2 * cp[0] + 2 * (1 - s) * s * mid[0] + s ** 2 * tp[0],
                        (1 - s) ** 2 * cp[1] + 2 * (1 - s) * s * mid[1] + s ** 2 * tp[1])
                       for s in np.linspace(0.0, 1.0, 20)]
                sheet.dashes(arc, self.colors["highlight"], 4, dash=12, gap=8)
                sheet.disc_alpha(tp, 24, self.colors["highlight"], 0.18, outline=self.colors["highlight"], width=3)
                if toss.get("label"):
                    sheet.note(f"toss:{idx}", toss["label"], [(tp[0], tp[1] - 54), (tp[0], tp[1] + 26)],
                               24, 180, _readable(self.colors["highlight"]), align="center",
                               fill=self.colors["highlight"], pad=5, minimum=18, critical=False, radius=5)
            sheet.disc(cp, 22, self.colors["highlight"], self.colors["dark"], 3.5)
            sheet.glyph(cp, "C", 24, _readable(self.colors["highlight"]))

        for x, y in route:
            sheet.poly([(x, y - 16), (x + 15, y + 12), (x - 15, y + 12)], self.colors["accent"], self.colors["dark"])
        self._route(sheet, route, frame)

        # One smooth pass every three seconds, then a short rest at the end marker.
        u = min(1.0, (elapsed % 3.0) / 2.4)
        lengths = [math.dist(a, b) for a, b in zip(route, route[1:])]
        left = u * u * (3 - 2 * u) * sum(lengths)
        for a, b, length in zip(route, route[1:], lengths):
            if left <= length:
                x, y = (p + (q - p) * left / max(length, 1e-9) for p, q in zip(a, b))
                break
            left -= length
        else:
            x, y = route[-1]

        # Focus runner disc (clean high-contrast marker that compresses sharply even in draft mode).
        focus_num = self.jersey(self.settings.focus or "")
        sheet.disc((x, y), 21, self.colors["text"], self.colors["dark"], 4)
        if focus_num:
            sheet.glyph((x, y), focus_num, 22, self.colors["dark"])

        # Optional progressive drill step badge (e.g. "1 TURN" -> "2 RUN" -> "3 STOP" -> "4 TWO HANDS").
        steps = pane.get("steps") or []
        partner = pane.get("partner")
        pair_phase = bool(partner and seg_frac >= 0.52)
        if steps and not pair_phase:
            step_idx = min(len(steps) - 1, int(u * len(steps)))
            sheet.note("step", steps[step_idx],
                       [(x, y + 32), (x, y - 70), (LEFT + 140, 1012), (RIGHT - 140, 1012),
                        (LEFT + 140, 1290), (RIGHT - 140, 1290)],
                       28, 280, _readable(self.colors["secondary"]), align="center", fill=self.colors["secondary"],
                       pad=6, minimum=20, critical=False, radius=6, shadow=True)

        # Optional pair-play phase with partner covering short + verbal call chip.
        if pair_phase and partner:
            p_u = _smoothstep((seg_frac - 0.52) / 0.36)
            pa, pb = to(partner["start"]), to(partner["to"])
            px, py = pa[0] + (pb[0] - pa[0]) * p_u, pa[1] + (pb[1] - pa[1]) * p_u
            sheet.dashes([pa, (px, py)], self.colors["text"], 5, dash=10, gap=7)
            sheet.disc((px, py), 18, self.colors["primary"], self.colors["text"], 3)
            sheet.glyph((px, py), "P", 20, self.colors["text"])
            if partner.get("label"):
                sheet.note("partner", partner["label"],
                           [(px, py + 28), (px, py - 58), (RIGHT - 130, 1012), (LEFT + 130, 1012),
                            (RIGHT - 130, 1280), (LEFT + 130, 1280)],
                           24, 240, self.colors["text"], align="center", fill=self.colors["primary"], pad=5,
                           minimum=18, critical=False, radius=5)
            if partner.get("call"):
                sheet.note("call", partner["call"],
                           [(x, y + 32), (x, y - 68), (LEFT + 110, 1012), (RIGHT - 110, 1012),
                            (LEFT + 110, 1280), (RIGHT - 110, 1280)],
                           28, 220, _readable(self.colors["highlight"]), align="center", fill=self.colors["highlight"],
                           pad=6, minimum=20, critical=False, radius=6, shadow=True)

        if spec.get("instruction"):
            sheet.note("instruction", spec["instruction"], [(LEFT, 1360)], 40, RIGHT - LEFT, self.colors["text"],
                       lines=2, minimum=30, shadow=True)
        if spec.get("reps"):
            sheet.note("target", self.target(spec), [(LEFT, 1460)], 40, RIGHT - LEFT,
                       _readable(self.colors["highlight"]), fill=self.colors["highlight"], pad=8, minimum=30,
                       radius=6, shadow=True)

    def target(self, spec: dict) -> str:
        return self.ui("drill_target").format(target=spec["target"], reps=spec["reps"])

    def _checklist(self, sheet: Sheet, frame: Frame, shot: Shot) -> None:
        specs = {s.get("beat"): s for s in self.proj.spec["segments"] if s.get("beat") in CLOSING}
        rows = [(beat, specs[beat]) for beat in CLOSING if beat in specs]
        cur_beat = frame.segment.spec.get("beat")
        cur_rank = CLOSING.index(cur_beat) if cur_beat in CLOSING else len(CLOSING)
        row_accents = {
            "team": self.colors["text"],
            "player": self.colors["secondary"],
            "drill": self.colors["highlight"],
            "cue": self.colors["positive"],
        }
        height = (BOTTOM - 1006) / max(1, len(rows))
        for i, (beat, spec) in enumerate(rows):
            y = 1006 + i * height
            now = beat == cur_beat
            revealed = i <= cur_rank
            accent = row_accents.get(beat, self.colors["highlight"])
            card_box = (LEFT - 12, y, RIGHT + 12, y + height - 10)
            if now and beat == "cue":
                fill = self.colors["highlight"]
                sheet.rect_alpha((card_box[0] + 2, card_box[1] + 4, card_box[2] + 2, card_box[3] + 4),
                                 (4, 8, 16), 0.4, radius=10)
                sheet.rect_alpha(card_box, fill, 1.0, radius=10)
                ink = _readable(fill)
            else:
                fill = self.colors["primary"]
                sheet.rect_alpha(card_box, fill, 0.94 if revealed else 0.55, radius=10)
                if now:
                    sheet.rect_alpha(card_box, accent, 0.16, radius=10)
                sheet.rect_alpha((card_box[0], card_box[1], card_box[0] + 8, card_box[3]),
                                 accent, 1.0 if revealed else 0.35, radius=4)
                ink = self.colors["text"] if revealed else self.colors["muted"]
            label = self.ui(f"beat_{beat}")
            if beat == "drill" and spec.get("reps"):
                label += f": {self.target(spec)}"
            sheet.note(f"row:{beat}", label, [(LEFT + 10, y + 6)], 28, RIGHT - LEFT - 18,
                       ink if (now and beat == "cue") else _legible(accent, fill, ink), role="text", minimum=24)
            sheet.note(f"advice:{beat}", spec["instruction"], [(LEFT + 10, y + 44)], 42, RIGHT - LEFT - 18,
                       ink, minimum=30)

        # Live whole-court minimap in the decorative bottom band (no text below BOTTOM=1524).
        if frame.segment.spec["pane"].get("minimap", True) and self.evidence.players:
            self._minimap(sheet, frame)

    def _minimap(self, sheet: Sheet, frame: Frame) -> None:
        """Compact synced whole-court minimap below the closing checklist."""
        box = (LEFT + 20, 1554, RIGHT - 20, 1876)
        scale, ox, oy = self._board_fit([(0, 0), (self.length, self.width)], box)

        def to(p: Sequence[float]) -> Point:
            return p[0] * scale + ox, p[1] * scale + oy

        self._floor(sheet, to, grid=False)
        source = frame.source
        focus = self.settings.focus or self.subject(frame)
        for ident in self.evidence.players:
            spot = self.evidence.point("players", source, ident)
            if not spot:
                continue
            fill, outline, _ = self._player_colors(ident, focus)
            pos_px = to(spot)
            r = 14 if ident == focus else 10
            if ident == focus:
                sheet.disc(pos_px, r + 5, None, self.colors["highlight"], 2.5)
            sheet.disc(pos_px, r, fill, outline, 2.5)
        ball = self.evidence.point("flight", source)
        if ball:
            bp = to(ball[:2])
            sheet.disc_alpha(bp, 14, self.colors["highlight"], 0.35)
            sheet.disc(bp, 7, self.colors["highlight"], self.colors["dark"], 2)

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


__all__ = ["Camera", "Composer", "Item", "Shot", "aim", "apex", "court_lines"]
