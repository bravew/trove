"""Turn the confirmed ledger into an ordered broadcast: cards, rallies, replays and the summary."""
from __future__ import annotations

from playbreak.config import ConfigError, deep_merge

from .assets import usable
from .ledger import Event, Ledger, State, stats
from .match import MODES, SIDES, Match
from .project import language_pack, load_theme

LEAD = TAIL = 0.5            # spare footage so a transition never covers the play
PIECE = 30.0                 # longest uninterrupted segment in `full` mode
HIGHLIGHT_SECONDS = 270.0


class _Builder:
    def __init__(self, match: Match, rules: dict, ledger: Ledger, mode: str, fps: float, duration: float):
        self.match, self.rules, self.ledger = match, rules, ledger
        self.mode, self.fps, self.duration = mode, fps, duration
        self.ui = language_pack(match.language)["ui"]
        self.assets = usable(match)
        self.segments: list[dict] = []
        self.kinds: list[str] = []       # parallel to segments: card kind, "live" or "replay"
        self.events: list[Event | None] = []
        self.frame_card = ledger.events[0].start if ledger.events else 0.0

    # ------------------------------------------------------------ small helpers
    def snap(self, t: float) -> float:
        return round(min(max(t, 0.0), self.duration - 1 / self.fps) * self.fps) / self.fps

    def label(self, number: int) -> str:
        regular = self.rules.get("periods")
        if regular and number > regular:
            return self.ui["overtime"] + (str(number - regular) if number - regular > 1 else "")
        return self.ui[f"period_{self.rules['period_name']}"].format(n=number)

    def player(self, side: str, number: str) -> str:
        p = self.match.teams[side].roster[number]
        return f"#{number} {p.name}".strip()

    def add(self, kind: str, segment: dict, event: Event | None = None) -> None:
        self.segments.append(segment)
        self.kinds.append(kind)
        self.events.append(event)

    def card(self, sid: str, kind: str, seconds: float, slot: str | None = None, **data) -> None:
        segment = {"id": sid, "type": "card", "card": kind, "duration": seconds, **data}
        self.decorate(segment, slot)
        self.add(kind, segment)

    def decorate(self, segment: dict, slot: str | None) -> None:
        if slot and slot in self.assets:
            segment["asset"] = slot
            if slot == "venue_shot" and self.assets[slot]["generated"]:
                segment["illustration"] = True
        else:
            segment["background"] = round(self.frame_card, 3)

    # ------------------------------------------------------------ opening
    def opening(self) -> None:
        m = self.match
        eyebrow = " · ".join(str(x) for x in (m.get("competition"), m.get("date")) if x)
        title = m.get("title") or f"{m.teams['host'].name} {self.ui['vs']} {m.teams['guest'].name}"
        self.card("intro", "intro", 4.0, "intro_background", title=str(title), eyebrow=eyebrow, subtitle=m.place)
        if "venue_shot" in self.assets and m.place:
            self.card("venue", "venue", 3.5, "venue_shot", title=m.venue or m.city, subtitle=m.city if m.venue else "")
        self.card("matchup", "matchup", 4.0, "matchup_background")
        players = {side: [{"number": p.number, "name": p.name, "position": p.position}
                          for p in team.roster.values()][:14] for side, team in m.teams.items()}
        if self.mode != "highlights" and any(players.values()):
            self.card("lineup", "lineup", 8.0, "lineup_background", players=players)

    # ------------------------------------------------------------ rallies
    def overlays(self, e: Event, start: float, length: float) -> list[dict]:
        out, peak = [], e.peak - start
        pressure = e.match_point or e.set_point
        if pressure and min(peak - 0.3, 3.4) > 1.2:
            out.append({"type": "banner", "text": self.ui["match_point" if e.match_point else "set_point"],
                        "sub": self.match.teams[pressure].name, "color": self.match.teams[pressure].color,
                        "at": 0.4, "until": round(min(peak - 0.3, 3.4), 3), "y": 820})
        if e.points and peak + 0.25 < length - 0.4:
            team = self.match.teams[e.to]
            if e.ends_period and "sets" in self.rules:
                text, sub = self.ui["set_team"].format(team=team.short), team.name
            elif e.player and e.to == e.team:
                text, sub = self.player(e.team, e.player), f"{self.ui.get(e.type, e.type)} · {team.name}"
            else:
                text, sub = self.ui["point_team"].format(team=team.short), self.ui.get(e.type, "")
            out.append({"type": "lower_third", "text": text, "sub": sub, "color": team.color,
                        "at": round(peak + 0.25, 3), "box": [40, 880]})
        return out

    def live(self, e: Event, start: float, end: float, sid: str | None = None) -> None:
        length = round(end - start, 3)
        board = [[0, e.before.as_dict()]]
        if e.points:
            board.append([round(e.peak, 3), e.after.as_dict()])
        segment = {"id": sid or e.id, "type": "live", "duration": length,
                   "time": [[0, round(start, 3)], [length, round(end, 3)]], "board": board, "event": e.id,
                   "peak": round(e.peak - start, 3), "overlays": self.overlays(e, start, length)}
        self.add("live", segment, e)

    def replay(self, e: Event, start: float, end: float) -> None:
        a, b = self.snap(max(start, e.peak - 2.5)), self.snap(min(end, e.peak + 1.2))
        if b - a < 0.8:
            return
        speed = 0.4 if e.highlight >= 3 else 0.55
        length = round(round((b - a) / speed * self.fps) / self.fps, 3)
        peak = (e.peak - a) / speed
        segment = {"id": f"{e.id}.replay", "type": "footage", "tag": "slomo", "duration": length, "speed": speed,
                   "time": [[0, round(a, 3)], [length, round(b, 3)]], "board": [[0, e.after.as_dict()]],
                   "event": e.id, "peak": round(peak, 3), "overlays": []}
        if e.focus:
            segment["view"] = [[0, [960, 540, 1]], [round(min(1.2, length * 0.4), 3), [*e.focus, 1.8]]]
            if e.highlight >= 3 and peak - 0.4 < length - 0.2:
                segment["overlays"].append({"type": "spotlight", "target": list(e.focus), "radius": 280,
                                            "at": round(max(0.0, peak - 0.4), 3),
                                            "until": round(min(length, peak + 1.1), 3)})
        if e.player:
            team = self.match.teams[e.team]
            segment["overlays"].append({"type": "lower_third", "text": self.player(e.team, e.player),
                                        "sub": team.name, "color": team.color, "at": 0.7, "box": [40, 880]})
        self.add("replay", segment, e)

    def recap(self, e: Event, index: int) -> None:
        periods = self.periods(upto=e.after.period)
        score = e.after.sets if "sets" in self.rules else e.after.score
        self.card(f"recap{index}", "recap", 5.0, "recap_background",
                  title=self.ui[f"period_end_{self.rules['period_name']}"].format(n=e.after.period),
                  result=dict(score), periods=periods, board_text=f"{score['host']}–{score['guest']}")

    def periods(self, upto: int | None = None) -> list[dict]:
        return [{"label": self.label(p["period"]), "host": p["host"], "guest": p["guest"]}
                for p in self.ledger.period_scores if upto is None or p["period"] <= upto]

    def replays(self, events: list[Event]) -> set[str]:
        chosen, previous = set(), False
        for e in events:
            previous = e.highlight >= 3 or (e.highlight == 2 and not previous)
            if previous:
                chosen.add(e.id)
        return chosen

    def selection(self) -> list[Event]:
        if self.mode != "highlights":
            return self.ledger.events
        ranked = sorted((e for e in self.ledger.events if e.highlight >= 2), key=lambda e: (-e.highlight, e.start))
        ranked = ranked or sorted(self.ledger.events, key=lambda e: (-e.highlight, -e.points, e.start))[:8]
        picked, used = [], 0.0
        for e in ranked:
            cost = e.end - e.start + LEAD + TAIL + (9.0 if e.highlight >= 2 else 0.0)
            if picked and used + cost > HIGHLIGHT_SECONDS:
                continue
            picked.append(e)
            used += cost
        return sorted(picked, key=lambda e: e.start)

    def body(self) -> None:
        events = self.selection()
        replays = self.replays(events)
        cursor, recaps = 0.0, 0
        for i, e in enumerate(events):
            following = events[i + 1].start if i + 1 < len(events) else self.duration
            if self.mode == "full":
                start, end = cursor, self.snap(e.end)
                lead = self.snap(e.start - LEAD)
                n = 0
                while lead - start > 1.0:                   # stoppages and dead time, in cacheable pieces
                    n += 1
                    stop = self.snap(min(lead, start + PIECE))
                    stop = lead if lead - stop <= 1.0 else stop
                    self.add("live", {"id": f"{e.id}-before{n}", "type": "live", "duration": round(stop - start, 3),
                                      "time": [[0, round(start, 3)], [round(stop - start, 3), round(stop, 3)]],
                                      "board": [[0, e.before.as_dict()]]})
                    start = stop
            else:
                start = self.snap(max(cursor, e.start - LEAD))
                end = self.snap(min(max(following, e.end), e.end + TAIL))
            if end - start < 0.5:
                raise ConfigError(f"{e.id}: leaves no footage; check its src times against its neighbours")
            self.live(e, start, end)
            if e.id in replays:
                self.replay(e, start, end)
            cursor = end
            last = i == len(events) - 1
            if self.mode != "highlights" and e.ends_period and not last:     # the final board covers the last one
                recaps += 1
                self.recap(e, recaps)
        if self.mode == "full":
            n = 0
            while self.duration - cursor > 1.0:
                n += 1
                stop = self.snap(min(self.duration, cursor + PIECE))
                self.add("live", {"id": f"after{n}", "type": "live", "duration": round(stop - cursor, 3),
                                  "time": [[0, round(cursor, 3)], [round(stop - cursor, 3), round(stop, 3)]],
                                  "board": [[0, self.ledger.final.as_dict()]]})
                cursor = stop

    # ------------------------------------------------------------ summary
    def summary(self) -> None:
        ledger, m = self.ledger, self.match
        sets = "sets" in self.rules
        stated = m.get("final_score", None)
        complete = bool(stated or ledger.decided)
        unfinished_set = sets and not complete
        result = dict(stated or (ledger.final.score if unfinished_set else ledger.final.sets if sets else ledger.final.score))
        self.card("final", "final", 7.0, "final_background",
                  title=self.ui["final" if complete else "final_partial"], result=result, periods=self.periods(),
                  subtitle=(self.label(ledger.final.period) + " · " if unfinished_set else "")
                           + (self.ui["from_logged"] if ledger.partial else ""))
        top = sorted((e for e in ledger.events if e.points and e.highlight >= 2),
                     key=lambda e: (-e.highlight, e.start))[:4]
        moments = []
        for e in sorted(top, key=lambda e: e.start):
            who = self.player(e.team, e.player) if e.player else m.teams[e.team].name
            moments.append({"title": f"{self.label(e.before.period)}  ·  {e.after.score['host']}–{e.after.score['guest']}",
                            "text": f"{who} — {self.ui.get(e.type, e.type)}", "color": m.teams[e.to].color})
        if moments:
            segment = {"id": "moments", "type": "keys", "duration": 6.0, "title": self.ui["key_moments"], "items": moments}
            self.decorate(segment, "final_background")
            self.add("keys", segment)
        performers = self.performers()
        if performers:
            segment = {"id": "performers", "type": "keys", "duration": 6.0, "items": performers,
                       "title": self.ui["top_performers"] + (f"  ·  {self.ui['from_logged']}" if ledger.partial else "")}
            self.decorate(segment, "final_background")
            self.add("keys", segment)
        signoff = {"id": "signoff", "type": "outro", "duration": 4.0, "title": self.ui["thanks"],
                   "eyebrow": str(m.get("title") or ""), "subtitle": m.place}
        self.decorate(signoff, "final_background")
        self.add("outro", signoff)

    def performers(self) -> list[dict]:
        table = stats(self.ledger)
        items = []
        for side in SIDES:
            named = sorted(((number, row) for (s, number), row in table.items() if s == side and number),
                           key=lambda x: (-x[1]["points"], -sum(x[1].values()), int(x[0])))[:2]
            for number, row in named:
                detail = "  ·  ".join(f"{v} {self.ui.get(k, k)}" for k, v in row.items() if v)
                if detail:
                    items.append({"title": self.player(side, number), "text": f"{self.match.teams[side].short}  ·  {detail}",
                                  "color": self.match.teams[side].color})
        return items

    # ------------------------------------------------------------ transitions
    def transitions(self, theme: dict) -> None:
        table = deep_merge(theme.get("transitions", {}), self.match.get("transitions", {}) or {})
        for i in range(1, len(self.segments)):
            before, now = self.kinds[i - 1], self.kinds[i]
            if now == "replay":
                name = "replay_in"
            elif before == "replay" and now == "live":
                name = "replay_out"
            elif now == "recap":
                name = "period"
            elif now == "final":
                name = "closing"
            elif before == "intro":
                name = "opening"
            elif before == "live" and now == "live":
                name = "scene" if self.mode == "highlights" else "rally"
            else:
                name = "scene"
            cfg = dict(table.get(name) or {"type": "cut"})
            event = self.events[i]
            if cfg.get("mark") == "play":
                cfg["mark"] = event.team if event and event.team else "game"
            if label := cfg.pop("label_key", None):
                cfg["label"] = self.ui.get(label) or {"replay": "REPLAY"}.get(label, label)
            if name == "period":
                cfg["score"] = self.segments[i].get("board_text", "")
            if name == "opening" and self.match.get("title"):
                cfg["title"] = str(self.match.get("title"))
            self.segments[i]["transition"] = cfg
        for i in range(1, len(self.segments)):      # never wipe over the moment itself
            half = float(self.segments[i]["transition"].get("duration", 0)) / 2
            prev, cur = self.segments[i - 1], self.segments[i]
            if ("peak" in cur and cur["peak"] < half) or ("peak" in prev and prev["duration"] - prev["peak"] < half):
                cur["transition"] = {"type": "cut"}


