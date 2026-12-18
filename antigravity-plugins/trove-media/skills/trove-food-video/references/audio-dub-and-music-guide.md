# Audio Dub, Kitchen ASMR/Foley & Music Mixing Guide

The signature feel of a great food-channel edit comes from **three balanced layers**: clear, charismatic voiceover (your dub) + tactile kitchen textures (ASMR/foley) + clearly audible, groove-matched BGM that ducks gently under speech and drops out completely for hero crunch/sizzle reveals.

---

## 1. Syncing User-Recorded Dub to Footage

### Workflow A: Continuous Dub Track (Single Narration File)
1. Run `probe_media.py` on `dub/` to inspect `speech_segments` and `silences`.
2. Map each spoken beat in `speech_segments` to matching shots in `work/timeline.json`.
3. Adjust clip `duration` values (or insert `broll_generated/` cutaways) so visual beats land slightly ahead of or right on the spoken cue (`0.2–0.4s` lead-in feels natural).
4. Keep `dubOffset: 0` (or trim dead air at the start using `--dub-offset`).

### Workflow B: Per-Scene / Retake Dub Clips
1. Trim individual dub takes and place them at exact timeline offsets (or concatenate with silence padding matching `timeline.json` beats into `work/dub_assembled.wav` using FFmpeg `adelay` + `amix`).
2. Pass the assembled continuous `work/dub_assembled.wav` into `scripts/mix_audio.py`.

---

## 2. Local Voice Cloning, Accent Neutralization & Reusable Voice Profiles

Because users frequently switch between AI coding tools and make multiple episodes for the same channel, **never** store TTS/ASR runtimes, model weights, or voice reference clips inside `/tmp` or throwaway per-video folders. Use tool-agnostic shared user paths managed by [scripts/voice_dub.py](../scripts/voice_dub.py).

### Choosing Between TTS Engines (`chatterbox-turbo` vs `f5-tts-mlx`)
| Engine | Flag / Script | Model | Best For |
| :--- | :--- | :--- | :--- |
| **Chatterbox Turbo** (Recommended for native-English tone) | `--engine chatterbox-turbo` (`tts_chatterbox_worker.py`) | `mlx-community/chatterbox-turbo-fp16` | Cloning the speaker's vocal timbre from any recording while speaking fluent, **native-sounding American English** (even if the source recording has a strong accent). Does not require `ref_text` alignment. |
| **F5-TTS-MLX** | `--engine f5-tts-mlx` (`tts_f5_worker.py`) | `lucasnewman/f5-tts-mlx` | Preserving exact cadence/inflection from the reference clip (`ref_text` required). |

Both engines automatically trim silence (`silenceremove`) and apply gentle `atempo` cue fitting (`--max-fit-speed 1.28`) so timed cues never drift past cut points.

### Shared Directory Layout
| Purpose | Default Shared Path | Environment Override |
| :--- | :--- | :--- |
| **Shared Media Root** | `~/.local/share/ai-media/` | `AI_MEDIA_HOME` (or `$XDG_DATA_HOME/ai-media`) |
| **Voice Profiles** | `~/.local/share/ai-media/voices/<speaker-slug>/` | `$AI_MEDIA_HOME/voices/` |
| **Shared Runtimes** | `~/.local/share/ai-media/venvs/{chatterbox,tts,asr}/` | `$AI_MEDIA_HOME/venvs/` |
| **HF Model Weights** | `~/.cache/huggingface/hub/` | `HF_HOME` |

Each speaker directory stores everything required for repeatable zero-shot dubbing:
```text
~/.local/share/ai-media/voices/<speaker-slug>/
├── profile.json   # name, channel, language, ref_audio, ref_text, engine, model, timestamps
└── ref.wav        # cleaned 24 kHz mono 16-bit PCM speech sample (8–12s)
```

### Step-by-Step Repeatable Workflow
1. **Check existing local TTS / ASR & saved profiles first** (runs safely without GPU/Metal):
   ```bash
   python3 ${CLAUDE_SKILL_DIR}/scripts/voice_dub.py check
   python3 ${CLAUDE_SKILL_DIR}/scripts/voice_dub.py list-profiles
   ```
   - `check` audits `PATH`, shared `$AI_MEDIA_HOME/venvs/{chatterbox,tts,asr}`, `~/.cache/huggingface/hub`, `~/.cache/whisper`, `~/.cache/mlx`, and saved profiles.
   - If the user already has a matching runtime in an external project/venv, pass `--extra-venv /path/to/venv` or `--python /path/to/python` instead of re-downloading.
2. **Request explicit user consent before downloading missing models/runtimes**:
   - Before installing anything missing, tell the user: (a) **which model/runtime** is needed, (b) **approximate disk size**, and (c) **exact shared install location** (`~/.local/share/ai-media/venvs/<chatterbox|tts|asr>` and `~/.cache/huggingface/hub`).
   - Example consent-approved shared installs (macOS Apple Silicon):
     ```bash
     # Chatterbox Turbo (native-English cloned voice via mlx-audio)
     uv venv ~/.local/share/ai-media/venvs/chatterbox --python 3.12 && \
     uv pip install --python ~/.local/share/ai-media/venvs/chatterbox/bin/python mlx-audio soundfile

     # F5-TTS-MLX (alternative local voice cloning TTS)
     uv venv ~/.local/share/ai-media/venvs/tts --python 3.12 && \
     uv pip install --python ~/.local/share/ai-media/venvs/tts/bin/python f5-tts-mlx soundfile

     # Local ASR for transcribing new reference voice samples
     uv venv ~/.local/share/ai-media/venvs/asr --python 3.12 && \
     uv pip install --python ~/.local/share/ai-media/venvs/asr/bin/python mlx-whisper
     ```
