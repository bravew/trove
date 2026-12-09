"""Seeded ball/foot tracking and contact-bounded 2D flight fits."""
from __future__ import annotations

import json
import math
import sys
from bisect import bisect_left
from pathlib import Path

import cv2
import numpy as np
from numpy.polynomial.polynomial import polyfit, polyval

from .config import DESIGN_H, DESIGN_W, ConfigError, Project
from .probe import open_source
from .timeline import job_id

Point = tuple[float, float]


def _json(path: Path, data: dict) -> Path:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temp.replace(path)
    return path


def _point(value: list | tuple) -> Point:
    x, y = map(float, value)
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ConfigError("track coordinates must be finite")
    return x, y


def _ball(frame: np.ndarray, prev: np.ndarray, predicted: np.ndarray, radius: float,
          cfg: dict) -> np.ndarray | None:
    px, py = predicted
    x0, x1 = max(0, int(px - radius)), min(DESIGN_W, int(px + radius + 1))
    y0, y1 = max(0, int(py - radius)), min(DESIGN_H, int(py + radius + 1))
    if x0 >= x1 or y0 >= y1:
        return None
    patch = frame[y0:y1, x0:x1]
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    low, high = tuple(cfg["hsv_lo"]), tuple(cfg["hsv_hi"])
    if low[0] > high[0]:  # hue-wrap allows red balls without loosening hue to all colours
        mask = cv2.inRange(hsv, low, (179, *high[1:])) | cv2.inRange(hsv, (0, *low[1:]), high)
    else:
        mask = cv2.inRange(hsv, low, high)
    motion = np.max(cv2.absdiff(patch, prev[y0:y1, x0:x1]), axis=2) >= float(cfg.get("diff", 18))
    count, labels, stats, centers = cv2.connectedComponentsWithStats(mask, connectivity=8)
    options = []
    for i in range(1, count):
        x, y, w, h, area = stats[i]
        if not cfg.get("min_area", 8) <= area <= cfg.get("max_area", 900) or max(w, h) > 4 * min(w, h):
            continue
        center = centers[i] + (x0, y0)
        distance = float(np.linalg.norm(center - predicted))
        if distance > radius:
            continue
        moved = np.count_nonzero(motion[y:y + h, x:x + w] & (labels[y:y + h, x:x + w] == i)) / area
        if moved >= 0.08 or distance < min(18, radius * 0.25):
            options.append((distance + radius * (1 - moved) * 0.35, center))
    return min(options, key=lambda p: p[0])[1] if options else None


def _corners(gray: np.ndarray, foot: np.ndarray, radius: float) -> np.ndarray | None:
    x, y = foot
    x0, x1 = max(0, int(x - radius * 0.65)), min(DESIGN_W, int(x + radius * 0.65) + 1)
    y0, y1 = max(0, int(y - radius * 1.8)), min(DESIGN_H, int(y + radius * 0.12) + 1)
    if x1 - x0 < 5 or y1 - y0 < 5:
        return None
    corners = cv2.goodFeaturesToTrack(gray[y0:y1, x0:x1], maxCorners=36, qualityLevel=0.015,
                                      minDistance=4, blockSize=5)
    return corners + np.float32([x0, y0]) if corners is not None else None


def _player(prev: np.ndarray, gray: np.ndarray, foot: np.ndarray,
            radius: float) -> np.ndarray | None:
    points = _corners(prev, foot, radius)
    if points is None or len(points) < 3:
        return None
    params = {"winSize": (25, 25), "maxLevel": 3}
    found, status, err = cv2.calcOpticalFlowPyrLK(prev, gray, points, None, **params)
    if found is None:
        return None
    back, reverse, _ = cv2.calcOpticalFlowPyrLK(gray, prev, found, None, **params)
    if back is None:
        return None
    valid = (status.ravel() == 1) & (reverse.ravel() == 1) & (err.ravel() < 35)
    valid &= np.linalg.norm((back - points)[:, 0], axis=1) <= 1.6
    velocities = (found - points)[valid, 0]
    if len(velocities) < 3:
        return None
    velocity = np.median(velocities, axis=0)
    if np.linalg.norm(velocity) > radius or np.median(np.linalg.norm(velocities - velocity, axis=1)) > 7:
        return None
    result = foot + velocity
    return result if 0 <= result[0] < DESIGN_W and 0 <= result[1] < DESIGN_H else None


