#!/usr/bin/env python3
"""Portable manager for local TTS/ASR discovery, shared voice profiles, and dubbing.

Tool-agnostic XDG-style storage (override with AI_MEDIA_HOME or HF_HOME):
  - Shared media root : $AI_MEDIA_HOME or $XDG_DATA_HOME/ai-media or ~/.local/share/ai-media
  - Reusable voices   : <AI_MEDIA_HOME>/voices/<slug>/{profile.json, ref.wav}
  - Shared runtimes   : <AI_MEDIA_HOME>/venvs/{tts, asr}/bin/python
  - Custom local bins : <AI_MEDIA_HOME>/models/
  - HF model weights  : $HF_HOME/hub or ~/.cache/huggingface/hub

Uses Python 3 standard library only so it runs anywhere with zero extra deps.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any


REF_SAMPLE_RATE = 24000
DEFAULT_TTS_ENGINE = "f5-tts-mlx"
DEFAULT_TTS_MODEL = "lucasnewman/f5-tts-mlx"
CHATTERBOX_TTS_ENGINE = "chatterbox-turbo"
CHATTERBOX_TTS_MODEL = "mlx-community/chatterbox-turbo-fp16"
SUPPORTED_TTS_ENGINES = (DEFAULT_TTS_ENGINE, CHATTERBOX_TTS_ENGINE)
TTS_MODEL_HINTS = ("f5-tts", "vocos-mel", "kokoro", "qwen", "chatterbox", "bark", "cosyvoice", "xtts")
ASR_MODEL_HINTS = ("whisper", "parakeet", "sensevoice", "moonshine", "faster-whisper")
PROFILE_SCHEMA_VERSION = 1


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def get_ai_media_home() -> Path:
    """Resolve shared tool-agnostic AI media root."""
    if env := os.environ.get("AI_MEDIA_HOME"):
        return Path(env).expanduser()
    if xdg := os.environ.get("XDG_DATA_HOME"):
        return Path(xdg).expanduser() / "ai-media"
    return Path.home() / ".local" / "share" / "ai-media"


def get_hf_home() -> Path:
    """Resolve shared HuggingFace cache root."""
    if env := os.environ.get("HF_HOME"):
        return Path(env).expanduser()
    return Path.home() / ".cache" / "huggingface"


def get_shared_paths() -> dict[str, Path]:
    """Return dictionary of all standard shared directories."""
    media_home = get_ai_media_home()
    hf_home = get_hf_home()
    return {
        "ai_media_home": media_home,
        "voices_dir": media_home / "voices",
        "venvs_dir": media_home / "venvs",
        "models_dir": media_home / "models",
        "hf_home": hf_home,
        "hf_hub_dir": hf_home / "hub",
        "whisper_cache": Path.home() / ".cache" / "whisper",
        "mlx_cache": Path.home() / ".cache" / "mlx",
    }


def slugify(value: str) -> str:
    """Normalize speaker name into safe lowercase [a-z0-9_-] slug."""
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", value.strip().lower()).strip("-_")
    if not cleaned:
        raise ValueError(f"Invalid speaker slug: {value!r}")
    return cleaned


def atomic_write_json(path: Path, data: Any) -> None:
    """Write JSON atomically via sibling temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def probe_audio(path: Path) -> dict[str, Any]:
    """Extract duration, sample_rate, and channels via ffprobe."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-show_entries",
        "stream=codec_type,codec_name,sample_rate,channels",
        "-of",
        "json",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {proc.stderr.strip()}")
    raw = json.loads(proc.stdout or "{}")
    audio_stream = next(
        (s for s in raw.get("streams", []) if s.get("codec_type") == "audio"),
        None,
    )
    if not audio_stream:
        raise RuntimeError(f"No audio stream found in {path}")
    return {
        "duration_sec": round(float(raw.get("format", {}).get("duration", 0.0) or 0.0), 3),
        "sample_rate": int(audio_stream.get("sample_rate", 0) or 0),
        "channels": int(audio_stream.get("channels", 0) or 0),
        "codec_name": audio_stream.get("codec_name", ""),
    }


def site_packages_has(venv_dir: Path, package_names: tuple[str, ...]) -> list[str]:
    """Check installed packages in a venv without importing them (avoids MLX Metal init)."""
    found: list[str] = []
    lib_dir = venv_dir / "lib"
    if not lib_dir.exists():
        return found
    for sp in lib_dir.glob("python*/site-packages"):
        for pkg in package_names:
            mod = pkg.replace("-", "_")
            if (sp / mod).exists() or any(sp.glob(f"{mod}-*.dist-info")):
                if pkg not in found:
                    found.append(pkg)
    return found


def detect_runtimes(extra_venvs: list[Path] | None = None) -> dict[str, Any]:
    """Detect TTS and ASR executables and shared Python packages without importing MLX."""
    paths = get_shared_paths()
    tts_bins = ("f5-tts-mlx", "kokoro", "piper", "say")
    asr_bins = ("mlx_whisper", "whisper", "whisper-cli", "faster-whisper")

    path_tts = {b: shutil.which(b) for b in tts_bins if shutil.which(b)}
    path_asr = {b: shutil.which(b) for b in asr_bins if shutil.which(b)}

    candidate_venvs: list[Path] = [
        paths["venvs_dir"] / "tts",
        paths["venvs_dir"] / "chatterbox",
        paths["venvs_dir"] / "asr",
    ]
    if extra_venvs:
        candidate_venvs.extend(extra_venvs)

    venv_details: list[dict[str, Any]] = []
    seen_venvs: set[Path] = set()
    for venv in candidate_venvs:
        resolved = venv.expanduser().resolve()
        if resolved in seen_venvs or not resolved.exists():
            continue
        seen_venvs.add(resolved)
        py_bin = resolved / "bin" / "python"
        tts_pkgs = site_packages_has(resolved, ("f5-tts-mlx", "mlx-audio", "kokoro", "piper-tts"))
        asr_pkgs = site_packages_has(resolved, ("mlx-whisper", "openai-whisper", "faster-whisper"))
        bin_dir = resolved / "bin"
        bins = [b for b in (*tts_bins, *asr_bins) if (bin_dir / b).exists()]
        if py_bin.exists() and (tts_pkgs or asr_pkgs or bins):
            venv_details.append(
                {
                    "venv": str(resolved),
                    "python": str(py_bin),
                    "tts_packages": tts_pkgs,
                    "asr_packages": asr_pkgs,
                    "binaries": bins,
                }
            )

    return {
        "path_tts": path_tts,
        "path_asr": path_asr,
        "venvs": venv_details,
        "uv": shutil.which("uv"),
        "ffmpeg": shutil.which("ffmpeg"),
        "ffprobe": shutil.which("ffprobe"),
    }


def detect_cached_models() -> dict[str, list[dict[str, Any]]]:
    """Inspect shared HF, Whisper, MLX, and AI_MEDIA_HOME model caches."""
    paths = get_shared_paths()
    tts_models: list[dict[str, Any]] = []
    asr_models: list[dict[str, Any]] = []
    other_models: list[dict[str, Any]] = []

    hf_hub = paths["hf_hub_dir"]
    if hf_hub.exists():
        for entry in sorted(hf_hub.glob("models--*")):
            repo = entry.name[len("models--") :].replace("--", "/", 1)
            lower = repo.lower()
            has_weights = any(entry.glob("snapshots/*"))
            item = {"source": "huggingface", "id": repo, "path": str(entry), "ready": has_weights}
            if any(h in lower for h in TTS_MODEL_HINTS):
                tts_models.append(item)
            elif any(h in lower for h in ASR_MODEL_HINTS):
                asr_models.append(item)
            else:
                other_models.append(item)

    for label, cache_dir, target in (
        ("whisper-cache", paths["whisper_cache"], asr_models),
        ("mlx-cache", paths["mlx_cache"], other_models),
        ("local-models", paths["models_dir"], other_models),
    ):
        if cache_dir.exists():
            for child in sorted(cache_dir.iterdir()):
                if child.name.startswith("."):
                    continue
                target.append({"source": label, "id": child.name, "path": str(child), "ready": True})

    return {"tts_models": tts_models, "asr_models": asr_models, "other_models": other_models}


def load_profiles() -> list[dict[str, Any]]:
    """Read all valid speaker profiles under VOICES_DIR."""
    voices_dir = get_shared_paths()["voices_dir"]
    profiles: list[dict[str, Any]] = []
    if not voices_dir.exists():
        return profiles
    for prof_file in sorted(voices_dir.glob("*/profile.json")):
        try:
            data = json.loads(prof_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        ref_rel = data.get("ref_audio", "ref.wav")
        ref_abs = prof_file.parent / ref_rel
        data["_profile_dir"] = str(prof_file.parent)
        data["_profile_json"] = str(prof_file)
        data["_ref_audio_path"] = str(ref_abs)
        data["_ref_audio_exists"] = ref_abs.exists()
        profiles.append(data)
    return profiles


def run_check(extra_venvs: list[Path] | None = None, as_json: bool = False) -> int:
    """Audit existing local TTS, ASR, cached models, and voice profiles."""
    paths = get_shared_paths()
    runtimes = detect_runtimes(extra_venvs=extra_venvs)
    models = detect_cached_models()
    profiles = load_profiles()

    has_tts_runtime = bool(
        any(k != "say" for k in runtimes["path_tts"])
        or any(v["tts_packages"] for v in runtimes["venvs"])
    )
    has_asr_runtime = bool(
        runtimes["path_asr"] or any(v["asr_packages"] for v in runtimes["venvs"])
    )
    has_tts_model = any(m["ready"] for m in models["tts_models"])
    has_asr_model = any(m["ready"] for m in models["asr_models"])

    report = {
        "shared_paths": {k: str(v) for k, v in paths.items()},
        "runtimes": runtimes,
        "models": models,
        "profiles": [
            {
                "slug": p.get("slug"),
                "name": p.get("name"),
                "channel": p.get("channel"),
                "language": p.get("language"),
                "duration_sec": p.get("duration_sec"),
                "engine": p.get("recommended_tts_engine"),
                "ref_audio_path": p.get("_ref_audio_path"),
                "ready": bool(p.get("_ref_audio_exists") and p.get("ref_text")),
            }
            for p in profiles
        ],
        "status": {
            "tts_runtime_ready": has_tts_runtime,
            "tts_model_cached": has_tts_model,
            "asr_runtime_ready": has_asr_runtime,
            "asr_model_cached": has_asr_model,
        },
        "install_suggestions_requiring_user_consent": {
            "tts": (
                f"uv venv {paths['venvs_dir'] / 'tts'} --python 3.12 && "
                f"uv pip install --python {paths['venvs_dir'] / 'tts' / 'bin' / 'python'} f5-tts-mlx soundfile"
            ),
            "chatterbox": (
                f"uv venv {paths['venvs_dir'] / 'chatterbox'} --python 3.12 && "
                f"uv pip install --python {paths['venvs_dir'] / 'chatterbox' / 'bin' / 'python'} mlx-audio soundfile"
            ),
            "asr": (
                f"uv venv {paths['venvs_dir'] / 'asr'} --python 3.12 && "
                f"uv pip install --python {paths['venvs_dir'] / 'asr' / 'bin' / 'python'} mlx-whisper"
            ),
        },
    }

    if as_json:
        print(json.dumps(report, indent=2))
        return 0

    print("=== Shared Locations ===")
    print(f"  Voices : {paths['voices_dir']}")
    print(f"  Venvs  : {paths['venvs_dir']}")
    print(f"  HF Hub : {paths['hf_hub_dir']}")

    print("\n=== Voice Profiles ===")
    if profiles:
        for p in report["profiles"]:
            print(
                f"  - {p['slug']} ({p['name']}, channel={p['channel'] or '-'}, "
                f"{p['duration_sec']}s, engine={p['engine']}, ready={p['ready']})"
            )
    else:
        print("  (none saved yet)")

    print("\n=== Cached Local Models ===")
    for label, key in (("TTS", "tts_models"), ("ASR", "asr_models")):
        items = models[key]
        if items:
            for item in items:
                print(f"  [{label}] {item['id']} ({item['source']})")
        else:
            print(f"  [{label}] (none cached)")

    print("\n=== Runtimes ===")
    print(f"  TTS runtime ready : {has_tts_runtime} | model cached : {has_tts_model}")
    print(f"  ASR runtime ready : {has_asr_runtime} | model cached : {has_asr_model}")
    if runtimes["venvs"]:
        for v in runtimes["venvs"]:
            print(f"  Venv: {v['venv']} (tts={v['tts_packages']}, asr={v['asr_packages']})")
    if not (has_tts_runtime and has_tts_model):
        print("\n  [Consent Needed to Install Missing TTS]")
        print(f"  {report['install_suggestions_requiring_user_consent']['tts']}")
    if not (has_asr_runtime and has_asr_model):
        print("\n  [Consent Needed to Install Missing ASR]")
        print(f"  {report['install_suggestions_requiring_user_consent']['asr']}")
    return 0


def find_asr_command(extra_venvs: list[Path] | None = None) -> tuple[str, str] | None:
    """Return (kind, bin_path) for an installed local ASR CLI if available."""
    runtimes = detect_runtimes(extra_venvs=extra_venvs)
    for key in ("mlx_whisper", "whisper", "whisper-cli"):
        if key in runtimes["path_asr"]:
            return (key, runtimes["path_asr"][key])
    for v in runtimes["venvs"]:
        vbin = Path(v["venv"]) / "bin"
        for key in ("mlx_whisper", "whisper", "whisper-cli"):
            cand = vbin / key
            if cand.exists():
                return (key, str(cand))
    return None


def cached_mlx_whisper_model() -> str | None:
    """Return the repo id of a cached mlx-community Whisper model, if any."""
    hf_hub = get_shared_paths()["hf_hub_dir"]
    if not hf_hub.exists():
        return None
    for entry in sorted(hf_hub.glob("models--mlx-community--whisper-*")):
        if any(entry.glob("snapshots/*")):
            return entry.name[len("models--") :].replace("--", "/", 1)
    return None


def cached_openai_whisper_model() -> str | None:
    """Return the name of a cached openai-whisper checkpoint (e.g. 'small'), if any."""
    cache = get_shared_paths()["whisper_cache"]
    if not cache.exists():
        return None
    checkpoints = sorted(cache.glob("*.pt"))
    return checkpoints[0].stem if checkpoints else None


def transcribe_with_local_asr(audio_path: Path, language: str, extra_venvs: list[Path] | None) -> str:
    """Transcribe a short reference clip using an existing local ASR CLI."""
    found = find_asr_command(extra_venvs=extra_venvs)
    if not found:
        paths = get_shared_paths()
        raise RuntimeError(
            "No --ref-text was provided and no local ASR tool (mlx_whisper / whisper / whisper-cli) "
            "was found. Ask the user for consent before downloading an ASR model into the shared cache, e.g.:\n"
            f"  uv venv {paths['venvs_dir'] / 'asr'} --python 3.12 && "
            f"uv pip install --python {paths['venvs_dir'] / 'asr' / 'bin' / 'python'} mlx-whisper\n"
            "Or pass --ref-text with the verified verbatim transcript."
        )
    kind, bin_path = found
    with tempfile.TemporaryDirectory(prefix="asr_ref_") as tmp:
        tmp_dir = Path(tmp)
        if kind in ("mlx_whisper", "whisper"):
            # mlx_whisper spells its flags with hyphens; openai-whisper uses underscores.
            sep = "-" if kind == "mlx_whisper" else "_"
            cmd = [
                bin_path,
                str(audio_path),
                "--language",
                language,
                f"--output{sep}format",
                "txt",
                f"--output{sep}dir",
                str(tmp_dir),
            ]
            # Both CLIs silently download their default model when none is cached;
            # use an already-cached model or stop at the consent gate.
            if kind == "mlx_whisper":
                cached, cache_dir = cached_mlx_whisper_model(), get_shared_paths()["hf_hub_dir"]
            else:
                cached, cache_dir = cached_openai_whisper_model(), get_shared_paths()["whisper_cache"]
            if not cached:
                raise RuntimeError(
                    f"{kind} is installed but no Whisper model is cached under {cache_dir}. "
                    "Ask the user for consent before it downloads one, or pass --ref-text with the "
                    "verified verbatim transcript."
                )
            cmd.extend(["--model", cached])
            subprocess.run(cmd, check=True)
            txt_files = list(tmp_dir.glob("*.txt"))
            if not txt_files:
                raise RuntimeError(f"{kind} produced no transcript file")
            return txt_files[0].read_text(encoding="utf-8").strip()
        proc = subprocess.run(
            [bin_path, "-f", str(audio_path), "-l", language, "-nt"],
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout.strip()


def run_save_profile(args: argparse.Namespace) -> int:
    """Create or update a reusable speaker profile in shared VOICES_DIR."""
    slug = slugify(args.name)
    src_audio = Path(args.audio).expanduser().resolve()
    if not src_audio.exists():
        raise FileNotFoundError(f"Input audio not found: {src_audio}")

    profile_dir = get_shared_paths()["voices_dir"] / slug
    profile_dir.mkdir(parents=True, exist_ok=True)
    ref_out = profile_dir / "ref.wav"
    prof_json = profile_dir / "profile.json"

    src_meta = probe_audio(src_audio)
    already_clean_wav = (
        args.copy_raw
        and src_audio.suffix.lower() == ".wav"
        and src_meta["sample_rate"] == REF_SAMPLE_RATE
        and src_meta["channels"] == 1
        and src_meta["codec_name"] == "pcm_s16le"
    )
    if already_clean_wav:
        if src_audio != ref_out:
            shutil.copy2(src_audio, ref_out)
    else:
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
        if args.start is not None and args.start > 0:
            cmd.extend(["-ss", f"{args.start:.3f}"])
        cmd.extend(["-i", str(src_audio)])
        max_dur = args.duration if args.duration is not None else min(10.5, src_meta["duration_sec"])
        cmd.extend(["-t", f"{max_dur:.3f}"])
        cmd.extend(
            [
                "-af",
                "highpass=f=80,afftdn=nf=-25,loudnorm=I=-18:TP=-1.5:LRA=11",
                "-ar",
                str(REF_SAMPLE_RATE),
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(ref_out),
            ]
        )
        subprocess.run(cmd, check=True)

    ref_meta = probe_audio(ref_out)
    extra_venvs = [Path(p) for p in (args.extra_venv or [])]
    ref_text = (args.ref_text or "").strip()
    if not ref_text:
        ref_text = transcribe_with_local_asr(ref_out, args.language, extra_venvs)

    existing: dict[str, Any] = {}
    if prof_json.exists():
        try:
            existing = json.loads(prof_json.read_text(encoding="utf-8"))
        except Exception:
            existing = {}

    now = utc_now_iso()
    record = {
        "schema_version": PROFILE_SCHEMA_VERSION,
        "slug": slug,
        "name": args.display_name or existing.get("name") or slug.replace("-", " ").title(),
        "channel": args.channel if args.channel is not None else existing.get("channel", ""),
        "language": args.language,
        "ref_audio": "ref.wav",
        "ref_text": ref_text,
        "duration_sec": ref_meta["duration_sec"],
        "sample_rate": ref_meta["sample_rate"],
        "channels": ref_meta["channels"],
        "recommended_tts_engine": args.engine,
        "recommended_tts_model": args.model,
        "source_audio": str(Path(args.source_audio).expanduser()) if args.source_audio else existing.get("source_audio", str(src_audio)),
        "notes": args.notes if args.notes is not None else existing.get("notes", ""),
        "created_at": existing.get("created_at", now),
        "updated_at": now,
    }
    atomic_write_json(prof_json, record)
    print(f"Saved voice profile '{slug}' -> {prof_json}")
    print(f"  Reference audio : {ref_out} ({ref_meta['duration_sec']}s, {ref_meta['sample_rate']} Hz mono)")
    print(f"  Transcript      : {ref_text}")
    return 0


def resolve_tts_python(
    engine: str, explicit_python: str | None, extra_venvs: list[Path] | None
) -> Path:
    """Locate a Python interpreter matching the requested TTS engine."""
    if explicit_python:
        cand = Path(explicit_python).expanduser().resolve()
        if not cand.exists():
            raise FileNotFoundError(f"Specified --python does not exist: {cand}")
        return cand

    required_pkg = "mlx-audio" if engine == CHATTERBOX_TTS_ENGINE else "f5-tts-mlx"
    runtimes = detect_runtimes(extra_venvs=extra_venvs)
    for v in runtimes["venvs"]:
        if required_pkg in v["tts_packages"]:
            return Path(v["python"])

    paths = get_shared_paths()
    if engine == CHATTERBOX_TTS_ENGINE:
        venv_name = "chatterbox"
        pkg_spec = "mlx-audio soundfile"
    else:
        venv_name = "tts"
        pkg_spec = "f5-tts-mlx soundfile"
    raise RuntimeError(
        f"No Python environment with {required_pkg} found. Ask user consent before downloading into shared storage:\n"
        f"  uv venv {paths['venvs_dir'] / venv_name} --python 3.12 && "
        f"uv pip install --python {paths['venvs_dir'] / venv_name / 'bin' / 'python'} {pkg_spec}\n"
        "Or pass --python /path/to/existing/venv/bin/python."
    )


def run_synthesize(args: argparse.Namespace) -> int:
    """Synthesize timed voiceover WAV using a saved shared voice profile."""
    slug = slugify(args.profile)
    profile_dir = get_shared_paths()["voices_dir"] / slug
    prof_json = profile_dir / "profile.json"
    if not prof_json.exists():
        raise FileNotFoundError(
            f"Voice profile '{slug}' not found at {prof_json}. Run `list-profiles` or `save-profile` first."
        )

    profile = json.loads(prof_json.read_text(encoding="utf-8"))
    ref_audio = profile_dir / profile.get("ref_audio", "ref.wav")
    if not ref_audio.exists():
        raise FileNotFoundError(f"Missing reference WAV in profile '{slug}': {ref_audio}")

    engine = args.engine or profile.get("recommended_tts_engine") or DEFAULT_TTS_ENGINE
    if engine not in SUPPORTED_TTS_ENGINES:
        raise ValueError(f"Unsupported TTS engine '{engine}', expected one of {SUPPORTED_TTS_ENGINES}")

    ref_text = (profile.get("ref_text") or "").strip()
    if engine != CHATTERBOX_TTS_ENGINE and not ref_text:
        raise ValueError(f"Profile '{slug}' has empty ref_text in {prof_json}")

    if not args.consent_confirmed:
        raise PermissionError(
            f"{engine} clones the voice in profile '{slug}'. Confirm the speaker has given permission "
            "to clone their voice, then re-run with --consent-confirmed. Without consent, use a "
            "user-recorded voiceover instead."
        )

    extra_venvs = [Path(p) for p in (args.extra_venv or [])]
    tts_python = resolve_tts_python(engine, args.python, extra_venvs)

    env = os.environ.copy()
    env.setdefault("HF_HOME", str(get_hf_home()))

    if engine == CHATTERBOX_TTS_ENGINE:
        worker = Path(__file__).resolve().parent / "tts_chatterbox_worker.py"
        prof_model = profile.get("recommended_tts_model", "")
        default_cb_model = prof_model if "chatterbox" in prof_model.lower() else CHATTERBOX_TTS_MODEL
        model = args.model or default_cb_model
        cmd = [
            str(tts_python),
            str(worker),
            "--cues",
            str(Path(args.cues).expanduser().resolve()),
            "--ref-audio",
            str(ref_audio),
            "--duration",
            f"{args.duration:.3f}",
            "--out",
            str(Path(args.out).expanduser().resolve()),
            "--model",
            model,
            "--max-fit-speed",
            str(args.max_fit_speed),
        ]
    else:
        worker = Path(__file__).resolve().parent / "tts_f5_worker.py"
        model = args.model or profile.get("recommended_tts_model") or DEFAULT_TTS_MODEL
        cmd = [
            str(tts_python),
            str(worker),
            "--cues",
            str(Path(args.cues).expanduser().resolve()),
            "--ref-audio",
            str(ref_audio),
            "--ref-text",
            ref_text,
            "--duration",
            f"{args.duration:.3f}",
            "--out",
            str(Path(args.out).expanduser().resolve()),
            "--model",
            model,
            "--speed",
            str(args.speed),
            "--steps",
            str(args.steps),
            "--seed",
            str(args.seed),
            "--max-fit-speed",
            str(args.max_fit_speed),
        ]

    proc = subprocess.run(cmd, env=env, check=False)
    if proc.returncode != 0:
        return proc.returncode

    profile["last_used_at"] = utc_now_iso()
    atomic_write_json(prof_json, profile)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Portable local TTS/ASR check, shared voice profile store, and dub synthesizer."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Check existing local TTS/ASR runtimes, cached models, and profiles.")
    p_check.add_argument("--extra-venv", action="append", help="Additional venv directory to inspect")
    p_check.add_argument("--json", action="store_true", help="Output JSON")

    p_list = sub.add_parser("list-profiles", help="List reusable shared voice profiles.")
    p_list.add_argument("--json", action="store_true", help="Output JSON")

    p_show = sub.add_parser("show-profile", help="Inspect a saved voice profile.")
    p_show.add_argument("--name", required=True, help="Profile slug (e.g. yifei)")
    p_show.add_argument("--json", action="store_true", help="Output JSON")

    p_save = sub.add_parser("save-profile", help="Clean and save a reusable voice profile in shared storage.")
    p_save.add_argument("--name", required=True, help="Profile slug (e.g. yifei)")
    p_save.add_argument("--audio", required=True, help="Input speech recording (.m4a, .wav, .mp3, .mp4)")
    p_save.add_argument("--display-name", help="Human-readable speaker name")
    p_save.add_argument("--channel", help="Associated channel name")
    p_save.add_argument("--ref-text", help="Exact verbatim transcript of the extracted reference clip")
    p_save.add_argument("--language", default="en", help="Spoken language code (default en)")
    p_save.add_argument("--start", type=float, help="Optional start offset in seconds for extraction")
    p_save.add_argument("--duration", type=float, help="Optional clip length in seconds (default <= 10.5s)")
    p_save.add_argument("--copy-raw", action="store_true", help="Copy directly if input is already 24kHz mono s16le WAV")
    p_save.add_argument("--source-audio", help="Original unclipped source media path for provenance")
    p_save.add_argument("--engine", default=DEFAULT_TTS_ENGINE, help=f"TTS engine (default {DEFAULT_TTS_ENGINE})")
    p_save.add_argument("--model", default=DEFAULT_TTS_MODEL, help=f"TTS model ID (default {DEFAULT_TTS_MODEL})")
    p_save.add_argument("--notes", help="Optional speaker/style notes")
    p_save.add_argument("--extra-venv", action="append", help="Additional venv directory for local ASR lookup")

    p_synth = sub.add_parser("synthesize", help="Generate a timed dub WAV from a saved voice profile.")
    p_synth.add_argument("--profile", required=True, help="Saved speaker slug (e.g. yifei)")
    p_synth.add_argument("--cues", required=True, help="Path to narration_cues JSON")
    p_synth.add_argument("--duration", type=float, required=True, help="Target total duration in seconds")
    p_synth.add_argument("--out", required=True, help="Output 48kHz stereo WAV path")
    p_synth.add_argument(
        "--engine",
        choices=SUPPORTED_TTS_ENGINES,
        help="Override TTS engine (chatterbox-turbo for native-English tone, or f5-tts-mlx)",
    )
    p_synth.add_argument("--python", help="Explicit Python interpreter for the selected TTS engine")
    p_synth.add_argument("--extra-venv", action="append", help="Additional venv directory containing TTS packages")
    p_synth.add_argument("--model", help="Override TTS model ID")
    p_synth.add_argument("--speed", type=float, default=1.0, help="Generation speed for f5-tts-mlx (default 1.0)")
    p_synth.add_argument("--max-fit-speed", type=float, default=1.28, help="Max cue atempo fit factor (default 1.28)")
    p_synth.add_argument(
        "--consent-confirmed",
        action="store_true",
        help="Required: confirms the speaker gave permission to clone their voice",
    )
    p_synth.add_argument("--steps", type=int, default=8, help="ODE steps for f5-tts-mlx (default 8)")
    p_synth.add_argument("--seed", type=int, default=42, help="Random seed for f5-tts-mlx (default 42)")

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.command == "check":
        extra = [Path(p) for p in (args.extra_venv or [])]
        return run_check(extra_venvs=extra, as_json=args.json)

    if args.command == "list-profiles":
        profiles = load_profiles()
        if args.json:
            print(json.dumps(profiles, indent=2))
        elif not profiles:
            print(f"No voice profiles saved under {get_shared_paths()['voices_dir']}")
        else:
            for p in profiles:
                print(
                    f"{p.get('slug')}\t{p.get('name')}\t{p.get('channel') or '-'}\t"
                    f"{p.get('duration_sec')}s\t{p.get('_ref_audio_path')}"
                )
        return 0

    if args.command == "show-profile":
        slug = slugify(args.name)
        prof_json = get_shared_paths()["voices_dir"] / slug / "profile.json"
        if not prof_json.exists():
            print(f"Profile '{slug}' not found at {prof_json}", file=sys.stderr)
            return 1
        data = json.loads(prof_json.read_text(encoding="utf-8"))
        data["_ref_audio_path"] = str(prof_json.parent / data.get("ref_audio", "ref.wav"))
        print(json.dumps(data, indent=2))
        return 0

    if args.command == "save-profile":
        return run_save_profile(args)

    if args.command == "synthesize":
        return run_synthesize(args)

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
