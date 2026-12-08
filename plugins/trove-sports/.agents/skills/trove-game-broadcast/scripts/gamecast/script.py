"""script.yaml: two-host dialogue. Resolves placeholders, schedules lines and checks them against the ledger."""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from playbreak.config import ConfigError

from .ledger import Ledger, parse_time, stats
from .match import SIDES, Match
from .project import language_pack

ENERGY = {"calm": 1.04, "normal": 1.12, "peak": 1.22}
CHARS_PER_SEC = {"en": 14.5, "es": 15.0, "fr": 14.5, "de": 13.5, "ja": 6.5, "zh": 5.2, "ko": 6.2}
STAT_KEYS = ("points", "kills", "aces", "blocks", "digs", "dunks", "threes", "steals", "rebounds", "scores")
PREGAME = ("intro", "venue", "matchup", "lineup")
GAP = 0.12
PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
SCORE = re.compile(r"(?<![\d.])(\d{1,3})\s*(?:-|–|—|:|\bto\b|\bà\b|\ba\b|対|比)\s*(\d{1,3})(?!\d|\.\d)")
TIED = re.compile(r"(?<![\d.])(\d{1,3})\s*(?:all\b|apiece\b|partout\b|iguales\b|平)")
PRONOUN = re.compile(r"\b(he|him|his|himself|she|her|hers|herself)\b", re.I)
# Words that may open an English sentence without being a name.
COMMON = set("""a about absolutely after again against ah all almost already also although always amazing and another
answer any anything are around as at attack away back ball basket beautiful because been before behind best better big
block both brilliant but by bye call can careful classic clean close come comes coming could count crowd cut decisive
deep defence defense did does done down drive dug each early easy either end enjoy enough even evening every everybody
everyone everything exactly excellent expect fantastic far fast final finally fine first follow footwork for forward
from front full game get gets give go goes going good got great had half hands has have having he heart hello her here
hey hi high his hit hold home hosts hot how however huge i if in incredible indeed inside into is it its join just keep
key kill last late later lead leads left less let lets level listen little long look looking looks lot love lovely made
magnificent make makes many massive match maybe me mine moment momentum more morning most move much must my name neat
neither net never new next nice night no nobody not nothing now of off oh ok okay on once one only oof or other others
our out outside over pass patience perfect perhaps pick plain play played player plays pressure pretty probably pure
put puts quick quiet quite ready really receive remember replay rest right roof rotation run safe same save saved say
second see seen serve serves set setter she short should shot side simple since sit six slow smart so solid some
someone something soon sorry space speaking spectacular spot start starts stay steady still stop straight strong such
sublime superb sure swing take takes talk team tell ten terrific than thank thanks that the their them then there these
they thing think third this those though three through tight time timing to today together tonight too top total touch
tough toward two under unbelievable until up us very wait want was watch way we welcome well went were what whatever
when where whether which while who whole why wide will win winner with without wonderful work would wow yeah yes yet
you your zone""".split())
MONTHS = set("january february march april may june july august september october november december monday tuesday "
             "wednesday thursday friday saturday sunday".split())


@dataclass
class Turn:
    number: int
    at: str
    host: str
    energy: str
    text: str
    src: float | None = None
    time: float | None = None
    interject: bool = False
    kind: str = ""


@dataclass
class Line:
    turn: Turn
    clip: str
    start: float
    length: float
    display: str
    spoken: str
    mentions: list[tuple[str, str]] = field(default_factory=list)

    @property
    def end(self) -> float:
        return self.start + self.length


@dataclass
class Issue:
    level: str       # error | warning
    where: str
    message: str

    def __str__(self) -> str:
        return f"{self.level}: {self.where}: {self.message}"


def script_path(match: Match, language: str | None = None) -> Path:
    name = "script.yaml" if language in (None, match.language) else f"script.{language}.yaml"
    return match.root / name


