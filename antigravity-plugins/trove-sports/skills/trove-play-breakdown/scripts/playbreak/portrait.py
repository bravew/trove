"""Shared contracts. All frame ranges are half-open and zero-based.

Evidence v1 uses a local JSON manifest. Source metadata includes sha256, width,
height, fps and frames. time.unit is frames or seconds with an explicit origin.
Court axes, origin, orientation and unit govern players and flight only. Image
ball and subject centres are native pixels. Each declared track names a JSON
array of timestamped rows. Only the ledger can identify a reviewed actor.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Protocol

import numpy as np
from PIL import Image

from .timeline import Segment


def sample(frame: int, fps: Fraction) -> int:
    """Nearest 48 kHz sample at an absolute boundary, ties to even."""
    return round(frame * 48000 / fps)


@dataclass(frozen=True)
class Frame:
    index: int
    segment: Segment
    local: int
    source: int
    fps: Fraction
    source_fps: Fraction

    @property
    def seconds(self) -> float:
        return float(self.source / self.source_fps)


@dataclass(frozen=True)
class Event:
    id: str
    possession: str
    order: int
    window: tuple[int, int]
    frame: int
    evidence: str
    actor: str | None  # Always None unless confirmed in the native footage.
    review: str
    consequence: str
    uncertainty: str


@dataclass(frozen=True)
class Observation:
    frame: int
    point: tuple[float, ...]  # Native pixels (ball, subjects) or metres (players, flight).
    quality: str


class Evidence(Protocol):
    events: dict[str, Event]
    players: tuple[str, ...]

    def point(self, track: str, frame: int, subject: str = '') -> tuple[float, ...] | None:
        """Current sample, interpolating only within an uninterrupted path."""
        ...

    def path(self, track: str, frame: int, subject: str = '') -> tuple[Observation, ...]:
        """The uninterrupted span containing frame, including its future samples."""
        ...


class Pane(Protocol):
    def draw(self, frame: Frame, native: np.ndarray, size: tuple[int, int]) -> Image.Image:
        """Compose an RGB frame from one native BGR decode at the given instant."""
        ...
