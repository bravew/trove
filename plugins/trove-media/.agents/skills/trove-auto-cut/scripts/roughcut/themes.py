"""Gallery themes: the scene, background, frame and motion of a photo clip.

A theme is chosen by the user and never follows the footage.  Each part can be
set on its own.  Textures are generated here, so no picture ships with the skill.
A user's own template page is made safe here as well.
"""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any, Optional

import numpy as np
from PIL import Image

SCENES = ("gallery", "table", "film", "postcards", "mosaic", "stack", "wall")
BACKGROUNDS = ("auto", "paper", "linen", "cork", "solid", "gradient", "blur", "footage", "image")
FRAMES = ("print", "polaroid", "gilt", "none")
FAMILIES = ("fade", "lift", "unveil", "illuminate", "slide", "reduced")
MOTIONS = ("calm", "travel", "lively", *FAMILIES)
PRESENTATIONS = ("hero-first", "detail-each", "assemble", "detail-off")
PACES = {"calm": 1.15, "normal": 1.0, "quick": 0.85}
TEXTURES = ("paper", "linen", "cork")
COLOURS = {"paper": ["#e9dcc2"], "linen": ["#d9d2c5"], "cork": ["#b98a55"], "solid": ["#1d1b19"], "gradient": ["#2a2f45", "#0e0f16"]}

# "classic" is what a photo clip has always looked like: each scene brings its own
# background and the view travels.  A project without a theme uses it.
THEMES: dict[str, dict] = {
    "classic": {"scenes": [], "background": "auto", "frame": "print", "motion": "travel"},
    "album": {"scenes": ["table", "postcards", "mosaic", "stack", "wall"], "background": "auto", "frame": "print", "motion": "calm"},
    "atlas": {"scenes": ["table", "postcards"], "background": "paper", "frame": "print", "motion": "calm"},
    "museum": {"scenes": ["wall", "mosaic"], "background": "gradient", "colors": ["#3a3632", "#141210"], "frame": "gilt", "motion": "calm"},
    "linen": {"scenes": ["stack", "table"], "background": "linen", "frame": "polaroid", "motion": "calm"},
    "cork": {"scenes": ["stack", "wall"], "background": "cork", "frame": "print", "motion": "calm"},
    "cinema": {"scenes": ["gallery", "mosaic"], "background": "blur", "frame": "print", "motion": "calm"},
}
# What a new project starts with.  The photos move and the view stays still, and every
# scene is used in turn except the running film strip, which is there when asked for.
DEFAULT = "album"
OFF = "off"  # saved instead of a theme: photos of one moment are not put together
# Layout, paper and motion choices are independent. Names of old presets remain valid.
def _collection(layouts: str, grounds: str, motions: str, mount: str, ink: str) -> dict:
    return {"layouts": layouts.split(), "grounds": grounds.split(), "motions": motions.split(), "mount": mount, "ink": ink}


CURATED = {
    "editorial": _collection("lead columns split", "#f6f3ec #deded7", "unveil slide", "folio", "#9e3427"),
    "museum": _collection("triptych rows lead", "#242325 #343029", "illuminate fade", "gallery", "#dec292"),
    "minimal": _collection("split rows columns", "#f9f9f7 #e5ebec", "fade lift", "bare", "#434b50"),
    "mosaic": _collection("rows columns lead", "#16191c #363b42", "unveil fade", "tile", "#ff966b"),
    "album": _collection("spread lead rows", "#e6d8bb #d2c1b2", "lift fade", "corner", "#7f4832"),
    "linen": _collection("rows spread triptych", "#ded7c7 #cad3cd", "fade lift", "mat", "#535f52"),
    "polaroid": _collection("scatter triptych split", "#223347 #3b4140", "lift slide", "instant", "#e89168"),
    "scrapbook": _collection("scatter spread lead", "#dfc29e #decac5", "unveil lift", "tape", "#ae4e32"),
    "atlas": _collection("lead spread columns", "#d2e0d8 #e1d8bd", "slide unveil", "chart", "#196765"),
    "postmark": _collection("split scatter spread", "#ecdbc5 #d7dee6", "unveil fade", "postal", "#b34036"),
    "field-notes": _collection("columns lead rows", "#eee9d4 #e9e6d9", "lift unveil", "journal", "#385344"),
    "contact-print": _collection("rows triptych columns", "#1b1816 #301d19", "illuminate fade", "negative", "#ffad55"),
    "cinema": _collection("split lead rows", "#101421 #281f2b", "fade unveil", "scope", "#c0c9ed"),
    "lightbox": _collection("columns rows triptych", "#253143 #253838", "illuminate lift", "slide", "#acf1f6"),
    "washi": _collection("columns split spread", "#f2ebda #dad9cd", "unveil fade", "rice", "#b63029"),
    "noir": _collection("lead triptych split", "#09090b #1d1921", "illuminate slide", "brass", "#cba86a"),
}
for _name in CURATED:
    THEMES.setdefault(_name, {"scenes": ["mosaic", "wall"], "background": "auto", "frame": "print", "motion": "calm"})


