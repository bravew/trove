"""Fingerprints for the inputs that decide the event rundown; keep pure voice settings out."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .assets import usable
from .match import Match


def rundown_inputs(match: Match, rules: dict, events: list, mode: str) -> str:
    spec = {k: v for k, v in match.raw.items() if k not in ("voice", "generated_media", "hosts")}
    logos = [match.logo, *(t.logo for t in match.teams.values())]
    files = []
    for path in logos:
        if path:
            files.append(hashlib.sha256(path.read_bytes()).hexdigest())
    info = match.source.stat()
    data = [spec, rules, events, mode, usable(match), files,
            [str(match.source), info.st_size, info.st_mtime_ns]]
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
