---
name: trove-play-breakdown
description: "Analyse recorded ball-game footage for a player or team and produce a broadcast-style breakdown video with evidence-based commentary, zoomed slow motion, fitted ball trails, animated telestration, and tactical diagrams. Includes professional templates with configurable colors, fonts, language, voices, and audio. For rallies, possessions, scoring sequences, and technique analysis across ball sports."
compatibility: "Requires Python 3.11–3.13, uv, FFmpeg and ffprobe. Mac, Linux or Windows. No TensorFlow runtime required."
when_to_use: "analyse why a team lost a rally or possession; make a sports player breakdown video with telestration and commentary; explain a ball-game play with zoomed slow motion; create a broadcast-style coaching analysis video"
user-invocable: true
metadata:
  trove-category: sports
  trove-category-label: Sports
---
<!-- AUTO-GENERATED from SKILL.md.tmpl — do not edit directly -->
<!-- Regenerate: bun run build:skills -->

## Session Init

This skill ships Trove conventions. Prefer existing project patterns over generic best practices when they conflict.

# Play breakdown

Turn observed play into an explanation the viewer can follow. Read the decisive frames
before writing the verdict. Gflow is optional; the included `playbreak` tools handle
probing, tracking, motion, graphics, voice, rendering and QA. These defaults apply on
any harness; do not depend on previous chats, local job files or a particular model.

## Default deliverable

Unless the user asks otherwise, deliver a **narrated broadcast breakdown** using the
bundled `playbreak` engine and `broadcast-pro`. Include energetic live calls, a calmer
analyst, detailed chaptered replays through the actual point-ending event, open ball
rings, smooth fitted trails, animated callout panels, eased zooms, replay tags, stinger
transitions, an illustrative tactical alternative and a keys card. A moving dot, plain
static captions or a silent video is not the default. Keep the ball visible and stage
one explanation at a time; more overlays are not automatically better.

Read [the bundled example](references/examples/volleyball-rally.yaml) before authoring the storyboard.
Its names, times, positions and conclusions are fictional. Replace them with reviewed
evidence; adapt the presentation, not the verdict. See [analysis](references/analysis.md)
and [storyboard](references/storyboard.md). `init` creates a draft, not a complete analysis.

If this harness cannot inspect frames or execute the CLI, state the missing capability.
Do not invent contacts, substitute an unverified custom renderer, or claim a finished video.

## Setup

Run the CLI from the installed skill's bundled uv project. `${CLAUDE_SKILL_DIR}` is
Claude's path token; on another harness resolve the directory containing this SKILL.md
and use its `scripts` subdirectory. Do not use a path from another machine or assume
bare `playbreak` is installed globally:

```bash
uv run --project "${CLAUDE_SKILL_DIR}/scripts" playbreak --help
uv run --project "${CLAUDE_SKILL_DIR}/scripts" playbreak doctor
```

Use `--help` on each subcommand for its arguments. Doctor reports working hardware
encoders. Prefer VideoToolbox on Mac, NVENC, QSV or VAAPI elsewhere, and hardware decode
when usable. If hardware fails on the actual source, record the failure and use software;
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
   distinct from measured tracks. See [tracking](references/tracking.md).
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

## Boundaries

This skill analyses play; plain trimming, format conversion and highlight assembly route
to `trove-ffmpeg` or `trove-video-edit`. Use `trove-video-review` for an independent final
visual review when available. For a full match, identify relevant episodes first, then
build a chaptered player/team breakdown; do not imply a few clips establish match-wide
statistics. Count events only within the footage actually reviewed.
