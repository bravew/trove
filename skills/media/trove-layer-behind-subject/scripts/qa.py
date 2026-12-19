"""Inspect the actual mux, not an encoder log or intermediate picture."""

from __future__ import annotations

import json
import math
import subprocess
import sys
from argparse import Namespace
from collections.abc import Callable, Sequence
from dataclasses import replace
from fractions import Fraction as F
from pathlib import Path

import cv2
import numpy as np

import composite
from audio import measure
from colorspace import planes, upright
from probe import inspect, probe
from timeline import Schedule
from track import MAX_ERROR, MAX_LOCAL

try:
    import smart_render
except ModuleNotFoundError as missing:
    if missing.name != "smart_render":
        raise
    smart_render = None


def samples(clock: Schedule, requested: int) -> list[int]:
    count = min(requested, len(clock.active))
    last = clock.stop - 1
    points = [clock.first + round(i * (last - clock.first) / max(1, count - 1)) for i in range(count)]
    if count >= 3:
        points[count // 2] = (clock.first + last + 1) // 2
    return (
        ([clock.first - 1] if clock.first else [])
        + points
        + ([clock.stop] if clock.stop < len(clock.indices) else [])
    )


def tracking(run: Path) -> dict | None:
    """Worst-case scene-track accuracy, so a reviewer can see how close it came to the budget."""
    path = run / "track.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    stats = list(data["statistics"].values())
    return dict(
        reference=data["reference"],
        frames=len(stats),
        worstMeanErrorPx=round(max(s["meanError"] for s in stats), 3),
        worstMaxLocalPx=round(max(s["maxLocal"] for s in stats), 3),
        minInliers=min(s["inliers"] for s in stats),
        budgetPx=dict(meanError=MAX_ERROR, maxLocal=MAX_LOCAL),
    )


def _timing(data: dict, clock: Schedule) -> dict:
    v = data["video"]
    tick, period = F(v["time_base"]), 1 / clock.fps
    pts = data["pts"]
    if len(pts) != len(clock.indices):
        raise ValueError("wrong decoded frame count")
    errors = [abs((p - pts[0]) * tick - i * period) for i, p in enumerate(pts)]
    worst = max(errors)
    if worst > tick or worst >= period / 2:
        raise ValueError(f"presentation drift at frame {errors.index(worst)}: {worst} seconds")
    if "duration_ts" not in v or abs(int(v["duration_ts"]) * tick - clock.duration) > period:
        raise ValueError("wrong or missing video duration")
    return dict(
        count=len(pts),
        firstPTS=pts[0],
        lastPTS=pts[-1],
        timeBase=str(tick),
        worstErrorSeconds=str(worst),
        endDriftSeconds=str(errors[-1]),
        nominalRate=v.get("r_frame_rate"),
        averageRate=v.get("avg_frame_rate"),
        scheduledRate=str(clock.fps),
        duration=str(int(v["duration_ts"]) * tick),
    )


def _streams(path: Path, data: dict, source: dict, clock: Schedule, audio: dict) -> dict:
    layout = inspect(path, "-show_streams", "-show_format")
    actual = data["audio"]
    if (actual is None) != (audio["mode"] == "none") or len(layout["streams"]) != 1 + int(
        actual is not None
    ):
        raise ValueError("unexpected output streams or missing audio")
    period = 1 / clock.fps
    if (
        "duration" not in layout["format"]
        or abs(F(layout["format"]["duration"]) - clock.duration) > period
    ):
        raise ValueError("container duration differs by more than a frame")
    for field in ("width", "height", "rotation", "depth", "chroma", "hdr"):
        if data[field] != source[field]:
            raise ValueError(f"changed {field} in delivery")
    fields = (
        "width",
        "height",
        "pix_fmt",
        "color_range",
        "color_space",
        "color_transfer",
        "color_primaries",
        "chroma_location",
    )
    for field in fields:
        if data["video"].get(field) != source["video"].get(field):
            raise ValueError(f"changed video {field}")
    # MP4 colr can mask a conflicting bitstream VUI, including midway through a splice.
    frames = inspect(
        path,
        "-select_streams",
        str(data["video"]["index"]),
        "-show_frames",
        "-show_entries",
        "frame=" + ",".join(fields),
    )["frames"]
    for i, frame in enumerate(frames):
        for field in fields:
            if frame.get(field) != data["video"].get(field):
                raise ValueError(f"decoded {field} disagrees with container at frame {i}")
    if data["video"].get("sample_aspect_ratio", "1:1") != source["video"].get(
        "sample_aspect_ratio", "1:1"
    ):
        raise ValueError("changed pixel aspect ratio")
    if actual is None:
        return {"mode": "none"}
    offset = F(data["audioOffset"])
    expected_end = clock.duration
    if audio["mode"] == "copy":
        src = source["audio"]
        if not src or any(
            actual.get(k) != src.get(k) for k in ("codec_name", "sample_rate", "channels")
        ):
            raise ValueError("copied audio format mismatch")
        if "duration_ts" in src:
            expected_end = min(
                clock.duration, F(source["audioOffset"]) + int(src["duration_ts"]) * F(src["time_base"])
            )
    elif actual["codec_name"] != "aac":
        raise ValueError("expected AAC mix")
    if audio["offset"] is None or "duration_ts" not in actual:
        raise ValueError("cannot verify audio timing")
    end = offset + int(actual["duration_ts"]) * F(actual["time_base"])
    error = max(abs(offset - F(audio["offset"])), abs(end - expected_end))
    if error > period:
        raise ValueError(f"audio timing error {error} s exceeds one frame")
    return dict(
        mode=audio["mode"],
        offset=str(offset),
        end=str(end),
        errorSeconds=str(error),
        stream=actual["index"],
        sampleRate=actual["sample_rate"],
    )


def _payloads(path: Path, index: int) -> bytes:
    packets = inspect(
        path,
        "-select_streams",
        str(index),
        "-show_packets",
        "-show_entries",
        "packet=data_hash",
        "-show_data_hash",
        "sha256",
    )["packets"]
    if not packets or not all("data_hash" in packet for packet in packets):
        raise ValueError("cannot verify compressed audio packets")
    return b"\n".join(packet["data_hash"].encode("ascii") for packet in packets)


def _delivery(path: Path, has_audio: bool) -> dict:
    # Only a co-installed sibling skill, never a script in the job or caller's cwd.
    root = Path(__file__).resolve().parents[1]
    checker = root.parent / "trove-ffmpeg/scripts/check.py"
    if root.parent.name in ("media", "skills") and checker.is_file() and checker.resolve() == checker:
        result = subprocess.run(
            [sys.executable, "-B", "-E", "-s", str(checker), str(path.resolve()), "--json"],
            capture_output=True,
            check=True,
        )
        rows = json.loads(result.stdout)["checks"]
        return {"tool": "trove-ffmpeg", "advisory": rows}
    if not has_audio:
        return {"tool": "ffprobe", "audio": "none"}
    loudness, peak = measure(path)
    return dict(tool="ffmpeg", lufs=loudness, truePeakDbtp=peak)


def _png(path: Path, image: np.ndarray) -> str:
    if not cv2.imwrite(str(path), image):
        raise RuntimeError(f"cannot write review image {path.name}")
    return path.name


def _still(
    raw: bytes, info: dict, clock: Schedule, run: Path, i: int, pts: F, warnings: list[str]
) -> dict:
    folder = run / "qa"
    local = i - clock.first if i in clock.active else None
    hdr = info["video"]["color_space"] == "bt2020nc"
    name = f"{i:06d}" + ("-hdr-preview" if hdr else "")
    row = dict(
        frame=i,
        ptsSeconds=str(pts),
        local=local,
        path=_png(folder / f"{name}.png", upright(raw, info)[:, :, ::-1]),
        kind="SDR proxy only; inspect HDR original" if hdr else "SDR",
    )
    if local is None:
        return row
    matte = cv2.imread(str(run / "matte" / f"{local:06d}.png"), cv2.IMREAD_UNCHANGED)
    if matte is None or matte.dtype != np.uint16 or matte.shape != (info["height"], info["width"]):
        raise ValueError(f"missing or invalid review matte for frame {i}")
    inside = matte >= 32768
    # Choose actual boundary pixels rather than the center of a bounding box.
    ys, xs = np.nonzero((inside[1:, 1:] != inside[:-1, 1:]) | (inside[1:, 1:] != inside[1:, :-1]))
    if not len(xs):
        warnings.append(f"frame {i}: empty or solid matte; check absence, identity or cut")
        return row
    luma = np.rot90(planes(raw, info)[0], info["rotation"] // 90)
    if luma.shape != matte.shape:
        luma = cv2.resize(luma, matte.shape[::-1])
    row["edges"] = []
    for index, point in enumerate((len(xs) // 4, 3 * len(xs) // 4)):
        x = max(0, min(int(xs[point]) - 96, luma.shape[1] - 192))
        y = max(0, min(int(ys[point]) - 96, luma.shape[0] - 192))
        patch = luma[y : y + 192, x : x + 192].astype(np.float32)
        low, high = np.percentile(patch, [1, 99])
        contrast = np.clip((patch - low) * (255 / max(1, high - low)), 0, 255).astype(np.uint8)
        row["edges"].append(dict(x=x, y=y, path=_png(folder / f"{name}-edge-{index}.png", contrast)))
    return row


def preview(info: dict, clock: Schedule, run: Path, slots: Sequence[int]) -> dict:
    folder = run / "qa"
    folder.mkdir(exist_ok=True)
    warnings: list[str] = []
    rows = [
        _still(
            (run / "composite" / f"{i:06d}.yuv").read_bytes(),
            info,
            clock,
            run,
            i,
            i / clock.fps,
            warnings,
        )
        for i in slots
    ]
    result = dict(schemaVersion=2, kind="pre-encode preview", frames=rows, warnings=warnings)
    (folder / "preview.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def _pictures(
    a: Namespace,
    source: dict,
    clock: Schedule,
    run: Path,
    candidate: Path,
    data: dict,
    report: dict,
    read_id: Callable[[bytes], int] | None,
) -> None:
    count = len(clock.indices)
    # The candidate is already mapped. Applying the source map twice corrupts VFR comparisons.
    output_clock = replace(clock, indices=tuple(range(count)), normalized=False)
    decoded = composite.frames(candidate, data, output_clock, range(count))
    originals = composite.frames(a.input, source, clock, range(count))
    chosen = set(samples(clock, a.qa_frames))
    dtype = "<u2" if data["depth"] == 10 else "u1"
    maximum = (1 << data["depth"]) - 1
    groups = {"inside": [], "outside": []}
    for i, (actual, original) in enumerate(zip(decoded, originals, strict=True)):
        if i != actual[0] or i != original[0]:
            raise ValueError(f"decoder order mismatch at frame {i}")
        raw = actual[1]
        if read_id is not None:
            luma = planes(raw, data)[0]
            barcode = (luma >> (data["depth"] - 8)).astype(np.uint8).tobytes()
            if read_id(barcode) != clock.indices[i]:
                raise ValueError(f"wrong fixture ID at frame {i}")
        inside = i in clock.active
        ref = (run / "composite" / f"{i:06d}.yuv").read_bytes() if inside else original[1]
        if len(raw) != len(ref):
            raise ValueError(f"wrong lossless reference size at frame {i}")
        mse = 0.0
        if raw != ref:
            delta = np.subtract(np.frombuffer(raw, dtype), np.frombuffer(ref, dtype), dtype=np.float32)
            mse = float(np.square(delta, out=delta).mean(dtype=np.float64))
        groups["inside" if inside else "outside"].append(mse)
        if i in chosen:
            pts = (data["pts"][i] - data["pts"][0]) * F(data["video"]["time_base"])
            row = _still(raw, data, clock, run, i, pts, report["warnings"])
            row["pts"] = data["pts"][i]
            report["frames"].append(row)
    if sum(map(len, groups.values())) != count:
        raise ValueError("incomplete decoded picture")
    for name, errors in groups.items():
        db = 10 * math.log10(maximum**2 / (sum(errors) / len(errors))) if any(errors) else None
        report[name] = dict(frames=len(errors), psnrDb=db, exact=bool(errors) and not any(errors))


def _motion(path: Path, clock: Schedule, out: Path) -> None:
    start = max(F(0), clock.first / clock.fps - F(1, 2))
    end = min(clock.duration, clock.stop / clock.fps + F(1, 2), start + 5)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-n",
            "-protocol_whitelist",
            "file",
            "-ss",
            str(float(start)),
            "-i",
            str(path),
            "-t",
            str(float(end - start)),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-c",
            "copy",
            str(out),
        ],
        check=True,
    )


def review(
    a: Namespace,
    info: dict,
    clock: Schedule,
    run: Path,
    candidate: Path,
    encoding: dict,
    audio: dict,
    matte: dict,
    *,
    read_id: Callable[[bytes], int] | None = None,
) -> dict:
    folder = run / "qa"
    folder.mkdir(exist_ok=True)
    report = dict(schemaVersion=2, frames=[], warnings=list(matte["warnings"]))
    scene = tracking(run)
    if scene:
        report["tracking"] = scene
    for key, reason in [
        ("technical", "incomplete"),
        ("visual", "inspect masks and motion"),
        ("listening", "listen to the mux" if audio["mode"] != "none" else "silent source"),
        (
            "hdr",
            "requires named HDR display" if info["video"]["color_space"] == "bt2020nc" else "SDR source",
        ),
    ]:
        report[key] = dict(state="unchecked", reviewer=None, evidence=[], reason=reason)
    technical = report["technical"]
    technical["reviewer"] = "qa.py"
    try:
        data = probe(candidate)
        report["sha256"] = data["sha256"]
        report["timing"] = _timing(data, clock)
        report["video"] = {
            key: data["video"].get(key)
            for key in (
                "index",
                "codec_name",
                "codec_tag_string",
                "profile",
                "width",
                "height",
                "pix_fmt",
                "color_range",
                "color_space",
                "color_transfer",
                "color_primaries",
                "sample_aspect_ratio",
                "chroma_location",
            )
        }
        report["video"].update(rotation=data["rotation"], staticHDR=data["hdr"], mode=encoding["mode"],
                               reason=encoding.get("reason"), sourceTag=info["video"].get("codec_tag_string"))
        if data["video"]["codec_name"] == "hevc" and data["video"].get("codec_tag_string") != "hvc1":
            raise ValueError("HEVC delivery requires hvc1 for Apple playback; do not retag an in-band splice")
        report["audio"] = _streams(candidate, data, info, clock, audio)
        report["audio"].update(lufs=audio.get("lufs"), peak=audio.get("peak"))
        if audio["mode"] == "copy":
            # A copied track may lose packets at either end when clipped to picture.
            if _payloads(candidate, data["audio"]["index"]) not in _payloads(
                a.input, info["audio"]["index"]
            ):
                raise ValueError("audio does not match the selected source stream")
            report["audio"]["verifiedPayloads"] = True
        report["delivery"] = _delivery(candidate, data["audio"] is not None)
        if encoding["mode"] == "smart":
            if smart_render is None:
                raise RuntimeError("missing smart-render verifier; request a full encode")
            smart_render.verify(
                a.input, candidate, info, encoding["first"], encoding["stop"], run / "span.mp4"
            )
            report["copiedPacketsVerified"] = True
        _pictures(a, info, clock, run, candidate, data, report, read_id)
        _motion(candidate, clock, folder / "motion.mp4")
        technical.update(state="pass", reason=None, evidence=["report.json", "motion.mp4"])
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError, cv2.error) as exc:
        technical.update(state="fail", reason=str(exc))
        raise
    finally:
        (folder / "report.json").write_text(
            json.dumps(report, indent=2, allow_nan=False), encoding="utf-8"
        )
    return report
