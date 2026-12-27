"""Command line entry for producing a recorded game in TV broadcast style."""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import yaml
from playbreak import media, voice
from playbreak.config import ConfigError, read_yaml
from playbreak.probe import parse_size
from playbreak.render import preview as engine_preview
from playbreak.timeline import build as timeline_build

from . import assets, ledger, longform, qa, scan, script, voices
from .graphics import BroadcastRenderer
from .match import DEFAULT_MEDIA, MODES, load_match
from .inputs import rundown_inputs
from .project import GameProject
from .rules import load_rules, sports
from .rundown import build_rundown


def render_size(match, value: str) -> tuple[int, int]:
    """`source` keeps the recording's own resolution; explicit sizes still win."""
    if value != "source":
        return parse_size(value)
    info = media.probe(str(match.source))
    if info.width < 2 or info.height < 2:
        raise ConfigError("could not read the recording's resolution; pass --size explicitly")
    return info.width - info.width % 2, info.height - info.height % 2


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gamecast", description="Build a TV-style video from a game recording and a confirmed event ledger.")
    cmds = p.add_subparsers(dest="command", required=True)
    init = cmds.add_parser("init", help="write a match.yaml starter without altering the recording")
    init.add_argument("job", type=Path)
    init.add_argument("--source", type=Path, required=True)
    init.add_argument("--sport", choices=sports(), default="volleyball")
    init.add_argument("--host", help="host team's name")
    init.add_argument("--guest", help="guest team's name")
    init.add_argument("--title")
    init.add_argument("--venue")
    init.add_argument("--city")
    init.add_argument("--force", action="store_true")
    doctor = cmds.add_parser("doctor", help="check FFmpeg, voice, renderer and available hardware")
    doctor.add_argument("--json", action="store_true")
    for verb, help_text in (("scan", "find candidate moments for human review (hints, not scoring plays)"),
                            ("score", "show the running score and ledger conflicts"),
                            ("rundown", "build a silent video timeline from confirmed events"),
                            ("voice", "synthesise every approved line (never repeats a cached line)"),
                            ("preview", "render a contact sheet of cards and overlays"),
                            ("render", "resume cached, per-segment video rendering"),
                            ("mix", "resume cached, per-segment audio mixing"),
                            ("qa", "measure the finished video and create a review contact sheet"),
                            ("build", "voice, render, mix and QA (requires an approved script)")):
        command = cmds.add_parser(verb, help=help_text)
        command.add_argument("job", type=Path)
        if verb == "rundown":
            command.add_argument("--mode", choices=MODES)
            command.add_argument("--fps", type=float, default=30, help="the frame grid for this rundown and its segments")
            command.add_argument("--allow-unconfirmed", action="store_true", help="preview only; render and mix refuse")
        if verb == "voice":
            command.add_argument("--provider", choices=voice.PROVIDERS)
            command.add_argument("--force", action="store_true", help="requires user request to regenerate cached voice")
        if verb == "preview":
            command.add_argument("--size", default="540p")
        if verb in ("render", "build"):
            command.add_argument("--size", default="source", help="output size; defaults to the recording's resolution")
            command.add_argument("--fps", type=float, default=30)
            command.add_argument("--encoder", default="auto")
            command.add_argument("--codec", choices=("h264", "hevc"),
                                 help="default: HEVC, with H.264 where HEVC cannot encode")
            command.add_argument("--quality", choices=("draft", "standard", "high"), default="high")
        if verb in ("preview", "render", "qa", "build", "scan"):
            command.add_argument("--hwaccel", choices=("auto", "none", "videotoolbox", "cuda", "d3d11va", "qsv", "vaapi"), default="auto")
        if verb in ("mix", "qa"):
            command.add_argument("--video", type=Path)
        if verb == "mix":
            command.add_argument("--output", type=Path)
    events = cmds.add_parser("events", help="import a provider's timestamp CSV")
    events.add_argument("job", type=Path)
    events.add_argument("action", choices=("import",))
    events.add_argument("csv", type=Path)
    events.add_argument("--confirmed", action="store_true", help="only when the provider confirms the scores")
    assets_cmd = cmds.add_parser("assets", help="plan, request, import and approve optional generated decoration")
    assets_cmd.add_argument("job", type=Path)
    assets_cmd.add_argument("action", choices=("plan", "request", "import", "approve"))
    assets_cmd.add_argument("slot", nargs="?")
    assets_cmd.add_argument("file", nargs="?", type=Path)
    assets_cmd.add_argument("--video", action="store_true")
    assets_cmd.add_argument("--max-credits", type=int)
    assets_cmd.add_argument("--spent", type=int, help="actual quoted credits for a completed video")
    assets_cmd.add_argument("--source", choices=("provider", "gflow"), default="provider")
    assets_cmd.add_argument("--again", action="store_true", help="only when the user asks to regenerate this slot")
    spoken = cmds.add_parser("script", help="draft, lint, export lines, or prepare a designed voice")
    spoken.add_argument("job", type=Path)
    spoken.add_argument("action", choices=("draft", "lint", "export", "approve", "voicedub-export", "voicedub-import"))
    spoken.add_argument("--language")
    spoken.add_argument("--force", action="store_true", help="replace an existing script draft")
    spoken.add_argument("--approved-by-user", action="store_true", help="user has reviewed the exact script and approved its narration")
    return p


