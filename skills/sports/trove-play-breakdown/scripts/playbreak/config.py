"""Project, theme, sport-profile and string loading.

Layering (later wins):  theme preset -> project.theme_overrides
                        strings/<language>.yaml -> theme.strings -> project.strings
                        strings/<language>.yaml voices -> theme.voice -> project.voice
"""
from __future__ import annotations

import copy
import glob
import os
import re
import shutil
import subprocess
from pathlib import Path

import yaml

DATA = Path(__file__).resolve().parent / "data"
DESIGN_W, DESIGN_H = 1920, 1080


class ConfigError(RuntimeError):
    pass


def _region(tag: str) -> str:
    """Region subtag of a locale such as zh-Hant-HK or zh_HK, ignoring any script subtag."""
    for part in tag.split("-")[1:]:
        if (len(part) == 2 and part.isalpha()) or (len(part) == 3 and part.isdigit()):
            return part
    return ""


def speaks(locale: str, language: str) -> bool:
    """Whether a voice for `locale` can read `language`. Hong Kong and Macau Chinese voices
    speak Cantonese, so they do not substitute for Mandarin, or the other way round."""
    voice, wanted = (tag.strip().replace("_", "-").lower() for tag in (locale, language))
    if voice.split("-")[0] != wanted.split("-")[0]:
        return False
    cantonese = ("hk", "mo")
    return voice.split("-")[0] != "zh" or (_region(voice) in cantonese) == (_region(wanted) in cantonese)


def deep_merge(base: dict, over: dict | None) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def read_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected a mapping at the top level")
    return data


def _named(kind: str, ref: str, base: Path) -> Path:
    """Resolve a preset name (data/<kind>/<name>.yaml) or a path relative to the project."""
    p = Path(ref).expanduser()
    if not p.is_absolute():
        p = base / p
    if p.suffix in (".yaml", ".yml") and p.exists():
        return p
    q = DATA / kind / f"{ref}.yaml"
    if q.exists():
        return q
    names = sorted(x.stem for x in (DATA / kind).glob("*.yaml"))
    raise ConfigError(f"unknown {kind[:-1]} '{ref}'. Built-in: {', '.join(names)}; or give a path to a .yaml file")


def list_presets(kind: str) -> list[str]:
    return sorted(x.stem for x in (DATA / kind).glob("*.yaml"))


# ------------------------------------------------------------------ colours
def rgb(c, theme: dict | None = None) -> tuple[int, int, int]:
    """'#RRGGBB', [r,g,b], or a theme colour key such as 'accent'."""
    if isinstance(c, (list, tuple)) and len(c) >= 3:
        return int(c[0]), int(c[1]), int(c[2])
    if isinstance(c, str):
        if theme and c in theme.get("colors", {}):
            return rgb(theme["colors"][c], None)
        h = c.lstrip("#")
        if re.fullmatch(r"[0-9a-fA-F]{6}", h):
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    raise ConfigError(f"bad colour {c!r}: use '#RRGGBB', [r,g,b], or a theme colour key")


# ------------------------------------------------------------------ fonts
_FONT_DIRS = [
    "/System/Library/Fonts", "/System/Library/Fonts/Supplemental", "/Library/Fonts", "~/Library/Fonts",
    "/usr/share/fonts", "/usr/local/share/fonts", "~/.fonts", "~/.local/share/fonts",
    "C:/Windows/Fonts",
]
_font_index: list[str] | None = None


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _all_fonts() -> list[str]:
    global _font_index
    if _font_index is None:
        found = []
        for d in _FONT_DIRS:
            d = os.path.expanduser(d)
            if os.path.isdir(d):
                for ext in ("ttf", "otf", "ttc", "TTF", "OTF", "TTC"):
                    found += glob.glob(os.path.join(d, "**", f"*.{ext}"), recursive=True)
        _font_index = sorted(set(found))
    return _font_index


def resolve_font(candidates: list[str]) -> tuple[str, int] | None:
    """First candidate that exists: an absolute path, 'path.ttc:index', or a family/file name."""
    for cand in candidates or []:
        idx = 0
        m = re.match(r"^(.*\.tt[cf]|.*\.otf):(\d+)$", cand, re.I)
        name = cand
        if m:
            name, idx = m.group(1), int(m.group(2))
        p = os.path.expanduser(name)
        if os.path.isfile(p):
            return p, idx
        key = _norm(Path(name).stem if Path(name).suffix else name)
        hits = [f for f in _all_fonts() if _norm(Path(f).stem).startswith(key)]
        if hits:
            hits.sort(key=lambda f: (len(Path(f).stem), f))
            return hits[0], idx
        if shutil.which("fc-match"):
            out = subprocess.run(["fc-match", "-f", "%{file}", name], capture_output=True, text=True).stdout.strip()
            if out and os.path.isfile(out) and key[:6] in _norm(Path(out).stem):
                return out, idx
    return None


# ------------------------------------------------------------------ project
class Project:
    """A play-breakdown job directory: project.yaml plus tracks/, vo/, build/, qa/."""

    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        self.file = self.root / "project.yaml"
        if not self.file.exists():
            raise ConfigError(f"{self.file} not found. Create it with `playbreak init`.")
        self.spec = read_yaml(self.file)
        self.base = self.root
        src = self.spec.get("source")
        if not src:
            raise ConfigError("project.yaml needs `source:` (path to the game video)")
        sp = Path(src).expanduser()
        self.source = sp if sp.is_absolute() else (self.root / sp).resolve()
        self.language = self.spec.get("language", "en")
        self.theme = self._load_theme()
        self.sport = read_yaml(_named("sports", self.spec.get("sport", "generic"), self.root))
        self.strings = self._load_strings()
        self.voice = self._load_voice()
        for d in ("tracks", "vo", "build", "qa", "probe"):
            (self.root / d).mkdir(exist_ok=True)

    def path(self, *parts) -> Path:
        return self.root.joinpath(*parts)

    def _load_theme(self) -> dict:
        ref = self.spec.get("theme", "broadcast-pro")
        theme = read_yaml(_named("themes", ref, self.root))
        if theme.get("extends"):
            theme = deep_merge(read_yaml(_named("themes", theme["extends"], self.root)), theme)
        theme = deep_merge(theme, self.spec.get("theme_overrides"))
        for k in list(theme.get("colors", {})):
            theme["colors"][k] = rgb(theme["colors"][k])
        return theme

    def _load_strings(self) -> dict:
        lang = self.language
        p = DATA / "strings" / f"{lang}.yaml"
        base = read_yaml(DATA / "strings" / "en.yaml")
        if p.exists():
            base = deep_merge(base, read_yaml(p))
        s = deep_merge(base.get("ui", {}), self.theme.get("strings"))
        return deep_merge(s, self.spec.get("strings"))

    def _load_voice(self) -> dict:
        lang = self.language
        p = DATA / "strings" / f"{lang}.yaml"
        v = read_yaml(DATA / "strings" / "en.yaml").get("voice", {})
        if p.exists():
            v = deep_merge(v, read_yaml(p).get("voice", {}))
        v = deep_merge(v, self.theme.get("voice"))
        return deep_merge(v, self.spec.get("voice"))

    def color(self, c) -> tuple[int, int, int]:
        return rgb(c, self.theme)

    def team(self, side: str) -> dict:
        return (self.spec.get("teams") or {}).get(side, {})
