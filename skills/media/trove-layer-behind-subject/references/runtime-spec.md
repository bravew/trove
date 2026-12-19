# Runtime and recovery

The launcher `scripts/run_sandwich.py` uses only the standard library until a render starts. Then it runs `scripts/pipeline.py` with the job's `.cpu` interpreter (`-E -s -B`), with npm and uv offline.

| Need | Version | Checked by |
| --- | --- | --- |
| Python | 3.12 (launcher and job envs) | `--doctor` |
| Node + npm | 24.x | `--doctor` |
| FFmpeg + ffprobe | libx264, libx265, aac, png encoders; h264, hevc, aac decoders | `--doctor` |
| uv | any recent | `--setup` only |
| Browser | Remotion-managed headless shell inside `PROJECT/remotion` | `--doctor` hashes it |

## Modes

- `--setup --project DIR [--backend rembg|sam2|track] [--duck-speech]` is the only mode that installs or downloads. It prints license notices first. It creates `.cpu` from `scripts/requirements.txt` with `--require-hashes`, downloads the selected weights and verifies SHA-256 against `scripts/mask_models.py`, adds `.sam2` and `.vad` only when they are requested, copies the Remotion template, then runs `npm ci` and `remotion browser ensure`. Locks are recorded in `.layer-runtime.json`. If a lock later changes, use a new project rather than mutating the old one.
- `--doctor` reads only. It verifies locks, weights, browser hash and package versions for the selected features.
- `--dry-run` probes the source and prints the streams, native format, schedule, smart-render eligibility and estimated space. It writes nothing.
- `--preview-frames LIST|auto` renders those layer frames and mattes, composites them, and writes stills and edge crops to `runs/run-*/qa/`. It does not encode. `auto` picks five frames at 8%, 25%, 75% and 92% of the window plus the settled reference frame (`--reference-time`, or the middle active frame).
- `scripts/sfx.py` is a standalone, standard-library tool outside the launcher. It writes a seeded 16-bit stereo WAV of whoosh, impact and shimmer cues (`kind:seconds[:gain[:length]]`) at 44.1 or 48 kHz, scaled down to a −6 dBFS peak, and prints its peak and cues as JSON. It refuses to write inside the skill directory or overwrite a file. Mix its output with `--audio-path`.
- A render writes `runs/run-*/` diagnostics. It publishes by hard-linking a QA-passed candidate to `--output`, which fails if the name already exists. It never overwrites.

Exit codes: 0 means technical success (visual, listening and HDR review stay `unchecked`), 2 means bad input or usage, 3 means a runtime or setup failure. One job runs at a time per project. `.layer.lock` holds an OS advisory lock that the render child inherits; the OS releases it when the last holder exits, so a crash leaves no stale lock. The file itself stays.

## Recovery

| Message | macOS | Linux | Windows PowerShell |
| --- | --- | --- | --- |
| install node/npm, select Node 24 | `brew install node@24`, then put `$(brew --prefix node@24)/bin` first on PATH | install Node 24 with nvm or fnm | `winget install OpenJS.NodeJS.LTS` or `nvm use 24` |
| install ffmpeg with encoders | `brew install ffmpeg` | distro ffmpeg built with libx264 and libx265 | `winget install Gyan.FFmpeg` |
| install uv | `brew install uv` | `pipx install uv` | `winget install astral-sh.uv` |
| unprepared job / changed locks | rerun `--setup` with the same feature flags in a new project | same | same |
| missing or corrupt weights | delete `PROJECT/weights/<file>` and rerun `--setup` | same | same |
| busy job | wait for the running job (check for a `pipeline.py` process); never delete `.layer.lock` to force it | same | same |
| insufficient job space | shorten the window or free disk | same | same |

Only macOS arm64 has been exercised. Linux, Windows, CUDA and MPS are **untested** until release evidence (#119) records a named host.
