# OpenFilm plugin — shared contract (frozen by CP1)

Every checkpoint builds against this file. Do not edit files owned by another
checkpoint. If you need a new shared action or file, note it in your final
report instead of editing another owner's file.

## Fixed environment facts

- Trove root layout: the plugin lives at `openfilm/autocut/` (folder name must
  equal `plugin.json`'s `name`: `trove-autocut`).
- Trove's build (`scripts/gen-skills.ts`) and validator (`scripts/validate.ts`)
  only look under `skills/`. Plain `SKILL.md` files under `openfilm/` are ignored
  by them — do not add `.tmpl` files there.
- `$schema` in `plugin.json` MUST be `https://agent-plugins.org/schemas/1.0.0/plugin.schema.json`
  (not `…/plugin.json`, which OpenFilm silently treats as a plain skill).
- Actions run in a separate Node process via OpenFilm's `action-run.mjs` with
  `kernel-names.mjs` preloaded, so `import { library } from 'openfilm/plugin-command'`
  works. `context` passed to an action is `{ project, folder, cwd, run, say, signal }`.
  - `context.project` is the nearest OpenFilm project root at or above `context.cwd`,
    or `null`.
  - Return `{ ok: boolean, lines: string[], data?: object, usage?: boolean }`.
- `const film = await library('film')` gives `changeProjectFilm`, `editProjectFilm`,
  `readProjectFilm`, `readFilm`, `filmHtml`, `readFilmFile`, `applyOps`,
  `patchProjectSettings`, `readProjectSettings`, `mediaFacts`.
- `film.changeProjectFilm(root, change, editOpts)`:
  `change` returns `{ value: FilmValue }` or `null` (null = no write, byte-identical
  no-op) and receives `(value, current)` where `current = { text, value, rev, problems }`.
  It serialises and retries under Studio's write lock and validates with `readFilm`.
  Inside `change` you may throw `new Error(...)` to abort without writing.
- `FilmValue` = `{ stage: { w, h }, tracks: Track[], keyframes?: Record<string, string> }`.
  `value.keyframes` maps a name like `"p014--scale"` to its CSS body string (without
  `@keyframes name {}` wrapper — `filmHtml` wraps it).
  A clip's animation references it in `style`, e.g.
  `style: "object-fit: contain; --of-fill: blur 60; animation: p014--scale 4.3s linear both"`.
  - Track: `{ clips: Clip[], attrs?: { "data-…": string, title?: string }, hidden?, muted?, locked? }`.
  - Clip: `{ src, id, at, time: [in, out], volume?, style?, box?: { x, y, w, h, r }, size?: { w, h }, overrides?: [...], attrs?: { "data-…": string, title?: string, class?: string } }`.
    - `src` is relative to the film (`film.html` or `timelines/<name>/film.html`)
      without `#t=`. `time` is `[inSeconds, outSeconds]` in source seconds; for
      stills and pages `[0, durationSeconds]`. FilmValue clips do NOT include `#t=` in `src`.
    - `overrides`: clip-level entry is `{ fade?: [inSec, outSec], volume?: [[srcSec, level, ease?], ...] }` (NO `at` key).
      Page element overrides are `{ at: "css selector", t?: number, s?: string, text?: string, style?: object, ... }`.
    - `attrs` allows `data-*`, `title`, `alt`, `aria-*` (plus `class` on sound clips).
      Put `"data-link"` here. Put Trove's revision on track `attrs` as `"data-autocut-revision"`
      (`<body>` has no attrs support; `<section>` and clips do).
- Project settings: `await film.patchProjectSettings(root, { fps: <number>, trackNames: [{ name, index, clips: [clipIds] }] })`
  sets the editor frame rate and track names. `index` is 0-based track index from the top.

## Plan JSON (Python `python-bridge` → JS `bridge.mjs` / `film-apply.mjs`)

Python writes `<JOB>/openfilm/plan.json` (and `<JOB>/openfilm/base-plan.json` once
applied). Shape:

```jsonc
{
  "schema": 1,
  "revision": 3,
  "jobDir": "/abs/JOB",
  "projectRoot": "/abs/PROJECT",
  "size": [3840, 2160],
  "fps": 30,                    // float; JS maps to nearest film.FRAME_RATES if allowed
  "durationSeconds": 938.433,   // programme length from main track (or -1 for loop)
  "loop": null,                 // or { "frames": 28000, "style": "..." }
  "tracks": [
    { "name": "Titles", "role": "titles", "clips": [Clip] },
    { "name": "Dissolve heads", "role": "heads", "clips": [Clip] },
    { "name": "V1", "role": "main", "clips": [Clip] },
    { "name": "Music", "role": "music", "clips": [Clip] }
  ],
  "keyframes": { "p001--scale": "0% { scale: 1 } 100% { scale: 1.12 }" },
  "notes": [ "human-readable loss / approximation notes" ],
  "assetsWritten": [ "assets/trove-autocut/media/abc123.mp4" ]
}
```

Tracks are ordered **top to bottom** (index 0 = top). Convention:
- `titles` ("Titles") — page clips, including title cards and overlays.
- B-roll overlays, above both sides of a dissolve.
- `heads` ("Dissolve heads") — dissolve head clips only (`id` = `<itemId>-h`),
  sharing `attrs["data-link"] = <itemId>` with the main piece `<itemId>`.
- `main` ("V1") — main track clips in order, `id` = Trove item `id`.
- `music` ("Music") — `<audio>` items.
- `sfx` ("Sound") — other `<audio>` items.

Omit empty tracks and use parallel tracks for overlapping overlays.

Every clip carries `attrs["data-trove"] = "<trove item id>"` (dissolve heads use the
same `data-trove` as their main item, with `id` ending `-h`). Main-track clips carry
`attrs["data-trove-scene"] = <scene id or index>` when the Trove item has `scene`.

## Action dispatch in `bridge.mjs`

`bridge.mjs` imports implementations from separate files so parallel agents never edit it:

| Action | Module#export | Input fields |
|---|---|---|
| `doctor` (default) | `bridge.mjs#doctor` | `{}` |
| `install-runtime` | `runtime-install.mjs#installRuntime` | `{ force?: boolean }` |
| `roughcut` | `roughcut-run.mjs#roughcut` | `{ args: string[], job?: string, cwd?: string }` |
| `export` | `export-run.mjs#exportFilm` | `{ job: string, target?: string }` |
| `map` | `map-run.mjs#mapAction` | `{ mode: "status"\|"plan"\|"render"\|"place", dir?: string, args?: string[], job?: string, clip?: string, at?: number, beforeScene?: string, end?: boolean, projectDir?: string }` |

## Python bridge layout (`python-bridge/`)

- Package `trove_openfilm`, entry `python -m trove_openfilm.build --job JOB [--project DIR] [--full]` → writes `<JOB>/openfilm/plan.json` and prints its path as JSON.
- `filmplan.py`: orchestrates tracks and calls `picture.py` (CP2), `titles.py` (CP3), `audio.py` (CP3), `media.py` (CP1), `style.py` (CP2).
- CP1 provides `media.py` (playable copies + probing + `make_playable(entry, item)`), `filmplan.py` (track assembly, straight cuts + markers + titles/music placeholders delegated through optional imports).
- CP2 owns `picture.py` (dissolve spans, photo moves/keyframes, backdrops, baked galleries, colour LUTs/graded copies) and `style.py` if needed.
- CP3 owns `titles.py` (label pages with `window.film`, overrides) and `audio.py` (music `<audio>` items + volume points from `mixplan`).
- To avoid `filmplan.py` conflicts: `filmplan.py` (owned by CP1, merged first) delegates per-track item builders:
  `from . import picture as picture_mod` (optional, fallback to CP1 basic mapping when missing), `titles`, `audio`. After CP1 merges, CP2 and CP3 work only in their own modules and tests; the CP1 dispatcher already calls `picture.build_track(track, ctx)`, `titles.build_titles(items, ctx)`, `audio.build_audio(tracks, ctx)` with try/except fallback to CP1's basic mapping.

## Context object passed to Python builders

`ctx` in Python (`PlanContext`): `job` (`Job`), `timeline` (dict), `media_doc` (dict), `media_index` (dict id→entry), `rate` (Fraction), `size` (tuple w,h), `project_root` (Path or None), `notes` (list[str]), `keyframe_dict` (dict name→body string).

## Ownership summary

- CP1: `plugin.json`, `package.json`, `icon.svg`, `bridge.mjs`, `film-apply.mjs`,
  `runtime-install.mjs`, `roughcut-run.mjs`, `uv-env.mjs`, `skills/trove-autocut/SKILL.md`,
  `python-bridge/pyproject.toml`, `python-bridge/trove_openfilm/{__init__,__main__,build,filmplan,media}.py`,
  `python-bridge/tests/test_filmplan.py`, `openfilm/install.mjs`, `setup`, `openfilm/checks/*` (CP1's own).
  (Note: the `/btw` session `if-i-choose` is implementing CP1 in its own worktree.)
- CP2: `python-bridge/trove_openfilm/picture.py`, `python-bridge/tests/test_picture.py`,
  and `python-bridge/tests/fixtures/` (its own fixture files).
- CP3: `python-bridge/trove_openfilm/{titles,audio,labelpage}.py` and label page assets
  (in `python-bridge/trove_openfilm/pages/`), `python-bridge/tests/test_titles_audio.py`.
- CP4: `map-runner.mjs`, `map-run.mjs`, `runtime-fetch.mjs`, `openfilm/install.mjs` (only the
  mapview runtime copy helper exported — CP4 writes `openfilm/map-runtime.mjs` and a patch note
  for install.mjs if needed; do NOT edit `install.mjs` directly to avoid conflicts),
  `python-bridge/trove_openfilm/maps.py` (maps in JOB → plan items, exposed as `build_maps(ctx)`),
  `openfilm/checks/map.check.mjs`.
  CP1's `filmplan.py` will call `maps.build_maps(ctx)` inside try/except if present to include
  already-placed `map` items in the main track.
- CP5: `film-merge.mjs`, `film-merge.check.mjs` (under `openfilm/checks/`), and `merge-run.mjs` or
  `export-merge.mjs` (wrapper used by `exportFilm` via an optional hook CP1 calls if present).
  Design `film-merge.mjs` to export `mergeFilmValue(basePlan, currentValue, newPlan, opts) -> { value, conflicts, applied, skipped, notes, userOwnedIds }`. CP1's `film-apply.mjs` will call `film-merge.mjs#mergeFilmValue` dynamically (`import('./film-merge.mjs').catch(() => null)`), falling back to CP1's simple overwrite-only-when-unmodified logic. So CP5 never edits `film-apply.mjs`.
- CP6: `skills/trove-autocut/SKILL.md` + `skills/trove-autocut/references/`, `openfilm/README.md`,
  `skills/media/trove-auto-cut/scripts/roughcut/ingest.py` (2-line marker skip),
  `skills/media/trove-auto-cut/references/export-matrix.md` (one short paragraph — CP6 must keep
  Trove `SKILL.md` body tokens unchanged; `export-matrix.md` is a reference file, not SKILL.md, so safe),
  `tests/python/trove-auto-cut/test_ingest.py` (append tests in a new file `test_openfilm_marker.py` instead — never edit existing tests).

## Marker file for ingest skip

Folders that Trove's OpenFilm plugin creates for media inside the media root
(`assets/trove-autocut/`, `maps/`) get a marker file `.trove-openfilm-output`. In
`ingest.py`, the directory walk skips any directory containing that file. Only
write the marker when the folder is inside the job's `media_root`.

## Pinned builder interfaces (amendment 2 — frozen, do not deviate)

CP1's `filmplan.py` builds a `ctx` (`types.SimpleNamespace`) with these attributes:
- `job` (`roughcut.common.Job`), `timeline` (dict), `media_doc` (dict), `media_index` (dict id→entry),
  `rate` (`fractions.Fraction` programme fps), `size` (`(w, h)`), `project_root` (`Path | None`),
  `notes` (`list[str]`), `keyframe_dict` (`dict[str, str]` keyframe name → body string),
  `asset_dir` (`Path` — where to write baked/converted media and pages: `<project_root>/assets/trove-autocut` when `project_root` is set, else `<jobDir>/openfilm/standalone/assets`),
  `rel_to_film(abs_path: Path | str) -> str` (returns POSIX path relative to the target `film.html` dir; for standalone builds target dir is `<jobDir>/openfilm/standalone`).
- `ctx.place_asset(src_path: Path, sub: str, ext: str | None = None) -> str` — optional helper in CP1 `media.py`; modules may instead write directly into `ctx.asset_dir / sub` and call `ctx.rel_to_film(...)`, appending to `ctx.assets_written` (`list[str]`) if present.

CP1's `filmplan.py` calls these functions inside `try/except Exception` (logging to `ctx.notes` on failure and falling back to CP1's basic mapping):

1. **CP2 `picture.py`**:
   `build_main_track(items: list[dict], ctx) -> dict`
   Returns `{"main": list[Clip], "heads": list[Clip]}` covering all main-track picture items (`clip`, `broll`, `photo`, `map`, main-track `title` cards) in programme order, with dissolves applied: incoming head pieces in `heads` (`id` = `<itemId>-h`, `attrs["data-link"] = itemId`, `attrs["data-trove"] = itemId`), main pieces in `main` (`id` = `<itemId>`). Any item it cannot build goes into `ctx.notes` and is skipped (do not raise for one bad item). Writes `ctx.keyframe_dict[name] = body` for `<id>--scale` / `<id>--translate`.
   Also export helper `place_map_clip(clip_rel_src: str, duration_s: float, at_s: float, volume: float = 1.0, clip_id: str = ...) -> dict` if useful.

2. **CP3 `titles.py` and `audio.py`**:
   - `titles.build_titles(items: list[dict], ctx) -> list[dict]` — given `title` items from non-main tracks, returns OpenFilm page Clips (`id` = item `id`, `src` relative `.html`, `time: [0, length_s]`, `box: {x:0, y:0, w, h}`, `overrides` with `at: ".line.main"` / `at: ".line.more"` `text` entries so Cut can edit words). Writes pages into `ctx.asset_dir / "titles"`.
   - `audio.build_audio(tracks: list[dict], ctx) -> dict[str, list[dict]]` — returns `{"music": [Clip], "sfx": [Clip]}`: `<audio>` Clips (`src` relative to audio file, `time` `[in_s, out_s]`, `attrs: {"data-sound-role": "music"}` on music clips, `overrides: [{"volume": [[srcSec, level], ...]}]` implementing `mixplan.gains` ducking with ≤ 900 points per clip). Camera sound on `<video>` clips: `picture.py` sets `volume` from `item.get("gain")` dB (`10**(gain/20)`, `0` when `mute`); `audio.py` may provide `camera_volume(item, ctx) -> float` helper if needed.

3. **CP4 `maps.py`**:
   `build_maps(ctx) -> list[dict]` — returns OpenFilm Clip dicts for `map` items on the main track (already placed via `autocut map place`, `origin: "map"` media). If `picture.py` already includes `map` items in `build_main_track`, CP1 prefers `picture.py`'s output and skips `maps.build_maps(ctx)` — so to avoid duplicates `picture.py` must SKIP `type == "map"` items and let `maps.py` (or CP1 fallback) handle them. Pin: `picture.py` skips `type == "map"`; `filmplan.py` calls `maps.build_maps(ctx)` (or CP1 fallback placing `entry["path"]`) for map items and merges them into `main` sorted by `at`.

4. **CP4 JS side**:
   - `map-run.mjs` exports `export async function mapAction(input, context)`.
   - `runtime-fetch.mjs` exports `export async function ensureMapRuntime({ destDir, ref, fetchImpl, say, execImpl }) -> { ok, dir, source, lines }` (used by `installRuntime` if present via dynamic import, AND by `mapAction` when `runtime/` is missing).

5. **CP5 JS side**:
   - `film-merge.mjs` exports `export function mergeFilmValue(basePlan, currentValue, newPlan, opts = {})` returning `{ value, conflicts: string[], applied: string[], kept: string[], notes: string[], changed: boolean }` (pure, deterministic, no I/O).
