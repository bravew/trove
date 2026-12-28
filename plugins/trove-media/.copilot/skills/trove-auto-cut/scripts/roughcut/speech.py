"""Where somebody is speaking, so no cut lands inside a sentence.

A transcript gives sentences.  Without one, the Silero voice detector listens
to the recording itself on this computer.  That says "a voice is here", not
what it says.  Systems without that package use a simple method that also takes
music, crowds and engines for a voice, so its findings need a closer look.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

import numpy as np

from . import decode
from .common import Job, RoughCutError

RATE = 16000
HOP = 160  # 10 ms
WINDOW = 640  # 40 ms
SPECTRUM = 2048
JOIN_GAP_S = 0.30
SILENT_RMS = 10 ** (-55 / 20)  # no voice is this quiet
MIN_SPEECH_S = 0.20
EDGE_S = 0.06
VOICE_ON, VOICE_OFF = 0.5, 0.35
# Long noise makes the detector deaf to a voice, so it starts afresh about every
# 10 s, after listening to the 2 s before.  The grid counts from the first sample.
BLOCK_CHUNKS, WARM_CHUNKS = 320, 64

_CUE_RE = re.compile(
    r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})"
)

Ranges = list[tuple[float, float]]


def voiced_frames(samples: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """``(is voiced, level in dB)`` every 10 ms of 16 kHz sound."""
    count = max(0, (len(samples) - WINDOW) // HOP + 1)
    level, periodic = np.zeros(count), np.zeros(count)
    if count == 0:
        return np.zeros(0, bool), level
    window = np.hanning(WINDOW).astype(np.float32)
    freqs = np.fft.rfftfreq(SPECTRUM, 1 / RATE)
    band = (freqs >= 90) & (freqs <= 4000)
    # Dividing by the window's own correlation makes a steady tone score 1.
    shape = np.fft.irfft(np.abs(np.fft.rfft(window, SPECTRUM)) ** 2)
    low, high = RATE // 400, RATE // 80  # one pitch period of a voice
    for first in range(0, count, 4096):
        rows = np.arange(first, min(count, first + 4096))
        block = samples[rows[:, None] * HOP + np.arange(WINDOW)] * window
        auto = np.fft.irfft(np.abs(np.fft.rfft(block, SPECTRUM)) ** 2 * band)
        energy = auto[:, 0] / shape[0]
        level[rows] = 10 * np.log10(energy + 1e-10)
        periodic[rows] = (auto[:, low:high] / shape[low:high]).max(axis=1) / (energy + 1e-12)
    floor = np.percentile(level, 15)
    return (periodic > 0.5) & (level > max(floor + 6, -55)), level


def detected_ranges(samples: np.ndarray) -> Optional[Ranges]:
    """Speech found by the Silero model, or None when it is not installed."""
    try:
        from pysilero_vad import SileroVoiceActivityDetector
    except (ImportError, OSError):
        return None
    detector = SileroVoiceActivityDetector()
    chunk = detector.chunk_samples()
    padded = np.pad(samples, (0, -len(samples) % chunk))
    pcm = (padded.clip(-1, 1) * 32767).astype(np.int16)
    runs: list[list[int]] = []
    speaking = False

    def listen(index: int) -> float:
        return detector.process_chunk(pcm[index * chunk:(index + 1) * chunk].tobytes())

    for index in range(len(pcm) // chunk):
        if index and index % BLOCK_CHUNKS == 0:
            detector.reset()
            for earlier in range(index - WARM_CHUNKS, index):
                listen(earlier)
        chance = listen(index)
        speaking = chance >= (VOICE_OFF if speaking else VOICE_ON)
        if not speaking:
            continue
        if runs and (index - runs[-1][1]) * chunk <= JOIN_GAP_S * RATE:
            runs[-1][1] = index + 1
        else:
            runs.append([index, index + 1])
    return [(a * chunk / RATE, min(b * chunk, len(samples)) / RATE) for a, b in runs if (b - a) * chunk >= MIN_SPEECH_S * RATE]


def find_speech(samples: np.ndarray) -> tuple[Ranges, str]:
    """Speech in 16 kHz sound, and the method that found it."""
    found = detected_ranges(samples)
    return (found, "voice detector") if found is not None else (speech_ranges(samples), "simple method")


def speech_ranges(samples: np.ndarray) -> Ranges:
    """The simple method: voiced sound whose loudness changes like speech."""
    voiced, level = voiced_frames(samples)
    runs: list[list[int]] = []
    for index in np.flatnonzero(voiced):
        if runs and index - runs[-1][1] <= JOIN_GAP_S * RATE / HOP:
            runs[-1][1] = int(index)
        else:
            runs.append([int(index), int(index)])
    result = []
    for start, end in runs:
        if voiced[start:end + 1].sum() * HOP / RATE < MIN_SPEECH_S:
            continue
        # A hum, an engine or a held note keeps its level.  Speech does not.
        if level[start:end + 1].std() < 2.0:
            continue
        result.append((start * HOP / RATE, (end * HOP + WINDOW) / RATE))
    return result


def transcript_lines(job: Job, media_id: str) -> Optional[list[tuple[float, float, str]]]:
    """``(start, end, text)`` from ``transcripts/<media id>.json``, ``.srt`` or ``.vtt``."""
    for suffix in (".json", ".srt", ".vtt"):
        path = job.directory / "transcripts" / f"{media_id}{suffix}"
        if not path.is_file():
            continue
        text = path.read_text("utf-8", errors="replace").replace("\r\n", "\n")
        try:
            if suffix == ".json":
                document = json.loads(text)
                rows = document.get("segments", []) if isinstance(document, dict) else document
                return sorted((float(row["start"]), float(row["end"]), str(row.get("text") or "")) for row in rows)
            lines = []
            cues = list(_CUE_RE.finditer(text))
            for match, following in zip(cues, [*cues[1:], None]):
                times = []
                for hours, minutes, seconds, part in (match.groups()[:4], match.groups()[4:]):
                    times.append(int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds) + int(part.ljust(3, "0")) / 1000)
                # The words run from the line after the times to the next empty line.
                rest = text[match.end():following.start() if following else None]
                spoken = rest.partition("\n")[2].split("\n\n")[0]
                lines.append((times[0], times[1], re.sub(r"<[^>]*>", "", spoken)))
            return sorted(lines)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise RoughCutError(f"transcripts/{path.name} is not a transcript: {exc}") from exc
    return None


def transcript(job: Job, media_id: str) -> Optional[Ranges]:
    """Sentence ranges from the transcript of one file."""
    lines = transcript_lines(job, media_id)
    return None if lines is None else [(start, end) for start, end, _ in lines]


def _with_sound(job: Job, entry: dict, source: Path, ranges: Ranges) -> Ranges:
    """Without the sentences that lie over silence: engines write words where nobody speaks."""
    if not ranges or not entry.get("has_audio"):
        return ranges
    first = max(0.0, min(a for a, _ in ranges))
    last = max(b for _, b in ranges)
    wav = job.audio_dir / f"{entry['id']}.wav"
    samples, rate = decode.read_wav(wav) if wav.is_file() else (None, 0)
    if rate == RATE:
        samples = np.asarray(samples[int(first * rate):int(last * rate) + 1]).reshape(-1)
    else:
        samples = decode.read_sound(source, first, last - first, RATE, 1)[:, 0]
    window = RATE // 10

    def heard(start: float, end: float) -> bool:
        part = samples[max(0, int((start - first) * RATE)):int((end - first) * RATE)]
        if not len(part):
            return True  # nothing to measure, so the transcript stands
        part = np.pad(part, (0, -len(part) % window)).reshape(-1, window)
        return bool(np.sqrt(np.mean(np.square(part), axis=1)).max() > SILENT_RMS)

    return [(a, b) for a, b in ranges if heard(a, b)]


def ranges_near(job: Job, entry: dict, source: Path, start: float, end: float) -> tuple[Ranges, str]:
    """Speech in one source between two times, and where that knowledge comes from."""
    known = transcript(job, entry["id"])
    if known is not None:
        return _with_sound(job, entry, source, [r for r in known if r[1] > start and r[0] < end]), "transcript"
    start = max(0.0, start)
    wav = job.audio_dir / f"{entry['id']}.wav"
    samples, rate = decode.read_wav(wav) if wav.is_file() else (None, 0)
    # The detector's answers depend on what it heard before.  Always start at the start and
    # keep the ranges that reach the window, so the same file gives the same answers.
    if rate == RATE:
        samples = samples[:int(end * rate)]
    else:
        samples = decode.read_sound(source, 0, end, RATE, 1)[:, 0]
    found, method = find_speech(samples)
    return [(a, b) for a, b in found if a < end and b > start], method


def cut_in_speech(ranges: Ranges, at: float) -> Optional[tuple[float, float]]:
    """The spoken range that a cut at ``at`` breaks, or None."""
    return next(((a, b) for a, b in ranges if a + EDGE_S < at < b - EDGE_S), None)
