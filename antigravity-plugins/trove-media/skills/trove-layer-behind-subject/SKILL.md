---
name: trove-layer-behind-subject
description: "Place a title, logo, graphic, Lottie, B-roll clip or trusted React/GSAP/Three animation behind a moving person, object or rigid scenery in a local video, so the subject passes in front of it. Finds the occluder only inside the requested time window (automatic foreground, a prompted subject, or a traced roofline tracked through a camera pan), renders a transparent Remotion layer, composites in the source's native bit depth and HDR transfer, and re-encodes only the GOPs around the effect. Mixes an optional timed music bed or synthesized whoosh and impact cues with speech ducking. Not for captions or overlays drawn on top of everything, background replacement, green-screen keying or B-roll search. Use when: put text behind the speaker in my video; make the title appear behind the person walking past; place a logo or graphic behind a moving object; put a title behind the buildings or skyline in a drone shot; play b-roll behind the product so it stays in front."
license: MIT
compatibility: "Requires Python 3.12, Node.js 24 with npm, and ffmpeg/ffprobe with libx264\nand libx265 on PATH. A per-job setup downloads pinned models, Python wheels,\nnpm packages and a headless Chromium. Exercised on macOS arm64 only; Linux\nand Windows paths are untested.\n"
metadata:
  trove-category: designs-media
  trove-category-label: "Designs & media"
---
<!-- AUTO-GENERATED from SKILL.md.tmpl — do not edit directly -->
<!-- Regenerate: bun run build:skills -->
> **Paths:** `[skill-dir]` is the directory that contains this SKILL.md. It is not an environment variable. Replace it with that directory's absolute path (quoted, since it may contain spaces) before you run a command or open a file.


# Layer behind subject

A person, object or rigid piece of scenery in the source passes **in front of**
an inserted layer. The skill finds the occluder only in the requested window,
renders the layer as transparent frames with Remotion, blends it into the
decoded source frames in their native format behind a holdout matte, and
re-encodes only the GOP span around the effect when that verifies. Everything
runs locally. Nothing is uploaded.

`[skill-dir]` is this skill's directory (other hosts rewrite it to
`[skill-dir]`). Every command below is:

```sh
python3.12 "[skill-dir]/scripts/run_sandwich.py" --project JOB ...
```

`JOB` is a private directory per shot, outside the skill directory, such as
`./out/arrival`. It holds the environments, weights, mask cache, runs and
deliveries. Never put footage, weights or renders inside the skill directory.

Out of scope: captions, lower thirds and any graphic on top of the whole
picture, background replacement, keying, B-roll search and plain trims. Hand
those to `trove-ffmpeg` or `trove-video-edit`.

## 1. Gather inputs

Do not set up or render until all four are known. Ask for whatever is missing.

1. A local source file (no URLs).
2. An inclusive start and end time, in seconds or `HH:MM:SS.ms`. A full-clip
   request means 0 to the probed duration.
3. Exactly one layer: `--text`, `--overlay` (PNG, static SVG, Lottie JSON,
   alpha MOV/WebM or opaque video) or `--custom-layer` TSX.
4. The occluder. Choose and confirm it:

| Occluder | Backend | What to pass |
| --- | --- | --- |
| One obvious foreground subject | `rembg` (default) | Nothing |
| One of several people or objects | `sam2` | `--point X,Y` or `--box X1,Y1,X2,Y2` on the first active frame |
| Rooftops, skyline, wall, sign | `track` | `--occluder roofline.json --reference-time T` |

Coordinates are upright display pixels from the top left. For SAM, export the
first active frame and confirm the point or box with the user. For scenery,
trace the contour as in `references/scenery-occluders.md`. Add
`--lock-to-scene` when the camera moves and the layer should stay attached to
the scenery. Read `references/subject-selection.md` before picking a prompt.

Then probe without writing anything:

```sh
... --project JOB --input clip.mp4 --start-time 2 --end-time 4 --text ARRIVE --dry-run
```

It reports the native format, the first and last window frames, whether smart
render is eligible (`fullReason` is null when it is), and the space estimate.
When a full encode is certain, it also reports `videoMbps` and
`estimatedOutputMB`.

## Decision Gate: per-job setup

