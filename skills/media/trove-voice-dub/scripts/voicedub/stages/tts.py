"""Stage 4: Voice synthesis and Qwen3-TTS Base voice cloning per translated segment."""

from __future__ import annotations

import asyncio
import hashlib
import math
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from ..audio_utils import convert_to_wav, trim_silence_wav, wav_duration, write_wav
from ..hardware import detect_hardware
from ..runners import run_isolated_python, uv_available
from ..schemas import estimate_spoken_duration, load_json, save_json


CLONING_BACKENDS = {"mlx-audio", "qwen-tts", "f5-tts", "chatterbox"}
DEFAULT_MLX_AUDIO_MODEL = "mlx-community/Qwen3-TTS-12Hz-0.6B-Base-8bit"
DEFAULT_MLX_VOICE_DESIGN_MODEL = "mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-8bit"
DEFAULT_MLX_CUSTOM_VOICE_MODEL = "mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit"
FALLBACK_MLX_CUSTOM_VOICE_MODEL = "mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-bf16"
DEFAULT_QWEN_TTS_MODEL = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"

QWEN_LANGUAGE_NAMES: dict[str, str] = {
    "zh": "Chinese",
    "en": "English",
    "ja": "Japanese",
    "ko": "Korean",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "it": "Italian",
    "pt": "Portuguese",
    "ru": "Russian",
}

DEFAULT_CUSTOM_SPEAKERS: dict[str, list[str]] = {
    "zh": ["Dylan", "Uncle_Fu", "Vivian", "Serena"],
    "en": ["Ryan", "Aiden", "Vivian", "Serena"],
    "ja": ["Ono_Anna", "Ryan"],
    "ko": ["Sohee", "Ryan"],
}

EDGE_VOICE_CATALOG: dict[str, list[str]] = {
    "en": ["en-US-AndrewNeural", "en-US-AriaNeural", "en-US-GuyNeural", "en-US-JennyNeural"],
    "es": ["es-ES-AlvaroNeural", "es-ES-ElviraNeural", "es-MX-JorgeNeural", "es-MX-DaliaNeural"],
    "fr": ["fr-FR-HenriNeural", "fr-FR-DeniseNeural"],
    "de": ["de-DE-ConradNeural", "de-DE-KatjaNeural"],
    "ja": ["ja-JP-KeitaNeural", "ja-JP-NanamiNeural"],
    "zh": ["zh-CN-YunjianNeural", "zh-CN-XiaoxiaoNeural", "zh-CN-YunyangNeural", "zh-CN-YunxiNeural"],
    "ko": ["ko-KR-InJoonNeural", "ko-KR-SunHiNeural"],
    "pt": ["pt-BR-AntonioNeural", "pt-BR-FranciscaNeural"],
    "it": ["it-IT-DiegoNeural", "it-IT-ElsaNeural"],
}

_MLX_AUDIO_BATCH_WORKER = """
import json, sys
from pathlib import Path
import numpy as np
import soundfile as sf
from mlx_audio.tts.utils import load_model

in_path, out_path = sys.argv[1], sys.argv[2]
cfg = json.loads(Path(in_path).read_text(encoding="utf-8"))
model = load_model(cfg["model"])
default_sr = int(getattr(model, "sample_rate", 24000) or 24000)

generated = []
for job in cfg["jobs"]:
    kwargs = {
        "text": job["text"],
        "ref_audio": job["ref_audio"],
    }
    if job.get("ref_text"):
        kwargs["ref_text"] = job["ref_text"]
    results = list(model.generate(**kwargs))
    if not results:
        raise RuntimeError(f"mlx-audio produced empty output for {job['id']}")
    chunks = []
    sr = default_sr
    for item in results:
        arr = getattr(item, "audio", item)
        chunks.append(np.asarray(arr, dtype=np.float32).reshape(-1))
        if getattr(item, "sample_rate", None):
            sr = int(item.sample_rate)
    audio = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
    sf.write(job["raw_out"], audio, sr)
    generated.append({"id": job["id"], "sample_rate": sr})

Path(out_path).write_text(json.dumps({"generated": generated}), encoding="utf-8")
"""

_MLX_CUSTOM_VOICE_BATCH_WORKER = """
import json, sys
from pathlib import Path
import numpy as np
import soundfile as sf
from mlx_audio.tts.utils import load_model

in_path, out_path = sys.argv[1], sys.argv[2]
cfg = json.loads(Path(in_path).read_text(encoding="utf-8"))
try:
    model = load_model(cfg["model"])
except Exception as exc:
    if cfg.get("fallback_model") and cfg["fallback_model"] != cfg["model"]:
        model = load_model(cfg["fallback_model"])
    else:
        raise exc

default_sr = int(getattr(model, "sample_rate", 24000) or 24000)

generated = []
for job in cfg["jobs"]:
    kwargs = {
        "text": job["text"],
        "speaker": job["speaker_preset"],
        "language": job["language_name"],
    }
    if job.get("instruct"):
        kwargs["instruct"] = job["instruct"]
    results = list(model.generate_custom_voice(**kwargs))
    if not results:
        raise RuntimeError(f"mlx-custom-voice produced empty output for {job['id']}")
    chunks = []
    sr = default_sr
    for item in results:
        arr = getattr(item, "audio", item)
        chunks.append(np.asarray(arr, dtype=np.float32).reshape(-1))
        if getattr(item, "sample_rate", None):
            sr = int(item.sample_rate)
    audio = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
    sf.write(job["raw_out"], audio, sr)
    generated.append({"id": job["id"], "sample_rate": sr})

Path(out_path).write_text(json.dumps({"generated": generated}), encoding="utf-8")
"""

