"""Photo clips: several photos as one small animated film, placed like footage.

``assets/photo-clips/stage.html`` draws the picture for any moment.  An installed
Chrome takes one picture per frame (``capture.mjs``) and ffmpeg makes an ordinary
video from them inside the job.  The storyboard, the preview and every export
then treat it like any other clip.

The scene, background, frame and motion come from a gallery theme (``themes.py``)
that the user picks; each can be set on its own.  A user's own template draws from
the same data, sealed off from files and the network.  A page or a finished video
made elsewhere, for example with Remotion or HyperFrames, goes in through the same
command.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from fractions import Fraction
from pathlib import Path
from typing import Any, BinaryIO, Iterable, Iterator, Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from . import decode, ledger, themes
from .common import (
    Job, RoughCutError, display_path, frac_str, frames_to_seconds, job_from_args, parse_fraction, parse_rate, rate_text,
    read_json, round_frames, sha256_file, write_json,
)
from .fonts import TITLE_FONT_FILES, font_for, title_font_stamp
from .formats import film_size_choice, upright_size
from .layout import find_media
from .picture import load_photo, title_font
from .timeline import load_media, load_timeline, new_id, validate_media

RENDERER = 3  # raise it when the same request would give another picture
CLIPS_DIR = "photo-clips"
LOOKS = themes.SCENES
# Seconds a photo needs in each look, and the seconds around them.
PACE = {"gallery": (2.5, 0.6), "table": (2.1, 2.2), "film": (1.9, 0.6), "postcards": (1.5, 2.2),
        "mosaic": (1.2, 2.0), "stack": (1.4, 1.6), "wall": (1.6, 2.0)}
HANDLE_S = Fraction(3, 5)  # spare picture on both sides, so a transition never meets a still frame
SHORTEST_S = 0.9  # a photo shown for less than this cannot be taken in
MOST = 12
STILLS = 8
ACCENT = "#d8341f"
_SKILL = Path(__file__).resolve().parents[2]
STAGE = _SKILL / "assets" / CLIPS_DIR / "stage.html"
ALBUM_PAGE = STAGE.with_name("album.html")
ALBUM_JS = _SKILL / "assets" / "remotion" / "src" / "album.js"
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


def usual_length(look: str, count: int, pace: str = "normal") -> float:
    each, around = PACE[look]
    return round(max(4.0, (each * count + around) * themes.PACES[pace]), 1)


def chosen_settings(args: Any) -> dict:
    """The theme settings a request names, in the shape of ``features.gallery``."""
    ground: dict[str, Any] = {}
    if args.background or args.image:
        ground["kind"] = args.background or "image"
    if args.color:
        ground["colors"] = list(args.color)
    if args.image:
        if ground["kind"] != "image":
            raise RoughCutError("--image goes with --background image")
        ground["image"] = args.image[0]
        if len(args.image) > 1:
            ground["images"] = list(args.image)
    motion = {key: value for key, value in (("preset", args.motion), ("pace", args.pace)) if value}
    chosen = {
        "theme": args.theme, "scenes": list(args.scene or []), "background": ground,
        "frame": {"style": args.frame} if args.frame else {}, "motion": motion, "template": args.template,
    }
    chosen = {key: value for key, value in chosen.items() if value}
    mix = getattr(args, "mix", None)
    if mix:
        chosen["mix"] = list(mix)
        chosen["edition"] = 2
        chosen.setdefault("theme", mix[0])
    for key in ("variant", "ground"):
        if getattr(args, key, None) is not None:
            chosen[key] = getattr(args, key) - 1
    if getattr(args, "presentation", None):
        chosen["presentation"] = args.presentation
    chosen = themes.selection(chosen)
    errors = themes.validate(chosen)
    if errors:
        raise RoughCutError("; ".join(errors))
    return chosen


def _usable(settings: dict) -> None:
    """Stops on parts that do not go together."""
    if settings["background"].get("colors") and settings["background"]["kind"] not in themes.COLOURS:
        raise RoughCutError(f"--color goes with --background {', '.join(themes.COLOURS)}")
    if settings["background"]["kind"] == "image" and not settings["background"].get("image"):
        raise RoughCutError("--background image needs --image FILE")


def _file(job: Job, text: str, what: str, typed: bool = True) -> Path:
    """A file as typed, or beside the job.  A saved setting is always beside the job."""
    path = Path(text).expanduser()
    if not path.is_absolute() and not (typed and path.is_file()):
        path = job.directory / path
    if not path.is_file():
        raise RoughCutError(f"there is no {what} {text}")
    return path.resolve()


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


def _scene(kind: str, settings: dict, size: tuple[int, int], rate: Fraction, shown: int, handle: int, font: Optional[dict],
           *, date: str = "", place: Iterable[str] = ()) -> dict:
    """What the page is told, apart from the pictures."""
    accent = (font or {}).get("accent") or ACCENT
    album = settings.get("album") if kind == "album-page" else None
    return {
        **({"album": {**album, "variant": album["variant"] or 0}} if album else {}),
        "look": kind, "width": size[0], "height": size[1], "fps": float(rate), "length": float(frames_to_seconds(shown, rate)),
        "handle": float(frames_to_seconds(handle, rate)), "accent": accent if re.fullmatch(r"#[0-9a-fA-F]{3,8}", accent) else ACCENT,
        "date": date, "place": list(place),
        "background": {"kind": settings["background"]["kind"], "colors": settings["background"]["colors"]},
        "frame": settings["frame"]["style"], "motion": settings["motion"]["preset"], "pace": settings["motion"]["pace"],
    }


def _page_stamp(scene: dict, template: Optional[Path]):
    if scene.get("album"):
        return [sha256_file(ALBUM_JS), sha256_file(ALBUM_PAGE)]
    return sha256_file(template or STAGE)


def _picture_stamp(image: Optional[Path]) -> Optional[list]:
    return [image.stat().st_size, image.stat().st_mtime_ns, image.name] if image else None


def _write_scene(work: Path, scene: dict, pictures: Iterable[tuple[str, Image.Image]], captions: dict, size: tuple[int, int], ground: dict,
                 image: Optional[Path], template: Optional[Path], font: Optional[dict]) -> None:
    """The page and every file it opens."""
    rows = _write_pictures(pictures, work, size)
    if not scene.get("album"):
        paper().save(work / "paper.jpg", quality=93)
    scene["ink"] = _write_ground(work, ground, image, size)
    if scene["ink"] is None:
        scene["ink"] = "dark" if scene["look"] == "table" and ground["kind"] == "auto" else "light"
    else:
        scene["background"]["src"] = "bg.jpg" if (work / "bg.jpg").is_file() else None
    scene["photos"] = [{**row, "caption": captions.get(row["id"], [])} for row in rows]
    if template:
        _write_template(work, template, scene, font)
    else:
        _write_page(work, scene, font)


def _write_pictures(pictures: Iterable[tuple[str, Image.Image]], folder: Path, size: tuple[int, int]) -> list[dict]:
    rows = []
    for number, (media_id, image) in enumerate(pictures, 1):
        soft = image.copy()
        soft.thumbnail((960, 960))
        soft.filter(ImageFilter.GaussianBlur(22)).save(folder / f"soft-{number:02d}.jpg", quality=92)
        image.thumbnail((round(size[0] * 0.92), round(size[1] * 0.92)), Image.Resampling.LANCZOS)
        image.save(folder / f"photo-{number:02d}.jpg", quality=95, subsampling=0)
        rows.append({"id": media_id, "src": f"photo-{number:02d}.jpg", "soft": f"soft-{number:02d}.jpg", "w": image.width, "h": image.height})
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


def _write_page(folder: Path, scene: dict, font: Optional[dict], stage: Optional[Path] = None) -> Path:
    faces = []
    for name in TITLE_FONT_FILES:
        if font and font.get(name):
            source = Path(font[name])
            shutil.copyfile(source, folder / f"{name}{source.suffix.lower()}")
            faces.append(f"@font-face {{ font-family: Title{name.capitalize()}; src: url({name}{source.suffix.lower()}); }}")
    # The words are data: "</" cannot end the script, and the page only ever sets them as text.
    text = json.dumps(scene, ensure_ascii=False).replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    if scene.get("album"):
        page = ALBUM_PAGE.read_text(encoding="utf-8").replace("/*ALBUM*/", ALBUM_JS.read_text(encoding="utf-8"))
    else:
        page = (stage or STAGE).read_text(encoding="utf-8")
    page = page.replace("/*FONTS*/", "\n".join(faces)).replace("/*SCENE*/null", text)
    (folder / "index.html").write_text(page, encoding="utf-8")
    write_json(folder / "scene.json", scene)
    return folder / "index.html"


def _write_template(folder: Path, template: Path, scene: dict, font: Optional[dict]) -> Path:
    """The user's own page.  It gets the fonts as data and cannot open anything itself."""
    faces = [f"@font-face {{ font-family: Title{name.capitalize()}; src: url({themes.data_url(Path(font[name]), 'font/ttf')}); }}"
             for name in TITLE_FONT_FILES if font and font.get(name)]
    (folder / "index.html").write_text(themes.template_page(template.read_text(encoding="utf-8"), faces), encoding="utf-8")
    write_json(folder / "scene.json", scene)
    return folder / "index.html"


