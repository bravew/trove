"""playbreak Project that also reads this package's themes and strings."""
from __future__ import annotations

from pathlib import Path

from playbreak.config import ConfigError, Project, _named, deep_merge, read_yaml, rgb

DATA = Path(__file__).resolve().parent / "data"


def load_theme(ref: str, root: Path, seen: tuple[str, ...] = ()) -> dict:
    if ref in seen:
        raise ConfigError(f"theme '{ref}' extends itself")
    local = DATA / "themes" / f"{ref}.yaml"
    theme = read_yaml(local if local.is_file() else _named("themes", ref, root))
    if theme.get("extends"):
        theme = deep_merge(load_theme(theme["extends"], root, (*seen, ref)), {k: v for k, v in theme.items() if k != "extends"})
    return theme


def language_pack(language: str) -> dict:
    pack = read_yaml(DATA / "strings" / "en.yaml")
    local = DATA / "strings" / f"{language}.yaml"
    return deep_merge(pack, read_yaml(local)) if local.is_file() else pack


class GameProject(Project):
    def _load_theme(self) -> dict:
        theme = load_theme(self.spec.get("theme", "live-broadcast"), self.root)
        theme = deep_merge(theme, self.spec.get("theme_overrides"))
        theme["colors"] = {k: rgb(v) for k, v in theme.get("colors", {}).items()}
        return theme

    def _load_strings(self) -> dict:
        merged = deep_merge(super()._load_strings(), language_pack(self.language)["ui"])
        return deep_merge(deep_merge(merged, self.theme.get("strings")), self.spec.get("strings"))