def selection(value: dict) -> dict:
    """Upgrade a new choice, never a previously saved preset by name alone."""
    if value.get("theme") in CURATED and not value.get("edition") and not value.get("scenes") and not value.get("template"):
        if (value.get("motion") or {}).get("preset") not in ("travel", "lively"):
            return {**value, "edition": 2}
    return value


KEYS = ("mix", "edition", "variant", "ground", "presentation", "theme", "scenes", "background", "frame", "motion", "template")
_HEX = re.compile(r"#[0-9a-fA-F]{6}")


def validate(value: Any) -> list[str]:
    """What is wrong with a saved ``features.gallery``."""
    if value == OFF:
        return []
    if not isinstance(value, dict):
        return [f"must be a theme or \"{OFF}\""]
    errors = [f"has an unknown key '{key}'" for key in value if key not in KEYS]
    if value.get("theme") is not None and value["theme"] not in THEMES:
        errors.append(f"theme must be one of {', '.join(THEMES)}")
    for key, count in (("variant", 3), ("ground", 2)):
        if key in value and (type(value[key]) is not int or not 0 <= value[key] < count):
            errors.append(f"{key} must be an integer from 0 to {count - 1}")
    if "edition" in value and value["edition"] != 2:
        errors.append("unsupported gallery edition")
    if "presentation" in value and value["presentation"] not in PRESENTATIONS:
        errors.append(f"presentation must be one of {', '.join(PRESENTATIONS)}")
    mix = value.get("mix")
    if mix is not None:
        if not (isinstance(mix, list) and mix and all(isinstance(name, str) and name in CURATED for name in mix)):
            errors.append(f"mix must be a list of {', '.join(CURATED)}")
        if value.get("scenes") or value.get("template"):
            errors.append("mix takes turns between designs, so it goes with no scene or template")
    scenes = value.get("scenes")
    if scenes is not None and not (isinstance(scenes, list) and all(scene in SCENES for scene in scenes)):
        errors.append(f"scenes must be a list of {', '.join(SCENES)}")
    ground = value.get("background")
    if ground is not None:
        if not isinstance(ground, dict) or ground.get("kind") not in (None, *BACKGROUNDS):
            errors.append(f"background.kind must be one of {', '.join(BACKGROUNDS)}")
        elif not all(isinstance(c, str) and _HEX.fullmatch(c) for c in ground.get("colors") or []):
            errors.append("background.colors must look like '#c42c1e'")
        if isinstance(ground, dict) and "images" in ground:
            images = ground["images"]
            if not isinstance(images, list) or not images or not all(isinstance(path, str) and path for path in images):
                errors.append("background.images must list picture paths")
    for key, allowed, inner in (("frame", FRAMES, "style"), ("motion", MOTIONS, "preset")):
        part = value.get(key)
        if part is not None and not (isinstance(part, dict) and part.get(inner) in (None, *allowed)):
            errors.append(f"{key}.{inner} must be one of {', '.join(allowed)}")
    if isinstance(value.get("motion"), dict) and value["motion"].get("pace") not in (None, *PACES):
        errors.append(f"motion.pace must be one of {', '.join(PACES)}")
    if value.get("template") is not None and not isinstance(value["template"], str):
        errors.append("template must be a path inside the job")
    return errors


def for_turn(saved: Optional[dict], turn: int) -> Optional[dict]:
    """The saved settings for one gallery of a film whose designs and background pictures take turns."""
    if not isinstance(saved, dict):
        return saved
    value = dict(saved)
    mix = value.pop("mix", None)
    if mix:
        value.update(theme=mix[turn % len(mix)], edition=2)
    images = (value.get("background") or {}).get("images")
    if images:
        value["background"] = {**value["background"], "image": images[turn % len(images)]}
    return value


