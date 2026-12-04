"""Stage 1: Audio extraction, stem separation, VAD/diarization, and speaker ref extraction."""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from ..audio_utils import convert_to_wav, extract_wav, probe_media, read_wav_mono, write_wav
from ..hardware import detect_hardware, recommend_tier
from ..runners import TEXT_IO, run_isolated_python, uv_available, worker_env
from ..schemas import DubConfig, save_json
from ..secrets import load_env


_DEMUCS_WORKER_CODE = """
import json, sys
from pathlib import Path
import soundfile as sf
import torch
from demucs.apply import apply_model
from demucs.pretrained import get_model

in_path, out_path = sys.argv[1], sys.argv[2]
cfg = json.loads(Path(in_path).read_text(encoding="utf-8"))
device = cfg["device"]
if device == "cuda" and not torch.cuda.is_available():
    device = "cpu"
elif device == "mps" and not (getattr(torch.backends, "mps", None) and torch.backends.mps.is_available()):
    device = "cpu"

model = get_model("htdemucs")
model.eval()
model.to(device)

audio_np, _ = sf.read(cfg["source_44k"], dtype="float32", always_2d=True)
wav = torch.from_numpy(audio_np.T)  # (C, T)
ref = wav.mean(0)
std = ref.std().clamp_min(1e-8)
wav_norm = (wav - ref.mean()) / std

with torch.no_grad():
    sources = apply_model(
        model,
        wav_norm.unsqueeze(0),
        device=device,
        shifts=1,
        split=True,
        overlap=0.25,
        progress=False,
    )[0]
sources = sources * std + ref.mean()

vocals_idx = model.sources.index("vocals")
vocals = sources[vocals_idx].cpu().numpy().T
no_vocals = (sources.sum(dim=0) - sources[vocals_idx]).cpu().numpy().T

sr = int(model.samplerate)
sf.write(cfg["vocals_raw"], vocals, sr)
sf.write(cfg["no_vocals_raw"], no_vocals, sr)
Path(out_path).write_text(json.dumps({"ok": True, "device": device, "samplerate": sr}), encoding="utf-8")
"""

_PYANNOTE_WORKER_CODE = """
import json, os, sys
from pathlib import Path
import torch
from pyannote.audio import Pipeline

in_path, out_path = sys.argv[1], sys.argv[2]
cfg = json.loads(Path(in_path).read_text(encoding="utf-8"))
try:
    pipeline = Pipeline.from_pretrained("pyannote/speaker-diarization-3.1", token=cfg["hf_token"])
except TypeError:  # pyannote.audio 3.x
    pipeline = Pipeline.from_pretrained("pyannote/speaker-diarization-3.1", use_auth_token=cfg["hf_token"])
if cfg["device"] == "cuda" and torch.cuda.is_available():
    pipeline.to(torch.device("cuda"))
elif cfg["device"] == "mps" and getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
    pipeline.to(torch.device("mps"))
kwargs = {}
if cfg.get("num_speakers"):
    kwargs["num_speakers"] = int(cfg["num_speakers"])
output = pipeline(cfg["vocals_wav"], **kwargs)
diarization = getattr(output, "speaker_diarization", output)
turns = []
for turn, _, speaker in diarization.itertracks(yield_label=True):
    if turn.end - turn.start < 0.2:
        continue
    turns.append({
        "speaker": str(speaker),
        "start": round(float(turn.start), 3),
        "end": round(float(turn.end), 3),
    })
Path(out_path).write_text(json.dumps({"turns": turns}), encoding="utf-8")
"""


