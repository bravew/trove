"""Optional generated decoration. The agent calls gflow; this module plans, budgets and records.

Spending is gated here because an accepted generation cannot be cancelled and a retry is billed
again: a slot is requested once, and again only when the user asks.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

import yaml
from PIL import Image
from playbreak.config import ConfigError, read_yaml
from playbreak.media import need

from .match import LOGO_TYPES, Match

PER_CALL_CREDITS = 200
PLAIN = "no people, no crowd, no text, no letters, no numbers, no logos"
ART = "Cinematic sports broadcast graphic background in {host_color} and {guest_color}, soft light streaks, {plain}"
SLOTS = {
    "intro_background": (("image", "video"), "Empty {sport} arena before a match, dramatic lighting with {host_color} "
                         "and {guest_color} accents, wide shot, {plain}", "theme board over a game frame"),
    "transition_background": (("image", "video"), ART, "team-colour wipe"),
    "matchup_background": (("image",), ART, "game frame"),
    "lineup_background": (("image",), ART, "game frame"),
    "recap_background": (("image",), ART, "game frame"),
    "final_background": (("image",), ART, "game frame"),
    "venue_shot": (("image", "video"), "Illustrated establishing view of an indoor sports centre in {city}, evening, "
                   "{plain}", "no venue card"),
    "emblem_host": (("image",), "Original abstract emblem in {host_color}, simple flat geometric shape on plain white, "
                    "{plain}, not resembling any existing crest or brand", "short name on team colour"),
    "emblem_guest": (("image",), "Original abstract emblem in {guest_color}, simple flat geometric shape on plain white, "
                     "{plain}, not resembling any existing crest or brand", "short name on team colour"),
}


def _load(match: Match) -> dict:
    path = match.root / "assets.yaml"
    data = read_yaml(path) if path.is_file() else {}
    data.setdefault("requests", [])
    data.setdefault("slots", {})
    return data


def _save(match: Match, data: dict) -> None:
    (match.root / "assets.yaml").write_text(
        "# Managed by `gamecast assets`.\n" + yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def _prompt(match: Match, slot: str) -> str:
    return SLOTS[slot][1].format(sport=match.sport if match.sport != "generic" else "sports", plain=PLAIN,
                                 host_color=match.teams["host"].color, guest_color=match.teams["guest"].color,
                                 city=match.city or "a small city")


def budget(match: Match, data: dict | None = None) -> dict:
    data = data or _load(match)
    media = match.raw["generated_media"]
    images = sum(1 for r in data["requests"] if r["kind"] == "image")
    credits = sum(r.get("credits", 0) for r in data["requests"] if r["kind"] == "video")
    return {"enabled": media["enabled"], "images_left": max(0, media["max_images"] - images),
            "video_credits_left": max(0, media["max_video_credits"] - credits),
            "images_used": images, "video_credits_used": credits}


def _wanted(match: Match, slot: str) -> bool:
    side = slot.removeprefix("emblem_")
    return not slot.startswith("emblem_") or match.teams[side].logo is None


def plan(match: Match) -> dict:
    data = _load(match)
    rows = []
    for slot, (kinds, _, fallback) in SLOTS.items():
        if not _wanted(match, slot):
            continue
        state = data["slots"].get(slot)
        status = ("approved" if state["approved"] else "awaiting review") if state else (
            "requested" if any(r["slot"] == slot for r in data["requests"]) else "empty")
        rows.append({"slot": slot, "kinds": list(kinds), "status": status, "fallback": fallback,
                     "prompt": _prompt(match, slot)})
    return {"budget": budget(match, data), "slots": rows}


def _check_slot(match: Match, slot: str, kind: str) -> None:
    if slot not in SLOTS:
        raise ConfigError(f"unknown slot {slot!r}; choose {', '.join(SLOTS)}")
    if kind not in SLOTS[slot][0]:
        raise ConfigError(f"{slot} takes {' or '.join(SLOTS[slot][0])}, not {kind}")


def request(match: Match, slot: str, *, video: bool = False, credits: int | None = None, again: bool = False) -> dict:
    kind = "video" if video else "image"
    _check_slot(match, slot, kind)
    if not _wanted(match, slot):
        raise ConfigError(f"{slot}: the provider already supplied that team's logo")
    data = _load(match)
    left = budget(match, data)
    if not left["enabled"]:
        raise ConfigError("generated media is turned off (generated_media.enabled)")
    if not again and (slot in data["slots"] or any(r["slot"] == slot for r in data["requests"])):
        raise ConfigError(f"{slot} was already requested. Reuse it (check gflow history after a failure); "
                          "pass --again only when the user asks to regenerate")
    entry = {"slot": slot, "kind": kind}
    if video:
        cap = credits if credits is not None else min(PER_CALL_CREDITS, left["video_credits_left"])
        if not 0 < cap <= min(PER_CALL_CREDITS, left["video_credits_left"]):
            raise ConfigError(f"video credits: {left['video_credits_left']} left for this game "
                              f"(at most {PER_CALL_CREDITS} per call); ask the user before raising the budget")
        entry["credits"] = cap
    elif left["images_left"] < 1:
        raise ConfigError("the image budget for this game is used up; ask the user before raising max_images")
    data["requests"].append(entry)
    _save(match, data)
    result = {"slot": slot, "kind": kind, "prompt": _prompt(match, slot), "aspect": "16:9"}
    if video:
        result["max_credits"] = entry["credits"]
    return result


def add(match: Match, slot: str, file: Path, *, source: str = "provider", credits: int | None = None,
        again: bool = False) -> Path:
    """Check and copy a returned or supplied file into the job."""
    file = file.expanduser().resolve()
    if not file.is_file():
        raise ConfigError(f"file not found: {file}")
    kind = "image" if file.suffix.lower() in LOGO_TYPES else "video"
    _check_slot(match, slot, kind)
    data = _load(match)
    if slot in data["slots"] and not again:
        raise ConfigError(f"{slot} already has an imported file; reuse it unless the user asks to replace it (--again)")
    if credits is not None and (isinstance(credits, bool) or credits < 0):
        raise ConfigError("spent credits must be a whole number of 0 or more")
    if source == "gflow":
        pending = [r for r in data["requests"] if r["slot"] == slot and r["kind"] == kind and not r.get("filled")]
        if not pending:
            raise ConfigError(f"{slot}: run `gamecast assets JOB request {slot}` before generating")
        pending[-1]["filled"] = True
        if credits is not None and kind == "video":
            if credits > pending[-1]["credits"]:
                raise ConfigError("actual spend exceeds the reserved cap; inspect gflow history and the budget")
            pending[-1]["credits"] = credits
    brand = match.root / "brand"
    brand.mkdir(exist_ok=True)
    out = brand / f"{slot}{'.png' if kind == 'image' else '.mp4'}"
    if file == out:
        raise ConfigError("import from a different location than the job's brand/ copy")
    temp = out.with_name(f".{out.name}")
    if kind == "image":
        with Image.open(file) as image:
            image.convert("RGBA").save(temp, format="PNG")
    else:
        run = subprocess.run([need("ffmpeg"), "-v", "error", "-y", "-i", str(file), "-an", "-vf",
                              "scale=1920:1080:force_original_aspect_ratio=increase:flags=lanczos,crop=1920:1080,fps=30",
                              "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-f", "mp4", str(temp)],
                             capture_output=True, text=True)
        if run.returncode:
            temp.unlink(missing_ok=True)
            raise ConfigError(f"could not read the video: {run.stderr.strip()[-400:]}")
    shutil.move(temp, out)
    data["slots"][slot] = {"file": f"brand/{out.name}", "kind": kind, "source": source,
                           "sha256": hashlib.sha256(out.read_bytes()).hexdigest(), "approved": source == "provider"}
    _save(match, data)
    return out


def approve(match: Match, slot: str) -> None:
    data = _load(match)
    if slot not in data["slots"]:
        raise ConfigError(f"{slot} has no imported file")
    data["slots"][slot]["approved"] = True
    _save(match, data)


def usable(match: Match) -> dict:
    """Approved files only; the renderer never sees anything else."""
    out = {}
    for slot, entry in _load(match)["slots"].items():
        if entry.get("approved") and (match.root / entry["file"]).is_file():
            out[slot] = {"file": entry["file"], "kind": entry["kind"], "generated": entry["source"] == "gflow",
                         "sha256": entry["sha256"]}
    return out