def load_script(path: Path) -> list[Turn]:
    if not path.is_file():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    data = data.get("dialogue", []) if isinstance(data, dict) else data
    turns = []
    for n, raw in enumerate(data, 1):
        if not isinstance(raw, dict) or not raw.get("at") or not str(raw.get("text") or "").strip():
            raise ConfigError(f"{path.name} line {n}: needs at (segment id) and text")
        extra = set(raw) - {"at", "host", "energy", "text", "src", "time", "after", "interject", "kind"}
        if extra:
            raise ConfigError(f"{path.name} line {n}: unknown key(s) {', '.join(sorted(extra))}")
        if raw.get("after") not in (None, "previous"):
            raise ConfigError(f"{path.name} line {n}: after can only be 'previous'")
        if raw.get("kind") not in (None, "setup", "call", "analysis"):
            raise ConfigError(f"{path.name} line {n}: kind is setup, call or analysis")
        turns.append(Turn(n, str(raw["at"]), str(raw.get("host", "")), str(raw.get("energy", "normal")),
                          " ".join(str(raw["text"]).split()),
                          None if raw.get("src") is None else parse_time(raw["src"]),
                          None if raw.get("time") is None else float(raw["time"]),
                          bool(raw.get("interject")), str(raw.get("kind") or "")))
    return turns


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def estimate(text: str, language: str, energy: str) -> float:
    rate = CHARS_PER_SEC.get(language.split("-")[0], 14.0) * ENERGY.get(energy, 1.12)
    return max(0.5, len(text) / rate + 0.15)


def _interp(keys: list, x: float, a: int, b: int) -> float:
    if x <= keys[0][a]:
        return keys[0][b]
    for left, right in zip(keys, keys[1:]):
        if x <= right[a]:
            span = right[a] - left[a]
            return right[b] if not span else left[b] + (right[b] - left[b]) * (x - left[a]) / span
    return keys[-1][b]


class Context:
    """Where each segment sits in the game, so a line can be checked against what is on screen."""

    def __init__(self, match: Match, ledger: Ledger, rundown: dict, rules: dict, language: str):
        self.match, self.ledger, self.rules, self.language = match, ledger, rules, language
        self.ui = language_pack(language)["ui"]
        self.segments = {s["id"]: s for s in rundown["segments"]}
        self.events = {e.id: e for e in ledger.events}
        self.order = [s["id"] for s in rundown["segments"]]
        clock, self.clock = 0.0, {}
        for s in rundown["segments"]:
            if s.get("time"):
                clock = s["time"][-1][1]
            summary = s["id"] in ("final", "moments", "performers", "signoff")
            self.clock[s["id"]] = math.inf if summary else 0.0 if s.get("card") in PREGAME else clock

    def source_time(self, sid: str, local: float) -> float:
        keys = self.segments[sid].get("time")
        return _interp(keys, local, 0, 1) if keys else self.clock[sid]

    def local_time(self, sid: str, source: float) -> float:
        keys = self.segments[sid].get("time")
        if not keys or not keys[0][1] <= source <= keys[-1][1]:
            raise ConfigError(f"segment {sid!r} does not show source second {source}")
        return _interp(keys, source, 1, 0)

    def state(self, sid: str, local: float) -> dict:
        """The score on screen (or, on a card, the score at that point of the game)."""
        segment = self.segments[sid]
        board = segment.get("board")
        if board:
            now = self.source_time(sid, local)
            state = board[0][1]
            for when, value in board[1:]:
                if now >= when - 1e-6:
                    state = value
            return state
        when = self.clock[sid]
        done = [e for e in self.ledger.events if e.peak <= when]
        if when == math.inf:
            return self.ledger.final.as_dict()
        if done:
            return done[-1].after.as_dict()
        return (self.ledger.events[0].before if self.ledger.events else self.ledger.final).as_dict()


