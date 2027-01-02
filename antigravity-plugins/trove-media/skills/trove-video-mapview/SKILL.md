---
name: trove-video-mapview
description: "Render a deterministic 3D travel map animation video (4K or 1080p, 16:9 or 9:16) of a single or multi-leg trip by car, high-speed train, airplane or cruise ship, with globe and terrain views, multilingual labels, layover turns, Airport FIDS flight summary boards, pure-SFX audio synthesis, and measured frame QA. Also draws a map of place pins with no route. Not for editing existing footage. Use when: create a 3d travel map animation; animate a multi-leg travel route video; make a 4k travel map video; render a 3d globe or terrain route video; show places as pins on an animated map."
license: MIT
metadata:
  trove-category: designs-media
  trove-category-label: "Designs & media"
---
<!-- AUTO-GENERATED from SKILL.md.tmpl — do not edit directly -->
<!-- Regenerate: bun run build:skills -->
> **Paths:** `[skill-dir]` is the directory that contains this SKILL.md. It is not an environment variable. Replace it with that directory's absolute path (quoted, since it may contain spaces) before you run a command or open a file.


# Video mapview

Turn a trip into a deterministic map animation: a vehicle travels each leg, the
camera chases it, and the view switches between a 3D globe and close terrain,
optionally finishing with a landmark sticker, polar overview, Airport FIDS
split-flap summary board, and pure-SFX audio (`scripts/sfx.mjs`). Every frame is
captured deterministically, so the same `trip.json` renders the same video.

The skill owns route resolution, pure-SFX synthesis, frame capture, encoding,
and QA. Mixing music, voiceover, retiming, or reframing the finished video is
ordinary video editing; hand that to `trove-ffmpeg`, and check the delivered
file with `trove-video-review`.

## Setup (once per install)

`[skill-dir]` is the directory holding this `SKILL.md`. Hosts rewrite
the placeholder (Cursor and others use `[skill-dir]`); resolve it to that
directory. `PROJECT` is a new directory for this trip, such as
`./out/tokyo-kyoto`. Never write into the skill directory: plugin installs can
be shared or read-only.

```bash
npm ci --prefix "[skill-dir]/scripts"
```

Check `node --version` (20+) and `ffmpeg -version`. If ffmpeg is missing, stop
and tell the user how to install it for their OS.

## Gate 1: pick the map engine

First run `node "[skill-dir]/scripts/key.mjs" status --dir "$PROJECT"`. It
reports whether a Google key is configured, showing only its last four
characters. Then ask the user which engine to use. Do not pick silently.

