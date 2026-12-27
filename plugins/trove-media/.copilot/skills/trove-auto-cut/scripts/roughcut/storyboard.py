"""``storyboard.md``: what the user reads and changes.

The file is generated from ``timeline.json``.  Every generated version is kept
under ``revisions/``, and ``apply`` compares the user's file with the text that
was generated for the same revision.  Only cells that differ count as edits, so
a shortened number never moves a cut.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterable, Optional

from . import analysis, captures, grouping, labels, themes
from .common import (
    NTSC_RATES,
    clock_text,
    Job,
    RoughCutError,
    format_timecode,
    frac_str,
    frames_to_seconds,
    job_from_args,
    parse_fraction,
    parse_rate,
    read_json,
    round_frames,
    snap_to_frame,
    write_json,
)
from .photofilm import film_size
from .formats import (
    SHARPEN,
    at_4k,
    clip_rate,
    common_rate,
    film_size_choice,
    format_reasons,
    format_summary,
    largest_like,
    rate_line,
    rate_report,
    size_reason,
    upright_size,
)
from .layout import (
    find_media,
    fit_source,
    footage_notes,
    host_at,
    leave_out,
    make_item,
    overlay_track,
    parse_transition,
    relay,
    shot_gain,
    show_photos,
    source_rate,
    transition_text,
    typed_seconds,
)
from .timeline import (
    GROUPS,
    all_ids,
    empty_timeline,
    galleries_on,
    items_by_id,
    iter_items,
    load_media,
    load_timeline,
    main_track,
    media_index,
    new_id,
    shown_media,
    timeline_length_frames,
    validate_places,
    validate_timeline,
)

COLUMNS = ("ID", "Keep", "Programme", "Length", "What", "Source", "In", "Out", "Transition", "Beat", "Notes")
CALCULATED = ("Programme", "Beat")
STYLE = "Style"  # only in a film with titles, and older storyboards do not have it
EXAMPLE = 'Write changes here in plain words. For example: "add a food scene after scene 3".'
HELP = (
    "You can change Keep (yes, no, locked), Length, In, Out, What, Transition, Notes, the order of rows, "
    "scene titles, place names and pins. The other columns are calculated. "
    "A picture of several photos lists them in Source as a.jpg + b.jpg: take names out, add some or reorder them. "
    "To add a shot, add a row with an empty ID and fill in Source, In and Out."
)
STYLE_HELP = (" Style is how a title looks, such as 'ribbon', 'stamp pop' or 'lower-third top-left #2a9d8f'; an empty cell follows the film.")
SOUND_LINE = re.compile(r"Sound: \S+ (?:off|[-+][\d.]+ dB)(?:, \S+ (?:off|[-+][\d.]+ dB))*")
HISTORY_SHOWN = 10
BEAT_TEXT = {"off": "off", "key-moments": "key moments", "full-rhythm": "full rhythm"}


# ── writing ──────────────────────────────────────────────────────────────────

def _cell(text: Any) -> str:
    return " ".join(str(text if text is not None else "").split()).replace("|", "\\|")


def _source_names(media_doc: dict) -> dict[str, str]:
    """File name where it is unique, else the whole path."""
    names = Counter(e["path"].rsplit("/", 1)[-1].lower() for e in media_doc["files"])
    return {
        e["id"]: e["path"].rsplit("/", 1)[-1] if names[e["path"].rsplit("/", 1)[-1].lower()] == 1 else e["path"]
        for e in media_doc["files"]
    }


def _colour_text(job: Job) -> str:
    if not job.color_file.is_file():
        lut = job.load().get("viewing_lut")
        return "not graded, log clips shown through " + Path(lut).name if lut else "as recorded"
    doc = read_json(job.color_file)
    if not doc.get("enabled"):
        return "off"
    look = doc.get("look")
    return f"{Path(look['lut']).stem}, {round(look.get('strength', 1) * 100)}%" if look else "matched, no look"


def place_line(scene: dict, places: Optional[dict]) -> str:
    from .places import effective_visibility, origin_text, public_position

    pins_list = (places or {}).get("places", [])
    pins = {p["id"]: p for p in pins_list}
    pin = pins.get(scene.get("place"))
    if pin is None:
        return f"Place: {_cell(scene.get('place_name')) or 'unknown'}"
    visibility = effective_visibility(pin, pins_list)
    if visibility == "hidden":
        return f"Place: Hidden stop · Pin {pin['id']} · hidden in the video"
    parts = [_cell(pin["name"])]
    if places.get("enabled"):
        lat, lng = public_position(pin, pins_list)
        origin = origin_text(pin)
        if visibility == "area":
            parts += [f"Pin {pin['id']}", f"{lat!r}, {lng!r} ({origin})", "shown as an area"]
        else:
            accuracy = f"±{pin['accuracy_m']:g} m, " if pin.get("accuracy_m") is not None else ""
            parts += [f"Pin {pin['id']}", f"{pin['lat']!r}, {pin['lng']!r} ({accuracy}{origin})"]
            if pin.get("altitude_m") is not None:
                parts.append(f"alt {pin['altitude_m']:g} m")
            if pin.get("heading_deg") is not None:
                parts.append(f"heading {pin['heading_deg']:g}°")
            if pin.get("fix_utc"):
                parts.append(f"fix {pin['fix_utc']}")
    return "Place: " + " · ".join(parts)


def stops_table(places: Optional[dict]) -> list[str]:
    """Every stop with the reading it came from; hidden stops keep no name or position."""
    if not places or not places.get("enabled"):
        return []
    from .places import effective_visibility, origin_text, public_position

    pins = places.get("places", [])
    lines = ["## Stops"]
    for pin in pins:
        visibility = effective_visibility(pin, pins)
        if visibility == "hidden":
            lines.append(f"- Pin {pin['id']} · hidden")
            continue
        lat, lng = public_position(pin, pins)
        parts = [f"Pin {pin['id']}", _cell(pin["name"]), f"{lat!r}, {lng!r}"]
        if visibility == "area":
            parts += ["shown as an area", _cell(origin_text(pin))]
        else:
            if pin.get("accuracy_m") is not None:
                parts.append(f"±{pin['accuracy_m']:g} m")
            if pin.get("altitude_m") is not None:
                parts.append(f"alt {pin['altitude_m']:g} m")
            if pin.get("heading_deg") is not None:
                parts.append(f"heading {pin['heading_deg']:g}°")
            if pin.get("fix_utc"):
                parts.append(f"fix {pin['fix_utc']}")
            parts.append(_cell(origin_text(pin)))
        lines.append("- " + " · ".join(parts))
    return [*lines, ""]


def item_cells(item: dict, timeline: dict, names: dict[str, str], host: Optional[dict] = None) -> dict[str, str]:
    rate = parse_rate(timeline["rate"])
    length = frames_to_seconds(item["frames"], rate)
    what = item.get("why") or ""
    if item["type"] == "title":
        what = item.get("text", "")
    if host is not None:
        lead = f"Over {host['id']} from {float((item['at'] - host['at']) / rate):.1f} s"
        what = f"{lead}: {what}" if what else lead
    transition = item.get("transition")
    beat = item.get("beat") or {}
    cells = {
        "ID": item["id"],
        "Keep": "locked" if item.get("locked") else "proposed" if _is_question(item) else "yes",
        "Programme": format_timecode(item["at"], rate),
        "Length": f"{float(length):.1f} s",
        "What": what,
        "Source": " + ".join(names.get(m, m) for m in shown_media(item)) or "Title",
        "In": "",
        "Out": "",
        "Transition": "",
        "Beat": (
            f"{'bar' if beat.get('bar') else 'beat'} {beat['bar'] if beat.get('bar') else beat['n']}"
            f", {beat.get('error_frames', 0):+d} f"
        ) if beat else "",
        "Notes": item.get("notes") or "",
        STYLE: labels.words_of(item) if item["type"] == "title" else "",
    }
    if item["type"] not in ("photo", "title"):
        start = parse_fraction(item["in"])
        cells["In"], cells["Out"] = f"{float(start):.2f}", f"{float(start + length):.2f}"
    cells["Transition"] = transition_text(transition, rate)
    return {key: _cell(value) for key, value in cells.items()}


def _is_question(item: dict) -> bool:
    return item.get("status") == "proposed"


def _rows(timeline: dict) -> list[tuple[Optional[str], dict, Optional[dict]]]:
    """(scene id, item, host) in reading order; overlays follow their shot."""
    main = sorted(main_track(timeline)["items"], key=lambda i: i["at"])
    overlays = [i for t in timeline["tracks"] if t.get("role") == "overlay" for i in t["items"]]
    rows = []
    for shot in main:
        rows.append((shot.get("scene"), shot, None))
        for over in sorted(overlays, key=lambda i: i["at"]):
            if host_at(main, over["at"]) is shot:
                rows.append((shot.get("scene"), over, shot))
    return rows


def sound_text(item: dict) -> str:
    """``off``, or who leads and by how much the volume is changed."""
    if item.get("mute"):
        return "off"
    role = {"lead": "leads", "under": "under the music"}.get(item.get("sound") or "")
    level = f"{item['gain']:+g} dB" if item.get("gain") else ""
    return " ".join(filter(None, (role, level))) or "+0 dB"


def _sound_line(shots: list[dict]) -> str:
    """Shots whose own sound is changed, for reading only; the shot command sets them."""
    parts = [f"{i['id']} {sound_text(i)}" for i in shots if i.get("mute") or i.get("gain") or i.get("sound")]
    return "Sound: " + ", ".join(parts) if parts else ""


def render(job: Job, timeline: dict, media_doc: dict, places: Optional[dict]) -> str:
    rate = parse_rate(timeline["rate"])
    names = _source_names(media_doc)
    features = timeline.get("features", {})
    length = frames_to_seconds(timeline_length_frames(timeline), rate)
    lines = [
        f"# {_cell(timeline.get('title') or 'Rough cut')}",
        " · ".join([
            f"Revision {timeline['revision']}",
            clock_text(length),
            f"{NTSC_RATES.get(rate, f'{float(rate):g}')} fps",
            f"Beat match: {BEAT_TEXT[features.get('beat_match', 'off')]}",
            f"Map pins: {'on' if (places or {}).get('enabled') else 'off'}",
            f"Colour: {_colour_text(job)}",
        ]),
        "",
    ]
    lines += [_format_line(timeline, media_doc), ""]
    rates = rate_line(rate_report(timeline, media_doc))
    if rates:
        lines += [rates, ""]
    if features.get("loop"):
        lines += [f"The film loops: its last picture turns into the first ({transition_text({'kind': 'dissolve', **features['loop']}, rate)}).", ""]
    review_path = job.directory / "analysis.json"
    said = analysis.answered(read_json(review_path)) if review_path.is_file() else []
    if said:
        lines += ["You chose: " + "; ".join(f"{_cell(row['question'])} {_cell(row['answer'])}" for row in said) + ".", ""]
    if timeline.get("assumptions"):
        lines += ["Assumed, because nobody was asked: " + "; ".join(_cell(a) for a in timeline["assumptions"]) + ".", ""]
    rows = _rows(timeline)
    titled = any(item["type"] == "title" for _, item, _ in rows)
    lines += [HELP + (STYLE_HELP if titled else ""), ""]
    columns = (*COLUMNS, STYLE) if titled else COLUMNS
    header = "| " + " | ".join(columns) + " |"
    rule = "|" + "---|" * len(columns)
    scenes = list(timeline.get("scenes", []))
    if any(scene is None for scene, _, _ in rows):
        scenes.append({"id": None, "title": "Not in a scene"})
    entries = media_index(media_doc)
    for number, scene in enumerate(scenes, 1):
        lines += [f"## Scene {number}. {_cell(scene['title'])}", place_line(scene, places), ""]
        shots = [item for owner, item, _ in rows if owner == scene['id']]
        try:
            strips = captures.scene_strips(job, number, shots, entries)
        except (RoughCutError, OSError, ValueError):
            strips = []
        for path in strips:
            lines += [f"![Scene {number}]({path})", ""]
        sound = _sound_line(shots)
        if sound:
            lines += [sound, ""]
        lines += [header, rule]
        for owner, item, host in rows:
            if owner == scene["id"]:
                cells = item_cells(item, timeline, names, host)
                lines.append("| " + " | ".join(cells[c] for c in columns) + " |")
        lines.append("")
    if timeline.get("broll_ideas"):
        lines += ["## B-roll ideas", "", "Suggestions only. No search or download has been approved.", "",
                  "| ID | Scene | Missing shot | Why | Search words | Where | Get it? |", "|---|---|---|---|---|---|---|"]
        for index, idea in enumerate(timeline["broll_ideas"], 1):
            fields = [_cell(idea[k]) for k in ("scene", "what", "why", "search", "where")]
            lines.append(f"| idea{index:02d} | " + " | ".join(fields) + " | Ask |")
        lines.append("")
    lines += stops_table(places)
    lines += ["## Requests", *(f"- {r}" for r in timeline.get("requests", [])), f"- {EXAMPLE}", ""]
    history = timeline.get("history", [])
    if history:
        lines.append("## History")
        lines += [f"- Revision {h['revision']}: {_cell(h['request'])} → {_cell(h['answer'])}" for h in history[-HISTORY_SHOWN:]]
        lines.append("")
    lines += ["## Left out", "| ID | Source | Range | Reason |", "|---|---|---|---|"]
    for entry in timeline.get("rejected", []):
        kind = (entry.get("item") or {}).get("type")
        source = " + ".join(names.get(m, m) for m in shown_media({**(entry.get("item") or {}), **entry})) or "Title"
        span = (
            f"{float(parse_fraction(entry['out']) - parse_fraction(entry['in'])):.1f} s"
            if kind in ("photo", "title")
            else f"{clock_text(parse_fraction(entry['in']))} to {clock_text(parse_fraction(entry['out']))}"
        )
        lines.append(f"| {entry.get('id', '')} | {_cell(source)} | {span} | {_cell(entry['reason'])} |")
    return "\n".join(lines) + "\n"


# ── reading ──────────────────────────────────────────────────────────────────

@dataclass
class Scene:
    number: Optional[int]
    title: str
    place: str = ""
    rows: list[dict] = field(default_factory=list)


@dataclass
class Board:
    title: str = ""
    header: str = ""
    revision: Optional[int] = None
    scenes: list[Scene] = field(default_factory=list)
    requests: list[str] = field(default_factory=list)
    left: list[str] = field(default_factory=list)
    loose: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def rows(self) -> dict[str, dict]:
        return {row["ID"]: row for scene in self.scenes for row in scene.rows if row["ID"]}


def _split_row(line: str) -> list[str]:
    text = re.sub(r"(?<!\\)\|$", "", line.strip().removeprefix("|"))
    return [" ".join(c.replace("\\|", "|").split()) for c in re.split(r"(?<!\\)\|", text)]


def parse(text: str) -> Board:
    board, section, scene, columns = Board(), "top", None, None
    for raw in text.lstrip("\ufeff").splitlines():
        line = raw.strip()
        if not line:
            columns = None if section != "scene" else columns
            continue
        if re.match(r"#(?!#)", line):
            board.title = line.lstrip("# ").strip()
        elif line.startswith("##"):
            heading = line.lstrip("# ").strip()
            match = re.match(r"scene\b\s*(\d+|new)?\s*[.:]?\s*(.*)$", heading, re.IGNORECASE)
            columns = None
            if match:
                number = match.group(1)
                scene = Scene(int(number) if number and number.isdigit() else None, match.group(2).strip())
                board.scenes.append(scene)
                section = "scene"
                if not scene.title:
                    board.problems.append(f"the heading {heading!r} needs a title")
            elif heading.lower() in ("requests", "history", "left out", "stops", "b-roll ideas"):
                section = heading.lower()
            else:
                section = "top"
                board.problems.append(f"{heading!r} is not a known heading; write '## Scene new. {heading}' for a new scene")
        elif section == "top" and re.match(r"revision\s+\d+", line, re.IGNORECASE):
            board.header, board.revision = line, int(re.search(r"\d+", line).group())
        elif section == "scene" and re.match(r"place\s*:", line, re.IGNORECASE):
            scene.place = " ".join(line.split(":", 1)[1].split())
        elif section == "scene" and line.startswith("|"):
            cells = _split_row(line)
            if columns is None:
                columns = cells
                missing = [c for c in COLUMNS if c not in cells]
                if missing:
                    board.problems.append(f"the table in scene {scene.title!r} has no {', '.join(missing)} column")
                continue
            if all(re.fullmatch(r":?-*:?", c) for c in cells) and any("-" in c for c in cells):
                continue
            if not any(cells):
                continue
            if len(cells) > len(columns):
                board.problems.append(f"row {cells[0] or cells} has too many cells; write a | inside a cell as \\|")
                continue
            row = dict.fromkeys(COLUMNS, "")
            row.update(zip(columns, cells + [""] * (len(columns) - len(cells))))
            if row["ID"].lower() in ("new", "-", "?"):
                row["ID"] = ""
            scene.rows.append(row)
        elif section == "requests":
            request = " ".join(re.sub(r"^[-*+]\s*(\[.\]\s*)?", "", line).split())
            if request and request != EXAMPLE:
                board.requests.append(request)
        elif section == "left out" and line.startswith("|"):
            board.left.append(" | ".join(_split_row(line)))
        elif section == "scene" and re.fullmatch(r"!\[Scene \d+\]\(sheets/[^)]*\)", line):
            continue  # the scene's own picture, also when its title was changed
        elif section == "scene" and SOUND_LINE.fullmatch(line):
            continue
        elif section not in ("history", "stops"):
            board.loose.append((f"(scene {scene.title}) " if section == "scene" and scene else "") + " ".join(line.split()))
    seen: Counter = Counter(row["ID"] for s in board.scenes for row in s.rows if row["ID"])
    for item_id, count in seen.items():
        if count > 1:
            board.problems.append(f"{item_id} is in {count} rows; empty the ID of a copy to add it as a new shot")
    numbers = Counter(s.number for s in board.scenes if s.number is not None)
    board.problems += [f"scene number {n} is used {c} times; write 'Scene new.' for a new one" for n, c in numbers.items() if c > 1]
    return board


# ── the difference between two storyboards ───────────────────────────────────

@dataclass
class Diff:
    title: Optional[str] = None
    scene_titles: dict[int, str] = field(default_factory=dict)
    places: dict[int, tuple[str, str]] = field(default_factory=dict)
    cells: dict[str, dict[str, tuple[str, str]]] = field(default_factory=dict)
    removed: list[str] = field(default_factory=list)
    new_rows: int = 0
    reordered: bool = False
    ignored: list[str] = field(default_factory=list)
    requests: list[str] = field(default_factory=list)

    @property
    def structural(self) -> bool:
        return bool(self.removed or self.new_rows or self.reordered)

    @property
    def edits(self) -> bool:
        return bool(self.title or self.scene_titles or self.places or self.cells or self.structural)

    def describe(self) -> list[str]:
        out = [f"title → {self.title}"] if self.title else []
        out += [f"scene {n} title → {t}" for n, t in self.scene_titles.items()]
        out += [f"scene {n} place: {_place_diff(a)} → {_place_diff(b)}" for n, (a, b) in self.places.items()]
        out += [f"{i} {c}: {a or 'empty'} → {b or 'empty'}" for i, cells in self.cells.items() for c, (a, b) in cells.items()]
        out += [f"{i} removed" for i in self.removed]
        if self.new_rows:
            out.append(f"{self.new_rows} new row(s)")
        if self.reordered:
            out.append("rows or scenes in another order")
        return out


def _place_diff(text: str) -> str:
    """Keep exact coordinates of an area or hidden pin out of logs."""
    if "shown as an area" in text or "hidden in the video" in text:
        return re.sub(r"-?\d+\.\d+\s*,\s*-?\d+\.\d+", "(position)", text)
    return text


def compare(base: Board, user: Board) -> Diff:
    diff = Diff()
    if user.title != base.title:
        diff.title = user.title or None
    before = {s.number: s for s in base.scenes}
    for scene in user.scenes:
        was = before.get(scene.number)
        if scene.number is not None and was is None:
            user.problems.append(f"there was no scene {scene.number}; write 'Scene new. {scene.title}' for a new one")
        if was is None:
            continue
        if scene.title != was.title:
            diff.scene_titles[scene.number] = scene.title
        if scene.place != was.place:
            diff.places[scene.number] = (was.place, scene.place)
    old, new = base.rows(), user.rows()
    for item_id, row in new.items():
        was = old.get(item_id)
        if was is None:
            user.problems.append(f"{item_id} is not in this storyboard; leave the ID empty to add a new shot")
            continue
        changed = {c: (was[c], row[c]) for c in COLUMNS[1:] if row[c] != was[c]}
        if row.get(STYLE, was.get(STYLE, "")) != was.get(STYLE, ""):  # a table without the column changes no style
            changed[STYLE] = (was.get(STYLE, ""), row[STYLE])
        for column in CALCULATED + ("Source",):
            if column in changed:
                # The photos of one picture can be taken out, added and put in another order.
                if column == "Source" and " + " in was[column] + row[column]:
                    continue
                changed.pop(column)
                advice = "add a new row to use another file" if column == "Source" else "it is calculated"
                diff.ignored.append(f"{item_id} {column} was edited, which has no effect: {advice}")
        if changed:
            diff.cells[item_id] = changed
    diff.removed = [i for i in old if i not in new]
    diff.new_rows = sum(1 for s in user.scenes for r in s.rows if not r["ID"])
    order = lambda b: [(s.number, r["ID"]) for s in b.scenes for r in s.rows if r["ID"] in old and r["ID"] in new]
    diff.reordered = order(base) != order(user)
    scene_order = [s.number for s in user.scenes if s.number is not None]
    if any(s.number is None for s in user.scenes) or scene_order != [s.number for s in base.scenes]:
        diff.reordered = True
    if user.header != base.header:
        diff.ignored.append("the line under the title was edited, which has no effect: ask for the setting instead")
    if user.left != base.left:
        diff.ignored.append("the 'Left out' table was edited, which has no effect: ask to restore a range by its ID")
    known = set(base.loose)
    diff.requests = user.requests + [line for line in user.loose if line not in known]
    return diff


# ── revisions on disk ────────────────────────────────────────────────────────

def _revision_file(job: Job, revision: int, suffix: str) -> Path:
    return job.directory / "revisions" / f"r{revision:03d}.{suffix}"


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def _load_places(job: Job) -> Optional[dict]:
    return validate_places(read_json(job.places_file)) if job.places_file.is_file() else None


def _boards(job: Job) -> tuple[Board, Optional[Board]]:
    """The user's storyboard and the one generated for the same revision."""
    user = parse(job.storyboard_file.read_text(encoding="utf-8"))
    if user.revision is None:
        raise RoughCutError("storyboard.md has no 'Revision N' line, so it cannot be compared")
    base_file = _revision_file(job, user.revision, "storyboard.md")
    return user, parse(base_file.read_text(encoding="utf-8")) if base_file.is_file() else None


