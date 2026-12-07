"""Stage 6b: Measured QA checks and timeline-sheet.png visual report."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from ..audio_utils import (
    compute_rms_envelope,
    measure_loudness,
    probe_media,
    read_wav_mono,
    silent_dub_gaps,
    slice_rms_dbfs,
)
from ..schemas import load_json, save_json


# Codecs mix writes for a dub track muxed with video (Opus only for WebM).
DUB_TRACK_CODECS = {"aac", "opus"}
AUDIO_ONLY_EXTS = {".m4a", ".aac", ".wav", ".mp3", ".opus", ".ogg", ".flac"}
MAX_SILENT_DUB_GAP_SEC = 2.0

SPEAKER_PALETTE = [
    (76, 175, 255),
    (176, 128, 255),
    (72, 219, 171),
    (255, 178, 72),
    (255, 110, 148),
]


def _load_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    candidates = [
        "/System/Library/Fonts/SFNSMono.ttf",
        "/System/Library/Fonts/Menlo.ttc",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:/Windows/Fonts/consola.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/arial.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _speaker_color(speaker: str) -> tuple[int, int, int]:
    digits = "".join(c for c in speaker if c.isdigit())
    idx = int(digits) if digits else sum(ord(c) for c in speaker)
    return SPEAKER_PALETTE[idx % len(SPEAKER_PALETTE)]


def _tempo_color(tempo: float, status: str) -> tuple[int, int, int]:
    if status == "needs_retranslation" or tempo > 1.25:
        return (239, 68, 68)  # Red outlier
    if tempo > 1.10:
        return (245, 158, 11)  # Amber stretched
    return (34, 197, 94)  # Green natural


def render_timeline_sheet(
    *,
    out_png: Path,
    dub_cfg: dict[str, Any],
    timeline: dict[str, Any],
    source_env: list[float],
    dub_env: list[float],
    mix_env: list[float],
    loudness: dict[str, float],
    av_drift_ms: float,
    passed: bool,
) -> Path:
    """Render a 1600x900 dark-studio QA visual sheet showing waveforms & segment alignment."""
    width, height = 1600, 900
    img = Image.new("RGB", (width, height), (15, 20, 30))
    draw = ImageDraw.Draw(img)

    font_title = _load_font(26)
    font_sub = _load_font(16)
    font_small = _load_font(13)

    # Header bar
    draw.rectangle([0, 0, width, 96], fill=(22, 29, 44))
    draw.line([0, 96, width, 96], fill=(45, 58, 82), width=2)

    src_lang = dub_cfg.get("source_language") or "?"
    tgt_lang = dub_cfg.get("target_language") or "?"
    mode = dub_cfg.get("mode") or "full-dub"
    total_dur = max(0.1, float(timeline.get("duration_sec") or dub_cfg.get("source_duration_sec") or 1.0))

    draw.text((36, 20), f"VoiceDub QA Report  |  {src_lang} -> {tgt_lang}  ({mode})", fill=(241, 245, 249), font=font_title)
    metrics_line = (
        f"Duration: {total_dur:.2f}s   |   "
        f"Loudness: {loudness['integrated_lufs']:.1f} LUFS   |   "
        f"True Peak: {loudness['true_peak_dbtp']:.2f} dBTP   |   "
        f"A/V Drift: {av_drift_ms:.1f} ms   |   "
        f"Segments: {len(timeline.get('segments', []))}"
    )
    draw.text((36, 58), metrics_line, fill=(148, 163, 184), font=font_sub)

    badge_color = (22, 163, 74) if passed else (220, 38, 38)
    badge_text = "PASS" if passed else "FAIL"
    draw.rounded_rectangle([width - 170, 24, width - 36, 72], radius=10, fill=badge_color)
    draw.text((width - 132, 34), badge_text, fill=(255, 255, 255), font=font_title)

    plot_left = 180
    plot_right = width - 48
    plot_w = plot_right - plot_left

    def x_for_t(t: float) -> int:
        ratio = max(0.0, min(1.0, t / total_dur))
        return int(round(plot_left + ratio * plot_w))

    # Time ruler ticks
    ruler_y = 122
    draw.line([plot_left, ruler_y, plot_right, ruler_y], fill=(71, 85, 105), width=1)
    tick_count = 10
    for k in range(tick_count + 1):
        t = total_dur * (k / tick_count)
        tx = x_for_t(t)
        draw.line([tx, ruler_y - 5, tx, ruler_y + 5], fill=(100, 116, 139), width=1)
        draw.text((tx - 14, ruler_y - 22), f"{t:.1f}s", fill=(148, 163, 184), font=font_small)

    def draw_waveform(env: list[float], top: int, h: int, color: tuple[int, int, int]) -> None:
        mid = top + h // 2
        draw.rectangle([plot_left, top, plot_right, top + h], fill=(24, 32, 48), outline=(42, 54, 76))
        draw.line([plot_left, mid, plot_right, mid], fill=(48, 60, 84), width=1)
        if not env:
            return
        max_v = max(max(env), 1e-4)
        for i, val in enumerate(env):
            x = int(plot_left + (i / max(1, len(env) - 1)) * plot_w)
            amp = int((val / max_v) * (h * 0.44))
            draw.line([x, mid - amp, x, mid + amp], fill=color, width=1)

    # Track 1: Source vocals waveform + speaker bars
    draw.text((36, 165), "SOURCE", fill=(226, 232, 240), font=font_sub)
    draw.text((36, 188), "Original speech", fill=(148, 163, 184), font=font_small)
    draw_waveform(source_env, 155, 120, (96, 165, 250))

    bar_y1 = 290
    for seg in timeline.get("segments", []):
        x0 = x_for_t(float(seg["source_start"]))
        x1 = max(x0 + 3, x_for_t(float(seg["source_end"])))
        col = _speaker_color(str(seg["speaker"]))
        draw.rounded_rectangle([x0, bar_y1, x1, bar_y1 + 28], radius=4, fill=col)
        label1 = str(seg["id"])
        if draw.textlength(label1, font=font_small) + 10 <= (x1 - x0):
            draw.text((x0 + 6, bar_y1 + 6), label1, fill=(15, 23, 42), font=font_small)

    # Track 2: Dubbed dialogue waveform + stretch-coded timing bars
    draw.text((36, 375), "DUBBED", fill=(226, 232, 240), font=font_sub)
    draw.text((36, 398), "Aligned TTS", fill=(148, 163, 184), font=font_small)
    draw_waveform(dub_env, 365, 120, (52, 211, 153))

    bar_y2 = 500
    for seg in timeline.get("segments", []):
        x0 = x_for_t(float(seg["placed_start"]))
        x1 = max(x0 + 3, x_for_t(float(seg["placed_end"])))
        tempo = float(seg["applied_tempo"])
        col = _tempo_color(tempo, str(seg.get("status", "ok")))
        draw.rounded_rectangle([x0, bar_y2, x1, bar_y2 + 30], radius=4, fill=col)
        label2 = f"{seg['id']} {tempo:.2f}x"
        if draw.textlength(label2, font=font_small) + 10 <= (x1 - x0):
            draw.text((x0 + 6, bar_y2 + 7), label2, fill=(15, 23, 42), font=font_small)

    # Track 3: Final Master Mix waveform
    draw.text((36, 600), "FINAL MIX", fill=(226, 232, 240), font=font_sub)
    draw.text((36, 623), "Ducked + -14 LUFS", fill=(148, 163, 184), font=font_small)
    draw_waveform(mix_env, 590, 145, (192, 132, 252))

    # Footer legend
    legend_y = 790
    draw.line([36, legend_y - 16, width - 36, legend_y - 16], fill=(45, 58, 82), width=1)
    items = [
        ((34, 197, 94), "Tempo <= 1.10x (natural)"),
        ((245, 158, 11), "Tempo 1.11x - 1.25x (bounded)"),
        ((239, 68, 68), "Outlier > 1.25x (retranslate)"),
        ((76, 175, 255), "Speaker 0"),
        ((176, 128, 255), "Speaker 1"),
    ]
    cx = 36
    for color, text in items:
        draw.rectangle([cx, legend_y + 4, cx + 16, legend_y + 20], fill=color)
        draw.text((cx + 24, legend_y + 4), text, fill=(203, 213, 225), font=font_small)
        text_w = draw.textlength(text, font=font_small)
        cx += int(24 + text_w + 42)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png)
    return out_png


def run_qa(
    *,
    project_dir: str | Path,
    video_path: str | Path | None = None,
    qa_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Run Stage 6b: verify streams, A/V drift, loudness, overlaps, stretch bounds, and dead air."""
    proj = Path(project_dir)
    dub_cfg = load_json(proj / "dub.json")
    timeline = load_json(proj / "timeline.json")

    if video_path:
        target_media = Path(video_path)
    elif dub_cfg.get("last_mix_output") and Path(str(dub_cfg["last_mix_output"])).exists():
        target_media = Path(str(dub_cfg["last_mix_output"]))
    else:
        target_media = proj / "out.mp4"
    out_dir = Path(qa_dir) if qa_dir else (proj / "qa")
    out_dir.mkdir(parents=True, exist_ok=True)

    probe = probe_media(target_media)
    source_dur = float(dub_cfg["source_duration_sec"])
    out_dur = float(probe["duration_sec"])
    av_drift_sec = abs(out_dur - source_dur)

    mix_wav = proj / "audio" / "mix.wav"
    dialogue_wav = proj / "audio" / "dialogue-dub.wav"
    vocals_wav = proj / "audio" / "vocals.wav"

    loudness = measure_loudness(mix_wav if mix_wav.exists() else target_media)

    segments = sorted(timeline.get("segments", []), key=lambda s: float(s["placed_start"]))
    overlaps: list[dict[str, Any]] = []
    cross_speaker_overlaps: list[dict[str, Any]] = []
    for i, cur in enumerate(segments):
        for prev in segments[:i]:
            if float(prev["placed_end"]) <= float(cur["placed_start"]) + 0.005:
                continue
            pair = {"prev": prev["id"], "next": cur["id"]}
            if prev.get("speaker") == cur.get("speaker"):
                overlaps.append(pair)
            else:
                cross_speaker_overlaps.append(pair)

    max_tempo = float(dub_cfg.get("max_tempo", 1.25))
    min_tempo = float(dub_cfg.get("min_tempo", 0.85))
    outliers = [
        s
        for s in segments
        if s.get("status") == "needs_retranslation"
        or float(s["applied_tempo"]) > max_tempo + 1e-4
        or float(s["applied_tempo"]) < min_tempo - 1e-4
    ]

    dead_air_segments: list[str] = []
    silent_gaps: list[tuple[float, float]] = []
    if dialogue_wav.exists():
        sr, dlg_samples = read_wav_mono(dialogue_wav)
        for s in segments:
            dbfs = slice_rms_dbfs(dlg_samples, sr, float(s["placed_start"]), float(s["placed_end"]))
            if dbfs < -50.0:
                dead_air_segments.append(s["id"])
        if vocals_wav.exists():
            v_sr, v_samples = read_wav_mono(vocals_wav)
            silent_gaps = silent_dub_gaps(v_samples, v_sr, dlg_samples, sr)
    hard_gaps = [g for g in silent_gaps if g[1] - g[0] >= MAX_SILENT_DUB_GAP_SEC]

    has_video_src = bool(dub_cfg.get("video_info"))
    audio_tracks = probe.get("audio_tracks") or []
    track0_codec = audio_tracks[0].get("codec") if audio_tracks else (probe.get("audio") or {}).get("codec")
    is_audio_only = target_media.suffix.lower() in AUDIO_ONLY_EXTS
    last_mode = str(dub_cfg.get("last_mix_mode") or "video")
    last_output = dub_cfg.get("last_mix_output")
    checking_last_output = not video_path or (
        bool(last_output) and Path(str(last_output)).resolve() == target_media.resolve()
    )
    if is_audio_only:
        output_mode = "audio-track"
        streams_ok = bool(probe["has_audio"]) and track0_codec in {"aac", "pcm_s16le", "mp3", "opus", "flac"}
    elif checking_last_output and last_mode == "add-track":
        # The source's own tracks stay first and keep their codecs (AC3, Opus, ...);
        # only the appended dub track is ours.
        output_mode = "add-track"
        streams_ok = (
            bool(probe["has_audio"])
            and (not has_video_src or bool(probe["has_video"]))
            and any(t.get("codec") in DUB_TRACK_CODECS for t in audio_tracks)
        )
    else:
        output_mode = "video"
        streams_ok = bool(probe["has_audio"]) and (not has_video_src or bool(probe["has_video"]))
        if has_video_src:
            streams_ok = streams_ok and (track0_codec in DUB_TRACK_CODECS)

    checks = [
        {
            "name": "streams_valid",
            "passed": streams_ok,
            "detail": (
                f"has_video={probe['has_video']}, has_audio={probe['has_audio']}, "
                f"audio_tracks={len(audio_tracks)}, track0_codec={track0_codec}"
            ),
        },
        {
            "name": "av_duration_sync",
            "passed": av_drift_sec < 0.05,
            "detail": f"source={source_dur:.3f}s, out={out_dur:.3f}s, drift={av_drift_sec * 1000:.1f}ms (<50ms)",
        },
        {
            "name": "loudness_compliance",
            "passed": (-18.0 <= loudness["integrated_lufs"] <= -11.0) and (loudness["true_peak_dbtp"] <= -0.5),
            "detail": f"LUFS={loudness['integrated_lufs']:.2f} (target -18..-11), TP={loudness['true_peak_dbtp']:.2f} dBTP (<= -0.5)",
        },
        {
            "name": "zero_overlaps",
            "passed": len(overlaps) == 0,
            "detail": f"overlaps={len(overlaps)}",
        },
        {
            "name": "stretch_bounds",
            "passed": len(outliers) == 0,
            "detail": f"outliers={len(outliers)} (allowed {min_tempo:.2f}x..{max_tempo:.2f}x)",
        },
        {
            "name": "no_unexpected_dead_air",
            "passed": len(dead_air_segments) == 0,
            "detail": f"silent_segments={dead_air_segments}",
        },
        {
            "name": "speech_coverage",
            "passed": len(hard_gaps) == 0,
            "detail": (
                f"source speaks while dub is silent for >= {MAX_SILENT_DUB_GAP_SEC:.1f}s: "
                f"{[f'{a:.1f}-{b:.1f}s' for a, b in hard_gaps]}. Missed words: add a segment and "
                "translate it. A laugh, scream, or other sound with no words: list the range in "
                "translation.json keep_source, then re-run validate and align."
                if hard_gaps
                else f"no silent-lip gaps >= {MAX_SILENT_DUB_GAP_SEC:.1f}s"
            ),
        },
    ]

    passed = all(c["passed"] for c in checks)

    src_env = compute_rms_envelope(vocals_wav, bins=700) if vocals_wav.exists() else []
    dub_env = compute_rms_envelope(dialogue_wav, bins=700) if dialogue_wav.exists() else []
    mix_env = compute_rms_envelope(mix_wav, bins=700) if mix_wav.exists() else []

    sheet_path = render_timeline_sheet(
        out_png=out_dir / "timeline-sheet.png",
        dub_cfg=dub_cfg,
        timeline=timeline,
        source_env=src_env,
        dub_env=dub_env,
        mix_env=mix_env,
        loudness=loudness,
        av_drift_ms=av_drift_sec * 1000.0,
        passed=passed,
    )

    report = {
        "passed": passed,
        "checks": checks,
        "warnings": [
            {
                "id": s["id"],
                "type": "underfill",
                "fill_ratio": s.get("fill_ratio"),
                "slot_sec": round(float(s["source_end"]) - float(s["source_start"]), 2),
                "message": (
                    f"{s['id']}: dubbed speech covers only {int(round(float(s.get('fill_ratio', 0.0)) * 100))}% "
                    f"of {float(s['source_end']) - float(s['source_start']):.2f}s talking-head slot."
                ),
            }
            for s in segments
            if s.get("underfill_warning")
        ],
        "metrics": {
            "output_mode": output_mode,
            "source_duration_sec": source_dur,
            "output_duration_sec": out_dur,
            "av_drift_ms": round(av_drift_sec * 1000.0, 2),
            "integrated_lufs": loudness["integrated_lufs"],
            "true_peak_dbtp": loudness["true_peak_dbtp"],
            "audio_track_count": len(audio_tracks),
            "segments_count": len(segments),
            "cross_speaker_overlaps": len(cross_speaker_overlaps),
            "speaker_tracks": len(timeline.get("speaker_tracks") or {}),
            "silent_dub_gaps": [list(g) for g in silent_gaps],
            "keep_source": timeline.get("keep_source") or [],
            "silence_trimmed_total_sec": round(
                sum(float(s.get("silence_trimmed_sec") or 0.0) for s in segments), 3
            ),
            "segment_ref_count": sum(
                1
                for s in (
                    load_json(proj / "tts-manifest.json").get("segments", [])
                    if (proj / "tts-manifest.json").exists()
                    else []
                )
                if s.get("ref_used") == "segment"
            ),
        },
        "outliers": outliers,
        "artifacts": {
            "output": str(target_media.resolve()),
            "video": str(target_media.resolve()),
            "timeline_sheet": str(sheet_path.resolve()),
        },
    }
    report_path = save_json(out_dir / "qa-report.json", report)
    return {"report_path": str(report_path), "sheet_path": str(sheet_path), "report": report}