1. **Google Maps 3D** (`--engine google`): photorealistic 3D imagery and Google routing. Needs a
   Google Maps Platform key on a billed project (renders with Google's on-screen attribution).
2. **MapLibre 3D** (`--engine maplibre`): free and keyless, and used even when a
   Google key is saved. Styles: `--style 3d-terrain` (OpenFreeMap Liberty plus
   3D elevation), `--style dark` (OpenFreeMap Dark plus relief shading), and
   `--style satellite` (EOX Sentinel-2 cloudless imagery). Frames carry no
   on-screen attribution, so the video must credit the map data; see
   [references/credits.md](references/credits.md). **`--style satellite` is
   licensed for non-commercial use only** (CC BY-NC-SA 4.0); ask whether the
   video is commercial before using it.
3. **Offline** (`--offline` / `--engine offline`): built-in Canvas2D globe and relief. For air-gapped
   machines and tests.
4. **Cartoon** (`--style cartoon`): an illustrated map with real water, borders and town names under
   drawn scenery, and a small city icon at each stop. It is drawn on this machine, never uses a key,
   and suits family and comic films. It is not to scale. `--engine google` or `maplibre` with it is an
   error.

If they choose Google and no key is configured:

1. Walk them through [references/google-maps-key.md](references/google-maps-key.md):
   create the project, attach billing, enable the APIs, create and restrict
   the key (§2–3), and set a daily quota (§5).
2. Have them store it themselves, in their own terminal:
   `node "[skill-dir]/scripts/key.mjs" set`. This saves it in the macOS
   Keychain, Windows DPAPI, or the Linux Secret Service, typed at a hidden
   prompt. The command refuses to run without a terminal, so you cannot run it
   for them.
3. Rerun `key.mjs status` to confirm, then continue.

The key never passes through you:

- Do not ask for it in chat.
- Do not run a command that contains it.
- Do not write it to `trip.json`, `route.json`, `index.html`, or anything under
  the skill directory.

If the user pastes a key into chat, do not repeat or store it. Ask them to
store it with `key.mjs set`, and to regenerate it in Google Cloud because the
transcript holds a copy.

## Gate 2: destination illustration image

Before authoring `PROJECT/trip.json`, ask the user whether they want a
**destination city/landmark illustration sticker** (and optionally stickers for
non-layover intermediate stops):

1. **Use the user's image:** Copy their transparent PNG into
   `PROJECT/city-icons/{stop-id}.png` and set `"icon": "{stop-id}"` on that stop.
2. **Generate one for the user:** If an image-generation tool or skill is
   available, use it to create a vibrant, travel-badge landmark collage
   for the destination with a clean transparent background (or cleanly remove
   the background into an RGBA PNG), save it to
   `PROJECT/city-icons/{stop-id}.png`, inspect it visually, and set
   `"icon": "{stop-id}"` plus `outroPauseSec: 3` for a clean outro reveal.
   (Stickers render at `528×372` logical px base size—scalable via
   `outroPopupScale` / `stop.popupScale`—and `clock.js` automatically shifts the
   destination 15% lower during the outro for clean top headroom.)
3. **No illustration:** Omit `icon` so the destination shows its pin label only
   (always omit `icon` on same-mode layover stops so the vehicle stays visible
   and smoothly turns toward the next leg).

## Gate 3: confirm the places and the route

Ask where the trip went when the request does not say. Before writing `trip.json`,
show the stops in order with their dates, the mode of each leg and, for a cruise,
the sea route you plan to draw, and let the user correct them. A cruise line's
usual itinerary is a starting point only: check it against the traveller's own
photos, dates or booking, and say which stops you could not confirm.

## Stage 1: write `PROJECT/trip.json`

Use the shorthand (`origin`, `destination`, `mode`) for one leg, or `stops[]`
plus `legs[]` for several. A stop's optional `localName` holds its name in local
script for bilingual labels.

- **Pins without a route:** give `stops[]` and leave out `legs`. The pins drop in one after another
  and no vehicle is drawn, which suits a walk or a single place. `durationSec` sets the length.
  Framing is in `references/camera-grammar.md`.
- **Airport coordinates for flights:** For every `plane` leg, set departure and
  arrival `lat`/`lng` to the city's actual international airport (e.g., `YYZ`,
  `HKG`, `PVG`, `SFO`, `NRT`) rather than the city center; if omitted on a `plane`
  stop, `route.mjs` automatically geocodes the international airport (or honors
  an explicit `stop.airport: { lat, lng }` override).
- **High-speed rail waypoints:** Give every `train` leg its major intermediate
  stations as `waypoints` so the path follows the real line when live rail
  routing is unavailable.
- **Cruises:** use `"mode": "ship"` and give each leg `waypoints` that keep the course in
  open water. The ship sails exactly those points with corners rounded, at 12–20 seconds a
  leg, while one camera tilted 45° holds the whole voyage. A bundled original Oasis-class-inspired ship GLB is the default, with a procedural fallback; see
  `references/transport-modes.md` to use the user's own.
- **Camera tilt:** terrain maps look down at 45° from vertical. `"tilt"` on the trip or a
  leg changes it, and `"camera": "voyage"` holds the whole route still for any mode.
- **Scenic drives:** add `"camera": "chase"` (on the trip or one car leg) for a low camera over
  3D terrain that turns gradually. Offer it for mountain or coast roads; see
  `references/camera-grammar.md`.
- **Layover vs. illustrated stops:** Put optional PNG landmark stickers inside
  `PROJECT/city-icons/` and set `stop.icon` / `stop.iconUrl`. Omit `icon` on a
  same-mode layover stop (e.g., an intermediate connecting airport) so the plane
  remains visible, pauses `1.0s` showing completed leg distance, and smoothly
  turns toward the next leg.
