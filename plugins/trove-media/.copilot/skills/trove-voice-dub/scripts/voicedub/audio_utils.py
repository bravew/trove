"""FFmpeg/FFprobe wrappers and stdlib WAV audio utilities for VoiceDub."""

from __future__ import annotations

import array
import json
import math
import re
import shutil
import subprocess
import wave
from collections.abc import Sequence
from pathlib import Path
from typing import Any


def _require_bin(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise RuntimeError(
            f"Required binary '{name}' was not found on PATH. Install FFmpeg and retry."
        )
    return path


class HardwareDecodeError(RuntimeError):
    """The input decoder could not initialise or obtain a hardware surface."""


def subtitle_ffmpeg() -> str:
    """Use Homebrew's full build for burn-in without changing other FFmpeg jobs."""
    ffmpeg = _require_bin("ffmpeg")
    for prefix in (Path("/opt/homebrew"), Path("/usr/local")):
        full = prefix / "opt/ffmpeg-full/bin/ffmpeg"
        if Path(ffmpeg) == prefix / "bin/ffmpeg" and full.is_file():
            return str(full)
    return ffmpeg


def run_ffmpeg(args: list[str], *, capture: bool = True) -> subprocess.CompletedProcess[str]:
    """Execute ffmpeg with standard non-interactive flags."""
    ffmpeg = subtitle_ffmpeg() if any(arg.startswith("subtitles=") for arg in args) else _require_bin("ffmpeg")
    cmd = [ffmpeg, "-y", "-hide_banner", "-nostdin", *args]
    proc = subprocess.run(cmd, capture_output=capture, check=False, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        if "-hwaccel" in args and re.search(
            r"hwaccel initiali[sz]ation|failed setup for format|device setup failed for decoder|"
            r"no device available for decoder|failed to get hw surface", detail, re.I
        ):
            raise HardwareDecodeError(detail[-800:])
        raise RuntimeError(f"ffmpeg failed (rc={proc.returncode}): {detail[-800:]}")
    return proc


def probe_media(media_path: str | Path) -> dict[str, Any]:
    """Probe media streams and duration using ffprobe."""
    ffprobe = _require_bin("ffprobe")
    p = Path(media_path)
    if not p.exists():
        raise FileNotFoundError(f"Media file not found: {p}")

    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(p),
        ],
        capture_output=True,
        check=False,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed on {p}: {proc.stderr.strip()}")

    raw = json.loads(proc.stdout)
    fmt = raw.get("format", {})
    streams = raw.get("streams", [])
    video_streams = [s for s in streams if s.get("codec_type") == "video"]
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    subtitle_streams = [s for s in streams if s.get("codec_type") == "subtitle"]

    av_durations = [
        float(s["duration"])
        for s in (video_streams + audio_streams)
        if s.get("duration") and float(s["duration"]) > 0.0
    ]
    duration = max(av_durations) if av_durations else float(fmt.get("duration") or 0.0)

    v0 = video_streams[0] if video_streams else None
    a0 = audio_streams[0] if audio_streams else None
    audio_tracks = [
        {
            "index": idx,
            "codec": s.get("codec_name"),
            "sample_rate": int(s.get("sample_rate") or 0),
            "channels": int(s.get("channels") or 0),
            "language": (s.get("tags") or {}).get("language"),
            "title": (s.get("tags") or {}).get("title"),
            "default": bool((s.get("disposition") or {}).get("default")),
        }
        for idx, s in enumerate(audio_streams)
    ]

    return {
        "path": str(p.resolve()),
        "duration_sec": round(duration, 4),
        "has_video": bool(v0),
        "has_audio": bool(a0),
        "video": (
            {
                "codec": v0.get("codec_name"),
                "width": v0.get("width"),
                "height": v0.get("height"),
                "r_frame_rate": v0.get("r_frame_rate"),
                "pix_fmt": v0.get("pix_fmt"),
            }
            if v0
            else None
        ),
        "audio": (
            {
                "codec": a0.get("codec_name"),
                "sample_rate": int(a0.get("sample_rate") or 0),
                "channels": int(a0.get("channels") or 0),
            }
            if a0
            else None
        ),
        "audio_tracks": audio_tracks,
        "subtitle_count": len(subtitle_streams),
    }


def extract_wav(
    input_path: str | Path,
    out_wav: str | Path,
    *,
    sample_rate: int = 48000,
    channels: int = 2,
) -> Path:
    """Extract PCM 16-bit WAV audio from any video/audio source."""
    out = Path(out_wav)
    out.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(
        [
            "-i",
            str(input_path),
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            str(sample_rate),
            "-ac",
            str(channels),
            str(out),
        ]
    )
    return out


def convert_to_wav(
    input_path: str | Path,
    out_wav: str | Path,
    *,
    sample_rate: int = 48000,
    channels: int = 1,
) -> Path:
    """Transcode an audio clip (mp3/wav/flac/m4a) to PCM 16-bit WAV."""
    return extract_wav(input_path, out_wav, sample_rate=sample_rate, channels=channels)


def read_wav_mono(path: str | Path) -> tuple[int, array.array]:
    """Read a PCM16 WAV file as normalized mono float samples in [-1.0, 1.0].

    Returns a compact `array('f')` (4 bytes per sample). A Python list of floats
    costs about 32 bytes per sample, which is gigabytes for a long video.
    """
    with wave.open(str(path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sr = wf.getframerate()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)

    if sampwidth != 2:
        raise ValueError(f"Expected 16-bit PCM WAV at {path}, got sample width {sampwidth} bytes")

    arr = array.array("h")
    arr.frombytes(raw)
    del raw
    if channels == 1:
        inv = 1.0 / 32768.0
        return sr, array.array("f", (s * inv for s in arr))

    inv = 1.0 / (32768.0 * channels)
    lanes = [arr[c::channels] for c in range(channels)]
    return sr, array.array("f", (sum(frame) * inv for frame in zip(*lanes)))


def write_wav(
    path: str | Path,
    samples: Sequence[float],
    *,
    sample_rate: int = 48000,
    channels: int = 1,
) -> Path:
    """Write normalized float samples in [-1.0, 1.0] to a 16-bit PCM WAV file."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    pcm = array.array("h")
    if channels == 1:
        for s in samples:
            clamped = max(-1.0, min(1.0, s))
            pcm.append(int(round(clamped * 32767.0)))
    elif channels == 2:
        for s in samples:
            clamped = max(-1.0, min(1.0, s))
            val = int(round(clamped * 32767.0))
            pcm.append(val)
            pcm.append(val)
    else:
        raise ValueError(f"Unsupported channel count: {channels}")

    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return out


def wav_duration(path: str | Path) -> float:
    """Return exact duration in seconds of a WAV file."""
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        return wf.getnframes() / float(sr) if sr else 0.0


def trim_silence_wav(
    in_wav: str | Path,
    out_wav: str | Path,
    *,
    threshold_db: float = -45.0,
    pad_sec: float = 0.03,
) -> float:
    """Trim leading and trailing digital silence from a mono WAV file and return new duration."""
    sr, samples = read_wav_mono(in_wav)
    if not samples:
        write_wav(out_wav, [], sample_rate=sr, channels=1)
        return 0.0
    amp_thresh = 10.0 ** (threshold_db / 20.0)
    first = 0
    last = len(samples) - 1
    while first < len(samples) and abs(samples[first]) < amp_thresh:
        first += 1
    while last > first and abs(samples[last]) < amp_thresh:
        last -= 1

    if first >= last:
        # All quiet; keep a short buffer or original
        trimmed = samples
    else:
        pad = int(pad_sec * sr)
        start = max(0, first - pad)
        end = min(len(samples), last + pad + 1)
        trimmed = samples[start:end]

    write_wav(out_wav, trimmed, sample_rate=sr, channels=1)
    return len(trimmed) / float(sr)


def compress_internal_silences(
    samples: Sequence[float],
    sr: int,
    target_reduction_sec: float,
    *,
    silence_thresh_db: float = -42.0,
    min_pause_sec: float = 0.18,
    keep_ratio: float = 0.45,
    min_keep_sec: float = 0.08,
) -> tuple[list[float], float]:
    """Trim internal pauses before applying speech time-stretch, returning (samples, reduced_sec)."""
    if not samples or target_reduction_sec <= 0.01 or sr <= 0:
        return list(samples), 0.0

    win = max(1, int(0.02 * sr))
    thresh = 10.0 ** (silence_thresh_db / 20.0)

    silent_spans: list[tuple[int, int]] = []
    in_sil = False
    sil_start = 0
    for i in range(0, len(samples), win):
        chunk = samples[i : i + win]
        rms = math.sqrt(sum(x * x for x in chunk) / len(chunk))
        is_sil = rms < thresh
        if is_sil and not in_sil:
            in_sil = True
            sil_start = i
        elif not is_sil and in_sil:
            in_sil = False
            silent_spans.append((sil_start, i))
    if in_sil:
        silent_spans.append((sil_start, len(samples)))

    # Keep only strictly internal pauses of sufficient duration
    min_pause_samples = int(min_pause_sec * sr)
    min_keep_samples = int(min_keep_sec * sr)
    internal_spans = [
        (s, e)
        for s, e in silent_spans
        if s > 0 and e < len(samples) and (e - s) >= min_pause_samples
    ]
    if not internal_spans:
        return list(samples), 0.0

    target_cut = int(round(target_reduction_sec * sr))
    remaining_cut = target_cut
    cut_regions: list[tuple[int, int]] = []

    for s, e in internal_spans:
        if remaining_cut <= 0:
            break
        span_len = e - s
        max_trim = max(0, min(int(span_len * (1.0 - keep_ratio)), span_len - min_keep_samples))
        trim_len = min(remaining_cut, max_trim)
        if trim_len <= 0:
            continue
        keep_len = span_len - trim_len
        half_keep = keep_len // 2
        cut_start = s + half_keep
        cut_end = cut_start + trim_len
        cut_regions.append((cut_start, cut_end))
        remaining_cut -= trim_len

    if not cut_regions:
        return list(samples), 0.0

    fade = min(int(0.010 * sr), 240)
    out: list[float] = []
    prev = 0
    for c_start, c_end in cut_regions:
        seg = list(samples[prev:c_start])
        if out and fade > 1 and len(out) >= fade and len(seg) >= fade:
            for k in range(fade):
                alpha = k / float(fade)
                out[-fade + k] = out[-fade + k] * (1.0 - alpha) + seg[k] * alpha
            out.extend(seg[fade:])
        else:
            out.extend(seg)
        prev = c_end
    tail = list(samples[prev:])
    if out and fade > 1 and len(out) >= fade and len(tail) >= fade:
        for k in range(fade):
            alpha = k / float(fade)
            out[-fade + k] = out[-fade + k] * (1.0 - alpha) + tail[k] * alpha
        out.extend(tail[fade:])
    else:
        out.extend(tail)

    reduced_sec = (len(samples) - len(out)) / float(sr)
    return out, max(0.0, reduced_sec)


def active_spans(
    samples: Sequence[float],
    sr: int,
    start_sec: float,
    end_sec: float,
    *,
    thresh_db: float = -42.0,
    win_sec: float = 0.05,
    min_pause_sec: float = 0.45,
    min_span_sec: float = 0.12,
) -> list[tuple[float, float]]:
    """Return absolute-time (start, end) spans of audible speech inside [start_sec, end_sec]."""
    if sr <= 0 or end_sec <= start_sec:
        return []
    win = max(1, int(win_sec * sr))
    i0 = max(0, int(round(start_sec * sr)))
    i1 = min(len(samples), int(round(end_sec * sr)))
    thresh = 10.0 ** (thresh_db / 20.0)

    flags: list[bool] = []
    for i in range(i0, i1, win):
        chunk = samples[i : min(i + win, i1)]
        if not chunk:
            break
        flags.append(math.sqrt(sum(x * x for x in chunk) / len(chunk)) >= thresh)

    spans: list[list[int]] = []
    for idx, active in enumerate(flags):
        if not active:
            continue
        if spans and (idx - spans[-1][1]) * win_sec < min_pause_sec:
            spans[-1][1] = idx + 1
        else:
            spans.append([idx, idx + 1])
    return [
        (round(start_sec + a * win_sec, 3), round(min(end_sec, start_sec + b * win_sec), 3))
        for a, b in spans
        if (b - a) * win_sec >= min_span_sec
    ]


def silent_dub_gaps(
    src_samples: Sequence[float],
    src_sr: int,
    dub_samples: Sequence[float],
    dub_sr: int,
    *,
    win_sec: float = 0.1,
    src_thresh_db: float = -38.0,
    dub_thresh_db: float = -48.0,
    min_gap_sec: float = 1.0,
) -> list[tuple[float, float]]:
    """Find stretches where the source speaker is audibly talking but the dub is silent."""

    def rms_db(samples: Sequence[float], sr: int, i: int) -> float:
        a = int(i * win_sec * sr)
        chunk = samples[a : a + max(1, int(win_sec * sr))]
        if not chunk:
            return -120.0
        rms = math.sqrt(sum(x * x for x in chunk) / len(chunk))
        return -120.0 if rms <= 1e-9 else 20.0 * math.log10(rms)

    n = int(min(len(src_samples) / src_sr, len(dub_samples) / dub_sr) / win_sec)
    gaps: list[tuple[float, float]] = []
    run_start: int | None = None
    for i in range(n):
        uncovered = (
            rms_db(src_samples, src_sr, i) >= src_thresh_db
            and rms_db(dub_samples, dub_sr, i) < dub_thresh_db
        )
        if uncovered and run_start is None:
            run_start = i
        elif not uncovered and run_start is not None:
            if (i - run_start) * win_sec >= min_gap_sec:
                gaps.append((round(run_start * win_sec, 2), round(i * win_sec, 2)))
            run_start = None
    if run_start is not None and (n - run_start) * win_sec >= min_gap_sec:
        gaps.append((round(run_start * win_sec, 2), round(n * win_sec, 2)))
    return gaps


def normalize_and_gain_samples(
    samples: Sequence[float],
    *,
    target_dbfs: float = -20.0,
    rel_gain_db: float = 0.0,
    max_abs_gain_db: float = 3.5,
) -> tuple[list[float], float]:
    """Normalize mono samples to `target_dbfs` plus bounded relative gain (`+-max_abs_gain_db`)."""
    if not samples:
        return [], 0.0
    rms = math.sqrt(sum(x * x for x in samples) / len(samples))
    if rms <= 1e-9:
        return list(samples), 0.0
    clamped_rel = max(-max_abs_gain_db, min(max_abs_gain_db, float(rel_gain_db)))
    desired_rms = 10.0 ** ((target_dbfs + clamped_rel) / 20.0)
    scale = desired_rms / rms
    peak = max(abs(x) for x in samples)
    if peak * scale > 0.96:
        scale = 0.96 / peak
    return [max(-0.98, min(0.98, x * scale)) for x in samples], round(clamped_rel, 2)


def compute_rms_envelope(path: str | Path, *, bins: int = 800) -> list[float]:
    """Compute a normalized [0.0, 1.0] RMS envelope across `bins` windows for a WAV file."""
    _, samples = read_wav_mono(path)
    if not samples or bins <= 0:
        return [0.0] * max(bins, 0)
    n = len(samples)
    env: list[float] = []
    for i in range(bins):
        start = min(n, int(i * n / bins))
        end = min(n, max(start + 1, int((i + 1) * n / bins)))
        chunk = samples[start:end]
        if not chunk:
            env.append(0.0)
            continue
        rms = math.sqrt(sum(x * x for x in chunk) / len(chunk))
        env.append(min(1.0, rms))
    return env


def slice_rms_dbfs(samples: Sequence[float], sr: int, start_sec: float, end_sec: float) -> float:
    """Return RMS energy in dBFS for a time range in a mono sample buffer."""
    i0 = max(0, int(round(start_sec * sr)))
    i1 = min(len(samples), int(round(end_sec * sr)))
    if i1 <= i0:
        return -120.0
    chunk = samples[i0:i1]
    rms = math.sqrt(sum(x * x for x in chunk) / len(chunk))
    if rms <= 1e-9:
        return -120.0
    return 20.0 * math.log10(rms)


def _atempo_chain(tempo: float) -> str:
    """Build a valid FFmpeg atempo filter chain for any positive tempo."""
    factors: list[float] = []
    remaining = tempo
    while remaining > 2.0:
        factors.append(2.0)
        remaining /= 2.0
    while remaining < 0.5:
        factors.append(0.5)
        remaining /= 0.5
    factors.append(remaining)
    return ",".join(f"atempo={f:.6f}" for f in factors)


def time_stretch_wav(
    in_wav: str | Path,
    out_wav: str | Path,
    tempo: float,
    *,
    use_rubberband: bool = False,
    sample_rate: int = 48000,
) -> Path:
    """Time-stretch a WAV file cleanly preserving pitch."""
    out = Path(out_wav)
    out.parent.mkdir(parents=True, exist_ok=True)
    if abs(tempo - 1.0) < 0.005:
        return convert_to_wav(in_wav, out, sample_rate=sample_rate, channels=1)

    if use_rubberband:
        af = f"rubberband=tempo={tempo:.6f}:pitch=1.0"
    else:
        af = _atempo_chain(tempo)

    run_ffmpeg(
        [
            "-i",
            str(in_wav),
            "-af",
            af,
            "-acodec",
            "pcm_s16le",
            "-ar",
            str(sample_rate),
            "-ac",
            "1",
            str(out),
        ]
    )
    return out


def measure_loudness(media_path: str | Path) -> dict[str, float]:
    """Measure integrated LUFS, true peak (dBTP), and LRA via FFmpeg loudnorm pass 1."""
    proc = run_ffmpeg(
        [
            "-i",
            str(media_path),
            "-vn",
            "-af",
            "loudnorm=I=-14:TP=-1.0:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ]
    )
    stderr = proc.stderr or ""
    matches = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", stderr, flags=re.DOTALL)
    if not matches:
        raise RuntimeError(f"Could not parse loudnorm JSON from ffmpeg output for {media_path}")
    info = json.loads(matches[-1])
    return {
        "integrated_lufs": float(info["input_i"]),
        "true_peak_dbtp": float(info["input_tp"]),
        "lra": float(info["input_lra"]),
        "threshold": float(info["input_thresh"]),
    }


def format_srt_timestamp(seconds: float) -> str:
    """Format seconds as HH:MM:SS,mmm for SRT subtitles."""
    ms_total = max(0, int(round(seconds * 1000.0)))
    hours, rem = divmod(ms_total, 3600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def write_srt(
    segments: list[dict[str, Any]],
    out_path: str | Path,
    *,
    text_key: str = "text",
    start_key: str = "start",
    end_key: str = "end",
) -> Path:
    """Write a list of segment dicts into a valid UTF-8 SRT file."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    for seg in segments:
        text = str(seg.get(text_key) or "").strip()
        if not text:
            continue
        start = format_srt_timestamp(float(seg[start_key]))
        end = format_srt_timestamp(float(seg[end_key]))
        # Number written cues, not input rows: SRT cue numbers must be contiguous.
        lines.append(f"{len(lines) + 1}\n{start} --> {end}\n{text}\n")
    out.write_text("\n".join(lines), encoding="utf-8")
    return out
