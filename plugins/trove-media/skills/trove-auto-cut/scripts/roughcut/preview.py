"""Render the cut, then look at every join.

The visible picture becomes segments with exact frame counts.  trove-ffmpeg
joins them without encoding again, mixes the sound and sets the loudness.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
import time
from fractions import Fraction
from pathlib import Path
from typing import Optional

import numpy as np

from .progress import update
from . import decode, labels, mixplan, soundtrack, speech
from .common import Job, RoughCutError, frames_to_seconds, job_from_args, parse_fraction, parse_rate, read_json, sibling_script, utc_now, write_json
from .delivery_policy import PROFILES, estimate_mb
from .formats import Delivery, Space, film_format, format_summary, rate_report
from .grouping import plain_runs
from .labelfilm import label_notes, prune_labels
from .photoclip import gallery_notes, prune_galleries
from .picture import Canvas, Segment, flatten, frame_count, held_frames, reach, render_all, shallow_shots, snapshot_backgrounds, title_font, without_texts
from .scan import load_flags
from .sheets import Strip, clock_label, to_image, write_sheets
from .subtitles import with_subtitles
from .timeline import items_by_id, load_media, load_timeline, main_track, media_index, timeline_length_frames, validate_places

PREVIEW_LONG_SIDE = 1280
FULL_LONG_SIDE = 1920
FLASH_FRAMES = 6
MUSIC_FADE_S = 1.5
LOUDNESS_LUFS = -14
PEAK_DBTP = -1.5  # initial WAV ceiling; AAC can change the peak
DELIVERY_PEAK_DBTP = -1.0
PEAK_ATTEMPTS = 3
MUSIC_DB, ALONE_DB = -9, -3  # the music between stretches of camera sound, and in a film without any


def engine(script: str, args: list[str], what: str) -> dict:
    """Run one trove-ffmpeg script and return its JSON result."""
    path = sibling_script("trove-ffmpeg", f"scripts/{script}")
    completed = subprocess.run([sys.executable, str(path), *args, "--overwrite", "--json-brief"], capture_output=True, text=True)
    if completed.returncode != 0:
        tail = [line for line in (completed.stderr or completed.stdout).strip().splitlines() if line.strip()][-4:]
        raise RoughCutError(f"{what} failed in trove-ffmpeg/{script}: {' | '.join(tail) or 'no reason given'}")
    try:
        return json.loads(completed.stdout[completed.stdout.index("{"):])
    except ValueError:
        return {}


def output_size(timeline: dict, long_side: Optional[int]) -> tuple[int, int]:
    width, height = timeline["size"]
    if long_side is None:
        return width // 2 * 2, height // 2 * 2
    return decode.fit((width, height), long_side)


def scene_range(timeline: dict, scene_id: str) -> tuple[int, int]:
    items = [i for i in main_track(timeline)["items"] if i.get("scene") == scene_id]
    if not items:
        known = ", ".join(s["id"] for s in timeline.get("scenes", []))
        raise RoughCutError(f"no shots in scene {scene_id!r}; scenes are {known or 'not set'}")
    return items[0]["at"], items[-1]["at"] + items[-1]["frames"]


# ── checks ───────────────────────────────────────────────────────────────────

def _source_time(item: dict, frame: int, rate: Fraction) -> float:
    return float(parse_fraction(item["in"]) + frames_to_seconds(frame - item["at"], rate))


def speech_findings(canvas: Canvas, timeline: dict, first: int, last: int) -> tuple[list[dict], dict[str, str]]:
    """Cuts of the main sound that fall inside speech, with the nearest pauses."""
    rate = canvas.rate
    items = soundtrack.dialogue_items(timeline)
    findings: list[dict] = []
    checked: dict[str, str] = {}
    for index, item in enumerate(items):
        if item["type"] != "clip" or item["at"] + item["frames"] <= first or item["at"] >= last:
            continue
        entry = canvas.media[item["media"]]
        if not soundtrack.has_sound(canvas, entry):
            continue
        before = items[index - 1] if index else None
        after = items[index + 1] if index + 1 < len(items) else None
        path = canvas.job.media_path(entry["path"], canvas.job_doc)
        duration = float(parse_fraction(entry["duration"]))
        edges = [("In", _source_time(item, item["at"], rate), soundtrack.continues(before, item, rate)),
                 ("Out", _source_time(item, item["at"] + item["frames"], rate), bool(after) and soundtrack.continues(item, after, rate))]
        for name, at, joined in edges:
            if joined or at < 0.1 or at > duration - 0.1:
                continue
            ranges, checked[entry["id"]] = speech.ranges_near(canvas.job, entry, path, at - 6, min(duration, at + 6))
            hit = speech.cut_in_speech(ranges, at)
            if hit is None:
                continue
            pauses = [round(t, 2) for t in (hit[0] - 0.1, hit[1] + 0.1) if 0 <= t <= duration]
            findings.append({
                "kind": "speech", "item": item["id"], "edge": name, "at": round(at, 2), "pauses": pauses,
                "from": checked[entry["id"]],
                "text": f"{item['id']}: {name} {at:.2f} falls inside speech; pauses at " + " and ".join(f"{p:.2f}" for p in pauses),
            })
    return findings, checked


def join_frames(segments: list[Segment]) -> list[tuple[int, Segment, Segment]]:
    """Hard cuts and gaps.  Inside a dissolve there is no single frame to look at."""
    result = []
    for before, after in zip(segments, segments[1:]):
        if before.b is None and after.b is None and before.a != after.a:
            result.append((after.start, before, after))
    return result


def _name(canvas: Canvas, item_id: Optional[str]) -> str:
    if item_id is None:
        return "gap"
    return item_id


def check_joins(canvas: Canvas, video: Path, segments: list[Segment], first: int, sound: np.ndarray, prefix: str) -> tuple[list[dict], list[str]]:
    """Read the finished file around every join, draw the sheet and name what looks wrong."""
    rate = canvas.rate
    joins = join_frames(segments)
    dissolves = [s for s in segments if s.b is not None]
    wanted: dict[int, None] = {}
    for at, _, _ in joins:
        for frame in (at - 2, at - 1, at, at + 1):
            wanted[frame - first] = None
    for segment in dissolves:
        for frame in (segment.start - 1, segment.start + segment.frames // 2, segment.end):
            wanted[frame - first] = None
    size = decode.fit(canvas.size, 320)
    pictures: dict[int, np.ndarray] = {}
    if wanted:
        for index, (_, frame) in enumerate(decode.read_frames(video, size)):
            if index in wanted:
                pictures[index] = frame.copy()
    findings: list[dict] = []
    strips: list[tuple[int, Strip]] = []

    def cells(strip: Strip, frames: list[int], flag: Optional[str]) -> None:
        for frame in frames:
            picture = pictures.get(frame - first)
            if picture is not None:
                strip.cells.append((clock_label(float(frames_to_seconds(frame, rate))), to_image(picture), flag))

    for at, before, after in joins:
        when = float(frames_to_seconds(at, rate))
        problems = []
        a, b = pictures.get(at - 1 - first), pictures.get(at - first)
        shown_a, shown_b = canvas.items.get(before.a or ""), canvas.items.get(after.a or "")
        if a is not None and b is not None and shown_a and shown_b:
            for picture, item in ((a, shown_a), (b, shown_b)):
                if item["type"] != "title" and float(picture.max()) < 24:
                    problems.append(("black", f"{item['id']} is black at the join"))
            difference = float(np.abs(a.astype(np.float32) - b.astype(np.float32)).mean())
            if shown_a.get("media") == shown_b.get("media") and difference < 14 and not soundtrack.continues(shown_a, shown_b, rate):
                problems.append(("jump", f"{shown_a['id']} and {shown_b['id']} show nearly the same view, so the cut looks like a jump"))
        step = round(rate * Fraction(1, 2))
        left = sound[soundtrack.sample(max(0, at - step - first), rate):soundtrack.sample(at - first, rate)]
        right = sound[soundtrack.sample(at - first, rate):soundtrack.sample(at + step - first, rate)]
        jump = soundtrack.level_db(right) - soundtrack.level_db(left)
        if min(soundtrack.level_db(left), soundtrack.level_db(right)) > -60 and abs(jump) > 15:
            problems.append(("level", f"the sound gets {abs(jump):.0f} dB {'louder' if jump > 0 else 'quieter'} at the join"))
        title = f"{_name(canvas, before.a)} to {_name(canvas, after.a)}"
        for kind, text in problems:
            findings.append({"kind": kind, "at": round(when, 2), "text": f"{clock_label(when)} {title}: {text}"})
        strip = Strip(clock_label(when), title)
        cells(strip, [at - 2, at - 1, at, at + 1], problems[0][0] if problems else None)
        strips.append((at, strip))
    for segment in dissolves:
        strip = Strip(clock_label(float(frames_to_seconds(segment.start, rate))), f"{segment.a} to {segment.b}, {segment.style or 'dissolve'}")
        cells(strip, [segment.start - 1, segment.start + segment.frames // 2, segment.end], None)
        strips.append((segment.start, strip))
    for segment in segments[1:-1]:
        if segment.b is None and segment.frames < FLASH_FRAMES:
            when = float(frames_to_seconds(segment.start, rate))
            findings.append({"kind": "flash", "at": round(when, 2),
                             "text": f"{clock_label(when)} {_name(canvas, segment.a)} is on screen for only {segment.frames} frame(s)"})
    strips.sort(key=lambda pair: pair[0])
    where = write_sheets([s for _, s in strips if s.cells], canvas.job.sheets_dir, prefix)
    return findings, sorted({name for places in where.values() for name, _, _ in places})


def flagged_ranges(canvas: Canvas, segments: list[Segment]) -> list[dict]:
    """Ranges the scan marked as bad that are on screen in the cut."""
    findings = []
    for segment in segments:
        item = canvas.items.get(segment.a or "")
        if not item or segment.b or item["type"] not in ("clip", "broll"):
            continue
        start, end = (_source_time(item, frame, canvas.rate) for frame in (segment.start, segment.end))
        for flag in load_flags(canvas.job, item["media"]):
            low, high = float(parse_fraction(flag["in"])), float(parse_fraction(flag["out"]))
            if min(end, high) - max(start, low) > 0.2:
                name = flag["flag"].replace("_", " ")
                findings.append({"kind": "flagged", "item": item["id"], "at": round(float(frames_to_seconds(segment.start, canvas.rate)), 2),
                                 "text": f"{item['id']} shows {item['media']} from {max(start, low):.1f} to {min(end, high):.1f} s, which the scan marked as {name}"})
    return findings


# ── rendering ────────────────────────────────────────────────────────────────

def make_canvas(job: Job, timeline: dict, media_doc: dict, size: tuple[int, int], encoder: tuple[str, ...], *, originals: bool,
                space: Space = Space(), film: bool = False) -> Canvas:
    timeline = labels.dress(timeline)
    canvas = Canvas(job, job.load(), media_index(media_doc), items_by_id(timeline), parse_rate(timeline["rate"]), size, encoder, originals,
                    beneath=snapshot_backgrounds(timeline), grounds=labels.card_grounds(timeline), seen=reach(timeline), space=space, film=film,
                    uneven=(timeline.get("features") or {}).get("uneven_rates", "motion"),
                    title_font=title_font(job, timeline.get("features") or {}),
                    features=timeline.get("features") or {}, design=tuple(timeline["size"]))
    from .color import attach_grade

    attach_grade(canvas, timeline)
    return canvas


def film_canvas(job: Job, timeline: dict, media_doc: dict, size: tuple[int, int], *,
                profile: str = "balanced", codec: Optional[str] = None) -> tuple[Canvas, Delivery]:
    """A delivery canvas preserving bit depth and HDR when supported."""
    try:
        film = film_format(job, job.load(), timeline, media_doc, size, profile=profile, codec=codec)
    except ValueError as exc:
        raise RoughCutError(str(exc)) from exc
    return make_canvas(job, timeline, media_doc, size, film.encoder, originals=True, space=film.space, film=True), film


def music_db(peak: float) -> float:
    """The music's volume, given the loudest camera sound: without any there is nothing to balance it with."""
    return MUSIC_DB if peak > 0.003 else ALONE_DB


