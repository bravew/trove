# Changelog

All notable changes to Trove will be documented here. Calendar-versioned
(`YYYY.M.D`) — see [docs/contributing.md](docs/contributing.md) for the
release process.

## Unreleased

- **`trove-auto-cut` can open a film on a title behind the skyline.** `derive --title` writes the title into
  a scenery shot, so hills and roofs pass in front of the letters, with optional caption lines below. Six themes
  give type that suits the trip, `--catalog` previews them all on the shot, and the colours come from the footage.
- **`trove-auto-cut` can end a film with the end of a song.** `music --cue SONG@end` puts the last sound of
  the song on the last frame, skipping the silence at the end of the file, and says when a song falls silent
  before it stops.
- **`trove-auto-cut` keeps the colours of HD footage that does not name its colour matrix.** Ungraded clips
  from such files, common on camcorders, were converted as if they were SD.
- **`trove-auto-cut` no longer stops the music for words a transcript places over silence.**
- **`trove-video-mapview` trains stay in one piece through sharp turns.** The train now has
  seven slimmer cars that share joints and follow a smoothed copy of the route, so tight corners
  no longer split it apart. The route line is unchanged, so the train can cut a sharp corner
  slightly.
- **`trove-auto-cut` renders films with photo galleries much faster.** It draws the galleries
  several at a time before rendering the picture, instead of mostly one at a time. The pictures
  are the same.
- **`trove-video-mapview` has a low drive camera.** `"camera": "chase"` on a trip or car leg
  follows the road low over 3D terrain, turns gradually, and rises only where a mountain would
  hide the road. It reads public Terrain Tiles on AWS. Without it, renders are unchanged.

### Behavior changes — read before upgrading

- **`trove-rough-cut` is now `trove-auto-cut`.** Call it by the new name; the old
  one is gone. The `roughcut` command, the `TROVE_ROUGHCUT_*` variables and
  `-roughcut` job folders are unchanged, so existing jobs still open. The download
  cache moved to `~/.cache/trove-auto-cut`; the old `~/.cache/trove-rough-cut`
  folder is no longer read.
- **`trove-ffmpeg` now requires FFmpeg 6.1+ and Python 3.10+.** It moved from
  upstream 2.5.1 to 3.2.3. The 3.0 release changed the cut defaults, so a cut
  that previously re-encoded may now stream-copy unless you ask for a
  frame-exact cut. New references cover flags, reports, requests, timestamps,
  and the workflow.
- **`trove-react-view-transitions` targets stable React 19.3.** `<ViewTransition>`
  and `addTransitionType` shipped in React 19.3, so the skill no longer tells
  Vite projects to install `react@canary`.
- **`trove-pulse` no longer offers the browser-cookie and CDP lanes.** The sync to
  upstream `7869eb17` (v3.32.0) excludes `agentcookie.py`, `chrome_cdp.py`, and
  `box_chrome_login.py`, and the setup wizard no longer describes them. The three
  cookie modules that already shipped are unchanged. `reddit_rss.py` is gone
  because upstream deleted it.
- **`trove-pulse-cn` is now upstream 4.0.0.** It adds the hot-search board, the
  overseas opt-in, and a `login <platform>` flow that stores a session the user
  creates in its own config directory. It does not read the browser's cookie
  store. The hot-board image is excluded.
- **`trove-pulse` is now upstream 4.6.0.** Upstream adds a brief-capture hook
  installer and transcript harvesting. Trove vendors the code but does not
  install hooks or read transcripts; the wrapper says so, and the local patch
  keeps the sidecar and CDP lanes out, including the references upstream added
  in preflight, doctor, and the runtime spec.
- **`trove-ffmpeg` moves to upstream `c7dad34`.** It adds a review-page
  generator and expands the template set. The upstream repo now also carries an
  installer, an MCP server, and demo media; the vendoring whitelist excludes all
  of them.
- **`trove-diagram-design` moves to upstream `67dbb00`.** Adds PDF export,
  seven diagram-type references, and a render-and-look step. The new example
  HTML assets are not vendored.