def resolve(turn: Turn, ctx: Context, state: dict) -> tuple[str, str, list[tuple[str, str]], list[str]]:
    """(display text, spoken text, players mentioned, errors)."""
    errors: list[str] = []
    mentions: list[tuple[str, str]] = []
    shown, said, last = [], [], 0
    for m in PLACEHOLDER.finditer(turn.text):
        key = m.group(1).strip()
        display = spoken = m.group(0)
        player = re.fullmatch(r"(host|guest)#(\d{1,3})", key)
        if player:
            side, number = player.groups()
            p = ctx.match.teams[side].roster.get(number)
            if not p:
                errors.append(f"{{{key}}}: no #{number} on the {side} roster")
            else:
                mentions.append((side, number))
                fallback = ctx.ui["number"].format(n=number)
                display, spoken = p.name or fallback, p.say or p.name or fallback
        elif key in SIDES:
            display = spoken = ctx.match.teams[key].name
        elif key == "score":
            a, b = state["score"]["host"], state["score"]["guest"]
            if a == b:
                display = spoken = ctx.ui["score_tied"].format(a=a)
            else:
                display = spoken = ctx.ui["score_join"].format(a=max(a, b), b=min(a, b))
        else:
            errors.append(f"unknown placeholder {{{key}}}; use {{host#7}}, {{guest}}, {{score}}")
        shown += [turn.text[last:m.start()], display]
        said += [turn.text[last:m.start()], spoken]
        last = m.end()
    display = "".join(shown) + turn.text[last:]
    spoken = "".join(said) + turn.text[last:]
    for side, team in ctx.match.teams.items():           # literal names count as mentions too
        for p in team.roster.values():
            if not p.name:
                continue
            parts = [p.name] + [x for x in p.name.split() if len(x) > 2]
            if any(re.search(rf"(?<!\w){re.escape(x)}(?!\w)", display) for x in parts):
                if (side, p.number) not in mentions:
                    mentions.append((side, p.number))
                if p.say:
                    spoken = re.sub(rf"(?<!\w){re.escape(p.name)}(?!\w)", p.say, spoken)
    return display, spoken, mentions, errors


def schedule(match: Match, turns: list[Turn], ctx: Context, *, measured: dict[str, float] | None = None,
             vo_offset: float = 0.3) -> tuple[list[Line], list[Issue]]:
    """Place every line. `measured` maps clip id to synthesised speech length."""
    hosts = [h["id"] for h in match.hosts]
    lines: list[Line] = []
    issues: list[Issue] = []
    counts: dict[str, int] = {}
    cursor: dict[str, float] = {}
    for turn in turns:
        where = f"line {turn.number} ({turn.at})"
        if turn.at not in ctx.segments:
            issues.append(Issue("error", where, f"no segment {turn.at!r}; segments: {', '.join(ctx.order)}"))
            continue
        turn.host = turn.host or hosts[0]
        if turn.host not in hosts or turn.energy not in ENERGY:
            issues.append(Issue("error", where, f"host must be one of {', '.join(hosts)}; energy {', '.join(ENERGY)}"))
            continue
        previous = cursor.get(turn.at)
        try:
            if turn.src is not None:
                start = ctx.local_time(turn.at, turn.src)
            elif turn.time is not None:
                start = turn.time
            else:
                start = vo_offset if previous is None else previous + GAP
        except ConfigError as exc:
            issues.append(Issue("error", where, str(exc)))
            continue
        display, spoken, mentions, errors = resolve(turn, ctx, ctx.state(turn.at, start))
        issues += [Issue("error", where, e) for e in errors]
        counts[turn.at] = counts.get(turn.at, 0) + 1
        clip = f"{turn.at}.{counts[turn.at]}"
        length = (measured or {}).get(clip) or estimate(spoken, ctx.language, turn.energy)
        if start < 0:
            issues.append(Issue("error", where, "starts before its segment"))
        if previous is not None and start < previous - 0.02 and not turn.interject:
            issues.append(Issue("error", where, f"overlaps the line before it by {previous - start:.1f}s "
                                "(mark interject: true if that is intended)"))
        cursor[turn.at] = max(previous or 0.0, start + length)
        lines.append(Line(turn, clip, round(max(0.0, start), 3), length, display, spoken, mentions))
    return lines, issues


