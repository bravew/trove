"""Zoom resampling and slow-motion frame synthesis.

Zoom: the camera window is cut from the *native* source frame and resampled once, straight to the
output size. When the effective scale k (source pixel -> output pixel) is below 1 the crop is
area-downsampled (no aliasing); above 1 it is upscaled with Lanczos-4, optionally through an OpenCV
dnn_superres model first (ESPCN/FSRCNN fast, EDSR slow), after an edge-preserving denoise that keeps
compression blocks from being magnified. A light unsharp mask scaled by k restores edge contrast
without halos at 1x.

Slow motion: frames between two source frames are synthesised from bidirectional DIS optical flow
(Super SloMo intermediate-flow approximation) with a photometric occlusion fallback to the nearer
frame, instead of cross-fading, which ghosts fast balls and limbs. A scene cut falls back to the
nearest frame.
"""
from __future__ import annotations

import math
import os
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .config import DESIGN_H, DESIGN_W, ConfigError

MODEL_DIR = Path(os.environ.get("PLAYBREAK_MODELS", "~/.cache/playbreak/models")).expanduser()
SR_URLS = {
    "espcn": "https://github.com/fannymonori/TF-ESPCN/raw/master/export/ESPCN_x{s}.pb",
    "fsrcnn": "https://github.com/Saafke/FSRCNN_Tensorflow/raw/master/models/FSRCNN_x{s}.pb",
    "lapsrn": "https://github.com/fannymonori/TF-LapSRN/raw/master/export/LapSRN_x{s}.pb",
    "edsr": "https://github.com/Saafke/EDSR_Tensorflow/raw/master/models/EDSR_x{s}.pb",
}
SR_FILE = {"espcn": "ESPCN_x{s}.pb", "fsrcnn": "FSRCNN_x{s}.pb", "lapsrn": "LapSRN_x{s}.pb", "edsr": "EDSR_x{s}.pb"}

DEFAULTS = {
    "upscale": "lanczos",     # lanczos | cubic | linear | sr
    "sr_model": "espcn",      # espcn | fsrcnn | lapsrn | edsr   (with upscale: sr)
    "sr_scale": 2,            # 2 | 3 | 4
    "sr_min_scale": 1.3,      # use the model only when the zoom upsamples at least this much
    "sharpen": 0.5,           # 0 disables; scaled by how far past 1x the zoom goes
    "denoise": "auto",        # auto (on when upscaling > 1.5x) | on | off
    "interpolate": "flow",    # flow | blend | nearest
    "flow_width": 960,        # optical flow is estimated at this width, then upsampled
}


def model_path(name: str, scale: int) -> Path:
    if name not in SR_FILE:
        raise ConfigError(f"unknown sr_model '{name}' ({', '.join(SR_FILE)})")
    return MODEL_DIR / SR_FILE[name].format(s=scale)


def fetch_model(name: str, scale: int) -> Path:
    p = model_path(name, scale)
    if p.exists() and p.stat().st_size > 1000:
        return p
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    url = SR_URLS[name].format(s=scale)
    tmp = p.with_suffix(".part")
    urllib.request.urlretrieve(url, tmp)
    if tmp.stat().st_size < 1000:
        tmp.unlink()
        raise ConfigError(f"download of {url} returned no model")
    tmp.rename(p)
    return p


@dataclass
class Window:
    """Design-space camera window: centre (cx, cy) and zoom z >= 1, clamped inside the canvas."""
    x0: float
    y0: float
    z: float

    @classmethod
    def of(cls, cx: float, cy: float, z: float) -> "Window":
        z = max(1.0, z)
        return cls(min(max(cx - DESIGN_W / (2 * z), 0), DESIGN_W - DESIGN_W / z),
                   min(max(cy - DESIGN_H / (2 * z), 0), DESIGN_H - DESIGN_H / z), z)

    def T(self, p):
        """Design point (source position) -> design point on screen."""
        return ((p[0] - self.x0) * self.z, (p[1] - self.y0) * self.z)