def mix_sound(picture: Path, main: np.ndarray, music: Optional[np.ndarray], work: Path, made: list[Path]) -> tuple[Path, float]:
    """``picture`` with the main sound and the music, both already at their planned volume.

    Returns ``(file, peak of the main sound)`` and adds its files to ``made``.
    """
    peak = float(np.abs(main).max()) if len(main) else 0.0
    if peak > 1:
        main = soundtrack.limit(main)
    voice, mixed = work / "main.wav", work / "mixed.mp4"
    made += [voice, mixed]
    decode.write_wav(voice, main)
    args = [str(picture), "--replace", str(voice)]
    if music is not None:
        bed = work / "music.wav"
        made.append(bed)
        music, lowered = soundtrack.headroom(music)
        decode.write_wav(bed, music)
        args += ["--music", str(bed), "--music-fade-out", str(MUSIC_FADE_S)]
        args += ["--music-volume", f"{music_db(peak) + lowered:.2f}"]
    engine("audio.py", [*args, "-o", str(mixed)], "mixing the sound")
    return mixed, peak


def _aac_encoder() -> str:
    """Probe the delivery settings, not just the list of compiled encoders."""
    for encoder in ("aac_at", "libfdk_aac"):
        probe = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                                "-frames:a", "3", "-c:a", encoder, "-b:a", "320k", "-f", "null", "-"], capture_output=True)
        if probe.returncode == 0:
            return encoder
    return "aac"


