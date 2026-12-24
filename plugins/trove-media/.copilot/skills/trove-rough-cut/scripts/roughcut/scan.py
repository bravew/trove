"""Scan footage in two passes and flag ranges that may be bad.

The keyframe pass runs on every file.  The full pass decodes a file once and
writes a proxy, 16 kHz sound and analysis data from that one read.  Flags only
suggest: each names its signal, its range and the sheet that shows it, and the
model decides after looking.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional

import numpy as np

from . import color_probe, decode, jitter
from .common import Job, RoughCutError, fraction_from_float, frac_str, job_from_args, read_json, utc_now, write_json
from .sheets import Strip, clock_label, picture_source, to_image, viewing_filters, write_sheets
from .timeline import load_media, media_index

# Provisional until the real-footage check.  Luma and detail are 0..1.
# A night scene is dark on average and still has a few bright lights.
DARK_MEAN = 0.06
DARK_BRIGHTEST = 0.20
COVERED_MEAN = 0.45
COVERED_STD = 0.045
COVERED_DETAIL = 0.006
FROZEN_DIFF = 0.0002
# Share of an edge crossed in one pixel.  Real sharp frames measured 0.40 to
# 0.70 whatever the scene; the same frames blurred measured 0.20 to 0.28.
BLUR_EDGE = 0.32
STEADY_DIFF = 0.012
MIN_SECONDS = {"dark": 1.0, "covered": 1.0, "blurred": 1.0, "frozen": 2.0, "left_running": 8.0}
TOO_SHORT_S = 0.5
MAX_KEYFRAMES = 240
ANALYSIS_LONG_SIDE = 320
# Real-time factors measured on one Apple M4 Pro; used only for the estimate.
KEYFRAME_SPEED = 26.0
FULL_SPEED_4K60 = 2.8
PROXY_BYTES_PER_S = 560_000
AUDIO_BYTES_PER_S = 32_000


def measure(luma: np.ndarray) -> tuple[float, float, float, float]:
    """Mean, brightest 0.1 %, spread and fine detail of one frame (0..1)."""
    grey = luma.astype(np.float32) / 255.0
    detail = np.abs(4 * grey[1:-1, 1:-1] - grey[:-2, 1:-1] - grey[2:, 1:-1] - grey[1:-1, :-2] - grey[1:-1, 2:])
    return float(grey.mean()), float(np.percentile(grey, 99.9)), float(grey.std()), float(detail.mean())


def edge_sharpness(luma: np.ndarray) -> float:
    """How steep the strongest edges are, from 1/6 (soft) to 1 (hard).

    Counting detail would call a plain sky or a distant ridge blurred.  This
    looks only at edges that exist, and returns NaN when there are too few.
    """
    grey = luma.astype(np.float32) / 255.0
    best = float("nan")
    for plane in (grey, grey.T):
        span = np.abs(plane[:, 6:] - plane[:, :-6])
        steps = np.abs(np.diff(plane, axis=1))
        steepest = np.max([steps[:, i : i + span.shape[1]] for i in range(6)], axis=0)
        edges = span >= max(0.06, float(np.percentile(span, 97)))
        if int(edges.sum()) >= 50:
            best = float(np.nanmax([best, np.median(steepest[edges] / span[edges])]))
    return best


def _ranges(mask: np.ndarray, times: np.ndarray, end: float, minimum: float) -> list[tuple[float, float]]:
    found, start = [], None
    for index, value in enumerate(mask):
        if value and start is None:
            start = index
        if start is not None and (not value or index == len(mask) - 1):
            stop = end if value else float(times[index])
            begin = 0.0 if start == 0 else float(times[start])
            if stop - begin >= minimum:
                found.append((begin, stop))
            start = None
    return found


def picture_flags(samples: dict, duration: float) -> list[dict]:
    times = np.asarray(samples["t"], dtype=np.float64)
    if len(times) == 0:
        return []
    mean, bright, std, detail = (np.asarray(samples[key]) for key in ("mean", "bright", "std", "detail"))
    dark = (mean < DARK_MEAN) & (bright < DARK_BRIGHTEST)
    covered = (std < COVERED_STD) & (detail < COVERED_DETAIL) & (mean < COVERED_MEAN) & ~dark
    edge = np.asarray(samples["edge"], dtype=np.float64)
    blurred = (np.nan_to_num(edge, nan=1.0) < BLUR_EDGE) & ~dark & ~covered
    flags = []
    # One keyframe is no evidence of duration, so a lone sample needs company
    # unless the clip itself is that short.
    for name, mask, values, text in (
        ("dark", dark, mean, "mean brightness {:.3f}, brightest points {:.2f}"),
        ("covered", covered, detail, "almost no detail ({:.4f}) and an even tone"),
        ("blurred", blurred, edge, "the strongest edges are soft ({:.2f}, sharp pictures measure 0.40 or more)"),
    ):
        for start, stop in _ranges(mask, times, duration, min(MIN_SECONDS[name], duration * 0.9)):
            inside = (times >= start - 1e-6) & (times < stop)
            value = float(values[inside].mean()) if inside.any() else 0.0
            second = float(bright[inside].max()) if name == "dark" and inside.any() else 0.0
            flags.append({"flag": name, "start": start, "end": stop, "signal": text.format(value, second)})
    return flags


def motion_flags(samples: dict, duration: float, loud: Optional[np.ndarray]) -> list[dict]:
    """Frozen and left-running, from the full pass."""
    times = np.asarray(samples["t"], dtype=np.float64)
    if len(times) < 4:
        return []
    diff = np.asarray(samples["diff"])
    flags = [
        {"flag": "frozen", "start": a, "end": b, "signal": "no change between frames; a locked-off graphic looks the same"}
        for a, b in _ranges(diff <= FROZEN_DIFF, times, duration, MIN_SECONDS["frozen"])
    ]
    # Left running: little movement, little detail, nothing to hear, at one
    # end of the clip.  Tripod shots and time-lapses can look the same.
    detail = np.asarray(samples["detail"])
    dull = (diff < STEADY_DIFF) & (detail < max(0.02, 0.6 * float(np.percentile(detail, 90))))
    if loud is not None:
        dull &= ~loud[np.clip(times.astype(int), 0, len(loud) - 1)]
    for start, stop in _ranges(dull, times, duration, MIN_SECONDS["left_running"]):
        if start <= 0.5 or stop >= duration - 0.5:
            flags.append({
                "flag": "left_running", "start": start, "end": stop,
                "signal": "steady, plain" + (" and quiet" if loud is not None else "") + " picture at one end of the clip",
            })
    return flags


def loud_seconds(wav: Path) -> np.ndarray:
    """One flag per second: is there sound above this clip's own floor?"""
    data, rate = decode.read_wav(wav)
    if len(data) == 0:
        return np.zeros(1, dtype=bool)
    block = rate // 10
    count = max(1, len(data) // block)
    padded = np.zeros(count * block, dtype=np.float32)
    padded[: min(len(data), len(padded))] = data[: len(padded)]
    level = 20 * np.log10(np.sqrt((padded.reshape(count, block) ** 2).mean(axis=1)) + 1e-6)
    active = level > max(-45.0, float(np.percentile(level, 10)) + 10.0)
    seconds = -(-count // 10)
    return np.array([active[i * 10 : (i + 1) * 10].mean() > 0.2 for i in range(seconds)])


def _empty() -> dict:
    return {key: [] for key in ("t", "mean", "bright", "std", "detail", "edge", "diff")}


def _add(samples: dict, when: float, luma: np.ndarray, previous: Optional[np.ndarray]) -> None:
    mean, bright, std, detail = measure(luma)
    samples["t"].append(round(when, 4))
    samples["mean"].append(mean)
    samples["bright"].append(bright)
    samples["std"].append(std)
    samples["detail"].append(detail)
    # Edges cost the most to measure and change slowly, so reuse them briefly.
    fresh = when - samples["edge_at"] >= 0.2 if "edge_at" in samples else True
    if fresh:
        samples["edge_at"] = when
    samples["edge"].append(edge_sharpness(luma) if fresh else samples["edge"][-1])
    change = 1.0 if previous is None else float(np.abs(luma.astype(np.int16) - previous.astype(np.int16)).mean()) / 255
    samples["diff"].append(change)


def _luma(frame: np.ndarray) -> np.ndarray:
    return (frame @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)).astype(np.uint8)


def keyframe_pass(source: Path, entry: dict, filters: tuple[str, ...]) -> tuple[dict, list[tuple[float, np.ndarray]]]:
    info = decode.probe(source)
    duration = float(info["duration"])
    size = decode.fit(decode.display_size(info), ANALYSIS_LONG_SIDE)
    spacing = max(0.0, duration / MAX_KEYFRAMES)
    select = (f"select='isnan(prev_selected_t)+gte(t-prev_selected_t\\,{spacing:.3f})'",) if duration > MAX_KEYFRAMES / 2 else ()
    samples, pictures, previous = _empty(), [], None

    def collect(**options) -> None:
        nonlocal previous
        for when, frame in decode.read_frames(source, size, filters=(*options.pop("lead", ()), *filters), **options):
            luma = _luma(frame)
            _add(samples, when, luma, previous)
            pictures.append((when, frame.copy()))
            previous = luma

    collect(keyframes=True, lead=select)
    # Some phones write one keyframe for a whole clip.  Read real frames then.
    if len(pictures) < 3 and duration > 1.0:
        samples, pictures, previous = _empty(), [], None
        collect(lead=(f"fps={min(4.0, max(0.5, 12 / duration)):.4f}",))
    return samples, pictures


def full_pass(job: Job, entry: dict, source: Path, original: Path) -> dict:
    """One decode: proxy, 16 kHz sound and dense analysis data."""
    info = decode.probe(source)
    rate = float(info["rate"])
    fps = rate if rate <= 31 else rate / round(rate / 30)
    size = decode.fit(decode.display_size(info), ANALYSIS_LONG_SIDE)
    outputs: list[str] = []
    wav = job.audio_dir / f"{entry['id']}.wav"
    if info["has_audio"]:
        wav.parent.mkdir(parents=True, exist_ok=True)
        outputs += ["-map", "0:a:0", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)]
    side, proxy, partial = None, None, None
    if source == original:
        proxy = job.proxies_dir / f"{entry['id']}.mp4"
        partial = proxy.with_suffix(".partial.mp4")
        proxy.parent.mkdir(parents=True, exist_ok=True)
        width, height = decode.fit(decode.display_size(info), 1280)
        side = (f"scale={width}:{height},format=yuv420p", "proxy")
        outputs += ["-map", "[proxy]", *decode.proxy_encoder()]
        if info["has_audio"]:
            outputs += ["-map", "0:a:0", "-c:a", "aac", "-b:a", "128k"]
        outputs += ["-movflags", "+faststart", str(partial)]
    samples, shifts, matches, previous = _empty(), [], [], None
    lead = (f"fps={fps:.6f}",) if rate > 31 else ()
    for when, luma in decode.read_frames(source, size, filters=lead, pix_fmt="gray", outputs=tuple(outputs), side_filter=side):
        _add(samples, when, luma, previous)
        if previous is not None:
            dx, dy, match = jitter.estimate_shift(previous, luma)
            shifts.append((dx, dy))
            matches.append(match)
        previous = luma
    if partial is not None:
        partial.replace(proxy)
    return {
        "samples": samples, "fps": fps, "width": size[0], "wav": wav if info["has_audio"] else None,
        "proxy": f"proxies/{proxy.name}" if proxy else None,
        "shifts": np.asarray(shifts, dtype=np.float32).reshape(-1, 2), "matches": np.asarray(matches, dtype=np.float32),
    }


