"""Find a font that can draw a text, including Chinese, Japanese and Korean."""
from __future__ import annotations

import functools
import os
from pathlib import Path

from PIL import ImageFont

# Latin faces first, then faces that also cover CJK.
_MACOS = (
    "/System/Library/Fonts/HelveticaNeue.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
)
_WINDOWS = ("segoeui.ttf", "msyh.ttc", "YuGothM.ttc", "malgun.ttf", "arial.ttf")
_LINUX = ("DejaVuSans.ttf", "NotoSans-Regular.ttf", "NotoSansCJK-Regular.ttc", "wqy-zenhei.ttc")
_LINUX_DIRS = ("/usr/share/fonts", "/usr/local/share/fonts", "~/.fonts", "~/.local/share/fonts")


@functools.lru_cache(maxsize=1)
def candidates() -> tuple[str, ...]:
    found = [path for path in _MACOS if Path(path).is_file()]
    windows = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    found += [str(windows / name) for name in _WINDOWS if (windows / name).is_file()]
    if not found:
        for folder in _LINUX_DIRS:
            root = Path(folder).expanduser()
            if root.is_dir():
                files = {path.name: str(path) for path in root.rglob("*.tt[cf]")}
                found += [files[name] for name in _LINUX if name in files]
    return tuple(found)


# The bold face inside a collection, by its place there.  Other fonts get a thin outline instead.
_BOLD = {"HelveticaNeue.ttc": 1, "Hiragino Sans GB.ttc": 2, "AppleSDGothicNeo.ttc": 6}


def _shape(font, text: str) -> tuple:
    mask = font.getmask(text)
    return mask.size, bytes(mask)


@functools.lru_cache(maxsize=256)
def _pick(chars: str, size: int):
    for path in candidates():
        try:
            font = ImageFont.truetype(path, size)
            missing = _shape(font, "\U0010fffe")  # what this face draws for a character it lacks
            if all(_shape(font, char) != missing for char in chars):
                return font
        except (OSError, ValueError):
            continue
    return None


def bold_for(text: str, size: int) -> tuple:
    """``(font, outline)``: a bold face, or the ordinary one with an outline that thickens it."""
    font = font_for(text, size)
    index = _BOLD.get(Path(str(getattr(font, "path", ""))).name)
    if index is not None:
        try:
            return ImageFont.truetype(font.path, size, index=index), 0
        except (OSError, ValueError):
            pass
    return font, max(1, size // 36)


def _characters(text: str) -> str:
    return "".join(sorted({char for char in text if not char.isspace()}))


def font_for(text: str, size: int):
    """The first face with every character.  Falls back to Pillow's own font."""
    return _pick(_characters(text), size) or ImageFont.load_default(size=size)


def can_draw(text: str) -> bool:
    chars = _characters(text)
    return chars.isascii() or _pick(chars, 24) is not None


# ── fonts a film chooses for its titles ──────────────────────────────────────

# ``features.title_font`` in the timeline.  ``cjk`` and ``latin`` are font files.
TITLE_FONT_FILES = ("cjk", "latin")


def has_cjk(text: str) -> bool:
    return any(ord(char) >= 0x2E80 for char in text)


@functools.lru_cache(maxsize=64)
def _face(path: str, size: int, weight: str, index: int = 0):
    font = ImageFont.truetype(path, size, index=index)
    if weight:
        try:
            font.set_variation_by_name(weight)
        except (OSError, ValueError):
            pass  # not a variable font, or it has no such weight
    return font


@functools.lru_cache(maxsize=4096)
def _covers(path: str, weight: str, char: str, index: int = 0) -> bool:
    font = _face(path, 40, weight, index)
    return char.isspace() or _shape(font, char) != _shape(font, "\U0010fffe")


class Face:
    """One line's font, borrowing a character it lacks from the next font.

    A Chinese brush font often has no middle dot, and a Latin font no Chinese.
    """

    def __init__(self, line: str, size: int, spec: dict):
        order = ("cjk", "latin") if has_cjk(line) else ("latin", "cjk")
        self.files = []  # (path, weight, place in a collection)
        for name in order:
            if spec.get(name):
                weight = str(spec.get(f"{name}_weight") or "")
                self.files.append((spec[name], weight, int(spec.get(f"{name}_index") or 0)))
        self.size = size

    def runs(self, text: str) -> list[tuple[str, object]]:
        found: list[list] = []
        for char in text:
            font = next((_face(path, self.size, weight, index) for path, weight, index in self.files
                         if _covers(path, weight, char, index)), None)
            if char.isspace() and found:
                font = found[-1][1]
            font = font or font_for(char, self.size)
            if found and found[-1][1] is font:
                found[-1][0] += char
            else:
                found.append([char, font])
        return [(text, font) for text, font in found]

    def getlength(self, text: str) -> float:
        return sum(font.getlength(part) for part, font in self.runs(text))

    def draw(self, draw, xy: tuple[float, float], text: str, **style) -> None:
        """Like ``draw.text`` with the top left at ``xy``; every run stands on one baseline."""
        x, y = xy
        path, weight, index = self.files[0]
        baseline = y + _face(path, self.size, weight, index).getmetrics()[0]
        for part, font in self.runs(text):
            draw.text((x, baseline), part, font=font, anchor="ls", **style)
            x += font.getlength(part)


def title_font_stamp(spec) -> list:
    """What makes a title look different: the files and settings.  For cache keys."""
    if not spec:
        return []
    stamp = []
    for name in TITLE_FONT_FILES:
        if spec.get(name):
            stat = Path(spec[name]).stat()
            stamp.append([name, spec[name], stat.st_size, stat.st_mtime_ns])
    return [*stamp, {k: v for k, v in sorted(spec.items()) if k not in TITLE_FONT_FILES}]
