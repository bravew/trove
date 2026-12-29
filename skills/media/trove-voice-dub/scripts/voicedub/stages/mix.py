"""Stage 6a: Sidechain-ducked mixing, LUFS normalization, and multi-track MP4 mux/export."""

from __future__ import annotations

import array
import math
import os
import re
import shutil
import wave
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..audio_utils import HardwareDecodeError, measure_loudness, probe_media, run_ffmpeg
from ..delivery_policy import estimate_mb
from ..video_encoder import video_args as choose_video_args
from ..schemas import load_json, save_json


def ffmpeg_filter_path(path: str | Path) -> str:
    """Quote a file path for a filtergraph option such as ``subtitles=``.

    FFmpeg unescapes a filter argument twice: once when splitting the graph and
    once when parsing the option value. Forward slashes avoid Windows backslash
    separators; ``:`` (a Windows drive colon) and ``'`` are escaped for the
    option level, and every ``'`` is spliced out of the graph-level quotes.
    """
    posix = Path(path).resolve().as_posix()
    option_level = posix.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
    return "'" + option_level.replace("'", "'\\''") + "'"


ISO1_TO_ISO2: dict[str, str] = {
    "en": "eng",
    "es": "spa",
    "zh": "zho",
    "ja": "jpn",
    "ko": "kor",
    "fr": "fra",
    "de": "deu",
    "pt": "por",
    "it": "ita",
    "ru": "rus",
    "ar": "ara",
    "hi": "hin",
}

ISO1_LANGUAGE_NAMES: dict[str, str] = {
    "en": "English",
    "es": "Spanish",
    "zh": "Chinese",
    "ja": "Japanese",
    "ko": "Korean",
    "fr": "French",
    "de": "German",
    "pt": "Portuguese",
    "it": "Italian",
    "ru": "Russian",
    "ar": "Arabic",
    "hi": "Hindi",
}


def _iso3(lang: str | None, fallback: str = "und") -> str:
    if not lang:
        return fallback
    base = lang.split("-")[0].split("_")[0].lower()
    if len(base) == 3:
        return base
    return ISO1_TO_ISO2.get(base, fallback)


def _lang_label(lang: str | None) -> str:
    if not lang:
        return "Unknown"
    base = lang.split("-")[0].split("_")[0].lower()
    return ISO1_LANGUAGE_NAMES.get(base, lang)


def _audio_codec_args(out_path: Path) -> list[str]:
    ext = out_path.suffix.lower()
    if ext == ".wav":
        return ["-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2"]
    if ext == ".mp3":
        return ["-c:a", "libmp3lame", "-b:a", "192k"]
    if ext in (".opus", ".ogg"):
        return ["-c:a", "libopus", "-b:a", "128k"]
    if ext == ".flac":
        return ["-c:a", "flac"]
    if ext == ".aac":
        return ["-c:a", "aac", "-b:a", "192k"]
    return ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]


# Containers that hold the copied video plus a new dubbed track. Anything else
# (avi, flv, ...) defaults to Matroska, which accepts every codec we copy.
_TRACK_CONTAINERS = (".mp4", ".m4v", ".mov", ".mkv", ".webm")
_MOV_FAMILY = (".mp4", ".m4v", ".mov", ".m4a")


def _subtitle_codec(out_path: Path) -> str:
    """Soft-subtitle codec the output container accepts (mov_text is MP4-only)."""
    ext = out_path.suffix.lower()
    if ext in (".mkv", ".mka"):
        return "srt"
    if ext == ".webm":
        return "webvtt"
    return "mov_text"


def _track_audio_codec(out_path: Path) -> tuple[str, str]:
    """(codec, bitrate) for a dubbed track muxed next to video; WebM forbids AAC."""
    if out_path.suffix.lower() == ".webm":
        return "libopus", "128k"
    return "aac", "192k"


def _movflags(out_path: Path) -> list[str]:
    return ["-movflags", "+faststart"] if out_path.suffix.lower() in _MOV_FAMILY else []


def _read_pcm16_interleaved(path: Path) -> tuple[int, int, array.array]:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if sw != 2:
        raise ValueError(f"Expected 16-bit PCM WAV at {path}, got {sw} bytes")
    arr = array.array("h")
    arr.frombytes(raw)
    # Keep the compact int16 array: list(arr) costs ~18x the memory.
    return sr, ch, arr


