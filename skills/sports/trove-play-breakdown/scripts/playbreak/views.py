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
from .layout import PW, Box, Item, Point, Sheet, _unicode, audit, load_masks, overlap
from .panes import Crop
from .portrait import Evidence, Event, Frame, Observation
from .render import _legible, _readable

FOOTAGE = (0, 0, PW, 800)
CAPTION = (0, 800, PW, 884)
HEADER = (0, 884, PW, 990)
ANALYSIS = (0, 990, PW, 1920)
LEFT, RIGHT, BOTTOM = 70, 934, 1524  # Critical content limits inside both platform masks.
TRAIL_SECONDS = 1.6
FLOOR = 0.15  # Metres: a ball centre this low has landed.
CONTACT_FRAMES = 3  # Native frames either side of a contact in which hands and ball stay clear.

Metres = tuple[float, float, float]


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
        self.crops: list[tuple[Point, Point, float]] = [None] * len(plan)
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

        top = Crop.cover(blank, (PW, FOOTAGE[3]))
        targets = [[p for p in (point("ball", f.source),
                                point("subjects", f.source, subject)) if p] for f in run]
        wide = ([tuple(spec["crop"])] * len(run) if spec.get("crop")
                else aim(targets, (top.width * 0.84, top.height * 0.84), middle, window))

        zoom = float(pane.get("zoom", 2.2))
        low = Crop.cover(blank, (PW, ANALYSIS[3] - ANALYSIS[1]), zoom=zoom)
        close = aim([[p for p in (point("subjects", f.source, subject),) if p] or
                     [p for p in (point("ball", f.source),) if p] for f in run],
                    (low.width * 0.3, low.height * 0.3), middle, window)
        # Put the subject at the middle of the visible part of the pane, clear of platform controls.
        shift = (0.5 - (LEFT + RIGHT) / 2 / PW,
                 0.5 - ((ANALYSIS[1] + BOTTOM) / 2 - ANALYSIS[1]) / (ANALYSIS[3] - ANALYSIS[1]))
        close = [(x + shift[0] * low.width, y + shift[1] * low.height) for x, y in close]
        for f, a, b in zip(run, wide, close):
            self.crops[f.index] = (a, b, zoom)

        ids = self.evidence.players
        floor = [p[:2] for f in run for p in (*(point("players", f.source, i) for i in ids),
                                             point("flight", f.source)) if p]
        floor = [(0, 0), (self.length, self.width), *(tuple(p) for p in pane.get("route") or ()),
                 *(() if view == "drill" else floor)]
        box = (LEFT, 1012, RIGHT, 1350 if spec.get("instruction") else 1440)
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
        bottom = 1350 if run[0].segment.spec.get("instruction") else 1440
        return Camera(self.length, self.width, angle, [*corners, *flights, *((x, y, 0) for x, y, _ in flights)],
                      (LEFT + 70, 1020, RIGHT, bottom))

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
        low = 1340 if run[0].segment.spec.get("instruction") else 1440
        corners = [(LEFT, 1012), (RIGHT - 300, 1012), (LEFT, low), (RIGHT - 300, low)]
        return min(corners, key=lambda c: sum(overlap((c[0], c[1], c[0] + 300, c[1] + 70), b) for b in busy))

    def _crop(self, frame: Frame, pane: Box) -> Crop:
        wide, close, zoom = self.crops[frame.index]
        blank = np.empty((self.native[1], self.native[0], 0))
        return (Crop.cover(blank, (PW, int(pane[3] - pane[1])), wide) if pane is FOOTAGE
                else Crop.cover(blank, (PW, int(pane[3] - pane[1])), close, zoom))

    @staticmethod
    def _to_design(crop: Crop, pane: Box, box: Box) -> Box:
        (x0, y0), (x1, y1) = crop.point(*box[:2]), crop.point(*box[2:])
        return x0, y0 + pane[1], x1, y1 + pane[1]

    # -------------------------------------------------------------- drawing
    def draw(self, frame: Frame, native: np.ndarray, size: tuple[int, int]) -> Image.Image:
        w, h = size
        s = w / PW
        shot = self.shots[frame.index]
        pixels = np.empty((h, w, 3), np.uint8)
        sheet = self.sheet = Sheet(pixels, self.fonts)
        self._paste(pixels, native, self._crop(frame, FOOTAGE), FOOTAGE, s)
        sheet.rect(CAPTION, self.colors["dark"])
        sheet.rect(HEADER, self.colors["primary"])
        sheet.rect((0, HEADER[1], PW, HEADER[1] + 4), self.colors["highlight"])
        if shot.view == "detail":
            self._paste(pixels, native, self._crop(frame, ANALYSIS), ANALYSIS, s)
        else:
            sheet.rect(ANALYSIS, self.colors["diagram_bg"])
            for y in range(ANALYSIS[1], ANALYSIS[3], 96):
                sheet.rect((0, y, PW, y + 48), self.colors["diagram_stripe"])
        self._caption(sheet, frame)
        self._header(sheet, frame, shot)
        getattr(self, f"_{shot.view}")(sheet, frame, shot)
        if frame.segment.spec.get("beat") in ("team", "player") and frame.segment.spec.get("instruction"):
            sheet.note("instruction", frame.segment.spec["instruction"], [(LEFT, 1396), (LEFT, 1012)], 46,
                       RIGHT - LEFT, self.colors["text"], lines=2, fill=self.colors["primary"], pad=12, minimum=32)
        image = sheet.finish()
        self._record(frame, sheet)
        return image

    @staticmethod
    def _paste(pixels: np.ndarray, native: np.ndarray, crop: Crop, pane: Box, s: float) -> None:
        y0, y1 = round(pane[1] * s), round(pane[3] * s)
        roi = native[crop.top:crop.top + crop.height, crop.left:crop.left + crop.width]
        mode = cv2.INTER_AREA if crop.width > pixels.shape[1] else cv2.INTER_CUBIC
        pixels[y0:y1] = cv2.cvtColor(cv2.resize(roi, (pixels.shape[1], y1 - y0), interpolation=mode), cv2.COLOR_BGR2RGB)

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
        text = " ".join(cue.text.split())
        lit, at = None, 0
        for start, end, word in cue.words:
            at = text.find(word, at)  # By position, so a repeated word lights the right copy.
            if at < 0:
                break
            if start <= frame.index < end:
                lit = (at, at + len(word), self.colors["highlight"])
            at += len(word)
        sheet.note("caption", text, [(PW / 2 - 38, 808)], 54, RIGHT - LEFT, self.colors["text"], align="center",
                   minimum=34, lit=lit)

    def _header(self, sheet: Sheet, frame: Frame, shot: Shot) -> None:
        spec = frame.segment.spec
        beat = spec.get("beat")
        advice = beat in CLOSING
        titles = {"board": "tactical_view", "flight": "flight_view", "detail": "detail_view",
                  "drill": "drill_view", "checklist": "checklist_title"}
        title = self.ui(f"beat_{beat}" if advice else titles[shot.view])
        if shot.reason:
            tag = self.ui(shot.reason)
        elif advice:
            tag = self.ui("practice" if beat == "drill" else "recommendation")
        elif shot.view in ("board", "flight"):
            tag = self.ui("estimated")
        else:
            tag = ""
        left = LEFT
        if tag:
            box = sheet.note("tag", tag, [(RIGHT, 906)], 34, 400, _readable(self.colors["highlight"]), align="right",
                             fill=self.colors["highlight"], pad=10)
            room = box[0] - left - 20
        else:
            room = RIGHT - left
        sheet.note("title", title, [(left, 890)], 48, room, self.colors["text"], minimum=26)
        sheet.note("state", self._state(frame), [(left, 950)], 28, room, self.colors["muted"], role="text", minimum=24)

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

    # ---- board
    def _board(self, sheet: Sheet, frame: Frame, shot: Shot) -> None:
        scale, ox, oy = shot.board

        def to(p: Sequence[float]) -> Point:
            return p[0] * scale + ox, p[1] * scale + oy

        self._floor(sheet, to)
        source, point = frame.source, self.evidence.point
        # One highlighted player for the whole video: colour must not change meaning between shots.
        focus = self.settings.focus or self.subject(frame)
        legend: list[tuple[str, str]] = []
        spots = {i: point("players", source, i) for i in self.evidence.players}
        for ident, spot in spots.items():
            if not spot:
                continue
            color = self.colors["highlight" if ident == focus else "secondary"]
            begin = source - round(TRAIL_SECONDS * frame.source_fps)
            trail = [to(o.point) for o in self.evidence.path("players", source, ident) if begin <= o.frame <= source]
            sheet.line([*trail, to(spot)], color, 7)
            sheet.disc(to(spot), 20 if ident == focus else 16, color, self.colors["dark"])
        if any(spots.values()):
            legend.append(("disc", self.ui("observed")))
        ball = point("flight", source)
        if ball:
            self._estimate(sheet, to(ball))
            legend.append(("diamond", self.ui("ball_estimate")))
        for order, spot in self._order(frame):
            x, y = to(spot)
            # Contacts stay where they happened while the players move on.
            sheet.disc((x, y), 27, None, self.colors["accent"], 4)
            sheet.note(f"contact:{order}", str(order), [(x + 24, y - 58), (x - 60, y - 58), (x + 24, y + 22), (x - 60, y + 22)],
                       32, 60, _readable(self.colors["accent"]), fill=self.colors["accent"], pad=5, critical=False)
        route = frame.segment.spec["pane"].get("route")
        if route:
            self._route(sheet, [to(p) for p in route], frame)
            legend.append(("route", self.ui("suggested_route")))
        self._spacing(sheet, frame, spots, to)
        named = spots.get(focus) and self.name(focus)
        if named:
            x, y = to(spots[focus])
            sheet.note("name", named, [(x, y + 26), (x, y - 70), (x + 110, y - 20), (x - 110, y - 20)], 34, 240,
                       self.colors["text"], align="center", fill=self.colors["primary"], pad=6)
        if not all(spots.values()) or not spots:
            sheet.note("missing", self.ui("not_visible"), [(RIGHT, 1014), (LEFT + 260, 1014), (RIGHT, 1310)], 32, 420,
                       self.colors["text"], align="right", fill=self.colors["accent"], pad=8)
        self._legend(sheet, legend, 1358 if frame.segment.spec.get("instruction") else 1474)

    def _estimate(self, sheet: Sheet, p: Point) -> None:
        x, y = p
        diamond = [(x, y - 17), (x + 17, y), (x, y + 17), (x - 17, y)]
        sheet.line(diamond, self.colors["dark"], 10, closed=True)
        sheet.line(diamond, self.colors["text"], 5, closed=True)

    def _floor(self, sheet: Sheet, to) -> None:
        corners = [to(p) for p in ((0, 0), (self.length, 0), (self.length, self.width), (0, self.width))]
        sheet.poly(corners, self.colors["court"])
        for line in self.lines:
            sheet.line([to(p) for p in line], self.colors["court_line"], 4)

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

    def _route(self, sheet: Sheet, points: list[Point], frame: Frame) -> None:
        color = self.colors["positive"]
        (a, b), reach = points[-2:], math.dist(*points[-2:])
        neck = max(0.0, 1 - 30 / reach) if reach else 0.0  # Stop the shaft inside the arrowhead.
        shaft = [*points[:-1], (a[0] + (b[0] - a[0]) * neck, a[1] + (b[1] - a[1]) * neck)]
        sheet.dashes(shaft, self.colors["dark"], 16)
        sheet.dashes(shaft, color, 9)
        sheet.arrow(points[-1], points[-2], color, 38)
        x, y = points[-1]
        sheet.note("route", self.ui("suggested"), [(x, y + 24), (x, y - 72), (x - 130, y - 20), (x + 130, y - 20)], 30,
                   260, _readable(color), align="center", fill=color, pad=6)

    def _spacing(self, sheet: Sheet, frame: Frame, spots: dict, to) -> None:
        pair = frame.segment.spec["pane"].get("spacing") or ()
        ends = [spots.get(i) for i in pair]
        if len(ends) != 2 or not all(ends):
            return  # Asked for, but both players are not located at this instant.
        a, b = map(to, ends)
        sheet.dashes([a, b], self.colors["text"], 3, dash=6, gap=8)
        x, y = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        sheet.note("spacing", f"≈ {math.dist(*ends):.1f} m", [(x, y - 62), (x, y + 24), (x, y - 120)], 32, 200,
                   self.colors["text"], align="center", fill=self.colors["dark"], pad=6)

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
        span = airborne(self.evidence.path("flight", source), source)
        ball = self.evidence.point("flight", source)
        if not ball:
            sheet.note("missing", self.ui("no_depth"), [(LEFT, 1014)], 34, 420, self.colors["text"],
                       fill=self.colors["accent"], pad=8)
        else:
            flown = [o.point for o in span if o.frame <= source]
            ground = [camera.point(x, y) for x, y, _ in (*flown, ball)]
            sheet.dashes(ground, self.colors["muted"], 4, dash=8, gap=8)
            sheet.line([camera.point(*p) for p in (*flown, ball)], self.colors["highlight"], 8)
            top = apex(span)
            if top and top.frame <= source:
                x, y = camera.point(*top.point)
                sheet.line([(x - 22, y), (x + 22, y)], self.colors["text"], 4)
                sheet.note("apex", f"{self.ui('peak')} ≈ {top.point[2]:.1f} m",
                           [(x, y - 58), (x + 130, y - 30), (x - 130, y - 30), (x, y + 40)], 32, 300, self.colors["text"],
                           align="center", fill=self.colors["dark"], pad=6)
            now = camera.point(*ball)
            sheet.line([now, ground[-1]], self.colors["text"], 3)
            sheet.disc(ground[-1], 7, self.colors["muted"])
            self._estimate(sheet, now)
        self._legend(sheet, [("diamond", self.ui("ball_estimate"))],
                     1358 if frame.segment.spec.get("instruction") else 1474)

    def _posts(self, sheet: Sheet, camera: Camera) -> None:
        color = self.colors["court_line"]
        net = self._net()
        if net:
            at = float(self.court.get("divider_at", self.length / 2))
            for i in range(19):
                y = self.width * i / 18
                sheet.line([camera.point(at, y), camera.point(at, y, net)], self.colors["muted"], 1)
            for z in (net * 0.6, net):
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
        sheet.contacts += [self._to_design(crop, ANALYSIS, box) for box in self._action(frame.source)]
        subject = self.subject(frame)
        spot = self.evidence.point("subjects", frame.source, subject)
        if not self.confirmed(frame):
            sheet.note("missing", self.ui("unconfirmed"), [(LEFT, 1012), (LEFT, 1440)], 34, 600, self.colors["text"],
                       fill=self.colors["accent"], pad=8)
            return
        if not spot:
            sheet.note("missing", self.ui("not_visible"), [(LEFT, 1012), (LEFT, 1440)], 34, 600, self.colors["text"],
                       fill=self.colors["accent"], pad=8)
            return
        x, y = crop.point(*spot)
        y += ANALYSIS[1]
        reach = crop.size[1] / crop.height * self.native[1] * 0.12
        body = [(x - reach * 0.6, y - reach, x + reach * 0.6, y + reach), *sheet.contacts]
        label = self.name(subject) or self.ui("beat_player")
        box = sheet.note("name", label, [shot.label], 44, 300, _readable(self.colors["highlight"]),
                         fill=self.colors["highlight"], pad=10)
        start = (min(max(x, box[0]), box[2]), box[3] if y > box[3] else box[1])
        if not LEFT <= x <= RIGHT or not ANALYSIS[1] < y < BOTTOM:
            return  # The subject has left the visible pane; a leader would point at nothing.
        end = self._stop(start, (x, y), body)
        if math.dist(start, end) > 12:
            sheet.leader(start, end, self.colors["highlight"], "name")
            sheet.disc(end, 8, self.colors["highlight"])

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
        self._floor(sheet, lambda p: (p[0] * scale + ox, p[1] * scale + oy))
        spec = frame.segment.spec
        route = [(x * scale + ox, y * scale + oy) for x, y in spec["pane"]["route"]]
        for x, y in route:
            sheet.poly([(x, y - 20), (x + 18, y + 14), (x - 18, y + 14)], self.colors["accent"], self.colors["dark"])
        self._route(sheet, route, frame)
        # One pass every three seconds, then a short rest at the end marker.
        u = min(1.0, (float(frame.local / frame.fps) % 3) / 2.4)
        lengths = [math.dist(a, b) for a, b in zip(route, route[1:])]
        left = u * u * (3 - 2 * u) * sum(lengths)
        for a, b, length in zip(route, route[1:], lengths):
            if left <= length:
                x, y = (p + (q - p) * left / max(length, 1e-9) for p, q in zip(a, b))
                break
            left -= length
        else:
            x, y = route[-1]
        sheet.poly([(x - 17, y - 17), (x + 17, y - 17), (x + 17, y + 17), (x - 17, y + 17)],
                   self.colors["text"], self.colors["dark"])
        if spec.get("instruction"):
            sheet.note("instruction", spec["instruction"], [(LEFT, 1360)], 40, RIGHT - LEFT, self.colors["text"],
                       lines=2, minimum=30)
        if spec.get("reps"):
            sheet.note("target", self.target(spec), [(LEFT, 1462)], 42, RIGHT - LEFT,
                       _readable(self.colors["highlight"]), fill=self.colors["highlight"], pad=7, minimum=30)

    def target(self, spec: dict) -> str:
        return self.ui("drill_target").format(target=spec["target"], reps=spec["reps"])

    def _checklist(self, sheet: Sheet, frame: Frame, shot: Shot) -> None:
        specs = {s.get("beat"): s for s in self.proj.spec["segments"] if s.get("beat") in CLOSING}
        rows = [(beat, specs[beat]) for beat in CLOSING if beat in specs]
        height = (BOTTOM - 1006) / max(1, len(rows))
        for i, (beat, spec) in enumerate(rows):
            y = 1006 + i * height
            now = beat == frame.segment.spec.get("beat")
            fill = self.colors["highlight" if now else "primary"]
            sheet.rect((LEFT - 12, y, RIGHT + 12, y + height - 10), fill)
            ink = _readable(fill)
            label = self.ui(f"beat_{beat}")
            if beat == "drill" and spec.get("reps"):
                label += f": {self.target(spec)}"
            sheet.note(f"row:{beat}", label, [(LEFT + 8, y + 6)], 28, RIGHT - LEFT - 16,
                       ink if now else _legible(self.colors["highlight"], fill, ink), role="text", minimum=24)
            sheet.note(f"advice:{beat}", spec["instruction"], [(LEFT + 8, y + 44)], 44, RIGHT - LEFT - 16, ink, minimum=30)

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