def pending(job: Job) -> Optional[Diff]:
    """Edits waiting in storyboard.md, or None when there is no storyboard."""
    if not job.storyboard_file.is_file():
        return None
    user, base = _boards(job)
    if base is None:
        raise RoughCutError(f"storyboard.md says revision {user.revision}, which this job never wrote")
    return compare(base, user)


def require_applied(job: Job) -> Optional[Diff]:
    """Stop a command that would regenerate a storyboard holding edits."""
    diff = pending(job)
    if diff is not None and diff.edits:
        raise RoughCutError(
            "storyboard.md has edits that were not applied:\n"
            + "\n".join(f"  - {line}" for line in diff.describe())
            + "\nRun 'storyboard apply' first, or 'storyboard apply --keep timeline' to drop them."
        )
    return diff


def commit(job: Job, timeline: dict, media_doc: dict, places: Optional[dict], *, bump: bool = True) -> str:
    """Validate, save and render a timeline as the new current revision."""
    if bump:
        timeline["revision"] = timeline.get("revision", 0) + 1
    from .color import record_colour

    if timeline.get("game"):  # for changes that did not go through relay
        from .angles import rebuild

        rebuild(timeline, media_doc)
    for item in main_track(timeline)["items"]:
        if item.get("bookend"):
            item["bookend"]["title"] = item["text"]
    record_colour(job, timeline)
    labels.sample(job, timeline, media_doc)
    validate_timeline(timeline, media=media_doc, places=places)
    text = render(job, timeline, media_doc, places)
    if places is not None:
        write_json(job.places_file, validate_places(places))
    # The comparison copies go first: a crash can then never leave a
    # storyboard on disk without the text it has to be compared with.
    write_json(_revision_file(job, timeline["revision"], "timeline.json"), timeline)
    _write_text(_revision_file(job, timeline["revision"], "storyboard.md"), text)
    write_json(job.timeline_file, timeline)
    _write_text(job.storyboard_file, text)
    return text