- **`trove-pulse-cn` moves to upstream `f560345`.** Hardens cookie-directory
  handling and adds a temp-dir fallback for login state. Trove tightens the
  cookie directory to owner-only on every use.
- **New sound effects need a provenance record.** `trove-product-video`,
  `trove-beat-sync`, and `trove-video-review` follow upstream's retirement of its
  shared effect library. CC0 is the default, CC BY only when the credit ships with
  the video, and the template project's bundled audio is historical material for
  preview, not a source pool.

- **Auto-attach now works in Claude Code.** Skills declaring
  `auto_attach.globs` never emitted Claude's `paths` field, so they never
  auto-attached. They do now. Ten skills are affected, several with broad
  patterns: `trove-typescript` (`**/*.ts`, `**/*.tsx`), `trove-python`
  (`**/*.py`), `trove-react` (`**/*.tsx`, `**/*.jsx`), `trove-a11y`
  (`**/*.tsx`, `**/*.jsx`, `**/*.vue`, `**/*.html`), `trove-vue`,
  `trove-swift`, `trove-lambda`, `trove-terraform`, `trove-cdk`,
  `trove-docker`. If you do not want a skill loading automatically in matching
  files, remove its `auto_attach` block from `plugin.yaml` and rebuild.
- **Cursor no longer marks model-only skills as manual-only.** `user-invocable:
  false` was being emitted as `disable-model-invocation: true`, which means the
  opposite — 22 skills were hidden from the model and offered to the user
  instead. Manual-only is now an explicit declaration
  (`activation.manual: true`, or per host via `host-overrides`).
- **Installer link layout changed for Claude Code and Codex.** Fallback
  symlinks moved from `~/.claude/skills/trove/<skill>` and
  `~/.agents/skills/trove/<skill>` to `~/.claude/skills/<skill>` and
  `~/.agents/skills/<skill>`. Both hosts document a skill as
  `<root>/<skill>/SKILL.md`, so the grouping folder was read as a skill
  directory with no `SKILL.md` and nothing under it was discovered. Cursor
  keeps its grouped layout, which it documents as supported. Re-run `./setup`;
  stale links under the old paths can be removed by hand.
- **`version:` removed from `plugin.yaml` and skill templates.** Generated
  manifests have always been stamped from the repository `VERSION` file, so the
  authored values only ever drifted — `trove list` reported `v0.1.0` for a
  plugin shipping `v2026.7.4`. Validation now rejects a `version:` in
  `plugin.yaml`.

### Fixed

- `trove-take-cut` keeps a one-sample pulse as a cut with duration, accepts a
  line retaken later in the session than the line after it, and
  `verify_cut.py` rejects a word whose time range runs backwards. A
  zero-length word, which recognizers give a short filler, still passes. The
  skill now tells you to keep fillers in the transcript and to transcribe each
  reading alone, because a full-file pass can drop the "uh" that decides the
  keeper. It also says to lower `cut_points.py --threshold` on a quiet,
  noise-gated recording, where the default clipped the "s" of a word in a real
  run.
- `trove-design-review` gives every finding a severity (blocker, important, or
  suggestion) and a location, and names related states to check.
  `trove-autoplan` declines the planning pipeline for a bug fix, regression,
  or refactor and routes it to `trove-debug`, `trove-review`, and
  `trove-commit`.
- `trove-video-edit` insets portrait captions by 20% of the frame height.
  The old 8% CSS padding was calculated from the width, so it never cleared a
  vertical caption. SDR finals are rendered with `--color-space bt709`, which
  writes limited-range BT.709 tags instead of an untagged `bt470bg` matrix.
- `trove-broll-ingest` refuses a catalog entry with an empty field, a negative
  start, or a non-finite span, and writes nothing. It also refuses a select
  already catalogued under another spelling, such as `./a.mp4`.
  `trove-video-edit` rejects a plan with no source file, an unknown beat kind,
  a caption with no text, a beat that starts before the source, or two beats
  that land on the same rendered frame. `lint_plan.py` takes the frame rate
  from `--fps` (default 30), because the plan schema has no frame rate. The
  Remotion composition names `zod` as a direct dependency.