def _sealed(folder: Path) -> dict:
    """How a template is captured: ``window.SCENE`` handed over with every picture in it."""
    scene = read_json(folder / "scene.json")
    scene["photos"] = [{**photo, "src": themes.data_url(folder / photo["src"]), "soft": themes.data_url(folder / photo["soft"])}
                       for photo in scene["photos"]]
    if scene["background"].get("src"):
        scene["background"]["src"] = themes.data_url(folder / scene["background"]["src"])
    return {"inject": themes.scene_script(scene), "sealed": True}


# ── taking the pictures ──────────────────────────────────────────────────────

def _capture(page: Path, size: tuple[int, int], times: list[float], scale: float, folder: Path, **options: Any) -> subprocess.Popen:
    node, chrome = _tools()
    plan = folder / "capture.json"
    write_json(plan, {"chrome": chrome, "page": str(page.resolve()), "width": size[0], "height": size[1], "scale": scale, "times": times,
                      **options})
    # stderr goes to a file: nobody reads it while the pictures flow, and a full pipe would stop everything.
    with (folder / "capture.log").open("wb") as log:
        return subprocess.Popen([node, str(CAPTURE), str(plan)], stdout=subprocess.PIPE, stderr=log)


def _finish(process: subprocess.Popen, folder: Path, what: str = "the photo clip") -> None:
    if process.wait() != 0:
        said = (folder / "capture.log").read_text(encoding="utf-8", errors="replace").splitlines()
        said = [line.strip() for line in said if line.strip() and not line.strip().startswith("at ")]  # not where, but why
        raise RoughCutError(f"drawing {what} failed: {said[-1] if said else 'Chrome gave no reason'}")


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


