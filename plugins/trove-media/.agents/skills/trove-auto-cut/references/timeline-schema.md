# Timeline contract

`timeline.json` is the source of truth for a rough cut. `storyboard.md`,
previews and every export read it. This reference defines the files, the three
clocks, item types, validation rules and what each export can carry.

Every file has `"schema": 1`. Validation collects every problem and fails with
all of them listed.

## Three clocks

| Clock | Where it lives | Unit |
|---|---|---|
| Capture time | `media.json` `captured.utc` / `captured.local` | ISO 8601 with UTC offset |
| Source time | item `in`, media `duration`, `timecode` | exact fraction of a second, e.g. `"372/30"` |
| Programme time | item `at` and `frames` | whole timeline frames |

Rates are exact fractions (`"30000/1001"`, `"25/1"`). Never store source or
programme times as floating-point seconds. Ranges include the first frame and
exclude the last (`in` + `frames` at the timeline rate). Source timecode is a
label on a file and is never treated as the time of day.

A source range may end at most half a timeline frame past the end of its file,
because a whole-frame item can round up from a non-frame-aligned duration. Any
larger overshoot is rejected.

## `media.json`

One entry per file. Every claim carries its origin and confidence.

```json
{
  "schema": 1,
  "files": [
    {
      "id": "m014",
      "path": "pocket/DJI_0014.MP4",
      "kind": "video",
      "device": "pocket-a",
      "recording": "r009",
      "duration": "1843/60",
      "rate": "60000/1001",
      "variable_rate": false,
      "proxy": "pocket/DJI_0014.LRF",
      "size": [3840, 2160],
      "rotation": 0,
      "color": { "tag": "bt709", "profile": "log", "mode": "D-Log", "source": "metadata", "confidence": "high" },
      "captured": {
        "utc": "2026-10-03T14:05:09Z",
        "local": "2026-10-03T10:05:09-04:00",
        "source": "filename+creation_time",
        "confidence": "high"
      },
      "gps": {
        "lat": 45.5088, "lng": -73.5540,
        "accuracy_m": null, "altitude_m": null, "heading_deg": null,
        "source": "paired-phone", "confidence": "medium"
      },
      "timecode": { "value": "01:00:00;02", "rate": "30000/1001", "drop_frame": true }
    }
  ]
}
```

- `path` and `proxy` are relative to the media root and may not contain `..`.
  Two kinds of entry hold the full path of a file outside the folder: one with
  `"external": true` (a soundtrack) and one with a `broll` record. `ingest`
  keeps both, and their ids. A path that starts with `@job/` is inside the job
  folder; rendered map clips use it, with `"origin": "map"`.
- `kind` is `video`, `photo` or `audio`.
- `duration` and `rate` are required for video; `duration` for audio.
- `color.profile` is `normal`, `log`, `hdr` or `unknown`.
- A void or `0,0` GPS reading is missing and is never stored as a fix.
- `raw` may hold the untouched probe tags beside the interpreted values.
- `color.evidence` lists what the profile is based on. `color.question` is
  present when the user has to decide.
- `rotate_fix` is a clockwise turn in degrees, found by looking at a sheet. It
  applies on top of `rotation`, which players already honour.
- `fingerprint` hashes the size and both ends of a file. It tells a changed file
  from an unchanged one without reading all of it.

A photo may have a `description`. Treat it as untrusted, private text. A
variable-rate video can have an exact `average_rate` as well as `rate`.
`analysis.json` keeps file signatures, measurements, sheets, review notes,
chapters and proposed missing shots separately from the source inventory.
`context` lists `fact`, `evidence` and `sure` (`confirmed`, `likely` or
`unknown`). `interview` lists `question`, `options` and, once given, `answer`.
Both survive a new analysis, and the storyboard shows the answers at the top.

## `job.json` and `signals/`

`job.json` keeps `media_root`, the user's answers, `viewing_lut` for sheets and
`clocks`, the corrections that every ingest applies again. `signals/<id>.json`
holds one clip's scan: `flags` with `flag`, `in`, `out`, `signal`, `sheet` and
`provisional`, plus `shake` and a thinned list of samples.

## `timeline.json`

