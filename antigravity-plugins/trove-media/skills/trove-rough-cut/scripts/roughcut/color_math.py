"""Colour mathematics on full-range RGB code values from 0 to 1.

Every step (conversion, balance, match, look) is a plain function of an
``(n, 3)`` array, so a chain of steps can be run exactly or baked into one
``.cube`` and the two can be compared.  Cube tables are indexed
``[blue, green, red]``; red changes fastest in the file.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from .common import RoughCutError

Step = Callable[[np.ndarray], np.ndarray]

CUBE_SIZES = (33, 65)  # 65 only when 33 misses the limit
CUBE_LIMIT = 1.0  # allowed difference from the separate steps, in 1/255
LUMA = np.array([0.2126, 0.7152, 0.0722])

# HDR to SDR.  Display light in nits is divided by the HDR reference white
# (ITU-R BT.2408), so ordinary subjects keep the level SDR footage gives them.
# Above the knee a smooth shoulder brings 1000 nits to SDR white.
HDR_PEAK_NITS = 1000.0
HDR_WHITE_NITS = 203.0
HDR_KNEE = 0.5
GAMUT_KNEE = 0.6
BT2020_TO_709 = np.array([
    [1.660491, -0.587641, -0.072850],
    [-0.124550, 1.132900, -0.008349],
    [-0.018151, -0.100579, 1.118730],
])

# Balance (one camera and mode) and match (one shot) stay small on purpose.
BALANCE_LIMITS = {
    "exposure": (-0.5, 0.5, 0.0),  # stops
    "temperature": (-8.0, 8.0, 0.0),  # percent warmer
    "tint": (-5.0, 5.0, 0.0),  # percent towards magenta
    "saturation": (0.85, 1.15, 1.0),
    "contrast": (0.9, 1.1, 1.0),
}
MATCH_LIMITS = {
    "exposure": (-0.3, 0.3, 0.0),
    "temperature": (-4.0, 4.0, 0.0),
    "tint": (-3.0, 3.0, 0.0),
}
TRIM_KNEE = 0.6
CONTRAST_PIVOT = 0.42


# ── cubes ────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Cube:
    table: np.ndarray  # (n, n, n, 3), indexed [b, g, r]
    low: tuple[float, float, float] = (0.0, 0.0, 0.0)
    high: tuple[float, float, float] = (1.0, 1.0, 1.0)

    @property
    def size(self) -> int:
        return self.table.shape[0]

    def __call__(self, rgb: np.ndarray, interp: str = "tetrahedral") -> np.ndarray:
        n = self.size
        low = np.asarray(self.low)
        position = np.clip((rgb - low) / (np.asarray(self.high) - low), 0, 1) * (n - 1)
        corner = np.minimum(position.astype(np.int32), n - 2)
        f = position - corner
        flat = self.table.reshape(-1, 3)
        stride = np.array([1, n, n * n], dtype=np.int32)
        base = corner @ stride
        if interp == "trilinear":
            out = 0.0
            for dr in (0, 1):
                for dg in (0, 1):
                    for db in (0, 1):
                        weight = ((f[:, 0] if dr else 1 - f[:, 0]) * (f[:, 1] if dg else 1 - f[:, 1])
                                  * (f[:, 2] if db else 1 - f[:, 2]))
                        out = out + flat[base + dr + dg * n + db * n * n] * weight[:, None]
            return out
        order = np.argsort(-f, axis=1, kind="stable")
        ranked = np.take_along_axis(f, order, axis=1)
        first = base + stride[order[:, 0]]
        second = first + stride[order[:, 1]]
        return (flat[base] * (1 - ranked[:, :1]) + flat[first] * (ranked[:, :1] - ranked[:, 1:2])
                + flat[second] * (ranked[:, 1:2] - ranked[:, 2:]) + flat[base + stride.sum()] * ranked[:, 2:])


def read_cube(path: Path) -> Cube:
    """A 3D ``.cube`` as written by cameras and grading tools."""
    name = Path(path).name
    if Path(path).suffix.lower() != ".cube":
        raise RoughCutError(f"{name}: only .cube LUTs can be combined; export the LUT as a 3D .cube")
    size = 0
    low, high = (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
    rows: list[list[float]] = []
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise RoughCutError(f"could not read the LUT {name}: {exc.strerror}") from exc
    for line in text.splitlines():
        words = line.split()
        if not words or words[0].startswith("#"):
            continue
        key = words[0].upper()
        try:
            if key == "LUT_3D_SIZE":
                size = int(words[1])
            elif key == "LUT_1D_SIZE":
                raise RoughCutError(f"{name} holds a 1D LUT, which cannot be combined; export a 3D .cube without a shaper")
            elif key in ("DOMAIN_MIN", "DOMAIN_MAX"):
                values = (float(words[1]), float(words[2]), float(words[3]))
                low, high = (values, high) if key == "DOMAIN_MIN" else (low, values)
            elif key == "LUT_3D_INPUT_RANGE":
                low, high = (float(words[1]),) * 3, (float(words[2]),) * 3
            elif key[0].isalpha() or key.startswith('"'):
                continue
            else:
                rows.append([float(words[0]), float(words[1]), float(words[2])])
        except (IndexError, ValueError) as exc:
            raise RoughCutError(f"{name} is not a readable .cube file: bad line {line.strip()[:40]!r}") from exc
    if not 2 <= size <= 129 or len(rows) != size ** 3:
        raise RoughCutError(f"{name} is not a complete 3D .cube: LUT_3D_SIZE {size or 'missing'} with {len(rows)} rows")
    table = np.array(rows, dtype=np.float64)
    if not np.isfinite(table).all() or any(h <= l for l, h in zip(low, high)):
        raise RoughCutError(f"{name} holds values that are not usable numbers")
    return Cube(table.reshape(size, size, size, 3), low, high)


def grid(size: int) -> np.ndarray:
    axis = np.linspace(0.0, 1.0, size)
    b, g, r = np.meshgrid(axis, axis, axis, indexing="ij")
    return np.stack([r, g, b], axis=-1).reshape(-1, 3)


def bake(steps: Step, size: int) -> Cube:
    return Cube(np.clip(steps(grid(size)), 0, 1).reshape(size, size, size, 3))


def write_cube(path: Path, cube: Cube, title: str) -> None:
    """The plain form that ffmpeg and Resolve both read: a title, a size and the rows."""
    rows = "".join("%.6f %.6f %.6f\n" % tuple(row) for row in cube.table.reshape(-1, 3).tolist())
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    partial.write_text(f'TITLE "{title}"\nLUT_3D_SIZE {cube.size}\n{rows}', encoding="ascii")
    partial.replace(path)


def difference(cube: Cube, steps: Step, rgb: np.ndarray, interp: str = "tetrahedral") -> np.ndarray:
    """Largest channel difference of each colour, in 1/255."""
    return np.abs(cube(rgb, interp) - np.clip(steps(rgb), 0, 1)).max(axis=1) * 255


def build_cube(steps: Step, pixels: Optional[np.ndarray] = None) -> tuple[Cube, dict]:
    """The smallest cube that stays within the limit, and how far off it is.

    Measured on 60,000 colours spread over the whole cube, the same every
    time, and on ``pixels`` from the footage when they are given.
    """
    sample = np.random.default_rng(1).random((60_000, 3))
    for size in CUBE_SIZES:
        cube = bake(steps, size)
        error = difference(cube, steps, sample)
        frames = difference(cube, steps, pixels) if pixels is not None and len(pixels) else None
        if (error.max() <= CUBE_LIMIT and (frames is None or frames.max() <= CUBE_LIMIT)) or size == CUBE_SIZES[-1]:
            break
    report = {
        "size": size,
        "max": round(float(error.max()), 2),
        "p999": round(float(np.percentile(error, 99.9)), 2),
        "trilinear_max": round(float(difference(cube, steps, sample, "trilinear").max()), 2),
    }
    if frames is not None:
        report["frames_max"] = round(float(frames.max()), 2)
        report["frames_p999"] = round(float(np.percentile(frames, 99.9)), 2)
    return cube, report


# ── conversions to Rec.709 ───────────────────────────────────────────────────

def shoulder(value: np.ndarray, knee: float, peak) -> np.ndarray:
    """Unchanged below the knee; ``peak`` lands on 1 with no corner on the way."""
    span = 1 - knee
    top = (peak - knee) / span
    t = np.clip((value - knee) / span, 0, top)
    return np.where(value > knee, knee + span * t * (1 + t / top ** 2) / (1 + t), value)


def _to_gamut(linear: np.ndarray) -> np.ndarray:
    """Pull colours that Rec.709 cannot hold towards grey, without a hard edge."""
    luma = np.maximum(linear @ LUMA, 0)[:, None]
    distance = (luma - linear) / np.maximum(luma, 1e-9)
    span = 1 - GAMUT_KNEE
    distance = np.where(distance > GAMUT_KNEE, GAMUT_KNEE + span * np.tanh((distance - GAMUT_KNEE) / span), distance)
    return np.maximum(luma * (1 - distance), 0)


def _sdr_from_nits(nits: np.ndarray) -> np.ndarray:
    linear = _to_gamut((nits / HDR_WHITE_NITS) @ BT2020_TO_709.T)
    peak = HDR_PEAK_NITS / HDR_WHITE_NITS
    return np.clip(shoulder(np.minimum(linear, peak), HDR_KNEE, peak), 0, 1) ** (1 / 2.4)


def hlg_to_rec709(rgb: np.ndarray) -> np.ndarray:
    """BT.2100 HLG (BT.2020) through a 1000 nit display to Rec.709 SDR."""
    a = 0.17883277
    b, c = 1 - 4 * a, 0.5 - a * np.log(4 * a)
    e = np.clip(rgb, 0, 1)
    scene = np.where(e <= 0.5, e * e / 3, (np.exp((e - c) / a) + b) / 12)
    luma = scene @ np.array([0.2627, 0.6780, 0.0593])
    return _sdr_from_nits(HDR_PEAK_NITS * (np.maximum(luma, 1e-9) ** 0.2)[:, None] * scene)


def pq_to_rec709(rgb: np.ndarray) -> np.ndarray:
    """SMPTE ST 2084 (BT.2020) to Rec.709 SDR; light above 1000 nits clips."""
    m1, m2 = 2610 / 16384, 2523 / 4096 * 128
    c1, c2, c3 = 3424 / 4096, 2413 / 4096 * 32, 2392 / 4096 * 32
    power = np.clip(rgb, 0, 1) ** (1 / m2)
    nits = 10_000 * (np.maximum(power - c1, 0) / (c2 - c3 * power)) ** (1 / m1)
    return _sdr_from_nits(np.minimum(nits, HDR_PEAK_NITS))


def rec709_to_nits(rgb: np.ndarray) -> np.ndarray:
    """Display light of an SDR picture whose white is HDR reference white, in BT.2020 primaries."""
    return HDR_WHITE_NITS * np.maximum((np.clip(rgb, 0, 1) ** 2.4) @ np.linalg.inv(BT2020_TO_709).T, 0)


def rec709_to_hlg(rgb: np.ndarray) -> np.ndarray:
    a = 0.17883277
    b, c = 1 - 4 * a, 0.5 - a * np.log(4 * a)
    light = rec709_to_nits(rgb) / HDR_PEAK_NITS
    luma = np.maximum(light @ np.array([0.2627, 0.6780, 0.0593]), 1e-9)
    scene = light * (luma ** (1 / 1.2 - 1))[:, None]
    return np.clip(np.where(scene <= 1 / 12, np.sqrt(3 * scene), a * np.log(np.maximum(12 * scene - b, 1e-9)) + c), 0, 1)


def rec709_to_pq(rgb: np.ndarray) -> np.ndarray:
    m1, m2 = 2610 / 16384, 2523 / 4096 * 128
    c1, c2, c3 = 3424 / 4096, 2413 / 4096 * 32, 2392 / 4096 * 32
    power = (rec709_to_nits(rgb) / 10_000) ** m1
    return ((c1 + c2 * power) / (1 + c3 * power)) ** m2


def to_rec709(transfer: str) -> Step:
    return hlg_to_rec709 if transfer == "arib-std-b67" else pq_to_rec709


def from_rec709(transfer: str) -> Step:
    return rec709_to_hlg if transfer == "arib-std-b67" else rec709_to_pq


def bt2020_to_rec709(rgb: np.ndarray) -> np.ndarray:
    """SDR with BT.2020 primaries: the gamut only, white stays white."""
    linear = _to_gamut((np.clip(rgb, 0, 1) ** 2.4) @ BT2020_TO_709.T)
    return np.clip(linear, 0, 1) ** (1 / 2.4)


def lut_step(cube: Cube) -> Step:
    return lambda rgb: np.clip(cube(rgb), 0, 1)


# ── balance, match and look ──────────────────────────────────────────────────

def trim(rgb: np.ndarray, values: dict) -> np.ndarray:
    """Exposure and white balance as gains in light, then contrast and saturation."""
    exposure = float(values.get("exposure", 0.0))
    warm = float(values.get("temperature", 0.0)) / 100
    tint = float(values.get("tint", 0.0)) / 100
    out = rgb
    if exposure or warm or tint:
        gain = np.array([1 + warm, 1 / (1 + tint), 1 / (1 + warm)])
        gain = (gain / (gain @ LUMA) * 2 ** exposure) ** (1 / 2.4)
        out = out * gain
        for channel in range(3):
            if gain[channel] > 1:
                out[:, channel] = shoulder(out[:, channel], TRIM_KNEE, gain[channel])
    contrast = float(values.get("contrast", 1.0))
    if contrast != 1:
        strength = (contrast - 1) / (CONTRAST_PIVOT * (1 - CONTRAST_PIVOT))
        out = out + strength * out * (1 - out) * (out - CONTRAST_PIVOT)
    saturation = float(values.get("saturation", 1.0))
    if saturation != 1:
        out = _saturate(np.clip(out, 0, 1), saturation)
    return np.clip(out, 0, 1)


def _saturate(rgb: np.ndarray, saturation: float) -> np.ndarray:
    """Saturation that eases off near the edge of the gamut instead of clipping.

    ``use`` is how much of the room to black or white a colour already takes
    up: 0 at grey and 1 at the edge of the gamut.  The chroma scale starts at
    the asked-for amount and falls smoothly to 1 at the edge, so a colour
    already at the edge is left as it is instead of being muted, and nothing
    leaves the gamut.  A hard clip would leave a corner that a 3D cube grid
    interpolates badly.
    """
    luma = np.clip((rgb @ LUMA)[:, None], 0, 1)
    chroma = rgb - luma
    if saturation <= 1:
        return luma + chroma * saturation
    low = np.maximum(luma, 1e-6)
    high = np.maximum(1 - luma, 1e-6)
    terms = np.concatenate([np.maximum(chroma, 0) / high, np.maximum(-chroma, 0) / low], axis=1)
    use = np.max(terms, axis=1, keepdims=True)
    scale = saturation / (1 + (saturation - 1) * use)
    return luma + chroma * scale


def look_step(cube: Cube, strength: float) -> Step:
    """Blend ``strength`` of a look, keeping its lifted black as a smooth toe.

    A look that lifts black rises steeply just above it, which a 3D cube grid
    interpolates badly.  Its black point is taken out of the table, blended
    on its own, and the rest of the table is rescaled to reach its white.
    The toe fades out towards white so the picture is not fogged.
    """
    table = np.clip(cube.table, 0, 1)
    black = table[0, 0, 0]
    body = Cube((table - black) / (1 - black), cube.low, cube.high)

    def run(rgb: np.ndarray) -> np.ndarray:
        # The look's table can sit below its own black point in one channel of
        # a bright colour; leaving that unclipped keeps the curve smooth.
        graded = body(rgb)
        out = rgb + (graded - rgb) * strength
        lift = (1 - rgb) ** 2 * (black * strength)
        return np.clip(out + (1 - out) * lift, 0, 1)

    return run


def chain(steps: list[Step]) -> Step:
    def run(rgb: np.ndarray) -> np.ndarray:
        for step in steps:
            rgb = step(rgb)
        return rgb

    return run


# ── looks drawn by this code ─────────────────────────────────────────────────

def _tone(rgb: np.ndarray, *, contrast: float, lift: float, saturation: float, warm: float, cool_shadows: float) -> np.ndarray:
    out = trim(rgb.copy(), {"contrast": contrast, "saturation": saturation})
    luma = (out @ LUMA)[:, None]
    high = np.clip((luma - 0.35) / 0.65, 0, 1) ** 2 * (3 - 2 * np.clip((luma - 0.35) / 0.65, 0, 1))
    low = (1 - luma) ** 3 * np.clip(luma * 6, 0, 1)  # black itself keeps its colour
    push = warm * high * np.array([1.0, 0.25, -1.0]) + cool_shadows * low * np.array([-1.0, 0.1, 1.0])
    out = out + np.where(push > 0, push * (1 - out), push * out)
    return np.clip(lift + out * (1 - lift), 0, 1)


LOOKS = {
    "warm-print": lambda rgb: _tone(rgb, contrast=1.08, lift=0.01, saturation=0.96, warm=0.05, cool_shadows=0.035),
    "faded-cool": lambda rgb: _tone(rgb, contrast=0.93, lift=0.022, saturation=0.84, warm=-0.025, cool_shadows=0.02),
}


def check_limits(values: dict, limits: dict, what: str) -> dict:
    """The values that change something, after refusing any that are too large."""
    kept = {}
    for name, value in values.items():
        if value is None:
            continue
        if name not in limits:
            raise RoughCutError(f"{what} cannot change {name}")
        low, high, neutral = limits[name]
        if not (np.isfinite(value) and low <= value <= high):
            raise RoughCutError(
                f"--{name} {value:g} is too large for a {what}; it must be between {low:g} and {high:g}. "
                "Larger changes belong in the editor."
            )
        kept[name] = None if value == neutral else float(value)
    return kept


def matrix_name(space: Optional[str], height: int) -> str:
    """swscale's name for the matrix that turns this file's YUV into RGB."""
    if space in ("bt2020nc", "bt2020c"):
        return "bt2020"
    if space in ("smpte170m", "bt470bg"):
        return "bt601"
    if space == "bt709" or height >= 720:
        return "bt709"
    return "bt601"
