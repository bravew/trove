"""Draw the labels that ``labels.py`` dressed: entrance, one still picture, exit.

A browser draws ``assets/labels/label.html`` with a transparent ground.  Without
one, Pillow draws a simpler label that fades and slides.  Either way the pictures
wait in ``cache/labels``, so the preview, the film and the editor exports share them.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterator, Optional

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFilter

from . import labels, photoclip
from . import title_themes
from .common import Job, RoughCutError, job_from_args, parse_rate, sha256_file
from .fonts import font_for, has_cjk, title_font_stamp
from .picture import SDR, TITLE_BREAK, WORKERS, Space, _draw_text, _fit, _length, frame_values, rgb_to_yuv, title_font

RENDERER = 1  # raise it when the same label would be drawn differently
CARD_RENDERER = 1  # the same for the ground of a card
PAGE = Path(__file__).resolve().parents[2] / "assets" / "labels" / "label.html"
FOLDER = Path("cache") / "labels"
ENTER_S, LEAVE_S = Fraction(7, 10), Fraction(7, 20)
SCALE = {"ribbon": 0.074, "stamp": 0.068, "ticket": 0.066, "lower-third": 0.07, "chapter": 0.076, "postcard": 0.082}  # letters, of the short side
CARD_SCALE = 1.25
_drawing: dict[str, threading.Lock] = {}
_guard = threading.Lock()


def fonts_for(item: dict, fonts: Optional[dict]) -> Optional[dict]:
    """The film's title font; postcard lettering brings holiday faces when the film chose none."""
    if fonts or item.get("style") != "postcard":
        return fonts
    return title_themes.fonts_of("holiday")[0]


