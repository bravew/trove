"""The CapCut package: numbered clips, overlays, music, captions and a guide video.

CapCut has no documented way to import a project, and recent builds are
reported to reject drafts written by other tools.  So the package is the
result.  A draft may only be written for a build on ``DRAFT_BUILDS``, and a
build joins that list only after a person has opened, edited, saved and
reopened such a draft in it.  Nothing here writes into CapCut's own folder.
"""
from __future__ import annotations

import os
import plistlib
import re
import shutil
import sys
from fractions import Fraction
from pathlib import Path
from typing import Iterator, Optional

import numpy as np

from . import decode, mixplan, soundtrack, speech, subtitles
from .common import Job, RoughCutError, format_timecode, frames_to_seconds, parse_fraction, parse_rate, utc_now, write_json
from .ledger import clean, md
from .labelfilm import label_notes
from .photoclip import gallery_notes
from .picture import Canvas, Segment, frame_count, held_frames, render_all, shallow_shots
from .preview import MUSIC_FADE_S, PREVIEW_LONG_SIDE, engine, film_canvas, make_canvas, music_db, output_size, render
from .sheets import clock_label
from .timeline import load_media, main_track, timeline_length_frames, visible_tracks

DRAFT_BUILDS: tuple[str, ...] = ()  # versions that open, edit, save and reopen a draft: none proven yet

# ── CapCut itself ────────────────────────────────────────────────────────────

def installed_version() -> Optional[str]:
    """The CapCut version on this computer, read from its own files."""
    if sys.platform == "darwin":
        for folder in (Path("/Applications"), Path.home() / "Applications"):
            try:
                with open(folder / "CapCut.app/Contents/Info.plist", "rb") as handle:
                    return str(plistlib.load(handle).get("CFBundleShortVersionString") or "") or None
            except (OSError, ValueError, plistlib.InvalidFileException):
                continue
    elif sys.platform == "win32":
        apps = Path(os.environ.get("LOCALAPPDATA", "")) / "CapCut" / "Apps"
        if apps.is_dir():
            numbers = [p.name for p in apps.iterdir() if re.fullmatch(r"\d+(\.\d+)+", p.name)]
            return max(numbers, key=lambda n: [int(part) for part in n.split(".")], default=None)
    return None


def draft_allowed(version: Optional[str]) -> bool:
    return version is not None and version in DRAFT_BUILDS


# ── captions ─────────────────────────────────────────────────────────────────

def programme_captions(job: Job, timeline: dict) -> list[tuple[Fraction, Fraction, str]]:
    """The subtitles, or without them the transcript lines of the main shots, in programme time."""
    written = subtitles.timed(job, timeline, load_media(job.media_file))
    if written:
        return written
    rate = parse_rate(timeline["rate"])
    found = []
    for item in soundtrack.dialogue_items(timeline):
        if item["type"] != "clip":
            continue
        start = parse_fraction(item["in"])
        offset = frames_to_seconds(item["at"], rate) - start
        end = start + frames_to_seconds(item["frames"], rate)
        for a, b, text in speech.transcript_lines(job, item["media"]) or []:
            low, high = max(Fraction(a), start), min(Fraction(b), end)
            if clean(text) and high - low >= Fraction(1, 5):
                found.append((low + offset, high + offset, clean(text)))
    return found


def programme_titles(timeline: dict) -> list[tuple[Fraction, Fraction, str]]:
    """Titles drawn over the picture.  A title on the main track is a clip of its own."""
    rate = parse_rate(timeline["rate"])
    base = main_track(timeline)
    return sorted(
        (frames_to_seconds(item["at"], rate), frames_to_seconds(item["at"] + item["frames"], rate), clean(item["text"]))
        for track in visible_tracks(timeline, "video") if track is not base
        for item in track.get("items", []) if item["type"] == "title"
    )


# ── clips ────────────────────────────────────────────────────────────────────

def _main_pieces(timeline: dict) -> Iterator[tuple[Optional[dict], int, int]]:
    """``(item or None for a gap, first frame, frames)`` that cover the main track without a hole."""
    position = 0
    for item in main_track(timeline)["items"]:
        if item["at"] > position:
            yield None, position, item["at"] - position
        yield item, item["at"], item["frames"]
        position = item["at"] + item["frames"]
    total = timeline_length_frames(timeline)
    if total > position:
        yield None, position, total - position


def _camera_sound(canvas: Canvas, timeline: dict, total: int) -> Optional[np.ndarray]:
    """The main shots' own sound with hard cuts, so each clip holds only its own.  The planned volume comes after."""
    items = [{key: value for key, value in item.items() if key != "transition"} for item in main_track(timeline)["items"]]
    return soundtrack._lay(canvas, items, soundtrack.sample(total, canvas.rate), 0)


def _describe(item: Optional[dict], canvas: Canvas) -> str:
    if item is None:
        return "black gap"
    if item["type"] == "title":
        return f"title card: {clean(item['text'])}"
    return f"{item['type']} from {clean(Path(canvas.media[item['media']]['path']).name)}"


