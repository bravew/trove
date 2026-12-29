# Transport Modes, Layered HSR Routing & 3D Vehicles

## 1. Car (`"car"`)
- **Routing:** Google Routes API v2 (`DRIVE`) → OSRM public driving route → smooth corridor fallback.
- **Vehicle:** Procedural Three.js sapphire-blue SUV; rotated car SVG when WebGL is unavailable.

## 2. High-Speed Train (`"train"`)
- **Layered HSR Routing:**
  1. Google Routes API v2 (`TRANSIT` preferring rail) when `GOOGLE_MAPS_API_KEY` is set.
  2. BRouter public OpenStreetMap rail-track router (`profile=rail`) when online without Google Transit results.
  3. Waypoint-guided smooth corridor (`buildSmoothCorridor`) offline or as final fallback.
- **Authoring Rule:** Always include major real intermediate HSR stations in `leg.waypoints` (e.g., Shin-Yokohama, Shizuoka, Nagoya for Tokyo → Kyoto) so offline/fallback geometry follows actual rail corridors.
- **Vehicle:** Procedural 7-car CR400AF-style train; rotated bullet-train SVG when WebGL is unavailable. Neighbouring cars share a joint and every joint sits on the leg's line, smoothed to about one car length so a tight bend on the map stays a gentle one for the train. The route line itself is not smoothed, so the train can cut a sharp corner slightly.

## 3. Airplane (`"plane"`)
- **Airport Coordinates (`preferAirport`):** Use actual international airport coordinates (`YYZ`, `HKG`, `PVG`, `SFO`, `NRT`, etc.) rather than city centers. When `lat`/`lng` are omitted on a stop used by a `plane` leg, `route.mjs` uses `stop.airport: { lat, lng }` when given, and otherwise geocodes "{city} international airport", then "{city} airport", then the city name. When a stop has both city `lat`/`lng` and `airport`, the pin stays on the city and the flight arc and distance use the airport.
- **Routing:** Spherical great-circle (`slerpLatLng`) properly handling antimeridian crossings (`-180° / +180°`), with parabolic altitude (`cruiseAltitudeM * sin(π * u)^0.75`).
- **Vehicle:** Procedural twin-engine widebody (royal-blue tail) that grows and lifts with altitude; rotated jet SVG when WebGL is unavailable.
- **Layover Stops:** When connecting between two `plane` legs at an intermediate airport stop without an `icon`/`iconUrl`, the plane stays visible, pauses `1.0s` showing completed distance, and smoothly rotates to the outbound heading.

## 4. Custom `.glb` Models
The skill ships no model files. To use your own aircraft, put a `.glb` in the project directory and set `"modelUrl": "/models/a350.glb"` on the plane leg (URLs resolve against the project directory). The model is scaled to fit automatically. If it fails to load, the procedural plane is used and a console warning is logged. In Google Maps 3D mode without WebGL, `modelUrl` is passed to `Model3DElement`.

Keep the license file for any third-party model next to it in your project.

## 5. Walks and other short trips
There is no walking, cycling or ferry vehicle. Do not draw a car for a walk: leave out `legs` and show the places as pins (see "Pin scenes" in [camera-grammar.md](camera-grammar.md)).
