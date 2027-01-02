"""Map items already placed in a Trove job, as OpenFilm clips."""

from __future__ import annotations

import hashlib
import shutil
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

from roughcut.common import RoughCutError, ensure_within, parse_fraction
from roughcut.maps import credit_rows
from roughcut.timeline import main_track

from .timing import span_ms


def build_maps(ctx: SimpleNamespace) -> list[dict]:
    """One ``<video>`` clip per map item on the main track, in programme order.

    A map that cannot be used is named in ``ctx.notes``; the others still build.
    """
    clips: list[dict] = []
    for item in main_track(ctx.timeline)["items"]:
        if item.get("type") != "map":
            continue
        try:
            clips.append(_clip(item, ctx))
        except (RoughCutError, OSError, ValueError, KeyError) as exc:
            ctx.notes.append(f"Map {item.get('id')} left out: {exc}")
    if clips:
        _write_credits(ctx)
    return sorted(clips, key=lambda clip: clip["at"])


def _clip(item: dict, ctx: SimpleNamespace) -> dict:
    entry = ctx.media_index.get(item.get("media"))
    if entry is None:
        raise ValueError(f"media {item.get('media')} is not in media.json")
    source = ctx.job.media_path(entry["path"], ctx.job.load())
    if not source.is_file():
        raise ValueError(f"the rendered map is missing: {entry['path']}")

    start = parse_fraction(item.get("in", 0), "in")
    at, duration = span_ms(item["at"], item["at"] + item["frames"], ctx.rate)
    end = start + Fraction(duration, 1000)
    if entry.get("duration") is not None:
        length = parse_fraction(entry["duration"], "duration")
        if start >= length:
            raise ValueError(f"it starts at {float(start):g}s but the render is {float(length):g}s long")
        if end > length:
            # Rounding to whole frames can overshoot by under a frame; only a real loss is worth a note.
            if end - length > 1 / Fraction(ctx.rate):
                ctx.notes.append(f"Map {item['id']} shortened to the {float(length):g}s render")
            end = length

    attrs = {"data-trove": item["id"], "data-map": Path(entry["path"]).parent.name}
    if "scene" in item:
        attrs["data-trove-scene"] = str(item["scene"])
    return {
        "id": item["id"],
        "src": _copy_in(source, ctx),
        "at": at / 1000,
        "time": [float(start), float(end)],
        "volume": 0 if item.get("mute") else 10 ** (float(item.get("gain", 0)) / 20),
        "attrs": attrs,
    }


def _copy_in(source: Path, ctx: SimpleNamespace) -> str:
    """Copy a render beside the film, so the project does not depend on the job folder."""
    place = getattr(ctx, "place_asset", None)
    if place is not None:
        return place(source, "maps", None)
    stat = source.stat()
    stamp = f"{source.resolve()}\0{stat.st_size}\0{stat.st_mtime_ns}"
    name = hashlib.sha256(stamp.encode()).hexdigest()[:24] + source.suffix
    target = ensure_within(ctx.asset_dir, ctx.asset_dir / "maps" / name)
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(f".{name}.part")
        try:
            shutil.copyfile(source, part)
            part.replace(target)
        finally:
            part.unlink(missing_ok=True)
    return _record(target, ctx)


def _record(path: Path, ctx: SimpleNamespace) -> str:
    relative = ctx.rel_to_film(path)
    written = getattr(ctx, "assets_written", None)
    if written is not None and relative not in written:
        written.append(relative)
    return relative


def _write_credits(ctx: SimpleNamespace) -> None:
    """Keep the attribution the maps require next to the copied renders."""
    try:
        lines = [text for _kind, text, _source in credit_rows(ctx.job)]
        if not lines:
            return
        target = ensure_within(ctx.asset_dir, ctx.asset_dir / "maps" / "CREDITS.txt")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        ctx.notes.append(f"Map credits to show with the film: {_record(target, ctx)}")
    except (RoughCutError, OSError, ValueError, KeyError) as exc:
        ctx.notes.append(f"Map credits could not be written: {exc}")
