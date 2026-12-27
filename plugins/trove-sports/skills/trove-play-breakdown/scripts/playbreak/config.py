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
from dataclasses import dataclass
from fractions import Fraction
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


# Default output sizes; any even size within these aspect limits is laid out to fit.
DEFAULT_SIZES = {'portrait': '1080x1920', 'horizontal': '1920x1080'}
# Long side over short side: 1:1 to 9:21 tall for stacked portrait, 5:4 to 21:9 wide for horizontal.
ASPECT_LIMITS = {'portrait': (1.0, 2.4), 'horizontal': (1.25, 2.4)}
SIDE_LIMITS = (360, 4096)


def coach_size(value: object, layout: str = 'portrait') -> tuple[int, int]:
    """Width and height of a portrait-coach output size, e.g. '1080x1350' or '2560x1440'."""
    lo, hi = ASPECT_LIMITS[layout]
    shape = 'taller than or as tall as it is wide' if layout == 'portrait' else 'wider than it is tall'
    rule = (f'output.size must be an even WxH from {SIDE_LIMITS[0]} to {SIDE_LIMITS[1]} px, {shape}, '
            f'with an aspect ratio from {lo:g}:1 to {hi:g}:1 for {layout} layout '
            f'(default {DEFAULT_SIZES[layout]})')
    try:
        w, h = (int(v) for v in str(value).lower().split('x'))
    except ValueError as exc:
        raise ConfigError(rule) from exc
    long, short = (h, w) if layout == 'portrait' else (w, h)
    if (w % 2 or h % 2 or not all(SIDE_LIMITS[0] <= v <= SIDE_LIMITS[1] for v in (w, h))
            or not lo <= long / short <= hi):
        raise ConfigError(rule)
    return w, h


def _tall(value: object) -> bool:
    try:
        w, h = (int(v) for v in str(value).lower().split('x'))
    except ValueError:
        return False
    return h > w
CLOSING = ('team', 'player', 'drill', 'cue')


