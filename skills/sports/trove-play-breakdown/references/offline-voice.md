# Offline narration

Use this when Edge TTS is unreachable or the user wants speech generated on their machine.
`playbreak voice` never installs a runtime or downloads a model, and no provider below
falls back to an online service. Do every install and download while online, with the
user's approval, then run `playbreak doctor` to see what is available.

## Pick a provider

| Provider | Runs on | Needs | Notes |
|---|---|---|---|
| `offline` | macOS, Windows | nothing extra | Resolves to `say` on macOS and `sapi` on Windows. Try this first. |
| `mlx` | Apple Silicon (Metal GPU) | `mlx-audio` and a Qwen3-TTS CustomVoice folder | Natural preset voices. |
| `kokoro` | macOS, Windows, Linux (CPU) | `sherpa-onnx` and the Kokoro v1.1 folder | English and Chinese only. |
| `file` | anywhere | recorded or externally made audio | See [audio](audio.md). |

```bash
uv run --project SKILL/scripts playbreak voice JOB --provider offline
```

`SKILL` is the directory containing SKILL.md. Set `voice.provider` in project.yaml to
keep the choice. Offline word timings are estimates: check decisive cues by ear.

## Native voices

**macOS (`say`).** With `--provider offline`, a role whose `say_voice` is not installed
gets an installed voice for the project language. Better voices are added in System
Settings → Accessibility → Spoken Content. `--provider say` uses `say_voice` as written.

**Windows (`sapi`).** Uses Windows PowerShell 5.1 and the installed SAPI desktop voices.
It does not work from WSL. Voices added in Windows Settings are not always visible to
SAPI; the error lists the ones that are. Optional role keys: `windows_voice` (exact
installed name), `windows_rate` (-10..10), `windows_volume` (0..100).

## Model providers

A model is downloaded once into a folder the user picks and is then shared by every job
and session on that computer. `playbreak voice` never downloads.

1. Run `playbreak models list`. If the model is registered and ready, use it.
2. Otherwise ask the user two things before anything is downloaded: whether to download
   it (state the size below), and which folder to save it in. Suggest a drive with free
   space. If they already have the model, ask for its folder instead. The first
   `uv run --with` below also downloads the runtime package; include it in the question.
3. Run `playbreak models voice PROVIDER --dir FOLDER`. Without `--yes` it reuses a
   complete model already in FOLDER, or prints the size, destination and free space and
   downloads nothing. Show that to the user.
4. Only after they approve, run it again with `--yes`. Files are checked against pinned
   checksums and land in `FOLDER/<model name>`. An interrupted download continues when
   the same command is rerun.

The folder is recorded per user (`~/.config/playbreak/voice-models.json`, `%APPDATA%` on
Windows, or `PLAYBREAK_CONFIG`), so later jobs need no `model_dir`. If the drive holding
it is not connected, `voice` says so instead of downloading again. `voice.model_dir` in
project.yaml overrides the registry for one job; a hub ID is rejected, and so is a folder
that contains the job. The model is loaded once per run (Kokoro keeps separate English
and Chinese engines, so mixed narration loads both), and cached clips load nothing.

### mlx: Apple Silicon

Qwen3-TTS CustomVoice 8-bit, 3.1 GB, pinned to one Hugging Face revision.

```bash
uv run --project SKILL/scripts playbreak models voice mlx --dir /Volumes/Models/playbreak
```

```yaml
voice:
  provider: mlx
  pronounce: {Yifei: Yee-fay}          # optional phonetic hint for TTS only
  roles:
    pbp: {speaker: Ryan}               # English speakers: Ryan, Aiden
    analyst: {speaker: Aiden}          # Chinese: Vivian, Serena, Uncle_Fu, Dylan, Eric
```

```bash
uv run --project SKILL/scripts --with mlx-audio==0.6.10 playbreak voice JOB
# Add `--with faster-whisper` to align local word timings offline when a local Whisper snapshot is cached
```

Under `portrait-coach`, MLX automatically passes a brisk sports-reporter `instruct` prompt
and trims edge silence unless overridden in `voice.roles.<role>.instruct` or
`voice.style: neutral`. Optional role keys: `instruct`, `temperature`, `seed`, `max_tokens`,
`trim_silence`, `tempo` (`0.85..1.25`) and `takes` (`1..12`, default 1).

`takes: N` (MLX only; other providers ignore it) synthesises N seeded takes (`seed`, `seed+101`, …). It
transcribes each one with the local faster-whisper aligner and keeps the take that says
the script most accurately, with the least dead air between words (gaps beyond 0.3 s), the
shortest speech and the most energy. Alignment always wins over an unaligned take. The
sidecar records every take's seed, accuracy, speech end, excess gap, loudness and score.
`takes > 1` needs a local Whisper snapshot (`--with faster-whisper`, `voice.align_model`).
Nothing leaves the machine. Only CustomVoice weights work; Base and VoiceDesign are rejected. There is no voice
cloning. It needs a native arm64 Python; use `kokoro` or `offline` on Intel Macs. A
complete snapshot already in the Hugging Face cache can be registered by passing its
`snapshots/<revision>` folder as `--dir`.

### kokoro: CPU

Kokoro v1.1 int8, a 147 MB download (about 440 MB free space needed while unpacking).

```bash
uv run --project SKILL/scripts playbreak models voice kokoro --dir D:\Models\playbreak
```

The model path must not contain a comma.

```yaml
voice:
  provider: kokoro
  roles:
    pbp: {kokoro_voice: af_maple, kokoro_speed: 1.1}
    analyst: {kokoro_voice: bf_vale}
```

```bash
uv run --project SKILL/scripts --with sherpa-onnx==1.13.8 playbreak voice JOB
```

Voices are `af_maple`, `af_sol`, `bf_vale` (English, all women), `zf_NNN` and `zm_NNN`
(Chinese). Set one per role, or both roles sound the same. Stay on sherpa-onnx 1.x: 2.x
skips words missing from its lexicon, such as player names. There is no GPU mode.
The Kokoro-82M weights are Apache-2.0; the espeak-ng code inside sherpa-onnx 1.x is
GPL-3.0.

## Working without a network

Run each command once while online so uv caches the project environment and any
`--with` package; add `--offline` to `uv run` afterwards. If no provider works, report
which one failed and why, and ask for narration files. Do not deliver a silent video as
a substitute.