def set_loudness(mixed: Path, work: Path, made: list[Path]) -> tuple[Path, Optional[dict]]:
    """``mixed`` raised to the web's loudness by one gain, with only its peaks held back.

    loudnorm changes the gain from moment to moment when loud sounds leave no
    room, and that brought the music back up after it had been turned down.
    """
    def measure(path: Path) -> dict:
        return engine("loudness.py", [str(path), "--measure-only"], "measuring the loudness").get("measured") or {}

    try:
        before = float(measure(mixed)["input_i"])
    except (KeyError, ValueError):
        return mixed, None
    if not math.isfinite(before):
        return mixed, None
    sound, finished = work / "loud.wav", work / "loud.mp4"
    made += [sound, finished]
    gain = f"{LOUDNESS_LUFS - before:.2f}"
    encoder = _aac_encoder()
    ceiling = PEAK_DBTP
    for attempt in range(1, PEAK_ATTEMPTS + 1):
        # Start from the same mix and gain on every pass, never the previous AAC encode.
        engine("audio.py", [str(mixed), "--gain", gain, "--limit", "--limit-mode", "true-peak",
                            "--limit-ceiling", str(ceiling), "-o", str(sound)], "setting the loudness")
        decode.run_ffmpeg(["-i", str(mixed), "-i", str(sound), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", encoder,
                           "-b:a", "320k", "-ar", "48000", "-movflags", "+faststart", str(finished)], "setting the loudness")
        heard = dict(measure(finished))
        heard.update(audio_encoder=encoder, peak_attempts=attempt)
        try:
            peak = float(heard.get("input_tp"))
        except (TypeError, ValueError):
            peak = math.nan
        if not math.isfinite(peak):
            heard["peak_warning"] = "MP4 true peak could not be verified against the -1 dBTP limit"
            break
        heard["true_peak_dbtp"] = peak
        if peak <= DELIVERY_PEAK_DBTP:
            break
        # Allow a little extra headroom for the next encode. audio.py accepts down to -24 dBTP.
        ceiling = max(-24.0, round(ceiling - (peak - DELIVERY_PEAK_DBTP) - 0.5, 2))
    else:
        heard["peak_warning"] = (f"MP4 true peak {peak:.2f} dBTP exceeds the {DELIVERY_PEAK_DBTP:g} dBTP limit "
                                 f"after {PEAK_ATTEMPTS} attempts with {encoder}; audio may clip")
    if float(heard.get("input_i", LOUDNESS_LUFS)) < LOUDNESS_LUFS:
        heard["note"] = "the loudest sounds were held back, and the balance of music and voices stays as in the preview"
    return finished, heard