def _film(page: Path, size: tuple[int, int], rate: Fraction, frames: int, handle: int, out: Path,
          made_at: Optional[tuple[int, int]] = None, **options: Any) -> None:
    """``made_at`` is the size of the video when it is not the size the page is laid out for."""
    times = [float(frames_to_seconds(index - handle, rate)) for index in range(frames)]
    width, height = made_at or size
    encoder, _ = decode.film_encoder("h264", 8, (width, height))
    megabits = max(12, round(width * height * float(rate) * 0.25 / 1e6))
    tags = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]
    with tempfile.TemporaryDirectory(dir=out.parent) as temporary:
        folder = Path(temporary)
        partial = folder / "clip.mp4"
        process = _capture(page, size, times, width / size[0], folder, **options)
        try:
            encoded = subprocess.run(
                ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "image2pipe", "-framerate", f"{rate.numerator}/{rate.denominator}",
                 "-c:v", "png", "-i", "pipe:0", "-an",
                 "-vf", f"scale={width}:{height}:in_range=pc:out_range=tv:out_color_matrix=bt709:flags=lanczos+accurate_rnd+full_chroma_int,format=yuv420p",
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


def _stills(page: Path, size: tuple[int, int], length: float, out: Path, title: str, **options: Any) -> Path:
    """A sheet of moments, much quicker than the whole clip."""
    times = [length * (index + 0.5) / STILLS for index in range(STILLS)]
    scale = 480 / size[0] if size[0] >= size[1] else 270 / size[0]
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        process = _capture(page, size, times, scale, folder, **options)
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
    media_doc = load_media(job.media_file)
    if not job.timeline_file.is_file():
        raise RoughCutError("build the storyboard first: a photo clip takes its size and frame rate from the film")
    timeline = load_timeline(job.timeline_file, media=media_doc)
    return _clip(job, args, media_doc, tuple(timeline["size"]), parse_rate(timeline["rate"]), timeline.get("features") or {})


def _clip(job: Job, args: Any, media_doc: dict, size: tuple[int, int], rate: Fraction, features: dict, one: bool = False) -> dict:
    """``one`` draws a single sheet of stills even when no scene is named."""
    job_doc = job.load()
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
    if len(args.scene or []) > 1 or (args.scene and args.look and args.scene != [args.look]):
        raise RoughCutError("a clip has one scene: give one --scene")
    named = args.scene[0] if args.scene else args.look
    if args.template and (named or page):
        raise RoughCutError("give --template on its own, without --scene or --page")

    chosen = chosen_settings(args)
    saved = features.get("gallery")
    controls = any(k in chosen for k in ("presentation", "variant", "ground")) or args.motion in themes.FAMILIES
    if controls and not chosen.get("theme"):
        chosen = _merged(saved, chosen)
        chosen.setdefault("theme", themes.DEFAULT)
        chosen = themes.selection(chosen)
    settings = themes.resolve(saved, chosen)
    if controls and (not settings.get("album") or named or page or args.backdrop):
        raise RoughCutError("album controls need a curated theme without a custom scene, page or footage")
    if settings.get("album") and (named or page or args.backdrop):
        settings = themes.resolve(saved, {**chosen, "edition": None})
    _usable(settings)
    pace = settings["motion"]["pace"]
    template = _file(job, settings["template"], "template", bool(args.template)) if settings["template"] and not (page or named) else None
    fits = look_for([width / max(1, height) for width, height in map(upright_size, photos)])
    scenes = settings["scenes"]
    look = "page" if page else "template" if template else named or (fits if not scenes or fits in scenes else scenes[0])
    if settings.get("album") and not (page or named or template or args.backdrop):
        look = "album-page"
        scenes = [look]
    seconds = args.length or known.get("length") or (None if page else usual_length(look if look in PACE else "gallery", len(photos), pace))
    if not seconds:
        raise RoughCutError("--page needs --length SECONDS")
    if photos and seconds < SHORTEST_S * len(photos):
        raise RoughCutError(f"{seconds:g} s is too short for {len(photos)} photos; give at least {SHORTEST_S * len(photos):.1f} s")
    shown, handle = round_frames(Fraction(str(seconds)), rate), round_frames(HANDLE_S, rate)
    frames = shown + 2 * handle
    use = [frac_str(frames_to_seconds(handle, rate)), frac_str(frames_to_seconds(handle + shown, rate))]
    record = {"look": look, "photos": [photo["id"] for photo in photos], "use": use}

    def stamp(entry: dict) -> list:
        path = job.media_path(entry["path"], job_doc)
        if not path.is_file():
            raise RoughCutError(f"{entry['id']} is missing: {entry['path']}")
        stat = path.stat()
        return [entry["id"], entry["path"], stat.st_size, stat.st_mtime_ns, entry.get("rotate_fix")]

    if page:
        said = page.parent / "scene.json"
        key = [RENDERER, sha256_file(page), sha256_file(said) if said.is_file() else None, [stamp(photo) for photo in photos], size, str(rate), frames]
        out = folder / f"page-{hashlib.sha256(json.dumps(key).encode()).hexdigest()[:10]}.mp4"
        if args.stills:
            sheet = _stills(page, size, float(seconds), job.directory / "sheets" / f"photo-clip-{out.stem}.jpg", page.name)
            return {"command": "photos", "action": "clip", "ok": True, "sheets": [display_path(sheet, job.directory)]}
        if not out.is_file():
            _film(page, size, rate, frames, handle, out)
        inside = page.is_relative_to(job.directory)
        return _report(job, _register(job, media_doc, out, {**record, **({"page": display_path(page, job.directory)} if inside else {})}), [])

    if settings["theme"] != "classic":
        record["theme"] = settings["theme"]
    captions = _captions(media_doc, photos, args.caption)
    font = title_font(job, features)
    ground = settings["background"]
    kind_of_ground = ground["kind"]
    footage = _backdrop(job, media_doc, args.backdrop, frames_to_seconds(shown, rate))
    if kind_of_ground == "footage" and not footage:
        raise RoughCutError("--background footage needs --backdrop MEDIA@SECONDS")
    image = None
    if kind_of_ground == "image":
        image = _file(job, ground["image"], "background picture", bool(args.image))

    def behind_scene(kind: str) -> Optional[tuple[dict, float]]:
        """The footage one scene shows, if it shows any.  A table lies on its own paper unless asked."""
        shows = kind_of_ground == "footage" or (kind_of_ground == "auto" and kind != "table")
        return footage if shows and kind != "template" else None

    notes = []
    if footage and not behind_scene(look):
        what = "the table look has its own paper" if look == "table" and kind_of_ground == "auto" else f"the {look} scene with the {kind_of_ground} background does not show it"
        notes.append(f"{what}, so the footage behind it is not used")

    def prepare(kind: str) -> tuple[Path, Path]:
        """The folder with the page for one look, and the video it will become."""
        behind = behind_scene(kind)
        scene = _scene(kind, settings, size, rate, shown, handle, font, date="" if args.no_date else _day(photos), place=two_lines(args.place))
        key = [RENDERER, _page_stamp(scene, template), scene, str(rate), [[*stamp(photo), captions.get(photo["id"], [])] for photo in photos],
               title_font_stamp(font), [stamp(behind[0]), behind[1], job_doc.get("viewing_lut")] if behind else None, _picture_stamp(image)]
        name = f"{kind}-{hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:10]}"
        work = folder / name
        if not (work / "scene.json").is_file():
            work.mkdir(exist_ok=True)
            pictures = ((photo["id"], load_photo(job.media_path(photo["path"], job_doc), int(photo.get("rotate_fix") or 0))) for photo in photos)
            if behind:
                scene["backdrop"] = {"frames": _write_backdrop(job, job_doc, behind, work / "backdrop", rate, frames)}
            _write_scene(work, scene, pictures, captions, size, ground, image, template, font)
        return work, folder / f"{name}.mp4"

    def options(work: Path) -> dict:
        return _sealed(work) if template else {}

    if args.stills:
        themed = bool(features.get("gallery") or chosen)
        kinds = (look,) if one or named or template else tuple(scenes) if themed and scenes else LOOKS
        sheets = []
        for kind in kinds:
            work, out = prepare(kind)
            title = f"{settings['theme'] + ' · ' if themed else ''}{kind} · {len(photos)} photos · {float(seconds):g} s"
            sheet = job.directory / "sheets" / f"photo-clip-{out.stem}.jpg"
            sheets.append(display_path(_stills(work / "index.html", size, float(seconds), sheet, title, **options(work)), job.directory))
        return {"command": "photos", "action": "clip", "ok": True, "suggested": look, "seconds": float(seconds), "sheets": sheets, "notes": notes,
                "next": "Run the same command without --stills." if look == "album-page" else
                "Open the sheets, pick a look, then run the same command with --scene and without --stills."}
    work, out = prepare(look)
    if not out.is_file():
        _film(work / "index.html", size, rate, frames, handle, out, **options(work))
    if template:
        record["template"] = template.name
    else:
        record["page"] = display_path(work / "index.html", job.directory)
    if behind_scene(look):
        record["backdrop"] = footage[0]["id"]
    return _report(job, _register(job, media_doc, out, record), notes)


def _write_ground(folder: Path, ground: dict, image: Optional[Path], size: tuple[int, int]) -> Optional[str]:
    """``bg.jpg`` when the background is a picture, and the ink that reads on it.  None when it moves."""
    kind, colours = ground["kind"], ground["colors"]
    if kind in themes.TEXTURES:
        themes.texture(kind, colours[0]).save(folder / "bg.jpg", quality=93)
        return themes.ink(colours[0])
    if kind in ("solid", "gradient"):
        channels = [[int(colour[i:i + 2], 16) for i in (1, 3, 5)] for colour in colours]
        return themes.ink([sum(values) / len(channels) for values in zip(*channels)])
    if kind == "image":
        picture = ImageOps.fit(load_photo(image, 0).convert("RGB"), size, Image.Resampling.LANCZOS)
        picture.save(folder / "bg.jpg", quality=93)
        return themes.ink(np.asarray(picture.resize((32, 32)), dtype=float).reshape(-1, 3).mean(axis=0))
    return None


# ── galleries in the timeline ────────────────────────────────────────────────

GALLERIES = Path("cache") / "galleries"
_drawing: dict[str, threading.Lock] = {}
_guard = threading.Lock()


def can_draw() -> bool:
    """Whether a gallery can be drawn here.  Without a browser its photos show as collages."""
    return bool(shutil.which("node") and find_chrome())


def suits(scene: str, shapes: list[float]) -> bool:
    """Whether a scene shows this many photos of these shapes well."""
    few, many = {"gallery": (1, 5), "table": (2, 8), "film": (4, 12), "postcards": (2, 6), "mosaic": (3, 9), "stack": (2, 10), "wall": (2, 8)}[scene]
    return few <= len(shapes) <= many and (scene != "postcards" or all(shape < 1 for shape in shapes))


def gallery_scene(shapes: list[float], scenes: list[str], turn: int) -> str:
    """The theme's scenes in turn, leaving out those that do not suit the photos."""
    if not scenes:  # the running film strip is only for those who ask for it
        look = look_for(shapes)
        return look if look != "film" else "stack" if suits("stack", shapes) else "mosaic"
    fitting = [scene for scene in scenes if suits(scene, shapes)] or scenes
    return fitting[turn % len(fitting)]


def gallery_turn(items: Iterable[dict], item: dict) -> int:
    """How many galleries that follow the theme come before this one."""
    return sum(other.get("treatment") == "gallery" and not other.get("layout") and (other["at"], other["id"]) < (item["at"], item["id"]) for other in items)


def _gallery(canvas: Any, item: dict) -> tuple[Path, int, dict]:
    """The film of one gallery item, its spare frames at each end, and what it is drawn from.  Draws nothing."""
    features = canvas.features or {}
    turn = gallery_turn(canvas.items.values(), item)
    saved = themes.for_turn(features.get("gallery"), turn)
    settings = themes.resolve(saved)
    _usable(settings)
    if item.get("layout") and settings.get("album"):
        settings = themes.resolve(saved, {"scenes": [item["layout"]]})
    ground = settings["background"]
    if ground["kind"] == "footage":  # that needs a shot picked for each clip
        ground.update(kind="blur", colors=[])
    photos = canvas.photos(item)
    template = _file(canvas.job, settings["template"], "template", False) if settings["template"] and not item.get("layout") else None
    image = _file(canvas.job, ground["image"], "background picture", False) if ground["kind"] == "image" else None
    shapes = [width / max(1, height) for width, height in (upright_size(entry) for entry, _ in photos)]
    kind = "template" if template else item.get("layout") or gallery_scene(shapes, settings["scenes"], turn)
    if settings.get("album") and not item.get("layout"):
        kind = "album-page"
        if settings["album"]["variant"] is None:
            settings["album"]["variant"] = turn % 3
    size, rate = tuple(canvas.design or canvas.size), canvas.rate
    handle = max(round_frames(HANDLE_S, rate), *canvas.seen.get(item["id"], (0, 0)))
    font = canvas.title_font
    scene = _scene(kind, settings, size, rate, item["frames"], handle, font, date=_day([entry for entry, _ in photos]))
    graded = canvas.photo_grade is not None and canvas.grade is not None
    stamps = []
    for entry, path in photos:
        stat = path.stat()
        stamps.append([entry["id"], str(path), stat.st_size, stat.st_mtime_ns, entry.get("rotate_fix"), canvas.grade.key(item, entry) if graded else None])
    key = [RENDERER, _page_stamp(scene, template), scene, str(rate), stamps, title_font_stamp(font), _picture_stamp(image), canvas.size]
    name = f"{kind}-{hashlib.sha256(json.dumps(key, sort_keys=True, default=str).encode()).hexdigest()[:24]}.mp4"
    out = canvas.job.directory / GALLERIES / "{}x{}".format(*canvas.size) / name
    return out, handle, {"scene": scene, "photos": photos, "size": size, "ground": ground, "image": image, "template": template, "font": font}


def gallery_name(canvas: Any, item: dict) -> Optional[str]:
    """Names everything that decides the picture of a gallery.  None when it is shown as collages."""
    return _gallery(canvas, item)[0].name if can_draw() else None


def gallery_film(canvas: Any, item: dict) -> tuple[Path, int]:
    """The gallery as a video at the canvas size, drawn once, and the frame its own range starts at."""
    out, handle, made = _gallery(canvas, item)
    with _guard:
        lock = _drawing.setdefault(str(out), threading.Lock())
    with lock:  # both ends of a gallery can be in a transition, and those segments are rendered side by side
        if not out.is_file():
            out.parent.mkdir(parents=True, exist_ok=True)
            scene, font = made["scene"], made["font"]

            def pictures() -> Iterator[tuple[str, Image.Image]]:
                for entry, path in made["photos"]:
                    graded = canvas.photo_grade(item, entry, path) if canvas.photo_grade is not None else None
                    yield entry["id"], graded if graded is not None else load_photo(path, int(entry.get("rotate_fix") or 0))

            with tempfile.TemporaryDirectory(prefix="page-", dir=out.parent) as temporary:
                work = Path(temporary)
                _write_scene(work, scene, pictures(), {}, made["size"], made["ground"], made["image"], made["template"], font)
                try:
                    _film(work / "index.html", made["size"], canvas.rate, item["frames"] + 2 * handle, handle, out, made_at=tuple(canvas.size),
                          **(_sealed(work) if made["template"] else {}))
                except RoughCutError as exc:
                    raise RoughCutError(f"{item['id']}: {exc}") from exc
    return out, handle


def prune_galleries(canvas: Any) -> None:
    """Keep the galleries of this film at this size, and drop the ones it no longer shows."""
    folder = canvas.job.directory / GALLERIES / "{}x{}".format(*canvas.size)
    if folder.is_dir() and can_draw():
        keep = {gallery_name(canvas, item) for item in canvas.items.values() if item.get("treatment") == "gallery"}
        for path in folder.glob("*.mp4"):
            if path.name not in keep:
                path.unlink()


def gallery_notes(items: Iterable[dict], rate: Fraction) -> list[str]:
    """What the user should know about the galleries among these items."""
    galleries = [item for item in items if item.get("treatment") == "gallery"]
    notes = []
    if galleries and not can_draw():
        names = ", ".join(item["id"] for item in galleries)
        notes.append(f"{names}: drawn as animated collages, because Node.js or Chrome is not installed here. Install both to get the galleries")
    for item in galleries:
        count, seconds = 1 + len(item["panels"]), float(frames_to_seconds(item["frames"], rate))
        if seconds < SHORTEST_S * count:
            notes.append(f"{item['id']}: {count} photos in {seconds:.1f} s is too quick to take in; give it {usual_length('gallery', count):g} s or fewer photos")
    return notes


# ── themes ───────────────────────────────────────────────────────────────────

def _film_format(job: Job, media_doc: dict) -> tuple[tuple[int, int], Fraction, dict]:
    """The film's size, rate and features; before the first build, what it would get."""
    if job.timeline_file.is_file():
        timeline = load_timeline(job.timeline_file, media=media_doc)
        return tuple(timeline["size"]), parse_rate(timeline["rate"]), timeline.get("features") or {}
    from .storyboard import _default_format

    footage = [entry for entry in media_doc["files"] if entry.get("origin") != "derived"]
    rate, size = _default_format([({}, entry) for entry in footage], footage)
    size, _ = film_size_choice(size, {}, None)
    return size, parse_rate(rate), {}


def _theme_stills(job: Job, args: Any, chosen: dict) -> dict:
    media_doc = load_media(job.media_file)
    size, rate, features = _film_format(job, media_doc)
    photos = args.photos or [entry["id"] for entry in media_doc["files"] if entry["kind"] == "photo" and not entry.get("missing")][:4]
    if not photos:
        raise RoughCutError("there are no photos in this job to show a theme with")
    sheets, notes = [], []
    for name in ([args.theme] if chosen else themes.THEMES):
        request = argparse.Namespace(**{**vars(args), "theme": name, "photos": photos, "stills": True, "page": None, "clip": None,
                                        "look": None, "caption": None, "length": None,
                                        "scene": args.scene[:1] if args.scene else None})
        made = _clip(job, request, media_doc, size, rate, features, one=True)
        sheets += made["sheets"]
        notes += [note for note in made["notes"] if note not in notes]
    return {"command": "photos", "action": "theme", "ok": True, "sheets": sheets, "notes": notes,
            "next": "Show the sheets, then set the one the user picks: photos theme --theme NAME."}


def _merged(saved: Optional[dict], chosen: dict) -> dict:
    """The saved settings with this request on top."""
    value = dict(saved) if isinstance(saved, dict) else {}
    if "image" in (chosen.get("background") or {}) and value.get("background"):
        # New pictures replace the whole earlier set.
        value["background"] = {key: part for key, part in value["background"].items() if key != "images"}
    for key, part in chosen.items():
        if key == "background":
            old = value.get(key) or {}
            value[key] = part if part.get("kind") not in (None, old.get("kind")) else {**old, **part}
        elif key in ("frame", "motion"):
            value[key] = {**(value.get(key) or {}), **part}
        else:
            value[key] = part
    if "scenes" in chosen and "template" not in chosen:
        value.pop("template", None)  # asking for scenes puts the template away
    if "scenes" in chosen or "template" in chosen:
        value.pop("mix", None)
    return value


def _keep_in_job(job: Job, text: str, what: str) -> str:
    """The path to save: a file from outside is copied into the job, so the job stays whole."""
    source = _file(job, text, what)
    if not source.is_relative_to(job.directory.resolve()):
        folder = job.directory / "templates"
        folder.mkdir(exist_ok=True)
        copy = folder / f"{sha256_file(source)[:8]}-{source.name}"
        shutil.copyfile(source, copy)
        return copy.relative_to(job.directory).as_posix()
    return source.relative_to(job.directory.resolve()).as_posix()


def theme_command(args: Any) -> dict:
    """``photos theme``: list the gallery themes, show them with the job's photos, or set the film's."""
    job = job_from_args(args)
    chosen = chosen_settings(args)
    if args.catalog or args.variants or args.compare:
        from .gallery_preview import preview
        return preview(job, args, chosen)
    if args.stills:
        return _theme_stills(job, args, chosen)
    if not chosen:
        saved = None
        if job.timeline_file.is_file():
            saved = (read_json(job.timeline_file).get("features") or {}).get("gallery")
        return {"command": "photos", "action": "theme", "ok": True, "current": themes.resolve(saved), "themes": themes.THEMES, "curated": themes.CURATED,
                "scenes": list(themes.SCENES), "backgrounds": list(themes.BACKGROUNDS), "frames": list(themes.FRAMES),
                "motions": list(themes.MOTIONS), "paces": list(themes.PACES)}
    if not job.timeline_file.is_file():
        raise RoughCutError("build the storyboard first; before that, try a theme with --stills")
    from .storyboard import _load_places, commit, require_applied

    waiting = require_applied(job)
    media_doc, places = load_media(job.media_file), _load_places(job)
    timeline = load_timeline(job.timeline_file, media=media_doc, places=places)
    features = timeline.setdefault("features", {})
    value = dict(chosen) if chosen.get("theme") else _merged(features.get("gallery"), chosen)
    if any(k in chosen for k in ("presentation", "variant", "ground")) or args.motion in themes.FAMILIES:
        value.setdefault("theme", themes.DEFAULT)
        value = themes.selection(value)
        if not themes.resolve(value).get("album"):
            raise RoughCutError("choose a curated theme without a custom scene or template for album controls")
    _usable(themes.resolve(None, value))
    if chosen.get("template"):
        value["template"] = _keep_in_job(job, chosen["template"], "template")
    if (chosen.get("background") or {}).get("image"):
        value["background"] = {**value["background"], "image": _keep_in_job(job, chosen["background"]["image"], "background picture")}
    if (chosen.get("background") or {}).get("images"):
        value["background"]["images"] = [_keep_in_job(job, image, "background picture") for image in chosen["background"]["images"]]
    features["gallery"] = value
    for credit in getattr(args, "credit", None) or []:
        ledger.add_credit(job, "background", credit)
    timeline["requests"] = waiting.requests if waiting else timeline.get("requests", [])
    commit(job, timeline, media_doc, places)
    return {"command": "photos", "action": "theme", "ok": True, "revision": timeline["revision"], "current": themes.resolve(value),
            "next": "Galleries use it from the next preview. Make photo clips again with 'photos clip' to change them."}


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