def _separate_with_demucs(
    source_wav: Path, vocals_out: Path, bgm_out: Path, hw: dict[str, Any]
) -> None:
    if hw.get("cuda_available"):
        device = "cuda"
    elif hw.get("mps_available") or hw.get("is_apple_silicon"):
        device = "mps"
    else:
        device = "cpu"

    with tempfile.TemporaryDirectory(prefix="voicedub-demucs-") as tmpdir:
        tmp = Path(tmpdir)
        source_44k = tmp / "source_44k.wav"
        vocals_src = tmp / "vocals_raw.wav"
        no_vocals_src = tmp / "no_vocals_raw.wav"
        convert_to_wav(source_wav, source_44k, sample_rate=44100, channels=2)

        if hw["backends"].get("demucs"):
            cmd = [
                sys.executable,
                "-m",
                "demucs",
                "--two-stems=vocals",
                "-n",
                "htdemucs",
                "--device",
                device,
                "-o",
                tmpdir,
                str(source_wav),
            ]
            run_kw: dict[str, Any] = {"capture_output": True, "check": False, "env": worker_env(), **TEXT_IO}
            proc = subprocess.run(cmd, **run_kw)
            if proc.returncode != 0 and device == "mps":
                cmd[cmd.index("mps")] = "cpu"
                proc = subprocess.run(cmd, **run_kw)
            if proc.returncode != 0:
                raise RuntimeError(f"Demucs failed (rc={proc.returncode}): {proc.stderr[-600:]}")
            stem_dir = tmp / "htdemucs" / source_wav.stem
            vocals_src = stem_dir / "vocals.wav"
            no_vocals_src = stem_dir / "no_vocals.wav"
        elif uv_available():
            payload = {
                "source_44k": str(source_44k),
                "vocals_raw": str(vocals_src),
                "no_vocals_raw": str(no_vocals_src),
                "device": device,
            }
            try:
                run_isolated_python("demucs", _DEMUCS_WORKER_CODE, payload=payload)
            except RuntimeError:
                if device != "mps":
                    raise
                payload["device"] = "cpu"
                run_isolated_python("demucs", _DEMUCS_WORKER_CODE, payload=payload)
        else:
            raise RuntimeError("Demucs is not installed and 'uv' is unavailable.")

        if not vocals_src.exists() or not no_vocals_src.exists():
            raise RuntimeError(f"Demucs outputs missing under {tmp}")

        convert_to_wav(vocals_src, vocals_out, sample_rate=48000, channels=2)
        convert_to_wav(no_vocals_src, bgm_out, sample_rate=48000, channels=2)


def _energy_vad_turns(
    vocals_wav: Path,
    *,
    num_speakers: int = 1,
    frame_ms: float = 30.0,
    min_speech_sec: float = 0.25,
    merge_gap_sec: float = 0.30,
) -> list[dict[str, Any]]:
    """Energy-based VAD + optional spectral-brightness clustering (keyless fallback).

    Works on a 16 kHz mono copy: a 48 kHz stereo stem read in full would need
    six times the memory, and speech energy needs nothing above 8 kHz.
    """
    with tempfile.TemporaryDirectory(prefix="voicedub-vad-") as tmpdir:
        vad_wav = Path(tmpdir) / "vad-16k.wav"
        convert_to_wav(vocals_wav, vad_wav, sample_rate=16000, channels=1)
        sr, samples = read_wav_mono(vad_wav)
    if not samples:
        return []

    frame_len = max(1, int(sr * frame_ms / 1000.0))
    energies: list[float] = []
    zcr_rates: list[float] = []
    for i in range(0, len(samples), frame_len):
        chunk = samples[i : i + frame_len]
        if not chunk:
            continue
        rms = math.sqrt(sum(x * x for x in chunk) / len(chunk))
        energies.append(rms)
        crossings = sum(
            1 for j in range(1, len(chunk)) if (chunk[j - 1] >= 0.0) != (chunk[j] >= 0.0)
        )
        zcr_rates.append(crossings / max(1, len(chunk) - 1))

    if not energies:
        return []

    sorted_e = sorted(energies)
    noise_floor = sorted_e[int(0.20 * (len(sorted_e) - 1))]
    peak_e = sorted_e[int(0.95 * (len(sorted_e) - 1))]
    threshold = max(0.008, noise_floor * 2.5, peak_e * 0.12)

    active = [e >= threshold for e in energies]
    frame_sec = frame_len / float(sr)

    raw_turns: list[tuple[float, float, float]] = []
    in_seg = False
    start_idx = 0
    for idx, flag in enumerate(active):
        if flag and not in_seg:
            in_seg = True
            start_idx = idx
        elif not flag and in_seg:
            in_seg = False
            s_t = start_idx * frame_sec
            e_t = idx * frame_sec
            if e_t - s_t >= min_speech_sec:
                avg_zcr = sum(zcr_rates[start_idx:idx]) / max(1, idx - start_idx)
                raw_turns.append((s_t, e_t, avg_zcr))
    if in_seg:
        s_t = start_idx * frame_sec
        e_t = len(active) * frame_sec
        if e_t - s_t >= min_speech_sec:
            avg_zcr = sum(zcr_rates[start_idx:]) / max(1, len(zcr_rates) - start_idx)
            raw_turns.append((s_t, e_t, avg_zcr))

    merged: list[list[float]] = []
    for s_t, e_t, zcr in raw_turns:
        if merged and (s_t - merged[-1][1]) <= merge_gap_sec:
            prev_dur = merged[-1][1] - merged[-1][0]
            cur_dur = e_t - s_t
            merged[-1][2] = (merged[-1][2] * prev_dur + zcr * cur_dur) / max(1e-6, prev_dur + cur_dur)
            merged[-1][1] = e_t
        else:
            merged.append([s_t, e_t, zcr])

    if not merged:
        dur = len(samples) / float(sr)
        return [{"speaker": "SPEAKER_00", "start": 0.0, "end": round(dur, 3)}]

    turns: list[dict[str, Any]] = []
    if num_speakers <= 1 or len(merged) == 1:
        for s_t, e_t, _ in merged:
            turns.append({"speaker": "SPEAKER_00", "start": round(s_t, 3), "end": round(e_t, 3)})
        return turns

    zcrs = sorted(t[2] for t in merged)
    k = min(num_speakers, len(merged))
    cuts = [zcrs[int(i * len(zcrs) / k)] for i in range(1, k)]
    for s_t, e_t, zcr in merged:
        spk_idx = 0
        for c in cuts:
            if zcr >= c:
                spk_idx += 1
        turns.append(
            {
                "speaker": f"SPEAKER_{spk_idx:02d}",
                "start": round(s_t, 3),
                "end": round(e_t, 3),
            }
        )
    return turns


