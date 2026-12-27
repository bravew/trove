"""Write a Remotion project of the cut that AI tools can keep editing.

The project holds no timeline of its own: it imports the job's
``timeline.json``.  What a browser cannot make from that file is made here, and
made again by a refresh: constant-rate H.264 copies of the ranges used, upright
photos, the mixed sound and the snapshot clips.  ``assets/remotion`` holds the
code; its ``src/timeline.ts`` and ``src/photo.ts`` port the preview's rules.
A curated gallery stays editable: its photos are copied and ``src/album.js``,
which the MP4 capture page also uses, draws them.  Other galleries are clips.
Opening and closing scenes stay editable too: ``src/bookend.js`` draws them
over stills, exact video ranges and the chosen cover copied here.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from typing import Optional

from PIL import Image, ImageOps

from . import decode, soundtrack
from .common import (
    Job,
    RoughCutError,
    ensure_within,
    frac_str,
    frames_to_seconds,
    parse_fraction,
    parse_rate,
    read_json,
    utc_now,
    write_json,
)
from .labels import styled_titles
from .photoclip import (
    _gallery,
    _write_ground,
    _write_pictures,
    can_draw,
    gallery_notes,
    gallery_turn,
)
from .picture import (
    WORKERS,
    Canvas,
    Segment,
    flatten,
    held_frames,
    load_photo,
    reach,
    render_segment,
    snapshot_backgrounds,
)
from .preview import FULL_LONG_SIDE, make_canvas, mix_sound, output_size
from .scene_assets import check_bookends, cover_file
from .timeline import (
    GROUPS,
    items_by_id,
    main_track,
    timeline_length_frames,
    visible_tracks,
)

SKILL = Path(__file__).resolve().parents[2]
TEMPLATE = SKILL / "assets" / "remotion"
MARKER = ".roughcut.json"
MANIFEST = Path("src/generated/media.json")
SOUND = "audio/mix.wav"
HANDLE_S = 1  # spare footage on each side of a copy, so a small trim needs no refresh

LICENCE = (
    "Remotion has its own licence, not an open-source one. It is free for individuals, non-profits, for-profit "
    "organisations of up to 3 people, and for evaluation. Other organisations need a paid Company License. "
    "The terms change in Remotion 5.0; this project pins version 4. This is a notice, not legal advice: read "
    "https://github.com/remotion-dev/remotion/blob/main/LICENSE.md before installing."
)


def export_encoder(size: tuple[int, int], rate) -> tuple[str, ...]:
    """The preview's encoder at a bitrate meant for keeping."""
    encoder = decode.proxy_encoder()
    if "libx264" in encoder:
        return ("-c:v", "libx264", "-preset", "medium", "-crf", "17")
    megabits = max(8, round(size[0] * size[1] * float(rate) * 0.2 / 1e6))
    return (*encoder[:2], "-b:v", f"{megabits}M")


# ── what the browser compares ────────────────────────────────────────────────

def _dissolve(item: dict) -> int:
    transition = item.get("transition") or {}
    return transition.get("frames", 0) if transition.get("kind") == "dissolve" else 0


def programme_frames(timeline: dict) -> int:
    """Where the last picture ends.  The composition and its sound stop there."""
    return timeline_length_frames(timeline)


def sound_signature(timeline: dict) -> list:
    """The same list as ``soundSignature`` in timeline.ts."""
    tracks = [main_track(timeline), *visible_tracks(timeline, "audio")]
    items = [
        [track.get("role"), i["media"], i.get("in"), i["at"], i["frames"], _dissolve(i),
         i.get("gain"), bool(i.get("mute")), i.get("sound")]
        for track in tracks for i in track.get("items", []) if i.get("media")
    ]
    return [programme_frames(timeline), items]


def snapshot_signature(timeline: dict, item: dict, under: Optional[tuple[str, int]]) -> list:
    """The same list as ``snapshotSignature`` in timeline.ts."""
    seen, features = reach(timeline), timeline.get("features") or {}
    part = None
    if under:
        other, frame = items_by_id(timeline)[under[0]], under[1]
        part = [other["type"], other.get("media"), other.get("in"), frame - other["at"], other["frames"],
                other.get("text"), other.get("move"), other.get("focus"), other.get("treatment"),
                list(seen.get(other["id"], (0, 0)))]
    return [item.get("media"), item["frames"], item.get("move"), item.get("focus"),
            list(seen.get(item["id"], (0, 0))), part,
            *([item.get("panels"), item.get("layout")] if item.get("treatment") in GROUPS else []),
            *([features.get("gallery"), features.get("title_font"), gallery_turn(items_by_id(timeline).values(), item)]
              if item.get("treatment") == "gallery" else [])]


