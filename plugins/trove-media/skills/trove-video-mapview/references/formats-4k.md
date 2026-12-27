# 4K Formats, Safe Zones, Codecs & Fast QA

## 1. 4K Rendering via `2×` Logical Scaling
- **16:9 4K (`3840×2160`):** `1920×1080` logical viewport × `2` DPR.
- **9:16 4K (`2160×3840`):** `1080×1920` logical viewport × `2` DPR.
- **Pre-render QA:** Run `qa.mjs --res 1080p` before 4K rendering to verify HUD safe zones and tiles quickly.

## 2. Frame Rates & Codecs
- **Default:** `30` fps, **balanced HEVC**, with the pure-SFX track muxed as AAC 192k (`--no-audio` for a silent `-an` render). Pass `--fps 60` (or `"fps": 60`) for smoother motion; the H.264 level follows size and rate (4K30 is 5.1, 4K60 is 5.2).
- **`--codec h264`** for compatibility. Pass the same codec to QA. `--profile compact|balanced|high|master` targets 16/22/32/50 Mb/s at UHD30 or 24/38/52/100 at UHD60 for HEVC. Balanced H.264 targets 36 Mb/s at UHD30 and 58 Mb/s at UHD60. Explicit CRF and ProRes bypass these targets.
- **`--codec hevc`:** `hvc1`-tagged HEVC in `.mp4`.
- **`--codec prores`:** ProRes 422 HQ, `yuv422p10le`, `.mov`.
- **Color:** frames are converted from RGB with the BT.709 matrix and tagged BT.709 (`tv` range) on every encoder and FFmpeg version.

## 3. Hardware Encoding
`render.mjs` test-encodes three frames with each candidate's exact arguments at the real output size and uses the first one that works. Software is the final fallback, so a missing GPU or driver only costs speed.

| Codec | macOS | Windows / Linux | Software fallback |
|---|---|---|---|
| H.264 | `h264_videotoolbox` | `h264_nvenc` → `h264_qsv` → `h264_amf` | `libx264` |
| HEVC | `hevc_videotoolbox` (speed priority for compact and balanced when supported) | `hevc_nvenc` → `hevc_qsv` → `hevc_amf` | `libx265` |
| ProRes | `prores_videotoolbox` (chips with a ProRes engine: M1 Pro/Max/Ultra, M2 Pro and later) | none | `prores_ks` |

- Hardware encoders receive NV12, which every engine accepts; players still see `yuv420p`.
- The render log names the encoder that was picked, e.g. `h264 via h264_nvenc (HW)`.
- `--hwaccel none` (or `TRAVELMAP_HWACCEL=none`) forces software encode and CPU decode, for byte-stable output across machines.
- Frame capture in Chrome usually limits render speed, not encoding. Hardware encoding mostly frees CPU for the browser; for ProRes it is several times faster.
- QA decodes with VideoToolbox, D3D11VA, or CUDA when available and falls back to CPU decode with a warning.