- Seventeen eval tasks now supply the material their rubric grades. Examples:
  the code that `trove-explain` must cite, the benchmark numbers that
  `trove-perf` must report, and a Vite and React Router setup that matches
  `trove-react-view-transitions`. The tasks span the view-transitions, arena,
  verify, react-best-practices, perf, explain, beat-sync, terraform, docker,
  react, autoplan, and lambda suites. Rubrics, weights, and thresholds are
  unchanged.
- The eval runner no longer fails to score a judgment when the judge's prose
  quotes code with braces, such as `{bgm: false}`, before its JSON. It now
  keeps the first fenced or balanced object that parses with a `scores` field,
  and a reply with none quotes its opening text in the error.
- `trove-lambda` shows how to check `BACKEND_IPC_TOKEN` on an inbound event,
  in constant time and before any work, and how to parse SNS delivered
  directly. It previously showed only the outbound token.
- `trove-autoplan` splits a request that bundles a bug fix with new behavior.
  The fix is routed out and the pipeline plans only the new behavior.
- The `changed-skill-quality` and skill quality report workflows run on Node
  22.23.4. On 22.12.0 the `node-gyp` that builds `better-sqlite3` crashed on
  a missing `zlib.createZstdDecompress`, so the job failed during install.
- Eval JSON extraction ignores braces inside quoted strings, including escaped
  quotes and backslashes. A valid rationale containing `}` no longer truncates
  the response before parsing.
- The Copilot install smoke reads `plugin list --json` when the CLI no longer
  writes `config.json`. Copilot 1.0.95 loads plugins live from the marketplace
  directory instead of copying them, so the byte comparison had nothing to
  compare and the smoke failed before checking the inventory. The pinned 1.0.69
  job still compares copied bytes.
- The `trove-ffmpeg` source row tracked the import SHA instead of `main`, so the
  weekly check compared a stale head and reported `license-changed`. It now
  tracks `main` and pins `license.evidence_digest`, and its `upstream-version`
  and `THIRD_PARTY.md` entry read 2.5.1.

### Added

- `trove-auto-cut` in `trove-media`. It turns a folder of raw travel footage
  and photos into a reviewed first cut. It reads capture time, place and colour
  profile from the files, finds covered, dark, shaky and left-running ranges,
  and writes a storyboard with exact timecodes that can be edited in any later
  session. Scene strips show the proposed cuts alongside B-roll ideas. A
  photo-only cut can loop on a shop display with adaptive holds and animated
  transitions. The preview is small. MP4 uses the originals at a common frame
  rate and follows the dominant supported codec. Beat matching, b-roll, map pins and colour are optional
  steps, each off or undone on request. It exports to DaVinci Resolve,
  Premiere, a CapCut package, a Remotion project or MP4. Camera sync, rally
  finding and angle switching for games are experimental. It has been run on
  macOS arm64 only.
- `trove-voice-dub` in `trove-media`. It dubs creator, explainer, and
  talking-head videos between English and Chinese, Japanese, Korean, or major
  European languages through six CLI stages (`voicedub` under `scripts/`, run
  with `uv`): Demucs stem separation, diarization, Whisper ASR with word-level
  sentence re-segmentation, a duration-budgeted `translation.json` the agent
  fills, TTS, bounded alignment, mixing, and measured QA with a
  `timeline-sheet.png`. Gate 1 asks for the output mode: a new multi-track MP4,
  a standalone soundtrack such as `clip.zh.m4a`, or a track appended to an
  existing video. Cloning a real speaker's voice (Qwen3-TTS Base) is refused
  without `--consent-confirmed`; the non-cloned choices are a designed
  synthetic voice on Apple Silicon (`mlx-voice-design`), presets, or keyless
  `edge-tts`. Heavy ML packages and models are not bundled: each backend runs
  in an isolated `uv` worker and downloads on first use. Keys go through the OS
  credential store, never chat. The Python suite lives in
  `tests/python/trove-voice-dub/` and runs in CI, which now installs ffmpeg and
  uv for it. `.venv`, `.pytest_cache`, `.ruff_cache`, and `*.egg-info` are no
  longer copied into skill bundles.
