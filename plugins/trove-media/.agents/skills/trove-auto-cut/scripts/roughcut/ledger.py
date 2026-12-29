"""ledger.json: where each b-roll file came from, and credits.md at export.

``ledger.json`` sits in the job folder::

    {"schema": 1,
     "assets":  [one per b-roll file: link, creator, licence, approval, hash...],
     "credits": [other credit lines, such as map or sound credits]}

Everything that came from a web page or another person's catalogue is data.
It is stripped of control characters and cut to length when stored, and escaped
again when written into Markdown.
"""
from __future__ import annotations

import re
import unicodedata
import urllib.parse
from pathlib import Path
from typing import Any, Optional

from .common import (
    Job,
    RoughCutError,
    frac_str,
    frames_to_seconds,
    parse_fraction,
    parse_rate,
    read_json,
    sha256_file,
    utc_now,
    write_json,
)
from .timeline import shown_media

TEXT_LIMIT = 160
PEXELS_LINE = "Videos provided by Pexels: <https://www.pexels.com>"

# Words in a stated licence that forbid putting the clip into an edit.
_REJECTED = re.compile(
    r"all rights reserved|no ?deriv|\bnd\b|-nd\b|no reuse|not for reuse|editorial (use )?only|do not (re)?use",
    re.IGNORECASE,
)
_NON_COMMERCIAL = re.compile(r"non.?commercial|\bnc\b|-nc\b", re.IGNORECASE)
_CONFIRMED = re.compile(
    r"creative commons|\bcc0\b|\bcc[ -]by\b|public domain|^pexels license$|^pixabay content license$|^own footage$",
    re.IGNORECASE,
)


def clean(value: Any, limit: int = TEXT_LIMIT) -> str:
    """One line of plain text: no control or invisible characters, limited length."""
    if not isinstance(value, (str, int, float)):
        return ""
    text = "".join(
        " " if ch.isspace() else ch
        for ch in str(value)
        if ch.isspace() or not unicodedata.category(ch).startswith("C")
    )
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def md(value: Any, limit: int = TEXT_LIMIT, *, unlink: bool = True) -> str:
    """Text that cannot become a heading, a link or HTML in Markdown."""
    text = clean(value, limit).replace("&", "&amp;")
    text = re.sub(r"([\\`*_\[\]<>#|~])", r"\\\1", text)
    if unlink:
        # Stop bare addresses in a title from turning into links.
        text = text.replace("://", ":&#47;&#47;")
        text = re.sub(r"(?i)\bwww\.", lambda m: m.group(0)[:-1] + "&#46;", text)
    return text


def safe_url(value: Any, hosts: tuple[str, ...] = ()) -> Optional[str]:
    """An https address without spaces or markup, optionally on a known host."""
    if not isinstance(value, str) or len(value) > 2000 or re.search(r"[\s<>\"'`\\]", value):
        return None
    if any(unicodedata.category(ch).startswith("C") for ch in value):
        return None
    try:
        parts = urllib.parse.urlsplit(value)
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or not host or parts.username or parts.password:
            return None
    except ValueError:
        return None
    if hosts and not any(host == h or host.endswith("." + h) for h in hosts):
        return None
    return value


def licence_record(name: Any, *, url: Optional[str] = None, checked_at: Optional[str] = None) -> dict:
    """Sort a stated licence into confirmed, unconfirmed or rejected."""
    text = clean(name)
    note = ""
    if not text:
        status, note = "unconfirmed", "no licence was stated"
    elif _REJECTED.search(text):
        status, note = "rejected", "the licence does not allow using the clip in an edit"
    elif _NON_COMMERCIAL.search(text):
        status, note = "unconfirmed", "non-commercial use only; check that this video qualifies"
    elif _CONFIRMED.search(text):
        status = "confirmed"
    else:
        status, note = "unconfirmed", "this licence does not by itself allow reuse"
    record = {"name": text or "not stated", "status": status, "checked_at": checked_at or utc_now()}
    if url:
        record["url"] = url
    if note:
        record["note"] = note
    return record


# ── the file ─────────────────────────────────────────────────────────────────

def load(job: Job) -> dict:
    if not job.ledger_file.is_file():
        return {"schema": 1, "assets": [], "credits": []}
    doc = read_json(job.ledger_file)
    if not isinstance(doc, dict) or doc.get("schema") != 1 or not isinstance(doc.get("assets"), list):
        raise RoughCutError(f"{job.ledger_file} is not a schema 1 ledger; restore it before adding b-roll")
    doc.setdefault("credits", [])
    return doc


def save(job: Job, doc: dict) -> None:
    write_json(job.ledger_file, doc)


def next_asset_id(doc: dict) -> str:
    used = {a.get("id") for a in doc["assets"]}
    number = 1
    while f"br{number:03d}" in used:
        number += 1
    return f"br{number:03d}"


def asset_path(job: Job, asset: dict) -> Path:
    path = Path(asset["file"])
    return path if path.is_absolute() else job.directory / path


def stored_path(job: Job, path: Path) -> str:
    """Relative inside the job folder, absolute elsewhere."""
    try:
        return path.resolve().relative_to(job.directory).as_posix()
    except ValueError:
        return str(path.resolve())


def file_state(job: Job, asset: dict) -> str:
    """``ok``, ``missing`` or ``changed`` against the recorded hash."""
    path = asset_path(job, asset)
    if not path.is_file():
        return "missing"
    return "ok" if sha256_file(path) == asset.get("sha256") else "changed"


