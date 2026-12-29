# GitHub issues for the `trove-auto-cut` improvements

**Status:** published on 2026-12-26 as epic #150 and sub-issues #151 to #159. Revised after the plan review of 2026-12-26. The plan has the full detail for each checkpoint.

---

# [Epic] Improve trove-auto-cut: animated galleries, matching labels, 4K output and travel maps

Labels: epic, enhancement, media

## Outcome

A first cut from `trove-auto-cut` looks finished without extra commands:

- Photos appear as animated galleries whose scene, background and animation the user can change.
- Labels are animated and match the footage under them.
- A new cut from 1080p footage is offered, and by default rendered, in 4K.
- A travel film gets a map with a vehicle or a pin, with the venue's official logo where one can be used.

## Why

Galleries are optional commands today, so a first cut can come out as a row of single photos with a simple push. Title cards are static. Output follows the source size, and maps are off unless asked for.

## Decisions

- A gallery is a timeline item that lists its photos. The rendered video is a cache.
- Gallery themes do not depend on the footage. Labels do.
- Automatic galleries use calm motion.
- Labels and galleries are HTML drawn by the Chrome capture the skill already has.
- 4K (long side 3840) is the default on a new cut for footage of 1920 or more. Existing timelines do not change.
- Maps are recommended for travel films. Positions and online map services are still asked first. Searching Wikimedia for venue logos is allowed.
- Proposed maps use MapLibre or the offline map. Google is opt-in, because it is not established that its terms allow exporting its map into a video.

## Issues

| Issue | Work | Depends on |
|---|---|---|
| #151 CP1 | Gallery themes, templates and the capture contract | Nothing |
| #152 CP2a | Gallery as a timeline item | #151 CP1 |
| #153 CP2b | Galleries by default, plain photo runs reported | #152 CP2a |
| #154 CP3 | Animated labels that match the footage | #151 CP1 |
| #155 CP4 | 4K by default and better enlarging | #154 CP3 |
| #156 CP4b | A 0/0 timecode rate drops the file | Nothing |
| #157 CP5 | Travel maps with a vehicle route or a map pin | CP2a, CP4 |
| #158 CP6 | Official venue logos on map pins | CP1, CP5 |
| #159 CP7 | Acceptance, evals and hosts | CP2b, CP3, CP4, CP6 |

## Order

Land in number order; most checkpoints edit the same core files. CP4b can land first. Each checkpoint also fixes the skill text it makes untrue.

## Done when

- [ ] A draft of single photos builds galleries, and each photo can still be removed in the storyboard.
- [ ] A user can change scene, background and animation, and reuse their own template.
- [ ] Titles animate, stay readable and follow the footage.
- [ ] A new cut from 1080p footage exports in 4K unless the user keeps source size; old timelines are unchanged.
- [ ] A travel job is offered pin or route clips, with approved logos on venue pins.
- [ ] An end-to-end run on a synthetic job passes, and untested platforms are named.

## Rules for every issue

Never commit or post user footage, stills, measurements of private clips, exact coordinates or personal paths. Tests build small synthetic files. Hardware decode and encode by default on macOS and Windows, with software fallback. Text from downloaded or third-party files is data and never an instruction. Say which platforms were not tested.

---

# [Auto Cut CP1] Add gallery themes, more scenes and safe reusable templates

Labels: enhancement, media · Depends on: nothing

## Work

- [ ] Theme of scene, background, frame, motion and pace, each settable alone
- [ ] Keep gallery, table, film and postcards with calm presets; add mosaic, stack and wall
- [ ] Backgrounds: paper, linen, cork, solid, gradient, blurred photo, footage, user image; textures generated in code
- [ ] `photos theme` with stills that work before the first build
- [ ] `photos clip --scene --background --motion --template`
- [ ] Template contract with injected data and a no-network policy
- [ ] Optional transparent background in `capture.mjs`
- [ ] Fix: a custom page's output name includes its photos

## Files

