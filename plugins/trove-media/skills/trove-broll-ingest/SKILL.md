---
name: trove-broll-ingest
description: "Find the usable moments in raw footage, cut each one, grade it, and add it to a b-roll library. Use when a raw clip or a folder of raws needs selecting, grading, and cataloguing. Not for a talking-head script and not for a finished edit."
license: MIT
when_to_use: "find the usable moments in this clip; ingest this footage into my b-roll library; grade and catalog this raw clip; pull the good shots out of this footage"
user-invocable: true
metadata:
  inspired-by: "BuildLoop video skills"
  trove-category: designs-media
  trove-category-label: "Designs & media"
---
<!-- AUTO-GENERATED from SKILL.md.tmpl — do not edit directly -->
<!-- Regenerate: bun run build:skills -->

# B-roll ingest

A raw clip becomes a handful of graded selects in a catalog, each one a moment
an edit can drop in. Cutting a talking-head script belongs to `trove-take-cut`.
Finishing an edit belongs to `trove-video-edit`.

The library root comes from the user. There is no default path. If they did not
name one, ask, and do not create a library anywhere they did not point at.

## Grade from the transfer, not from habit

Start with `trove-ffmpeg`'s `probe.py --analyze`. Record the transfer tag, then
check the camera profile, sidecar metadata, or what the user shot. A Rec.709
stream tag alone never proves the source is display-referred Rec.709. If the
footage looks flat and desaturated or `looks_like_log` is true, check for Log
even when the tag says `bt709`. Those clues cannot identify a Log profile on
their own; ask when the profile or gamut is uncertain.

| Assessed source (regardless of stream tag) | Catalog `--transfer` | LUT |
|---|---|---|
| Confirmed display-referred Rec.709 | `rec709` | `assets/luts/cinematic-rec709.cube` |
| Confirmed S-Log3 / S-Gamut3.Cine | `slog3` | `assets/luts/cinematic-slog3.cube` |
| D-Log, V-Log, another Log profile, or confirmed Log with unknown profile | `log` | Use a user-supplied `.cube` that matches the profile and gamut. If none is confirmed, ask; never use the Rec.709 LUT as a fallback. |
| Unknown transfer or another colour space | `other` | Stop and ask. Do not guess a grade. |

The bundled LUTs also come in `-soft` variants. Use the user's chosen `.cube`
when they supply one for this footage. Trove does not bundle camera makers'
LUTs. Apply the chosen LUT with `color.py --lut`; use `--10bit` for Log or
10-bit footage to keep the grade from stepping down to 8-bit.

## Workflow

Read `references/runtime-spec.md` in `trove-ffmpeg` before the first command.
Never write a raw ffmpeg command. The source clip is never modified.

1. **Probe.** Note the frame rate and duration for the cuts. Assess the source
   transfer and gamut using the evidence above, not just the stream tag.

2. **See the whole clip.** Build a timestamped contact sheet with `look.py` and
   read every frame of it. For a clip where the action is easy to miss, build a
   second sheet over just that span. The sheet is how you find moments. Scene
   detection and the filename are not.

3. **Name the moments.** Read [selection-rules.md](references/selection-rules.md)
   and write one sentence per select naming what happens and at what second.
   Most clips yield none to four. Show the list to the user before cutting.

4. **Cut and grade.** `cut.py --accurate` for the span, then `color.py --lut`
   with the LUT chosen above. For 10-bit raws, cut to a ProRes intermediate
   (`--codec prores -o NAME.mov`) instead of baking in an 8-bit cut before
   grading; use `--10bit` for the grade and for any `color.py --correct` pass.
   Exposure or white balance problems get correction before the grade, not
   instead of it. Name the select `<category>_<moment>_<source>.mp4` inside
   the library.

5. **Check the opening frame.** Extract the first frame with `look.py --at` and
   look at it. If it shows anything other than the action already happening,
   the span starts too early. Re-cut.

6. **Shake, only when it helps.** Run `scripts/shake.py` on a shot that looks
   unsteady. Stabilize a locked shot through `trove-ffmpeg`, score the result,
   and keep it only when the score dropped. Never stabilize a pan, tilt, or any
   move the camera made on purpose. Record the decision either way.

7. **Catalog.** Append the select with `scripts/catalog.py`, pointing `--library`
   at the root the user named. Set `--transfer` to the assessed source transfer
   and optionally keep the original label in `--transfer-tag`. For example,
   record D-Log labelled Rec.709 as `--transfer log --transfer-tag bt709`.
   The entry matches [catalog.schema.json](references/catalog.schema.json).

## The LUTs

The four `.cube` files under `assets/luts/` are a cinematic grade carried over
from the BuildLoop video skills, kept byte for byte and renamed. They are a
starting grade, not a house look. A project with its own grade should pass it.