- `trove-video-mapview` in `trove-media`. It renders a deterministic 3D travel
  map video (4K or 1080p, 16:9 or 9:16) of a trip by car, high-speed train, or
  plane, with Google Maps 3D, keyless MapLibre, or an offline renderer. Includes
  airport-default geocoding and layover stop/turn choreography for flight legs,
  custom polar `outroCamera` framing, an animated Airport FIDS Split-Flap
  summary board (`outroSummary`), and an SFX track generator (`scripts/sfx.mjs`)
  that uses five bundled Ogg sound effects (two CC BY 4.0, three CC0; see
  `THIRD_PARTY.md`) or synthesizes them with `--synth-only`. MapLibre renders
  accept `--style dark` and `--style satellite`; satellite imagery is EOX
  Sentinel-2 cloudless, licensed for non-commercial use only, and
  `references/credits.md` lists the credit lines each render needs. It asks for the map engine
  first and stops at a 1080p preview before the 4K render. Apart from the sound
  effects, the payload is text: vehicles are built in Three.js, and city icons and custom `.glb`
  models come from the user's project. Encoding uses the first hardware encoder
  that passes a test encode at the real size (VideoToolbox, NVENC, QSV, AMF),
  with software fallback. Runs on macOS, Windows, and Linux.
- `trove-take-cut`, `trove-broll-ingest`, and `trove-video-edit` in
  `trove-media`. The first cuts a raw multi-take recording to one keeper per
  line, taking cut points from the waveform rather than the transcript. The
  second finds the usable moments in raw footage, grades each from the probed
  transfer, and catalogs it in a library the user names. The third edits a
  pre-cut talking-head clip from a single plan, rendering a preview before the
  final. All three are original skills and call `trove-ffmpeg` for the cutting,
  grading, and audio. `trove-broll-ingest` ships four LUT grades under
  `assets/luts/`.
- `trove-media` plugin with `trove-ffmpeg`, a vendored and byte-synced copy of
  `kajisho5/ffmpeg-skill` (MIT, tracked at 2.5.1). It cuts, joins, reframes,
  captions, normalizes loudness, exports for YouTube, Reels, TikTok, and X, and
  runs delivery checks across 42 tools. Trove adds a thin front and relocates
  the upstream spec to `references/runtime-spec.md`. Two recorded transforms
  keep `render.py` and `_contract.py` working inside the bundle. It needs
  `ffmpeg` and `ffprobe` on `PATH`, and `python3` 3.9 or later. A smoke run on
  a real clip is recorded in `dev-doc/media-verification/issue-26.md`.
- `/import-skill` and `bun run import:skill` import an external skill after an
  inspected review. The importer reports the license, size, hard rejects, and
  flags, then stages a vendored or adapted skill with its `upstream.yaml`
  provenance. Source content is treated as data. See "Importing an external
  skill" in `CONTRIBUTING.md`.
- Update reports that apply changes end with a review checklist, so the
  workflow's PR body carries it.
- Agent Skills spec conformance is a blocking gate. `bun run validate` checks
  every strict artifact against `scripts/lib/agent-skills-spec.ts`, written
  in-repo from the published specification and pinned to a recorded
  `SPEC_REVISION`. `skills-ref` runs as a non-blocking advisory cross-check in
  CI only.
- `trove-research` plugin with two vendored last-30-days skills: `trove-pulse`
  (global/English platforms, wrapper + on-demand spec) and `trove-pulse-cn`
  (Chinese platforms, direct import). Neither auto-attaches; both run keyless
  with stdlib Python. Cookie/browser access is opt-in, default off.
