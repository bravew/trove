"""match.yaml: what the video provider knows about the game. Nothing here is invented."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from playbreak.config import ConfigError, read_yaml

from .rules import load_rules

SIDES = ("host", "guest")
DEFAULT_COLORS = {"host": "#D62638", "guest": "#1F8FE0"}
MODES = ("condensed", "highlights", "full")
LOGO_TYPES = (".png", ".jpg", ".jpeg", ".webp")
# Pre-approved generation per game; the user can lower either number to zero.
DEFAULT_MEDIA = {"enabled": True, "max_images": 8, "max_video_credits": 200}
KEYS = {"source", "sport", "language", "title", "competition", "date", "location", "logo", "teams", "hosts",
        "notes", "vocabulary", "final_score", "format", "opening", "mode", "generated_media", "transitions",
        "voice", "theme", "theme_overrides"}
TEAM_KEYS = {"name", "short", "color", "logo", "from", "roster", "pronouns"}
PLAYER_KEYS = {"number", "name", "position", "say", "pronouns"}


@dataclass
class Player:
    number: str
    name: str = ""
    position: str = ""
    say: str = ""
    pronouns: str = ""


@dataclass
class Team:
    side: str
    name: str
    short: str
    color: str
    logo: Path | None = None
    origin: str = ""
    pronouns: str = ""
    roster: dict[str, Player] = field(default_factory=dict)


@dataclass
class Match:
    root: Path
    raw: dict
    source: Path
    sport: str
    teams: dict[str, Team]
    hosts: list[dict]
    logo: Path | None
    language: str = "en"
    mode: str = "condensed"

    def get(self, key: str, default=""):
        value = self.raw.get(key)
        return default if value is None else value

    @property
    def venue(self) -> str:
        return str((self.raw.get("location") or {}).get("venue") or "")

    @property
    def city(self) -> str:
        return str((self.raw.get("location") or {}).get("city") or "")

    @property
    def place(self) -> str:
        return " · ".join(x for x in (self.venue, self.city) if x)


def _unknown(mapping: dict, allowed: set[str], where: str) -> None:
    extra = sorted(set(mapping) - allowed)
    if extra:
        raise ConfigError(f"{where}: unknown key(s) {', '.join(extra)}; expected {', '.join(sorted(allowed))}")


def job_file(root: Path, value: str, where: str) -> Path:
    """A file named in job YAML must live inside the job directory."""
    path = (root / str(value)).resolve()
    if not path.is_relative_to(root):
        raise ConfigError(f"{where}: {value!r} must be inside the job directory; copy the file into {root}/brand/")
    if not path.is_file():
        raise ConfigError(f"{where}: file not found: {path}")
    return path


def _logo(root: Path, value, where: str) -> Path | None:
    if not value:
        return None
    path = job_file(root, value, where)
    if path.suffix.lower() not in LOGO_TYPES:
        raise ConfigError(f"{where}: use a PNG with transparency (SVG and other vector files: ask for a PNG export)")
    return path


def _team(root: Path, side: str, raw) -> Team:
    if not isinstance(raw, dict) or not str(raw.get("name") or "").strip():
        raise ConfigError(f"teams.{side}.name is required")
    _unknown(raw, TEAM_KEYS, f"teams.{side}")
    name = str(raw["name"]).strip()
    color = str(raw.get("color") or DEFAULT_COLORS[side])
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ConfigError(f"teams.{side}.color: use '#RRGGBB'")
    roster: dict[str, Player] = {}
    for entry in raw.get("roster") or []:
        if not isinstance(entry, dict) or entry.get("number") is None:
            raise ConfigError(f"teams.{side}.roster: every player needs a number")
        _unknown(entry, PLAYER_KEYS, f"teams.{side}.roster")
        number = str(entry["number"]).strip()
        if not re.fullmatch(r"\d{1,3}", number):
            raise ConfigError(f"teams.{side}.roster: {number!r} is not a jersey number")
        if number in roster:
            raise ConfigError(f"teams.{side}.roster: number {number} appears twice")
        roster[number] = Player(number, **{k: str(entry.get(k) or "") for k in PLAYER_KEYS - {"number"}})
    return Team(side, name, str(raw.get("short") or name), color, _logo(root, raw.get("logo"), f"teams.{side}.logo"),
                str(raw.get("from") or ""), str(raw.get("pronouns") or ""), roster)


def load_match(root: str | Path) -> Match:
    root = Path(root).expanduser().resolve()
    file = root / "match.yaml"
    if not file.is_file():
        raise ConfigError(f"{file} not found. Create it with `gamecast init`.")
    raw = read_yaml(file)
    _unknown(raw, KEYS, "match.yaml")
    if not raw.get("source"):
        raise ConfigError("match.yaml: source (the game recording) is required")
    source = Path(str(raw["source"])).expanduser()
    source = source if source.is_absolute() else (root / source).resolve()
    if not source.is_file():
        raise ConfigError(f"match.yaml: source not found: {source}")
    sport = str(raw.get("sport") or "")
    load_rules(sport)
    teams_raw = raw.get("teams") or {}
    _unknown(teams_raw, set(SIDES), "teams")
    teams = {side: _team(root, side, teams_raw.get(side)) for side in SIDES}
    hosts = raw.get("hosts") or [{"id": "lead", "role": "play-by-play"}, {"id": "color", "role": "analyst"}]
    if not 1 <= len(hosts) <= 2 or any(not isinstance(h, dict) or not h.get("id") for h in hosts):
        raise ConfigError("hosts: give one or two hosts, each with an id")
    if len({h["id"] for h in hosts}) != len(hosts) or any(not re.fullmatch(r"[A-Za-z0-9_-]+", str(h["id"])) for h in hosts):
        raise ConfigError("hosts: ids must be unique words")
    mode = str(raw.get("mode") or "condensed")
    if mode not in MODES:
        raise ConfigError(f"mode: choose {', '.join(MODES)}")
    media = {**DEFAULT_MEDIA, **(raw.get("generated_media") or {})}
    _unknown(media, set(DEFAULT_MEDIA), "generated_media")
    if any(not isinstance(media[k], int) or media[k] < 0 for k in ("max_images", "max_video_credits")):
        raise ConfigError("generated_media: max_images and max_video_credits must be whole numbers of 0 or more")
    raw["generated_media"] = media
    return Match(root, raw, source, sport, teams, hosts, _logo(root, raw.get("logo"), "logo"),
                 str(raw.get("language") or "en"), mode)
