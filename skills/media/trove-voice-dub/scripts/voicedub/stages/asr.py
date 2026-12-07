"""Stage 2: ASR transcription, utterance merging, and paired (ref_audio, ref_text) extraction."""

from __future__ import annotations

import json
from pathlib import Path
from statistics import median
from typing import Any

from ..audio_utils import (
    active_spans,
    convert_to_wav,
    read_wav_mono,
    slice_rms_dbfs,
    write_srt,
    write_wav,
)
from ..hardware import detect_hardware
from ..runners import run_isolated_python, uv_available
from ..schemas import estimate_char_budget, estimate_char_goal, load_json, save_json


TERMINAL_PUNCTUATION = (".", "!", "?", "。", "！", "？", "…")
CLAUSE_PUNCTUATION = (",", ";", ":", "—", "，", "；", "：")
_CLOSING_PUNCT_STRIP = "\"'\\')]}»”’"
_ABBREV_WORDS = {
    "mr.", "mrs.", "ms.", "dr.", "st.", "jr.", "sr.", "vs.", "etc.", "u.s.", "u.k.", "e.u."
}
_SPLIT_CONJUNCTIONS = {"and", "but", "so", "because", "while", "or"}

_MLX_WHISPER_WORKER_CODE = """
import json, sys
from pathlib import Path
import mlx_whisper

in_path, out_path = sys.argv[1], sys.argv[2]
cfg = json.loads(Path(in_path).read_text(encoding="utf-8"))
kwargs = {"path_or_hf_repo": cfg["repo"], "word_timestamps": True}
if cfg.get("language"):
    kwargs["language"] = cfg["language"]
result = mlx_whisper.transcribe(cfg["audio_16k"], **kwargs)
detected_lang = str(result.get("language") or cfg.get("language") or "en")
segments = []
for seg in result.get("segments", []):
    text = str(seg.get("text") or "").strip()
    if not text:
        continue
    words = [
        {
            "word": str(w.get("word", "")).strip(),
            "start": round(float(w["start"]), 3),
            "end": round(float(w["end"]), 3),
        }
        for w in seg.get("words", [])
        if "start" in w and "end" in w
    ]
    segments.append({
        "start": round(float(seg["start"]), 3),
        "end": round(float(seg["end"]), 3),
        "text": text,
        "words": words,
    })
Path(out_path).write_text(json.dumps({"language": detected_lang, "segments": segments}, ensure_ascii=False), encoding="utf-8")
"""

_FASTER_WHISPER_WORKER_CODE = """
import json, sys
from pathlib import Path
from faster_whisper import WhisperModel

in_path, out_path = sys.argv[1], sys.argv[2]
cfg = json.loads(Path(in_path).read_text(encoding="utf-8"))
wm = WhisperModel(cfg["model"], device=cfg["device"], compute_type=cfg["compute_type"])
segs_iter, info = wm.transcribe(cfg["audio_16k"], language=cfg.get("language"), word_timestamps=True)
detected_lang = str(getattr(info, "language", None) or cfg.get("language") or "en")
segments = []
for seg in segs_iter:
    text = str(seg.text or "").strip()
    if not text:
        continue
    words = [
        {"word": str(w.word).strip(), "start": round(float(w.start), 3), "end": round(float(w.end), 3)}
        for w in (seg.words or [])
    ]
    segments.append({
        "start": round(float(seg.start), 3),
        "end": round(float(seg.end), 3),
        "text": text,
        "words": words,
    })
Path(out_path).write_text(json.dumps({"language": detected_lang, "segments": segments}, ensure_ascii=False), encoding="utf-8")
"""


def _assign_speaker(start: float, end: float, turns: list[dict[str, Any]]) -> str:
    if not turns:
        return "SPEAKER_00"
    best_spk = turns[0]["speaker"]
    best_overlap = -1.0
    mid = 0.5 * (start + end)
    best_dist = float("inf")
    for t in turns:
        ov = min(end, float(t["end"])) - max(start, float(t["start"]))
        if ov > best_overlap:
            best_overlap = ov
            best_spk = t["speaker"]
        t_mid = 0.5 * (float(t["start"]) + float(t["end"]))
        dist = abs(mid - t_mid)
        if best_overlap <= 0 and dist < best_dist:
            best_dist = dist
            best_spk = t["speaker"]
    return best_spk


