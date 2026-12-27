"""Make a new clip from footage: a freeze frame, another speed, or a closer view.

The result is ordinary media inside the job folder, so the storyboard, the
preview and every export treat it like any other clip.  The footage itself is
never changed.  The new clip keeps the size, rate, bit depth and colour of its
source, so it is graded together with the shots around it.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterator, Optional

import numpy as np
from PIL import Image

from . import decode
from .common import RoughCutError, frac_str, frames_to_seconds, job_from_args, parse_fraction, round_frames, write_json
from .formats import Space, clip_rate
from .layout import find_media, typed_seconds
from .timeline import load_media, new_id, validate_media

RENDERER = 1  # raise it when the same recipe would give another picture
MAX_ZOOM = 4.0
SPEEDS = (Fraction(1, 4), Fraction(32))
DEFAULT_HOLD_S = 2.0
_TURNS = {90: ["transpose=1"], 180: ["hflip", "vflip"], 270: ["transpose=2"]}


# ── reading the request ──────────────────────────────────────────────────────

def parse_zoom(text: Any) -> tuple[float, float]:
    """``1.4``, or ``1:1.4`` to move from the whole picture to a closer view."""
    try:
        parts = [float(part) for part in str(text).split(":")]
    except ValueError:
        parts = []
    if len(parts) not in (1, 2) or not all(1 <= part <= MAX_ZOOM for part in parts):
        raise RoughCutError(f"--zoom {text!r}: write 1.4, or 1:1.4 to move closer; from 1 to {MAX_ZOOM:g}")
    return parts[0], parts[-1]


def parse_focus(text: Any) -> tuple[float, float]:
    try:
        x, y = (float(part) for part in str(text).split(","))
    except ValueError:
        x = y = -1.0
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise RoughCutError(f"--focus {text!r}: write X,Y as shares of the picture from its top left, such as 0.6,0.4")
    return x, y


def recipe_of(entry: dict, args: Any) -> dict:
    """What to make, in exact numbers."""
    rate = clip_rate(entry)
    duration = parse_fraction(entry["duration"])
    zoom = parse_zoom(args.zoom) if args.zoom else (1.0, 1.0)
    focus = parse_focus(args.focus) if args.focus else (0.5, 0.5)
    if args.focus and zoom == (1.0, 1.0):
        raise RoughCutError("--focus needs --zoom")

    def when(text: Any, name: str) -> Fraction:
        try:
            return typed_seconds(text, rate)
        except ValueError as exc:
            raise RoughCutError(f"{name} {text!r}: {exc}") from exc

    if args.freeze is not None:
        if args.start or args.end or args.speed:
            raise RoughCutError("--freeze holds one picture, so it takes --hold instead of --from, --to or --speed")
        at = when(args.freeze, "--freeze")
        frames = round_frames(when(args.hold or DEFAULT_HOLD_S, "--hold"), rate)
        if not 0 <= at < duration:
            raise RoughCutError(f"--freeze {float(at):.2f} is outside {entry['id']}, which is {float(duration):.2f} s long")
        if frames < 1:
            raise RoughCutError("--hold is shorter than one frame")
        return {"kind": "freeze", "in": frac_str(at), "frames": frames, "zoom": zoom, "focus": focus}
    if args.hold:
        raise RoughCutError("--hold needs --freeze")
    try:
        speed = Fraction(str(args.speed or 1)).limit_denominator(1000)
    except (ValueError, ZeroDivisionError) as exc:
        raise RoughCutError(f"--speed {args.speed!r} is not a number") from exc
    if not SPEEDS[0] <= speed <= SPEEDS[1]:
        raise RoughCutError(f"--speed must be from {float(SPEEDS[0]):g} to {float(SPEEDS[1]):g}")
    if speed == 1 and zoom == (1.0, 1.0):
        raise RoughCutError("nothing to make: give --freeze, --speed or --zoom")
    start = when(args.start or "0", "--from")
    end = when(args.end, "--to") if args.end else duration
    if end > duration + Fraction(1, 100):
        raise RoughCutError(f"--to {float(end):.2f} is past the end of {entry['id']} ({float(duration):.2f} s)")
    end = min(end, duration)
    frames = round_frames((end - start) / speed, rate)
    if start < 0 or frames < 1:
        raise RoughCutError("--to must be after --from")
    return {"kind": "speed" if speed != 1 else "crop", "in": frac_str(start), "out": frac_str(end), "speed": frac_str(speed),
            "frames": frames, "zoom": zoom, "focus": focus}


# ── the picture ──────────────────────────────────────────────────────────────

def view(zoom: float, focus: tuple[float, float], size: tuple[int, int]) -> tuple[float, float, float, float]:
    """The box in view.  It stays inside the picture, however near the edge the subject is."""
    half = 0.5 / zoom
    x, y = (min(1 - half, max(half, at)) for at in focus)
    return (x - half) * size[0], (y - half) * size[1], (x + half) * size[0], (y + half) * size[1]


def _closer(frames: Iterator[np.ndarray], count: int, size: tuple[int, int], recipe: dict, space: Space) -> Iterator[np.ndarray]:
    """Planar frames cut to a view that moves smoothly from one zoom to the other."""
    width, height = size
    shapes = ((height, width), (height // 2, width // 2), (height // 2, width // 2))
    top = 256 * (1 if space.depth == 8 else 4) - 1
    first, last = recipe["zoom"]
    for index, frame in enumerate(frames):
        share = index / max(1, count - 1)
        box = view(first + (last - first) * share * share * (3 - 2 * share), recipe["focus"], size)
        parts, offset = [], 0
        for number, (rows, columns) in enumerate(shapes):
            plane = Image.fromarray(frame[offset:offset + rows * columns].reshape(rows, columns).astype(np.float32))
            offset += rows * columns
            shown = box if number == 0 else tuple(edge / 2 for edge in box)
            shown = (max(0.0, shown[0]), max(0.0, shown[1]), min(float(columns), shown[2]), min(float(rows), shown[3]))
            parts.append(np.asarray(plane.resize((columns, rows), Image.Resampling.BICUBIC, box=shown)).ravel())
        yield np.concatenate(parts).round().clip(0, top).astype(frame.dtype)


def _render(source: Path, entry: dict, recipe: dict, out: Path) -> tuple[tuple[int, int], Optional[str]]:
    from .picture import _raw_frames, frame_values  # the renderer's own frame reader

    info = decode.probe(source)
    hdr = info.get("hdr") or {}
    rate, count = clip_rate(entry), recipe["frames"]
    turn = int(entry.get("rotate_fix") or 0) % 360
    size = decode.display_size(info)
    size = (size[1], size[0]) if turn % 180 else size
    size = (size[0] // 2 * 2, size[1] // 2 * 2)
    codec = "hevc" if info.get("codec") == "hevc" or (hdr.get("bit_depth") or 8) > 8 else "h264"
    encoder, depth = decode.film_encoder(codec, 10 if (hdr.get("bit_depth") or 8) > 8 else 8, size)
    space = Space(depth)
    start = parse_fraction(recipe["in"])
    speed = parse_fraction(recipe.get("speed") or "1/1")
    fps = f"{rate.numerator}/{rate.denominator}"
    seek = max(Fraction(0), start - 1 / rate / 2)
    early = float(start - seek + 1 / rate / 4)
    note = None
    if recipe["kind"] == "freeze":
        timing = [f"setpts=PTS-{early:.9f}/TB", "trim=start_frame=0:end_frame=1", f"loop=loop=-1:size=1:start=0,setpts=N/({fps})/TB"]
    elif speed < 1:
        # In-between pictures come from the motion; that filter works in 8-bit.
        note = "new frames were made from the motion in 8-bit" if depth > 8 else "new frames were made from the motion"
        timing = [f"setpts=(PTS-{early:.9f}/TB)/{float(speed):.9f}", "format=yuv420p",
                  f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1", f"fps={fps}:start_time=0:round=near"]
    else:
        timing = [f"setpts=(PTS-{early:.9f}/TB)/{float(speed):.9f}", f"fps={fps}:start_time=0:round=up"]
    chain = ",".join([*timing, *_TURNS.get(turn, []), f"scale={size[0]}:{size[1]}", f"format={space.planar}",
                      "tpad=stop=-1:stop_mode=clone"])
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", *decode.hwaccel_args(), "-ss", f"{float(seek):.6f}",
               "-i", str(source), "-map", "0:v:0", "-vf", chain, "-frames:v", str(count), "-fps_mode", "passthrough",
               "-f", "rawvideo", "pipe:1"]
    frames = _raw_frames(command, size[0] * size[1] * 3 // 2, count, entry["path"], frame_values(space)[1])
    if recipe["zoom"] != (1.0, 1.0):
        frames = _closer(frames, count, size, recipe, space)
    megabits = max(20, round(2 * (info.get("bit_rate") or 0) / 1e6))
    names = {"-colorspace": hdr.get("space"), "-color_primaries": hdr.get("primaries"), "-color_trc": hdr.get("transfer")}
    tags = [part for flag, value in names.items() if value and value != "unknown" for part in (flag, value)]
    with tempfile.TemporaryDirectory(dir=out.parent) as temporary:
        sound = []
        if recipe["kind"] == "crop" and info.get("has_audio"):
            wav = Path(temporary) / "sound.wav"
            decode.write_wav(wav, decode.read_sound(source, float(start), float(frames_to_seconds(count, rate)), 48000))
            sound = ["-i", str(wav), "-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "320k"]
        partial = Path(temporary) / "clip.mp4"
        _write(frames, partial, size, fps, space, [
            *sound, *encoder, *([] if "-crf" in encoder else ["-b:v", f"{megabits}M"]), "-g", str(max(1, round(rate))), "-bf", "0",
            *tags, "-color_range", "tv", "-movflags", "+faststart"], tags)
        made = decode._probe(str(partial), 0)
        if abs(made["duration"] - frames_to_seconds(count, rate)) > 2 / rate:
            raise RoughCutError(f"the new clip is {float(made['duration']):.2f} s long instead of {float(count / rate):.2f} s")
        partial.replace(out)
    decode._probe.cache_clear()
    return size, note


def _write(frames: Iterator[np.ndarray], out: Path, size: tuple[int, int], fps: str, space: Space, args: list[str], tags: list[str]) -> None:
    command = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", space.planar,
               "-s", f"{size[0]}x{size[1]}", "-r", fps, *tags, "-i", "pipe:0", *args, str(out)]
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
            raise RoughCutError(f"writing the new clip failed: {' | '.join(tail)}")


# ── the command ──────────────────────────────────────────────────────────────

def describe(recipe: dict) -> str:
    first, last = recipe["zoom"]
    start = float(parse_fraction(recipe["in"]))
    text = {"freeze": f"held picture at {start:.2f} s", "crop": f"closer view from {start:.2f} s"}.get(
        recipe["kind"], f"from {start:.2f} s at {float(parse_fraction(recipe.get('speed') or '1/1')):g}× speed")
    if (first, last) != (1.0, 1.0):
        text += f", zoom {first:g}" + (f" to {last:g}" if last != first else "")
    return text


def run_derive_command(args: Any) -> dict:
    job = job_from_args(args)
    media_doc = load_media(job.media_file)
    try:
        entry = find_media(media_doc, args.media)
    except ValueError as exc:
        raise RoughCutError(str(exc)) from exc
    if entry["kind"] != "video":
        raise RoughCutError(f"{entry['id']} is not a video; photos have their own moves")
    if entry.get("derived"):
        raise RoughCutError(f"{entry['id']} was made from {entry['derived']['media']}; start from that, so quality is lost only once")
    recipe = recipe_of(entry, args)
    source = job.media_path(entry["path"], job.load())
    if not source.is_file():
        raise RoughCutError(f"{entry['id']} is missing: {entry['path']}")
    stat = source.stat()
    digest = hashlib.sha256(json.dumps([RENDERER, entry["path"], stat.st_size, stat.st_mtime_ns, entry.get("rotate_fix"), recipe],
                                       sort_keys=True).encode()).hexdigest()[:10]
    name = f"{entry['id']}-{recipe['kind']}-{digest}.mp4"
    out = job.directory / "derived" / name
    out.parent.mkdir(exist_ok=True)
    path = f"@job/derived/{name}"
    known = next((e for e in media_doc["files"] if e["path"] == path), None)
    note = (known or {}).get("derived", {}).get("note")
    if known is None or not out.is_file():
        size, note = _render(source, entry, recipe, out)
        info = decode.probe(out)
        made = {
            "id": known["id"] if known else new_id("m", {e["id"] for e in media_doc["files"]}), "path": path, "kind": "video",
            "origin": "derived", "duration": frac_str(frames_to_seconds(recipe["frames"], clip_rate(entry))),
            "rate": frac_str(clip_rate(entry)), "variable_rate": False, "size": list(size), "rotation": 0,
            "has_audio": bool(info.get("has_audio")),
            **{key: entry[key] for key in ("color", "captured", "device") if entry.get(key) is not None},
            "derived": {"media": entry["id"], **recipe, "zoom": list(recipe["zoom"]), "focus": list(recipe["focus"]),
                        **({"note": note} if note else {})},
        }
        if known:
            known.clear()
            known.update(made)
        else:
            media_doc["files"].append(made)
        known = made
        validate_media(media_doc)
        write_json(job.media_file, media_doc)
    return {
        "command": "derive", "ok": True, "media": known["id"], "from": entry["id"], "file": str(out.relative_to(job.directory)),
        "seconds": round(float(parse_fraction(known["duration"])), 3), "what": describe(recipe),
        "sound": "kept" if known["has_audio"] else "none",
        "notes": [note] if note else [],
        "next": f"Use {known['id']} in the draft or in a new storyboard row. If colour is on, run 'color plan' again so it gets the same grade.",
    }