# ── applying ─────────────────────────────────────────────────────────────────

_KEEP = {"yes": "yes", "y": "yes", "keep": "yes", "no": "no", "n": "no", "drop": "no",
         "locked": "locked", "lock": "locked", "proposed": "proposed"}


def _retime(item: dict, entry: Optional[dict], rate: Fraction, cells: dict, prefer: Optional[str]) -> Optional[str]:
    """Apply Length, In and Out.  Returns a question when they disagree."""
    typed = {c: typed_seconds(cells[c][1], rate) for c in ("Length", "In", "Out") if c in cells and cells[c][1]}
    blank = [c for c in ("Length", "In", "Out") if c in cells and not cells[c][1]]
    if blank:
        raise ValueError(f"{' and '.join(blank)} cannot be empty")
    if item["type"] in ("photo", "title"):
        if "In" in typed or "Out" in typed:
            raise ValueError("a still has no In or Out; change its Length")
        if item.get("bookend"):
            raise ValueError("Use scenes intro/outro --seconds with --apply to retime the scene and its music together")
        item["frames"] = round_frames(typed["Length"], rate)
        return None
    was_in = parse_fraction(item["in"])
    was_out = was_in + frames_to_seconds(item["frames"], rate)
    start = snap_to_frame(typed["In"], source_rate(entry, rate)) if "In" in typed else was_in
    if "Length" in typed and "Out" in typed and abs(typed["Out"] - start - typed["Length"]) > Fraction(1, 20) + 1 / rate:
        if prefer is None:
            return (
                f"{item['id']}: Length {float(typed['Length']):.2f} s and Out {float(typed['Out']):.2f} do not match. "
                f"Out would make it {float(typed['Out'] - start):.2f} s long. Which one wins, length or out?"
            )
        typed.pop("Length" if prefer == "out" else "Out")
    if "Out" in typed:
        length = typed["Out"] - start
    elif "Length" in typed:
        length = typed["Length"]
    else:
        length = was_out - start
    if length <= 0:
        raise ValueError("Out must be after In")
    item["in"] = frac_str(start)
    item["frames"] = round_frames(length, rate)
    fit_source(item, entry, rate)
    return None


