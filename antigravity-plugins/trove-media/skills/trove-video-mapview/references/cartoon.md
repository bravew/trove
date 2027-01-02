# Cartoon map (`--style cartoon`)

## Geography

`route.mjs` draws coast, lakes, rivers, country and province borders, terrain, named peaks and town
names from public files, clipped to the area the camera can show.

- The first run downloads whole files (about 60 MB) into `~/.cache/travelmap/`, so no place in the
  trip is sent anywhere. Later runs need no network.
- Water, borders and terrain: Natural Earth (public domain), pinned by release and hash.
- Town names: GeoNames `cities5000`, towns of 10,000 people or more (credit it, see `credits.md`).
- Without the files or a network, `route.mjs` warns and the map has no water, borders or towns.
- `"cartoon": { "geography": false }` leaves them out. `TRAVELMAP_GEODATA_DIR` reads the files from
  a folder instead and downloads nothing.
- The data suits trips of tens of kilometres and more. A walk across one town shows little of it.

Add a river the data lacks with `"cartoon": { "rivers": [{ "points": [[lat, lng], ...] }] }`. An end
that reaches no water or frame edge tapers to nothing.

Names stay level and in one place for the whole film: at most 8 towns and 4 borders. A trip over
600 km names countries only, and a flight does not light up the towns under it.

## Terrain

Each region is tinted and filled with drawings of what it is: mountains, snow peaks, plateaus,
deserts, plains, basins, wetlands and tundra. A few well-known summits (Fuji, Everest, Mont Blanc
and others) stand where they are. Up to three regions are named, on English maps only.

Natural Earth has no ranges for Japan, so `EXTRA_REGIONS` in `scripts/lib/basemap.mjs` outlines them
roughly by hand. Treat every shape as an illustration, not a survey.

## The line

No road or rail is looked up: the line passes through the stops and `waypoints` only, with corners
rounded. Where it follows a shore or a river, add waypoints on land or it will cut across the water.

## City icons

- Built in: Toronto (CN Tower, Rogers Centre) and London, Ontario (One London Place, St. Peter's
  Basilica, Middlesex County Courthouse).
- `stop.landmarks` picks one to four drawings: `cn-tower`, `rogers-centre`, `one-london-place`,
  `st-peters`, `courthouse`, `downtown`, `towers-tall`, `towers-low`.
- `stop.icon` draws `PROJECT/city-icons/{icon}.png` instead. `stop.popupScale` (0.5 to 2.5) enlarges
  it. Art styles do not repaint it, so draw it in the style you want.

Change the art in `scripts/tools/build-cartoon-art.py` and run it to rewrite
`assets/templates/cartoon/`.

## Weather

A trip with a `date` (`YYYY-MM-DD`, on the trip or a stop) gets that day's weather: sun, clouds,
rain, snow, fog, lightning, snowy ground and a card with the temperature. The picture changes from
a leg's first stop to its last as the vehicle travels.

- The data is one summary per day from Open-Meteo, so it is not the weather at the hour you left.
- `route.mjs` sends each dated stop's position, rounded to about 10 km, and the date. Nothing else.
- Open-Meteo's free service is for **non-commercial use** only. For a commercial video, ask the user
  to write the weather into the trip, or leave it out. Credit it (see `credits.md`).
- Dates more than two weeks ahead have no forecast. A failed lookup warns and draws no weather.
- `"weather": false` turns it off. To choose it yourself, on the trip or a stop:
  `"weather": "snow"` or `{ "condition": "rain", "tempC": 8, "strength": 0.5 }`. Conditions:
  `clear`, `partly`, `cloudy`, `fog`, `drizzle`, `rain`, `storm`, `snow`, `sleet`.

## Vehicles

A `train` leg is high-speed unless it has `"vehicle": "classic"` (a toy engine with coaches). A
`ship` leg is a cruise ship unless it has `"vehicle": "boat"`.

Planes, ships and boats are drawn from above and turn with the line. Each casts a shadow of its own
shape, which falls further from a plane as it climbs. A ship leaves a wake and rolls slightly.

## Graphic styles

`"cartoon": { "artStyle": "anime" }` in the trip, or `route.mjs --art anime`.

| Style | Map | Names | Pins |
| --- | --- | --- | --- |
| `storybook` (default) | The drawings as they are | Rounded cards | Teardrops |
| `anime` | Saturated colour, navy line work, glints on the water | Slanted banners | Glossy orbs |
| `watercolor` | Soft muted washes on paper grain | Paint washes, brush lettering | Paint dabs |
| `vintage` | A sepia printed map with a compass and ruled margin | Ribbons, serif capitals | Flags |
| `pixel` | Blocky pixel art | Stepped blocks, monospace capitals | Pixel markers |

The title and weather cards take the same shape and fonts as the names. Fonts are the ones installed
on the rendering machine, with fallbacks, so bring a font file when the look must match elsewhere.

Vehicles take the style too: anime cel shading and speed lines, watercolor bleed, vintage hatching,
pixel blocks.

To add one, give it a colour rule, a finish and a vehicle treatment in `assets/templates/cartoon-styles.js` and list it in
`ART_STYLES` (`scripts/lib/view-selector.mjs`).

## Custom themes

`cartoon.theme` changes any part of a style. Write it inline, or give the path of a JSON file
relative to `trip.json` so several trips can share it. Every key is optional.

```json
{
  "extends": "storybook",
  "colors": {
    "ink": "#1F2A44", "paper": "#FFF1D6", "text": "#1F2A44", "accent": "#E4572E",
    "land": "#F3D9A4", "sea": "#2E6F8E", "foliage": "#2F7D6D",
    "routes": ["#E4572E", "#17A398"]
  },
  "fonts": { "title": "'Trip Chalk', sans-serif", "label": "'Trip Chalk', sans-serif" },
  "fontFiles": [{ "family": "Trip Chalk", "file": "chalk.ttf" }],
  "label": "banner",
  "pin": "flag",
  "town": "block",
  "caps": true
}
```

| Key | Values |
| --- | --- |
| `extends` | The art style to start from |
| `colors` | `#rrggbb`: `ink`, `paper`, `text`, `subtext`, `accent`, `lit`, `land`, `landLight`, `landDark`, `coast`, `sea`, `shore`, `border`, `desert`, `plateau`, `mountains`, `plain`, `wetland`, `tundra`, `foliage`, and `routes` (a list) |
| `fonts` | `title` and `label` font family lists |
| `fontFiles` | `.ttf`, `.otf`, `.woff` or `.woff2` files kept in the output folder's `fonts/` |
| `label` | `card`, `banner`, `wash`, `ribbon`, `block` |
| `pin` | `drop`, `orb`, `dab`, `flag`, `block` |
| `town` | `pill`, `outline`, `script`, `serif`, `block` |
| `caps` | `true` or `false` |

Colours you give are drawn exactly. The art style still adds its finish (grain, wash, pixels) over
the map.

Before writing a theme:

- Take two or three colours from the destination, and keep land and sea clearly apart.
- Keep `text` dark on a light `paper`, or the reverse. Do not tell two things apart by red and
  green alone.
- Use one or two typefaces. Check that local-script names still show in the chosen font.
- Copy only font files whose licence allows it.
