"""Command line for trove-auto-cut.

Every command runs as::

    uv run --frozen --project "${CLAUDE_SKILL_DIR}/scripts" autocut <command> --job JOB

The command handlers live in their own modules and are imported lazily, so a
command that does not need a module (or an optional tool) never loads it.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

from . import labels, progress
from .delivery_policy import PROFILES
from .timeline import RESOLUTIONS
from .common import Job, RoughCutError, SchemaError, display_path, job_from_args, read_json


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
    profile = getattr(args, "profile", None)
    codec = getattr(args, "codec", None)
    estimate = getattr(args, "estimate", False)
    if target != "mp4" and (profile or codec or estimate):
        raise RoughCutError("--profile, --codec and --estimate require --to mp4")
    media = _load_media(job)
    places = None
    if job.places_file.is_file():
        from .timeline import validate_places

        places = validate_places(read_json(job.places_file))
    timeline = _load_timeline(job, media, places)
    from .angles import stale_game
    from .maps import stale_map_items

    stale = stale_map_items(timeline, media, places) + stale_game(job, timeline)
    if stale:
        raise RoughCutError("Nothing was exported:\n" + "\n".join(f"  - {line}" for line in stale))
    job_doc = job.load()
    out_dir = job.revision_dir(timeline.get("revision", 0), target)
    if args.into:
        if target not in ("resolve", "remotion"):
            raise RoughCutError("use --into with --to resolve or --to remotion")
        out_dir = Path(args.into).expanduser().resolve()
        if target == "resolve":
            try:
                out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
                if any(out_dir.iterdir()):
                    raise RoughCutError("choose a new or empty folder under a Resolve Media Storage location for --into")
            except OSError as exc:
                raise RoughCutError(f"cannot prepare Resolve export folder {out_dir}: {exc}") from exc
    if target in ("otio", "resolve", "premiere", "xml"):
        from .color import export_grade
        from . import mixplan
        from .common import parse_rate
        from .export_otio import export_file
        from .labelfilm import label_notes
        from .labels import styled_titles
        from .photoclip import gallery_notes
        from .photos import bake_for_export
        from .timeline import iter_items, media_index, timeline_length_frames
        from .titles import bake_titles

        # A baked photo already has its colour; a plain still gets a graded copy.
        swaps = {**bake_for_export(job, timeline, media), **bake_titles(job, timeline, media)}
        stills, grade = export_grade(job, timeline, media, out_dir, target, skip=swaps)
        heard = SimpleNamespace(job=job, job_doc=job_doc, media=media_index(media), rate=parse_rate(timeline["rate"]))
        result = export_file(timeline, _editor_media(job, media, job_doc), job.media_root(job_doc), out_dir, target,
                             baked={**stills, **swaps}, music_off=mixplan.report(heard, timeline, 0, timeline_length_frames(timeline)))
        report = {
            "command": "export",
            "target": target,
            "revision": timeline.get("revision", 0),
            "output": display_path(result["output"], job.directory),
            "loss_report": display_path(result["loss_report"], job.directory),
            "lost": len(result["report"]["lost"]),
        }
        spoken = gallery_notes([item for _, item in iter_items(timeline)], parse_rate(timeline["rate"])) + label_notes(styled_titles(timeline))
        if spoken:
            report["notes"] = spoken
        if grade is not None:
            report["grade"] = display_path(out_dir / "grade.md", job.directory)
            report["luts"] = len(grade["media_pool"]) + len(grade["clip_luts"]) + len(grade["photos"])
        if result.get("media"):
            report["media_folder"] = display_path(result["media"]["folder"], job.directory)
            report["media_files"] = result["media"]["files"]
            if result["media"]["copied"]:
                report["media_copied"] = result["media"]["copied"]
        return _with_credits(job, timeline, out_dir, report)
    if target == "mp4":
        from .preview import estimate_mp4, export_mp4

        if estimate:
            return estimate_mp4(job, timeline, media, profile, codec)
        result = export_mp4(job, timeline, media, out_dir, profile=profile or "balanced", codec=codec)
        return _with_credits(job, timeline, out_dir, result)
    if target == "capcut":
        from .export_capcut import export_capcut

        return _with_credits(job, timeline, out_dir, export_capcut(job, timeline, media, out_dir))
    if target == "remotion":
        from .export_remotion import export_remotion

        return _with_credits(job, timeline, out_dir, export_remotion(job, timeline, media, out_dir))
    raise RoughCutError(f"unknown export target {target!r}")


def _editor_media(job: Job, media: dict, job_doc: dict) -> dict:
    """Editors open real paths; a rendered map clip lives inside the job folder."""
    files = [
        {**entry, "path": str(job.media_path(entry["path"], job_doc))} if entry["path"].startswith("@job/") else entry
        for entry in media["files"]
    ]
    return {**media, "files": files}


def _with_credits(job: Job, timeline: dict, out_dir: Path, result: dict) -> dict:
    """Add credits.md beside the export and name any b-roll whose rights are open."""
    from .ledger import write_export_credits

    if result["target"] != "capcut":  # that package has its own captions file
        from .subtitles import export as export_subtitles

        written = export_subtitles(job, timeline, _load_media(job), out_dir)
        if written:
            result["subtitles"] = display_path(out_dir / written, job.directory)
    warnings = write_export_credits(job, timeline, out_dir)
    if (out_dir / "credits.md").is_file():
        result["credits"] = display_path(out_dir / "credits.md", job.directory)
    if warnings:
        result["rights_warnings"] = warnings
    return result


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
    timeline = None
    if job.timeline_file.is_file():
        try:
            timeline = _load_timeline(job, media, places)
            checked.append("timeline.json")
            from .angles import stale_game
            from .maps import stale_map_items

            problems.extend(stale_game(job, timeline))
            if media is not None:
                problems.extend(stale_map_items(timeline, media, places))
            for item in (i for t in timeline["tracks"] for i in t["items"]):
                if item["type"] in ("clip", "broll", "map", "photo") and media is not None:
                    for media_id in (item["media"], *item.get("panels", [])):
                        path = job.media_path(next(f["path"] for f in media["files"] if f["id"] == media_id), job_doc)
                        if not path.is_file():
                            problems.append(f"media file for {item['id']} is missing: {path}")
            last = job.exports_dir / f"r{timeline.get('revision', 0):03d}"
            if last.is_dir():
                checked.append(display_path(last, job.directory))
        except SchemaError as exc:
            problems.extend(exc.errors)
    else:
        problems.append("timeline.json is missing; run storyboard build")
    from .timeline import validate_color_doc, validate_music_doc, validate_sync_doc

    for path, validate in (
        (job.sync_file, validate_sync_doc), (job.music_file, validate_music_doc), (job.color_file, validate_color_doc),
    ):
        if path.is_file():
            errors = validate(read_json(path))
            problems.extend(errors)
            if not errors:
                checked.append(path.name)
    from .formats import format_summary
    from .ledger import verify_files
    from .subtitles import FILE as subtitles_name, validate_doc

    if (job.directory / subtitles_name).is_file():
        errors = validate_doc(read_json(job.directory / subtitles_name), media)
        problems.extend(errors)
        if not errors:
            checked.append(subtitles_name)
    problems.extend(verify_files(job))
    return {
        "command": "check",
        "ok": not problems,
        **({"film": format_summary(timeline, media)} if timeline and media else {}),
        "checked": checked,
        "problems": problems,
    }


def cmd_ingest(args: argparse.Namespace) -> dict:
    from .ingest import ingest_folder

    return ingest_folder(args)


def cmd_analyze(args: argparse.Namespace) -> dict:
    from .analysis import run_analyze

    return run_analyze(args)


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


def cmd_shot(args: argparse.Namespace) -> dict:
    from .storyboard import run_shot_command

    return run_shot_command(args)


def cmd_labels(args: argparse.Namespace) -> dict:
    from .labelfilm import run_labels_command

    return run_labels_command(args)


def cmd_derive(args: argparse.Namespace) -> dict:
    from .derive import run_derive_command

    return run_derive_command(args)


def cmd_pins(args: argparse.Namespace) -> dict:
    from .maps import run_pins_command

    return run_pins_command(args)


def cmd_logo(args: argparse.Namespace) -> dict:
    from .logos import run_logo_command

    return run_logo_command(args)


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


def cmd_rally(args: argparse.Namespace) -> dict:
    from .rally import run_rally_command

    return run_rally_command(args)


def cmd_angles(args: argparse.Namespace) -> dict:
    from .angles import run_angles_command

    return run_angles_command(args)


def _label_game(args: argparse.Namespace, result: dict) -> None:
    """Whatever touches a game cut says that the mode is experimental."""
    if args.command not in ("storyboard", "preview", "export", "check"):
        return
    try:
        game = read_json(job_from_args(args).timeline_file).get("game")
    except (RoughCutError, OSError, ValueError, AttributeError):
        return
    if game:
        from .angles import EXPERIMENTAL

        result["mode"] = EXPERIMENTAL


# ── parser ───────────────────────────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="autocut",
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

    p = add("analyze", cmd_analyze, "review all the footage and record visual observations")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--estimate", action="store_true", help="estimate time and disk space without scanning")
    mode.add_argument("--notes", metavar="FILE", help="merge visual notes and proposed B-roll into the analysis")
    p.add_argument("--quick", action="store_true", help="sample video keyframes instead of the full pass")
    p.add_argument("--lut", help="LUT for viewing log clips on sheets")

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

    p = add("sync", cmd_sync, "align overlapping recordings")
    p.add_argument("--anchor", action="append", default=[], help="anchor such as A=12:03.4,B=14:10.9")
    p.add_argument("--clear-anchors", action="store_true", help="forget earlier anchors")
    p.add_argument("--camera", action="append", default=[], metavar="NAME=IDS", help="say which files one camera shot")

    p = add("music", cmd_music, "build music.json from a soundtrack, and match cuts to its beat")
    p.add_argument("track", nargs="?", help="soundtrack file")
    p.add_argument("--cue", action="append", default=None, metavar="SONG@SCENE[+SECONDS]",
                   help="start a song at a scene, that many seconds into the song; repeat it for each song. "
                        "SONG@end puts the last sound of the last song on the last frame")
    p.add_argument("--mode", choices=["key-moments", "full-rhythm", "background"], default=None)
    p.add_argument("--apply", action="store_true", help="place the soundtrack and move cuts to the rhythm")
    p.add_argument("--scenes", nargs="*", help="limit beat matching to these scene ids")
    p.add_argument("--protect", "--speech", dest="protect", nargs="*", default=None, metavar="ITEM[=START-END]",
                   help="cuts that stay, or ranges of a shot in source seconds that no cut may enter")
    p.add_argument("--points", nargs="*", default=None, metavar="SECONDS", help="hand-picked beat times in the song")
    p.add_argument("--beat-one", type=float, default=None, metavar="SECONDS", help="the first beat of a bar, confirmed by ear")
    p.add_argument("--window", type=int, default=None, help=f"how many frames a cut may move (default {6})")

    p = add("storyboard", cmd_storyboard, "build, apply or check storyboard.md, or choose the film's size or title fonts")
    p.add_argument("action", choices=["build", "apply", "check", "restore", "fonts", "size"])
    p.add_argument("value", nargs="?", choices=RESOLUTIONS, help="4k, or source for the size of the footage (size)")
    p.add_argument("--sharpen", type=float, metavar="0-1", help="how strongly enlarged footage is sharpened; 0 turns it off (size)")
    p.add_argument("--id", dest="item_id", help="left-out id to restore (restore)")
    p.add_argument("--from", dest="draft", metavar="FILE", help="draft JSON for the first cut (build), or title fonts JSON or off (fonts)")
    p.add_argument("--prefer", choices=["length", "out"], help="which one wins when Length and Out disagree")
    p.add_argument("--uneven-rates", choices=["motion", "nearest"], dest="uneven_rates",
                   help="how clips whose frame rate does not divide evenly are converted (default motion)")
    p.add_argument("--loop", metavar="TRANSITION", help="turn the last picture into the first, such as 'dissolve 0.8', or 'off' (build)")
    p.add_argument("--keep", choices=["storyboard", "timeline"], help="settle a conflict; the other side is backed up")
    p.add_argument("--done", action="append", default=[], metavar="N=ANSWER", help="move request N to the history (apply)")

    p = add("shot", cmd_shot, "change the volume of a shot or a song, or a title's style")
    p.add_argument("items", nargs="+", metavar="ID", help="shot, song or title ids")
    p.add_argument("--gain", metavar="DB", help="louder or quieter in dB, such as --gain=-6; 0 puts it back")
    p.add_argument("--sound", choices=["on", "off", "lead", "under"],
                   help="off: no sound; lead: the music stops for this shot; under: it stays quiet under the music; "
                        "on: the words in it decide")
    p.add_argument("--style", choices=[*labels.STYLES, *labels.CLASSIC, "film"], help="how a title looks; film: like the other titles")
    p.add_argument("--motion", choices=labels.MOTIONS, help="how a title comes in")
    p.add_argument("--position", choices=[*labels.POSITIONS, "auto"], help="where a title stands; auto: the calmest corner")
    p.add_argument("--accent", metavar="#RRGGBB", help="its colour, or auto for one from the shot")

    p = add("labels", cmd_labels, "list the title styles, show them over the film's pictures, or set the film's")
    p.add_argument("--style", choices=[*labels.STYLES, *labels.CLASSIC], help="the style of every title without its own")
    p.add_argument("--motion", choices=labels.MOTIONS, help="how they come in")
    p.add_argument("--position", choices=labels.POSITIONS, help="one place for all, instead of the calmest corner of each shot")
    p.add_argument("--accent", metavar="#RRGGBB", help="one colour for all, instead of one from each shot")
    p.add_argument("--stills", action="store_true", help="draw a sheet of the styles and change nothing")
    p.add_argument("--text", help="the words on the sheet (default: the film's own titles)")

    p = add("derive", cmd_derive, "make a freeze frame, another speed, a closer view or an opening title as a new clip")
    p.add_argument("media", help="media id of the footage")
    p.add_argument("--from", dest="start", help="start in source seconds")
    p.add_argument("--to", dest="end", help="end in source seconds")
    p.add_argument("--speed", help="2 is twice as fast, 0.5 is half speed; the new clip has no sound")
    p.add_argument("--zoom", help="1.4 for a closer view, or 1:1.4 to move closer")
    p.add_argument("--focus", metavar="X,Y", help="what stays in view, as shares of the picture from its top left (default 0.5,0.5)")
    p.add_argument("--freeze", metavar="SECONDS", help="hold the picture at this source time")
    p.add_argument("--hold", metavar="SECONDS", help="how long a freeze lasts (default 2)")
    p.add_argument("--title", help="an opening title that rises from behind the skyline of a scenery shot")
    p.add_argument("--caption", action="append", help="a line in the lower left under a rule; up to three, needs --title")
    p.add_argument("--place", metavar="X,Y", help="middle of the title and its baseline, as shares of the picture (default 0.5,0.18)")
    p.add_argument("--font", metavar="PATH", help="font file for the title and captions (default: the film's title fonts)")
    p.add_argument("--theme", help="type for the kind of film: expedition, heritage, classic, coast, city or journal")
    p.add_argument("--catalog", action="store_true", help="draw every theme on the shot as one sheet, and make no clip")
    p.add_argument("--ink", metavar="COLOUR", help="title colour: auto (from the sky, the default), light, dark or #RRGGBB")
    p.add_argument("--accent", metavar="COLOUR", help="rule over the captions: footage (default) or #RRGGBB")
    p.add_argument("--sky-level", type=float, metavar="0-1", help="brightness above which a pixel counts as sky (default 0.53)")
    p.add_argument("--front", action="store_true", help="draw the title over everything, not behind the skyline")

    p = add("pins", cmd_pins, "map pin settings")
    p.add_argument("action", choices=["on", "off", "add", "set", "hide", "list"])
    p.add_argument("place_id", nargs="?", help="place id")
    p.add_argument("--visibility", choices=["exact", "area", "hidden"])
    p.add_argument("--name", help="place name")
    p.add_argument("--lat", type=float)
    p.add_argument("--lng", type=float)
    p.add_argument("--airport", metavar="LAT,LNG", help="airport coordinates for a flight leg")
    p.add_argument("--local-name", help="the name in the local language, shown under the first on a map")
    p.add_argument("--landmark", metavar="PICTURE", help="the cartoon map's drawing for this stop, such as pagoda, food or station")
    p.add_argument("--scenes", nargs="+", metavar="ID", help="scenes filmed at this stop (add, set)")

    p = add("logo", cmd_logo, "a venue's official logo as its map pin")
    p.add_argument("action", choices=["find", "use", "remove"])
    p.add_argument("place_id", nargs="?", help="place id")
    p.add_argument("--venue", metavar="NAME", help="the venue's full name to search for (default: the place's name)")
    p.add_argument("--entity", metavar="Q12345", help="the Wikidata entry the user picked")
    p.add_argument("--icon", metavar="KIND", help="look for a free icon of this kind of venue instead, such as museum")
    p.add_argument("--url", help="the logo's address on the venue's own site, or its page on Wikimedia Commons")
    p.add_argument("--site-approved", action="store_true", help="the user agreed to fetch from that site")
    p.add_argument("--file", help="the user's own logo: a PNG with a transparent background, or an SVG (use)")
    p.add_argument("--approve", metavar="CODE", help="the code of the picture the user said yes to (use)")

    p = add("broll", cmd_broll, "source b-roll with clear rights")
    p.add_argument("action", choices=["search", "fetch", "add", "score", "list"])
    p.add_argument("query", nargs="*", help="subject words, a pasted link, a result id or a file")
    p.add_argument("--source", choices=["folder", "unused", "pexels", "pixabay", "commons", "youtube"], default=None)
    p.add_argument("--folder", help="the user's b-roll folder or trove-broll-ingest library")
    p.add_argument("--scene", help="take place, season and time of day from this scene")
    p.add_argument("--place", help="take them from this place id")
    p.add_argument("--place-name", help="place name to search for")
    p.add_argument("--season", choices=["winter", "spring", "summer", "autumn"])
    p.add_argument("--time", choices=["night", "sunrise", "morning", "midday", "afternoon", "sunset", "evening"])
    p.add_argument("--cc-only", action="store_true", help="YouTube's Creative Commons filter (not tried live)")
    p.add_argument("--dry-run", action="store_true", help="show the search words and send nothing")
    p.add_argument("--section", help="part of a YouTube clip, e.g. 1:10-1:25")
    p.add_argument("--approve", help="the approval code shown for one clip")
    p.add_argument("--out", help="folder for downloaded b-roll (default: JOB/broll)")
    p.add_argument("--own", action="store_true", help="the user's own footage, with confirmed rights")
    p.add_argument("--licence", help="the licence the user stated for a local file")
    p.add_argument("--creator", help="who made a local file")
    p.add_argument("--link", help="where a local file came from")
    p.add_argument("--seen", help="what in the frames shows the score")
    p.add_argument("--place-match", choices=["contradicted", "possible", "supported", "unknown"])
    p.add_argument("--season-match", choices=["contradicted", "possible", "supported", "unknown"])
    p.add_argument("--time-match", choices=["contradicted", "possible", "supported", "unknown"])
    p.add_argument("--limit", type=int, default=6)
    p.add_argument("--url", help="pasted YouTube link")

    p = add("map", cmd_map, "map pins and map transition clips")
    p.add_argument("action", choices=["plan", "place", "credits"])
    p.add_argument("--clip", help="rendered map clip path")
    p.add_argument("--from-place", help="starting place id")
    p.add_argument("--to-place", help="ending place id")
    p.add_argument("--places", nargs="+", metavar="ID", help="show these places as pins without a route, in this order (plan, place)")
    p.add_argument("--mode", choices=["car", "train", "plane", "ship", "walk", "cycle", "ferry", "bus", "boat"], default=None,
                   help="travel mode the user confirmed (the renderer animates only car, train, plane and ship)")
    p.add_argument("--engine", choices=["offline", "maplibre", "google"], default=None)
    p.add_argument("--style", choices=["3d-terrain", "classic-terrain", "satellite", "dark", "cartoon"], default=None,
                   help="cartoon is an illustrated map drawn on this computer")
    p.add_argument("--resolution", choices=["1080p", "4k"], default=None,
                   help="size of the map clip (default: the film's)")
    p.add_argument("--seconds", type=float, help="length of the map clip")
    p.add_argument("--scene", metavar="ID", help="put the clip before this scene: one on the way to the arrival, or any scene for --places")
    p.add_argument("--online-approved", action="store_true",
                   help="the user agreed that stops may be sent to an online map service")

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
    p.add_argument("--tint", type=float, help="magenta (+) or green (-) shift (small, bounded)")
    p.add_argument("--saturation", type=float, help="saturation multiplier, 0.85..1.15 (group balance)")
    p.add_argument("--contrast", type=float, help="contrast multiplier, 0.90..1.10 (group balance)")
    p.add_argument("--look-strength", type=float, help="how much look this group takes, 0..1")
    p.add_argument("--profile", choices=["log", "normal"], help="override the detected colour profile")
    p.add_argument("--reason", help="what a shot is matched to (required for shot changes)")
    p.add_argument("--reset", action="store_true", help="clear the group's balance or the shot's match")
    p.add_argument("--maps", dest="maps", action="store_true", default=None, help="grade map clips in this group too")
    p.add_argument("--no-maps", dest="maps", action="store_false", help="leave map clips ungraded (default)")

    from .scene_args import add_cover, add_scenes, cmd_cover, cmd_scenes

    add_cover(add("cover", cmd_cover, "preview and export film covers"))
    add_scenes(add("scenes", cmd_scenes, "plan, compare or apply opening and ending scenes"))
    p = add("photos", cmd_photos, "photo treatments, bursts and layouts")
    p.add_argument("action", choices=["plan", "bake", "bursts", "set", "film", "clip", "theme"], default="plan", nargs="?")
    p.add_argument("--best-of-burst", action="store_true", help="keep only the sharpest of near-identical burst photos (film)")
    p.add_argument("--look", metavar="LOOK", help="calm, cinematic or display: the transitions of a photo film (film); a scene of --scene (clip)")
    p.add_argument("--photos", nargs="+", metavar="ID", help="the photos in viewing order (clip), or to show themes with (theme --stills)")
    previews = p.add_mutually_exclusive_group()
    previews.add_argument("--catalog", action="store_true", help="compare all 16 gallery designs")
    previews.add_argument("--variants", action="store_true", help="compare arrangements and backgrounds of --theme")
    previews.add_argument("--compare", nargs="+", metavar="NAME", help="motion preview of two or three themes")
    p.add_argument("--variant", type=int, choices=(1, 2, 3), help="pin an arrangement instead of alternating")
    p.add_argument("--ground", type=int, choices=(1, 2), help="coordinated background number")
    p.add_argument("--presentation", choices=("hero-first", "detail-each", "assemble", "detail-off"))
    p.add_argument("--theme", metavar="NAME", help="one of 16 designs from photos theme --catalog, or classic or cork (theme, clip)")
    p.add_argument("--mix", nargs="+", metavar="NAME", help="designs from the catalog that the film's galleries take in turn (theme)")
    p.add_argument("--scene", nargs="+", metavar="SCENE", help="gallery, table, film, postcards, mosaic, stack or wall; a theme may name several (theme, clip)")
    p.add_argument("--background", metavar="KIND", help="auto, paper, linen, cork, solid, gradient, blur, footage or image (theme, clip)")
    p.add_argument("--color", nargs="+", metavar="HEX", help="colour of the background, two for a gradient (theme, clip)")
    p.add_argument("--image", nargs="+", metavar="FILE", help="your own background picture (theme, clip); several take turns from gallery to gallery (theme)")
    p.add_argument("--credit", action="append", metavar="LINE", help="credit line for a downloaded background: maker, site, licence and link (theme)")
    p.add_argument("--frame", metavar="STYLE", help="print, polaroid, gilt or none (theme, clip)")
    p.add_argument("--motion", metavar="PRESET", help="calm, lift, fade, slide, unveil, illuminate, reduced or legacy travel/lively (theme, clip)")
    p.add_argument("--template", metavar="FILE", help="your own HTML scene, drawn from window.SCENE (theme, clip)")
    p.add_argument("--caption", action="append", metavar="ID=WORDS", help="words under a photo; '大树 // The big tree' is two lines (clip)")
    p.add_argument("--place", metavar="WORDS", help="the place written on the postcards (clip)")
    p.add_argument("--no-date", action="store_true", help="leave the day the photos were taken off the picture (clip)")
    p.add_argument("--backdrop", metavar="ID@SECONDS", help="moving footage behind the photos, from this moment (clip)")
    p.add_argument("--stills", action="store_true", help="only sheets of still pictures: of every scene when none is named (clip), of every theme (theme)")
    p.add_argument("--page", metavar="FILE", help="draw this HTML page instead; it needs window.seek(seconds) (clip)")
    p.add_argument("--clip", metavar="FILE", help="take in a finished video from another tool (clip)")
    p.add_argument("--pace", choices=["calm", "normal", "quick"], help="how long photos stay (film, clip, theme)")
    p.add_argument("--length", type=float, metavar="SECONDS", help="wanted length of the whole film (film) or of the clip (clip)")
    p.add_argument("--shape", choices=["landscape", "portrait", "square"], help="shape of the screen; the default follows the photos (film)")
    p.add_argument("--loop", action="store_true", help="the last picture turns into the first (film)")
    p.add_argument("--captions", action="store_true", help="show the photos' own descriptions (film)")
    p.add_argument("--replace", action="store_true", help="write a new film draft over the old one (film)")
    p.add_argument("--item", help="item id")
    p.add_argument("--treatment", help="slideshow, snapshot, full-screen, collage or gallery (set)")
    p.add_argument("--layout", help="a collage's layout (columns, cards, wall, strip, magazine) or a gallery's scene; 'theme' lets the theme choose (set)")
    p.add_argument("--move", help="none, push-in, push-out, pan-left, pan-right, pan-up or pan-down (set)")
    p.add_argument("--focus", metavar="X,Y", help="the subject, as shares of the upright photo from its top left, or 'none' (set)")

    p = add("preview", cmd_preview, "render a proxy preview of the cut")
    p.add_argument("--scene", help="render one scene only")
    p.add_argument("--full", action="store_true", help="render from originals instead of proxies")

    p = add("rally", cmd_rally, "experimental: mark before-serve, in-play, dead and uncertain time in a game")
    p.add_argument("action", choices=["mark", "set", "list", "sheet"])
    p.add_argument("--media", nargs="+", help="media ids (mark: all videos when left out)")
    p.add_argument("--from", dest="start", help="start of the range, in source seconds or M:SS (set, sheet)")
    p.add_argument("--to", dest="end", help="end of the range (set, sheet)")
    p.add_argument("--label", choices=["before-serve", "in-play", "dead", "uncertain"], help="what the range is (set)")
    p.add_argument("--before", type=float, help="seconds kept before the serve (default 2)")
    p.add_argument("--after", type=float, help="seconds kept after the point (default 1.5)")
    p.add_argument("--step", type=float, help="seconds between sheet pictures (mark: 2, sheet: 1)")

    p = add("angles", cmd_angles, "experimental: cut a synced game and switch camera angles")
    p.add_argument("action", choices=["plan", "apply", "switch"])
    p.add_argument("shot", nargs="?", help="shot id (switch)")
    p.add_argument("camera", nargs="?", help="camera letter or name (switch)")
    p.add_argument("--wide", help="the safe wide camera, chosen with the user (apply)")
    p.add_argument("--side", action="append", default=[], metavar="CAM=SIDE",
                   help="side of the court of each camera: left, right or neutral (apply)")
    p.add_argument("--sound", help="camera whose sound runs through the cut (default: the wide one)")
    p.add_argument("--moments", metavar="FILE", help='JSON list of clear moments to switch at, [{"at": "12.4", "camera": "B"}]')

    p = add("export", cmd_export, "export to otio, resolve, premiere, capcut, remotion or mp4")
    p.add_argument("--to", required=True, choices=["otio", "resolve", "premiere", "xml", "capcut", "remotion", "mp4"])
    p.add_argument("--profile", choices=PROFILES, help="MP4 delivery quality (default: balanced)")
    p.add_argument("--codec", choices=("hevc", "h264"), help="MP4 codec (default: HEVC; master follows source)")
    p.add_argument("--estimate", action="store_true", help="estimate MP4 sizes without rendering")
    p.add_argument("--into", metavar="DIR", help="export Resolve into a new or empty folder in Media Storage, or refresh a Remotion project")
    add("check", cmd_check, "validate the job and the last export")
    p = add("progress", progress.show, "show the latest preview or MP4 render")
    p.add_argument("--run", help="select a specific render ID")
    p.add_argument("--follow", action="store_true", help="watch locally until the render ends")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "progress":
            return progress.show(args)
        with progress.tracking(args):
            result = args.handler(args)
            _label_game(args, result)
    except SchemaError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except RoughCutError as exc:
        print(f"autocut: {exc}", file=sys.stderr)
        return 1
    as_json = bool(getattr(args, "json", False))
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        _print_human(result)
    return 0 if result.get("ok", True) is not False else 1


def _print_human(result: dict) -> None:
    command = result.get("command", "")
    if command in ("cover", "scenes"):
        print(result["output"])
        for note in result.get("notes", []):
            print(note)
        return
    if command in ("export", "check") and result.get("mode"):
        print(result["mode"])
    if command == "rally" and "ranges" in result:
        print(result["mode"])
        for r in result["ranges"]:
            print(f"{r['media']}  {r['from']} to {r['to']}  {r['label']:<12} {r['by']:<7} {r['evidence']}")
        for entry in result["files"]:
            print(f"{entry['media']}: {entry['removed_s']} of {entry['seconds']} s would be removed in {entry['cuts']} cut(s)")
        return
    if command == "export":
        if "estimates" in result:
            for option in result["estimates"]:
                print(f"{option['profile']}: {option['codec']} at {option['target_mbps']} Mb/s, about {option['estimated_mb']} MB")
            print(result["notes"][0])
            return
        if "delivery" in result:
            d = result["delivery"]
            print(f"{d['profile']}: {d['encoder']}, {d['target_mbps']} Mb/s target, {d['actual_bytes']/1e6:.1f} MB")
            print("seconds: " + ", ".join(f"{key} {value}" for key, value in d["timings_s"].items()))
            if d.get("peak_warning"):
                print(f"WARNING: {d['peak_warning']}")
        print(f"exported {result['target']} (revision {result['revision']}) -> {result['output']}")
        print(f"loss report: {result['loss_report']} ({result['lost']} item(s) dropped)")
        if result.get("media_folder"):
            print(f"Check that Resolve can see {result['media_folder']} ({result['media_files']} files) in Media Storage.")
            print("If the files are hidden, export again with --into DIR under an existing Media Storage location.")
        for warning in result.get("rights_warnings", []):
            print(f"rights: {warning}")
        if result.get("credits"):
            print(f"credits: {result['credits']}")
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