# ── media ────────────────────────────────────────────────────────────────────

def _movie(canvas: Canvas, item: dict, before: int, after: int, folder: Path) -> str:
    """Frames ``[at - before, at + frames + after)`` of one item as H.264, made by the preview's renderer."""
    segment = Segment(item["at"] - before, before + item["frames"] + after, item["id"])
    path, _ = render_segment(canvas, segment, folder, prefix=f"{item['id']}-")
    return f"media/{path.name}"


def _video_copy(canvas: Canvas, timeline: dict, item: dict, folder: Path) -> dict:
    rate = canvas.rate
    entry = canvas.media[item["media"]]
    head, tail = reach(timeline).get(item["id"], (0, 0))
    start = parse_fraction(item.get("in") or "0/1")
    spare = round(rate * HANDLE_S)
    # Handles stop at the ends of the file; the dissolves hold a frame there, as the preview does.
    before = head + max(0, min(spare, int(start * rate) - head))
    left = int((parse_fraction(entry["duration"]) - start) * rate) - item["frames"]
    after = tail + max(0, min(spare, left - tail))
    return {
        "media": entry["id"], "file": _movie(canvas, item, before, after, folder),
        "start": frac_str(start - frames_to_seconds(before, rate)), "frames": before + item["frames"] + after,
    }


def _baked(canvas: Canvas, timeline: dict, item: dict, folder: Path) -> dict:
    head, tail = reach(timeline).get(item["id"], (0, 0))
    under = canvas.beneath.get(item["id"])
    scene = items_by_id(timeline)[under[0]].get("bookend") if under else None
    return {
        "file": _movie(canvas, item, head, tail, folder), "head": head, "frames": head + item["frames"] + tail,
        "signature": snapshot_signature(timeline, item, under),
        # A snapshot over an opening or closing scene also freezes that scene.
        **({"bookend": scene} if scene else {}),
    }


def _upright(canvas: Canvas, item: dict, entry: dict, path: Path) -> Image.Image:
    photo = canvas.photo_grade(item, entry, path) if canvas.photo_grade is not None else None
    return photo if photo is not None else load_photo(path, int(entry.get("rotate_fix") or 0))


def _photo_copy(canvas: Canvas, item: dict, folder: Path) -> dict:
    """The photo upright, in sRGB and graded, no larger than a move needs."""
    entry = canvas.media[item["media"]]
    path = canvas.job.media_path(entry["path"], canvas.job_doc)
    stat = path.stat()
    look = canvas.grade.key(item, entry) if canvas.grade is not None else None
    limit = 2 * max(canvas.size)
    key = hashlib.sha256(json.dumps(
        [str(path), stat.st_size, stat.st_mtime_ns, entry.get("rotate_fix"), look, limit], default=str).encode()).hexdigest()[:16]
    photo = _upright(canvas, item, entry, path)
    out = folder / f"{item['id']}-{key}.jpg"
    if not out.is_file():
        small = ImageOps.contain(photo, (limit, limit), Image.Resampling.LANCZOS) if max(photo.size) > limit else photo
        partial = out.with_suffix(".part")
        small.convert("RGB").save(partial, "JPEG", quality=95)
        partial.replace(out)
    # The layout uses the photo's own shape, which a smaller copy rounds.
    return {"media": entry["id"], "file": f"media/{out.name}", "size": list(photo.size)}


def _albums(canvas: Canvas, items: list[dict]) -> dict[str, dict]:
    """The galleries that ``album.js`` can draw.  A user's own page and the older scenes stay clips."""
    found = {item["id"]: _gallery(canvas, item)[2] for item in items if item.get("treatment") == "gallery"}
    return {item_id: made for item_id, made in found.items() if made["scene"].get("album")}


def _draws_albums(project: Path) -> bool:
    """A refresh keeps the code an earlier export wrote, which may know nothing of albums."""
    needed = {"album.js": "albumScene", "checks.ts": "albumOf", "Layer.tsx": "albumOf(", "Shot.tsx": "albumOf("}
    return all((project / "src" / name).is_file() and word in (project / "src" / name).read_text("utf-8")
               for name, word in needed.items())


