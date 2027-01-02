# OpenFilm plugin for Trove auto-cut and travel maps

**Status:** Rewritten for the OpenFilm plugin approach. Waiting for approval. Nothing here is implemented.
**Written:** 2026-12-30 (first draft the same day; replaced after the user chose the plugin route)
**Trove baseline:** `main` at `93dff6c` (`v2026.12.30`)
**OpenFilm baseline:** installed app `0.6.1`; fork `bravew/openfilm` at `8c7b6d4d`

`$SAMPLE` is the OpenFilm project used as evidence. It holds private family
footage. Keep its path, frames and transcripts out of commits, fixtures and issues.

## 1. Goal and decisions

People install an **Auto-cut for OpenFilm** plugin from `bravew/trove`. It adds:

- One command to turn a Trove rough cut (`JOB`) into an editable OpenFilm film.
- Map making that works from inside OpenFilm's chat.
- A small page in OpenFilm with **Open in Cut**, **Re-export** and job status.

It lives in `bravew/trove` at a top-level `openfilm/` folder. Two local ways put
it in `~/Movies/OpenFilm/Skills/`: `./setup --host openfilm` (which runs
`openfilm/install.mjs`), or OpenFilm's own command
`openfilm skill add https://github.com/bravew/trove/tree/main/openfilm/autocut`
(a local path to `openfilm/autocut` also works). Both were tested against
OpenFilm's `addSkillFrom` / `addSkills`: `plugin.json` is read as a plugin, so
`server.mjs`, `bin` commands and `skills/` are all kept. It is **not** distributed
through Trove's `marketplace.json` or host adapters.

Either way, the user then switches the plugin on under **Mine in Community** and
allows it to run code and write project files. Only plugins from OpenFilm's own
index that its index marks `trusted` run without that click.

A third option for later is a **custom OpenFilm Community index** (`index.json`
served over HTTPS from `bravew/trove` or Pages, added in OpenFilm's settings).
Users would then find it in Discover with version updates. OpenFilm caps a
catalog listing at 20 MB, so a listing could not bundle map view (~38 MB); its
runtime would download on first use.

### Decisions made by the user

| Question | Decision |
|---|---|
| Where the plugin code lives | In `bravew/trove`, in a top-level `openfilm/` folder |
| How it is installed | Copied to `~/Movies/OpenFilm/Skills`, then switched on in OpenFilm |
| Which file leads once opened in Cut | `film.html`. A later export keeps the user's hand edits. |
| What may change in OpenFilm | Nothing. Trove code only. |
| How maps appear | Rendered MP4 video clips |
| Trove's skills in other IDEs | Unchanged. They must keep working in Claude Code, Codex and the other hosts. |

### Not in this plan

- Publishing the plugin to OpenFilm's Community. OpenFilm's publish scan
  currently reports many findings on Trove's skill folders. Local install avoids
  that, and nothing about the plugin's design prevents publishing later.
- Adding OpenFilm to Trove's marketplace or host-adapter list. That would be a
  ninth host projection, and we do not need one.
- Live map pages in the timeline, or reading Cut edits back into `timeline.json`.

## 2. Research findings

### How OpenFilm handles an installed plugin

Checked in OpenFilm's source (`packages/openfilm/src/skills.mjs`,
`src/actions.mjs`, `src/action-run.mjs`, `src/plugin-commands.mjs`,
`studio/plugin-command.mjs`, `studio/server/plugin-hooks.mjs`).

- `readSkill` sees a folder's `plugin.json` and builds a plugin entry with its
  `skills/<name>/SKILL.md`, its `package.json` `bin` commands, `server.mjs` and
  `actions`.
- OpenFilm's skills list also brings a plugin's skills to the agents it knows
  about. The user switches the plugin on under **Mine in Community** and clicks
  **Allow running code** and **Allow writing files**. Until then, `server.mjs`
  does not run, hooks are ignored and `openfilm <plugin>` refuses to run.
