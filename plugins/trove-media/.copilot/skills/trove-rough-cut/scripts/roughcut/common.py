"""Shared helpers: exact time arithmetic, timecodes, hashing and the job folder.

Three clocks are kept apart everywhere in this package:

* capture time   -- when it happened in the real world (orders scenes),
* source time    -- position inside a media file, from its timestamps,
* programme time -- position in the edit, counted in whole timeline frames.

Rates and source times are exact fractions.  Ranges include the first frame
and exclude the last.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterable, Optional

NTSC_RATES = {
    Fraction(24000, 1001): "23.976",
    Fraction(30000, 1001): "29.97",
    Fraction(60000, 1001): "59.94",
}
NTSC_ALIASES = {
    Fraction(24, 1): Fraction(24000, 1001),
    Fraction(30, 1): Fraction(30000, 1001),
    Fraction(60, 1): Fraction(60000, 1001),
}
DROP_FRAME_RATES = (Fraction(30000, 1001), Fraction(60000, 1001))


class RoughCutError(RuntimeError):
    """A user-facing failure with a clear message and no traceback."""


class SchemaError(RoughCutError):
    """A document failed validation.  Carries every error found."""

    def __init__(self, label: str, errors: Iterable[str]):
        self.label = label
        self.errors = list(errors)
        joined = "\n".join(f"  - {e}" for e in self.errors)
        super().__init__(f"{label} is not valid:\n{joined}")


# ── exact numbers ────────────────────────────────────────────────────────────

def parse_fraction(value: Any, name: str = "value") -> Fraction:
    """Parse an exact number written as "num/den", an integer or a decimal string.

    Floats are rejected for schema fields that must be exact; callers holding a
    float from a probe convert it explicitly with ``fraction_from_float``.
    """
    if isinstance(value, bool):
        raise ValueError(f"{name}: expected a number, got a boolean")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, Fraction):
        return value
    if isinstance(value, float):
        raise ValueError(f"{name}: expected an exact fraction string like '30000/1001', got a float")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{name}: empty number")
        try:
            if "/" in text:
                num, den = text.split("/", 1)
                numerator, denominator = int(num), int(den)
                if denominator == 0:
                    raise ValueError(f"{name}: denominator is zero")
                return Fraction(numerator, denominator)
            if text.lower() in ("nan", "inf", "-inf", "infinity", "+infinity"):
                raise ValueError(f"{name}: not a finite number")
            return Fraction(text)
        except (ValueError, ZeroDivisionError) as exc:
            raise ValueError(f"{name}: {text!r} is not a number ({exc})") from exc
    raise ValueError(f"{name}: expected a number, got {type(value).__name__}")


def fraction_from_float(value: float, limit: int = 1_000_000) -> Fraction:
    """Best exact fraction for a measured float such as a probe duration."""
    return Fraction(value).limit_denominator(limit)


def frac_str(value: Fraction | int | str) -> str:
    """Canonical fraction text, always ``num/den``."""
    f = value if isinstance(value, Fraction) else parse_fraction(value)
    return f"{f.numerator}/{f.denominator}"


def parse_rate(value: Any, name: str = "rate") -> Fraction:
    """Parse a frame rate as an exact fraction.

    Accepts "30000/1001", an integer, or the familiar decimal spellings of the
    NTSC rates (23.976, 29.97, 59.94, and 47.952).  Other decimals are rounded
    to the nearest 1/1001 so 29.97 can never silently become 2997/100.
    """
    if isinstance(value, bool):
        raise ValueError(f"{name}: expected a frame rate, got a boolean")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, Fraction):
        return value
    if isinstance(value, float):
        text = repr(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{name}: empty frame rate")
        if "/" in text:
            f = parse_fraction(text, name)
            if f <= 0:
                raise ValueError(f"{name}: must be positive")
            return f
    else:
        raise ValueError(f"{name}: expected a frame rate, got {type(value).__name__}")
    try:
        decimal = Fraction(text)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"{name}: {text!r} is not a frame rate") from exc
    if decimal <= 0:
        raise ValueError(f"{name}: must be positive")
    for ntsc, alias in ((Fraction(24000, 1001), Fraction(24, 1)),
                        (Fraction(30000, 1001), Fraction(30, 1)),
                        (Fraction(60000, 1001), Fraction(60, 1)),
                        (Fraction(48000, 1001), Fraction(48, 1))):
        if decimal == alias:
            return ntsc
        if abs(decimal - ntsc) < Fraction(1, 200):
            return ntsc
    if decimal == int(decimal):
        return Fraction(int(decimal))
    return decimal.limit_denominator(1001)


def rate_text(rate: Fraction) -> str:
    return frac_str(rate)


def rate_is_ntsc(rate: Fraction) -> bool:
    return rate.denominator == 1001 and rate.numerator % 1000 == 0


def is_drop_frame_rate(rate: Fraction) -> bool:
    return rate in DROP_FRAME_RATES


def nominal_fps(rate: Fraction) -> int:
    return int(round(float(rate)))


def timecode_rate(measured: Fraction, video: Fraction) -> Fraction:
    """The rate a file's timecode counts at.  A dropped frame changes the measured average, not the count."""
    return video if nominal_fps(measured) == nominal_fps(video) else measured


