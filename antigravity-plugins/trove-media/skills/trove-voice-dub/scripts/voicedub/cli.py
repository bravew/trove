"""Unified CLI entry point for VoiceDub."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .hardware import detect_hardware, recommend_tier
from .secrets import SECRET_NAMES, delete_key, key_status, set_key
from .stages.align import run_align
from .stages.asr import run_asr
from .stages.lipsync import run_lipsync
from .stages.mix import run_mix
from .stages.prepare import run_prepare
from .stages.qa import run_qa
from .stages.tts import run_tts
from .stages.validate import run_validate


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="voicedub",
        description="VoiceDub: open-source AI voice dubbing skill CLI.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    # doctor
    p_doc = sub.add_parser("doctor", help="Inspect hardware, FFmpeg, uv, and installed backends.")
    p_doc.add_argument("--json", action="store_true", help="Output raw JSON.")

    # key
    p_key = sub.add_parser("key", help="Manage API keys/tokens in the OS credential store.")
    p_key.add_argument("action", choices=["status", "set", "delete"])
    p_key.add_argument("name", nargs="?", choices=list(SECRET_NAMES), help="Secret name for set/delete.")
    p_key.add_argument("--dir", default=".", help="Project directory to check .env warnings.")

    # prepare
    p_prep = sub.add_parser("prepare", help="Stage 1: extract audio, separate stems, diarize, extract refs.")
    p_prep.add_argument("--input", required=True, help="Input video or audio file.")
    p_prep.add_argument("--out", required=True, help="Output project directory (outside SKILL_DIR).")
    p_prep.add_argument("--target-lang", default="en", help="Target ISO language code (e.g. en, es, zh, ja).")
    p_prep.add_argument("--source-lang", default=None, help="Optional source ISO language code.")
    p_prep.add_argument("--mode", choices=["full-dub", "voiceover"], default="full-dub")
    p_prep.add_argument("--separator", choices=["auto", "demucs", "voiceover"], default="auto")
    p_prep.add_argument("--diarizer", choices=["auto", "pyannote", "energy"], default="auto")
    p_prep.add_argument("--speakers", type=int, default=None, help="Expected speaker count hint.")

    # asr
    p_asr = sub.add_parser("asr", help="Stage 2: transcribe vocals, merge utterances, extract paired refs.")
    p_asr.add_argument("--dir", required=True, help="Project directory.")
    p_asr.add_argument("--backend", choices=["auto", "mlx-whisper", "faster-whisper", "mock"], default="auto")
    p_asr.add_argument("--model", default="large-v3-turbo", help="Whisper model name or HF repo.")
    p_asr.add_argument("--language", default=None, help="Source language override.")
    p_asr.add_argument("--mock-transcript", default=None, help="Optional mock transcript JSON for testing.")
    p_asr.add_argument(
        "--no-merge",
        action="store_true",
        help="Disable automatic sentence-level merging of raw Whisper segments.",
    )

    # validate
    p_val = sub.add_parser("validate", help="Stage 3: validate translation.json and write target/bilingual SRTs.")
    p_val.add_argument("--dir", required=True, help="Project directory.")

    # tts
    p_tts = sub.add_parser("tts", help="Stage 4: synthesize or clone voice segments.")
    p_tts.add_argument("--dir", required=True, help="Project directory.")
    p_tts.add_argument(
        "--backend",
        choices=[
            "auto",
            "mlx-audio",
            "mlx-voice-design",
            "mlx-custom-voice",
            "qwen-tts",
            "f5-tts",
            "chatterbox",
            "edge-tts",
            "mock",
        ],
        default="auto",
    )
    p_tts.add_argument("--model", default=None, help="Optional TTS model repo override (e.g. Qwen3-TTS Base).")
    p_tts.add_argument("--only", default=None, help="Comma-separated segment IDs to re-synthesize.")
    p_tts.add_argument("--voice", default=None, help="Override voice ID (e.g. Edge-TTS voice name).")
    p_tts.add_argument(
        "--ref-mode",
        choices=["auto", "segment", "speaker"],
        default="auto",
        help="Cloning reference mode: auto (per-segment >=2.5s else global), segment, or speaker.",
    )
    p_tts.add_argument(
        "--no-voice-lock",
        action="store_true",
        help="Skip the post-synthesis timbre check that re-renders clips drifting from the speaker's voice.",
    )
    p_tts.add_argument(
        "--consent-confirmed",
        action="store_true",
        help="Confirm explicit speaker consent before running voice cloning.",
    )

    # align
    p_aln = sub.add_parser("align", help="Stage 5: bounded time-stretch & per-speaker dialogue track assembly.")
    p_aln.add_argument("--dir", required=True, help="Project directory.")
    p_aln.add_argument("--max-tempo", type=float, default=None, help="Maximum stretch speed (default 1.25).")
    p_aln.add_argument("--max-borrow", type=float, default=None, help="Max pause borrowing in sec (default 0.35).")
    p_aln.add_argument(
        "--no-distribute",
        action="store_true",
        help="Do not map dubbed phrases onto the source speaker's pauses (place each line at its start only).",
    )

    # lipsync
    p_lip = sub.add_parser("lipsync", help="Optional v0.3 lip-sync plug-in dispatch.")
    p_lip.add_argument("--dir", required=True, help="Project directory.")
    p_lip.add_argument("--provider", default=None, help="Registered lip-sync provider name.")

    # mix
    p_mix = sub.add_parser("mix", help="Stage 6a: sidechain ducking, -14 LUFS normalize, and MP4/audio-track export.")
    p_mix.add_argument("--dir", required=True, help="Project directory.")
    p_mix.add_argument(
        "--output-mode",
        choices=["video", "audio-track", "add-track"],
        default="video",
        help=(
            "video: new MP4 (Dubbed + Original); "
            "audio-track: standalone sidecar soundtrack (.m4a/.mp3/.wav) like .srt without copying video; "
            "add-track: append dubbed language track into existing video keeping all prior tracks."
        ),
    )
    p_mix.add_argument("--video", default=None, help="Optional base/override video (e.g. lip-synced or existing multilang mp4).")
    p_mix.add_argument("--profile", choices=("compact", "balanced", "high", "master"), default="balanced", help="burned MP4 subtitles only")
    p_mix.add_argument("--decode", choices=("auto", "software"), default="auto", help="video decoder for hard subtitles")
    p_mix.add_argument("--codec", choices=("hevc", "h264"), default="hevc", help="burned MP4 subtitles only")
    p_mix.add_argument("--subtitles", choices=["soft", "hard", "none"], default="soft")
    p_mix.add_argument(
        "--no-original-track",
        action="store_true",
        help="Omit secondary original audio track in --output-mode video.",
    )
    p_mix.add_argument(
        "--set-default",
        action="store_true",
        help="In --output-mode add-track, set the newly added language track as default.",
    )
    p_mix.add_argument("--out", default=None, help="Output file path (default out.mp4 or <stem>.<lang>.m4a).")

    # qa
    p_qa = sub.add_parser("qa", help="Stage 6b: run measured QA and render qa/timeline-sheet.png.")
    p_qa.add_argument("--dir", required=True, help="Project directory.")
    p_qa.add_argument("--video", default=None, help="Output video to inspect (default PROJECT/out.mp4).")
    p_qa.add_argument("--out", default=None, help="QA output directory (default PROJECT/qa).")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "doctor":
            hw = detect_hardware()
            rec = recommend_tier(hw)
            payload = {"hardware": hw, "recommended": rec}
            if args.json:
                print(json.dumps(payload, indent=2))
            else:
                print(f"OS / Arch:      {hw['os']} ({hw['arch']})  |  Python {hw['python']}")
                print(
                    f"Accelerator:    {hw['accelerator']}  "
                    f"(CUDA={hw['cuda_available']}, MLX={hw['mlx_available']}, MPS={hw['mps_available']}, uv={hw['uv_isolated_available']})"
                )
                print(f"FFmpeg:         {hw['ffmpeg_version'] or 'MISSING'}")
                print(f"Rubberband:     {hw['ffmpeg_rubberband']}")
                print(
                    f"Recommended:    tier={rec['tier']}  sep={rec['separator']}  "
                    f"diarize={rec['diarizer']}  asr={rec['asr']}  tts={rec['tts']}"
                )
                installed = [k for k, v in hw["backends"].items() if v]
                print(f"Core venv mods: {', '.join(installed) if installed else '(none)'}")
            return 0

        if args.command == "key":
            if args.action == "status":
                st = key_status(Path(args.dir))
                for k in st["keys"]:
                    state = f"set {k['masked']} ({k['source']})" if k["configured"] else "not set"
                    print(f"{k['name']}: {state}")
                for w in st["warnings"]:
                    print(f"Warning: {w}", file=sys.stderr)
                return 0
            if not args.name:
                print(f"Specify key name: {', '.join(SECRET_NAMES)}", file=sys.stderr)
                return 1
            return set_key(args.name) if args.action == "set" else delete_key(args.name)

        if args.command == "prepare":
            res = run_prepare(
                input_media=args.input,
                project_dir=args.out,
                target_lang=args.target_lang,
                source_lang=args.source_lang,
                mode=args.mode,
                separator=args.separator,
                diarizer=args.diarizer,
                speakers=args.speakers,
            )
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "asr":
            res = run_asr(
                project_dir=args.dir,
                backend=args.backend,
                model=args.model,
                language=args.language,
                mock_transcript=args.mock_transcript,
                merge_segments=not args.no_merge,
            )
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "validate":
            res = run_validate(project_dir=args.dir)
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "tts":
            only_list = [s.strip() for s in args.only.split(",") if s.strip()] if args.only else None
            res = run_tts(
                project_dir=args.dir,
                backend=args.backend,
                model=args.model,
                only=only_list,
                voice=args.voice,
                ref_mode=args.ref_mode,
                consent_confirmed=args.consent_confirmed,
                voice_lock=not args.no_voice_lock,
            )
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "align":
            res = run_align(
                project_dir=args.dir,
                max_tempo=args.max_tempo,
                max_borrow=args.max_borrow,
                distribute=not args.no_distribute,
            )
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "lipsync":
            res = run_lipsync(project_dir=args.dir, provider=args.provider)
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "mix":
            res = run_mix(
                project_dir=args.dir,
                video_override=args.video,
                subtitles=args.subtitles,
                profile=args.profile, codec=args.codec, decode=args.decode,
                out_path=args.out,
                keep_original_track=not args.no_original_track,
                output_mode=args.output_mode,
                set_default=args.set_default,
            )
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "qa":
            res = run_qa(project_dir=args.dir, video_path=args.video, qa_dir=args.out)
            print(json.dumps(res["report"], indent=2))
            return 0 if res["report"]["passed"] else 1

    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