def follow(proj: Project, kind: str, name: str, seeds: list[list[float]], *,
           start: int | None = None, end: int | None = None, radius: float | None = None,
           hwaccel: str = "auto") -> Path:
    name = job_id(name)
    marks: dict[int, Point] = {}
    for f, x, y in seeds:
        if not math.isfinite(f) or int(f) != f or int(f) in marks or not (0 <= x < DESIGN_W and 0 <= y < DESIGN_H):
            raise ConfigError("seeds must give unique integer frames and points within 1920x1080 design space")
        marks[int(f)] = (float(x), float(y))
    if not marks:
        raise ConfigError("supply at least one --seed FRAME X Y from a gridded source frame")
    radius = radius if radius is not None else (65 if kind == "ball" else 48)
    if not math.isfinite(radius) or not 6 <= radius <= 500:
        raise ConfigError("tracking radius must be between 6 and 500 design pixels")
    src = open_source(str(proj.source), hwaccel)
    try:
        begin = min(marks) if start is None else start
        end = src.n - 1 if end is None else end
        if not 0 <= begin <= min(marks) <= max(marks) <= end < src.n:
            raise ConfigError(f"tracking range and seeds must be within frames 0–{src.n - 1}")
        points = {}
        cfg = {"hsv_lo": [0, 0, 170], "hsv_hi": [180, 70, 255], **proj.sport.get("ball", {}),
               **(proj.spec.get("tracking") or {}).get("ball", {})}
        old_frame, pos = None, None
        velocity = np.zeros(2)
        gap = 0
        for f in range(begin, end + 1):
            frame = src.design(f)
            if kind == "player":
                frame = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            if f in marks:
                pos, velocity, gap = np.array(marks[f]), np.zeros(2), 0
                next_pos = pos
            elif pos is None:
                next_pos = None
            elif kind == "ball":
                predicted = pos + velocity * (gap + 1)
                next_pos = _ball(frame, old_frame, predicted, radius * min(2, 1 + gap * 0.2), cfg)
                if next_pos is not None:
                    velocity = velocity * 0.25 + (next_pos - pos) / (gap + 1) * 0.75
                    pos, gap = next_pos, 0
                else:
                    gap += 1
                    if gap > 8:
                        pos = None
            else:
                pos = next_pos = _player(old_frame, frame, pos, radius)
            old_frame = frame
            points[f] = [round(float(v), 2) for v in next_pos] if next_pos is not None else None
        out = proj.path("tracks", f"{name}.json")
        _json(out, {"kind": kind, "fps": src.fps, "space": "source-design", "points": points})
        # A new observation pass makes any previously saved fit obsolete.
        proj.path("tracks", f"{name}.fit.json").unlink(missing_ok=True)
        return out
    finally:
        src.close()


class Track:
    def __init__(self, path: Path, fit_path: Path | None = None):
        if not path.is_file():
            raise ConfigError(f"missing track {path}: run `playbreak track` or provide frame-keyed points")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.kind = data.get("kind")
        self.points = {int(k): _point(p) for k, p in data.get("points", data).items() if p is not None}
        self.frames = sorted(self.points)
        self.fits = json.loads(fit_path.read_text(encoding="utf-8"))["flights"] if fit_path and fit_path.exists() else []

    @staticmethod
    def fitted(flight: dict, frame: float) -> Point:
        t = frame - flight["from"]
        return float(polyval(t, flight["x"])), float(polyval(t, flight["y"]))

    def at(self, frame: float, max_gap: int = 8) -> Point | None:
        for flight in reversed(self.fits):
            if flight["from"] <= frame <= flight["to"]:
                return self.fitted(flight, frame)
        i = bisect_left(self.frames, frame)
        if i < len(self.frames) and self.frames[i] == frame:
            return self.points[self.frames[i]]
        if not 0 < i < len(self.frames):
            return None
        a, b = self.frames[i - 1:i + 1]
        if b - a > max_gap:
            return None
        u = (frame - a) / (b - a)
        return tuple(x + (y - x) * u for x, y in zip(self.points[a], self.points[b]))

    def paths(self, start: float, end: float) -> list[list[Point]]:
        if end <= start:
            return []
        if self.fits:
            paths = []
            for flight in self.fits:
                lo, hi = max(start, flight["from"]), min(end, flight["to"])
                if lo < hi:
                    paths.append([self.fitted(flight, f) for f in np.linspace(lo, hi, min(160, max(2, math.ceil((hi - lo) * 2))))])
            return paths
        # Raw trails break at missing spans; do not draw a line through an occlusion.
        lo, hi = bisect_left(self.frames, start), bisect_left(self.frames, end)
        paths, previous = [[]], None
        for f in [start, *self.frames[lo:hi], end]:
            point = self.at(f)
            if point is None or (previous is not None and f - previous > 8):
                if paths[-1]:
                    paths.append([])
            if point is not None:
                paths[-1].append(point)
            previous = f
        return [p for p in paths if len(p) > 1]