def shake_result(full: dict) -> tuple[dict, list[dict]]:
    shifts, matches, fps, width = full["shifts"], full["matches"], full["fps"], full["width"]
    strong = float((matches >= jitter.STRONG_MATCH).mean()) if len(matches) else 0.0
    if len(matches) < 4 or strong < jitter.MIN_STRONG_RATIO:
        return {"status": "unknown", "matched": round(strong, 3),
                "reason": "frames could not be matched, so shake was not judged"}, []
    windows = jitter.jitter_windows(shifts, matches, fps, width)
    flags = [
        {"flag": "jittery", "start": r["start_s"], "end": r["end_s"],
         "signal": f"shake {r['score_pct']:.1f}% of the frame width after removing the smooth camera path"}
        for r in jitter.merge_jitter_ranges(windows, fps)
    ]
    peak = max((w["score_pct"] for w in windows), default=0.0)
    return {"status": "measured", "matched": round(strong, 3), "peak_pct": peak}, flags


def _thin(samples: dict, per_second: float = 5.0) -> dict:
    keep, following = [], -1.0
    for index, when in enumerate(samples["t"]):
        if when >= following:
            keep.append(index)
            following = when + 1.0 / per_second - 1e-6
    return {
        key: [None if values[i] != values[i] else round(values[i], 5) for i in keep]
        for key, values in samples.items() if isinstance(values, list)
    }