def _join_texts(a: str, b: str) -> str:
    a = a.strip()
    b = b.strip()
    if not a:
        return b
    if not b:
        return a
    # Avoid inserting spaces inside CJK text
    if ord(a[-1]) > 0x2E80 and ord(b[0]) > 0x2E80:
        return a + b
    return f"{a} {b}"


def split_segment_on_long_pauses(
    seg: dict[str, Any], *, pause_threshold_sec: float = 0.75
) -> list[dict[str, Any]]:
    """Split a raw ASR segment at internal word gaps >= `pause_threshold_sec`."""
    words = [w for w in (seg.get("words") or []) if "start" in w and "end" in w]
    if len(words) < 2:
        return [seg]

    groups: list[list[dict[str, Any]]] = [[words[0]]]
    for cur in words[1:]:
        prev = groups[-1][-1]
        gap = float(cur["start"]) - float(prev["end"])
        if gap >= pause_threshold_sec:
            groups.append([cur])
        else:
            groups[-1].append(cur)

    if len(groups) == 1:
        return [seg]

    out: list[dict[str, Any]] = []
    for grp in groups:
        text = ""
        for w in grp:
            tok = str(w.get("word") or "").strip()
            if tok:
                text = _join_texts(text, tok)
        if not text:
            continue
        out.append(
            {
                "speaker": seg.get("speaker"),
                "start": round(float(grp[0]["start"]), 3),
                "end": round(float(grp[-1]["end"]), 3),
                "text": text,
                "words": grp,
            }
        )
    return out or [seg]


def _ends_sentence_word(word: str) -> bool:
    cleaned = word.strip().rstrip(_CLOSING_PUNCT_STRIP)
    if not cleaned or not cleaned.endswith(TERMINAL_PUNCTUATION):
        return False
    lower = cleaned.lower()
    if lower in _ABBREV_WORDS:
        return False
    if len(cleaned) == 2 and cleaned[1] == "." and cleaned[0].isalpha():
        return False
    return True


def _ends_clause_word(word: str) -> bool:
    cleaned = word.strip().rstrip(_CLOSING_PUNCT_STRIP)
    return bool(cleaned) and cleaned.endswith(CLAUSE_PUNCTUATION)


def _has_complete_word_timestamps(raw_segments: list[dict[str, Any]]) -> bool:
    non_empty = [s for s in raw_segments if str(s.get("text") or "").strip()]
    if not non_empty:
        return False
    for seg in non_empty:
        text = str(seg.get("text") or "").strip()
        words = [
            w for w in (seg.get("words") or [])
            if "start" in w and "end" in w and str(w.get("word") or "").strip()
        ]
        if not words:
            return False
        if " " in text:
            if len(words) < max(1, len(text.split()) - 1):
                return False
        else:
            joined_len = sum(len(str(w.get("word") or "").strip()) for w in words)
            if joined_len < 0.75 * len(text):
                return False
    return True


def _words_to_segment(words: list[dict[str, Any]], speaker: str) -> dict[str, Any]:
    text = ""
    clean_words: list[dict[str, Any]] = []
    for w in words:
        tok = str(w.get("word") or "").strip()
        if not tok:
            continue
        text = _join_texts(text, tok)
        clean_words.append(
            {
                "word": tok,
                "start": round(float(w["start"]), 3),
                "end": round(float(w["end"]), 3),
            }
        )
    return {
        "speaker": speaker,
        "start": round(float(clean_words[0]["start"]), 3),
        "end": round(float(clean_words[-1]["end"]), 3),
        "text": text,
        "words": clean_words,
    }