def spans(frames: int, rate: Fraction) -> tuple[int, int]:
    """Frames of the entrance and of the exit.  A short label keeps a third of its time still."""
    return tuple(min(frames // 3, round(seconds * rate)) for seconds in (ENTER_S, LEAVE_S))


def picture_number(item: dict, frame: int, rate: Fraction) -> Optional[int]:
    """Which drawn picture belongs to a frame of the label.  None before it comes and after it has gone."""
    enter, leave = spans(item["frames"], rate)
    if not 0 <= frame < item["frames"]:
        return None
    return frame if frame < enter else enter if frame < item["frames"] - leave else enter + 1 + frame - (item["frames"] - leave)


def scene_of(item: dict, design: tuple[int, int], rate: Fraction, fonts: Optional[dict]) -> dict:
    """All the page needs.  How long the label stays is not in it, so a longer one is not drawn again."""
    look, style = item["look"], item["style"]
    enter, leave = spans(item["frames"], rate)
    parts = [" ".join(part.split()) for part in item["text"].split(TITLE_BREAK)]
    return {
        "width": design[0], "height": design[1], "style": style, "motion": look["motion"], "position": look["position"],
        "colors": labels.colours(style, look), "plate": look["plate"], "light": look["light"], "card": look["card"], "raised": look["raised"],
        "margin": labels.MARGIN, "scale": round(SCALE[style] * (CARD_SCALE if look["card"] else 1), 4),
        "latinScale": float((fonts or {}).get("latin_scale") or 1),
        "lines": [{"text": part, "cjk": has_cjk(part)} for part in [part for part in parts if part][:2]],
        "enter": float((enter + 1) / rate), "leave": float((leave + 1) / rate), "length": float((enter + leave + 2) / rate),
        "pictures": enter + 1 + leave,
    }


def _folder(job: Job, item: dict, size: tuple[int, int], design: tuple[int, int], rate: Fraction, fonts: Optional[dict]) -> tuple[Path, dict]:
    scene = scene_of(item, design, rate, fonts)
    drawn = sha256_file(PAGE) if photoclip.can_draw() else "pillow"
    key = json.dumps([RENDERER, drawn, scene, str(rate), title_font_stamp(fonts), size], sort_keys=True, default=str)
    return job.directory / FOLDER / "{}x{}".format(*size) / f"{scene['style']}-{hashlib.sha256(key.encode()).hexdigest()[:24]}", scene


def label_name(canvas: Any, item: dict) -> str:
    """Names everything that decides how a label is drawn."""
    return _folder(canvas.job, item, canvas.size, canvas.design or canvas.size, canvas.rate, fonts_for(item, canvas.title_font))[0].name


def pictures(job: Job, item: dict, size: tuple[int, int], design: tuple[int, int], rate: Fraction, fonts: Optional[dict]) -> list[Path]:
    """The label's transparent pictures at this size, drawn once.  See ``picture_number`` for their order."""
    fonts = fonts_for(item, fonts)
    out, scene = _folder(job, item, tuple(size), tuple(design), rate, fonts)
    names = [out / f"{number:03d}.png" for number in range(scene["pictures"])]
    with _guard:
        lock = _drawing.setdefault(str(out), threading.Lock())
    with lock:  # one label can lie over several shots, which are rendered side by side
        if not out.is_dir():
            out.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="page-", dir=out.parent) as temporary:
                work = Path(temporary)
                made = work / "made"
                made.mkdir()
                try:
                    drawn = _chrome(work, scene, size, rate, fonts) if photoclip.can_draw() else _pillow(scene, size, rate, fonts)
                    count = 0
                    for picture in drawn:
                        (made / names[count].name).write_bytes(picture)
                        count += 1
                except RoughCutError as exc:
                    raise RoughCutError(f"{item['id']}: {exc}") from exc
                if count != len(names):
                    raise RoughCutError(f"{item['id']}: {count} pictures of the label were drawn instead of {len(names)}")
                made.replace(out)
    return names


def prune_labels(canvas: Any) -> None:
    """Keep the labels of this film at this size."""
    folder = canvas.job.directory / FOLDER / "{}x{}".format(*canvas.size)
    if folder.is_dir():
        keep = {label_name(canvas, item) for item in canvas.items.values() if item.get("look")}
        for path in folder.iterdir():
            if path.is_dir() and path.name not in keep:
                shutil.rmtree(path, ignore_errors=True)


def label_notes(items: Any) -> list[str]:
    """What the user should know about the labels among these items."""
    names = list(dict.fromkeys(item["id"] for item in items if item.get("look")))
    if names and not photoclip.can_draw():
        return [f"{', '.join(names)}: drawn as simpler labels that fade and slide, because Node.js or Chrome is not installed here. Install both to get the full styles"]
    return []


# ── drawing ──────────────────────────────────────────────────────────────────

def _times(scene: dict, rate: Fraction) -> list[float]:
    return [float((number + 1) / rate) for number in range(scene["pictures"])]


def _chrome(work: Path, scene: dict, size: tuple[int, int], rate: Fraction, fonts: Optional[dict]) -> Iterator[bytes]:
    page = photoclip._write_page(work, scene, fonts, PAGE)
    process = photoclip._capture(page, (scene["width"], scene["height"]), _times(scene, rate), size[0] / scene["width"], work, alpha=True)
    with process.stdout as stream:
        for data in photoclip._pngs(stream):
            with Image.open(io.BytesIO(data)) as picture:
                if picture.size == tuple(size):
                    yield data
                    continue
                # The size is rounded to whole pixels in a slightly other way there.
                out = io.BytesIO()
                picture.convert("RGBA").resize(size, Image.Resampling.LANCZOS).save(out, "PNG")
            yield out.getvalue()
    photoclip._finish(process, work, "the label")


def _pillow(scene: dict, size: tuple[int, int], rate: Fraction, fonts: Optional[dict]) -> Iterator[bytes]:
    art = draw_simple(scene, size, fonts)
    from_side = 1 if scene["position"].endswith("right") else -1
    for when in _times(scene, rate):
        come = 1 - (1 - min(1.0, when / scene["enter"])) ** 3
        go = min(1.0, (scene["length"] - when) / scene["leave"])
        shift = round((1 - come) * min(size) * 0.08)
        moved = (from_side * shift, 0) if scene["motion"] in ("slide", "wipe") else (0, shift) if scene["motion"] in ("rise", "pop") else (0, 0)
        layer = Image.new("RGBA", size, (0, 0, 0, 0))
        layer.paste(art, moved)
        opacity = min(come, go)
        if opacity < 1:
            layer.putalpha(layer.getchannel("A").point(lambda value, share=opacity: round(value * share)))
        out = io.BytesIO()
        layer.save(out, "PNG", compress_level=1)
        yield out.getvalue()


def draw_simple(scene: dict, size: tuple[int, int], fonts: Optional[dict] = None) -> Image.Image:
    """The label at rest, drawn without a browser: its words on their ground, inside the safe area."""
    width, height = size
    side, style, colour = min(size), scene["style"], {name: value for name, value in scene["colors"].items() if value.startswith("#")}
    row = "top" if scene["position"].startswith("top") else "bottom" if scene["position"].startswith("bottom") else "middle"
    column = "left" if scene["position"].endswith("left") else "right" if scene["position"].endswith("right") else "middle"
    edge_x, edge_y = round(width * scene["margin"]), round(height * scene["margin"])
    pad = round(side * scene["scale"] * 0.4)
    room = round((width - 2 * edge_x) * (1 if width < height or column == "middle" else 0.66)) - 2 * pad - round(side * 0.03)
    probe = ImageDraw.Draw(Image.new("L", (1, 1)))
    ground = {"ribbon": colour.get("fill"), "stamp": colour.get("fill2"), "ticket": colour.get("fill2")}.get(style)
    ink = {"ribbon": colour.get("ink"), "stamp": colour.get("fill"), "ticket": colour.get("ink2")}.get(style, colour.get("ink"))
    rows = []
    for number, line in enumerate(scene["lines"]):
        points = round(side * scene["scale"] * (0.56 if number else 1.5 if style in ("chapter", "postcard") else 1))
        lines, font, outline, points = _fit(probe, line["text"], points, (room, round(height * (0.4 if scene["card"] else 0.2))), not number, fonts)
        line_ink = colour["ink2"] if number and style == "postcard" else ink
        rows += [(text, font, outline, line_ink, round(points * 1.25)) for text in lines]
    wide = round(max(_length(probe, text, font) for text, font, *_ in rows)) + 2 * pad
    tall = sum(row[-1] for row in rows) + round(1.4 * pad)
    bar = 0 if style in ("chapter", "stamp", "postcard") else max(3, round(side * 0.012))
    left = edge_x if column == "left" else width - edge_x - wide - bar if column == "right" else (width - wide - bar) // 2
    floor = round(height * 0.2) if scene["raised"] and row == "bottom" else edge_y
    top = edge_y if row == "top" else height - floor - tall if row == "bottom" else (height - tall) // 2
    art = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(art)
    box = (left, top, left + bar + wide, top + tall)
    if ground:
        draw.rectangle(box, fill=ground)
    elif scene["plate"]:
        draw.rounded_rectangle(box, radius=pad // 2, fill=(12, 14, 18, 168))
    if style == "stamp":
        draw.rectangle([box[0] + pad // 4, box[1] + pad // 4, box[2] - pad // 4, box[3] - pad // 4], outline=colour["fill"], width=max(2, pad // 8))
    if bar:
        draw.rectangle((left, top, left + bar, top + tall), fill=colour["ink"] if style == "ribbon" else colour["fill"])
    y = top + round(0.7 * pad)
    places = []
    for text, font, outline, line_ink, step in rows:
        space = wide - 2 * pad - _length(probe, text, font)
        places.append((left + bar + pad + (space / 2 if column == "middle" or style == "stamp" else 0), y, text, font, outline, line_ink))
        y += step
    if style == "postcard":
        rim = max(2, round(side * scene["scale"] * 0.07))
        drop = max(2, round(side * scene["scale"] * 0.07))
        for x, y_at, text, font, outline, line_ink in places:
            _draw_text(draw, (x, y_at + drop), text, font, fill=colour["lift"], stroke_width=outline + rim, stroke_fill=colour["lift"])
            _draw_text(draw, (x, y_at), text, font, fill=colour["rim"], stroke_width=outline + rim, stroke_fill=colour["rim"])
            _draw_text(draw, (x, y_at), text, font, fill=line_ink, stroke_width=outline, stroke_fill=line_ink)
        return art
    if not ground and not scene["plate"] and not scene["card"]:
        dark = (0, 0, 0, 190) if scene["light"] else (255, 255, 255, 190)
        soft = Image.new("RGBA", size, (*dark[:3], 0))  # the same colour where it is clear, or the glow turns grey
        for x, y_at, text, font, outline, _ in places:
            _draw_text(ImageDraw.Draw(soft), (x, y_at), text, font, fill=dark, stroke_width=outline + 2, stroke_fill=dark)
        art = Image.alpha_composite(soft.filter(ImageFilter.GaussianBlur(max(1, side / 200))), art)
        draw = ImageDraw.Draw(art)
    for x, y_at, text, font, outline, line_ink in places:
        _draw_text(draw, (x, y_at), text, font, fill=(*ImageColor.getrgb(line_ink), 255), stroke_width=outline, stroke_fill=(*ImageColor.getrgb(line_ink), 255))
    return art


# ── the ground of a card ─────────────────────────────────────────────────────

def card_ground(under: Optional[np.ndarray], size: tuple[int, int], space: Space = SDR) -> np.ndarray:
    """A dark, very soft version of the shot beside the card.  White words can always be read on it."""
    if under is None:
        return rgb_to_yuv(Image.new("RGB", size, (12, 12, 14)), space)
    width, height = size
    steps, kind = frame_values(space)
    white = float(rgb_to_yuv(Image.new("RGB", (2, 2), "white"), space)[0]) / steps
    luma, chroma = width * height, width * height // 4
    values = under.astype(np.float32) / steps
    # A little noise, always the same, so the soft shades do not show as bands.
    noise = np.random.default_rng(1).random(values.size, dtype=np.float32) - 0.5
    out = np.empty_like(values)
    for start, count, shape in ((0, luma, (height, width)), (luma, chroma, (height // 2, width // 2)), (luma + chroma, chroma, (height // 2, width // 2))):
        small = Image.fromarray(values[start:start + count].reshape(shape)).resize((24, max(8, round(24 * height / width))), Image.Resampling.BOX)
        soft = np.asarray(small.resize((shape[1], shape[0]), Image.Resampling.BICUBIC), dtype=np.float32).ravel()
        if start:
            out[start:start + count] = 128 + (soft - 128) * 0.45
        else:
            share = (soft - 16) / (white - 16) * 0.55
            out[start:start + count] = 16 + np.clip(0.36 * np.tanh(share / 0.36), 0, None) * (white - 16)
    return (out * steps + noise).round().clip(0, 256 * steps - 1).astype(kind)


# ── the command ──────────────────────────────────────────────────────────────

def _shown_titles(timeline: dict, text: Optional[str]) -> dict:
    """A copy with two titles over the picture and one card.  Without any title over it, the first shot gets one."""
    from .timeline import main_track

    main = main_track(timeline)
    found = {track["id"]: [item for item in track["items"] if item["type"] == "title"] for track in timeline["tracks"]}
    card = found.pop(main["id"])[:1]
    over = [] if text else [item for items in found.values() for item in items][:2]
    chosen = {item["id"] for item in (*card, *over)}
    tracks = [{**track, "items": [item for item in track["items"] if item["type"] != "title" or item["id"] in chosen]} for track in timeline["tracks"]]
    if not over:
        shot = next((item for item in main["items"] if item["type"] != "title"), None)
        if shot is None:
            raise RoughCutError("there is no shot in the cut to show a title over")
        words = text or (card[0]["text"] if card else timeline.get("title") or "A new day")
        tracks.append({"id": "sample", "kind": "video", "role": "overlay", "items": [
            {"id": "sample", "type": "title", "text": words, "at": shot["at"], "frames": shot["frames"]}]})
    return {**timeline, "tracks": tracks}


def _stills(job: Job, timeline: dict, media_doc: dict, chosen: dict, text: Optional[str]) -> dict:
    """One sheet: each style over the film's own pictures, while it comes in and at rest."""
    from .timeline import iter_items, main_track

    rate, design, fonts = parse_rate(timeline["rate"]), tuple(timeline["size"]), title_font(job, timeline.get("features") or {})
    size = tuple(max(2, round(side * 480 / max(design)) // 2 * 2) for side in design)
    features = timeline.get("features") or {}
    base = _shown_titles(timeline, text)
    cards = {item["id"] for item in main_track(base)["items"]}
    seen: dict = {}
    rows: list[tuple[str, list[dict]]] = []
    for style in ([chosen["style"]] if chosen.get("style") else labels.STYLES):
        accent = (features.get("labels") or {}).get("accent")
        film = {**base, "features": {**features, "labels": {**({"accent": accent} if accent else {}), **chosen, "style": style}}, "tracks": [
            {**track, "items": [{key: value for key, value in item.items() if key not in (*labels.KEYS, "sampled")} if item["type"] == "title" else item
                                for item in track["items"]]} for track in base["tracks"]]}
        labels.sample(job, film, media_doc, seen)
        titles = [item for _, item in iter_items(labels.dress(film)) if item["type"] == "title"]
        over = [item for item in titles if item["id"] not in cards]
        rows.append((f"{style}, {over[0]['look']['motion']}", over))
        alone = [item for item in titles if item["id"] in cards]
    if alone:  # the same in every style but its colour
        rows.append((f"a title on its own: {alone[0]['style']}, {alone[0]['look']['motion']}", alone))

    def cells(item: dict) -> list[Image.Image]:
        """The label coming in and at rest."""
        under = seen.get(item["id"])
        ground = under.convert("RGB").resize(size, Image.Resampling.LANCZOS) if under else Image.new("RGB", size, (40, 42, 46))
        if item["look"]["card"]:
            ground = Image.fromarray(np.uint8(np.clip(np.asarray(ground.filter(ImageFilter.GaussianBlur(size[0] / 12)), float) * 0.5, 0, 90)))
        names, enter = pictures(job, item, size, design, rate, fonts), spans(item["frames"], rate)[0]
        made = []
        for number in (enter // 4, enter):
            with Image.open(names[number]) as picture:
                made.append(Image.alpha_composite(ground.convert("RGBA"), picture.convert("RGBA")).convert("RGB"))
        return made

    with ThreadPoolExecutor(WORKERS) as pool:
        drawn = list(pool.map(lambda pair: (pair[0], [cell for item in pair[1] for cell in cells(item)]), rows))
    bar = 24
    sheet = Image.new("RGB", (max(len(row) for _, row in drawn) * (size[0] + 6) - 6, len(drawn) * (size[1] + bar + 6)), "#181818")
    draw = ImageDraw.Draw(sheet)
    for index, (said, row) in enumerate(drawn):
        y = index * (size[1] + bar + 6)
        draw.text((6, y + 4), f"{said}   (coming in, then at rest)", fill="#ffffff", font=font_for(said, 14))
        for column, cell in enumerate(row):
            sheet.paste(cell, (column * (size[0] + 6), y + bar))
    job.sheets_dir.mkdir(exist_ok=True)
    out = job.sheets_dir / "labels.jpg"
    sheet.save(out, quality=90)
    shutil.rmtree(job.directory / FOLDER / "{}x{}".format(*size), ignore_errors=True)
    return {"command": "labels", "ok": True, "sheets": [f"sheets/{out.name}"], "notes": label_notes(item for _, row in rows for item in row),
            "next": "Show the sheet, then set the one the user picks: labels --style NAME."}


def run_labels_command(args: argparse.Namespace) -> dict:
    """``labels``: list the styles, show them over the film's pictures, or set the film's."""
    from .storyboard import _load_places, commit, require_applied
    from .timeline import load_media, load_timeline

    job = job_from_args(args)
    chosen = {key: value for key in labels.KEYS if (value := getattr(args, key)) is not None}
    if not job.timeline_file.is_file():
        raise RoughCutError("build the storyboard first; the draft can set the look with \"labels\": \"ribbon\"")
    media_doc, places = load_media(job.media_file), _load_places(job)
    timeline = load_timeline(job.timeline_file, media=media_doc, places=places)
    saved = (timeline.get("features") or {}).get("labels")
    if args.stills:
        if chosen.get("style") in labels.CLASSIC:
            raise RoughCutError(f"{chosen['style']} does not move and has no sheet; look at it in the preview")
        return _stills(job, timeline, media_doc, chosen, args.text)
    if not chosen:
        return {"command": "labels", "ok": True, "current": saved or {"style": "plain"}, "styles": [*labels.STYLES, *labels.CLASSIC],
                "motions": list(labels.MOTIONS), "positions": list(labels.POSITIONS), "usual_motion": labels.USUAL_MOTION}
    waiting = require_applied(job)
    # Another style starts afresh; the same one keeps what was set before.
    value = {**(saved or {}), **chosen} if chosen.get("style") in (None, (saved or {}).get("style")) else chosen
    value.setdefault("style", labels.DEFAULT["style"])
    problems = labels.validate(value)
    if problems:
        raise RoughCutError("; ".join(problems))
    timeline.setdefault("features", {})["labels"] = value
    timeline["requests"] = waiting.requests if waiting else timeline.get("requests", [])
    commit(job, timeline, media_doc, places)
    own = [item["id"] for track in timeline["tracks"] for item in track["items"] if item["type"] == "title" and item.get("style")]
    return {"command": "labels", "ok": True, "revision": timeline["revision"], "current": value,
            "notes": [f"{', '.join(own)} keep the style they were given: change them with 'shot ID --style NAME', or --style film to follow the film"] if own else [],
            "next": "Titles use it from the next preview."}
