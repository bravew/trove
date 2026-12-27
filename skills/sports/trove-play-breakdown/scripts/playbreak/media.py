"""ffmpeg/ffprobe helpers: probing, GPU-first decode/encode selection, and a frame reader.

Hardware acceleration is the default for both decoding and encoding. Detection test-encodes a
tiny clip with each candidate, because an encoder that is listed by `ffmpeg -encoders` can still
fail on the host (no device, driver mismatch). libx264 is the fallback, or forced with
`--encoder libx264` / `--hwaccel none`.
"""
from __future__ import annotations

import functools
import json
import math
import os
import platform
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .config import DESIGN_H, DESIGN_W, ConfigError
from .delivery_policy import target_mbps, vt_options

VAAPI_DEVICE = "/dev/dri/renderD128"


def need(tool: str) -> str:
    p = shutil.which(tool)
    if not p:
        raise ConfigError(f"{tool} not found on PATH. Install FFmpeg (macOS: brew install ffmpeg; "
                          "Debian/Ubuntu: apt install ffmpeg; Windows: winget install Gyan.FFmpeg).")
    return p


@dataclass
class MediaInfo:
    path: str
    width: int
    height: int
    fps: float
    frames: int
    duration: float
    has_audio: bool

    @property
    def fit(self) -> tuple[float, float, float]:
        """Scale and offset that letterbox the source into the 1920x1080 design canvas."""
        s = min(DESIGN_W / self.width, DESIGN_H / self.height)
        return s, (DESIGN_W - self.width * s) / 2, (DESIGN_H - self.height * s) / 2


def probe(path: str) -> MediaInfo:
    try:
        stat = os.stat(path)
    except OSError:
        return _probe(path, 0, 0)  # Let ffprobe report the unreadable path.
    return _probe(path, stat.st_size, stat.st_mtime_ns)


def streams(path: Path) -> list[dict]:
    """Every container stream as ffprobe reports it."""
    return _ffprobe(str(path))["streams"]


def _ffprobe(path: str) -> dict:
    need("ffprobe")
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
                         capture_output=True, text=True)
    if out.returncode:
        raise ConfigError(f"ffprobe could not read {path}: {out.stderr.strip()[:300]}")
    return json.loads(out.stdout)


@functools.lru_cache(maxsize=16)
def _probe(path: str, size: int, modified: int) -> MediaInfo:
    """Cached by content stamp, because a run rewrites files it has already read."""
    d = _ffprobe(path)
    v = next((s for s in d["streams"] if s.get("codec_type") == "video"), None)
    if not v:
        raise ConfigError(f"{path} has no video stream")
    def positive(raw) -> float:
        try:
            value = float(raw)
            return value if value > 0 and math.isfinite(value) else 0.0
        except (ValueError, TypeError):
            return 0.0

    def frame_rate(raw: str | None) -> float:
        n, _, d = (raw or "0/0").partition("/")
        return positive(n) / positive(d) if positive(d) else 0.0

    fps = frame_rate(v.get("avg_frame_rate")) or frame_rate(v.get("r_frame_rate")) or 30.0
    dur = positive(v.get("duration")) or positive(d["format"].get("duration"))
    frames = int(positive(v.get("nb_frames"))) or int(round(dur * fps))
    if not dur and frames:
        dur = frames / fps
    if not frames or not dur:
        raise ConfigError(f"{path} has no readable video duration or frames")
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        rot = int(sd.get("rotation", 0) or 0)
    if abs(rot) in (90, 270):
        w, h = h, w
    return MediaInfo(path, w, h, fps, frames, dur, any(s.get("codec_type") == "audio" for s in d["streams"]))


# ------------------------------------------------------------------ hardware detection
def _ok(cmd: list[str]) -> bool:
    try:
        return subprocess.run(cmd, capture_output=True, timeout=30).returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


