"""Photo clips: several photos as one small animated film, placed like footage.

``assets/photo-clips/stage.html`` draws the picture for any moment.  An installed
Chrome takes one picture per frame (``capture.mjs``) and ffmpeg makes an ordinary
video from them inside the job.  The storyboard, the preview and every export
then treat it like any other clip.

A page or a finished video made elsewhere, for example with Remotion or
HyperFrames, goes in through the same command.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Any, BinaryIO, Iterator, Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import decode
from .common import (
    Job, RoughCutError, display_path, frac_str, frames_to_seconds, job_from_args, parse_fraction, parse_rate, rate_text,
    read_json, round_frames, sha256_file, write_json,
)
from .fonts import TITLE_FONT_FILES, font_for, title_font_stamp
from .formats import upright_size
from .layout import find_media
from .picture import load_photo, title_font
from .timeline import load_media, load_timeline, new_id, validate_media

RENDERER = 1  # raise it when the same request would give another picture
CLIPS_DIR = "photo-clips"
LOOKS = ("gallery", "table", "film", "postcards")
# Seconds a photo needs in each look, and the seconds around them.
PACE = {"gallery": (2.5, 0.6), "table": (2.1, 2.2), "film": (1.9, 0.6), "postcards": (1.5, 2.2)}
HANDLE_S = Fraction(3, 5)  # spare picture on both sides, so a transition never meets a still frame
SHORTEST_S = 0.9  # a photo shown for less than this cannot be taken in
MOST = 12
STILLS = 8
ACCENT = "#d8341f"
_SKILL = Path(__file__).resolve().parents[2]
STAGE = _SKILL / "assets" / CLIPS_DIR / "stage.html"
CAPTURE = Path(__file__).resolve().parents[1] / "capture.mjs"


# ── the tools ────────────────────────────────────────────────────────────────

def find_chrome() -> Optional[str]:
    """An installed Chrome, Chromium or Edge.  ``CHROME_PATH`` wins."""
    named = os.environ.get("CHROME_PATH")
    if named:
        return named if Path(named).is_file() else None
    if sys.platform == "darwin":
        places = [f"/Applications/{name}.app/Contents/MacOS/{name}" for name in
                  ("Google Chrome", "Chromium", "Google Chrome Canary", "Microsoft Edge")]
    elif sys.platform == "win32":
        roots = [os.environ.get(name) for name in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)")]
        places = [str(Path(root, *parts)) for root in roots if root for parts in
                  (("Google", "Chrome", "Application", "chrome.exe"), ("Microsoft", "Edge", "Application", "msedge.exe"))]
    else:
        places = []
    found = next((place for place in places if Path(place).is_file()), None)
    names = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "chrome", "msedge")
    return found or next(filter(None, map(shutil.which, names)), None)


def _tools() -> tuple[str, str]:
    node, chrome = shutil.which("node"), find_chrome()
    missing = [name for name, path in (("Node.js", node), ("Chrome, Chromium or Edge", chrome)) if not path]
    if missing:
        raise RoughCutError(f"a photo clip needs {' and '.join(missing)}, which is not installed here. Use a collage instead "
                            "(a.jpg + b.jpg in the Source cell), or place a finished video with --clip")
    return node, chrome


# ── the request ──────────────────────────────────────────────────────────────

def two_lines(text: Any) -> list[str]:
    """``大树 // The big tree`` is two lines, as in a title."""
    return [part for part in (" ".join(line.split()) for line in str(text or "").split("//")) if part][:2]


def look_for(shapes: list[float]) -> str:
    """A look that suits the photos: ``shapes`` are widths over heights."""
    if len(shapes) <= 1:
        return "gallery"
    if len(shapes) <= 4 and all(shape < 1 for shape in shapes):
        return "postcards"
    return "film" if len(shapes) >= 6 else "table" if len(shapes) >= 4 else "gallery"


def usual_length(look: str, count: int) -> float:
    each, around = PACE[look]
    return round(max(4.0, each * count + around), 1)


