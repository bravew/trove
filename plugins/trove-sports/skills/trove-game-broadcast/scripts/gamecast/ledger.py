"""events.yaml: the single source of truth for score, labels, replays, commentary and summary."""
from __future__ import annotations

import copy
import csv
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from playbreak.config import ConfigError

from .match import SIDES, Match

KEYS = {"id", "src", "peak", "type", "team", "player", "also", "points", "set", "period", "score",
        "highlight", "confirmed", "id_confidence", "focus", "note", "sets"}


def other(side: str) -> str:
    return "guest" if side == "host" else "host"


@dataclass
class State:
    score: dict = field(default_factory=lambda: {"host": 0, "guest": 0})
    sets: dict = field(default_factory=lambda: {"host": 0, "guest": 0})
    period: int = 1

    def copy(self) -> "State":
        return State(dict(self.score), dict(self.sets), self.period)

    def as_dict(self) -> dict:
        return {"score": dict(self.score), "sets": dict(self.sets), "period": self.period}


@dataclass
class Event:
    id: str
    start: float
    end: float
    peak: float
    type: str
    team: str | None
    player: str | None
    also: list[tuple[str, str]]
    points: int
    to: str | None
    highlight: int
    confirmed: bool
    focus: tuple[float, float] | None
    note: str
    stat: str
    before: State = field(default_factory=State)
    after: State = field(default_factory=State)
    set_point: str | None = None
    match_point: str | None = None
    ends_period: bool = False

    @property
    def named(self) -> list[tuple[str, str]]:
        """Players the provider or the footage identifies on this play."""
        own = [(self.team, self.player)] if self.team and self.player else []
        return own + self.also


@dataclass
class Ledger:
    events: list[Event]
    conflicts: list[str]
    final: State
    period_scores: list[dict]
    partial: bool
    decided: str | None          # winner when the sport's own rules say the game is over

    @property
    def unconfirmed(self) -> list[str]:
        return [e.id for e in self.events if not e.confirmed]


def parse_time(value) -> float:
    """Seconds from 12.5, '13:32' or '1:02:03.5'."""
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not re.fullmatch(r"(\d+:){0,2}\d+(\.\d+)?", text):
        raise ConfigError(f"bad time {value!r}: use seconds, m:ss or h:mm:ss")
    seconds = 0.0
    for part in text.split(":"):
        seconds = seconds * 60 + float(part)
    return seconds


def _winner(score: dict, target: int, win_by: int) -> str | None:
    for side in SIDES:
        if score[side] >= target and score[side] - score[other(side)] >= win_by:
            return side
    return None


def _set_target(rules: dict, best_of: int, period: int) -> int:
    cfg = rules["sets"]
    return cfg["deciding_points"] if period == best_of else cfg["points"]


def _pair(value, where: str) -> dict:
    if not isinstance(value, dict) or set(value) != set(SIDES) or any(not isinstance(v, int) or v < 0 for v in value.values()):
        raise ConfigError(f"{where}: expected {{host: N, guest: N}}")
    return dict(value)


