"""Titles as ready-made clips for the editor exports.

No editor reads another program's title.  Resolve shows a text generator from a
timeline file as missing media and leaves it out of an XML altogether.  So a
title is drawn by ``picture.py``, as in the preview, and exported as a clip: a
transparent ProRes 4444 file when it lies over the picture, an ordinary clip of
the film when it is a card of its own.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Callable, Optional

from PIL import Image

from . import labels
from .common import Job, RoughCutError, parse_rate
from .fonts import title_font_stamp
from .labelfilm import pictures
from .photos import BAKED_DIR, dissolve_handles
from .picture import TITLE_RENDERER, Segment, draw_title, frame_count, label_picture, label_state, render_segment, title_font, title_layer
from .preview import film_canvas, output_size
from .subtitles import with_subtitles
from .timeline import iter_items, main_track

CLIP_VERSION = 2  # raise it when the same title would give a different file
# The Mac's own encoder first; the other one works everywhere.
ENCODERS = (("prores_videotoolbox", "ayuv64le"), ("prores_ks", "yuva444p10le"))


def _write(runs: list, picture_of: Callable, size: tuple[int, int], rate: Fraction, out: Path, encoder: str, pixels: str) -> str:
    """Encode ``[state, times shown]`` rows and return what went wrong, or nothing."""
    command = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgba",
               "-s", f"{size[0]}x{size[1]}", "-r", f"{rate.numerator}/{rate.denominator}", "-i", "pipe:0",
               "-vf", f"scale=out_color_matrix=bt709:out_range=tv,format={pixels}",
               "-c:v", encoder, "-profile:v", "4444", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
               "-map_metadata", "-1", "-an", "-f", "mov", str(out)]
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=log)
        try:
            for state, times in runs:
                data = picture_of(state).tobytes()
                for _ in range(times):
                    process.stdin.write(data)
            process.stdin.close()
        except BrokenPipeError:
            pass
        process.wait()
        log.seek(0)
        text = log.read().decode("utf-8", "replace").strip().splitlines()
    wanted = sum(times for _, times in runs)
    if process.returncode == 0 and frame_count(out) == wanted:
        return ""
    return " | ".join(text[-3:]) or f"{encoder} did not write {wanted} frames"


def _over_picture(item: dict, size: tuple[int, int], rate: Fraction, raised: bool, folder: Path,
                  fonts: Optional[dict] = None, label: Optional[list[Path]] = None) -> Path:
    """A transparent clip of one title with its entrance and exit."""
    style = item.get("style", "plain")
    key = json.dumps([CLIP_VERSION, TITLE_RENDERER, item["text"], style, item["frames"], size, str(rate), raised,
                      *([title_font_stamp(fonts)] if fonts else []), *([label[0].parent.name] if label else [])])
    out = folder / f"{item['id']}-{hashlib.sha256(key.encode()).hexdigest()[:24]}.mov"
    if out.is_file():
        return out
    folder.mkdir(parents=True, exist_ok=True)
    art = None if label else draw_title(item["text"], size, over=True, style=style, raised=raised, fonts=fonts)
    runs: list[list] = []
    for frame in range(item["frames"]):
        state = label_state(item, frame, rate)
        if runs and runs[-1][0] == state:
            runs[-1][1] += 1
        else:
            runs.append([state, 1])
    clear = Image.new("RGBA", size, (0, 0, 0, 0))

    def picture_of(state) -> Image.Image:
        # Laid over nothing, so what is clear is also black and an editor that
        # expects either kind of transparency shows the same edge.
        return Image.alpha_composite(clear, label_picture(label, state) if label else title_layer(art, *state))

    partial = out.with_suffix(".part")
    problem = ""
    try:
        for encoder, pixels in ENCODERS if sys.platform == "darwin" else ENCODERS[1:]:
            problem = _write(runs, picture_of, size, rate, partial, encoder, pixels)
            if not problem:
                partial.replace(out)
                return out
    finally:
        partial.unlink(missing_ok=True)
    raise RoughCutError(f"could not write the title {item['id']}: {problem}")


def bake_titles(job: Job, timeline: dict, media: dict) -> dict[str, dict]:
    """``{item id: {"path", "head", "frames", "alpha"}}`` for ``export_otio.export_file``."""
    if not any(item["type"] == "title" for _, item in iter_items(timeline)):
        return {}
    drawn = labels.dress(with_subtitles(job, timeline, media))
    lines = [item for _, item in iter_items(drawn) if item.get("style") == "subtitle"]
    titles = [item for _, item in iter_items(drawn) if item["type"] == "title" and item.get("style") != "subtitle"]
    size, rate, folder = output_size(timeline, None), parse_rate(timeline["rate"]), job.directory / BAKED_DIR
    cards = {item["id"] for item in main_track(timeline)["items"]}
    canvas = None
    made = {}
    for item in titles:
        start, end = item["at"], item["at"] + item["frames"]
        if item["id"] in cards:
            canvas = canvas or film_canvas(job, timeline, media, size)[0]
            head, tail = dissolve_handles(timeline, item["id"])
            folder.mkdir(parents=True, exist_ok=True)
            path, _ = render_segment(canvas, Segment(start - head, head + item["frames"] + tail, item["id"]), folder, prefix=f"{item['id']}-")
            made[item["id"]] = {"path": str(path), "head": head, "frames": head + item["frames"] + tail, "alpha": False}
        else:
            raised = any(line["at"] < end and start < line["at"] + line["frames"] for line in lines)
            fonts = title_font(job, timeline.get("features") or {})
            label = pictures(job, item, size, tuple(timeline["size"]), rate, fonts) if item.get("look") else None
            path = _over_picture(item, size, rate, raised, folder, fonts, label)
            made[item["id"]] = {"path": str(path), "head": 0, "frames": item["frames"], "alpha": True}
    return made
