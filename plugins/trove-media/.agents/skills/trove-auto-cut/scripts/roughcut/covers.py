"""Cover Studio: compare, preview and export covers from the reviewed cut or the user's own pictures.

Everything is drawn here from local files.  Nothing is generated or sent over a network.
A preview never replaces an exported cover, and all output stays inside ``JOB/covers``.
"""
from __future__ import annotations

import argparse
import colorsys
import math
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from . import color, decode, labels, scene_plan, storyboard
from . import color_math as cm
from .common import (
    Job,
    RoughCutError,
    ensure_within,
    job_from_args,
    read_json,
    sha256_file,
    utc_now,
    write_json,
)
from .fonts import Face, bold_for, can_draw, font_for
from .formats import HDR_TRANSFERS
from .metadata import _register_heif
from .photos import sharpness
from .picture import TITLE_BREAK, _draw_text, _length, _wrap, load_photo, title_font
from .scene_args import ASPECTS, STYLES
from .scene_args import add_cover as add_cover
from .timeline import items_by_id, load_timeline, main_track, media_index, shown_media

LONG_SIDE = {"landscape": 3840, "portrait": 3840, "square": 2160}
PREVIEW_SIDE = 1280
CELL_SIDE = 480
COLLAGE_PICTURES = 4  # used when the user names only one picture
COLLAGE_MOST = 5
IMAGE_FORMATS = ("JPEG", "MPO", "PNG", "WEBP", "TIFF", "HEIF")
IMAGE_MOST_BYTES = 200 * 1024 * 1024
IMAGE_MOST_PIXELS = 100_000_000
LIGHT_INK = (246, 244, 238)
DARK_INK = (30, 29, 33)
ACCENT = "#d9a441"
CONTRAST = 4.5


# ── pictures ─────────────────────────────────────────────────────────────────