def _album_copy(canvas: Canvas, timeline: dict, item: dict, made: dict, folder: Path) -> dict:
    """The scene album.js draws, with the photos and background picture sized as for the MP4."""
    with tempfile.TemporaryDirectory(dir=folder) as temporary:
        work = Path(temporary)

        def keep(name: str) -> str:
            kept = f"{item['id']}-{hashlib.sha256((work / name).read_bytes()).hexdigest()[:16]}.jpg"
            (work / name).replace(folder / kept)
            return f"media/{kept}"

        pictures = ((entry["id"], _upright(canvas, item, entry, path)) for entry, path in made["photos"])
        photos = [{"id": row["id"], "src": keep(row["src"]), "w": row["w"], "h": row["h"], "caption": []}
                  for row in _write_pictures(pictures, work, made["size"])]
        background = dict(made["scene"]["background"])
        _write_ground(work, made["ground"], made["image"], made["size"])
        if (work / "bg.jpg").is_file():
            background["src"] = keep("bg.jpg")
    return {"scene": {**made["scene"], "background": background, "photos": photos},
            "signature": snapshot_signature(timeline, item, None)}


# ── opening and closing scenes ───────────────────────────────────────────────

def _bookends(timeline: dict) -> list[dict]:
    return [i for i in main_track(timeline).get("items", []) if i.get("type") == "title" and i.get("bookend")]


def bookend_signature(spec: dict) -> list:
    """The same list as ``bookendSignature`` in timeline.ts: what decides the copied media."""
    return [spec.get("cover_id") if spec.get("cover") else None,
            [[p["media"], p["kind"], p["start"], p["seconds"]] for p in spec["picks"]]]


def _still_copy(picture: Image.Image, prefix: str, folder: Path) -> str:
    with tempfile.TemporaryDirectory(dir=folder) as temporary:
        partial = Path(temporary) / "still.jpg"
        picture.convert("RGB").save(partial, "JPEG", quality=95)
        name = f"{prefix}-{hashlib.sha256(partial.read_bytes()).hexdigest()[:16]}.jpg"
        partial.replace(folder / name)
    return f"media/{name}"


def _pick_movie(canvas: Canvas, timeline: dict, item: dict, number: int, pick: dict, folder: Path) -> dict:
    """Exactly the chosen range as H.264, with no spare footage: what lies outside it may be left out."""
    rate = canvas.rate
    entry = canvas.media[pick["media"]]
    start = Fraction(str(pick["start"]))
    left = int((parse_fraction(entry["duration"]) - start) * rate)
    length = max(1, min(int(Fraction(str(pick["seconds"])) * rate), left))
    # The shot the range came from, so the copy has that shot's colour trim.
    shot = next((
        other for track in visible_tracks(timeline, "video") for other in track.get("items", [])
        if other.get("media") == entry["id"] and other["type"] in ("clip", "broll", "map")
        and 0 <= start - parse_fraction(other.get("in") or "0/1") < frames_to_seconds(other["frames"], rate)
    ), {"id": f"{item['id']}-k{number}", "type": "clip"})
    wanted = {**shot, "media": entry["id"], "in": frac_str(start), "at": 0, "frames": length}
    wanted.pop("transition", None)
    own = replace(canvas, items={**canvas.items, wanted["id"]: wanted})
    return {"video": _movie(own, wanted, 0, 0, folder), "frames": length}


def _bookend_copy(canvas: Canvas, timeline: dict, media: dict, item: dict, folder: Path) -> dict:
    """What ``bookend.js`` names by index: a still of every pick, the video ranges and the cover."""
    spec = item["bookend"]
    picks = []
    for number, pick in enumerate(spec["picks"]):
        from . import covers

        still = covers.pick_image(canvas.job, media, pick, canvas.size)
        copy = {"file": _still_copy(still, f"{item['id']}-p{number}", folder)}
        if pick["kind"] == "video":
            copy.update(_pick_movie(canvas, timeline, item, number, pick, folder))
        picks.append(copy)
    made = {"picks": picks, "signature": bookend_signature(spec)}
    if spec.get("cover"):
        with Image.open(cover_file(canvas.job, spec)) as cover:
            made["cover"] = _still_copy(cover, f"{item['id']}-cover", folder)
    return made