def render(canvas: Canvas, timeline: dict, first: int, last: int, out: Path, cache: Path, *, loudness: bool) -> dict:
    """Write ``out`` for programme frames ``[first, last)`` and return what was measured."""
    segments = flatten(timeline, first, last)
    if not segments:
        raise RoughCutError("the timeline is empty; run 'storyboard build' first")
    started = time.monotonic()
    update("preparing picture", frames_total=last - first, revision=timeline.get("revision", 0))
    files, reused = render_all(canvas, segments, cache)
    drawn = time.monotonic()
    out.parent.mkdir(parents=True, exist_ok=True)
    work = out.parent / f".{out.stem}-work"
    work.mkdir(exist_ok=True)
    made: list[Path] = []
    try:
        picture = files[0]
        if len(files) > 1:
            update("joining")
            listing, picture = work / "segments.txt", work / "picture.mp4"
            listing.write_text("".join(f"{path}\n" for path in files), "utf-8")
            made += [listing, picture]
            engine("join.py", ["--list", str(listing), "--copy", "--transition", "none", "-o", str(picture)], "joining the segments")
        joined = time.monotonic()
        update("building audio")
        main, music = soundtrack.build(canvas, timeline, first, last)
        update("mixing audio")
        mixed, peak = mix_sound(picture, main, music, work, made)
        finished, loud = mixed, None
        if loudness and (peak > 0.003 or music is not None):
            update("normalizing loudness")
            finished, loud = set_loudness(mixed, work, made)
        update("checking frames")
        count = frame_count(finished)
        if count != last - first:
            raise RoughCutError(f"the render has {count} frames and the timeline has {last - first}; nothing was replaced")
        finished.replace(out)
    finally:
        for path in made:
            path.unlink(missing_ok=True)
        if not any(work.iterdir()):
            work.rmdir()
    # Level jumps are judged on what is heard, not on the camera alone.
    heard = main if music is None else main + music * 10 ** (music_db(peak) / 20)
    return {"segments": segments, "files": files, "reused": reused, "sound": heard, "frames": count,
            "timings_s": {"picture": round(drawn - started, 3), "join": round(joined - drawn, 3),
                          "audio_and_finish": round(time.monotonic() - joined, 3)}, "loudness": loud}