def _covering(picture: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Shrunk, with its own shape, to the smallest size that still covers ``size``."""
    scale = max(size[0] / picture.width, size[1] / picture.height)
    if scale >= 1:
        return picture
    return picture.resize((max(1, round(picture.width * scale)), max(1, round(picture.height * scale))), Image.Resampling.LANCZOS)


def _frame(path: Path, info: dict, at: float, rotate: int, size: tuple[int, int]) -> np.ndarray:
    """One upright frame as recorded, float 0..1, decoded on hardware where there is some."""
    wide, tall = decode.display_size(info)
    shown = (tall, wide) if rotate % 180 == 90 else (wide, tall)
    scale = min(1.0, max(size[0] / shown[0], size[1] / shown[1]))
    wide, tall = max(2, round(wide * scale / 2) * 2), max(2, round(tall * scale / 2) * 2)
    matrix = cm.matrix_name((info.get("hdr") or {}).get("space"), int(info["size"][1]))
    command = ["ffmpeg", "-v", "error", "-nostdin", *decode.hwaccel_args(), "-ss", f"{at:.6f}", "-i", str(path),
               "-map", "0:v:0", "-frames:v", "1",
               "-vf", f"scale={wide}:{tall}:in_color_matrix={matrix}:flags=lanczos+accurate_rnd,format=rgb48le",
               "-f", "rawvideo", "pipe:1"]
    done = subprocess.run(command, check=False, capture_output=True)
    wanted = wide * tall * 6
    if done.returncode != 0 or len(done.stdout) < wanted:
        tail = done.stderr.decode("utf-8", "replace").strip().splitlines()[-2:]
        raise RoughCutError(f"could not read a frame of {path.name}: {' | '.join(tail) or 'no picture at that time'}")
    frame = np.frombuffer(done.stdout[:wanted], dtype="<u2").reshape(tall, wide, 3).astype(np.float32) / 65535
    return np.rot90(frame, k=-(rotate // 90)) if rotate else frame


def _to_image(frame: np.ndarray) -> Image.Image:
    return Image.fromarray(np.clip(frame * 255 + 0.5, 0, 255).astype(np.uint8))


def _grade(job: Job, job_doc: dict, media_doc: dict, entry: dict, shot: Optional[str]) -> tuple[Optional[Any], bool]:
    """``(cube, converts)`` of the film's colour step for this picture, when the step is on."""
    if not job.color_file.is_file() or not job.timeline_file.is_file():
        return None, False
    timeline = load_timeline(job.timeline_file, media=media_doc, places=storyboard._load_places(job))
    grader = color.load_grader(job, job_doc, media_doc, timeline)
    if grader is None:
        return None, False
    item = items_by_id(timeline).get(shot) or next(
        (i for i in main_track(timeline)["items"] if entry["id"] in shown_media(i)), None)
    spec = grader.spec(item, entry) if item else None
    baked = grader.cube(spec) if spec else None
    return (cm.read_cube(baked[0]), bool(spec.convert)) if baked else (None, False)


def _load_pick(job: Job, media_doc: dict, pick: dict, size: tuple[int, int]) -> tuple[Image.Image, Optional[float], list[str]]:
    job_doc = job.load()
    entry = media_index(media_doc).get(pick.get("media"))
    if entry is None or entry.get("kind") not in ("photo", "video"):
        raise RoughCutError(f"{pick.get('media')!r} is not a photo or video of this job")
    path = job.media_path(entry["path"], job_doc)
    if not path.is_file():
        raise RoughCutError(f"the source of {entry['id']} is missing")
    rotate = int(entry.get("rotate_fix") or 0) % 360
    cube, converts = _grade(job, job_doc, media_doc, entry, pick.get("shot"))
    if entry["kind"] == "photo":
        picture = load_photo(path, rotate)
        if cube is not None:
            picture = color._apply_cube_image(picture, cube)
        return _covering(picture, size), None, []
    info = decode.probe(path)
    last = max(0.0, float(info["duration"]) - 2 / float(info["rate"]))
    if pick.get("at") is not None:
        at = min(max(0.0, float(pick["at"])), last)
    else:
        start, length = float(pick.get("start") or 0), float(pick.get("seconds") or 0)
        times = [min(max(0.0, start + length * share), last) for share in ((0.25, 0.5, 0.75) if length else (0.0,))]
        at = max(times, key=lambda t: sharpness(_to_image(_frame(path, info, t, rotate, (640, 640))))) if len(times) > 1 else times[0]
    frame = _frame(path, info, at, rotate, size)
    notes = []
    transfer = (info.get("hdr") or {}).get("transfer")
    if transfer in HDR_TRANSFERS and not converts:
        frame = cm.to_rec709(transfer)(frame)
        notes.append(f"{entry['id']}: the HDR frame was converted to SDR")
    if cube is not None:
        frame = cm.lut_step(cube)(frame)
    elif (entry.get("color") or {}).get("profile") == "log":
        notes.append(f"{entry['id']}: log footage is shown as recorded; turn the colour step on to convert it")
    return _covering(_to_image(frame), size), round(at, 3), notes


def pick_image(job: Job, media_doc: dict, pick: dict, size: tuple[int, int]) -> Image.Image:
    """An upright RGB still of a planned pick (``media``, and for video ``start``/``seconds`` or ``at``).

    It keeps the source's shape and is as small as it can be while covering ``size``; it is never
    enlarged, so crop or fit it yourself.  The film's colour step applies when it is on.
    """
    return _load_pick(job, media_doc, pick, size)[0]


def _user_image(text: str) -> Path:
    """A local picture the user named.  No links, no formats that run or fetch anything."""
    if "://" in text:
        raise RoughCutError("--image takes a local file; download the picture first, nothing is fetched")
    path = Path(text).expanduser().resolve()
    if not path.is_file():
        raise RoughCutError(f"no picture at {path.name}")
    if path.stat().st_size > IMAGE_MOST_BYTES:
        raise RoughCutError(f"{path.name} is larger than {IMAGE_MOST_BYTES >> 20} MB")
    _register_heif()
    try:
        with Image.open(path) as image:
            kind, pixels = image.format, image.width * image.height
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise RoughCutError(f"{path.name} is not a picture that can be read") from exc
    if kind not in IMAGE_FORMATS:
        raise RoughCutError(f"{path.name} is {kind}; use JPEG, PNG, WEBP, TIFF or HEIF")
    if pixels > IMAGE_MOST_PIXELS:
        raise RoughCutError(f"{path.name} has more than {IMAGE_MOST_PIXELS // 1_000_000} megapixels")
    return path


# ── drawing ──────────────────────────────────────────────────────────────────

def _safe(size: tuple[int, int]) -> tuple[int, int, int, int]:
    """Where words may stand.  Portrait keeps clear of the buttons that phone apps draw."""
    width, height = size
    left, top, bottom = (0.07, 0.1, 0.16) if height > width else (0.06, 0.065, 0.065)
    return round(width * left), round(height * top), round(width * (1 - left)), round(height * (1 - bottom))


def _fill(picture: Image.Image, size: tuple[int, int], focus) -> tuple[Image.Image, dict]:
    """Fill ``size`` from the picture, keeping ``focus`` as near the middle as the edges allow."""
    scale = max(size[0] / picture.width, size[1] / picture.height)
    wide, tall = size[0] / scale, size[1] / scale
    left = min(max(focus[0] * picture.width - wide / 2, 0), max(0, picture.width - wide))
    top = min(max(focus[1] * picture.height - tall / 2, 0), max(0, picture.height - tall))
    box = (left, top, min(picture.width, left + wide), min(picture.height, top + tall))
    shown = picture.resize(size, Image.Resampling.LANCZOS, box=box)
    return shown, {
        "focus": [(focus[0] * picture.width - left) * scale, (focus[1] * picture.height - top) * scale],
        "crop": [round(box[0] / picture.width, 4), round(box[1] / picture.height, 4),
                 round(box[2] / picture.width, 4), round(box[3] / picture.height, 4)],
        "enlarged": round(scale, 2),
    }


def _shade(picture: Image.Image, stops: list[tuple[float, float]], colour=(0, 0, 0)) -> Image.Image:
    """Blend a colour down the picture; ``stops`` are ``(height share, strength)``."""
    ramp = np.interp(np.linspace(0, 1, 256), [s[0] for s in stops], [s[1] for s in stops])
    mask = Image.fromarray((ramp * 255).astype(np.uint8).reshape(256, 1)).resize(picture.size, Image.Resampling.BILINEAR)
    return Image.composite(Image.new("RGB", picture.size, colour), picture, mask)


def _vignette(picture: Image.Image, strength: float = 0.35) -> Image.Image:
    y, x = np.mgrid[-1:1:128j, -1:1:128j]
    edge = np.clip((np.hypot(x, y) - 0.6) / 0.8, 0, 1) * strength
    mask = Image.fromarray((edge * 255).astype(np.uint8)).resize(picture.size, Image.Resampling.BICUBIC)
    return Image.composite(Image.new("RGB", picture.size), picture, mask)


def _tone(accent: str, lightness: float, saturation: float = 0.45) -> tuple[int, int, int]:
    hue, _, full = colorsys.rgb_to_hls(*(part / 255 for part in labels.rgb(accent)))
    return tuple(round(part * 255) for part in colorsys.hls_to_rgb(hue, lightness, min(full, saturation)))


def _print(picture: Image.Image, border: int, degrees: float, canvas: Image.Image, centre: tuple[float, float]) -> None:
    """Lay a white-edged print with a soft shadow on the canvas."""
    card = ImageOps.expand(picture, border, (250, 248, 243)).convert("RGBA")
    card = ImageOps.expand(card, 2, (250, 248, 243, 0)).rotate(degrees, Image.Resampling.BICUBIC, expand=True)
    blur = max(2, border)
    shadow = Image.new("L", (card.width + blur * 6, card.height + blur * 6))
    shadow.paste(card.getchannel("A").point(lambda a: a * 2 // 5), (blur * 3, blur * 3))
    shadow = shadow.filter(ImageFilter.GaussianBlur(blur))
    left, top = round(centre[0] - card.width / 2), round(centre[1] - card.height / 2)
    canvas.paste((0, 0, 0), (left - blur * 3, top - blur * 3 + blur), shadow)
    canvas.paste(card, (left, top), card)


def _fit_print(picture: Image.Image, box: tuple[float, float, float, float], border: int, degrees: float,
               canvas: Image.Image) -> tuple[float, float, float, float]:
    """The whole picture as large as its box allows, turn and edge included.  Returns where it stands."""
    wide, tall = box[2] - box[0], box[3] - box[1]
    turn = math.radians(abs(degrees))
    ratio = picture.width / picture.height
    high = max(8.0, min((wide - 2 * border * (math.cos(turn) + math.sin(turn))) / (ratio * math.cos(turn) + math.sin(turn)),
                        (tall - 2 * border * (math.cos(turn) + math.sin(turn))) / (ratio * math.sin(turn) + math.cos(turn))))
    shown = picture.resize((max(8, int(high * ratio)), max(8, int(high))), Image.Resampling.LANCZOS)
    centre = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
    _print(shown, border, degrees, canvas, centre)
    return centre[0] - shown.width / 2, centre[1] - shown.height / 2, shown.width, shown.height


def _cells(box: tuple[int, int, int, int], count: int, gap: int, wide: bool) -> list[tuple[float, float, float, float]]:
    """One large place for the first picture and a grid beside or below it for the others."""
    left, top, right, bottom = box
    share = 0.5 if count == 2 or not wide and count > 3 else 0.6  # two rows of small prints need their height
    if wide:
        cut = left + (right - left) * share
        first, rest = (left, top, cut - gap / 2, bottom), (cut + gap / 2, top, right, bottom)
    else:
        cut = top + (bottom - top) * share
        first, rest = (left, top, right, cut - gap / 2), (left, cut + gap / 2, right, bottom)
    others = count - 1
    # Beside the first picture the others stack; below it they stand in a row; four make a square.
    columns, rows = (2, 2) if others == 4 else (1, others) if wide else (others, 1)
    w = (rest[2] - rest[0] - gap * (columns - 1)) / columns
    h = (rest[3] - rest[1] - gap * (rows - 1)) / rows
    return [first] + [(rest[0] + (n % columns) * (w + gap), rest[1] + (n // columns) * (h + gap),
                       rest[0] + (n % columns) * (w + gap) + w, rest[1] + (n // columns) * (h + gap) + h) for n in range(others)]


def _ground_drawing(size: tuple[int, int], accent: str) -> Image.Image:
    """An original drawn sky, sun and three rows of hills in the picture's colour."""
    width, height = size[0] * 2, size[1] * 2  # drawn twice as large, so the edges come out smooth
    canvas = _shade(Image.new("RGB", (width, height), _tone(accent, 0.88)), [(0, 0), (0.75, 1)], _tone(accent, 0.73, 0.6))
    draw = ImageDraw.Draw(canvas)
    radius = min(width, height) * 0.07
    x, y = width * 0.87, height * (0.07 if height > width else 0.14)
    draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=(250, 214, 150))
    for level, (base, rise, light, phase) in enumerate(((0.74, 0.085, 0.55, 0.7), (0.82, 0.065, 0.39, 2.9), (0.9, 0.05, 0.25, 4.6))):
        line = [(step * width / 120, height * (base - rise * (0.6 * math.sin(step / 120 * 7 + phase)
                                                             + 0.4 * math.sin(step / 120 * 17 + phase * 2 + level))))
                for step in range(121)]
        draw.polygon([(0, height), *line, (width, height)], fill=_tone(accent, light, 0.4))
    return canvas.resize(size, Image.Resampling.LANCZOS)


def _compose(style: str, pictures: list[Image.Image], size: tuple[int, int], focus, accent: str) -> tuple[Image.Image, dict]:
    """The clean cover, and where its words go and what it shows."""
    width, height = size
    short = min(size)
    safe = _safe(size)
    wide = width > height
    hero = pictures[0]
    if style in ("cinematic", "editorial"):
        canvas, shown = _fill(hero, size, focus)
        canvas = ImageEnhance.Color(ImageEnhance.Contrast(canvas).enhance(1.05)).enhance(1.06)
        if style == "cinematic":
            canvas = _shade(_vignette(canvas), [(0, 0), (0.45, 0), (0.72, 0.38), (1, 0.7)])
            place = dict(box=(safe[0], round(height * 0.5), safe[2], safe[3]), align="left" if wide else "center",
                         valign="bottom", ink="light", scale=0.13)
        else:
            canvas = _shade(canvas, [(0, 0.55), (0.3, 0.2), (0.45, 0), (0.75, 0), (1, 0.35)])
            inset, line = round(short * 0.028), max(1, round(short / 500))
            ImageDraw.Draw(canvas).rectangle((inset, inset, width - inset, height - inset), outline=LIGHT_INK, width=line)
            place = dict(box=(safe[0], safe[1], safe[2], round(height * 0.45)), align="center", valign="top",
                         ink="light", scale=0.165)
    elif style == "split":
        canvas = Image.new("RGB", size, _tone(accent, 0.13))
        edge = round(width * 0.4) if wide else round(height * 0.62)
        window = (edge, 0, width, height) if wide else (0, 0, width, edge)
        shown_picture, shown = _fill(hero, (window[2] - window[0], window[3] - window[1]), focus)
        canvas.paste(shown_picture, window[:2])
        shown["focus"] = [shown["focus"][0] + window[0], shown["focus"][1] + window[1]]
        bar = max(2, round(short / 160))
        ImageDraw.Draw(canvas).rectangle((edge - bar, 0, edge, height) if wide else (0, edge, width, edge + bar),
                                         fill=labels.rgb(accent))
        box = (safe[0], safe[1], edge - safe[0], safe[3]) if wide else (safe[0], edge + round(short * 0.035), safe[2], safe[3])
        place = dict(box=box, align="left" if wide else "center", valign="middle", ink="light", scale=0.11)
    elif style == "postcard":
        grain = np.random.default_rng(7).normal(0, 3.0, (height // 2 + 1, width // 2 + 1))
        paper = np.clip(np.array([236, 229, 214]) + grain[..., None], 0, 255).astype(np.uint8)
        canvas = Image.fromarray(paper).resize(size, Image.Resampling.BILINEAR)
        base = safe[3] - round(height * (0.2 if wide else 0.17))
        border = round(short * 0.022)
        x, y, w, h = _fit_print(hero, (safe[0], safe[1], safe[2], base), border, -1.2, canvas)
        shown = {"focus": [x + focus[0] * w, y + focus[1] * h], "crop": [0, 0, 1, 1], "enlarged": round(w / hero.width, 2)}
        place = dict(box=(safe[0], base + round(short * 0.02), safe[2], safe[3]), align="center", valign="middle",
                     ink="dark", scale=0.095)
    elif style == "collage":
        ground, _ = _fill(hero, size, focus)
        canvas = Image.blend(ground.filter(ImageFilter.GaussianBlur(short / 45)), Image.new("RGB", size, _tone(accent, 0.1)), 0.55)
        base = safe[3] - round(height * (0.2 if wide else 0.17))
        border, gap = round(short * 0.012), round(short * 0.02)
        shown = {}
        for number, (picture, cell) in enumerate(zip(pictures, _cells((safe[0], safe[1], safe[2], base), len(pictures), gap, wide))):
            cw, ch = cell[2] - cell[0], cell[3] - cell[1]
            # A print keeps a natural photo shape and loses at most the edges beyond it.
            ratio = min(max(cw / ch, 0.7), 1.6)
            ratio = min(max(ratio, picture.width / picture.height * 0.65), picture.width / picture.height * 1.55)
            cut, info = _fill(picture, (max(8, round(min(cw, ch * ratio))), max(8, round(min(ch, cw / ratio)))),
                              focus if number == 0 else (0.5, 0.45))
            degrees = (-1.8, 2.2, -2.4, 1.6, -1.2)[number]
            x, y, w, h = _fit_print(cut, cell, border, degrees, canvas)
            if number == 0:
                shown = {**info, "focus": [x + info["focus"][0] * w / cut.width, y + info["focus"][1] * h / cut.height]}
        place = dict(box=(safe[0], base + round(short * 0.02), safe[2], safe[3]), align="center", valign="middle",
                     ink="light", scale=0.105)
    else:  # illustrated
        canvas = _ground_drawing(size, accent)
        top = safe[1] + round(height * (0.24 if wide else 0.2))
        box = (round(width * 0.17), top, round(width * 0.83), safe[3]) if wide else (safe[0], top, safe[2], safe[3])
        border = round(short * 0.018)
        x, y, w, h = _fit_print(hero, box, border, 1.6, canvas)
        shown = {"focus": [x + focus[0] * w, y + focus[1] * h], "crop": [0, 0, 1, 1], "enlarged": round(w / hero.width, 2)}
        place = dict(box=(safe[0], safe[1], safe[2], top - round(short * 0.025)), align="center", valign="middle",
                     ink="dark", scale=0.11)
    return canvas, {**place, "safe": safe, **shown}


def _block(title: str, subtitle: str, points: int, width: int, fonts: Optional[dict], align: str, ink, accent: str,
           short: int) -> Optional[Image.Image]:
    """The words on their own layer, trimmed to what was drawn; None when a line cannot be wrapped small enough."""
    probe = ImageDraw.Draw(Image.new("L", (1, 1)))
    rows = []  # (line, font, outline, points)
    for text, size, bold, most in ((title, points, True, 3), (subtitle, max(round(points * 0.42), round(short * 0.032)), False, 3)):
        if not text:
            continue
        if fonts:
            font, outline = Face(text, size, fonts), 0
        else:
            font, outline = bold_for(text, size) if bold else (font_for(text, size), 0)
        lines = _wrap(probe, text, font, width)
        if len(lines) > most or any(_length(probe, line, font) > width for line in lines):
            return None
        rows += [(line, font, outline, size) for line in lines]
    gap = round(points * 0.42)
    height = sum(round(size * 1.3) for *_, size in rows) + gap + points
    layer = Image.new("RGBA", (width + points * 2, height + points), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    y = points // 2

    def left(length: float) -> float:
        return points + (0 if align == "left" else (width - length) / 2)

    for number, (line, font, outline, size) in enumerate(rows):
        if number and size != rows[number - 1][3]:
            bar, thick = round(points * 1.1), max(2, points // 14)
            x = left(bar)
            draw.rectangle((x, y + gap // 4, x + bar, y + gap // 4 + thick), fill=(*labels.rgb(accent), 255))
            y += gap
        style = dict(fill=(*ink, 255))
        if outline:
            style.update(stroke_width=outline, stroke_fill=(*ink, 255))
        _draw_text(draw, (left(_length(draw, line, font)), y), line, font, **style)
        y += round(size * (1.16 if size == points else 1.3))
    box = layer.getbbox()
    return layer.crop(box) if box else None


def _behind(size: tuple[int, int], bounds: tuple[int, int, int, int], valign: str, spread: int) -> Image.Image:
    """Where to shade for the words: from the near edge of the picture, or a wide soft pool in the middle."""
    width, height = size
    if valign == "middle":
        mask = Image.new("L", size)
        ImageDraw.Draw(mask).rounded_rectangle((bounds[0] - spread * 2, bounds[1] - spread * 2, bounds[2] + spread * 2,
                                                bounds[3] + spread * 2), radius=spread * 2, fill=255)
        return mask.filter(ImageFilter.GaussianBlur(spread * 0.8))
    rows = np.arange(height)
    past = rows - bounds[3] if valign == "top" else bounds[1] - rows
    share = np.clip(1 - past / (spread * 4), 0, 1)
    ramp = (share * share * (3 - 2 * share) * 255).astype(np.uint8)
    return Image.fromarray(ramp.reshape(height, 1)).resize((width, height), Image.Resampling.NEAREST)


def _typeset(clean: Image.Image, place: dict, title: str, subtitle: str, fonts: Optional[dict],
             accent: str) -> tuple[Image.Image, dict]:
    short = min(clean.size)
    left, top, right, bottom = place["box"]
    ink = LIGHT_INK if place["ink"] == "light" else DARK_INK
    if place["ink"] == "dark":
        accent = labels.against(accent, "#ece5d6", 3)
    points = round(short * place["scale"])
    while True:
        block = _block(title, subtitle, points, right - left, fonts, place["align"], ink, accent, short)
        if block and block.width <= right - left and block.height <= bottom - top:
            break
        if points <= short * 0.04:
            raise RoughCutError("the title and subtitle are too long for this layout; shorten them")
        points = round(points * 0.92)
    x = left if place["align"] == "left" else left + (right - left - block.width) // 2
    y = {"top": top, "middle": top + (bottom - top - block.height) // 2, "bottom": bottom - block.height}[place["valign"]]
    bounds = (x, y, x + block.width, y + block.height)

    # Words must read on any picture: shade behind them only as strongly as it takes.
    canvas, patch = clean.copy(), (0, 0, 0) if place["ink"] == "light" else (255, 255, 255)
    mask = _behind(clean.size, bounds, place["valign"], max(8, points))
    lit = float(labels.luminance(ink))
    strength = 0.0
    while True:
        behind = labels.luminance(np.asarray(canvas.crop(bounds).resize((160, 90), Image.Resampling.BOX)).reshape(-1, 3))
        worst = float(np.percentile(behind, 95 if place["ink"] == "light" else 5))
        ratio = (max(lit, worst) + 0.05) / (min(lit, worst) + 0.05)
        if ratio >= CONTRAST or strength >= 0.9:
            break
        strength += 0.1
        canvas = Image.composite(Image.new("RGB", clean.size, patch), clean, mask.point(lambda a, s=strength: round(a * s)))
    canvas.paste(block, (x, y), block)
    return canvas, {"text": list(bounds), "contrast": round(ratio, 2), "title_points": points}


def _guides(cover: Image.Image, place: dict, text: Optional[list[int]]) -> Image.Image:
    drawn = cover.copy()
    draw = ImageDraw.Draw(drawn)
    line = max(2, min(drawn.size) // 400)
    draw.rectangle(place["safe"], outline=(0, 220, 255), width=line)
    if text:
        draw.rectangle(tuple(text), outline=(255, 40, 200), width=line)
    x, y = place["focus"]
    arm = min(drawn.size) // 30
    draw.line((x - arm, y, x + arm, y), fill=(255, 230, 0), width=line)
    draw.line((x, y - arm, x, y + arm), fill=(255, 230, 0), width=line)
    return drawn


# ── files ────────────────────────────────────────────────────────────────────

def _target(job: Job, name: str) -> Path:
    """A place under ``JOB/covers``.  A folder that leads somewhere else is refused."""
    path = job.directory / "covers" / name
    for folder in (job.directory / "covers", path.parent):
        if folder.is_symlink():
            raise RoughCutError(f"{folder.name} in the job folder is a link; remove it before making covers")
        folder.mkdir(exist_ok=True)
    ensure_within(job.directory, path.parent)
    return path


def _save(job: Job, name: str, picture: Image.Image) -> str:
    """Write a picture whole or not at all, replacing a link rather than following it."""
    path = _target(job, name)
    options = {"quality": 95, "subsampling": 0, "optimize": True} if path.suffix == ".jpg" else {"compress_level": 6}
    handle, temporary = tempfile.mkstemp(prefix=".cover-", suffix=path.suffix, dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as out:
            picture.save(out, "JPEG" if path.suffix == ".jpg" else "PNG", **options)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return f"covers/{name}"


# ── the command ──────────────────────────────────────────────────────────────

def _size(aspect: str, side: int) -> tuple[int, int]:
    a, b = ASPECTS[aspect]
    scale = side / max(a, b)
    return round(a * scale / 2) * 2, round(b * scale / 2) * 2


def _pair(text: str) -> list[float]:
    try:
        x, y = (float(part) for part in text.split(","))
    except ValueError:
        x = y = -1.0
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise RoughCutError("--focus takes X,Y as shares of the picture, such as 0.5,0.4")
    return [x, y]


def _gather(job: Job, args) -> dict:
    """The film's words and the pictures that were asked for, or may be chosen."""
    photos, images = list(args.photo), [_user_image(text) for text in args.image]
    wanted = args.count if args.catalog else COLLAGE_PICTURES if args.style == "collage" else 1
    # The reviewed cut is needed as soon as one of its pictures can end up on the cover.
    needed = bool(photos) or not images or (args.style == "collage" and len(images) < 2)
    timeline, media, plan = {}, {"files": []}, None
    try:
        timeline, media, _, plan = scene_plan.context(job)
    except RoughCutError:
        if needed:
            raise
        if job.timeline_file.is_file():
            timeline = read_json(job.timeline_file)
    eligible: dict[str, dict] = {}
    for row in [*plan["intro"], *plan["outro"]] if plan else []:
        eligible.setdefault(row["media"], row)
    refused = [key for key in photos if key not in eligible]
    if refused:
        raise RoughCutError(f"{', '.join(refused)} cannot be used: a cover takes reviewed, kept pictures of the current cut. "
                            f"Eligible: {', '.join(eligible)}")
    chosen = [{"pick": dict(eligible[key])} for key in dict.fromkeys(photos)] + [{"image": path} for path in images]
    if args.catalog or not chosen or (args.style == "collage" and len(chosen) == 1):
        used = {one["pick"]["media"] for one in chosen if "pick" in one}
        for row in plan["intro"] if plan else []:
            if len(chosen) >= wanted:
                break
            if row["media"] not in used:
                chosen.append({"pick": dict(row)})
                used.add(row["media"])
    return {"timeline": timeline, "media": media, "plan": plan, "chosen": chosen}


def _load(job: Job, found: dict, one: dict, size: tuple[int, int], notes: list[str]) -> dict:
    """Read one chosen picture and record where it came from."""
    if "image" in one:
        path = one["image"]
        picture = _covering(load_photo(path), size)
        return {**one, "picture": picture, "label": path.name, "focus": [0.5, 0.45],
                "source": {"kind": "image", "name": path.name, "sha256": sha256_file(path)}}
    pick = one["pick"]
    picture, at, said = _load_pick(job, found["media"], pick, size)
    notes += [note for note in said if note not in notes]
    item = items_by_id(found["timeline"]).get(pick.get("shot")) or {}
    focus = item.get("focus") if item.get("media") == pick["media"] else None
    source = {"kind": "media", "media": pick["media"], "shot": pick.get("shot"), "signature": pick.get("signature")}
    if at is not None:
        source["at"] = at
    return {**one, "picture": picture, "label": pick["media"], "focus": list(focus or [0.5, 0.45]), "source": source}


def _accent(args, picture: Image.Image) -> str:
    return args.accent.lower() if args.accent else labels.accent_of([picture]) or ACCENT


def _catalog(job: Job, args, found: dict, words: tuple[str, str], fonts, aspect: str, notes: list[str]) -> dict:
    size = _size(aspect, CELL_SIDE)
    loaded = [_load(job, found, one, (CELL_SIDE * 2, CELL_SIDE * 2), notes) for one in found["chosen"][:args.count]]
    styles = [args.style] if args.style else list(STYLES)
    if len(loaded) < 2 and "collage" in styles:
        if args.style:
            raise RoughCutError("a collage needs at least two pictures")
        styles.remove("collage")
        notes.append("collage is left out because there is only one picture")
    label, gap = 30, 12
    sheet = Image.new("RGB", (gap + len(styles) * (size[0] + gap), gap + len(loaded) * (size[1] + label + gap)), (22, 22, 25))
    draw = ImageDraw.Draw(sheet)
    for row, one in enumerate(loaded):
        others = [other["picture"] for other in loaded if other is not one]
        for column, style in enumerate(styles):
            pictures = [one["picture"], *others][: COLLAGE_PICTURES if style == "collage" else 1]
            cover, place = _compose(style, pictures, size, one["focus"], _accent(args, one["picture"]))
            if not args.clean:
                cover, _ = _typeset(cover, place, *words, fonts, _accent(args, one["picture"]))
            x, y = gap + column * (size[0] + gap), gap + row * (size[1] + label + gap)
            sheet.paste(cover, (x, y))
            text = f"{one['label'][:28]}  {style}"
            draw.text((x, y + size[1] + 6), text, font=font_for(text, 18), fill=(220, 220, 224))
    output = _save(job, "catalog.jpg", sheet)
    return {"command": "cover", "ok": True, "output": output, "notes": notes, "styles": styles, "aspect": aspect,
            "candidates": [{**one["source"], "why": one.get("pick", {}).get("why", "your own picture")} for one in loaded]}


def run_cover(args: argparse.Namespace) -> dict:
    job = job_from_args(args)
    job.load()
    if args.catalog and (args.export or args.aspect == "all" or args.at is not None or args.focus):
        raise RoughCutError("--catalog compares pictures; choose one before --export, --aspect all, --at or --focus")
    if args.width is not None and not 320 <= args.width <= 7680:
        raise RoughCutError("--width must be between 320 and 7680")
    if not 1 <= args.count <= 12:
        raise RoughCutError("--count must be between 1 and 12")
    if args.accent and not (len(args.accent) == 7 and args.accent[0] == "#" and all(c in "0123456789abcdefABCDEF" for c in args.accent[1:])):
        raise RoughCutError("--accent takes #RRGGBB")
    focus = _pair(args.focus) if args.focus else None

    found = _gather(job, args)
    timeline = found["timeline"]
    most = args.count if args.catalog else COLLAGE_MOST if args.style == "collage" else 1
    if len(args.photo) + len(args.image) > most:
        raise RoughCutError(f"too many pictures: this takes {most}; use --style collage for up to {COLLAGE_MOST}")
    shape = timeline.get("size") or [16, 9]
    film = "portrait" if shape[1] > shape[0] else "square" if shape[1] == shape[0] else "landscape"
    notes: list[str] = []
    title = (args.title if args.title is not None else timeline.get("title") or "").strip()
    subtitle = (args.subtitle or "").strip()
    if TITLE_BREAK in title and not subtitle:
        title, subtitle = (part.strip() for part in title.split(TITLE_BREAK, 1))
    fonts = None
    if not args.clean:
        if not title:
            raise RoughCutError("give --title, or --clean for a cover without words")
        fonts = title_font(job, timeline.get("features") or {})
        if not fonts and not can_draw(title + subtitle):
            raise RoughCutError("no installed font can draw these words; choose one with 'storyboard fonts'")
    if found["plan"] is None:
        notes.append("this cover is not tied to a reviewed cut")
    if args.catalog:
        notes.append("choose with --photo ID and --style, then add --export")
        return _catalog(job, args, found, (title, subtitle), fonts, args.aspect or film, notes)

    style = args.style or "cinematic"
    if style == "collage" and len(found["chosen"]) < 2:
        raise RoughCutError("a collage needs at least two pictures")
    aspects = list(ASPECTS) if args.aspect == "all" else [args.aspect or film]
    sides = {a: args.width or (LONG_SIDE[a] if args.export else PREVIEW_SIDE) for a in aspects}
    largest = max(sides.values())
    hero = found["chosen"][0]
    if args.at is not None:
        row = hero.get("pick")
        if not row or row.get("kind") != "video":
            raise RoughCutError("--at needs a video of the cut as the first picture")
        if not row["start"] <= args.at <= row["start"] + row["seconds"]:
            raise RoughCutError(f"--at must be in the reviewed range {row['start']:.2f} to {row['start'] + row['seconds']:.2f} s")
        row["at"] = args.at
    loaded = [_load(job, found, one, (largest, largest), notes) for one in found["chosen"]]
    focus = focus or loaded[0]["focus"]
    accent = _accent(args, loaded[0]["picture"])
    pictures = [one["picture"] for one in loaded]

    record_path = _target(job, "cover.json") if args.export else None
    record = {"schema": 1, "aspects": {}}
    if record_path and record_path.is_file() and not record_path.is_symlink():
        try:
            old = read_json(record_path)
            record["aspects"] = dict(old.get("aspects") or {})
            record.update({k: old[k] for k in ("background", "background_aspect") if k in old})
        except (ValueError, AttributeError, TypeError):
            notes.append("the old cover.json could not be read and was replaced")

    files: list[str] = []
    main = None
    for aspect in sorted(aspects, key=lambda a: a != film):  # the film's own shape first
        size = _size(aspect, sides[aspect])
        clean, place = _compose(style, pictures, size, focus, accent)
        cover, text = (None, {}) if args.clean else _typeset(clean, place, title, subtitle, fonts, accent)
        if place["enlarged"] > 1.01:
            notes.append(f"{aspect}: the first picture is enlarged {place['enlarged']:g} times; check that it is sharp enough")
        if args.export:
            written = {"clean": _save(job, f"clean-{aspect}.png", clean)}
            files.append(written["clean"])
            if aspect == film or (main is None and not (job.directory / "covers" / "background-clean.png").is_file()):
                record["background"] = _save(job, "background-clean.png", clean)
                record["background_aspect"] = aspect
                files.append(record["background"])
            if cover is not None:
                written["file"] = _save(job, f"cover-{aspect}.{args.format}", cover)
                files.append(written["file"])
            output = written.get("file") or written["clean"]
            record["aspects"][aspect] = {
                **written, "size": list(size), "style": style, "title": "" if args.clean else title,
                "subtitle": "" if args.clean else subtitle, "accent": accent, "focus": [round(v, 4) for v in focus],
                "crop": place["crop"], "safe": list(place["safe"]), **text,
                "sources": [one["source"] for one in loaded[: COLLAGE_MOST if style == "collage" else 1]],
                "revision": found["plan"] and found["plan"]["revision"], "cut": found["plan"] and found["plan"]["cut"],
                "created": utc_now(),
            }
        else:
            name = f"preview/{'clean' if args.clean else 'cover'}-{aspect}-{style}.jpg"
            output = _save(job, name, clean if cover is None else cover)
            files.append(output)
        if args.guides:
            files.append(_save(job, f"preview/guides-{aspect}-{style}.jpg",
                               _guides(clean if cover is None else cover, place, text.get("text"))))
        main = main or output
    if args.export:
        write_json(record_path, record)
        files.append("covers/cover.json")
    else:
        notes.append("preview only; add --export to write the full-size cover")
    return {"command": "cover", "ok": True, "output": main, "notes": notes, "files": files, "style": style,
            "sources": [one["source"] for one in loaded]}