3. **Save a reusable speaker profile right after extracting/dubbing a new voice**:
   ```bash
   python3 ${CLAUDE_SKILL_DIR}/scripts/voice_dub.py save-profile \
     --name yifei \
     --display-name "Yifei" \
     --channel "Bunny Can Cook" \
     --audio /path/to/voice_sample.m4a \
     --start 0 --duration 10.0 \
     --engine chatterbox-turbo \
     --model mlx-community/chatterbox-turbo-fp16 \
     --ref-text "Exact verbatim transcript of the 10-second reference clip."
   ```
   - **`ref.wav` best practices**: pick `8–12s` of clear, continuous speech with zero background music or heavy kitchen clatter (`save-profile` applies `highpass=f=80`, light denoise, `-18 LUFS` normalization, and resamples to `24 kHz` mono).
4. **Synthesize timed cues from the shared profile on this & future videos**:
   ```bash
   python3 ${CLAUDE_SKILL_DIR}/scripts/voice_dub.py synthesize \
     --profile yifei \
     --engine chatterbox-turbo \
     --cues dub/narration_cues.json \
     --duration 141.0 \
     --out dub/yifei_dub_16x9.wav \
     --consent-confirmed
   ```
   - Both engines clone a real speaker, so `synthesize` refuses to run without `--consent-confirmed`. Pass it only after the speaker has given permission to clone their voice; otherwise use a user-recorded voiceover.
   - *Apple Silicon runtime note*: MLX-based TTS (`chatterbox-turbo` / `f5-tts-mlx`) requires Metal GPU access when synthesizing audio, whereas `voice_dub.py check`, `list-profiles`, and `save-profile` (with `--ref-text`) run anywhere.

---

## 3. Preserving Kitchen ASMR / Foley

Never mute the camera audio completely unless it has unusable room hum or off-topic chatter. Instead:

1. **Clean Low-End Rumble**: `mix_audio.py` applies a `150 Hz` high-pass filter to the foley branch so range-hood hum and mic handling thumps disappear while crisp frequencies (chop, sizzle, crunch, olive oil glug) remain intact.
2. **Relative Levels**:
   - **Under active dub**: Keep foley around `-16 dB` to `-12 dB` (`--foley-gain -14`) so the kitchen feels alive without masking speech.
   - **During ASMR moments / pauses**: Use `--foley-boosts "START-END:6"` (adds `+6 dB` during that window) paired with `--music-drops "START-END"` so a focaccia crust crackle or garlic sizzle takes center stage.

---

## 4. Voice Processing & YouTube Loudness Target

`scripts/mix_audio.py` runs this standardized chain on your dub:
- Resample/format lock: `48000 Hz`, stereo.
- Sub-bass cleanup: `highpass=f=80`.
- Gentle room noise reduction: `afftdn=nf=-25`.
- Vocal presence & consistency: `acompressor` (`threshold=-18dB`, `ratio=3`, `attack=10ms`, `release=120ms`, `makeup=2dB`).
- Final master bus: `loudnorm` targeting **`-14.0 LUFS`** integrated loudness and **`-1.0 dBTP`** true peak (YouTube's optimal playback standard).

---

## 5. Background Music (BGM) Selection, Generation & Audible Mixing

### Match Mood & Audience
Confirm the channel's target vibe upfront:
- **`teen-pop`**: Upbeat modern pop instrumental (bright synth plucks, clean electric guitar, snappy drums, bouncy bass, ~118 BPM) — ideal for teen/young-adult creators.
- **`cozy-jazz`**: Warm acoustic jazz trio with brushed drums, upright bass, and nylon guitar (~112 BPM) — classic editorial kitchen vibe.
- **`lofi-kitchen`**: Relaxed warm electric piano & chillhop groove (~94 BPM).

### Generating Local BGM with `scripts/generate_bgm.py`
Use [scripts/generate_bgm.py](../scripts/generate_bgm.py) (`facebook/musicgen-stereo-small` with automatic MPS→CPU fallback) inside a MusicGen-capable Python venv, or pass a custom prompt:
```bash
python3 ${CLAUDE_SKILL_DIR}/scripts/generate_bgm.py \
  --style teen-pop \
  --tokens 1500 \
  --seed 42 \
  --out bgm/teen_upbeat_pop.wav
```

### Audible BGM Levels, Sidechain Ducking & Music Drops
- **Audible Default Mix (Avoid Buried Music)**: `mix_audio.py` defaults to `--bgm-gain -7.5` (`-8.0` to `-6.5 dB` works best so viewers clearly feel the groove) with smooth sidechain ducking (`--duck-threshold 0.05 --duck-ratio 2.6`) that tucks music cleanly underneath dialogue without making it vanish.
- **Intentional Music Drops (`--music-drops`)**: Schedule 1–3 drops per video (`1.5–3.5s`) at the signature ASMR moment (crust crackle, bread slicing, butter sizzle) paired with `--foley-boosts` so the contrast hits hard.
- **Avoid**: Music with busy lead vocals or harsh treble frequencies (`2–5 kHz`) that fight the narrator's voice.
