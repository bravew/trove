---
name: trove-play-breakdown
description: "Analyse recorded ball-game footage for a player or team and produce a broadcast-style breakdown video with evidence-based commentary, zoomed slow motion, fitted ball trails, animated telestration, and tactical diagrams — or opt into synchronized vertical coaching shorts (portrait-coach) with stacked footage, tactical/flight/close-up views, captions, and a four-part coaching close. Configurable colors, fonts, language, voices, and audio across ball sports. Use when: analyse why a team lost a rally or possession; make a sports player breakdown video with telestration and commentary; explain a ball-game play with zoomed slow motion; create a broadcast-style coaching analysis video; make a vertical coaching breakdown short for Reels or LinkedIn; compare two sports plays in synchronized stacked vertical video."
compatibility: "Requires Python 3.11–3.13, uv, FFmpeg and ffprobe. Mac, Linux or Windows. No TensorFlow runtime required."
metadata:
  trove-category: sports
  trove-category-label: Sports
---
<!-- AUTO-GENERATED from SKILL.md.tmpl — do not edit directly -->
<!-- Regenerate: bun run build:skills -->
> **Paths:** `[skill-dir]` is the directory that contains this SKILL.md. It is not an environment variable. Replace it with that directory's absolute path (quoted, since it may contain spaces) before you run a command or open a file.


## Session Init

This skill ships Trove conventions. Prefer existing project patterns over generic best practices when they conflict.

# Play breakdown

Turn observed play into an explanation the viewer can follow. Read the decisive frames
before writing the verdict. Gflow is optional; the included `playbreak` tools handle
probing, tracking, motion, graphics, voice, rendering and QA. These defaults apply on
any harness; do not depend on previous chats, local job files or a particular model.

## Default deliverable and routing

Choose the path from what the user actually asked for:

- **Ordinary sports analysis (default):** deliver a **narrated 16:9 broadcast breakdown**
  using the bundled `playbreak` engine and `broadcast-pro` (energetic live calls, calmer
  analyst, chaptered replays through the point-ending event, open ball rings, smooth fitted
  trails, animated callout panels, eased zooms, replay tags, stinger transitions,
  illustrative tactical alternative and keys card). A moving dot, plain static captions or
  a silent video is not the default. Keep the ball visible and stage one explanation at a
  time; more overlays are not automatically better.
- **Evidence-based vertical coaching short (opt-in):** when the user asks for a 9:16
  vertical breakdown, Reels/LinkedIn coaching short, or synchronized stacked comparison,
  opt into `output.profile: portrait-coach` (still using `broadcast-pro` unless another
  theme is chosen). Follow the **Portrait coaching shorts** section below and
  [portrait](references/portrait.md).
- **Simple editing without analysis:** plain trimming, transcoding, 9:16 resizing/cropping
  with original sound, or highlight assembly routes to `trove-ffmpeg` or `trove-video-edit`
  instead of this skill.

Read [the bundled landscape example](references/examples/volleyball-rally.yaml) (or
[the portrait example](references/examples/portrait-coaching.yaml) for vertical shorts)
before authoring the storyboard. Their names, times, positions and conclusions are
fictional; replace them with reviewed evidence and adapt the presentation, not the verdict.
See [analysis](references/analysis.md) and [storyboard](references/storyboard.md). `init`
creates a draft, not a complete analysis.

If this harness cannot inspect frames or execute the CLI, state the missing capability.
Do not invent contacts, substitute an unverified custom renderer, or claim a finished video.

## Setup

Run the CLI from the installed skill's bundled uv project. `[skill-dir]` is
Claude's path token; on another harness resolve the directory containing this SKILL.md
and use its `scripts` subdirectory. Do not use a path from another machine or assume
bare `playbreak` is installed globally:

```bash
uv run --project "[skill-dir]/scripts" playbreak --help
uv run --project "[skill-dir]/scripts" playbreak doctor
```

Use `--help` on each subcommand for its arguments. Doctor reports working hardware
encoders. Prefer VideoToolbox on Mac, NVENC, QSV or AMF on Windows, NVENC, QSV or VAAPI
on Linux, and hardware decode (D3D11VA on Windows without CUDA) when usable. If hardware fails on the actual source, record the failure and use software;
respect an explicit CPU-only request. Hardware codecs need codec-specific settings;
VideoToolbox uses a bitrate rather than CRF. Do not promise GPU acceleration for CPU
OpenCV filters. See [enhancement](references/enhancement.md).

## Workflow

1. **Scope the play.** Establish the sport, source, target player/team, decisive interval,
   and output language. Use team colors and jersey numbers for unknown identities.
   Ask for names only when needed; never invent them. Pick a built-in sport profile or
   a custom YAML court/ball profile. See [analysis](references/analysis.md).
2. **Inspect.** Probe a contact sheet, then gridded native frames and closely spaced
   tiles around each contact, turnover or shot. Keep an evidence ledger with source
   times, observed action, uncertainty, consequence and a practical alternative.
   Trace the whole causal chain through the confirmed end of the requested interval.
   Separate an earlier recoverable mistake from the later sequence that loses the point.
   Verify each team's touch count; inspect the dig, second touch, converging players,
   final contact, ball flight and landing rather than stopping at the first plausible fault.
