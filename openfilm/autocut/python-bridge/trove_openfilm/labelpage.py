"""Write content-addressed title pages and their project-local font files."""
from __future__ import annotations

import json
import os
import shutil
from functools import cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import SimpleNamespace

from roughcut.common import sha256_bytes, sha256_file
from roughcut.fonts import TITLE_FONT_FILES

PAGE = Path(__file__).with_name("pages") / "label.html"
FONT_EXTENSIONS = {".ttf", ".otf", ".ttc", ".otc", ".woff", ".woff2"}


@cache
def _template() -> str:
    return PAGE.read_text(encoding="utf-8")


@cache
def _font_digest(source: Path, size: int, modified: int) -> str:
    # File metadata invalidates the digest if the same font path is replaced.
    return sha256_file(source)[:24]


def _record(path: Path, ctx: SimpleNamespace) -> str:
    relative = ctx.rel_to_film(path)
    assets = getattr(ctx, "assets_written", None)
    if assets is not None and relative not in assets:
        assets.append(relative)
    return relative


def write_page(scene: dict, fonts: dict | None, ctx: SimpleNamespace) -> str:
    """Write a deterministic page; keep even large CJK faces out of its HTML."""
    folder = ctx.asset_dir / "titles"
    faces = []
    for key in TITLE_FONT_FILES:
        if not fonts or not fonts.get(key):
            continue
        source = Path(fonts[key])
        try:
            extension = source.suffix.lower()
            if extension not in FONT_EXTENSIONS:
                raise ValueError(f"unsupported font type {extension!r}")
            stat = source.stat()
            name = f"{_font_digest(source, stat.st_size, stat.st_mtime_ns)}{extension}"
            target = ctx.asset_dir / "fonts" / name
            if not target.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                with NamedTemporaryFile(dir=target.parent, delete=False) as output:
                    pending = Path(output.name)
                try:
                    shutil.copyfile(source, pending)
                    pending.replace(target)
                finally:
                    pending.unlink(missing_ok=True)
            _record(target, ctx)
            url = Path(os.path.relpath(target, folder)).as_posix()
            faces.append(f'@font-face {{ font-family: Title{key.capitalize()}; src: url("{url}"); }}')
        except (OSError, ValueError) as error:
            ctx.notes.append(f"Title {key} font {source.name}: {error}; using the browser fallback")

    # Script data must not be able to close the script element. The page only sets textContent.
    data = json.dumps(scene, ensure_ascii=False, sort_keys=True, allow_nan=False)
    data = data.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    page = _template().replace("/*FONTS*/", "\n".join(faces)).replace("/*SCENE*/null", data).encode("utf-8")
    target = folder / f"{sha256_bytes(page)[:24]}.html"
    folder.mkdir(parents=True, exist_ok=True)
    if not target.is_file():
        with NamedTemporaryFile(dir=folder, delete=False) as output:
            pending = Path(output.name)
            try:
                output.write(page)
                output.close()
                pending.replace(target)
            finally:
                pending.unlink(missing_ok=True)
    return _record(target, ctx)