- **Actions run in their own Node process**, with no overall timeout, started
  with OpenFilm's own Node. They do not block the shared plugin host and do not
  hit its 5-second freeze watchdog. Cancelling cancels the process
  (`runApart` passes `signal`). An action returns `{ ok, lines, data, pictures }`.
  `actions.json` style limits do not apply; descriptions are cut at 200
  characters only for `title`.
- Every action is reachable three ways with one implementation: an `openfilm
  <plugin> <action>` command, an agent tool through `openfilm mcp`, and a Studio
  HTTP call `/api/actions` that a page can trigger.
- Actions and `bin` commands import `library('film')` from `openfilm/plugin-command`.
  That loads the **same film library module Studio uses**. `plugins/cut/add.mjs`
  does this, calls `editProjectFilm(root, rev, ops, { asRead: true })` and retries
  on conflict.
- `changeProjectFilm(root, change, edit)` in that library merges the caller's
  change onto Studio's current film under Studio's write lock, keeps the
  person's edits and writes atomically. `filmHtml(value, current.text)`
  preserves formatting outside what changed. An invalid `film.html` is never
  overwritten.
- OpenFilm already bundles `ffmpeg`, a full Chrome, Node and `playwright-core`
  (`1.64.1` in the kernel, `^1.65.1` in mapview; compatible). It does **not**
  bundle Python or `uv`.

### What went wrong in the sample project (`$SAMPLE`)

| Observed | Why | How this plugin fixes it |
|---|---|---|
| Cut had nothing to open | `film.html` was never written | `autocut` action writes it |
| The user could not find maps or the preview | The job was put in `.openfilm/`, which Studio never serves | The job goes in a visible folder and finished maps go in `assets/` |
| Maps were standalone, never in the film | No bridge from renders to Cut | The plugin places rendered maps as clips |
| The agent copied the map renderer into the project | `npm ci` in the skill folder failed inside the agent sandbox | `server.mjs` and actions run outside the agent sandbox, so `npm ci` works in the plugin folder |
| The agent fought the `uv` cache | Same sandbox rule | Actions are outside the sandbox; `UV_CACHE_DIR` is the plugin's own folder |

### Trial results on the real sample timeline

A throwaway converter turned `$SAMPLE`'s `timeline.json` (40 videos, 150 photos,
21 titles, 15 min 38 s) into `film.html` and ran OpenFilm's `film look`:

| Test | Result |
|---|---|
| `openfilm film look --check` | Passed |
| Six frames drawn twice in shuffled order, `.MTS` clips left out | Identical both times; camera sound mixed |
| `.MTS` clip, linked or copied into the project | **Fails**: `DEMUXER_ERROR_COULD_NOT_OPEN` |
| Same `.MTS` rewrapped to MP4 (`-c:v copy`, audio to AAC) | Draws correctly; audio present |
| `.AVI` time-lapse (MJPEG) | Draws correctly |
| Upright photo with `object-fit: cover` | Crops, unlike Trove |
| Upright photo with `contain` and `--of-fill: blur 60` | Matches Trove's blurred backdrop |
| Dissolve head on the track above, `data-link` shared, `fade:[N,0]` | Draws correctly |

Not yet tested: Cut itself, title pages, music ducking, colour LUTs, and merge
behaviour across a Studio restart.

### Trove constraints

- `trove-auto-cut/SKILL.md` is at **4,996 of 5,000** body tokens.
- `trove-auto-cut` Python is **about 28,700 lines** in `roughcut/`, needs Python
  `3.12`, `numpy`, `pillow`, `pillow-heif`, `opentimelineio` and `pysilero-vad`.
  It is wrapped, not rewritten.
- Mapview's scripts are about **38 MB** without `node_modules`, and it calls
  `ffmpeg` and `ffprobe` by name on `PATH` (`lib/env.mjs:136`). OpenFilm's
  `ffmpeg` lives in the app's `Resources/runtime/ffmpeg/` folder and is not on
  the agent's `PATH`.
