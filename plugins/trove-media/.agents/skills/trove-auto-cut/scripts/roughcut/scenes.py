"""Plan against the applied cut. Only apply/remove writes a storyboard revision."""

import math
import re
import shutil

from . import scene_edit, scene_plan, storyboard
from .common import (
    RoughCutError,
    ensure_within,
    job_from_args,
    parse_rate,
    read_json,
    sha256_file,
    write_json,
)
from .scene_args import THEMES
from .timeline import main_track, timeline_length_frames


def valid_scene(spec, media):
    picks = spec.get("picks")
    if not isinstance(picks, list) or not 1 <= len(picks) <= 12:
        return False
    if not isinstance(spec.get("cover_picks", []), list):
        return False
    for p in picks + spec.get("cover_picks", []):
        if not isinstance(p, dict) or not all(
            isinstance(p.get(k), str) for k in ("media", "shot", "signature", "caption")
        ):
            return False
        if (
            p.get("kind") not in ("photo", "video")
            or media is not None
            and media.get(p["media"], {}).get("kind") != p["kind"]
        ):
            return False
        if not all(
            isinstance(p.get(k), (int, float)) and math.isfinite(p[k]) and p[k] >= 0
            for k in ("start", "seconds")
        ):
            return False
    return (
        spec.get("theme") in THEMES[spec["kind"]]
        and spec.get("variant") in (1, 2, 3)
        and spec.get("motion") in ("gentle", "lively", "reduced")
        and all(isinstance(spec.get(k), str) for k in ("title", "subtitle", "stamp"))
        and all(
            isinstance(spec.get(k), list) and all(isinstance(v, t) for v in spec[k])
            for k, t in [("sections", str), ("beats", int), ("stops", str)]
        )
        and all(s in ("hook", "route", "prints", "title") for s in spec["sections"])
    )


def _recommend(timeline, plan):
    body = [i for i in main_track(timeline)["items"] if not i.get("bookend")]
    duration = sum(i["frames"] for i in body) / float(parse_rate(timeline["rate"]))
    intro, outro = next(
        pair
        for limit, pair in [
            (60, (2, 2)),
            (180, (5, 4)),
            (600, (8, 6)),
            (1800, (14, 8)),
            (float("inf"), (16, 10)),
        ]
        if duration < limit
    )
    video = any(p["kind"] == "video" for p in plan["intro"][:7])
    many = len(plan["intro"]) >= 3
    return {
        "intro": {
            "theme": "cinematic-destination"
            if video
            else "memory-box"
            if many
            else "hero-photograph",
            "seconds": intro,
        },
        "outro": {"theme": "closing-album" if many else "last-look", "seconds": outro},
    }


def _saved(job, side, plan):
    path = ensure_within(job.directory, job.directory / "scene-plan.json")
    saved = read_json(path) if path.is_file() else {}
    if not isinstance(saved, dict) or saved.get("cut") != plan["cut"]:
        raise RoughCutError(
            "Stale or missing scene plan. Run scenes plan and review the new choices."
        )
    rows = saved.get(side)
    if (
        not isinstance(rows, list)
        or not rows
        or not all(
            isinstance(row, dict)
            and isinstance(row.get("media"), str)
            and isinstance(row.get("caption", ""), str)
            for row in rows
        )
    ):
        raise RoughCutError(
            "The saved scene needs an ordered list of media ids and optional captions."
        )
    # Reconstruct every range, shot and signature from current evidence.
    return [row["media"] for row in rows[:7]], [
        row.get("caption", "") for row in rows[:7]
    ]


def _selection(args, plan, timeline):
    ranked = plan[args.side]
    by_id = {row["media"]: row for row in ranked}
    chosen = ranked[:7]
    if args.pick:
        if (
            len(set(args.pick)) != len(args.pick)
            or len(args.pick) > 12
            or not set(args.pick) <= by_id.keys()
        ):
            raise RoughCutError(
                "Choose up to 12 distinct reviewed ids from scenes plan."
            )
        chosen = [by_id[key] for key in args.pick]
    elif args.theme == "then-and-now":
        order = {item["id"]: n for n, item in enumerate(main_track(timeline)["items"])}
        chosen = sorted(chosen, key=lambda p: order[p["shot"]])
    elif args.side == "outro":
        chosen = chosen[::-1]
    if len(args.caption) > len(chosen):
        raise RoughCutError("Use at most one caption per pick, in order.")
    return [
        {
            **{
                k: p[k]
                for k in ("media", "kind", "start", "seconds", "shot", "signature")
            },
            "caption": args.caption[n] if n < len(args.caption) else "",
        }
        for n, p in enumerate(chosen)
    ]