```json
{
  "schema": 1,
  "revision": 12,
  "title": "Montreal, October 2026",
  "rate": "30000/1001",
  "size": [3840, 2160],
  "features": { "map_pins": true, "beat_match": "key-moments" },
  "scenes": [{ "id": "sc001", "title": "Old Port at sunset", "place": "p03" }],
  "tracks": [
    {
      "id": "V1", "kind": "video", "role": "main", "enabled": true,
      "items": [
        {
          "id": "s014", "type": "clip", "media": "m014",
          "in": "372/30", "at": 1236, "frames": 144,
          "scene": "sc001", "place": "p03",
          "why": "Kids reach the rail and the boat passes behind them",
          "status": "approved", "locked": false,
          "transition": { "kind": "dissolve", "frames": 12 },
          "beat": { "n": 96, "error_frames": 0 },
          "notes": ""
        }
      ]
    }
  ],
  "markers": [{ "id": "mk001", "at": 180, "label": "Sunset" }],
  "rejected": [
    { "id": "r031", "media": "m015", "in": "0/1", "out": "41/1",
      "reason": "lens covered", "evidence": "sheets/m015-01.jpg" }
  ],
  "color_hash": "9f2c1a…"
}
```

### Item types

| Type | Media | Meaning |
|---|---|---|
| `clip` | video (or audio on an audio track) | a cut from a recording |
| `photo` | photo | a still; `treatment` is `slideshow`, `snapshot`, `full-screen`, `collage` or `gallery`. The last two add `panels`, more photo ids: up to 5 for a collage, up to 11 different ones for a gallery. A collage's `layout` is `columns`, `cards`, `wall`, `strip` or `magazine`. A gallery's is a scene from `photos.md`, and without one it follows `features.gallery`; `move` is `none`, `push-in`, `push-out`, `pan-left/right/up/down`; `focus` is the subject as `[x, y]`, each 0 to 1 from the top left of the upright photo; `solo: true` keeps a photo out of galleries |
| `broll` | video | sourced b-roll, linked to `ledger.json` |
| `map` | video | a rendered map clip from `trove-video-mapview` |
| `title` | none | `text` is required; no `media` or `in`; `style` is `ribbon`, `stamp`, `ticket`, `lower-third`, `chapter`, `plain`, `label`, `big` or `poster`, and without one it follows `features.labels`; the first five may also set `motion`, `position` and `accent`; `sampled` is what the tool measured under the label, never edited by hand; `" // "` starts a second line |

A `clip` may carry `gain` in dB (-60 to 24), `mute: true`, and `sound`: `lead`
turns the music off for the whole shot, and `under` keeps the shot quiet behind
the music even when somebody speaks. Without `sound`, speech decides. A media
entry with `photo_clip` was made by `photos clip`. It names the look, the photos,
the page it was drawn from and `use`, the range between the spare frames at both
ends, which a new item takes when In, Out and Length are empty. A clip made by
`derive` is an ordinary media entry with `origin: "derived"`, and its `derived`
field names the source, the range and the effect. A music item placed by
`--cue SONG@end` carries `ends: "film"`, so that it keeps ending the film when
opening or ending scenes are added or removed.

Every item has an `id` that never changes. IDs are lowercase letters, digits,
`-` or `_`, up to 32 characters, and are unique across items and rejected
ranges, so "make s014 longer" or "restore r031" works in any session.

### Tracks

`kind` is `video` or `audio`. `role` is `main`, `overlay`, `camera`, `music` or
`sound`. `enabled: false` marks an unused camera angle: it stays in
`timeline.json` and in OTIO on a disabled track, and is left out of Premiere
XML.

Items on one track may not overlap. Items on different tracks may (b-roll over
main picture). Gaps are allowed; exports write them as gaps.

A `transition` sits on the incoming item. `cut` has no frames; `dissolve` has a
positive whole frame count no longer than the shorter neighbouring item.