def _edit_place(scene: dict, was: str, now: str, places: Optional[dict], changes: list[str]) -> Optional[dict]:
    """Apply an edited ``Place:`` line to the scene or to its pin."""
    coordinates = r"(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)"

    def read(text: str) -> tuple[str, Optional[str], Optional[tuple[float, float]]]:
        parts = [p.strip() for p in text.split("·")]
        pin = next((m.group(1) for p in parts[1:] if (m := re.fullmatch(r"pin\s+(\S+)", p, re.IGNORECASE))), None)
        spot = next((m for p in parts if (m := re.match(coordinates, p))), None)
        name = "" if re.match(coordinates, parts[0]) else parts[0]
        return name, pin, (float(spot.group(1)), float(spot.group(2))) if spot else None

    old_name, old_pin, old_spot = read(was)
    name, pin_id, spot = read(now)
    pins = {p["id"]: p for p in (places or {}).get("places", [])}
    if pin_id and pin_id != old_pin:
        if pin_id not in pins:
            raise ValueError(f"there is no pin {pin_id}")
        scene["place"] = pin_id
        scene.pop("place_name", None)
        from .places import effective_visibility

        label = pins[pin_id]["name"] if effective_visibility(pins[pin_id], list(pins.values())) != "hidden" else "a hidden stop"
        changes.append(f"scene '{scene['title']}' now uses pin {pin_id}, {label}")
        old_name, old_spot = name, spot
    pin = pins.get(scene.get("place"))
    if spot and spot != old_spot:
        if not (-90 <= spot[0] <= 90 and -180 <= spot[1] <= 180):
            raise ValueError(f"{spot[0]}, {spot[1]} is not a latitude and longitude")
        if pin is None:
            places = places or {"schema": 1, "enabled": False, "places": []}
            pin = {"id": new_id("p", pins), "name": name or "Unnamed place", "visibility": "exact", "media": [],
                   "named_by": "user", "auto": False, "edited_by_user": True}
            places["places"].append(pin)
            scene["place"] = pin["id"]
            scene.pop("place_name", None)
        for key in ("accuracy_m", "altitude_m", "heading_deg", "fix_utc", "estimated", "source_media"):
            pin.pop(key, None)
        pin.update(lat=spot[0], lng=spot[1], source="user", confidence="high", edited_by_user=True, auto=False)
        from .places import effective_visibility

        visibility = effective_visibility(pin, (places or {}).get("places", []))
        if visibility == "exact":
            changes.append(f"pin {pin['id']} moved to {spot[0]!r}, {spot[1]!r}")
        else:
            changes.append(f"pin {pin['id']} moved; its position stays {'hidden' if visibility == 'hidden' else 'shown only as an area'}")
    if name and name != old_name:
        if pin is not None:
            pin.update(name=name, named_by="user", edited_by_user=True)
            from .places import effective_visibility

            if effective_visibility(pin, list(pins.values())) == "hidden":
                changes.append("a hidden pin was renamed; its name stays out of the storyboard")
            else:
                changes.append(f"place '{old_name}' is now '{name}'")
        else:
            scene["place_name"] = name
            changes.append(f"place '{old_name}' is now '{name}'")
    return places


def _photo_names(cell: str) -> list[str]:
    """``a.jpg + b.jpg`` is one picture of several photos."""
    return [name for name in (part.strip() for part in cell.split(" + ")) if name]


def _edit_photos(item: dict, cell: str, media_doc: dict, timeline: dict) -> None:
    """Show the photos named in a Source cell.  The item keeps its treatment while it has several."""
    if item["type"] != "photo":
        raise ValueError("only a row of photos can name several files; add a new row to use another file")
    shown = [find_media(media_doc, name) for name in _photo_names(cell)]
    if not shown:
        raise ValueError("Source cannot be empty; set Keep to no to leave the row out")
    if len(shown) > 1:
        old = item.get("treatment")
        treatment = old if old in GROUPS else "gallery" if galleries_on(timeline) else "collage"
        show_photos(item, shown, treatment, item.get("layout") if treatment == old else None)
        return
    if shown[0]["kind"] != "photo":
        raise ValueError(f"{shown[0]['path']} is not a photo; add a new row to use it")
    item["media"] = shown[0]["id"]
    item["treatment"], item["solo"] = "full-screen", True  # someone chose to show it alone
    for key in ("panels", "layout"):
        item.pop(key, None)


_TAKEN_OUT = "Taken out of "


def _note_photos_out(old: dict, timeline: dict, edited: list[str], names: dict) -> list[str]:
    """List photos that left a gallery as left out, so a later build does not add them again."""
    shown = {media_id for _, item in iter_items(timeline) for media_id in shown_media(item)}
    before = items_by_id(old)
    # One that is back in the film is no longer left out.
    timeline["rejected"] = [e for e in timeline.get("rejected", []) if not (e["reason"].startswith(_TAKEN_OUT) and e.get("media") in shown)]
    listed = {e.get("media") for e in timeline["rejected"]}
    used, lines = all_ids(timeline), []
    for item_id in edited:
        for media_id in shown_media(before.get(item_id, {})):
            if media_id not in shown and media_id not in listed:
                entry = {"id": new_id("r", used), "media": media_id, "in": "0/1", "out": "1/1", "reason": _TAKEN_OUT + item_id}
                used.add(entry["id"])
                listed.add(media_id)
                timeline["rejected"].append(entry)
                lines.append(f"{names.get(media_id, media_id)} is left out as {entry['id']}")
    return lines


def _new_spec(row: dict, galleries: bool = False) -> dict:
    what = row["What"]
    over = re.match(r"over\b(?:\s+(?!from\b)\S+)?(?:\s+from\s+([\d.:]+)\s*s?)?\s*:?\s*(.*)$", what, re.IGNORECASE)
    title = re.fullmatch(r"title", row["Source"], re.IGNORECASE)
    sources = _photo_names(row["Source"])
    several = {"media": sources[0], "panels": sources[1:], "treatment": "gallery" if galleries else "collage"} if len(sources) > 1 else {}
    return {
        "type": "title" if title else None, "media": None if title else row["Source"],
        "in": row["In"], "out": row["Out"], "length": row["Length"],
        "what": over.group(2) if over else what, "over": bool(over), "offset": over.group(1) if over else None,
        "transition": row["Transition"], "notes": row["Notes"], "solo": not several,
        # The user typed this row, so it needs no further approval.
        "status": "approved", "locked": _KEEP.get(row["Keep"].lower()) == "locked",
        **several, **(labels.read_words(row.get(STYLE)) if title else {}),
    }