def build_rundown(match: Match, rules: dict, ledger: Ledger, *, duration: float, fps: float = 30,
                  mode: str | None = None, allow_unconfirmed: bool = False) -> dict:
    mode = mode or match.mode
    if mode not in MODES:
        raise ConfigError(f"mode: choose {', '.join(MODES)}")
    if not ledger.events:
        raise ConfigError("events.yaml has no plays")
    if ledger.conflicts:
        raise ConfigError("the ledger disagrees with itself:\n  " + "\n  ".join(ledger.conflicts))
    if ledger.unconfirmed and not allow_unconfirmed:
        raise ConfigError(f"{len(ledger.unconfirmed)} play(s) are unconfirmed ({', '.join(ledger.unconfirmed[:8])}); "
                          "check the score with the user and set confirmed: true (--allow-unconfirmed for a preview)")
    builder = _Builder(match, rules, ledger, mode, fps, duration)
    builder.opening()
    builder.body()
    builder.summary()
    theme_name = str(match.get("theme") or "live-broadcast")
    theme = deep_merge(load_theme(theme_name, match.root), match.get("theme_overrides", {}) or {})
    builder.transitions(theme)

    def relative(path):
        return str(path.relative_to(match.root)) if path else None

    assets = builder.assets
    teams = {}
    for side, team in match.teams.items():
        emblem = assets.get(f"emblem_{side}")
        teams[side] = {"name": team.name, "short": team.short, "color": team.color, "from": team.origin,
                       "logo": relative(team.logo) or (emblem["file"] if emblem else None)}
    return {
        "source": str(match.source), "sport": rules["profile"], "theme": theme_name,
        "theme_overrides": match.get("theme_overrides", {}) or {}, "language": match.language,
        "teams": teams,
        "broadcast": {"teams": teams, "logo": relative(match.logo), "title": str(match.get("title") or ""),
                      "period_name": rules["period_name"], "periods": rules.get("periods"), "assets": assets},
        "output": {"fps": fps}, "mode": mode, "segments": builder.segments,
    }