_MLX_VOICE_DESIGN_WORKER = """
import gc, json, sys
from pathlib import Path
import numpy as np
import soundfile as sf
from mlx_audio.tts.utils import load_model

in_path, out_path = sys.argv[1], sys.argv[2]
cfg = json.loads(Path(in_path).read_text(encoding="utf-8"))

missing_refs = [r for r in cfg["synthetic_refs"] if not Path(r["out"]).exists()]
if missing_refs:
    vd_model = load_model(cfg["design_model"])
    vd_sr = int(getattr(vd_model, "sample_rate", 24000) or 24000)
    for r in missing_refs:
        results = list(
            vd_model.generate_voice_design(
                text=r["text"],
                language=r["language_name"],
                instruct=r["instruct"],
            )
        )
        if not results:
            raise RuntimeError(f"mlx-voice-design failed to generate ref for {r['speaker']}")
        chunks = [np.asarray(getattr(it, "audio", it), dtype=np.float32).reshape(-1) for it in results]
        sr = int(getattr(results[0], "sample_rate", None) or vd_sr)
        audio = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
        Path(r["out"]).parent.mkdir(parents=True, exist_ok=True)
        sf.write(r["out"], audio, sr)
    del vd_model
    gc.collect()

base_model = load_model(cfg["base_model"])
default_sr = int(getattr(base_model, "sample_rate", 24000) or 24000)
generated = []
for job in cfg["jobs"]:
    results = list(
        base_model.generate(
            text=job["text"],
            ref_audio=job["ref_audio"],
            ref_text=job["ref_text"],
        )
    )
    if not results:
        raise RuntimeError(f"mlx-voice-design Base pass produced empty output for {job['id']}")
    chunks = [np.asarray(getattr(it, "audio", it), dtype=np.float32).reshape(-1) for it in results]
    sr = int(getattr(results[0], "sample_rate", None) or default_sr)
    audio = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
    sf.write(job["raw_out"], audio, sr)
    generated.append({"id": job["id"], "sample_rate": sr})

Path(out_path).write_text(json.dumps({"generated": generated}), encoding="utf-8")
"""

_QWEN_TTS_BATCH_WORKER = """
import json, sys
from pathlib import Path
import soundfile as sf
import torch
from qwen_tts import Qwen3TTSModel

in_path, out_path = sys.argv[1], sys.argv[2]
cfg = json.loads(Path(in_path).read_text(encoding="utf-8"))
device = "cuda:0" if torch.cuda.is_available() else "cpu"
dtype = torch.bfloat16 if torch.cuda.is_available() else torch.float32
model = Qwen3TTSModel.from_pretrained(cfg["model"], device_map=device, dtype=dtype)

generated = []
for job in cfg["jobs"]:
    wavs, sr = model.generate_voice_clone(
        text=job["text"],
        language=job.get("language") or "Auto",
        ref_audio=job["ref_audio"],
        ref_text=job.get("ref_text") or "",
    )
    sf.write(job["raw_out"], wavs[0], int(sr))
    generated.append({"id": job["id"], "sample_rate": int(sr)})

Path(out_path).write_text(json.dumps({"generated": generated}), encoding="utf-8")
"""

_F5_TTS_BATCH_WORKER = """
import json, subprocess, sys
from pathlib import Path

in_path, out_path = sys.argv[1], sys.argv[2]
cfg = json.loads(Path(in_path).read_text(encoding="utf-8"))
generated = []
for job in cfg["jobs"]:
    raw_file = Path(job["raw_out"])
    cmd = [
        "f5-tts_infer-cli",
        "--ref_audio", job["ref_audio"],
        "--gen_text", job["text"],
        "--output_dir", str(raw_file.parent),
        "--output_file", raw_file.name,
    ]
    if job.get("ref_text"):
        cmd.extend(["--ref_text", job["ref_text"]])
    proc = subprocess.run(cmd, capture_output=True, check=False, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not raw_file.exists():
        raise RuntimeError(f"f5-tts failed for {job['id']}: {(proc.stderr or proc.stdout)[-600:]}")
    generated.append({"id": job["id"]})

Path(out_path).write_text(json.dumps({"generated": generated}), encoding="utf-8")
"""


def _pick_custom_speaker(target_lang: str, speaker: str, override: str | None) -> str:
    if override and not override.endswith("Neural"):
        return override
    base = target_lang.split("-")[0].split("_")[0].lower()
    pool = DEFAULT_CUSTOM_SPEAKERS.get(base, DEFAULT_CUSTOM_SPEAKERS["en"])
    digits = "".join(ch for ch in speaker if ch.isdigit())
    idx = int(digits) if digits else 0
    return pool[idx % len(pool)]


