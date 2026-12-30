"""Labels: animated titles whose colour, place and motion suit the film.

This module decides how a label looks.  ``labelfilm.py`` draws it.

A title without a style of its own follows ``features.labels``, so one change
turns every such title.  A film without that setting keeps its plain titles.
What the footage under a label says (its colour, its calmest corner) is measured
once, when the cut is saved, and kept in ``sampled`` on the item.  So the preview
and every export draw the same label.  What the user asks for always wins.
"""
from __future__ import annotations

import colorsys
import re
from typing import Any, Iterable, Optional

import numpy as np
from PIL import Image

from .common import Job, RoughCutError, parse_fraction, parse_rate, frames_to_seconds

STYLES = ("ribbon", "stamp", "ticket", "lower-third", "chapter", "postcard")
CLASSIC = ("plain", "big", "label", "poster")  # drawn by picture.py, as they always were
MOTIONS = ("slide", "rise", "wipe", "pop", "fade")
POSITIONS = ("top-left", "top", "top-right", "left", "center", "right", "bottom-left", "bottom", "bottom-right")
KEYS = ("style", "motion", "position", "accent")
DEFAULT = {"style": "ribbon"}  # what a new project starts with
CARD = "chapter"  # a title on its own, when it follows the film
USUAL_MOTION = {"ribbon": "slide", "stamp": "pop", "ticket": "slide", "lower-third": "rise", "chapter": "rise", "postcard": "pop"}
ACCENT = "#ffc43d"
HEX = re.compile(r"#[0-9a-fA-F]{6}")
MARGIN = 0.05  # nothing to read comes closer to an edge than this share of the picture
CONTRAST = 4.5  # WCAG for small text; large text needs 3
LIGHT, DARK, PAPER = "#fafafa", "#101216", "#f6efe0"
PLATE = "rgba(12, 14, 18, 0.66)"
SEA_BLUE, CORAL = "#0b4f75", "#ff6f61"  # the outline and the drop shadow of postcard lettering
# Where a style looks for a calm area, best first, and the share of the picture it takes there.
PLACES = {
    "ribbon": (("bottom-left", "top-left", "bottom-right", "top-right"), (0.5, 0.22)),
    "ticket": (("bottom-left", "bottom-right", "top-left", "top-right"), (0.48, 0.24)),
    "stamp": (("top-right", "bottom-right", "top-left", "bottom-left"), (0.38, 0.28)),
    "lower-third": (("bottom-left", "bottom-right"), (0.5, 0.24)),
    "chapter": (("center",), (0.7, 0.4)),
    "postcard": (("bottom", "top", "bottom-left", "bottom-right"), (0.7, 0.3)),
}


# ── what was asked ───────────────────────────────────────────────────────────

def validate(value: Any) -> list[str]:
    """What is wrong with ``features.labels``, or with the settings of one title."""
    if not isinstance(value, dict):
        return ["must hold a style"]
    errors = [f"has an unknown key '{key}'" for key in value if key not in KEYS]
    for key, allowed in (("style", (*CLASSIC, *STYLES)), ("motion", MOTIONS), ("position", POSITIONS)):
        if value.get(key) is not None and value[key] not in allowed:
            errors.append(f"{key} must be one of {', '.join(allowed)}")
    if value.get("accent") is not None and not (isinstance(value["accent"], str) and HEX.fullmatch(value["accent"])):
        errors.append("accent must look like '#c42c1e'")
    more = [key for key in KEYS[1:] if value.get(key) is not None]
    if value.get("style") in CLASSIC and more:
        errors.append(f"the style {value['style']} has no {' or '.join(more)}; those belong to {', '.join(STYLES)}")
    return errors


def validate_item(item: dict) -> list[str]:
    own = {key: item[key] for key in KEYS if key in item}
    errors = validate(own)
    sampled = item.get("sampled")
    if sampled is not None:
        if not isinstance(sampled, dict):
            errors.append("sampled must be an object")
        else:
            errors += [f"sampled: {problem}" for problem in validate({key: sampled[key] for key in ("position", "accent") if key in sampled})]
    return errors


def read_words(text: str) -> dict:
    """``ribbon slide top-left #2a9d8f`` in any order.  Empty follows the film."""
    found: dict[str, str] = {}
    for word in re.sub(r"[,;]", " ", str(text or "")).split():
        low = word.lower()
        key = ("style" if low in (*CLASSIC, *STYLES) else "motion" if low in MOTIONS else "position" if low in POSITIONS
               else "accent" if HEX.fullmatch(low) else None)
        if key is None:
            raise ValueError(f"{word!r} is no style, motion, place or colour; styles are {', '.join((*CLASSIC, *STYLES))}, motions {', '.join(MOTIONS)}, "
                             f"places {', '.join(POSITIONS)}, and a colour looks like #2a9d8f")
        if key in found:
            raise ValueError(f"{found[key]!r} and {word!r} cannot both be the {key}")
        found[key] = low
    return found


