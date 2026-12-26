"""Build the synthetic 45 s rough-cut fixture at test time.

The media is tiny (320x180, a couple of seconds to encode), lives under a path
with spaces, '#' and accents, and mixes 23.976, 25, 29.97 and 59.94 fps with a
drop-frame source timecode, a photo, overlapping b-roll, two angles, music, a
marker, a cross dissolve and a title.
"""
from __future__ import annotations

import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

from PIL import Image

TIMELINE_RATE = Fraction(30000, 1001)
SIZE = [320, 180]
LENGTH_FRAMES = 1349  # 45.01 s at 29.97 fps


def _run(args: list[str]) -> None:
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"{' '.join(args)}\n{result.stderr}")


def _clip(path: Path, rate: str, seconds: float, *, timecode: str | None = None, audio: bool = True) -> None:
    args = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"testsrc2=size={SIZE[0]}x{SIZE[1]}:rate={rate}:duration={seconds}",
    ]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    args += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if audio:
        args += ["-c:a", "aac", "-shortest"]
    if timecode:
        args += ["-timecode", timecode]
    args.append(str(path))
    _run(args)


def _audio(path: Path, seconds: float) -> None:
    _run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"sine=frequency=220:duration={seconds}",
        "-c:a", "aac", str(path),
    ])


def _photo(path: Path) -> None:
    Image.new("RGB", (SIZE[0], SIZE[1]), (90, 140, 200)).save(path, quality=80)