def loudness_note(heard: Optional[dict]) -> str:
    """What the MP4's sound measures, and why when it missed the target."""
    if not heard or heard.get("input_i") is None:
        return "the sound is too quiet to normalise; loudness was left as recorded"
    measured = float(heard["input_i"])
    if abs(measured - LOUDNESS_LUFS) <= 0.5:
        return f"loudness measured at {measured:.1f} LUFS (target {LOUDNESS_LUFS} LUFS)"
    reason = f": {heard['note']}" if heard.get("note") else ""
    return f"loudness measured at {measured:.1f} LUFS, {LOUDNESS_LUFS} LUFS asked{reason}"


def _load(job: Job) -> tuple[dict, dict]:
    media = load_media(job.media_file)
    places = validate_places(read_json(job.places_file)) if job.places_file.is_file() else None
    timeline = load_timeline(job.timeline_file, media=media, places=places)
    from .angles import stale_game
    from .maps import stale_map_items

    stale = stale_map_items(timeline, media, places) + stale_game(job, timeline)
    if stale:
        raise RoughCutError("Nothing was rendered:\n" + "\n".join(f"  - {line}" for line in stale))
    return timeline, media


def _prune(job: Job, folder: Path, used: list[Path]) -> None:
    """Keep the segments of this preview and the one before it."""
    ledger = folder / "used.json"
    before = read_json(ledger) if ledger.is_file() else []
    names = sorted({path.name for path in used})
    keep = {*names, *before}
    for path in folder.glob("*.mp4"):
        if path.name not in keep:
            path.unlink()
    write_json(ledger, names)


