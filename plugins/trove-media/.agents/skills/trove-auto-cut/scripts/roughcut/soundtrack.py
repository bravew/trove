"""Build the programme's sound from the tracks, exact to the sample.

The main shots keep their own sound under b-roll.  B-roll is silent.  Music
goes to a bed of its own.  ``mixplan`` decides where the camera's sound leads and
the music is off, and where the music leads.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Optional

import numpy as np

from . import decode, mixplan
from .common import frames_to_seconds, parse_fraction
from .picture import Canvas
from .timeline import main_track, visible_tracks

RATE = 48000
EDGE = 240  # 5 ms, enough to stop a click
CEILING = 0.97
LIMIT_BLOCK = 48  # 1 ms
LIMIT_REACH = 30  # the limiter turns down and up over this many blocks
JOIN_S = 0.3  # two shots' sounds cross over this long at a cut
SONG_IN_S = 1.0  # a song that starts partway through fades in
MUSIC_FADE_S = 1.5  # a song that ends before the picture fades out instead of stopping


def has_sound(canvas: Canvas, entry: dict) -> bool:
    if entry["kind"] == "audio":
        return True
    if entry["kind"] != "video":
        return False
    if "has_audio" in entry:
        return bool(entry["has_audio"])
    return bool(decode.probe(canvas.job.media_path(entry["path"], canvas.job_doc)).get("has_audio"))


def sample(frames: int | Fraction, rate: Fraction) -> int:
    return round(Fraction(frames) / rate * RATE)


def dialogue_items(timeline: dict) -> list[dict]:
    """The clips actually heard, including a game camera and any fallback shots."""
    tracks = [main_track(timeline), *(t for t in visible_tracks(timeline, "audio") if t["id"] == "game-sound")]
    return sorted((i for track in tracks for i in track["items"] if not i.get("mute")), key=lambda i: i["at"])


def continues(previous: Optional[dict], item: dict, rate: Fraction) -> bool:
    """True when two shots are one unbroken piece of the same file."""
    if not previous or previous.get("media") != item.get("media") or previous["at"] + previous["frames"] != item["at"]:
        return False
    end = parse_fraction(previous.get("in") or "0/1") + frames_to_seconds(previous["frames"], rate)
    return abs(end - parse_fraction(item.get("in") or "0/1")) < Fraction(1, 2) / rate


def _lay(canvas: Canvas, items: list[dict], total: int, first: int, soft: bool = False) -> Optional[np.ndarray]:
    """One track's sound on a silent bed.  Dissolves cross-fade, cuts get a 5 ms edge.

    With ``soft`` a cut crosses over too: each sound reaches a little past its
    picture, into the footage that was cut away, so a new street does not start
    with a bump.  Next to a silent or muted shot the fade stays inside its own
    shot, so nothing that was cut away is heard there.

    A ``mute`` shot is picture only: a game cut takes its sound from one camera
    on a track of its own.
    """
    rate = canvas.rate
    bed = np.zeros((total, 2), dtype=np.float32)
    used = False
    for index, item in enumerate(items):
        entry = canvas.media.get(item.get("media") or "")
        if entry is None or item.get("mute") or not has_sound(canvas, entry):
            continue
        before = items[index - 1] if index else None
        after = items[index + 1] if index + 1 < len(items) else None
        # Next to a muted shot the sound starts or stops here, so it needs an edge.
        before = None if before and before.get("mute") else before
        after = None if after and after.get("mute") else after

        def dissolve(incoming: Optional[dict], outgoing: Optional[dict]) -> int:
            transition = (incoming or {}).get("transition") or {}
            touching = incoming and outgoing and outgoing["at"] + outgoing["frames"] == incoming["at"]
            return transition.get("frames", 0) if touching and transition.get("kind") == "dissolve" else 0

        def same(other: Optional[dict]) -> bool:
            return bool(other) and (other.get("gain") or 0) == (item.get("gain") or 0)

        def meets(earlier: Optional[dict], later: Optional[dict], other: Optional[dict]) -> bool:
            """True when the shot on the other side of this cut is heard too."""
            source = canvas.media.get((other or {}).get("media") or "")
            return bool(source) and has_sound(canvas, source) and earlier["at"] + earlier["frames"] == later["at"]

        def crossing(other: dict) -> int:
            """Even frames of cross-over at a cut that is not a dissolve."""
            return min(max(2, round(JOIN_S * rate / 2) * 2), min(item["frames"], other["frames"]) // 2 * 2)

        flows_in, flows_out = continues(before, item, rate), continues(item, after, rate) if after else False
        fade_in, fade_out = dissolve(item, before), dissolve(after, item)
        alone = min(max(1, round(JOIN_S * rate / 2)), item["frames"] // 2) if soft else 0  # a fade inside the shot
        early, late = fade_in // 2, fade_out - fade_out // 2
        if soft and not fade_in and not (flows_in and same(before)) and item["at"] > 0:
            fade_in = crossing(before) if meets(before, item, before) else alone
            early = fade_in // 2 if meets(before, item, before) else 0
        if soft and not fade_out and not (flows_out and same(after)):
            fade_out = crossing(after) if meets(item, after, after) else alone
            late = fade_out - fade_out // 2 if meets(item, after, after) else 0
        start = item["at"] - early
        end = item["at"] + item["frames"] + late
        left, right = sample(start - first, rate), sample(end - first, rate)
        if right <= 0 or left >= total:
            continue
        source = parse_fraction(item.get("in") or "0/1") + frames_to_seconds(start - item["at"], rate)
        silent = max(0, round(-source * RATE))
        path = canvas.job.media_path(entry["path"], canvas.job_doc)
        length = right - left
        sound = decode.read_sound(path, float(max(source, 0)), max(0, length - silent) / RATE, RATE)
        sound = np.concatenate([np.zeros((silent, 2), np.float32), sound])[:length].copy()
        if item.get("gain"):
            sound *= 10 ** (item["gain"] / 20)
        for frames, joined, flows, head in ((fade_in, same(before) and flows_in, flows_in, True), (fade_out, same(after) and flows_out, flows_out, False)):
            if frames:
                count = min(length, sample(frames, rate))
                ramp = np.linspace(0, 1, count, dtype=np.float32)[:, None]
                # One unbroken sound at two volumes adds up by itself; two different sounds need equal power.
                ramp = ramp if flows else np.sin(ramp * np.pi / 2)
            elif not joined:
                count = min(length // 2, EDGE)
                ramp = np.linspace(0, 1, count, dtype=np.float32)[:, None]
            else:
                continue
            if head:
                sound[:count] *= ramp
            else:
                sound[length - count:] *= ramp[::-1]
        low, high = max(0, left), min(total, right)
        bed[low:high] += sound[low - left:high - left]
        used = True
    return bed if used else None


def headroom(bed: np.ndarray) -> tuple[np.ndarray, float]:
    """``bed`` turned down until nothing clips in a WAV, and by how many dB."""
    peak = float(np.abs(bed).max()) if len(bed) else 0.0
    return (bed / peak, float(20 * np.log10(peak))) if peak > 1 else (bed, 0.0)


def _fade_music(bed: np.ndarray, items: list[dict], first: int, total: int, rate: Fraction) -> None:
    """Fade a song that stops before the picture, and one that starts partway through, so neither jumps."""
    order = sorted(items, key=lambda i: i["at"])
    for index, item in enumerate(order):
        before = order[index - 1] if index else None
        after = order[index + 1] if index + 1 < len(order) else None
        if parse_fraction(item.get("in") or "0/1") > 0 and not (before and before["at"] + before["frames"] >= item["at"]):
            _slope(bed, sample(item["at"] - first, rate), round(SONG_IN_S * RATE), rising=True)
        end = sample(item["at"] + item["frames"] - first, rate)
        # At the end of the programme the mix itself fades the bed.
        if end < total and not (after and after["at"] <= item["at"] + item["frames"]):
            _slope(bed, end - round(MUSIC_FADE_S * RATE), round(MUSIC_FADE_S * RATE), rising=False)


def _slope(bed: np.ndarray, start: int, count: int, *, rising: bool) -> None:
    low, high = max(0, start), min(len(bed), start + count)
    if low < high:
        shape = (np.arange(low, high) - start) / count
        bed[low:high] *= (shape if rising else 1 - shape).astype(np.float32)[:, None]


def build(canvas: Canvas, timeline: dict, first: int, last: int, whole: Optional[dict] = None) -> tuple[np.ndarray, Optional[np.ndarray]]:
    """``(main sound, music bed or None)`` for programme frames ``[first, last)``, each at its planned volume.

    ``whole`` is the full timeline when ``timeline`` holds only some of its tracks.
    """
    total = sample(last - first, canvas.rate)
    main = np.zeros((total, 2), dtype=np.float32)
    music = None
    shots = main_track(timeline)
    for track in [shots] + visible_tracks(timeline, "audio"):
        bed = _lay(canvas, track.get("items", []), total, first, soft=track is shots)
        if bed is None:
            continue
        if track.get("role") == "music":
            _fade_music(bed, track.get("items", []), first, total, canvas.rate)
            music = bed if music is None else music + bed
        else:
            main += bed
    planned = mixplan.gains(canvas, whole or timeline, first, total, RATE) if music is not None and (whole or main.any()) else None
    if planned:
        main *= planned[0][:, None]
        music *= planned[1][:, None]
    return main, music


def limit(samples: np.ndarray, ceiling: float = CEILING) -> np.ndarray:
    """Turn down only the moments that would clip, so one loud shot does not lower the rest of the programme."""
    count = -(-len(samples) // LIMIT_BLOCK)
    padded = np.zeros((count * LIMIT_BLOCK, samples.shape[1]), np.float32)
    padded[:len(samples)] = np.abs(samples)
    need = np.minimum(1, ceiling / np.maximum(padded.reshape(count, -1).max(axis=1), 1e-9))
    reach = LIMIT_REACH
    held = np.lib.stride_tricks.sliding_window_view(np.pad(need, reach + 1, mode="edge"), 2 * reach + 3).min(axis=1)
    smooth = np.convolve(np.pad(held, reach, mode="edge"), np.full(2 * reach + 1, 1 / (2 * reach + 1)), "valid")
    gain = np.interp(np.arange(len(samples)), (np.arange(count) + 0.5) * LIMIT_BLOCK, smooth).astype(np.float32)
    return np.clip(samples * gain[:, None], -ceiling, ceiling)


def level_db(samples: np.ndarray) -> float:
    return float(10 * np.log10(np.mean(np.square(samples, dtype=np.float64)) + 1e-10)) if len(samples) else -100.0
