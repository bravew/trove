"""Read frames and sound out of media for analysis and sheets.

This module only decodes.  Edits and deliveries go through trove-ffmpeg.
"""
from __future__ import annotations

import functools
import os
import re
import subprocess
import sys
import threading
import wave
from collections import deque
from pathlib import Path
from typing import Iterator, Optional

import numpy as np

from . import metadata
from .common import RoughCutError

_PTS_RE = re.compile(r"pts_time:\s*(-?[\d.]+)")
_VENDORS = ("videotoolbox",) if sys.platform == "darwin" else ("nvenc", "qsv", "amf", "mf")


_GPU_CHAIN_RE = re.compile(r"scale_(?:vt|cuda)=w=(\d+):h=(\d+),hwdownload,format=\w+")


def software_command(command: list[str]) -> list[str]:
    """The same ffmpeg command with the pictures decoded and scaled by the processor.

    Hardware decoders give up on some files that software reads cleanly, such as
    a seek into a damaged stretch of an AVCHD recording.
    """
    plain: list[str] = []
    skip = False
    for part in command:
        if skip or part in ("-hwaccel", "-hwaccel_output_format"):
            skip = not skip
            continue
        plain.append(_GPU_CHAIN_RE.sub(r"scale=\1:\2", part))
    return plain


def run_ffmpeg(args: list[str], what: str) -> None:
    command = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-nostdin", *args]
    completed = subprocess.run(command, capture_output=True, text=True)
    if completed.returncode != 0 and software_command(command) != command:
        completed = subprocess.run(software_command(command), capture_output=True, text=True)
    if completed.returncode != 0:
        tail = (completed.stderr or "").strip().splitlines()[-3:]
        raise RoughCutError(f"{what} failed: {' | '.join(tail) or 'ffmpeg gave no reason'}")


def _encodes(args: tuple[str, ...], size: tuple[int, int] = (1280, 720), fps=30) -> bool:
    """A short test encode.  ffmpeg lists encoders for hardware that is not there."""
    test = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", f"testsrc2=size={size[0]}x{size[1]}:rate={fps}", "-frames:v", "3", *args,
         "-f", "null", "-"], capture_output=True)
    return test.returncode == 0


@functools.lru_cache(maxsize=1)
def names_chroma_place() -> bool:
    """Can this ffmpeg write where the colour samples sit?  Files that differ in it cannot be joined."""
    shown = subprocess.run(["ffmpeg", "-hide_banner", "-h", "filter=setparams"], capture_output=True, text=True)
    return "chroma_location" in shown.stdout


@functools.lru_cache(maxsize=1)
def can_sharpen() -> bool:
    """Does this ffmpeg have the filter that sharpens enlarged footage?"""
    shown = subprocess.run(["ffmpeg", "-hide_banner", "-h", "filter=cas"], capture_output=True, text=True)
    return "Filter cas" in shown.stdout


def software_only() -> bool:
    return bool(os.environ.get("TROVE_ROUGHCUT_SOFTWARE"))


@functools.lru_cache(maxsize=1)
def proxy_encoder() -> tuple[str, ...]:
    """Hardware H.264 when a short test encode works, otherwise libx264."""
    if not software_only():
        for vendor in _VENDORS:
            encoder = ("-c:v", f"h264_{vendor}", "-b:v", "4M")
            if _encodes((*encoder, "-pix_fmt", "yuv420p")):
                return encoder
    return ("-c:v", "libx264", "-preset", "veryfast", "-crf", "24")


@functools.lru_cache(maxsize=16)
def film_encoder(codec: str, depth: int, size: tuple[int, int] = (1280, 720), *, fps=30, mbps=20) -> tuple[tuple[str, ...], int]:
    """``(encoder options, bit depth)`` for a finished film: hardware first, then software.

    Encoders are tried at the film's own size, because hardware can refuse a
    large picture.  Hardware options come without a bitrate; the caller adds it.
    """
    tag = ("-tag:v", "hvc1") if codec == "hevc" else ()
    profile = ("-profile:v", "main10") if codec == "hevc" and depth == 10 else ()
    hardware = "p010le" if depth == 10 else "yuv420p"
    if not software_only():
        for vendor in _VENDORS:
            encoder = ("-c:v", f"{codec}_{vendor}", *profile, "-pix_fmt", hardware, *tag)
            if _encodes((*encoder, "-b:v", f"{mbps}M", "-bf", "0"), size, fps):
                return encoder, depth
    planar = "yuv420p10le" if depth == 10 else "yuv420p"
    if codec == "hevc":
        encoder = ("-c:v", "libx265", "-preset", "medium", "-crf", "14", *profile, "-x265-params", "log-level=error", "-pix_fmt", planar, *tag)
        if _encodes(encoder, size, fps):
            return encoder, depth
    if depth == 10:
        return film_encoder(codec, 8, size, fps=fps, mbps=mbps)
    return ("-c:v", "libx264", "-preset", "medium", "-crf", "14", "-pix_fmt", "yuv420p"), 8


