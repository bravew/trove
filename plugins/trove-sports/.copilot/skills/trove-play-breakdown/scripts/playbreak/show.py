"""Programme identity for long-form broadcast coaching: teams, logos, roster and event details,
and the animated cards and transitions that present them.

Everything here is optional. A job without `teams`, `event` or logos still renders each card
from its chapter text, so a programme never depends on branding being supplied.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import cv2
import numpy as np
from PIL import Image

from .config import ConfigError, Project
from .layout import Box, Color, Point, Sheet, _font

if TYPE_CHECKING:
    from .portrait import Frame
    from .views import Composer

# Full-frame graphic chapters drawn over a softened, darkened copy of the footage.
GRAPHIC = ("title", "roster", "player", "close")
PRESENTATIONS = ("footage", "analysis", "split", *GRAPHIC)
LOGO_TYPES = (".png", ".jpg", ".jpeg", ".webp")
STINGER_SECONDS = 0.55  # Half the wipe; it fully covers the picture at the chapter boundary.
_TEAM_KEYS = ("name", "short", "color", "logo", "roster")
_MEMBER_KEYS = ("number", "position", "subject")
_EVENT_KEYS = ("name", "venue", "date")


@dataclass(frozen=True, eq=False)
class Member:
    number: str
    position: str
    subject: str | None


@dataclass(frozen=True, eq=False)
class Team:
    side: str
    name: str
    short: str
    color: Color | None
    logo: np.ndarray | None  # RGBA, uint8.
    roster: tuple[Member, ...] = ()


@dataclass(frozen=True, eq=False)
class Programme:
    teams: dict[str, Team] = field(default_factory=dict)
    event: tuple[str, ...] = ()  # Name, venue and date, in that order; missing parts dropped.

    def team(self, side: str) -> Team | None:
        return self.teams.get(side)


def _text(value: object, where: str) -> str:
    if not isinstance(value, (str, int)) or not str(value).strip():
        raise ConfigError(f"{where} must be nonempty text")
    return str(value).strip()


def _logo(proj: Project, value: object, where: str) -> np.ndarray:
    path = Path(_text(value, where)).expanduser()
    path = path if path.is_absolute() else proj.path(path)
    if path.suffix.lower() not in LOGO_TYPES or not path.is_file():
        raise ConfigError(f"{where} must be an existing {', '.join(LOGO_TYPES)} image")
    try:
        with Image.open(path) as image:
            if max(image.size) > 8192:
                raise ConfigError(f"{where} is larger than 8192 px")
            return np.asarray(image.convert("RGBA")).copy()
    except OSError as exc:
        raise ConfigError(f"{where} could not be read as an image: {exc}") from exc


def _roster(value: object, where: str) -> tuple[Member, ...]:
    if not isinstance(value, list):
        raise ConfigError(f"{where} must be a list of players")
    members = []
    for i, entry in enumerate(value):
        key = f"{where}[{i}]"
        if not isinstance(entry, dict):
            raise ConfigError(f"{key} must be a mapping with a number")
        if "name" in entry:
            raise ConfigError(f"{key}.name: the roster shows numbers and positions; only the focus "
                              "player is named, through subject, portrait.focus and portrait.names")
        extra = sorted(set(entry) - set(_MEMBER_KEYS))
        if extra:
            raise ConfigError(f"{key}.{extra[0]} is not a roster field; use {', '.join(_MEMBER_KEYS)}")
        number = _text(entry.get("number"), f"{key}.number")
        if len(number) > 3:
            raise ConfigError(f"{key}.number must be a jersey of up to 3 characters")
        position = _text(entry["position"], f"{key}.position") if "position" in entry else ""
        subject = _text(entry["subject"], f"{key}.subject") if "subject" in entry else None
        members.append(Member(number, position, subject))
    if len({m.number for m in members}) != len(members):
        raise ConfigError(f"{where} lists a jersey number twice")
    return tuple(members)


def load(proj: Project) -> Programme:
    """Validate and load `teams` and `event`. Logos are read once, here."""
    raw = proj.spec.get("teams") or {}
    if not isinstance(raw, dict):
        raise ConfigError("teams must map home and away to team details")
    teams: dict[str, Team] = {}
    for side, spec in raw.items():
        where = f"teams.{side}"
        if side not in ("home", "away"):
            raise ConfigError(f"{where}: teams are home or away")
        if not isinstance(spec, dict):
            raise ConfigError(f"{where} must be a mapping with a name")
        extra = sorted(set(spec) - set(_TEAM_KEYS))
        if extra:
            raise ConfigError(f"{where}.{extra[0]} is not a team field; use {', '.join(_TEAM_KEYS)}")
        name = _text(spec.get("name"), f"{where}.name")
        try:
            color = proj.color(spec["color"]) if "color" in spec else None
        except (ValueError, TypeError, KeyError) as exc:
            raise ConfigError(f"{where}.color must be a colour such as '#1F6FD1'") from exc
        teams[side] = Team(side, name, _text(spec.get("short", name), f"{where}.short"), color,
                           _logo(proj, spec["logo"], f"{where}.logo") if "logo" in spec else None,
                           _roster(spec.get("roster", []), f"{where}.roster"))
    event = proj.spec.get("event") or {}
    if not isinstance(event, dict):
        raise ConfigError("event must be a mapping of name, venue and date")
    extra = sorted(set(event) - set(_EVENT_KEYS))
    if extra:
        raise ConfigError(f"event.{extra[0]} is not an event field; use {', '.join(_EVENT_KEYS)}")
    parts = tuple(_text(event[k], f"event.{k}") for k in _EVENT_KEYS if k in event)
    return Programme(teams, parts)


def requirements(proj: Project, programme: Programme, presentation: str, where: str) -> None:
    """Fail early when a graphic chapter has nothing true to show."""
    if presentation == "roster":
        team = programme.team("home")
        if not team or not team.roster:
            raise ConfigError(f"{where}.presentation roster needs teams.home.roster")
    if presentation == "player" and not proj.portrait.focus:
        raise ConfigError(f"{where}.presentation player needs portrait.focus")


# ------------------------------------------------------------------ motion
def ease(t: float, start: float, duration: float) -> float:
    """Smoothstep from 0 at `start` to 1 after `duration` seconds."""
    u = min(max((t - start) / max(duration, 1e-6), 0.0), 1.0)
    return u * u * (3.0 - 2.0 * u)


def _blend_into(dst: np.ndarray, src: np.ndarray, alpha: float) -> None:
    if alpha >= 0.999:
        dst[:] = src
    else:
        dst[:] = cv2.addWeighted(dst, 1.0 - alpha, src, alpha, 0.0)


def layer(sheet: Sheet, alpha: float, draw: Callable[[Sheet], None], clip: Box | None = None) -> None:
    """Draw shapes and type on a copy, then fade it in; `clip` masks a rising title to its band."""
    if alpha <= 0.003:
        return
    copy = Sheet(sheet.a.copy(), sheet.fonts, sheet.dw, sheet.dh)
    copy.safe = (0, 0, sheet.dw, sheet.dh)
    draw(copy)
    out = np.asarray(copy.finish())
    h, w = sheet.a.shape[:2]
    x0, y0, x1, y1 = (0, 0, w, h) if clip is None else (
        max(0, round(clip[0] * sheet.s)), max(0, round(clip[1] * sheet.s)),
        min(w, round(clip[2] * sheet.s)), min(h, round(clip[3] * sheet.s)))
    if x1 > x0 and y1 > y0:
        _blend_into(sheet.a[y0:y1, x0:x1], out[y0:y1, x0:x1], alpha)


def text_width(sheet: Sheet, text: str, size: float, role: str = "headline") -> float:
    font = _font(sheet.fonts.get(role) or sheet.fonts.get("display"), max(1, round(size * sheet.s)))
    return font.getlength(text) / sheet.s


class Show:
    """Programme cards, the team bug and chapter stingers for one composer."""

    def __init__(self, composer: Composer) -> None:
        self.c = composer
        self.programme = load(composer.proj)
        self._logos: dict[tuple[int, int, int], np.ndarray] = {}
        fps = float(composer.plan[0].fps) if composer.plan else 30.0
        self.fps = fps
        self.stinger_frames = max(2, round(STINGER_SECONDS * fps))
        spans: dict[int, list[int]] = {}
        for f in composer.plan:
            spans.setdefault(f.segment.index, [f.index, f.index])[1] = f.index
        self.spans = spans
        order = sorted(spans, key=lambda k: spans[k][0])
        self.first, self.last = (order[0], order[-1]) if order else (None, None)

    # -------------------------------------------------------------- colours
    @property
    def home(self) -> Team | None:
        return self.programme.team("home")

    @property
    def away(self) -> Team | None:
        return self.programme.team("away")

    def color(self, side: str) -> Color:
        team = self.programme.team(side)
        return team.color if team and team.color else self.c.pal[side]

    def label(self, text: str) -> str:
        return text.upper() if self.c.style.get("label_case", "upper") == "upper" else text

    # -------------------------------------------------------------- pieces
    def logo(self, sheet: Sheet, team: Team | None, center: Point, size: float, alpha: float = 1.0) -> None:
        """The team logo, or a monogram disc in the team colour when no logo was supplied."""
        if alpha <= 0.003 or size <= 1:
            return
        if team is None or team.logo is None:
            color = team.color if team and team.color else self.c.pal["home"]
            sheet.disc_alpha(center, size * 0.46, color, alpha, self.c.colors["text"], 2.5)
            initials = "".join(w[0] for w in (team.short if team else "").split()[:3]) or "•"
            layer(sheet, alpha, lambda s: s.note("monogram", initials.upper(), [(center[0], center[1] - size * 0.2)],
                                                 round(size * 0.32), size, self.c.colors["text"], role="display",
                                                 align="center", minimum=10, critical=False))
            return
        s = sheet.s
        w = h = max(1, round(size * s))
        key = (id(team.logo), w, h)
        if key not in self._logos:
            if len(self._logos) > 24:
                self._logos.clear()
            src = team.logo
            mode = cv2.INTER_AREA if src.shape[1] > w else cv2.INTER_CUBIC
            # Fit inside the square, keeping the logo's own aspect ratio.
            k = min(w / src.shape[1], h / src.shape[0])
            fit = cv2.resize(src, (max(1, round(src.shape[1] * k)), max(1, round(src.shape[0] * k))),
                             interpolation=mode)
            self._logos[key] = fit
        img = self._logos[key]
        ih, iw = img.shape[:2]
        x0, y0 = round(center[0] * s - iw / 2), round(center[1] * s - ih / 2)
        H, W = sheet.a.shape[:2]
        cx0, cy0, cx1, cy1 = max(0, x0), max(0, y0), min(W, x0 + iw), min(H, y0 + ih)
        if cx1 <= cx0 or cy1 <= cy0:
            return
        part = img[cy0 - y0:cy1 - y0, cx0 - x0:cx1 - x0].astype(np.float32)
        a = part[..., 3:4] / 255.0 * alpha
        roi = sheet.a[cy0:cy1, cx0:cx1].astype(np.float32)
        sheet.a[cy0:cy1, cx0:cx1] = np.clip(roi * (1 - a) + part[..., :3] * a + 0.5, 0, 255).astype(np.uint8)

    def glow(self, sheet: Sheet, center: Point, radius: float, color: Color, alpha: float) -> None:
        for r, a in ((1.0, 0.07), (0.8, 0.09), (0.6, 0.11), (0.42, 0.13)):
            sheet.disc_alpha(center, radius * r, color, a * alpha)

    def rise(self, sheet: Sheet, name: str, text: str, center_x: float, y: float, size: int,
             start: float, t: float, color: Color, *, travel: float | None = None, role: str = "display",
             width: float | None = None) -> None:
        """A title that rises into place through a masked band, the way broadcast supers land."""
        k = ease(t, start, 0.6)
        travel = size * 1.1 if travel is None else travel
        band = (0, y - 6, sheet.dw, y + size * 1.45)
        layer(sheet, k, lambda s: s.note(name, text, [(center_x, y + travel * (1 - k))], size,
                                         width or sheet.dw - 200, color, role=role, align="center",
                                         minimum=max(14, size // 2), critical=False), clip=band)

    def fade_text(self, sheet: Sheet, name: str, text: str, at: Point, size: int, alpha: float, color: Color,
                  *, align: str = "center", width: float | None = None, role: str = "headline",
                  fill: Color | None = None, lines: int = 1) -> None:
        layer(sheet, alpha, lambda s: s.note(name, text, [at], size, width or sheet.dw - 200, color, role=role,
                                             align=align, minimum=max(12, size // 2), critical=False, lines=lines,
                                             fill=fill, pad=size * 0.42 if fill else 0, radius=6 if fill else 0,
                                             fill_alpha=0.92))

    def wipe(self, sheet: Sheet, center_x: float, y: float, half: float, k: float) -> None:
        """Divider that opens from the centre in the home and away colours."""
        if k <= 0:
            return
        sheet.rect_alpha((center_x - half * k, y, center_x, y + 5), self.color("home"), k)
        sheet.rect_alpha((center_x, y, center_x + half * k, y + 5), self.color("away"), k)

    # -------------------------------------------------------------- backdrop
    def backdrop(self, sheet: Sheet) -> None:
        """Softened, darkened footage so graphic chapters keep the venue's motion behind them."""
        h, w = sheet.a.shape[:2]
        small = cv2.resize(sheet.a, (max(1, w // 8), max(1, h // 8)), interpolation=cv2.INTER_AREA)
        small = cv2.GaussianBlur(small, (0, 0), 2.2)
        soft = cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
        tint = np.empty_like(soft)
        tint[:] = self.c.pal["pane"]
        sheet.a[:] = cv2.addWeighted(soft, 0.30, tint, 0.70, 0.0)
        sheet.gradient_v((0, 0, sheet.dw, sheet.dh * 0.5), (2, 6, 14), 0.35, 0.0)
        sheet.gradient_v((0, sheet.dh * 0.55, sheet.dw, sheet.dh), (2, 6, 14), 0.0, 0.55)

    # -------------------------------------------------------------- cards
    def card(self, sheet: Sheet, frame: Frame, presentation: str) -> None:
        getattr(self, f"_{presentation}")(sheet, frame, self.c._local(frame))

    def _chapter_text(self, frame: Frame) -> str:
        spec = frame.segment.spec
        return str(spec.get("chapter") or spec["pane"].get("title") or "").strip()

    def _title(self, sheet: Sheet, frame: Frame, t: float) -> None:
        W, H = sheet.dw, sheet.dh
        cx, cy = W / 2, H * 0.37
        text = self.c.colors["text"]
        home, away = self.home, self.away
        a = ease(t, 0.0, 0.5)
        self.glow(sheet, (cx, cy), 360 * a, self.color("home"), a)
        if home and away and home.logo is not None and away.logo is not None:
            k = ease(t, 0.1, 0.7)
            self.logo(sheet, home, (cx - 330 - 220 * (1 - k), cy), 250, k)
            self.logo(sheet, away, (cx + 330 + 220 * (1 - k), cy), 250, k)
            self.fade_text(sheet, "vs", self.label(self.c.ui("vs")), (cx, cy - 50), 76, ease(t, 0.5, 0.4), text,
                           role="display")
        else:
            size = 300 * (1 + 0.5 * (1 - a))
            self.logo(sheet, home, (cx, cy), size, a)
        name = home.name if home else (self._chapter_text(frame) or self.c.ui("play_breakdown"))
        self.rise(sheet, "title_name", self.label(name), cx, cy + 190, 112, 0.35, t, text)
        self.wipe(sheet, cx, cy + 340, 460, ease(t, 0.8, 0.5))
        if away:
            self.fade_text(sheet, "title_away", self.label(f"{self.c.ui('vs')}  {away.name}"), (cx, cy + 362), 50,
                           ease(t, 1.0, 0.5), text)
        chapter = self._chapter_text(frame) if home else ""
        if chapter:
            self.fade_text(sheet, "title_chip", self.label(chapter), (cx, cy + 448), 28, ease(t, 1.6, 0.5),
                           _ink(self.c.pal["focus"]), fill=self.c.pal["focus"])
        if self.programme.event:
            self.fade_text(sheet, "title_event", "  ·  ".join(self.programme.event), (cx, H - 132), 30,
                           ease(t, 2.0, 0.6), self.c.colors["text"], role="text")

    def _roster(self, sheet: Sheet, frame: Frame, t: float) -> None:
        team = self.home
        W, H = sheet.dw, sheet.dh
        text = self.c.colors["text"]
        a = ease(t, 0.0, 0.4)
        self.logo(sheet, team, (151, 125), 110, a)
        self.fade_text(sheet, "roster_team", self.label(team.name), (226, 78), 62, a, text, align="left",
                       role="display", width=W - 420)
        self.fade_text(sheet, "roster_tag", self.label(self.c.ui("roster")), (230, 154), 30, a,
                       self.c.pal["focus"], align="left", width=600)
        members = team.roster
        cols = min(6, len(members))
        rows = math.ceil(len(members) / cols)
        gap = 20
        cw = (W - 192 - gap * (cols - 1)) / cols
        top = 226
        ch = min(350, (H - top - 70 - 30 * (rows - 1)) / rows)
        focus = self.c.settings.focus
        for j, m in enumerate(members):
            k = ease(t, 0.15 + 0.05 * j, 0.45)
            if k <= 0.003:
                continue
            hot = m.subject is not None and m.subject == focus
            x = 96 + (j % cols) * (cw + gap)
            y = top + (j // cols) * (ch + 30) + 30 * (1 - k)
            box = (x, y, x + cw, y + ch)
            on = ease(t, 0.9 + 0.05 * len(members), 0.4) if hot else 0.0
            edge = self.c.pal["focus"] if hot else self.color("home")
            sheet.soft_shadow(box, 12, 0.4 * k, 14, (0, 8))
            sheet.rect_alpha(box, self.c.pal["strip"], k * 0.82, 12)
            sheet.outline(box, edge, 2.5, 12, k * (0.35 + 0.65 * on))
            name = self.c.name(m.subject) if hot else ""
            caption = " · ".join(p for p in (name.upper() if name else "", m.position) if p)

            def draw(s: Sheet, m=m, box=box, caption=caption, hot=hot, on=on) -> None:
                bx0, by0, bx1, by1 = box
                number_size = round(min(ch * 0.46, cw * 0.62))
                s.note(f"roster_{m.number}", m.number, [((bx0 + bx1) / 2, by0 + ch * 0.16)], number_size,
                       cw - 20, self.c.pal["focus"] if hot and on > 0.5 else text, role="display",
                       align="center", minimum=24, critical=False)
                if caption:
                    s.note(f"roster_{m.number}_label", caption, [((bx0 + bx1) / 2, by1 - ch * 0.24)],
                           round(min(34, ch * 0.11)), cw - 24, text, role="headline", align="center",
                           minimum=14, critical=False)
            layer(sheet, k, draw)
            if on > 0:
                sheet.rect_alpha((x + cw * 0.18, y + ch * 0.70, x + cw * (0.18 + 0.64 * on), y + ch * 0.70 + 3),
                                 self.c.pal["focus"], on)

    def _player(self, sheet: Sheet, frame: Frame, t: float) -> None:
        c = self.c
        W, H = sheet.dw, sheet.dh
        focus = c.settings.focus
        text = c.colors["text"]
        a = ease(t, 0.0, 0.5)
        panel = (96, 130, 880, H - 150)
        # The player's own footage, pushed in on the tracked position when one is available.
        native = getattr(c, "_native", None)
        if native is not None and a > 0.003:
            pos = c.evidence.point("subjects", frame.source, focus)
            nh, nw = native.shape[:2]
            pw, ph = panel[2] - panel[0], panel[3] - panel[1]
            zoom = 1.6 + 0.25 * ease(t, 0.0, 4.0)
            ch = min(nh, nh / zoom)
            cw = min(nw, ch * pw / ph)
            ch = cw * ph / pw
            px, py = (pos[0], pos[1] - nh * 0.08) if pos else (nw / 2, nh / 2)
            left = int(min(max(px - cw / 2, 0), nw - cw))
            top = int(min(max(py - ch / 2, 0), nh - ch))
            roi = native[top:top + int(ch), left:left + int(cw)]
            s = sheet.s
            x0, y0, x1, y1 = (round(v * s) for v in panel)
            view = cv2.cvtColor(cv2.resize(roi, (x1 - x0, y1 - y0), interpolation=cv2.INTER_CUBIC),
                                cv2.COLOR_BGR2RGB)
            sheet.soft_shadow(panel, 14, 0.45 * a, 18, (0, 10))
            _blend_into(sheet.a[y0:y1, x0:x1], view, a)
            sheet.outline(panel, c.pal["focus"], 2.5, 14, a)
        jersey = c.jersey(focus)
        name = c.name(focus)
        team = self.programme.team(c.team(focus) or "home")
        x = 1010
        self.fade_text(sheet, "player_tag", self.label(c.ui("featured_player")), (x, 150), 30, a, c.pal["focus"],
                       align="left", width=W - x - 96)
        if jersey:
            self.rise(sheet, "player_number", jersey, x + 120, 200, 230, 0.1, t, c.pal["focus"], travel=80)
        self.fade_text(sheet, "player_name", self.label(name or (f"#{jersey}" if jersey else "")),
                       (x + (300 if jersey else 0), 250), 120, ease(t, 0.2, 0.5), text, align="left",
                       role="display", width=W - x - (300 if jersey else 0) - 80)
        if team:
            self.fade_text(sheet, "player_team", self.label(team.name), (x + (304 if jersey else 0), 400), 38,
                           ease(t, 0.3, 0.5), c.colors.get("muted", text), align="left",
                           width=W - x - (304 if jersey else 0) - 80)
        touches = [e for e in sorted(c.evidence.events.values(), key=lambda e: e.frame)
                   if e.actor == focus and e.review == "confirmed"][:4]
        if touches:
            self.fade_text(sheet, "player_touches", self.label(c.ui("key_touches")), (x, 520), 24,
                           ease(t, 0.9, 0.5), c.colors.get("muted", text), align="left", width=W - x - 96)
        for j, e in enumerate(touches):
            k = ease(t, 1.1 + 0.35 * j, 0.45)
            if k <= 0.003:
                continue
            y = 566 + j * 104
            dx = 40 * (1 - k)
            row = (x + dx, y, W - 96 + dx, y + 88)
            sheet.rect_alpha(row, c.pal["strip"], 0.80 * k, 8)
            sheet.rect_alpha((row[0], y, row[0] + 6, y + 88), c.pal["focus"] if j == len(touches) - 1
                             else self.color("home"), k)
            seconds = float(e.frame / frame.source_fps)
            label = _humanize(e.id)

            def draw(s: Sheet, row=row, seconds=seconds, label=label) -> None:
                s.note("touch_time", f"{seconds:05.2f} s", [(row[0] + 30, row[1] + 18)], 44, 220,
                       c.pal["ball"], role="display", minimum=20, critical=False)
                s.note("touch_label", label, [(row[0] + 250, row[1] + 24)], 34, row[2] - row[0] - 280, text,
                       role="headline", minimum=18, critical=False)
            layer(sheet, k, draw)

    def _close(self, sheet: Sheet, frame: Frame, t: float) -> None:
        W, H = sheet.dw, sheet.dh
        cx, cy = W / 2, H * 0.28
        text = self.c.colors["text"]
        home, away = self.home, self.away
        a = ease(t, 0.05, 0.6)
        self.glow(sheet, (cx, cy), 300 * a, self.color("home"), a)
        self.logo(sheet, home, (cx, cy), 260, a)
        name = home.name if home else self.c.ui("play_breakdown")
        self.rise(sheet, "close_name", self.label(name), cx, cy + 170, 100, 0.2, t, text)
        self.wipe(sheet, cx, cy + 300, 400, ease(t, 0.5, 0.5))
        if away:
            self.fade_text(sheet, "close_away", self.label(f"{self.c.ui('vs')}  {away.name}"), (cx, cy + 322), 44,
                           ease(t, 0.6, 0.5), text)
        chapter = self._chapter_text(frame)
        if chapter:
            self.fade_text(sheet, "close_chip", self.label(chapter), (cx, cy + 404), 34, ease(t, 0.9, 0.5),
                           _ink(self.c.pal["focus"]), fill=self.c.pal["focus"])
        notes = [self.c.ui("estimates_note"), self.c.ui("illustrative_note")]
        if self.programme.event:
            notes.append("  ·  ".join(self.programme.event))
        for i, line in enumerate(notes):
            self.fade_text(sheet, f"close_note_{i}", line, (cx, H - 230 + i * 48), 28, ease(t, 1.4, 0.5),
                           self.c.colors.get("muted", text), role="text")
        span = self.spans.get(frame.segment.index)
        if span and frame.segment.index == self.last:
            remaining = (span[1] - frame.index) / self.fps
            sheet.rect_alpha((0, 0, W, H), (0, 0, 0), ease(0.85 - remaining, 0.0, 0.85))

    # -------------------------------------------------------------- team bug
    def bug(self, sheet: Sheet, frame: Frame, at: Point, alpha: float = 1.0) -> Box | None:
        """Compact top-left team bug: logo, both team names and a colour bar under each."""
        home, away = self.home, self.away
        if not home or alpha <= 0.003:
            return None
        x, y = at
        h, size = 50, 25
        a_text = self.label(home.short)
        b_text = self.label(away.short) if away else ""
        wa = text_width(sheet, a_text, size)
        wb = text_width(sheet, b_text, size) if b_text else 0
        logo_w = 58
        w = logo_w + wa + (30 + wb if b_text else 0) + 26
        box = (x, y, x + w, y + h)
        sheet.soft_shadow(box, 8, 0.4 * alpha, 12, (0, 5))
        sheet.rect_alpha(box, self.c.pal["strip"], 0.84 * alpha, 8)
        split = x + logo_w + wa + 13
        sheet.rect_alpha((x + 6, y + h - 4, split, y + h), self.color("home"), alpha)
        if b_text:
            sheet.rect_alpha((split, y + h - 4, x + w - 6, y + h), self.color("away"), alpha)
            sheet.rect_alpha((split, y + 13, split + 1.5, y + h - 13), self.c.colors["text"], 0.5 * alpha)
        self.logo(sheet, home, (x + 31, y + h / 2 - 1), 42, alpha)
        text = self.c.colors["text"]

        def draw(s: Sheet) -> None:
            s.note("bug_home", a_text, [(x + logo_w, y + 9)], size, wa + 8, text, role="headline", minimum=16,
                   critical=False)
            if b_text:
                s.note("bug_away", b_text, [(split + 17, y + 9)], size, wb + 8, text, role="headline",
                       minimum=16, critical=False)
        layer(sheet, alpha, draw)
        return box

    # -------------------------------------------------------------- stinger
    def stinger_phase(self, frame: Frame) -> float | None:
        """-1..1 across a chapter boundary (0 at the cut), or None away from any boundary."""
        span = self.spans.get(frame.segment.index)
        if not span:
            return None
        n = self.stinger_frames
        out = []
        if frame.segment.index != self.last and span[1] - frame.index < n:
            out.append(-(span[1] - frame.index + 0.5) / n)
        if frame.segment.index != self.first and frame.index - span[0] < n:
            out.append((frame.index - span[0] + 0.5) / n)
        return min(out, key=abs) if out else None

    def stinger(self, pixels: np.ndarray, u: float) -> None:
        """Skewed colour bands sweep across with the logo riding the dark band; covers the cut."""
        sheet = Sheet(pixels, self.c.fonts, self.c.L.width, self.c.L.height)
        W, H = sheet.dw, sheet.dh
        sk = 360

        def smooth(x: float) -> float:
            return ease(x, 0.0, 1.0)
        lead = -sk - 260 + (W + 620 + sk) * smooth((u + 1) / 0.85)
        trail = -sk - 420 + (W + 620 + sk) * smooth((u - 0.12) / 0.88)
        bands = ((150, self.c.pal["focus"]), (110, self.color("home")), (0, self.c.pal["strip"]))
        for grow, color in bands:
            x0, x1 = trail - grow, lead + grow
            if x1 > x0:
                sheet.poly([(x0 + sk, -5), (x1 + sk, -5), (x1, H + 5), (x0, H + 5)], color)
        x0, x1 = trail, lead
        if x1 <= x0:
            return
        # Logo only inside the dark band.
        before = sheet.a.copy()
        self.logo(sheet, self.home, (W / 2, H / 2 - 10), 300 * (1 + 0.05 * u), 1.0)
        mask = np.zeros(sheet.a.shape[:2], np.uint8)
        s = sheet.s
        poly = np.array([[(x0 + sk) * s, -5 * s], [(x1 + sk) * s, -5 * s], [x1 * s, (H + 5) * s],
                         [x0 * s, (H + 5) * s]], np.int32)
        cv2.fillPoly(mask, [poly], 255)
        keep = mask == 0
        sheet.a[keep] = before[keep]


def _ink(color: Color) -> Color:
    r, g, b = color
    return (10, 14, 24) if 0.299 * r + 0.587 * g + 0.114 * b > 140 else (255, 255, 255)


def _humanize(event_id: str) -> str:
    words = event_id.replace("-", " ").replace("_", " ").split()
    return " ".join(words).capitalize() if words else event_id