def apply_diff(
    timeline: dict, base_timeline: dict, media_doc: dict, places: Optional[dict], user: Board, diff: Diff,
    prefer: Optional[str] = None,
) -> dict:
    """Return the edited timeline and places, or the reasons nothing may change."""
    old = timeline
    timeline = copy.deepcopy(timeline)
    places = copy.deepcopy(places)
    rate = parse_rate(timeline["rate"])
    media = media_index(media_doc)
    names = _source_names(media_doc)
    changes: list[str] = []
    problems = list(user.problems)
    questions: list[str] = []
    main = main_track(timeline)
    overlays = [t for t in timeline["tracks"] if t.get("role") == "overlay"]
    items = {i["id"]: i for t in [main, *overlays] for i in t["items"]}
    hosts = {item["id"]: host for _, item, host in _rows(old) if host}
    scene_ids = [s["id"] for s in base_timeline.get("scenes", [])]
    scenes = {s["id"]: s for s in timeline.get("scenes", [])}
    used = all_ids(timeline)

    def scene_of(number: Optional[int]) -> Optional[dict]:
        return scenes.get(scene_ids[number - 1]) if number and number <= len(scene_ids) else None

    if diff.title:
        timeline["title"] = diff.title
        changes.append(f"title is now '{diff.title}'")
    for number, title in diff.scene_titles.items():
        scene = scene_of(number)
        if scene is None:
            problems.append(f"scene {number} has no title to change")
        elif title:
            changes.append(f"scene '{scene['title']}' is now '{title}'")
            scene["title"] = title
    for number, (was, now) in diff.places.items():
        scene = scene_of(number)
        try:
            if scene is None:
                raise ValueError("this scene cannot have a place")
            places = _edit_place(scene, was, now, places, changes)
        except ValueError as exc:
            problems.append(f"scene {number} place: {exc}")

    # Cells.
    leaving: dict[str, str] = {}
    anchors: dict[str, tuple[str, int]] = {}
    unlocked: set[str] = set()
    for item_id, cells in diff.cells.items():
        item = items.get(item_id)
        if item is None:
            problems.append(f"{item_id} is no longer in the timeline")
            continue
        keep = _KEEP.get(cells["Keep"][1].lower()) if "Keep" in cells else None
        if "Keep" in cells and keep is None:
            problems.append(f"{item_id} Keep: write yes, no or locked, not {cells['Keep'][1]!r}")
            continue
        others = [c for c in cells if c != "Keep"]
        if item.get("locked") and (keep == "no" or (keep is None and others)):
            problems.append(f"{item_id} is locked; set Keep to yes before changing it")
            continue
        if keep == "no":
            leaving[item_id] = cells["Notes"][1] if "Notes" in cells and cells["Notes"][1] else "Left out in the storyboard"
            continue
        if keep == "yes":
            if item.pop("locked", None):
                unlocked.add(item_id)
                changes.append(f"{item_id} is unlocked")
            elif _is_question(item):
                changes.append(f"{item_id} is approved")
            item["status"] = "approved"
        elif keep == "locked":
            item.update(locked=True, status="approved")
            changes.append(f"{item_id} is locked")
        elif keep == "proposed":
            item["status"] = "proposed"
        before = item_cells(item, timeline, names)
        try:
            if {"Length", "In", "Out"} & cells.keys():
                question = _retime(item, media.get(item.get("media")), rate, cells, prefer)
                if question:
                    questions.append(question)
                    continue
                after = item_cells(item, timeline, names)
                moved = [f"{c} {before[c]} → {after[c]}" for c in ("In", "Out", "Length") if before[c] != after[c]]
                exact = f"{item['frames']} frames" + (f" from {float(parse_fraction(item['in'])):.3f} s" if item.get("in") else "")
                changes.append(f"{item_id}: {', '.join(moved) or 'less than one displayed digit'} ({exact})")
            if "Source" in cells:
                _edit_photos(item, cells["Source"][1], media_doc, timeline)
                changes.append(f"{item_id}: shows {item_cells(item, timeline, names)['Source']}")
            if "Transition" in cells:
                transition = parse_transition(cells["Transition"][1], rate)
                item.pop("transition", None)
                if transition:
                    item["transition"] = transition
                changes.append(f"{item_id}: transition is now {item_cells(item, timeline, names)['Transition']}")
            if STYLE in cells:
                labels.give(old, item, labels.read_words(cells[STYLE][1]))
                changes.append(f"{item_id}: style is now {labels.words_of(item) or 'the film' + chr(39) + 's'}")
            if "Notes" in cells:
                item["notes"] = cells["Notes"][1]
                changes.append(f"{item_id}: notes changed")
            if "What" in cells:
                text = cells["What"][1]
                over = re.match(r"over\s+(\S+)\s+from\s+([\d.:]+)\s*s?\s*:?\s*(.*)$", text, re.IGNORECASE)
                if item_id in hosts and over:
                    if over.group(1) != hosts[item_id]["id"]:
                        raise ValueError("move the row under another shot to change what it covers")
                    text = over.group(3)
                    if over.group(2) != re.search(r"from ([\d.]+) s", cells["What"][0]).group(1):
                        offset = round_frames(typed_seconds(over.group(2), rate), rate)
                        anchors[item_id] = (hosts[item_id]["id"], offset)
                        changes.append(f"{item_id} now starts {float(offset / rate):.2f} s into {hosts[item_id]['id']}")
                elif item_id in hosts:
                    raise ValueError(f"keep the words 'Over {hosts[item_id]['id']} from … s:' at the start")
                field_name = "text" if item["type"] == "title" else "why"
                if text != (item.get(field_name) or ""):
                    if item["type"] == "title" and not text:
                        raise ValueError("a title needs text")
                    item[field_name] = text
                    changes.append(f"{item_id}: {'title text' if field_name == 'text' else 'description'} changed")
        except ValueError as exc:
            problems.append(f"{item_id}: {exc}")
    changes += _note_photos_out(old, timeline, [i for i, cells in diff.cells.items() if "Source" in cells and i in items], names)
    for item_id in diff.removed:
        if item_id not in items:
            continue
        if items[item_id].get("locked"):
            problems.append(f"{item_id} is locked, so its row cannot be deleted")
        else:
            leaving[item_id] = "Row deleted in the storyboard"
    if diff.removed and len(diff.removed) == len(items) and not diff.new_rows:
        problems.append("every row is gone, which looks like a damaged file")

    # Order, new rows and new scenes.
    order = [i["id"] for i in main["items"]]
    if diff.structural and not problems:
        shown = {i["id"] for _, i, _ in _rows(base_timeline)}
        if shown != {i["id"] for _, i, _ in _rows(old)}:
            problems.append("rows were added or removed in both files, so the new order is not clear")
    if diff.structural and not problems:
        main_ids = set(order)
        locked = [i for i in order if items[i].get("locked") and i not in unlocked]
        was_scene = {i: items[i].get("scene") for i in order}
        order, scene_order, host = [], [], None
        for scene in user.scenes:
            record = scene_of(scene.number)
            if record is None and scene.number is None:
                record = {"id": new_id("sc", used), "title": scene.title}
                used.add(record["id"])
                scenes[record["id"]] = record
                changes.append(f"new scene '{scene.title}'")
                if scene.place:
                    try:
                        places = _edit_place(record, "", scene.place, places, changes)
                    except ValueError as exc:
                        problems.append(f"scene '{scene.title}' place: {exc}")
            if record is not None:
                scene_order.append(record["id"])
            for row in scene.rows:
                item_id = row["ID"]
                if not item_id:
                    try:
                        spec = _new_spec(row, galleries_on(timeline))
                        item = make_item(spec, media_doc, timeline, used)
                        if spec["over"]:
                            if host is None:
                                raise ValueError("a row that starts with 'Over' needs a shot above it")
                            offset = round_frames(typed_seconds(spec["offset"] or "0", rate), rate)
                            anchors[item["id"]] = (host, offset)
                            overlay_track(timeline, item["type"])["items"].append(item)
                    except ValueError as exc:
                        problems.append(f"new row in '{scene.title}': {exc}")
                        continue
                    items[item["id"]] = item
                    changes.append(f"new {item['type']} {item['id']} from {names.get(item.get('media'), 'a title')}, {float(item['frames'] / rate):.2f} s")
                    if spec["over"]:
                        continue
                    item_id = item["id"]
                    main_ids.add(item_id)
                elif item_id not in main_ids:
                    if item_id in leaving:
                        continue
                    if host is None:
                        problems.append(f"{item_id} covers a shot, so it cannot come first")
                    elif host != hosts[item_id]["id"]:
                        if items[item_id].get("locked"):
                            problems.append(f"{item_id} is locked and cannot move")
                            continue
                        offset = items[item_id]["at"] - hosts[item_id]["at"]
                        anchors[item_id] = (host, anchors.get(item_id, (None, offset))[1])
                        changes.append(f"{item_id} now covers {host}")
                    continue
                order.append(item_id)
                host = item_id if item_id not in leaving else host
                if record is not None:
                    if item_id in locked and was_scene.get(item_id) != record["id"]:
                        problems.append(f"{item_id} is locked and cannot move to another scene")
                    items[item_id]["scene"] = record["id"]
        if [i for i in order if i in locked] != locked:
            problems.append(f"locked rows changed order: {', '.join(locked)}")
        lost = [s for s in scenes if s not in scene_order]
        for scene_id in lost:
            changes.append(f"scene '{scenes[scene_id]['title']}' is gone")
        timeline["scenes"] = [scenes[s] for s in scene_order]
        known = [i for i in [x["id"] for x in main["items"]] if i in order]
        if [i for i in order if i in known] != known:
            changes.append("new order: " + ", ".join(i for i in order if i not in leaving))
    if problems or questions:
        return {"problems": problems, "questions": questions, "changes": changes}

    for item_id in leaving:
        if items[item_id].get("bookend"):
            side = items[item_id]["bookend"]["kind"]
            return {"problems": [f"Undo this row deletion and use scenes {side} --remove to restore music timing"],
                    "questions": [], "changes": changes}
    stays = [i for i in order if i not in leaving]
    if not stays and main["items"]:
        return {"problems": ["nothing would be left in the cut"], "questions": [], "changes": changes}
    for item_id, reason in leaving.items():
        item = items[item_id]
        before = order[: order.index(item_id)] if item_id in order else []
        leave_out(timeline, item, reason, after=before[-1] if before else None, over=hosts.get(item_id))
        changes.append(f"{item_id} moved to Left out: {reason}")
        for track in overlays:
            track["items"] = [i for i in track["items"] if i["id"] != item_id]
    if diff.cells or diff.structural:
        main["items"] = [items[i] for i in stays]
        try:
            notes = relay(timeline, old, media_doc, anchors=anchors)
        except RoughCutError as exc:
            return {"problems": [str(exc)], "questions": [], "changes": changes}
    else:
        notes = []
    return {"timeline": timeline, "places": places, "changes": changes, "notes": notes, "problems": [], "questions": []}


def _finish_requests(timeline: dict, requests: list[str], done: list[str]) -> list[str]:
    answers = {}
    for text in done:
        number, _, answer = text.partition("=")
        if not number.strip().isdigit() or not 1 <= int(number) <= len(requests) or not answer.strip():
            raise RoughCutError(f"--done {text!r}: write N=what was done, with N from 1 to {len(requests)}")
        answers[int(number)] = answer.strip()
    history = timeline.setdefault("history", [])
    for number in sorted(answers):
        history.append({"revision": timeline["revision"] + 1, "request": requests[number - 1], "answer": answers[number]})
    left = [r for n, r in enumerate(requests, 1) if n not in answers]
    timeline["requests"] = left
    return left


