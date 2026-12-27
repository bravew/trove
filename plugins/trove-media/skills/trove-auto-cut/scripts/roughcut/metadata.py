"""Read capture time, UTC offset, GPS, device, rate, rotation, HDR and sidecars.

Every interpreted value keeps the raw tag it came from in ``raw`` so a later
reader can audit the claim.  ExifTool is optional: when it is on PATH its JSON
is merged into ``raw``; everything needed works without it.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any, Optional

from . import descriptions
from .common import RoughCutError, fraction_from_float, parse_rate, timecode_rate, utc_now

VIDEO_EXTENSIONS = {
    ".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".mts", ".m2ts",
    ".insv", ".lrv", ".3gp", ".ts",
}
PHOTO_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".heic", ".heif", ".tif", ".tiff", ".webp",
    ".dng", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".rw2", ".bmp",
}
AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".aif", ".aiff", ".opus"}
PROXY_EXTENSIONS = {".lrf", ".lrv", ".thm"}
SIDECAR_EXTENSIONS = {".xmp", ".aae", ".srt", ".vtt", ".json", ".txt"}


def kind_for_suffix(suffix: str) -> Optional[str]:
    suffix = suffix.lower()
    if suffix in VIDEO_EXTENSIONS:
        return "video"
    if suffix in PHOTO_EXTENSIONS:
        return "photo"
    if suffix in AUDIO_EXTENSIONS:
        return "audio"
    return None


def _ffprobe(path: Path) -> dict:
    command = [
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=60)
    except FileNotFoundError as exc:
        raise RoughCutError("ffprobe is not on PATH; install ffmpeg/ffprobe first") from exc
    except subprocess.TimeoutExpired as exc:
        raise RoughCutError(f"ffprobe timed out reading {path.name}") from exc
    if completed.returncode != 0:
        message = (completed.stderr or "").strip().splitlines()
        raise RoughCutError(message[-1] if message else "ffprobe could not read the file")
    return json.loads(completed.stdout or "{}")


def _clean_text(value: Any) -> Any:
    if isinstance(value, str):
        return value.replace("\x00", "").strip()
    if isinstance(value, dict):
        return {str(k).replace("\x00", ""): _clean_text(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean_text(v) for v in value]
    return value


# ── filenames and dates ──────────────────────────────────────────────────────

_FILENAME_PATTERNS = [
    re.compile(r"(20\d{2})(\d{2})(\d{2})[_-]?(\d{2})(\d{2})(\d{2})"),  # 20260723_104812, 20260723104812
    re.compile(r"(20\d{2})-(\d{2})-(\d{2})[ _T-](\d{2})[.:-](\d{2})[.:-](\d{2})"),
]


def filename_datetime(name: str) -> Optional[datetime]:
    """Local wall-clock time written in a file name, if any (naive)."""
    stem = Path(name).stem
    for pattern in _FILENAME_PATTERNS:
        match = pattern.search(stem)
        if not match:
            continue
        try:
            return datetime(*(int(part) for part in match.groups()))
        except ValueError:
            continue
    return None


def parse_iso_time(text: Any) -> Optional[datetime]:
    if not isinstance(text, str) or not text.strip():
        return None
    raw = text.strip().replace(" ", "T")
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    raw = re.sub(r"(\.\d{6})\d+", r"\1", raw)
    for candidate in raw.split(";"):
        candidate = candidate.strip()
        if not candidate:
            continue
        try:
            value = datetime.fromisoformat(candidate)
        except ValueError:
            continue
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    return None


def _iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _as_offset(delta: timedelta, slack_s: float = 3.0) -> Optional[timedelta]:
    """The UTC offset a clock difference stands for, or None.

    Offsets are whole quarter hours within ±14 h.  The two times are written
    by different parts of a camera and can straddle a second.
    """
    seconds = delta.total_seconds()
    nearest = round(seconds / 900) * 900
    if abs(nearest) > 14 * 3600 or abs(seconds - nearest) > slack_s:
        return None
    return timedelta(seconds=nearest)


def _offset_text(offset: timedelta) -> str:
    total = int(offset.total_seconds())
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    hours, rest = divmod(total, 3600)
    minutes = rest // 60
    return f"{sign}{hours:02d}:{minutes:02d}"


def interpret_capture(
    creation_utc: Optional[datetime],
    filename_local: Optional[datetime],
    metadata_local: Optional[datetime] = None,
    metadata_offset: Optional[timedelta] = None,
    *,
    source: str,
) -> dict:
    """Combine the clocks without ever applying this computer's time zone."""
    if metadata_local is not None and metadata_offset is not None:
        local = metadata_local.replace(tzinfo=timezone(metadata_offset))
        utc = local.astimezone(timezone.utc)
        return {
            "utc": _iso_utc(utc),
            "local": local.isoformat(timespec="seconds"),
            "offset": _offset_text(metadata_offset),
            "source": source,
            "confidence": "high",
        }
    if metadata_local is not None:
        return {
            "utc": None,
            "local": metadata_local.isoformat(timespec="seconds"),
            "offset": None,
            "source": source,
            "confidence": "low",
            "needs_offset": True,
        }
    if creation_utc is not None:
        if filename_local is not None:
            delta = filename_local - creation_utc.replace(tzinfo=None)
            offset = _as_offset(delta)
            if offset is not None:
                local = creation_utc.replace(tzinfo=timezone.utc).astimezone(timezone(offset))
                return {
                    "utc": _iso_utc(creation_utc),
                    "local": local.isoformat(timespec="seconds"),
                    "offset": _offset_text(offset),
                    "source": source,
                    "confidence": "high",
                }
        return {
            "utc": _iso_utc(creation_utc),
            "local": None,
            "offset": None,
            "source": source,
            "confidence": "high",
        }
    if filename_local is not None:
        return {
            "utc": None,
            "local": filename_local.isoformat(timespec="seconds"),
            "offset": None,
            "source": "filename",
            "confidence": "low",
            "needs_offset": True,
        }
    return {"utc": None, "local": None, "offset": None, "source": "none", "confidence": "low"}