def _allowed_pairs(ctx: Context, line: Line) -> set[tuple[int, int]]:
    state = ctx.state(line.turn.at, line.start)
    now = ctx.source_time(line.turn.at, line.start)
    pairs = [(state["score"]["host"], state["score"]["guest"])]
    if "sets" in ctx.rules:
        pairs.append((state["sets"]["host"], state["sets"]["guest"]))
    for p in ctx.ledger.period_scores:
        if p["period"] < state["period"] or now == math.inf:
            pairs.append((p["host"], p["guest"]))
    final = ctx.match.get("final_score", None)
    if now == math.inf and final:
        pairs.append((final["host"], final["guest"]))
    background = " ".join(str(x) for x in [*(ctx.match.get("notes", []) or []), ctx.match.get("title")])
    pairs += [(int(a), int(b)) for a, b in SCORE.findall(background)]
    return {q for a, b in pairs for q in ((a, b), (b, a))}


def _known_words(ctx: Context) -> set[str]:
    m = ctx.match
    text = [m.get("title"), m.get("competition"), m.venue, m.city, *(m.get("notes", []) or []),
            *(m.get("vocabulary", []) or []), *(h.get("name", "") for h in m.hosts)]
    for team in m.teams.values():
        text += [team.name, team.short, team.origin]
        text += [v for p in team.roster.values() for v in (p.name, p.say)]
    words = {w.casefold() for value in text for w in re.findall(r"[^\W\d_]+", str(value or ""))}
    return words | MONTHS


def _check_names(ctx: Context, line: Line, known: set[str]) -> list[Issue]:
    where = f"line {line.turn.number} ({line.turn.at})"
    issues = []
    for m in re.finditer(r"[^\W\d_]+(?:['’][^\W\d_]+)?", line.display):
        word = m.group(0)
        stem = re.split(r"['’]", word)[0]
        if not word[0].isupper() or (word.isupper() and len(word) <= 3) or stem.casefold() in known or stem == "I":
            continue
        before = line.display[:m.start()].rstrip(" \"'“‘(¿¡")
        opening = not before or before[-1] in ".!?…:;—"
        if opening:
            if ctx.language.startswith("en") and stem.casefold() not in COMMON and word.casefold() not in COMMON:
                issues.append(Issue("warning", where, f"'{word}' is not in the roster, teams or notes; if it is a name, "
                                    "it must come from match.yaml"))
        else:
            issues.append(Issue("error", where, f"name '{word}' is not in the roster, teams, venue or notes "
                                "(add real facts to match.yaml notes or vocabulary)"))
    return issues