def _qwen_language_name(lang: str) -> str:
    base = lang.split("-")[0].split("_")[0].lower()
    return QWEN_LANGUAGE_NAMES.get(base, "Auto")


def _lang_base(lang: str) -> str:
    return lang.split("-")[0].split("_")[0].lower()


ENERGY_TAGS = ("soft", "normal", "emphatic")


def _energy(tag: str | None) -> str:
    return tag if tag in ENERGY_TAGS else "normal"


# Delivery cues for instruct-capable models (CustomVoice). They describe how a
# line is said, never who says it, so they fit any preset or designed voice.
_DELIVERY: dict[str, dict[str, str]] = {
    "zh": {
        "soft": "声音放轻、语气克制低缓，像在低声说心里话",
        "normal": "自然的日常对话语气，语速平稳",
        "emphatic": "情绪激动、语气强烈，重音明显，音量提高",
    },
    "en": {
        "soft": "Speak softly and quietly, restrained and low-key.",
        "normal": "Speak in a natural, everyday conversational tone.",
        "emphatic": "Speak with strong emotion and force, loud with heavy emphasis.",
    },
}


def _default_instruct(energy_tag: str, target_lang: str) -> str:
    cues = _DELIVERY.get(_lang_base(target_lang), _DELIVERY["en"])
    return cues[_energy(energy_tag)]


# Voice design builds a reference per (speaker, energy) and Qwen3-TTS Base
# clones every line from the matching one. Base ignores `instruct`, so delivery
# can only come from the reference audio: a calm reference makes every line
# calm. Each energy therefore gets its own script and delivery cue, and the
# speaker's voice description stays identical across them to keep the timbre.
_DESIGN_REF_SCRIPTS: dict[str, dict[str, str]] = {
    "zh": {
        "soft": "其实我也不太确定，就是心里有点没底，想慢慢跟你说说。",
        "normal": "这件事我是这么看的，先把情况讲清楚，再一起想想怎么办。",
        "emphatic": "这简直太过分了！我绝对不能接受，你必须马上给我一个说法！",
    },
    "en": {
        "soft": "Honestly, I'm not so sure about it. I just wanted to tell you quietly.",
        "normal": "Here's how I see it. Let's lay out the facts first, then decide together.",
        "emphatic": "That is completely unacceptable! I want an answer, and I want it right now!",
    },
}

_DESIGN_DELIVERY: dict[str, dict[str, str]] = {
    "zh": {
        "soft": "此刻声音轻柔、低沉克制，语速稍慢。",
        "normal": "此刻是自然放松的日常对话语气。",
        "emphatic": "此刻情绪激动、愤怒高亢，音量大，重音强烈。",
    },
    "en": {
        "soft": "Right now they speak softly and quietly, slow and restrained.",
        "normal": "Right now they speak in a relaxed, natural conversational tone.",
        "emphatic": "Right now they are agitated and forceful, loud with strong emphasis.",
    },
}

# Rotated by speaker index so speakers without casting still sound distinct.
# Neutral on accent and persona; cast a real description per speaker with
# speaker_casting[spk]["voice_design"] for anything specific.
_DEFAULT_VOICE_DESIGNS: dict[str, list[str]] = {
    "zh": [
        "一位四十多岁的男性，中低音，音色温和清晰。",
        "一位四十多岁的女性，中音，音色清亮干净。",
        "一位六十岁左右的男性，低音，音色略带沙哑。",
        "一位二十多岁的女性，中高音，音色明亮轻快。",
    ],
    "en": [
        "A man in his forties with a clear, warm mid-low voice.",
        "A woman in her forties with a clear, bright mid-range voice.",
        "A man around sixty with a low, slightly husky voice.",
        "A woman in her twenties with a light, bright, higher voice.",
    ],
}


def _speaker_index(speaker: str) -> int:
    digits = "".join(ch for ch in speaker if ch.isdigit())
    return int(digits) if digits else 0


def _voice_design_prompt(
    target_lang: str, speaker: str, energy_tag: str, override: str | None
) -> tuple[str, str]:
    """Return (reference script, design instruct) for one speaker at one energy."""
    base = "zh" if _lang_base(target_lang) == "zh" else "en"
    energy = _energy(energy_tag)
    pool = _DEFAULT_VOICE_DESIGNS[base]
    voice = override.strip() if override and override.strip() else pool[_speaker_index(speaker) % len(pool)]
    return _DESIGN_REF_SCRIPTS[base][energy], f"{voice}{'' if base == 'zh' else ' '}{_DESIGN_DELIVERY[base][energy]}"


def _design_ref_rel(speaker: str, energy_tag: str, design_model: str, ref_text: str, instruct: str) -> str:
    """Reference path keyed by its inputs, so editing a voice description re-designs it."""
    key = hashlib.sha256(f"{design_model}\x1f{ref_text}\x1f{instruct}".encode()).hexdigest()[:10]
    return f"refs/synthetic_{speaker}_{_energy(energy_tag)}_{key}.wav"


