"""Command-line workflow for reviewing and producing a play breakdown."""
from __future__ import annotations

import argparse
import json
import math
import platform
import shutil
import sys
from dataclasses import asdict
from importlib.util import find_spec
from pathlib import Path

import cv2
import yaml

from . import delivery, enhance, kokoro, media, mix, mlx_voice, probe, qa, render, timeline, track, voice, voice_models
from .config import ConfigError, Project, list_presets


def _hardware(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--hwaccel", choices=("auto", "none", "videotoolbox", "cuda", "qsv", "vaapi"),
                        help="decode policy (default: auto; none forces software)")


def _video_options(parser: argparse.ArgumentParser) -> None:
    _hardware(parser)
    parser.add_argument("--size", help="4k, 1080p, 720p, 540p or even WxH (16:9)")
    parser.add_argument("--fps", type=float, help="output frames per second (default: 30)")
    parser.add_argument("--encoder", choices=("auto", "libx264", "libx265", "h264_videotoolbox", "hevc_videotoolbox",
                                               "h264_nvenc", "hevc_nvenc", "h264_qsv", "hevc_qsv", "h264_vaapi", "hevc_vaapi"),
                        help="encoder override (default: auto)")
    parser.add_argument("--codec", choices=("h264", "hevc"), help="codec preference for auto encoder selection")
    parser.add_argument("--quality", choices=("draft", "standard", "high"))
    parser.add_argument("--output", type=Path, help="MP4 output path (relative to the job unless absolute)")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="playbreak", description="Inspect sports footage and render a broadcast-style analysis.")
    commands = parser.add_subparsers(dest="command", required=True)
    doctor = commands.add_parser("doctor", help="check FFmpeg, actual hardware encoders, and available providers")
    doctor.add_argument("--json", action="store_true", help="print a JSON capability report")
    new = commands.add_parser("init", help="write a starter project.yaml without modifying the source")
    new.add_argument("job", type=Path)
    new.add_argument("--source", type=Path, required=True)
    new.add_argument("--sport", default="generic", help="preset or YAML path: " + ", ".join(list_presets("sports")))
    new.add_argument("--theme", default="broadcast-pro", help="preset or YAML path: " + ", ".join(list_presets("themes")))
    new.add_argument("--language", default="en", help="language preset: " + ", ".join(list_presets("strings")))
    new.add_argument("--force", action="store_true", help="replace an existing project.yaml")
    models = commands.add_parser("models", help="manage opt-in super-resolution and local voice models")
    model_cmds = models.add_subparsers(dest="model_command", required=True)
    model_cmds.add_parser("list", help="show model locations, sizes and registered voice models")
    speech = model_cmds.add_parser("voice", help="reuse or download a local voice model into a folder you choose")
    speech.add_argument("provider", choices=tuple(voice_models.CATALOG))
    speech.add_argument("--dir", type=Path, required=True,
                        help="folder to hold the model, for example on a drive with space; an existing model is reused")
    speech.add_argument("--yes", action="store_true", help="download after the user approved the size and folder")
    fetch = model_cmds.add_parser("fetch", help="download a model explicitly, never during render")
    fetch.add_argument("name", choices=tuple(enhance.SR_FILE))
    fetch.add_argument("scale", type=int, choices=(2, 3, 4, 8))

    inspect = commands.add_parser("probe", help="source metadata, contact sheet, native grid or zoomed tiles")
    inspect.add_argument("job")
    inspect.add_argument("mode", nargs="?", choices=None, default="sheet", metavar="{info,sheet,grid,zoom}")
    inspect.add_argument("--start", type=float, default=0.0, help="first source second")
    inspect.add_argument("--end", type=float, help="last source second")
    inspect.add_argument("--step", type=float, help="source seconds between tiles")
    inspect.add_argument("--at", nargs="+", action="extend", type=float, metavar="SECOND", help="explicit source second(s)")
    inspect.add_argument("--center", nargs=2, type=float, metavar=("X", "Y"), default=(960, 540))
    inspect.add_argument("--zoom", type=float, default=2.0)
    inspect.add_argument("--samples", type=int, default=12)
    inspect.add_argument("--columns", type=int, default=4)
    inspect.add_argument("--spacing", type=int, default=120, help="grid spacing in design pixels")
    _hardware(inspect)

    tracking = commands.add_parser("track", help="seed ball/player tracking or fit ball flights")
    tracking.add_argument("job")
    tracking.add_argument("mode", metavar="{ball,player,fit}")
    tracking.add_argument("--id", help="track name (default: ball or player)")
    tracking.add_argument("--seed", nargs=3, action="append", type=float, metavar=("FRAME", "X", "Y"),
                         help="repeatable seed on integer source frame; bottom-centre foot point for player")
    tracking.add_argument("--start", type=int, help="first source frame (inclusive)")
    tracking.add_argument("--end", type=int, help="final source frame (inclusive)")
    tracking.add_argument("--radius", type=float, help="design-pixel search radius; sizes local foot region for player")
    tracking.add_argument("--contacts", nargs="+", type=int, default=[], metavar="FRAME", help="fit split points in source frames")
    tracking.add_argument("--degree", type=int, default=2, help="fit polynomial degree, 1 to 3")
    tracking.add_argument("--max-error", type=float, default=22.0, help="fit outlier threshold in design px")
    _hardware(tracking)

    preflight = commands.add_parser("check", help="check default narration and fitted trails before synthesis or rendering")
    preflight.add_argument("job", type=Path)
    spoken = commands.add_parser("voice", help="prepare cached narration clips and word timings")
    spoken.add_argument("job", type=Path)
    spoken.add_argument("--provider", choices=voice.PROVIDERS)
    spoken.add_argument("--force", action="store_true", help="regenerate even when inputs match the cache")
    stills = commands.add_parser("preview", help="render representative segment and cue stills/contact sheet")
    stills.add_argument("job", type=Path)
    stills.add_argument("--size", default="540p")
    stills.add_argument("--require-voice", action="store_true", help="reject approximate timings from missing voice clips")
    _hardware(stills)
    video = commands.add_parser("render", help="encode the storyboard as silent video (generate narration first)")
    video.add_argument("job", type=Path)
    _video_options(video)
    mixing = commands.add_parser("mix", help="mix narrated sound and stream-copy the silent video")
    mixing.add_argument("job", type=Path)
    mixing.add_argument("--video", type=Path, help="silent MP4 path relative to job unless absolute")
    mixing.add_argument("--output", type=Path, help="final MP4 path relative to job unless absolute")
    checks = commands.add_parser("qa", help="measure the delivered MP4 and extract a visual review sheet")
    checks.add_argument("job", type=Path)
    checks.add_argument("--video", type=Path, help="delivered MP4 path relative to job unless absolute")
    checks.add_argument("--size", help="expected size (otherwise read render settings when available)")
    checks.add_argument("--fps", type=float, help="expected output frame rate")
    checks.add_argument("--samples", type=int, default=12)
    checks.add_argument("--min-silence", type=float, default=1.25, help="minimum silence span to report (seconds)")
    checks.add_argument("--noise", type=float, default=-48, help="silence threshold in dB")
    _hardware(checks)
    complete = commands.add_parser("build", help="generate voice, render video, mix audio and perform numeric QA")
    complete.add_argument("job", type=Path)
    complete.add_argument("--provider", choices=voice.PROVIDERS)
    complete.add_argument("--force-voice", action="store_true")
    _video_options(complete)
    return parser