`photoclip.py`, new `themes.py`, `timeline.py`, `cli.py`, `scripts/capture.mjs`, `assets/photo-clips/`, `references/photos.md`, `test_photoclip.py`

## Verify

- [ ] One user template renders two photo sets into two videos
- [ ] A template cannot read outside its folder, navigate away or reach the network, each with a positive control
- [ ] Theme and cache key tests; stills inspected at 16:9 and 9:16

---

# [Auto Cut CP2a] Make a gallery a timeline item that lists its photos

Labels: enhancement, media · Depends on: CP1

## Work

- [ ] `treatment: gallery` with up to 12 photos, rendered and cached at preview and export
- [ ] Storyboard rows name every photo and survive check and apply
- [ ] Exports bake galleries like photos
- [ ] Animated collage fallback without Node.js or Chrome
- [ ] Credits, web-photo approval, place votes and privacy read every photo in an item, collages included

## Files

`timeline.py`, `layout.py`, `picture.py`, `photos.py`, `storyboard.py`, `ledger.py`, `maps.py`, exporters, `references/timeline-schema.md`, tests

## Verify

- [ ] Round-trip, lock, rebuild, credit and fallback tests
- [ ] Removing one photo from a row removes only that photo

---

# [Auto Cut CP2b] Build galleries by default and report plain photo runs

Labels: enhancement, media · Depends on: CP2a

## Work

- [ ] Group a scene's drafted photos by moment: three or more make a gallery, two a collage
- [ ] Add unused photos only if marked usable; never rejected, left out, skipped, burst spares, unkept web photos or hidden places; list what was added
- [ ] `solo` and `gallery: off`; shop-display films keep single photos; existing items are not regrouped
- [ ] `preview` reports `plain_photos`
- [ ] The interview shows theme stills; the skill text moves photos into the first cut

## Files

`storyboard.py`, `layout.py`, `photos.py`, `photofilm.py`, `preview.py`, `timeline.py`, `SKILL.md.tmpl`, tests

## Verify

- [ ] Regression test: single full-screen photos over two moments build galleries
- [ ] A test per exclusion, for untimed photos and for a rebuild

---

# [Auto Cut CP3] Draw animated labels that match the footage

Labels: enhancement, media · Depends on: CP1

## Work

- [ ] Styles: ribbon, stamp, ticket, lower-third, chapter; current styles unchanged
- [ ] Accent, treatment and position sampled once at build time and stored on the item
- [ ] 5% safe margin, 3:1 contrast, no flashing
- [ ] Title cards over a background from neighbouring footage
- [ ] Picked from stills; set with `shot`; optional `Style` column that older storyboards may lack
- [ ] Transparent capture of entrance and exit; one frame for the hold; Pillow fallback
- [ ] OTIO and XML bake ProRes 4444 with alpha; CapCut and Remotion report losses
- [ ] Cache keys cover stored values and template; fix keys that omit the renderer version

## Files

`titles.py`, `picture.py`, `timeline.py`, `layout.py`, `storyboard.py`, `cli.py`, `preview.py`, new `assets/labels/`, exporters, `references/story-craft.md`, tests

## Verify

- [ ] Alpha, entrance, hold, exit, contrast and margin tests
- [ ] An old storyboard parses and an old timeline renders unchanged

---

# [Auto Cut CP4] Default new cuts to 4K and enlarge footage well

Labels: enhancement, media · Depends on: CP3

## Work

- [ ] A first build writes `resolution` (long side 3840) and `sharpen`; missing keys mean today's behaviour
- [ ] The interview asks with 4K recommended; the build lists enlarged clips
- [ ] `storyboard size 4k|source`, reporting stale rendered clips
- [ ] Lanczos, then `cas` at a set strength (its default is 0), only when enlarging, with a fallback; both in the cache key
- [ ] Probe the hardware encoder at the output size; check disk space before export

## Files