def _split_long_sentence_words(
    words: list[dict[str, Any]], max_single_sentence_sec: float = 12.0
) -> list[list[dict[str, Any]]]:
    if len(words) < 4:
        return [words]
    t0 = float(words[0]["start"])
    t1 = float(words[-1]["end"])
    if (t1 - t0) <= max_single_sentence_sec:
        return [words]

    mid_t = 0.5 * (t0 + t1)
    valid_idxs = [
        idx
        for idx in range(1, len(words) - 2)
        if (float(words[idx]["end"]) - t0) >= 2.0
        and (t1 - float(words[idx + 1]["start"])) >= 2.0
    ]
    if not valid_idxs:
        valid_idxs = list(range(1, len(words) - 1))

    split_idx: int | None = None
    # 1) Largest internal gap >= 0.25s
    best_gap = 0.249
    for idx in valid_idxs:
        gap = float(words[idx + 1]["start"]) - float(words[idx]["end"])
        if gap > best_gap:
            best_gap = gap
            split_idx = idx

    # 2) Clause punctuation closest to midpoint
    if split_idx is None:
        clause_idxs = [idx for idx in valid_idxs if _ends_clause_word(str(words[idx]["word"]))]
        if clause_idxs:
            split_idx = min(clause_idxs, key=lambda i: abs(float(words[i]["end"]) - mid_t))

    # 3) Conjunction (split before conjunction -> cut after idx) closest to midpoint
    if split_idx is None:
        conj_idxs = [
            idx
            for idx in valid_idxs
            if str(words[idx + 1]["word"]).strip().strip(",.;:!?\"'").lower() in _SPLIT_CONJUNCTIONS
        ]
        if conj_idxs:
            split_idx = min(conj_idxs, key=lambda i: abs(float(words[i]["end"]) - mid_t))

    # 4) Fallback: closest to midpoint
    if split_idx is None:
        split_idx = min(valid_idxs, key=lambda i: abs(float(words[i]["end"]) - mid_t))

    left = words[: split_idx + 1]
    right = words[split_idx + 1 :]
    return _split_long_sentence_words(left, max_single_sentence_sec) + _split_long_sentence_words(
        right, max_single_sentence_sec
    )


def resegment_by_sentences(
    raw_segments: list[dict[str, Any]],
    turns: list[dict[str, Any]],
    *,
    max_utterance_sec: float = 10.0,
    max_single_sentence_sec: float = 12.0,
    pause_split_sec: float = 0.50,
    long_pause_split_sec: float = 0.75,
    min_coalesce_sec: float = 2.2,
) -> list[dict[str, Any]]:
    """Re-segment word timestamps on true sentence boundaries without mid-sentence cuts."""
    ordered = sorted(raw_segments, key=lambda s: (float(s["start"]), float(s["end"])))
    flat_words: list[tuple[str, dict[str, Any]]] = []
    for seg in ordered:
        seg_spk = seg.get("speaker")
        for w in seg.get("words") or []:
            tok = str(w.get("word") or "").strip()
            if not tok or "start" not in w or "end" not in w:
                continue
            ws = float(w["start"])
            we = float(w["end"])
            spk = str(seg_spk or _assign_speaker(ws, we, turns))
            flat_words.append((spk, {"word": tok, "start": ws, "end": we}))

    if not flat_words:
        return []

    atomic_groups: list[tuple[str, list[dict[str, Any]]]] = [
        (flat_words[0][0], [flat_words[0][1]])
    ]
    for spk, cur_w in flat_words[1:]:
        prev_spk, prev_list = atomic_groups[-1]
        prev_w = prev_list[-1]
        gap = float(cur_w["start"]) - float(prev_w["end"])
        if (
            spk != prev_spk
            or gap >= long_pause_split_sec
            or _ends_sentence_word(str(prev_w["word"]))
        ):
            atomic_groups.append((spk, [cur_w]))
        else:
            prev_list.append(cur_w)

    split_segments: list[dict[str, Any]] = []
    for spk, grp in atomic_groups:
        for chunk in _split_long_sentence_words(grp, max_single_sentence_sec):
            if chunk:
                split_segments.append(_words_to_segment(chunk, spk))

    max_coalesced_sec = min(8.5, max_utterance_sec)
    coalesced: list[dict[str, Any]] = []
    for seg in split_segments:
        if not coalesced:
            coalesced.append(seg)
            continue
        prev = coalesced[-1]
        prev_dur = float(prev["end"]) - float(prev["start"])
        cur_dur = float(seg["end"]) - float(seg["start"])
        gap = float(seg["start"]) - float(prev["end"])
        combined_dur = float(seg["end"]) - float(prev["start"])
        can_coalesce = (
            prev["speaker"] == seg["speaker"]
            and gap < pause_split_sec
            and combined_dur <= max_coalesced_sec
            and (prev_dur < min_coalesce_sec or cur_dur < min_coalesce_sec)
        )
        if can_coalesce:
            prev["end"] = max(float(prev["end"]), float(seg["end"]))
            prev["text"] = _join_texts(prev["text"], seg["text"])
            prev["words"] = list(prev["words"]) + list(seg["words"])
        else:
            coalesced.append(seg)
    return coalesced


