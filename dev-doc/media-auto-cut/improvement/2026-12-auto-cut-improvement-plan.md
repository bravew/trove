# trove-auto-cut improvements: galleries, labels, 4K and travel maps

**Status:** reviewed and approved 2026-12-26. Epic #150, sub-issues #151 to #159.
**Written:** 2026-12-26 · **Baseline:** `d832b64` (v2026.12.26), 631 tests passed, 1 skipped, macOS · **Home:** `skills/media/trove-auto-cut`

## 1. What was asked for

| R# | Requirement | Delivered by |
|---|---|---|
| R1 | Photos show as animated galleries without being asked | CP2a, CP2b |
| R2 | Gallery scene, background and animation are customizable, and there are more templates | CP1 |
| R3 | A project can carry its own gallery templates and reuse them | CP1 |
| R4 | A run of plain photos is reported, and a test keeps it from coming back | CP2b |
| R5 | The skill text puts photos in the first cut, and the look is picked from sample stills | CP2b, CP7 |
| R6 | Labels are customizable, with styles and animations that match the footage | CP3 |
| R7 | 1080p footage gets a 4K question, with 4K as the default output | CP4 |
| R8 | Travel videos with useful GPS get a map with a vehicle or a pin | CP5 |
| R9 | Map pins prefer the location's official logo, transparent PNG or SVG | CP6 |

### Readings of the request

These are choices this plan makes. Change them here before the matching checkpoint starts.

- **R2.** A gallery's scene, background and animation come from the chosen theme. They do not change with the footage.
- **R2.** Automatic galleries use calm motion: photos move, the view stays still. The running `film` strip stays available on request and is never picked automatically.
- **R6.** Labels are the opposite: colour, placement and motion family follow the footage under them, and the user can override each.
- **R6.** Labels are HTML overlays drawn by the Chrome capture the skill already has. Remotion is not used: it adds an install step and has its own licence terms.
- **R7.** 4K means a long side of 3840 at the footage's aspect ratio (16:9 gives 3840×2160, 4:3 gives 3840×2880). It is the default on a new cut when the largest footage is at least 1920 on its long side. Footage already larger than 3840 is not reduced. Enlarging adds no detail; the gain is that photos, labels, galleries and maps are drawn natively at 4K.
- **Existing films** render as they did. Every new setting is absent in an old timeline, and absent means the old behaviour.

### First working result (end of CP2b)

A first cut made from footage and photos contains animated galleries in the chosen theme, with no photo command run by hand, and each photo can still be removed in `storyboard.md`.

### Out of scope

- Model-based video upscaling.
- Automatic recognition of businesses or landmarks. A venue is one the user names.
- Vehicles other than the car, train and plane that `trove-video-mapview` has.
- A multi-leg route overview. A pin map of several places covers the overview.
- Animated labels inside the Remotion and CapCut handoffs. Their loss reports say so.

## 2. What is wrong today

Paths are in `scripts/roughcut/` unless said otherwise.

| Finding | Evidence |
|---|---|
| A photo item defaults to `full-screen` | `layout.py:174` |
| Galleries need separate `photos` commands, listed as optional steps; `storyboard build` groups nothing | `SKILL.md.tmpl:240` onwards |
| A photo clip needs a timeline, so it cannot be in a first draft | `photoclip.py:341-344` |
| `preview` reports speech, black, jump, flash, level and flagged joins, nothing about photo layout | `preview.py` |
| A custom page's output name omits its photos, and the photos are not injected into it | `photoclip.py:378-384` |
| Full-screen title cards are static. Overlays fade; `big` and `poster` also zoom in | `picture.py:448-449, 560, 754` |
| No upscale question; enlarging is plain bicubic | `picture.py:753`, `SKILL.md.tmpl:147` |
| A `0/0` rate on a timecode stream: the file is listed as unreadable and left out; on a camera proxy the error is not caught | `metadata.py:441`, `ingest.py:373`, `ingest.py:146-150` |
| Maps are opt-in, need two places 1 km apart, have no pin-only or logo form, and render at 1080p without a style | `maps.py:645, 754-756` |
| New pins default to `exact`; nothing detects a home or hotel | `places.py:359-363` |
| A place name is the nearest GeoNames town, not a venue | `places.py:22`, `places.py:167-189` |

## 3. Evidence for the technical choices