- **Outro framing & Airport FIDS dashboard:** Configure `outroDurationSec`,
  `outroPauseSec`, `outroPopupScale`, `outroPopupCameraLatOffset` (nudges tall
  landmark spires cleanly into frame), `outroCamera` (`{ center, rangeM, tilt,
  heading }` for polar or custom full-route overviews), and `outroSummary`
  (`style: "fids"` for an animated Airport FIDS split-flap dashboard with
  airline logo, `flights[]`, total distance, and trip duration; fields are in
  `references/languages-hud.md`).

- **Cartoon map:** every stop needs `lat` and `lng`. Toronto and London, Ontario have built-in city
  icons. For another city give `landmarks` (up to four of `downtown`, `towers-tall`,
  `towers-low`) or a `landmark`: `city`, `house`, `gate`, `pagoda`, `museum`, `tower`, `bridge`,
  `station`, `airport`, `food`, `tea`, `shopping`, `panda`, `mountain`, `beach`, `park` or
  `lights`. A city known for a landmark that none of these shows needs its own picture: draw it
  from reference photos as a transparent PNG and set `stop.icon`. Water, borders and towns come
  from `route.mjs`; read [references/cartoon.md](references/cartoon.md) before writing the trip.
- **Cartoon weather:** when the trip has a date, ask for it and set `"date": "YYYY-MM-DD"` (cartoon
  only). `route.mjs` then looks up that day's weather and draws it, with matching sound. Before the
  first run tell the user that each dated stop's position, rounded to about 10 km, and the date go
  to Open-Meteo, whose free service is for non-commercial use. `"weather"` sets it by hand or turns
  it off.
- **Cartoon graphic style:** ask which look the user wants: `storybook` (default), `anime`,
  `watercolor`, `vintage` or `pixel`. Set `"cartoon": { "artStyle": "…" }` or pass `route.mjs --art`.
  For the user's own colours, fonts or mark shapes, set `cartoon.theme`
  ([references/cartoon.md](references/cartoon.md), Custom themes).
- **Cartoon vehicles and sound:** a cartoon map has its own synthesized sound per vehicle. Add
  `"vehicle": "classic"` to a `train` leg or `"vehicle": "boat"` to a `ship` leg for those kinds.

```json
{
  "title": "San Francisco to Kyoto",
  "aspect": "16:9",
  "language": "en",
  "region": "US",
  "bilingual": true,
  "stops": [
    { "id": "sfo", "name": "SFO Airport", "lat": 37.6213, "lng": -122.379 },
    { "id": "nrt", "name": "Tokyo Narita", "lat": 35.772, "lng": 140.3929 },
    { "id": "kyoto", "name": "Kyoto", "lat": 35.0116, "lng": 135.7681 }
  ],
  "legs": [
    { "from": "sfo", "to": "nrt", "mode": "plane", "durationSec": 7 },
    { "from": "nrt", "to": "kyoto", "mode": "train", "durationSec": 5.5,
      "waypoints": [{ "lat": 35.6812, "lng": 139.7671 }, { "lat": 35.1709, "lng": 136.8815 }] }
  ]
}
```

Read the reference that matches what you are changing:

- [references/camera-grammar.md](references/camera-grammar.md): the 800 km globe/terrain rule, layover turns, `outroCamera`, camera beats.
- [references/transport-modes.md](references/transport-modes.md): routing per mode, airport geocoding, station waypoints, custom `.glb` models.
- [references/languages-hud.md](references/languages-hud.md): languages, bilingual labels, units, HUD themes, `--no-hud`, Airport FIDS outro board.
- [references/sound-effects.md](references/sound-effects.md): pure-SFX generator (`scripts/sfx.mjs`), FIDS split-flap cascade, optional external recordings.
- [references/credits.md](references/credits.md): credit lines the finished video needs for map data, imagery, and bundled sounds.
- [references/formats-4k.md](references/formats-4k.md): native 16:9 and 9:16 sizes, frame rates, codecs.

## Stage 2: resolve the route

```bash
node "[skill-dir]/scripts/route.mjs" --trip "$PROJECT/trip.json" --out "$PROJECT" --engine maplibre
```

Compare a rail line with the stations the traveller names. When the router chose
another line, add towns on the right one as `"waypoints": [{"lat":…,"lng":…}]` on
that leg and run it again.