def _captions(job_media: dict, photos: list[dict], given: Optional[list[str]]) -> dict[str, list[str]]:
    captions: dict[str, list[str]] = {}
    for text in given or []:
        name, sign, words = str(text).partition("=")
        if not sign or not two_lines(words):
            raise RoughCutError(f"--caption {text!r}: write PHOTO=words, for example \"m012=大树 // The big tree\"")
        entry = _find(job_media, name)
        if entry["id"] not in {photo["id"] for photo in photos}:
            raise RoughCutError(f"--caption {name}: that photo is not in this clip")
        captions[entry["id"]] = two_lines(words)
    return captions


def _find(media_doc: dict, name: str) -> dict:
    try:
        return find_media(media_doc, name)
    except ValueError as exc:
        raise RoughCutError(str(exc)) from exc


def _day(photos: list[dict]) -> str:
    """``7/14``, or nothing when the photos have no date or are from several days."""
    from .photos import capture_time

    days = {(when.month, when.day) for when in (capture_time(photo)[1] or capture_time(photo)[0] for photo in photos) if when}
    return "{}/{}".format(*days.pop()) if len(days) == 1 else ""


def _backdrop(job: Job, media_doc: dict, text: Optional[str], seconds: Fraction) -> Optional[tuple[dict, float]]:
    if not text:
        return None
    name, _, at = str(text).partition("@")
    entry = _find(media_doc, name)
    if entry["kind"] != "video":
        raise RoughCutError(f"--backdrop {name}: that is not footage. Photos get a soft copy of themselves")
    try:
        start = float(at or 0)
    except ValueError as exc:
        raise RoughCutError(f"--backdrop {text!r}: write MEDIA@SECONDS, for example m046@12.4") from exc
    if not 0 <= start < float(parse_fraction(entry["duration"])):
        raise RoughCutError(f"--backdrop {text!r}: {entry['id']} is {float(parse_fraction(entry['duration'])):.1f} s long")
    if start + float(seconds) > float(parse_fraction(entry["duration"])):
        raise RoughCutError(f"--backdrop {text!r}: the clip needs {float(seconds):.1f} s of footage from there")
    return entry, start


# ── the page and its pictures ────────────────────────────────────────────────

def paper(side: int = 1500) -> Image.Image:
    """An old map without places: cream paper with contour lines.  The tile repeats without a seam."""
    rng = np.random.default_rng(5)
    y, x = np.mgrid[0:side, 0:side] * (2 * np.pi / side)
    ground = np.zeros((side, side))
    for _ in range(26):
        across, down = rng.integers(-4, 5, 2)
        ground += np.cos(across * x + down * y + rng.uniform(0, 6.283)) / (1 + 0.55 * np.hypot(across, down))
    ground = (ground - ground.min()) / np.ptp(ground) * 13
    slope = np.hypot(*np.gradient(ground)) + 1e-4
    line = np.clip(1.5 - np.abs(ground - np.round(ground)) / slope, 0, 1)
    strong = np.round(ground) % 4 == 0
    noise = rng.normal(size=(side, side))
    fibre = np.fft.irfft2(np.fft.rfft2(noise) * np.exp(-((np.fft.fftfreq(side)[:, None] * 9) ** 2 + (np.fft.rfftfreq(side)[None] * 9) ** 2)), (side, side))
    tone = 1 + 0.011 * fibre / fibre.std() + 0.010 * noise + 0.016 * np.sin(ground / 13 * 6.283)
    ink = line * np.where(strong, 0.34, 0.17)
    colour = np.array([233, 220, 194.0]) * tone[..., None]
    colour = colour * (1 - ink[..., None]) + np.array([139, 104, 66.0]) * ink[..., None]
    return Image.fromarray(colour.clip(0, 255).astype(np.uint8))


def _write_pictures(job: Job, job_doc: dict, photos: list[dict], folder: Path, size: tuple[int, int]) -> list[dict]:
    rows = []
    for number, entry in enumerate(photos, 1):
        image = load_photo(job.media_path(entry["path"], job_doc), int(entry.get("rotate_fix") or 0))
        soft = image.copy()
        soft.thumbnail((960, 960))
        soft.filter(ImageFilter.GaussianBlur(22)).save(folder / f"soft-{number:02d}.jpg", quality=92)
        image.thumbnail((round(size[0] * 0.92), round(size[1] * 0.92)), Image.Resampling.LANCZOS)
        image.save(folder / f"photo-{number:02d}.jpg", quality=95, subsampling=0)
        rows.append({"id": entry["id"], "src": f"photo-{number:02d}.jpg", "soft": f"soft-{number:02d}.jpg", "w": image.width, "h": image.height})
    return rows