# ── GPS ──────────────────────────────────────────────────────────────────────

_ISO6709_RE = re.compile(
    r"^([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)?/?$"
)


def parse_iso6709(text: Any) -> Optional[dict]:
    if not isinstance(text, str):
        return None
    raw = text.strip()
    match = _ISO6709_RE.match(raw)
    if not match:
        return None
    lat = float(match.group(1))
    lng = float(match.group(2))
    altitude = float(match.group(3)) if match.group(3) else None
    if lat == 0 and lng == 0:
        return None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    result = {"lat": lat, "lng": lng, "source": "container.location", "confidence": "medium"}
    if altitude is not None:
        result["altitude_m"] = altitude
    return result


def _rational(value: Any) -> Optional[float]:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        top, bottom = _rational(value[0]), _rational(value[1])
        return top / bottom if top is not None and bottom else None
    if isinstance(value, (int, float)):
        return float(value)
    numerator = getattr(value, "numerator", None)
    denominator = getattr(value, "denominator", None)
    if numerator is not None and denominator is not None:
        return float(numerator) / float(denominator) if denominator else None
    return None


def _dms_to_decimal(dms: Any, ref: Optional[str]) -> Optional[float]:
    if not isinstance(dms, (tuple, list)):
        return None
    if len(dms) == 3:
        parts = [_rational(part) for part in dms]
    elif len(dms) == 6:
        # Pillow flattens an array of three rationals into numerator,
        # denominator pairs when it reads the tag back.
        parts = [_rational((dms[i], dms[i + 1])) for i in (0, 2, 4)]
    else:
        return None
    if any(part is None for part in parts):
        return None
    value = parts[0] + parts[1] / 60.0 + parts[2] / 3600.0
    if ref in ("S", "W"):
        value = -value
    return value


def gps_time(gps: dict) -> Optional[datetime]:
    """UTC time of the satellite fix (naive), if the photo has one."""
    date_stamp, time_stamp = gps.get("GPSDateStamp"), gps.get("GPSTimeStamp")
    if not isinstance(date_stamp, str) or not isinstance(time_stamp, (tuple, list)):
        return None
    if len(time_stamp) == 6:
        time_stamp = [(time_stamp[i], time_stamp[i + 1]) for i in (0, 2, 4)]
    parts = [_rational(part) for part in time_stamp]
    if len(parts) != 3 or any(part is None for part in parts):
        return None
    try:
        day = datetime.strptime(date_stamp.strip("\x00 "), "%Y:%m:%d")
    except ValueError:
        return None
    return day + timedelta(seconds=parts[0] * 3600 + parts[1] * 60 + parts[2])