def run_preview_command(args) -> dict:
    job = job_from_args(args)
    timeline, media = _load(job)
    rate = parse_rate(timeline["rate"])
    first, last = 0, timeline_length_frames(timeline)
    name = "preview"
    if args.scene:
        first, last = scene_range(timeline, args.scene)
        name = f"preview-{args.scene}"
    size = output_size(timeline, FULL_LONG_SIDE if args.full else PREVIEW_LONG_SIDE)
    drawn = with_subtitles(job, timeline, media)
    canvas = make_canvas(job, drawn, media, size, decode.proxy_encoder(), originals=args.full)
    cache = job.directory / "cache" / "preview"
    out = job.directory / f"{name}.mp4"
    result = render(canvas, drawn, first, last, out, cache, loudness=False)
    if not args.scene:
        _prune(job, cache, result["files"])
        prune_galleries(canvas)
        prune_labels(canvas)
    segments = without_texts(result["segments"])
    update("checking joins")
    findings, sheets = check_joins(canvas, out, segments, first, result["sound"], "scenejoins" if args.scene else "joins")
    update("checking speech")
    spoken, checked = speech_findings(canvas, timeline, first, last)
    findings += spoken + flagged_ranges(canvas, segments)
    notes = canvas.notes + held_frames(canvas, segments) + gallery_notes(canvas.items.values(), rate) + label_notes(canvas.items.values())
    plain = [[item["id"] for item in run] for run in plain_runs(timeline) if any(first <= item["at"] < last for item in run)]
    if plain:
        notes.append("photos shown one after another, without a gallery: " + "; ".join(", ".join(run) for run in plain) + ". Put them "
                     "in one row (a.jpg + b.jpg), or keep them alone with \"solo\": true in the draft")
    proposed = [i["id"] for i in canvas.items.values() if i.get("status") == "proposed"]
    if proposed:
        notes.append(f"shown but not approved yet: {', '.join(proposed)}")
    report = {
        "command": "preview", "ok": True, "output": out.name, "revision": timeline.get("revision", 0),
        "film": format_summary(timeline, media),
        "frames": result["frames"], "seconds": round(float(frames_to_seconds(last - first, rate)), 3), "size": list(size),
        "segments": len(segments), "reused": result["reused"], "joins": len(join_frames(segments)), "join_sheets": sheets,
        "plain_photos": plain, "findings": findings, "speech_from": sorted(set(checked.values())), "notes": notes,
        "rates": rate_report(timeline, media),
        "music_off": mixplan.report(canvas, timeline, first, last),
    }
    update("writing preview report")
    write_json(job.directory / f"{name}.json", {"schema": 1, "created": utc_now(), **report})
    return report


def check_room(folder: Path, cache: Path, megabits: float, seconds: float) -> None:
    """Stop before a long render that the disk cannot hold.

    The segments, the joined picture and its copies with sound and with the
    final loudness exist side by side until the film is finished.
    """
    there = sum(path.stat().st_size for path in cache.glob("*.mp4")) if cache.is_dir() else 0
    need = 4 * megabits * 1e6 / 8 * seconds - there
    free = shutil.disk_usage(folder).free
    if free < need:
        raise RoughCutError(f"the export needs up to {need / 1e9:.1f} GB in the job folder while it works, and {free / 1e9:.1f} GB are free. "
                            "Free some space, or make the film smaller with 'storyboard size source'. Nothing was rendered.")