def _draws_bookends(project: Path) -> bool:
    """A refresh keeps the code an earlier export wrote, which may know nothing of these scenes."""
    needed = {"bookend.js": "bookend", "components/Bookend.tsx": "bookend(", "checks.ts": "bookendOf",
              "Layer.tsx": "bookendOf(", "Shot.tsx": "bookendOf("}
    return all((project / "src" / name).is_file() and word in (project / "src" / name).read_text("utf-8")
               for name, word in needed.items())


def _sound(canvas: Canvas, timeline: dict, total: int, out: Path) -> None:
    """The preview's mix as one WAV, exactly as long as the programme."""
    rate = canvas.rate
    main, music = soundtrack.build(canvas, timeline, 0, total)
    samples = soundtrack.sample(total, rate)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temporary:
        work = Path(temporary)
        # The mixer lays sound under a picture, so give it a small black one.
        black = work / "black.mp4"
        decode.run_ffmpeg(["-f", "lavfi", "-i", f"color=black:size=320x180:rate={rate.numerator}/{rate.denominator}",
                           "-frames:v", str(total), *decode.proxy_encoder(), "-pix_fmt", "yuv420p", str(black)],
                          "preparing the sound mix")
        mixed, _ = mix_sound(black, main, music, work, [])
        partial = work / "mix.wav"
        decode.run_ffmpeg(["-i", str(mixed), "-map", "0:a:0", "-vn", "-ar", str(soundtrack.RATE), "-af",
                           f"apad=whole_len={samples},atrim=end_sample={samples}", "-c:a", "pcm_s16le", str(partial)],
                          "writing the sound")
        partial.replace(out)


def _prepare(canvas: Canvas, timeline: dict, media: dict, total: int, public: Path, albums: dict[str, dict],
             bookends: list[dict]) -> dict:
    folder = public / "media"
    folder.mkdir(parents=True, exist_ok=True)
    items = [item for track in visible_tracks(timeline, "video") for item in track.get("items", []) if item.get("media")]
    def one(item: dict) -> tuple[str, str, dict]:
        if item["id"] in albums:
            return "albums", item["id"], _album_copy(canvas, timeline, item, albums[item["id"]], folder)
        if item["type"] != "photo":
            return "videos", item["id"], _video_copy(canvas, timeline, item, folder)
        if item.get("treatment") in ("snapshot", *GROUPS):
            return "baked", item["id"], _baked(canvas, timeline, item, folder)
        return "photos", item["id"], _photo_copy(canvas, item, folder)

    made: dict = {"videos": {}, "photos": {}, "baked": {}, "albums": {}}
    with ThreadPoolExecutor(WORKERS) as pool:
        for done, (kind, item_id, copy) in enumerate(pool.map(one, items), 1):
            made[kind][item_id] = copy
            if done == len(items) or done % 10 == 0:
                print(f"prepared {done} of {len(items)} items", file=sys.stderr, flush=True)
    if bookends:  # after the pool, so no two threads write the same copy
        made["bookends"] = {item["id"]: _bookend_copy(canvas, timeline, media, item, folder) for item in bookends}
    _sound(canvas, timeline, total, public / SOUND)
    made["sound"] = {"file": SOUND, "signature": sound_signature(timeline)}
    return made


def _files(manifest: dict) -> set[str]:
    names = {copy["file"] for kind in ("videos", "photos", "baked") for copy in manifest.get(kind, {}).values()}
    for album in manifest.get("albums", {}).values():
        scene = album["scene"]
        names |= {photo["src"] for photo in scene["photos"]}
        names |= {scene["background"]["src"]} if scene["background"].get("src") else set()
    for bookend in manifest.get("bookends", {}).values():
        names |= {pick[key] for pick in bookend["picks"] for key in ("file", "video") if key in pick}
        names |= {bookend["cover"]} if bookend.get("cover") else set()
    if not all(re.fullmatch(r"media/[a-zA-Z0-9_-]+-(?:[0-9a-f]{16}\.jpg|[0-9a-f]{24}\.mp4)", name) for name in names):
        raise RoughCutError("invalid generated media name in Remotion manifest")
    return names


# ── the project ──────────────────────────────────────────────────────────────

def _relative(path: Path, start: Path) -> str:
    try:
        return Path(os.path.relpath(path, start)).as_posix()
    except ValueError as exc:  # another drive on Windows
        raise RoughCutError("the Remotion project must be on the same drive as the job folder") from exc