def _write_backdrop(job: Job, job_doc: dict, footage: tuple[dict, float], folder: Path, rate: Fraction, frames: int) -> int:
    from .sheets import picture_source, viewing_filters

    entry, start = footage
    source = picture_source(job, entry, job_doc)
    filters, _ = viewing_filters(entry, source, job.media_path(entry["path"], job_doc), job_doc.get("viewing_lut"))
    turn = {90: ["transpose=1"], 180: ["hflip", "vflip"], 270: ["transpose=2"]}.get(int(entry.get("rotate_fix") or 0) % 360, [])
    folder.mkdir(exist_ok=True)
    chain = ",".join([f"fps={rate.numerator}/{rate.denominator}", *turn, "scale=1280:-2", *filters, "gblur=sigma=5", "tpad=stop=-1:stop_mode=clone"])
    decode.run_ffmpeg([*decode.hwaccel_args(), "-ss", f"{max(0.0, start - float(HANDLE_S)):.6f}", "-i", str(source), "-map", "0:v:0",
                       "-vf", chain, "-frames:v", str(frames), "-q:v", "3", str(folder / "%05d.jpg")], "reading the footage behind the photos")
    return frames


def _write_page(folder: Path, scene: dict, font: Optional[dict]) -> Path:
    faces = []
    for name in TITLE_FONT_FILES:
        if font and font.get(name):
            source = Path(font[name])
            shutil.copyfile(source, folder / f"{name}{source.suffix.lower()}")
            faces.append(f"@font-face {{ font-family: Title{name.capitalize()}; src: url({name}{source.suffix.lower()}); }}")
    # The words are data: "</" cannot end the script, and the page only ever sets them as text.
    text = json.dumps(scene, ensure_ascii=False).replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    page = STAGE.read_text(encoding="utf-8").replace("/*FONTS*/", "\n".join(faces)).replace("/*SCENE*/null", text)
    (folder / "index.html").write_text(page, encoding="utf-8")
    write_json(folder / "scene.json", scene)
    return folder / "index.html"


# ── taking the pictures ──────────────────────────────────────────────────────

def _capture(page: Path, size: tuple[int, int], times: list[float], scale: float, folder: Path) -> subprocess.Popen:
    node, chrome = _tools()
    plan = folder / "capture.json"
    write_json(plan, {"chrome": chrome, "page": str(page.resolve()), "width": size[0], "height": size[1], "scale": scale, "times": times})
    # stderr goes to a file: nobody reads it while the pictures flow, and a full pipe would stop everything.
    with (folder / "capture.log").open("wb") as log:
        return subprocess.Popen([node, str(CAPTURE), str(plan)], stdout=subprocess.PIPE, stderr=log)


def _finish(process: subprocess.Popen, folder: Path) -> None:
    if process.wait() != 0:
        said = (folder / "capture.log").read_text(encoding="utf-8", errors="replace").splitlines()
        said = [line.strip() for line in said if line.strip() and not line.strip().startswith("at ")]  # not where, but why
        raise RoughCutError(f"drawing the photo clip failed: {said[-1] if said else 'Chrome gave no reason'}")


def _pngs(stream: BinaryIO) -> Iterator[bytes]:
    """Single PNG files out of a stream of them."""
    while head := stream.read(8):
        parts = [head]
        while True:
            start = stream.read(8)
            if len(start) < 8:
                return
            body = stream.read(int.from_bytes(start[:4], "big") + 4)
            parts += [start, body]
            if start[4:] == b"IEND":
                break
        yield b"".join(parts)


