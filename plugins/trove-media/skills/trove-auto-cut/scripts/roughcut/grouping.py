"""Photos of one moment share the frame: single photos of a draft become galleries.

This runs while a draft is built, and only on items that are new in it.  A photo
marked ``solo`` stays alone, and ``"gallery": "off"`` in the draft turns it off.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Any, Iterable, Optional

from . import themes
from .common import Job, RoughCutError, parse_rate
from .formats import upright_size
from .layout import DEFAULT_STILL_S, find_media, typed_seconds
from .places import effective_visibility
from .timeline import iter_items, shown_media

PLAIN = (None, "", "full-screen", "slideshow")  # one photo on its own
GALLERY_UPTO = 8  # more photos than this make two galleries
SOFT = "blur 0.6"
WORDS_UPTO = 160


# ── what the draft and the cut already say ───────────────────────────────────

def settings(draft: dict, previous: Optional[dict], media_doc: dict) -> Any:
    """``features.gallery`` for this build: a theme, "off", or None to leave an older cut as it was."""

    asked, saved = draft.get("gallery"), ((previous or {}).get("features") or {}).get("gallery")
    if asked is None:
        if saved is not None or previous:
            return saved
        return themes.selection({"theme": themes.DEFAULT}) if any(entry["kind"] == "photo" for entry in media_doc["files"]) else None
    value = {"theme": asked} if isinstance(asked, str) and asked != themes.OFF else asked
    problems = themes.validate(value)
    if problems:
        raise ValueError("; ".join(problems))
    return themes.selection(value) if isinstance(value, dict) and not (previous and value == saved) else value


def _stood_alone(previous: Optional[dict]) -> set[str]:
    """Photos the earlier cut showed alone.  They were left that way, so they are not grouped now."""
    if not isinstance(((previous or {}).get("features") or {}).get("gallery"), dict):
        return set()  # that cut was made before galleries, and this draft asks for them
    return {item["media"] for _, item in iter_items(previous) if item["type"] == "photo" and not item.get("panels")}


def _wide(entry: dict) -> bool:
    from .photos import WIDE

    width, height = upright_size(entry)
    return width >= WIDE * max(1, height)


def _free(spec: dict, entry: Optional[dict], known: set[str], alone: set[str]) -> bool:
    """Whether a drafted photo may share the frame.  A panorama would be a thin strip there."""
    return bool(
        entry and entry["kind"] == "photo" and spec.get("type") in (None, "photo") and spec.get("treatment") in PLAIN
        and not (spec.get("solo") or spec.get("locked") or spec.get("over") or spec.get("panels"))
        and spec.get("id") not in known and entry["id"] not in alone
        and not entry.get("broll")  # it waits for a yes of its own
        and not _wide(entry))


# ── unused photos that may join ──────────────────────────────────────────────

def spare_photos(job: Job, media_doc: dict, places: Optional[dict], review: dict, draft: dict, previous: Optional[dict]) -> list[dict]:
    """Unused photos of the drafted moments that the review found usable.

    Never one that is left out, skipped, from the web, near a hidden place, or
    nearly the same picture as another.
    """
    from .photos import group_bursts, measure, moments

    rows = (review or {}).get("files", {})
    names = [name for scene in draft.get("scenes", []) for spec in scene.get("items", []) for name in (spec.get("media"), *(spec.get("panels") or []))]
    names += [entry.get("media") for entry in draft.get("left_out") or []]
    taken: set[str] = set()
    for name in names:
        try:
            taken |= {find_media(media_doc, name)["id"]} if name else set()
        except ValueError:
            pass  # building reports it
    for entry in (previous or {}).get("rejected", []):
        taken |= {entry.get("media"), *shown_media(entry.get("item") or {})}
    pins = (places or {}).get("places", [])
    private = {media_id for pin in pins if effective_visibility(pin, pins) == "hidden" for media_id in pin.get("media") or []}

    def usable(entry: dict) -> bool:
        seen = (rows.get(entry["id"]) or {}).get("review") or {}
        return bool(entry["id"] not in taken | private and seen.get("what") and not seen.get("skip") and not entry.get("broll")
                    and not entry.get("missing") and not entry.get("panorama_tile") and entry.get("origin") != "derived"
                    and not _wide(entry))

    everything = [entry for entry in media_doc["files"] if entry["kind"] == "photo"]
    drafted = [entry for entry in everything if entry["id"] in taken]
    unused = [entry for entry in everything if usable(entry)]
    found: list[dict] = []
    for moment in moments(drafted + unused) if unused else []:
        free = [entry for entry in moment if entry not in drafted]
        if not free or len(free) == len(moment):
            continue
        job_doc, measured = job.load(), {}
        for entry in moment:
            try:
                measured[entry["id"]] = measure(job, job_doc, entry)
            except Exception:  # noqa: BLE001 - an unreadable photo is not added, and rendering names it if it is drafted
                continue
        readable = [entry for entry in moment if entry["id"] in measured]
        doubles: set[str] = set()
        for group in group_bursts(readable, measured):
            best = None if set(group["photos"]) & taken else group["suggested"]
            doubles |= {media_id for media_id in group["photos"] if media_id != best}
        found += [entry for entry in free if entry["id"] in measured and entry["id"] not in doubles]
    return found


# ── grouping ─────────────────────────────────────────────────────────────────

def _buckets(run: list[dict]) -> list[list[dict]]:
    """Drafted photos by moment, in draft order.  One without a time stays with the photo before it."""
    from .photos import capture_time, moments

    timed = [host for host in run if any(capture_time(host["entry"]))]
    group_of = {entry["id"]: number for number, moment in enumerate(moments([host["entry"] for host in timed])) for entry in moment}
    buckets: dict[Any, list[dict]] = {}
    last: Any = None
    for index, host in enumerate(run):
        media_id = host["entry"]["id"]
        key = group_of.get(media_id, last if last is not None else next((group_of[h["entry"]["id"]] for h in run if h["entry"]["id"] in group_of), 0))
        last = key
        if any(other["entry"]["id"] == media_id for other in buckets.get(key, [])):
            key = ("again", index)  # the draft shows this photo twice on purpose
        buckets.setdefault(key, []).append(host)
    return list(buckets.values())


def _words(hosts: Iterable[dict], key: str) -> str:
    """What the rows said, once each, short enough for one cell."""
    said = list(dict.fromkeys(" ".join(str(host["spec"].get(key) or "").split()) for host in hosts))
    text = "; ".join(part for part in said if part)
    return text if len(text) <= WORDS_UPTO else text[:WORDS_UPTO].rsplit(" ", 1)[0] + " …"


def _join(hosts: list[dict], pool: list[dict], pace: str, first: bool) -> tuple[dict, list[dict]]:
    """One row for these photos, and the unused photos that joined them."""
    from .photoclip import usual_length
    from .photos import _order, moments

    seconds = sum((host["seconds"] for host in hosts), Fraction(0))
    shown = [host["entry"] for host in hosts]
    added: list[dict] = []
    ids = {entry["id"] for entry in shown}
    near = [entry for moment in moments(shown + pool) if ids & {e["id"] for e in moment} for entry in moment if entry["id"] not in ids]
    for entry in near:
        count = len(shown) + len(added) + 1
        # The photos keep the time the draft gave them, so there is only room for so many.
        if count <= GALLERY_UPTO and usual_length("mosaic", count, pace) <= float(seconds):
            added.append(entry)
    in_order = [_order(entry) for entry in shown]
    together = shown + added
    if added and in_order == sorted(in_order):
        together.sort(key=_order)
    lead = hosts[0]["spec"]
    spec = {
        "id": lead.get("id"), "media": together[0]["id"], "panels": [entry["id"] for entry in together[1:]],
        "treatment": "gallery" if len(together) > 2 else "collage", "length": f"{float(seconds):.3f}",
        "what": _words(hosts, "what") or _words(hosts, "why"), "notes": _words(hosts, "notes"),
        "transition": lead.get("transition") or (None if first else SOFT), "status": lead.get("status"),
    }
    return {key: value for key, value in spec.items() if value not in (None, "")}, added


def group_photos(scenes: list[dict], media_doc: dict, timeline: dict, previous: Optional[dict], pool: list[dict]) -> tuple[list[dict], list[dict]]:
    """The draft's scenes with photos of one moment in one row, and a record of every row made.

    Each spec keeps its number in the draft in ``_row``, for messages.
    """
    from .photos import shares

    rate = parse_rate(timeline["rate"])
    known = {item["id"] for _, item in iter_items(previous)} if previous else set()
    alone, pool, made = _stood_alone(previous), list(pool), []
    pace = themes.resolve(timeline["features"].get("gallery"))["motion"]["pace"]
    result = []
    for number, scene in enumerate(scenes, 1):
        rows: list[dict] = []
        run: list[dict] = []

        def flush() -> None:
            for bucket in _buckets(run):
                for hosts in shares(bucket, GALLERY_UPTO):
                    if len(hosts) == 1:
                        rows.append(hosts[0]["spec"])
                        rows.extend(over for over, _ in hosts[0]["overs"])
                        continue
                    spec, added = _join(hosts, pool, pace, not rows and not any(r["items"] for r in result))
                    for entry in added:
                        pool.remove(entry)
                    spec["_row"] = hosts[0]["spec"]["_row"]
                    rows.append(spec)
                    made.append({"spec": spec, "scene": number, "added": [entry["id"] for entry in added]})
                    start = Fraction(0)
                    for host in hosts:
                        for over, offset in host["overs"]:
                            rows.append({**over, "offset": f"{float(start + offset):.3f}"})
                        start += host["seconds"]
            run.clear()

        for index, spec in enumerate(scene.get("items", []), 1):
            spec = {**spec, "_row": index}
            if spec.get("over"):
                try:
                    offset = typed_seconds(spec.get("offset") or "0", rate)
                except (ValueError, RoughCutError):
                    offset = None
                if run and offset is not None:
                    run[-1]["overs"].append((spec, offset))
                else:
                    flush()
                    rows.append(spec)
                continue
            try:
                entry = find_media(media_doc, spec["media"]) if spec.get("media") else None
                seconds = typed_seconds(spec["length"], rate) if spec.get("length") not in (None, "") else DEFAULT_STILL_S
            except (ValueError, RoughCutError):
                entry, seconds = None, None  # building reports it
            if seconds and _free(spec, entry, known, alone):
                run.append({"spec": spec, "entry": entry, "seconds": seconds, "overs": []})
            else:
                flush()
                rows.append(spec)
        flush()
        result.append({**scene, "items": rows})
    _leave_softly(result, made, known)
    return result, made


def _leave_softly(scenes: list[dict], made: list[dict], known: set[str]) -> None:
    """The shot after a group blends in too, unless the draft says how it starts."""
    groups = {id(record["spec"]) for record in made}
    before = None
    for spec in (spec for scene in scenes for spec in scene["items"] if not spec.get("over")):
        if before in groups and not spec.get("transition") and spec.get("id") not in known:
            spec["transition"] = SOFT
        before = id(spec)


# ── plain photos in the cut ──────────────────────────────────────────────────

PLAIN_RUN = 3


def plain_runs(timeline: dict) -> list[list[dict]]:
    """Three or more single photos in a row: a plain slide show nobody asked for."""
    from .timeline import main_track

    if (timeline.get("features") or {}).get("gallery") == themes.OFF:
        return []
    runs: list[list[dict]] = [[]]
    for item in sorted(main_track(timeline)["items"], key=lambda i: i["at"]):
        if item["type"] == "photo" and item.get("treatment") in PLAIN and not item.get("solo"):
            runs[-1].append(item)
        else:
            runs.append([])
    return [run for run in runs if len(run) >= PLAIN_RUN]
