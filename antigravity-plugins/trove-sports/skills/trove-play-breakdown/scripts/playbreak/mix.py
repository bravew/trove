"""Mix time-warped venue sound, ducked commentary beds and synthesised stingers."""
from __future__ import annotations

import json
import math
import re
import subprocess
import tempfile
from pathlib import Path

from .config import ConfigError, Project
from .media import need, probe
from .portrait import sample
from .timeline import FOOTAGE, Segment, clip_paths, total

STEREO = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
# Social mastering. AAC can overshoot the limiter, so the encode aims below the delivered ceiling.
# Stacked shots change on hard cuts, so there is no transition for a whoosh to accompany.
PORTRAIT_AUDIO = {"target_lufs": -14, "true_peak": -1.0, "aac_headroom": 1.0, "whoosh": 0}
BROADCAST_WHOOSH = 0.28


def audio_settings(proj: Project) -> dict:
    cfg = dict(proj.theme.get("audio", {}))
    if getattr(proj, "portrait", None):
        # The profile outranks the theme preset; the project's own settings outrank the profile.
        cfg.update(PORTRAIT_AUDIO)
        if getattr(proj.portrait, "presentation", "split") == "broadcast":
            cfg["whoosh"] = BROADCAST_WHOOSH  # Chapter stingers sweep across the cut.
        cfg.update((proj.spec.get("theme_overrides") or {}).get("audio") or {})
    cfg.update(proj.spec.get("audio") or {})
    values = {k: float(cfg.get(k, v)) for k, v in {"target_lufs": -16, "true_peak": -1.5, "vo_gain": 1,
              "live_bed": 0.55, "replay_bed": 0, "room_tone": 0, "whoosh": 0.35, "intro_hit": 0.6,
              "duck_threshold": 0.06, "duck_ratio": 5, "aac_headroom": 0}.items()}
    if not all(math.isfinite(x) for x in values.values()):
        raise ConfigError("audio levels must be finite")
    if not -70 <= values["target_lufs"] <= -5 or not -9 <= values["true_peak"] <= 0:
        raise ConfigError("audio.target_lufs must be -70..-5; audio.true_peak must be -9..0")
    if not 0 <= values["aac_headroom"] <= 3 or values["true_peak"] - values["aac_headroom"] < -9:
        raise ConfigError("audio.aac_headroom must be 0..3 and leave true_peak minus headroom at -9 or above")
    if any(values[k] < 0 for k in ("vo_gain", "live_bed", "replay_bed", "room_tone", "whoosh", "intro_hit")):
        raise ConfigError("audio gain controls must not be negative")
    if not 0.000976563 <= values["duck_threshold"] <= 1 or not 1 <= values["duck_ratio"] <= 20:
        raise ConfigError("audio.duck_threshold must be 0.000976563..1; audio.duck_ratio must be 1..20")
    return values


def _run(cmd: list[str]) -> str:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode:
        raise ConfigError(f"FFmpeg audio operation failed: {proc.stderr.strip()[-1200:]}")
    return proc.stderr


def loudness(ffmpeg: str, path: Path, target: float = -16.0, peak: float = -1.5) -> dict:
    log = _run([ffmpeg, "-nostdin", "-hide_banner", "-v", "info", "-i", str(path), "-map", "0:a:0",
                "-af", f"loudnorm=I={target}:TP={peak}:LRA=11:print_format=json", "-f", "null", "-"])
    return _levels(log)


def _levels(log: str) -> dict:
    blocks = re.findall(r"\{\s*\"input_i\"\s*:.*?\}", log, flags=re.S)
    if not blocks:
        raise ConfigError("FFmpeg did not report loudnorm measurements")
    return json.loads(blocks[-1])


def _atempo(speed: float) -> list[str]:
    ratio = abs(speed)
    parts = []
    while ratio > 2:
        ratio /= 2
        parts.append("atempo=2")
    while ratio < 0.5:
        ratio *= 2
        parts.append("atempo=0.5")
    if abs(ratio - 1) > 1e-5:
        parts.append(f"atempo={ratio:.8f}")
    return parts


def _delay(seconds: float) -> str:
    # Reset timestamps to sample count: some FFmpeg builds otherwise truncate amix
    # when asynchronous delayed branches first begin producing frames.
    return f"adelay={max(0, round(seconds * 48000))}S:all=1,asetpts=N/SR/TB"


