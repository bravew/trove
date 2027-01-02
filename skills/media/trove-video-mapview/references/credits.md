# Credits for Rendered Videos

MapLibre and offline renders carry no on-screen attribution, and the default sound track uses Creative Commons recordings. Write the lines that apply to `PROJECT/CREDITS.txt` and tell the user to place them in the video description or end credits.

## 1. Map data and imagery

| Used when | Credit line | License |
|---|---|---|
| `--engine google` | Keep Google's on-screen logo and attribution visible. Do not crop, cover, or blur them. | Google Maps Platform Terms |
| `--engine maplibre`, any style | `Map data © OpenStreetMap contributors (openstreetmap.org/copyright). Map tiles: OpenFreeMap © OpenMapTiles.` | ODbL 1.0 |
| `--engine maplibre` (3D elevation and relief), or `"camera": "chase"` with any engine | `Terrain: Terrain Tiles by Mapzen on AWS Open Data; sources: github.com/tilezen/joerd/blob/master/docs/attribution.md` | Per-source, attribution required |
| `--style satellite` | `EOxCloudless https://cloudless.eox.at by EOX IT Services GmbH (Contains modified Copernicus Sentinel data 2024)` | CC BY-NC-SA 4.0 |
| `--style cartoon` with town names (`cartoon.geo` in `route.json`) | `Town names © GeoNames (geonames.org), CC BY 4.0`. Natural Earth water and borders are public domain. Say "Map is an illustration, not to scale" where distances matter. | CC BY 4.0; art drawn by this skill (MIT) |
| Cartoon weather looked up by date (`source: "open-meteo"` in `route.json`) | `Weather data by Open-Meteo.com (CC BY 4.0)`. The free service is for non-commercial use. | CC BY 4.0 |
| Routes from OSRM, BRouter, or Nominatim | `Routing and geocoding data © OpenStreetMap contributors` | ODbL 1.0 |

**Satellite is non-commercial.** EOX licenses Sentinel-2 cloudless under CC BY-NC-SA 4.0; commercial use needs an EOX commercial license (checked 2026-12-01 at cloudless.eox.at/documentation/license). Before using `--style satellite`, ask whether the video is commercial (sponsored, monetized, or for a business). If it is, use `--style 3d-terrain`, `--style dark`, or Google instead.

## 2. Bundled sounds (`assets/sfx/`)

Only needed when `sfx.mjs` ran without `--synth-only` and the sound is in the final video.

| File | Used for | Credit line | License |
|---|---|---|---|
| `plane-flyby.ogg` | `plane` legs | `"Airplane, Boeing, Flyby, Right to Left, A" by InspectorJ (www.jshaw.co.uk), CC BY 4.0, via Wikimedia Commons` | CC BY 4.0 |
| `car-driving.ogg` | `car` legs | `"SB-I-55-Stevenson@68MPH" by Illinois_Roadbuff, CC BY 4.0, via Wikimedia Commons` | CC BY 4.0 |
| `train-cruise.ogg` | `train` legs | Optional: `"Northern Trains 323239" by TheFrog001, CC0` | CC0 1.0 |
| `ship-cruise.ogg` | `ship` legs | `"LS_34803-2_FR_ShipCruising" by kevp888, CC BY 4.0, via Freesound` | CC BY 4.0 |
| `board-show.ogg`, `board-hide.ogg` | landmark stickers | none | CC0 1.0 |

Files passed with `--flyby`, `--train`, `--car`, `--ship`, `--chime`, `--board-show`, or `--board-hide` replace the bundled ones; credit them under their own licenses instead. `--synth-only` needs no audio credit.