- Trove's `validate.ts` walks `skills/` looking for `SKILL.md.tmpl` and
  `SKILL.md` (`validateSkillTemplates`), and `gen-skills.ts` only reads
  `SKILL.md.tmpl` under `skills/`. A top-level `openfilm/` folder with plain
  `SKILL.md` files is invisible to Trove's build and validator. **CP1 tests this
  explicitly**, because it is an assumption we want proven, not assumed.

## 3. Design

### Folder layout in Trove

```text
openfilm/
  autocut/                        plugin root; name in plugin.json: "trove-autocut"
    plugin.json                   Agent Plugins 1.0 + extensions["dev.openfilm"]
    package.json                  { "name": "trove-autocut", "type": "module", "private": true }
    icon.svg
    bridge.mjs                    actions: bridge check, roughcut, map, export, status, open-in-cut
    python-bridge/                small Python package that turns timeline.json into film structure
      trove_openfilm/{__init__,filmplan,media,titles,audio}.py
      pyproject.toml
    runtime/                      mapview scripts + assets/templates, copied from trove-video-mapview at install
    skills/
      trove-autocut/SKILL.md      short OpenFilm-specific instructions
      trove-autocut/references/   (skills support dirs)
  install.mjs                     copies openfilm/autocut to ~/Movies/OpenFilm/Skills/trove-autocut
  README.md                       install and troubleshooting, OpenFilm versions tested
```

`setup` gets `--host openfilm`. It runs `node openfilm/install.mjs`, and
`--uninstall` removes only that folder after moving it to the Trash.
`install.mjs` also refreshes `runtime/` from the repo's
`skills/media/trove-video-mapview/{scripts,assets}` (excluding `node_modules`).
If mapview's `scripts/node_modules` exists it is copied, so no `npm ci` is needed
on install.

When someone installs with `openfilm skill add` from GitHub, only
`openfilm/autocut/` is fetched and `install.mjs` never runs. So `bridge.mjs`'s
`install-runtime` action must also be able to fetch map view's `scripts/` and
`assets/` (without `node_modules`, and without running mapview's `npm ci` until
the action runs) from `bravew/trove` at a pinned tag or commit into `runtime/`.
Both install routes converge on the same `runtime/` folder.

### `plugin.json` essentials

- Top level: `$schema` `https://agent-plugins.org/schemas/1.0.0/plugin.schema.json`
  (note `.schema.json`: with `plugin.json` at the end, OpenFilm's `readManifest`
  rejects it and silently falls back to treating the folder as a skill, losing
  `server.mjs` and `bin` commands),
  `name: "trove-autocut"`, `version`, `description`, `author`, `license`.
- `extensions["dev.openfilm"]`:
  - `title` and `summary` in `en`, `zh-CN` and the other usual languages.
  - `requires: ["film"]` (so `library('film')` is allowed and the film library is on).
  - `permissions.files`: `{ "patterns": ["film.html", "assets/**", "autocut/**", "maps/**"], "why": … }`.
  - `hooks`: `{ "notes": true, "summary": ["autocut/*.json"] }`. `merge` is **not**
    listed, because the film library already merges `film.html` first.
  - `actions` with `effects: "write"` (`roughcut`, `map`, `export`, `install-runtime`)
    or `"read"` (`status`, `doctor`). Each declares `input` JSON Schema, `args`
    and `run: "bridge.mjs#<fn>"`.

### Why actions run Python, and how long jobs are handled

An action process has no timeout, so `bridge.mjs` runs `autocut` directly with
`child_process.spawn` and streams its output to `context.say`. One action =
one Trove command. That gives an agent or the page clear steps (`roughcut ingest`,
`storyboard build`, `preview`, `map …`, `export`) instead of one uninterruptible
hour-long call.

For `install-runtime` and the long `preview` or `export` commands, `bridge.mjs`:

1. Runs with `UV_CACHE_DIR`, `UV_PYTHON_INSTALL_DIR` and `npm_config_cache` set to
   a folder **outside** the plugin folder under `~/Library/Application Support/OpenFilm/trove-autocut-cache/`
   (so reinstalling the plugin never re-downloads Python packages).
