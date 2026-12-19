"""The only render clock. All times except raw PTS are seconds from first picture."""
from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction as F
from math import ceil


def seconds(text: str) -> F:
    if not re.fullmatch(r'(?:\d{2,}:[0-5]\d:[0-5]\d|\d+)(?:\.\d+)?', text):
        raise ValueError('expected nonnegative seconds or HH:MM:SS.ms')
    value = F(0)
    for part in text.split(':'):
        value = 60 * value + F(part)
    return value


@dataclass(frozen=True)
class Schedule:
    fps: F
    first: int
    stop: int
    indices: tuple[int, ...]  # output -> presented source index, including outside the effect
    normalized: bool

    @property
    def active(self) -> range:
        return range(self.first, self.stop)

    @property
    def duration(self) -> F:
        return len(self.indices) / self.fps

    def manifest(self, probe: dict) -> dict:
        used = set(self.indices)
        return dict(schemaVersion=2, fps=str(self.fps), first=self.first, stop=self.stop,
                    normalized=self.normalized, indices=list(self.indices),
                    pts=[probe['pts'][i] for i in self.indices], timeBase=probe['video']['time_base'],
                    rounding=str(self.duration - F(probe['duration'])),
                    dropped=sorted(set(range(len(probe['pts']))) - used),
                    repeated=[i for i in range(1, len(self.indices)) if self.indices[i-1] == self.indices[i]])


def reference(clock: Schedule, time: F | None) -> int:
    """The scene-lock reference slot: the requested time, else the middle of the window."""
    if time is None:
        return (clock.first + clock.stop) // 2
    return min(clock.active, key=lambda i: abs(F(i) / clock.fps - time))


def preview_points(clock: Schedule, time: F | None) -> list[int]:
    """Mid-entrance, entrance settled, the reference, exit start and mid-exit."""
    last = clock.stop - 1
    span = last - clock.first
    points = {clock.first + round(span * f) for f in (0.08, 0.25, 0.75, 0.92)} | {reference(clock, time)}
    return sorted(points)


def schedule(probe: dict, start: F, end: F, target: F | None = None) -> Schedule:
    duration = F(probe['duration'])
    if not 0 <= start <= end <= duration:
        raise ValueError(f'expected 0 <= start <= end <= {duration}')
    pts = probe['pts']
    if target is None:
        if not probe['fps']:
            raise ValueError('variable or ambiguous cadence: supply --normalize-fps NUM/DEN')
        fps = F(probe['fps'])
        first, stop = ceil(start * fps), min(len(pts), int(end * fps) + 1)
        indices = tuple(range(len(pts)))
    else:
        fps = target
        if not 0 < fps <= 1000 or ceil(duration * fps) > 10_000_000:
            raise ValueError('normalization grid too large or invalid; shorten the clip or lower fps')
        tick = F(probe['video']['time_base'])
        starts = [(p - pts[0]) * tick for p in pts]
        indices = tuple(bisect_right(starts, i / fps) - 1 for i in range(ceil(duration * fps)))
        eligible = [i for i, src in enumerate(indices) if start <= i / fps <= end and start <= starts[src] <= end]
        if not eligible or eligible[-1] - eligible[0] + 1 != len(eligible):
            raise ValueError('empty or discontinuous normalized window')
        first, stop = eligible[0], eligible[-1] + 1
    if first >= stop:
        raise ValueError('interval contains no frame start')
    return Schedule(fps, first, stop, indices, target is not None)