- Gemini CLI receives skills. Extensions now bundle their plugin's skills under
  `skills/`, declare the required `name`/`version`/`description`, and the same
  files are written to the `.agents/skills` workspace root. Previously Gemini
  received only `GEMINI.md`.
- OpenCode skills moved to `.agents/skills`, one of its documented discovery
  roots; `output/opencode/skills` was not a discovery root at all.
- `./setup` gained `--host opencode`, `--host gemini`, and `--uninstall`. Every
  link it creates is recorded in `~/.trove/installed-links.tsv`, and an entry it
  did not create is never overwritten.
- `docs/host-matrix.md` — discovery roots, honored frontmatter, test method,
  source URL, and verification date per host.
- `bun run validate:claude-manifests` runs `claude plugin validate --strict`
  over all plugins and the marketplace; CI runs it on every PR.
- `bun run test:acceptance:setup` proves the installer layout, collision
  handling, idempotence, and reversibility in a disposable `HOME`.
- Marketplace manifests now carry the `category` and `keywords` Trove already
  curates in `marketplace.yaml`.

### Changed

- The eval judge runs on `claude-sonnet-5-5` at explicit effort `high`, sends the
  server-side default refusal fallback, and records the served model and whether
  a fallback was used. A refusal or a truncated response fails with a named error
  instead of a score. `security-reviewer` uses `opus`.
- An eval run that stops on a rate limit or an unreachable judge keeps the scores
  it already has. The results file gains an `aborted` field naming the cause and
  the task it stopped on. `EVAL_SKIP_SKILLS` names suites to leave out when
  collecting the rest. That run records them in `skippedSkills`, and `--gate`
  exits 1 for it even when every selected task passes.
- `trove-pulse` checks a Hacker News submission's body as well as its title, and
  a multi-word topic must match its longest word. A title-only check dropped
  stories that name the topic in the body and kept ones that matched a filler
  word.
- Upstream sync can vendor `scripts/**`, apply `replace-literal` rewrites,
  exclude Trove-authored files from the lock via `local_only`, and raise size
  caps per artifact. `bun run validate` secret-scans skill `scripts/**`
  `.py` / `.js` / `.mjs` files.
- Host frontmatter is rebuilt from an explicit per-host allowlist
  (`scripts/lib/projection.ts`) rather than string-stripped in place. Trove's
  authoring vocabulary — `preamble-tier`, `activation`, `triggers`,
  `benefits-from`, `host-overrides` — no longer reaches any host. `triggers`
  becomes Claude's `when_to_use` and folds into `description` for strict hosts.
- `allowed-tools` is withheld from hosts that ignore it. The spec's
  space-separated encoding cannot represent `Bash(git *)`, so those hosts were
  receiving corrupt tokens.
- Eval judge runs on `claude-sonnet-5` with adaptive thinking and an 8192-token
  cap. On Sonnet 5 `max_tokens` bounds thinking plus output, so the previous
  1024 could truncate the judge's JSON and read as a quality regression; a
  truncated response now fails with that explanation. Token usage is recorded in
  `evals/results.json` so a model change can be read as score-vs-cost.
- Dependencies: `@anthropic-ai/sdk` 0.92 → 0.122, TypeScript 6 → 7. No tool
  imports the compiler API, so the TypeScript 7 bump needed no compatibility
  package. CI installs with `bun ci`.
- Skill-triggering fixtures renamed from the project's former `stan-*` naming to
  the `trove-*` skills they actually test; the runner now rejects a fixture that
  does not name a real skill.

### Notes

- Initial public release.
## [2027.1.2] - 2027-01-02

### What's Changed
* feat(video): add geography, terrain, weather and themes to cartoon ma… by @analog202 in https://github.com/bravew/trove/pull/177

### New Contributors
* @analog202 made their first contribution in https://github.com/bravew/trove/pull/177

**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.30...v2027.1.2

## [2026.12.30] - 2026-12-30

### What's Changed
* feat(video): add cruise voyages, 4K defaults and gallery mixes by @bravew in https://github.com/bravew/trove/pull/167


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.29...v2026.12.30

## [2026.12.29] - 2026-12-29

