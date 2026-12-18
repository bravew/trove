"""Per-sport scoring rules."""
from __future__ import annotations

from pathlib import Path

from playbreak.config import ConfigError, read_yaml

DATA = Path(__file__).resolve().parent / "data"


def sports() -> list[str]:
    return sorted(p.stem for p in (DATA / "rules").glob("*.yaml"))


def load_rules(sport: str) -> dict:
    path = DATA / "rules" / f"{sport}.yaml"
    if not path.is_file():
        raise ConfigError(f"no scoring rules for sport {sport!r}; choose {', '.join(sports())} "
                          "(use generic with points on each event for other games)")
    return read_yaml(path)
