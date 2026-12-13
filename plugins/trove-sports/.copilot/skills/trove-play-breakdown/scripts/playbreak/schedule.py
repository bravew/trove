"""Resolve native presentation instants once, before opening an encoder."""
from __future__ import annotations

import math
import subprocess
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

from .config import ConfigError, Portrait
from .media import MediaInfo, need
from .portrait import Event, Frame
from .timeline import Segment


def timestamps(path: Path, fps: Fraction, frames: int) -> None:
    """Reject variable-rate sources, including those with a plausible average rate.

    Packet order may differ from presentation order. Compare sorted PTS against
    absolute boundaries, allowing one tick of container quantization.
    """
    result = subprocess.run([need('ffprobe'), '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                             'stream=time_base:packet=pts', '-of', 'default=nw=1:nk=1', str(path)],
                            capture_output=True, text=True)
    lines = result.stdout.splitlines()
    try:
        tick = Fraction(lines[-1])
        pts = sorted(int(t) for t in lines[:-1])
    except (ValueError, IndexError, ZeroDivisionError) as exc:
        raise ConfigError(f'{path}: missing presentation timestamps') from exc
    if (result.returncode or tick <= 0 or len(pts) != frames or not pts or pts[0] != 0
            or any(b <= a for a, b in zip(pts, pts[1:]))
            or any(abs(t * tick - k / fps) > tick for k, t in enumerate(pts))):
        raise ConfigError(f'{path}: unsupported variable-rate or shifted video; use zero-based CFR footage')


def schedule(settings: Portrait, segments: list[Segment], source: MediaInfo,
             events: tuple[Event, ...] = ()) -> tuple[Frame, ...]:
    fps = settings.fps
    native = Fraction(source.fps).limit_denominator(1_000_000)
    frames: list[Frame] = []
    for seg in segments:
        first = round(seg.start * fps)
        end = round((seg.start + seg.dur) * fps)
        if first != len(frames) or end <= first or end > settings.frames:
            raise ConfigError(f'segments[{seg.index}]: gap, overlap or invalid frame budget')
        if not seg.time_keys or any(b[0] <= a[0] for a, b in zip(seg.time_keys, seg.time_keys[1:])):
            raise ConfigError(f'segments[{seg.index}].time needs strictly increasing output times')
        positions = []
        for k in range(first, end):
            instant = seg.src_at(float((k - first) / fps)) * source.fps
            if not math.isfinite(instant) or not 0 <= instant < source.frames:
                raise ConfigError(f'segments[{seg.index}].time is outside the native source at frame {k}')
            positions.append(instant)
            frames.append(Frame(k, seg, k - first, min(source.frames - 1, round(instant)), fps, native))
        # A downsampled replay can stride over a contact. Pin its nearest slot,
        # never synthesize the contact or silently discard a second event.
        pins: dict[int, int] = {}
        for event in events:
            if event.review != 'confirmed' or not min(positions) <= event.frame <= max(positions):
                continue
            slot = first + min(range(len(positions)), key=lambda i: abs(positions[i] - event.frame))
            if pins.setdefault(slot, event.frame) != event.frame:
                raise ConfigError(f'{seg.id}: contacts share one output frame; slow down the replay')
            frames[slot] = replace(frames[slot], source=event.frame)
    if len(frames) != settings.frames:
        raise ConfigError(f'portrait.frames: scheduled {len(frames)}, expected {settings.frames}')
    return tuple(frames)