def words_of(item: dict) -> str:
    return " ".join(str(item[key]) for key in KEYS if item.get(key))


def give(timeline: dict, item: dict, wanted: dict, card: Optional[bool] = None) -> None:
    """Give a title these settings and no others.  Raises ``ValueError`` for one that would do nothing."""
    if item["type"] != "title":
        raise ValueError("only a title has a style")
    problems = validate(wanted)
    if problems:
        raise ValueError("; ".join(problems))
    card = item["id"] in _cards(timeline) if card is None else card
    style = style_of(wanted, timeline.get("features"), card)
    if style not in STYLES and any(key in wanted for key in KEYS[1:]):
        raise ValueError(f"the film's titles are {style}, which has no motion, place or colour; name a style too: {', '.join(STYLES)}")
    for key in KEYS:
        item.pop(key, None)
    item.update(wanted)


def settings(draft: dict, previous: Optional[dict]) -> Optional[dict]:
    """``features.labels`` for this build.  None leaves a cut from before labels as it was."""
    asked, saved = draft.get("labels"), ((previous or {}).get("features") or {}).get("labels")
    if asked is None:
        return saved if saved is not None or previous else dict(DEFAULT)
    value = {"style": asked} if isinstance(asked, str) else asked
    problems = validate(value)
    if problems:
        raise ValueError("; ".join(problems))
    return dict(value)


# ── how each title looks ─────────────────────────────────────────────────────

def style_of(item: dict, features: Optional[dict], card: bool) -> str:
    if item.get("style"):
        return item["style"]
    film = ((features or {}).get("labels") or {}).get("style") or "plain"
    # Postcard lettering carries its own outline, so it also serves a title on its own.
    return CARD if card and film in STYLES and film != "postcard" else film


def _cards(timeline: dict) -> set[str]:
    from .timeline import main_track

    return {item["id"] for item in main_track(timeline)["items"] if item["type"] == "title"}


def dress(timeline: dict) -> dict:
    """A copy for drawing, in which every title says how it looks.  It is never saved."""
    features, cards = timeline.get("features") or {}, _cards(timeline)
    film = features.get("labels") or {}
    subtitles = [i for t in timeline["tracks"] for i in t.get("items", []) if i.get("style") == "subtitle"]

    def dressed(item: dict) -> dict:
        if item["type"] != "title" or item.get("bookend") or item.get("style") == "subtitle":
            return item
        card = item["id"] in cards
        style = style_of(item, features, card)
        if style not in STYLES:
            return {**item, "style": style}
        sampled = item.get("sampled") or {}
        own_font = (features.get("title_font") or {}).get("accent")
        accent = item.get("accent") or film.get("accent") or own_font or sampled.get("accent") or ACCENT
        position = item.get("position") or (None if card else film.get("position")) or (None if card else sampled.get("position"))
        end = item["at"] + item["frames"]
        return {**item, "style": style, "look": {
            "motion": item.get("motion") or film.get("motion") or USUAL_MOTION[style],
            "accent": accent.lower(), "position": position or ("center" if card else PLACES[style][0][0]), "card": card,
            # Nothing measured, nothing known: then the words bring their own ground.
            "plate": False if card else bool(sampled.get("plate", True)), "light": True if card else bool(sampled.get("light", True)),
            "raised": not card and any(line["at"] < end and item["at"] < line["at"] + line["frames"] for line in subtitles),
        }}

    return {**timeline, "tracks": [{**track, "items": [dressed(item) for item in track.get("items", [])]} for track in timeline["tracks"]]}


def styled_titles(timeline: dict) -> list[dict]:
    """The titles that are more than plain words."""
    return [item for track in dress(timeline)["tracks"] for item in track["items"] if item["type"] == "title" and item.get("style", "plain") not in ("plain", "subtitle")]


def card_grounds(timeline: dict) -> dict[str, tuple[str, int]]:
    """For each label on a card, the footage behind it: ``(item, programme frame)`` of the shot after it, else before."""
    from .timeline import main_track

    main = sorted(main_track(timeline)["items"], key=lambda i: i["at"])
    found = {}
    for index, item in enumerate(main):
        if item["type"] != "title" or item.get("style") not in STYLES:
            continue
        after = next((other for other in main[index + 1:] if other["type"] != "title"), None)
        before = next((other for other in reversed(main[:index]) if other["type"] != "title"), None)
        if after:
            found[item["id"]] = (after["id"], after["at"])
        elif before:
            found[item["id"]] = (before["id"], before["at"] + before["frames"] - 1)
    return found