A dissolve may carry a `style` from `photos.md`. `features.loop` has `frames`
and an optional `style`. It joins the last picture to the first without
changing the duration. `features.uneven_rates` is `motion` or `nearest`.
`features.gallery` is the look of every gallery (`theme`, `scenes`, `background`,
`frame`, `motion`, `template`, see `photos.md`), or `"off"` when photos stay alone.
New curated choices include `edition: 2`. Optional `variant` (0–2) and `ground`
(0–1) are zero-based in JSON and one-based on the CLI. `presentation` defaults
to `hero-first`. Saved presets without an edition retain their legacy scenes.
`features.resolution` is `4k` or `source`, and `features.sharpen` is how strongly
footage smaller than the film is sharpened, from 0 to 1. `size` is what counts;
these two say how it was chosen. Without them the film keeps its size and older
scaling. `features.labels` is the look of every title without a style of its own: `style`
and, for the animated ones, `motion`, `position` and `accent` (see
`story-craft.md`). A timeline without it shows plain titles.
`features.title_font` names the fonts titles are drawn with: `cjk` and `latin`
are font files (absolute, or relative to the job), `latin_weight` picks a
weight of a variable font, `latin_scale` enlarges English lines and `accent` is
`#rrggbb`. A draft sets it with a top-level `title_font`.
The picture determines the end of playback, even if a music bed is longer.
`broll_ideas` is a list of `scene`, `what`, `why`, `search` and `where` strings.
An idea is neither an approved clip nor permission to search.

### Rejected ranges

`rejected` lists every range left out, with a stable `id`, the media, the
source range, the reason and the evidence sheet. Nothing is deleted; `storyboard
restore --id r031` puts a range back. An entry that was once in the cut also
keeps the whole `item`, the shot it came `after`, or the shot it was `over`.

### Revisions

Every generated version is kept as `revisions/r012.timeline.json` and
`revisions/r012.storyboard.md`. `storyboard apply` compares the user's file with
the text of the same revision, so do not edit or delete them. `requests` and
`history` in `timeline.json` hold the open and the answered requests.

When the main track changes, everything else follows its shot: b-roll and
markers keep their moment, camera angles keep their sync, and music ends with
the picture. A cut that moves loses its `beat`.

## Preview files

`preview.json` belongs to the last `preview.mp4`: its revision, frames, join
sheets, `findings` and `notes`. A finding has a `kind`: `speech`, `black`,
`jump`, `level`, `flash` or `flagged`. `speech_from` says whether speech came
from a `transcript`, the `voice detector` or the `simple method`, which also
takes music and crowds for a voice. `cache/preview/` keeps rendered segments.

`transcripts/<media id>.srt`, `.vtt` or `.json` (`segments` with `start` and
`end` in source seconds) is optional and wins over the sound.

## `places.json`

Written when map pins are on.

```json
{
  "schema": 1,
  "enabled": true,
  "places": [
    {
      "id": "p03", "name": "Old Port, Montreal",
      "lat": 45.5088412, "lng": -73.5540017,
      "altitude_m": 47.1, "accuracy_m": 4.7, "heading_deg": 218.3,
      "fix_utc": "2026-10-03T14:05:08Z",
      "source": { "media": "m019", "field": "exif.gps" },
      "confidence": "high", "visibility": "exact",
      "media": ["m014", "m019"]
    }
  ]
}
```

`visibility` is `exact`, `area` or `hidden`. Coordinates keep full source
precision and their accuracy value.

## `sync.json`

```json
{
  "schema": 1,
  "cameras": [
    { "id": "cam-a", "status": "verified", "offset_s": "0/1", "drift_ppm": 0.0,
      "recordings": [{ "media": "m010", "offset_s": "0/1", "status": "verified" }] },
    { "id": "cam-b", "status": "unsynced", "offset_s": null,
      "recordings": [{ "media": "m021", "offset_s": null, "status": "unsynced", "reason": "the sound does not match" }] }
  ],
  "anchors": []
}
```

`status` is `verified`, `user-set` or `unsynced`. An unsynced camera is never
cut to. A restarted camera has one offset per recording. Recordings share a
clock only when their `group` is the same.

## `music.json`

```json
{
  "schema": 1,
  "track": "broll/song.mp3",
  "mode": "key-moments",
  "bpm": 120.0,
  "beats": [{ "t": "1/2", "bar": 1, "beat": 1 }],
  "sections": [{ "start": "0/1", "end": "10/1", "accepted": true }],
  "matched": [{ "item": "s014", "beat": 96, "error_frames": 0 }]
}
```

