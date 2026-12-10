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

`voice.model_dir` is a local folder, absolute or relative to the job. A hub ID is
rejected. One engine is loaded per run and cached clips do not load it at all.

### mlx: Apple Silicon

Download once (about 2.9 GB):

```bash
uvx --from huggingface_hub hf download mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit \
  --local-dir "$HOME/models/qwen3-customvoice"
```

```yaml
voice:
  provider: mlx
  model_dir: ~/models/qwen3-customvoice
  roles:
    pbp: {speaker: Ryan}      # English: Ryan, Aiden
    analyst: {speaker: Aiden} # Chinese: Vivian, Serena, Uncle_Fu, Dylan, Eric
```

```bash
uv run --project SKILL/scripts --with mlx-audio==0.6.10 playbreak voice JOB
```

Only CustomVoice weights work; Base and VoiceDesign are rejected. There is no voice
cloning. It needs a native arm64 Python; use `kokoro` or `offline` on Intel Macs.

### kokoro: CPU

Download and unpack once (147 MB):

```bash
curl -L -O https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-int8-multi-lang-v1_1.tar.bz2
shasum -a 256 kokoro-int8-multi-lang-v1_1.tar.bz2   # Windows: Get-FileHash
tar -xf kokoro-int8-multi-lang-v1_1.tar.bz2
```

The SHA-256 is `259c9c8bc906d6078e4e0570421885dabb68b539c2f970fcbb890a58eeaf3e9c`. In
Windows PowerShell, call `curl.exe`. The model path must not contain a comma.

```yaml
voice:
  provider: kokoro
  model_dir: ~/models/kokoro-int8-multi-lang-v1_1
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
