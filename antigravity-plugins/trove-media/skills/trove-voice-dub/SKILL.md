---
name: trove-voice-dub
description: "Dub creator, explainer, and talking-head videos between English and Chinese, Japanese, Korean, or major European languages: stem separation, speaker diarization, word-level sentence re-segmentation, duration-budgeted translation, non-cloned synthetic or preset voices, consent-gated voice cloning, bounded timing alignment, ambient recovery, and measured QA. Exports a new multi-track MP4, a standalone language soundtrack, or an extra track appended to an existing video. Not for edits that involve no translation. Use when: dub a video into another language; translate video voiceover preserving tone and timing; generate a multilingual audio track for a video; dub talking-head audio with subtitles and qa."
license: MIT
compatibility: "Requires Python 3.11-3.13 (3.12 pinned in scripts/.python-version), uv, and\nffmpeg/ffprobe on PATH. Runs on macOS (Apple Silicon MLX/MPS), Linux\n(CUDA/CPU), and Windows. Heavy ML backends run in isolated uv workers.\n"
metadata:
  trove-category: designs-media
  trove-category-label: "Designs & media"
---
<!-- AUTO-GENERATED from SKILL.md.tmpl — do not edit directly -->
<!-- Regenerate: bun run build:skills -->
> **Paths:** `[skill-dir]` is the directory that contains this SKILL.md. It is not an environment variable. Replace it with that directory's absolute path (quoted, since it may contain spaces) before you run a command or open a file.


# Voice dub

Dub videos across languages (`EN <-> ZH/JA/KO` first, plus major European
languages) while keeping music and effects, speaker identity, and natural
timing. Every stage reads and writes JSON and WAV manifests under `PROJECT`, a
new directory per job such as `./out/{slug}`.

The skill owns the speech pipeline: separation, diarization, ASR, translation
schema, TTS, alignment, mixing, and dub QA. Trimming, reframing, scoring music,
or any edit with no language change is ordinary video editing; hand it to
`trove-ffmpeg`, and check the delivered file with `trove-video-review`.

## Setup (once per install)

`[skill-dir]` is the directory holding this `SKILL.md`. Hosts rewrite
the placeholder (Cursor and others use `[skill-dir]`); resolve it to that
directory. Never write job output into the skill directory: plugin installs can
be shared or read-only. The only thing setup writes there is the uv virtual
environment (`scripts/.venv`); for a read-only install, see
[references/engine-tiers.md](references/engine-tiers.md).

```bash
uv sync --project "[skill-dir]/scripts"
```

The core install is small (`pillow`, `edge-tts`). Heavy backends (`demucs`,
`mlx-whisper`, `mlx-audio`, `faster-whisper`, `qwen-tts`, `f5-tts`,
`pyannote.audio`) are not installed here; each runs in an isolated Python 3.12
`uv` worker on first use and downloads its model then.

Check `ffmpeg -version` and `ffprobe -version`. If either is missing, stop and
tell the user how to install FFmpeg for their OS.

## Gate 1: hardware, output, voice, keys, consent

Run the diagnostics first. They are safe for agents and mask every secret:

```bash
uv run --project "[skill-dir]/scripts" voicedub doctor
uv run --project "[skill-dir]/scripts" voicedub key status --dir "$PROJECT"
```

Then confirm with the user before Stage 1. Do not pick silently.

1. **Dubbing mode:** `full-dub` (Demucs isolates music and effects, dialogue
   is replaced) or `voiceover` (ducks the original audio under the dub; fast,
   no ML).
2. **Output mode for Stage 6:**
   - `--output-mode video` (CLI default): a new multi-track MP4.
   - `--output-mode audio-track`: a standalone soundtrack such as
     `{stem}.{lang}.m4a`, loaded beside the video like an `.srt`. No video copy.
   - `--output-mode add-track`: append the new language to an existing video
     and keep its earlier audio and subtitle tracks.
3. **Voice:** cloning a real speaker needs that speaker's permission. Without
   it, use a non-cloned voice: `--backend mlx-voice-design` on Apple Silicon (a
   fully synthetic designed voice, rendered consistently by Qwen3-TTS Base),
   `--backend mlx-custom-voice` presets, or keyless `--backend edge-tts`
   anywhere (`zh-CN-YunjianNeural`, etc.). With confirmed permission, cloning
   uses Qwen3-TTS Base (`mlx-audio` on Apple Silicon, `qwen-tts` on CUDA) and
   needs `--consent-confirmed` on every Stage 4 run, `--only` patches
   included. The CLI refuses a cloning backend without it.