@functools.lru_cache(maxsize=1)
def hw_report() -> dict:
    """{'decode': hwaccel or None, 'encoders': [working hardware encoders], 'os': ...}."""
    need("ffmpeg")
    accels = subprocess.run(["ffmpeg", "-hide_banner", "-hwaccels"], capture_output=True, text=True).stdout.split()
    encs = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    system = platform.system()
    families = (["videotoolbox"] if system == "Darwin" else []) + ["nvenc", "qsv"]
    families += ["amf"] if system == "Windows" else ["vaapi"]
    cand_enc = [f"{codec}_{family}" for family in families for codec in ("h264", "hevc")]
    working = []
    src = ["-f", "lavfi", "-i", "color=c=gray:s=320x240:r=30:d=0.2"]
    for e in cand_enc:
        if f" {e} " not in encs:
            continue
        pre, vf = [], []
        if e.endswith("_vaapi"):
            pre, vf = ["-vaapi_device", VAAPI_DEVICE], ["-vf", "format=nv12,hwupload"]
        if _ok(["ffmpeg", "-v", "error", *pre, *src, *vf, "-c:v", e, "-f", "null", "-"]):
            working.append(e)
    decoders = (["videotoolbox"] if system == "Darwin" else []) + ["cuda"]
    decoders += ["d3d11va", "qsv"] if system == "Windows" else ["qsv", "vaapi"]
    # A listed accelerator may have no device behind it. Readers still fall back per input.
    decode = next((a for a in decoders if a in accels and _ok(
        ["ffmpeg", "-v", "error", "-init_hw_device", f"vaapi=va:{VAAPI_DEVICE}" if a == "vaapi" else a,
         "-f", "lavfi", "-i", "color=s=64x64:d=0.1", "-frames:v", "1", "-f", "null", "-"])), None)
    return {"os": system, "hwaccels": accels, "decode": decode, "encoders": working,
            "libx264": " libx264 " in encs, "libx265": " libx265 " in encs}


def pick_encoder(choice: str = "auto", codec: str = "h264") -> str:
    if choice and choice != "auto":
        return choice
    rep = hw_report()
    for e in rep["encoders"]:
        if e.startswith(codec):
            return e
    if codec == "hevc":
        return "libx265"
    if not rep["libx264"]:
        raise ConfigError("no hardware encoder works and this ffmpeg has no libx264")
    return "libx264"


def encoder_choices(encoder: str = "auto", codec: str | None = None) -> list[str]:
    """Encoders to try in order. An explicit encoder or codec is kept; with neither, HEVC comes
    first and H.264 covers a host or source that cannot encode it."""
    if encoder and encoder != "auto":
        return [encoder]
    family = codec or "hevc"
    chosen = pick_encoder("auto", family)
    choices = [chosen]
    if not chosen.startswith("libx"):
        choices.append("libx265" if family == "hevc" else "libx264")
    if codec is None:
        rep = hw_report()
        if not rep.get("libx265"):
            choices = [e for e in choices if e != "libx265"]
        choices += [e for e in rep["encoders"] if e.startswith("h264")][:1]
        if rep["libx264"] or not choices:
            choices.append("libx264")
    return choices


def pick_hwaccel(choice: str = "auto") -> str | None:
    if choice == "none":
        return None
    if choice and choice != "auto":
        return choice
    return hw_report()["decode"]


def encoder_args(enc: str, width: int, height: int, fps: float, quality: str = "high",
                 upscale: bool = False) -> list[str]:
    """Output-side codec arguments at the balanced delivery target for the codec. NVENC, libx264 and
    libx265 keep their quality level and are capped by it; the other encoders aim at it."""
    mult = {"draft": 0.45, "standard": 0.75, "high": 1.0}.get(quality, 1.0)
    hevc = enc.startswith("hevc") or enc == "libx265"
    target = target_mbps((width, height), fps, codec="hevc" if hevc else "h264", upscale=upscale)
    mbps = max(2.0, round(target * mult, 1))
    tag = ["-tag:v", "hvc1"] if hevc else []
    cap = ["-maxrate", f"{mbps * 1.5:.1f}M", "-bufsize", f"{mbps * 2:.1f}M"]
    rate = ["-b:v", f"{mbps}M", *cap]
    if enc.endswith("_videotoolbox"):
        return ["-c:v", enc, *rate, *vt_options(enc), "-pix_fmt", "yuv420p", *tag]
    if enc.endswith("_nvenc"):
        return ["-c:v", enc, "-preset", "p5", "-rc", "vbr", "-cq", "19" if quality == "high" else "24", "-b:v", "0",
                *cap, "-pix_fmt", "yuv420p", *tag]
    if enc.endswith("_amf"):
        return ["-c:v", enc, "-usage", "transcoding", "-quality", "balanced", "-rc", "vbr_peak", *rate,
                "-pix_fmt", "yuv420p", *tag]
    if enc.endswith("_qsv"):
        return ["-c:v", enc, *rate, "-pix_fmt", "nv12", *tag]
    if enc.endswith("_vaapi"):
        return ["-vf", "format=nv12,hwupload", "-c:v", enc, "-rc_mode", "VBR", *rate, *tag]
    crf = {"draft": "26", "standard": "21", "high": "18"}.get(quality, "18")
    preset = "veryfast" if quality == "draft" else "medium"
    if enc == "libx265":
        return ["-c:v", "libx265", "-preset", preset, "-crf", crf, *cap, "-pix_fmt", "yuv420p", *tag]
    return ["-c:v", "libx264", "-preset", preset, "-crf", crf, *cap, "-pix_fmt", "yuv420p"]


