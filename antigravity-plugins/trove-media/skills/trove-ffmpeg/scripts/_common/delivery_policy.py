"""Finished video targets, not editing intermediates. Keep standalone copies in sync.

Canonical copy: trove-auto-cut/scripts/roughcut/delivery_policy.py.
"""
import functools
import math
import subprocess
from fractions import Fraction

PROFILES = ("compact", "balanced", "high", "master")
# Native, enlarged and high-frame-rate targets. Keep the original scaling
# curve below UHD. Balanced UHD uses independent rates for the two codecs.
_UHD = 3840 * 2160
_BALANCED_UHD = {"hevc": (22, 28, 38), "h264": (36, 42, 58)}
_RATES = {"compact": (16, 18, 24), "balanced": (20, 24, 32), "high": (32, 36, 52)}


def target_mbps(size, fps, profile="balanced", *, upscale=False, codec="hevc", source_mbps=None):
    """Whole decimal Mb/s. Master accepts a source-aware rate at output resolution."""
    if profile not in PROFILES or codec not in ("h264", "hevc"):
        raise ValueError("unknown delivery profile or codec")
    width, height = size
    rate = float(Fraction(str(fps)))
    if min(width, height, rate) <= 0:
        raise ValueError("positive size and frame rate required")
    pixels = width * height
    if profile == "master":
        return max(8, round(source_mbps or pixels * rate * 0.2 / 1e6))
    balanced_uhd = profile == "balanced" and pixels >= _UHD
    native, enlarged, fast = _BALANCED_UHD[codec] if balanced_uhd else _RATES[profile]
    base = fast if rate >= 48 else enlarged if upscale else native
    scale = (pixels / _UHD) ** 0.7
    if codec == "h264" and not balanced_uhd:
        scale *= 1.5
    return max(2, round(base * scale * max(1, rate / 60)))


def estimate_mb(seconds, mbps, audio_kbps=192):
    """Decimal MB for video and audio, before container overhead. Not a ceiling."""
    return math.ceil(float(seconds) * (mbps + audio_kbps / 1000) / 8)


@functools.lru_cache(maxsize=1)
def _speed_supported():
    try:
        help_text = subprocess.run(["ffmpeg", "-hide_banner", "-h", "encoder=hevc_videotoolbox"],
                                   capture_output=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return b"-prio_speed" in help_text.stdout + help_text.stderr


def vt_options(encoder, profile="balanced"):
    if encoder == "hevc_videotoolbox" and profile in ("compact", "balanced") and _speed_supported():
        return ["-prio_speed", "1"]
    return []