def _apply(job: Job, args: argparse.Namespace, write: bool) -> dict:
    media_doc = load_media(job.media_file)
    places = _load_places(job)
    current = load_timeline(job.timeline_file, media=media_doc, places=places)
    user, base = _boards(job)
    result: dict = {"command": "storyboard", "action": "apply" if write else "check", "ok": True, "revision": current["revision"]}
    stale = user.revision != current["revision"]
    if base is None:
        raise RoughCutError(f"storyboard.md says revision {user.revision}, which this job never wrote")
    base_timeline = read_json(_revision_file(job, user.revision, "timeline.json"))
    diff = compare(base, user)
    moved = stale or base_timeline != current
    if args.keep == "timeline" and write:
        number = 1
        while (backup := job.directory / "revisions" / f"dropped-{number:02d}.storyboard.md").exists():
            number += 1
        _write_text(backup, job.storyboard_file.read_text(encoding="utf-8"))
        saved = _revision_file(job, current["revision"], "timeline.json")
        bump = not saved.is_file() or read_json(saved) != current
        commit(job, {**current, "requests": diff.requests}, media_doc, places, bump=bump)
        current = read_json(job.timeline_file)
        return {**result, "revision": current["revision"], "dropped": diff.describe(), "backup": str(backup.relative_to(job.directory))}
    if moved and args.keep != "storyboard":
        theirs = compare(base, parse(render(job, current, media_doc, places))).describe()
        if diff.edits:
            return {
                **result, "ok": False, "conflict": True,
                "storyboard_edits": diff.describe(),
                "timeline_changes": theirs or ["details that the storyboard does not show"],
                "next": "Ask the user, then run apply with --keep storyboard (put these edits on the current timeline) or --keep timeline (drop them, with a backup)",
            }
        if stale:
            raise RoughCutError(
                f"this storyboard is from revision {user.revision} and the timeline is at {current['revision']}. "
                "Run 'storyboard build' to get the current one."
            )
    outcome = apply_diff(current, base_timeline, media_doc, places, user, diff, args.prefer)
    result.update(changes=outcome["changes"])
    if outcome["problems"] or outcome["questions"]:
        return {**result, "ok": False, "problems": outcome["problems"], "questions": outcome["questions"], "ignored": diff.ignored,
                "next": "Nothing was written"}
    timeline = outcome["timeline"]
    result.update(notes=outcome["notes"] + footage_notes(timeline, media_doc), ignored=diff.ignored)
    done = args.done if write else []
    waiting = _finish_requests(timeline, diff.requests, done)
    result["requests"] = {str(n): r for n, r in enumerate(waiting, 1)}
    validate_timeline(timeline, media=media_doc, places=outcome["places"])
    rate = parse_rate(timeline["rate"])
    result["length"] = clock_text(frames_to_seconds(timeline_length_frames(timeline), rate))
    if write and (diff.edits or moved or done):
        commit(job, timeline, media_doc, outcome["places"])
        result["revision"] = timeline["revision"]
    elif not diff.edits:
        result["changes"] = ["none"]
    return result


# ── building ─────────────────────────────────────────────────────────────────

def _seconds_used(spec: dict, entry: dict) -> float:
    """How long a drafted shot stays on screen; the whole file when the draft does not say yet."""
    rate = clip_rate(entry)
    try:
        if spec.get("length") not in (None, ""):
            return float(typed_seconds(spec["length"], rate))
        if spec.get("out") not in (None, ""):
            return max(0.0, float(typed_seconds(spec["out"], rate) - typed_seconds(spec.get("in") or "0", rate)))
    except (ValueError, TypeError):
        pass  # make_item reports it
    return float(parse_fraction(entry["duration"]))


def _default_format(shots: list[tuple[dict, dict]], footage: Iterable[dict] = ()) -> tuple[str, list[int]]:
    """The rate and shape that most of the cut has, at the highest resolution in the footage."""
    rates: Counter = Counter()
    sizes: Counter = Counter()
    for spec, entry in shots:
        if entry["kind"] != "video" or spec.get("over"):
            continue
        seconds = _seconds_used(spec, entry)
        rates[clip_rate(entry)] += seconds
        width, height = upright_size(entry)
        if width and height and not width % 2 and not height % 2:
            sizes[(width, height)] += seconds
    photos = []
    if not sizes:
        for spec, entry in shots:
            if entry["kind"] == "photo" and not spec.get("over") and all(entry.get("size") or [0]):
                w, h = entry["size"]
                turn = int(entry.get("rotation") or 0) + int(entry.get("rotate_fix") or 0)
                photos.append((h, w) if turn % 180 else (w, h))
    if not sizes:
        return frac_str(common_rate(rates)), film_size(photos)[0]
    everything = [*(entry for _, entry in shots), *footage]
    return frac_str(common_rate(rates)), list(largest_like(sizes.most_common(1)[0][0], everything))


def _format_line(timeline: dict, media_doc: dict) -> str:
    says = format_summary(timeline, media_doc)
    extra = f" {says['enlarged']}." if says.get("enlarged") else ""
    return (f"Finished film: {says['size']} ({_cell(says['size_reason'])}), {says['length']} long "
            f"({_cell(says['length_reason'])}).{extra}")


def set_loop(timeline: dict, wanted: Any) -> None:
    """``True``, ``off`` or a transition such as ``zoom 0.8`` between the last and the first picture."""
    if wanted in (None, False, "off", "no", ""):
        timeline["features"].pop("loop", None)
        return
    found = parse_transition("dissolve 0.8" if wanted is True or wanted == "on" else wanted, parse_rate(timeline["rate"]))
    if found is None:
        raise ValueError("a loop needs a transition, such as 'dissolve 0.8'; write 'off' to end with a cut")
    timeline["features"]["loop"] = {key: found[key] for key in ("frames", "style") if key in found}


def from_draft(draft: dict, media_doc: dict, places: Optional[dict], previous: Optional[dict],
               spare: Iterable[dict] = (), made: Optional[list] = None) -> dict:
    """Turn the drafted scenes into a timeline, reporting every bad entry.

    Photos of one moment share the frame.  ``spare`` are unused photos that may
    join them, and ``made`` collects the rows this put together.
    """
    if not isinstance(draft, dict) or not isinstance(draft.get("scenes"), list) or not draft["scenes"]:
        raise RoughCutError("the draft needs a 'scenes' list; see references/story-craft.md")
    problems: list[str] = []
    chosen = []
    for scene in draft["scenes"]:
        for spec in scene.get("items", []):
            try:
                if spec.get("media"):
                    chosen += [(spec, find_media(media_doc, name)) for name in (spec["media"], *(spec.get("panels") or []))]
            except ValueError as exc:
                problems.append(str(exc))
    rate, size = _default_format(chosen, media_doc.get("files", []))
    moving = any(entry["kind"] == "video" and not spec.get("over") for spec, entry in chosen)
    native, resolution = tuple(draft.get("size") or size), None
    size = native
    try:
        size, resolution = film_size_choice(native, draft, previous, moving)
    except ValueError as exc:
        problems.append(f"resolution: {exc}")
    timeline = empty_timeline(draft.get("rate", rate), list(size), title=draft.get("title"))
    if previous:
        timeline["revision"] = previous["revision"]
        timeline["features"] = dict(previous.get("features", timeline["features"]))
        for key in ("requests", "history"):
            timeline[key] = previous.get(key, [])
    else:
        timeline["features"]["sharpen"] = SHARPEN
    timeline["features"].pop("resolution", None)
    if resolution:
        timeline["features"]["resolution"] = resolution
    if "broll_ideas" in draft:
        timeline["broll_ideas"] = analysis.ideas(draft["broll_ideas"])
    if "loop" in draft:
        try:
            set_loop(timeline, draft["loop"])
        except ValueError as exc:
            problems.append(f"loop: {exc}")
    if draft.get("uneven_rates"):
        timeline["features"]["uneven_rates"] = draft["uneven_rates"]
    if draft.get("title_font"):
        timeline["features"]["title_font"] = dict(draft["title_font"])
    try:
        gallery = grouping.settings(draft, previous, media_doc)
    except ValueError as exc:
        gallery = None
        problems.append(f"gallery: {exc}")
    try:
        look = labels.settings(draft, previous)
        if look is not None:
            timeline["features"]["labels"] = look
    except ValueError as exc:
        problems.append(f"labels: {exc}")
    scenes = draft["scenes"]
    if gallery is not None:
        timeline["features"]["gallery"] = gallery
    if isinstance(gallery, dict):
        scenes, grouped = grouping.group_photos(scenes, media_doc, timeline, previous, list(spare))
        if made is not None:
            made += grouped
    timeline["assumptions"] = list(draft.get("assumptions", []))
    timeline["reasons"] = format_reasons(draft, moving, previous, native if size != native else None)
    used: set[str] = set()
    wanted = {str(spec["id"]) for scene in draft["scenes"] for spec in scene.get("items", []) if spec.get("id")}
    used |= wanted
    if previous:
        used |= all_ids(previous)
    main = timeline["tracks"][0]["items"]
    pins = (places or {}).get("places", [])
    seen: set[str] = set()
    for number, scene in enumerate(scenes, 1):
        title = " ".join(str(scene.get("title") or f"Scene {number}").split())
        record = {"id": f"sc{number:03d}", "title": title}
        media_here = []
        host = None
        for index, spec in enumerate(scene.get("items", []), 1):
            where = f"scene {number} item {spec.get('_row', index)}"
            try:
                if spec.get("id") in seen:
                    raise ValueError(f"id {spec['id']} is used twice")
                item = make_item(spec, media_doc, timeline, used)
                seen.add(item["id"])
                spec["_item"] = item["id"]
                if spec.get("over"):
                    if host is None:
                        raise ValueError("'over' needs a shot before it in the same scene")
                    start = host["at"] + round_frames(typed_seconds(spec.get("offset") or "0", parse_rate(timeline["rate"])), parse_rate(timeline["rate"]))
                    item["at"] = start
                    track = overlay_track(timeline, item["type"])["items"]
                    if start >= host["at"] + host["frames"]:
                        raise ValueError(f"it starts after {host['id']} ends")
                    if track and track[-1]["at"] + track[-1]["frames"] > start:
                        raise ValueError(f"it overlaps {track[-1]['id']}")
                    track.append(item)
                    continue
                item["scene"] = record["id"]
                item["at"] = main[-1]["at"] + main[-1]["frames"] if main else 0
                main.append(item)
                host = item
                media_here += shown_media(item)
            except (ValueError, KeyError, TypeError) as exc:
                problems.append(f"{where}: {exc}")
        wanted_place = scene.get("place")
        if wanted_place in {p["id"] for p in pins}:
            record["place"] = wanted_place
        elif wanted_place:
            record["place_name"] = str(wanted_place)
        else:
            votes = Counter(p["id"] for p in pins for m in media_here if m in p.get("media", []))
            if votes:
                record["place"] = votes.most_common(1)[0][0]
        timeline["scenes"].append(record)
    # A draft lists every range it leaves out, so its rows replace the earlier draft's rows for
    # the same media. Rows made by removing a shot in the storyboard have no draft entry and stay.
    earlier = [e for e in (previous or {}).get("rejected", []) if "item" not in e]
    left_out = draft.get("left_out", [])
    wanted_count: Counter = Counter()
    for entry in left_out:
        try:
            wanted_count[find_media(media_doc, entry["media"])["id"]] += 1
        except (ValueError, KeyError):
            pass
    listed_media: set[str] = set()
    reused: set[str] = set()
    for index, entry in enumerate(left_out, 1):
        try:
            source = find_media(media_doc, entry["media"])
            rate_ = source_rate(source, parse_rate(timeline["rate"]))
            start = snap_to_frame(typed_seconds(entry.get("in") or "0", rate_), rate_)
            end = typed_seconds(entry["out"], rate_) if entry.get("out") else parse_fraction(source.get("duration") or "1/1")
            if not entry.get("reason"):
                raise ValueError("give a reason")
            kept = entry.get("id")
            if not kept:
                same = [e for e in earlier if e.get("media") == source["id"] and e["id"] not in reused]
                exact = [e for e in same if e.get("in") == frac_str(start) and e.get("out") == frac_str(end)]
                if exact:
                    kept = exact[0]["id"]
                elif len(same) == 1 and wanted_count[source["id"]] == 1:
                    kept = same[0]["id"]
            if kept and kept in reused:
                raise ValueError(f"id {kept} is used twice")
            kept = kept or new_id("r", used)
            rejected = {"id": kept, "media": source["id"], "in": frac_str(start),
                        "out": frac_str(end), "reason": entry["reason"]}
            if entry.get("evidence"):
                rejected["evidence"] = entry["evidence"]
            used.add(rejected["id"])
            reused.add(rejected["id"])
            listed_media.add(source["id"])
            timeline["rejected"].append(rejected)
        except (ValueError, KeyError) as exc:
            problems.append(f"left_out {index}: {exc}")
    if previous:
        listed = {e["id"] for e in timeline["rejected"]} | seen
        timeline["rejected"] += [
            e for e in previous.get("rejected", [])
            if e.get("id") not in listed and ("item" in e or e.get("media") not in listed_media)
        ]
        for _, item, _ in _rows(previous):
            new = next((i for t in timeline["tracks"] for i in t["items"] if i["id"] == item["id"]), None)
            group = item.get("treatment") in GROUPS
            parts = ("media", "panels", "in", "frames", "text", *(("treatment", "layout") if group else ()))
            same = new and all(new.get(k) == item.get(k) for k in parts)
            if new and item.get("sampled"):
                new["sampled"] = item["sampled"]  # measured again only when it now lies over something else
            if item.get("locked") and not same:
                kept = "photos, treatment, layout and length" if group else "range"
                problems.append(f"{item['id']} is locked; keep it in the draft with the same id and {kept}")
            elif item.get("locked"):
                new["locked"] = True
    if problems:
        raise RoughCutError("the draft has problems:\n" + "\n".join(f"  - {p}" for p in problems))
    if not main:
        raise RoughCutError("the draft has no shots")
    # Let the same rules trim overlays and dissolves that a later edit uses.
    relay(timeline, copy.deepcopy(timeline), media_doc)
    return timeline