def merge_utterances(
    raw_segments: list[dict[str, Any]],
    turns: list[dict[str, Any]],
    *,
    max_utterance_sec: float = 10.0,
    pause_split_sec: float = 0.50,
    long_pause_split_sec: float = 0.75,
) -> list[dict[str, Any]]:
    """Re-segment word timestamps by sentence when available, else merge segment chunks."""
    if not raw_segments:
        return []

    if _has_complete_word_timestamps(raw_segments):
        return resegment_by_sentences(
            raw_segments,
            turns,
            max_utterance_sec=max_utterance_sec,
            pause_split_sec=pause_split_sec,
            long_pause_split_sec=long_pause_split_sec,
        )

    expanded: list[dict[str, Any]] = []
    for seg in raw_segments:
        expanded.extend(
            split_segment_on_long_pauses(seg, pause_threshold_sec=long_pause_split_sec)
        )

    ordered = sorted(expanded, key=lambda s: (float(s["start"]), float(s["end"])))
    merged: list[dict[str, Any]] = []

    for seg in ordered:
        start = round(float(seg["start"]), 3)
        end = round(float(seg["end"]), 3)
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        speaker = str(seg.get("speaker") or _assign_speaker(start, end, turns))
        words = list(seg.get("words") or [])

        if not merged:
            merged.append(
                {"speaker": speaker, "start": start, "end": end, "text": text, "words": words}
            )
            continue

        prev = merged[-1]
        gap = start - float(prev["end"])
        combined_dur = end - float(prev["start"])
        prev_ends_sentence = prev["text"].rstrip().endswith(TERMINAL_PUNCTUATION)

        can_merge = (
            prev["speaker"] == speaker
            and not prev_ends_sentence
            and gap < pause_split_sec
            and combined_dur <= max_utterance_sec
        )
        if can_merge:
            prev["end"] = max(float(prev["end"]), end)
            prev["text"] = _join_texts(prev["text"], text)
            prev["words"] = list(prev["words"]) + words
        else:
            merged.append(
                {"speaker": speaker, "start": start, "end": end, "text": text, "words": words}
            )
    return merged


def extract_paired_speaker_refs(
    vocals_wav: Path,
    merged_segments: list[dict[str, Any]],
    speakers_manifest: dict[str, Any],
    refs_dir: Path,
    *,
    ideal_min_sec: float = 3.0,
    ideal_max_sec: float = 10.0,
) -> dict[str, dict[str, str]]:
    """Extract clean 24 kHz mono (ref_audio, ref_text) per speaker from best ASR utterance(s)."""
    refs_dir.mkdir(parents=True, exist_ok=True)
    mono_tmp = refs_dir / "_vocals_24k_mono.wav"
    convert_to_wav(vocals_wav, mono_tmp, sample_rate=24000, channels=1)
    sr, samples = read_wav_mono(mono_tmp)
    mono_tmp.unlink(missing_ok=True)

    by_speaker: dict[str, list[dict[str, Any]]] = {}
    for seg in merged_segments:
        by_speaker.setdefault(str(seg["speaker"]), []).append(seg)

    existing_speakers = {s["id"]: s for s in speakers_manifest.get("speakers", [])}
    casting_updates: dict[str, dict[str, str]] = {}

    for spk in sorted(set(existing_speakers) | set(by_speaker)):
        segs = by_speaker.get(spk, [])
        if not segs:
            if spk in existing_speakers:
                casting_updates[spk] = {
                    "ref_audio": existing_speakers[spk]["ref_audio"],
                    "ref_text": str(existing_speakers[spk].get("ref_text") or ""),
                }
            continue

        # Score candidate windows:
        # 1) Prefer a clean single utterance in [ideal_min_sec, ideal_max_sec]
        best_slice: tuple[float, float, str] | None = None
        best_score = float("inf")
        for s in segs:
            dur = float(s["end"]) - float(s["start"])
            if ideal_min_sec <= dur <= ideal_max_sec:
                score = abs(dur - 6.5)
                if score < best_score:
                    best_score = score
                    best_slice = (float(s["start"]), float(s["end"]), str(s["text"]))

        # 2) Otherwise pair two closely-spaced same-speaker utterances (gap <= 0.8s)
        if best_slice is None:
            for idx in range(len(segs) - 1):
                s_a, s_b = segs[idx], segs[idx + 1]
                gap = float(s_b["start"]) - float(s_a["end"])
                pair_dur = float(s_b["end"]) - float(s_a["start"])
                if gap <= 0.8 and ideal_min_sec <= pair_dur <= ideal_max_sec:
                    score = abs(pair_dur - 6.5)
                    if score < best_score:
                        best_score = score
                        best_slice = (
                            float(s_a["start"]),
                            float(s_b["end"]),
                            _join_texts(str(s_a["text"]), str(s_b["text"])),
                        )

        if best_slice is None:
            # Fallback: pick longest single segment (clamped to ideal_max_sec)
            longest = max(segs, key=lambda x: float(x["end"]) - float(x["start"]))
            s0 = float(longest["start"])
            s1 = min(float(longest["end"]), s0 + ideal_max_sec)
            best_slice = (s0, s1, str(longest["text"]))

        s0, s1, ref_text = best_slice
        i0 = max(0, int(round(s0 * sr)))
        i1 = min(len(samples), int(round(s1 * sr)))
        clip = samples[i0:i1]
        ref_rel = f"refs/{spk}.wav"
        write_wav(refs_dir / f"{spk}.wav", clip, sample_rate=sr, channels=1)

        dur_sec = round(len(clip) / float(sr), 3)
        if spk in existing_speakers:
            existing_speakers[spk]["ref_audio"] = ref_rel
            existing_speakers[spk]["ref_text"] = ref_text
            existing_speakers[spk]["ref_duration_sec"] = dur_sec
        else:
            existing_speakers[spk] = {
                "id": spk,
                "ref_audio": ref_rel,
                "ref_text": ref_text,
                "ref_duration_sec": dur_sec,
                "speech_sec": sum(float(x["end"]) - float(x["start"]) for x in segs),
                "turn_count": len(segs),
                "voice_hint": "neutral",
                "turns": [{"speaker": spk, "start": x["start"], "end": x["end"]} for x in segs],
            }
        casting_updates[spk] = {"ref_audio": ref_rel, "ref_text": ref_text}

    speakers_manifest["speakers"] = [existing_speakers[k] for k in sorted(existing_speakers)]
    return casting_updates