def _film(page: Path, size: tuple[int, int], rate: Fraction, frames: int, handle: int, out: Path) -> None:
    times = [float(frames_to_seconds(index - handle, rate)) for index in range(frames)]
    encoder, _ = decode.film_encoder("h264", 8)
    megabits = max(12, round(size[0] * size[1] * float(rate) * 0.25 / 1e6))
    tags = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]
    with tempfile.TemporaryDirectory(dir=out.parent) as temporary:
        folder = Path(temporary)
        partial = folder / "clip.mp4"
        process = _capture(page, size, times, 1, folder)
        try:
            encoded = subprocess.run(
                ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "image2pipe", "-framerate", f"{rate.numerator}/{rate.denominator}",
                 "-c:v", "png", "-i", "pipe:0", "-an",
                 "-vf", "scale=in_range=pc:out_range=tv:out_color_matrix=bt709:flags=lanczos+accurate_rnd+full_chroma_int,format=yuv420p",
                 *encoder, *([] if "-crf" in encoder else ["-b:v", f"{megabits}M"]), "-g", str(max(1, round(rate))), "-bf", "0",
                 *tags, "-color_range", "tv", "-movflags", "+faststart", str(partial)],
                stdin=process.stdout, capture_output=True, text=True)
        finally:
            process.stdout.close()
        _finish(process, folder)
        if encoded.returncode != 0:
            raise RoughCutError(f"writing the photo clip failed: {(encoded.stderr or '').strip().splitlines()[-1:]}")
        made = decode._probe(str(partial), 0)
        if abs(made["duration"] - frames_to_seconds(frames, rate)) > Fraction(3, 2) / rate:
            raise RoughCutError(f"the photo clip is {float(made['duration']):.2f} s long instead of {float(frames_to_seconds(frames, rate)):.2f} s")
        partial.replace(out)
    decode._probe.cache_clear()


