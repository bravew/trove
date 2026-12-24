"""Timecoded contact sheets, drawn with Pillow.

Some ffmpeg builds have no ``drawtext``, and file names are untrusted text, so
no label ever passes through an ffmpeg filter.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import color_probe, decode
from .common import Job, RoughCutError, job_from_args
from .metadata import PROXY_EXTENSIONS
from .timeline import load_media, media_index

CELL = (320, 180)
LABEL_H = 20
HEADER_H = 26
COLUMNS = 4
PAGE_ROWS = 6
FLAG_COLOUR = (255, 96, 64)


@dataclass
class Strip:
    """The pictures of one clip or photo set, kept together on a sheet."""

    media_id: str
    title: str
    cells: list[tuple[str, Image.Image, Optional[str]]] = field(default_factory=list)  # label, picture, flag


def clock_label(seconds: float) -> str:
    whole = max(0.0, seconds)
    minutes, rest = divmod(whole, 60)
    hours, minutes = divmod(int(minutes), 60)
    return f"{hours}:{minutes:02d}:{rest:05.2f}"


def _font(size: int):
    return ImageFont.load_default(size=size)


def _clip_text(draw: ImageDraw.ImageDraw, text: str, font, width: int) -> str:
    if draw.textlength(text, font=font) <= width:
        return text
    while text and draw.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text + "…"


def to_image(frame: np.ndarray, rotate: int = 0) -> Image.Image:
    image = Image.fromarray(frame)
    return image.rotate(-rotate, expand=True) if rotate else image


def layout(strips: list[Strip], columns: int = COLUMNS, page_rows: int = PAGE_ROWS) -> list[list[tuple[Strip, int, int, bool]]]:
    """Pack clips onto pages as ``(strip, first_cell, last_cell, continued)``.

    Short clips share a page.  A clip only breaks across pages when it is
    longer than the space of a whole page.
    """
    pages: list[list[tuple[Strip, int, int, bool]]] = [[]]
    used = 0
    for strip in strips:
        total = len(strip.cells)
        rows = max(1, -(-total // columns))
        if used and used + rows > page_rows:
            pages.append([])
            used = 0
        position = 0
        while position < total:
            if used >= page_rows:
                pages.append([])
                used = 0
            take = min(total - position, (page_rows - used) * columns)
            pages[-1].append((strip, position, position + take, position > 0))
            used += max(1, -(-take // columns))
            position += take
    return [page for page in pages if page]


def draw_page(page: list[tuple[Strip, int, int, bool]], columns: int = COLUMNS) -> Image.Image:
    height = sum(HEADER_H + (CELL[1] + LABEL_H) * max(1, -(-(end - start) // columns)) for _, start, end, _ in page)
    canvas = Image.new("RGB", (CELL[0] * columns, height), (18, 18, 20))
    draw = ImageDraw.Draw(canvas)
    small, large = _font(13), _font(15)
    y = 0
    for strip, start, end, continued in page:
        draw.rectangle([0, y, canvas.width, y + HEADER_H - 1], fill=(44, 46, 54))
        title = f"{strip.media_id}  {strip.title}" + ("  (continued)" if continued else "")
        draw.text((8, y + 4), _clip_text(draw, title, large, canvas.width - 16), font=large, fill=(240, 240, 240))
        y += HEADER_H
        for index, (label, picture, flag) in enumerate(strip.cells[start:end]):
            row, column = divmod(index, columns)
            x0, y0 = column * CELL[0], y + row * (CELL[1] + LABEL_H)
            thumb = picture.copy()
            thumb.thumbnail(CELL)
            canvas.paste(thumb, (x0 + (CELL[0] - thumb.width) // 2, y0 + (CELL[1] - thumb.height) // 2))
            colour = FLAG_COLOUR if flag else (205, 205, 210)
            if flag:
                draw.rectangle([x0 + 1, y0 + 1, x0 + CELL[0] - 2, y0 + CELL[1] - 2], outline=FLAG_COLOUR, width=3)
            text = f"{label}  {flag}" if flag else label
            draw.text((x0 + 6, y0 + CELL[1] + 2), _clip_text(draw, text, small, CELL[0] - 12), font=small, fill=colour)
        y += (CELL[1] + LABEL_H) * max(1, -(-(end - start) // columns))
    return canvas


def write_sheets(strips: list[Strip], out_dir: Path, prefix: str, columns: int = COLUMNS) -> dict[str, list[tuple[str, int, int]]]:
    """Write pages and return ``media id -> [(file, first_cell, last_cell)]``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob(f"{prefix}-[0-9][0-9][0-9].jpg"):
        old.unlink()
    where: dict[str, list[tuple[str, int, int]]] = {}
    for number, page in enumerate(layout(strips, columns), start=1):
        name = f"{prefix}-{number:03d}.jpg"
        draw_page(page, columns).save(out_dir / name, quality=88)
        for strip, start, end, _ in page:
            where.setdefault(strip.media_id, []).append((f"sheets/{name}", start, end))
    return where