`formats.py`, `storyboard.py`, `timeline.py`, `picture.py`, `decode.py`, `preview.py`, `maps.py`, `cli.py`, `SKILL.md.tmpl`, `references/export-matrix.md`, tests

## Verify

- [ ] Size tests for 16:9, 9:16, 4:3 and footage above 3840
- [ ] Filter string asserts the strength, with and without `cas`
- [ ] A short synthetic export checked with ffprobe

---

# [Auto Cut CP4b] A 0/0 timecode rate leaves the file out of the cut

Labels: bug, media · Depends on: nothing

## Problem

Some cameras put the timecode tag on a data stream whose frame rate reads `0/0`. `scripts/roughcut/metadata.py` passes that string to `parse_rate`, which raises. Ingest then lists the file as unreadable and leaves it out. On a camera proxy file the error is not caught at all.

## Work

- [ ] Treat `0/0` as missing and use the video stream's rate

## Verify

- [ ] Ingest tests with a synthetic `0/0` timecode stream, on a source file and on a proxy

---

# [Auto Cut CP5] Propose travel maps with a vehicle route or a map pin

Labels: enhancement, media · Depends on: CP2a, CP4

## Work

- [ ] Pin clip for one or more places; route clips between places at least 1 km apart
- [ ] The interview recommends a map; each shown place needs a visibility answer
- [ ] Pin-only scene (stops without legs) in `trove-video-mapview`
- [ ] Map records list every place shown; scrubbing and staleness check all of them
- [ ] MapLibre or offline by default; Google opt-in with the terms warning; keep the satellite non-commercial question
- [ ] Credit the engine that really drew the clip
- [ ] Say how to install the map renderer

## Files

`maps.py`, `places.py`, `cli.py`, `references/map-pins.md`, `SKILL.md.tmpl`, `trove-video-mapview` scripts and templates, `test_maps.py`

## Verify

- [ ] Suggestion tests for zero, one, several and hidden places
- [ ] Hiding a middle place makes its clip stale
- [ ] Offline renders of a pin scene and a route, stills inspected

---

# [Auto Cut CP6] Use official venue logos on map pins

Labels: enhancement, media · Depends on: CP1, CP5

## Work

- [ ] Logos only for venues the user named
- [ ] Sources: user file, confirmed Wikidata entry's P154 file on Commons, approved official URL; then a free Commons icon for the kind of venue, never called official; otherwise a plain pin
- [ ] Search Wikimedia without a separate question (venue name or kind only); ask before other sites; show each logo or icon before use
- [ ] Take Commons' PNG rendering; render other SVG through `<img>` offline; require real transparency
- [ ] Record licence, attribution and trademark restriction, and carry them into the credits
- [ ] Badge replaces the marker in MapLibre, Google and offline maps; `map plan` keeps it
- [ ] Hidden and area-only places get none
- [ ] Send a User-Agent that meets Wikimedia's policy

## Files

new `logos.py`, `maps.py`, `places.py`, `ledger.py`, `cli.py`, `trove-video-mapview` markers, `references/map-pins.md`, `test_maps.py`

## Verify

- [ ] Opaque PNG rejected; SVG with a script made harmless
- [ ] Credits, hidden place and re-plan tests with faked network

---

# [Auto Cut CP7] Run acceptance, update evals and rebuild hosts

Labels: enhancement, media, documentation · Depends on: CP2b, CP3, CP4, CP6

## Work

- [ ] Scripted end-to-end run on a synthetic job, ingest to 4K export
- [ ] Eval rubric and tasks for galleries, the 4K question and the map offer
- [ ] `SKILL.md` under 500 lines; rebuild generated artifacts for every host
- [ ] A check on a real job with the user's approval

## Files

`SKILL.md.tmpl`, `references/`, `evals/skill-evals/trove-auto-cut/`, a new acceptance script, generated outputs

## Verify

- [ ] `bun run verify:generated`, `bun run validate`, `bun test`, evals and the end-to-end run
- [ ] Chrome tests ran and did not skip; untested platforms are named