def _windows(seg: Segment) -> list[tuple[float, float, float, float]]:
    if seg.type not in FOOTAGE or not seg.time_keys:
        return []
    keys = [(0, seg.src_at(0)), *seg.time_keys, (seg.dur, seg.src_at(seg.dur))]
    return [(a, b, u, v) for (a, u), (b, v) in zip(keys, keys[1:]) if b - a > 0.01]


def _room_length(seg: Segment) -> float:
    return seg.dur if seg.type in FOOTAGE and seg.type != "live" else 0.0


def _window_filter(length: float, fade: float = 0.12) -> list[str]:
    fade = min(fade, length / 2)
    return [f"apad=whole_dur={length:.6f}", f"atrim=duration={length:.6f}",
            f"afade=t=in:d={fade:.6f}", f"afade=t=out:st={length - fade:.6f}:d={fade:.6f}"]


def _bus(graph: list[str], names: list[str], output: str, duration: float, *, first: bool = False) -> str:
    if not names:
        raise ConfigError("internal error: audio bus without inputs")
    labels = "".join(f"[{label}]" for label in names)
    graph.append(f"{labels}amix=inputs={len(names)}:duration={'first' if first else 'longest'}:normalize=0,"
                 f"apad=whole_dur={duration:.6f},atrim=duration={duration:.6f}[{output}]")
    return output


def _bounds(proj: Project, seg: Segment) -> tuple[float, float]:
    """Segment start and length in seconds; portrait snaps both to absolute 48 kHz frame boundaries."""
    portrait = getattr(proj, "portrait", None)
    if not portrait:
        return seg.start, seg.dur
    first = sample(round(seg.start * portrait.fps), portrait.fps)
    end = sample(round((seg.start + seg.dur) * portrait.fps), portrait.fps)
    return first / 48000, (end - first) / 48000


def voice_gain(cfg: dict, spec: dict | str | None, clip_id: str) -> float:
    """Effective commentary gain shared by delivery checks and the mixer."""
    gain = cfg["vo_gain"] * float(spec.get("gain", 1) if isinstance(spec, dict) else 1)
    if not math.isfinite(gain) or gain < 0:
        raise ConfigError(f"voice clip '{clip_id}': gain must be finite and nonnegative")
    return round(gain, 6)  # the precision of the mixer's volume= filter