def _groups(draft: dict, previous: Optional[dict], media_doc: dict) -> bool:
    try:
        return isinstance(grouping.settings(draft, previous, media_doc), dict)
    except ValueError:
        return False  # building reports it


def _gallery_lines(made: list[dict], media_doc: dict, timeline: dict) -> list[str]:
    """Say what was put together, and name every photo the draft did not have."""
    if not made:
        return []
    names, theme = _source_names(media_doc), themes.resolve(timeline["features"].get("gallery"))["theme"]
    lines = [f"Photos of one moment share the frame: {', '.join(row['spec']['_item'] for row in made)}, in the theme '{theme}'. "
             "Another theme: 'photos theme --stills'. To keep a photo alone, give it \"solo\": true; for all of them \"gallery\": \"off\"."]
    return lines + [f"{row['spec']['_item']} also shows {', '.join(names.get(i, i) for i in row['added'])}, which the draft did not use. "
                    "Take one out in its Source cell." for row in made if row["added"]]


def _build(job: Job, args: argparse.Namespace) -> dict:
    media_doc = load_media(job.media_file)
    places = _load_places(job)
    waiting = require_applied(job)
    previous = None
    if job.timeline_file.is_file():
        previous = load_timeline(job.timeline_file, media=media_doc, places=places)
    review_path = job.directory / "analysis.json"
    review = read_json(review_path) if review_path.is_file() else {}
    pending = analysis.unreviewed(job, media_doc, review)
    made: list[dict] = []
    if args.draft:
        draft = read_json(args.draft)
        if previous is None and review and not analysis.answered(review) and not draft.get("assumptions"):
            raise RoughCutError(
                "nobody was asked what this film should be. Interview the user with options that come from the footage, "
                "record it under 'interview' with 'analyze --notes', then build. If they said to just do it, list every "
                "default under 'assumptions' in the draft.")
        # Only a film that has galleries looks for more photos of the moments in its draft.
        spare = grouping.spare_photos(job, media_doc, places, review, draft, previous) if _groups(draft, previous, media_doc) else []
        timeline = from_draft(draft, media_doc, places, previous, spare, made)
        if not timeline.get("title"):
            timeline["title"] = job.load().get("title") or "Rough cut"
    elif previous is None:
        raise RoughCutError("there is no timeline yet; write a draft and run 'storyboard build --from draft.json'")
    else:
        timeline = previous
    if review.get("missing") and not pending:
        timeline.setdefault("broll_ideas", review["missing"])
    if args.uneven_rates:
        timeline.setdefault("features", {})["uneven_rates"] = args.uneven_rates
    if args.loop is not None:
        try:
            set_loop(timeline, args.loop)
        except ValueError as exc:
            raise RoughCutError(f"--loop: {exc}") from exc
        relay(timeline, copy.deepcopy(timeline), media_doc)
    if waiting is not None:
        timeline["requests"] = waiting.requests
    snapshot = _revision_file(job, timeline["revision"], "timeline.json")
    bump = bool(args.draft) or not snapshot.is_file() or read_json(snapshot) != timeline
    commit(job, timeline, media_doc, places, bump=bump)
    rate = parse_rate(timeline["rate"])
    return {
        "command": "storyboard", "action": "build", "ok": True, "revision": timeline["revision"],
        "storyboard": "storyboard.md", "scenes": len(timeline["scenes"]), "shots": len(main_track(timeline)["items"]),
        "length": clock_text(frames_to_seconds(timeline_length_frames(timeline), rate)),
        "unreviewed": pending, "broll_ideas": len(timeline.get("broll_ideas", [])),
        "film": format_summary(timeline, media_doc),
        "galleries": [{"item": row["spec"]["_item"], "treatment": row["spec"]["treatment"],
                       "photos": [row["spec"]["media"], *row["spec"]["panels"]], "added": row["added"]} for row in made],
        "notes": _gallery_lines(made, media_doc, timeline) + ([] if (timeline.get("reasons") or {}).get("length") else [
            "Say why the film has this length: put 'length_reason' in the draft, so the user can judge it at the review."])
        + footage_notes(timeline, media_doc) + redraw_notes(timeline, media_doc) + (["Visual review still needed: " + ", ".join(pending)] if pending else [])
        + [f"Still open, ask the user: {point}" for point in analysis.open_points(review)],
        "rates": rate_report(timeline, media_doc),
    }


def restore(timeline: dict, item_id: str, media_doc: dict) -> str:
    """Put a left-out range back, next to the shot it used to follow."""
    entry = next((e for e in timeline.get("rejected", []) if e.get("id") == item_id), None)
    if entry is None:
        raise RoughCutError(f"nothing with the id {item_id!r} is left out")
    old = copy.deepcopy(timeline)
    timeline["rejected"].remove(entry)
    media = media_index(media_doc)
    main = main_track(timeline)["items"]
    if "item" in entry:
        item = dict(entry["item"])
    else:
        source = media[entry["media"]]
        used = all_ids(timeline)
        item = make_item(
            {"id": item_id, "media": source["id"], "in": entry["in"], "out": entry["out"], "notes": f"Restored: {entry['reason']}"},
            media_doc, timeline, used,
        )
    ids = [i["id"] for i in main]
    if entry.get("over"):
        if entry["over"] not in ids:
            raise RoughCutError(f"{item_id} covered {entry['over']}, which is left out too. Restore {entry['over']} first")
        overlay_track(timeline, item["type"])["items"].append(item)
        relay(timeline, old, media_doc, anchors={item_id: (entry["over"], entry["offset"])})
        return f"{item_id} is back over {entry['over']}"
    after, gone = entry.get("after"), {e.get("id"): e for e in timeline["rejected"]}
    while after in gone:
        after = gone[after].get("after")
    if after in ids:
        index = ids.index(after) + 1
    elif "item" in entry:
        index = 0
    else:
        # Where it happened: after the last shot that was captured earlier.
        def key(shot: dict) -> Optional[tuple]:
            captured = media.get(shot.get("media"), {}).get("captured") or {}
            when = captured.get("utc") or captured.get("local")
            return (when, parse_fraction(shot.get("in") or "0/1")) if when else None

        mine = key(item) or ("9999", Fraction(0))
        earlier = [n for n, i in enumerate(main) if key(i) and key(i) <= mine]
        index = earlier[-1] + 1 if earlier else 0
    known = {s["id"] for s in timeline.get("scenes", [])}
    neighbour = main[index - 1] if index else (main[0] if main else None)
    if item.get("scene") not in known:
        item["scene"] = neighbour.get("scene") if neighbour else None
    main.insert(index, item)
    relay(timeline, old, media_doc)
    return f"{item_id} is back " + (f"after {main[index - 1]['id']}" if index else "as the first shot")


