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