def _background(job, plan):
    source = ensure_within(job.directory, job.directory / "covers/background-clean.png")
    if not source.is_file():
        raise RoughCutError("Run cover --export before using --cover.")
    record = read_json(ensure_within(job.directory, source.parent / "cover.json"))
    sources = record["aspects"][record["background_aspect"]]["sources"]
    refs = []
    for row in sources:
        if row["kind"] != "media":
            continue
        pick = next(
            (
                p
                for p in plan["intro"] + plan["outro"]
                if all(p[k] == row.get(k) for k in ("media", "shot", "signature"))
            ),
            None,
        )
        if (
            not pick
            or "at" in row
            and not pick["start"] <= row["at"] < pick["start"] + pick["seconds"]
        ):
            raise RoughCutError(
                "The cover uses a changed or excluded shot. Export a new cover."
            )
        refs.append(
            {
                k: pick[k]
                for k in (
                    "media",
                    "shot",
                    "signature",
                    "kind",
                    "start",
                    "seconds",
                    "caption",
                )
            }
        )
    key = sha256_file(source)
    path = ensure_within(job.directory, source.parent / (key + ".png"))
    if not path.exists():
        shutil.copyfile(source, path)
    if sha256_file(path) != key:
        raise RoughCutError("The saved cover has changed.")
    return key, refs


def run_scenes(args):
    job = job_from_args(args)
    side = args.side
    result = {"command": "scenes", "ok": True, "output": "storyboard.md", "notes": []}
    if args.from_plan and (args.remove or args.pick or args.caption or side == "plan"):
        raise RoughCutError(
            "Use --from-plan with intro or outro, without --pick, --caption or --remove."
        )
    if args.remove and side != "plan":
        storyboard.require_applied(job)
        media = storyboard.load_media(job.media_file)
        places = storyboard._load_places(job)
        timeline = storyboard.load_timeline(
            job.timeline_file, media=media, places=places
        )
        updated, result["notes"] = scene_edit.edit(job, timeline, media, side, None, 0)
    else:
        timeline, media, places, plan = scene_plan.context(job)
        plan["recommended"] = _recommend(timeline, plan)
        if args.cut and args.cut != plan["cut"]:
            raise RoughCutError(
                "Stale scene plan. Run scenes plan and review the new choices."
            )
        if side == "plan":
            write_json(job.directory / "scene-plan.json", plan)
            return {
                **result,
                "output": "scene-plan.json",
                "plan": plan,
                "notes": [
                    f"{k}: {v['theme']} ({v['seconds']} s)"
                    for k, v in plan["recommended"].items()
                ],
            }
        if args.from_plan:
            args.pick, args.caption = _saved(job, side, plan)
        if args.accent and not re.fullmatch("#[0-9a-fA-F]{6}", args.accent):
            raise RoughCutError("Use #RRGGBB for the accent.")
        if args.compare and not 2 <= len(args.compare) <= 3:
            raise RoughCutError("Compare two or three themes.")
        rec = plan["recommended"][side]
        names = (
            THEMES[side]
            if args.catalog
            else args.compare or [args.theme or rec["theme"]]
        )
        if not set(names) <= set(THEMES[side]):
            raise RoughCutError("Unknown theme. Choose from " + ", ".join(THEMES[side]))
        seconds = args.seconds if args.seconds is not None else rec["seconds"]
        if not 1 <= seconds <= 20:
            raise RoughCutError("Choose 1 to 20 seconds.")
        rate = parse_rate(timeline["rate"])
        frames = round(seconds * rate)
        if (
            not args.catalog
            and "creator-end-screen" in names
            and (
                seconds < 5
                or timeline_length_frames(timeline)
                + frames
                - sum(
                    i["frames"]
                    for i in main_track(timeline)["items"]
                    if i.get("bookend", {}).get("kind") == "outro"
                )
                < 25 * rate
            )
        ):
            raise RoughCutError(
                "Creator end screens need 5–20 seconds and a film of at least 25 seconds."
            )
        sections = args.sections or [
            "hook",
            *(["route"] if args.stop else []),
            "prints",
            "title",
        ]
        if "route" in sections and len(args.stop) < 2:
            raise RoughCutError(
                "Confirm at least two --stop labels for the schematic route."
            )
        spec = dict(
            edition=1,
            kind=side,
            theme=names[0],
            variant=args.variant,
            title=args.title or timeline.get("title") or "Untitled",
            subtitle=args.subtitle,
            stamp=args.stamp,
            accent=args.accent or None,
            motion=args.motion,
            sections=sections,
            stops=args.stop,
            music=args.music,
            song=args.song,
            cover=args.cover,
            picks=_selection(args, plan, timeline),
        )
        if args.cover:
            spec["cover_id"], spec["cover_picks"] = _background(job, plan)
        updated, result["notes"] = scene_edit.edit(
            job, timeline, media, side, spec, frames
        )
        if not args.apply:
            from .scene_film import compare

            variants = [
                (name, v)
                for name in names
                for v in (range(1, 4) if args.variants else [args.variant])
            ]
            files = compare(
                job, updated, media, side, variants, args.catalog or args.variants
            )
            return {
                **result,
                "output": "\n".join(files),
                "files": files,
                "cut": plan["cut"],
            }
    if updated != timeline:
        storyboard.commit(job, updated, media, places)
    return {**result, "revision": updated["revision"]}