4. **Secrets** (only `HF_TOKEN`, for optional pyannote diarization): never ask
   for a key in chat, put it in a command, or write it to `dub.json` or the
   skill directory. Have the user run, in their own terminal,
   `uv run --project "[skill-dir]/scripts" voicedub key set HF_TOKEN`
   (it refuses non-interactive runs). If a key is pasted into chat, do not
   repeat or store it, and recommend regenerating it.

## Operating mode

- **Autonomous (default):** with a clear source, target language, and Gate 1
  answers, run Stages 1–6 end to end, including tightening any
  `needs_retranslation` lines, and deliver the output with passing QA.
- **Review:** pause at Gate 2 (after `voicedub validate`) only when the user
  wants to check `translation.json` or speaker casting first, or terminology
  is ambiguous.

## Six-stage pipeline

Read the reference for the stage you are on:

- [references/engine-tiers.md](references/engine-tiers.md): isolated `uv` workers, MLX and CUDA tiers, Edge-TTS.
- [references/translation-timing.md](references/translation-timing.md): utterance merging, character budgets, prosody hints, fixing stretch outliers.
- [references/audio-mix-qa.md](references/audio-mix-qa.md): output modes, ambient recovery, ducking, loudness, QA checks, `timeline-sheet.png`.
- [references/ethics-credits.md](references/ethics-credits.md): consent gate, disclosure lines, model licenses.

### Stage 1: prepare audio and diarize

```bash
uv run --project "[skill-dir]/scripts" voicedub prepare \
  --input "$SOURCE" --out "$PROJECT" --target-lang zh --mode full-dub
```

In `full-dub`, `--separator auto` runs Demucs (`htdemucs`) so music and
effects never bleed into speaker references. `--mode voiceover` skips ML.
With `--separator voiceover`, nothing removes the original speech, so
`full-dub` is downgraded to `voiceover` and `prepare` reports it in `warnings`.
Writes `dub.json`, `audio/source.wav`, `audio/vocals.wav`, `audio/bgm.wav`,
`speakers.json`, and initial speaker reference clips.

### Stage 2: ASR, sentence re-segmentation, emotion references

```bash
uv run --project "[skill-dir]/scripts" voicedub asr --dir "$PROJECT"
```

Transcribes with word timestamps (`mlx-whisper` on Apple Silicon,
`faster-whisper` elsewhere), then re-segments by sentence
(`resegment_by_sentences`; `--no-merge` opts out) so no line is cut
mid-sentence, while pauses of 0.75 s or more stay as breaks. Extracts a global
reference per speaker plus per-segment emotion clips (eligible at 2.5–12.0 s)
and annotates `prosody`, `internal_pauses`, and acoustic `source_islands`,
`speech_sec`, and `target_char_goal` in `transcript.json` and `translation.json`.

### Stage 3: translate and validate

Fill `PROJECT/translation.json`: `glossary`, optional `speaker_casting`, and
every segment's `target_text`. Keep the meaning, the energy
(`prosody.energy_tag`), and the pause rhythm (`internal_pauses`, via
punctuation), within each `target_char_budget`. Without `HF_TOKEN`, energy
diarization can merge a dialogue into one speaker: when the content shows two
voices, set each segment's `speaker` (for example `SPEAKER_01`) and cast it in
`speaker_casting`. A laugh, scream, or gasp with no words has nothing to
translate; list its range in `keep_source` (`[{"start": 16.6, "end": 19.4,
"reason": "shout, no words"}]`) so full-dub keeps the original sound. Then
write `target.srt` and `bilingual.srt`:

```bash
uv run --project "[skill-dir]/scripts" voicedub validate --dir "$PROJECT"
```

### Stage 4: synthesize or clone

```bash
# Non-cloned designed voice on Apple Silicon (no consent needed):
uv run --project "[skill-dir]/scripts" voicedub tts --dir "$PROJECT" --backend mlx-voice-design

# Keyless, any OS (no consent needed):
uv run --project "[skill-dir]/scripts" voicedub tts --dir "$PROJECT" --backend edge-tts

# Consented cloning with Qwen3-TTS Base, only after the user confirms permission:
uv run --project "[skill-dir]/scripts" voicedub tts --dir "$PROJECT" --ref-mode auto --consent-confirmed
```