def _guide(timeline: dict, clips: list[dict], overlays: list[dict], beds: list[str], texts: list[str], size: tuple[int, int]) -> str:
    rate = parse_rate(timeline["rate"])
    lines = [
        f"# {md(timeline.get('title') or 'Rough cut')}: CapCut package", "",
        f"Revision {timeline.get('revision', 0)}. {size[0]} × {size[1]}, {float(rate):.3f} frames per second, "
        f"{clock_label(float(frames_to_seconds(timeline_length_frames(timeline), rate)))} long.", "",
        "1. Create a new project in CapCut and set the size and frame rate above.",
        "2. Import the `clips` folder and put the clips on the main track in number order, with no gaps between them.",
        "3. Put each file from `overlays` on a track above, at the start time in the second table (hours:minutes:seconds:frames).",
    ]
    step = 4
    for bed in beds:
        lines.append(f"{step}. Put `{bed}` at the very start on an audio track. It already has its gaps and its length.")
        step += 1
    for text in texts:
        lines.append(f"{step}. Import `{text}` as captions.")
        step += 1
    lines += [f"{step}. Compare with `guide.mp4`, which shows the finished cut.", "",
              "## Main track", "", "| No. | File | Starts at | Length | What | Join |", "| --- | --- | --- | --- | --- | --- |"]
    for row in clips:
        lines.append(f"| {row['number']} | `{row['file']}` | {row['starts']} | {row['length']} | {md(row['what'])} | {row['join']} |")
    if overlays:
        lines += ["", "## Overlays", "", "| No. | File | Starts at | Length | What |", "| --- | --- | --- | --- | --- |"]
        for row in overlays:
            lines.append(f"| {row['number']} | `{row['file']}` | {row['starts']} | {row['length']} | {md(row['what'])} |")
    return "\n".join(lines) + "\n"


def _fresh(folder: Path) -> None:
    """An empty folder for generated clips.  Only files this module names are removed."""
    folder.mkdir(parents=True, exist_ok=True)
    for path in folder.glob("[0-9][0-9][0-9]_*.mp4"):
        path.unlink()