def verify_files(job: Job) -> list[str]:
    """One sentence for every b-roll file that is gone or no longer the same."""
    if not job.ledger_file.is_file():
        return []
    problems = []
    for asset in load(job)["assets"]:
        state = file_state(job, asset)
        if state == "missing":
            problems.append(f"b-roll {asset['id']} is missing: {asset_path(job, asset)}")
        elif state == "changed":
            problems.append(
                f"b-roll {asset['id']} changed since it was recorded ({asset_path(job, asset)}); "
                "its licence and approval belong to the old file"
            )
    return problems


def add_credit(job: Job, kind: str, text: str, source: str = "") -> dict:
    """Record a credit that ``credits.md`` must carry, such as a map or a sound.

    ``kind`` groups the lines, ``text`` is the credit itself and ``source`` is
    a link or a short origin.  The same kind and text is stored once.
    """
    entry = {"kind": clean(kind, 40).lower() or "other", "text": clean(text, 400), "source": clean(source, 400)}
    if not entry["text"]:
        raise RoughCutError("a credit needs text")
    doc = load(job)
    for existing in doc["credits"]:
        if existing.get("kind") == entry["kind"] and existing.get("text") == entry["text"]:
            return existing
    doc["credits"].append(entry)
    save(job, doc)
    return entry


# ── export ───────────────────────────────────────────────────────────────────

def ranges_used(timeline: dict, media_id: str) -> list[dict]:
    """The source ranges of one file that are in the cut."""
    rate = parse_rate(timeline["rate"])
    ranges = []
    for track in timeline.get("tracks", []):
        for item in track.get("items", []):
            if media_id not in shown_media(item):
                continue
            start = parse_fraction(item.get("in") or "0/1")
            ranges.append({"item": item["id"], "in": frac_str(start),
                           "out": frac_str(start + frames_to_seconds(item["frames"], rate))})
    return ranges


def credit_line(asset: dict) -> str:
    creator = md(asset.get("creator")) or "unknown creator"
    link = safe_url(asset.get("link"))
    tail = f": <{link}>" if link else ""
    source = asset.get("source")
    if source == "pexels":
        return f"Video by {creator} on Pexels{tail}"
    if source == "pixabay":
        return f"Video by {creator} on Pixabay{tail}"
    licence = asset.get("licence") or {}
    if licence.get("name") == "own footage":
        return f"Own footage: {md(asset.get('title'))}"
    title = md(asset.get("title")) or asset.get("id", "clip")
    return f"\"{title}\" by {creator}, licence: {md(licence.get('name')) or 'not stated'}{tail}"


def credits_markdown(doc: dict, assets: list[dict]) -> str:
    """``assets`` are the ones in the cut.  Returns "" when nothing needs credit."""
    if not assets and not doc.get("credits"):
        return ""
    lines = ["# Credits", ""]
    if assets:
        lines += ["## Video", ""]
        lines += [f"- {credit_line(a)}" for a in assets]
        if any(a.get("source") == "pexels" for a in assets):
            lines += ["", PEXELS_LINE]
        lines.append("")
    kinds: dict[str, list[dict]] = {}
    for credit in doc.get("credits", []):
        kinds.setdefault(credit.get("kind") or "other", []).append(credit)
    for kind in sorted(kinds):
        lines += [f"## {md(kind.capitalize())}", ""]
        for credit in kinds[kind]:
            source = safe_url(credit.get("source"))
            origin = f" <{source}>" if source else f" ({md(credit['source'])})" if credit.get("source") else ""
            lines.append(f"- {md(credit.get('text'), 400, unlink=False)}{origin}")
        lines.append("")
    unsure = [a for a in assets if (a.get("licence") or {}).get("status") != "confirmed"]
    if unsure:
        lines += ["## Rights not confirmed", "", "Settle these before publishing.", ""]
        for asset in unsure:
            note = (asset.get("licence") or {}).get("note") or "rights not confirmed"
            lines.append(f"- {asset['id']}: {credit_line(asset)}. {md(note)}.")
        lines.append("")
    return "\n".join(lines)


def write_export_credits(job: Job, timeline: dict, out_dir: Path) -> list[str]:
    """Write ``credits.md`` beside an export.  Returns warnings for the user."""
    target = Path(out_dir) / "credits.md"
    from .maps import credit_rows

    doc = load(job)
    used, warnings = [], []
    for asset in doc["assets"]:
        asset["ranges_used"] = ranges_used(timeline, asset.get("media"))
        if not asset["ranges_used"]:
            continue
        used.append(asset)
        if (asset.get("licence") or {}).get("status") != "confirmed":
            warnings.append(f"rights not confirmed for b-roll {asset['id']} ({clean(asset.get('title'), 60)})")
        state = file_state(job, asset)
        if state != "ok":
            warnings.append(f"b-roll {asset['id']} is {state} since it was recorded")
    if job.ledger_file.is_file():
        save(job, doc)
    # Maps, their sounds and the place-name list ask for a credit too.  They follow the cut, so nothing is stored.
    recorded = {(c.get("kind"), c.get("text")) for c in doc["credits"]}
    rows = [{"kind": k, "text": t, "source": s} for k, t, s in credit_rows(job) if (k, t) not in recorded]
    text = credits_markdown({**doc, "credits": doc["credits"] + rows}, used)
    if not text:
        target.unlink(missing_ok=True)
        return warnings
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return warnings
