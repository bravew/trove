"""Produce one portrait coaching short: plan once, then preview, render, mix and record it.

Preview and final read the same frame plan. ``build/manifest.json`` says which file is the
deliverable, which is intermediate and which was left behind by a failed or older run.
"""
from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path

from PIL import Image

from . import coaching, delivery, evidence, media, mix, render, voice
from .config import ConfigError, Project
from .layout import mask_overlay
from .portrait import Frame
from .probe import contact_sheet
from .schedule import schedule, timestamps
from .views import Composer

SILENT = "video-silent.mp4"
# A person sets these after looking and listening. No automated check can.
REVIEW = {"visual": "pending", "listening": "pending", "device": "pending", "independent": "pending"}


@dataclass(frozen=True)
class Short:
    proj: Project
    source: media.MediaInfo
    evidence: evidence.Bundle
    plan: coaching.Plan
    frames: tuple[Frame, ...]
    composer: Composer
    digest: str  # Changes with the script, takes, evidence, frame plan or styling.


# ------------------------------------------------------------------ planning
def review(proj: Project) -> evidence.Bundle:
    """Checks that must pass before any speech is requested."""
    delivery.validate(proj)
    bundle = evidence.load(proj)
    coaching.validate_names(proj, bundle.events)
    return bundle


def require_approval(proj: Project) -> None:
    if proj.portrait.narration and not proj.portrait.approved:
        raise ConfigError("portrait.approved: show the script to the user and set it to true once they accept it")


def _digest(proj: Project, plan: coaching.Plan, frames: tuple[Frame, ...], bundle: evidence.Bundle,
            fonts: dict[str, tuple[str, int] | None]) -> str:
    takes = [voice.sha256(path) for seg in plan.segments for clip in seg.clips
             if (path := voice.clip_paths(proj, clip.id)[0]).is_file()]
    masks = proj.path(proj.portrait.masks).read_text(encoding="utf-8") if proj.portrait.masks else ""
    font_stamps = [(k, v[0], v[1], Path(v[0]).stat().st_mtime_ns if Path(v[0]).is_file() else 0) if v else (k, None)
                   for k, v in sorted(fonts.items())]
    stat = proj.source.stat()
    parts = (sorted(proj.spec.items()), proj.theme, proj.strings, proj.sport, plan.report(), takes, masks,
             font_stamps, [f.source for f in frames], bundle.events, bundle.spans, bundle.cuts,
             stat.st_size, stat.st_mtime_ns)
    return hashlib.sha256(repr(parts).encode()).hexdigest()


def prepare(proj: Project, bundle: evidence.Bundle, *, need_voice: bool) -> Short:
    source = media.probe(str(proj.source))
    plan = coaching.plan(proj, source.fps, need_voice=need_voice)
    timestamps(proj.source, Fraction(source.fps).limit_denominator(1_000_000), source.frames)
    settings = replace(proj.portrait, frames=plan.timing["frames"])
    frames = schedule(settings, plan.segments, source, tuple(bundle.events.values()))
    composer = Composer(proj, bundle, frames, (source.width, source.height), plan.captions)
    return Short(proj, source, bundle, plan, frames, composer, _digest(proj, plan, frames, bundle, composer.fonts))


def preflight(short: Short, size: tuple[int, int]) -> list[str]:
    """Measure every label and pane at the output size. Returns the problems that block a video."""
    problems = short.composer.preflight(size)
    _write(short.proj.path("qa", "preflight.json"),
           {"plan": short.digest, "size": list(size), "layout": short.composer.report(),
            "evidence": short.evidence.report(), "coaching": short.plan.report()})
    return [f"{p['segment']}: {p['item']} {p['problem']}" + (f" ({p['other']})" if p["other"] else "")
            + f" from frame {p['first_frame']}" for p in problems if p["critical"]]


def notices(short: Short) -> list[str]:
    """Visible compromises the author should know about."""
    return [*short.plan.warnings,
            *(f"dropped optional segment '{d['id']}': {d['reason']}" for d in short.plan.dropped),
            *(f"segment '{f['segment']}': {f['requested']} shown as {f['shown']}, {f['reason']}"
              for f in short.composer.fallbacks)]