def build_graph(proj: Project, segs: list[Segment], duration: float, cfg: dict, *,
                seek_source: bool = False) -> tuple[list[str], str]:
    """Inputs and filter graph producing [premix]. `seek_source` skips decoding unused source audio."""
    src = probe(str(proj.source))
    inputs, graph, voices, beds, effects = [], [], [], [], []
    n = 0

    def add_input(path: Path, *, loop: bool = False, seek: float = 0.0) -> int:
        nonlocal n
        index, n = n, n + 1
        inputs.extend([*(["-stream_loop", "-1"] if loop else []), *(["-ss", f"{seek:.6f}"] if seek else []),
                       "-i", str(path)])
        return index

    for seg in segs:
        begin, length = _bounds(proj, seg)
        calls = seg.spec.get("calls") or []
        for cl in seg.clips:
            spec = seg.spec.get("vo") if cl.id == seg.id else calls[int(cl.id.rsplit(".", 1)[1]) - 1]
            gain = voice_gain(cfg, spec, cl.id)
            if gain == 0:
                continue
            audio, _ = clip_paths(proj, cl.id)
            index = add_input(audio)
            out = f"v{index}"
            graph.append(f"[{index}:a:0]{STEREO},asetpts=PTS-STARTPTS,atrim=duration={max(0.001, length - cl.at):.6f},"
                         f"volume={gain:.6f},{_delay(begin + cl.at)}[{out}]")
            voices.append(out)
    windows = []
    room = []
    if src.has_audio:
        for seg in segs:
            audio = seg.spec.get("audio") or {}
            if audio is False or seg.spec.get("audio") is False:
                continue
            gain = float(audio.get("bed", cfg["live_bed" if seg.type == "live" else "replay_bed"]))
            ambience = float(audio.get("room_tone", cfg["room_tone"]))
            if any(not math.isfinite(v) or v < 0 for v in (gain, ambience)):
                raise ConfigError(f"segment '{seg.id}': audio levels must be finite and nonnegative")
            for a, b, u, v in _windows(seg):
                rate = (v - u) / (b - a)
                # No arbitrary repeated fragments on a hold. A separately filtered bed handles room tone.
                if gain and 0.05 <= abs(rate) <= 32 and min(u, v) < src.duration:
                    windows.append((_bounds(proj, seg)[0] + a, b - a, min(u, v), min(src.duration, max(u, v)), rate, gain))
            if ambience and (length := _room_length(seg)) > 0:
                room.append((_bounds(proj, seg)[0], length, ambience))
        if windows:
            origin = max(0.0, min(w[2] for w in windows) - 1.0) if seek_source else 0.0
            index = add_input(proj.source, seek=origin)
            if len(windows) > 1:
                graph.append(f"[{index}:a:0]asplit={len(windows)}" + "".join(f"[s{i}]" for i in range(len(windows))))
            for i, (when, length, start, end, speed, gain) in enumerate(windows):
                source = f"s{i}" if len(windows) > 1 else f"{index}:a:0"
                out = f"bed{i}"
                # Reverse clips before atempo so cuts stay at authored video times.
                chain = [f"atrim=start={start - origin:.6f}:end={end - origin:.6f}", "asetpts=PTS-STARTPTS", STEREO,
                         *(["areverse"] if speed < 0 else []), *_atempo(speed), *_window_filter(length),
                         f"volume={gain:.6f}", _delay(when)]
                graph.append(f"[{source}]{','.join(chain)}[{out}]")
                beds.append(out)
        if room:
            index = add_input(proj.source, loop=True)
            length = max(length for _, length, _ in room)
            graph.append(f"[{index}:a:0]atrim=duration={length:.6f},asetpts=PTS-STARTPTS,{STEREO},lowpass=f=720[room]")
            if len(room) > 1:
                graph.append(f"[room]asplit={len(room)}" + "".join(f"[r{i}]" for i in range(len(room))))
            for i, (when, length, gain) in enumerate(room):
                out = f"room{i}"
                graph.append(f"[{f'r{i}' if len(room) > 1 else 'room'}]{','.join(_window_filter(length, 0.45))},"
                             f"volume={gain:.6f},{_delay(when)}[{out}]")
                beds.append(out)
    if cfg["whoosh"]:
        for i, seg in enumerate(segs[1:], 1):
            override = seg.spec.get("transition")
            defaults = proj.theme.get("transition", {})
            transition = override if isinstance(override, str) else (override or {}).get("type", defaults.get("type", "cut"))
            length = float((override or {}).get("duration", defaults.get("duration", 0.5))) if not isinstance(override, str) else float(defaults.get("duration", 0.5))
            if getattr(getattr(proj, "portrait", None), "presentation", "split") == "broadcast":
                transition, length = "stinger", 0.8
            if transition == "cut" or length <= 0:
                continue
            begin = _bounds(proj, seg)[0]
            length = min(length, 0.8, begin * 2)
            half = length / 2
            name = f"whoosh{i}"
            graph.append(f"anoisesrc=d={length:.6f}:c=pink:r=48000:a=0.24:seed={1969 + i},highpass=f=310,lowpass=f=4400,"
                         f"afade=t=in:d={half:.6f},afade=t=out:st={half:.6f}:d={half:.6f},{STEREO},"
                         f"volume={cfg['whoosh']},{_delay(begin - half)}[{name}]")
            effects.append(name)
    if cfg["intro_hit"] and (segs[0].type == "title" or segs[0].spec.get("presentation") == "title"):
        graph.append(f"sine=f=56:d=0.85:r=48000,afade=t=in:d=0.035,afade=t=out:st=0.045:d=0.805,{STEREO},"
                     f"volume={cfg['intro_hit']},{_delay(0.13)}[hit]")
        effects.append("hit")
    output = effects
    if voices and beds and cfg["duck_ratio"] > 1:
        _bus(graph, voices, "voice", duration)
        _bus(graph, beds, "venue", duration)
        graph.append("[voice]asplit=2[narration][detector]")
        graph.append(f"[venue][detector]sidechaincompress=threshold={cfg['duck_threshold']}:ratio={cfg['duck_ratio']}:"
                     "attack=25:release=260[ducked]")
        output += ["narration", "ducked"]
    else:
        output += voices + beds
    graph.append(f"anullsrc=r=48000:cl=stereo:d={duration:.6f},{STEREO}[silence]")
    _bus(graph, ["silence", *output], "premix", duration, first=True)
    return inputs, ";".join(graph)