This writes `route.json` and `index.html`. The engine is not stored in
`route.json`: pass the Gate 1 choice as `--engine google|maplibre|offline` to
`route.mjs`, `preview.mjs`, `qa.mjs`, and `render.mjs` every time. `route.mjs` looks
up roads and railways, so with `--engine maplibre` or `offline` it never contacts
Google, even when a key is saved. Without `--engine`, a configured Google key wins.
Other flags: `--view auto|globe|terrain`,
`--style 3d-terrain|classic-terrain|satellite|dark|cartoon`,
`--theme cinematic-dark|editorial-light|minimal-pill|cartoon`, `--no-hud`,
`--bilingual`, `--units auto|metric|imperial`, `--lang`, `--region`.

Optional: `node "[skill-dir]/scripts/preview.mjs" --dir "$PROJECT"` opens an
interactive scrubber in the browser.

## Stage 3 and Gate 4: 1080p check, then approval

```bash
node "[skill-dir]/scripts/qa.mjs" --dir "$PROJECT" --res 1080p --out "$PROJECT/qa"
node "[skill-dir]/scripts/render.mjs" --dir "$PROJECT" --res 1080p --out "$PROJECT/preview-1080p.mp4"
```

For a ship, look at the whole route in the contact sheet and confirm that no part of
it crosses land. Add waypoints where it does.

Fix any QA failure, then show the user `preview-1080p.mp4` and wait for
approval. A 4K render takes many times longer, so do not start it on an
unreviewed route. Skip this gate only when the user explicitly asked for an
unattended run.

## Stage 4: final render with pure SFX

The default output is 4K. Keep it unless the user asks for another size.

```bash
node "[skill-dir]/scripts/render.mjs" --dir "$PROJECT" --res 4k --out "$PROJECT/out.mp4"
```

Sound effects are on by default. With no audio flag, `render.mjs` muxes
`$PROJECT/audio/sfx.wav`. It reuses that file when it is newer than
`route.json` and otherwise builds it with the bundled cues. To change cues
(`--flyby`, `--no-board-sfx`, `--synth-only`, and so on), run
`scripts/sfx.mjs --dir "$PROJECT"` first, and the render picks up the result.
`--audio <file>` muxes a different track. Pass `--no-audio` only when the user
asks for a silent video.

Other defaults: 30 fps, balanced HEVC. The first hardware encoder that passes
a real test encode is used (VideoToolbox, NVENC, QSV, AMF; ProRes on Apple
chips with a ProRes engine), with libx264, libx265, or prores_ks as fallback.
The render log names the encoder it picked. Options: `--aspect 16:9|9:16`,
`--fps 60`, `--codec h264|prores` (ProRes writes `.mov`), `--hwaccel none`,
plus the Stage 2 style flags.

## Stage 5: measured QA

```bash
node "[skill-dir]/scripts/qa.mjs" --dir "$PROJECT" --video "$PROJECT/out.mp4" --out "$PROJECT/qa"
```

QA fails a video that has no audio stream. Pass `--no-audio` to `qa.mjs` only
when the render was deliberately silent. Done means `qa/qa-report.json` has
`"passed": true` **and** you opened `qa/contact-sheet.png` and looked at it. A
passing report alone is not enough.

## Never

- Crop 16:9 into 9:16. Render 9:16 natively (`--aspect 9:16`, 2160×3840 at 4K).
- Interpolate flight longitudes linearly. Flights use great-circle `slerpLatLng`,
  which crosses the antimeridian correctly.
- Ask for an API key in chat, run a command containing one, or write one into
  any file. Keys reach the scripts only from the environment, the OS
  credential store, or a user-created `PROJECT/.env`.
- Report QA as passed without rerunning `qa.mjs` after the last change.

## Deliverables

`PROJECT/trip.json`, `route.json`, `index.html`, `out.mp4` (or `out.mov`),
`out.render.json` (names the map engine that really drew the video; credit that one),
`qa/qa-report.json` with `"passed": true`, `qa/contact-sheet.png`, and
`PROJECT/CREDITS.txt` with the lines from
[references/credits.md](references/credits.md) that apply to this render. Tell
the user to put them in the video description or end credits.