3. **Present findings and script.** Explain the observed result, contributing factors,
   and coaching cues. Show the segment plan and exact narration before voice generation
   and the full render. Use existing approval when the user already supplied or approved
   the script. Live calls should be energetic and brief; the analyst should explain
   technique and options. Avoid claiming inaudible calls, inferred intent, depth or
   exact court distances as fact.
4. **Configure the project.** Default to `broadcast-pro`; use `clean-light` or a custom
   theme when requested. Keep chapter plates, semi-transparent panels, shadow/glow,
   animated rings and callouts, replay tags and transitions. Stage cues with narration.
   Accept the user's template and override colors, fonts, labels, transitions, language, voices,
   commentary pace and audio levels in YAML. Do not hard-code names or styles in Python.
   See [theming](references/theming.md) and [storyboards](references/storyboard.md).
5. **Track and fit.** Seed player/ball tracks from gridded frames. Inspect and correct
   drift, missing detections and occlusions. Split flights at every contact, bounce,
   deflection or camera cut; fit each separately. Never connect across unknown gaps.
   Run `playbreak track JOB fit --id NAME --contacts FRAME ...` on each ball track;
   verify nonempty `tracks/NAME.fit.json` against frames at the contacts and apex. Use
   `type: trail`, `head: false` and an open ring; `type: ball` draws a dot. Fitting is a
   separate required step, not an automatic effect of tracking or antialiasing. Do not
   replace an untrackable flight with an invented curve. Keep illustrative alternatives
   distinct from measured tracks. When an imported evidence bundle's ball trail misses
   the ball, run `playbreak track JOB refine` and review it before switching the manifest.
   See [tracking](references/tracking.md).
6. **Enhance replays.** Crop from the native source before resizing; avoid a 1080p
   intermediate in a 4K render. Use area reduction for downscaling, Lanczos for zoom,
   restrained denoising/sharpening and motion interpolation for slow playback when it
   improves the clip. Check fast balls, hands and occlusions against original frames;
   fall back to native frame holds if interpolation distorts the action. AI upscaling
   is optional, and must work without TensorFlow on Mac. See [enhancement](references/enhancement.md).
7. **Voice and preview.** Narration is enabled by default. Author `calls` for live play
   and analyst `vo` for each breakdown, then run `playbreak check JOB` before synthesis.
   Run `playbreak voice JOB`, then `playbreak preview JOB --require-voice`. If online
   Edge is unreachable, run `playbreak voice JOB --provider offline` (installed macOS or
   Windows voice). On Linux, or for a more natural local voice, follow
   [offline voice](references/offline-voice.md): reuse a model `playbreak models list`
   shows as ready; otherwise ask the user to approve the download size and choose the
   folder before running `playbreak models voice PROVIDER --dir FOLDER --yes`. Otherwise
   use supplied audio or report the blocker. Never silently omit
   speech. Check text, accents/CJK,
   contrast, clipping, overlay alignment under zoom, animation and visual density.
   Keep the ball and decisive contact visible. Fonts and graphics render at output size.
8. **Render and mix.** Render with the working hardware encoder and mix energetic live
   commentary, calmer analysis, venue sound ducked under live play and restrained
   transitions. Keep replays and freezes free of venue sound unless the user asks for
   it. Run a short motion preview before the full export. See [audio](references/audio.md).
   Landscape renders default to HEVC at a balanced delivery bitrate (20 Mb/s for
   4K30), with H.264 where HEVC cannot encode; use `--codec h264` for players that
   need it. `portrait-coach` stays H.264. H.264 targets are 1.5 times HEVC's.
9. **Verify delivery.** Run QA for dimensions, duration, frame count, audio loudness,
   peaks, silence and contact-sheet output. Open the sheet and inspect motion around
   contacts and transitions; passing numeric checks alone cannot prove the analysis.
   Report the final mixed `build/final.mp4`, resolution, duration, encoder, checks and
   any limitations. `build/video-silent.mp4` is an intermediate. Listen to live calls,
   an analyst passage and a transition; an audio stream alone does not prove voiceover.

Final `render`, `build`, `mix` and `qa` run delivery preflight. Only for an explicit
user-requested silent/raw diagnostic set `delivery: {narration: false, fitted_trails: false}`
in project.yaml, or just the applicable key. These flags only relax preflight checks. For a
silent diagnostic, remove `vo`/`calls`, but first replace every `@word` and `vo_end` cue with
segment-local seconds and give each narrated segment a numeric `duration`, because both can
come from narration. Then run `render` and deliver `build/video-silent.mp4`, which has no
audio track. `build` and `mix` would add venue sound and effects. Explain the override in
the delivery report.

## Long-form horizontal coaching programmes