### What's Changed
* feat(media): add editable photo galleries, animated labels, 4K defaults and travel maps by @bravew in https://github.com/bravew/trove/pull/160


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.26...v2026.12.29

## [2026.12.26] - 2026-12-26

### What's Changed
* refactor(media)!: rename trove-rough-cut to trove-auto-cut by @bravew in https://github.com/bravew/trove/pull/149


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.25.1...v2026.12.26

## [2026.12.25.1] - 2026-12-25

### What's Changed
* feat(media): plan rough-cut music around camera sound and animate photos by @bravew in https://github.com/bravew/trove/pull/148


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.25...v2026.12.25.1

## [2026.12.25] - 2026-12-25

### What's Changed
* feat(media): add trove-rough-cut for travel and multi-camera rough cuts by @bravew in https://github.com/bravew/trove/pull/146
* fix(ci): install media test dependencies before release tests by @bravew in https://github.com/bravew/trove/pull/147


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.24...v2026.12.25

## [2026.12.24] - 2026-12-24

### What's Changed
* feat: add trove-gemini-frontend-design and trove-deep-research by @bravew in https://github.com/bravew/trove/pull/125


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.23...v2026.12.24

## [2026.12.23] - 2026-12-23

### What's Changed
* feat(media): add trove-cinetic-studio with hardware encoding by @bravew in https://github.com/bravew/trove/pull/124


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.19...v2026.12.23

## [2026.12.19] - 2026-12-19

### What's Changed
* feat(media): add trove-layer-behind-subject by @bravew in https://github.com/bravew/trove/pull/123


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.18.2...v2026.12.19

## [2026.12.18.2] - 2026-12-18

### What's Changed
* feat(antigravity): install packages from a GitHub URL by @bravew in https://github.com/bravew/trove/pull/105


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.18.1...v2026.12.18.2

## [2026.12.18.1] - 2026-12-18

### What's Changed
* chore(upstream): December sync of seven artifacts and sync tooling fixes by @bravew in https://github.com/bravew/trove/pull/98


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.18...v2026.12.18.1

## [2026.12.18] - 2026-12-18

### What's Changed
* feat: install Trove packages in Antigravity and Gemini CLI by @bravew in https://github.com/bravew/trove/pull/104


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.16.1...v2026.12.18

## [2026.12.16.1] - 2026-12-16

### What's Changed
* feat(trove-media): add trove-food-video editorial cooking video skill by @puccajun-ship-it in https://github.com/bravew/trove/pull/94

### New Contributors
* @puccajun-ship-it made their first contribution in https://github.com/bravew/trove/pull/94

**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.16...v2026.12.16.1

## [2026.12.16] - 2026-12-16

### What's Changed
* feat(sports): add synchronized portrait coaching shorts to trove-play-breakdown by @bravew in https://github.com/bravew/trove/pull/93


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.13.1...v2026.12.16

## [2026.12.13.1] - 2026-12-13

### What's Changed
* build(deps): bump astral-sh/setup-uv from 10.4.1 to 10.4.2 by @dependabot[bot] in https://github.com/bravew/trove/pull/84


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.13...v2026.12.13.1

## [2026.12.13] - 2026-12-13

### What's Changed
* build(deps): bump actions/setup-node from 6.0.0 to 7.2.0 by @dependabot[bot] in https://github.com/bravew/trove/pull/83


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.10...v2026.12.13

## [2026.12.10] - 2026-12-10

### What's Changed
* feat(sports): add offline voice providers to play breakdown by @bravew in https://github.com/bravew/trove/pull/82


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.9.1...v2026.12.10

## [2026.12.9.1] - 2026-12-09

### What's Changed
* fix(sports): make play breakdown defaults portable by @bravew in https://github.com/bravew/trove/pull/81


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.9...v2026.12.9.1

## [2026.12.9] - 2026-12-09

### What's Changed
* feat(sports): make gamecast replays unmistakable by @bravew in https://github.com/bravew/trove/pull/80


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.7...v2026.12.9