def export_capcut(job: Job, timeline: dict, media: dict, out_dir: Path) -> dict:
    """Write the package and check it: every listed file exists and the clips add up to the programme."""
    rate = parse_rate(timeline["rate"])
    total = timeline_length_frames(timeline)
    if not total:
        raise RoughCutError("the timeline is empty; run 'storyboard build' first")
    size = output_size(timeline, None)
    canvas, film = film_canvas(job, timeline, media, size)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in ("clips", "overlays"):
        _fresh(out_dir / name)

    pieces = list(_main_pieces(timeline))
    base = main_track(timeline)
    over = sorted(
        ((item, item["at"], item["frames"]) for track in visible_tracks(timeline, "video") if track is not base
         for item in track.get("items", []) if item["type"] != "title"),
        key=lambda piece: piece[1],
    )
    segments = [Segment(at, frames, item["id"] if item else None) for item, at, frames in [*pieces, *over]]
    pictures, _ = render_all(canvas, segments, job.directory / "cache" / "export")

    def row(number: int, folder: str, item: Optional[dict], at: int, frames: int) -> dict:
        return {
            "number": number, "file": f"{folder}/{number:03d}_{item['id'] if item else 'gap'}.mp4",
            "item": item["id"] if item else None, "at": at, "frames": frames,
            "starts": format_timecode(at, rate, False),
            "length": f"{float(frames_to_seconds(frames, rate)):.2f} s", "what": _describe(item, canvas),
        }

    sound = _camera_sound(canvas, timeline, total)
    planned = mixplan.gains(canvas, timeline, 0, soundtrack.sample(total, rate), soundtrack.RATE) if sound is not None else None
    if planned:
        sound *= planned[0][:, None]
    clips, overlays = [], []
    work = out_dir / ".work.wav"
    try:
        for number, ((item, at, frames), picture) in enumerate(zip(pieces, pictures), 1):
            entry = row(number, "clips", item, at, frames)
            fade = ((item or {}).get("transition") or {})
            entry["join"] = f"add a {fade.get('style') or 'dissolve'} of {fade['frames']} frames" if fade.get("kind") == "dissolve" and fade.get("frames") else "cut"
            target = out_dir / entry["file"]
            if sound is None:
                shutil.copyfile(picture, target)
            else:
                decode.write_wav(work, sound[soundtrack.sample(at, rate):soundtrack.sample(at + frames, rate)])
                engine("audio.py", [str(picture), "--replace", str(work), "-o", str(target)], f"adding the sound of {entry['file']}")
            clips.append(entry)
        for number, ((item, at, frames), picture) in enumerate(zip(over, pictures[len(pieces):]), 1):
            entry = row(number, "overlays", item, at, frames)
            shutil.copyfile(picture, out_dir / entry["file"])
            overlays.append(entry)
    finally:
        work.unlink(missing_ok=True)

    # The camera sound is in the clips, so these beds hold only the other tracks.
    others = {**timeline, "tracks": [
        {**track, "items": []} if track is base else track for track in timeline["tracks"]]}
    sounds, music = soundtrack.build(canvas, others, 0, total, timeline if planned else None)
    if music is not None:
        music *= 10 ** (music_db(float(np.abs(sound).max()) if sound is not None else 0.0) / 20)
        fade = min(len(music), round(MUSIC_FADE_S * soundtrack.RATE))
        music[len(music) - fade:] *= np.linspace(1, 0, fade, dtype=np.float32)[:, None]
    beds = []
    for name, bed in (("music.wav", music), ("sounds.wav", sounds if sounds.any() else None)):
        (out_dir / name).unlink(missing_ok=True)
        if bed is not None:
            decode.write_wav(out_dir / name, soundtrack.headroom(bed)[0])
            beds.append(name)

    texts = []
    for name, cues in (("captions.srt", programme_captions(job, timeline)), ("titles.srt", programme_titles(timeline))):
        (out_dir / name).unlink(missing_ok=True)
        if cues:
            subtitles.write_srt(out_dir / name, cues)
            texts.append(name)

    drawn = subtitles.with_subtitles(job, timeline, media)
    guide_canvas = make_canvas(job, drawn, media, output_size(timeline, PREVIEW_LONG_SIDE), decode.proxy_encoder(), originals=False)
    render(guide_canvas, drawn, 0, total, out_dir / "guide.mp4", job.directory / "cache" / "preview", loudness=False)

    (out_dir / "list.md").write_text(_guide(timeline, clips, overlays, beds, texts, size), "utf-8")
    files = ["list.md", "guide.mp4", *beds, *texts, *(r["file"] for r in [*clips, *overlays])]
    board = job.directory / "storyboard.md"
    if board.is_file():
        shutil.copyfile(board, out_dir / "storyboard.md")
        files.append("storyboard.md")

    problems = [f"{name} is missing" for name in files if not (out_dir / name).is_file()]
    problems += [f"{r['file']} has {count} frames instead of {r['frames']}"
                 for r in [*clips, *overlays] if (count := frame_count(out_dir / r["file"])) != r["frames"]]
    if sum(r["frames"] for r in clips) != total:
        problems.append("the clips do not add up to the length of the timeline")
    if problems:
        raise RoughCutError("the CapCut package is not complete: " + "; ".join(problems))

    version = installed_version()
    build = f"CapCut {version}" if version else "this computer's CapCut, if it has one,"
    lost = [{"kind": "draft", "detail": f"no CapCut project was written: {build} is not on the list of builds known to open one safely"}]
    fades = [r["item"] for r in clips if r["join"] != "cut"]
    if fades:
        lost.append({"kind": "dissolve", "detail": f"add the transitions by hand before {', '.join(fades)}; the clips have no spare frames, so CapCut may shorten the cut"})
    if (timeline.get("features") or {}).get("loop"):
        lost.append({"kind": "loop", "detail": "the last picture turns into the first only in guide.mp4 and the MP4 export"})
    if "music.wav" in beds and planned:
        lost.append({"kind": "music_fades", "detail": "music.wav and the clips already have their fades and volumes; to change where the music "
                     "stops, set the shot's sound and export again"})
    if programme_titles(timeline):
        lost.append({"kind": "title_style", "detail": "titles over the picture come as captions without their style and motion; guide.mp4 shows how they look"})
    unused = [t["id"] for t in timeline["tracks"] if t.get("enabled", True) is False and t.get("items")]
    if unused:
        lost.append({"kind": "disabled_track", "detail": f"unused angles are left out: {', '.join(unused)}"})
    lost += [{"kind": "note", "detail": note} for note in
             [*film.notes, *canvas.notes, *shallow_shots(canvas, segments), *held_frames(canvas, segments),
              *gallery_notes(canvas.items.values(), canvas.rate), *label_notes(canvas.items.values())]]
    report = {
        "target": "capcut", "revision": timeline.get("revision", 0), "lost": lost,
        "notes": [f"clips are {film.summary()}, like the footage", f"every clip has a constant {float(rate):.3f} frames per second, whatever its source had"],
    }
    write_json(out_dir / "loss-report.json", report)
    write_json(out_dir / "export.json", {
        "target": "capcut", "format": "package", "revision": report["revision"], "size": list(size), "rate": timeline["rate"],
        "frames": total, "clips": clips, "overlays": overlays, "files": [*files, "loss-report.json"],
        "loss_report": report, "generated": utc_now(),
    })
    for path in set(pictures):  # full-size copies; the package holds them now
        path.unlink(missing_ok=True)
    return {
        "command": "export", "target": "capcut", "revision": report["revision"], "frames": total, "size": list(size),
        "output": str(out_dir.relative_to(job.directory)), "clips": len(clips), "overlays": len(overlays),
        "loss_report": str((out_dir / "loss-report.json").relative_to(job.directory)),
        "lost": len(lost), "notes": [entry["detail"] for entry in lost],
    }