2. Runs `uv python install 3.12` and `uv sync --frozen --project <runtime>/pyproject`
   on first use (`install-runtime` action, with clear progress lines).
3. Puts OpenFilm's bundled `ffmpeg` directory first on `PATH` for mapview
   subprocesses. Found through `ffmpeg` exported by `openfilm/plugin-command`
   (or the `Resources/runtime/ffmpeg` folder beside the running app).
4. Passes `GOOGLE_MAPS_API_KEY` through only if the user's environment or the
   user's credential store already has it. The plugin never asks for a key in
   chat and never writes it to any project file. On macOS the plugin's Python or
   Node scripts can read the same Keychain item `trove-video-mapview`'s
   `key.mjs` writes, because `key.mjs` reads it from the same login keychain
   without a sandbox restriction.

### Python bridge: `JOB` to `film.html` structure

Python (`python-bridge/`) reads `timeline.json` and `media.json` and produces a
JSON document describing tracks, clips, styles, keyframes and overrides. It runs
with the plugin's `uv` environment and imports `roughcut` (`picture`,
`mixplan`, `photos`, `labelfilm`, `color`) so the math is shared with Trove rather
than copied. It does **not** write `film.html`.

JavaScript (`bridge.mjs` plus `film-apply.mjs`) receives that JSON and writes it
through `library('film')`:

- `editProjectFilm` for new films and for inserting maps.
- `changeProjectFilm(root, (value) => mergeInto(value, planned))` for updating
  an existing film. Because `changeProjectFilm` merges on Studio's current
  state, it retries when Studio changes the file and never clobbers Studio.

The Python side also writes `JOB/openfilm/base-plan.json`, the exact plan last
applied. JavaScript computes a three-way diff by clip `id` between
`base-plan.json`, the current `value` from Studio, and the new plan.

| Current `film.html` vs `base-plan.json` | Result |
|---|---|
| Missing | Build the film and apply it |
| Unchanged (Studio reformatting only) | Apply the new plan |
| Changed only where the new plan is unchanged | Keep all user changes; apply new Trove changes |
| Both changed the same clip's timing or track, or the user split/reordered main-track clips | Apply everything that does not conflict, list the conflicts, and keep the user's side. Also save the full new plan to `JOB/exports/r<N>/openfilm/plan.json` so nothing is lost |

If `film.html` was not written by Trove at all (no Trove marker in
`data-autocut-revision` on the body or first clip), write the new film to
`timelines/trove-r<N>/film.html` (using `writeFile` with an atomic temp name)
and tell the user where it is. OpenFilm opens extra timelines from
`timelines/<name>/film.html`.

Clip `id` is Trove's item `id` (already `^[a-z0-9_-]{1,32}$`), with a suffix
like `id-h` for dissolve heads, so links `film.html#<id>` and `data-link` work.
The film carries `data-autocut-revision="<N>"` on `<body>` (check with
`openfilm film look --check` in CP1; if `<body>` attributes other than known
ones are rejected, put `data-autocut-revision` on the first clip, since `data-*`
on clips is allowed).

### Mapping