def _cells(entry: dict, pictures: list[tuple[float, np.ndarray]], flags: list[dict], duration: float) -> list:
    if not pictures:
        return []
    wanted = int(np.clip(np.ceil(duration / 4), 4, 24))
    chosen = sorted({int(round(i)) for i in np.linspace(0, len(pictures) - 1, min(wanted, len(pictures)))})
    # Every flagged range shows at least one picture.
    for flag in flags:
        middle = (flag["start"] + flag["end"]) / 2
        chosen.append(min(range(len(pictures)), key=lambda i: abs(pictures[i][0] - middle)))
    cells = []
    for index in sorted(set(chosen)):
        when, frame = pictures[index]
        hit = next((f["flag"].replace("_", " ") for f in flags if f["start"] - 1e-6 <= when < f["end"]), None)
        cells.append((clock_label(when), to_image(frame, int(entry.get("rotate_fix") or 0)), hit))
    return cells


def _photo_strip(job: Job, job_doc: dict, photos: list[dict], unreadable: list[dict]) -> Optional[Strip]:
    from PIL import Image, ImageOps

    from .metadata import _register_heif

    _register_heif()
    strip = Strip("photos", "Photos, in capture order")
    for entry in photos:
        try:
            with Image.open(job.media_path(entry["path"], job_doc)) as image:
                image.draft("RGB", (640, 640))
                picture = ImageOps.exif_transpose(image).convert("RGB")
        except Exception as exc:  # noqa: BLE001 - one bad photo must not stop the scan
            unreadable.append({"id": entry["id"], "path": entry["path"], "reason": str(exc)})
            continue
        picture.thumbnail((320, 320))
        if entry.get("rotate_fix"):
            picture = picture.rotate(-int(entry["rotate_fix"]), expand=True)
        strip.cells.append((f"{entry['id']}  {Path(entry['path']).name}", picture, None))
    return strip if strip.cells else None


