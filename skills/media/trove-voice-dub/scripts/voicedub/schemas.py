"""JSON manifest schemas, helpers, and speech-rate heuristics for VoiceDub."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


# Approximate natural spoken rate (characters per second) for duration budgeting.
CHARS_PER_SEC: dict[str, float] = {
    "en": 14.5,
    "es": 15.0,
    "fr": 14.5,
    "de": 13.5,
    "it": 15.0,
    "pt": 14.5,
    "ru": 13.0,
    "zh": 5.2,
    "ja": 6.5,
    "ko": 6.2,
    "ar": 12.5,
    "hi": 13.0,
}


def chars_per_sec(lang: str | None) -> float:
    """Return estimated spoken characters per second for a language code."""
    if not lang:
        return 14.0
    base = lang.split("-")[0].split("_")[0].lower()
    return CHARS_PER_SEC.get(base, 14.0)


def estimate_spoken_duration(text: str, lang: str | None) -> float:
    """Estimate natural spoken duration in seconds for duration-budget checks."""
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return 0.0
    cps = chars_per_sec(lang)
    return max(0.35, len(cleaned) / cps)


def estimate_char_budget(slot_sec: float, target_lang: str | None, max_tempo: float = 1.25) -> int:
    """Estimate safe maximum character budget for a time slot."""
    cps = chars_per_sec(target_lang)
    return max(4, int(round(slot_sec * cps * min(max_tempo, 1.15))))


def estimate_char_goal(speech_sec: float, target_lang: str | None) -> int:
    """Characters needed to fill the speaker's real speaking time at a natural pace.

    `speech_sec` is acoustically measured (pauses excluded), so a slow, hesitant
    speaker gets a larger goal than the raw slot would suggest.
    """
    return max(2, int(round(speech_sec * chars_per_sec(target_lang))))


@dataclass
class DubConfig:
    source_media: str
    source_duration_sec: float
    source_language: str | None = None
    target_language: str = "en"
    mode: str = "full-dub"  # "full-dub" | "voiceover"
    separator: str = "voiceover"
    diarizer: str = "energy"
    tier: str = "tier0-keyless"
    min_tempo: float = 0.85
    max_tempo: float = 1.25
    max_borrow_sec: float = 0.35
    min_gap_sec: float = 0.06
    voice_cloning_consent: bool = False
    video_info: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_json(path: str | Path) -> dict[str, Any]:
    """Load and parse a UTF-8 JSON file into a dict."""
    with Path(path).open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return data


def save_json(path: str | Path, data: dict[str, Any]) -> Path:
    """Write a dict to a UTF-8 JSON file with trailing newline."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return target


def validate_dub_config(data: dict[str, Any]) -> list[str]:
    """Return list of validation errors for dub.json."""
    errors: list[str] = []
    for req in ("source_media", "source_duration_sec", "target_language", "mode"):
        if req not in data:
            errors.append(f"dub.json missing required field: {req}")
    if data.get("mode") not in ("full-dub", "voiceover"):
        errors.append("dub.json 'mode' must be 'full-dub' or 'voiceover'")
    if float(data.get("max_tempo", 1.25)) < 1.0:
        errors.append("dub.json 'max_tempo' must be >= 1.0")
    return errors