| Trove | OpenFilm |
|---|---|
| `size` | `viewport` |
| `rate` | Not stored in `film.html`. Returned in `data` and written in the export report for OpenFilm's Export dialog. |
| Video `clip` | `<video>` with `#t=in,out` |
| `photo` full-screen (`fills_frame`) | `<img>` with `object-fit: cover` |
| `photo` upright | `<img>` with `object-fit: contain` and `--of-fill: blur 60` |
| Photo `move` and `focus` | Keyframe animations named `<id>--scale` and `<id>--translate` (Cut shows these as draggable keyframes), sampled from `picture.move_box` |
| Dissolve of `N` frames centred on cut `C` | Outgoing extended to `C - N//2 + N`; incoming head on the track above from `C - N//2` for `N` frames with `fade:[N/rate, 0]` and the same `data-link`; incoming remainder on the main track. Handles from `picture.reach`. Shorten if source handles are short and note it in the loss report. |
| `title` | `<iframe>` page built from `assets/labels/label.html` using `labelfilm.scene_of` and `photoclip`'s font-face injection, plus `window.film = { ready, duration, frame(t) { return window.seek(t) } }`. Edit text through page overrides `text` selectors on `.line.main` and `.line.more`, and record in the skill that editing the scene's words also works through overrides |
| Galleries, collages, snapshots, bookends | Baked MP4 per item (`photos.bake_for_export` and `render_segment` helpers, as `export_otio` uses). Movable and trimmable, not editable inside |
| Colour on video | `.cube` from `Grader` in `--of-lut` (`style="--of-lut: url(…)"`, files under `assets/trove-autocut/looks/`) |
| Colour on photos and log/HLG sources | `color.graded_copy` (H.264 for compatibility) |
| Clip `gain` dB and `mute` | `volume` (`10**(gain/20)`, 0 for mute) |
| Music and ducking | `<audio>` on its own track, `data-sound-role="music"`, with `volume` points sampled from `mixplan.gains` |
| Final loudness normalisation | Not applied live; listed in the loss report |

**Volume point timing (verified in `SPEC.md`).** Volume points are in **seconds
of the media file, the same numbers as `#t=`**, not seconds from the start of
the clip. Each point's level is `baseVolume * mixGain(t)`. Between points
OpenFilm changes the cube root of the gain at a steady rate. Sampling
`mixplan.gains` every 0.25 s (and at each ramp boundary) is accurate to within a
fraction of a dB. Keep at most 1000 points per clip. Compute the mix gain by
calling `mixplan` on the whole timeline and slicing per music item, then convert
time to source seconds with `in + (t_clip) * speed`.

### Playable copies

Python (`media.py`) probes with `ffprobe` and classifies:

- MPEG-TS (`.mts`, `.m2ts`) or codec not browser-safe, or audio codec AC3/E-AC3
  inside MP4 → rewrap with `-c:v copy -c:a aac` (or H.264 encode when video is
  HEVC 10-bit or interlaced). Time stamps are reset with `-output_ts_offset` so
  source in-points still line up. **CP1 must verify the 1.04 s start offset of
  the sample's `.MTS`**, because OpenFilm's own `.MTS` handling corrects recorder
  clocks in its own way.
- Already-safe `.mp4` (H.264/H.265 8-bit with AAC), `.jpg`/`.png` photos → use
  the file in place.
- `.ARW` raw photos or `.heic` → convert to JPEG once with Trove's `load_photo`
  (honouring rotation), into `assets/trove-autocut/media/`.

Files outside the project are copied (clonefile when available) into
`assets/trove-autocut/media/` keyed by content hash. Files already inside the
project and browser-safe are referenced in place. Never symlink.

### Maps

- `map` action wraps `route.mjs` and `render.mjs` from `runtime/` (the same code
  as `trove-video-mapview`), writing projects to `<project>/maps/<name>/` so
  users can find them and Studio serves them.
- Output MP4 goes to `<project>/maps/<name>/out.mp4` (or `beijing-3d-4k.mp4` as
  named by `--out`) and is placed with `openfilm cut add maps/<name>/<file>.mp4`
  or `insert` ops from `library('film')`.
- Also supports placing an already-rendered map from `JOB/maps/<name>/<file>.mp4`
  into the film at a chosen time or after a chosen scene's last clip.

### Skills for the agent in OpenFilm

Two short `SKILL.md` files inside the plugin, written directly for OpenFilm
(no `${CLAUDE_SKILL_DIR}` token):

1. `skills/trove-autocut/SKILL.md` — teaches the agent to call
   `openfilm trove-autocut roughcut|export|map|status`, tells it that `film.html`
   leads once exported, that `.openfilm` is hidden, and that the job lives in
   `<project>/autocut/<name>/`. All `<project>` paths are relative to the
   project, which OpenFilm's agents already write in.
