"""Command line for trove-rough-cut.

Every command runs as::

    uv run --frozen --project "${CLAUDE_SKILL_DIR}/scripts" roughcut <command> --job JOB

The command handlers live in their own modules and are imported lazily, so a
command that does not need a module (or an optional tool) never loads it.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

from .common import Job, RoughCutError, SchemaError, display_path, job_from_args, read_json, utc_now, write_json


def _load_media(job: Job) -> dict:
    from .timeline import load_media

    return load_media(job.media_file)


def _load_timeline(job: Job, media: Optional[dict] = None, places: Optional[dict] = None) -> dict:
    from .timeline import load_timeline

    if media is None and job.media_file.is_file():
        media = _load_media(job)
    if places is None and job.places_file.is_file():
        from .timeline import validate_places

        places = validate_places(read_json(job.places_file))
    return load_timeline(job.timeline_file, media=media, places=places)


# ── commands ─────────────────────────────────────────────────────────────────

def cmd_export(args: argparse.Namespace) -> dict:
    job = job_from_args(args)
    target = args.to
    media = _load_media(job)
    places = None
    if job.places_file.is_file():
        from .timeline import validate_places

        places = validate_places(read_json(job.places_file))
    timeline = _load_timeline(job, media, places)
    job_doc = job.load()
    out_dir = job.revision_dir(timeline.get("revision", 0), target)
    if target in ("otio", "resolve", "premiere", "xml"):
        from .color import export_grade
        from .export_otio import export_file

        export_media, grade = export_grade(job, timeline, media, out_dir, target)
        result = export_file(timeline, export_media, job.media_root(job_doc), out_dir, target)
        report = {
            "command": "export",
            "target": target,
            "revision": timeline.get("revision", 0),
            "output": display_path(result["output"], job.directory),
            "loss_report": display_path(result["loss_report"], job.directory),
            "lost": len(result["report"]["lost"]),
        }
        if grade is not None:
            report["grade"] = display_path(out_dir / "grade.md", job.directory)
            report["luts"] = len(grade["media_pool"]) + len(grade["clip_luts"]) + len(grade["photos"])
        return report
    if target == "mp4":
        from .preview import export_mp4

        return export_mp4(job, timeline, media, out_dir)
    if target == "capcut":
        from .export_capcut import export_capcut

        return export_capcut(job, timeline, media, out_dir)
    if target == "remotion":
        from .export_remotion import export_remotion

        return export_remotion(job, timeline, media, out_dir)
    raise RoughCutError(f"unknown export target {target!r}")


def cmd_check(args: argparse.Namespace) -> dict:
    job = job_from_args(args)
    problems: list[str] = []
    checked: list[str] = []
    job_doc = job.load()
    checked.append("job.json")
    media = None
    if job.media_file.is_file():
        try:
            media = _load_media(job)
            checked.append("media.json")
        except SchemaError as exc:
            problems.extend(exc.errors)
    else:
        problems.append("media.json is missing; run ingest")
    places = None
    if job.places_file.is_file():
        try:
            from .timeline import validate_places

            places = validate_places(read_json(job.places_file))
            checked.append("places.json")
        except SchemaError as exc:
            problems.extend(exc.errors)
    if job.timeline_file.is_file():
        try:
            timeline = _load_timeline(job, media, places)
            checked.append("timeline.json")
            for item in (i for t in timeline["tracks"] for i in t["items"]):
                if item["type"] in ("clip", "broll", "map", "photo") and media is not None:
                    path = job.media_path(next(f["path"] for f in media["files"] if f["id"] == item["media"]), job_doc)
                    if not path.is_file():
                        problems.append(f"media file for {item['id']} is missing: {path}")
            last = job.exports_dir / f"r{timeline.get('revision', 0):03d}"
            if last.is_dir():
                checked.append(display_path(last, job.directory))
        except SchemaError as exc:
            problems.extend(exc.errors)
    else:
        problems.append("timeline.json is missing; run storyboard build")
    return {
        "command": "check",
        "ok": not problems,
        "checked": checked,
        "problems": problems,
    }


def cmd_ingest(args: argparse.Namespace) -> dict:
    from .ingest import ingest_folder

    return ingest_folder(args)


def cmd_scan(args: argparse.Namespace) -> dict:
    from .scan import run_scan

    return run_scan(args)


def cmd_sheet(args: argparse.Namespace) -> dict:
    from .sheets import run_sheet_command

    return run_sheet_command(args)


def cmd_clock(args: argparse.Namespace) -> dict:
    from .ingest import clock_correction

    return clock_correction(args)


def cmd_sync(args: argparse.Namespace) -> dict:
    from .sync import run_sync_command

    return run_sync_command(args)


def cmd_music(args: argparse.Namespace) -> dict:
    from .music import run_music_command

    return run_music_command(args)


def cmd_storyboard(args: argparse.Namespace) -> dict:
    from .storyboard import run_storyboard_command

    return run_storyboard_command(args)


def cmd_pins(args: argparse.Namespace) -> dict:
    from .maps import run_pins_command

    return run_pins_command(args)


def cmd_broll(args: argparse.Namespace) -> dict:
    from .broll import run_broll_command

    return run_broll_command(args)


def cmd_map(args: argparse.Namespace) -> dict:
    from .maps import run_map_command

    return run_map_command(args)


def cmd_color(args: argparse.Namespace) -> dict:
    from .color import run_color_command

    return run_color_command(args)


def cmd_preview(args: argparse.Namespace) -> dict:
    from .preview import run_preview_command

    return run_preview_command(args)


def cmd_photos(args: argparse.Namespace) -> dict:
    from .photos import run_photos_command

    return run_photos_command(args)


# ── parser ───────────────────────────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="roughcut",
        description="Rough cuts for travel vlogs and multi-camera games.",
    )
    parser.add_argument("--job", dest="job_global", help="job folder")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, handler, help_text: str) -> argparse.ArgumentParser:
        child = sub.add_parser(name, help=help_text)
        child.add_argument("--job", dest="job", help="job folder")
        child.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print JSON")
        child.set_defaults(handler=handler)
        return child

    p = add("ingest", cmd_ingest, "build or refresh media.json and places.json")
    p.add_argument("folder", help="media folder (read only)")
    p.add_argument("--wait", type=float, default=30.0, help="seconds to wait for files still being copied (default 30)")
    p.add_argument("--no-places", action="store_true", help="skip place naming")
    p.add_argument("--geonames", help="path to a downloaded GeoNames cities file")

    p = add("scan", cmd_scan, "keyframe pass, or full pass for chosen files")
    p.add_argument("--full", action="store_true", help="full decode pass on files that may be used")
    p.add_argument("--files", nargs="*", help="media ids for the full pass")
    p.add_argument("--lut", help="LUT for viewing log clips on sheets")
    p.add_argument("--rotate", nargs="*", metavar="ID=DEGREES", help="turn a sideways clip clockwise, e.g. m003=90")
    p.add_argument("--estimate", action="store_true", help="only show expected time and disk space")

    p = add("sheet", cmd_sheet, "timecoded contact sheet for a closer look")
    p.add_argument("media_id", help="media id")
    p.add_argument("--from", dest="start", type=float, help="start in source seconds")
    p.add_argument("--to", dest="end", type=float, help="end in source seconds")
    p.add_argument("--fps", type=float, default=None, help="frames per second sampled onto the sheet")
    p.add_argument("--columns", type=int, default=4)
    p.add_argument("--lut", help="LUT to view the clip through")

    p = add("clock", cmd_clock, "correct a device clock")
    p.add_argument("device", help="device id or media id")
    p.add_argument("--offset", help="clock correction, e.g. -3.2s or +1h")
    p.add_argument("--utc-offset", help="the time zone the device was set to, e.g. +08:00, when its files do not say")
    p.add_argument("--from-media", help="use the capture time of this media as the truth")

    add("sync", cmd_sync, "align overlapping recordings").add_argument(
        "--anchor", action="append", default=[], help="anchor such as A=12:03.4,B=14:10.9"
    )

    p = add("music", cmd_music, "build music.json from a soundtrack")
    p.add_argument("track", nargs="?", help="soundtrack file")
    p.add_argument("--mode", choices=["key-moments", "full-rhythm", "background"], default=None)
    p.add_argument("--apply", action="store_true", help="move cuts to the rhythm within the small window")
    p.add_argument("--scenes", nargs="*", help="limit beat matching to these scene ids")
    p.add_argument("--speech", nargs="*", default=[], help="protected speech windows, as item=start-end seconds")

    p = add("storyboard", cmd_storyboard, "build, apply or check storyboard.md")
    p.add_argument("action", choices=["build", "apply", "check", "restore"])
    p.add_argument("--id", dest="item_id", help="left-out id to restore (restore)")
    p.add_argument("--from", dest="draft", metavar="FILE", help="draft JSON for the first cut (build)")
    p.add_argument("--prefer", choices=["length", "out"], help="which one wins when Length and Out disagree")
    p.add_argument("--keep", choices=["storyboard", "timeline"], help="settle a conflict; the other side is backed up")
    p.add_argument("--done", action="append", default=[], metavar="N=ANSWER", help="move request N to the history (apply)")

    p = add("pins", cmd_pins, "map pin settings")
    p.add_argument("action", choices=["on", "off", "set", "hide"])
    p.add_argument("place_id", nargs="?", help="place id")
    p.add_argument("--visibility", choices=["exact", "area", "hidden"])
    p.add_argument("--name", help="place name")
    p.add_argument("--lat", type=float)
    p.add_argument("--lng", type=float)

    p = add("broll", cmd_broll, "source b-roll with clear rights")
    p.add_argument("action", choices=["search", "fetch", "add", "list"])
    p.add_argument("query", nargs="*", help="search words or a pasted link")
    p.add_argument("--source", choices=["folder", "pexels", "pixabay", "youtube"], default=None)
    p.add_argument("--approve", help="approval reference for a download")
    p.add_argument("--limit", type=int, default=6)
    p.add_argument("--url", help="pasted link or approved result url")

    p = add("map", cmd_map, "map pins and map transition clips")
    p.add_argument("action", choices=["plan", "place"])
    p.add_argument("--clip", help="rendered map clip path")
    p.add_argument("--from-place", help="starting place id")
    p.add_argument("--to-place", help="ending place id")
    p.add_argument("--mode", choices=["car", "train", "plane"], default="car")

    p = add("color", cmd_color, "colour plan, approval sheet, settings and film look")
    p.add_argument("action", choices=["plan", "sheet", "set", "off", "on", "look"])
    p.add_argument("--lut", help="camera maker's LUT for a log group, or a .cube for the look")
    p.add_argument("--group", help="group id (one camera and mode)")
    p.add_argument("--item", help="item id (one shot for --exposure and friends)")
    p.add_argument("--samples", nargs="*", help="item ids to show in look samples")
    p.add_argument("--pick", help="look to apply: soft-film, warm-print, faded-cool, a .cube path, or none")
    p.add_argument("--strength", type=float, help="look strength 0..1")
    p.add_argument("--exposure", type=float, help="exposure change in stops (small, bounded)")
    p.add_argument("--temperature", type=float, help="warm (+) or cool (-) shift (small, bounded)")
    p.add_argument("--tint", type=float, help="green (+) or magenta (-) shift (small, bounded)")
    p.add_argument("--saturation", type=float, help="saturation multiplier, 0.85..1.15 (group balance)")
    p.add_argument("--contrast", type=float, help="contrast multiplier, 0.90..1.10 (group balance)")
    p.add_argument("--look-strength", type=float, help="how much look this group takes, 0..1")
    p.add_argument("--profile", choices=["log", "normal"], help="override the detected colour profile")
    p.add_argument("--reason", help="what a shot is matched to (required for shot changes)")
    p.add_argument("--reset", action="store_true", help="clear the group's balance or the shot's match")
    p.add_argument("--maps", dest="maps", action="store_true", default=None, help="grade map clips in this group too")
    p.add_argument("--no-maps", dest="maps", action="store_false", help="leave map clips ungraded (default)")

    p = add("photos", cmd_photos, "photo treatments, bursts and layouts")
    p.add_argument("action", choices=["plan", "bake", "bursts"], default="plan", nargs="?")
    p.add_argument("--item", help="item id")

    p = add("preview", cmd_preview, "render a proxy preview of the cut")
    p.add_argument("--scene", help="render one scene only")
    p.add_argument("--full", action="store_true", help="render from originals instead of proxies")

    add("export", cmd_export, "export to otio, resolve, premiere, capcut, remotion or mp4").add_argument(
        "--to", required=True, choices=["otio", "resolve", "premiere", "xml", "capcut", "remotion", "mp4"]
    )
    add("check", cmd_check, "validate the job and the last export")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = args.handler(args)
    except SchemaError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except RoughCutError as exc:
        print(f"roughcut: {exc}", file=sys.stderr)
        return 1
    as_json = bool(getattr(args, "json", False))
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        _print_human(result)
    return 0 if result.get("ok", True) is not False else 1


def _print_human(result: dict) -> None:
    command = result.get("command", "")
    if command == "export":
        print(f"exported {result['target']} (revision {result['revision']}) -> {result['output']}")
        print(f"loss report: {result['loss_report']} ({result['lost']} item(s) dropped)")
        return
    if command == "check":
        if result["ok"]:
            print(f"job is valid ({len(result['checked'])} files checked)")
        else:
            print("job has problems:")
            for problem in result["problems"]:
                print(f"  - {problem}")
        return
    for key, value in result.items():
        if key == "command":
            continue
        if isinstance(value, (list, dict)):
            print(f"{key}: {json.dumps(value, ensure_ascii=False)}")
        else:
            print(f"{key}: {value}")


if __name__ == "__main__":
    sys.exit(main())