def _delivery_info(film: Delivery, profile: str, seconds: float) -> dict:
    return {"profile": profile, "codec": film.codec, "encoder": film.encoder[1], "target_mbps": film.megabits,
            "estimated_mb": estimate_mb(seconds, film.megabits, 320), "speed_priority": "-prio_speed" in film.encoder}


def estimate_mp4(job: Job, timeline: dict, media: dict, profile=None, codec=None) -> dict:
    """Same source probes and encoder selection as export, without creating a revision or rendering."""
    size = output_size(timeline, None)
    seconds = float(frames_to_seconds(timeline_length_frames(timeline), parse_rate(timeline["rate"])))
    try:
        options = [_delivery_info(film_format(job, job.load(), timeline, media, size, profile=name, codec=codec), name, seconds)
                   for name in ([profile] if profile else PROFILES)]
    except ValueError as exc:
        raise RoughCutError(str(exc)) from exc
    return {"command": "export", "target": "mp4", "size": list(size), "seconds": seconds, "estimates": options,
            "notes": ["Decimal MB including 320 kb/s audio. Actual size varies with content and encoder."]}


def export_mp4(job: Job, timeline: dict, media: dict, out_dir: Path, *, profile="balanced", codec=None) -> dict:
    """Full-size delivery from originals, with the loudness set for the web."""
    size = output_size(timeline, None)
    timeline = with_subtitles(job, timeline, media)
    canvas, film = film_canvas(job, timeline, media, size, profile=profile, codec=codec)
    last = timeline_length_frames(timeline)
    cache = job.directory / "cache" / "export"
    seconds = float(frames_to_seconds(last, canvas.rate))
    delivery = _delivery_info(film, profile, seconds)
    check_room(job.directory, cache, film.megabits + 0.32, seconds)
    out = out_dir / "autocut.mp4"
    result = render(canvas, timeline, 0, last, out, cache, loudness=True)
    update("writing MP4 reports")
    lost = [{"kind": "note", "detail": note} for note in
            [*film.notes, *canvas.notes, *shallow_shots(canvas, result["segments"]), *held_frames(canvas, result["segments"]),
             *gallery_notes(canvas.items.values(), canvas.rate), *label_notes(canvas.items.values())]]
    prune_galleries(canvas)
    prune_labels(canvas)
    delivery.update(actual_bytes=out.stat().st_size, timings_s=result["timings_s"], reused_segments=result["reused"])
    heard = result.get("loudness") or {}
    for key in ("audio_encoder", "peak_attempts", "true_peak_dbtp", "peak_warning"):
        if key in heard:
            delivery[key] = heard[key]
    if heard.get("peak_warning"):
        lost.append({"kind": "true_peak", "detail": heard["peak_warning"]})
    report = {"target": "mp4", "delivery": delivery, "revision": timeline.get("revision", 0), "lost": lost, "format": film.summary(),
              "notes": [f"the picture is {film.summary()}, {profile} target {film.megabits} Mb/s",
                        loudness_note(result.get("loudness"))]}
    write_json(out_dir / "loss-report.json", report)
    write_json(out_dir / "export.json", {"target": "mp4", "format": "mp4", "revision": report["revision"],
                                         "files": [out.name, "loss-report.json"], "loss_report": report, "generated": utc_now()})
    # Full-size segments are large and the finished file replaces them.
    for path in result["files"]:
        path.unlink(missing_ok=True)
    return {
        "command": "export", "target": "mp4", "delivery": delivery, "revision": report["revision"], "frames": result["frames"], "size": list(size),
        "film": format_summary(timeline, media), "format": film.summary(), "output": str(out.relative_to(job.directory)), "loss_report": str((out_dir / "loss-report.json").relative_to(job.directory)),
        "lost": len(lost), "notes": [entry["detail"] for entry in lost],
    }
