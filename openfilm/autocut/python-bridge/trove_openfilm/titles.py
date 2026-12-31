"""Turn Trove title items into editable OpenFilm pages, not baked images."""
from __future__ import annotations

from fractions import Fraction
from types import SimpleNamespace

from roughcut import labelfilm, labels, picture
from roughcut.common import RoughCutError
from roughcut.fonts import has_cjk
from roughcut.timeline import main_track

from .labelpage import write_page

# Positions and relative type sizes from roughcut.picture's classic title layouts.
_CLASSIC = {
    # scale, second scale (of short side), position, safe margin, width, height
    "plain": (.06, .06, "bottom", .12, .80, .70),
    "big": (.15, .062, "center", .05, .86, .45),
    "label": (.066, .046, "top-left", .05, .60, .20),
    "poster": (.20, .062, "bottom", .05, .86, .26),
    "subtitle": (.052, .048, "bottom", .05, .86, .20),
}


def _dressed(item: dict, ctx: SimpleNamespace, card: bool, subtitles: list[dict]) -> dict:
    if item.get("look") and item.get("style") in labels.STYLES:
        return item
    # Give Trove the real features and neighbouring subtitle timing, but not other
    # undecorated titles: one malformed item must not stop its neighbours exporting.
    return labels.dress({"features": ctx.timeline.get("features"), "tracks": [
        {"kind": "video", "role": "main", "items": [item] if card else []},
        {"kind": "video", "role": "overlay", "items": [*subtitles, *([] if card else [item])]},
    ]})["tracks"][0 if card else 1]["items"][-1]


def _classic_scene(item: dict, size: tuple[int, int], rate: Fraction, fonts: dict | None, card: bool, raised: bool) -> dict:
    style = item.get("style") or "plain"
    scale, second, position, margin, room, tall = _CLASSIC[style]
    if style == "plain" and card:
        scale = second = .085
        position = "center"
    if style == "label":
        # The label's top edge is a little lower than its left edge.
        margin = .05
    stops = picture.FADES_S.get(style, ())
    enter, leave = (tuple(max(1, min(item["frames"] // 3, round(rate * seconds))) / rate for seconds in stops)
                    if stops else (0, 0))
    text = item["text"]
    parts = ([text.replace(picture.TITLE_BREAK, " · ")] if style == "plain" else
             text.split("\n", 1) if style == "subtitle" else text.split(picture.TITLE_BREAK, 1))
    return {
        "width": size[0], "height": size[1], "style": "classic", "variant": style, "motion": "none", "position": position,
        "card": card, "raised": raised, "margin": margin, "room": room, "tall": tall, "plate": False, "light": True,
        "floor": (.22 if raised else .12) if style == "plain" else (.18 if raised else .045) if style == "poster" else .045,
        "colors": {"fill": (fonts or {}).get("accent") or labels.ACCENT}, "scale": scale, "secondScale": second / scale,
        "latinScale": float((fonts or {}).get("latin_scale") or 1), "lands": style in picture.LANDS,
        "lines": [{"text": part.strip(), "cjk": has_cjk(part)} for part in parts if part.strip()],
        "enter": float(enter), "leave": float(leave),
    }


def _subtitles(ctx: SimpleNamespace) -> list[dict]:
    return [item for track in ctx.timeline.get("tracks", []) if isinstance(track, dict)
            for item in track.get("items", []) if isinstance(item, dict) and item.get("style") == "subtitle"
            and all(type(item.get(key)) is int for key in ("at", "frames"))]


def _title_clip(item: dict, ctx: SimpleNamespace, card: bool, subtitles: list[dict], fonts: dict | None) -> dict:
    clip_id, first, frames = item["id"], item["at"], item["frames"]
    if item.get("type") != "title" or not isinstance(clip_id, str) or not clip_id:
        raise ValueError("expected a title with an id")
    if type(first) is not int or first < 0 or type(frames) is not int or frames <= 0:
        raise ValueError("expected non-negative placement and positive frame length")
    if not isinstance(item.get("text"), str) or not item["text"].strip():
        raise ValueError("title has no words")

    # An opening or ending scene is baked pictures; here its words stay, editable, as an ordinary title.
    dressed = _dressed({key: value for key, value in item.items() if key != "bookend"}, ctx, card, subtitles)
    fonts = labelfilm.fonts_for(dressed, fonts)
    if dressed.get("style") in labels.STYLES and dressed.get("look"):
        scene = labelfilm.scene_of(dressed, ctx.size, ctx.rate, fonts)
    else:
        raised = not card and any(line["at"] < first + frames and first < line["at"] + line["frames"] for line in subtitles)
        scene = _classic_scene(dressed, ctx.size, ctx.rate, fonts, card, raised)

    at, duration = float(first / ctx.rate), float(frames / ctx.rate)
    scene["length"] = duration
    if not scene["lines"] or any(len(line["text"].encode("utf-16-le")) > 4000 for line in scene["lines"]):
        raise ValueError("OpenFilm requires title text and allows up to 2000 UTF-16 units per line")
    w, h = ctx.size
    return {
        "id": clip_id, "src": write_page(scene, fonts, ctx), "at": at, "time": [0, duration],
        "box": {"x": 0, "y": 0, "w": w, "h": h}, "attrs": {"data-trove": clip_id},
        "overrides": [{"at": f".line.{name}", "text": line["text"]}
                      for name, line in zip(("main", "more"), scene["lines"])],
    }


def build_titles(items: list[dict], ctx: SimpleNamespace, *, card: bool = False) -> list[dict]:
    """Build title pages.  A title on the main track is a card with its own ground; others lie over the picture."""
    if not items:
        return []
    try:
        fonts = picture.title_font(ctx.job, ctx.timeline.get("features") or {})
    except (OSError, RoughCutError, TypeError, ValueError) as error:
        ctx.notes.append(f"OpenFilm title fonts: {error}; using default faces")
        fonts = None
    subtitles = _subtitles(ctx)
    try:
        cards = {item.get("id") for item in main_track(ctx.timeline)["items"]}
    except (KeyError, AttributeError, RoughCutError):
        cards = set()
    clips = []
    for item in items:
        try:
            clips.append(_title_clip(item, ctx, card or item.get("id") in cards, subtitles, fonts))
            if item.get("bookend"):
                ctx.notes.append(f"Title {item['id']}: the pictures of its opening or ending scene are not drawn; shown as a title card")
        except (KeyError, AttributeError, TypeError, ValueError, OSError, RoughCutError) as error:
            clip_id = item.get("id") if isinstance(item, dict) else None
            ctx.notes.append(f"Title {clip_id or '?'}: {error}; skipped")
    return clips
