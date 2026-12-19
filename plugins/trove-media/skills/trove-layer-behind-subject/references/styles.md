# Layer styles and local media

Use `--style title.json` for text. Dimensions are upright display pixels. The center (`--x`, `--y`) is measured at the settled position; scale and clockwise rotation share that center. If `--lock-to-scene` is on, position the title on the reference frame. Set `--animation rise-behind` and position the settled baseline just above the traced boundary so the letters begin and end hidden. Check both endpoints: only the matte can hide pixels. `pop`, `slide-up`, `tilt` and `none` use the local frame clock. A one-frame title is settled immediately.

```json
{
  "schemaVersion": 2,
  "font": "fonts/Display.woff2",
  "size": 130,
  "weight": 800,
  "fill": "#fff7d8",
  "tracking": 2,
  "stroke": "#142236",
  "strokeWidth": 2,
  "depth": 6,
  "perspective": 900,
  "glow": 4,
  "shadow": "#15243080",
  "exitFrames": 8
}
```

All fields except `schemaVersion` are optional. Use a licensed local TTF, OTF, WOFF or WOFF2 below the style directory, or omit `font` for browser sans-serif. Prefer an explicit font for reproducibility. Check every glyph for missing characters and edge clipping. Use `#RRGGBB` or `#RRGGBBAA`. `depth` is extrusion in whole pixels; `perspective` sets viewing distance with a 12° tilt. `shadow` here belongs to the text. The CLI `--shadow` instead casts an occluder shadow on the inserted layer. See `style.schema.json` for limits.

Two presets ship in `assets/styles/`. Copy one into `JOB` before editing it, and put any `font` path below that copy. `giant-title.json` is a borderless title (`strokeWidth` 0) for skylines. `glow-badge.json` is a tilted callout plate with a glow edge and a sheen sweep. These fields size and shape them:

- `heightRatio` sets the font size as a fraction of frame height, so a style works at any resolution. It cannot be combined with `size`.
- `maxWidthRatio` shrinks the measured title to fit that fraction of frame width. Size and tracking scale together, and the fit happens once the font has loaded, so every frame gets the same size.
- `stagger` (0–0.9) delays each letter's entrance and exit. 0 moves the word as one piece, and `rise-behind` defaults to 0.32.
- `turn` is a Y-axis rotation in degrees (−60 to 60) for the 3D tilt, used with `perspective`.
- `badge` draws a rounded plate behind the text. It takes `fill`, `edge`, `edgeWidth`, `glow`, `radius` (fraction of font size) and `padding` (fraction of font size). `sheen: true` sweeps a highlight across the plate during the window and requires `badge`.

`depth`, `glow`, `edgeWidth` and `badge.glow` are absolute pixels, and the presets are tuned for 3840×2160. Halve them for 1080p. Both presets use browser sans-serif. For a delivery, set `font` to a licensed condensed display face. Place a giant title so its centre is near the horizontal middle of the frame. With `maxWidthRatio` 0.86, an off-centre position pushes the outer letters off the canvas.

`--overlay` accepts local PNG, static SVG (basic shapes and groups only; no XML declarations, CSS, events, references, external assets or scripts), SDR MP4, MOV and WebM, and the [Lottie subset](custom-layers.md). Flatten unsupported SVG to PNG first. FFmpeg stages muted RGBA frames from local time zero, at most the window duration. It uses libvpx for transparent VP9. The layer disappears at clip EOF; it does not freeze or loop. Declared alpha must survive decoding. For an intentionally opaque clip with an unused alpha channel, export without that channel. Budget up to four bytes per overlay pixel per frame in addition to layer PNGs. Keep the overlay resolution close to its intended size.

For browser verification, use Node 24 and the CPU interpreter. Set `LAYER_BROWSER_PROJECT` to the absolute prepared job path. Run `python -m unittest discover -s tests/python/trove-layer-behind-subject -p test_layers.py -v` from the repository. The 50% patch checks straight alpha and the repeated frame checks out-of-order rendering. `element-N.png` is normalized to six-digit local slot names; only the layer and staged assets reach the browser.
