"""Native, full-bleed crops. A pane's own image is also its clipping boundary."""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

from .portrait import Frame, Pane
from .probe import open_source
from .timeline import Segment


@dataclass(frozen=True)
class Crop:
    left: int
    top: int
    width: int
    height: int
    size: tuple[int, int]

    @classmethod
    def cover(cls, native: np.ndarray, size: tuple[int, int], center: tuple[float, float] | None = None,
              zoom: float = 1) -> Crop:
        h, w = native.shape[:2]
        x, y = center or (w / 2, h / 2)
        ratio = min(w / size[0], h / size[1]) / max(1, zoom)
        cw, ch = (max(1, round(d * ratio)) for d in size)
        return cls(min(w - cw, max(0, round(x - cw / 2))), min(h - ch, max(0, round(y - ch / 2))), cw, ch, size)

    def point(self, x: float, y: float) -> tuple[float, float]:
        return ((x - self.left) * self.size[0] / self.width, (y - self.top) * self.size[1] / self.height)

    def image(self, native: np.ndarray) -> Image.Image:
        roi = native[self.top:self.top + self.height, self.left:self.left + self.width]
        mode = cv2.INTER_AREA if self.width > self.size[0] else cv2.INTER_CUBIC
        return Image.fromarray(cv2.cvtColor(cv2.resize(roi, self.size, interpolation=mode), cv2.COLOR_BGR2RGB))


class StackedRenderer:
    def __init__(self, source: str, segs: list[Segment], size: tuple[int, int], hwaccel: str,
                 frames: tuple[Frame, ...], pane: Pane):
        self.src = open_source(source, hwaccel)
        self.src.strict = True
        self.src.keep = 2
        self.segs, self.size, self.frames, self.pane = segs, size, frames, pane
        self.operations = {seg.id: [] for seg in segs}

    def frame(self, t: float, transitions: bool = True) -> Image.Image:
        frame = self.frames[round(t * self.frames[0].fps)]
        return self.pane.draw(frame, self.src.frame(frame.source), self.size)

    def close(self) -> None:
        self.src.close()