@dataclass(frozen=True)
class Portrait:
    size: str
    fps: Fraction
    frames: int
    platforms: tuple[str, ...]
    evidence: str | None
    masks: str | None
    fallback: str
    focus: str | None
    names: dict[str, tuple[str, ...]]
    mentions: int
    approved: bool
    srt: bool
    narration: bool
    jerseys: dict[str, str] = ()
    teams: dict[str, str] = ()
    badge: str | None = None
    layout: str = 'portrait'
    footage_trail: str = 'fade'
    presentation: str = 'split'

    @classmethod
    def parse(cls, spec: dict) -> Portrait | None:
        output = spec.get('output') or {}
        if not isinstance(output, dict):
            raise ConfigError('output must be a mapping')
        profile = output.get('profile')
        if profile is None and 'portrait' not in spec and not _tall(output.get('size')):
            return None
        if profile != 'portrait-coach':
            raise ConfigError('output.profile must be portrait-coach for vertical analysis')
        layout = output.get('layout', 'portrait')
        if layout not in ('portrait', 'horizontal'):
            raise ConfigError('output.layout must be portrait or horizontal')
        size, fps = cls._format(output, layout)
        p = spec.get('portrait')
        if not isinstance(p, dict) or type(p.get('version')) is not int or p['version'] != 1:
            raise ConfigError('portrait.version must be 1')
        presentation = output.get('presentation', 'split')
        if presentation not in ('split', 'broadcast') or (presentation == 'broadcast' and layout != 'horizontal'):
            raise ConfigError('output.presentation must be split, or broadcast with horizontal layout')
        frames = cls._budget(p, output, fps)
        platforms = p.get('platforms', ['reels', 'linkedin'])
        if (not isinstance(platforms, list) or not platforms or any(v not in ('reels', 'linkedin') for v in platforms)
                or len(set(platforms)) != len(platforms)):
            raise ConfigError('portrait.platforms must list reels and/or linkedin once each')
        evidence, masks = p.get('evidence'), p.get('masks')
        for value, suffix, message in (
                (evidence, '.json', 'portrait.evidence must name a local JSON manifest inside the job'),
                (masks, '.yaml', 'portrait.masks must name a local YAML file inside the job')):
            if value is not None and (not isinstance(value, str) or Path(value).suffix != suffix
                                      or Path(value).is_absolute() or '..' in Path(value).parts):
                raise ConfigError(message)
        fallback = p.get('fallback', 'board')
        if fallback not in ('board', 'detail', 'error'):
            raise ConfigError('portrait.fallback must be board, detail or error')
        focus, names, mentions = cls._identities(p)
        jerseys = cls._string_map(p.get('jerseys', {}), 'portrait.jerseys')
        teams = cls._string_map(p.get('teams', {}), 'portrait.teams', allowed=('home', 'away'))
        badge = p.get('badge')
        if badge is not None and (not isinstance(badge, str) or not badge.strip()):
            raise ConfigError('portrait.badge must be nonempty text')
        footage_trail = p.get('footage_trail', 'fade')
        if isinstance(footage_trail, bool):  # YAML 1.1 reads a bare `off` as false.
            footage_trail = 'fade' if footage_trail else 'off'
        if footage_trail not in ('fade', 'off'):
            raise ConfigError('portrait.footage_trail must be fade or off')
        for field in ('approved', 'srt'):
            if field in p and not isinstance(p[field], bool):
                raise ConfigError(f'portrait.{field} must be true or false')
        delivery = spec.get('delivery', {})
        if not isinstance(delivery, dict) or not isinstance(delivery.get('narration', True), bool):
            raise ConfigError('delivery.narration must be true or false')
        if not isinstance(spec.get('segments', []), list):
            raise ConfigError('segments must be a list')
        for i, seg in enumerate(spec.get('segments', [])):
            path = f'segments[{i}]'
            if not isinstance(seg, dict):
                raise ConfigError(f'{path} must be a mapping')
            if 'event' in seg and (not isinstance(seg['event'], str) or not seg['event'].strip() or not evidence):
                raise ConfigError(f'{path}.event requires an ID and portrait.evidence')
            if 'beat' in seg and seg['beat'] not in ('outcome', *CLOSING):
                raise ConfigError(f'{path}.beat must be outcome, team, player, drill or cue')
        return cls(size, fps, frames, tuple(platforms), evidence, masks, fallback, focus, names, mentions,
                   p.get('approved', False), p.get('srt', True), delivery.get('narration', True),
                   jerseys, teams, badge.strip() if badge else None, layout, footage_trail, presentation)

    @staticmethod
    def _format(output: dict, layout: str = 'portrait') -> tuple[str, Fraction]:
        size = str(output.get('size', DEFAULT_SIZES[layout]))
        coach_size(size, layout)
        try:
            fps = Fraction(str(output.get('fps', 30)))
            if not 1 <= fps <= 120:
                raise ValueError
        except (ZeroDivisionError, ValueError) as exc:
            raise ConfigError('output.fps must be a rate from 1 to 120') from exc
        if output.get('codec', 'h264') != 'h264':
            raise ConfigError('output.codec must be h264')
        if output.get('encoder', 'auto') not in ('auto', 'libx264', 'h264_videotoolbox', 'h264_nvenc',
                                                 'h264_qsv', 'h264_amf', 'h264_vaapi'):
            raise ConfigError('output.encoder must support H.264')
        return size, fps

    @staticmethod
    def _budget(p: dict, output: dict, fps: Fraction) -> int:
        frames = p.get('frames')
        if frames is None and output.get('presentation') == 'broadcast':
            if 'duration' in output:
                raise ConfigError('broadcast duration follows segments; use portrait.frames for an exact budget')
            return 0  # Resolved from the authored segments and measured takes by coaching.plan.
        if type(frames) is not int or frames < 1:
            raise ConfigError('portrait.frames must be a positive integer')
        if 'duration' in output:
            try:
                requested = Fraction(str(output['duration'])) * fps
            except (ZeroDivisionError, ValueError) as exc:
                raise ConfigError('output.duration must be seconds') from exc
            if requested != frames:
                lower = requested.numerator // requested.denominator
                raise ConfigError(f'output.duration conflicts with portrait.frames: nearest valid budgets '
                                  f'{lower} or {lower + int(requested != lower)} frames')
        return frames

    @staticmethod
    def _identities(p: dict) -> tuple[str | None, dict[str, tuple[str, ...]], int]:
        focus = p.get('focus')
        if focus is not None and (not isinstance(focus, str) or not focus.strip()):
            raise ConfigError('portrait.focus must be a subject ID')
        names = p.get('names', {})
        if not isinstance(names, dict):
            raise ConfigError('portrait.names must map IDs to lists of aliases')
        for key, aliases in names.items():
            if (not isinstance(key, str) or not key or not isinstance(aliases, list) or not aliases
                    or not all(isinstance(a, str) and a.strip() for a in aliases)):
                raise ConfigError(f'portrait.names.{key} must list nonempty aliases for a subject ID')
        mentions = p.get('mentions', 1)
        if type(mentions) is not int or mentions < 0:
            raise ConfigError('portrait.mentions must be a nonnegative integer')
        return focus, {k: tuple(v) for k, v in names.items()}, mentions

    @staticmethod
    def _string_map(value: object, where: str, *, allowed: tuple[str, ...] = ()) -> dict[str, str]:
        if not isinstance(value, dict):
            raise ConfigError(f'{where} must be a mapping of subject IDs to strings')
        out: dict[str, str] = {}
        for k, v in value.items():
            if not isinstance(k, str) or not k.strip() or not isinstance(v, (str, int)) or not str(v).strip():
                raise ConfigError(f'{where}.{k} must be a nonempty label')
            text = str(v).strip()
            if allowed and text not in allowed:
                raise ConfigError(f'{where}.{k} must be one of {", ".join(allowed)}')
            out[k.strip()] = text
        return out


# ------------------------------------------------------------------ project
class Project:
    """A play-breakdown job directory: project.yaml plus tracks/, vo/, build/, qa/."""

    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        self.file = self.root / "project.yaml"
        if not self.file.exists():
            raise ConfigError(f"{self.file} not found. Create it with `playbreak init`.")
        self.spec = read_yaml(self.file)
        self.portrait = Portrait.parse(self.spec)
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
