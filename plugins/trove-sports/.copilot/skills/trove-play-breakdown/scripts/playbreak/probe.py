"""Frame inspection on the design grid and native-source zooms."""
from __future__ import annotations

import math
import sys
from collections.abc import Iterable
from pathlib import Path

import cv2
from PIL import Image, ImageDraw, ImageFont

from .config import DESIGN_H, DESIGN_W, ConfigError, Project, coach_size
from .enhance import Enhancer, Window
from .media import FrameSource, MediaInfo, pick_hwaccel


def open_source(path: str, hwaccel: str = "auto") -> FrameSource:
    src = FrameSource(path, pick_hwaccel(hwaccel))
    try:
        src.frame(0)
    except ConfigError:
        src.close()
        if not src.hw or hwaccel != "auto":
            raise
        print(f"Hardware decode ({src.hw}) failed on this input; using software decode.", file=sys.stderr)
        src = FrameSource(path)
        try:
            src.frame(0)
        except ConfigError:
            src.close()
            raise
    return src


def preview_size(size: tuple[int, int], long_side: int = 1280) -> tuple[int, int]:
    """A smaller even size with the same aspect, for previews of any delivery size."""
    w, h = size
    k = min(1.0, long_side / max(w, h))
    return max(2, round(w * k / 2) * 2), max(2, round(h * k / 2) * 2)


def parse_size(value: str, *, portrait: bool = False, horizontal: bool = False) -> tuple[int, int]:
    if portrait:
        return coach_size(value, "horizontal" if horizontal else "portrait")
    presets = {"4k": (3840, 2160), "2160p": (3840, 2160), "1080p": (1920, 1080),
               "720p": (1280, 720), "540p": (960, 540)}
    key = value.lower()
    if key in presets:
        return presets[key]
    try:
        w, h = map(int, key.split("x"))
    except ValueError as exc:
        raise ConfigError(f"bad size {value!r}: use 4k, 1080p, 720p or even WxH (16:9)") from exc
    if min(w, h) < 90 or max(w, h) > 7680 or w % 2 or h % 2 or w * 9 != h * 16:
        raise ConfigError(f"bad size {value!r}: use even 16:9 dimensions from 160x90 through 7680x4320")
    return w, h


def frame_times(info: MediaInfo, start: float = 0.0, end: float | None = None,
                step: float | None = None, samples: int = 12) -> list[float]:
    if not all(math.isfinite(x) for x in (start, end if end is not None else 0, step if step is not None else 1)):
        raise ConfigError("inspection times must be finite")
    last = max(0.0, (info.frames - 1) / info.fps)
    end = min(last, last if end is None else end)
    if end < start or start < 0 or (step is not None and step <= 0) or not 1 <= samples <= 120:
        raise ConfigError("choose a source interval within the video, a positive step and 1-120 samples")
    if step is not None:
        count = math.floor((end - start) / step + 1e-7) + 1
        if count > 120:
            raise ConfigError("over 120 tiles; narrow the source interval or increase --step")
        return [start + i * step for i in range(count)]
    count = min(samples, max(1, round((end - start) * info.fps) + 1))
    return [start + i * (end - start) / max(count - 1, 1) for i in range(count)]


def image_from_bgr(frame) -> Image.Image:
    return Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))


def contact_sheet(tiles: Iterable[tuple[Image.Image, str]], path: Path, *,
                  columns: int = 4, tile_width: int = 384) -> Path:
    if not 1 <= columns <= 12:
        raise ConfigError("columns must be between 1 and 12")
    thumbs = []
    for image, label in tiles:
        image = image.convert("RGB")
        image.thumbnail((tile_width, round(tile_width * image.height / image.width)), Image.Resampling.LANCZOS)
        thumbs.append((image, label))
    if not thumbs:
        raise ConfigError("nothing to put on the contact sheet")
    columns = min(len(thumbs), columns)
    gap, footer = 8, 26
    row_h = max(im.height for im, _ in thumbs) + footer + gap
    sheet = Image.new("RGB", (columns * (tile_width + gap) + gap, math.ceil(len(thumbs) / columns) * row_h + gap), "#101929")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=15)
    for i, (im, label) in enumerate(thumbs):
        x, y = gap + i % columns * (tile_width + gap), gap + i // columns * row_h
        sheet.paste(im, (x + (tile_width - im.width) // 2, y))
        # The segment's preview PNG remains available even for long labels.
        while label and draw.textlength(label, font=font) > tile_width - 12:
            label = label[:-4] + "…" if not label.endswith("…") else label[:-2] + "…"
        draw.text((x + 4, y + row_h - footer - 2), label, fill="#EAF0FF", font=font)
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(path, quality=90)
    return path


def _grid(image: Image.Image, spacing: int) -> Image.Image:
    if not 40 <= spacing <= 480:
        raise ConfigError("grid spacing must be between 40 and 480 design pixels")
    draw = ImageDraw.Draw(image, "RGBA")
    font = ImageFont.load_default(size=16)
    for x in range(0, DESIGN_W, spacing):
        draw.line((x, 0, x, DESIGN_H), fill=(40, 225, 255, 140), width=1)
    for y in range(0, DESIGN_H, spacing):
        draw.line((0, y, DESIGN_W, y), fill=(40, 225, 255, 140), width=1)
        for x in range(0, DESIGN_W, spacing):
            label = f"{x},{y}" if spacing >= 100 else str(x) if y == 0 else str(y) if x == 0 else "+"
            draw.text((x + 3, y + 3), label, font=font, fill="white", stroke_width=2, stroke_fill="#101929")
    return image


def inspect(proj: Project, mode: str, *, start: float = 0.0, end: float | None = None,
            step: float | None = None, at: list[float] | None = None,
            center: tuple[float, float] = (960.0, 540.0), zoom: float = 2.0,
            samples: int = 12, columns: int = 4, spacing: int = 120,
            hwaccel: str = "auto") -> list[Path]:
    if mode == "zoom" and (not math.isfinite(zoom) or not all(math.isfinite(v) for v in center) or not 1 <= zoom <= 30):
        raise ConfigError("zoom needs a finite design centre and zoom between 1 and 30")
    src = open_source(str(proj.source), hwaccel)
    try:
        info = src.info
        times = at if at else [start] if mode == "grid" else frame_times(info, start, end, step, samples)
        if len(times) > 120 or any(not math.isfinite(t) or not 0 <= t < info.duration for t in times):
            raise ConfigError("choose at most 120 inspection times within the video")
        if mode == "grid":
            paths = []
            for f in dict.fromkeys(min(info.frames - 1, round(t * info.fps)) for t in times):
                path = proj.path("probe", f"grid-{f:06d}.png")
                _grid(image_from_bgr(src.design(f)), spacing).save(path)
                paths.append(path)
            return paths
        view = Window.of(*center, zoom if mode == "zoom" else 1)
        enhancer = Enhancer(proj.spec.get("enhance"), info.fit, 0.5)

        def tiles() -> Iterable[tuple[Image.Image, str]]:
            for t in times:
                image = image_from_bgr(enhancer.render(src, t, view, 960, 540))
                yield image, f"{t:08.3f}s  /  source frame {round(t * info.fps)}"

        return [contact_sheet(tiles(), proj.path("probe", f"{mode}.jpg"), columns=columns)]
    finally:
        src.close()