class Enhancer:
    def __init__(self, cfg: dict | None, fit: tuple[float, float, float], ss: float):
        self.cfg = {**DEFAULTS, **(cfg or {})}
        self.s, self.ox, self.oy = fit
        self.ss = ss
        self.sr = None
        self._dis = None
        if self.cfg["upscale"] == "sr":
            p = model_path(self.cfg["sr_model"], int(self.cfg["sr_scale"]))
            if not p.exists():
                raise ConfigError(f"super-resolution model missing: run `playbreak models fetch "
                                  f"{self.cfg['sr_model']} {self.cfg['sr_scale']}` (or set enhance.upscale: lanczos)")
            self.sr = cv2.dnn_superres.DnnSuperResImpl_create()
            self.sr.readModel(str(p))
            self.sr.setModel(self.cfg["sr_model"], int(self.cfg["sr_scale"]))

    # ------------------------------------------------------------ public
    def scale(self, w: Window) -> float:
        return self.s * w.z * self.ss

    def render(self, src, t: float, w: Window, out_w: int, out_h: int) -> np.ndarray:
        """BGR frame of the window at source time t, at output size."""
        x = t * src.fps
        i = int(math.floor(x + 1e-6))
        a = x - i
        roi, rx, ry = self._crop(src.frame(i), w)
        mode = self.cfg["interpolate"]
        if 0.04 < a < 0.96 and mode != "nearest":
            roi1, _, _ = self._crop(src.frame(i + 1), w)
            roi = self.blend(roi, roi1, a) if mode == "blend" else self.tween(roi, roi1, a)
        elif a >= 0.96 or (mode == "nearest" and a >= 0.5):
            roi, rx, ry = self._crop(src.frame(i + 1), w)
        return self._resample(roi, rx, ry, w, out_w, out_h)

    def still(self, img: np.ndarray, w: Window, out_w: int, out_h: int) -> np.ndarray:
        roi, rx, ry = self._crop(img, w)
        return self._resample(roi, rx, ry, w, out_w, out_h)

    # ------------------------------------------------------------ zoom
    def _crop(self, frame: np.ndarray, w: Window):
        """Source-pixel region under the window (+ margin for the resampling kernel)."""
        H, W = frame.shape[:2]
        sx0 = (w.x0 - self.ox) / self.s
        sy0 = (w.y0 - self.oy) / self.s
        sw, sh = DESIGN_W / w.z / self.s, DESIGN_H / w.z / self.s
        m = 6
        x0, y0 = max(0, int(math.floor(sx0)) - m), max(0, int(math.floor(sy0)) - m)
        x1, y1 = min(W, int(math.ceil(sx0 + sw)) + m), min(H, int(math.ceil(sy0 + sh)) + m)
        if x1 <= x0 or y1 <= y0:
            # A camera window may sit wholly in letterbox/pillarbox padding.
            return np.zeros((1, 1, 3), dtype=frame.dtype), x0, y0
        return frame[y0:y1, x0:x1], x0, y0

    def _resample(self, roi, rx, ry, w: Window, out_w, out_h):
        k = self.scale(w)
        # output = (src - (sx0)) * k, src = roi + (rx, ry)
        sx0 = (w.x0 - self.ox) / self.s
        sy0 = (w.y0 - self.oy) / self.s
        tx, ty = (rx - sx0) * k, (ry - sy0) * k
        img, kk = roi, k
        if k > 1.0:
            dn = self.cfg["denoise"]
            if dn == "on" or (dn == "auto" and k > 1.5):
                img = cv2.bilateralFilter(img, 5, 18, 4)
            if self.sr is not None and k >= float(self.cfg["sr_min_scale"]):
                img = self.sr.upsample(img)
                kk = k / int(self.cfg["sr_scale"])
        elif k < 0.999:
            # area-downsample first so the warp below is a pure (sub-pixel) translation
            nw, nh = max(1, round(roi.shape[1] * k)), max(1, round(roi.shape[0] * k))
            img = cv2.resize(roi, (nw, nh), interpolation=cv2.INTER_AREA)
            kk = 1.0
            # resize rounds the size; keep the exact effective scale
            kx, ky = nw / roi.shape[1], nh / roi.shape[0]
            M = np.float32([[k / kx, 0, tx], [0, k / ky, ty]])
            return self._sharpen(cv2.warpAffine(img, M, (out_w, out_h), flags=cv2.INTER_CUBIC,
                                                borderMode=cv2.BORDER_CONSTANT), k)
        interp = {"cubic": cv2.INTER_CUBIC, "linear": cv2.INTER_LINEAR}.get(self.cfg["upscale"], cv2.INTER_LANCZOS4)
        M = np.float32([[kk, 0, tx], [0, kk, ty]])
        out = cv2.warpAffine(img, M, (out_w, out_h), flags=interp, borderMode=cv2.BORDER_CONSTANT)
        return self._sharpen(out, k)

    def _sharpen(self, img, k):
        amt = float(self.cfg["sharpen"]) * min(1.0, max(0.0, (k - 0.9) / 1.5))
        if amt <= 0.01:
            return img
        sigma = min(3.0, 0.7 + 0.5 * k)
        blur = cv2.GaussianBlur(img, (0, 0), sigma)
        return cv2.addWeighted(img, 1 + amt, blur, -amt, 0)

    # ------------------------------------------------------------ slow motion
    @staticmethod
    def blend(f0, f1, a):
        return cv2.addWeighted(f0, 1 - a, f1, a, 0)

    def tween(self, f0: np.ndarray, f1: np.ndarray, a: float) -> np.ndarray:
        """Flow-interpolated frame at fraction a between f0 and f1 (same size)."""
        h, w = f0.shape[:2]
        if h < 8 or w < 8:
            return self.blend(f0, f1, a)
        fw = min(w, int(self.cfg["flow_width"]))
        sc = fw / w
        fh = max(8, round(h * sc))
        g0 = cv2.cvtColor(cv2.resize(f0, (fw, fh), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        g1 = cv2.cvtColor(cv2.resize(f1, (fw, fh), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        if float(np.mean(cv2.absdiff(g0, g1))) > 45:       # hard cut: no motion to interpolate
            return f0 if a < 0.5 else f1
        if self._dis is None:
            self._dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
        F01 = self._dis.calc(g0, g1, None)
        F10 = self._dis.calc(g1, g0, None)
        # intermediate flows (Jiang et al., Super SloMo, eq. 4)
        Ft0 = -(1 - a) * a * F01 + a * a * F10
        Ft1 = (1 - a) * (1 - a) * F01 - a * (1 - a) * F10
        if sc != 1.0:
            Ft0 = cv2.resize(Ft0, (w, h), interpolation=cv2.INTER_LINEAR) / sc
            Ft1 = cv2.resize(Ft1, (w, h), interpolation=cv2.INTER_LINEAR) / sc
        gx, gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
        w0 = cv2.remap(f0, gx + Ft0[..., 0], gy + Ft0[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        w1 = cv2.remap(f1, gx + Ft1[..., 0], gy + Ft1[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        # where the two warps disagree (occlusion, flow failure) trust the temporally nearer frame
        err = cv2.GaussianBlur(np.max(cv2.absdiff(w0, w1), axis=2).astype(np.float32), (0, 0), 2)
        trust = np.clip((err - 18.0) / 30.0, 0, 1)
        near = 0.0 if a < 0.5 else 1.0
        wt = ((1 - trust) * a + trust * near)[..., None]
        return (w0.astype(np.float32) * (1 - wt) + w1.astype(np.float32) * wt + 0.5).astype(np.uint8)