def _write_pcm16_interleaved(path: Path, samples: Sequence[int], sr: int, ch: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(samples, array.array) and samples.typecode == "h":
        arr = samples
    else:
        arr = array.array("h", (max(-32768, min(32767, int(round(x)))) for x in samples))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(ch)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(arr.tobytes())


def _rms_dbfs_interleaved(samples: Sequence[int], i0: int, i1: int) -> float:
    if i1 <= i0:
        return -120.0
    sq = 0.0
    n = i1 - i0
    for idx in range(i0, i1):
        v = samples[idx] / 32768.0
        sq += v * v
    rms = math.sqrt(sq / n)
    return -120.0 if rms <= 1e-9 else 20.0 * math.log10(rms)


def recover_ambient_bed(
    source_wav: Path,
    bgm_wav: Path,
    transcript_doc: dict[str, Any],
    out_wav: Path,
    *,
    min_gap_sec: float = 0.20,
    fade_sec: float = 0.06,
    pad_before: float = 0.06,
    pad_after: float = 0.08,
) -> dict[str, Any]:
    """Restore outdoor ambient/nature sounds from `source_wav` when Demucs strips them from `bgm_wav`."""
    sr, ch, src_pcm = _read_pcm16_interleaved(source_wav)
    b_sr, b_ch, bgm_pcm = _read_pcm16_interleaved(bgm_wav)
    if b_sr != sr or b_ch != ch:
        shutil.copy2(bgm_wav, out_wav)
        return {"recovered": False, "reason": "format_mismatch"}

    total_frames = min(len(src_pcm), len(bgm_pcm)) // ch
    total_dur = total_frames / float(sr)

    # Collect active speech intervals from word timestamps (fallback to segment bounds)
    speech_raw: list[tuple[float, float]] = []
    for seg in transcript_doc.get("segments", []):
        words = [w for w in (seg.get("words") or []) if "start" in w and "end" in w]
        if words:
            for w in words:
                s = max(0.0, float(w["start"]) - pad_before)
                e = min(total_dur, float(w["end"]) + pad_after)
                if e > s:
                    speech_raw.append((s, e))
        else:
            s = max(0.0, float(seg["start"]) - pad_before)
            e = min(total_dur, float(seg["end"]) + pad_after)
            if e > s:
                speech_raw.append((s, e))

    speech_raw.sort()
    merged_speech: list[list[float]] = []
    for s, e in speech_raw:
        if merged_speech and s <= merged_speech[-1][1] + 0.04:
            merged_speech[-1][1] = max(merged_speech[-1][1], e)
        else:
            merged_speech.append([s, e])

    gaps: list[tuple[float, float]] = []
    cursor = 0.0
    for s, e in merged_speech:
        if s - cursor >= min_gap_sec:
            gaps.append((cursor, s))
        cursor = max(cursor, e)
    if total_dur - cursor >= min_gap_sec:
        gaps.append((cursor, total_dur))

    if not gaps:
        shutil.copy2(bgm_wav, out_wav)
        return {"recovered": False, "reason": "no_nonspeech_gaps"}

    # Compare non-speech gap energy between original mix and Demucs bgm stem
    src_sq = 0.0
    bgm_sq = 0.0
    gap_sample_count = 0
    for gs, ge in gaps:
        i0 = max(0, int(round(gs * sr))) * ch
        i1 = min(total_frames, int(round(ge * sr))) * ch
        for idx in range(i0, i1):
            sv = src_pcm[idx] / 32768.0
            bv = bgm_pcm[idx] / 32768.0
            src_sq += sv * sv
            bgm_sq += bv * bv
        gap_sample_count += max(0, i1 - i0)

    if gap_sample_count == 0:
        shutil.copy2(bgm_wav, out_wav)
        return {"recovered": False, "reason": "empty_gaps"}

    src_gap_db = 20.0 * math.log10(max(1e-9, math.sqrt(src_sq / gap_sample_count)))
    bgm_gap_db = 20.0 * math.log10(max(1e-9, math.sqrt(bgm_sq / gap_sample_count)))

    if (src_gap_db - bgm_gap_db) <= 6.0:
        shutil.copy2(bgm_wav, out_wav)
        return {
            "recovered": False,
            "reason": "bgm_already_present",
            "source_gap_db": round(src_gap_db, 2),
            "bgm_gap_db": round(bgm_gap_db, 2),
        }

    # Build continuous room-tone fill from the quietest non-speech gap >= 0.18s
    room_candidates = [g for g in gaps if (g[1] - g[0]) >= 0.18] or gaps
    best_gap = min(
        room_candidates,
        key=lambda g: _rms_dbfs_interleaved(
            src_pcm, int(round(g[0] * sr)) * ch, int(round(g[1] * sr)) * ch
        ),
    )
    g_len = best_gap[1] - best_gap[0]
    trim_edge = min(0.05, g_len * 0.15)
    r0 = max(0, int(round((best_gap[0] + trim_edge) * sr)))
    r1 = min(total_frames, int(round((best_gap[1] - trim_edge) * sr)))
    if r1 <= r0 + int(0.08 * sr):
        r0 = max(0, int(round(best_gap[0] * sr)))
        r1 = min(total_frames, int(round(best_gap[1] * sr)))
    room_slice = src_pcm[r0 * ch : r1 * ch]
    room_frames = max(1, len(room_slice) // ch)
    room_db = _rms_dbfs_interleaved(room_slice, 0, len(room_slice))

    out_pcm = bgm_pcm[: total_frames * ch]
    bgm_overall_db = _rms_dbfs_interleaved(out_pcm, 0, len(out_pcm))
    if bgm_overall_db < -42.0 and room_frames > 0:
        # Keep continuous ambient bed gentle under speech (attenuated -4 dB and capped <= -42 dBFS)
        room_gain = 0.63
        if room_db > -38.0:
            room_gain = min(room_gain, 10.0 ** ((-42.0 - room_db) / 20.0))
        for f in range(total_frames):
            rf = f % room_frames
            for c in range(ch):
                idx = f * ch + c
                out_pcm[idx] = max(-32767, min(32767, int(round(out_pcm[idx] + room_slice[rf * ch + c] * room_gain))))

    # Crossfade full original ambience (e.g. birds, geese, wind) inside every non-speech gap
    fade_frames = max(1, int(round(fade_sec * sr)))
    for gs, ge in gaps:
        f0 = max(0, int(round(gs * sr)))
        f1 = min(total_frames, int(round(ge * sr)))
        span = f1 - f0
        if span <= 2:
            continue
        eff_fade = min(fade_frames, span // 3)
        for f in range(f0, f1):
            if eff_fade > 0 and f - f0 < eff_fade:
                w = (f - f0) / float(eff_fade)
            elif eff_fade > 0 and f1 - f < eff_fade:
                w = (f1 - f) / float(eff_fade)
            else:
                w = 1.0
            for c in range(ch):
                idx = f * ch + c
                out_pcm[idx] = int(round(out_pcm[idx] * (1.0 - w) + src_pcm[idx] * w))

    _write_pcm16_interleaved(out_wav, out_pcm, sr, ch)
    return {
        "recovered": True,
        "gaps_count": len(gaps),
        "source_gap_db": round(src_gap_db, 2),
        "bgm_gap_db": round(bgm_gap_db, 2),
    }


def _write_credits(proj: Path, dub_cfg: dict[str, Any]) -> Path:
    lines = [
        "VoiceDub Attribution & Credits",
        "==============================",
        f"Source media: {dub_cfg.get('source_media', '')}",
        f"Source language: {dub_cfg.get('source_language', 'unknown')}",
        f"Target language: {dub_cfg.get('target_language', 'unknown')}",
        f"Mode: {dub_cfg.get('mode', 'full-dub')} (separator: {dub_cfg.get('separator', 'voiceover')})",
        "",
        "Disclosure recommendation:",
        "- Dubbed audio generated with AI speech synthesis/cloning via VoiceDub (MIT).",
    ]
    if dub_cfg.get("separator") == "demucs":
        lines.append("- Audio stem separation powered by Demucs (MIT License).")
    credits_path = proj / "CREDITS.txt"
    credits_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return credits_path


def _burn(args: list[str], decode: str) -> str:
    """Retry decoder failures only. Keep the requested encoder and subtitle filter."""
    if decode == "auto":
        try:
            result = run_ffmpeg(["-hwaccel", "auto", "-loglevel", "verbose", *args])
        except HardwareDecodeError:
            pass
        else:
            log = result.stderr or ""
            if "Auto hwaccel disabled" in log:
                return "software"
            match = re.search(r"Using auto hwaccel type (\w+)", log)
            return match.group(1) if match else "auto"
    run_ffmpeg(args)
    return "software"


def run_mix(
    *,
    project_dir: str | Path,
    video_override: str | Path | None = None,
    subtitles: str = "soft",
    profile: str = "balanced",
    codec: str = "hevc",
    decode: str = "auto",
    out_path: str | Path | None = None,
    bgm_gain: float = 0.85,
    keep_original_track: bool = True,
    output_mode: str = "video",
    set_default: bool = False,
) -> dict[str, Any]:
    """Run Stage 6a: duck BGM under dubbed dialogue, normalize to -14 LUFS, and export video or audio track."""
    if output_mode not in ("video", "audio-track", "add-track"):
        raise ValueError(
            f"Invalid output_mode '{output_mode}'. Must be video, audio-track, or add-track."
        )
    proj = Path(project_dir)
    dub_cfg = load_json(proj / "dub.json")
    mode = str(dub_cfg.get("mode") or "full-dub")
    source_dur = float(dub_cfg["source_duration_sec"])
    delivery = {}

    dialogue_wav = proj / "audio" / "dialogue-dub.wav"
    bgm_wav = proj / "audio" / "bgm.wav"
    source_wav = proj / "audio" / "source.wav"
    transcript_json = proj / "transcript.json"
    mix_wav = proj / "audio" / "mix.wav"
    if not dialogue_wav.exists():
        raise FileNotFoundError(f"Missing aligned dialogue track: {dialogue_wav}")
    if not bgm_wav.exists():
        raise FileNotFoundError(f"Missing background audio track: {bgm_wav}")

    ambient_recovery: dict[str, Any] = {"recovered": False}
    effective_bgm_wav = bgm_wav
    effective_bgm_gain = bgm_gain
    if mode != "voiceover" and source_wav.exists() and transcript_json.exists():
        recovered_wav = proj / "audio" / "bgm-recovered.wav"
        ambient_recovery = recover_ambient_bed(
            source_wav, bgm_wav, load_json(transcript_json), recovered_wav
        )
        if ambient_recovery.get("recovered"):
            effective_bgm_wav = recovered_wav
            effective_bgm_gain = 1.0

    target_samples = max(1, int(round(source_dur * 48000)))
    if mode == "voiceover":
        filter_complex = (
            f"[0:a]volume=0.22[bgm_low];"
            f"[1:a]asplit=2[dlg_sc][dlg_mix];"
            f"[bgm_low][dlg_sc]sidechaincompress=threshold=0.02:ratio=6:attack=15:release=300[ducked];"
            f"[ducked][dlg_mix]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
            f"loudnorm=I=-14:TP=-1.0:LRA=11,aresample=48000,asetpts=N/SR/TB,"
            f"apad=whole_len={target_samples},atrim=end_sample={target_samples}[outa]"
        )
    else:
        sc_thresh = "0.04" if ambient_recovery.get("recovered") else "0.03"
        sc_ratio = "2.2" if ambient_recovery.get("recovered") else "3"
        filter_complex = (
            f"[0:a]volume={effective_bgm_gain:.3f}[bgm_adj];"
            f"[1:a]asplit=2[dlg_sc][dlg_mix];"
            f"[bgm_adj][dlg_sc]sidechaincompress=threshold={sc_thresh}:ratio={sc_ratio}:attack=25:release=220[ducked];"
            f"[ducked][dlg_mix]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
            f"loudnorm=I=-14:TP=-1.0:LRA=11,aresample=48000,asetpts=N/SR/TB,"
            f"apad=whole_len={target_samples},atrim=end_sample={target_samples}[outa]"
        )

    run_ffmpeg(
        [
            "-i",
            str(effective_bgm_wav),
            "-i",
            str(dialogue_wav),
            "-filter_complex",
            filter_complex,
            "-map",
            "[outa]",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "48000",
            "-ac",
            "2",
            str(mix_wav),
        ]
    )

    source_video = Path(video_override) if video_override else Path(dub_cfg["source_media"])
    media_info = probe_media(source_video)
    target_srt = proj / "target.srt"
    has_srt = target_srt.exists() and target_srt.read_text(encoding="utf-8").strip() != ""

    tgt_lang = str(dub_cfg.get("target_language") or "en")
    src_lang = str(dub_cfg.get("source_language") or "und")
    tgt_iso3 = _iso3(tgt_lang, "eng")
    src_iso3 = _iso3(src_lang, "und")
    tgt_label = _lang_label(tgt_lang)
    src_label = _lang_label(src_lang)

    include_orig_audio = bool(keep_original_track and media_info["has_audio"])
    effective_subtitles = "none"

    if output_mode == "audio-track" or (output_mode == "video" and not media_info["has_video"]):
        if output_mode == "audio-track":
            target_out = (
                Path(out_path)
                if out_path
                else (proj / f"{source_video.stem}.{tgt_lang}.m4a")
            )
        else:
            target_out = Path(out_path) if out_path else (proj / "out.mp4")
        target_out.parent.mkdir(parents=True, exist_ok=True)
        run_ffmpeg(
            [
                "-i",
                str(mix_wav),
                *_audio_codec_args(target_out),
                "-metadata",
                f"language={tgt_iso3}",
                "-metadata",
                f"title={tgt_label} (Dubbed)",
                "-metadata:s:a:0",
                f"language={tgt_iso3}",
                "-metadata:s:a:0",
                f"title={tgt_label} (Dubbed)",
                str(target_out),
            ]
        )
        audio_tracks_count = 1
    elif output_mode == "add-track":
        if not media_info["has_video"]:
            raise ValueError(
                "output_mode='add-track' requires a video source; use --output-mode audio-track for audio-only media."
            )
        src_ext = source_video.suffix.lower()
        default_ext = src_ext if src_ext in _TRACK_CONTAINERS else ".mkv"
        target_out = (
            Path(out_path)
            if out_path
            else (proj / f"{source_video.stem}-multilang{default_ext}")
        )
        target_out.parent.mkdir(parents=True, exist_ok=True)
        in_place = target_out.resolve() == source_video.resolve()
        write_dest = (
            target_out.with_name(f"{target_out.stem}.__voicedub_tmp__{target_out.suffix}")
            if in_place
            else target_out
        )

        n_existing_a = len(media_info.get("audio_tracks") or [])
        n_existing_s = int(media_info.get("subtitle_count") or 0)
        inputs = ["-i", str(source_video), "-i", str(mix_wav)]
        maps = ["-map", "0:v", "-map", "0:a?", "-map", "1:a:0", "-map", "0:s?"]
        track_codec, track_bitrate = _track_audio_codec(target_out)
        codec_args = [
            "-c:v",
            "copy",
            "-c:a",
            "copy",
            f"-c:a:{n_existing_a}",
            track_codec,
            f"-b:a:{n_existing_a}",
            track_bitrate,
        ]
        meta_args = [
            f"-metadata:s:a:{n_existing_a}",
            f"language={tgt_iso3}",
            f"-metadata:s:a:{n_existing_a}",
            f"title={tgt_label} (Dubbed)",
        ]
        disp_args: list[str] = []
        if set_default:
            for idx in range(n_existing_a):
                disp_args.extend([f"-disposition:a:{idx}", "0"])
            disp_args.extend([f"-disposition:a:{n_existing_a}", "default"])
        else:
            disp_args.extend([f"-disposition:a:{n_existing_a}", "0"])

        if subtitles == "soft" and has_srt:
            inputs.extend(["-i", str(target_srt)])
            maps.extend(["-map", "2:0"])
            sub_codec = _subtitle_codec(target_out)
            sub_args = [
                "-c:s",
                "copy",
                f"-c:s:{n_existing_s}",
                sub_codec,
                f"-metadata:s:s:{n_existing_s}",
                f"language={tgt_iso3}",
                f"-metadata:s:s:{n_existing_s}",
                f"title={tgt_label}",
            ]
            effective_subtitles = "soft"
        else:
            sub_args = ["-c:s", "copy"] if n_existing_s > 0 else []

        mov_args = _movflags(target_out)
        try:
            run_ffmpeg(
                [
                    *inputs,
                    *maps,
                    *codec_args,
                    *meta_args,
                    *disp_args,
                    *sub_args,
                    *mov_args,
                    str(write_dest),
                ]
            )
            if in_place:
                os.replace(write_dest, target_out)
        except Exception:
            if in_place:
                write_dest.unlink(missing_ok=True)
            raise
        audio_tracks_count = n_existing_a + 1
    else:
        target_out = Path(out_path) if out_path else (proj / "out.mp4")
        target_out.parent.mkdir(parents=True, exist_ok=True)
        track_codec, track_bitrate = _track_audio_codec(target_out)
        inputs = ["-i", str(source_video), "-i", str(mix_wav)]
        maps = ["-map", "0:v:0", "-map", "1:a:0"]
        audio_meta = [
            "-disposition:a:0",
            "default",
            "-metadata:s:a:0",
            f"language={tgt_iso3}",
            "-metadata:s:a:0",
            f"title={tgt_label} (Dubbed)",
        ]
        audio_tracks_count = 1
        if include_orig_audio:
            maps.extend(["-map", "0:a:0"])
            audio_meta.extend(
                [
                    "-disposition:a:1",
                    "0",
                    "-metadata:s:a:1",
                    f"language={src_iso3}",
                    "-metadata:s:a:1",
                    f"title={src_label} (Original)",
                ]
            )
            audio_tracks_count = 2

        if subtitles == "hard" and has_srt:
            encoding = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18"]
            if target_out.suffix.lower() in (".mp4", ".mov", ".m4v"):
                video = media_info["video"]
                fps = video.get("r_frame_rate") or "30"
                size = (video["width"], video["height"])
                encoding, rate = choose_video_args(size, "30" if fps == "0/0" else fps, profile, codec,
                                                   ten_bit="10" in (video.get("pix_fmt") or ""))
                delivery = {"profile": profile, "target_mbps": rate, "encoder": encoding[1],
                            "estimated_mb": estimate_mb(source_dur, rate, int(track_bitrate.rstrip("k")) * audio_tracks_count)}
            video_args = ["-vf", f"subtitles={ffmpeg_filter_path(target_srt)}", *encoding]
            sub_args = []
            effective_subtitles = "hard"
        elif subtitles == "soft" and has_srt:
            inputs.extend(["-i", str(target_srt)])
            maps.extend(["-map", "2:0"])
            video_args = ["-c:v", "copy"]
            sub_args = [
                "-c:s",
                _subtitle_codec(target_out),
                "-metadata:s:s:0",
                f"language={tgt_iso3}",
                "-metadata:s:s:0",
                f"title={tgt_label}",
            ]
            effective_subtitles = "soft"
        else:
            video_args = ["-c:v", "copy"]
            sub_args = []

        mux_args = [
            *inputs, *maps, *video_args, "-c:a", track_codec, "-b:a", track_bitrate,
            *audio_meta, *sub_args, *_movflags(target_out), str(target_out),
        ]
        if effective_subtitles == "hard":
            decoder = _burn(mux_args, decode)
            if delivery:
                delivery["decode"] = decoder
        else:
            run_ffmpeg(mux_args)

    loudness = measure_loudness(mix_wav)
    credits_path = _write_credits(proj, dub_cfg)

    dub_cfg["last_mix_output"] = str(target_out.resolve())
    dub_cfg["last_mix_mode"] = output_mode
    save_json(proj / "dub.json", dub_cfg)

    return {
        **({"delivery": delivery} if delivery else {}),
        "output_mode": output_mode,
        "mix_wav": str(mix_wav),
        "out_path": str(target_out),
        "out_video": str(target_out),
        "language": tgt_lang,
        "language_iso3": tgt_iso3,
        "credits": str(credits_path),
        "loudness": loudness,
        "subtitles": effective_subtitles,
        "audio_tracks": audio_tracks_count,
        "ambient_recovery": ambient_recovery,
    }
