"""Fit a portrait coaching script and its measured takes to an exact frame budget.

The outcome and the four closing beats are always kept. Whole segments marked
``optional: true`` are admitted by descending ``priority`` while they fit. Speech is
never trimmed or accelerated: if it does not fit, planning fails with the deficit.
"""
from __future__ import annotations

import copy
import re
import unicodedata
from dataclasses import asdict, dataclass
from fractions import Fraction

from . import captions, voice
from .config import CLOSING, ConfigError, Project
from .delivery import storyboard
from .portrait import Event, sample
from .timeline import Clip, Segment, _fake_words, build, clips_of

TIMINGS = {"edge": "provider", "provided": "supplied", "aligned": "aligned", "estimated": "estimated"}
# Spec keys that are identifiers, cue expressions or settings, never words on screen or in speech.
_SILENT_KEYS = {"id", "event", "type", "beat", "view", "subject", "role", "target", "track", "color",
                "at", "time", "sync", "duration", "src_start", "freeze"}
_NOT_DISPLAYED = {"segments", "source", "sport", "theme", "theme_overrides", "voice", "portrait",
                  "output", "delivery", "audio", "language"}
_MIN_LIST_SECONDS = 3


@dataclass(frozen=True)
class Plan:
    segments: list[Segment]
    captions: list[captions.Cue]
    checklist: list[dict]
    names: dict
    dropped: list[dict]
    timing: dict
    script: list[dict]
    observation: dict | None
    warnings: list[str]
    fps: Fraction

    def report(self) -> dict:
        return copy.deepcopy({
            "checklist": self.checklist, "observation": self.observation, "names": self.names,
            "dropped": self.dropped, "timing": self.timing, "script": self.script,
            "captions": [{"start": c.start, "end": c.end, "text": c.text,
                          "words": [list(w) for w in c.words]} for c in self.captions],
            "segments": [s.id for s in self.segments], "warnings": self.warnings})

    def srt(self) -> str:
        return captions.srt(self.captions, self.fps)


# ------------------------------------------------------------------ names
def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf").casefold()


def _joins(char: str) -> bool:
    return char.isalnum() and not captions.UNSPACED.match(char)


def _spans(alias: str, text: str) -> list[tuple[int, int]]:
    parts = [re.escape(p) for p in re.split(r"[\s\-_.·・‐-―]+", _fold(alias)) if p]
    if not parts:
        return []
    found = []
    for m in re.finditer(r"[\s\-_.·・‐-―]*".join(parts), text):
        a, b = m.span()
        inside_word = (a and _joins(text[a - 1]) and _joins(text[a])
                       or b < len(text) and _joins(text[b]) and _joins(text[b - 1]))
        if not inside_word:
            found.append((a, b))
    return found


def _mentions(proj: Project, text: str, where: str) -> int:
    """Count focus aliases in `text`; reject every other configured alias."""
    settings = proj.portrait
    folded = _fold(text)
    count = 0
    for alias in sorted(settings.names.get(settings.focus, ()), key=len, reverse=True):
        for a, b in _spans(alias, folded):
            folded = folded[:a] + "\0" * (b - a) + folded[b:]
            count += 1
    for subject, aliases in settings.names.items():
        if subject != settings.focus and any(_spans(alias, folded) for alias in aliases):
            raise ConfigError(f"{where}: names a player other than the focus (portrait.names.{subject}); "
                              "use a role or jersey description instead")
    return count