| Claim | How it was checked |
|---|---|
| Transparent capture works with the current capture script plus `Emulation.setDefaultBackgroundColorOverride`, including `optimizeForSpeed` | Run on macOS with installed Chrome: outside pixel alpha 0, half-transparent box alpha 128 |
| A script inside an SVG shown through `<img>` does not run, and it cannot load external files | Same run, and [MDN: SVG as an image](https://developer.mozilla.org/en-US/docs/Web/SVG/Guides/SVG_as_an_image) |
| `cas` has a default strength of 0, so it must be set; 10-bit stays 10-bit | `ffmpeg -h filter=cas` (9.1); `yuv420p10le` in and out |
| VideoToolbox encodes 4K H.264 and 10-bit HEVC on this Mac | One-second synthetic encodes, read back with ffprobe |
| The current bitrate floor at 4K30 (about 50 Mb/s) is at or above YouTube's 35–45 Mb/s for SDR | `formats.py:273-283`; [YouTube upload settings](https://support.google.com/youtube/answer/1722171) |
| Keep titles 5% inside each edge | [EBU R 95](https://tech.ebu.ch/publications/r095/) |
| Large text needs 3:1 contrast; no more than three flashes a second | [WCAG 2.2](https://www.w3.org/TR/WCAG22/) |
| Wikidata P154 links a logo file on Wikimedia Commons | [Property:P154](https://www.wikidata.org/wiki/Property:P154) |
| Commons returns a PNG rendering of an SVG logo and marks it `Restrictions: trademarked` | One `imageinfo` request for a public sample file |
| Commons holds only free or public-domain files, so many official logos are not there | [Commons:Licensing](https://commons.wikimedia.org/wiki/Commons:Licensing) |
| Wikimedia requires a User-Agent with contact information; the code sends only `trove-auto-cut` | [User-Agent policy](https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_User-Agent_Policy); `broll.py:340` |
| `trove-video-mapview` uses the Maps JavaScript API 3D map, not the Map Tiles API | Source search for `Map3DElement` |

### Not established

- **Google map video.** [Maps Platform terms](https://cloud.google.com/maps-platform/terms) 3.2.3(a) forbid exporting Google Maps content for use outside the services. Google's [geo guidelines](https://about.google/brand-resource-center/products-and-services/geo-guidelines/) allow some online video use with attribution. Which governs frames captured from the JavaScript 3D map is not known. This also applies to what the map skill does today.
- **Network isolation of the capture.** `--host-resolver-rules=MAP * ~NOTFOUND` blocks names. Whether it blocks a direct IP address was not proven: the one probe saw no request but had no positive control.
- **Windows.** Nothing here was run on Windows.
- **Sharpening strength.** 0.4 is a starting value to judge on stills, not a measured best.

## 4. How it works

```
draft.json ──► storyboard build
                 ├─ format: rate, size (4K or source)              CP4
                 ├─ group photos by moment ─► gallery items        CP2b
                 ├─ titles: style, accent, position (stored)       CP3
                 └─ timeline.json
preview/export ──► gallery item ─► theme ─► cached clip            CP1, CP2a
map suggest ──► pin or route clips, logo badges                    CP5, CP6
```

**A gallery is a timeline item, not a media file.** It is a `photo` item with `treatment: gallery`, its first photo in `media` and the rest in `panels`, the shape a collage already uses. The rendered video is a cache in the job. So the storyboard names every photo, removing one is an edit, rebuilds keep locks and removals, scenes keep their places, the format vote sees photos, and a size change re-renders by itself.

One capture script (`scripts/capture.mjs`) draws galleries (opaque) and labels (transparent). Everything on screen is drawn at the output size, after footage is scaled.

## 5. Reuse before building

| Need | Use |
|---|---|
| Frame-exact HTML rendering | `capture.mjs`, `photoclip.py` (`find_chrome`, `_write_page`, `_capture`) |
| Several photos in one item | the collage `media` + `panels` shape |
| Transparent layers over video | `picture.layer_over`, the ProRes 4444 writer in `titles.py` |
| Photo grouping | `photos.moments`, `photos.suggest`, burst detection |
| Handoffs | `photos.needs_bake` / `bake_photo` |
| Fallback without Chrome | the collage renderer, the Pillow title renderer |
| Places and privacy | `places.py`, `maps.py` |
| Map animation | `trove-video-mapview` |

## 6. Shared contract

All new keys are optional. A missing key means today's behaviour. A first build writes the ones it decides.

```jsonc
// timeline.json
"features": {
  "resolution": "4k",                      // "4k" | "source"
  "sharpen": 0.4,                          // 0 turns it off
  "gallery": {
    "theme": "atlas",                      // a named bundle; each field below overrides it
    "scenes": ["table", "postcards"],      // used in turn
    "background": { "kind": "paper", "colors": ["#e9dfc8"], "image": null },
    "frame": { "style": "print" },
    "motion": { "preset": "deal", "pace": "calm" },
    "template": null                       // a user HTML file kept in the job
  },
  "labels": { "style": "ribbon", "motion": "slide" }
}
// draft.json: top-level "gallery" ("off", a theme name or an object) and "resolution"; item-level "solo": true
```

**Template contract.** A template is one HTML file that reads `window.SCENE`, sets `window.ready`, and draws any moment through `window.seek(seconds)`, including the spare seconds a transition needs before 0 and after the end.

**Template safety.** A template is code run in headless Chrome. The tool injects the data before the page's own scripts, puts a no-network content security policy first in `<head>`, and uses only templates it ships or the user names. A content security policy does not stop navigation, so CP1 must also show by test that a template cannot read files outside its folder, leave its page or reach the network, including by IP address. Dropping `--allow-file-access-from-files` for user templates is the first thing to try. The network part of that test needs a loopback listener as its positive control.

**Cache keys** include the photos (id, size, modification time), theme, template hash, size, rate, frame count and renderer version.

## 7. Order

Checkpoints land in number order. Most of them edit `timeline.py`, `storyboard.py`, `cli.py`, `preview.py`, `picture.py` or `SKILL.md.tmpl`, so little is safely parallel. The `0/0` bug (CP4b) depends on nothing and can land first.

Each checkpoint also fixes the lines in `SKILL.md.tmpl` and `references/` that it makes untrue, so the skill never contradicts the tool.

## 8. Checkpoints

Every checkpoint ends with its own tests passing and:

```sh
uv run --frozen --with pytest --project skills/media/trove-auto-cut/scripts \
  pytest -q -p no:cacheprovider tests/python/trove-auto-cut
bun run build && bun run validate && bun test
```

Tests that need Chrome skip without it. On the verifying machine they must run, not skip.

### CP1. Gallery themes, templates and the capture contract (R2, R3) · #151

- A theme bundles scene, background, frame, motion and pace. Each can be set alone.
- Keep `gallery`, `table`, `film` and `postcards`, each with a calm motion preset. Add `mosaic`, `stack` and `wall`.
- Backgrounds: paper, linen, cork, solid, gradient, blurred photo, moving footage, the user's image. Textures are generated in code.
- `photos theme` lists and sets the theme. `photos theme --stills` draws one sheet per theme and works before the first build, taking the size from the footage.
- `photos clip` takes `--scene`, `--background`, `--motion` and `--template`.
- Template injection and safety as in section 6. `capture.mjs` gains an optional transparent background.
- Fix: a custom page's output name includes its photos.

**Files:** `photoclip.py`, new `themes.py`, `timeline.py`, `cli.py`, `scripts/capture.mjs`, `assets/photo-clips/`, `references/photos.md`, `test_photoclip.py`.
**Observable:** the same photos render in different scenes, backgrounds and motions by flag; one user template renders two different photo sets into two different videos.
**Verify:** theme resolution, override and cache key tests; the three safety tests with positive controls; alpha test; stills opened at 16:9 and 9:16.

### CP2a. Gallery as a timeline item (R1) · #152

- `treatment: gallery` with up to 12 photos, rendered and cached at preview and export time.
- `storyboard.md` shows `a.jpg + b.jpg + c.jpg`. An existing item keeps its treatment on apply; a new `+` row becomes a gallery when the project has galleries on, otherwise a collage.
- Exports bake galleries the way they bake photos.
- Without Node.js or Chrome the item renders as animated collages of up to six photos, and the output says so.
- Credits, web-photo approval, place votes and privacy checks read `panels` as well as `media`. This also closes the same gap for today's collages.

**Files:** `timeline.py`, `layout.py`, `picture.py`, `photos.py`, `storyboard.py`, `ledger.py`, `maps.py`, exporters, `references/timeline-schema.md`, `test_storyboard.py`, `test_collage.py`, export tests.
**Observable:** a gallery renders, round-trips through `storyboard.md`, loses one photo by editing the row, and exports.
**Verify:** round-trip, lock, rebuild, credit and fallback tests; a transition into and out of a gallery inspected.

### CP2b. Galleries by default (R1, R4, R5) · #153

- `storyboard build` groups a scene's drafted photos by moment. Three or more make a gallery, two make a collage, one stays full-screen. Untimed photos group by their order in the draft.
- It may add unused photos of the same moment, only ones analysis marked usable. Never ones that are rejected, left out, set to Keep = no, skipped, a burst spare, an unkept web photo or tied to a hidden pin. A photo appears once. Every added photo is listed in the output.
- A gallery keeps about the screen time the draft gave those photos.
- `"solo": true` keeps a photo alone and is stored on the item. `"gallery": "off"` turns grouping off. A shop-display photo film writes it.
- Grouping happens only for items that are new in this build. Existing items are not regrouped.
- `preview` adds `plain_photos` for three or more full-screen photos in a row that are not solo.
- The interview shows theme stills before the first build.

**Files:** `storyboard.py`, `layout.py`, `photos.py`, `photofilm.py`, `preview.py`, `timeline.py`, `SKILL.md.tmpl`, `test_storyboard.py`, `test_photos.py`, `test_photofilm.py`, `test_preview.py`.
**Observable:** a draft listing twelve photos of two moments as single items builds galleries with no other command.
**Verify:** a regression test with that draft shape on small synthetic pictures; tests for each exclusion, for untimed photos, for the display film and for a rebuild that regroups nothing.

### CP3. Labels that match the footage (R6) · #154

- New animated styles: `ribbon`, `stamp`, `ticket`, `lower-third`, `chapter`. The four current styles keep their look.
- At build time the tool samples the frames under each title once: accent colour, light or dark treatment, calmest area. It stores the result on the item, so preview and export agree.
- Text stays 5% inside each edge and reaches 3:1 contrast, with a plate behind it when the footage cannot give that. No flashing.
- A full-screen card gets a background from the neighbouring footage.
- The agent offers a motion family matched to what it saw; the user picks from stills. `shot` sets style, motion, colour and position. `storyboard.md` gains an optional `Style` column that older files may lack.
- Templates draw on a transparent background. Entrance and exit frames are captured; the hold reuses one frame.
- Without Chrome, a Pillow version fades and slides.
- OTIO and XML bake ProRes 4444 with alpha. CapCut and Remotion report what they drop.
- Stored values, template hash and duration go into the segment and bake keys. Fix the `plain` overlay and card keys that omit the renderer version.

**Files:** `titles.py`, `picture.py`, `timeline.py`, `layout.py`, `storyboard.py`, `cli.py`, `preview.py`, new `assets/labels/`, exporters, `references/story-craft.md`, `test_finishing.py`, `test_storyboard.py`, `test_export_otio.py`.
**Observable:** a preview shows an animated label whose colour and position follow the shot, over footage and on a card.
**Verify:** alpha outside the label; entrance, hold and exit frames; contrast and margin tests; markup in title text shown as text; an old storyboard parses and an old timeline renders unchanged.

### CP4. 4K by default and better enlarging (R7) · #155

- A first build writes `resolution` and `sharpen`. A rebuild keeps what is there. A timeline without them is untouched.
- The interview asks, with 4K recommended. The build lists the clips it enlarges and by how much.
- `storyboard size 4k|source` changes an existing timeline as a new revision. Rendered map and hand-made photo clips are reported as stale.
- Enlarging uses Lanczos with accurate rounding, then `cas` at the stored strength, only when a picture is enlarged. Without `cas`, scale without it and say so. Both go into the segment key.
- Probe the hardware encoder at the output size, with software fallback.
- Check disk space before export.
- Styled maps and pin clips follow the film's size. The plain relief stays 1080p, and paid Google frames are asked about.

**Files:** `formats.py`, `storyboard.py`, `timeline.py`, `picture.py`, `decode.py`, `preview.py`, `maps.py`, `cli.py`, `SKILL.md.tmpl`, `references/export-matrix.md`, `test_formats.py`, `test_preview.py`, `test_maps.py`.
**Observable:** a new cut from 1080p footage exports 3840×2160 unless the user keeps source size.
**Verify:** size tests for 16:9, 9:16, 4:3 and footage above 3840; filter string tests that assert the strength, with and without `cas`; a changed strength renders new segments; a short synthetic export read with ffprobe.

### CP4b. A 0/0 timecode rate (found during planning) · #156

- Treat `0/0` as missing and use the video stream's rate.

**Files:** `metadata.py`, `ingest.py`, `test_ingest.py`.
**Verify:** synthetic probe results with a `0/0` data stream, on a source file and on a proxy.

### CP5. Travel maps proposed by default (R8) · #157

- The tool reports useful positions: a pin clip for one or more places, route clips between places at least 1 km apart.
- The interview recommends a map for a travel film. Pins, online services and positions stay the user's choices. A pin clip needs a visibility answer for each place it shows; `exact` is not assumed.
- `trove-video-mapview` gains a pin-only scene. Today `route.mjs` rejects a trip without legs, and `clock.js`, `cartoon.js` and `map-engine.js` read the first leg.
- A map record stores every place it shows, and scrubbing and staleness check all of them.
- Proposed maps use MapLibre or the offline map. Google is used when the user asks, after being told the terms question in section 3. Satellite imagery keeps the map skill's non-commercial question.
- The engine that really drew a clip is saved and credited, across the Google, MapLibre and offline fallbacks.
- A walk is shown as pins without a vehicle. Places without names are asked about.
- `references/map-pins.md` says to run `npm ci`.

**Files:** `maps.py`, `places.py`, `cli.py`, `references/map-pins.md`, `SKILL.md.tmpl`, `trove-video-mapview/scripts/{route,render,qa,sfx}.mjs`, `trove-video-mapview/assets/templates/`, `test_maps.py`.
**Observable:** one located place gives a pin clip; three give a pin clip and route clips.
**Verify:** suggestion tests for zero, one, several and hidden places; hiding a middle place makes its clip stale; offline renders of a pin scene and a route, stills inspected.

### CP6. Official logos on map pins (R9) · #158

- A logo belongs to a venue the user named. A town from the gazetteer gets no logo.
- Sources in order: a file the user gives; the Wikidata entry the user confirms from a short list, then its P154 file on Commons; a URL on the official website that the user approves. Without an official logo, a free Commons icon for the kind of venue may be offered, never called official. Otherwise a plain pin. Nothing is generated. Non-free files from Wikipedia are not used.
- Searching Wikimedia needs no separate question. Other sites are asked first. The user sees each logo or icon before it is used.
- From Commons, take the PNG rendering and record licence, attribution and `trademarked`. Any other SVG is rendered through `<img>` in Chrome with no network. A PNG must have real transparency.
- The logo badge replaces the marker in MapLibre, Google and offline maps. The cartoon style keeps its own drawings.
- `map plan` keeps the logo when it rewrites `trip.json`. Logo credits reach `credits.md` through the map record.
- Hidden and area-only places get no logo, and the privacy scrub covers the icon folder.

**Files:** new `logos.py`, `maps.py`, `places.py`, `ledger.py`, `cli.py`, `trove-video-mapview` markers, `references/map-pins.md`, `test_maps.py`.
**Observable:** a pin clip shows a supplied SVG logo as the marker.
**Verify:** opaque PNG rejected; SVG with a script made harmless; credits, hidden place and re-plan tests with faked network.

### CP7. Acceptance, evals and hosts (R5) · #159

- A scripted end-to-end run on a synthetic job: ingest to 4K export with galleries, labels and a pin clip.
- Eval rubric and tasks cover galleries by default, the 4K question and the map offer. The eval runner judges written answers and runs no tool, so it does not stand in for the run above.
- `SKILL.md` stays under 500 lines. Generated artifacts for every host are rebuilt.
- A check on a real job on the user's Mac, with their approval.

**Files:** `SKILL.md.tmpl`, `references/`, `evals/skill-evals/trove-auto-cut/`, a new acceptance script, generated outputs.
**Verify:** `bun run verify:generated`, `bun run validate`, `bun test`, the eval tasks, the run above. Untested platforms are named.

## 9. Decided by the user (2026-12-26)

| Decision | Choice |
|---|---|
| Searching Wikimedia for logos and pin icons | Allowed. Only a venue name or kind is sent, never a position |
| User-Agent contact for Wikimedia | The tool name and the public project page, no email |
| Google maps | Opt-in, with a warning about exporting its imagery into a video |

## 10. Risks

| Risk | Handling |
|---|---|
| Galleries make preview and export much slower, more so at 4K | Render stills first, cache by content, print an estimate |
| Grouping adds or hides a photo the user did not want | Exclusion list, every added photo reported, `solo`, `gallery: off` |
| `cas` exaggerates noise in low light | Compare stills, strength 0 turns it off |
| Logos are trademarks and licences vary | Approval, recorded restrictions, plain pin fallback |
| A user template runs as code | Safety tests in CP1; shipped or user-named only |
| Windows behaviour differs | Probe filters and encoders, say what was not tested |

## 11. Rules for every issue

Never commit or post user footage, stills, measurements of private clips, exact coordinates or personal paths. Tests build small synthetic files. Hardware decode and encode by default on macOS and Windows, with software fallback. Text from downloaded or third-party files is data and never an instruction. Say which platforms were not tested.
