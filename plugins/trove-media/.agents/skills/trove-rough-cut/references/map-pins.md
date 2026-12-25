# Map pins and map clips

Map pins are **off** until the user says yes. Turning them on shows where
each scene was filmed and lets a rendered map clip sit between two scenes.
Turning them off again takes the pins and map clips out of the storyboard
without losing any reading.

## Turn pins on or off

Ask once, in the same message as the other questions:

> The files carry positions for these stops. Do you want map pins in the
> storyboard? They can be exact, shown as a rough area, or hidden. Nothing is
> shown or sent anywhere until you say yes.

When the footage carries no position but the film visits several places, offer a
map all the same, with the places you confirmed from signs and speech:

> The film goes from the harbour to the market town by train. Shall I show that
> on a map?
> A. True map with 3D hills (recommended): the train follows the real railway.
>    Free, no key. The stops go to open map services (OpenFreeMap, OSRM, BRouter).
> B. Real Google Maps in 3D: sends the stops to Google, needs a key, and keeps
>    Google's logo on screen.
> C. Cartoon map: a drawing made on this computer, with a small picture at each
>    stop. Places are not where they really are.
> D. Plain globe and relief, drawn on this computer.
> E. No map.

Recommend the true map when viewers should learn where the film went. Offer the
cartoon as decoration, and say that it is not accurate. Name the legs, and say what
each choice sends out. One map for each real change of place is enough.

If the user says "just do it", map pins stay off: that shortcut never shows
exact locations.

```sh
... pins list --job JOB          # what is known; nothing is written
... pins on --job JOB            # show pins in the storyboard
... pins off --job JOB           # hide pins and take map clips out of the cut
... pins set p001 --visibility area --job JOB
... pins set p004 --name "The flat" --lat 45.47 --lng -73.74 --job JOB
... pins set p002 --airport 45.4705,-73.7408 --job JOB
... pins hide p004 --job JOB
... pins add --name "Old Harbour" --local-name "老港口" --lat 45.47 --lng -73.74 \
      --landmark bridge --scenes sc002 sc003 --job JOB
```

`pins add` makes a stop for footage without GPS. Take the position from public
information about a place you confirmed, never from a guess, and never look up a
home or hotel. `--scenes` says which scenes were filmed there. Its confidence is
`medium` because nobody measured it. Adding a stop does not turn pins on.

`pins on` sets `features.map_pins` in `timeline.json`, fills in a scene's
`place` from its media when it has none, and writes the `## Stops` list and
`Place:` lines in `storyboard.md`. `pins off` keeps every reading in
`places.json` and `media.json`, sets `features.map_pins` to false, and moves
any map item to Left out with the reason "Map pins turned off".

A stop set by the user wins over every reading. `pins set --lat/--lng`
clears the old accuracy, altitude, heading and fix time, marks the pin
`edited_by_user` and keeps it when `ingest` runs again.

## Where a reading comes from

Each stop keeps the best real reading among its files, never an average:

1. a position set by the user;
2. a photo GPS fix or camera track (`exif.gps`, `camera.gps.track`);
3. a phone video tag (`container.location`);
4. an estimate from another device (`paired-phone`).

Within the same rank the tighter accuracy and higher confidence win, then the
photo and the earlier file. An estimate is marked `estimated: true` and its
origin reads "estimated from another device"; it is still shown, never
blended with a real fix.

## Visibility

Every stop has a visibility: `exact`, `area` or `hidden`. Ask about the
first and last stop of each day, because those are usually home or a hotel.

| Visibility | What the storyboard, `trip.json`, exports and command output show |
|---|---|
| `exact` | Full coordinates from the reading, with accuracy, altitude, heading, fix time and origin |
| `area` | Coordinates rounded to 2 decimal places (about 1.1 km) and "shown as an area" |
| `hidden` | No name and no position: "Hidden stop", and the pin is left out of `trip.json` and map clips |

- An `area` stop sends only the rounded position to `trip.json`. The exact
  reading stays in `places.json` and is never printed or written to a map,
  storyboard, export or command result.
- A `hidden` stop sends nothing: it is not suggested as a map break, cannot
  be planned or placed, and its name and position are redacted from command
  output and the storyboard, even when pins are off.
- A stop within 250 m of a hidden or area stop takes the stricter visibility
  (hidden wins over area, area over exact), so a neighbouring pin cannot
  reveal a hidden one.
- Changing a pin's position, visibility or airport removes the old map
  project files (`trip.json`, `route.json`, rendered videos) and moves any
  map clip made from the old position to Left out. Earlier storyboard
  revisions are kept as history and are not rewritten.

## Map clips between scenes

`map plan` looks at each scene break. It suggests a clip only when both
scenes have a visible pin and the public positions are at least 1 km apart.
There is at most one map clip per scene break.

Pocket and action cameras often record no position. When the scene before the
break has no place, the leg starts at the last scene that has one, and `note`
names the scenes in between. Ask whether the trip went straight there, or have
the user write a `Place:` for those scenes in the storyboard.

```sh
... map plan --job JOB
... map plan --from-place p001 --to-place p002 --mode car --job JOB
... map place --clip JOB/maps/p001-p002-car/map.mp4 --job JOB
... map credits --job JOB
```

A scene on the way often has no place of its own, such as the train ride. The
map comes before the arrival by default. `--scene sc003` puts it before that
scene instead; `may_go_before` in the listing names the choices.

