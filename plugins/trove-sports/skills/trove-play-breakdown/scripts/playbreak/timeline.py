"""Segment timing: voiceover clips, word cues, source-time maps and camera keyframes.

Cue expressions (anywhere a time inside a segment is expected):
  1.5            seconds from the segment start
  "@word"        when the narrator starts saying `word` (first match, prefix, case/punctuation-insensitive)
  "@word#2"      second occurrence;   "@word+0.3" / "@word-0.2" offsets
  "end", "end-0.4", "vo_end", "vo_end+0.2"
  "src=23.5"     when this segment's time map first reaches source second 23.5
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from dataclasses import dataclass, field
from fractions import Fraction

from .config import ConfigError, Project

FOOTAGE = ("live", "breakdown", "footage")
TYPES = FOOTAGE + ("title", "outro", "diagram", "keys")
CUE_RE = re.compile(r"^(?:@(?P<w>.+?)(?:#(?P<n>\d+))?|(?P<k>end|vo_end)|src=(?P<s>-?\d+(?:\.\d+)?))(?P<off>[+-]\d+(?:\.\d+)?)?$")


def norm_word(s: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKC", s).lower()
                   if not unicodedata.category(ch).startswith(("P", "S", "Z")))


def ease(x: float) -> float:
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def lerp(a, b, x):
    return a + (b - a) * x


def interp_keys(keys: list[tuple[float, float]], t: float) -> float:
    if t < keys[0][0]:
        return keys[0][1]
    for (t0, s0), (t1, s1) in zip(keys, keys[1:]):
        if t < t1:
            return lerp(s0, s1, (t - t0) / (t1 - t0))
    return keys[-1][1]


def _slopes(keys: list[tuple[float, float]]) -> list[float]:
    """Fritsch-Carlson tangents: a monotone cubic that never overshoots a key (PCHIP)."""
    h = [b[0] - a[0] for a, b in zip(keys, keys[1:])]
    d = [(b[1] - a[1]) / w if w > 0 else 0.0 for (a, b), w in zip(zip(keys, keys[1:]), h)]
    if len(keys) == 2:
        return [d[0], d[0]]
    m = [0.0] * len(keys)
    for i in range(1, len(keys) - 1):
        if d[i - 1] * d[i] > 0:
            w1, w2 = 2 * h[i] + h[i - 1], h[i] + 2 * h[i - 1]
            m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])
    for end, (i, j) in ((0, (0, 1)), (len(keys) - 1, (-1, -2))):
        slope = ((2 * h[i] + h[j]) * d[i] - h[i] * d[j]) / (h[i] + h[j]) if h[i] + h[j] > 0 else 0.0
        if slope * d[i] <= 0:
            slope = 0.0
        elif d[i] * d[j] < 0 and abs(slope) > abs(3 * d[i]):
            slope = 3 * d[i]
        m[end] = slope
    return m


def smooth_keys(keys: list[tuple[float, float]], t: float) -> float:
    """Piecewise-cubic time map through every key: fast approach, eased hold, no overshoot."""
    if len(keys) < 3 or t <= keys[0][0] or t >= keys[-1][0]:
        return interp_keys(keys, t)
    m = _slopes(keys)
    for i, ((t0, s0), (t1, s1)) in enumerate(zip(keys, keys[1:])):
        if t < t1:
            w = t1 - t0
            if w <= 0:
                return s1
            u = (t - t0) / w
            h00, h10 = 2 * u ** 3 - 3 * u ** 2 + 1, u ** 3 - 2 * u ** 2 + u
            h01, h11 = -2 * u ** 3 + 3 * u ** 2, u ** 3 - u ** 2
            return h00 * s0 + h10 * w * m[i] + h01 * s1 + h11 * w * m[i + 1]
    return keys[-1][1]


@dataclass
class Clip:
    id: str
    role: str
    text: str
    at: float = 0.0              # seconds from segment start
    words: list = field(default_factory=list)
    length: float = 0.0          # speech end (s) within the clip

    @property
    def end(self) -> float:
        return self.at + self.length


@dataclass
class Segment:
    id: str
    type: str
    spec: dict
    index: int
    start: float = 0.0
    dur: float = 0.0
    clips: list = field(default_factory=list)
    time_keys: list = field(default_factory=list)   # [(t, src_seconds)]
    view_keys: list = field(default_factory=list)   # [(t, (cx, cy, z))]
    chapter_no: int | None = None
    source_duration: float | None = None
    curve: str = "linear"  # 'smooth' eases between three or more `time:` keys.

    # ---------------------------------------------------------------- cues
    def word_time(self, key: str, n: int = 1) -> float:
        k = norm_word(key)
        matches = []
        for clip in self.clips:
            for i, w in enumerate(clip.words):
                ww = norm_word(w["w"])
                # Offline CJK estimates may divide unspaced text into individual characters.
                if k and not k.isascii() and len(ww) == 1:
                    ww = "".join(norm_word(part["w"]) for part in clip.words[i:i + len(k)])
                if k and (ww.startswith(k) or (not k.isascii() and k in ww)):
                    matches.append(clip.at + w["t"])
        if 0 < n <= len(matches):
            return sorted(matches)[n - 1]
        said = " ".join(w["w"] for cl in self.clips for w in cl.words)
        raise ConfigError(f"segment '{self.id}': cue word '{key}' (#{n}) is not in its narration: {said[:160]!r}")

    def cue(self, expr, default: float | None = None) -> float:
        if expr is None:
            if default is None:
                raise ConfigError(f"segment '{self.id}': missing time")
            return default
        if isinstance(expr, (int, float)):
            return float(expr)
        s = str(expr).strip()
        try:
            return float(s)
        except ValueError:
            pass
        m = CUE_RE.match(s)
        if not m:
            raise ConfigError(f"segment '{self.id}': bad cue {expr!r} (use seconds, '@word', 'end-0.5', 'src=23.4')")
        off = float(m.group("off") or 0)
        if m.group("w"):
            return self.word_time(m.group("w"), int(m.group("n") or 1)) + off
        if m.group("k") == "end":
            return self.dur + off
        if m.group("k") == "vo_end":
            return max((c.end for c in self.clips), default=0.0) + off
        return self.src_to_t(float(m.group("s"))) + off

    # ---------------------------------------------------------------- time maps
    def src_at(self, t: float) -> float:
        if not self.time_keys:
            return 0.0
        if self.curve == "smooth":
            return smooth_keys(self.time_keys, t)
        return interp_keys(self.time_keys, t)

    def _check_source(self, values) -> None:
        values = list(values)
        if any(v < 0 or not math.isfinite(v) for v in values):
            raise ConfigError(f"segment '{self.id}': source times must be finite and nonnegative")
        if self.source_duration is not None and any(v > self.source_duration + 1 / 1000 for v in values):
            raise ConfigError(f"segment '{self.id}': source time exceeds the {self.source_duration:.3f}s video")

    def src_to_t(self, s: float) -> float:
        k = self.time_keys
        self._check_source([s])
        if not k:
            raise ConfigError(f"segment '{self.id}': src= cue needs a `time:` map")
        if self.curve == "smooth" and len(k) > 2:
            found = self._smooth_inverse(s)
            if found is not None:
                return found
        for (t0, s0), (t1, s1) in zip(k, k[1:]):
            if s == s0:
                return t0
            lo, hi = min(s0, s1), max(s0, s1)
            if lo <= s <= hi and t1 > t0:
                return t0 if s1 == s0 else lerp(t0, t1, (s - s0) / (s1 - s0))
        if k[-1][1] == s:
            return k[-1][0]
        raise ConfigError(f"segment '{self.id}': its time map never reaches source {s}s")

    def _smooth_inverse(self, s: float) -> float | None:
        """First output time a smooth map reaches source `s`; keys stay exact."""
        k = self.time_keys
        for t0, s0 in k:
            if s == s0:
                return t0
        for (t0, s0), (t1, s1) in zip(k, k[1:]):
            if min(s0, s1) <= s <= max(s0, s1) and t1 > t0:
                lo, hi = t0, t1
                rising = s1 >= s0
                for _ in range(60):
                    mid = (lo + hi) / 2
                    if (self.src_at(mid) < s) == rising:
                        lo = mid
                    else:
                        hi = mid
                return (lo + hi) / 2
        return None

    def view_at(self, t: float) -> tuple[float, float, float]:
        if not self.view_keys:
            return (960.0, 540.0, 1.0)
        k = self.view_keys
        if t <= k[0][0]:
            return k[0][1]
        for (t0, v0), (t1, v1) in zip(k, k[1:]):
            if t <= t1:
                u = 1.0 if t1 == t0 else ease((t - t0) / (t1 - t0))
                return tuple(lerp(a, b, u) for a, b in zip(v0, v1))
        return k[-1][1]


def clip_paths(proj: Project, clip_id: str):
    return proj.path("vo", f"{clip_id}.mp3"), proj.path("vo", f"{clip_id}.json")


def job_id(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*", value):
        raise ConfigError(f"invalid id {value!r}: use letters, numbers, underscores, hyphens or internal dots")
    return value


def clips_of(spec: dict, seg_id: str) -> list[Clip]:
    job_id(seg_id)
    out = []
    vo = spec.get("vo")
    if isinstance(vo, str):
        vo = {"text": vo}
    if vo and vo.get("text"):
        out.append(Clip(seg_id, vo.get("role", "analyst"), vo["text"]))
    for k, c in enumerate(spec.get("calls") or []):
        if not isinstance(c, dict) or not isinstance(c.get("text"), str):
            raise ConfigError(f"segment '{seg_id}': call {k + 1} needs text")
        out.append(Clip(f"{seg_id}.{k + 1}", c.get("role", "pbp"), c["text"]))
    for clip in out:
        if not isinstance(clip.text, str) or not clip.text.strip():
            raise ConfigError(f"voice clip '{clip.id}': expected non-empty text")
    return out


def _src_value(v, fps: float) -> float:
    if isinstance(v, dict) and "frame" in v:
        return float(v["frame"]) / fps
    return float(v)


def build(proj: Project, fps: float, need_voice: bool = True, *, extra_types: tuple[str, ...] = (),
          frame_grid: float | None = None) -> list[Segment]:
    """Lay the segments out end to end. Requires `playbreak voice` output unless need_voice=False.

    `extra_types` admits card types that a Renderer subclass paints. `frame_grid` (output fps)
    rounds each duration up to whole frames, so a segment renders identically wherever it sits.
    """
    specs = proj.spec.get("segments") or []
    if not specs:
        raise ConfigError("project.yaml has no `segments:`")
    timing = proj.theme.get("timing", {})
    vo_off, pad = float(timing.get("vo_offset", 0.45)), float(timing.get("pad", 1.0))
    from .media import probe
    try:
        proj.source_duration = probe(str(proj.source)).duration if proj.source.is_file() else None
    except ConfigError:
        proj.source_duration = None  # Render/probe will report an unreadable source with full context.
    segs, t0, chap = [], 0.0, 0
    frames = 0
    elapsed = Fraction()
    portrait = getattr(proj, 'portrait', None)
    seen = set()
    clip_ids = set()
    for i, spec in enumerate(specs):
        sid = str(spec.get("id") or f"seg{i + 1:02d}")
        if sid in seen:
            raise ConfigError(f"duplicate segment id '{sid}'")
        seen.add(sid)
        typ = spec.get("type", "breakdown")
        if typ not in TYPES + tuple(extra_types):
            raise ConfigError(f"segment '{sid}': unknown type '{typ}' ({', '.join(TYPES + tuple(extra_types))})")
        seg = Segment(sid, typ, spec, i, start=t0, source_duration=proj.source_duration,
                      curve=str(spec.get("time_curve", "smooth" if portrait else "linear")))
        if spec.get("chapter"):
            chap += 1
            seg.chapter_no = int(spec["chapter"].get("n", chap)) if isinstance(spec["chapter"], dict) else chap
        seg.clips = clips_of(spec, sid)
        measured = set()
        for c in seg.clips:
            if c.id in clip_ids:
                raise ConfigError(f"duplicate voice clip id '{c.id}'")
            clip_ids.add(c.id)
            mp3, jp = clip_paths(proj, c.id)
            if jp.exists() and mp3.exists():
                data = json.loads(jp.read_text(encoding="utf-8"))
                if data.get("text", c.text) == c.text and data.get("role", c.role) == c.role:
                    c.words = data["words"]
                    c.length = float(data.get("speech_end", max((w["t"] + w["d"] for w in c.words), default=0.0)))
                    measured.add(c.id)
                    continue
            if need_voice:
                raise ConfigError(f"voice clip '{c.id}' missing or stale: run `playbreak voice` first")
            c.length = max(1.5, len(c.text) / 14.0)
            c.words = _fake_words(c.text, c.length)

        raw_time = spec.get("time")
        if spec.get("freeze") is not None:
            s = _src_value(spec["freeze"], fps)
            raw_time = [[0, s], ["end", s]]
        numeric = []
        for tk, sv in raw_time or []:
            try:
                numeric.append((float(tk), _src_value(sv, fps)))
            except (ValueError, TypeError):
                continue
        s0 = _src_value(spec.get("src_start", 0.0), fps)
        speed = float(spec.get("speed", 1.0))
        provisional = float(spec["duration"]) if isinstance(spec.get("duration"), (int, float)) else None
        if provisional is not None:
            seg.dur = provisional
        seg.time_keys = sorted(numeric) if raw_time else [(0, s0), (provisional or 1e5, s0 + (provisional or 1e5) * speed)]

        # Clip placement can use the numeric source map or an explicitly known segment end.
        for c, cs in zip(seg.clips, ([spec.get("vo")] if seg.clips and seg.clips[0].id == sid else []) + (spec.get("calls") or [])):
            cs = cs if isinstance(cs, dict) else {}
            if cs.get("sync"):
                sy = cs["sync"]
                wt = Segment(c.id, typ, {}, i, clips=[c]).word_time(sy["word"])
                c.at = seg.src_to_t(_src_value(sy["src"], fps)) - wt
            else:
                when = cs.get("at", vo_off if c.id == sid else 0.0)
                key = CUE_RE.fullmatch(str(when))
                if key and (key.group("w") or key.group("k") == "vo_end" or (key.group("k") == "end" and provisional is None)):
                    raise ConfigError(f"voice clip '{c.id}': placement {when!r} requires known timing; use seconds or a numeric source map")
                c.at = seg.cue(when)
            if not math_ok(c.at) or c.at < -0.001:
                raise ConfigError(f"voice clip '{c.id}' starts before '{sid}' or has an invalid start ({c.at:.3f}s)")
            c.at = max(0.0, c.at)
        ends = [c.end for c in seg.clips] or [0.0]
        if spec.get("duration") is not None:
            expr = str(spec["duration"])
            match = CUE_RE.fullmatch(expr)
            if match and match.group("k") == "end":
                raise ConfigError(f"segment '{sid}': duration cannot refer to its own end")
            seg.dur = seg.cue(spec["duration"])
        else:
            seg.dur = max(max(ends) + float(spec.get("pad", pad)), max((k[0] for k in numeric), default=0.0),
                          float(spec.get("min_duration", 2.0)))
        if not math_ok(seg.dur) or seg.dur <= 0:
            raise ConfigError(f"segment '{sid}': duration must be finite and positive")
        if portrait and frame_grid:
            elapsed += Fraction(str(seg.dur))
            end = round(elapsed * portrait.fps)
            if end <= frames:
                raise ConfigError(f'segments[{i}].duration leaves no output frame')
            seg.dur, seg.start = float((end - frames) / portrait.fps), float(frames / portrait.fps)
            frames = end
        else:
            seg.dur = round(seg.dur, 3)
            if frame_grid:
                count = max(1, math.ceil(seg.dur * frame_grid - 0.05))
                seg.dur, seg.start = count / frame_grid, frames / frame_grid
                frames += count
        for c in seg.clips:
            # The portrait planner reserves full measured takes before dropping optional phrases.
            if not portrait and c.id in measured and c.end > seg.dur + 0.002:
                raise ConfigError(f"voice clip '{c.id}' ends at {c.end:.2f}s, past segment end {seg.dur:.2f}s; extend or shorten it")
        if raw_time:
            keys = [(seg.cue(tk), _src_value(sv, fps)) for tk, sv in raw_time]
            for a, src in keys:
                if not math_ok(a) or not math_ok(src) or not 0 <= a <= seg.dur + 0.001 or src < 0:
                    raise ConfigError(f"segment '{sid}': time keys must be within segment duration and use nonnegative source times")
            for (a, _), (b, _) in zip(keys, keys[1:]):
                if b < a:
                    raise ConfigError(f"segment '{sid}': time keys go backwards ({a:.2f} -> {b:.2f}); check cue words")
            seg.time_keys = keys
            seg._check_source(src for _, src in keys)
        elif typ in FOOTAGE:
            seg.time_keys = [(0.0, s0), (seg.dur, s0 + seg.dur * speed)]
            if any(not math_ok(s) or s < 0 for _, s in seg.time_keys):
                raise ConfigError(f"segment '{sid}': source times must be finite and nonnegative")
            seg._check_source(src for _, src in seg.time_keys)
        else:
            seg.time_keys = []
        vk = []
        for tk, v in spec.get("view") or []:
            if isinstance(v, dict):
                v = (v.get("cx", 960), v.get("cy", 540), v.get("z", 1.0))
            value = (float(v[0]), float(v[1]), max(1.0, float(v[2])))
            if not all(math_ok(x) for x in value) or not 0 <= value[0] <= 1920 or not 0 <= value[1] <= 1080:
                raise ConfigError(f"segment '{sid}': view centre must be finite and inside the 1920x1080 canvas")
            vk.append((seg.cue(tk), value))
        seg.view_keys = sorted(vk, key=lambda x: x[0])
        segs.append(seg)
        t0 += seg.dur
    return segs


def total(segs: list[Segment]) -> float:
    return segs[-1].start + segs[-1].dur if segs else 0.0


def _fake_words(text: str, length: float) -> list[dict]:
    toks = re.findall(r"[\u3040-\u30ff\u3400-\u9fff]|[^\s\u3040-\u30ff\u3400-\u9fff]+", text)
    n = max(1, sum(len(t) for t in toks))
    out, t = [], 0.0
    for tok in toks:
        d = length * len(tok) / n
        out.append({"w": tok, "t": round(t, 3), "d": round(d, 3)})
        t += d
    return out


def math_ok(x: float) -> bool:
    return math.isfinite(x)