For YouTube or television breakdowns, use `output.profile: portrait-coach`,
`output.layout: horizontal`, `output.presentation: broadcast` and omit `portrait.frames`.
The programme follows the authored segments and measured narration rather than a short's
frame budget. Alternate full-frame replay chapters with large tactical/flight views and
synchronized footage insets. Use `presentation: footage | analysis | split` per segment,
with `chapter` for a chapter heading. Establish the whole play before annotating it;
explain positioning, technique and a practical drill in separate chapters. No duration
limit applies. When the user supplies a logo, roster, venue or team details, add them under
`teams` and `event` and use `title`, `roster`, `player` and `close` cards; chapters then get a
team bug and logo stingers. Never invent missing details, and name only the focus player. See
[broadcast programmes](references/broadcast.md) for sequencing, graphics and script approval.
Voice-provider wording stays out of on-screen replay bugs.

## Portrait coaching shorts (opt-in)

Use `output.profile: portrait-coach` (default `1080x1920`; any even size from 1:1 to 9:21
tall, such as `1080x1350` for 4:5 feeds; H.264 SDR, exact `portrait.frames`) only when
vertical analysis is requested. Set `output.layout: horizontal` (default `1920x1080`; 5:4 to
21:9 wide) for the same coaching storyboard side by side. Panes re-proportion to the aspect.
See
[portrait](references/portrait.md), [tracking](references/tracking.md#imported-evidence-bundles-portrait-coach),
[audio](references/audio.md#portrait-coaching-shorts),
[the portrait example](references/examples/portrait-coaching.yaml) and
[the no-XYZ basketball variant](references/examples/portrait-coaching-no-xyz.yaml).

- **Clean source, ledger and uncertainty.** Start from clean zero-based CFR footage; flag
  burned-in names (`embedded_names: true`) rather than auto-patching. Import optional
  reviewed tracks via `portrait.evidence`; never execute supplied HTML/scripts. Require a
  reviewed ledger for named contacts: proximity never assigns a player, and occluded or
  unconfirmed contacts stay `actor: null` with neutral wording. If XYZ `flight` is absent,
  degrade visibly (`portrait.fallback: board | detail | error`, stamped `NO DEPTH DATA`)
  and never imply exact clearance. Mark earlier comparison clips with `earlier: true`.
- **Optional model proposals.** The workflow works completely offline with no API key or
  model. Before sending any frames or audio to an external video/audio model, get explicit
  user permission. Treat proposals as unconfirmed candidates
  ([candidate packet](references/examples/candidate-packet.json)) and verify every window
  on native frames locally before confirming.
- **Name budget, script approval and coached close.** Enforce `portrait.focus` /
  `portrait.names` / `portrait.mentions` (default 1 spoken mention) across narration,
  labels, captions and SRT. Reserve observed `beat: outcome` plus four clearly separated
  recommendations (`team`, `player`, `drill` with `reps`/`target`, and `cue` checklist held
  at least 3 seconds) before optional replays (`optional: true`, `priority`). Show the
  exact script and set `portrait.approved: true` only after user approval. Keep closing
  beats in matched replay motion rather than freezing one frame across the entire close,
  and use `portrait.jerseys`, `footage_zoom`, `pane.phases`, `pane.callout`, and rich
  `drill`/`checklist` options so both panes stay active and readable. Measure real takes
  (`provider`, `supplied`, `aligned` via optional offline `faster-whisper`, or `estimated`
  with phrase-only captions; MLX uses brisk sports-reporter `instruct` by default, and
  `takes: N` keeps the Whisper-verified clearest of N seeded reads); never
  cut or speed up speech after synthesis—if required speech exceeds `portrait.frames`,
  report the deficit and request a shorter script. Write connected commentary that follows
  the play into the coaching advice; read across segment boundaries. Drive motion from words (`@word` cues on `reveal`, `phases`, `steps`, `tosses`,
  `partner.at`, `partner.call_at`) instead of guessed seconds.
- **Preview, QA and handoff.** Run `playbreak check JOB`, `playbreak voice JOB`,
  `playbreak preview JOB` (stills plus Reels and LinkedIn masks),
  `playbreak preview JOB --motion` (voiced 720×1280 preview on the same frame plan), and
  `playbreak build JOB` (or `render`, `mix`, `qa`). `build/video-silent.mp4` is an
  intermediate; `build/final.mp4` is the sole narrated final (`build/diagnostic-silent.mp4`
  only for an explicit `delivery: {narration: false}` silent diagnostic with `vo`/`calls`
  removed). Failed reruns isolate older finals as `.stale`, and failed QA renames to
  `.rejected`. Report `build/final.mp4`, `build/final.srt`, `build/manifest.json`,
  `qa/report.json`, exact frame and 48 kHz stereo sample counts, loudness/peak (−14 LUFS /
  −1 dBTP default), both channels, BT.709 color, caption channels (burned, SRT, embedded),
  Reels/LinkedIn masked sheets, and keep human visual, listening, device and independent
  reviews explicitly pending.

## Boundaries

This skill analyses play; plain trimming, format conversion, plain 9:16 resizing and
highlight assembly route to `trove-ffmpeg` or `trove-video-edit`. Use `trove-video-review`
for an independent final visual review when available. For a full match, identify relevant
episodes first, then build a chaptered player/team breakdown; do not imply a few clips
establish match-wide statistics. Count events only within the footage actually reviewed.