`mlx-voice-design` designs one synthetic reference per speaker and energy
(`soft`, `normal`, `emphatic`) and clones each line from the one that matches
its `prosody.energy_tag`. Qwen3-TTS Base takes no delivery instruction, so the
reference carries the emotion. Describe each speaker in
`speaker_casting[spk]["voice_design"]` (age, gender, pitch, texture); uncast
speakers get distinct defaults, and `--voice` sets one description for every
uncast speaker. References are keyed by their description, so an edit
re-designs only that speaker. For cloning, `--ref-mode auto` uses each eligible segment's own clip
for local emotion and falls back to the speaker reference on short or quiet
lines, while automatic **voice-lock** (`--no-voice-lock` to opt out) re-renders
any clip whose spectral timbre drifts from its speaker's reference. Re-synthesize
specific lines with `--only seg_004,seg_011`.

### Stage 5: align timing

```bash
uv run --project "[skill-dir]/scripts" voicedub align --dir "$PROJECT"
```

Compresses internal TTS silences first, borrows trailing pauses (up to
0.35 s), applies pitch-preserving stretch within 0.85x–1.25x, slows underfilled
lines toward `speech_sec` (bounded by `min_tempo`), maps multi-clause dubs onto
the speaker's acoustic pauses (`--no-distribute` to opt out), mirrors per-line
loudness (±3.5 dB), and renders per-speaker stems (`audio/dialogue-{speaker}.wav`)
summed into `dialogue-dub.wav` so cross-speaker overlaps stay intact. For each line `timeline.json` marks
`"status": "needs_retranslation"`, shorten it in `translation.json` to
`recommended_max_chars`, then re-run `validate`, `tts --only {seg_id}`, and
`align` until `outliers_count` is 0. Do not re-run `prepare` or `asr` for this.

### Stage 6: export and measured QA

```bash
# Default: new multi-track MP4 (dubbed track default, original second, soft subtitles)
uv run --project "[skill-dir]/scripts" voicedub mix --dir "$PROJECT" --output-mode video --subtitles soft

# Standalone soundtrack only
uv run --project "[skill-dir]/scripts" voicedub mix --dir "$PROJECT" --output-mode audio-track

# Append a track to an existing video
uv run --project "[skill-dir]/scripts" voicedub mix --dir "$PROJECT" --output-mode add-track --video "$EXISTING_MP4"

uv run --project "[skill-dir]/scripts" voicedub qa --dir "$PROJECT"
```

- `full-dub` runs `recover_ambient_bed()`, which puts outdoor wind, wildlife,
  and room tone back into speech gaps when Demucs stripped them.
- `audio-track` tags the soundtrack with its ISO 639-2 language so VLC, IINA,
  mpv, Plex, or YouTube multi-language audio can load it.
- `add-track` copies existing streams untouched; `--set-default` makes the new
  track the default.
- `video` puts the dub on track 1 (default) and the original on track 2
  (`--no-original-track` omits it). Only `--subtitles hard` re-encodes video. MP4 defaults to `--profile balanced --codec hevc`. Use `--codec h264` for 8-bit compatibility.
  Hard subtitles require FFmpeg with libass. A standard Homebrew install uses
  `ffmpeg-full` for this step when available. Hardware decode is automatic.
  Use `--decode software` to force CPU decoding. The delivery report names the
  decoder when FFmpeg identifies it and says `auto` when it cannot confirm one.

Done means `qa/qa-report.json` has `"passed": true` (no overlaps, no stretch
past 1.25x, A/V drift under 50 ms, loudness in range) **and** you opened
`qa/timeline-sheet.png` and looked at the waveforms, stretch bars, and metrics.

## Never

- Put API keys or tokens in chat, commands, or project JSON.
- Clone a speaker's voice without the user confirming permission.
- Ship speech stretched past 1.25x; tighten the translation and patch with `--only`.
- Mark QA passed without re-running `voicedub qa` after the last edit and opening `qa/timeline-sheet.png`.

## Deliverables

- `PROJECT/dub.json`, `speakers.json`, `transcript.json`, `translation.json`, `tts-manifest.json`, `timeline.json`
- `PROJECT/source.srt`, `target.srt`, `bilingual.srt`, `CREDITS.txt`
- `PROJECT/out.mp4` (`video`), `PROJECT/{stem}.{lang}.m4a` (`audio-track`), or `PROJECT/{stem}-multilang.mp4` (`add-track`)
- `PROJECT/qa/qa-report.json` with `"passed": true`, and the inspected `PROJECT/qa/timeline-sheet.png`
