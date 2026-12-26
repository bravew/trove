"""Subtitles that stay with the words when the cut changes.

``subtitles.json`` keeps each line at its place in the source file, in one or
more languages.  Where it is shown follows from the timeline, so a moved,
trimmed or removed shot takes its lines with it.
"""
from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from typing import Any, Optional

from .common import Job, SchemaError, frames_to_seconds, parse_fraction, parse_rate, read_json, round_frames
from .timeline import SCHEMA_VERSION

FILE = "subtitles.json"
TRACK = "subtitles"
SHORTEST_S = Fraction(1, 2)  # a line cut shorter than this cannot be read
LANGUAGES = 2


def validate_doc(doc: Any, media: Optional[dict] = None) -> list[str]:
    """Every problem in the file, so it can be fixed in one pass."""
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA_VERSION or not isinstance(doc.get("lines"), list):
        return [f"{FILE}: needs \"schema\": {SCHEMA_VERSION} and a \"lines\" list"]
    errors = [f"{FILE}.show: must be true or false"] if not isinstance(doc.get("show", True), bool) else []
    known = {entry["id"] for entry in (media or {}).get("files", [])}
    for index, line in enumerate(doc["lines"], 1):
        where = f"{FILE} line {index}"
        if not isinstance(line, dict):
            errors.append(f"{where}: expected an object")
            continue
        if not isinstance(line.get("media"), str) or (media is not None and line["media"] not in known):
            errors.append(f"{where}: unknown media {line.get('media')!r}")
        try:
            if not 0 <= parse_fraction(line["in"]) < parse_fraction(line["out"]):
                errors.append(f"{where}: out must be after in")
        except (KeyError, ValueError, TypeError):
            errors.append(f"{where}: needs in and out in source seconds")
        text = line.get("text")
        text = [text] if isinstance(text, str) else text
        if not isinstance(text, list) or not 1 <= len(text) <= LANGUAGES or not all(isinstance(t, str) and t.strip() for t in text):
            errors.append(f"{where}: text must be one line, or a list of up to {LANGUAGES}, one for each language")
    return errors


def load(job: Job, media: Optional[dict] = None) -> list[dict]:
    path = job.directory / FILE
    if not path.is_file():
        return []
    doc = read_json(path)
    errors = validate_doc(doc, media)
    if errors:
        raise SchemaError(FILE, errors)
    return doc["lines"] if doc.get("show", True) else []


def _texts(line: dict) -> list[str]:
    text = [line["text"]] if isinstance(line["text"], str) else line["text"]
    return [" ".join(part.split()) for part in text]


def cues(timeline: dict, media: dict, lines: list[dict]) -> list[tuple[int, int, list[str]]]:
    """``(first frame, end frame, texts)`` for the lines that are heard, in order and never overlapping."""
    from .soundtrack import dialogue_items

    rate = parse_rate(timeline["rate"])
    entries = {entry["id"]: entry for entry in media["files"]}
    found = []
    for item in dialogue_items(timeline):
        entry = entries.get(item.get("media") or "")
        if entry is None or item["type"] != "clip":
            continue
        made = entry.get("derived")
        if made and made["kind"] != "crop":
            continue  # a held or sped-up picture has no sound
        source = made["media"] if made else entry["id"]
        start = parse_fraction(item["in"]) + (parse_fraction(made["in"]) if made else 0)
        end = start + frames_to_seconds(item["frames"], rate)
        for line in lines:
            if line["media"] != source:
                continue
            low, high = max(parse_fraction(line["in"]), start), min(parse_fraction(line["out"]), end)
            if high - low >= min(SHORTEST_S, parse_fraction(line["out"]) - parse_fraction(line["in"])):
                found.append((item["at"] + round_frames(low - start, rate), item["at"] + round_frames(high - start, rate), _texts(line)))
    found.sort(key=lambda cue: cue[:2])
    shown: list[tuple[int, int, list[str]]] = []
    for first, last, text in found:
        if shown and shown[-1][1] > first:
            shown[-1] = (shown[-1][0], first, shown[-1][2])
        shown.append((first, last, text))
    return [cue for cue in shown if cue[1] > cue[0]]


def with_subtitles(job: Job, timeline: dict, media: dict) -> dict:
    """A copy of the timeline with the lines as a top track, for drawing only.  It is never saved."""
    found = cues(timeline, media, load(job, media))
    if not found:
        return timeline
    items = [{"id": f"sub{number:03d}", "type": "title", "style": "subtitle", "text": "\n".join(text), "at": first, "frames": last - first}
             for number, (first, last, text) in enumerate(found, 1)]
    track = {"id": TRACK, "kind": "video", "role": "overlay", "enabled": True, "items": items}
    return {**timeline, "tracks": [*timeline["tracks"], track]}


def _clock(seconds: Fraction) -> str:
    whole = round(seconds * 1000)
    return f"{whole // 3600000:02d}:{whole // 60000 % 60:02d}:{whole // 1000 % 60:02d},{whole % 1000:03d}"


def write_srt(path: Path, lines: list[tuple[Fraction, Fraction, str]]) -> None:
    # An arrow in the words would read as another line of times.
    blocks = [f"{n}\n{_clock(a)} --> {_clock(b)}\n{text.replace('-->', '→')}\n" for n, (a, b, text) in enumerate(lines, 1)]
    path.write_text("\n".join(blocks), "utf-8")


def timed(job: Job, timeline: dict, media: dict) -> list[tuple[Fraction, Fraction, str]]:
    """The shown lines in programme seconds, for a subtitle file."""
    rate = parse_rate(timeline["rate"])
    return [(frames_to_seconds(a, rate), frames_to_seconds(b, rate), "\n".join(text)) for a, b, text in cues(timeline, media, load(job, media))]


def export(job: Job, timeline: dict, media: dict, out_dir: Path) -> Optional[str]:
    """Write ``subtitles.srt`` beside an export, or remove an old one."""
    path = out_dir / "subtitles.srt"
    found = timed(job, timeline, media)
    if not found:
        path.unlink(missing_ok=True)
        return None
    write_srt(path, found)
    return path.name
