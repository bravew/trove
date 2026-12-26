"""Measure shake by removing the smooth camera path and keeping the rest.

A deliberate pan or a steady tripod shot moves smoothly, so its path is
removed and the score stays near zero.  When frames cannot be matched (a
scene change, noise, a featureless wall) the result is ``unknown``; a weak
match is never reported as shaky.
"""
from __future__ import annotations

from typing import Optional

import numpy as np

# Provisional until the real-footage check: rms residual as % of frame width.
# A walking bob lands between gentle handheld and real shake, so it stays below.
JITTER_THRESHOLD_PCT = 2.0
STRONG_MATCH = 0.35
MIN_STRONG_RATIO = 0.6
SMOOTH_SECONDS = 1.0
# Shake turns back again and again.  A pan never does, and a camera swung to a
# new subject turns once, so residual counts only near several turns.
TURN_WINDOW_S = 1.0
TURN_MIN_PCT = 1.0
TURNS_FOR_SHAKE = 3
PROVISIONAL = True


def _as_frames(frames) -> np.ndarray:
    array = np.asarray(frames, dtype=np.float32)
    if array.ndim == 4:
        array = array.mean(axis=-1)
    if array.ndim == 2:
        array = array[None, ...]
    return array


def _overlap_ncc(a: np.ndarray, b: np.ndarray, dy: int, dx: int) -> float:
    h, w = a.shape
    if dx >= 0:
        ax0, ax1, bx0, bx1 = 0, w - dx, dx, w
    else:
        ax0, ax1, bx0, bx1 = -dx, w, 0, w + dx
    if dy >= 0:
        ay0, ay1, by0, by1 = 0, h - dy, dy, h
    else:
        ay0, ay1, by0, by1 = -dy, h, 0, h + dy
    if ax1 - ax0 < w // 4 or ay1 - ay0 < h // 4:
        return 0.0
    pa = a[ay0:ay1, ax0:ax1]
    pb = b[by0:by1, bx0:bx1]
    pa = pa - pa.mean()
    pb = pb - pb.mean()
    denom = float(np.sqrt((pa * pa).sum() * (pb * pb).sum()))
    if denom < 1e-6:
        return 0.0
    return float((pa * pb).sum() / denom)


def estimate_shift(prev: np.ndarray, cur: np.ndarray) -> tuple[float, float, float]:
    """Return (dx, dy, match) between two grayscale frames.

    ``match`` is the normalised correlation of the overlapping area after
    shifting; values below STRONG_MATCH mean the frames could not be matched.
    """
    p = np.asarray(prev, dtype=np.float32)
    c = np.asarray(cur, dtype=np.float32)
    p = p - p.mean()
    c = c - c.mean()
    if float((p * p).sum()) < 1e-3 or float((c * c).sum()) < 1e-3:
        return 0.0, 0.0, 0.0
    spectrum = np.fft.rfft2(p)
    spectrum_cur = np.fft.rfft2(c)
    cross = spectrum_cur * np.conj(spectrum)
    magnitude = np.abs(cross)
    cross = cross / (magnitude + 1e-6)
    correlation = np.fft.irfft2(cross, s=p.shape)
    peak_index = np.unravel_index(int(np.argmax(correlation)), correlation.shape)
    h, w = p.shape
    dy, dx = int(peak_index[0]), int(peak_index[1])
    if dy > h // 2:
        dy -= h
    if dx > w // 2:
        dx -= w
    match = _overlap_ncc(p, c, dy, dx)
    return float(dx), float(dy), max(0.0, match)


def shifts_from_frames(frames) -> tuple[np.ndarray, np.ndarray]:
    array = _as_frames(frames)
    n = array.shape[0]
    shifts = np.zeros((max(n - 1, 0), 2), dtype=np.float32)
    matches = np.zeros(max(n - 1, 0), dtype=np.float32)
    for index in range(n - 1):
        dx, dy, match = estimate_shift(array[index], array[index + 1])
        shifts[index] = (dx, dy)
        matches[index] = match
    return shifts, matches


def _smooth_path(path: np.ndarray, window: int) -> np.ndarray:
    """Local quadratic fit, so constant speed and smooth acceleration vanish.

    A moving average would leave a residue at the ends of every pan and at the
    start of a whip pan.  The first and last half window are read from the fit
    of the nearest full window instead of padding the path.
    """
    count = len(path)
    window = min(window, count if count % 2 else count - 1)
    if window < 5:
        return path.copy()
    half = window // 2
    offsets = np.arange(-half, half + 1, dtype=np.float64)
    design = np.stack([np.ones_like(offsets), offsets, offsets**2], axis=1)
    fit = np.linalg.pinv(design)
    smoothed = np.empty_like(path, dtype=np.float64)
    for axis in range(path.shape[1]):
        values = path[:, axis].astype(np.float64)
        smoothed[half : count - half, axis] = np.convolve(values, fit[0][::-1], mode="valid")
        smoothed[:half, axis] = design[:half] @ (fit @ values[:window])
        smoothed[count - half :, axis] = design[half + 1 :] @ (fit @ values[count - window :])
    return smoothed


def build_path(shifts: np.ndarray, matches: np.ndarray, strong_match: float = STRONG_MATCH) -> np.ndarray:
    """Cumulative camera path; unmatched pairs (cuts, noise) hold still."""
    path = np.zeros((len(shifts) + 1, 2), dtype=np.float32)
    for index, (dx, dy) in enumerate(shifts):
        if matches[index] >= strong_match:
            path[index + 1] = path[index] + (dx, dy)
        else:
            path[index + 1] = path[index]
    return path