def gps_from_exif(gps: dict, exif: dict, capture: Optional[dict]) -> Optional[dict]:
    if not gps:
        return None
    lat = _dms_to_decimal(gps.get("GPSLatitude"), gps.get("GPSLatitudeRef"))
    lng = _dms_to_decimal(gps.get("GPSLongitude"), gps.get("GPSLongitudeRef"))
    if lat is None or lng is None:
        return None
    if abs(lat) < 1e-9 and abs(lng) < 1e-9:
        return None
    result: dict[str, Any] = {
        "lat": lat,
        "lng": lng,
        "source": "exif.gps",
        "confidence": "high",
    }
    accuracy = _rational(gps.get("GPSHPositioningError"))
    if accuracy is not None and accuracy >= 0:
        result["accuracy_m"] = accuracy
    altitude = _rational(gps.get("GPSAltitude"))
    if altitude is not None:
        ref = gps.get("GPSAltitudeRef")
        if isinstance(ref, bytes):
            ref = ref[0] if ref else 0
        if ref in (1, b"\x01"):
            altitude = -altitude
        result["altitude_m"] = altitude
    heading = _rational(gps.get("GPSImgDirection"))
    if heading is not None:
        result["heading_deg"] = heading
    fix = gps_time(gps)
    if fix is not None:
        result["fix_utc"] = _iso_utc(fix)
    if "fix_utc" not in result and capture and capture.get("utc"):
        result["fix_utc"] = capture["utc"]
    return result


# ── video probing ────────────────────────────────────────────────────────────

def _video_stream(streams: list[dict]) -> Optional[dict]:
    for stream in streams:
        if stream.get("codec_type") == "video":
            disposition = stream.get("disposition") or {}
            if disposition.get("attached_pic"):
                continue
            return stream
    return None


def _rotation(stream: dict) -> int:
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            try:
                return int(round(float(side["rotation"])))
            except (TypeError, ValueError):
                pass
    tags = stream.get("tags") or {}
    if "rotate" in tags:
        try:
            return int(float(tags["rotate"]))
        except (TypeError, ValueError):
            pass
    return 0


def _average_rate(stream: dict) -> Optional[Fraction]:
    try:
        return parse_rate(stream.get("avg_frame_rate"), "average rate")
    except ValueError:
        return None


def _is_variable_rate(stream: dict) -> bool:
    def rate_of(key: str) -> Optional[Fraction]:
        raw = stream.get(key)
        if not raw or raw == "0/0":
            return None
        try:
            value = Fraction(str(raw))
            return value if value > 0 else None
        except (ValueError, ZeroDivisionError):
            return None

    nominal = rate_of("r_frame_rate")
    average = rate_of("avg_frame_rate")
    if nominal is None or average is None:
        return False
    return abs(float(average - nominal)) / float(nominal) > 0.01


def _color_tag(stream: dict) -> Optional[str]:
    transfer = stream.get("color_transfer")
    primaries = stream.get("color_primaries")
    space = stream.get("color_space")
    parts = [p for p in (space, primaries, transfer) if p and p not in ("unknown", "unspecified", "reserved")]
    if not parts:
        return None
    if transfer == "bt709" and (not space or space == "bt709"):
        return "bt709"
    return "/".join(parts)


def _bits_per_pixel(stream: dict) -> Optional[int]:
    raw = stream.get("bits_per_raw_sample")
    if raw and str(raw).isdigit():
        return int(raw)
    pix = str(stream.get("pix_fmt") or "")
    match = re.search(r"(?:p|yuv\d+p|gbrp|gray)(\d+)", pix)
    if match:
        return int(match.group(1))
    if pix in ("yuv420p", "yuv422p", "yuv444p", "yuvj420p", "nv12", "rgb24", "bgr24", "gray", "pal8"):
        return 8
    return None