def hwaccel_args() -> list[str]:
    """Hardware decode by default; ffmpeg falls back to software by itself."""
    return [] if software_only() else ["-hwaccel", "auto"]


# Frames stay on the graphics chip until they are small.  Copying 4K frames to
# memory and scaling or colouring them there keeps several cores busy.
_GPU_SCALERS = (("videotoolbox", "videotoolbox_vld", "scale_vt"),) if sys.platform == "darwin" else (("cuda", "cuda", "scale_cuda"),)


@functools.lru_cache(maxsize=4096)
def _gpu_scaling(path: str, mtime_ns: int, width: int, height: int) -> Optional[tuple[tuple[str, ...], str]]:
    info = _probe(path, mtime_ns)
    deep = ((info.get("hdr") or {}).get("bit_depth") or 8) > 8
    for accel, surface, scaler in _GPU_SCALERS:
        options = ("-hwaccel", accel, "-hwaccel_output_format", surface)
        chain = f"{scaler}=w={width}:h={height},hwdownload,format={'p010le' if deep else 'nv12'}"
        # Turned files, odd chroma and unsupported codecs fail here, and then use the ordinary way.
        test = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *options, "-i", path, "-map", "0:v:0", "-vf", chain,
                               "-frames:v", "1", "-f", "null", "-"], capture_output=True)
        if test.returncode == 0 and not test.stderr.strip():
            return options, chain
    return None


def gpu_scale(path: Path, size: tuple[int, int]) -> Optional[tuple[tuple[str, ...], str]]:
    """``(input options, filter)`` that decode and shrink on the graphics chip, or None."""
    info = probe(path)
    pixels = info["size"][0] * info["size"][1]
    if pixels < 1920 * 1080 or pixels < 2 * size[0] * size[1]:
        return None
    if software_only() or display_size(info) != tuple(info["size"]):
        return None
    return _gpu_scaling(str(path), Path(path).stat().st_mtime_ns, *size)


@functools.lru_cache(maxsize=4096)
def _probe(path: str, mtime_ns: int) -> dict:
    return metadata.probe_video(Path(path))


def probe(path: Path) -> dict:
    return _probe(str(path), Path(path).stat().st_mtime_ns)


def display_size(info: dict) -> tuple[int, int]:
    """Size after ffmpeg applies the rotation flag."""
    width, height = info["size"]
    return (height, width) if abs(int(info.get("rotation") or 0)) % 180 == 90 else (width, height)


def fit(size: tuple[int, int], width: int) -> tuple[int, int]:
    """Even size with the long side at ``width``, never enlarged."""
    longest = max(size)
    scale = min(1.0, width / longest)
    return max(2, round(size[0] * scale / 2) * 2), max(2, round(size[1] * scale / 2) * 2)


def _twice(size: tuple[int, int], source) -> tuple[int, int]:
    """Twice the wanted size, so the last step down is still a clean average."""
    return min(size[0] * 2, source[0]) // 2 * 2, min(size[1] * 2, source[1]) // 2 * 2