2. No second skill needed for maps: put map instructions in a `references/maps.md`
   of the same skill to stay within description limits. Plugin skills get their
   own uid under the plugin, so they do not collide with the Trove marketplace's
   `trove-auto-cut` or `trove-video-mapview`.

The existing Trove skills are **not modified at all** in this plan, except:

- `ingest.py` should skip any folder containing a marker file
  `.trove-openfilm-output` (created inside `assets/trove-autocut` and `maps` only
  when that folder is inside the media folder being ingested). Two lines, tested
  on both sides.
- A short paragraph in `trove-auto-cut` reference docs pointing to the OpenFilm
  plugin if someone wants Cut editing.

## 4. Keeping Claude Code and Codex working

1. `openfilm/` is a top-level folder. No host config, marketplace manifest,
   `plugin.yaml` or skill template references it. Verified by running the full
   build, validation and tests in CP1 and CP6.
2. `./setup` changes are opt-in (`--host openfilm` only) and never run by default
   auto-detect unless OpenFilm is present and the user asks.
3. The only change to `trove-auto-cut` code is the marker-folder skip in
   `ingest.py`, which is a no-op on every existing folder.

## 5. Throughput checkpoint

1. **Blocking first step:** CP1 (packaging, install, permission flow and a
   minimal end-to-end straight-cut film). It proves folder discovery, `actions`,
   `library('film')`, the `uv` runtime and the Trove build ignore together.
2. **Independent workstreams after CP1:** CP2 (picture, dissolves, colour),
   CP3 (titles and music), CP4 (maps and `runtime/` refresh). Disjoint Python
   and JS modules.
3. **Shared mutable state:** `bridge.mjs` (CP1 creates dispatch for all actions;
   later checkpoints add separate files imported by it), `plugin.json` (CP1
   writes all action declarations up front with stub implementations), and
   `setup` (touched only in CP1).
4. **Smallest safe decomposition:** six checkpoints. Picture and sound are
   separate because they are verified by different senses and fixtures.

## 6. Checkpoints

Each checkpoint runs, from Trove root:

```sh
bun run build && bun run validate && bun test
OPENFILM_ROOT="${OPENFILM_ROOT:-$PWD/../openfilm}"
OPENFILM_PLUGINS="$OPENFILM_ROOT/plugins" node --import "$OPENFILM_ROOT/packages/openfilm/src/kernel-names.mjs" \
  --test openfilm/checks/*.check.mjs
```

Use OpenFilm's own Node or system Node ≥ 20. If the OpenFilm checkout is not
beside Trove, export `OPENFILM_ROOT` with its absolute path first. The preload
and `OPENFILM_PLUGINS` let the checks resolve `library('film')`.

### CP1. Install, permissions and a straight-cut film in Cut

- **Touches:** new `openfilm/autocut/{plugin.json,package.json,icon.svg,bridge.mjs,film-apply.mjs,uv-env.mjs}`,
  `openfilm/autocut/python-bridge/` (skeleton `filmplan.py`, `media.py`),
  `openfilm/autocut/skills/trove-autocut/SKILL.md`, `openfilm/install.mjs`,
  `setup` (`--host openfilm` and `--uninstall` handling), `openfilm/checks/`.
- **Result:** `./setup --host openfilm` installs to a temporary `HOME` (test mode)
  or the real `~/Movies/OpenFilm/Skills/`. In OpenFilm, `openfilm trove-autocut doctor`
  reports the Python environment status. `openfilm trove-autocut install-runtime`
  installs Python 3.12 and Trove's Python dependencies into OpenFilm's cache.
  `openfilm trove-autocut export --job JOB` writes a straight-cut `film.html`
  with videos, safe photos, existing map videos, playable copies for `.MTS`, and
  an export report. Dissolves, titles and colour are listed in the report as not
  yet applied. Refuses to overwrite an existing `film.html` unless it is one it
  wrote itself.