def _pick_edge_voice(target_lang: str, speaker: str, override: str | None) -> str:
    if override:
        return override
    base = target_lang.split("-")[0].split("_")[0].lower()
    pool = EDGE_VOICE_CATALOG.get(base, EDGE_VOICE_CATALOG["en"])
    digits = "".join(ch for ch in speaker if ch.isdigit())
    idx = int(digits) if digits else 0
    return pool[idx % len(pool)]


def _synth_mock_wav(text: str, lang: str, speaker: str, out_wav: Path) -> None:
    """Deterministic formant-like harmonic speech burst for offline tests."""
    sr = 48000
    dur = max(0.45, estimate_spoken_duration(text, lang))
    n_samples = int(round(dur * sr))
    digits = "".join(ch for ch in speaker if ch.isdigit())
    spk_idx = int(digits) if digits else 0
    f0 = 130.0 + (spk_idx % 4) * 55.0

    samples: list[float] = []
    fade = int(0.02 * sr)
    for i in range(n_samples):
        t = i / float(sr)
        syllable_env = 0.55 + 0.45 * math.sin(2.0 * math.pi * 4.2 * t)
        wave_val = (
            0.55 * math.sin(2.0 * math.pi * f0 * t)
            + 0.30 * math.sin(2.0 * math.pi * (f0 * 2.0) * t)
            + 0.15 * math.sin(2.0 * math.pi * (f0 * 3.0) * t)
        )
        env = 1.0
        if i < fade:
            env = i / float(max(1, fade))
        elif i > n_samples - fade:
            env = (n_samples - i) / float(max(1, fade))
        samples.append(0.32 * syllable_env * env * wave_val)

    write_wav(out_wav, samples, sample_rate=sr, channels=1)


async def _synth_edge_tts_async(text: str, voice: str, out_mp3: Path) -> None:
    import edge_tts  # type: ignore

    comm = edge_tts.Communicate(text, voice)
    await comm.save(str(out_mp3))


def _synth_edge_tts(text: str, voice: str, out_wav: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="voicedub-edgetts-") as tmpdir:
        tmp_mp3 = Path(tmpdir) / "clip.mp3"
        asyncio.run(_synth_edge_tts_async(text, voice, tmp_mp3))
        convert_to_wav(tmp_mp3, out_wav, sample_rate=48000, channels=1)


def _run_batched_cloning_worker(
    backend: str,
    model_id: str,
    jobs: list[dict[str, Any]],
    hw: dict[str, Any],
) -> None:
    if not jobs:
        return
    if backend == "mlx-audio":
        if hw["backends"].get("mlx_audio"):
            import numpy as np  # type: ignore
            import soundfile as sf  # type: ignore
            from mlx_audio.tts.utils import load_model  # type: ignore

            model = load_model(model_id)
            default_sr = int(getattr(model, "sample_rate", 24000) or 24000)
            for job in jobs:
                kwargs: dict[str, Any] = {"text": job["text"], "ref_audio": job["ref_audio"]}
                if job.get("ref_text"):
                    kwargs["ref_text"] = job["ref_text"]
                results = list(model.generate(**kwargs))
                chunks = [np.asarray(getattr(r, "audio", r), dtype=np.float32).reshape(-1) for r in results]
                if not results:
                    raise RuntimeError(f"TTS produced empty output for {job['id']}")
                sr = int(getattr(results[0], "sample_rate", None) or default_sr)
                audio = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
                sf.write(job["raw_out"], audio, sr)
        else:
            run_isolated_python(
                "mlx-audio",
                _MLX_AUDIO_BATCH_WORKER,
                payload={"model": model_id, "jobs": jobs},
            )
    elif backend == "mlx-custom-voice":
        if hw["backends"].get("mlx_audio"):
            import numpy as np  # type: ignore
            import soundfile as sf  # type: ignore
            from mlx_audio.tts.utils import load_model  # type: ignore

            try:
                model = load_model(model_id)
            except Exception:
                model = load_model(FALLBACK_MLX_CUSTOM_VOICE_MODEL)
            default_sr = int(getattr(model, "sample_rate", 24000) or 24000)
            for job in jobs:
                kwargs: dict[str, Any] = {
                    "text": job["text"],
                    "speaker": job["speaker_preset"],
                    "language": job["language_name"],
                }
                if job.get("instruct"):
                    kwargs["instruct"] = job["instruct"]
                results = list(model.generate_custom_voice(**kwargs))
                chunks = [np.asarray(getattr(r, "audio", r), dtype=np.float32).reshape(-1) for r in results]
                if not results:
                    raise RuntimeError(f"TTS produced empty output for {job['id']}")
                sr = int(getattr(results[0], "sample_rate", None) or default_sr)
                audio = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
                sf.write(job["raw_out"], audio, sr)
        else:
            run_isolated_python(
                "mlx-audio",
                _MLX_CUSTOM_VOICE_BATCH_WORKER,
                payload={
                    "model": model_id,
                    "fallback_model": FALLBACK_MLX_CUSTOM_VOICE_MODEL,
                    "jobs": jobs,
                },
            )
    elif backend == "qwen-tts":
        run_isolated_python(
            "qwen-tts",
            _QWEN_TTS_BATCH_WORKER,
            payload={"model": model_id, "jobs": jobs},
        )
    elif backend == "f5-tts":
        run_isolated_python(
            "f5-tts",
            _F5_TTS_BATCH_WORKER,
            payload={"jobs": jobs},
        )
    else:
        raise ValueError(f"Unsupported batched cloning backend: {backend}")

    for job in jobs:
        convert_to_wav(job["raw_out"], job["clip_path"], sample_rate=48000, channels=1)


