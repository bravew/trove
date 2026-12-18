"""One selected source track, zero or one bed. The video clock never rounds audio cues."""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
from argparse import Namespace
from fractions import Fraction as F
from pathlib import Path

import numpy as np

from probe import inspect, select
from timeline import Schedule, seconds

FFMPEG = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-n"]
DUCK = 10 ** (-12 / 20)
VAD_RATE = 16000
VAD_REPAIR = "Silero VAD unavailable or corrupt; rerun --setup --duck-speech --project PROJECT"


def _ffmpeg(args: list[str], pcm: bytes | None = None) -> bytes:
    proc = subprocess.run(FFMPEG + args, input=pcm, capture_output=True)
    if proc.returncode:
        raise RuntimeError("FFmpeg audio failed: " + proc.stderr.decode(errors="replace")[-800:])
    return proc.stdout


def _decode(path: Path, stream: dict, rate: int, channels: int, trim: int, length: int) -> np.ndarray:
    """Use the first decoded sample as zero here; origin correction is applied exactly once in mix."""
    # Exclude the final AAC packet's padding, even if the decoder returns it.
    if "duration_ts" in stream:
        length = min(length, round(int(stream["duration_ts"]) * F(stream["time_base"]) * rate) - trim)
        if length <= 0:
            return np.empty((0, channels), dtype="<f4")
    # Hard compensation fills timestamp gaps rather than stretching dialogue.
    filters = (
        f"asetpts=PTS-STARTPTS,aresample={rate}:async=1:min_hard_comp={0.5 / rate:.10f}:first_pts=0,"
        f"atrim=start_sample={trim}:end_sample={trim + length}"
    )
    raw = _ffmpeg(
        [
            "-protocol_whitelist",
            "file",
            "-i",
            str(path),
            "-map",
            f"0:{stream['index']}",
            "-af",
            filters,
            "-ac",
            str(channels),
            "-f",
            "f32le",
            "pipe:1",
        ]
    )
    return np.frombuffer(raw, dtype="<f4").reshape(-1, channels)[:length]


def _smooth(t: np.ndarray) -> np.ndarray:
    return t * t * (3 - 2 * t)


def _ramp(n: int) -> np.ndarray:
    return _smooth(np.linspace(0, 1, n, dtype=np.float32))


def _keys(path: Path, rate: int, gain: np.ndarray) -> None:
    # Bed-local seconds, after trim. Hold the endpoint values beyond the key range.
    rows = json.loads(path.read_text(encoding="utf-8"), parse_float=F)
    if not isinstance(rows, list) or not rows:
        raise ValueError('expected gain keys [{"time":0,"gain":1}, ...]')
    previous = -1
    value = 0.0
    for row in rows:
        if (
            not isinstance(row, dict)
            or set(row) != {"time", "gain"}
            or type(row["time"]) not in (int, F, str)
            or type(row["gain"]) not in (int, F)
            or not 0 <= row["gain"] <= 1
        ):
            raise ValueError("gain keys need nonnegative time and linear gain in [0,1]")
        stamp = seconds(row["time"]) if isinstance(row["time"], str) else row["time"]
        index = round(stamp * rate)
        if stamp < 0 or index <= previous:
            raise ValueError("gain key times must increase by at least one sample")
        target = float(row["gain"])
        if previous < 0:
            gain[:index] *= target
        elif previous < len(gain):
            t = np.arange(min(len(gain), index) - previous, dtype=np.float64) / (index - previous)
            gain[previous:index] *= value + (target - value) * _smooth(t)
        previous, value = index, target
    gain[previous:] *= value


def envelope(a: Namespace, rate: int, length: int) -> np.ndarray:
    gain = np.full(length, a.audio_volume, dtype=np.float32)
    if a.bed_gain_keys:
        _keys(a.bed_gain_keys, rate, gain)
    up, down = round(a.fade_in * rate), round(a.fade_out * rate)
    if up + down > length:
        up = round(F(up * length, up + down))
        down = length - up
    if up:
        gain[:up] *= _ramp(up)
    if down:
        gain[-down:] *= _ramp(down)[::-1]
    return gain


def vad_command(project: Path) -> list[str]:
    python = project / ".vad" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        raise RuntimeError(VAD_REPAIR)
    return [str(python), "-I", "-B", str(Path(__file__).with_name("vad") / "detect.py")]


def _detect(command: list[str], overlap: np.ndarray, rate: int) -> list[list[int]]:
    mono = _ffmpeg(
        [
            "-f",
            "f32le",
            "-ar",
            str(rate),
            "-ac",
            str(overlap.shape[1]),
            "-i",
            "pipe:0",
            "-ar",
            str(VAD_RATE),
            "-ac",
            "1",
            "-f",
            "f32le",
            "pipe:1",
        ],
        overlap.tobytes(),
    )
    if not mono:
        return []
    proc = subprocess.run(command, input=mono, capture_output=True)
    if proc.returncode:
        raise RuntimeError(VAD_REPAIR + ": " + proc.stderr.decode(errors="replace")[-300:])
    ranges = json.loads(proc.stdout)
    if not isinstance(ranges, list) or any(
        type(x) is not int or type(y) is not int or not 0 <= x < y <= len(mono) // 4 for x, y in ranges
    ):
        raise RuntimeError("invalid Silero speech intervals")
    return ranges