def master(ffmpeg: str, audio: list[str], video: Path, out: Path, cfg: dict, duration: float) -> Path:
    """Two-pass loudness on `audio` (FFmpeg input arguments), then mux it beside the copied video."""
    target, peak = cfg["target_lufs"], cfg["true_peak"] - cfg.get("aac_headroom", 0)
    log = _run([ffmpeg, "-nostdin", "-hide_banner", "-v", "info", *audio, "-map", "0:a:0",
                "-af", f"loudnorm=I={target}:TP={peak}:LRA=11:print_format=json", "-f", "null", "-"])
    levels = _levels(log)
    keys = {"input_i": "measured_I", "input_tp": "measured_TP", "input_lra": "measured_LRA",
            "input_thresh": "measured_thresh", "target_offset": "offset"}
    output_filter = "anull"
    if all(math.isfinite(float(levels[k])) for k in keys):
        stats = ":".join(f"{dest}={levels[key]}" for key, dest in keys.items())
        output_filter = f"loudnorm=I={target}:TP={peak}:LRA=11:{stats}:linear=true"
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        final = Path(tmp) / "final.mp4"
        # loudnorm runs at 192 kHz; return to 48 kHz before the sample-exact pad and trim. An output
        # -t is left out: with the filter's latency it dropped the last audio frame of long mixes.
        samples = round(duration * 48000)
        _run([ffmpeg, "-nostdin", "-v", "error", "-y", "-i", str(video), *audio,
              "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-af",
              f"{output_filter},aresample=48000,apad=whole_len={samples},atrim=end_sample={samples}",
              "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
              "-movflags", "+faststart", str(final)])
        final.replace(out)
    return out


def premix(proj: Project, segs: list[Segment], duration: float, path: Path) -> None:
    """Render the intended mix, before mastering, as a stereo 48 kHz float WAV for delivery and QA.

    A portrait file holds exactly round(duration * 48000) samples per channel, and a silent
    portrait diagnostic is digital silence: no speech, venue sound or effects.
    """
    portrait = getattr(proj, "portrait", None)
    if portrait and not portrait.narration:
        inputs, graph = [], f"anullsrc=r=48000:cl=stereo:d={duration:.8f},{STEREO}[premix]"
    else:
        inputs, graph = build_graph(proj, segs, duration, audio_settings(proj))
    output = "premix"
    if portrait:
        samples = round(duration * 48000)
        graph += f";[premix]apad=whole_len={samples},atrim=end_sample={samples}[exact]"
        output = "exact"
    path.parent.mkdir(parents=True, exist_ok=True)
    _run([need("ffmpeg"), "-nostdin", "-v", "error", "-y", *inputs, "-filter_complex", graph,
          "-map", f"[{output}]", "-ar", "48000", "-c:a", "pcm_f32le", str(path)])


def mix(proj: Project, segs: list[Segment], video: Path | None = None, output: Path | None = None) -> Path:
    video = video or proj.path("build", "video-silent.mp4")
    out = output or proj.path("build", "final.mp4")
    if out.resolve() in (video.resolve(), proj.source.resolve()):
        raise ConfigError("mix output must differ from the source and silent render")
    info = probe(str(video))
    duration = info.frames / info.fps
    portrait = getattr(proj, "portrait", None)
    if portrait:
        frames = portrait.frames or round(total(segs) * portrait.fps)
        if (info.frames != frames or abs(info.fps - float(portrait.fps)) > 0.01
                or round(total(segs) * portrait.fps) != frames):
            raise ConfigError(f"silent render and timeline must both hold {frames} frames at "
                              f"{portrait.fps} fps; plan and render again")
        duration = sample(frames, portrait.fps) / 48000
    elif abs(total(segs) - duration) > 1 / info.fps + 0.012:
        raise ConfigError(f"silent render duration {duration:.3f}s does not match current timeline {total(segs):.3f}s; re-render")
    cfg = audio_settings(proj)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        pcm = Path(tmp) / "premix.wav"
        premix(proj, segs, duration, pcm)
        master(need("ffmpeg"), ["-i", str(pcm)], video, out, cfg, duration)
    return out