def require_layout(problems: list[str]) -> None:
    if problems:
        raise ConfigError("unresolved layout: " + "; ".join(problems[:6])
                          + (f"; and {len(problems) - 6} more" if len(problems) > 6 else ""))


# ------------------------------------------------------------------ manifest
def _write(path: Path, value: dict) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(path)


def manifest(proj: Project) -> dict:
    path = proj.path("build", "manifest.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def record(proj: Project, section: str, value: dict) -> None:
    _write(proj.path("build", "manifest.json"), {**manifest(proj), "version": 1, section: value})


def relative(proj: Project, path: Path) -> str:
    path = path.resolve()
    return path.relative_to(proj.root).as_posix() if path.is_relative_to(proj.root) else str(path)


def stale_name(path: Path) -> Path:
    return path.with_name(f"{path.stem}.stale{path.suffix}")


@contextmanager
def delivering(proj: Project, section: str, outputs: list[Path]) -> Iterator[None]:
    """Rename earlier outputs before work starts, so a failed rerun cannot pass one off as new."""
    moved = []
    for path in outputs:
        if path.resolve() == proj.source.resolve():
            raise ConfigError("refusing to overwrite the source video")
        if path.is_file():
            path.replace(stale_name(path))
        if stale_name(path).is_file():
            moved.append(path)

    def stale() -> list[str]:
        return [relative(proj, stale_name(p)) for p in moved if stale_name(p).is_file()]

    record(proj, section, {"status": "running", "stale": stale()})
    try:
        yield
    except BaseException as exc:
        record(proj, section, {"status": "failed", "error": str(exc) or type(exc).__name__, "stale": stale()})
        raise
    for path in moved:
        if path.is_file():
            stale_name(path).unlink(missing_ok=True)  # Replaced by this run, as an overwrite would.
    record(proj, section, {**manifest(proj).get(section, {}), "stale": stale()})


def describe(path: Path) -> dict:
    """Container facts for the manifest, read back from the finished file."""
    info = media.probe(str(path))
    streams = media.streams(path)
    video = next(s for s in streams if s["codec_type"] == "video")
    sound = next((s for s in streams if s["codec_type"] == "audio"), None)
    return {"sha256": voice.sha256(path), "bytes": path.stat().st_size, "duration": info.duration,
            "frames": info.frames, "fps": video["avg_frame_rate"], "width": info.width, "height": info.height,
            "video_codec": video["codec_name"],
            "audio": {"codec": sound["codec_name"], "sample_rate": int(sound["sample_rate"]),
                      "channels": sound["channels"]} if sound else None,
            "embedded_captions": [{"codec": s["codec_name"], "language": s.get("tags", {}).get("language")}
                                  for s in streams if s["codec_type"] == "subtitle"]}


# ------------------------------------------------------------------ outputs
def outputs(proj: Project, output: Path | None = None) -> tuple[Path, Path | None]:
    """The delivered MP4 and its caption file. A silent diagnostic never takes the final's name."""
    silent = not proj.portrait.narration
    video = output or proj.path("build", "diagnostic-silent.mp4" if silent else "final.mp4")
    if video.resolve() == proj.path("build", SILENT).resolve():
        raise ConfigError(f"build/{SILENT} is the intermediate render; choose another output")
    if silent and video.resolve() == proj.path("build", "final.mp4").resolve():
        raise ConfigError("build/final.mp4 is reserved for a narrated final; use diagnostic-silent.mp4 or another path")
    return video, video.with_suffix(".srt") if proj.portrait.srt and not silent else None


def draw(short: Short, cfg: dict, output: Path | None = None) -> Path:
    """Encode the plan and reject it if any drawn frame broke the layout."""
    short.composer.problems.clear()
    path = render.render(short.proj, short.plan.segments, **cfg, output=output, plan=short.frames, pane=short.composer)
    try:
        report = short.composer.report()
        require_layout([f"{p['segment']}: {p['item']} {p['problem']} at frame {p['first_frame']}"
                        for p in report["problems"] if p["critical"]])
    except ConfigError:
        path.unlink()
        raise
    silent = short.proj.path("build", SILENT)
    if path.resolve() == silent.resolve():
        _write(short.proj.path("build", "render.json"), {**cfg, "plan": short.digest})
        record(short.proj, "intermediate", {"role": "intermediate", "path": relative(short.proj, path),
                                            "plan": short.digest, **describe(path)})
    return path


def sound(short: Short, video: Path, output: Path | None = None) -> Path:
    """Mix the planned sound under a render of this same plan."""
    proj = short.proj
    if video.resolve() == proj.path("build", SILENT).resolve():
        try:
            made = json.loads(proj.path("build", "render.json").read_text(encoding="utf-8")).get("plan")
        except (OSError, ValueError) as exc:
            raise ConfigError("no record of the silent render; run `playbreak render` again") from exc
        if made != short.digest:
            raise ConfigError("the silent render is from an older plan; run `playbreak render` again")
    final, srt = outputs(proj, output)
    mix.mix(proj, short.plan.segments, video=video, output=final)
    if srt:
        srt.write_text(short.plan.srt(), encoding="utf-8")
    silent = not proj.portrait.narration
    facts = describe(final)
    record(proj, "final", {
        "status": "unverified", "kind": "silent diagnostic" if silent else "narrated final",
        "path": relative(proj, final), "plan": short.digest, **facts,
        "captions": {"burned": len(short.plan.captions), "srt": relative(proj, srt) if srt else None,
                     "embedded": facts["embedded_captions"]},
        "intermediate": relative(proj, video), "evidence": short.evidence.report().get("status"),
        "review": {"script": "approved" if proj.portrait.approved else "not approved", **REVIEW}})
    return final


def motion(short: Short, cfg: dict) -> Path:
    """The voiced preview: the final's exact frames and sound at a smaller size."""
    proj = short.proj
    path, silent = proj.path("build", "preview.mp4"), proj.path("build", "preview-silent.mp4")
    try:
        draw(short, cfg, silent)
        mix.mix(proj, short.plan.segments, video=silent, output=path)
    finally:
        silent.unlink(missing_ok=True)
    record(proj, "preview", {"status": "complete", "path": relative(proj, path), "plan": short.digest, **describe(path)})
    return path


def stills(short: Short, size: tuple[int, int], hwaccel: str) -> list[Path]:
    """Representative stills, and the same stills under each platform's controls."""
    proj = short.proj
    folder = proj.path("build", "preview")
    names = [f"{s.index + 1:02d}-{s.id}-01.png" for s in short.plan.segments]
    made = [render.preview(proj, short.plan.segments, size, hwaccel, plan=short.frames, pane=short.composer)]
    for mask in short.composer.masks:
        def tiles() -> Iterator[tuple[Image.Image, str]]:
            for name in names:
                with Image.open(folder / name) as image:
                    yield mask_overlay(image, mask), Path(name).stem
        made.append(contact_sheet(tiles(), proj.path("build", f"preview-{mask.name}.jpg")))
    return made


def settle(proj: Project, final: Path, report: dict, *, keep: bool) -> Path:
    """Record the QA verdict. A rejected build gives up the final's name unless `keep`."""
    entry = manifest(proj).get("final", {})
    if entry.get("path") != relative(proj, final) or entry.get("sha256") != voice.sha256(final):
        return final  # Some other file was checked.
    passed = report["numeric_pass"]
    entry["qa"] = {"report": "qa/report.json", "passed": passed,
                   "failed": [c["name"] for c in report["checks"] if not c["pass"]]}
    entry["status"] = ("diagnostic" if entry["kind"] == "silent diagnostic" else "complete") if passed else "rejected"
    if not passed and not keep:
        rejected = final.with_name(f"{final.stem}.rejected{final.suffix}")
        final.replace(rejected)
        srt_rel = (entry.get("captions") or {}).get("srt")
        if srt_rel:
            srt_path = proj.path(srt_rel)
            if srt_path.is_file():
                rejected_srt = srt_path.with_name(f"{srt_path.stem}.rejected{srt_path.suffix}")
                srt_path.replace(rejected_srt)
                entry["captions"]["srt"] = relative(proj, rejected_srt)
        final, entry["path"] = rejected, relative(proj, rejected)
        print(f"QA rejected this build; it was renamed {rejected.name}", file=sys.stderr)
    record(proj, "final", entry)
    return final
