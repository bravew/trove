"""Broadcast furniture on top of the playbreak renderer: scoreboard, cards and logo transitions."""
from __future__ import annotations

import math
import subprocess
from dataclasses import replace
from pathlib import Path

import cv2
from PIL import Image, ImageDraw
from playbreak.config import DESIGN_H as H, DESIGN_W as W, ConfigError, rgb
from playbreak.media import FrameSource, need, probe
from playbreak.probe import image_from_bgr, open_source
from playbreak.render import Draw, Renderer, _readable, _rgba
from playbreak.timeline import Segment, ease

CARDS = ("intro", "venue", "matchup", "lineup", "recap", "final")
SKEW, HALF, TRAVEL = 430, 1430, 2900       # wipe geometry: covers the whole frame at the cut


def cover(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    scale = max(size[0] / image.width, size[1] / image.height)
    image = image.resize((math.ceil(image.width * scale), math.ceil(image.height * scale)), Image.Resampling.LANCZOS)
    x, y = (image.width - size[0]) // 2, (image.height - size[1]) // 2
    return image.crop((x, y, x + size[0], y + size[1]))


class TransitionClip:
    """Read a transition clip sequentially as RGBA without holding a whole 4K clip in memory."""

    def __init__(self, path: Path, size: tuple[int, int]):
        self.path, self.size = path, size
        info = probe(str(path))
        self.fps, self.n = info.fps, info.frames
        self.pos = -1
        self.proc = None
        self.last = None

    def close(self):
        if self.proc is not None:
            self.proc.stdout.close()
            self.proc.kill()
            self.proc.wait()
            self.proc = None

    def frame(self, index: int) -> Image.Image:
        index = max(0, min(index, self.n - 1))
        if index == self.pos and self.last is not None:
            return self.last
        if self.proc is None or index < self.pos or index > self.pos + 90:
            self.close()
            self.proc = subprocess.Popen([need("ffmpeg"), "-v", "error", "-ss", f"{index / self.fps:.6f}",
                                          "-i", str(self.path), "-an", "-vf", f"scale={self.size[0]}:{self.size[1]}",
                                          "-f", "rawvideo", "-pix_fmt", "rgba", "-"],
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self.pos = index - 1
        step = self.size[0] * self.size[1] * 4
        while self.pos < index:
            data = self.proc.stdout.read(step)
            if len(data) < step:
                raise ConfigError(f"transition clip {self.path} could not decode frame {index}")
            self.pos += 1
            self.last = Image.frombytes("RGBA", self.size, data)
        return self.last


class BroadcastRenderer(Renderer):
    TRANSITIONS = Renderer.TRANSITIONS + ("logo",)

    def __init__(self, proj, segs, size, hwaccel: str = "auto"):
        super().__init__(proj, segs, size, hwaccel)
        self._hwaccel = hwaccel
        self.cast = proj.spec.get("broadcast") or {}
        self._images: dict[Path, Image.Image] = {}
        self._videos: dict[str, FrameSource] = {}
        self._clips: dict[str, TransitionClip] = {}

    def close(self) -> None:
        for source in self._videos.values():
            source.close()
        for source in self._clips.values():
            source.close()
        super().close()

    # ------------------------------------------------------------ helpers
    def team_info(self, side: str) -> dict:
        return (self.cast.get("teams") or {}).get(side, {})

    def team_rgb(self, side: str):
        return rgb(self.team_info(side).get("color", "#888888"))

    def _image(self, relative: str) -> Image.Image:
        path = self.proj.path(relative)
        if path not in self._images:
            with Image.open(path) as image:
                self._images[path] = image.convert("RGBA")
        return self._images[path]

    def _logo(self, d: Draw, relative: str, cx: float, cy: float, bw: float, bh: float, a: float = 1) -> None:
        """Contain the logo in its box: scaled uniformly, never stretched or recoloured."""
        image = self._image(relative)
        scale = min(bw / image.width, bh / image.height) * self.s
        size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
        image = image.resize(size, Image.Resampling.LANCZOS)
        if a < 1:
            image.putalpha(image.getchannel("A").point([round(i * max(0.0, a)) for i in range(256)]))
        x, y = round(cx * self.s - size[0] / 2), round(cy * self.s - size[1] / 2)
        if x < 0 or y < 0 or x >= d.image.width or y >= d.image.height:
            full = Image.new("RGBA", d.image.size)
            full.paste(image, (x, y))
            d.image.alpha_composite(full)
        else:
            d.image.alpha_composite(image, (x, y))

    def _mark(self, d: Draw, side: str, cx: float, cy: float, box: float, a: float = 1, plate: bool = False) -> None:
        """Team logo; in transitions the game logo stands in; else the short name on the team colour."""
        info = self.team_info(side) if side in ("host", "guest") else {"logo": self.cast.get("logo")}
        logo = info.get("logo") or (self.cast.get("logo") if side in ("host", "guest") and plate else None)
        if logo:
            if plate:
                d.rect((cx - box * 0.6, cy - box * 0.6, cx + box * 0.6, cy + box * 0.6), _rgba((245, 246, 250), a))
            self._logo(d, logo, cx, cy, box, box, a)
            return
        if side in ("host", "guest"):
            color = self.team_rgb(side)
            d.rect((cx - box * 0.6, cy - box * 0.36, cx + box * 0.6, cy + box * 0.36), _rgba(color, a),
                   _rgba(self.palette["text"], a), 5)
            self._write(d, (cx, cy - box * 0.11), self.caps(info.get("short", side)), round(box * 0.3), box * 1.1,
                        color=_readable(color), align="center", a=a)
        else:
            self._write(d, (cx, cy - box * 0.14), self.caps(str(self.cast.get("title", ""))), round(box * 0.36),
                        1700, align="center", a=a)

    # ------------------------------------------------------------ backgrounds and cards
    def _asset(self, slot: str, local: float) -> Image.Image | None:
        entry = (self.cast.get("assets") or {}).get(slot)
        if not entry:
            return None
        if entry.get("kind") != "video":
            return cover(self._image(entry["file"]), self.size)
        if slot not in self._videos:
            self._videos[slot] = open_source(str(self.proj.path(entry["file"])), self._hwaccel)
        source = self._videos[slot]
        return cover(image_from_bgr(source.frame(int(local * source.fps) % source.n)).convert("RGBA"), self.size)

    def _base(self, seg: Segment, local: float, source_time: float, window) -> Image.Image:
        image = self._asset(seg.spec.get("asset", ""), local)
        if image is None:
            image = super()._base(seg, local, source_time, window)
            if seg.type != "card" and not (seg.type in ("keys", "outro") and seg.spec.get("background") is not None):
                return image
        image = image.copy()
        image.alpha_composite(self._canvas(_rgba(self.palette["diagram_bg"], 0.7)))
        return image

    def _card(self, base: Image.Image, d: Draw, seg: Segment, t: float) -> None:
        if seg.type != "card":
            return
        kind = seg.spec.get("card")
        if kind not in CARDS:
            raise ConfigError(f"segment '{seg.id}': unknown card {kind!r}; choose {', '.join(CARDS)}")
        a = 0.2 + 0.8 * (1 - (1 - min(1.0, t / 0.5)) ** 3)
        getattr(self, f"_card_{'result' if kind in ('recap', 'final') else kind}")(d, seg, a)
        if seg.spec.get("illustration"):
            self._label(d, (W - 40, H - 100), self.ui("illustration"), align="right", size=30)

    def _card_intro(self, d: Draw, seg: Segment, a: float) -> None:
        if self.cast.get("logo"):
            self._logo(d, self.cast["logo"], W / 2, 300, 520, 300, a)
        self._write(d, (W / 2, 540), self.caps(str(seg.spec.get("title", ""))), 124, 1720, align="center", a=a)
        self._write(d, (W / 2, 700), self.caps(str(seg.spec.get("eyebrow", ""))), 48, 1600,
                    color=self.palette["highlight"], align="center", a=a)
        self._write(d, (W / 2, 780), str(seg.spec.get("subtitle", "")), 40, 1600, role="text",
                    color=self.palette["muted"], align="center", a=a)

    def _card_venue(self, d: Draw, seg: Segment, a: float) -> None:
        self._banner(d, str(seg.spec.get("title", "")), str(seg.spec.get("subtitle", "")),
                     self.palette["accent"], 760, a)

    def _card_matchup(self, d: Draw, seg: Segment, a: float) -> None:
        for side, x in (("host", 480), ("guest", 1440)):
            info = self.team_info(side)
            self._mark(d, side, x, 420, 340, a)
            d.rect((x - 330, 636, x + 330, 646), _rgba(self.team_rgb(side), a))
            self._write(d, (x, 668), self.caps(info.get("name", "")), 76, 700, align="center", a=a)
            self._write(d, (x, 768), info.get("from", ""), 40, 700, role="text",
                        color=self.palette["muted"], align="center", a=a)
        self._write(d, (W / 2, 390), self.caps(self.ui("vs")), 90, 200, color=self.palette["highlight"], align="center", a=a)

    def _card_lineup(self, d: Draw, seg: Segment, a: float) -> None:
        self._write(d, (W / 2, 190), self.caps(self.ui("lineups")), 70, 900, align="center", a=a)
        for side, x in (("host", 110), ("guest", 990)):
            d.rect((x, 290, x + 820, 366), _rgba(self.palette["primary"], 0.92 * a))
            d.rect((x, 290, x + 18, 366), _rgba(self.team_rgb(side), a))
            self._write(d, (x + 44, 306), self.caps(self.team_info(side).get("name", "")), 46, 750, a=a)
            players = (seg.spec.get("players") or {}).get(side, [])
            step = min(66, 640 / max(1, len(players)))
            for i, player in enumerate(players):
                y = 384 + i * step
                d.rect((x, y, x + 820, y + step - 6), _rgba(self.palette["primary"], 0.66 * a))
                size = round(min(38, step * 0.62))
                top = y + (step - 6 - size * 0.75) / 2
                self._write(d, (x + 70, top), str(player["number"]), size, 90, color=self.palette["highlight"],
                            align="center", a=a)
                self._write(d, (x + 140, top), player.get("name", ""), size, 470, a=a)
                self._write(d, (x + 796, top), player.get("position", ""), round(size * 0.8), 200, role="text",
                            color=self.palette["muted"], align="right", a=a)

    def _card_result(self, d: Draw, seg: Segment, a: float) -> None:
        self._write(d, (W / 2, 180), self.caps(str(seg.spec.get("title", ""))), 78, 1700, align="center", a=a)
        result = seg.spec.get("result") or {}
        for i, side in enumerate(("host", "guest")):
            y = 300 + i * 190
            d.rect((300, y, 1620, y + 168), _rgba(self.palette["primary"], 0.92 * a))
            d.rect((300, y, 324, y + 168), _rgba(self.team_rgb(side), a))
            self._mark(d, side, 430, y + 84, 128, a)
            self._write(d, (540, y + 54), self.caps(self.team_info(side).get("name", "")), 72, 760, a=a)
            self._write(d, (1500, y + 38), str(result.get(side, "")), 124, 220, color=self.palette["highlight"],
                        align="center", a=a)
        periods = seg.spec.get("periods") or []
        if periods:
            width = min(220, 1320 / len(periods))
            x = W / 2 - width * len(periods) / 2
            for p in periods:
                d.rect((x + 6, 700, x + width - 6, 800), _rgba(self.palette["primary"], 0.8 * a))
                self._write(d, (x + width / 2, 712), str(p["label"]), 28, width - 16, role="text",
                            color=self.palette["muted"], align="center", a=a)
                self._write(d, (x + width / 2, 748), f"{p['host']}–{p['guest']}", 44, width - 16, align="center", a=a)
                x += width
        if seg.spec.get("subtitle"):
            self._write(d, (W / 2, 850), str(seg.spec["subtitle"]), 38, 1600, role="text",
                        color=self.palette["muted"], align="center", a=a)

    # ------------------------------------------------------------ scoreboard
    def board_state(self, seg: Segment, source_time: float) -> dict | None:
        changes = seg.spec.get("board")
        if not changes:
            return None
        state = changes[0][1]
        for when, value in changes[1:]:
            if source_time >= when - 1e-6:
                state = value
        return state

    def period_label(self, number: int) -> str:
        name = self.cast.get("period_name", "period")
        regular = self.cast.get("periods")
        if regular and number > regular:
            return self.ui("overtime") + (str(number - regular) if number - regular > 1 else "")
        return self.ui(f"period_{name}").format(n=number)

    def _hud(self, d: Draw, seg: Segment, t: float) -> None:
        if seg.spec.get("tag") is None and seg.type == "live" and not self.proj.theme.get("bug", {}).get("live_tag", True):
            seg = replace(seg, spec={**seg.spec, "tag": False})
        super()._hud(d, seg, t)
        if seg.type == "footage" and seg.spec.get("tag") == "slomo":
            self._replay_hud(d, seg, t)
        state = self.board_state(seg, seg.src_at(t))
        if state is None:
            return
        sets = self.cast.get("period_name") == "set"
        x, width = 40, 520 if sets else 464
        for i, side in enumerate(("host", "guest")):
            y = 34 + i * 62
            info, color = self.team_info(side), self.team_rgb(side)
            d.rect((x, y, x + width, y + 60), _rgba(self.palette["primary"], 0.9))
            d.rect((x, y, x + 12, y + 60), _rgba(color))
            left = x + 26
            if info.get("logo"):
                d.rect((left, y + 6, left + 48, y + 54), _rgba((245, 246, 250)))
                self._logo(d, info["logo"], left + 24, y + 30, 42, 42)
                left += 62
            self._write(d, (left, y + 17), self.caps(info.get("short", info.get("name", ""))), 36, x + 344 - left)
            if sets:
                self._write(d, (x + 384, y + 17), str(state["sets"][side]), 36, 50,
                            color=self.palette["muted"], align="center")
            d.rect((x + width - 100, y, x + width, y + 60), _rgba(self.palette["highlight"]))
            self._write(d, (x + width - 50, y + 12), str(state["score"][side]), 48, 90,
                        color=_readable(self.palette["highlight"]), align="center")
        d.rect((x, 160, x + 190, 200), _rgba(self.palette["accent"]))
        self._write(d, (x + 95, 170), self.period_label(state["period"]), 28, 176,
                    color=_readable(self.palette["accent"]), align="center")

    # ------------------------------------------------------------ replay indicator
    def _replay_hud(self, d: Draw, seg: Segment, t: float) -> None:
        """Keep the replay obvious: a progress rail and the playback speed on screen."""
        cfg = self.proj.theme.get("replay", {}) or {}
        if not cfg.get("progress", True):
            return
        u = min(1.0, max(0.0, t / max(seg.dur, 1e-6)))
        x0, x1 = 360, W - 360
        y = H - 64
        d.rect((x0, y, x1, y + 6), _rgba(self.palette["muted"], 0.35))
        d.rect((x0, y, x0 + (x1 - x0) * u, y + 6), _rgba(self.palette["highlight"]))
        head = x0 + (x1 - x0) * u
        d.rect((head - 3, y - 9, head + 3, y + 15), _rgba(self.palette["text"], 0.9))
        if cfg.get("speed_label", True):
            speed = float(seg.spec.get("speed", 0.4))
            self._write(d, (W - 40, 116), f"{self.ui('slow_motion')} {speed:g}×", 28, 560,
                        color=self.palette["highlight"], align="right")

    # ------------------------------------------------------------ transitions
    def _paint_transition(self, image: Image.Image, j: int, u: float, cfg: dict) -> None:
        if cfg["type"] != "logo":
            super()._paint_transition(image, j, u, cfg)
            return
        if cfg.get("clip"):
            relative = cfg["clip"]
            if relative not in self._clips:
                self._clips[relative] = TransitionClip(self.proj.path(relative), self.size)
            source = self._clips[relative]
            index = int((u + 1) / 2 * cfg["duration"] * source.fps)
            image.alpha_composite(source.frame(index))
            return
        d = Draw(image, self.s)
        hold = 0.3
        shift = 0.0 if abs(u) <= hold else math.copysign(ease((abs(u) - hold) / (1 - hold)), u) * TRAVEL
        x = W / 2 + shift
        mark = cfg.get("mark", "game")
        color = self.team_rgb(mark) if mark in ("host", "guest") else self.palette["primary"]

        def panel(half: float) -> list[tuple[float, float]]:
            return [(x - half + SKEW, 0), (x + half + SKEW, 0), (x + half - SKEW, H), (x - half - SKEW, H)]

        d.poly(panel(HALF + 70), _rgba(self.palette["accent"]))
        d.poly(panel(HALF), _rgba(color))
        backdrop = self._asset("transition_background", (u + 1) * cfg["duration"] / 2)
        if backdrop is not None:
            mask = Image.new("L", self.size)
            ImageDraw.Draw(mask).polygon([d.xy(p) for p in panel(HALF)], fill=150)
            image.paste(backdrop.convert("RGBA"), (0, 0), mask)
        if abs(shift) >= W:
            return
        if mark == "both":
            self._mark(d, "host", x - 450, 440, 300, plate=True)
            self._mark(d, "guest", x + 450, 440, 300, plate=True)
            self._write(d, (x, 380), str(cfg.get("score", "")), 150, 480, color=_readable(color), align="center")
        elif mark in ("host", "guest"):
            self._mark(d, mark, x, 440, 360, plate=True)
        elif self.cast.get("logo"):
            self._logo(d, self.cast["logo"], x, 440, 760, 430)
        else:
            names = f" {self.ui('vs')} ".join(self.team_info(s).get("short", s) for s in ("host", "guest"))
            self._write(d, (x, 390), self.caps(str(cfg.get("title") or names)), 130, 1500,
                        color=_readable(color), align="center")
        if cfg.get("label"):
            self._write(d, (x, 760), self.caps(str(cfg["label"])), 112, 1400, color=_readable(color), align="center")