- **Verify:**
  - `openfilm publish --help` or `checkPlugin` from `plugin-check.mjs` reports no
    `errors` for the plugin folder.
  - `bun run build && bun run validate` pass with `openfilm/` present.
  - Install into a temporary HOME; verify with a script using OpenFilm's
    `listSkills` and `pluginCommand` (with `pluginRuns` and `pluginWrites` set in
    a temporary prefs file) that `openfilm trove-autocut doctor` executes outside
    the project sandbox.
  - `openfilm film look --check` on a fixture project passes. `film look` draws
    an `.MTS` shot from the sample (copied into a scratch project) and confirms
    the frame at `#t=in` matches the original `.MTS` frame at `in` within
    tolerance (checked with ffmpeg PSNR or pixel diff).
  - Confirm that `<body data-autocut-revision="…">` (or clip attribute fallback)
    passes `film look --check`.

### CP2. Picture, dissolves and colour

- **Touches:** `python-bridge/trove_openfilm/{filmplan,picture}.py`,
  `film-apply.mjs`, `python-bridge/tests/test_picture.py`.
- **Result:** dissolves, photo moves with focus, blurred backdrops for upright
  photos, baked galleries/collages, and colour (`--of-lut` for video, graded
  copies for photos) all appear in the film.
- **Verify:**
  - Unit tests for dissolve math: odd/even `N`, first and last items, source too
    short for handles, two dissolves next to each other (tracks never overlap).
  - On a scratch project built from `$SAMPLE` (where every photo move and 149
    dissolves are real), run `film look` at 12 chosen moments and compare with
    `preview.mp4` at the same times. Record PSNR; require framing match (photo
    borders within 1%) and inspect a contact sheet by eye. Mid-dissolve frames
    must blend, not show a cut.
  - Unit tests verify `--of-lut` file paths exist and that photos use graded
    copies when `color.json` is present.

### CP3. Editable titles and music that ducks

- **Touches:** `python-bridge/trove_openfilm/{titles,audio}.py`,
  `film-apply.mjs`, `python-bridge/tests/test_titles_audio.py`.
- **Result:** titles are page clips whose words can be edited in OpenFilm with
  overrides. Music sits on its own track and ducks under speech, matching Trove's
  `mixplan` plan.
- **Verify:**
  - Build pages with `labelfilm.scene_of` and font embedding; confirm
    `window.film.ready` and `window.film.frame(t)` work with OpenFilm's page
    rules (`film look --check` plus `film look` at 0.2 s, mid and end of a title).
    Confirm text edits via page overrides `text` show in `film look` (and if
    OpenFilm cannot target `.line.main` inside this page because text is built
    in JS, adapt `label.html` copy into a small bridge script that exposes
    override-friendly selectors and honours `t`/`s` from page overrides).
  - Unit tests compare the exported music gain curve sampled at 0.1 s against
    `mixplan.gains`, max deviation < 0.5 dB, and ≤ 1000 points.
  - A synthetic fixture with speech in one shot: `film look` sound sheet shows
    music drop under the speech span and return after it.

### CP4. Maps inside OpenFilm

- **Touches:** `openfilm/install.mjs` (copies `runtime/` from `trove-video-mapview`),
  `bridge.mjs` (`map` action), `openfilm/map-runner.mjs`, `film-apply.mjs`
  (place map at a time or before a scene), `openfilm/checks/map.check.mjs`.
- **Result:** an agent or the user can plan, render (offline, maplibre or google
  engine, 1080p or 4K) and place a map into the open Cut film in one command,
  with `sfx.wav` attached, and maps are saved in visible `maps/` folders in the
  project.
- **Verify:**
  - Offline cartoon map renders end to end on a test machine in a temporary
    project and is placed in `film.html`. `openfilm film look <t>` draws it and
    shows its sound in the mix.
  - Google 3D map renders only when the user already configured a key
    (credential store or env). No key ever appears in `trip.json`, `route.json`,
    `film.html` or plugin files. Test with a dummy key in env.
  - Placing a map while Studio is open appears in Cut without restarting.