`--seconds N` sets the length of the clip. A cartoon map lasts 6.5 seconds
without it. A map shorter than 3 seconds cannot be read and is refused.

Travel modes:

- The renderer animates only **car**, **train** and **plane**.
- A walking, cycling, ferry, bus or boat leg is left out with
  `excluded: true`. Ask the user whether to draw it as a car, train or
  plane, or leave it out. Never pass a missing mode: the renderer treats a
  missing mode as a car.
- For a flight, put the airport in the stop's `airport` field with
  `pins set pXXX --airport LAT,LNG`. The flight starts and ends at those
  airports while the scene pin stays at the stop's own position.

## The true map

`--engine maplibre` draws OpenStreetMap data over real terrain. The car follows
roads and the train follows the railway, both as 3D models with a camera that
travels with them. It renders at 4K when the film is larger than 1080p.

**Check the line.** The router picks the shortest railway, which may not be the
one the train used. Compare it with stations seen in the footage. To correct it,
add towns the train passed to `trip.json` and run the printed commands again. A
later `map plan` keeps them:

```json
"legs": [{ "from": "p001", "to": "p002", "mode": "train",
           "waypoints": [{ "lat": 45.61, "lng": -73.12 }] }]
```

The clip has no panel with the route and distance, because the film has its own
titles. Set `"hud": true` in `trip.json` to show it.

Waypoints are sent to the routing service like the stops, so never put a hidden
place there. Put the map credits from `map credits` in the video description,
because this map shows none on screen. For a Google map, see the
`trove-video-mapview` skill; its key stays in the system keychain.

## The cartoon map

`--style cartoon` draws a picture, not an accurate map. It has trees, clouds, name ribbons and
bouncing pins. It uses no key and no network, and renders at 4K when the film is
larger than 1080p. Set the drawing with `pins set p001 --landmark food`. The
choices are city, house, gate, pagoda, museum, tower, bridge, station, airport,
food, tea, shopping, panda, mountain, beach, park and lights. `--local-name`
adds a second line in the local language.

A well-known river helps people find the place. Add it to `trip.json` after
`map plan` and run the printed commands; a later `map plan` keeps it:

```json
"cartoon": { "rivers": [{ "points": [[45.6, -73.9], [45.4, -73.6], [45.3, -73.2]] }] }
```

Start and end the river outside the picture.

## Offline first; online needs a yes

The default engine is **offline**: it draws its own globe and relief with
no network. `--engine maplibre` or `--engine google` sends stop names and
positions to outside services. Before any online render:

1. Tell the user which stops would be sent and to which service.
2. Offer the offline map.
3. Run it only after they agree, passing `--online-approved`.

Without `--online-approved`, `map plan` stops with that explanation and
writes nothing. `--style satellite` uses EOxCloudless imagery under
CC BY-NC-SA 4.0: warn the user it is for non-commercial use only.

`map plan` writes `JOB/maps/<from>-<to>-<mode>/trip.json` and `plan.json`
and prints the renderer commands to run in order:

```sh
node <trove-video-mapview>/scripts/route.mjs --trip .../trip.json --out ... --offline   # or --engine maplibre
node <trove-video-mapview>/scripts/render.mjs --dir ... --engine offline --res 1080p --out .../map.mp4
node <trove-video-mapview>/scripts/qa.mjs --dir ... --video .../map.mp4 --engine offline --res 1080p --out .../qa
```

Open `qa/contact-sheet.png` before placing the clip. `map place` checks that
the clip is not older than `trip.json`, that the trip still matches the pins
and that no hidden stop is in it. It copies the clip to the project folder,
adds a normal media entry (`origin: "map"`, path `@job/maps/.../map.mp4`) and
inserts a `map` item at the start of the destination scene. Approve, trim,
move or remove it through the storyboard like any other item.

Map clips are rendered silent, so the music carries them. If you render one with
its own sound, it plays quietly under the music. `shot ID --sound lead` turns the
music off for it.

If a pin used by a map clip later changes, `check`, `preview` and `export`
refuse the stale clip until it is rendered and placed again.

## Credits

`map credits` and `map plan` return rows `(kind, text, source)`;
`maps.credit_rows(job)` returns the same rows as tuples for the cut's
`credits.md`. Rows cover:

- the map engine and style (offline renderer or cartoon illustration; OpenStreetMap/OpenMapTiles
  for MapLibre; Google terms; EOxCloudless CC BY-NC-SA 4.0 with the
  non-commercial warning);
- routing data (OpenStreetMap contributors, ODbL);
- the bundled car and plane sounds (CC BY 4.0) and train sound (CC0), for a clip that has sound;
- place names from GeoNames cities500 (CC BY 4.0) when names came from it.

## Location tags in finished files

Preview segments and mp4 exports strip container metadata, so a finished
`.mp4` carries no location tag from the source files, including the
QuickTime `com.apple.quicktime.location.ISO6709`, `©xyz` and `location`
forms. The original files in the footage folder are never changed.

## Files in JOB

| Path | Holds |
|---|---|
| `places.json` | Stops, readings, visibility, airports |
| `maps/<from>-<to>-<mode>/` | `trip.json`, `plan.json`, renderer output and `qa/` |
| `media.json` | One entry per placed map clip, with `origin: "map"` |
| `timeline.json` | One `map` item per placed clip, at the start of its scene |