def _event(raw: dict, index: int, rules: dict, match: Match, duration: float | None) -> Event:
    where = f"events[{index}] {raw.get('id', '')}".strip()
    extra = set(raw) - KEYS
    if extra:
        raise ConfigError(f"{where}: unknown key(s) {', '.join(sorted(extra))}")
    eid = str(raw.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", eid):
        raise ConfigError(f"{where}: id must be letters, numbers, '_' or '-'")
    kind = str(raw.get("type") or "")
    if kind not in rules["events"]:
        raise ConfigError(f"{where}: unknown type {kind!r}; {match.sport} has {', '.join(sorted(rules['events']))}")
    src = raw.get("src")
    if not isinstance(src, (list, tuple)) or len(src) != 2:
        raise ConfigError(f"{where}: src must be [start, end]")
    start, end = parse_time(src[0]), parse_time(src[1])
    peak = parse_time(raw.get("peak", end))
    if not (0 <= start < end and start <= peak <= end):
        raise ConfigError(f"{where}: need 0 <= start <= peak <= end and start < end")
    if duration is not None and end > duration + 0.05:
        raise ConfigError(f"{where}: ends at {end:.1f}s but the recording is {duration:.1f}s long")
    rule = rules["events"][kind]
    team = raw.get("team")
    value = raw.get("points", rule.get("points", 0))
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ConfigError(f"{where}: points must be a whole number of 0 or more")
    if match.sport != "generic" and value != rule.get("points", 0):
        raise ConfigError(f"{where}: {kind} awards {rule.get('points', 0)} point(s); do not override fixed sport rules")
    points = value
    if team not in (None, *SIDES) or (points and team is None):
        raise ConfigError(f"{where}: team must be host or guest")
    to = (other(team) if rule.get("to") == "opponent" else team) if points else None
    player = None if raw.get("player") is None else str(raw["player"])
    if player is not None and (team is None or player not in match.teams[team].roster):
        raise ConfigError(f"{where}: player {player} is not on the {team} roster")
    also = []
    for entry in raw.get("also") or []:
        side, number = entry.get("team"), str(entry.get("number"))
        if side not in SIDES or number not in match.teams[side].roster:
            raise ConfigError(f"{where}: also: {side} #{number} is not on a roster")
        also.append((side, number))
    if player is not None and raw.get("id_confidence") not in ("seen", "provided"):
        raise ConfigError(f"{where}: naming a player needs id_confidence: seen (number readable) or provided")
    highlight = int(raw.get("highlight", 1))
    if not 0 <= highlight <= 3:
        raise ConfigError(f"{where}: highlight is 0 to 3")
    focus = raw.get("focus")
    if focus is not None:
        focus = (float(focus[0]), float(focus[1]))
        if not (0 <= focus[0] <= 1920 and 0 <= focus[1] <= 1080):
            raise ConfigError(f"{where}: focus is a point on the 1920x1080 grid from `playbreak probe grid`")
    return Event(eid, start, end, peak, kind, team, player, also, points, to, highlight,
                 raw.get("confirmed") is True, focus, str(raw.get("note") or ""), rule.get("stat", ""))


def derive(match: Match, rules: dict, entries: list, duration: float | None = None) -> Ledger:
    """Replay the ledger through the scoring rules, listing every disagreement."""
    opening = match.get("opening", {}) or {}
    state = State()
    if opening:
        state.score = _pair(opening.get("score", state.score), "opening.score")
        state.sets = _pair(opening.get("sets", state.sets), "opening.sets")
        state.period = int(opening.get("period", 1))
    partial = bool(opening)
    sets = rules.get("sets")
    best_of = int((match.get("format", {}) or {}).get("best_of", sets["best_of"] if sets else 1))
    need = best_of // 2 + 1
    events, conflicts, periods, ids = [], [], [], set()
    clock, decided, closed = 0.0, None, False
    quarter_start = dict(state.score)  # cumulative score at start of this period
    for index, raw in enumerate(entries):
        if not isinstance(raw, dict):
            raise ConfigError(f"events[{index}]: expected a mapping")
        if raw.get("type") == "gap":
            partial = True
            if sets and closed:
                state = State({"host": 0, "guest": 0}, state.sets, state.period + 1)
            if "score" in raw:
                state.score = _pair(raw["score"], f"events[{index}].score")
            if "sets" in raw:
                state.sets = _pair(raw["sets"], f"events[{index}].sets")
            state.period = int(raw.get("set", raw.get("period", state.period)))
            quarter_start = dict(state.score)
            closed = False
            continue
        event = _event(raw, index, rules, match, duration)
        if event.id in ids:
            raise ConfigError(f"duplicate event id {event.id!r}")
        ids.add(event.id)
        if event.start < clock - 0.001:
            conflicts.append(f"{event.id}: starts at {event.start:.1f}s, before the previous event ends ({clock:.1f}s)")
        clock = event.end
        if sets and closed:                       # the previous point closed a set
            state = State({"host": 0, "guest": 0}, state.sets, state.period + 1)
            closed = False
        if not sets:
            period = int(raw.get("period", state.period))
            if period < state.period:
                conflicts.append(f"{event.id}: period {period} comes after period {state.period}")
            elif period > state.period:
                periods.append({"period": state.period,
                                **{side: state.score[side] - quarter_start[side] for side in SIDES}})
                quarter_start = dict(state.score)
                if events:
                    events[-1].ends_period = True
                state.period = period
        elif raw.get("set") is not None and int(raw["set"]) != state.period:
            conflicts.append(f"{event.id}: ledger says set {raw['set']}, running set is {state.period}")
        event.before = state.copy()
        if sets and not decided:
            target = _set_target(rules, best_of, state.period)
            for side in SIDES:
                trial = {**state.score, side: state.score[side] + 1}
                if _winner(trial, target, sets["win_by"]) == side:
                    event.set_point = side
                    if state.sets[side] + 1 >= need:
                        event.match_point = side
        if event.points:
            if decided:
                conflicts.append(f"{event.id}: scores after the match was already decided")
            state.score[event.to] += 1 if sets else event.points
            if sets and (won := _winner(state.score, _set_target(rules, best_of, state.period), sets["win_by"])):
                state.sets[won] += 1
                periods.append({"period": state.period, **state.score})
                event.ends_period = closed = True
                if state.sets[won] >= need:
                    decided = won
        event.after = state.copy()
        if raw.get("score") is not None and _pair(raw["score"], f"{event.id}.score") != state.score:
            conflicts.append(f"{event.id}: ledger says {raw['score']['host']}-{raw['score']['guest']}, "
                             f"running score is {state.score['host']}-{state.score['guest']}")
        events.append(event)
    if not sets and events:
        periods.append({"period": state.period,
                        **{side: state.score[side] - quarter_start[side] for side in SIDES}})
    final = match.get("final_score", None)
    if final:
        final = _pair(final, "final_score")
        reached = state.sets if sets else state.score
        if not partial and events and final != reached:
            unit = "sets" if sets else "points"
            conflicts.append(f"final_score says {final['host']}-{final['guest']} {unit}, the ledger reaches "
                             f"{reached['host']}-{reached['guest']}; fix the ledger or mark missing footage with a gap")
    return Ledger(events, conflicts, state, periods, partial, decided)


def load_events(root: Path) -> list:
    path = root / "events.yaml"
    if not path.is_file():
        raise ConfigError(f"{path} not found; import a timestamp list with `gamecast events JOB import FILE.csv`")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    if not isinstance(data, list):
        raise ConfigError(f"{path}: expected a list of events")
    return data


def stats(ledger: Ledger, upto: float = math.inf) -> dict:
    """Counts from logged events only: {(side, number or ''): {'points': n, stat: n}}."""
    out: dict = {}
    for e in ledger.events:
        if e.peak > upto or e.team is None:
            continue
        keys = [(e.team, "")] + ([(e.team, e.player)] if e.player else [])
        for key in keys:
            row = out.setdefault(key, {"points": 0})
            if e.stat:
                row[e.stat] = row.get(e.stat, 0) + 1
            if e.points and e.to == e.team:
                row["points"] += e.points
    return out


def import_list(match: Match, rules: dict, path: Path, duration: float, confirmed: bool) -> list[dict]:
    """A provider's CSV: time,team,type[,player,highlight,start,end,period,note]."""
    names = {}
    for side, team in match.teams.items():
        for alias in (side, team.name, team.short):
            names[alias.casefold()] = side
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rows = [{(k or "").strip().lower(): (v or "").strip() for k, v in row.items()} for row in csv.DictReader(fh)]
    if not rows or "type" not in rows[0] or not ({"time", "end"} & set(rows[0])):
        raise ConfigError(f"{path}: needs a header with at least time,team,type")
    window = rules["window"]
    moments = []
    for n, row in enumerate(rows, 2):
        stamp = row.get("time") or row.get("end")
        if not stamp or not row.get("type"):
            raise ConfigError(f"{path} line {n}: time and type are required")
        moments.append((parse_time(stamp), n, row))
    moments.sort(key=lambda m: m[0])
    events, previous = [], 0.0
    for i, (peak, n, row) in enumerate(moments):
        if not 0 <= peak <= duration:
            raise ConfigError(f"{path} line {n}: {peak:.1f}s is outside the {duration:.1f}s recording")
        following = moments[i + 1][0] if i + 1 < len(moments) else duration
        start = parse_time(row["start"]) if row.get("start") else max(previous, peak - window["before"])
        end = parse_time(row["end"]) if row.get("end") and row.get("time") else min(
            duration, peak + min(window["after"], max(0.5, (following - peak) / 2)))
        previous = end
        event = {"id": f"e{i + 1:03d}", "src": [round(start, 3), round(end, 3)], "peak": round(peak, 3),
                 "type": row["type"]}
        if row.get("team"):
            side = names.get(row["team"].casefold())
            if not side:
                raise ConfigError(f"{path} line {n}: unknown team {row['team']!r}")
            event["team"] = side
        if row.get("player"):
            event["player"] = int(row["player"])
            event["id_confidence"] = "provided"
        for key in ("highlight", "period", "points"):
            if row.get(key):
                event[key] = int(row[key])
        if row.get("note"):
            event["note"] = row["note"]
        event["confirmed"] = confirmed
        events.append(event)
    derive(match, rules, copy.deepcopy(events), duration)   # reject a list the rules cannot read
    return events


def dump_events(events: list[dict], path: Path) -> None:
    lines = [yaml.safe_dump([e], default_flow_style=None, sort_keys=False, allow_unicode=True, width=110)
             for e in events]
    path.write_text("# One entry per play, in order. Confirm the score with the user, then set confirmed: true.\n"
                    + "".join(lines), encoding="utf-8")