def encoder_pre(enc: str) -> list[str]:
    """Global options that must precede the inputs (VAAPI device)."""
    return ["-vaapi_device", VAAPI_DEVICE] if enc.endswith("_vaapi") else []


def decode_args(hwaccel: str | None) -> list[str]:
    if not hwaccel:
        return []
    if hwaccel == "vaapi":
        return ["-hwaccel", "vaapi", "-hwaccel_device", VAAPI_DEVICE]
    return ["-hwaccel", hwaccel]


# ------------------------------------------------------------------ frame reader
class FrameSource:
    """Random-access frames (BGR uint8, native resolution) decoded by an ffmpeg pipe.

    Reads sequentially and restarts the pipe on a backward or long forward jump. The seek lands
    half a frame early so the first frame out is exactly frame i under accurate seeking.
    Frames pass through untouched: a constant-rate output would re-time the half-frame offset
    and can emit the first frame twice, shifting every later frame of that pipe by one.
    """

    def __init__(self, path: str, hwaccel: str | None = None, cache: int = 6):
        self.strict = False
        self.info = probe(path)
        self.path, self.hw = path, hwaccel
        self.w, self.h = self.info.width, self.info.height
        self.n = max(1, self.info.frames)
        self.fps = self.info.fps
        self.proc = None
        self.pos = -1
        self.cache: dict[int, np.ndarray] = {}
        self.keep = cache
        self.bytes = self.w * self.h * 3

    def _start(self, i: int):
        self.close()
        ss = max(0.0, (i - 0.5) / self.fps)
        cmd = ["ffmpeg", "-v", "error", *decode_args(self.hw), "-ss", f"{ss:.6f}", "-i", self.path,
               "-an", "-sn", "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=self.bytes * 2)
        self.pos = i - 1

    def _read(self) -> np.ndarray | None:
        buf = self.proc.stdout.read(self.bytes)
        if len(buf) < self.bytes:
            return None
        return np.frombuffer(buf, np.uint8).reshape(self.h, self.w, 3)

    def frame(self, i: int) -> np.ndarray:
        i = int(min(max(i, 0), self.n - 1))
        if i in self.cache:
            return self.cache[i]
        if self.proc is None or i <= self.pos or i > self.pos + 90:
            self._start(i)
        last = None
        while self.pos < i:
            f = self._read()
            self.pos += 1
            if f is None and self.strict:
                raise ConfigError(f'could not decode native frame {self.pos} of {self.path}')
            if f is None:  # ran off the end: reuse the last good frame
                self.n = min(self.n, self.pos)
                f = last if last is not None else self.cache.get(max(self.cache, default=-1))
                if f is None:
                    raise ConfigError(f"could not decode frame {i} of {self.path}")
                self.pos = i
            self.cache[self.pos] = f
            last = f
            # Bound memory during a long forward decode too, not only on return.
            for k in [k for k in self.cache if abs(k - self.pos) > self.keep]:
                del self.cache[k]
        return self.cache[i]

    def at(self, t: float) -> np.ndarray:
        """Frame at source time t, blending neighbours for smooth slow motion."""
        x = t * self.fps
        i = int(math.floor(x))
        a = x - i
        if a < 0.2:
            return self.frame(i)
        if a > 0.8:
            return self.frame(i + 1)
        import cv2
        return cv2.addWeighted(self.frame(i), 1 - a, self.frame(i + 1), a, 0)

    def design(self, i: int) -> np.ndarray:
        """Frame i letterboxed onto the 1920x1080 design canvas (for probing and tracking)."""
        import cv2
        s, ox, oy = self.info.fit
        M = np.float32([[s, 0, ox], [0, s, oy]])
        return cv2.warpAffine(self.frame(i), M, (DESIGN_W, DESIGN_H), flags=cv2.INTER_AREA)

    def close(self):
        if self.proc:
            try:
                self.proc.stdout.close()
                self.proc.kill()
                self.proc.wait(timeout=5)
            except Exception:
                pass
            self.proc = None
