"""Voice-lock verification: keep one voice per speaker across every dubbed clip.

Cloning from a per-segment reference transfers local tone, but a noisy or atypical
reference can also drag the *timbre* away from the speaker (a brighter, thinner voice
for a few seconds). This module measures each clip's long-term average spectrum (LTAS)
against the speaker's global reference so `tts` can re-render drifting clips.
"""

from __future__ import annotations

import math
from pathlib import Path
from statistics import median
from typing import Any

from ..runners import run_isolated_python


# RMS difference (dB, across spectral bands, level removed) above which a clip no
# longer sounds like the speaker. Calibrated on cloned Qwen3-TTS output: same-speaker
# clips sit around 2-4 dB, an audibly different voice sits above 5.5 dB.
DEFAULT_MAX_TIMBRE_DISTANCE_DB = 5.0

_ANALYSIS_WORKER = """
import json, sys
from pathlib import Path
import numpy as np
import soundfile as sf

in_path, out_path = sys.argv[1], sys.argv[2]
cfg = json.loads(Path(in_path).read_text(encoding="utf-8"))
SR = 24000
N_BANDS = 40
edges = np.geomspace(80.0, 8000.0, N_BANDS + 1)

def analyze(path):
    x, sr = sf.read(path, dtype="float32")
    if x.ndim > 1:
        x = x.mean(axis=1)
    if sr != SR and len(x) > 1:
        x = np.interp(np.linspace(0, len(x) - 1, int(len(x) * SR / sr)), np.arange(len(x)), x)
    fl, hop = 1024, 256
    if len(x) < fl:
        return {"ltas": None, "f0": 0.0}
    win = np.hanning(fl)
    freqs = np.fft.rfftfreq(fl, 1.0 / SR)
    frames = []
    for i in range(0, len(x) - fl, hop):
        fr = x[i:i + fl]
        frames.append((float(np.sqrt((fr ** 2).mean())), np.abs(np.fft.rfft(fr * win)) ** 2, fr))
    if not frames:
        return {"ltas": None, "f0": 0.0}
    peak = max(f[0] for f in frames)
    voiced = [f for f in frames if f[0] > peak * 0.1]
    if not voiced:
        return {"ltas": None, "f0": 0.0}
    power = np.mean([f[1] for f in voiced], axis=0)
    bands = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (freqs >= lo) & (freqs < hi)
        bands.append(10 * np.log10(power[m].mean() + 1e-12) if m.any() else -120.0)
    bands = np.array(bands)
    bands = bands - bands.mean()
    f0s = []
    for rms, _, fr in voiced[::2]:
        fr = fr[:960] * np.hanning(960)
        ac = np.correlate(fr, fr, "full")[959:]
        lo, hi = int(SR / 300), int(SR / 70)
        k = lo + int(np.argmax(ac[lo:hi]))
        if ac[k] / (ac[0] + 1e-9) > 0.35:
            f0s.append(SR / k)
    return {"ltas": [round(float(b), 3) for b in bands], "f0": float(np.median(f0s)) if f0s else 0.0}

out = {}
for job in cfg["jobs"]:
    out[job["id"]] = analyze(job["path"])
Path(out_path).write_text(json.dumps(out), encoding="utf-8")
"""


def analyze_clips(clips: dict[str, Path | str]) -> dict[str, dict[str, Any]]:
    """Measure `{"ltas": [...], "f0": hz}` for each `{id: wav_path}` in one isolated worker."""
    if not clips:
        return {}
    jobs = [{"id": cid, "path": str(path)} for cid, path in clips.items()]
    return run_isolated_python("audio-analysis", _ANALYSIS_WORKER, payload={"jobs": jobs})


def timbre_distance(a: list[float] | None, b: list[float] | None) -> float:
    """RMS spectral difference in dB between two LTAS vectors (level already removed)."""
    if not a or not b or len(a) != len(b):
        return float("inf")
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)) / len(a))


def drifting_clips(
    distances: dict[str, float],
    *,
    max_distance_db: float = DEFAULT_MAX_TIMBRE_DISTANCE_DB,
    relative_margin_db: float = 1.5,
) -> list[str]:
    """Return clip ids whose timbre drifted from the speaker's reference."""
    if not distances:
        return []
    finite = [d for d in distances.values() if math.isfinite(d)]
    base = median(finite) if finite else 0.0
    limit = max(max_distance_db, base + relative_margin_db)
    return sorted(cid for cid, d in distances.items() if not math.isfinite(d) or d > limit)
