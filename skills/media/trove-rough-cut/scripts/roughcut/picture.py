"""Flatten the visible picture into segments and render each one once.

A segment is a run of frames that shows the same thing: one shot, one dissolve
or one gap.  Every segment has an exact frame count and the same encoder
settings, so trove-ffmpeg joins them without encoding again.
"""
from __future__ import annotations

import functools
import hashlib
import json
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Iterator, Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from . import decode
from .common import Job, RoughCutError, frames_to_seconds, parse_fraction, parse_rate
from .fonts import font_for
from .metadata import _register_heif
from .sheets import picture_source, viewing_filters
from .timeline import main_track, visible_tracks

RENDERER = 1  # raise it when the same input would give a different picture
WORKERS = 3


@dataclass(frozen=True)
class Segment:
    """``frames`` programme frames from ``start`` showing ``a``, or a dissolve from ``a`` to ``b``."""

    start: int
    frames: int
    a: Optional[str]
    b: Optional[str] = None
    fade_start: int = 0
    fade_frames: int = 0
    texts: tuple[str, ...] = ()

    @property
    def end(self) -> int:
        return self.start + self.frames


def _track_spans(track: dict, *, base: bool) -> tuple[list[tuple], list[tuple]]:
    """``(picture spans, text spans)`` of one track, with dissolves centred on their cut."""
    pictures: list[tuple] = []
    texts: list[tuple] = []
    previous = None
    for item in track.get("items", []):
        if item["type"] == "title" and not base:
            texts.append((item["at"], item["at"] + item["frames"], item["id"]))
            continue
        start, end = item["at"], item["at"] + item["frames"]
        transition = item.get("transition") or {}
        length = transition.get("frames", 0) if transition.get("kind") == "dissolve" else 0
        if length and previous and previous["at"] + previous["frames"] == start:
            before = length // 2
            last = pictures[-1]
            pictures[-1] = (last[0], start - before, *last[2:])
            pictures.append((start - before, start - before + length, previous["id"], item["id"], start - before, length))
            start = start - before + length
        pictures.append((start, end, item["id"], None, 0, 0))
        previous = item
    return [span for span in pictures if span[1] > span[0]], texts


def flatten(timeline: dict, first: int = 0, last: Optional[int] = None) -> list[Segment]:
    """What the viewer sees, frame by frame, as the fewest possible segments.

    Later tracks cover earlier ones.  A title on an upper track is drawn over
    the picture; on the main track it is a card of its own.
    """
    base = main_track(timeline)
    layers = []
    text_spans: list[tuple] = []
    for track in visible_tracks(timeline, "video"):
        pictures, texts = _track_spans(track, base=track is base)
        layers.append(pictures)
        text_spans += texts
    end = max([span[1] for layer in layers for span in layer] + [span[1] for span in text_spans] + [0])
    last = end if last is None else min(last, end)
    edges = {first, last}
    for span in [s for layer in layers for s in layer] + text_spans:
        edges.update(edge for edge in span[:2] if first < edge < last)
    ordered = sorted(edges)
    segments: list[Segment] = []
    for start, stop in zip(ordered, ordered[1:]):
        shown = next((s for layer in reversed(layers) for s in layer if s[0] <= start < s[1]), None)
        texts = tuple(s[2] for s in text_spans if s[0] <= start < s[1])
        what = (shown[2], shown[3], shown[4], shown[5], texts) if shown else (None, None, 0, 0, texts)
        previous = segments[-1] if segments else None
        if previous and (previous.a, previous.b, previous.fade_start, previous.fade_frames, previous.texts) == what:
            segments[-1] = Segment(previous.start, previous.frames + stop - start, *what)
        else:
            segments.append(Segment(start, stop - start, *what))
    return segments


# ── pictures in planar 4:2:0 ─────────────────────────────────────────────────