## [2026.12.7] - 2026-12-07

### What's Changed
* feat(media): add trove-voice-dub cross-lingual dubbing skill by @bravew in https://github.com/bravew/trove/pull/78


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.1.1...v2026.12.7

## [2026.12.1.1] - 2026-12-01

### What's Changed
* feat(media): add trove-video-mapview travel map video skill by @bravew in https://github.com/bravew/trove/pull/77


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.12.1...v2026.12.1.1

## [2026.12.1] - 2026-12-01

### What's Changed
* chore(upstream): November sync of four artifacts by @bravew in https://github.com/bravew/trove/pull/76


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.11.11.1...v2026.12.1

## [2026.11.11.1] - 2026-11-11

### What's Changed
* fix(skills): drop XML-like tag from view-transitions description by @bravew in https://github.com/bravew/trove/pull/68
* feat(discovery): align plugin and skill categories across hosts by @bravew in https://github.com/bravew/trove/pull/74
* fix(release): give every same-day merge a new version by @bravew in https://github.com/bravew/trove/pull/75


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.11.11...v2026.11.11.1

## [2026.11.11] - 2026-11-11

### What's Changed
* November sync: upstream refresh, Claude 5.5 judge, and BuildLoop media skills by @bravew in https://github.com/bravew/trove/pull/67


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.11.10...v2026.11.11

## [2026.11.10] - 2026-11-10

### What's Changed
* feat(media): video-shotcraft skills for trove-media by @bravew in https://github.com/bravew/trove/pull/63
* feat(design): import pinned diagram-design skill by @bravew in https://github.com/bravew/trove/pull/66


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.10.8...v2026.11.10

## [2026.10.8] - 2026-10-08

### What's Changed
* feat(media): trove-media plugin with trove-ffmpeg by @bravew in https://github.com/bravew/trove/pull/55


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.10.7...v2026.10.8

## [2026.10.7] - 2026-10-07

### What's Changed
* ci: run PR checks on epic/** integration branches by @bravew in https://github.com/bravew/trove/pull/35
* docs(media): add import, ffmpeg, and shotcraft implementation plans by @bravew in https://github.com/bravew/trove/pull/36
* feat: /import-skill for importing external skills by @bravew in https://github.com/bravew/trove/pull/44


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.10.5...v2026.10.7

## [2026.10.5] - 2026-10-05

### What's Changed
* feat(doc): add Obsidian and web clipping skills by @bravew in https://github.com/bravew/trove/pull/8
* Give each plugin a logo from plugin.yaml by @bravew in https://github.com/bravew/trove/pull/11


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.9.10...v2026.10.5

## [2026.9.10] - 2026-09-10

### What's Changed
* feat: first-class GitHub Copilot support, quality gates, external intake, and upstream pilots by @bravew in https://github.com/bravew/trove/pull/7


**Full Changelog**: https://github.com/bravew/trove/compare/v2026.8.29...v2026.9.10

## [2026.8.29] - 2026-08-29

### What's Changed
* Host projection contract, Agent Skills conformance, and installer layout fixes by @bravew in https://github.com/bravew/trove/pull/1
* feat(upstream): add deterministic vendored skill sync by @bravew in https://github.com/bravew/trove/pull/2
* build(deps): bump actions/upload-artifact from 4.6.2 to 7.0.1 by @dependabot[bot] in https://github.com/bravew/trove/pull/3
* build(deps): bump actions/checkout from 4.4.0 to 7.0.1 by @dependabot[bot] in https://github.com/bravew/trove/pull/4
* feat(research): vendor last30days as trove-pulse and trove-pulse-cn by @bravew in https://github.com/bravew/trove/pull/5
* fix(ci): unblock release push to protected main by @bravew in https://github.com/bravew/trove/pull/6

### New Contributors
* @bravew made their first contribution in https://github.com/bravew/trove/pull/1
* @dependabot[bot] made their first contribution in https://github.com/bravew/trove/pull/3

**Full Changelog**: https://github.com/bravew/trove/commits/v2026.8.29