def resolve(saved: Optional[dict], chosen: Optional[dict] = None) -> dict:
    """The full settings: the theme's bundle, then what the project saved, then this request.

    ``saved`` and ``chosen`` have the shape of ``features.gallery``.  Naming another
    theme in ``chosen`` starts from that bundle and drops what was saved.
    """
    saved, chosen = dict(saved) if isinstance(saved, dict) else {}, dict(chosen or {})
    if chosen.get("theme") and chosen["theme"] != saved.get("theme"):
        saved = {}
    name = chosen.get("theme") or saved.get("theme") or "classic"
    if name not in THEMES:
        raise ValueError(f"there is no theme '{name}'; choose {', '.join(THEMES)}")
    bundle = THEMES[name]
    result = {
        "theme": name, "scenes": list(bundle["scenes"]), "background": {"kind": bundle["background"], "colors": list(bundle.get("colors", []))},
        "frame": {"style": bundle["frame"]}, "motion": {"preset": bundle["motion"], "pace": "normal"}, "template": None,
    }
    for layer in (saved, chosen):
        if layer.get("scenes"):
            result["scenes"] = list(layer["scenes"])
        ground = layer.get("background") or {}
        if ground.get("kind") and ground["kind"] != result["background"]["kind"]:
            result["background"] = {"kind": ground["kind"], "colors": []}
        for key in ("colors", "image"):
            if ground.get(key):
                result["background"][key] = ground[key]
        for key in ("frame", "motion"):
            result[key].update({k: v for k, v in (layer.get(key) or {}).items() if v})
        if layer.get("template"):
            result["template"] = layer["template"]
    selected = {**saved, **chosen}
    if (selected.get("edition") == 2 and name in CURATED and not selected.get("scenes")
            and not result["template"] and result["motion"]["preset"] not in ("travel", "lively")):
        result["album"] = {"theme": name, **CURATED[name], "presentation": selected.get("presentation", "hero-first"),
                           "variant": selected.get("variant"), "ground": selected.get("ground", 0)}
        if not selected.get("background"):
            result["background"] = {"kind": "auto", "colors": []}
        if not selected.get("frame"):
            result["frame"]["style"] = "curated"
    kind = result["background"]["kind"]
    result["background"]["colors"] = result["background"]["colors"] or list(COLOURS.get(kind, []))
    return result


# ── textures ─────────────────────────────────────────────────────────────────

def _rgb(colour: str) -> np.ndarray:
    return np.array([int(colour[i:i + 2], 16) for i in (1, 3, 5)], dtype=float)


def _soft(rng: np.random.Generator, side: int, across: float, down: float) -> np.ndarray:
    """Noise smoothed by these many pixels.  It repeats without a seam."""
    fy, fx = np.fft.fftfreq(side)[:, None], np.fft.rfftfreq(side)[None]
    field = np.fft.irfft2(np.fft.rfft2(rng.normal(size=(side, side))) * np.exp(-((fy * down) ** 2 + (fx * across) ** 2)), (side, side))
    return field / field.std()


def _paper(colour: np.ndarray, side: int) -> np.ndarray:
    """An old map without places: paper with contour lines."""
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
    return colour * tone[..., None] * (1 - ink[..., None]) + colour * np.array([0.60, 0.47, 0.34]) * ink[..., None]


def _linen(colour: np.ndarray, side: int) -> np.ndarray:
    rng = np.random.default_rng(9)
    weave = 0.028 * _soft(rng, side, 40, 1.2) + 0.028 * _soft(rng, side, 1.2, 40) + 0.012 * rng.normal(size=(side, side))
    return colour * (1 + weave)[..., None]


def _cork(colour: np.ndarray, side: int) -> np.ndarray:
    rng = np.random.default_rng(13)
    grain, chips = _soft(rng, side, 5, 5), _soft(rng, side, 11, 11)
    tone = 1 + 0.09 * grain + 0.025 * rng.normal(size=(side, side))
    tone = np.where(chips > 1.3, tone * 1.18, np.where(chips < -1.4, tone * 0.74, tone))
    return colour * tone[..., None]


def ink(rgb: Any) -> str:
    """``dark`` or ``light``: the words that stand out more on this colour (WCAG contrast)."""
    parts = [value / 255 for value in (_rgb(rgb) if isinstance(rgb, str) else rgb)]
    r, g, b = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in parts)
    light = 0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05
    return "dark" if light / 0.063 > 1.05 / light else "light"


def texture(kind: str, colour: str, side: int = 1500) -> Image.Image:
    """A square tile of paper, linen or cork in this colour."""
    pixels = {"paper": _paper, "linen": _linen, "cork": _cork}[kind](_rgb(colour), side)
    return Image.fromarray(pixels.clip(0, 255).astype(np.uint8))


# ── a user's own template ────────────────────────────────────────────────────

# No file and no network: every picture and font the page may use is handed to it as data.
POLICY = ("default-src 'none'; img-src data: blob:; font-src data:; media-src data:; "
          "style-src 'unsafe-inline'; script-src 'unsafe-inline'")


def data_url(path: Path, kind: str = "image/jpeg") -> str:
    return f"data:{kind};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"


def template_page(source: str, faces: list[str]) -> str:
    """The user's page behind our policy.  The policy comes before anything the page says."""
    head = f'<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="{POLICY}">'
    return head + (f"<style>{chr(10).join(faces)}</style>" if faces else "") + "\n" + source.lstrip("\ufeff")


def scene_script(scene: dict) -> str:
    """``window.SCENE``, set by the capture before the page's own scripts run."""
    return f"window.SCENE = {json.dumps(scene, ensure_ascii=False)};"