def clock_text(seconds: Fraction) -> str:
    whole = int(seconds + Fraction(1, 2))
    hours, rest = divmod(whole, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


def frames_to_seconds(frames: int, rate: Fraction) -> Fraction:
    return Fraction(frames) / rate


def seconds_to_frames(seconds: Fraction, rate: Fraction) -> Fraction:
    return seconds * rate


def round_frames(seconds: Fraction, rate: Fraction) -> int:
    """Nearest whole timeline frame (half up)."""
    value = seconds * rate
    return int((value * 2 + 1) // 2)


def floor_frames(seconds: Fraction, rate: Fraction) -> int:
    value = seconds * rate
    return int(value.numerator // value.denominator)


def ceil_frames(seconds: Fraction, rate: Fraction) -> int:
    value = seconds * rate
    q, r = divmod(value.numerator, value.denominator)
    return int(q + (1 if r else 0))


# ── timecodes ────────────────────────────────────────────────────────────────

def format_timecode(frames: int, rate: Fraction, drop_frame: Optional[bool] = None) -> str:
    """Format a whole frame count as HH:MM:SS:FF (``;`` when drop-frame)."""
    if frames < 0:
        sign = "-"
        frames = -frames
    else:
        sign = ""
    nominal = nominal_fps(rate)
    drop = is_drop_frame_rate(rate) if drop_frame is None else bool(drop_frame)
    if drop and not is_drop_frame_rate(rate):
        raise ValueError(f"drop-frame timecode is only defined for 29.97 and 59.94 fps, not {rate}")
    if drop:
        drop_count = 2 * (nominal // 30)
        frames_per_minute = nominal * 60 - drop_count
        frames_per_10_minutes = nominal * 600 - drop_count * 9
        ten_minutes, remainder = divmod(frames, frames_per_10_minutes)
        if remainder > drop_count:
            adjusted = frames + drop_count * 9 * ten_minutes + drop_count * (
                (remainder - drop_count) // frames_per_minute
            )
        else:
            adjusted = frames + drop_count * 9 * ten_minutes
    else:
        adjusted = frames
    ff = adjusted % nominal
    total_seconds = adjusted // nominal
    ss = total_seconds % 60
    total_minutes = total_seconds // 60
    mm = total_minutes % 60
    hh = total_minutes // 60
    sep = ";" if drop else ":"
    return f"{sign}{hh:02d}:{mm:02d}:{ss:02d}{sep}{ff:02d}"


def parse_timecode(text: str, rate: Fraction) -> int:
    """Parse ``HH:MM:SS:FF`` / ``HH:MM:SS;FF`` (also ``MM:SS:FF``) to frames."""
    raw = text.strip()
    drop = ";" in raw
    parts = raw.replace(";", ":").split(":")
    if len(parts) == 3:
        hh, mm, rest = 0, int(parts[0]), parts[1:]
        ss_text, ff_text = rest
    elif len(parts) == 4:
        hh, mm, ss_text, ff_text = int(parts[0]), int(parts[1]), parts[2], parts[3]
    else:
        raise ValueError(f"{text!r} is not a timecode (want HH:MM:SS:FF)")
    try:
        ss, ff = int(ss_text), int(ff_text)
    except ValueError as exc:
        raise ValueError(f"{text!r} is not a timecode") from exc
    nominal = nominal_fps(rate)
    if not (0 <= mm < 60 and 0 <= ss < 60 and 0 <= ff < nominal):
        raise ValueError(f"{text!r} is out of range at {float(rate):g} fps")
    if drop and not is_drop_frame_rate(rate):
        raise ValueError(f"drop-frame timecode needs 29.97 or 59.94 fps, got {rate}")
    if drop:
        drop_count = 2 * (nominal // 30)
        total_minutes = hh * 60 + mm
        frames = ((hh * 3600 + mm * 60 + ss) * nominal + ff
                  - drop_count * (total_minutes - total_minutes // 10))
    else:
        frames = (hh * 3600 + mm * 60 + ss) * nominal + ff
    if frames < 0:
        raise ValueError(f"{text!r} is not a valid drop-frame timecode")
    return frames


def parse_time_value(text: str, rate: Fraction) -> Fraction:
    """Read a typed time as seconds or H:MM:SS.mmm (also accepts a timecode).

    Returns exact seconds.  Snapping to a frame is the caller's decision.
    """
    raw = str(text).strip()
    if not raw:
        raise ValueError("empty time")
    if ";" in raw or raw.count(":") == 3:
        return Fraction(parse_timecode(raw, rate)) / rate
    if ":" in raw:
        # H:MM:SS(.mmm) or MM:SS(.mmm).  "0:01:05" is one minute and five
        # seconds; only four fields or a ';' make it a timecode with frames.
        parts = raw.replace(",", ".").split(":")
        try:
            hours = int(parts[0]) if len(parts) == 3 else 0
            minutes, seconds = int(parts[-2]), Fraction(parts[-1])
        except ValueError as exc:
            raise ValueError(f"{raw!r} is not a time") from exc
        if len(parts) > 3 or not 0 <= seconds < 60 or minutes < 0 or hours < 0 or (len(parts) == 3 and minutes >= 60):
            raise ValueError(f"{raw!r} is out of range")
        return Fraction(hours * 3600 + minutes * 60) + seconds
    value = parse_fraction(raw, "time")
    if value < 0:
        raise ValueError(f"{raw!r} is negative")
    return value


def snap_to_frame(seconds: Fraction, rate: Fraction) -> Fraction:
    """Nearest source frame time (half up)."""
    return Fraction(round_frames(seconds, rate)) / rate


# ── files, json, hashing ─────────────────────────────────────────────────────

def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: os.PathLike | str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json(path: os.PathLike | str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: os.PathLike | str, document: Any) -> None:
    """Write JSON atomically so a crash never leaves half a file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(document, handle, indent=2, ensure_ascii=False, sort_keys=False)
            handle.write("\n")
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_within(root: Path, candidate: Path) -> Path:
    """Resolve ``candidate`` and refuse anything that escapes ``root``."""
    resolved_root = root.resolve()
    resolved = candidate.resolve()
    if resolved != resolved_root and resolved_root not in resolved.parents:
        raise RoughCutError(f"{candidate} is outside {root}")
    return resolved


def sibling_script(skill: str, relative: str, *, start: Optional[Path] = None) -> Path:
    """Locate a script in a sibling skill shipped in the same plugin.

    The skills sit side by side in every host bundle and in the source tree.
    A missing sibling gives one clear message naming the skill and never falls
    back to a hand-written ffmpeg command.
    """
    here = Path(start or Path(__file__).resolve())
    candidates = []
    # scripts/roughcut/common.py -> skill root is two levels up from roughcut/
    skill_root = here.parent.parent if here.is_file() else here
    plugin_skills = skill_root.parent
    candidates.append(plugin_skills / skill / relative)
    # Host bundles keep a flat skills/ directory.
    for parent in list(skill_root.parents)[:6]:
        candidates.append(parent / skill / relative)
        candidates.append(parent / "skills" / "media" / skill / relative)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise RoughCutError(
        f"The sibling skill '{skill}' is not installed beside trove-rough-cut "
        f"(looked for {relative}). Install the trove-media plugin or copy the "
        f"'{skill}' skill next to this one; trove-rough-cut does not fall back "
        f"to hand-written ffmpeg commands."
    )


def sibling_skill_dir(skill: str, *, start: Optional[Path] = None) -> Path:
    script = sibling_script(skill, "SKILL.md", start=start)
    return script.parent


# ── job folder ───────────────────────────────────────────────────────────────

@dataclass
class Job:
    """A rough-cut job folder.  Every command reads and writes only inside it."""

    directory: Path

    def __post_init__(self) -> None:
        self.directory = Path(self.directory).expanduser().resolve()

    @property
    def job_file(self) -> Path:
        return self.directory / "job.json"

    def load(self) -> dict:
        if not self.job_file.is_file():
            raise RoughCutError(
                f"No job.json in {self.directory}. Run 'roughcut ingest FOLDER --job {self.directory}' first."
            )
        return read_json(self.job_file)

    def save(self, document: dict) -> None:
        write_json(self.job_file, document)

    @property
    def media_file(self) -> Path:
        return self.directory / "media.json"

    @property
    def timeline_file(self) -> Path:
        return self.directory / "timeline.json"

    @property
    def storyboard_file(self) -> Path:
        return self.directory / "storyboard.md"

    @property
    def places_file(self) -> Path:
        return self.directory / "places.json"

    @property
    def sync_file(self) -> Path:
        return self.directory / "sync.json"

    @property
    def music_file(self) -> Path:
        return self.directory / "music.json"

    @property
    def color_file(self) -> Path:
        return self.directory / "color.json"

    @property
    def sheets_dir(self) -> Path:
        return self.directory / "sheets"

    @property
    def proxies_dir(self) -> Path:
        return self.directory / "proxies"

    @property
    def signals_dir(self) -> Path:
        return self.directory / "signals"

    @property
    def audio_dir(self) -> Path:
        return self.directory / "audio"

    @property
    def maps_dir(self) -> Path:
        return self.directory / "maps"

    @property
    def color_dir(self) -> Path:
        return self.directory / "color"

    @property
    def broll_dir(self) -> Path:
        return self.directory / "broll"

    @property
    def exports_dir(self) -> Path:
        return self.directory / "exports"

    @property
    def ledger_file(self) -> Path:
        return self.directory / "ledger.json"

    def media_root(self, job: Optional[dict] = None) -> Path:
        job = job if job is not None else self.load()
        root = Path(job.get("media_root", "."))
        if not root.is_absolute():
            root = (self.directory / root).resolve()
        return root

    def media_path(self, relative: str, job: Optional[dict] = None) -> Path:
        """Resolve a media path.  ``@job/...`` points inside the job folder.

        Rendered map clips live under ``JOB/maps/`` because the footage folder
        is read only, so their media entries carry the ``@job/`` prefix.
        """
        candidate = Path(relative)
        if candidate.is_absolute():
            return candidate
        if str(relative).startswith("@job/"):
            return ensure_within(self.directory, self.directory / str(relative)[len("@job/"):])
        root = self.media_root(job)
        return root / candidate

    def revision_dir(self, revision: int, target: str) -> Path:
        return self.exports_dir / f"r{revision:03d}" / target


def job_from_args(args: Any) -> Job:
    raw = getattr(args, "job", None) or getattr(args, "job_global", None)
    if not raw:
        raise RoughCutError("--job is required: point it at the job folder (or the media folder to ingest)")
    return Job(Path(raw))


def display_path(path: os.PathLike | str, root: Optional[os.PathLike | str] = None) -> str:
    """Short path for messages: relative to ``root`` when possible."""
    target = Path(path)
    if root is not None:
        try:
            return str(target.resolve().relative_to(Path(root).resolve()))
        except ValueError:
            pass
    return str(target)


def copy_into(source: os.PathLike | str, destination: os.PathLike | str) -> Path:
    """Copy a file, creating parents, and return the destination."""
    destination_path = Path(destination)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination_path)
    return destination_path