def run_shot_command(args: argparse.Namespace) -> dict:
    """Settings of shots that the storyboard table has no column for."""
    job = job_from_args(args)
    waiting = require_applied(job)
    media_doc, places = load_media(job.media_file), _load_places(job)
    timeline = load_timeline(job.timeline_file, media=media_doc, places=places)
    media, items = media_index(media_doc), {i["id"]: i for t in timeline["tracks"] for i in t["items"]}
    looks = {key: value for key in labels.KEYS if (value := getattr(args, key, None)) is not None}
    if args.gain is None and args.sound is None and not looks:
        raise RoughCutError("give --gain, --sound, --style, --motion, --position or --accent")
    changes = []
    for item_id in args.items:
        item = items.get(item_id)
        if item is None:
            raise RoughCutError(f"no shot with the id {item_id!r}")
        try:
            if looks:
                # Another style starts afresh; anything else is changed on its own.
                kept = {} if "style" in looks else {key: item[key] for key in labels.KEYS if key in item}
                labels.give(timeline, item, {key: value for key, value in {**kept, **looks}.items() if value not in ("film", "auto")})
                changes.append(f"{item_id}: style {labels.words_of(item) or 'of the film'}")
            if args.gain is not None or args.sound is not None:
                entry = media[item["media"]] if item["type"] == "clip" else {}
                song = entry.get("kind") == "audio"
                if not song and not entry.get("has_audio"):
                    raise ValueError("it has no sound in the cut")
                if song and args.sound is not None:
                    raise ValueError("--sound is for shots; change the music cues to leave a song out")
                gain = shot_gain(args.gain) if args.gain is not None else item.get("gain", 0)
                item.pop("gain", None)
                if gain:
                    item["gain"] = gain
                if args.sound is not None:
                    item.pop("mute", None)
                    item.pop("sound", None)
                    if args.sound == "off":
                        item["mute"] = True
                    elif args.sound != "on":
                        item["sound"] = args.sound
                changes.append(f"{item_id}: sound {sound_text(item)}")
        except ValueError as exc:
            raise RoughCutError(f"{item_id}: {exc}") from exc
    timeline["requests"] = waiting.requests if waiting else timeline.get("requests", [])
    commit(job, timeline, media_doc, places)
    return {"command": "shot", "ok": True, "revision": timeline["revision"], "changes": changes}


def _set_fonts(job: Job, args: argparse.Namespace) -> dict:
    """Choose the title fonts of an existing cut, or go back to the system's."""
    from .picture import title_font

    if not args.draft:
        raise RoughCutError("fonts needs --from FILE with the title_font settings, or --from off")
    chosen = None if args.draft == "off" else read_json(Path(args.draft))
    if chosen is not None and not (isinstance(chosen, dict) and chosen):
        raise RoughCutError("the fonts file holds one JSON object: cjk, latin, latin_weight, latin_scale, accent")
    waiting = require_applied(job)
    media_doc, places = load_media(job.media_file), _load_places(job)
    timeline = load_timeline(job.timeline_file, media=media_doc, places=places)
    timeline.setdefault("features", {}).pop("title_font", None)
    if chosen:
        timeline["features"]["title_font"] = chosen
        title_font(job, timeline["features"])  # a missing file stops here, before anything is written
    timeline["requests"] = waiting.requests if waiting else timeline.get("requests", [])
    commit(job, timeline, media_doc, places)
    change = "title fonts set" if chosen else "title fonts back to the system's"
    return {"command": "storyboard", "action": "fonts", "ok": True, "revision": timeline["revision"], "changes": [change]}


def _own_size(timeline: dict, media_doc: dict) -> tuple[tuple[int, int], bool]:
    """The size a film of this shape has without enlarging, and whether footage gives it."""
    entries = media_index(media_doc)
    width, height = timeline["size"]
    whole = math.gcd(width, height)
    shape = (width // whole, height // whole)
    found = largest_like(shape, entries.values())
    if found != shape:
        return found, True
    photos = [upright_size(entries[media]) for item in main_track(timeline)["items"] if item["type"] == "photo" for media in shown_media(item)]
    if photos and not any(item["type"] == "clip" for item in main_track(timeline)["items"]):
        return tuple(film_size(photos)[0]), False
    raise RoughCutError(f"no footage has the film's shape ({width} × {height}), so it has no size of its own to go back to; "
                        "write the 'size' you want in the draft and build again")


def redraw_notes(timeline: dict, media_doc: dict) -> list[str]:
    """Maps and hand-made photo clips that were drawn for a film of another size."""
    entries = media_index(media_doc)
    film = tuple(timeline["size"])
    maps, clips = [], []
    for _, item, _ in _rows(timeline):
        entry = entries.get(item.get("media") or "") or {}
        drawn = tuple(entry.get("size") or film)
        if entry.get("origin") == "map" and (entry.get("map") or {}).get("style") and max(film) > 1920 >= max(drawn):
            maps.append(item["id"])
        elif entry.get("photo_clip") and drawn != film:
            clips.append(item["id"])
    notes = []
    if maps:
        notes.append(f"{', '.join(maps)}: this map was drawn for a smaller film; run 'map plan' and its commands again, then 'map place'")
    if clips:
        notes.append(f"{', '.join(clips)}: this photo clip was drawn for a film of another size; make it again with 'photos clip'")
    return notes


def _set_size(job: Job, args: argparse.Namespace) -> dict:
    """Make an existing film 4K, or give it the size of its footage again."""
    if args.value is None and args.sharpen is None:
        raise RoughCutError("size needs 4k or source, or --sharpen with a number from 0 to 1")
    if args.sharpen is not None and not 0 <= args.sharpen <= 1:
        raise RoughCutError("--sharpen is between 0 (off) and 1")
    waiting = require_applied(job)
    media_doc, places = load_media(job.media_file), _load_places(job)
    timeline = load_timeline(job.timeline_file, media=media_doc, places=places)
    features = timeline.setdefault("features", {})
    before, changes = json.dumps([timeline["size"], features], sort_keys=True), []
    if args.value:
        old = tuple(timeline["size"])
        if args.value == "4k":
            size = at_4k(old)
            if size != old:
                moving = any(item["type"] == "clip" for item in main_track(timeline)["items"])
                timeline.setdefault("reasons", {})["size"] = size_reason(old, moving)
            features.setdefault("sharpen", SHARPEN)
        else:
            size, moving = _own_size(timeline, media_doc)
            if size != old:
                timeline.setdefault("reasons", {})["size"] = format_reasons({}, moving, None)["size"]
        timeline["size"], features["resolution"] = list(size), args.value
        changes.append(f"the film is {size[0]} × {size[1]}" + ("" if size != old else ", as before"))
    if args.sharpen is not None:
        features["sharpen"] = args.sharpen
        changes.append(f"enlarged footage is sharpened at {args.sharpen:g}" if args.sharpen else "enlarged footage is not sharpened")
    result = {"command": "storyboard", "action": "size", "ok": True, "revision": timeline["revision"], "changes": changes,
              "film": format_summary(timeline, media_doc), "notes": redraw_notes(timeline, media_doc)}
    if json.dumps([timeline["size"], features], sort_keys=True) == before:
        return {**result, "changes": ["none"]}
    timeline["requests"] = waiting.requests if waiting else timeline.get("requests", [])
    commit(job, timeline, media_doc, places)
    return {**result, "revision": timeline["revision"]}


def run_storyboard_command(args: argparse.Namespace) -> dict:
    job = job_from_args(args)
    if args.action == "build":
        return _build(job, args)
    if not job.storyboard_file.is_file():
        raise RoughCutError("there is no storyboard.md yet; run 'storyboard build'")
    if args.action in ("apply", "check"):
        return _apply(job, args, write=args.action == "apply")
    if args.action == "fonts":
        return _set_fonts(job, args)
    if args.action == "size":
        return _set_size(job, args)
    if not args.item_id:
        raise RoughCutError("restore needs --id, for example --id r031")
    waiting = require_applied(job)
    media_doc, places = load_media(job.media_file), _load_places(job)
    timeline = load_timeline(job.timeline_file, media=media_doc, places=places)
    message = restore(timeline, args.item_id, media_doc)
    timeline["requests"] = waiting.requests if waiting else timeline.get("requests", [])
    commit(job, timeline, media_doc, places)
    return {"command": "storyboard", "action": "restore", "ok": True, "revision": timeline["revision"], "changes": [message],
            "notes": footage_notes(timeline, media_doc)}