def _strings(value: object, path: str):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            if key not in _SILENT_KEYS:
                yield from _strings(item, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for i, item in enumerate(value):
            yield from _strings(item, f"{path}[{i}]")


def _spoken(spec: dict, index: int) -> list[Clip]:
    return clips_of(spec, str(spec.get("id") or f"seg{index:02d}"))


def _names(proj: Project, specs: list[dict]) -> dict:
    for path, text in _strings(proj.strings, "strings"):
        _mentions(proj, text, path)
    if proj.portrait.badge:
        _mentions(proj, proj.portrait.badge, "portrait.badge")
    for key, value in proj.spec.items():
        if key not in _NOT_DISPLAYED:
            for path, text in _strings(value, key):
                _mentions(proj, text, path)
    for i, spec in enumerate(specs):
        for path, text in _strings(spec, f"segments[{i}]"):
            _mentions(proj, text, path)
    spoken = sum(_mentions(proj, clip.text, f"voice clip '{clip.id}'")
                 for i, spec in enumerate(specs, 1) for clip in _spoken(spec, i))
    settings = proj.portrait
    if spoken > settings.mentions:
        raise ConfigError(f"narration names the focus player {spoken} times; portrait.mentions allows "
                          f"{settings.mentions}. Shorten the script")
    return {"focus": settings.focus, "allowed": list(settings.names.get(settings.focus, ())),
            "spoken_mentions": spoken, "limit": settings.mentions,
            "human_review": ["Alias checks read text only: check the footage, burned-in graphics and supplied "
                             "images for embedded names."],
            "flagged_segments": [s.get("id") for s in specs if s.get("embedded_names")]}


def validate_names(proj: Project, events: dict[str, Event]) -> dict:
    """Run before synthesis: aliases, mention budget, and reviewed attribution of every named claim.

    A segment that cites an event may name the focus player only when a confirmed event
    attributes it to them. Closing beats are recommendations and are exempt.
    """
    if proj.portrait is None:
        raise ConfigError("name checks need output.profile: portrait-coach")
    specs = proj.spec.get("segments") or []
    report = _names(proj, specs)
    for i, spec in enumerate(specs):
        if "event" not in spec:
            continue
        event = events.get(spec["event"])
        if event is None:
            raise ConfigError(f"segments[{i}].event: unknown reviewed event {spec['event']!r}")
        texts = [text for _, text in _strings(spec, "")] + [c.text for c in _spoken(spec, i + 1)]
        named = any(_mentions(proj, text, f"segments[{i}]") for text in texts)
        if named and spec.get("beat") not in CLOSING and (event.review != "confirmed"
                                                          or event.actor != proj.portrait.focus):
            raise ConfigError(f"segments[{i}]: names the focus player, but event {event.id!r} is not a confirmed "
                              "action of theirs; use neutral wording")
    return report


# ------------------------------------------------------------------ takes and budget
def _takes(proj: Project, specs: list[dict], need_voice: bool) -> dict[str, dict]:
    """Fingerprint-checked sidecars by clip id. Stale takes are fatal when speech is required."""
    out, cache = {}, {}
    for i, spec in enumerate(specs, 1):
        for clip in _spoken(spec, i):
            try:
                out[clip.id] = voice.take(proj, clip, cache)
            except ConfigError:
                if need_voice:
                    raise
    return out


def _frames(proj: Project, segs: list[Segment]) -> int:
    return round((segs[-1].start + segs[-1].dur) * proj.portrait.fps) if segs else 0


def _timeline(proj: Project, specs: list[dict], source_fps: float, need_voice: bool) -> list[Segment]:
    view = copy.copy(proj)
    view.spec = {**proj.spec, "segments": specs}
    segs = build(view, source_fps, need_voice=need_voice, frame_grid=float(proj.portrait.fps))
    proj.source_duration = view.source_duration
    return segs


def _priority(spec: dict, index: int) -> int:
    value = spec.get("priority", 0)
    if type(value) is not int:
        raise ConfigError(f"segments[{index}].priority must be an integer; higher is kept first")
    return value


def _select(proj: Project, source_fps: float, need_voice: bool) -> tuple[list[dict], list[Segment], list[dict]]:
    specs, budget = proj.spec["segments"], proj.portrait.frames
    for i, spec in enumerate(specs):
        for key in ("optional", "hold"):
            if not isinstance(spec.get(key, False), bool):
                raise ConfigError(f"segments[{i}].{key} must be true or false")
    if not budget:
        return specs, _timeline(proj, specs, source_fps, need_voice), []
    chosen = {i for i, spec in enumerate(specs) if not spec.get("optional")}
    if not chosen:
        raise ConfigError("segments: at least one segment must be required")

    def assemble(indices: set[int]) -> list[Segment]:
        return _timeline(proj, [specs[i] for i in sorted(indices)], source_fps, need_voice)

    segs = assemble(chosen)
    used = _frames(proj, segs)
    if used > budget:
        raise ConfigError(f"required segments need {used} frames but portrait.frames is {budget}: deficit "
                          f"{used - budget} frames ({float((used - budget) / proj.portrait.fps):.2f}s). "
                          "Shorten the script")
    dropped = []
    optional = [(-_priority(spec, i), i) for i, spec in enumerate(specs) if spec.get("optional")]
    for rank, i in sorted(optional):
        trial = assemble(chosen | {i})
        if _frames(proj, trial) <= budget:
            chosen.add(i)
            segs = trial
            continue
        dropped.append({"id": specs[i].get("id"), "priority": -rank, "event": specs[i].get("event"),
                        "reason": "over frame budget", "over_frames": _frames(proj, trial) - budget,
                        "text": [clip.text for clip in _spoken(specs[i], i + 1)]})
    return [specs[i] for i in sorted(chosen)], segs, dropped


def _holder(specs: list[dict], dropped: list[dict]) -> int | None:
    marked = [i for i, spec in enumerate(specs) if spec.get("hold")]
    if marked:
        if specs[marked[-1]].get("freeze") is None:
            raise ConfigError(f"segment '{specs[marked[-1]].get('id')}': hold: true needs a freeze")
        return marked[-1]
    if dropped:  # Room left by dropped phrases extends the frozen final list.
        return next((i for i, s in enumerate(specs) if s.get("beat") == "cue" and s.get("freeze") is not None), None)
    return None


def _fill(proj: Project, specs: list[dict], segs: list[Segment], dropped: list[dict],
          source_fps: float, need_voice: bool) -> tuple[list[dict], list[Segment], int]:
    """Make up unused frames on a frozen picture, keeping the requested duration exact."""
    budget, fps = proj.portrait.frames, proj.portrait.fps
    if not budget:
        return specs, segs, 0
    spare = budget - _frames(proj, segs)
    if not spare:
        return specs, segs, 0
    index = _holder(specs, dropped)
    if index is not None:
        count = round(segs[index].dur * fps)
        for _ in range(3):  # Cumulative nearest-frame rounding can move by one.
            count += budget - _frames(proj, segs)
            specs = [{**s, "duration": float(count / fps)} if i == index else s for i, s in enumerate(specs)]
            segs = _timeline(proj, specs, source_fps, need_voice)
            if _frames(proj, segs) == budget:
                return specs, segs, spare
    raise ConfigError(f"segments fill {budget - spare} of {budget} frames: add {spare} frames of duration "
                      "or mark a freeze segment hold: true")


def _bounds(proj: Project, seg: Segment) -> tuple[int, int]:
    fps = proj.portrait.fps
    return round(seg.start * fps), round((seg.start + seg.dur) * fps)


def _voice_clips(proj: Project, segs: list[Segment], takes: dict[str, dict],
                 warnings: list[str]) -> tuple[list[dict], list[captions.Cue]]:
    """Attach retained words to each clip, require every take to fit, and caption it."""
    fps = proj.portrait.fps
    rows, cues, short = [], [], []
    for seg in segs:
        first, end = _bounds(proj, seg)
        for clip in seg.clips:
            data = takes.get(clip.id)
            aligned = captions.align(clip.text, data["words"]) if data else None
            kind = TIMINGS[data["timing"]] if data else "estimated"
            if data and kind == "supplied" and aligned is None:
                raise ConfigError(f"voice clip '{clip.id}': supplied word timings do not spell the script; "
                                  "correct the words file or the text")
            if data and aligned is None:
                kind = "estimated"
            if data:
                # Estimated boundaries cannot show where speech stops, so the whole take is reserved.
                extent = float(data["duration"] if kind == "estimated" else data["speech_end"])
            else:
                room = seg.dur - clip.at
                extent = max(1.5, len(clip.text) / 14.0)
                if extent > room:
                    warnings.append(f"voice clip '{clip.id}': unmeasured speech may not fit its segment")
                    extent = max(room, 0.001)
            if aligned is None:
                clip.words = _fake_words(clip.text, extent)
                aligned = captions.align(clip.text, clip.words)
                if aligned is None:
                    raise ConfigError(f"voice clip '{clip.id}': narration has no words to caption")
            else:
                clip.words = data["words"]
            clip.length = extent
            start = sample(first, fps) + round(clip.at * 48000)
            stop = start + round(extent * 48000)
            if start >= sample(end, fps):
                raise ConfigError(f"voice clip '{clip.id}' starts after its segment ends")
            if stop > sample(end, fps):
                short.append((clip.id, (stop - sample(end, fps)) / 48000))
                continue
            rows.append({"id": clip.id, "segment": seg.id, "timing": kind,
                         "provider": data["provider"] if data else None,
                         "start_sample": start, "end_sample": stop})
            cues += captions.cues(clip.text, captions.tokens(clip.text, aligned, start), fps, end,
                                  highlight=kind != "estimated")
    if short:
        detail = ", ".join(f"'{clip}' by {over:.2f}s" for clip, over in short)
        raise ConfigError(f"required speech exceeds its time: {detail}; deficit {sum(o for _, o in short):.2f}s. "
                          "Shorten the script or give the segment more frames")
    rows.sort(key=lambda r: r["start_sample"])
    for before, after in zip(rows, rows[1:]):
        if after["start_sample"] < before["end_sample"]:
            raise ConfigError(f"voice clips '{before['id']}' and '{after['id']}' overlap by "
                              f"{(before['end_sample'] - after['start_sample']) / 48000:.2f}s")
    return rows, captions.arrange(cues)


def _close(proj: Project, segs: list[Segment]) -> tuple[list[dict], dict | None]:
    """Timed recommendations, kept apart from the observed outcome."""
    checklist, observation = [], None
    for seg in segs:
        first, end = _bounds(proj, seg)
        beat = seg.spec.get("beat")
        if beat == "outcome":
            observation = {"kind": "observation", "segment": seg.id, "event": seg.spec.get("event"),
                           "start": first, "end": end}
        if beat not in CLOSING:
            continue
        text = seg.spec["instruction"].strip()
        limit = 40 if captions.UNSPACED.search(text) else 80
        if len(text) > limit:
            raise ConfigError(f"segment '{seg.id}'.instruction: keep to {limit} characters for a readable list")
        item = {"kind": "recommendation", "beat": beat, "segment": seg.id, "start": first, "end": end,
                "label": proj.strings.get(f"beat_{beat}", beat.upper()), "instruction": text}
        if beat == "drill":
            item.update(reps=seg.spec["reps"], target=seg.spec["target"])
        if beat == "cue" and end - first < _MIN_LIST_SECONDS * proj.portrait.fps:
            raise ConfigError(f"segment '{seg.id}': show the final list for at least {_MIN_LIST_SECONDS}s")
        checklist.append(item)
    return checklist, observation


def plan(proj: Project, source_fps: float, *, need_voice: bool = True) -> Plan:
    """The retained segments, captions and report for one exact-length portrait render.

    Raises ConfigError for stale or missing takes (unless `need_voice` is False), speech that
    does not fit, overlaps, a budget that cannot be met exactly, or a disallowed name.
    """
    if proj.portrait is None:
        raise ConfigError("coaching plans need output.profile: portrait-coach")
    storyboard(proj)
    need_voice = need_voice and proj.portrait.narration
    takes = _takes(proj, proj.spec["segments"], need_voice)
    specs, segs, dropped = _select(proj, source_fps, need_voice)
    specs, segs, held = _fill(proj, specs, segs, dropped, source_fps, need_voice)
    names = _names(proj, specs)
    warnings: list[str] = []
    clips, cues = _voice_clips(proj, segs, takes, warnings)
    checklist, observation = _close(proj, segs)
    fps, frames = proj.portrait.fps, proj.portrait.frames or _frames(proj, segs)
    rows = []
    for seg in segs:
        first, end = _bounds(proj, seg)
        rows.append({"id": seg.id, "start": first, "end": end,
                     "start_sample": sample(first, fps), "end_sample": sample(end, fps)})
    timing = {"fps": str(fps), "frames": frames, "duration": float(frames / fps), "sample_rate": 48000,
              "samples": sample(frames, fps), "held_frames": held, "segments": rows, "clips": clips}
    script = [{"segment": s.id, **{k: v for k, v in asdict(c).items() if k in ("id", "role", "text")}}
              for s in segs for c in sorted(s.clips, key=lambda c: c.at)]
    return Plan(segs, cues, checklist, names, dropped, timing, script, observation, warnings, fps)