def build_fixture(root: Path) -> dict:
    """Create media and a validated timeline+media document under ``root``.

    Returns ``{"media_root", "media_doc", "timeline", "job_dir"}``.
    """
    media_root = root / "fixture media #é"
    media_root.mkdir(parents=True, exist_ok=True)
    job_dir = root / "job folder #1"
    job_dir.mkdir(parents=True, exist_ok=True)

    _clip(media_root / "clip 23976.mp4", "24000/1001", 10)
    _clip(media_root / "clip 25.mp4", "25", 10)
    _clip(media_root / "clip 2997.mp4", "30000/1001", 20, timecode="01:00:00;02")
    _clip(media_root / "clip 5994.mp4", "60000/1001", 10)
    _clip(media_root / "broll é.mp4", "30000/1001", 12, audio=False)
    _clip(media_root / "angle B #2.mp4", "30000/1001", 20, audio=False)
    _audio(media_root / "music.m4a", 50)
    _photo(media_root / "photo é #.jpg")

    media_doc = {
        "schema": 1,
        "files": [
            {
                "id": "m_23976", "has_audio": True, "path": "clip 23976.mp4", "kind": "video",
                "duration": "10/1", "rate": "24000/1001", "size": SIZE,
                "device": "cam-a", "recording": "r001",
                "color": {"tag": "bt709", "profile": "normal", "source": "probe"},
                "captured": {"utc": "2026-10-03T14:00:00Z", "local": "2026-10-03T10:00:00-04:00",
                             "source": "filename+creation_time", "confidence": "high"},
            },
            {
                "id": "m_25", "has_audio": True, "path": "clip 25.mp4", "kind": "video",
                "duration": "10/1", "rate": "25/1", "size": SIZE,
                "device": "cam-b", "recording": "r002",
                "color": {"tag": "bt709", "profile": "normal", "source": "probe"},
                "captured": {"utc": "2026-10-03T14:01:00Z", "local": "2026-10-03T10:01:00-04:00",
                             "source": "filename+creation_time", "confidence": "high"},
            },
            {
                "id": "m_2997", "has_audio": True, "path": "clip 2997.mp4", "kind": "video",
                "duration": "20/1", "rate": "30000/1001", "size": SIZE,
                "device": "cam-a", "recording": "r003",
                "timecode": {"value": "01:00:00;02", "rate": "30000/1001", "drop_frame": True},
                "color": {"tag": "bt709", "profile": "normal", "source": "probe"},
                "captured": {"utc": "2026-10-03T14:02:00Z", "local": "2026-10-03T10:02:00-04:00",
                             "source": "filename+creation_time", "confidence": "high"},
            },
            {
                "id": "m_5994", "has_audio": True, "path": "clip 5994.mp4", "kind": "video",
                "duration": "10/1", "rate": "60000/1001", "size": SIZE,
                "device": "phone", "recording": "r004",
                "color": {"tag": "bt709", "profile": "normal", "source": "probe"},
                "captured": {"utc": "2026-10-03T14:03:00Z", "local": "2026-10-03T10:03:00-04:00",
                             "source": "filename+creation_time", "confidence": "high"},
            },
            {
                "id": "m_broll", "has_audio": False, "path": "broll é.mp4", "kind": "video",
                "duration": "12/1", "rate": "30000/1001", "size": SIZE,
                "device": "cam-a", "recording": "r005",
                "color": {"tag": "bt709", "profile": "normal", "source": "probe"},
                "captured": {"utc": "2026-10-03T15:00:00Z", "local": "2026-10-03T11:00:00-04:00",
                             "source": "filename+creation_time", "confidence": "high"},
            },
            {
                "id": "m_angleb", "has_audio": False, "path": "angle B #2.mp4", "kind": "video",
                "duration": "20/1", "rate": "30000/1001", "size": SIZE,
                "device": "cam-b", "recording": "r006",
                "color": {"tag": "bt709", "profile": "normal", "source": "probe"},
                "captured": {"utc": "2026-10-03T14:00:00Z", "local": "2026-10-03T10:00:00-04:00",
                             "source": "filename+creation_time", "confidence": "high"},
            },
            {
                "id": "m_photo", "path": "photo é #.jpg", "kind": "photo",
                "size": SIZE,
                "device": "phone",
                "captured": {"utc": "2026-10-03T16:00:00Z", "local": "2026-10-03T12:00:00-04:00",
                             "source": "exif", "confidence": "high"},
            },
            {
                "id": "m_music", "path": "music.m4a", "kind": "audio",
                "duration": "50/1",
            },
        ],
    }

    def clip_item(item_id, media, source_in, at, frames, **extra):
        item = {"id": item_id, "type": "clip", "media": media, "in": source_in,
                "at": at, "frames": frames}
        item.update(extra)
        return item

    main_items = [
        clip_item("s001", "m_23976", "1/1", 0, 90, scene="sc001", status="approved"),
        clip_item("s002", "m_25", "2/1", 90, 90, scene="sc001", status="approved"),
        clip_item("s003", "m_2997", "10/1", 180, 120, scene="sc001", status="approved",
                  transition={"kind": "dissolve", "frames": 12}, beat={"n": 96, "error_frames": 0}),
        clip_item("s004", "m_5994", "1/1", 300, 90, scene="sc001", status="approved"),
        {
            "id": "p001", "type": "photo", "media": "m_photo", "at": 390, "frames": 90,
            "scene": "sc002", "status": "approved", "treatment": "full-screen",
            "move": "push-in", "notes": "skyline photo",
        },
        clip_item("s005", "m_23976", "5/1", 480, 120, scene="sc002", status="approved",
                  transition={"kind": "dissolve", "frames": 15}),
        {
            "id": "t001", "type": "title", "text": "Old Port at sunset", "at": 600, "frames": 60,
            "scene": "sc002", "status": "approved",
        },
        clip_item("s006", "m_25", "6/1", 660, 90, scene="sc002", status="approved"),
        clip_item("s007", "m_2997", "14/1", 750, 120, scene="sc003", status="approved"),
        clip_item("s008", "m_5994", "4/1", 870, 90, scene="sc003", status="approved"),
        clip_item("s009", "m_23976", "11/2", 960, 120, scene="sc003", status="approved"),
        clip_item("s010", "m_25", "13/2", 1080, 90, scene="sc003", status="approved"),
        clip_item("s011", "m_2997", "27/2", 1170, 179, scene="sc003", status="approved"),
    ]
    overlay_items = [
        {"id": "b001", "type": "broll", "media": "m_broll", "in": "1/2", "at": 120, "frames": 120,
         "scene": "sc001", "status": "approved"},
        {"id": "b002", "type": "broll", "media": "m_broll", "in": "2/1", "at": 720, "frames": 90,
         "scene": "sc002", "status": "approved"},
    ]
    angle_items = [
        clip_item("c001", "m_angleb", "0/1", 0, 300, locked=True),
    ]
    music_items = [
        clip_item("m001", "m_music", "0/1", 0, LENGTH_FRAMES, status="approved"),
    ]

    timeline = {
        "schema": 1,
        "revision": 3,
        "title": "Montreal, October 2026",
        "rate": "30000/1001",
        "size": SIZE,
        "features": {"map_pins": True, "beat_match": "key-moments"},
        "scenes": [
            {"id": "sc001", "title": "Arrival"},
            {"id": "sc002", "title": "Old Port at sunset"},
            {"id": "sc003", "title": "Market"},
        ],
        "tracks": [
            {"id": "V1", "kind": "video", "role": "main", "enabled": True, "items": main_items},
            {"id": "V2", "kind": "video", "role": "overlay", "enabled": True, "items": overlay_items},
            {"id": "V3", "kind": "video", "role": "camera", "camera": "cam-b", "enabled": False,
             "items": angle_items},
            {"id": "A1", "kind": "audio", "role": "music", "enabled": True, "items": music_items},
        ],
        "rejected": [
            {"id": "r001", "media": "m_broll", "in": "5/1", "out": "6/1",
             "reason": "lens covered", "evidence": "sheets/broll-01.jpg"},
        ],
        "markers": [
            {"id": "mk001", "at": 180, "label": "Sunset"},
            {"id": "mk002", "at": 900, "label": "Bar 17"},
        ],
        "color_hash": "sha256:" + "0" * 64,
    }
    return {"media_root": media_root, "media_doc": media_doc, "timeline": timeline, "job_dir": job_dir}


def cleanup(root: Path) -> None:
    shutil.rmtree(root, ignore_errors=True)