def estimate(job: Job, job_doc: dict, videos: list[dict], full_ids: set[str]) -> dict:
    keyframe_s = full_s = disk = 0.0
    for entry in videos:
        info = decode.probe(picture_source(job, entry, job_doc))
        seconds = float(info["duration"])
        pixels = info["size"][0] * info["size"][1] * float(info["rate"])
        load = pixels / (3840 * 2160 * 60)
        keyframe_s += seconds / KEYFRAME_SPEED * max(0.1, load)
        if entry["id"] in full_ids:
            full_s += seconds / FULL_SPEED_4K60 * max(0.12, load)
            disk += seconds * AUDIO_BYTES_PER_S
            if not entry.get("proxy"):
                disk += seconds * PROXY_BYTES_PER_S
    return {
        "footage_s": round(sum(float(decode.probe(picture_source(job, e, job_doc))["duration"]) for e in videos), 1),
        "keyframe_pass_s": round(keyframe_s), "full_pass_s": round(full_s),
        "disk_mb": round(disk / 1e6), "free_mb": round(shutil.disk_usage(job.directory).free / 1e6),
        "note": "a rough guide from one Mac; slow disks and busy computers take longer",
    }


def set_rotation(job: Job, pairs: list[str]) -> list[dict]:
    """Record a sideways clip the model found on a sheet, as ``ID=90``."""
    media = load_media(job.media_file)
    entries = media_index(media)
    changed = []
    for pair in pairs:
        media_id, _, degrees = pair.partition("=")
        if media_id not in entries:
            raise RoughCutError(f"no media with id {media_id!r}")
        if degrees not in ("0", "90", "180", "270"):
            raise RoughCutError(f"rotation must be 0, 90, 180 or 270 degrees clockwise, as {media_id}=90")
        entries[media_id]["rotate_fix"] = int(degrees)
        changed.append({"id": media_id, "rotate_fix": int(degrees)})
    write_json(job.media_file, media)
    return changed


def load_flags(job: Job, media_id: str) -> list[dict]:
    path = job.signals_dir / f"{media_id}.json"
    return read_json(path).get("flags", []) if path.is_file() else []


