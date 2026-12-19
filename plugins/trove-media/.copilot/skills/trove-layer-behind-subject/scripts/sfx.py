#!/usr/bin/env python3
"""Synthesize a short stereo effects bed for a title: whoosh, impact and shimmer cues.

Standard library only, deterministic for a seed, and never louder than CEILING, so the
bed mix keeps its true-peak headroom. Mix the WAV with --audio-path and --audio-start."""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
import wave
from array import array
from dataclasses import asdict, dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from options import local, number

CEILING = 10 ** (-6 / 20)
LENGTHS = {'whoosh': 0.7, 'impact': 0.9, 'shimmer': 1.6}
RATES = (44100, 48000)


@dataclass(frozen=True)
class Cue:
    kind: str
    time: float
    gain: float
    length: float


def cue(text: str) -> Cue:
    """Parse kind:seconds[:gain[:length]]; gain is 0-1 and length in seconds."""
    parts = text.split(':')
    usage = f"expected kind:seconds[:gain[:length]] with kind one of {', '.join(LENGTHS)}"
    if not 2 <= len(parts) <= 4 or parts[0] not in LENGTHS:
        raise ValueError(usage)
    try:
        values = [number(p) for p in parts[1:]]
    except ValueError as exc:
        raise ValueError(usage) from exc
    time = values[0]
    gain = values[1] if len(values) > 1 else 1.0
    length = values[2] if len(values) > 2 else LENGTHS[parts[0]]
    if time < 0 or not 0 < gain <= 1 or not 0 < length <= 10:
        raise ValueError('cue time must be >= 0, gain in (0, 1] and length in (0, 10] seconds')
    return Cue(parts[0], time, gain, length)


def _whoosh(c: Cue, rate: int, rng: random.Random) -> tuple[list[float], list[float]]:
    count = round(c.length * rate)
    left, right = [0.0] * count, [0.0] * count
    slow = [0.0, 0.0]
    fast = [0.0, 0.0]
    phase = 0.0
    for n in range(count):
        u = n / count
        # Build to 75% of the length, then release quickly: air rushing past the camera.
        env = (u / 0.75) ** 3 if u <= 0.75 else math.cos(math.pi / 2 * (u - 0.75) / 0.25) ** 2
        phase += math.tau * (90 + 160 * env) / rate
        angle = (0.15 + 0.7 * u) * math.pi / 2
        for j, pan in enumerate((math.cos(angle), math.sin(angle))):
            noise = rng.uniform(-1, 1)
            fast[j] += (0.06 + 0.22 * env) * (noise - fast[j])
            slow[j] += (0.012 + 0.05 * env) * (noise - slow[j])
            value = c.gain * env * pan * (1.3 * (fast[j] - slow[j]) + 0.04 * math.sin(phase))
            (left if j == 0 else right)[n] = value
    return left, right


def _impact(c: Cue, rate: int, rng: random.Random) -> tuple[list[float], list[float]]:
    count = round(c.length * rate)
    mono = [0.0] * count
    for n in range(count):
        s = n / rate
        hit = (1 - math.exp(-s * 145)) * math.exp(-s * 4.65)
        # A falling low thump with a short transient on top.
        p = math.tau * (49 * s + 3.05 * (1 - math.exp(-s * 23)))
        body = hit * (0.75 * math.sin(p) + 0.22 * math.sin(2 * p + 0.16))
        click = 0.3 * rng.uniform(-1, 1) * math.exp(-s * 70)
        mono[n] = c.gain * (body + click)
    return mono, list(mono)


def _shimmer(c: Cue, rate: int, rng: random.Random) -> tuple[list[float], list[float]]:
    count = round(c.length * rate)
    left, right = [0.0] * count, [0.0] * count
    partials = ((0.0, 659.255, 0.32), (0.075, 987.77, 0.22), (0.146, 1318.51, 0.15))
    for n in range(count):
        s = n / rate
        for j, out in enumerate((left, right)):
            tone = 0.0
            for delay, freq, level in partials:
                u = s - delay - 0.009 * j
                if u > 0:
                    tone += level * math.exp(-u * 2.35) * (1 - math.exp(-u * 60)) * math.sin(math.tau * freq * u * (1 + 0.0009 * j))
            out[n] = c.gain * tone
    return left, right


VOICES = {'whoosh': _whoosh, 'impact': _impact, 'shimmer': _shimmer}


def render(cues: list[Cue], duration: float, rate: int, seed: int = 0) -> tuple[list[float], list[float]]:
    if rate not in RATES or not 0 < duration <= 60:
        raise ValueError('use 44100 or 48000 Hz and a duration up to 60 seconds')
    total = round(duration * rate)
    left, right = [0.0] * total, [0.0] * total
    for index, c in enumerate(cues):
        if c.time >= duration:
            raise ValueError(f'{c.kind} cue at {c.time}s is outside the {duration}s duration')
        voice_l, voice_r = VOICES[c.kind](c, rate, random.Random(seed * 1009 + index))
        start = round(c.time * rate)
        fade = max(1, round(0.01 * rate))
        for n, (a, b) in enumerate(zip(voice_l, voice_r)):
            if start + n >= total:
                break
            tail = min(1.0, (len(voice_l) - n) / fade)
            left[start + n] += a * tail
            right[start + n] += b * tail
    peak = max(max(map(abs, left), default=0), max(map(abs, right), default=0))
    if peak > CEILING:
        scale = CEILING / peak
        left = [v * scale for v in left]
        right = [v * scale for v in right]
    return left, right


def write(path: Path, left: list[float], right: list[float], rate: int) -> None:
    samples = array('h')
    for a, b in zip(left, right):
        samples.append(max(-32767, min(32767, round(a * 32767))))
        samples.append(max(-32767, min(32767, round(b * 32767))))
    if sys.byteorder != 'little':
        samples.byteswap()
    with wave.open(str(path), 'wb') as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(samples.tobytes())


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', type=local, required=True, help='new .wav file outside the skill directory')
    p.add_argument('--duration', type=number, required=True, help='seconds; usually the effect window')
    p.add_argument('--cue', type=cue, action='append', required=True, help='kind:seconds[:gain[:length]], repeatable')
    p.add_argument('--rate', type=int, choices=RATES, default=48000)
    p.add_argument('--seed', type=int, default=0)
    a = p.parse_args(argv)
    if a.out.suffix.lower() != '.wav' or a.out.exists() or not a.out.parent.is_dir():
        p.error('choose a new .wav path in an existing folder')
    if a.out.is_relative_to(Path(__file__).resolve().parents[1]):
        p.error('write effects into the job, not the skill directory')
    try:
        left, right = render(a.cue, a.duration, a.rate, a.seed)
    except ValueError as exc:
        p.error(str(exc))
    write(a.out, left, right, a.rate)
    peak = max(max(map(abs, left), default=0), max(map(abs, right), default=0))
    print(json.dumps(dict(output=str(a.out), duration=a.duration, rate=a.rate, seed=a.seed,
                          peakDbfs=round(20 * math.log10(peak), 2) if peak else None,
                          cues=[asdict(c) for c in a.cue])))


if __name__ == '__main__':
    main()
