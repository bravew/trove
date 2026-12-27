"""Evidence for opening and closing scenes. Only the applied cut is eligible."""

import hashlib
import json
import math
import re

from . import analysis, storyboard
from .common import RoughCutError, parse_fraction, parse_rate, read_json
from .timeline import (
    load_media,
    load_timeline,
    main_track,
    shown_media,
    source_range_seconds,
)


def _range(item, row, rate):
    start, length = source_range_seconds(item, rate)
    spans = []
    for use in row["review"].get("use", []):
        a = max(start, parse_fraction(use["in"]))
        b = min(start + length, parse_fraction(use["out"]))
        for left, right in row.get("candidates_s", [[float(a), float(b)]]):
            lo, hi = (
                max(float(a), float(parse_fraction(str(left)))),
                min(float(b), float(parse_fraction(str(right)))),
            )
            if hi - lo >= 0.25:
                spans.append((hi - lo, lo))
    return max(spans, default=None)


def rank(timeline, review, kind):
    rate = parse_rate(timeline["rate"])
    shots = [i for i in main_track(timeline)["items"] if not i.get("bookend")]
    bursts = {
        key: n
        for n, group in enumerate(review.get("bursts", []))
        for key in group["photos"]
    }
    words = set(
        re.findall(
            r"\w{3,}",
            (
                (timeline.get("title") or "") + " " + (review.get("story") or "")
            ).casefold(),
        )
    )
    choices = []
    for index, item in enumerate(shots):
        for key in shown_media(item):
            row = review["files"].get(key, {})
            note = row.get("review") or {}
            if (
                not note.get("what")
                or note.get("skip")
                or row.get("kind") not in ("photo", "video")
            ):
                continue
            video = row["kind"] == "video"
            span = _range(item, row, rate) if video else None
            if video and not span:
                continue
            position = index / max(1, len(shots) - 1)
            relevance = min(
                1, len(words.intersection(note["what"].casefold().split())) / 2
            )
            clarity = min(1, math.log1p(max(0, row.get("sharpness", 0))) / 6)
            if video:
                clarity = min(1, span[0] / 2) * (
                    1 - 0.5 * (row.get("speech_share") or 0)
                )
            score = (
                0.35 * clarity
                + 0.25 * relevance
                + 0.15 * (item.get("status") == "approved")
            )
            score += 0.25 * (
                position if kind == "outro" else (1 if video and index else 0.5)
            )
            # A hook should give a glimpse ahead instead of repeating the next shot.
            if kind == "intro" and index == 0 and len(shots) > 1:
                score -= 0.18
            choices.append(
                dict(
                    media=key,
                    kind=row["kind"],
                    start=span[1] if video else 0,
                    seconds=span[0] if video else 0,
                    scene=item.get("scene"),
                    shot=item["id"],
                    why=note["what"],
                    score=round(score, 4),
                    caption="",
                )
            )
    result, used, scenes = [], set(), set()
    while choices and len(result) < 24:
        best = max(
            choices, key=lambda c: c["score"] + 0.25 * (c["scene"] not in scenes)
        )
        choices.remove(best)
        group = bursts.get(best["media"], best["media"])
        if group not in used:
            result.append(best)
            used.add(group)
            scenes.add(best["scene"])
    return result


def context(job):
    if not job.timeline_file.is_file() or not job.storyboard_file.is_file():
        raise RoughCutError("Build the storyboard before choosing scenes or covers.")
    storyboard.require_applied(job)
    media = load_media(job.media_file)
    places = storyboard._load_places(job)
    timeline = load_timeline(job.timeline_file, media=media, places=places)
    if (
        storyboard.parse(job.storyboard_file.read_text(encoding="utf-8")).revision
        != timeline["revision"]
    ):
        raise RoughCutError(
            "The storyboard revision differs from the timeline. Reconcile it first."
        )
    path = job.directory / "analysis.json"
    review = read_json(path) if path.is_file() else {}
    missing = analysis.unreviewed(job, media, review)
    for entry in media["files"]:
        if entry["kind"] not in ("photo", "video") or entry.get("origin") in (
            "map",
            "derived",
        ):
            continue
        key = entry["id"]
        row = review.get("files", {}).get(key, {})
        if row.get("kind") != entry["kind"]:
            missing.append(key)
        if (
            row.get("kind") == "video"
            and row.get("pass") != "full"
            or row.get("kind") == "photo"
            and "sharpness" not in row
        ):
            missing.append(key)
    if missing or review.get("unreadable"):
        raise RoughCutError(
            "Run full analyze and review every source with analyze --notes. Check "
            + (", ".join(sorted(set(missing))) or "unreadable files")
        )
    plan = {kind: rank(timeline, review, kind) for kind in ("intro", "outro")}
    if not plan["intro"]:
        raise RoughCutError(
            "No reviewed pictures or usable video ranges in the current cut."
        )
    for rows in plan.values():
        for pick in rows:
            pick["signature"] = review["signatures"][pick["media"]]
    plan["revision"] = timeline["revision"]
    plan["cut"] = hashlib.sha256(
        json.dumps(
            [
                timeline,
                review,
                media,
                read_json(job.music_file) if job.music_file.exists() else None,
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return timeline, media, places, plan