def lint(ctx: Context, lines: list[Line]) -> list[Issue]:
    issues: list[Issue] = []
    known = _known_words(ctx)
    table_words = {}
    for key in STAT_KEYS:
        label = str(ctx.ui.get(key, key)).casefold()
        table_words[label] = table_words[label.removesuffix("s")] = key
    stat = re.compile(r"(?<![\d.])(\d+)\s+(" + "|".join(sorted(map(re.escape, table_words), key=len, reverse=True)) + r")(?!\w)", re.I)
    seen: dict[str, int] = {}
    openings: dict[str, int] = {}
    for line in lines:
        turn, segment = line.turn, ctx.segments[line.turn.at]
        where = f"line {turn.number} ({turn.at})"

        def error(message: str) -> None:
            issues.append(Issue("error", where, message))

        event = ctx.events.get(segment.get("event", ""))
        # --- nothing is announced before it happens
        if event and segment["type"] == "live" and line.start < segment["peak"] - 0.05:
            if turn.kind == "call":
                error(f"calls the result at {line.start:.1f}s but the play is decided at {segment['peak']:.1f}s")
            plain = re.sub(r"\b(set|match|game) point\b", "", line.display, flags=re.I)
            words = [w for w in ctx.rules.get("outcome_words", []) if re.search(rf"\b{re.escape(w)}\b", plain, re.I)]
            if words:
                error(f"'{words[0]}' gives away the outcome before it is on screen; anchor it with src: {event.peak:g}")
        # --- the window
        if segment["type"] == "live":
            following = ctx.order.index(turn.at) + 1
            wipe = 0.0
            if following < len(ctx.order):
                wipe = float(ctx.segments[ctx.order[following]].get("transition", {}).get("duration", 0)) / 2 \
                    if ctx.segments[ctx.order[following]].get("transition", {}).get("type") != "cut" else 0.0
            limit = segment["duration"] - (wipe if turn.energy == "peak" else 0.0)
            if line.end > limit + 0.002:
                error(f"is {line.end - limit:.1f}s too long for its window; shorten it or move it to the replay")
        # --- only players the ledger identifies on this play
        if event:
            for side, number in line.mentions:
                if (side, number) not in event.named:
                    error(f"names {side} #{number} but the ledger does not identify that player on this play")
        for number in re.findall(r"(?:\bnumber|#|\bnuméro|\bnúmero)\s*(\d{1,3})", line.display, re.I):
            matches = [(s, number) for s in SIDES if number in ctx.match.teams[s].roster]
            if not matches:
                error(f"number {number} is not on either roster")
            elif event and not set(matches) & set(event.named):
                error(f"number {number} is not identified on this play")
        # --- scores and statistics agree with the ledger
        allowed = _allowed_pairs(ctx, line)
        pairs = [(int(a), int(b)) for a, b in SCORE.findall(line.display)]
        pairs += [(int(a), int(a)) for a in TIED.findall(line.display)]
        state = ctx.state(turn.at, line.start)["score"]
        for pair in pairs:
            if pair not in allowed:
                error(f"score {pair[0]}-{pair[1]} disagrees with the ledger ({state['host']}-{state['guest']} here)")
        now = ctx.source_time(turn.at, line.start)
        counts = stats(ctx.ledger, upto=now)
        teams = [s for s in SIDES if ctx.match.teams[s].name in line.display or ctx.match.teams[s].short in line.display]
        for value, word in stat.findall(line.display):
            key = table_words[word.casefold()]
            rows = [(s, n) for s, n in line.mentions] or [(s, "") for s in teams] or list(counts)
            possible = {counts.get(row, {}).get(key, 0) for row in rows}
            if "sets" in ctx.rules:
                possible |= {ctx.rules["sets"]["points"], ctx.rules["sets"]["deciding_points"]}
            if int(value) not in possible:
                error(f"'{value} {word}' does not match the logged count ({', '.join(map(str, sorted(possible))) or 0})")
        # --- names and pronouns
        if ctx.language.split("-")[0] in ("en", "es", "fr"):
            issues += _check_names(ctx, line, known)
        if ctx.language.startswith("en") and (found := PRONOUN.search(line.display)):
            declared = [ctx.match.teams[s].roster[n].pronouns for s, n in line.mentions]
            if not declared or not all(declared):
                error(f"'{found.group(0)}': no pronouns are recorded for this player; use the name, number or 'they'")
        # --- variety
        key = line.display.casefold()
        seen[key] = seen.get(key, 0) + 1
        if seen[key] == 2:
            issues.append(Issue("warning", where, "repeats an earlier line word for word"))
        start = " ".join(key.split()[:3])
        openings[start] = openings.get(start, 0) + 1
        if openings[start] == 3:
            issues.append(Issue("warning", where, f"third line that opens with '{start}'"))
    return issues
