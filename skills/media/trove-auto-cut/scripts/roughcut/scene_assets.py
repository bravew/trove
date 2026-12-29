"""Checks shared by native projects and cached MP4 scenes."""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import TYPE_CHECKING

from .common import Job, RoughCutError, ensure_within, parse_fraction, read_json

if TYPE_CHECKING:
    from .picture import Canvas


def cover_file(job: Job, spec: dict) -> Path:
    cover_id = spec.get("cover_id")
    if not isinstance(cover_id, str) or not re.fullmatch(r"[0-9a-f]{64}", cover_id):
        raise RoughCutError("a scene's cover_id must be 64 lower-case hex digits")
    path = ensure_within(job.directory, job.directory / "covers" / f"{cover_id}.png")
    if not path.is_file():
        raise RoughCutError(f"the cover covers/{cover_id}.png is missing")
    from .common import sha256_file

    if sha256_file(path) != cover_id:
        raise RoughCutError(
            "The saved cover changed. Export a new background and reapply the scene."
        )
    return path


def check_bookends(canvas: Canvas, items: list[dict]) -> None:
    """Stop before writing anything if a scene names media that is missing or left out by the review."""
    path = canvas.job.directory / "analysis.json"
    reviewed = read_json(path).get("files", {}) if items and path.is_file() else {}
    for item in items:
        spec = item["bookend"]
        if not isinstance(spec.get("picks"), list) or not spec["picks"]:
            raise RoughCutError(
                "Choose reviewed media with scenes intro or outro before export."
            )
        for pick in [*spec["picks"], *spec.get("cover_picks", [])]:
            key, kind = pick.get("media"), pick.get("kind")
            entry = canvas.media.get(key)
            if not entry or kind not in ("video", "photo") or entry["kind"] != kind:
                raise RoughCutError(
                    f"{item['id']}: the scene names {key!r}, which is not a {kind} of this job"
                )
            if "skip" in (reviewed.get(key, {}).get("review") or {}):
                raise RoughCutError(
                    f"{item['id']}: the scene uses {key}, which the review left out"
                )
            if not canvas.job.media_path(entry["path"], canvas.job_doc).is_file():
                raise RoughCutError(f"{key} is missing: {entry['path']}")
            if pick.get("shot"):
                from .analysis import _signature
                from .scene_plan import _range
                from .timeline import shown_media

                shot = canvas.items.get(pick["shot"])
                row = reviewed.get(key, {})
                if (
                    not shot
                    or key not in shown_media(shot)
                    or not row.get("review")
                    or pick.get("signature") != _signature(canvas.job, entry)
                ):
                    raise RoughCutError(
                        f"{key}: the source or shot changed. Review the scene again."
                    )
                if kind == "video":
                    span = _range(shot, row, canvas.rate)
                    if (
                        not span
                        or pick["start"] < span[1]
                        or pick["start"] + pick["seconds"] > sum(span) + 1e-7
                    ):
                        raise RoughCutError(
                            f"{key}: the highlight is outside the reviewed shot."
                        )
            if kind == "video":
                start, seconds = pick.get("start"), pick.get("seconds")
                if not (
                    all(
                        isinstance(n, (int, float)) and math.isfinite(n)
                        for n in (start, seconds)
                    )
                    and 0 <= start < parse_fraction(entry["duration"])
                    and seconds > 0
                ):
                    raise RoughCutError(
                        f"{item['id']}: the scene's range of {key} is outside the video"
                    )
        if spec.get("cover"):
            cover_file(canvas.job, spec)