def _diarize_pyannote(
    vocals_wav: Path,
    hw: dict[str, Any],
    *,
    num_speakers: int | None = None,
) -> list[dict[str, Any]]:
    token = os.environ.get("HF_TOKEN")
    if not token:
        raise RuntimeError(
            "pyannote diarization requires HF_TOKEN. Store it via 'voicedub key set HF_TOKEN' or use --diarizer energy."
        )
    device = "cuda" if hw.get("cuda_available") else ("mps" if hw.get("mps_available") else "cpu")
    if hw["backends"].get("pyannote.audio"):
        from pyannote.audio import Pipeline  # type: ignore
        import torch  # type: ignore

        try:
            pipeline = Pipeline.from_pretrained("pyannote/speaker-diarization-3.1", token=token)
        except TypeError:  # pyannote.audio 3.x
            pipeline = Pipeline.from_pretrained("pyannote/speaker-diarization-3.1", use_auth_token=token)
        if device in ("cuda", "mps"):
            pipeline.to(torch.device(device))
        kwargs: dict[str, Any] = {}
        if num_speakers and num_speakers > 0:
            kwargs["num_speakers"] = num_speakers
        output = pipeline(str(vocals_wav), **kwargs)
        # 4.x wraps the Annotation in a DiarizeOutput; 3.x returns it directly.
        diarization = getattr(output, "speaker_diarization", output)
        turns: list[dict[str, Any]] = []
        for turn, _, speaker in diarization.itertracks(yield_label=True):
            if turn.end - turn.start < 0.2:
                continue
            turns.append(
                {
                    "speaker": str(speaker),
                    "start": round(float(turn.start), 3),
                    "end": round(float(turn.end), 3),
                }
            )
        return turns

    res = run_isolated_python(
        "pyannote",
        _PYANNOTE_WORKER_CODE,
        payload={
            "vocals_wav": str(vocals_wav),
            "hf_token": token,
            "device": device,
            "num_speakers": num_speakers,
        },
    )
    return list(res["turns"])


def _extract_speaker_refs(
    vocals_wav: Path,
    turns: list[dict[str, Any]],
    refs_dir: Path,
    *,
    target_ref_sec: float = 8.0,
) -> list[dict[str, Any]]:
    """Build initial 24 kHz mono reference audio per detected speaker (refined with ref_text in ASR)."""
    refs_dir.mkdir(parents=True, exist_ok=True)
    mono_tmp = refs_dir / "_vocals_24k_mono.wav"
    convert_to_wav(vocals_wav, mono_tmp, sample_rate=24000, channels=1)
    sr, samples = read_wav_mono(mono_tmp)
    mono_tmp.unlink(missing_ok=True)

    by_speaker: dict[str, list[dict[str, Any]]] = {}
    for t in turns:
        by_speaker.setdefault(t["speaker"], []).append(t)

    speakers_out: list[dict[str, Any]] = []
    for spk in sorted(by_speaker):
        spk_turns = by_speaker[spk]
        total_speech = sum(max(0.0, t["end"] - t["start"]) for t in spk_turns)
        ranked = sorted(spk_turns, key=lambda x: x["end"] - x["start"], reverse=True)
        chosen: list[float] = []
        max_samples = int(target_ref_sec * sr)
        for t in ranked:
            if len(chosen) >= max_samples:
                break
            i0 = max(0, int(round(t["start"] * sr)))
            i1 = min(len(samples), int(round(t["end"] * sr)))
            if i1 <= i0:
                continue
            needed = max_samples - len(chosen)
            chosen.extend(samples[i0 : min(i1, i0 + needed)])

        ref_path = refs_dir / f"{spk}.wav"
        write_wav(ref_path, chosen, sample_rate=sr, channels=1)
        speakers_out.append(
            {
                "id": spk,
                "ref_audio": f"refs/{spk}.wav",
                "ref_text": "",
                "ref_duration_sec": round(len(chosen) / float(sr), 3),
                "speech_sec": round(total_speech, 3),
                "turn_count": len(spk_turns),
                "voice_hint": "neutral",
                "turns": spk_turns,
            }
        )
    return speakers_out


