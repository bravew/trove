"""Long programs: render and mix one segment at a time, cache each, then join.

A cache key covers everything that changes a segment's pixels or samples, so an interrupted run
resumes and an edited line rebuilds only the segments it touches.
"""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess
import sys
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

import numpy as np
import playbreak
from playbreak.config import ConfigError
from playbreak.media import need, pick_encoder, probe
from playbreak.mix import audio_settings, build_graph, master
from playbreak.render import EncodeError, encode, frame_count
from playbreak.timeline import Segment, clip_paths, total

from .graphics import BroadcastRenderer
from .match import job_file

RATE = 48000


@lru_cache(maxsize=1)
def _code() -> str:
    digest = hashlib.sha256()
    for folder in (Path(__file__).parent, Path(playbreak.__file__).parent):
        for path in sorted(folder.rglob("*.py")) + sorted(folder.rglob("*.yaml")):
            digest.update(path.read_bytes())
    return digest.hexdigest()


def _file(path: Path) -> list | None:
    if not path.is_file():
        return None
    info = path.stat()
    return [path.name, info.st_size, info.st_mtime_ns]


def _key(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()[:32]


def _samples(seg: Segment) -> int:
    return round((seg.start + seg.dur) * RATE) - round(seg.start * RATE)


def transition_of(proj, seg: Segment) -> dict:
    spec = seg.spec.get("transition", {})
    spec = {"type": spec} if isinstance(spec, str) else (spec or {})
    cfg = {**proj.theme.get("transition", {}), **spec}
    cfg.setdefault("type", "cut")
    cfg["duration"] = float(cfg.get("duration", 0.5))
    return cfg


def _video_key(renderer, i: int, fps: float, encoder: str, quality: str, shared) -> str:
    seg = renderer.segs[i]
    edges = [renderer.transition_config(j) if 0 < j < len(renderer.segs) else None for j in (i, i + 1)]
    spec = {k: v for k, v in seg.spec.items() if k not in ("calls", "vo", "duration", "transition")}
    start_frame, end_frame = round(seg.start * fps), round((seg.start + seg.dur) * fps)
    phase = round(start_frame / fps - seg.start, 9)
    return _key([shared, spec, seg.type, end_frame - start_frame, phase, seg.time_keys, seg.view_keys, seg.chapter_no,
                 renderer.operations[seg.id], edges, encoder, quality])


def _concat(paths: list[Path], out: Path) -> None:
    listing = out.with_suffix(".txt")
    listing.write_text("".join("file '{}'\n".format(str(p).replace("'", "'\\''")) for p in paths), encoding="utf-8")
    temp = out.with_name(f".{out.name}")
    run = subprocess.run([need("ffmpeg"), "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
                          "-c", "copy", "-movflags", "+faststart", str(temp)], capture_output=True, text=True)
    if run.returncode:
        raise ConfigError(f"could not join the rendered segments: {run.stderr.strip()[-600:]}")
    temp.replace(out)
    listing.unlink()


def render(proj, segs: list[Segment], *, size: tuple[int, int], fps: float, encoder: str = "auto",
           codec: str = "h264", quality: str = "high", hwaccel: str = "auto") -> dict:
    if not math.isfinite(fps) or not 1 <= fps <= 120:
        raise ConfigError("output fps must be between 1 and 120")
    out = proj.path("build", "video-silent.mp4")
    folder = proj.path("build", "chunks")
    folder.mkdir(parents=True, exist_ok=True)
    cast = proj.spec.get("broadcast") or {}
    logos = [cast.get("logo")] + [t.get("logo") for t in (cast.get("teams") or {}).values()]
    logos += [transition_of(proj, s).get("clip") for s in segs]
    shared = [_code(), {k: v for k, v in proj.spec.items() if k not in ("segments", "voice", "output", "mode")},
              proj.theme, proj.strings, proj.sport, _file(proj.source), size, fps,
              [_file(proj.path(x)) for x in logos if x]]
    chosen = pick_encoder(encoder, codec)
    choices = [chosen] + (["libx265" if codec == "hevc" else "libx264"]
                          if encoder == "auto" and not chosen.startswith("libx") else [])
    for enc in choices:
        renderer = BroadcastRenderer(proj, segs, size, hwaccel)
        paths, rendered = [], 0
        try:
            for i, seg in enumerate(segs):
                frames = range(round(seg.start * fps), round((seg.start + seg.dur) * fps))
                path = folder / f"{_video_key(renderer, i, fps, enc, quality, shared)}.mp4"
                if not path.is_file():
                    print(f"[{i + 1}/{len(segs)}] {seg.id}: {len(frames)} frames ({enc})", file=sys.stderr)
                    temp = folder / f".partial-{path.name}"
                    encode(renderer, temp, enc, fps, quality, frames)
                    temp.replace(path)
                    rendered += 1
                paths.append(path)
        except EncodeError as exc:
            if enc == choices[-1]:
                raise
            print(f"{exc}; retrying with {choices[-1]}.", file=sys.stderr)
            continue
        finally:
            renderer.close()
        _concat(paths, out)
        probe.cache_clear()
        got, expected = probe(str(out)).frames, frame_count(segs, fps)
        if got != expected:
            raise ConfigError(f"joined video has {got} frames, expected {expected}; delete {folder} and render again")
        return {"video": out, "encoder": enc, "rendered": rendered, "reused": len(paths) - rendered}
    raise ConfigError("no working encoder")


def _decode(path_args: list[str]) -> np.ndarray:
    run = subprocess.run([need("ffmpeg"), "-v", "error", *path_args, "-f", "f32le", "-ar", str(RATE), "-ac", "2", "-"],
                         capture_output=True)
    if run.returncode:
        raise ConfigError(f"could not read sound: {run.stderr.decode(errors='replace')[-500:]}")
    return np.frombuffer(run.stdout, np.float32).reshape(-1, 2).copy()


def _segment_audio(proj, seg: Segment, cfg: dict, folder: Path, shared) -> tuple[Path, bool]:
    clips = []
    for clip in seg.clips:
        audio, meta = clip_paths(proj, clip.id)
        data = json.loads(meta.read_text(encoding="utf-8")) if meta.is_file() else {}
        clips.append([clip.at, data.get("fingerprint"), _file(audio), _file(meta)])
    calls = seg.spec.get("calls") or []
    count = _samples(seg)
    path = folder / (_key([shared, seg.type, count, seg.time_keys, seg.spec.get("audio"), calls, clips]) + ".f32")
    if path.is_file() and path.stat().st_size == count * 8:
        return path, False
    inputs, graph = build_graph(proj, [replace(seg, start=0.0)], count / RATE, cfg, seek_source=True)
    temp = folder / f".partial-{path.name}"
    run = subprocess.run([need("ffmpeg"), "-nostdin", "-v", "error", "-y", *inputs, "-filter_complex", graph,
                          "-map", "[premix]", "-f", "f32le", "-c:a", "pcm_f32le", str(temp)],
                         capture_output=True, text=True)
    if run.returncode:
        raise ConfigError(f"segment '{seg.id}': audio mix failed: {run.stderr.strip()[-800:]}")
    data = np.fromfile(temp, np.float32)[: count * 2]
    np.pad(data, (0, count * 2 - len(data))).astype(np.float32).tofile(temp)
    temp.replace(path)
    return path, True


def _effects(proj, segs: list[Segment], cfg: dict, premix: Path) -> None:
    """Add transition sounds across the joins, where no per-segment mix can reach."""
    track = np.memmap(premix, np.float32, mode="r+").reshape(-1, 2)
    cache: dict = {}

    def add(sound: np.ndarray, at: int) -> None:
        a, b = max(0, at), min(len(track), at + len(sound))
        if b > a:
            track[a:b] += sound[a - at:b - at]

    def synth(source: str, filters: str) -> np.ndarray:
        return _decode(["-f", "lavfi", "-i", source, "-af", filters])

    for seg in segs[1:]:
        t = transition_of(proj, seg)
        if t["type"] == "cut" or t["duration"] <= 0:
            continue
        if t.get("sound"):
            if t["sound"] not in cache:
                cache[t["sound"]] = _decode(["-i", str(job_file(proj.root, t["sound"], "transition sound"))])
            add(cache[t["sound"]], round((seg.start - t["duration"] / 2) * RATE))
            continue
        style = cfg.get("transition_sound", "whoosh")
        if style == "none" or not cfg["whoosh"]:
            continue
        # A low swell sits under the venue sound; a noise whoosh is the older, sharper default.
        length = min(max(t["duration"], 0.8), 1.8) if style == "swell" else min(t["duration"], 0.8)
        key = (style, round(length, 3))
        if key not in cache:
            if style == "swell":
                cache[key] = synth(f"sine=f=96:d={length:.6f}:r={RATE}",
                                   f"afade=t=in:d={length * 0.28:.6f},"
                                   f"afade=t=out:st={length * 0.55:.6f}:d={length * 0.45:.6f},"
                                   f"volume={cfg['whoosh']}")
            else:
                half = length / 2
                cache[key] = synth(f"anoisesrc=d={length:.6f}:c=pink:r={RATE}:a=0.24:seed=1969",
                                   f"highpass=f=310,lowpass=f=4400,afade=t=in:d={half:.6f},"
                                   f"afade=t=out:st={half:.6f}:d={half:.6f},volume={cfg['whoosh']}")
        add(cache[key], round((seg.start - length / 2) * RATE))
    if cfg["intro_hit"] and segs[0].spec.get("card") == "intro":
        add(synth(f"sine=f=56:d=0.85:r={RATE}", f"afade=t=in:d=0.035,afade=t=out:st=0.045:d=0.805,volume={cfg['intro_hit']}"),
            round(0.13 * RATE))
    track.flush()


def mix(proj, segs: list[Segment], video: Path | None = None, output: Path | None = None) -> dict:
    video = video or proj.path("build", "video-silent.mp4")
    out = output or proj.path("build", "final.mp4")
    if out.resolve() in (video.resolve(), proj.source.resolve()):
        raise ConfigError("mix output must differ from the source and silent render")
    probe.cache_clear()
    info = probe(str(video))
    duration = info.frames / info.fps
    if abs(total(segs) - duration) > 1 / info.fps + 0.012:
        raise ConfigError(f"silent render is {duration:.3f}s but the timeline is {total(segs):.3f}s; render again")
    cfg = audio_settings(proj)
    raw_audio = {**(proj.theme.get("audio") or {}), **(proj.spec.get("audio") or {})}
    style = str(raw_audio.get("transition_sound", "whoosh"))
    if style not in ("whoosh", "swell", "none"):
        raise ConfigError("audio.transition_sound must be whoosh, swell or none")
    cfg["transition_sound"] = style
    quiet = {**cfg, "whoosh": 0.0, "intro_hit": 0.0}
    folder = proj.path("build", "audio")
    folder.mkdir(parents=True, exist_ok=True)
    shared = [_code(), quiet, _file(proj.source)]
    mixed, paths = 0, []
    for seg in segs:
        path, fresh = _segment_audio(proj, seg, quiet, folder, shared)
        paths.append(path)
        mixed += fresh
    premix = folder / "premix.f32"
    with open(premix, "wb") as sink:
        for path in paths:
            with open(path, "rb") as part:
                shutil.copyfileobj(part, sink)
    _effects(proj, segs, cfg, premix)
    master(need("ffmpeg"), ["-f", "f32le", "-ar", str(RATE), "-ac", "2", "-i", str(premix)], video, out, cfg, duration)
    premix.unlink()
    return {"audio": out, "mixed": mixed, "reused": len(paths) - mixed}
