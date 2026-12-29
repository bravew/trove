"""Previews for choosing a curated gallery: the catalogue, one theme's variations, and themes side by side.

Every picture in a preview uses the same photos, aspect, length and moment, so only the design differs.
Nothing in the job changes; the sheets and the comparison video are written to ``sheets/``.
"""
from __future__ import annotations

import hashlib
import html
import io
import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path
from typing import Any, NamedTuple, Optional

from PIL import Image, ImageDraw

from . import photoclip, themes
from .common import Job, RoughCutError, display_path, frames_to_seconds, round_frames
from .fonts import font_for
from .picture import load_photo
from .timeline import load_media

LOOK = "album-page"
PHOTOS = 4  # shown when no photos are named
SETTLED = 0.9  # of the clip: the photos have arrived and the whole group is being held
LONGEST_S = 12.0  # a comparison stays short
CELL = (480, 270)  # width of one still: landscape or square, upright
PANEL = (640, 360)  # width of one theme in the comparison video
GAP, BAR = 8, 40
GROUND_COLOUR, INK = "#181818", "#ffffff"


class Cell(NamedTuple):
    label: str
    settings: dict


def preview(job: Job, args: Any, chosen: dict) -> dict:
    """``photos theme --catalog``, ``--variants`` or ``--compare``."""
    mode = "catalog" if args.catalog else "variants" if args.variants else "compare"
    cells, columns, title, notes = _cells(job, args, chosen, mode)
    photoclip._tools()  # say what is missing before anything is read or written

    media_doc = load_media(job.media_file)
    size, rate, _ = photoclip._film_format(job, media_doc)
    photos = _photos(job, media_doc, args.photos)
    pace = cells[0].settings["motion"]["pace"]
    seconds = min(LONGEST_S, photoclip.usual_length("gallery", len(photos), pace))
    shown, handle = round_frames(Fraction(str(seconds)), rate), round_frames(photoclip.HANDLE_S, rate)
    length = float(frames_to_seconds(shown, rate))

    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        rows = photoclip._write_pictures(
            ((entry["id"], load_photo(path, int(entry.get("rotate_fix") or 0))) for entry, path, _ in photos), work, size)
        pages = [_page(job, args, work, number, cell.settings, size, rate, shown, handle, rows) for number, cell in enumerate(cells)]
        scenes = [scene for _, scene in pages]
        digest = hashlib.sha256(json.dumps([mode, scenes, [stamp for *_, stamp in photos]], sort_keys=True).encode()).hexdigest()[:10]
        stem = f"gallery-{mode}-{digest}"
        stills = _moment([page for page, _ in pages], size, length * SETTLED)
        heading = f"{title} · {len(photos)} photos · {length:g} s · shown at {length * SETTLED:.1f} s"
        sheet = _sheet(stills, [cell.label for cell in cells], columns, heading, job.directory / "sheets" / f"{stem}.jpg")
        videos = []
        if mode == "compare":
            out = job.directory / "sheets" / f"{stem}.mp4"
            _side_by_side(work, [page for page, _ in pages], [cell.label for cell in cells], size, rate, shown, out)
            videos.append(display_path(out, job.directory))

    return {
        "command": "photos", "action": "theme", "ok": True, "sheets": [display_path(sheet, job.directory)],
        **({"videos": videos} if videos else {}), "seconds": round(length, 2), "photos": [entry["id"] for entry, *_ in photos], "notes": notes,
        "next": "Show the preview, then set the one the user picks: photos theme --theme NAME"
                + (" --variant 1-3 --ground 1-2." if mode == "variants" else "."),
    }


# ── what to show ─────────────────────────────────────────────────────────────

def _title(name: str) -> str:
    return name.replace("-", " ").title()


def _known(name: str) -> str:
    if name not in themes.CURATED:
        raise RoughCutError(f"there is no curated theme '{name}'; choose {', '.join(themes.CURATED)}")
    return name