def _run_voice_design_batch(
    design_model: str,
    base_model: str,
    synthetic_refs: list[dict[str, Any]],
    jobs: list[dict[str, Any]],
    hw: dict[str, Any],
) -> None:
    if not jobs:
        return
    if hw["backends"].get("mlx_audio"):
        import gc
        import numpy as np  # type: ignore
        import soundfile as sf  # type: ignore
        from mlx_audio.tts.utils import load_model  # type: ignore

        missing = [r for r in synthetic_refs if not Path(r["out"]).exists()]
        if missing:
            vd = load_model(design_model)
            vd_sr = int(getattr(vd, "sample_rate", 24000) or 24000)
            for r in missing:
                results = list(
                    vd.generate_voice_design(
                        text=r["text"],
                        language=r["language_name"],
                        instruct=r["instruct"],
                    )
                )
                chunks = [np.asarray(getattr(it, "audio", it), dtype=np.float32).reshape(-1) for it in results]
                if not results:
                    raise RuntimeError(f"Voice design produced empty output for {r['out']}")
                sr = int(getattr(results[0], "sample_rate", None) or vd_sr)
                audio = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
                Path(r["out"]).parent.mkdir(parents=True, exist_ok=True)
                sf.write(r["out"], audio, sr)
            del vd
            gc.collect()

        base = load_model(base_model)
        base_sr = int(getattr(base, "sample_rate", 24000) or 24000)
        for job in jobs:
            results = list(
                base.generate(
                    text=job["text"],
                    ref_audio=job["ref_audio"],
                    ref_text=job["ref_text"],
                )
            )
            chunks = [np.asarray(getattr(it, "audio", it), dtype=np.float32).reshape(-1) for it in results]
            if not results:
                raise RuntimeError(f"TTS produced empty output for {job['id']}")
            sr = int(getattr(results[0], "sample_rate", None) or base_sr)
            audio = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
            sf.write(job["raw_out"], audio, sr)
    else:
        run_isolated_python(
            "mlx-audio",
            _MLX_VOICE_DESIGN_WORKER,
            payload={
                "design_model": design_model,
                "base_model": base_model,
                "synthetic_refs": synthetic_refs,
                "jobs": jobs,
            },
        )

    for job in jobs:
        convert_to_wav(job["raw_out"], job["clip_path"], sample_rate=48000, channels=1)


def _synth_chatterbox(text: str, ref_wav: Path, out_wav: Path, hw: dict[str, Any]) -> None:
    import soundfile as sf  # type: ignore
    from chatterbox.tts import ChatterboxTTS  # type: ignore

    device = "cuda" if hw.get("cuda_available") else ("mps" if hw.get("mps_available") else "cpu")
    model = ChatterboxTTS.from_pretrained(device=device)
    wav = model.generate(text, audio_prompt_path=str(ref_wav))
    with tempfile.TemporaryDirectory(prefix="voicedub-cb-") as tmpdir:
        raw_out = Path(tmpdir) / "gen.wav"
        sf.write(str(raw_out), wav.squeeze().cpu().numpy(), model.sr)
        convert_to_wav(raw_out, out_wav, sample_rate=48000, channels=1)


VOICE_LOCK_BACKENDS = {"mlx-audio", "qwen-tts", "f5-tts"}
MIN_VOICE_LOCK_CLIP_SEC = 1.5
VOICE_LOCK_RETRIES = 2