def _init(args) -> Path:
    root = args.job.expanduser().resolve()
    path = root / "match.yaml"
    if path.is_file() and not args.force:
        raise ConfigError(f"{path} already exists; edit it or pass --force")
    source = args.source.expanduser().resolve()
    info = media.probe(str(source))
    root.mkdir(parents=True, exist_ok=True)
    data = {"source": str(source), "sport": args.sport, "language": "en", "mode": "condensed",
            "title": args.title or None, "location": {"venue": args.venue or None, "city": args.city or None},
            "teams": {"host": {"name": args.host or "FILL IN HOST TEAM", "color": "#D62638", "roster": []},
                      "guest": {"name": args.guest or "FILL IN GUEST TEAM", "color": "#1F8FE0", "roster": []}},
            "hosts": [{"id": "lead", "role": "play-by-play"}, {"id": "color", "role": "analyst"}],
            "notes": [], "final_score": None, "generated_media": dict(DEFAULT_MEDIA)}
    path.write_text("# Fill in the title, venue, teams, final score and rosters from the provider.\n"
                    "# Do not invent missing details. Copy logos into brand/ and name them here.\n"
                    "# Confirm scores before setting events.yaml confirmed: true.\n"
                    + yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    (root / "events.yaml").write_text("# Import a timestamp CSV, or add events in source order.\n[]\n", encoding="utf-8")
    (root / "assets.yaml").write_text("# Generated assets are never regenerated unless the user asks.\nrequests: []\nslots: {}\n",
                                        encoding="utf-8")
    print(f"Source: {info.duration:.1f}s, {info.width}x{info.height}, {info.fps:.3f} fps")
    return path


def _files(match):
    rules = load_rules(match.sport)
    duration = media.probe(str(match.source)).duration
    entries = ledger.load_events(match.root)
    score = ledger.derive(match, rules, entries, duration)
    return rules, duration, score


def _rundown(match):
    raw = voices.load_rundown(match.root)
    rules, duration, score = _files(match)
    expected = rundown_inputs(match, rules, ledger.load_events(match.root), raw["mode"])
    if raw.get("_inputs") != expected or raw.get("segments") != build_rundown(
            match, rules, score, duration=duration, fps=float(raw.get("output", {}).get("fps", 30)),
            mode=raw.get("mode"), allow_unconfirmed=True)["segments"]:
        raise ConfigError("match, events, score rules, source, approved assets or rundown changed; "
                          "run `gamecast rundown JOB` again, review the script and approve it again")
    ctx = script.Context(match, score, raw, rules, match.language)
    return raw, ctx, rules, duration, score


def _compose(match, *, require_script: bool = False, provider: str | None = None, fixed: bool = False,
             language: str | None = None, recordings: bool = False, fps: float | None = None):
    raw, ctx, rules, duration, score = _rundown(match)
    if fps is not None:
        if not math.isfinite(fps) or not 1 <= fps <= 120:
            raise ConfigError("--fps must be from 1 to 120")
        raw["output"]["fps"] = fps
        ctx = script.Context(match, score, raw, rules, match.language)
    if score.conflicts or score.unconfirmed:
        raise ConfigError("fix ledger conflicts and confirm every event before rendering; run `gamecast score`")
    path = script.script_path(match, language)
    turns = script.load_script(path)
    approved = match.root / "script.approved"
    old_approval = yaml.safe_load(approved.read_text(encoding="utf-8")) if approved.is_file() else {}
    approval = old_approval if isinstance(old_approval, dict) else {}
    if require_script and (not turns or approval.get("script") != script.digest(path)
                           or approval.get("rundown") != raw["_inputs"]):
        raise ConfigError(f"review {path.name}, then approve its exact content with `gamecast script JOB lint` "
                          "and `gamecast script JOB export` (see references/commentary.md)")
    if language and language != match.language:
        raw = {**raw, "language": language}
        ctx = script.Context(match, score, raw, rules, language)
    project, lines, issues = voices.compose(match, ctx, raw, turns, provider=provider, fixed=fixed, recordings=recordings)
    issues += script.lint(ctx, lines)
    if any(x.level == "error" for x in issues):
        raise ConfigError("script lint failed:\n  " + "\n  ".join(map(str, issues)))
    for issue in issues:
        print(issue, file=sys.stderr)
    return project, ctx, lines, score


def _save_project(match, project, *, need_voice: bool = True):
    path = voices.write_project(project, match.root)
    proj = GameProject(match.root)
    fps = float(project["output"]["fps"])
    segs = timeline_build(proj, media.probe(str(match.source)).fps, need_voice=need_voice,
                          extra_types=("card",), frame_grid=fps)
    return path, proj, segs


def _script_command(match, args) -> int:
    if args.action == "draft":
        path = script.script_path(match, args.language)
        if path.is_file() and not args.force:
            raise ConfigError(f"{path} already exists; edit it or pass --force to replace")
        raw, ctx, rules, duration, score = _rundown(match)
        if score.conflicts or score.unconfirmed:
            raise ConfigError("fix ledger conflicts and confirm events before writing the script")
        names = [h["id"] for h in match.hosts]
        rows = [{"at": "intro", "host": names[0], "energy": "normal",
                 "text": f"Welcome to {match.get('title') or match.teams['host'].name + ' versus ' + match.teams['guest'].name}."},
                {"at": "matchup", "host": names[-1], "energy": "calm",
                 "text": f"It's {match.teams['host'].name} and {match.teams['guest'].name}."}]
        for e in score.events:
            if e.id not in ctx.segments:
                continue
            own = ctx.segments[e.id]
            when = round(own["time"][0][1] + min(1.2, own["peak"] * 0.4), 3)
            rows.append({"at": e.id, "host": names[0], "energy": "normal", "src": when,
                         "text": f"{match.teams[e.team].name} on the ball." if e.team else "Here comes the play."})
            if e.points:
                rows.append({"at": e.id, "host": names[0], "energy": "peak", "kind": "call", "src": e.peak,
                             "text": f"{match.teams[e.to].name} score!"})
            if f"{e.id}.replay" in ctx.segments:
                rows.append({"at": f"{e.id}.replay", "host": names[-1], "energy": "calm",
                             "text": f"A replay of the {rules['period_name']} point." if e.points else "Let's see that again."})
        rows.append({"at": "final", "host": names[0], "energy": "normal", "text": "That's our score at the end."})
        path.write_text("# DRAFT: replace these lines with real play-by-play before approval.\n"
                        "# Use {host#7}, {guest#8}, {host}, {guest} and {score} for verified names and score.\n"
                        + yaml.safe_dump({"dialogue": rows}, sort_keys=False, allow_unicode=True, width=110), encoding="utf-8")
        print(path)
        return 0
    project, ctx, lines, score = _compose(match, language=args.language,
                                         provider="file" if args.action == "voicedub-import" else None,
                                         recordings=args.action == "voicedub-import")
    if args.action == "lint":
        print(f"Checked {len(lines)} lines against {len(score.events)} confirmed events. No errors. "
              "Listen to names, tone and the opening/closing before approval.")
        return 0
    if args.action == "approve":
        if not args.approved_by_user:
            raise ConfigError("show the user the script and get their approval before passing --approved-by-user")
        mark = match.root / "script.approved"
        mark.write_text(yaml.safe_dump({"script": script.digest(script.script_path(match, args.language)),
                                        "rundown": voices.load_rundown(match.root)["_inputs"]}), encoding="utf-8")
        print(f"Approved the exact script in {mark}; editing it will require a new approval.")
    elif args.action == "export":
        print(voices.export_lines(match, lines))
    elif args.action == "voicedub-export":
        print(voices.export_voicedub(match, lines, args.language or match.language,
                                     media.probe(str(match.source)).duration))
        print("Run `voicedub tts --dir <path> --backend mlx-voice-design` on Apple Silicon; then import. "
              "Cloning requires consent on every run.")
    else:
        print(f"Imported {voices.import_voicedub(match, lines)} clips. Set voice.provider: file in match.yaml.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "init":
            print(_init(args)); return 0
        if args.command == "doctor":
            result = media.hw_report()
            result["tools"] = {k: media.need(k) for k in ("ffmpeg", "ffprobe")}
            result["voice"] = {"edge": "online", "say": "macOS" if sys.platform == "darwin" else "unavailable",
                               "file": "supplied recordings"}
            print(json.dumps(result, indent=2) if args.json else result)
            return 0
        match = load_match(args.job)
        rules = load_rules(match.sport)
        duration = media.probe(str(match.source)).duration
        if args.command == "events":
            if (match.root / "events.yaml").read_text(encoding="utf-8").strip().splitlines()[-1] != "[]":
                raise ConfigError("events.yaml has edits; move it aside before importing a new CSV")
            rows = ledger.import_list(match, rules, args.csv, duration, args.confirmed)
            ledger.dump_events(rows, match.root / "events.yaml")
            print(f"Imported {len(rows)} plays. Review them in {match.root / 'events.yaml'} before rendering.")
            return 0
        if args.command == "assets":
            if args.action == "plan":
                print(yaml.safe_dump(assets.plan(match), sort_keys=False, allow_unicode=True))
            elif args.action == "request":
                if not args.slot:
                    raise ConfigError("assets request needs a slot (run `gamecast assets JOB plan`)")
                print(yaml.safe_dump(assets.request(match, args.slot, video=args.video, credits=args.max_credits,
                                                    again=args.again), sort_keys=False, allow_unicode=True))
                print("Submit with gflow MCP or CLI only after user approval. Do not retry a submitted request.")
            elif args.action == "import":
                if not args.slot or not args.file:
                    raise ConfigError("assets import needs SLOT and FILE")
                print(assets.add(match, args.slot, args.file, source=args.source, credits=args.spent, again=args.again))
                print("Review this file before `gamecast assets JOB approve SLOT`.")
            else:
                if not args.slot:
                    raise ConfigError("assets approve needs a slot")
                assets.approve(match, args.slot)
                print(f"Approved {args.slot}; run `gamecast rundown` to use it.")
            return 0
        if args.command == "scan":
            found, sheets = scan.scan(match.root, match.source, args.hwaccel)
            print(found)
            for path in sheets:
                print(path)
            print("Candidates are not scoring plays. Use a scoresheet or verified timestamps for events.yaml.")
            return 0
        if args.command == "score":
            score = ledger.derive(match, rules, ledger.load_events(match.root), duration)
            for e in score.events:
                print(f"{e.id} {e.peak:8.1f}s {e.type:15} "
                      f"{e.after.score['host']:3}-{e.after.score['guest']:<3} "
                      f"{e.after.sets['host']}-{e.after.sets['guest']} sets "
                      f"{'confirmed' if e.confirmed else 'CHECK'}")
            print(f"Recorded: {len(score.events)} plays; {len(score.unconfirmed)} unconfirmed; "
                  f"{len(score.conflicts)} conflict(s); partial={score.partial}")
            for problem in score.conflicts:
                print("CONFLICT: " + problem, file=sys.stderr)
            return int(bool(score.conflicts))
        if args.command == "rundown":
            if not math.isfinite(args.fps) or not 1 <= args.fps <= 120:
                raise ConfigError("--fps must be from 1 to 120")
            score = ledger.derive(match, rules, ledger.load_events(match.root), duration)
            data = build_rundown(match, rules, score, duration=duration, fps=args.fps, mode=args.mode,
                                 allow_unconfirmed=args.allow_unconfirmed)
            data["_inputs"] = rundown_inputs(match, rules, ledger.load_events(match.root), data["mode"])
            folder = match.root / "build"; folder.mkdir(exist_ok=True)
            path = folder / "rundown.yaml"
            path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=110), encoding="utf-8")
            print(path)
            return 0
        if args.command == "script":
            return _script_command(match, args)
        last_render = match.root / "build" / "render.json"
        old = json.loads(last_render.read_text(encoding="utf-8")) if last_render.is_file() else None
        fps = args.fps if args.command in ("render", "build") else (
            old["fps"] if old and args.command in ("mix", "qa") else None)
        project, ctx, lines, score = _compose(match, require_script=args.command in ("voice", "render", "mix", "build", "qa"),
                                              provider=args.provider if args.command == "voice" else None,
                                              recordings=(match.get("voice", {}) or {}).get("provider") == "file",
                                              fps=fps)
        path, proj, segs = _save_project(match, project, need_voice=args.command in ("mix", "qa"))
        if args.command in ("mix", "qa") and (not old or old.get("rundown") != project["_inputs"]):
            raise ConfigError("the current rundown does not match the rendered video; run `gamecast render` again")
        if args.command == "preview":
            print(engine_preview(proj, segs, parse_size(args.size), args.hwaccel, renderer_cls=BroadcastRenderer))
            return 0
        if args.command in ("voice", "build"):
            for path in voice.generate(proj, getattr(args, "provider", None), getattr(args, "force", False)):
                print(path)
            if args.command == "voice":
                print(f"Generated or reused {len(lines)} lines. Listen to them; then run `gamecast render`.")
                return 0
            project, ctx, lines, score = _compose(match, require_script=True,
                                                   recordings=(match.get("voice", {}) or {}).get("provider") == "file",
                                                   fps=args.fps)
            path, proj, segs = _save_project(match, project)
        if args.command in ("render", "build"):
            size = render_size(match, args.size)
            result = longform.render(proj, segs, size=size, fps=args.fps, encoder=args.encoder,
                                     codec=args.codec, quality=args.quality, hwaccel=getattr(args, "hwaccel", "auto"))
            print(result)
            proj.path("build", "render.json").write_text(json.dumps({"size": size, "fps": args.fps,
                                                              "rundown": project["_inputs"]}) + "\n")
            if args.command == "render":
                return 0
        if args.command in ("mix", "build"):
            result = longform.mix(proj, segs, video=getattr(args, "video", None), output=getattr(args, "output", None))
            print(result)
            if args.command == "mix":
                return 0
        if args.command in ("qa", "build"):
            config = read_yaml(proj.path("build", "render.json")) if proj.path("build", "render.json").is_file() else {}
            report = qa.verify(proj, segs, score, video=getattr(args, "video", None),
                               size=tuple(config["size"]) if config else None, fps=config.get("fps"),
                               hwaccel=getattr(args, "hwaccel", "auto"))
            print(proj.path("qa", "report.json")); print(report["contact_sheet"])
            print("Numeric QA passed; open the sheet and watch the plays, joins and logo transitions." if report["numeric_pass"]
                  else "Numeric QA failed; read the report and repair the video.")
            return 0 if report["numeric_pass"] else 1
        return 0
    except (ConfigError, ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as exc:
        print(f"gamecast: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("gamecast: interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
