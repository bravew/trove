# Colour

## Which profile a clip has

`ingest` gives each clip a `color.profile` with its evidence.

| Profile | Meaning | Next step |
|---|---|---|
| `log` | The camera's own field names a log mode, kept in `color.mode` | Ask for the LUT that matches this camera and mode |
| `hdr` | HLG or PQ tags, or the camera says so | Converted by `trove-ffmpeg` |
| `normal` | The camera says Rec.709, or nothing suggests otherwise | No conversion |
| `unknown` | An unfamiliar mode, or a flat picture without any camera field | Put the `question` to the user |

- A Rec.709 **stream tag** proves nothing. Log clips often carry it.
- Picture statistics only raise a question. Log footage and a foggy normal clip
  can measure the same.
- One camera can record several log formats. D-Log and D-Log2 need different
  LUTs, so read `color.mode` before reusing a LUT.
- Trove ships no camera maker's LUT. Name the camera and mode, and point to the
  maker's download page. Never guess a LUT.

## Viewing

`scan --lut FILE` stores the LUT for contact sheets. Without one, log clips are
shown with a contrast stretch marked "for viewing only". A log LUT is never
applied to a normal clip, a photo or web footage: it maps a normal mid-grey far
too dark and crushes the picture.
