# Replay quality and Mac portability

Use the original decoded frames as the evidence. An enhanced or interpolated frame is a
presentation aid; it cannot establish a contact, line call or detail absent in the source.

## Portable baseline

The renderer crops directly from native frames, then resamples to the final resolution.
For example, a 2x zoom into a 4K source delivered at 1080p can use native pixels without
inventing extra detail. A 3x zoom delivered at 4K necessarily enlarges the crop.
Avoid downscaling the whole source to 1080p and then enlarging that intermediate.

`enhance:` at project level sets the baseline; segment overrides can be used for difficult
contacts. Defaults use Lanczos enlargement, area reduction, light sharpening, conditional
bilateral denoising above 1.5x effective enlargement, and bidirectional DIS optical flow.
These run on CPU OpenCV and work without TensorFlow or model downloads.

```yaml
enhance:
  upscale: lanczos       # lanczos | cubic | linear | sr
  sharpen: 0.5           # use 0 for already-sharpened/noisy footage
  denoise: auto          # auto | on | off
  interpolate: flow     # flow | blend | nearest
  flow_width: 960        # increase for a tiny fast ball; costs CPU time
```

The effective enlargement is source-to-design scale × camera zoom × output/design scale.
Denoise lightly before enlargement, then sharpen lightly; inspect jersey edges and court
lines for halos. Sharpening cannot recover motion-blurred fingers or unreadable numbers.

Slow motion needs new frames only when the source cadence cannot fill the requested
playback cadence: 60 fps source at half speed fills 30 fps output with original frames.
For intermediate times, flow estimates motion between frames. It can warp fast balls,
hands, net mesh and occlusions. The implementation falls back toward the nearer warped
frame on photometric disagreement, and avoids blending across detected hard cuts. This
is a heuristic, not a guarantee. Use `nearest` around ambiguous contacts and keep original
frame freezes for technical observations. `blend` is cheaper but can create double images.

Review a short moving excerpt, not only a sharp still. Watch the ball and limbs through
contacts, camera movement and occlusions. Check identical time points against originals.
Keep overlays, labels and the fitted ball trail outside any interpolation/upscale stage.

## Optional model-backed enlargement

`upscale: sr` uses OpenCV `dnn_superres`, not the TensorFlow runtime. Its `.pb` files are
model data loaded by OpenCV. The dependency is pinned to OpenCV 4.x after the tested 5.x
importer failed to load these models. The portable baseline does not use them at all.

Choose `sr_model: espcn` or `fsrcnn` with `sr_scale: 2` for a small trial. EDSR is much
heavier. Model downloads are explicit through `playbreak models fetch`; see `--help`.
Models live outside the skill in `~/.cache/playbreak/models` (or `PLAYBREAK_MODELS`).
A missing model produces a setup error; choose Lanczos if optional SR cannot run.
Per-frame SR can flicker and invent texture. Compare it with Lanczos before selecting it.
Do not apply face restoration to sports analysis.

RIFE with a suitable locally installed backend can be evaluated as an external interpolation
step for difficult footage. Vulkan/Metal/backend support must be tested on the actual Mac;
do not assume CUDA works there. RIFE is not a required dependency of this skill.

## FFmpeg alternative

FFmpeg's `scale` supports Lanczos; `unsharp` provides restrained sharpening and
`minterpolate` provides motion-compensated interpolation with scene-change handling.
When preparing an external slow-motion intermediate, slow the timestamp cadence and
interpolate to the delivery cadence, then verify its duration. Process only the needed
interval, retain a time mapping back to the original, and keep original audio for the
separate mix. Recompute track times if the source changes. GPU decode/encode does not
make CPU filters GPU-accelerated.

Primary references:

- [FFmpeg filters: scale, unsharp and minterpolate](https://ffmpeg.org/ffmpeg-filters.html)
- [OpenCV super-resolution workflow](https://docs.opencv.org/4.x/d5/d29/tutorial_dnn_superres_upscale_image_single.html)
- [OpenCV interpolation flags](https://docs.opencv.org/4.x/da/d54/group__imgproc__transform.html)
- [RIFE implementation and inference](https://github.com/hzwer/ECCV2022-RIFE)