def extract_internal_pauses(
    words: list[dict[str, Any]], *, min_pause_sec: float = 0.35
) -> list[dict[str, Any]]:
    """Detect internal word-to-word pauses (>= min_pause_sec) from word timestamps."""
    pauses: list[dict[str, Any]] = []
    for idx in range(len(words) - 1):
        cur = words[idx]
        nxt = words[idx + 1]
        if "end" not in cur or "start" not in nxt:
            continue
        gap = float(nxt["start"]) - float(cur["end"])
        if gap >= min_pause_sec:
            pauses.append(
                {
                    "after_word": str(cur.get("word") or "").strip(),
                    "at_sec": round(float(cur["end"]), 3),
                    "duration_sec": round(gap, 3),
                }
            )
    return pauses


def extract_segment_prosody(
    vocals_wav: Path, segments: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Compute per-segment energy (dBFS), speaker-relative energy tag, and speaking rate."""
    sr, samples = read_wav_mono(vocals_wav)
    raw_by_id: dict[str, tuple[str, float, float]] = {}
    energies_by_speaker: dict[str, list[float]] = {}

    for seg in segments:
        sid = seg["id"]
        spk = str(seg["speaker"])
        start = float(seg["start"])
        end = float(seg["end"])
        dur = max(0.2, end - start)
        energy_db = slice_rms_dbfs(samples, sr, start, end)
        text = str(seg.get("text") or seg.get("source_text") or "").strip()
        cps = len(text) / dur
        raw_by_id[sid] = (spk, energy_db, cps)
        if energy_db > -80.0:
            energies_by_speaker.setdefault(spk, []).append(energy_db)

    medians: dict[str, float] = {
        spk: median(vals) if vals else -24.0 for spk, vals in energies_by_speaker.items()
    }
    prosody: dict[str, dict[str, Any]] = {}
    for sid, (spk, energy_db, cps) in raw_by_id.items():
        med = medians.get(spk, -24.0)
        rel_db = round(energy_db - med, 2) if energy_db > -80.0 else 0.0
        if rel_db <= -2.5:
            tag = "soft"
        elif rel_db >= 2.5:
            tag = "emphatic"
        else:
            tag = "normal"
        prosody[sid] = {
            "energy_db": round(energy_db, 2),
            "energy_rel_db": rel_db,
            "energy_tag": tag,
            "source_cps": round(cps, 2),
        }
    return prosody


def extract_segment_refs(
    vocals_wav: Path,
    segments: list[dict[str, Any]],
    refs_dir: Path,
    *,
    min_sec: float = 2.5,
    max_sec: float = 12.0,
    min_dbfs: float = -42.0,
) -> dict[str, dict[str, Any]]:
    """Slice 24 kHz mono per-segment emotion/tone reference clips and mark eligibility."""
    refs_dir.mkdir(parents=True, exist_ok=True)
    mono_tmp = refs_dir / "_seg_vocals_24k.wav"
    convert_to_wav(vocals_wav, mono_tmp, sample_rate=24000, channels=1)
    sr, samples = read_wav_mono(mono_tmp)
    mono_tmp.unlink(missing_ok=True)

    refs_out: dict[str, dict[str, Any]] = {}
    for seg in segments:
        sid = seg["id"]
        start = float(seg["start"])
        end = float(seg["end"])
        text = str(seg.get("text") or "").strip()
        dur = max(0.0, end - start)
        energy_db = slice_rms_dbfs(samples, sr, start, end)
        eligible = (min_sec <= dur <= max_sec) and (energy_db > min_dbfs) and bool(text)

        i0 = max(0, int(round(start * sr)))
        i1 = min(len(samples), int(round(end * sr)))
        clip = samples[i0:i1]
        ref_rel = f"refs/{sid}.wav"
        write_wav(refs_dir / f"{sid}.wav", clip, sample_rate=sr, channels=1)

        refs_out[sid] = {
            "audio": ref_rel,
            "text": text,
            "duration_sec": round(len(clip) / float(sr), 3),
            "energy_db": round(energy_db, 2),
            "eligible": bool(eligible),
        }
    return refs_out


def annotate_speech_islands(project_dir: str | Path) -> dict[str, Any]:
    """Measure each segment's real speaking time and pause layout from `vocals.wav`."""
    proj = Path(project_dir)
    vocals_wav = proj / "audio" / "vocals.wav"
    if not vocals_wav.exists():
        return {"annotated": 0}
    dub_cfg = load_json(proj / "dub.json")
    target_lang = str(dub_cfg.get("target_language") or "en")
    sr, samples = read_wav_mono(vocals_wav)

    annotated = 0
    for name in ("transcript.json", "translation.json"):
        path = proj / name
        if not path.exists():
            continue
        doc = load_json(path)
        for seg in doc.get("segments", []):
            islands = active_spans(samples, sr, float(seg["start"]), float(seg["end"]))
            speech = round(sum(b - a for a, b in islands), 3)
            seg["source_islands"] = [[a, b] for a, b in islands]
            seg["speech_sec"] = speech
            seg["target_char_goal"] = estimate_char_goal(speech, target_lang)
            annotated += 1
        save_json(path, doc)
    return {"annotated": annotated}


MLX_WHISPER_REPOS: dict[str, str] = {
    "tiny": "mlx-community/whisper-tiny-mlx",
    "base": "mlx-community/whisper-base-mlx",
    "small": "mlx-community/whisper-small-mlx",
    "medium": "mlx-community/whisper-medium-mlx",
    "large-v3": "mlx-community/whisper-large-v3-mlx",
    "large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
}


def _resolve_mlx_whisper_repo(model: str) -> str:
    if "/" in model:
        return model
    return MLX_WHISPER_REPOS.get(model, f"mlx-community/whisper-{model}-mlx")


def _transcribe_mlx_whisper(
    audio_16k: Path, model: str, language: str | None, hw: dict[str, Any]
) -> tuple[str, list[dict[str, Any]]]:
    repo = _resolve_mlx_whisper_repo(model)
    if hw["backends"].get("mlx_whisper"):
        import mlx_whisper  # type: ignore

        kwargs: dict[str, Any] = {"path_or_hf_repo": repo, "word_timestamps": True}
        if language:
            kwargs["language"] = language
        result = mlx_whisper.transcribe(str(audio_16k), **kwargs)
        detected_lang = str(result.get("language") or language or "en")
        segments: list[dict[str, Any]] = []
        for seg in result.get("segments", []):
            text = str(seg.get("text") or "").strip()
            if not text:
                continue
            words = [
                {
                    "word": str(w.get("word", "")).strip(),
                    "start": round(float(w["start"]), 3),
                    "end": round(float(w["end"]), 3),
                }
                for w in seg.get("words", [])
                if "start" in w and "end" in w
            ]
            segments.append(
                {
                    "start": round(float(seg["start"]), 3),
                    "end": round(float(seg["end"]), 3),
                    "text": text,
                    "words": words,
                }
            )
        return detected_lang, segments

    res = run_isolated_python(
        "mlx-whisper",
        _MLX_WHISPER_WORKER_CODE,
        payload={"audio_16k": str(audio_16k), "repo": repo, "language": language},
    )
    return str(res["language"]), list(res["segments"])


def _transcribe_faster_whisper(
    audio_16k: Path, model: str, language: str | None, hw: dict[str, Any]
) -> tuple[str, list[dict[str, Any]]]:
    device = "cuda" if hw.get("cuda_available") else "cpu"
    compute_type = "float16" if device == "cuda" else "int8"

    if hw["backends"].get("faster_whisper"):
        from faster_whisper import WhisperModel  # type: ignore

        wm = WhisperModel(model, device=device, compute_type=compute_type)
        segs_iter, info = wm.transcribe(str(audio_16k), language=language, word_timestamps=True)
        detected_lang = str(getattr(info, "language", None) or language or "en")
        segments: list[dict[str, Any]] = []
        for seg in segs_iter:
            text = str(seg.text or "").strip()
            if not text:
                continue
            words = [
                {
                    "word": str(w.word).strip(),
                    "start": round(float(w.start), 3),
                    "end": round(float(w.end), 3),
                }
                for w in (seg.words or [])
            ]
            segments.append(
                {
                    "start": round(float(seg.start), 3),
                    "end": round(float(seg.end), 3),
                    "text": text,
                    "words": words,
                }
            )
        return detected_lang, segments

    res = run_isolated_python(
        "faster-whisper",
        _FASTER_WHISPER_WORKER_CODE,
        payload={
            "audio_16k": str(audio_16k),
            "model": model,
            "language": language,
            "device": device,
            "compute_type": compute_type,
        },
    )
    return str(res["language"]), list(res["segments"])


def _transcribe_mock(
    speakers_manifest: dict[str, Any],
    duration_sec: float,
    language: str | None,
    mock_transcript: str | Path | None,
) -> tuple[str, list[dict[str, Any]]]:
    if mock_transcript:
        data = load_json(mock_transcript)
        return str(data.get("language") or language or "en"), list(data.get("segments", []))

    turns = speakers_manifest.get("turns", [])
    if not turns:
        turns = [{"speaker": "SPEAKER_00", "start": 0.2, "end": max(1.0, duration_sec - 0.2)}]
    segments: list[dict[str, Any]] = []
    for idx, t in enumerate(turns, start=1):
        start = round(float(t["start"]), 3)
        end = round(float(t["end"]), 3)
        text = f"Sample line {idx} from {t['speaker']}."
        segments.append(
            {
                "start": start,
                "end": end,
                "speaker": t["speaker"],
                "text": text,
                "words": [{"word": text, "start": start, "end": end}],
            }
        )
    return str(language or "en"), segments


def run_asr(
    *,
    project_dir: str | Path,
    backend: str = "auto",
    model: str = "large-v3-turbo",
    language: str | None = None,
    mock_transcript: str | Path | None = None,
    merge_segments: bool = True,
) -> dict[str, Any]:
    """Run Stage 2: transcribe vocals, merge sentences, and extract paired speaker refs."""
    proj = Path(project_dir)
    dub_cfg = load_json(proj / "dub.json")
    speakers_manifest = load_json(proj / "speakers.json")
    hw = detect_hardware()
    backends = hw["backends"]

    vocals_wav = proj / "audio" / "vocals.wav"
    vocals_16k = proj / "audio" / "vocals-16k.wav"
    # prepare rewrites vocals.wav on every run; rebuild the cache when it is older.
    if not vocals_16k.exists() or vocals_16k.stat().st_mtime_ns < vocals_wav.stat().st_mtime_ns:
        convert_to_wav(vocals_wav, vocals_16k, sample_rate=16000, channels=1)

    chosen = backend
    if chosen == "auto":
        if hw.get("is_apple_silicon") and (backends.get("mlx_whisper") or uv_available()):
            chosen = "mlx-whisper"
        elif backends.get("faster_whisper") or uv_available():
            chosen = "faster-whisper"
        else:
            raise RuntimeError(
                "No ASR backend available and 'uv' was not found. Pass --backend mock for offline testing."
            )

    src_lang = language or dub_cfg.get("source_language")
    if chosen == "mlx-whisper":
        detected_lang, raw_segs = _transcribe_mlx_whisper(vocals_16k, model, src_lang, hw)
    elif chosen == "faster-whisper":
        detected_lang, raw_segs = _transcribe_faster_whisper(vocals_16k, model, src_lang, hw)
    elif chosen == "mock":
        detected_lang, raw_segs = _transcribe_mock(
            speakers_manifest, float(dub_cfg["source_duration_sec"]), src_lang, mock_transcript
        )
    else:
        raise ValueError(f"Unknown ASR backend: {chosen}")

    turns = speakers_manifest.get("turns", [])
    if merge_segments:
        grouped = merge_utterances(raw_segs, turns)
    else:
        grouped = [
            {
                "speaker": str(s.get("speaker") or _assign_speaker(float(s["start"]), float(s["end"]), turns)),
                "start": round(float(s["start"]), 3),
                "end": round(float(s["end"]), 3),
                "text": str(s["text"]).strip(),
                "words": list(s.get("words") or []),
            }
            for s in raw_segs
            if str(s.get("text") or "").strip()
        ]

    target_lang = str(dub_cfg.get("target_language") or "en")
    max_tempo = float(dub_cfg.get("max_tempo", 1.25))

    transcript_segments: list[dict[str, Any]] = []
    translation_segments: list[dict[str, Any]] = []
    for idx, seg in enumerate(grouped, start=1):
        seg_id = f"seg_{idx:03d}"
        start = round(float(seg["start"]), 3)
        end = round(float(seg["end"]), 3)
        slot_sec = round(max(0.2, end - start), 3)
        speaker = str(seg["speaker"])
        text = str(seg["text"]).strip()

        transcript_segments.append(
            {
                "id": seg_id,
                "speaker": speaker,
                "start": start,
                "end": end,
                "slot_sec": slot_sec,
                "text": text,
                "words": seg.get("words", []),
                "internal_pauses": extract_internal_pauses(seg.get("words", [])),
            }
        )
        translation_segments.append(
            {
                "id": seg_id,
                "speaker": speaker,
                "start": start,
                "end": end,
                "slot_sec": slot_sec,
                "source_text": text,
                "target_text": "",
                "target_char_budget": estimate_char_budget(slot_sec, target_lang, max_tempo),
                "internal_pauses": transcript_segments[-1]["internal_pauses"],
            }
        )

    casting_updates = extract_paired_speaker_refs(
        vocals_wav, transcript_segments, speakers_manifest, proj / "refs"
    )
    prosody_by_id = extract_segment_prosody(vocals_wav, transcript_segments)
    seg_refs_by_id = extract_segment_refs(vocals_wav, transcript_segments, proj / "refs")
    for t_seg, tr_seg in zip(transcript_segments, translation_segments):
        sid = t_seg["id"]
        t_seg["prosody"] = prosody_by_id[sid]
        t_seg["segment_ref"] = seg_refs_by_id[sid]
        tr_seg["prosody"] = prosody_by_id[sid]
        tr_seg["segment_ref"] = seg_refs_by_id[sid]

    save_json(proj / "speakers.json", speakers_manifest)

    transcript_doc = {
        "backend": chosen,
        "model": model,
        "language": detected_lang,
        "duration_sec": dub_cfg["source_duration_sec"],
        "segments": transcript_segments,
    }
    save_json(proj / "transcript.json", transcript_doc)
    write_srt(transcript_segments, proj / "source.srt", text_key="text")

    dub_cfg["source_language"] = detected_lang
    save_json(proj / "dub.json", dub_cfg)

    speaker_casting = {
        spk_id: {
            "ref_audio": info["ref_audio"],
            "ref_text": info["ref_text"],
            "voice_override": None,
            "notes": "",
        }
        for spk_id, info in casting_updates.items()
    }
    translation_skeleton = {
        "source_language": detected_lang,
        "target_language": target_lang,
        "glossary": {},
        "speaker_casting": speaker_casting,
        "segments": translation_segments,
    }
    translation_path = proj / "translation.json"
    if not translation_path.exists():
        save_json(translation_path, translation_skeleton)
    annotate_speech_islands(proj)

    return {
        "backend": chosen,
        "language": detected_lang,
        "raw_segments_count": len(raw_segs),
        "segments_count": len(transcript_segments),
        "transcript_path": str(proj / "transcript.json"),
        "translation_path": str(translation_path),
    }