def _open_project(job: Job, out_dir: Path) -> None:
    """Refuse to write into a folder that is not this job's project."""
    marker = out_dir / MARKER
    if marker.is_file():
        owner = (out_dir / read_json(marker).get("job", "")).resolve()
        if owner != job.directory:
            raise RoughCutError(f"{out_dir} is the Remotion project of another job; nothing was written")
    elif out_dir.exists() and (not out_dir.is_dir() or any(out_dir.iterdir())):
        raise RoughCutError(f"{out_dir} is not a Remotion project written by roughcut; nothing was written")
    out_dir.mkdir(parents=True, exist_ok=True)
    write_json(marker, {"schema": 1, "job": _relative(job.directory, out_dir), "scripts": str(SKILL / "scripts")})


def _copy_code(out_dir: Path) -> list[str]:
    """Copy the template.  A file already there may have been edited, so it stays."""
    kept = []
    for source in sorted(TEMPLATE.rglob("*")):
        relative = source.relative_to(TEMPLATE)
        if not source.is_file() or {"node_modules", "out", "generated"} & set(relative.parts):
            continue
        target = out_dir / relative
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        elif target.read_bytes() != source.read_bytes():
            kept.append(relative.as_posix())
    return kept


def _loss_report(canvas: Canvas, timeline: dict, albums: dict[str, dict]) -> dict:
    items = [i for track in visible_tracks(timeline, "video") for i in track.get("items", [])]
    lost = [
        {"kind": "disabled_track", "track": track["id"],
         "detail": "a disabled track has no copy; it stays in timeline.json, and enabling it needs a refresh"}
        for track in timeline.get("tracks", []) if not track.get("enabled", True)
    ]
    lost.append({"kind": "sound_mixed", "detail": "camera sound, music and their fades are one WAV, so they cannot "
                 "be changed separately in the project; a change to the cut needs a refresh"})
    for i in items:
        transition = i.get("transition") or {}
        style = transition.get("style")
        if transition.get("kind") == "dissolve" and style:
            lost.append({"kind": "transition_style", "item": i["id"], "style": style,
                         "detail": f"the {style} transition on {i['id']} is drawn as a plain cross fade; "
                                   "use the MP4 export to keep it"})
    looks = [i["id"] for i in styled_titles(timeline) if not i.get("bookend")]
    if looks:
        lost.append({"kind": "title_style", "detail": f"these titles are drawn plain, without their style and motion: {', '.join(looks)}; "
                                                      "use the MP4 export to keep them"})
    loop = (timeline.get("features") or {}).get("loop")
    if loop:
        lost.append({"kind": "loop", "frames": loop.get("frames"), "style": loop.get("style"),
                     "detail": "the last-to-first loop transition is not drawn; the project shows the cut once; "
                               "use the MP4 export to keep the loop"})
    lost += [
        {"kind": "photo_baked", "item": i["id"],
         "detail": "the snapshot, collage or gallery is a video clip; a change to it or to the shot behind it needs a refresh"}
        for i in items if i["type"] == "photo" and i.get("treatment") in ("snapshot", *GROUPS) and i["id"] not in albums
    ]
    if timeline.get("color_hash"):
        lost.append({"kind": "colour", "detail": "the grade is burnt into the copies and photos; change it with "
                     "'roughcut color', then refresh"})
    lost.append({"kind": "bit_depth", "detail": "the copies and Remotion's renders are 8-bit BT.709; ffmpeg or "
                 "Resolve writes the finished film"})
    if timeline.get("markers"):
        lost.append({"kind": "markers", "detail": "beat and place markers stay in timeline.json and are not shown"})
    notes = [
        f"copies are {canvas.size[0]}x{canvas.size[1]} with up to {HANDLE_S} s of spare footage",
        "titles are drawn with the browser's fonts, so their letters and wrapping can differ from the preview",
        "the sound is the preview mix; it is not set to the loudness of the MP4 export",
    ]
    if list(canvas.size) != list(timeline["size"]):
        lost.append({"kind": "resolution", "detail": "project media is scaled for editing; export the original-size MP4 separately"})
    if albums:
        notes.append(f"these galleries are drawn in the project from their photos and can be edited in src/album.js: {', '.join(sorted(albums))}")
    # Without Chrome the preview shows collages, but the project still draws its albums.
    noted = [item for item in canvas.items.values() if can_draw() or item["id"] not in albums]
    notes += canvas.notes + held_frames(canvas, flatten(timeline)) + gallery_notes(noted, canvas.rate)
    return {"target": "remotion", "revision": timeline.get("revision", 0), "lost": lost, "notes": notes}


