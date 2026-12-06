# Engine Tiers & Isolated ML Workers

VoiceDub keeps its core environment ultra-lean (`pillow`, `edge-tts`) on Python `3.12` (`.python-version`) and launches heavy Tier 1 ML backends in isolated `uv run --no-project --python 3.12 --with ...` workers (`voicedub/runners.py`). That prevents `torch`, `transformers`, `mlx`, and `pyannote.audio` version conflicts while loading each model once per stage.

Workers start with a clean environment: `worker_env()` drops managed API keys, any active virtualenv, and `PYTHONPATH`, `PYTHONSTARTUP`, and `PYTHONUSERBASE`. An inherited `PYTHONPATH` with an empty entry puts the current directory on `sys.path`, and from inside the package that let `voicedub/secrets.py` shadow the standard library `secrets` module.

## Tier Summary

| Stage | Tier 0 (Zero-Key / Universal) | Tier 1A (macOS Apple Silicon) | Tier 1B (CUDA Linux) |
| :--- | :--- | :--- | :--- |
| **Stem Separation** | `voiceover` (ducks original audio) | `demucs` (`htdemucs`, MPS/CPU via `uv`) | `demucs` (`htdemucs`, CUDA via `uv`) |
| **Diarization** | `energy` (adaptive VAD + ZCR) | `pyannote` (MPS, needs `HF_TOKEN`) or `energy` | `pyannote` (CUDA, needs `HF_TOKEN`) or `energy` |
| **ASR** | `faster-whisper` (`int8` CPU via `uv`) | `mlx-whisper` (`large-v3-turbo` via `uv`) | `faster-whisper` (`float16` CUDA via `uv`) |
| **Translation** | Host AI Agent (`translation.json`) | Host AI Agent (`translation.json`) | Host AI Agent (`translation.json`) |
| **TTS / Cloning** | `edge-tts` (keyless neural voices) | `mlx-audio` (`Qwen3-TTS-12Hz-0.6B-Base-8bit` cloning) or non-cloned `mlx-voice-design` (`VoiceDesign-8bit` -> `0.6B-Base-8bit`) | `qwen-tts` (`Qwen/Qwen3-TTS-12Hz-0.6B-Base`) or `f5-tts` |
| **Time Stretch** | FFmpeg `atempo` / `rubberband` | FFmpeg `atempo` / `rubberband` | FFmpeg `atempo` / `rubberband` |

## Cross-Lingual Emotion & Cloning Strategy (EN <-> CJK + European)

- Default cloning engine is **Qwen3-TTS Base** (`mlx-audio` on Apple Silicon, `qwen-tts` on CUDA), selected for strong `EN <-> ZH/JA/KO` + European cross-lingual timbre and prosody preservation.
- Stage 1 (`voicedub prepare --mode full-dub`) runs Demucs (`htdemucs` via isolated `uv`) by default so background music/SFX never bleed into speaker references.
- Stage 2 (`voicedub asr`) automatically extracts **both** global speaker `(ref_audio, ref_text)` (`refs/SPEAKER_XX.wav`) and clean per-segment emotion clips (`refs/seg_NNN.wav` + `source_text`, marked `eligible: true` for `2.5–12.0 s` active lines).
- Stage 4 (`voicedub tts --ref-mode auto`) loads Qwen3-TTS Base **once** per batch and uses per-segment emotion refs wherever eligible, falling back to the global speaker ref on short/quiet lines (`--ref-mode segment|speaker` to override).

## Base Setup

`$SKILL_DIR` is the directory holding `SKILL.md`; the Python project lives in its `scripts/` folder.

```bash
uv sync --project "$SKILL_DIR/scripts"
```

`uv` puts the virtual environment in `scripts/.venv`. When the skill directory is read-only, point it elsewhere for every command (the variable affects only that command):

```bash
UV_PROJECT_ENVIRONMENT="$HOME/.cache/trove-voice-dub/venv" uv sync --project "$SKILL_DIR/scripts"
UV_PROJECT_ENVIRONMENT="$HOME/.cache/trove-voice-dub/venv" uv run --project "$SKILL_DIR/scripts" voicedub doctor
```

`chatterbox` is not an isolated worker: `voicedub tts --backend chatterbox` imports it in-process, so it works only after the user installs it into the project environment. It is a cloning backend and needs `--consent-confirmed` like the others.

Check detected hardware & recommended backends:

```bash
uv run --project "$SKILL_DIR/scripts" voicedub doctor
```

## Optional `pyannote.audio` Multi-Speaker Diarization

Requires accepting Hugging Face model terms for `pyannote/speaker-diarization-3.1` and storing your token securely:

```bash
uv run --project "$SKILL_DIR/scripts" voicedub key set HF_TOKEN
```