def rgb_to_yuv(image: Image.Image) -> np.ndarray:
    """BT.709 limited range, planar 4:2:0, in the layout ffmpeg calls yuv420p."""
    rgb = np.asarray(image.convert("RGB"), dtype=np.float32) / 255
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    height, width = y.shape

    def half(plane: np.ndarray) -> np.ndarray:
        return plane.reshape(height // 2, 2, width // 2, 2).mean(axis=(1, 3))

    u, v = half((b - y) / 1.8556), half((r - y) / 1.5748)
    planes = [(16 + 219 * y).ravel(), (128 + 224 * u).ravel(), (128 + 224 * v).ravel()]
    return np.concatenate(planes).round().clip(0, 255).astype(np.uint8)


def mix(a: np.ndarray, b: np.ndarray, weight: float) -> np.ndarray:
    share = round(weight * 256)
    return ((a.astype(np.uint16) * (256 - share) + b.astype(np.uint16) * share + 128) >> 8).astype(np.uint8)


def load_photo(path: Path, rotate: int = 0) -> Image.Image:
    _register_heif()
    try:
        with Image.open(path) as image:
            picture = ImageOps.exif_transpose(image).convert("RGB")
    except (OSError, ValueError) as exc:
        raise RoughCutError(f"could not read the photo {Path(path).name}: {exc}") from exc
    return picture.rotate(-rotate, expand=True) if rotate else picture


def photo_board(photo: Image.Image, size: tuple[int, int], margin: float = 1.0) -> Image.Image:
    """The photo filling the frame, or whole on a blurred copy when its shape differs a lot."""
    size = round(size[0] * margin), round(size[1] * margin)
    loss = min(photo.width / photo.height, size[0] / size[1]) / max(photo.width / photo.height, size[0] / size[1])
    if loss >= 0.72:
        return ImageOps.fit(photo, size, Image.Resampling.LANCZOS)
    small = ImageOps.fit(photo, (max(2, size[0] // 8), max(2, size[1] // 8)), Image.Resampling.BILINEAR)
    small = small.filter(ImageFilter.GaussianBlur(max(2, size[1] // 200))).point(lambda value: int(value * 0.6))
    board = small.resize(size, Image.Resampling.BICUBIC)
    whole = ImageOps.contain(photo, size, Image.Resampling.LANCZOS)
    board.paste(whole, ((size[0] - whole.width) // 2, (size[1] - whole.height) // 2))
    return board


MOVE_ZOOM = 1.12


def move_box(move: str, progress: float, board: tuple[int, int]) -> tuple[float, float, float, float]:
    """The part of the board in view.  ``progress`` runs from 0 to 1 with a soft start and stop."""
    eased = progress * progress * (3 - 2 * progress)
    zoom, x, y = MOVE_ZOOM, 0.5, 0.5
    if move == "push-in":
        zoom = 1 + (MOVE_ZOOM - 1) * eased
    elif move == "push-out":
        zoom = MOVE_ZOOM - (MOVE_ZOOM - 1) * eased
    elif move in ("pan-left", "pan-right"):
        x = eased if move == "pan-right" else 1 - eased
    elif move in ("pan-up", "pan-down"):
        y = eased if move == "pan-down" else 1 - eased
    else:
        zoom = 1.0
    width, height = board[0] / zoom, board[1] / zoom
    left, top = (board[0] - width) * x, (board[1] - height) * y
    return left, top, left + width, top + height


def photo_frames(path: Path, size: tuple[int, int], item: dict, first: int, count: int, rotate: int = 0,
                 picture: Optional[Image.Image] = None) -> Iterator[np.ndarray]:
    photo = picture if picture is not None else load_photo(path, rotate)
    move = item.get("move") or "none"
    if move == "none":
        still = rgb_to_yuv(photo_board(photo, size))
        for _ in range(count):
            yield still
        return
    board = photo_board(photo, size, MOVE_ZOOM)
    last = max(1, item["frames"] - 1)
    for index in range(first, first + count):
        box = move_box(move, min(1.0, max(0.0, index / last)), board.size)
        yield rgb_to_yuv(board.resize(size, Image.Resampling.BICUBIC, box=box))


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int) -> list[str]:
    lines: list[str] = []
    # Chinese and Japanese have no spaces, so those texts wrap by character.
    spaced = " " in text or text.isascii()
    parts = text.split() if spaced else list(text)
    for part in parts:
        trial = (f"{lines[-1]} {part}" if spaced else lines[-1] + part) if lines else part
        if lines and draw.textlength(trial, font=font) <= width:
            lines[-1] = trial
        else:
            lines.append(part)
    return lines


def draw_title(text: str, size: tuple[int, int], *, over: bool) -> Image.Image:
    """A plain title: centred on a card, or low on the picture with a soft shadow."""
    width, height = size
    canvas = Image.new("RGBA", size, (0, 0, 0, 0) if over else (12, 12, 14, 255))
    draw = ImageDraw.Draw(canvas)
    points = round(min(width, height) * (0.06 if over else 0.085))
    while True:
        font = font_for(text, points)
        lines = _wrap(draw, text, font, round(width * 0.8))
        step = round(points * 1.3)
        if points <= 12 or (step * len(lines) <= height * 0.7 and max(draw.textlength(l, font=font) for l in lines) <= width * 0.9):
            break
        points = round(points * 0.9)
    top = round(height * 0.88) - step * len(lines) if over else (height - step * len(lines)) // 2
    if over:
        shadow = Image.new("RGBA", size, (0, 0, 0, 0))
        shadow_draw = ImageDraw.Draw(shadow)
        for index, line in enumerate(lines):
            x = (width - shadow_draw.textlength(line, font=font)) / 2
            shadow_draw.text((x, top + index * step), line, font=font, fill=(0, 0, 0, 220), stroke_width=max(1, points // 16), stroke_fill=(0, 0, 0, 220))
        canvas = shadow.filter(ImageFilter.GaussianBlur(points / 14))
        draw = ImageDraw.Draw(canvas)
    for index, line in enumerate(lines):
        x = (width - draw.textlength(line, font=font)) / 2
        draw.text((x, top + index * step), line, font=font, fill=(245, 245, 245, 255))
    return canvas


# ── rendering ────────────────────────────────────────────────────────────────

@dataclass
class Canvas:
    """Everything needed to render one timeline at one size."""

    job: Job
    job_doc: dict
    media: dict[str, dict]
    items: dict[str, dict]
    rate: Fraction
    size: tuple[int, int]
    encoder: tuple[str, ...]
    originals: bool = False
    grade: Optional[object] = None  # (item, entry, source) -> (filters, note); set by the colour step
    photo_grade: Optional[object] = None  # (item, entry, path) -> graded picture; set by the colour step
    looks: dict[str, list[str]] = field(default_factory=dict)  # note -> media ids

    @property
    def notes(self) -> list[str]:
        """One line for each way of showing colour, not one for each clip."""
        return [f"{', '.join(sorted(ids))}: {note}" for note, ids in list(self.looks.items())]

    def source(self, entry: dict) -> Path:
        original = self.job.media_path(entry["path"], self.job_doc)
        graded = self.grade is not None and getattr(self.grade, "needs_original", None) is not None and self.grade.needs_original(entry)
        path = original if self.originals or graded else picture_source(self.job, entry, self.job_doc)
        if not path.is_file():
            raise RoughCutError(f"{entry['id']} is missing: {entry['path']}")
        return path

    def look(self, item: dict, entry: dict, source: Path) -> tuple[str, ...]:
        if self.grade is not None:
            filters, note = self.grade(item, entry, source)
        else:
            filters, note = _viewing(self.job, self.job_doc, entry, source)
        if note:
            ids = self.looks.setdefault(note, [])
            if entry["id"] not in ids:
                ids.append(entry["id"])
        return filters


def _viewing(job: Job, job_doc: dict, entry: dict, source: Path) -> tuple[tuple[str, ...], Optional[str]]:
    return _viewing_cached(
        json.dumps(entry.get("color") or {}, sort_keys=True), str(source),
        str(job.media_path(entry["path"], job_doc)), job_doc.get("viewing_lut"),
    )


@functools.lru_cache(maxsize=1024)
def _viewing_cached(color: str, source: str, original: str, lut: Optional[str]):
    return viewing_filters({"color": json.loads(color)}, Path(source), Path(original), lut)


# Every segment must carry the same tags, or the engine refuses to join them.
_TAGS = "setsar=1,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"

_TURNS = {90: ("transpose=1",), 180: ("hflip", "vflip"), 270: ("transpose=2",)}


def clip_chain(canvas: Canvas, item: dict, entry: dict, source: Path, first: int) -> tuple[list[str], str]:
    """Input options and filters that put programme frame ``first`` of an item at time 0.

    Reading starts half a source frame early, so a frame that begins on the In
    point is never lost to rounding.  Every output frame then shows the newest
    source frame that has started, with a quarter frame of tolerance for jitter.
    """
    rate = canvas.rate
    info = decode.probe(source)
    start = parse_fraction(item.get("in") or "0/1") + frames_to_seconds(first, rate)
    lead = 0
    if start < 0:  # a dissolve that needs picture from before the file starts
        lead = -int(start * rate // 1)
        start += frames_to_seconds(lead, rate)
        start = max(start, Fraction(0))
    # A dissolve may run past the end of the file.  Its last frame then stands still.
    start = min(start, max(Fraction(0), parse_fraction(entry["duration"]) - 2 / Fraction(info["rate"])))
    source_frame = 1 / Fraction(info["rate"])
    seek = max(Fraction(0), start - source_frame / 2)
    width, height = canvas.size
    chain = [
        f"setpts=PTS-{float(start - seek + source_frame / 4):.9f}/TB",
        f"fps={rate.numerator}/{rate.denominator}:start_time=0:round=up",
        *_TURNS.get(int(entry.get("rotate_fix") or 0) % 360, ()),
        *canvas.look(item, entry, source),
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=bicubic"
        ":out_color_matrix=bt709:out_range=tv",
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
        "format=yuv420p",
        f"tpad=start={lead}:start_mode=clone:stop=-1:stop_mode=clone",
        _TAGS,
    ]
    return [*decode.hwaccel_args(), "-ss", f"{float(seek):.6f}", "-i", str(source)], ",".join(chain)


def _raw_frames(command: list[str], frame_bytes: int, count: int, name: str) -> Iterator[np.ndarray]:
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=log)
        try:
            for _ in range(count):
                data = process.stdout.read(frame_bytes)
                if len(data) < frame_bytes:
                    process.wait()
                    log.seek(0)
                    tail = log.read().decode("utf-8", "replace").strip().splitlines()[-3:]
                    raise RoughCutError(f"could not read {name}: {' | '.join(tail) or 'it ended early'}")
                yield np.frombuffer(data, dtype=np.uint8)
        finally:
            process.kill()
            process.wait()


def item_frames(canvas: Canvas, item_id: Optional[str], start: int, count: int) -> Iterator[np.ndarray]:
    """Frames of one item for a programme range that may reach past its edges."""
    width, height = canvas.size
    if item_id is None:
        black = rgb_to_yuv(Image.new("RGB", canvas.size))
        for _ in range(count):
            yield black
        return
    item = canvas.items[item_id]
    first = start - item["at"]
    if item["type"] == "title":
        card = rgb_to_yuv(draw_title(item["text"], canvas.size, over=False))
        for _ in range(count):
            yield card
        return
    entry = canvas.media[item["media"]]
    if item["type"] == "photo":
        path = canvas.job.media_path(entry["path"], canvas.job_doc)
        graded = canvas.photo_grade(item, entry, path) if canvas.photo_grade is not None else None
        yield from photo_frames(path, canvas.size, item, first, count, int(entry.get("rotate_fix") or 0), graded)
        return
    source = canvas.source(entry)
    options, chain = clip_chain(canvas, item, entry, source, first)
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", *options, "-map", "0:v:0", "-vf", chain,
               "-frames:v", str(count), "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"]
    yield from _raw_frames(command, width * height * 3 // 2, count, entry["path"])


def _output_args(canvas: Canvas, out: Path) -> list[str]:
    rate = canvas.rate
    scale = rate.numerator if rate.numerator >= 10000 else rate.numerator * 1000
    return [*canvas.encoder, "-bf", "0", "-g", str(max(1, round(rate) * 2)), "-pix_fmt", "yuv420p",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
            "-video_track_timescale", str(scale), "-an", "-map_metadata", "-1", "-f", "mp4", str(out)]


def _encode(canvas: Canvas, frames: Iterator[np.ndarray], out: Path) -> None:
    width, height = canvas.size
    rate = canvas.rate
    command = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p",
               "-s", f"{width}x{height}", "-r", f"{rate.numerator}/{rate.denominator}",
               "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
               "-i", "pipe:0", "-vf", _TAGS, *_output_args(canvas, out)]
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=log)
        try:
            for frame in frames:
                process.stdin.write(frame.tobytes())
        except BrokenPipeError:
            pass
        finally:
            try:
                process.stdin.close()
            except BrokenPipeError:
                pass
            process.wait()
        if process.returncode != 0:
            log.seek(0)
            tail = log.read().decode("utf-8", "replace").strip().splitlines()[-3:]
            raise RoughCutError(f"encoding the preview failed: {' | '.join(tail)}")


def _composite(canvas: Canvas, segment: Segment) -> Iterator[np.ndarray]:
    shown = item_frames(canvas, segment.a, segment.start, segment.frames)
    if segment.b is not None:
        incoming = item_frames(canvas, segment.b, segment.start, segment.frames)
        offset = segment.start - segment.fade_start

        def blended(a_frames, b_frames):
            for index, (a, b) in enumerate(zip(a_frames, b_frames)):
                yield mix(a, b, (offset + index + 0.5) / segment.fade_frames)

        shown = blended(shown, incoming)
    if not segment.texts:
        yield from shown
        return
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    for text_id in segment.texts:
        layer = Image.alpha_composite(layer, draw_title(canvas.items[text_id]["text"], canvas.size, over=True))
    alpha = np.asarray(layer.getchannel("A"), dtype=np.float32) / 255
    height, width = alpha.shape
    small = alpha.reshape(height // 2, 2, width // 2, 2).mean(axis=(1, 3)).ravel()
    weight = np.concatenate([alpha.ravel(), small, small])
    colour = rgb_to_yuv(layer.convert("RGB")).astype(np.float32) * weight
    keep = 1 - weight
    for frame in shown:
        yield (frame * keep + colour).round().astype(np.uint8)


def frame_count(path: Path) -> int:
    completed = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries", "stream=nb_read_packets",
         "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    text = completed.stdout.strip().strip(",")
    return int(text) if text.isdigit() else -1


def _key(canvas: Canvas, segment: Segment) -> str:
    """Everything that decides the picture.  A moved but unchanged shot keeps its key."""
    parts: list = [RENDERER, segment.frames, canvas.size, str(canvas.rate), canvas.encoder]
    for item_id in (segment.a, segment.b):
        if item_id is None:
            parts.append(None)
            continue
        item = canvas.items[item_id]
        part = {k: item.get(k) for k in ("type", "in", "text", "treatment", "move", "layout")}
        part["first"] = segment.start - item["at"]
        if item["type"] == "photo":
            part["length"] = item["frames"]
        if item.get("media"):
            entry = canvas.media[item["media"]]
            source = canvas.job.media_path(entry["path"], canvas.job_doc) if entry["kind"] == "photo" else canvas.source(entry)
            stat = source.stat()
            part["source"] = [str(source), stat.st_size, stat.st_mtime_ns, entry.get("rotate_fix")]
            if entry["kind"] == "video":
                part["look"] = list(canvas.look(item, entry, source))
            elif canvas.grade is not None and canvas.photo_grade is not None:
                part["look"] = canvas.grade.key(item, entry)
        parts.append(part)
    parts.append([segment.start - segment.fade_start, segment.fade_frames] if segment.b else None)
    parts.append([canvas.items[i]["text"] for i in segment.texts])
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:24]


def render_segment(canvas: Canvas, segment: Segment, folder: Path) -> tuple[Path, bool]:
    """Render one segment unless the same picture is already on disk.  Returns (path, was cached)."""
    out = folder / f"{_key(canvas, segment)}.mp4"
    if out.is_file():
        return out, True
    partial = out.with_suffix(f".{segment.start}.part")
    item = canvas.items.get(segment.a) if segment.a else None
    plain = item is not None and segment.b is None and not segment.texts and item["type"] in ("clip", "broll", "map")
    try:
        if plain:
            entry = canvas.media[item["media"]]
            options, chain = clip_chain(canvas, item, entry, canvas.source(entry), segment.start - item["at"])
            decode.run_ffmpeg([*options, "-map", "0:v:0", "-vf", chain, "-frames:v", str(segment.frames),
                               "-fps_mode", "passthrough", *_output_args(canvas, partial)], f"rendering {item['id']}")
        else:
            _encode(canvas, _composite(canvas, segment), partial)
        count = frame_count(partial)
        if count != segment.frames:
            name = segment.a or "a gap"
            raise RoughCutError(f"{name} rendered {count} frames instead of {segment.frames}; its source may be damaged there")
        partial.replace(out)
    finally:
        partial.unlink(missing_ok=True)
    return out, False


def render_all(canvas: Canvas, segments: list[Segment], folder: Path, progress=None) -> tuple[list[Path], int]:
    """Render every segment in order.  Returns the files and how many were reused."""
    folder.mkdir(parents=True, exist_ok=True)
    done = 0
    files: list[Path] = []
    reused = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        for path, cached in pool.map(lambda s: render_segment(canvas, s, folder), segments):
            files.append(path)
            reused += cached
            done += 1
            if progress:
                progress(done, len(segments))
    return files, reused


def held_frames(canvas: Canvas, segments: list[Segment]) -> list[str]:
    """Places where a file has too little picture, so a frame stands still."""
    notes = []
    for segment in segments:
        for item_id in filter(None, (segment.a, segment.b)):
            item = canvas.items[item_id]
            if item["type"] not in ("clip", "broll", "map"):
                continue
            entry = canvas.media[item["media"]]
            start = parse_fraction(item["in"]) + frames_to_seconds(segment.start - item["at"], canvas.rate)
            end = start + frames_to_seconds(segment.frames, canvas.rate)
            short = max(-start, end - parse_fraction(entry["duration"]))
            if short > Fraction(3, 2) / canvas.rate:
                notes.append(
                    f"{item_id}: the file has no picture for {float(short):.2f} s of the "
                    f"{'dissolve' if segment.b else 'shot'}, so a frame stands still there"
                )
    return notes