def picture_source(job: Job, entry: dict, job_doc: Optional[dict] = None) -> Path:
    """The cheapest file that shows this clip: camera proxy, own proxy, original."""
    if entry.get("proxy"):
        candidate = job.media_path(entry["proxy"], job_doc)
        if candidate.is_file():
            return candidate
    own = job.proxies_dir / f"{entry['id']}.mp4"
    if own.is_file():
        return own
    return job.media_path(entry["path"], job_doc)


def same_picture(preview: Path, original: Path) -> bool:
    """Does the camera's preview carry the same tones as its original?

    Its colour tag cannot answer this: a DJI preview of a log clip is tagged
    Rec.709 and is still flat.  One frame of each settles it.
    """
    pictures = []
    for path in (preview, original):
        info = decode.probe(path)
        at = float(info["duration"]) / 2
        size = (32, 18)
        frame = next((f for _, f in decode.read_frames(path, size, start=at, duration=1.0)), None)
        if frame is None:
            return True
        pictures.append(frame.astype(np.float32) / 255)
    return float(np.abs(pictures[0] - pictures[1]).mean()) < 0.05


def viewing_filters(entry: dict, source: Path, original: Path, lut: Optional[str]) -> tuple[tuple[str, ...], Optional[str]]:
    """Filters that make this file readable, and the note to print."""
    profile = (entry.get("color") or {}).get("profile", "unknown")
    if profile in ("log", "hdr") and source.suffix.lower() in PROXY_EXTENSIONS and not same_picture(source, original):
        return (), "camera preview, already converted"
    plan = color_probe.viewing_plan(profile, lut)
    return ((plan["filter"],) if plan["filter"] else ()), plan["note"]


def run_sheet_command(args) -> dict:
    job = job_from_args(args)
    job_doc = job.load()
    entries = media_index(load_media(job.media_file))
    entry = entries.get(args.media_id)
    if entry is None:
        raise RoughCutError(f"no media with id {args.media_id!r}")
    if entry["kind"] != "video":
        raise RoughCutError(f"{args.media_id} is {entry['kind']}; sheets are for video")
    lut = str(color_probe.require_lut(args.lut)) if args.lut else job_doc.get("viewing_lut")
    original = job.media_path(entry["path"], job_doc)
    source = picture_source(job, entry, job_doc)
    info = decode.probe(source)
    length = float(info["duration"])
    start = max(0.0, args.start or 0.0)
    end = min(length, args.end if args.end is not None else length)
    if end <= start:
        raise RoughCutError(f"the range {start} to {end} s is empty; {args.media_id} is {length:.2f} s long")
    columns = max(1, min(8, args.columns))
    fps = args.fps or min(float(info["rate"]), columns * PAGE_ROWS / (end - start))
    if fps * (end - start) > 600:
        raise RoughCutError("that is more than 600 pictures; shorten the range or lower --fps")
    filters, note = viewing_filters(entry, source, original, lut)
    strip = Strip(entry["id"], f"{entry['path']}  {clock_label(start)} to {clock_label(end)}" + (f"  [{note}]" if note else ""))
    size = decode.fit(decode.display_size(info), CELL[0])
    step, following = 1.0 / fps, start
    for when, frame in decode.read_frames(source, size, filters=filters, start=start, duration=end - start):
        if when + 1e-6 < following:
            continue
        following = max(following + step, when + step / 2)
        strip.cells.append((clock_label(when), to_image(frame, int(entry.get("rotate_fix") or 0)), None))
    prefix = f"{entry['id']}-{int(start * 1000):07d}-{int(end * 1000):07d}"
    where = write_sheets([strip], job.sheets_dir, prefix, columns)
    return {
        "command": "sheet", "ok": True, "media": entry["id"], "pictures": len(strip.cells),
        "sheets": [name for name, _, _ in where.get(entry["id"], [])], "view": note or "as recorded",
    }