# ── colour ───────────────────────────────────────────────────────────────────

def rgb(colour: str) -> tuple[int, int, int]:
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))


def _hex(parts: Iterable[float]) -> str:
    return "#" + "".join(f"{min(255, max(0, round(part))):02x}" for part in parts)


def luminance(colour: Any) -> Any:
    """Relative luminance (WCAG) of ``#rrggbb`` or of an array of 0-255 pixels."""
    values = np.asarray(rgb(colour) if isinstance(colour, str) else colour, dtype=float) / 255
    linear = np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4)
    return linear @ np.array([0.2126, 0.7152, 0.0722])


def contrast(one: Any, other: Any) -> float:
    a, b = float(luminance(one)), float(luminance(other))
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def ink_on(colour: str) -> str:
    return max((LIGHT, DARK), key=lambda ink: contrast(ink, colour))


def against(colour: str, ground: str, wanted: float = CONTRAST) -> str:
    """The colour, darker or lighter only as far as it takes to be read on this ground."""
    hue, light, full = colorsys.rgb_to_hls(*(part / 255 for part in rgb(colour)))
    step = -0.02 if float(luminance(ground)) > 0.18 else 0.02
    end = 0.0 if step < 0 else 1.0
    while contrast(colour, ground) < wanted and light != end:
        light = min(1.0, max(0.0, light + step))
        colour = _hex(part * 255 for part in colorsys.hls_to_rgb(hue, light, full))
    return colour


def colours(style: str, look: dict) -> dict:
    """Every colour of a label.  Words always stand out from what is behind them."""
    accent = look["accent"]
    ink = LIGHT if look["light"] or look["plate"] else DARK
    if style == "ribbon":
        return {"fill": accent, "ink": ink_on(accent), "fill2": DARK, "ink2": LIGHT}
    if style == "stamp":
        return {"fill": against(accent, PAPER), "ink": LIGHT, "fill2": PAPER, "ink2": DARK}
    if style == "ticket":
        return {"fill": accent, "ink": ink_on(accent), "fill2": PAPER, "ink2": DARK}
    if style == "postcard":  # white letters over any picture; the accent colours the second line
        return {"ink": LIGHT, "ink2": against(accent, SEA_BLUE), "rim": SEA_BLUE, "lift": CORAL}
    # Here the colour is only a bar or a rule, on the dark ground that white words have or the light one of dark words.
    return {"fill": against(accent, DARK if ink == LIGHT else LIGHT, 3), "ink": ink, "plate": PLATE}


# ── what the footage says ────────────────────────────────────────────────────

def accent_of(pictures: list[Image.Image]) -> Optional[str]:
    """The strongest colour in the pictures, made clear enough for a label.  None for grey ones."""
    pixels = np.concatenate([np.asarray(p.convert("RGB").resize((96, 54), Image.Resampling.BOX).convert("HSV"), dtype=float).reshape(-1, 3) for p in pictures]) / 255
    hue, full, value = pixels.T
    weight = full ** 1.5 * value * (value > 0.2) * (full > 0.18)
    if weight.mean() < 0.02:
        return None
    bins = np.bincount((hue * 24).astype(int) % 24, weights=weight, minlength=24)
    best = int(np.argmax(bins + 0.5 * (np.roll(bins, 1) + np.roll(bins, -1))))
    away = (hue * 24 - best - 0.5 + 12) % 24 - 12
    near = weight * (np.abs(away) < 1.5)
    centre = ((best + 0.5 + float((away * near).sum() / near.sum())) / 24) % 1
    strong = float((full * near).sum() / near.sum())
    level = float((value * near).sum() / near.sum())
    lightness = min(0.56, max(0.4, level * (1 - strong / 2)))
    return _hex(part * 255 for part in colorsys.hls_to_rgb(centre, lightness, min(0.85, max(0.5, strong))))


def area(position: str, share: tuple[float, float], size: tuple[int, int]) -> tuple[slice, slice]:
    """Rows and columns a label takes at a position."""
    width, height = size
    wide, tall = round(width * min(share[0], 1 - 2 * MARGIN)), round(height * share[1])
    edge_x, edge_y = round(width * MARGIN), round(height * MARGIN)
    left = edge_x if position.endswith("left") else width - edge_x - wide if position.endswith("right") else (width - wide) // 2
    top = edge_y if position.startswith("top") else height - edge_y - tall if position.startswith("bottom") else (height - tall) // 2
    return slice(top, top + tall), slice(left, left + wide)


