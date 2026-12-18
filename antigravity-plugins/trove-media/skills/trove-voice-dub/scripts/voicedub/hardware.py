"""Hardware and installed/isolated backend detection for VoiceDub."""

from __future__ import annotations

import importlib.util
import platform
import re
import shutil
import subprocess
from typing import Any

from .runners import uv_available, uv_path


OPTIONAL_MODULES: tuple[str, ...] = (
    "demucs",
    "mlx_whisper",
    "faster_whisper",
    "pyannote.audio",
    "mlx_audio",
    "qwen_tts",
    "f5_tts",
    "chatterbox",
    "edge_tts",
    "torch",
    "mlx.core",
)


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ModuleNotFoundError, ValueError):
        return False


def _run_version(cmd: list[str]) -> str | None:
    try:
        proc = subprocess.run(
            cmd, capture_output=True, encoding="utf-8", errors="replace", check=False, timeout=5
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    first_line = (proc.stdout or proc.stderr or "").strip().splitlines()
    return first_line[0] if first_line else None


def _ffmpeg_has_filter(ffmpeg_bin: str | None, filter_name: str) -> bool:
    if not ffmpeg_bin:
        return False
    try:
        proc = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-filters"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if proc.returncode != 0:
        return False
    return bool(re.search(rf"\b{re.escape(filter_name)}\b", proc.stdout or ""))


def _detect_cuda() -> tuple[bool, str | None]:
    if _has_module("torch"):
        try:
            import torch  # type: ignore

            if torch.cuda.is_available():
                name = torch.cuda.get_device_name(0)
                return True, str(name)
        except Exception:
            pass
    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        out = _run_version([nvidia_smi, "--query-gpu=name", "--format=csv,noheader"])
        if out:
            return True, out
    return False, None


def _detect_mps(is_apple_silicon: bool) -> bool:
    if not is_apple_silicon:
        return False
    if _has_module("torch"):
        try:
            import torch  # type: ignore

            return bool(getattr(torch.backends, "mps", None) and torch.backends.mps.is_available())
        except Exception:
            return False
    return False


def detect_hardware() -> dict[str, Any]:
    """Detect OS, CPU architecture, FFmpeg tools, uv isolation, accelerators, and ML backends."""
    system = platform.system()
    machine = platform.machine().lower()
    is_apple_silicon = system == "Darwin" and machine in ("arm64", "aarch64")

    ffmpeg_bin = shutil.which("ffmpeg")
    ffprobe_bin = shutil.which("ffprobe")
    ffmpeg_version = _run_version([ffmpeg_bin, "-version"]) if ffmpeg_bin else None
    ffprobe_version = _run_version([ffprobe_bin, "-version"]) if ffprobe_bin else None
    has_rubberband = _ffmpeg_has_filter(ffmpeg_bin, "rubberband")

    has_cuda, cuda_device = _detect_cuda()
    has_mlx = is_apple_silicon and _has_module("mlx.core")
    has_mps = _detect_mps(is_apple_silicon)
    has_uv = uv_available()

    if has_mlx or (is_apple_silicon and has_uv):
        accelerator = "mlx" if has_mlx else "apple-silicon-uv"
    elif has_cuda:
        accelerator = "cuda"
    elif has_mps or is_apple_silicon:
        accelerator = "mps" if has_mps else "apple-silicon-cpu"
    else:
        accelerator = "cpu"

    backends = {mod: _has_module(mod) for mod in OPTIONAL_MODULES}

    return {
        "os": system,
        "arch": machine,
        "python": platform.python_version(),
        "is_apple_silicon": is_apple_silicon,
        "accelerator": accelerator,
        "cuda_available": has_cuda,
        "cuda_device": cuda_device,
        "mlx_available": has_mlx,
        "mps_available": has_mps,
        "uv_path": uv_path(),
        "uv_isolated_available": has_uv,
        "ffmpeg": ffmpeg_bin,
        "ffprobe": ffprobe_bin,
        "ffmpeg_version": ffmpeg_version,
        "ffprobe_version": ffprobe_version,
        "ffmpeg_rubberband": has_rubberband,
        "backends": backends,
    }


def recommend_tier(hw: dict[str, Any]) -> dict[str, Any]:
    """Recommend default VoiceDub tier and per-stage backends based on hardware & uv availability."""
    backends = hw.get("backends", {})
    is_apple_silicon = bool(hw.get("is_apple_silicon"))
    has_cuda = bool(hw.get("cuda_available"))
    has_uv = bool(hw.get("uv_isolated_available"))

    if is_apple_silicon and (has_uv or backends.get("mlx_whisper") or backends.get("mlx_audio")):
        tier = "tier1-apple-silicon"
    elif has_cuda and (has_uv or backends.get("faster_whisper") or backends.get("qwen_tts") or backends.get("f5_tts")):
        tier = "tier1-cuda"
    else:
        tier = "tier0-keyless"

    separator = "demucs" if (backends.get("demucs") or has_uv) else "voiceover"
    diarizer = "pyannote" if backends.get("pyannote.audio") else "energy"

    if is_apple_silicon and (backends.get("mlx_whisper") or has_uv):
        asr_backend = "mlx-whisper"
    elif backends.get("faster_whisper") or has_uv:
        asr_backend = "faster-whisper"
    else:
        asr_backend = "unavailable"

    if is_apple_silicon and (backends.get("mlx_audio") or has_uv):
        tts_backend = "mlx-audio (Qwen3-TTS Base)"
    elif has_cuda and (backends.get("qwen_tts") or has_uv):
        tts_backend = "qwen-tts (Qwen3-TTS Base)"
    elif has_cuda and backends.get("f5_tts"):
        tts_backend = "f5-tts"
    elif backends.get("chatterbox"):
        tts_backend = "chatterbox"
    elif backends.get("edge_tts"):
        tts_backend = "edge-tts"
    else:
        tts_backend = "unavailable"

    return {
        "tier": tier,
        "separator": separator,
        "diarizer": diarizer,
        "asr": asr_backend,
        "tts": tts_backend,
        "time_stretch": "rubberband" if hw.get("ffmpeg_rubberband") else "atempo",
    }