def fit(proj: Project, name: str, contacts: list[int], *, start: int | None = None,
        end: int | None = None, degree: int = 2, max_error: float = 22.0) -> Path:
    name = job_id(name)
    raw = Track(proj.path("tracks", f"{name}.json"))
    if len(raw.frames) < 2 or not 1 <= degree <= 3 or not math.isfinite(max_error) or max_error <= 0:
        raise ConfigError("fit needs at least two measured points, degree 1–3 and positive --max-error")
    lo, hi = (raw.frames[0] if start is None else start), (raw.frames[-1] if end is None else end)
    if any(b <= a for a, b in zip(contacts, contacts[1:])):
        raise ConfigError("contacts must be strictly increasing frames")
    if lo >= hi or any(f < lo or f > hi for f in contacts):
        raise ConfigError("fit interval must be increasing and contain every contact")
    # A contact frame starts the next flight. Observed endpoints, not requested bounds,
    # define each curve; an unknown gap longer than eight frames ends it.
    cuts = [lo, *(f for f in contacts if lo < f < hi), hi + 1]
    flights = []
    for a, b in zip(cuts, cuts[1:]):
        observed = [f for f in raw.frames[bisect_left(raw.frames, a):bisect_left(raw.frames, b)]]
        if len(observed) < 2:
            raise ConfigError(f"flight {a}–{b - 1} needs at least two tracked points; add seeds or adjust contacts")
        groups = [[observed[0]]]
        for f in observed[1:]:
            if f - groups[-1][-1] > 8:
                groups.append([])
            groups[-1].append(f)
        for group in groups:
            if len(group) < 2:
                print(f"track fit: skipping isolated observation at frame {group[0]}", file=sys.stderr)
                continue
            frames = np.array(group)
            points = np.array([raw.points[f] for f in group])
            keep = np.ones(len(frames), dtype=bool)
            order = min(degree, len(frames) - 1)
            for _ in range(4):
                coefs = polyfit(frames[keep] - frames[0], points[keep], order)
                err = np.linalg.norm(polyval(frames - frames[0], coefs).T - points, axis=1)
                if np.max(err[keep]) <= max_error or np.count_nonzero(keep) <= order + 1:
                    break
                keep[np.argmax(np.where(keep, err, -1))] = False
            coefs = polyfit(frames[keep] - frames[0], points[keep], order)
            err = np.linalg.norm(polyval(frames[keep] - frames[0], coefs).T - points[keep], axis=1)
            flights.append({"from": int(frames[0]), "to": int(frames[-1]), "x": coefs[:, 0].tolist(),
                            "y": coefs[:, 1].tolist(), "points": int(np.count_nonzero(keep)),
                            "rejected": frames[~keep].tolist(),
                            "rms_px": round(float(np.sqrt(np.mean(err ** 2))), 2)})
    if not flights:
        raise ConfigError("no flight has two observations within the eight-frame continuity limit")
    return _json(proj.path("tracks", f"{name}.fit.json"), {"kind": "flight-fit", "flights": flights})