def _doctor(as_json: bool) -> int:
    binaries = {cmd: shutil.which(cmd) for cmd in ("ffmpeg", "ffprobe", "say")}
    report = media.hw_report() if binaries["ffmpeg"] else {"os": platform.system(), "encoders": [], "decode": None, "libx264": False}
    native = {"Darwin": "say" if binaries["say"] else None, "Windows": "sapi"}.get(platform.system())
    report.update({"tools": binaries, "opencv": cv2.__version__, "super_resolution": hasattr(cv2, "dnn_superres"),
                   "voice": {"edge": "online; network not tested", "say": bool(binaries["say"]),
                             "sapi": platform.system() == "Windows", "offline": native,
                             "mlx": bool(mlx_voice.supported_host() and find_spec("mlx_audio")),
                             "kokoro": kokoro.runtime_ready(), "file": True},
                   "voice_models": voice_models.status()})
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        print(f"{report['os']} | OpenCV {report['opencv']} | FFmpeg: {binaries['ffmpeg'] or 'missing'} | ffprobe: {binaries['ffprobe'] or 'missing'}")
        print(f"Preferred decode: {report['decode'] or 'software'} (checked against footage when used)")
        print("Working hardware encoders: " + (", ".join(report["encoders"]) or "none"))
        print(f"libx264 fallback: {'available' if report['libx264'] else 'not available'}")
        v = report["voice"]
        state = lambda ok: "available" if ok else "not available"  # noqa: E731
        print(f"Voice: edge (online), file, offline -> {v['offline'] or 'none on this OS'}, "
              f"say ({state(v['say'])}), sapi ({state(v['sapi'])}), "
              f"mlx ({state(v['mlx'])}; Apple Silicon Metal), kokoro ({state(v['kokoro'])}; CPU, sherpa-onnx 1.x)")
        for name, saved in report["voice_models"].items():
            print(f"Voice model {name}: " + (f"{saved['folder']} ({'ready' if saved['ready'] else 'missing or incomplete'})"
                                             if saved["folder"] else "none registered (playbreak models voice)"))
        print(f"OpenCV SR: {'available' if report['super_resolution'] else 'not available'} (opt-in model, no TensorFlow runtime)")
    return 0 if binaries["ffmpeg"] and binaries["ffprobe"] and (report["encoders"] or report["libx264"]) else 1