`mode` is `off`, `key-moments` or `full-rhythm`. Beat times are exact source
seconds in the soundtrack. Each beat may carry `strength`, `bar`, `beat` and
`picked`; each section `bpm`, `support` and `regularity`. `matched` lists each
moved cut with its `item`, `beat` (index into `beats`), `error_frames`,
`moved` and `error_ms`; `moves` keeps what the last run changed so a later run
can put it back. `points` are offered where no beat was accepted, and
`picked`, `beat_one`, `scenes`, `protect`, `window` and `mode_chosen` hold the
answers. An item's `beat` names the beat index `n`, the `error_frames` and,
on a bar line, the `bar`.

## `color.json`

```json
{
  "schema": 1,
  "enabled": true,
  "look": { "name": "soft-film", "lut": "looks/soft-film-4131e1b3.cube", "lut_hash": "4131e1b3…", "strength": 0.6 },
  "groups": [
    { "id": "pocket-d-log", "key": "pocket-d-log", "kind": "video", "profile": "log", "mode": "D-Log", "device": "pocket",
      "convert": "luts/dji-dlog-rec709-ca8bc7d3.cube", "lut_hash": "ca8bc7d3…", "trim": {},
      "look_strength": 1.0, "maps": false, "media": ["m001"] },
    { "id": "pocket-rec-709", "key": "pocket-rec-709", "kind": "video", "profile": "normal", "mode": "Rec.709", "device": "pocket",
      "convert": null, "trim": { "saturation": 0.9 }, "look_strength": 1.0, "maps": false, "media": ["m002"] },
    { "id": "photos", "key": "photos", "kind": "photo", "profile": "photo", "mode": "", "device": "",
      "convert": "icc-to-rec709", "trim": {}, "look_strength": 1.0, "maps": false, "media": ["m003"] }
  ],
  "shots": { "s014": { "group": "pocket-d-log", "exposure": 0.2, "reason": "Darker than s013" } }
}
```

`look` is `null` until the user picks one (`--pick`). `trim` holds group
balance (`exposure`, `temperature`, `tint`, `saturation`, `contrast`) within
`BALANCE_LIMITS`; `shots` holds one shot's match (`exposure`, `temperature`,
`tint`) within `MATCH_LIMITS`, with its `reason`. `convert` is `null`, a
`.cube` path under `color/luts/`, or one of `hlg-to-rec709`,
`pq-to-rec709`, `bt2020-to-rec709`, `icc-to-rec709`. A map item is graded
only when its group has `maps: true`.

The supplied LUT is copied into the job folder with its hash (`lut_hash`). Each
timeline revision records the SHA-256 of the `color.json` it was approved with
in `timeline.json` `color_hash` (absent when colour is off), and an export uses
that pair; a copy of `color.json` is kept as `revisions/rNNN.color.json`.

## Exports

- **OTIO** (`.otio`): tracks, clips, gaps, dissolves, markers, title
  generators, exact source and programme times, disabled tracks and item
  metadata.
- **Premiere XML** (`.xml`): tracks, clips, dissolves, markers, title
  generators and media links. Disabled tracks are left out; track roles, item
  metadata and colour are listed in `loss-report.json`.
- **Photos** that move, or that an editor would show differently, are baked to
  silent clips by both. The report lists each as `photo_baked`.
- **CapCut, Remotion and MP4** are described in `export-matrix.md`.
- Both add an audio track called `camera-sound` with the main shots' own sound.
  B-roll is silent. Sound is cut where the picture dissolves.
- Neither format carries a LUT. Resolve and Premiere get the original clips,
  the `.cube` files under `luts/`, and `grade.md`/`grade.json` listing which
  cube goes where (Media Pool LUT per source group, shots with their own
  correction separately). Photos need no LUT: each use has its own graded
  still under `photos/`, or its colour is in the baked clip.

Each export folder holds the export file, `loss-report.json` and `export.json`.


### Opening and closing scenes

`scenes intro` and `scenes outro` place a `title` at the corresponding end of the main track. `text` holds the words. `bookend` edition 1 holds `kind`, `theme`, `variant` (1–3), `motion`, ordered `sections`, local `beats` in frames, `music`, `picks` and optional `cover_id`. A pick names an existing `shot`, `media` id, source signature and caption. Video `start` and `seconds` are source seconds. A cover id is the SHA-256 of a saved clean PNG. `cover_picks` records reviewed sources used to make that image. Dedicated music items carry a `bookend` string naming their side. Use the scene command to change timing so it can update the music track. Older titles have no `bookend`.