def measure(pictures: list[Image.Image], style: str, position: Optional[str] = None) -> dict:
    """Where a label fits these pictures, in which colour, and whether its words need a ground."""
    size = (160, max(16, round(160 * pictures[0].height / pictures[0].width)))
    stack = np.stack([np.asarray(p.convert("RGB").resize(size, Image.Resampling.BOX), dtype=float) for p in pictures])
    grey = stack @ np.array([0.299, 0.587, 0.114])
    down, across = np.gradient(grey, axis=(1, 2))
    busy = np.hypot(down, across).mean(axis=0) + 0.5 * grey.std(axis=0)
    places, share = PLACES[style]
    if size[0] < size[1]:
        share = (0.9, share[1] * 0.7)
    if position is None:
        # A place further down the list has to be clearly calmer to win.
        position = min(places, key=lambda p: float(busy[area(p, share, size)].mean()) * (1 + 0.12 * places.index(p)) + 0.4 * places.index(p))
    rows, columns = area(position, share, size)
    ground = luminance(stack[:, rows, columns])
    dark, bright = np.percentile(ground, (3, 97))
    on_light, on_dark = (dark + 0.05) / (float(luminance(DARK)) + 0.05), (float(luminance(LIGHT)) + 0.05) / (bright + 0.05)
    result = {"position": position, "light": bool(on_dark >= CONTRAST or on_light < CONTRAST), "plate": bool(max(on_dark, on_light) < CONTRAST)}
    accent = accent_of(pictures)
    return {**result, "accent": accent} if accent else result


def _beneath(timeline: dict, item: dict, card: bool) -> Optional[tuple[dict, list[int]]]:
    """The picture under a label and three programme frames of it."""
    from .timeline import items_by_id, main_track

    if card:
        host = card_grounds({**timeline, "tracks": [{**t, "items": [{**i, "style": CARD} if i["id"] == item["id"] else i for i in t["items"]]}
                                                    if t is main_track(timeline) else t for t in timeline["tracks"]]}).get(item["id"])
        return (items_by_id(timeline)[host[0]], [host[1]]) if host else None
    frames = [item["at"] + item["frames"] * share // 10 for share in (1, 5, 9)]
    for track in reversed(timeline["tracks"]):  # what lies on top is what is seen
        if track.get("kind") != "video" or not track.get("enabled", True):
            continue
        for host in track.get("items", []):
            if host["type"] != "title" and host["at"] <= frames[1] < host["at"] + host["frames"]:
                last = host["at"] + host["frames"] - 1
                return host, [min(last, max(host["at"], frame)) for frame in frames]
    return None


def sample(job: Job, timeline: dict, media_doc: dict, seen: Optional[dict] = None) -> None:
    """Measure the footage under every label that has not been measured there yet.

    ``seen`` collects the pictures: by file and time, and the middle one by title.
    """
    seen = {} if seen is None else seen
    from . import captures
    from .timeline import GROUPS, iter_items, media_index

    features, cards = timeline.get("features") or {}, _cards(timeline)
    media, rate, job_doc = media_index(media_doc), parse_rate(timeline["rate"]), None
    for _, item in iter_items(timeline):
        if item["type"] != "title":
            continue
        card = item["id"] in cards
        style = style_of(item, features, card)
        if style not in STYLES:
            item.pop("sampled", None)
            continue
        beneath = _beneath(timeline, item, card)
        if beneath is None:
            item.pop("sampled", None)
            continue
        host, frames = beneath
        position = item.get("position") or (None if card else (features.get("labels") or {}).get("position"))
        entry = media[host["media"]]
        moving = entry["kind"] != "photo"
        start = parse_fraction(host["in"]) if moving else 0
        times = [round(float(start + frames_to_seconds(frame - host["at"], rate)), 3) for frame in frames] if moving else [0]
        # A trim of a moment changes nothing; another part of the footage is measured again.
        mark = [style, host["media"], position, round(times[len(times) // 2])]
        if (item.get("sampled") or {}).get("for") == mark:
            continue
        item.pop("sampled", None)
        try:
            job_doc = job_doc or job.load()
            for when in times:
                if (entry["id"], when) not in seen:
                    seen[entry["id"], when] = captures.still(job, job_doc, entry, when)
            pictures = [seen[entry["id"], when] for when in times]
            seen[item["id"]] = pictures[len(pictures) // 2]
            found = measure(pictures, style, position)
        except (RoughCutError, OSError, ValueError, StopIteration):
            continue  # the label then brings its own ground, in the usual colour
        if host.get("treatment") in GROUPS:  # several moving photos: no part of the picture stays calm
            found.update(position=position or PLACES[style][0][0], plate=True, light=True)
        item["sampled"] = {"for": mark, **found}