def read_frames(
    path: Path,
    size: tuple[int, int],
    *,
    filters: tuple[str, ...] = (),
    keyframes: bool = False,
    start: Optional[float] = None,
    duration: Optional[float] = None,
    pix_fmt: str = "rgb24",
    outputs: tuple[str, ...] = (),
    side_filter: Optional[tuple[str, str]] = None,
) -> Iterator[tuple[float, np.ndarray]]:
    """Yield ``(source_seconds, frame)``.

    ``outputs`` are further ffmpeg outputs fed by the same decode, and
    ``side_filter`` is ``(filter, label)`` for a second picture branch, so the
    full pass writes its proxy, sound and analysis from one read of the file.
    """
    width, height = size
    channels = 1 if pix_fmt == "gray" else 3
    # A second branch or other outputs need the full frames, so only a plain read shrinks on the GPU.
    shrink = gpu_scale(path, _twice(size, probe(path)["size"])) if not (side_filter or outputs) else None
    chain = ",".join([*([shrink[1]] if shrink else []), *filters, f"scale={width}:{height}:flags=area", f"format={pix_fmt}", "showinfo=checksum=0"])
    command = ["ffmpeg", "-y", "-hide_banner", "-nostats", "-loglevel", "info", "-nostdin", *(shrink[0] if shrink else hwaccel_args())]
    if keyframes:
        command += ["-skip_frame", "nokey"]
    if start is not None:
        command += ["-ss", f"{start:.6f}"]
    if duration is not None:
        command += ["-t", f"{duration:.6f}"]
    command += ["-i", str(path)]
    if side_filter:
        command += ["-filter_complex", f"[0:v:0]split=2[look][side];[look]{chain}[out];[side]{side_filter[0]}[{side_filter[1]}]"]
        command += ["-map", "[out]"]
    else:
        command += ["-map", "0:v:0", "-vf", chain]
    command += ["-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1", *outputs]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    times: deque[float] = deque()
    log: deque[str] = deque(maxlen=20)
    ready = threading.Condition()
    finished = False

    def read_log() -> None:
        nonlocal finished
        for raw in process.stderr:
            line = raw.decode("utf-8", "replace")
            match = _PTS_RE.search(line) if "showinfo" in line else None
            with ready:
                if match:
                    times.append(float(match.group(1)))
                elif "showinfo" not in line:
                    log.append(line.strip())
                ready.notify()
        with ready:
            finished = True
            ready.notify()

    reader = threading.Thread(target=read_log, daemon=True)
    reader.start()
    frame_bytes = width * height * channels
    shape = (height, width) if channels == 1 else (height, width, channels)
    offset = start or 0.0
    try:
        while True:
            data = process.stdout.read(frame_bytes)
            if len(data) < frame_bytes:
                break
            with ready:
                while not times and not finished:
                    ready.wait()
                if not times:
                    break
                when = times.popleft()
            yield offset + when, np.frombuffer(data, dtype=np.uint8).reshape(shape)
        process.wait()
        reader.join()
        if process.returncode != 0:
            tail = [line for line in log if line][-3:]
            raise RoughCutError(f"could not decode {Path(path).name}: {' | '.join(tail)}")
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def extract_audio(path: Path, out: Path, rate: int = 16000) -> Path:
    """Mono 16-bit WAV for analysis."""
    out.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(["-i", str(path), "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(rate), "-c:a", "pcm_s16le", str(out)],
               f"reading sound from {Path(path).name}")
    return out


def read_sound(path: Path, start: float, duration: float, rate: int = 48000, channels: int = 2) -> np.ndarray:
    """Exactly ``duration`` seconds as float samples, shape ``(n, channels)``.

    A stream that starts late or ends early is filled with silence, so sound
    keeps its place against the picture.
    """
    wanted = round(duration * rate)
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", f"{start:.6f}",
               "-t", f"{duration + 0.1:.6f}", "-i", str(path), "-map", "0:a:0", "-vn",
               "-af", "aresample=async=1:first_pts=0", "-ac", str(channels), "-ar", str(rate), "-f", "f32le", "pipe:1"]
    completed = subprocess.run(command, capture_output=True)
    if completed.returncode != 0:
        tail = completed.stderr.decode("utf-8", "replace").strip().splitlines()[-2:]
        raise RoughCutError(f"could not read sound from {Path(path).name}: {' | '.join(tail)}")
    data = np.frombuffer(completed.stdout, dtype="<f4").reshape(-1, channels)[:wanted]
    return np.pad(data, ((0, wanted - len(data)), (0, 0)))


def write_wav(path: Path, samples: np.ndarray, rate: int = 48000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (np.clip(samples, -1, 1) * 32767).round().astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(data.shape[1])
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(data.tobytes())


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as handle:
        rate = handle.getframerate()
        data = np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2")
    return data.astype(np.float32) / 32768.0, rate