def _enforce_voice_lock(
    *,
    pending: list[dict[str, Any]],
    manifest_by_id: dict[str, dict[str, Any]],
    chosen: str,
    chosen_model: str,
    target_lang: str,
    hw: dict[str, Any],
    retries: int = VOICE_LOCK_RETRIES,
) -> dict[str, Any]:
    """Keep one voice per speaker: re-render clips whose timbre drifted from the speaker."""
    from .voicecheck import analyze_clips, drifting_clips, timbre_distance

    by_id = {p["id"]: p for p in pending}
    refs = {f"ref:{p['speaker']}": p["global_ref_wav"] for p in pending}
    res = analyze_clips({**refs, **{p["id"]: p["clip_path"] for p in pending}})
    rerolls = {pid: 0 for pid in by_id}

    def distances() -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        for pid, p in by_id.items():
            if manifest_by_id[pid]["raw_duration_sec"] < MIN_VOICE_LOCK_CLIP_SEC:
                continue
            ref = (res.get(f"ref:{p['speaker']}") or {}).get("ltas")
            out.setdefault(p["speaker"], {})[pid] = timbre_distance(
                (res.get(pid) or {}).get("ltas"), ref
            )
        return out

    for _ in range(retries):
        current = distances()
        flagged = [pid for dists in current.values() for pid in drifting_clips(dists)]
        if not flagged:
            break
        with tempfile.TemporaryDirectory(prefix="voicedub-voicelock-") as tmp:
            tmp_dir = Path(tmp)
            jobs = []
            for pid in flagged:
                p = by_id[pid]
                jobs.append(
                    {
                        "id": pid,
                        "text": p["text"],
                        "language": target_lang,
                        "ref_audio": str(Path(p["global_ref_wav"]).resolve()),
                        "ref_text": p["global_ref_text"],
                        "raw_out": str(tmp_dir / f"{pid}.raw.wav"),
                        "clip_path": str(tmp_dir / f"{pid}.wav"),
                    }
                )
            _run_batched_cloning_worker(chosen, chosen_model, jobs, hw)
            for job in jobs:
                trim_silence_wav(job["clip_path"], job["clip_path"])
            cand = analyze_clips({j["id"]: j["clip_path"] for j in jobs})
            for job in jobs:
                pid = job["id"]
                p = by_id[pid]
                ref = (res.get(f"ref:{p['speaker']}") or {}).get("ltas")
                new_d = timbre_distance((cand.get(pid) or {}).get("ltas"), ref)
                old_d = current[p["speaker"]][pid]
                rerolls[pid] += 1
                if new_d < old_d:
                    shutil.move(job["clip_path"], p["clip_path"])
                    res[pid] = cand[pid]
                    manifest_by_id[pid]["raw_duration_sec"] = round(wav_duration(p["clip_path"]), 4)
                    manifest_by_id[pid]["ref_used"] = "speaker-lock"
                    manifest_by_id[pid]["ref_audio_path"] = str(
                        Path(p["global_ref_wav"]).relative_to(p["global_ref_wav"].parents[1])
                    )

    final = distances()
    still_drifting = sorted(pid for dists in final.values() for pid in drifting_clips(dists))
    for dists in final.values():
        for pid, d in dists.items():
            manifest_by_id[pid]["timbre_distance_db"] = round(d, 2) if d != float("inf") else None
    for pid, n in rerolls.items():
        if n:
            manifest_by_id[pid]["voice_lock_rerolls"] = n
    return {
        "rerendered": sorted(pid for pid, n in rerolls.items() if n),
        "still_drifting": still_drifting,
    }