def _settings(name: str, variant: int, ground: int, overrides: dict) -> dict:
    """One design as the film would resolve it."""
    request = {"edition": 2, "variant": variant, "ground": ground, "presentation": "hero-first", **overrides, "theme": name}
    settings = themes.resolve(None, request)
    if not settings.get("album"):
        raise RoughCutError("travel and lively are legacy motions. Use calm or reduced for curated previews.")
    photoclip._usable(settings)
    if settings["background"]["kind"] == "footage":
        raise RoughCutError("a preview cannot show --background footage; try it with 'photos clip --stills --backdrop MEDIA@SECONDS'")
    return settings


def _cells(job: Job, args: Any, chosen: dict, mode: str) -> tuple[list[Cell], int, str, list[str]]:
    """The designs to draw, how many go in a row, the heading and what to tell the user."""
    if mode != "catalog" and (chosen.get("scenes") or chosen.get("template")):
        raise RoughCutError(f"--{mode} shows the curated designs; leave out --scene and --template")
    overrides = {key: value for key, value in chosen.items() if key not in ("theme", "edition", "scenes", "template")}

    if mode == "catalog":
        if args.theme:
            raise RoughCutError("--catalog shows every theme; use --variants to look closer at --theme")
        notes = ["the catalogue shows each theme as designed, so the other settings were not applied"] if overrides else []
        return [Cell(_title(name), _settings(name, 0, 0, {})) for name in themes.CURATED], 4, "Gallery themes", notes

    if mode == "variants":
        if not args.theme:
            raise RoughCutError("--variants needs --theme NAME")
        name = _known(args.theme)
        design = themes.CURATED[name]
        # A part the request pins is not an axis of the sheet any more.
        variants = [overrides["variant"]] if "variant" in overrides else range(len(design["layouts"]))
        grounds = [overrides["ground"]] if "ground" in overrides else [0] if "background" in overrides else range(len(design["grounds"]))
        cells = []
        for variant in variants:
            for ground in grounds:
                behind = "your background" if "background" in overrides else f"background {ground + 1}"
                label = f"{variant + 1}. {design['layouts'][variant]} · {behind}"
                cells.append(Cell(label, _settings(name, variant, ground, {**overrides, "variant": variant, "ground": ground})))
        return cells, len(grounds), f"{_title(name)} · motions {', '.join(design['motions'])}", []

    names = list(args.compare)
    if not 2 <= len(names) <= 3 or len(set(names)) != len(names):
        raise RoughCutError("--compare takes two or three different themes")
    if args.theme:
        raise RoughCutError("--compare names its themes; leave out --theme")
    cells = [Cell(_title(_known(name)), _settings(name, 0, 0, overrides)) for name in names]
    return cells, len(cells), "Themes side by side", []


def _photos(job: Job, media_doc: dict, names: Optional[list[str]]) -> list[tuple[dict, Path, list]]:
    """``(media entry, file, stamp)`` of the photos every design shows."""
    if names:
        entries = [photoclip._find(media_doc, name) for name in names]
    else:
        entries = [entry for entry in media_doc["files"] if entry["kind"] == "photo" and not entry.get("missing")][:PHOTOS]
    if not entries:
        raise RoughCutError("there are no photos in this job to show a theme with")
    if any(entry["kind"] != "photo" for entry in entries):
        raise RoughCutError("a theme is shown with photos only")
    if len({entry["id"] for entry in entries}) != len(entries):
        raise RoughCutError("a photo is in the list twice")
    if len(entries) > photoclip.MOST:
        raise RoughCutError(f"{len(entries)} photos are too many for one gallery; name at most {photoclip.MOST}")
    job_doc = job.load()
    found = []
    for entry in entries:
        path = job.media_path(entry["path"], job_doc)
        if not path.is_file():
            raise RoughCutError(f"{entry['id']} is missing: {entry['path']}")
        stat = path.stat()
        found.append((entry, path, [entry["id"], stat.st_size, stat.st_mtime_ns, entry.get("rotate_fix")]))
    return found


# ── drawing ──────────────────────────────────────────────────────────────────

