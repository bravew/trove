# Reviewing an occlusion

Use the candidate identified by `qa/report.json` → `sha256`. `qa/preview.json` is for design iteration **before** encoding; it cannot establish delivery quality. The launcher runs `qa.review` on the actual mux. A technical pass does not certify identity, edges, speech or HDR brightness. Do not share the private job, footage, filenames, reviewer details or crops without permission.

## Read the evidence

- `timing` reports the output time base, measured stream rates, frame count, endpoints and worst relative grid error in seconds. The gate checks each frame against the scheduled rational clock, not just the average fps. `frames[].pts` is a container tick; `ptsSeconds` is relative to first picture. `frame` is a zero-based absolute presentation index. `local` indexes the matte or is null outside the window.
- `inside` compares native decoded YUV samples with the lossless composite. `outside` compares against the corresponding decoded source, including the mapped source for normalized video. PSNR is calculated from mean squared error across all stored samples and the native code maximum. A null dB value means exact equality (`exact: true`) or no frames (`frames: 0`). PSNR is diagnostic, not proof of packet identity or artistic quality. On smart renders `copiedPacketsVerified` requires an additional post-mux splice verification. For numbered fixtures, supply `read_id=fixtures.read_id` to `qa.review` and keep the top-left barcode uncovered.
- `video` records the delivered codec, profile, `codec_tag_string`, the source's `sourceTag`, the encode `mode` and the `reason` for a full encode. HEVC must be `hvc1`. That sample entry carries one decoder configuration, and QuickTime, AVFoundation and Apple devices reject `hev1` even when FFmpeg plays it. When a smart splice would need two parameter sets, the run falls back to a full encode rather than delivering `hev1`. On macOS, `LAYER_APPLE=1` runs an AVFoundation decode of every frame in the test suite.
- `tracking` appears when the scene was tracked. Compare the worst errors with `budgetPx` before trusting a long locked window.
- `delivery` contains advisory compliance rows from a co-installed `trove-ffmpeg` or local FFmpeg measurements. No publishing platform is implied. `audio` records timing and the mixer's measured LUFS and true peak. A copied stream's compressed payload sequence must occur in the selected source stream; clipping may remove packets at the ends.
- Inspect each sampled PNG at 100%, the before/after neighbors, and the `edges` crops. Crop origins are upright display pixels. Their luma contrast is stretched independently to reveal boundaries, **not** for judging exposure. An HDR preview is an 8-bit signal proxy. Never approve brightness or color from it. Watch the delivered HDR file on a named HDR display, including highlights, graphics white and skin tones.
- Watch `motion.mp4` at normal speed and frame-step any suspect edge. It is a short stream copy, not the entire review. Play the complete delivery across both joins and the full effect, especially when the window exceeds five seconds. Listen through dialogue, fades, duck attack/recovery and the first and last transients.

## Record decisions independently

Keep the generated report unchanged. Save a reviewed copy tied to the same SHA-256. For each of `visual`, `listening` and `hdr`, record `state` (`pass`, `fail` or `unchecked`), `reviewer`, `evidence` (frame numbers, timecodes and relative paths), and `reason`. Leave unavailable or uninspected checks `unchecked` with a reason. Never turn a missing track, a successful extraction or automated checks into a listening or visual pass. Independent `trove-video-review` certification is a separate assessment.

| Symptom | Action before rechecking |
| --- | --- |
| Wrong person, missing hand, sudden jump, empty matte or cut | Confirm real absence. Split at the first failing frame or obtain a new point or box. Do not guess a replacement identity. |
| Halo, clipped fingers, hair shimmer or lost interior hole | Compare the raw and refined masks at neighboring frames. Reduce erosion for lost detail; adjust feather or erosion in small increments and inspect motion again. |
| Warning `thin detail missing from the matte` for listed frames | The matte check compares fine structure (masts, antennas, cables, fingers) in each 64 px tile with the median of nearby frames, so it finds dropouts the sampled stills skip. Preview one frame from each listed run at 100%. For a moving subject use `sam2` or a `--holdout` folder of per-frame PNGs; for fixed scenery use a holdout polygon. Preview the listed frames again until the warning clears. Rigid track mattes skip this check. |
| Roofline slips or title slides | Check reference contour, inlier count and residuals. Retrace, shorten the shot or use a new reference. |
| Unreadable layer, clipping, spill or mismatched grain | Compare plate matching on and off. Adjust placement, contrast, shading or blur. Preview the same frames before a new encode. |
| Missing original audio, clipping, bad sync or audible ducking | Verify the selected stream and offset. Correct bed timing or lower its gain without normalizing dialogue. |

Name the first failing frame or audio time, effect on the viewer and remedy. Rerender to a **new** output, rerun the technical checks and repeat the affected reviews; an old approval does not apply to a new digest.