def duck(length: int, rate: int, offset: int, ranges: list[list[int]]) -> np.ndarray:
    """Convert detector samples relative to overlap into bed-local gain samples."""
    result = np.ones(length, dtype=np.float32)
    attack, release = round(F(80, 1000) * rate), round(F(250, 1000) * rate)
    fall, rise = 1 - (1 - DUCK) * _ramp(attack), DUCK + (1 - DUCK) * _ramp(release)
    for start, stop in ranges:
        first, last = [min(length, offset + round(F(t * rate, VAD_RATE))) for t in (start, stop)]
        if last <= first:
            continue
        before = result[max(0, first - attack) : first]
        after = result[last : last + release]
        if len(before):
            np.minimum(before, fall[-len(before) :], out=before)
        result[first:last] = DUCK
        np.minimum(after, rise[: len(after)], out=after)
    return result


def mix(a: Namespace, info: dict, clock: Schedule) -> tuple[np.ndarray, dict]:
    vad = vad_command(a.project) if a.duck_speech else None
    source = info["audio"]
    track = select(inspect(a.audio_path, "-show_streams")["streams"], "audio")
    if not track:
        raise ValueError("the added file contains no audio stream")
    rate = int((source or track)["sample_rate"])
    channels = (source or track)["channels"]
    size = round(clock.duration * rate)
    start, trim = round(a.audio_start * rate), round(a.audio_trim * rate)
    if start >= size:
        raise ValueError("move --audio-start before video EOF")
    bed = _decode(a.audio_path, track, rate, channels, trim, size - start)
    if not len(bed):
        raise ValueError("empty bed: reduce --audio-trim")
    end = start + len(bed)
    gain = envelope(a, rate, len(bed))
    result = np.zeros((size, channels), dtype="<f4")
    regions = []
    if source:
        shift = round(F(info["audioOffset"]) * rate)
        first = max(0, shift)
        if first < size:
            base = _decode(a.input, source, rate, channels, max(0, -shift), size - first)
            last = first + len(base)
            result[first:last] = base
            left, right = max(start, first), min(end, last)
            if vad and left < right:
                regions = _detect(vad, result[left:right], rate)
                gain *= duck(len(bed), rate, left - start, regions)
    result[start:end] += bed * gain[:, None]
    if not np.isfinite(result).all():
        raise ValueError("non-finite audio samples: check source and bed")
    return result, dict(
        rate=rate,
        channels=channels,
        bedStart=start,
        bedStop=end,
        trim=trim,
        duck=a.duck_speech,
        speechIntervals=len(regions),
        # AAC-LC permits at most 6144 bits per channel per 1024-sample frame.
        bitrate=f"{min(192, 6 * rate * channels // 1000)}k",
    )


def measure(candidate: Path) -> tuple[float | None, float | None]:
    proc = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-nostats",
            "-xerror",
            "-i",
            str(candidate),
            "-map",
            "0:a:0",
            "-af",
            "ebur128=peak=true:framelog=verbose",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
    )
    report = proc.stderr.decode(errors="replace").split("Summary:")[-1]
    integrated = re.search(r"\bI:\s+([-+\d.inf]+) LUFS", report)
    peak = re.search(r"Peak:\s+([-+\d.inf]+) dBFS", report)
    if proc.returncode or not integrated or not peak:
        raise RuntimeError("cannot measure loudness: install FFmpeg with ebur128 and swresample")
    lufs, dbtp = float(integrated[1]), float(peak[1])
    return (None if lufs == -math.inf else lufs, None if dbtp == -math.inf else dbtp)


def mux(a: Namespace, info: dict, clock: Schedule, run: Path, video: Path, candidate: Path) -> dict:
    """Write exactly one candidate, retaining copied video packet timing and priming."""
    inputs = ["-copyts", "-i", str(video)]
    mapping = ["-map", "0:v:0", "-c:v", "copy"]
    manifest = dict(schemaVersion=2, mode="none", offset=None, lufs=None, peak=None)
    pcm = None
    if a.audio_path:
        samples, data = mix(a, info, clock)
        manifest.update(data, mode="mix", offset="0")
        pcm = samples.tobytes()
        inputs += ["-f", "f32le", "-ar", str(data["rate"]), "-ac", str(data["channels"]), "-i", "pipe:0"]
        # FFmpeg 9.1's default NMR search stalls on mono silence-to-tone transitions at 192k.
        mapping += ["-map", "1:a:0", "-c:a", "aac", "-aac_coder", "fast", "-b:a", data["bitrate"]]
    elif info["audio"]:
        origin = info["pts"][0] * F(info["video"]["time_base"])
        shift = F(info["audioOffset"])
        if shift >= clock.duration:
            raise ValueError("selected source audio starts after video EOF")
        manifest.update(mode="copy", offset=str(max(0, shift)))
        # Keep AAC preroll. MP4 edit lists discard samples before video zero.
        if shift < 0 and origin > 0:
            inputs += ["-ss", f"{float(origin):.9f}", "-seek_timestamp", "1"]
        inputs += ["-itsoffset", f"{float(-origin):.9f}", "-protocol_whitelist", "file", "-i", str(a.input)]
        mapping += [
            "-map",
            f"1:{info['audio']['index']}",
            "-c:a",
            "copy",
            "-t",
            f"{float(clock.duration):.9f}",
        ]
    _ffmpeg(
        inputs
        + mapping
        + [
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            "-avoid_negative_ts",
            "disabled",
            "-f",
            "mp4",
            str(candidate),
        ],
        pcm,
    )
    if manifest["mode"] != "none":
        manifest["lufs"], manifest["peak"] = measure(candidate)
    (run / "audio.json").write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    if manifest["peak"] is not None and manifest["peak"] > -1:
        remedy = "reduce --audio-volume or check the source" if a.audio_path else "supply a lower-peak source"
        raise ValueError(
            f"true peak {manifest['peak']} dBTP exceeds -1 dBTP; {remedy}. Dialogue was not normalized."
        )
    return manifest