### CP5. Re-export keeps hand edits

- **Touches:** `film-merge.mjs` (three-way merge by clip id between
  `base-plan.json`, Studio's current `value`, and the new plan),
  `python-bridge/.../filmplan.py` (`mergeBase` output), tests.
- **Result:** the table in §3 is implemented. Users can keep working in Cut while
  Trove refines the storyboard.
- **Verify:**
  - Automated tests for every row, including: user trims a shot, user deletes a
    title, user drags a photo's keyframe, user moves a clip, Trove changes a
    different shot, Trove and user both move the same shot (user wins, conflict
    reported).
  - Live Studio test: open a scratch project in OpenFilm, make the edits above in
    the Cut panel, run a Trove storyboard revision, re-run export, and verify
    the user's edits remain in Cut and in `film.html`. Restart OpenFilm between
    editing and re-exporting and repeat once.
  - Running export twice with no changes produces the same `film.html` text
    byte for byte (`changeProjectFilm` returning no-op when nothing changed).

### CP6. Agent experience and regression in Codex and Claude Code

- **Touches:** `skills/trove-autocut/SKILL.md`, `references/` for maps,
  `openfilm/README.md`, `ingest.py` (skip `.trove-openfilm-output` folders),
  `skills/media/trove-auto-cut/references/export-matrix.md` (mention plugin),
  `tests/python/trove-auto-cut/test_ingest.py`.
- **Result:**
  - In OpenFilm's chat, with the plugin switched on, asking "make a rough cut
    of these clips and put it on the timeline, with a map from Shanghai to
    Beijing" works end to end and lands in Cut.
  - Existing IDEs behave exactly as before.
- **Verify:**
  - Full Trove CI checks: `bun run verify:generated`, `bun run validate`,
    `bun run validate:claude-manifests`, `bun run test:acceptance:artifacts`,
    `bun run test:acceptance:setup`, `bun test`, `bun run eval:changed`.
  - In Codex (with the Trove marketplace plugin installed as today) outside
    OpenFilm: run a small ingest → storyboard → preview → `export --to mp4` and
    `--to resolve`, and render one map offline. Confirm outputs are identical
    to the pre-change baseline on the same fixture.
  - In Claude Code on the same fixture, same check.
  - In OpenFilm's chat on a scratch copy of `$SAMPLE` (using the agent's normal
    tools and permissions, plus allowing our plugin): rough cut from the
    existing job exported to Cut, maps placed and visible under `maps/`, a trim
    and title edit in Cut, and a short 4K render through OpenFilm's Export that
    plays cleanly.

## 7. Risks

| Risk | Mitigation |
|---|---|
| Mapview's `playwright-core ^1.65.1` and OpenFilm's Chrome build mismatch | Mapview falls back to `findChromeExecutable()` for system Chrome/Edge. CP4 tests which browser path works on macOS and Windows before relying on it |
| Windows camera formats or GPU encoding behave differently in OpenFilm | CP4/CP6 are macOS-first; add a Windows verification pass to `doctor` and document limits |
| First-run download of `uv` + Python 3.12 (~200 MB) fails offline | `doctor` explains it; `install-runtime` can be run again; everything else works offline once cached |
| Merge by clip id gets confused by user splits (OpenFilm splits one id into two linked ids) | Splits carry shared `data-link`; `film-merge.mjs` treats any track that the user split or reordered as user-owned for that stretch and reports it |
| The plugin's bundled `trove-auto-cut` Python copy drifts from Trove's | `install.mjs` copies Python from Trove's `skills/media/trove-auto-cut/scripts` into the plugin's `python-bridge` runtime at install, so `runtime/roughcut` always matches the installed Trove checkout |

## 8. Decision Gate: plan readiness

Context: execution should start only when the checkpoints can be verified
independently.
Question: is this plan concrete enough to execute one checkpoint at a time?

- A. Yes, execute checkpoint 1.
- B. Revise the plan.
- C. Stop for missing information.

Default: B.

On approval, continue with `trove-execute-plan`.
