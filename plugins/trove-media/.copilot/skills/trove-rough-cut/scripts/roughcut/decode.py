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
_ENCODERS = (
    ("h264_videotoolbox",) if sys.platform == "darwin" else ("h264_nvenc", "h264_qsv", "h264_amf", "h264_mf")
)


def run_ffmpeg(args: list[str], what: str) -> None:
    completed = subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-nostdin", *args], capture_output=True, text=True
    )
    if completed.returncode != 0:
        tail = (completed.stderr or "").strip().splitlines()[-3:]
        raise RoughCutError(f"{what} failed: {' | '.join(tail) or 'ffmpeg gave no reason'}")


@functools.lru_cache(maxsize=1)
def proxy_encoder() -> tuple[str, ...]:
    """Hardware H.264 when a short test encode works, otherwise libx264."""
    if not os.environ.get("TROVE_ROUGHCUT_SOFTWARE"):
        for name in _ENCODERS:
            test = subprocess.run(
                ["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=0.2",
                 "-pix_fmt", "yuv420p", "-c:v", name, "-b:v", "4M", "-f", "null", "-"],
                capture_output=True,
            )
            if test.returncode == 0:
                return ("-c:v", name, "-b:v", "4M")
    return ("-c:v", "libx264", "-preset", "veryfast", "-crf", "24")


def hwaccel_args() -> list[str]:
    """Hardware decode by default; ffmpeg falls back to software by itself."""
    return [] if os.environ.get("TROVE_ROUGHCUT_SOFTWARE") else ["-hwaccel", "auto"]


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
    chain = ",".join([*filters, f"scale={width}:{height}:flags=area", f"format={pix_fmt}", "showinfo=checksum=0"])
    command = ["ffmpeg", "-y", "-hide_banner", "-nostats", "-loglevel", "info", "-nostdin", *hwaccel_args()]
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
