# Portrait coaching shorts (`portrait-coach`)

Opt into `output.profile: portrait-coach` only when the user asks for a vertical (9:16) coaching breakdown or synchronized stacked technique comparison. Ordinary sports analysis stays landscape (`broadcast-pro`, 16:9). Plain vertical resizing, trimming or re-encoding without coaching analysis routes to `trove-ffmpeg` or `trove-video-edit`.

Start from [the fictional volleyball portrait example](examples/portrait-coaching.yaml) or [the no-XYZ basketball variant](examples/portrait-coaching-no-xyz.yaml). Replace every time, track, event and script line with evidence from the user's recording.

## Clean source and optional evidence

1. **Prefer clean original footage.** Avoid footage with burned-in captions or scoreboards when clean camera video is available. Flag burned-in overlays or visible jersey/scoreboard names (`embedded_names: true` on the affected segment) for human review; do not automate caption patching.
2. **Require zero-based CFR input.** Both panes and audio share one frame schedule. Variable-rate or shifted-timestamp recordings are rejected before encoding; transcode to CFR first if needed.
3. **Reuse reviewed analysis when available.** Point `portrait.evidence` to a local JSON manifest (`evidence.json`). See [tracking](tracking.md#imported-evidence-bundles-portrait-coach) for track columns, units, axes, calibration suppression and gaps. Without a bundle, seeded tracking and native close-ups still work.
4. **Never attribute by proximity.** Only a ledger entry with `review: confirmed` names an actor or keeps non-neutral wording. Candidate, uncertain or occluded contacts keep `actor: null` and neutral text (for example, *"Two players converge behind the screen; the contact is hidden, so the actor remains unconfirmed"*).
5. **Degrade missing depth visibly.** Single-camera estimates cannot prove exact clearance. When no `flight` XYZ track exists, `portrait.fallback` (`board`, `detail`, or `error`) replaces requested `flight` views with the 2D board or close-up and stamps `NO DEPTH DATA` on screen.

## Optional model-assisted candidate proposals

The full workflow runs locally without an API key, network access or any particular model. If a host offers a video or audio understanding tool (such as frame-window inspection) to propose candidate intervals:

- **Ask permission first.** Obtain explicit user approval before transmitting any frames, crops or audio clips to an external service, state what will be sent, and offer the local `playbreak probe` path.
- **Keep proposals unconfirmed.** Record proposals in a host-neutral candidate packet (`state: "candidate"`, `actor: null`); see [the example candidate packet](examples/candidate-packet.json).
- **Verify on native frames locally.** Run `playbreak probe JOB zoom` on every proposed window before writing `evidence.json`. Model output must never set `review: confirmed` automatically. Keep abstentions explicit when frames are occluded or inconclusive.

## Profile schema and stacked layout

```yaml
output:
  profile: portrait-coach
  layout: portrait           # portrait (default, stacked) or horizontal (side by side)
  size: 1080x1920            # default; any even WxH, 360-4096 px: portrait 1:1 to 9:21 tall, horizontal 5:4 to 21:9 wide
  fps: 30                    # integer or rational string, e.g. '30000/1001'
  codec: h264                # H.264 required for social SDR delivery
portrait:
  version: 1
  frames: 1800               # exact output frame budget (60s @ 30 fps -> 2,880,000 samples/ch)
  platforms: [reels, linkedin]
  evidence: evidence.json    # optional job-relative manifest
  masks: masks.yaml          # optional custom normalized Reels/LinkedIn mask file
  fallback: board            # board | detail | error when flight XYZ is absent
  focus: a                   # only subject whose aliases may appear in text/speech
  names: {a: [Sam], b: [Jo]}
  jerseys: {a: "23", b: "25"}   # optional jersey numbers rendered inside court discs
  teams: {a: home, b: away}     # optional home/away team colours on court views
  badge: "SAM  #23"             # optional top-left bug (audited by focus name allowlist)
  footage_trail: fade            # fade (default) or off: the ball trail drawn on the footage
  mentions: 1                # spoken focus-name cap (mirrored captions do not double-count)
  approved: false            # set true only after the user approves the exact script
  srt: true                  # emit paired .srt beside final.mp4
```

**Sizes and aspect ratios.** 1080×1920 (portrait) and 1920×1080 (horizontal) are defaults, not requirements. Pick the size per platform, for example 1080×1350 for 4:5 feeds, 1080×1080 square, 1440×2560 or 2160×3840 for high-density vertical, 2560×1080 ultra-wide, or 1440×1080 for 4:3. Design width is fixed (1080 portrait, 1920 horizontal), so type and line weights scale with the output width; design height follows the aspect ratio. Each region is re-proportioned, not stretched: in portrait the footage pane takes the same share of height and the analysis pane keeps at least 400 design px, with the strip and header heights unchanged; in horizontal the footage column, caption band (at least 120 px) and right-hand analysis pane follow the height. Platform masks are fractions of the frame, so they follow too. Board, checklist and label positions are fitted inside the derived panes, and the placement audit runs at the chosen size. Sizes too short for a stacked layout are rejected with a pointer to `output.layout: horizontal`. Previews keep the output aspect with a long side of 1280 px.

At the default 1080×1920 the stacked canvas allocates `[0, 800)` to full-bleed native footage, `[800, 884)` to a label strip with the live clip clock, `[884, 990)` to the beat-accented header (view title, note, tag chip, or live X/Y/Z telemetry on `flight`), and `[990, 1920)` to the lower analysis pane, with no progress bar. The footage carries top and bottom gradients and two-line spoken captions (theme `caption` font, 34–46 design px, sentence case unless `style.caption_case: upper`) with the spoken word highlighted, sitting on the lower gradient. It also shows a quiet trail of the observed ball: detections are smoothed in time with local quadratics, the stroke fades from clear at its tail to 55% opacity, and it ends outside a circle of about two ball diameters around the ball, so the ball itself is never covered (`portrait.footage_trail: off` removes it), and a small unfilled focus floor ring at 42% opacity so the feet remain visible. Court views use a round panelled ball marker. Ball trails are fitted display curves inside each uninterrupted evidence span, with endpoints pinned; they never bridge a contact, cut or tracking gap, and do not replace the source samples. Distance, apex and clearance plates have 38% opacity. The 3D net has a 20% opaque surface with a faint mesh, drawn over far-side players and behind near-side players. With a `homography` track (see [tracking](tracking.md#imported-evidence-bundles-portrait-coach)) the ring is a true court-plane circle and `pane.route` is also drawn on the floor; without one an ellipse is used. A chevron and name chip mark the focus, switching to a shoulder leader when the ball is near the head, and all of it stays clear of contacts. Replays use a compact return-arrow icon on a translucent plate, omitted in live play; voice-provider wording is not shown. Both panes read one `Frame` per output index, pinning confirmed contacts to their original native frames across speed changes, freezes and cuts.

Set `output.layout: horizontal` (default `size: 1920x1080`) for a side-by-side version of the same storyboard, voice and frame plan. At 1920×1080 the left column is 1280×720 footage at the top, a two-line caption band below it, then the label strip and header; the right column is the 640×1080 analysis pane. The closing checklist stacks its cards in the right pane above the minimap. Horizontal layout does not apply the Reels/LinkedIn masks, so `portrait.platforms` is ignored for its text audit. All portrait segment options, word cues, views and transitions work unchanged; the output still uses the `portrait-coach` profile so QA, voice and mixing are shared. Use a separate job folder (or `--output`) for the horizontal deliverable so it does not replace the vertical final.

Landscape-only segment keys (`overlays`, `diagram`, `transition`, `view`, `zoom`, `enhance`) are rejected under `portrait-coach`. Each portrait segment sets `type` (`live`, `breakdown`, or `footage`), one timing source (`freeze`, `time`, or `src_start` with optional `speed`), optional `crop: [x, y]`, optional `footage_zoom: 1..4`, optional `earlier: true` (labels an earlier comparison `EARLIER PLAY`), optional `event`, and `pane`. Keep closing beats in matched replay motion (`src_start`/`speed` or `time:`) rather than freezing the top pane on one still frame for the entire close; reserve `freeze` for decisive contact holds or a short `hold: true` tail.

| `pane.view` | Purpose | Key options |
| --- | --- | --- |
| `board` | Full-bleed moving 2D court that pushes in from the whole court to the active players (both teams when tracked), jersey-numbered discs, trails, contact order, routes | `route`, `partner_route`, `spacing: [id1, id2]`, `target_zone: [l, w, r]`, `phases`, `title`, `subtitle`, `reveal`, `push: true \| false` |
| `flight` | Perspective 3D half court that slowly orbits, net mesh, glowing arc limited to the recent flight, ground trace, apex chip, net-clearance chip, live X/Y/Z header | `angle: angled \| side`, `orbit: 0..90` degrees (default 26); marked `SINGLE-CAMERA ESTIMATE`; falls back if depth missing |
| `detail` | Zoomed native close-up of the same instant; protects hands/ball at contact | `subject: id`, `zoom: 1..6`, `zoom_end: 1..6`, `callout`; hides marker if unconfirmed or occluded |
| `drill` | Labelled animated drill (single or pair phase) with repetitions and target | Required with `beat: drill`, `route`, `instruction`, `reps`, `target`; optional `coach`, `tosses`, `steps`, `partner` |
| `checklist` | Four-part progressive closing checklist (≥ 3s on `cue`) with synced whole-court minimap | Required with `beat: cue`, `instruction`, optional `hold: true`, `minimap: true \| false` |

### Word cues and time curves

Motion follows the narration. Anywhere a timing cue is accepted you may give seconds into the segment, `vo_end`, `end-0.5`, `src=23.4` (a source time), or a spoken word: `@word` (first match), `@word#2` (second match), and `@word+0.2` / `@word-0.3` offsets. Cues resolve against the voiced word timings before the first frame is drawn, so a cue naming a word that is not said stops the render with an error. The following accept cues:

- `pane.reveal`: when a board route starts drawing.
- `pane.phases[].at`.
- `pane.steps` entries written as `{text, at}`.
- `pane.tosses[].at`.
- `pane.partner.at`.
- `pane.partner.call_at`.

Prefer word cues over guessed seconds.

Portrait `time:` keyframes follow a monotone cubic curve by default (segment `time_curve: smooth`), so slow motion eases in and out without overshooting a frame; `time_curve: linear` restores straight segments. Confirmed contacts still land on their native frame.

## Coaching close, budget fitting and names

- **Reserve the outcome and close.** Narrated shorts require one `beat: outcome` (observed result) and finish with `beat: team`, `player`, `drill`, `cue` in order. Keep observed play separate from recommendations.
- **Approve the script before voicing.** Show the user the exact narration and closing checklist first; set `portrait.approved: true` only after acceptance.
- **Fit whole phrases without cutting speech.** Mark lower-priority extra replays `optional: true` with integer `priority` (higher kept first). Unused frames are absorbed by a frozen segment with `hold: true` (or a frozen `cue` after a drop). If required speech exceeds `portrait.frames`, `playbreak` reports the exact deficit and stops—request a shorter script instead of truncating or accelerating takes.
- **Enforce the name budget.** Only `portrait.focus` aliases may appear in narration, labels, captions or SRT, up to `portrait.mentions` spoken times (default 1). Segments citing an event may name the focus player only when that event is confirmed as theirs (closing recommendations are exempt). See [audio](audio.md#portrait-coaching-shorts) for reporter pacing, timing sources (`provider`, `supplied`, `estimated`) and −14 LUFS / −1 dBTP mastering.

## Commands (verified against `playbreak --help`)

Run through the installed skill's uv project (`SKILL` is the directory containing `SKILL.md`):

```bash
# Offline synthetic runnable example (volleyball with reviewed tracks, or --sport basketball --no-xyz)
uv run --project "$SKILL/scripts" python -m playbreak.fixture JOB
uv run --project "$SKILL/scripts" python -m playbreak.fixture JOB_NO_XYZ --sport basketball --no-xyz

# Preflight evidence, names, budget, CFR timestamps and nested pane layout
uv run --project "$SKILL/scripts" playbreak check JOB

# Synthesize or ingest speech (requires portrait.approved: true for narrated jobs)
uv run --project "$SKILL/scripts" playbreak voice JOB                 # --provider offline | file | mlx | kokoro

# Still previews + Reels/LinkedIn masked sheets, then voiced motion preview (output aspect, long side 1280) on the same frame plan
uv run --project "$SKILL/scripts" playbreak preview JOB
uv run --project "$SKILL/scripts" playbreak preview JOB --motion --quality draft

# Full build: voice -> render (build/video-silent.mp4) -> mix (build/final.mp4 + .srt) -> numeric QA
uv run --project "$SKILL/scripts" playbreak build JOB                 # add --encoder libx264 --hwaccel none for CPU-only

# Stepwise render / mix / QA (pass --preview build/preview.mp4 to verify preview-to-final geometry)
uv run --project "$SKILL/scripts" playbreak render JOB --size 1080x1920 --fps 30
uv run --project "$SKILL/scripts" playbreak mix JOB
uv run --project "$SKILL/scripts" playbreak qa JOB --preview build/preview.mp4
```

Use hardware acceleration by default (`playbreak doctor` reports working encoders); fall back to `--encoder libx264 --hwaccel none` when hardware fails or the user asks for CPU-only.

## Silent diagnostic override

Only when the user explicitly requests a silent portrait diagnostic:

1. Set `delivery: {narration: false}` in `project.yaml` and remove `vo`/`calls` from all segments.
2. Run `playbreak build JOB`. Output lands at `build/diagnostic-silent.mp4` (never `build/final.mp4`), with verified digital silence in both channels and `status: "diagnostic"` in `build/manifest.json`.
3. State what remains required for publication: approved narration, `delivery.narration: true`, voiced motion preview, narrated `build/final.mp4` mastered to −14 LUFS / −1 dBTP with captions/SRT, and human review.

## Delivery handoff and independent reviews

- `build/video-silent.mp4` is an **intermediate** silent render (recorded under `intermediate` in `build/manifest.json`), never the final deliverable.
- `build/final.mp4` is the **sole final** for a successful narrated run. On a failed rerun, previous deliverables are moved to `.stale` (`build/final.stale.mp4`, `build/final.stale.srt`) and `build/manifest.json` records `status: "failed"`. On a QA rejection, the failing output is renamed `.rejected` unless `--keep-rejected` is passed.
- `qa/report.json` verifies decode, H.264/yuv420p SDR, exact frame count, zero-based CFR timestamps, BT.709 metadata and flat-patch RGB pixel conversion, upper/lower pane sync on moving transitions, label visibility, layout audit across Reels and LinkedIn masks, preview-to-final geometry, 48 kHz stereo presentation sample count (accounting for AAC priming/padding), integrated loudness, true peak, both audio channels, active speech vs intended mix/reference correlation, silent windows by energy, unintended silence, and independent caption counts (burned, separate `.srt`, embedded tracks).
- Open `qa/contact-sheet.jpg`, `qa/contact-sheet-reels.jpg`, `qa/contact-sheet-linkedin.jpg`, and play `build/final.mp4` across cuts, contacts, drill and ending. Report `build/final.mp4`, `build/final.srt`, `build/manifest.json`, `qa/report.json`, exact frame/sample counts, codec, loudness/peak, caption status, mask versions, and keep the four human review gates (`visual`, `listening`, `device`, `independent`) explicitly separate from numeric QA.

For long-form YouTube/TV delivery, use `output.presentation: broadcast` with horizontal layout and omit the exact frame budget. See [broadcast programmes](broadcast.md).
