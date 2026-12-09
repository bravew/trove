"""Measure the delivered game video, including what only a broadcast has: joins, wipes and the score."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
from playbreak import qa as engine_qa
from playbreak.media import need
from playbreak.timeline import Segment

from .ledger import Ledger
from .longform import RATE, transition_of


def join_clicks(video: Path, joins: list[float]) -> list[float]:
    """Joins whose sample-to-sample jump stands far above the sound around them."""
    reach, near = RATE // 2, RATE // 300
    pending = sorted((round(t * RATE), t) for t in joins)
    proc = subprocess.Popen([need("ffmpeg"), "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", str(RATE),
                             "-f", "f32le", "-"], stdout=subprocess.PIPE)
    held, offset, found = np.empty(0, np.float32), 0, []
    while True:
        block = proc.stdout.read(RATE * 4 * 10)
        held = np.concatenate([held, np.frombuffer(block, np.float32)])
        while pending and (pending[0][0] + reach <= offset + len(held) or not block):
            sample, when = pending.pop(0)
            a, b = max(0, sample - reach - offset), min(len(held), sample + reach - offset)
            jumps = np.abs(np.diff(held[a:b]))
            centre = sample - offset - a
            middle = jumps[max(0, centre - near):centre + near]
            around = np.concatenate([jumps[:max(0, centre - near)], jumps[centre + near:]])
            if len(middle) and len(around) and middle.max() > max(0.25, 4 * np.percentile(around, 99.5)):
                found.append(round(when, 3))
        drop = max(0, (pending[0][0] - reach - offset) if pending else len(held))
        drop = min(drop, len(held))
        held, offset = held[drop:], offset + drop
        if not block:
            break
    proc.wait()
    return found


def scoreboard_errors(segs: list[Segment], ledger: Ledger) -> list[str]:
    events = {e.id: e for e in ledger.events}
    errors = []
    for seg in segs:
        event = events.get(seg.spec.get("event", ""))
        board = seg.spec.get("board")
        if not event or not board:
            continue
        before = event.before.as_dict() if seg.type == "live" else event.after.as_dict()
        if board[0][1] != before or board[-1][1] != (event.after if event.points else event.before).as_dict():
            errors.append(f"{seg.id}: scoreboard differs from the ledger; run `gamecast rundown` again")
    return errors


def _sheet_segments(segs: list[Segment], rallies: int = 12) -> list[Segment]:
    other = [s for s in segs if s.type != "live"]
    live = [s for s in segs if s.type == "live"]
    step = max(1, len(live) // rallies)
    return sorted(other[:36] + live[::step][:rallies], key=lambda s: s.start)


def verify(proj, segs: list[Segment], ledger: Ledger, video: Path | None = None, *, size=None, fps=None,
           hwaccel: str = "auto") -> dict:
    path = video or proj.path("build", "final.mp4")
    report = engine_qa.verify(proj, segs, path, size=size, fps=fps, hwaccel=hwaccel, min_silence=4.0,
                              sheet_segments=_sheet_segments(segs))

    def check(name: str, problems: list, expected: str) -> None:
        report["checks"].append({"name": name, "pass": not problems, "actual": problems or "none", "expected": expected})

    if report["audio"]:
        check("join_clicks", join_clicks(path, [s.start for s in segs[1:]]), "no click at any segment join")
    check("scoreboard", scoreboard_errors(segs, ledger), "on-screen score equals the ledger")
    wiped = []
    for i, seg in enumerate(segs):
        if "peak" not in seg.spec:
            continue
        for j, room in ((i, seg.spec["peak"]), (i + 1, seg.dur - seg.spec["peak"])):
            if 0 < j < len(segs):
                t = transition_of(proj, segs[j])
                if t["type"] != "cut" and t["duration"] / 2 > room + 0.001:
                    wiped.append(f"{seg.id}")
    check("transition_clear_of_play", wiped, "no wipe over the deciding moment")
    report["numeric_pass"] = all(c["pass"] for c in report["checks"])
    proj.path("qa", "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report