def run_prepare(
    *,
    input_media: str | Path,
    project_dir: str | Path,
    target_lang: str = "en",
    source_lang: str | None = None,
    mode: str = "full-dub",
    separator: str = "auto",
    diarizer: str = "auto",
    speakers: int | None = None,
) -> dict[str, Any]:
    """Run Stage 1: probe media, extract WAVs, separate stems, diarize, and extract refs."""
    proj = Path(project_dir)
    proj.mkdir(parents=True, exist_ok=True)
    load_env(proj)
    hw = detect_hardware()
    rec = recommend_tier(hw)

    media_info = probe_media(input_media)
    if not media_info["has_audio"]:
        raise RuntimeError(f"Input media has no audio stream: {input_media}")

    audio_dir = proj / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    source_wav = audio_dir / "source.wav"
    source_16k = audio_dir / "source-16k.wav"
    vocals_wav = audio_dir / "vocals.wav"
    bgm_wav = audio_dir / "bgm.wav"

    extract_wav(input_media, source_wav, sample_rate=48000, channels=2)
    extract_wav(input_media, source_16k, sample_rate=16000, channels=1)

    backends = hw["backends"]
    warnings: list[str] = []
    chosen_sep = separator
    if chosen_sep == "auto":
        chosen_sep = (
            "demucs"
            if (mode == "full-dub" and (backends.get("demucs") or uv_available()))
            else "voiceover"
        )

    if chosen_sep == "demucs":
        _separate_with_demucs(source_wav, vocals_wav, bgm_wav, hw)
        effective_mode = mode
    else:
        shutil.copy2(source_wav, vocals_wav)
        shutil.copy2(source_wav, bgm_wav)
        # Without separation bgm.wav is the full original mix, so a full-dub
        # filter would leave the original voices audible under the dub.
        effective_mode = "voiceover" if mode == "full-dub" else mode
        if effective_mode != mode:
            warnings.append(
                "No stem separation ran (separator='voiceover'), so mode 'full-dub' was "
                "downgraded to 'voiceover': the original speech is ducked, not removed."
            )

    chosen_diarizer = diarizer
    if chosen_diarizer == "auto":
        if (backends.get("pyannote.audio") or uv_available()) and os.environ.get("HF_TOKEN"):
            chosen_diarizer = "pyannote"
        else:
            chosen_diarizer = "energy"

    if chosen_diarizer == "pyannote":
        try:
            turns = _diarize_pyannote(vocals_wav, hw, num_speakers=speakers)
        except Exception as exc:  # noqa: BLE001 - any backend failure falls back when auto chose it
            if diarizer != "auto":
                raise
            warnings.append(f"pyannote diarization failed, fell back to energy VAD: {exc}"[:600])
            chosen_diarizer = "energy"
            turns = _energy_vad_turns(vocals_wav, num_speakers=speakers or 1)
    else:
        turns = _energy_vad_turns(vocals_wav, num_speakers=speakers or 1)

    speaker_entries = _extract_speaker_refs(vocals_wav, turns, proj / "refs")
    speakers_manifest = {
        "diarizer": chosen_diarizer,
        "speakers": speaker_entries,
        "turns": turns,
    }
    save_json(proj / "speakers.json", speakers_manifest)

    cfg = DubConfig(
        source_media=media_info["path"],
        source_duration_sec=media_info["duration_sec"],
        source_language=source_lang,
        target_language=target_lang,
        mode=effective_mode,
        separator=chosen_sep,
        diarizer=chosen_diarizer,
        tier=rec["tier"],
        video_info=media_info.get("video") or {},
    )
    save_json(proj / "dub.json", cfg.to_dict())

    return {
        "project_dir": str(proj.resolve()),
        "dub_config": cfg.to_dict(),
        "speakers_count": len(speaker_entries),
        "turns_count": len(turns),
        "warnings": warnings,
    }