def _hdr_info(stream: dict) -> dict:
    transfer = stream.get("color_transfer")
    primaries = stream.get("color_primaries")
    space = stream.get("color_space")
    is_hdr = transfer in ("smpte2084", "arib-std-b67") or primaries == "bt2020"
    return {
        "is_hdr": bool(is_hdr),
        "transfer": transfer,
        "primaries": primaries,
        "space": space,
        "bit_depth": _bits_per_pixel(stream),
        "pix_fmt": stream.get("pix_fmt"),
        "dolby_vision": any("dovi" in str(side).lower() or "dolby" in str(side).lower()
                            for side in (stream.get("side_data_list") or [])),
    }


def probe_video(path: Path) -> dict:
    info = _ffprobe(path)
    streams = info.get("streams") or []
    fmt = info.get("format") or {}
    video = _video_stream(streams)
    if video is None:
        raise RoughCutError("no video stream")
    duration_text = fmt.get("duration") or video.get("duration")
    try:
        duration = fraction_from_float(float(duration_text)) if duration_text else None
    except (TypeError, ValueError):
        duration = None
    if duration is None or duration <= 0:
        raise RoughCutError("could not read a duration")
    rate_text = video.get("r_frame_rate")
    if not rate_text or rate_text == "0/0":
        rate_text = video.get("avg_frame_rate")
    try:
        rate = parse_rate(rate_text, "video rate")
    except ValueError as exc:
        raise RoughCutError(f"could not read a frame rate ({exc})") from exc
    format_tags = _clean_text(fmt.get("tags") or {})
    stream_tags = _clean_text(video.get("tags") or {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    data_streams = [s for s in streams if s.get("codec_type") == "data"]
    creation = parse_iso_time(format_tags.get("creation_time") or stream_tags.get("creation_time"))
    timecode = None
    for stream in [video, *data_streams, *streams]:
        tags = stream.get("tags") or {}
        if tags.get("timecode"):
            try:
                counted = parse_rate(stream.get("avg_frame_rate") or rate_text, "timecode rate")
            except ValueError:  # a data stream often says 0/0, which means it has no rate of its own
                counted = rate
            tc_rate = timecode_rate(counted, rate)
            value = str(tags["timecode"]).replace("\x00", "").strip()
            timecode = {"value": value, "rate": f"{tc_rate.numerator}/{tc_rate.denominator}",
                        "drop_frame": ";" in value}
            break
    gps = None
    for key in ("location", "com.apple.quicktime.location.ISO6709"):
        if format_tags.get(key):
            gps = parse_iso6709(format_tags[key])
            if gps:
                break
    if gps is None:
        for key, value in format_tags.items():
            if key.startswith("location-"):
                gps = parse_iso6709(value)
                if gps:
                    break
    hints = {}
    for key in ("encoder", "com.dji.camera.CameraModel", "com.dji.camera.CameraSerialNumber",
                "com.dji.camera.ColorGammaSxS", "com.dji.camera.ColorGamma", "comment",
                "com.apple.quicktime.model", "com.apple.quicktime.make"):
        if format_tags.get(key) not in (None, ""):
            hints[key] = format_tags[key]
    return {
        "kind": "video",
        "duration": duration,
        "rate": rate,
        "variable_rate": _is_variable_rate(video),
        "average_rate": _average_rate(video) or rate,
        "bit_rate": int(video["bit_rate"]) if str(video.get("bit_rate") or "").isdigit() else None,
        "size": [int(video.get("width") or 0), int(video.get("height") or 0)],
        "rotation": _rotation(video),
        "codec": video.get("codec_name"),
        "pix_fmt": video.get("pix_fmt"),
        "color_tag": _color_tag(video),
        "hdr": _hdr_info(video),
        "has_audio": audio is not None,
        "audio_channels": audio.get("channels") if audio else None,
        "creation_utc": creation,
        "timecode": timecode,
        "gps": gps,
        "hints": hints,
        "raw": {"format_tags": format_tags, "video_tags": stream_tags},
    }


def probe_audio(path: Path) -> dict:
    info = _ffprobe(path)
    streams = info.get("streams") or []
    fmt = info.get("format") or {}
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if audio is None:
        raise RoughCutError("no audio stream")
    duration_text = fmt.get("duration") or audio.get("duration")
    try:
        duration = fraction_from_float(float(duration_text)) if duration_text else None
    except (TypeError, ValueError):
        duration = None
    if duration is None or duration <= 0:
        raise RoughCutError("could not read a duration")
    format_tags = _clean_text(fmt.get("tags") or {})
    return {
        "kind": "audio",
        "duration": duration,
        "codec": audio.get("codec_name"),
        "sample_rate": audio.get("sample_rate"),
        "channels": audio.get("channels"),
        "raw": {"format_tags": format_tags},
    }


# ── photo probing ────────────────────────────────────────────────────────────

def _register_heif() -> None:
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
    except ImportError:
        pass


def _clean_exif(value: Any) -> Any:
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8").strip("\x00")
        except UnicodeDecodeError:
            return value.hex()
    if isinstance(value, dict):
        return {str(k): _clean_exif(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean_exif(v) for v in value]
    if isinstance(value, float) and value != value:  # NaN
        return None
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value.strip("\x00") if isinstance(value, str) else value
    return str(value)


def probe_photo(path: Path) -> dict:
    _register_heif()
    try:
        from PIL import ExifTags, Image
    except ImportError as exc:  # pragma: no cover - locked dependency
        raise RoughCutError("Pillow is not installed; run uv sync") from exc
    try:
        with Image.open(path) as image:
            width, height = image.size
            exif = image.getexif()
            icc = image.info.get("icc_profile")
            tags = {ExifTags.TAGS.get(key, str(key)): value for key, value in exif.items()}
            exif_ifd = {}
            try:
                exif_ifd = {ExifTags.TAGS.get(key, str(key)): value for key, value in exif.get_ifd(0x8769).items()}
            except Exception:
                pass
            description = descriptions.from_photo(image, tags, exif_ifd)
    except Exception as exc:
        raise RoughCutError(f"Pillow could not read the image: {exc}") from exc
    gps_ifd = {}
    try:
        gps_ifd = {ExifTags.GPSTAGS.get(key, str(key)): value for key, value in exif.get_ifd(0x8825).items()}
    except Exception:
        pass
    orientation = int(tags.get("Orientation") or 1)
    rotation = {3: 180, 6: 90, 8: 270}.get(orientation, 0)
    date_text = exif_ifd.get("DateTimeOriginal") or exif_ifd.get("DateTimeDigitized") or tags.get("DateTime")
    metadata_local = None
    if isinstance(date_text, str):
        try:
            metadata_local = datetime.strptime(date_text.strip("\x00").strip(), "%Y:%m:%d %H:%M:%S")
        except ValueError:
            metadata_local = None
    offset_text = (exif_ifd.get("OffsetTimeOriginal") or exif_ifd.get("OffsetTimeDigitized")
                   or exif_ifd.get("OffsetTime") or tags.get("OffsetTime"))
    metadata_offset = None
    if isinstance(offset_text, str):
        match = re.match(r"^([+-])(\d{2}):?(\d{2})$", offset_text.strip())
        if match:
            sign = 1 if match.group(1) == "+" else -1
            metadata_offset = timedelta(minutes=sign * (int(match.group(2)) * 60 + int(match.group(3))))
    source = "exif"
    if metadata_offset is None and metadata_local is not None:
        # Satellite time is UTC, so it tells the offset when a fix was fresh.
        satellite = gps_time(gps_ifd)
        if satellite is not None:
            metadata_offset = _as_offset(metadata_local - satellite, slack_s=60.0)
            if metadata_offset is not None:
                source = "exif+gps_time"
    captured = interpret_capture(None, filename_datetime(path.name), metadata_local, metadata_offset, source=source)
    gps = gps_from_exif(gps_ifd, exif_ifd, captured)
    # Apps that strip a photo's own data often write it beside the file or in the caption.
    beside = descriptions.google_sidecar(path)
    description = description or beside.get("text") or descriptions.xmp_sidecar(path)
    if metadata_local is None and beside.get("utc"):
        captured = interpret_capture(beside["utc"], filename_datetime(path.name), source="google-json")
    elif captured["source"] == "none" and descriptions.written_time(description):
        captured = interpret_capture(None, None, descriptions.written_time(description), source="description")
    if gps is None:
        for position, origin, trust in ((beside.get("position"), "exif.google-json", "medium"),
                                        (descriptions.written_position(description), "description", "low")):
            if position:
                gps = {"lat": position[0], "lng": position[1], "source": origin, "confidence": trust}
                break
    void_gps = bool(gps_ifd) and gps is None
    make = str(tags.get("Make") or "").strip("\x00 ")
    model = str(tags.get("Model") or "").strip("\x00 ")
    return {
        "kind": "photo",
        "size": [int(width), int(height)],
        "rotation": rotation,
        "orientation": orientation,
        "has_icc": bool(icc),
        "make": make,
        "model": model,
        "captured": captured,
        "gps": gps,
        "void_gps": void_gps,
        "description": description,
        "hints": {k: v for k, v in {"Make": make, "Model": model}.items() if v},
        "raw": {
            "exif": _clean_exif(tags),
            "exif_ifd": _clean_exif(exif_ifd),
            "gps": _clean_exif(gps_ifd),
        },
    }


# ── sidecars and ExifTool ────────────────────────────────────────────────────

def read_sidecars(path: Path) -> dict:
    """Read an XMP sidecar beside ``path`` when present."""
    sidecar = path.with_suffix(".xmp")
    if not sidecar.is_file():
        return {}
    try:
        text = sidecar.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    found: dict[str, str] = {}
    for key in (
        "exif:DateTimeOriginal", "exif:OffsetTimeOriginal", "exif:GPSLatitude",
        "exif:GPSLongitude", "exif:GPSAltitude", "drone-dji:AbsoluteAltitude",
        "drone-dji:RelativeAltitude", "drone-dji:GimbalYawDegree",
        "drone-dji:FlightYawDegree",
    ):
        match = re.search(rf"{re.escape(key)}=\"([^\"]+)\"", text)
        if match:
            found[key] = match.group(1)
    return {"file": sidecar.name, "fields": found}


def exiftool_available() -> bool:
    return shutil.which("exiftool") is not None


def read_exiftool(path: Path) -> Optional[dict]:
    if not exiftool_available():
        return None
    try:
        completed = subprocess.run(
            ["exiftool", "-j", "-G", "-n", str(path)],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    try:
        records = json.loads(completed.stdout)
    except ValueError:
        return None
    return records[0] if records else None


def probe_media(path: Path, kind: Optional[str] = None) -> dict:
    """Probe one file and return interpreted fields plus raw tags."""
    kind = kind or kind_for_suffix(path.suffix)
    if kind == "video":
        result = probe_video(path)
        captured = interpret_capture(
            result.pop("creation_utc"), filename_datetime(path.name), source="filename+creation_time"
        )
        result["captured"] = captured
        sidecars = read_sidecars(path)
        if sidecars:
            result["raw"]["sidecar"] = sidecars
    elif kind == "photo":
        result = probe_photo(path)
    elif kind == "audio":
        result = probe_audio(path)
    else:
        raise RoughCutError(f"unsupported file type: {path.suffix or '(none)'}")
    extra = read_exiftool(path)
    if extra:
        result["raw"]["exiftool"] = extra
    result["probed_at"] = utc_now()
    return result


def device_key(info: dict, path: Path) -> str:
    """A stable key for one physical camera or phone."""
    hints = info.get("hints") or {}
    serial = hints.get("com.dji.camera.CameraSerialNumber")
    model = hints.get("com.dji.camera.CameraModel") or hints.get("Model") or hints.get("Model")
    encoder = hints.get("encoder")
    make = hints.get("Make") or hints.get("com.apple.quicktime.make")
    model_qt = hints.get("com.apple.quicktime.model")
    parts = [p for p in (make, model, model_qt, encoder) if p]
    label = " ".join(parts).lower()
    if serial:
        return f"serial:{serial}"
    if "pocket" in label:
        return f"dji-pocket:{model or 'unknown'}"
    if "dji" in label:
        return f"dji:{model or 'unknown'}"
    if "iphone" in label or "apple" in label:
        return f"phone:{model_qt or model or 'apple'}"
    if "gopro" in label:
        return f"gopro:{model or 'unknown'}"
    if label:
        slug = re.sub(r"[^a-z0-9]+", "-", label).strip("-")[:40]
        return f"camera:{slug}"
    return "camera:unknown"