Context: `--setup` downloads pinned BiRefNet weights (about 1 GB), SAM 2.1
tiny and its PyTorch runtime when `--backend sam2` is selected, Silero VAD
with `--duck-speech`, hash-locked Python wheels, npm packages and a headless
Chromium, all into `JOB`. Remotion is not MIT: its free license covers
individuals and companies of up to three people (https://www.remotion.dev/license).
Model and package terms are listed in the repository's `THIRD_PARTY.md`.
Question: May I prepare this job with these downloads, and does the Remotion
license fit your use?
Options:
- A. Set up with the backends this shot needs.
- B. Reuse an existing prepared job.
- C. Stop.
Default: C, because downloads and license eligibility are the user's call.

```sh
... --setup --project JOB [--backend sam2] [--duck-speech]
... --doctor --project JOB [--backend sam2] [--duck-speech]
```

Setup is the only step that touches the network. `--doctor` only checks. A
backend that was not set up fails when requested; it never falls back.

## 2. Preview, then render

Preview three to five frames inside the window, including where the subject
crosses the layer (and the reference frame for scene lock). `auto` picks the
entrance, the settled reference frame and the exit:

```sh
... --project JOB --input clip.mp4 --start-time 2 --end-time 4 \
  --text ARRIVE --animation rise-behind --x 960 --y 420 --preview-frames 66,90,114
```

Open every still and edge crop in the run's `qa/` folder at 100%. Fix one
thing at a time and preview again. Title, style, position, animation and plate
changes reuse cached mattes. Feather, erode and `--fill-below` re-refine the
cached raw masks. None of these costs new inference. A new window, backend,
prompt or occluder can.

Two warnings name frames the stills did not show. Treat both as blockers.
**Layer shows below the traced occluder** appears on previews and renders: a
track contour stops above the frame edge and the layer leaks into water or
street below it. Add `--fill-below`, raise the layer or retrace. **Thin detail
missing** compares each matte with its neighbours, so it skips sparse previews
and appears on the render. It lists frames where a mast, antenna, cable or
fingers drop out. Do not deliver that render. Preview a frame from each listed
run, add `--holdout` or switch to `sam2`, and render again to a new name.
`references/mask-review.md` and `references/scenery-occluders.md` have the
details.

When the previews look right, render with a new `--output` name:

```sh
... --project JOB --input walk.mp4 --start-time 2 --end-time 00:00:04.000 \
  --text ARRIVE --animation slide-up --x 960 --y 420 \
  --feather 1.2 --erode 1 --output JOB/final.mp4

... --project JOB --input market.mov --start-time 1.25 --end-time 5 \
  --backend sam2 --box 320,120,760,980 \
  --overlay neon.webm --x 540 --y 650 --scale 0.8 --rotation -6 \
  --audio-path score.wav --audio-start 1 --audio-trim 8 \
  --audio-volume 0.25 --fade-in 0.3 --fade-out 0.6 --duck-speech \
  --output JOB/market.mp4

... --project JOB --input skyline.mp4 --start-time 12 --end-time 15 \
  --backend track --occluder roofline.json --reference-time 13.5 \
  --lock-to-scene --fill-below --text SKYLINE --animation rise-behind \
  --style "[skill-dir]/assets/styles/giant-title.json" --x 1920 --y 640 \
  --audio-path JOB/sfx.wav --audio-start 12 --audio-volume 0.8 \
  --output JOB/skyline.mp4
```

**Presets and sound.** `assets/styles/giant-title.json` is a borderless title
about a third of the frame tall that shrinks to fit 86% of the width.
`assets/styles/glow-badge.json` is a glowing, tilted badge with a sheen sweep.
Copy one into `JOB` and adjust it as described in `references/styles.md`.
`scripts/sfx.py` writes a deterministic whoosh, impact and shimmer cue sheet
with no downloads. Time the impact to the moment the title settles, then mix
it with `--audio-start` at the window start. The source audio stays under it,
and the true-peak gate still applies:

```sh
python3.12 "[skill-dir]/scripts/sfx.py" --out JOB/sfx.wav --duration 3 \
  --cue whoosh:0 --cue impact:0.68 --cue shimmer:0.68:0.8
```

Flags by group (`--help` lists all):

| Group | Flags |
| --- | --- |
| Edge | `--feather` sigma (default 1), `--erode` radius (default 0), `--shadow` (occluder shadow on the layer), `--holdout` extra foreground, `--fill-below` (track only) |
| Placement | `--x --y` centre (default canvas centre; reference frame under scene lock), `--scale`, `--rotation` clockwise degrees |
| Motion | `--animation pop\|slide-up\|tilt\|rise-behind\|none` (pop for text), `--style` JSON (`references/styles.md`) |
| Plate | `--plate-match auto\|off`, `--grain`, `--layer-blur`, `--bloom`, `--shading`, `--seed` (`references/plate-matching.md`) |
| Audio | `--audio-path`, `--audio-start` (timeline), `--audio-trim` (source in-point), `--audio-volume` 0–1, `--fade-in`, `--fade-out`, `--bed-gain-keys`, `--duck-speech` |
| Encode | `--encode smart\|full`, `--profile compact\|balanced\|high\|master`, `--codec hevc\|h264\|source`, `--decode auto\|software`, `--normalize-fps NUM/DEN` (variable frame rate only; forces full), `--qa-frames 3\|4\|5` |
| Preview | `--preview-frames N,N,N\|auto` |

**Encode size.** A smart render keeps the source codec and matches its
settings. A full encode of 8-bit or 10-bit 4:2:0 footage writes HEVC (`hvc1`)
at the `balanced` profile, 22 Mb/s for 4K at 30 fps, also when the source is
H.264. This applies to `--encode full` and to a fallback from smart render.
`--codec source` keeps the source codec, and `--profile high` or `master`
raises the bitrate. `--codec h264` writes balanced H.264 (36 Mb/s for 4K at 30
fps) for players without HEVC; a source in another codec is then encoded in
full. 4:2:2 and 4:4:4 sources keep their codec and the previous
near-transparent settings. Report `videoMbps` and `sampleEntry` with the path.

**Decoding.** 8-bit and 10-bit 4:2:0 frames are decoded on the GPU
(VideoToolbox on macOS, FFmpeg's `auto` elsewhere) with the same pixels as the
software decoder. A decoder that cannot start falls back to software. It frees
the CPU but is not always quicker: on an Apple M4 Pro, 4K 8-bit decodes took
longer than in software. Use `--decode software` when wall time matters more.

Without `--audio-path` the source audio is stream-copied. Remotion never
renders audio or the base picture.

**Custom TSX** runs as arbitrary code in the render browser; it is not
sandboxed. Read the file, tell the user what it does, and pass
`--trust-custom-layer` only after they approve. Lottie JSON is data and is
validated instead. See `references/custom-layers.md` and the GSAP and Three
examples in `assets/remotion-template/examples/`.

## 3. Review and report

The final stdout line is JSON: `output`, `mode` (`smart` or `full`) and
`reason`, `sampleEntry`, `lufs`, `peak`, `inferences`, `cacheHit`, `warnings`,
`tracking` (worst scene-track error against its budget, when tracked),
`report` (path to `qa/report.json`), and `technical`, `visual`, `listening`
and `hdr` states. A technical pass means timing, streams, packet identity and
loudness checks passed, and that an HEVC delivery is tagged `hvc1`, which
QuickTime and Apple devices require. Report the sample entry with the path.
Visual, listening and HDR stay `unchecked` until a person inspects the
evidence: say so plainly, follow `references/mask-review.md`, and offer
`trove-video-review` for an independent check. Previews of HDR sources are
tone-mapped proxies; never approve brightness from them.

## Recovery

Exit 2 is bad input, 3 a runtime or setup failure. The message names the fix
and the run folder keeps diagnostics.

| Symptom | Action |
| --- | --- |
| A hand or limb vanishes behind the layer | Switch to `sam2` with a point on the subject, or shorten the window to the frames that work |
| Halo or dark fringe on the edge | Raise `--erode` by 1 or lower `--feather`; preview again |
| Mast, antenna or cable missing in listed frames | Add `--holdout` (a polygon that follows the scene track, or one PNG per output frame for a moving subject) or switch to `sam2` |
| Layer visible below a traced roofline | Add `--fill-below`, raise `--y`, or retrace the contour down to the frame edge |
| Scene track failed at frame N | Split at N or retrace the contour (`references/scenery-occluders.md`) |
| QuickTime will not open the delivery | Check `sampleEntry`. This build always writes `hvc1` for HEVC; never remux an `hev1` file by hand. Re-render an older delivery |
| `fullReason` set | Accept the full encode, or re-export the source with closed GOPs |
| busy job | Another render owns the job; wait for it or use a new `JOB` |
| Missing tools or browser | Run `--doctor`; rerun `--setup` after approval |

Contracts, exit codes and the full recovery table are in
`references/runtime-spec.md` and `references/adapters.md`.
