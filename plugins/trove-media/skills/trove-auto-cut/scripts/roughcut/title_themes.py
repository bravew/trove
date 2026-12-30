"""Type and colour for a title that fits both the story and the picture behind it.

A theme gives the faces that suit a kind of film.  The colours come from the
footage: the ink from how bright the sky behind the letters is, the accent from
the strongest colour in the shot.  Only fonts already on the machine are used.
"""
from __future__ import annotations

import colorsys
import functools
import glob
from pathlib import Path
from typing import Optional

from PIL import Image, ImageFont

LIGHT_INK = "#fff9ed"
ACCENT = "#f2ad4d"
SHADE = 0.46        # how much the top of the picture is darkened under light letters
READABLE = 3.0      # contrast that large lettering needs

# ``cjk`` and ``latin`` are (file, "Family/Style") in order of preference.
THEMES: dict[str, dict] = {
    "expedition": {
        "for": "mountains, wild country, national parks, road trips",
        "cjk": [("Xingkai.ttc", "Xingkai SC/Bold"), ("WeibeiSC-Bold.otf", "Weibei SC/Bold")],
        "latin": [("Futura.ttc", "Futura/Condensed ExtraBold"), ("Avenir Next Condensed.ttc", "Avenir Next Condensed/Heavy")],
    },
    "heritage": {
        "for": "old towns, temples, museums, history",
        "cjk": [("Libian.ttc", "Libian SC/Regular"), ("Kaiti.ttc", "Kaiti SC/Bold")],
        "latin": [("Baskerville.ttc", "Baskerville/SemiBold"), ("Hoefler Text.ttc", "Hoefler Text/Black")],
    },
    "classic": {
        "for": "documentary, nature, a quiet retrospective",
        "cjk": [("Songti.ttc", "Songti SC/Bold")],
        "latin": [("Didot.ttc", "Didot/Bold"), ("Optima.ttc", "Optima/Bold")],
    },
    "coast": {
        "for": "sea, lakes, islands, summer holidays",
        "cjk": [("Yuanti.ttc", "Yuanti SC/Bold")],
        "latin": [("Avenir Next.ttc", "Avenir Next/Demi Bold"), ("GillSans.ttc", "Gill Sans/SemiBold")],
    },
    "city": {
        "for": "cities, architecture, night views, work trips",
        "cjk": [("Lantinghei.ttc", "Lantinghei SC/Heavy"), ("PingFang.ttc", "PingFang SC/Semibold")],
        "latin": [("Avenir Next Condensed.ttc", "Avenir Next Condensed/Demi Bold"), ("DIN Condensed Bold.ttf", "DIN Condensed/Bold")],
    },
    "holiday": {
        "for": "cruises, beach holidays, resorts, a playful family trip",
        "cjk": [("WawaSC-Regular.otf", "Wawa SC/Regular"), ("Yuanti.ttc", "Yuanti SC/Bold")],
        "latin": [("SignPainter.ttc", "SignPainter/HouseScript Semibold"), ("Noteworthy.ttc", "Noteworthy/Bold")],
    },
    "journal": {
        "for": "family memories, children, birthdays, days at home",
        "cjk": [("Hanzipen.ttc", "HanziPen SC/Bold"), ("Kaiti.ttc", "Kaiti SC/Bold")],
        "latin": [("Noteworthy.ttc", "Noteworthy/Bold"), ("SignPainter.ttc", "SignPainter/HouseScript Semibold")],
    },
}

_FOLDERS = ("/System/Library/Fonts", "/System/Library/Fonts/Supplemental", "/Library/Fonts", "~/Library/Fonts")
_DOWNLOADED = "/System/Library/AssetsV2/com_apple_MobileAsset_Font*/*/AssetData"  # macOS fetches some faces here


@functools.lru_cache(maxsize=64)
def _face_in(name: str, style: str) -> Optional[tuple[str, int]]:
    """``(file, place in the collection)`` of an installed face, or None."""
    folders = [Path(folder).expanduser() for folder in _FOLDERS] + [Path(found) for found in glob.glob(_DOWNLOADED)]
    for path in (folder / name for folder in folders):
        if not path.is_file():
            continue
        for index in range(40):
            try:
                font = ImageFont.truetype(str(path), 24, index=index)
            except (OSError, ValueError):
                break
            if "/".join(str(part) for part in font.getname()) == style:
                return str(path), index
    return None


# Captions are small, where brush strokes and hairlines break up.  Themes not named here caption in their own faces.
_CAPTIONS = {
    "expedition": {"cjk": [("Songti.ttc", "Songti SC/Bold")], "latin": [("Avenir Next.ttc", "Avenir Next/Demi Bold")]},
    "heritage": {"cjk": [("Kaiti.ttc", "Kaiti SC/Bold")]},
    "classic": {"latin": [("Optima.ttc", "Optima/Bold")]},
}


def fonts_of(theme: str, captions: bool = False) -> tuple[Optional[dict], list[str]]:
    """The theme's faces as a title-font setting, and the names found.  A missing script keeps the usual font."""
    spec: dict = {}
    names = []
    for script in ("cjk", "latin"):
        own = _CAPTIONS.get(theme, {}).get(script, []) if captions else []
        for name, style in [*own, *THEMES[theme][script]]:
            found = _face_in(name, style)
            if found:
                spec[script], spec[f"{script}_index"] = found
                names.append(style.replace("/", " "))
                break
    return spec or None, names


def _linear(value: float) -> float:
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def _luminance(colour: str) -> float:
    r, g, b = (_linear(int(colour[i:i + 2], 16) / 255) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(colour: str, ground: float) -> float:
    """WCAG contrast of ``colour`` on a grey ground, given as a share of white."""
    high, low = sorted((_luminance(colour), _linear(ground)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def dark_ink(accent: str) -> str:
    """A deep tone of the accent: it belongs to the picture and reads on a bright sky."""
    hue, _, full = colorsys.rgb_to_hls(*(int(accent[i:i + 2], 16) / 255 for i in (1, 3, 5)))
    return "#" + "".join(f"{round(part * 255):02x}" for part in colorsys.hls_to_rgb(hue, 0.15, min(full, 0.55)))


def ink_for(wanted: str, sky: float, accent: str) -> tuple[str, float, float]:
    """``(ink, shade, contrast)`` for letters on a sky of brightness ``sky``.

    Light letters keep the graduated shade over the top.  Dark letters go on the
    sky as it is.  ``auto`` stays with light ones while they can still be read.
    """
    light = (LIGHT_INK, SHADE, _contrast(LIGHT_INK, sky * (1 - SHADE / 2)))
    deep = dark_ink(accent)
    dark = (deep, 0.0, _contrast(deep, sky))
    if wanted == "light":
        return light
    if wanted == "dark":
        return dark
    if wanted == "auto":
        return light if light[2] >= READABLE or light[2] >= dark[2] else dark
    bright = _luminance(wanted) > 0.3
    shade = SHADE if bright else 0.0
    return wanted.lower(), shade, _contrast(wanted, sky * (1 - shade / 2))


def accent_from(picture: Image.Image) -> str:
    """The strongest colour of the shot, light enough to show on the dark ground under the captions."""
    from .labels import accent_of, against

    found = accent_of([picture])
    return against(found, "#101010", 4.5) if found else ACCENT