def export_remotion(job: Job, timeline: dict, media: dict, out_dir: Path) -> dict:
    """Write or refresh the project in ``out_dir``.  Installs nothing."""
    print(f"licence: {LICENCE}", file=sys.stderr, flush=True)
    total = programme_frames(timeline)
    if not total:
        raise RoughCutError("the timeline is empty; run 'storyboard build' first")
    out_dir = Path(out_dir).resolve()
    rate = parse_rate(timeline["rate"])
    size = output_size(timeline, FULL_LONG_SIDE)
    canvas = make_canvas(job, timeline, media, size, export_encoder(size, rate), originals=True)
    canvas.beneath = snapshot_backgrounds(timeline)
    items = [item for track in visible_tracks(timeline, "video") for item in track.get("items", []) if item.get("media")]
    for item in items:
        canvas.photos(item)  # stops on a missing file
    bookends = _bookends(timeline)
    check_bookends(canvas, bookends)

    for subdir in ("public/media", "public/audio", "src/generated"):
        ensure_within(out_dir, out_dir / subdir)
    _open_project(job, out_dir)
    kept = _copy_code(out_dir)
    albums = _albums(canvas, items)
    older = sorted(albums) if albums and not _draws_albums(out_dir) else []
    if older:
        albums = {}
    plain = [i["id"] for i in bookends] if bookends and not _draws_bookends(out_dir) else []
    if plain:
        bookends = []
    manifest_file = out_dir / MANIFEST
    old = _files(read_json(manifest_file)) if manifest_file.is_file() else set()
    made = _prepare(canvas, timeline, media, total, out_dir / "public", albums, bookends)
    manifest_file.parent.mkdir(parents=True, exist_ok=True)
    write_json(manifest_file, {
        "_note": "Written by roughcut; do not edit. Run 'npm run refresh'.",
        "revision": timeline.get("revision", 0), "rate": timeline["rate"], "size": timeline["size"],
        "frame": list(size), "colour": timeline.get("color_hash"), **made,
    })
    source = _relative(job.timeline_file, manifest_file.parent)
    (manifest_file.parent / "timeline.ts").write_text(
        "// Written by roughcut; do not edit. The cut itself is the job's timeline.json.\n"
        "import type {Timeline} from '../timeline.ts';\n"
        f"import data from {json.dumps(source)};\n\n"
        "export const timeline = data as unknown as Timeline;\n", encoding="utf-8")
    for name in old - _files(made):
        (out_dir / "public" / name).unlink(missing_ok=True)
    (out_dir / "LICENCE-NOTE.md").write_text(f"# Remotion licence\n\n{LICENCE}\n", encoding="utf-8")
    report = _loss_report(canvas, timeline, albums)
    if older:
        report["notes"].append(f"{', '.join(older)}: made as video clips, because this project's code is older than editable albums; "
                               "export into a new folder to get them")
    if bookends:
        report["notes"].append(f"these opening and closing scenes are drawn in the project by src/bookend.js: "
                               f"{', '.join(i['id'] for i in bookends)}; a change to their pictures, video ranges or cover needs a refresh")
    if plain:
        report["lost"] += [{"kind": "bookend_scene", "item": item_id, "detail": "drawn as a plain title card, because this "
                            "project's code is older than editable opening and closing scenes; export into a new folder"}
                           for item_id in plain]
    if kept:
        report["notes"].append(f"these files differ from the skill's template and were kept: {', '.join(kept)}")
    write_json(out_dir / "loss-report.json", report)
    write_json(out_dir / "export.json", {
        "target": "remotion", "format": "remotion", "revision": report["revision"],
        "files": ["package.json", "package-lock.json", MANIFEST.as_posix(), "loss-report.json", "LICENCE-NOTE.md",
                  *sorted(f"public/{name}" for name in _files(made) | {SOUND})],
        "loss_report": report, "generated": utc_now(),
    })
    shown = out_dir.relative_to(job.directory) if job.directory in out_dir.parents else out_dir
    return {
        "command": "export", "target": "remotion", "revision": report["revision"], "output": str(shown),
        "loss_report": str(shown / "loss-report.json"), "lost": len(report["lost"]), "frames": total,
        "size": list(size), "copies": len(_files(made)), "licence": LICENCE,
    }