def _preset_ref(kind: str, value: str, root: Path) -> str:
    if value in list_presets(kind):
        return value
    path = Path(value).expanduser()
    local = root / path
    if not local.is_file():
        local = path.resolve()
    if not local.is_file():
        raise ConfigError(f"unknown {kind.rstrip('s')} {value!r}; choose {', '.join(list_presets(kind))} or a YAML file")
    return str(local)


def _init(args: argparse.Namespace) -> Path:
    root = args.job.expanduser().resolve()
    path = root / "project.yaml"
    if path.exists() and not args.force:
        raise ConfigError(f"{path} already exists; edit it or pass --force to overwrite it")
    src = args.source.expanduser().resolve()
    info = media.probe(str(src))
    if info.duration < 0.04:
        raise ConfigError("source is shorter than a usable video frame")
    sport = _preset_ref("sports", args.sport, root)
    theme = _preset_ref("themes", args.theme, root)
    duration = math.floor(info.duration * 1000) / 1000
    data = {"source": str(src.relative_to(root)) if src.is_relative_to(root) else str(src),
            "sport": sport, "theme": theme, "language": args.language,
            "delivery": {"narration": True, "fitted_trails": True},
            "segments": [{"id": "opening", "type": "title", "duration": 2.0},
                         {"id": "live", "type": "live", "duration": duration, "time": [[0, 0], [duration, duration]]}]}
    root.mkdir(parents=True, exist_ok=True)
    path.write_text("# Draft only. Review the full requested interval, then author live calls, analyst vo and overlays.\n"
                    "# Adapt references/examples/volleyball-rally.yaml from the installed skill; do not copy its fictional evidence.\n" +
                    yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    Project(root)
    return path


def _mode(args: argparse.Namespace, modes: tuple[str, ...]) -> str:
    if args.mode not in modes and args.job in modes:
        args.job, args.mode = args.mode, args.job
    if args.mode not in modes:
        raise ConfigError(f"choose a {args.command} operation: {', '.join(modes)}")
    return args.mode


def _path(proj: Project, path: Path | None) -> Path | None:
    return proj.path(path.expanduser()).resolve() if path is not None else None


def _settings(proj: Project, args: argparse.Namespace) -> dict:
    options = proj.spec.get("output") or {}
    preset = proj.portrait
    if preset and args.fps is not None and args.fps != float(preset.fps):
        raise ConfigError('--fps conflicts with output.fps and portrait.frames')
    fps = float(preset.fps if preset else args.fps if args.fps is not None else options.get('fps', 30))
    if not math.isfinite(fps) or not 1 <= fps <= 120:
        raise ConfigError("output fps must be between 1 and 120")
    codec = args.codec or options.get("codec", "h264")
    quality = args.quality or options.get("quality", "high")
    if codec not in ("h264", "hevc") or quality not in ("draft", "standard", "high"):
        raise ConfigError("output.codec must be h264 or hevc, and output.quality draft, standard, or high")
    if preset and (codec != 'h264' or args.encoder in ('libx265', 'hevc_videotoolbox', 'hevc_nvenc', 'hevc_qsv', 'hevc_vaapi')):
        raise ConfigError('portrait-coach requires H.264')
    return {"size": probe.parse_size(args.size or options.get("size", "1080p"), portrait=bool(preset)), "fps": fps,
            "encoder": args.encoder or options.get("encoder", "auto"),
            "hwaccel": args.hwaccel or options.get("hwaccel", "auto"), "codec": codec, "quality": quality}


def _qa_summary(proj: Project, report: dict) -> int:
    print(proj.path("qa", "report.json"))
    if report["contact_sheet"]:
        print(report["contact_sheet"])
    for check in report["checks"]:
        if not check["pass"]:
            print(f"QA {check['name']}: got {check['actual']}, expected {check['expected']}", file=sys.stderr)
    for warning in report["warnings"]:
        print(f"QA notice: {warning}", file=sys.stderr)
    print("Numeric QA " + ("passed" if report["numeric_pass"] else "failed") + "; visual review pending.")
    return 0 if report["numeric_pass"] else 1


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    command = args.command
    try:
        if command == "doctor":
            return _doctor(args.json)
        if command == "init":
            print(_init(args))
            return 0
        if command == "models":
            if args.model_command == "list":
                print(f"Model cache: {enhance.MODEL_DIR}")
                print("ESPCN/FSRCNN/EDSR: 2x, 3x, 4x; LapSRN: 2x, 4x, 8x")
                for name, state in voice_models.status().items():
                    entry = voice_models.CATALOG[name]
                    where = (f"{state['folder']} ({'ready' if state['ready'] else 'missing or incomplete'})"
                             if state["folder"] else "not registered")
                    print(f"Voice {name}: {entry['about']}, {voice_models.human_size(entry['bytes'])} download; {where}")
                print(f"Voice model registry: {voice_models.registry_path()}")
            elif args.model_command == "voice":
                voice_models.prepare(args.provider, args.dir, args.yes)
            else:
                if args.scale not in ((2, 4, 8) if args.name == "lapsrn" else (2, 3, 4)):
                    raise ConfigError("unsupported model scale; run `playbreak models list`")
                print(enhance.fetch_model(args.name, args.scale))
            return 0
        if command == "probe":
            mode = _mode(args, ("info", "sheet", "grid", "zoom"))
        elif command == "track":
            mode = _mode(args, ("ball", "player", "fit"))
        proj = Project(args.job)
        if command in ("check", "render", "build", "mix", "qa"):
            delivery.validate(proj)
            if command == "check":
                print("Delivery preflight passed; inspect evidence, previews and final audio before delivery.")
                return 0
        hw = getattr(args, "hwaccel", None) or (proj.spec.get("output") or {}).get("hwaccel", "auto")
        if command == "probe":
            if mode == "info":
                print(json.dumps(asdict(media.probe(str(proj.source))), indent=2))
            else:
                for path in probe.inspect(proj, mode, start=args.start, end=args.end, step=args.step, at=args.at,
                                          center=tuple(args.center), zoom=args.zoom, samples=args.samples,
                                          columns=args.columns, spacing=args.spacing, hwaccel=hw):
                    print(path)
            return 0
        if command == "track":
            name = args.id or ("player" if mode == "player" else "ball")
            if mode == "fit":
                print(track.fit(proj, name, args.contacts, start=args.start, end=args.end,
                                degree=args.degree, max_error=args.max_error))
            else:
                print(track.follow(proj, mode, name, args.seed or [], start=args.start, end=args.end,
                                   radius=args.radius, hwaccel=hw))
            return 0
        if command in ("voice", "build"):
            clips = voice.generate(proj, args.provider, args.force if command == "voice" else args.force_voice)
            for path in clips:
                print(path)
            if command == "voice":
                if not clips:
                    print("No narration in project; nothing to synthesize.")
                return 0
        cfg = _settings(proj, args) if command in ('render', 'build') else None
        source = media.probe(str(proj.source))
        need_voice = command in ("render", "build", "mix") or (command == "preview" and args.require_voice)
        segs = timeline.build(proj, source.fps, need_voice=need_voice)
        if command == "preview":
            print(render.preview(proj, segs, probe.parse_size(args.size), hw))
        elif command in ("render", "build"):
            path = render.render(proj, segs, **cfg, output=_path(proj, args.output) if command == "render" else None)
            print(path)
            if path == proj.path("build", "video-silent.mp4"):
                proj.path("build", "render.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
            if command == "build":
                final = mix.mix(proj, segs, video=path, output=_path(proj, args.output))
                print(final)
                return _qa_summary(proj, qa.verify(proj, segs, final, size=cfg["size"], fps=cfg["fps"], hwaccel=hw))
        elif command == "mix":
            print(mix.mix(proj, segs, video=_path(proj, args.video), output=_path(proj, args.output)))
        elif command == "qa":
            cfg = (proj.spec.get("output") or {}).copy()
            manifest = proj.path("build", "render.json")
            if args.video is None and manifest.is_file():
                cfg.update(json.loads(manifest.read_text(encoding="utf-8")))
            raw_size = args.size or cfg.get("size")
            size = tuple(raw_size) if isinstance(raw_size, list) else probe.parse_size(raw_size) if raw_size else None
            return _qa_summary(proj, qa.verify(proj, segs, _path(proj, args.video), size=size,
                                               fps=args.fps or cfg.get("fps"), hwaccel=hw, samples=args.samples,
                                               min_silence=args.min_silence, noise=args.noise))
        return 0
    except (ConfigError, OSError, KeyError, TypeError, ValueError, yaml.YAMLError, cv2.error) as exc:
        print(f"playbreak: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("playbreak: interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
