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
probing, tracking, motion, graphics, voice, rendering and QA.

## Setup

Run the CLI from the bundled uv project:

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
   Trace the whole causal chain; a final error need not be the sole cause.
3. **Present findings and script.** Explain the observed result, contributing factors,
   and coaching cues. Show the segment plan and exact narration before voice generation
   and the full render. Use existing approval when the user already supplied or approved
   the script. Live calls should be energetic and brief; the analyst should explain
   technique and options. Avoid claiming inaudible calls, inferred intent, depth or
   exact court distances as fact.
4. **Configure the project.** Start with `broadcast-pro` or `clean-light`. Accept the
   user's template and override colors, fonts, labels, transitions, language, voices,
   commentary pace and audio levels in YAML. Do not hard-code names or styles in Python.
   See [theming](references/theming.md) and [storyboards](references/storyboard.md).
5. **Track and fit.** Seed player/ball tracks from gridded frames. Inspect and correct
   drift, missing detections and occlusions. Split flights at every contact, bounce,
   deflection or camera cut; fit each separately. Never connect across unknown gaps.
   Use smooth antialiased vector trails, with illustrative alternatives visually
   distinct from measured tracks. See [tracking](references/tracking.md).
6. **Enhance replays.** Crop from the native source before resizing; avoid a 1080p
   intermediate in a 4K render. Use area reduction for downscaling, Lanczos for zoom,
   restrained denoising/sharpening and motion interpolation for slow playback when it
   improves the clip. Check fast balls, hands and occlusions against original frames;
   fall back to native frame holds if interpolation distorts the action. AI upscaling
   is optional, and must work without TensorFlow on Mac. See [enhancement](references/enhancement.md).
7. **Voice and preview.** Generate voice clips with word timings, or use supplied audio.
   Preview every segment and each cue at final aspect ratio. Check text, accents/CJK,
   contrast, clipping, overlay alignment under zoom, animation and visual density.
   Keep the ball and decisive contact visible. Fonts and graphics render at output size.
8. **Render and mix.** Render with the working hardware encoder and mix energetic live
   commentary, calmer analysis, venue sound ducked under live play and restrained
   transitions. Keep replays and freezes free of venue sound unless the user asks for
   it. Run a short motion preview before the full export. See [audio](references/audio.md).
9. **Verify delivery.** Run QA for dimensions, duration, frame count, audio loudness,
   peaks, silence and contact-sheet output. Open the sheet and inspect motion around
   contacts and transitions; passing numeric checks alone cannot prove the analysis.
   Report the final path, resolution, duration, encoder, checks and any limitations.

## Boundaries

This skill analyses play; plain trimming, format conversion and highlight assembly route
to `trove-ffmpeg` or `trove-video-edit`. Use `trove-video-review` for an independent final
visual review when available. For a full match, identify relevant episodes first, then
build a chaptered player/team breakdown; do not imply a few clips establish match-wide
statistics. Count events only within the footage actually reviewed.