def _stills(page: Path, size: tuple[int, int], length: float, out: Path, title: str) -> Path:
    """A sheet of moments, much quicker than the whole clip."""
    times = [length * (index + 0.5) / STILLS for index in range(STILLS)]
    scale = 480 / size[0] if size[0] >= size[1] else 270 / size[0]
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        process = _capture(page, size, times, scale, folder)
        with process.stdout as stream:
            pictures = [Image.open(io.BytesIO(data)).convert("RGB") for data in _pngs(stream)]
        _finish(process, folder)
    width, height = pictures[0].size
    columns, bar = 4, 24
    sheet = Image.new("RGB", (columns * (width + 6) - 6, bar + (height + bar) * ((len(pictures) + columns - 1) // columns)), "#181818")
    draw = ImageDraw.Draw(sheet)
    draw.text((6, 4), title, fill="#ffffff", font=font_for(title, 14))
    for index, picture in enumerate(pictures):
        x, y = index % columns * (width + 6), bar + index // columns * (height + bar)
        sheet.paste(picture, (x, y))
        draw.text((x + 6, y + height + 4), f"{times[index]:.1f} s", fill="#cccccc", font=font_for("0", 13))
    out.parent.mkdir(exist_ok=True)
    sheet.save(out, quality=90)
    return out


# ── the job's media ──────────────────────────────────────────────────────────

def _register(job: Job, media_doc: dict, out: Path, record: dict) -> dict:
    info = decode.probe(out)
    path = f"@job/{out.relative_to(job.directory).as_posix()}"
    known = next((entry for entry in media_doc["files"] if entry["path"] == path), None)
    made = {
        "id": known["id"] if known else new_id("m", {entry["id"] for entry in media_doc["files"]}), "path": path, "kind": "video",
        "origin": "derived", "duration": frac_str(info["duration"]), "rate": frac_str(info["rate"]), "variable_rate": False,
        "size": list(info["size"]), "rotation": 0, "has_audio": bool(info.get("has_audio")),
        "color": {"tag": "bt709", "profile": "normal", "source": "probe"}, "photo_clip": record,
    }
    if known:
        known.clear()
        known.update(made)
    else:
        media_doc["files"].append(made)
    validate_media(media_doc)
    write_json(job.media_file, media_doc)
    return made


def _report(job: Job, entry: dict, notes: list[str]) -> dict:
    record = entry["photo_clip"]
    start, end = (float(parse_fraction(value)) for value in record["use"])
    return {
        "command": "photos", "action": "clip", "ok": True, "media": entry["id"], "file": entry["path"].removeprefix("@job/"),
        "look": record["look"], "photos": record["photos"], "in": round(start, 2), "out": round(end, 2), "seconds": round(end - start, 2),
        **({"page": record["page"]} if record.get("page") else {}), "notes": notes,
        "next": f"Add a storyboard row with {Path(entry['path']).name} as Source and a soft transition such as 'blur 0.6'; In, Out and Length may stay empty. "
                "Give the row after it one as well. If colour is on, run 'color plan' again.",
    }


def make_clip(args: Any) -> dict:
    """``photos clip``: draw a clip of several photos, or take in one made elsewhere."""
    job = job_from_args(args)
    media_doc, job_doc = load_media(job.media_file), job.load()
    if not job.timeline_file.is_file():
        raise RoughCutError("build the storyboard first: a photo clip takes its size and frame rate from the film")
    timeline = load_timeline(job.timeline_file, media=media_doc)
    size, rate = tuple(timeline["size"]), parse_rate(timeline["rate"])
    folder = job.directory / CLIPS_DIR
    folder.mkdir(exist_ok=True)
    page = Path(args.page).expanduser().resolve() if args.page else None
    if page and page.is_dir():
        page = page / "index.html"
    if page and not page.is_file():
        raise RoughCutError(f"there is no page {args.page}")
    known = read_json(page.parent / "scene.json") if page and (page.parent / "scene.json").is_file() else {}
    names = args.photos or [photo["id"] for photo in known.get("photos", [])]
    photos = [_find(media_doc, name) for name in names]
    if any(photo["kind"] != "photo" for photo in photos):
        raise RoughCutError("a photo clip holds photos only; use --backdrop for footage behind them")
    if len({photo["id"] for photo in photos}) != len(photos):
        raise RoughCutError("a photo is in the list twice")
    if args.clip:
        return _take_in(job, media_doc, args, photos, size, rate)
    if not photos and not page:
        raise RoughCutError("name the photos in viewing order: --photos m061 m062 m064")
    if len(photos) > MOST:
        raise RoughCutError(f"{len(photos)} photos are too many for one clip; make several of at most {MOST}, or use 'photos film'")
    if args.look and args.look not in LOOKS:
        raise RoughCutError(f"--look {args.look}: a photo clip is {', '.join(LOOKS)}")
    look = "page" if page else args.look or look_for([width / max(1, height) for width, height in map(upright_size, photos)])
    seconds = args.length or known.get("length") or (usual_length(look, len(photos)) if look in PACE else None)
    if not seconds:
        raise RoughCutError("--page needs --length SECONDS")
    if photos and seconds < SHORTEST_S * len(photos):
        raise RoughCutError(f"{seconds:g} s is too short for {len(photos)} photos; give at least {SHORTEST_S * len(photos):.1f} s")
    shown, handle = round_frames(Fraction(str(seconds)), rate), round_frames(HANDLE_S, rate)
    frames = shown + 2 * handle
    use = [frac_str(frames_to_seconds(handle, rate)), frac_str(frames_to_seconds(handle + shown, rate))]
    record = {"look": look, "photos": [photo["id"] for photo in photos], "use": use}

    if page:
        out = folder / f"page-{hashlib.sha256(json.dumps([sha256_file(page), size, str(rate), frames]).encode()).hexdigest()[:10]}.mp4"
        if args.stills:
            sheet = _stills(page, size, float(seconds), job.directory / "sheets" / f"photo-clip-{out.stem}.jpg", page.name)
            return {"command": "photos", "action": "clip", "ok": True, "sheets": [display_path(sheet, job.directory)]}
        if not out.is_file():
            _film(page, size, rate, frames, handle, out)
        inside = page.is_relative_to(job.directory)
        return _report(job, _register(job, media_doc, out, {**record, **({"page": display_path(page, job.directory)} if inside else {})}), [])

    captions = _captions(media_doc, photos, args.caption)
    font = title_font(job, timeline.get("features") or {})
    footage = _backdrop(job, media_doc, args.backdrop, frames_to_seconds(shown, rate))
    notes = ["the table look has its own paper, so the footage behind it is not used"] if footage and look == "table" else []

    def stamp(entry: dict) -> list:
        path = job.media_path(entry["path"], job_doc)
        if not path.is_file():
            raise RoughCutError(f"{entry['id']} is missing: {entry['path']}")
        stat = path.stat()
        return [entry["id"], entry["path"], stat.st_size, stat.st_mtime_ns, entry.get("rotate_fix")]

    def prepare(kind: str) -> tuple[Path, Path]:
        """The folder with the page for one look, and the video it will become."""
        behind = footage if kind != "table" else None
        scene = {
            "look": kind, "width": size[0], "height": size[1], "fps": float(rate), "length": float(frames_to_seconds(shown, rate)),
            "handle": float(frames_to_seconds(handle, rate)), "accent": (font or {}).get("accent") or ACCENT,
            "date": "" if args.no_date else _day(photos), "place": two_lines(args.place),
        }
        if not re.fullmatch(r"#[0-9a-fA-F]{3,8}", scene["accent"]):
            scene["accent"] = ACCENT
        key = [RENDERER, sha256_file(STAGE), scene, str(rate), [[*stamp(photo), captions.get(photo["id"], [])] for photo in photos],
               title_font_stamp(font), [stamp(behind[0]), behind[1], job_doc.get("viewing_lut")] if behind else None]
        name = f"{kind}-{hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:10]}"
        work = folder / name
        if not (work / "scene.json").is_file():
            work.mkdir(exist_ok=True)
            rows = _write_pictures(job, job_doc, photos, work, size)
            paper().save(work / "paper.jpg", quality=93)
            if behind:
                scene["backdrop"] = {"frames": _write_backdrop(job, job_doc, behind, work / "backdrop", rate, frames)}
            scene["photos"] = [{**row, "caption": captions.get(row["id"], [])} for row in rows]
            _write_page(work, scene, font)
        return work, folder / f"{name}.mp4"

    if args.stills:
        kinds = (look,) if args.look else LOOKS
        sheets = []
        for kind in kinds:
            work, out = prepare(kind)
            title = f"{kind} · {len(photos)} photos · {float(seconds):g} s"
            sheets.append(display_path(_stills(work / "index.html", size, float(seconds), job.directory / "sheets" / f"photo-clip-{out.stem}.jpg", title), job.directory))
        return {"command": "photos", "action": "clip", "ok": True, "suggested": look, "seconds": float(seconds), "sheets": sheets, "notes": notes,
                "next": "Open the sheets, pick a look, then run the same command with --look and without --stills."}
    work, out = prepare(look)
    if not out.is_file():
        _film(work / "index.html", size, rate, frames, handle, out)
    record["page"] = display_path(work / "index.html", job.directory)
    if footage and look != "table":
        record["backdrop"] = footage[0]["id"]
    return _report(job, _register(job, media_doc, out, record), notes)


def _take_in(job: Job, media_doc: dict, args: Any, photos: list[dict], size: tuple[int, int], rate: Fraction) -> dict:
    """A finished video from another tool becomes media of this job."""
    source = Path(args.clip).expanduser().resolve()
    if not source.is_file():
        raise RoughCutError(f"there is no video {args.clip}")
    info = decode.probe(source)
    if not info.get("rate") or not info.get("duration"):
        raise RoughCutError(f"{source.name} is not a video that can be read")
    notes = []
    if tuple(info["size"]) != size:
        notes.append(f"the video is {info['size'][0]}×{info['size'][1]} and the film {size[0]}×{size[1]}; it will be fitted into the frame")
    if info["rate"] != rate:
        notes.append(f"the video runs at {rate_text(info['rate'])} fps and the film at {rate_text(rate)}; make it again at the film's rate for the smoothest motion")
    stem = re.sub(r"[^\w-]+", "-", source.stem).strip("-") or "clip"
    out = job.directory / CLIPS_DIR / f"{stem}-{sha256_file(source)[:10]}{source.suffix.lower()}"
    if not out.is_file():
        shutil.copyfile(source, out)
    entry = _register(job, media_doc, out, {"look": "made elsewhere", "photos": [photo["id"] for photo in photos], "use": ["0/1", frac_str(info["duration"])]})
    return _report(job, entry, notes)
