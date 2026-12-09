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