def _page(job: Job, args: Any, work: Path, number: int, settings: dict, size: tuple[int, int], rate: Fraction, shown: int, handle: int,
          rows: list[dict]) -> tuple[Path, dict]:
    """The page of one design.  All pages sit beside the photos and share them."""
    scene = photoclip._scene(LOOK, settings, size, rate, shown, handle, None)
    ground = settings["background"]
    image = photoclip._file(job, ground["image"], "background picture", bool(args.image)) if ground["kind"] == "image" else None
    # A background of the user's own is the same for every design, so one bg.jpg serves all of them.
    ink = photoclip._write_ground(work, ground, image, size)
    scene["ink"] = ink or "light"
    if ink is not None:
        scene["background"]["src"] = "bg.jpg" if (work / "bg.jpg").is_file() else None
    scene["photos"] = [{**row, "caption": []} for row in rows]
    page = work / f"design-{number:02d}.html"
    photoclip._write_page(work, scene, None).replace(page)
    return page, scene


def _moment(pages: list[Path], size: tuple[int, int], time: float) -> list[Image.Image]:
    """One picture of every page at the same moment."""
    scale = (CELL[0] if size[0] >= size[1] else CELL[1]) / size[0]

    def take(page: Path) -> Image.Image:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            process = photoclip._capture(page, size, [time], scale, folder)
            with process.stdout as stream:
                pictures = [Image.open(io.BytesIO(data)).convert("RGB") for data in photoclip._pngs(stream)]
            photoclip._finish(process, folder, "a theme preview")
        if not pictures:
            raise RoughCutError("drawing a theme preview failed: Chrome gave no picture")
        return pictures[0]

    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(take, pages))


def _sheet(pictures: list[Image.Image], labels: list[str], columns: int, title: str, out: Path) -> Path:
    width, height = pictures[0].size
    bar, line = 30, 26
    rows = (len(pictures) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * (width + GAP) - GAP, bar + rows * (height + line)), GROUND_COLOUR)
    draw = ImageDraw.Draw(sheet)
    draw.text((6, 6), title, fill=INK, font=font_for(title, 15))
    for index, (picture, label) in enumerate(zip(pictures, labels)):
        x, y = index % columns * (width + GAP), bar + index // columns * (height + line)
        sheet.paste(picture, (x, y))
        draw.text((x + 6, y + height + 4), label, fill="#dddddd", font=font_for(label, 14))
    out.parent.mkdir(exist_ok=True)
    sheet.save(out, quality=92)
    return out


def _side_by_side(work: Path, pages: list[Path], labels: list[str], size: tuple[int, int], rate: Fraction, frames: int, out: Path) -> None:
    """One video with every design in its own frame, all asked for the same moment."""
    wide = PANEL[0] if size[0] >= size[1] else PANEL[1]
    tall = round(wide * size[1] / size[0] / 2) * 2
    total = (len(pages) * (wide + GAP) - GAP, tall + BAR)
    panels = "".join(
        f'<div style="left:{number * (wide + GAP)}px"><p>{html.escape(label)}</p>'
        f'<span><iframe src="{page.name}" scrolling="no"></iframe></span></div>'
        for number, (page, label) in enumerate(zip(pages, labels)))
    together = work / "compare.html"
    together.write_text(f"""<!doctype html><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; frame-src file:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<style>
* {{ margin: 0; padding: 0; }}
html, body {{ width: {total[0]}px; height: {total[1]}px; overflow: hidden; background: {GROUND_COLOUR}; }}
div {{ position: absolute; top: 0; width: {wide}px; }}
p {{ height: {BAR}px; font: 18px/{BAR}px "Helvetica Neue", Arial, sans-serif; color: {INK}; text-align: center; }}
span {{ display: block; position: relative; width: {wide}px; height: {tall}px; overflow: hidden; }}
iframe {{ position: absolute; width: {size[0]}px; height: {size[1]}px; border: 0; transform: scale({wide / size[0]}); transform-origin: 0 0; }}
</style>
{panels}
<script>
const views = () => [...document.querySelectorAll('iframe')].map((frame) => frame.contentWindow);
window.ready = new Promise((done) => addEventListener('load', done)).then(() => Promise.all(views().map((view) => view.ready)));
window.seek = (time) => Promise.all(views().map((view) => view.seek(time)));
</script>
""", encoding="utf-8")
    out.parent.mkdir(exist_ok=True)
    photoclip._film(together, total, rate, frames, 0, out)
