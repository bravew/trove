"""Candidate moments from crowd noise, whistles and picture cuts. Hints to review, not events."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import numpy as np
import yaml
from playbreak.media import need, probe
from playbreak.probe import contact_sheet, image_from_bgr, open_source

RATE, HOP = 16000, 4000        # quarter-second windows


def sound_windows(source: Path) -> tuple[np.ndarray, np.ndarray]:
    """Per window: level in dB and the share of energy in the whistle band."""
    proc = subprocess.Popen([need("ffmpeg"), "-v", "error", "-i", str(source), "-vn", "-ac", "1", "-ar", str(RATE),
                             "-f", "f32le", "-"], stdout=subprocess.PIPE)
    levels, whistle = [], []
    band = slice(int(2000 * HOP / RATE), int(4500 * HOP / RATE))
    while len(raw := proc.stdout.read(HOP * 4)) == HOP * 4:
        x = np.frombuffer(raw, np.float32)
        power = np.abs(np.fft.rfft(x * np.hanning(HOP))) ** 2
        levels.append(10 * np.log10(np.mean(x ** 2) + 1e-10))
        whistle.append(power[band].sum() / (power.sum() + 1e-12))
    proc.wait()
    return np.array(levels), np.array(whistle)


def cuts(source: Path) -> list[float]:
    run = subprocess.run([need("ffmpeg"), "-hide_banner", "-i", str(source), "-an", "-vf",
                          "scale=320:-2,select='gt(scene,0.35)',showinfo", "-f", "null", "-"],
                         capture_output=True, text=True)
    return [float(t) for t in re.findall(r"pts_time:([0-9.]+)", run.stderr)]


def candidates(levels: np.ndarray, whistle: np.ndarray, scene: list[float], gap: float = 6.0) -> list[dict]:
    marks: list[tuple[float, str, float]] = [(t, "cut", 1.0) for t in scene]
    if len(levels):
        smooth = np.convolve(levels, np.ones(4) / 4, mode="same")
        centre = np.median(smooth)
        spread = np.median(np.abs(smooth - centre)) * 1.4826 or 1.0
        score = (smooth - centre) / spread
        marks += [(i * HOP / RATE, "crowd", float(score[i])) for i in range(len(score)) if score[i] > 2.0]
        marks += [(i * HOP / RATE, "whistle", float(whistle[i] * 5)) for i in range(len(whistle))
                  if whistle[i] > 0.45 and levels[i] > centre]
    groups: list[list] = []
    for mark in sorted(marks):
        if groups and mark[0] - groups[-1][-1][0] < gap / 2 and mark[0] - groups[-1][0][0] < gap:
            groups[-1].append(mark)
        else:
            groups.append([mark])
    out = []
    for group in groups:
        best = max(group, key=lambda m: (m[1] != "cut", m[2]))
        out.append({"time": round(best[0], 2), "signals": sorted({m[1] for m in group}),
                    "strength": round(max(m[2] for m in group), 2)})
    return out


def scan(root: Path, source: Path, hwaccel: str = "auto") -> tuple[Path, list[Path]]:
    info = probe(str(source))
    levels, whistle = sound_windows(source) if info.has_audio else (np.array([]), np.array([]))
    found = candidates(levels, whistle, cuts(source))
    out = root / "candidates.yaml"
    out.write_text("# Hints only. Review the sheets, then write confirmed plays to events.yaml.\n"
                   + yaml.safe_dump(found, sort_keys=False, default_flow_style=None), encoding="utf-8")
    sheets = []
    if not found:
        return out, sheets
    (root / "probe").mkdir(exist_ok=True)
    src = open_source(str(source), hwaccel)
    try:
        for page in range(0, min(len(found), 400), 8):
            def tiles():
                for item in found[page:page + 8]:
                    for offset in (-3.0, -1.0, 0.0, 1.0):
                        t = min(max(0.0, item["time"] + offset), info.duration - 1 / info.fps)
                        yield (image_from_bgr(src.frame(round(t * info.fps))),
                               f"{t:08.2f}s  {'+'.join(item['signals'])}")
            sheets.append(contact_sheet(tiles(), root / "probe" / f"candidates-{page // 8 + 1:02d}.jpg"))
    finally:
        src.close()
    return out, sheets