def run_scan(args) -> dict:
    job = job_from_args(args)
    job_doc = job.load()
    rotated = set_rotation(job, args.rotate) if getattr(args, "rotate", None) else []
    if args.lut:
        job_doc["viewing_lut"] = str(color_probe.require_lut(args.lut))
        job.save(job_doc)
    lut = job_doc.get("viewing_lut")
    media = load_media(job.media_file)
    entries = media_index(media)
    unknown = [media_id for media_id in (args.files or []) if media_id not in entries]
    if unknown:
        raise RoughCutError(f"no media with id {', '.join(unknown)}")
    videos = [e for e in media["files"] if e["kind"] == "video" and e.get("origin") not in ("map", "derived")]
    if args.full and not args.files:
        raise RoughCutError("--full needs --files with the ids that may be used; run the keyframe pass first and read the sheets")
    if args.files:
        videos = [e for e in videos if e["id"] in set(args.files)]
    if args.estimate:
        full_ids = {e["id"] for e in videos}
        return {"command": "scan", "ok": True, "estimate": estimate(job, job_doc, videos, full_ids)}

    # Capture order, so sheets read like the day did.
    videos.sort(key=lambda e: ((e.get("captured") or {}).get("utc") or (e.get("captured") or {}).get("local") or "9", e["path"]))
    unreadable: list[dict] = []
    reports: dict[str, dict] = {}
    strips: list[Strip] = []
    for entry in videos:
        original = job.media_path(entry["path"], job_doc)
        source = picture_source(job, entry, job_doc)
        try:
            duration = float(decode.probe(source)["duration"])
            filters, note = viewing_filters(entry, source, original, lut)
            samples, pictures = keyframe_pass(source, entry, filters)
            flags, shake, full = picture_flags(samples, duration), {"status": "not measured"}, None
            if args.full:
                full = full_pass(job, entry, source, original)
                samples = full["samples"]
                loud = loud_seconds(full["wav"]) if full["wav"] else None
                shake, shaky = shake_result(full)
                flags = picture_flags(samples, duration) + motion_flags(samples, duration, loud) + shaky
            if duration < TOO_SHORT_S:
                flags.append({"flag": "too_short", "start": 0.0, "end": duration, "signal": f"only {duration:.2f} s long"})
        except RoughCutError as exc:
            unreadable.append({"id": entry["id"], "path": entry["path"], "reason": str(exc)})
            continue
        flags.sort(key=lambda f: (f["start"], f["flag"]))
        title = f"{entry['path']}  {clock_label(duration)}" + (f"  [{note}]" if note else "")
        strips.append(Strip(entry["id"], title, _cells(entry, pictures, flags, duration)))
        reports[entry["id"]] = {
            "schema": 1, "media": entry["id"], "pass": "full" if args.full else "keyframes", "scanned_at": utc_now(),
            "read_from": source.name, "duration": frac_str(fraction_from_float(duration)), "shake": shake, "flags": flags,
            "samples": _thin(samples), **({"proxy": full["proxy"]} if full and full["proxy"] else {}),
        }
    if not args.files:
        photos = sorted(
            (e for e in media["files"] if e["kind"] == "photo" and not e.get("panorama_tile")),
            key=lambda e: ((e.get("captured") or {}).get("local") or (e.get("captured") or {}).get("utc") or "9", e["path"]),
        )
        strip = _photo_strip(job, job_doc, photos, unreadable)
        if strip:
            strips.append(strip)
    prefix = getattr(args, "sheet_prefix", None) or ("full" if args.full else "part" if args.files else "scan")
    where = write_sheets(strips, job.sheets_dir, prefix)
    pages = sorted({name for places in where.values() for name, _, _ in places})
    summary = []
    for media_id, report in reports.items():
        strip = next(s for s in strips if s.media_id == media_id)
        for flag in report["flags"]:
            index = next((i for i, cell in enumerate(strip.cells) if cell[2] == flag["flag"].replace("_", " ")), 0)
            flag["sheet"] = next((n for n, a, b in where.get(media_id, []) if a <= index < b), None)
            flag["in"], flag["out"] = (frac_str(fraction_from_float(round(flag.pop(k), 3))) for k in ("start", "end"))
            flag["provisional"] = True
            summary.append({"media": media_id, **{k: flag[k] for k in ("flag", "in", "out", "signal", "sheet")}})
        report["sheets"] = [name for name, _, _ in where.get(media_id, [])]
        write_json(job.signals_dir / f"{media_id}.json", report)
    return {
        "command": "scan", "ok": True, "pass": "full" if args.full else "keyframes", "scanned": len(reports),
        "sheets_to_read": len(pages), "sheets": pages, "flags": summary, "unreadable": unreadable,
        "shake_unknown": [i for i, r in reports.items() if r["shake"]["status"] == "unknown"],
        **({"rotated": rotated} if rotated else {}),
        "next": "Read every sheet. Flags only suggest. Look for sideways clips: files do not always say so. "
                "Record one with 'scan --rotate ID=90'.",
    }