def residual_path(path: np.ndarray, fps: float, width: float, smooth_seconds: float = SMOOTH_SECONDS) -> np.ndarray:
    window = max(5, int(round(fps * smooth_seconds)))
    if window % 2 == 0:
        window += 1
    residual = path - _smooth_path(path, window)
    return residual * _trembles(path, fps, width)


def turning_points(values: np.ndarray, least: float) -> list[int]:
    """Frames where one axis changes direction by a swing of at least ``least``."""
    turns: list[int] = []
    low = high = 0
    direction = 0
    for index in range(1, len(values)):
        if values[index] > values[high]:
            high = index
        if values[index] < values[low]:
            low = index
        if direction >= 0 and values[high] - values[index] >= least:
            if direction or high > 0:
                turns.append(high)
            direction, low = -1, index
        elif direction <= 0 and values[index] - values[low] >= least:
            if direction or low > 0:
                turns.append(low)
            direction, high = 1, index
    return turns


def _trembles(path: np.ndarray, fps: float, width: float) -> np.ndarray:
    """Per frame and axis: does the path turn back several times nearby?

    A fast deliberate move leaves a residue where it starts, stops or swings
    back, however it is smoothed, so it is excluded here.  Shake that is
    slower than the pan it rides on also hides, which is the safe way to err.
    """
    half = max(2, int(round(fps * TURN_WINDOW_S / 2)))
    result = np.zeros(path.shape, dtype=bool)
    for axis in range(path.shape[1]):
        turned = np.zeros(len(path) + 1, dtype=np.int64)
        turned[np.asarray(turning_points(path[:, axis], width * TURN_MIN_PCT / 100), dtype=np.int64) + 1] = 1
        total = np.cumsum(turned)
        for index in range(len(path)):
            start = max(0, min(index - half, len(path) - 2 * half))
            stop = min(len(path), start + 2 * half)
            result[index, axis] = total[stop] - total[start] >= TURNS_FOR_SHAKE
    return result


def score_residual(residual: np.ndarray, width: float) -> float:
    if len(residual) == 0:
        return 0.0
    rms = float(np.sqrt(np.mean(residual[:, 0] ** 2 + residual[:, 1] ** 2)))
    return 100.0 * rms / float(width)


def analyze_jitter(
    frames,
    fps: float,
    width: Optional[float] = None,
    *,
    threshold_pct: float = JITTER_THRESHOLD_PCT,
) -> dict:
    """Whole-clip shake score from dense grayscale frames."""
    array = _as_frames(frames)
    if array.shape[0] < 4:
        return {
            "status": "unknown", "match": "weak", "score_pct": None,
            "reason": "too few frames to measure", "threshold_pct": threshold_pct,
            "provisional": PROVISIONAL,
        }
    width = float(width or array.shape[2])
    shifts, matches = shifts_from_frames(array)
    strong = matches >= STRONG_MATCH
    ratio = float(strong.mean()) if len(strong) else 0.0
    if ratio < MIN_STRONG_RATIO:
        return {
            "status": "unknown",
            "match": "weak",
            "score_pct": None,
            "strong_pairs": int(strong.sum()),
            "pairs": int(len(strong)),
            "reason": "frames could not be matched reliably; not called shaky",
            "threshold_pct": threshold_pct,
            "provisional": PROVISIONAL,
        }
    path = build_path(shifts, matches)
    residual = residual_path(path, fps, width)
    score = score_residual(residual, width)
    return {
        "status": "measured",
        "match": "strong",
        "score_pct": round(score, 3),
        "strong_pairs": int(strong.sum()),
        "pairs": int(len(strong)),
        "jittery": score >= threshold_pct,
        "threshold_pct": threshold_pct,
        "provisional": PROVISIONAL,
    }


def jitter_windows(
    shifts: np.ndarray,
    matches: np.ndarray,
    fps: float,
    width: float,
    *,
    window_s: float = 2.0,
    hop_s: float = 0.5,
    threshold_pct: float = JITTER_THRESHOLD_PCT,
) -> list[dict]:
    """Local shake scores across a clip (strong matches only)."""
    if len(shifts) < max(4, int(fps * 0.5)):
        return []
    strong = matches >= STRONG_MATCH
    if float(strong.mean()) < MIN_STRONG_RATIO:
        return []
    path = build_path(shifts, matches)
    residual = residual_path(path, fps, width)
    window_frames = max(4, int(round(fps * window_s)))
    hop_frames = max(1, int(round(fps * hop_s)))
    results: list[dict] = []
    for start in range(0, max(1, len(residual) - window_frames + 1), hop_frames):
        end = min(len(residual), start + window_frames)
        if end - start < window_frames // 2:
            break
        pair_slice = strong[start:min(end, len(strong))]
        if len(pair_slice) == 0 or float(pair_slice.mean()) < MIN_STRONG_RATIO:
            continue
        score = score_residual(residual[start:end], width)
        results.append({
            "start_s": start / fps,
            "end_s": end / fps,
            "score_pct": round(score, 3),
            "jittery": score >= threshold_pct,
        })
    return results


def merge_jitter_ranges(windows: list[dict], fps: float, gap_s: float = 0.75) -> list[dict]:
    ranges: list[dict] = []
    for window in windows:
        if not window["jittery"]:
            continue
        if ranges and window["start_s"] <= ranges[-1]["end_s"] + gap_s:
            ranges[-1]["end_s"] = max(ranges[-1]["end_s"], window["end_s"])
            ranges[-1]["score_pct"] = max(ranges[-1]["score_pct"], window["score_pct"])
        else:
            ranges.append({
                "start_s": window["start_s"],
                "end_s": window["end_s"],
                "score_pct": window["score_pct"],
            })
    return ranges
