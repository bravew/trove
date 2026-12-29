# fx-upscale investigation

2026-12-28. macOS 27.3, Apple silicon, fx-upscale 1.3.2, ffmpeg 9.1.

## Verdict

Not adopted. The media skills keep their ffmpeg upscale, and no upscale skill
was added.

- It is not faster. Both paths are limited by the hardware HEVC encoder.
- It is less faithful: lower PSNR and VMAF-NEG than Lanczos plus sharpening in
  all four tests.
- It looks sharper, which some footage and viewers may prefer. Raw VMAF agrees
  on one clip (lake, 2x: 98.24 against 94.32).
- It has faults a wrapper would have to work around.

## The tool

[fx-upscale](https://github.com/finnvoor/fx-upscale) is a CC0 command-line front
end to Apple's MetalFX spatial scaler, for macOS 13 or newer.

```bash
brew install fx-upscale
fx-upscale input.mp4 --width 3840 --codec hevc
```

The project also documents `brew install finnvoor/tools/fx-upscale` and
`mint install finnvoor/fx-upscale`.

- Reads only `.mp4`, `.mov` and `.m4v`. Camera `.MTS` files are rejected.
- Writes `<name> Upscaled.<ext>` beside the input and fails if it exists. There
  is no output flag.
- `--width`, `--height`, `--codec hevc|h264|prores`. No bitrate flag. `-h` means
  height.
- Without a size it doubles. It also accepts a smaller size.
- Copies audio. Drops subtitle tracks.
- Scales each frame alone in 8-bit RGB (16-bit float for HDR). No temporal
  upscaling.

## Where it changes the picture or fails

If it is adopted later, a wrapper needs these workarounds and must fall back to
ffmpeg.

| Observation | Workaround |
|-------------|------------|
| Non-square pixels give the wrong shape (1440x1080 at 4:3 became 3840x2880) | Use ffmpeg |
| 10-bit SDR comes out 8-bit | Use ffmpeg |
| Frame times are rounded to 1/600 s, so 23.976 fps gets an uneven cadence | Restore constant rates from the source; use ffmpeg for variable ones |
| Luma outside 16-235 is clipped (camcorder super-whites) | Tell the user |
| 4K HEVC output stopped part way while the progress bar kept redrawing | Write ProRes, stop after a time without progress, use ffmpeg |
| A sandbox without Metal gives `failedToCreateUpscaler` | Use ffmpeg |

The ProRes intermediate needs about 3.4 GB a minute at UHD 24 fps.

## Quality

1080p footage was shrunk, enlarged back with each method and compared with the
original. Higher is better. VMAF-NEG is VMAF that gives no credit for
sharpening.

| Clip and factor | Method | PSNR-Y | VMAF | VMAF-NEG |
|-----------------|--------|-------:|-----:|---------:|
| Indoor, 2x | Lanczos + cas | 40.69 | 97.95 | 95.29 |
| Indoor, 2x | fx-upscale | 38.54 | 97.37 | 92.21 |
| Indoor, 1.5x | Lanczos + cas | 44.35 | 99.80 | 98.68 |
| Indoor, 1.5x | fx-upscale | 39.35 | 99.39 | 94.99 |
| Lake, 2x | Lanczos + cas | 34.30 | 94.32 | 91.12 |
| Lake, 2x | fx-upscale | 32.67 | 98.24 | 89.42 |
| Lake, 1.5x | Lanczos + cas | 38.92 | 99.88 | 97.96 |
| Lake, 1.5x | fx-upscale | 33.77 | 99.99 | 92.98 |

By eye, fx-upscale edges are crisper. Fine random detail such as stone and
rippled water gains patterns that are not in the original.

## What the media skills do

| Skill | Enlargement | Encoder |
|-------|-------------|---------|
| `trove-ffmpeg` `fit.py` | `-sws_flags lanczos` | x264 CRF 18; VideoToolbox H.264 with `--hw` |
| `trove-ffmpeg` `export.py` platform presets | `-sws_flags lanczos` | x264 slow |
| `trove-auto-cut` | `lanczos+accurate_rnd`, `cas=0.4` | its delivery encoder |

The quality table's "Lanczos + cas" is the `trove-auto-cut` filter chain.
`trove-ffmpeg` does not sharpen, so that row does not describe it. The filters
were run in plain ffmpeg, not through a full `trove-auto-cut` render.

## Speed, 1080p to 2160p, 15.5 s at 23.976 fps, median of 3

| Path | Wall s | CPU s | Output |
|------|-------:|------:|--------|
| `fit.py --width 3840` | 17.6 | 170 | H.264, x264 medium, 29.7 Mb/s |
| `fit.py --width 3840 --hw` | 7.1 | 7 | H.264 VideoToolbox, 23.7 Mb/s |
| `export.py --preset youtube4k` | 26.9 | 265 | H.264, x264 slow, 28.7 Mb/s |
| ffmpeg Lanczos, hardware HEVC | 3.8 | 6 | 28.3 Mb/s |
| ffmpeg Lanczos + cas, hardware HEVC | 3.8 | 25 | 28.5 Mb/s |
| fx-upscale direct HEVC | 3.8 | not measured | 28.4 Mb/s |
| fx-upscale ProRes, then hardware HEVC | 5.8 | not measured | 28.5 Mb/s |

On a 124 s clip: fx-upscale direct 28.1 s (8 CPU s), ffmpeg Lanczos 28.2 s
(49 CPU s).

End to end on the original `.MTS`, through a wrapper written for this study and
not kept: ffmpeg 4.0 s, fx-upscale 6.5 s. Both gave 372 of 372 frames at exactly
24000/1001 with the AC-3 audio copied.

The large speed gain available to the skills comes from hardware encoding,
not from a different scaler.

## Stall

The first 4K HEVC run stopped at 7.88% with no CPU use. A stack sample showed the
frame reader blocked on a full queue and the VideoToolbox compression queue
waiting for a reply from the encoder service. Nine further runs stalled with a
20 s limit, then 60 or more runs of the same commands all finished. ffmpeg's 4K
`hevc_videotoolbox` encode worked in between. The cause is unknown.

## Reproduce

Run outside a sandbox. Outputs go to `--work`.

```bash
S="path/to/1080p.mp4"   # remux camera files first: ffmpeg -i x.MTS -map 0:v:0 -map 0:a:0 -c copy x.mp4
for experiment in hang sizes quality speed edges; do
  python3 dev-doc/media-fx-upscale/fxlab.py "$experiment" "$S" --work /tmp/fxlab/$experiment
done
```

`compare_frames.py` compares levels, position and crops of upscaled frames
(`uv run --with numpy --with pillow python -I dev-doc/media-fx-upscale/compare_frames.py --help`).

## Limits of this study

- Two clips from one 2015 camcorder, both 1080p23.976 8-bit SDR.
- Quality is measured on 540p and 720p made from 1080p. There is no true 4K
  original to compare the 4K output with.
- HDR through fx-upscale kept its 10-bit tags; its picture quality was not
  measured.
- One machine. No Intel Mac.

## Sources

- <https://github.com/finnvoor/fx-upscale/tree/1.3.2/Sources>
- Open issues: [stretched 4:3](https://github.com/finnvoor/fx-upscale/issues/38),
  [627x480 cropping](https://github.com/finnvoor/fx-upscale/issues/26),
  [temporal upscaling](https://github.com/finnvoor/fx-upscale/issues/32),
  [bitrate option](https://github.com/finnvoor/fx-upscale/pull/20)
