"""Tell normal, log, HDR and unknown clips apart, and keep the evidence.

Camera maker metadata is the only thing that can *say* a clip is log.  Stream
colour tags are often wrong on log footage (DJI tags D-Log clips Rec.709), so
a Rec.709 tag is never taken as proof of a normal profile.  Picture statistics
are used only to raise a question, because log and low-contrast normal clips
overlap.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any, Optional

from .common import RoughCutError

PROFILES = ("normal", "log", "hdr", "unknown")

_NORMAL_WORDS = ("rec709", "rec.709", "normal", "none", "off", "standard", "sdr")
_LOG_WORDS = ("log", "dlog", "d-log", "vlog", "v-log", "clog", "c-log", "slog", "s-log", "nlog", "n-log", "flat", "linear")
_HDR_WORDS = ("hlg", "hdr", "hdr10", "pq", "smpte2084", "dolby", "dolby vision")


def _classify_word(word: str) -> Optional[str]:
    text = word.strip().lower()
    if not text:
        return None
    if text in _HDR_WORDS or any(text.startswith(w) or text.endswith(w) for w in ("hlg", "hdr", "pq")) or "dolby" in text:
        return "hdr"
    if any(text == w or text.startswith(w) or text.endswith(w) for w in _LOG_WORDS):
        return "log"
    if text in _NORMAL_WORDS or text.startswith("rec709") or text.startswith("rec.709"):
        return "normal"
    return None


def _maker_modes(raw: dict) -> list[tuple[str, str]]:
    """Known maker fields that name the capture colour mode."""
    found: list[tuple[str, str]] = []
    format_tags = raw.get("format_tags") or {}
    for key in ("com.dji.camera.ColorGammaSxS", "com.dji.camera.ColorGamma", "ColorGammaSxS"):
        value = format_tags.get(key)
        if isinstance(value, str) and value.strip():
            found.append((key, value.strip()))
    comment = format_tags.get("comment")
    if isinstance(comment, str):
        for part in comment.replace("\n", ";").split(";"):
            part = part.strip()
            if part.lower().startswith("type="):
                found.append(("comment.Type", part.split("=", 1)[1].strip()))
    exiftool = raw.get("exiftool") or {}
    for key, value in exiftool.items():
        if not isinstance(value, str):
            continue
        short = key.split(":")[-1].lower()
        if short in ("colorgamma", "colorgammasxs", "color mode", "colormode", "pictureprofile", "gamma"):
            found.append((key, value.strip()))
    return found


def _stream_hdr(info: dict) -> Optional[str]:
    hdr = info.get("hdr") or {}
    transfer = hdr.get("transfer")
    primaries = hdr.get("primaries")
    if hdr.get("is_hdr"):
        bits = [f"transfer={transfer}"] if transfer else []
        if primaries:
            bits.append(f"primaries={primaries}")
        if hdr.get("dolby_vision"):
            bits.append("dolby_vision")
        if hdr.get("bit_depth"):
            bits.append(f"{hdr['bit_depth']}-bit")
        return "stream tags show HDR (" + ", ".join(bits) + ")"
    return None


def picture_stats(path: Path, kind: str, at: float = 0.0) -> Optional[dict]:
    """Luma and saturation statistics for one frame, ``at`` seconds in."""
    try:
        import numpy as np
    except ImportError:  # pragma: no cover - locked dependency
        return None
    try:
        if kind == "photo":
            from PIL import Image

            from .metadata import _register_heif

            _register_heif()
            with Image.open(path) as image:
                frame = image.convert("RGB").resize((160, 90))
                data = frame.tobytes()
        else:
            command = [
                "ffmpeg", "-v", "error", "-nostdin", "-ss", f"{at:.3f}", "-i", str(path), "-frames:v", "1",
                "-vf", "scale=160:90", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
            ]
            completed = subprocess.run(command, capture_output=True, timeout=60)
            if completed.returncode != 0 or len(completed.stdout) < 160 * 90 * 3:
                return None
            data = completed.stdout[: 160 * 90 * 3]
    except Exception:
        return None
    pixels = np.frombuffer(data, dtype=np.uint8).reshape(-1, 3).astype(np.float32) / 255.0
    luma = 0.2126 * pixels[:, 0] + 0.7152 * pixels[:, 1] + 0.0722 * pixels[:, 2]
    maximum = pixels.max(axis=1)
    minimum = pixels.min(axis=1)
    saturation = np.where(maximum > 0, (maximum - minimum) / np.maximum(maximum, 1e-6), 0.0)
    p5, p50, p95 = np.percentile(luma, [5, 50, 95])
    return {
        "mean_luma": float(luma.mean()),
        "p5": float(p5),
        "p50": float(p50),
        "p95": float(p95),
        "contrast": float(p95 - p5),
        "saturation": float(saturation.mean()),
    }


def looks_flat(stats: Optional[dict]) -> bool:
    if not stats:
        return False
    # Raised blacks, compressed highlights and low spread: could be log or
    # just a low-contrast normal clip.  Only ever a question, never a label.
    return stats["contrast"] < 0.42 and stats["p5"] > 0.08 and stats["p95"] < 0.93


def detect_profile(info: dict, path: Optional[Path] = None, *, stats: Optional[dict] = None) -> dict:
    """Return the profile and the evidence behind it for one media probe."""
    raw = info.get("raw") or {}
    evidence: list[str] = []
    modes = _maker_modes(raw)
    for key, value in modes:
        verdict = _classify_word(value)
        if verdict is None:
            evidence.append(f"{key} says {value!r}, which is not a known colour mode")
            return {
                "profile": "unknown",
                "tag": info.get("color_tag"),
                "evidence": evidence,
                "source": "metadata",
                "confidence": "low",
                "question": (
                    f"The camera reports colour mode {value!r} in {key}, which is not in the "
                    "known list. Is this log or normal, and which LUT should be used?"
                ),
            }
        evidence.append(f"{key} says {value!r}")
        if verdict == "log":
            return {
                "profile": "log",
                "mode": value,
                "tag": info.get("color_tag"),
                "evidence": evidence,
                "source": "metadata",
                "confidence": "high",
            }
        if verdict == "hdr":
            return {
                "profile": "hdr",
                "mode": value,
                "tag": info.get("color_tag"),
                "evidence": evidence,
                "source": "metadata",
                "confidence": "high",
            }
    hdr_note = _stream_hdr(info)
    if hdr_note:
        evidence.append(hdr_note)
        return {
            "profile": "hdr",
            "tag": info.get("color_tag"),
            "evidence": evidence,
            "source": "metadata",
            "confidence": "high",
        }
    if modes:
        # The maker's own mode field is not the stream tag: it says D-Log on
        # log clips from the same camera, so here Rec.709 can be believed.
        return {
            "profile": "normal", "mode": modes[-1][1], "tag": info.get("color_tag"), "evidence": evidence,
            "source": "metadata", "confidence": "high",
        }
    if stats is None and path is not None and info.get("kind") in ("video", "photo"):
        stats = picture_stats(path, info["kind"], float(info.get("duration") or 0) / 2)
    tag = info.get("color_tag")
    if tag:
        evidence.append(f"stream colour tag is {tag} (not proof of a normal profile on log cameras)")
    else:
        evidence.append("no colour tags in the file")
    if looks_flat(stats):
        evidence.append(
            "picture is flat (luma p5 {:.2f}, p95 {:.2f}, contrast {:.2f}); log and low-contrast normal overlap".format(
                stats["p5"], stats["p95"], stats["contrast"]
            )
        )
        return {
            "profile": "unknown",
            "tag": tag,
            "evidence": evidence,
            "source": "statistics",
            "confidence": "low",
            "question": "The picture is flat and the file has no log metadata. Is this log footage, and which LUT should be used?",
        }
    if stats:
        evidence.append(
            "picture has normal contrast (luma p5 {:.2f}, p95 {:.2f}); no log or HDR metadata".format(
                stats["p5"], stats["p95"]
            )
        )
    return {
        "profile": "normal",
        "tag": tag,
        "evidence": evidence,
        "source": "metadata" if tag else "statistics" if stats else "none",
        "confidence": "medium" if tag or stats else "low",
    }


def viewing_plan(profile: str, lut: Optional[str] = None) -> dict:
    """How contact sheets should show a clip of this profile."""
    if profile == "log":
        if lut:
            return {"filter": f"lut3d=file={filter_value(lut)}", "note": f"viewing through {Path(lut).name}"}
        return {
            "filter": "eq=contrast=1.5:brightness=0.04:saturation=1.1",
            "note": "contrast stretch for viewing only; not a grade",
        }
    if profile == "hdr":
        # HLG is readable as it is, and a stretch would crush its night scenes.
        return {"filter": None, "note": "HDR shown as recorded, for viewing only; not a grade"}
    if profile == "unknown":
        return {"filter": None, "note": "colour profile unknown; shown as recorded"}
    return {"filter": None, "note": None}


def filter_value(path: str) -> str:
    """Escape a path for an unquoted filter option inside a filter graph."""
    option = re.sub(r"([\\':])", r"\\\1", str(path))
    return re.sub(r"([\\'\[\],;])", r"\\\1", option)


def require_lut(path: str) -> Path:
    candidate = Path(path).expanduser()
    if not candidate.is_file():
        raise RoughCutError(f"LUT file not found: {path}")
    if candidate.suffix.lower() not in (".cube", ".3dl", ".dat"):
        raise RoughCutError(f"unsupported LUT format: {candidate.suffix or '(none)'}")
    return candidate.resolve()
