# Tracking and fitted flights

All image positions use the 1920×1080 design canvas, including letterbox offsets. Probe
grids use that canvas, so seeds match the overlay coordinate system at every output size.
Track original frames; never seed from interpolated or AI-enhanced frames.

```bash
playbreak track JOB ball --id ball --start 100 --end 150 --seed 100 550 380
playbreak track JOB player --id player23 --start 100 --end 150 --seed 100 430 700
playbreak track JOB fit --id ball --contacts 100 125 150
```

Player seeds mark a foot point; `--radius` controls feature search near and above it.
Ball tracking uses the sport profile's HSV range, area limits and inter-frame difference.
These are starting points; tune for the actual ball, lighting, background and motion blur.
Player tracking uses local Lucas–Kanade optical flow with a forward/backward check and
median displacement to propagate the seeded point. Inspect it when players cross or the
camera moves; tracked motion does not prove the right identity.

Files are `tracks/NAME.json` and `tracks/NAME.fit.json`. Inspect detected points against
native frames and fix lost/drifted positions before fitting. Keep occluded intervals
missing; do not claim a predicted location is a detection. Use new seeds after occlusion.

Fit a low-order polynomial per uninterrupted flight, with iterative outlier rejection.
Split at contacts, bounces, deflections and camera cuts. A quadratic often works for a
fixed camera; image-space curves with panning may need a cubic or shorter intervals.
Do not force a fit across multiple contacts. Show the raw points and fit on frames near
flight endpoints and the apex. Large residuals mean tracking/camera/interval errors,
not permission to increase polynomial degree until the line looks attractive.

Use a fitted antialiased trail for actual ball motion, a dashed arrow/path for an
illustrative option and a floor ellipse for player position. A court diagram is
illustrative unless the camera was calibrated. Avoid smooth bridges across long gaps.

## Imported evidence bundles (portrait coach)

Set `portrait.evidence: evidence.json` to reuse reviewed analysis. Without it, the
seeded tracking above is unchanged. The importer reads the manifest and the `.json` or
`.csv` tracks it declares, resolved beside the manifest; paths and symlinks may not leave
that directory. It never runs supplied HTML or scripts.

```json
{"version": 1, "provenance": "who or what produced this",
 "source": {"sha256": "…", "width": 1920, "height": 1080, "fps": "60000/1001", "frames": 600},
 "time": {"unit": "frames", "origin": 0},
 "court": {"unit": "m", "axes": ["length", "width"], "origin": [0, 0], "orientation": [1, 1]},
 "tracks": {"ball": "ball.csv", "players": "players.csv", "flight": {"file": "xyz.csv", "quality": "estimate"}},
 "cuts": [360], "bounces": [335],
 "gaps": [{"track": "players", "id": "p4", "start": 468, "end": 486}],
 "events": [{"id": "save", "possession": "rally-3", "order": 1, "window": [204, 239], "t": 216,
             "actor": null, "evidence": "Hand hidden by the net", "review": "uncertain",
             "consequence": "Ball stays up", "uncertainty": "Either back player"}]}
```

`version`, `provenance`, `source`, `time`, `tracks` and `events` are required; `court` is
required with `players` or `flight`. Unknown keys are errors.

| Track | Columns | Space | Default quality |
| --- | --- | --- | --- |
| `ball` | `t,x,y` | native image pixels | `raw` |
| `subjects` | `t,id,x,y` (box or body centre) | native image pixels | `raw` |
| `players` | `t,id,x,y` | court units | `estimate` |
| `flight` | `t,x,y,z` (optional) | court units, `z` up | `estimate`, never `raw` |
| `homography` | `t,h11,h12,h13,h21,h22,h23,h31,h32,h33` (optional) | court units → native pixels | `estimate` |

- **Time.** `origin` is the data time of source frame 0, in `frames` or `seconds`, and
  applies to samples, events, cuts, bounces, gaps and calibration. Seconds convert at the
  source rate; an instant more than 0.25 frame off the grid is reported as drift. Ranges are
  half-open `[start, end)`. A variable-rate source has no supported timestamp mapping.
- **Court.** `axes` names what `x` and `y` measure, `origin` is where the court corner
  (length 0, width 0) sits in data coordinates and `orientation` is each column's sign. The
  result is metres, length first. Units: `m`, `cm`, `ft`, `yd`. Off-court positions are kept.
- **Samples.** Each subject may be sparse; a time may appear once per subject. An optional
  `quality` column takes `raw`, `fitted` or `estimate`. Proposed coaching routes belong in
  the storyboard. Blank CSV (or JSON `null`) coordinates mark an explicit dropout.
- **Continuity.** Linear interpolation only, never across gaps, dropouts, cuts, shot
  changes or more than `max_gap` frames (default 8). Ball and flight paths also end at
  `bounces` and every non-rejected event, including uncertain ones. A gap with no `track`
  is an unknown interval for everything. Ball dropouts also withdraw flight estimates.
- **Calibration (optional).** `calibration: [{"start", "end", "quality", "matrix"?,
  "invalid"?: [{"start", "end"}]}]`, quality `good`, `fair`, `poor` or `invalid`. Once
  declared, `players` and `flight` appear only inside `good`/`fair` shots and outside their
  invalid ranges. A singular or non-finite 3×3 matrix suppresses that shot and is reported.
  The matrix is checked, not applied. Without calibration, court values are taken as supplied.
- **Ledger.** Every event needs all the fields shown; `actor` may be `null`. `review` is
  `confirmed`, `candidate`, `uncertain` or `rejected`. Only `confirmed` keeps its actor and
  wording; all others are replaced with neutral text. Model proposals start as `candidate`;
  set `confirmed` only after checking native frames. Proximity never assigns an actor.
  Storyboard `event:` IDs must exist and not be rejected.

- **Opponents.** `players` may hold both teams. Give each ID a `portrait.jerseys` number and a
  `portrait.teams` side (`home` or `away`) so boards draw the opposition too. Only the focus
  and the `spacing` pair are labelled, and the board frames whoever is near the play.
- **Homography (optional).** A per-frame 3×3 matrix taking court metres (length, width) to native
  image pixels, normalised so `h33 = 1`. It lets footage overlays (floor rings and routes)
  sit on the real court plane. Singular or non-finite rows are rejected. Like court tracks, it
  breaks at shots and is withheld outside usable calibration. Without it, overlays fall
  back to image-space ellipses.
- **Native ball refinement.** An imported ball track can hold interpolated guesses
  labelled `raw`, which shows as a trail that misses the ball. `playbreak track JOB refine
  [--radius 120]` re-detects the ball in each native frame near the imported point. It
  drops any detection that leaves the recent constant-velocity path, so a light, hand or
  net tape cannot pull the trail off course. It writes `tracks/ball.native.csv` (native
  pixels, a blank row for each dropout) and `tracks/ball.native.review.json` (the guide,
  candidate, offset and rejection reason for each frame). It does not change the manifest.
  Check crops at the largest offsets and at every rejection. Then point
  `tracks.ball.file` at the refined CSV and record the change in `provenance`. Refining
  again while the manifest already uses the refined file is refused.

Any invalid supplied record stops the import and is listed. Absent optional tracks are
listed as missing instead. Without depth, use the 2D replay or a marked illustration. A
single-camera estimate cannot establish exact clearance.