def run_tts(
    *,
    project_dir: str | Path,
    backend: str = "auto",
    model: str | None = None,
    only: list[str] | None = None,
    voice: str | None = None,
    ref_mode: str = "auto",
    consent_confirmed: bool = False,
    voice_lock: bool = True,
) -> dict[str, Any]:
    """Run Stage 4: synthesize translated segments (batched single-load for cloning)."""
    if ref_mode not in ("auto", "segment", "speaker"):
        raise ValueError(f"Invalid ref_mode '{ref_mode}'. Must be auto, segment, or speaker.")
    proj = Path(project_dir)
    dub_cfg = load_json(proj / "dub.json")
    translation = load_json(proj / "translation.json")
    speakers_doc = load_json(proj / "speakers.json") if (proj / "speakers.json").exists() else {}
    hw = detect_hardware()
    backends = hw["backends"]

    # Consent authorizes this invocation only. dub.json keeps an audit record,
    # but a stored flag never licenses a later run (including --only patches).
    chosen = backend
    if chosen == "auto":
        if consent_confirmed:
            if hw.get("is_apple_silicon") and (backends.get("mlx_audio") or uv_available()):
                chosen = "mlx-audio"
            elif hw.get("cuda_available") and (backends.get("qwen_tts") or uv_available()):
                chosen = "qwen-tts"
            elif hw.get("cuda_available") and backends.get("f5_tts"):
                chosen = "f5-tts"
            elif backends.get("chatterbox"):
                chosen = "chatterbox"
            elif backends.get("edge_tts"):
                chosen = "edge-tts"
        elif backends.get("edge_tts"):
            chosen = "edge-tts"
        if chosen == "auto":
            raise RuntimeError(
                "No TTS backend available. Install edge-tts or local ML extras, or pass --backend mock."
            )

    if chosen in CLONING_BACKENDS and not consent_confirmed:
        raise PermissionError(
            f"Voice cloning backend '{chosen}' requires explicit user consent. "
            "Confirm the user has rights/permission to clone the speaker's voice and pass --consent-confirmed, "
            "or use '--backend edge-tts' (non-cloned)."
        )
    if chosen in CLONING_BACKENDS and not dub_cfg.get("voice_cloning_consent"):
        dub_cfg["voice_cloning_consent"] = True  # audit record of a consented cloning run
        save_json(proj / "dub.json", dub_cfg)

    chosen_model = model
    if not chosen_model:
        if chosen == "mlx-audio":
            chosen_model = DEFAULT_MLX_AUDIO_MODEL
        elif chosen == "mlx-voice-design":
            chosen_model = DEFAULT_MLX_VOICE_DESIGN_MODEL
        elif chosen == "mlx-custom-voice":
            chosen_model = DEFAULT_MLX_CUSTOM_VOICE_MODEL
        elif chosen == "qwen-tts":
            chosen_model = DEFAULT_QWEN_TTS_MODEL

    target_lang = str(translation.get("target_language") or dub_cfg.get("target_language") or "en")
    casting = translation.get("speaker_casting", {})
    speakers_by_id = {s["id"]: s for s in speakers_doc.get("speakers", []) if "id" in s}

    segments_dir = proj / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = proj / "tts-manifest.json"
    existing_by_id: dict[str, dict[str, Any]] = {}
    if manifest_path.exists():
        old = load_json(manifest_path)
        existing_by_id = {s["id"]: s for s in old.get("segments", []) if "id" in s}

    only_set = set(only) if only else None
    pending_segments: list[dict[str, Any]] = []
    manifest_by_id: dict[str, dict[str, Any]] = {}

    for seg in translation.get("segments", []):
        seg_id = seg["id"]
        speaker = str(seg.get("speaker") or "SPEAKER_00")
        text = str(seg.get("target_text") or "").strip()
        if not text:
            raise ValueError(f"Segment '{seg_id}' has empty target_text. Run 'voicedub validate' first.")

        clip_path = segments_dir / f"{seg_id}.wav"
        if only_set is not None and seg_id not in only_set and seg_id in existing_by_id and clip_path.exists():
            manifest_by_id[seg_id] = existing_by_id[seg_id]
            continue

        spk_cast = casting.get(speaker) or {}
        spk_meta = speakers_by_id.get(speaker) or {}
        global_ref_rel = spk_cast.get("ref_audio") or spk_meta.get("ref_audio") or f"refs/{speaker}.wav"
        global_ref_text = str(spk_cast.get("ref_text") or spk_meta.get("ref_text") or "").strip()

        seg_ref = seg.get("segment_ref") or {}
        seg_ref_rel = seg_ref.get("audio")
        seg_ref_wav = (proj / seg_ref_rel) if seg_ref_rel else None
        seg_ref_text = str(seg_ref.get("text") or "").strip()
        seg_ref_ok = bool(seg_ref_wav and seg_ref_wav.exists() and seg_ref_text)

        use_segment_ref = (
            (ref_mode == "segment" and seg_ref_ok)
            or (ref_mode == "auto" and seg_ref_ok and bool(seg_ref.get("eligible")))
        )
        if use_segment_ref and seg_ref_rel:
            ref_rel = str(seg_ref_rel)
            ref_text = seg_ref_text
            ref_used = "segment"
        else:
            ref_rel = str(global_ref_rel)
            ref_text = global_ref_text
            ref_used = "speaker"

        voice_override = spk_cast.get("voice_override") or voice
        energy_tag = str((seg.get("prosody") or {}).get("energy_tag") or "normal")
        instruct = str(seg.get("instruct") or "").strip() or _default_instruct(energy_tag, target_lang)

        if chosen == "mlx-custom-voice":
            preset = _pick_custom_speaker(target_lang, speaker, voice_override)
            ref_used = "preset"
            ref_rel = f"preset:{preset}"
            design_instruct = ""
        elif chosen == "mlx-voice-design":
            synth_ref_text, design_instruct = _voice_design_prompt(
                target_lang, speaker, energy_tag, spk_cast.get("voice_design") or voice
            )
            ref_used = "synthetic"
            ref_rel = _design_ref_rel(
                speaker,
                energy_tag,
                chosen_model or DEFAULT_MLX_VOICE_DESIGN_MODEL,
                synth_ref_text,
                design_instruct,
            )
            ref_text = synth_ref_text
            preset = ""
        else:
            preset = ""
            design_instruct = ""

        pending_segments.append(
            {
                "id": seg_id,
                "speaker": speaker,
                "text": text,
                "ref_wav": proj / ref_rel if not ref_rel.startswith("preset:") else proj / global_ref_rel,
                "ref_rel": ref_rel,
                "ref_text": ref_text,
                "ref_used": ref_used,
                "global_ref_wav": proj / global_ref_rel,
                "global_ref_text": global_ref_text,
                "speaker_preset": preset,
                "energy_tag": _energy(energy_tag),
                "instruct": instruct,
                "design_instruct": design_instruct,
                "voice_override": voice_override,
                "clip_path": clip_path,
            }
        )

    if chosen == "mlx-voice-design" and pending_segments:
        lang_name = _qwen_language_name(target_lang)
        # One designed reference per (speaker, energy), keyed by its path.
        synth_by_ref: dict[str, dict[str, Any]] = {}
        for p in pending_segments:
            if p["ref_rel"] not in synth_by_ref:
                synth_by_ref[p["ref_rel"]] = {
                    "speaker": p["speaker"],
                    "out": str((proj / p["ref_rel"]).resolve()),
                    "text": p["ref_text"],
                    "language_name": lang_name,
                    "instruct": p["design_instruct"],
                }
        with tempfile.TemporaryDirectory(prefix="voicedub-voicedesign-raw-") as raw_tmp:
            jobs = [
                {
                    "id": p["id"],
                    "text": p["text"],
                    "ref_audio": str((proj / p["ref_rel"]).resolve()),
                    "ref_text": p["ref_text"],
                    "raw_out": str(Path(raw_tmp) / f"{p['id']}.wav"),
                    "clip_path": str(p["clip_path"]),
                }
                for p in pending_segments
            ]
            _run_voice_design_batch(
                chosen_model or DEFAULT_MLX_VOICE_DESIGN_MODEL,
                DEFAULT_MLX_AUDIO_MODEL,
                list(synth_by_ref.values()),
                jobs,
                hw,
            )
    elif chosen == "mlx-custom-voice" and pending_segments:
        lang_name = _qwen_language_name(target_lang)
        with tempfile.TemporaryDirectory(prefix="voicedub-customvoice-raw-") as raw_tmp:
            jobs = [
                {
                    "id": p["id"],
                    "text": p["text"],
                    "speaker_preset": p["speaker_preset"],
                    "language_name": lang_name,
                    "instruct": p["instruct"],
                    "raw_out": str(Path(raw_tmp) / f"{p['id']}.wav"),
                    "clip_path": str(p["clip_path"]),
                }
                for p in pending_segments
            ]
            _run_batched_cloning_worker(chosen, chosen_model or "", jobs, hw)
    elif chosen in ("mlx-audio", "qwen-tts", "f5-tts") and pending_segments:
        with tempfile.TemporaryDirectory(prefix=f"voicedub-{chosen}-raw-") as raw_tmp:
            jobs: list[dict[str, Any]] = []
            for p in pending_segments:
                if not p["ref_wav"].exists():
                    raise FileNotFoundError(f"Speaker reference clip missing: {p['ref_wav']}")
                jobs.append(
                    {
                        "id": p["id"],
                        "text": p["text"],
                        "language": target_lang,
                        "ref_audio": str(p["ref_wav"].resolve()),
                        "ref_text": p["ref_text"],
                        "raw_out": str(Path(raw_tmp) / f"{p['id']}.wav"),
                        "clip_path": str(p["clip_path"]),
                    }
                )
            _run_batched_cloning_worker(chosen, chosen_model or "", jobs, hw)
    else:
        for p in pending_segments:
            if chosen == "mock":
                _synth_mock_wav(p["text"], target_lang, p["speaker"], p["clip_path"])
            elif chosen == "edge-tts":
                picked = _pick_edge_voice(target_lang, p["speaker"], p["voice_override"])
                _synth_edge_tts(p["text"], picked, p["clip_path"])
            elif chosen == "chatterbox":
                if not p["ref_wav"].exists():
                    raise FileNotFoundError(f"Speaker reference clip missing: {p['ref_wav']}")
                _synth_chatterbox(p["text"], p["ref_wav"], p["clip_path"], hw)
            else:
                raise ValueError(f"Unknown TTS backend: {chosen}")

    for p in pending_segments:
        seg_id = p["id"]
        clip_path = p["clip_path"]
        trimmed_dur = trim_silence_wav(clip_path, clip_path)
        if trimmed_dur <= 0.0:
            trimmed_dur = wav_duration(clip_path)
        manifest_by_id[seg_id] = {
            "id": seg_id,
            "speaker": p["speaker"],
            "audio_path": f"segments/{seg_id}.wav",
            "raw_duration_sec": round(trimmed_dur, 4),
            "sample_rate": 48000,
            "backend": chosen,
            "model": chosen_model,
            "ref_used": p["ref_used"],
            "ref_audio_path": p["ref_rel"],
            "energy_tag": p["energy_tag"],
        }
        if p["design_instruct"]:
            manifest_by_id[seg_id]["design_instruct"] = p["design_instruct"]
        elif chosen == "mlx-custom-voice":
            manifest_by_id[seg_id]["instruct"] = p["instruct"]

    lock_report: dict[str, Any] = {}
    if voice_lock and chosen in VOICE_LOCK_BACKENDS and pending_segments:
        lock_report = _enforce_voice_lock(
            pending=pending_segments,
            manifest_by_id=manifest_by_id,
            chosen=chosen,
            chosen_model=chosen_model or "",
            target_lang=target_lang,
            hw=hw,
        )

    ordered_manifest = [manifest_by_id[s["id"]] for s in translation.get("segments", []) if s["id"] in manifest_by_id]
    manifest = {
        "backend": chosen,
        "model": chosen_model,
        "ref_mode": ref_mode,
        "voice_lock": bool(voice_lock and chosen in VOICE_LOCK_BACKENDS),
        "target_language": target_lang,
        "segments": ordered_manifest,
    }
    save_json(manifest_path, manifest)

    return {
        "backend": chosen,
        "model": chosen_model,
        "ref_mode": ref_mode,
        "synthesized_count": len(pending_segments),
        "total_segments": len(ordered_manifest),
        "voice_lock": lock_report,
        "manifest_path": str(manifest_path),
    }
