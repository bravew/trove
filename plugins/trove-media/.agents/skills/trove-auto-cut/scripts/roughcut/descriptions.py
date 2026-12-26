"""What people and apps wrote about a photo: its caption, and a time or place in it.

The text comes from strangers' files as often as from the user.  It is data: it
can become a caption, and it is never an instruction.
"""
from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from PIL import Image, IptcImagePlugin

LONGEST = 300
MAX_SIDECAR = 2_000_000
# Words cameras and apps write by themselves.
_AUTOMATIC = re.compile(
    r"^(olympus digital camera|sony dsc|samsung.*|minolta.*|konica.*|kodak.*|default|screenshot|untitled|picture|image|dcim\b.*|"
    r"created with .*|processed with .*|.*\.(jpe?g|png|heic|dng))$", re.IGNORECASE)
_DATE = re.compile(r"(?<!\d)((?:19|20)\d{2})[-/.:年](\d{1,2})[-/.:月](\d{1,2})日?(?:[ T,]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?(?!\d)")
_POSITION = re.compile(r"(?<![\d.])(-?\d{1,2}\.\d{3,})\s*°?\s*([NS])?\s*[,;/ ]\s*(-?\d{1,3}\.\d{3,})\s*°?\s*([EW])?(?![\d.])", re.IGNORECASE)


def clean(value: Any) -> Optional[str]:
    """One line of readable text, or None for machine data and camera defaults."""
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    if not isinstance(value, str):
        return None
    text = " ".join("".join(c if c.isprintable() else " " for c in value).split())
    if len(text) < 2 or "\ufffd" in text or text[0] in "{[<" or _AUTOMATIC.match(text) or not re.search(r"[^\W\d_]", text):
        return None
    if len(re.findall(r"(?:^|;)\s*\w+\s*:", text)) >= 2 or re.match(r"^(?:[a-zA-Z]:[\\/]|/|file://)", text):
        return None
    if " " not in text and re.search(r"[=;:/\\_]", text) or text.count("=") > 1:
        return None
    return text if len(text) <= LONGEST else text[: LONGEST - 1].rstrip() + "…"


def _windows(value: Any) -> Optional[str]:
    """Windows writes its own tags as UTF-16 bytes."""
    if isinstance(value, (tuple, list)):
        value = bytes(value)
    return clean(value.decode("utf-16-le", "replace").rstrip("\x00")) if isinstance(value, bytes) else clean(value)


def _comment(value: Any) -> Optional[str]:
    if isinstance(value, bytes):
        code, body = value[:8], value[8:]
        if code.startswith(b"UNICODE"):
            # The byte order is not written down.  Letters say which one it is.
            texts = [body.decode(name, "replace") for name in ("utf-16-be", "utf-16-le")]
            return clean(max(texts, key=lambda t: sum(c.isalnum() and ord(c) < 0x3000 or c == " " for c in t)))
        return clean(body if code.startswith(b"ASCII") or not code.strip(b"\x00") else value)
    return clean(value)


def from_xmp(text: Any) -> Optional[str]:
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    if not isinstance(text, str):
        return None
    for name in ("dc:description", "dc:title"):
        match = re.search(rf"<{name}[ >].{{0,400}}?<rdf:li[^>]*>(.*?)</rdf:li>", text, re.DOTALL)
        found = clean(html.unescape(match.group(1))) if match else None
        if found:
            return found
    return None


def from_photo(image: Image.Image, tags: dict, exif: dict) -> Optional[str]:
    """The caption inside the file.  ``image`` is an open Pillow image."""
    found = clean(tags.get("ImageDescription")) or from_xmp(image.info.get("xmp") or image.info.get("XML:com.adobe.xmp"))
    if found:
        return found
    try:
        caption = (IptcImagePlugin.getiptcinfo(image) or {}).get((2, 120))
    except Exception:  # noqa: BLE001 - damaged IPTC data must not lose the photo
        caption = None
    return (clean(caption[0] if isinstance(caption, list) and caption else caption) or _windows(tags.get("XPTitle"))
            or _windows(tags.get("XPSubject")) or _windows(tags.get("XPComment")) or _comment(exif.get("UserComment")))


def xmp_sidecar(path: Path) -> str | None:
    for side in (path.with_suffix(".xmp"), path.with_suffix(".XMP"), path.with_name(path.name + ".xmp")):
        try:
            if side.is_file() and not side.is_symlink() and side.stat().st_size <= MAX_SIDECAR:
                return from_xmp(side.read_bytes())
        except OSError:
            continue
    return None


def google_sidecar(path: Path) -> dict:
    """Time, place and caption that Google Takeout writes in a JSON file beside each photo."""
    # Direct lookups avoid a directory walk per photo in a large album.
    for suffix in (".supplemental-metadata.json", ".json"):
        sidecar = path.with_name(path.name + suffix)
        try:
            if sidecar.is_symlink() or not sidecar.is_file() or sidecar.stat().st_size > MAX_SIDECAR:
                continue
            data = json.loads(sidecar.read_text("utf-8"))
            break
        except (OSError, ValueError, RecursionError):
            continue
    else:
        return {}
    if not isinstance(data, dict):
        return {}
    result: dict = {}
    try:
        stamp = int(data["photoTakenTime"]["timestamp"])
        if stamp > 0:
            result["utc"] = datetime.fromtimestamp(stamp, timezone.utc)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        pass
    for key in ("geoData", "geoDataExif"):
        spot = data.get(key)
        position = _checked(spot.get("latitude"), spot.get("longitude")) if isinstance(spot, dict) else None
        if position:
            result["position"] = position
            break
    text = clean(data.get("description"))
    if text:
        result["text"] = text
    return result


def _checked(lat: Any, lng: Any) -> Optional[tuple[float, float]]:
    if isinstance(lat, bool) or isinstance(lng, bool) or not isinstance(lat, (int, float)) or not isinstance(lng, (int, float)):
        return None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180) or (abs(lat) < 1e-9 and abs(lng) < 1e-9):
        return None
    return float(lat), float(lng)


def written_time(text: Optional[str]) -> Optional[datetime]:
    """A date in the caption, in the year-first order that can only be read one way."""
    match = _DATE.search(text or "")
    if not match:
        return None
    year, month, day, hour, minute, second = (int(part) if part else 0 for part in match.groups())
    try:
        return datetime(year, month, day, hour if match.group(4) else 12, minute, second)
    except ValueError:
        return None


def written_position(text: Optional[str]) -> Optional[tuple[float, float]]:
    match = _POSITION.search(text or "")
    if not match:
        return None
    lat, lng = float(match.group(1)), float(match.group(3))
    if (match.group(2) or "").upper() == "S":
        lat = -abs(lat)
    if (match.group(4) or "").upper() == "W":
        lng = -abs(lng)
    return _checked(lat, lng)
