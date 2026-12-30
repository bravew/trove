# Camera Grammar & Globe/Terrain View Switching

## 1. Distance-Adaptive View Rule (`800 km` Default)
1. **Precedence:** `--view` CLI flag > `leg.view` > `trip.view` > `"auto"`.
2. **Under `"auto"`:** `"globe"` when `leg.distanceKm > globeThresholdKm` (default `800`) **OR** `leg.mode === "plane"`; otherwise `"terrain"`. A `ship` leg is always `"terrain"` under `"auto"`.
3. **Tilt:** terrain legs look down at `45°` from vertical (`trip.tilt` or `leg.tilt`, `0`–`67`).
4. **Voyage camera (`"camera": "voyage"`, the default for ships):** one still, north-up view fitted around every voyage leg, clear of the title and port names.

## 2. Map Styles (`mapStyle`) & 3-Tier Engine
- **`3d-terrain` *(default)*:** Google `Map3DElement` (`HYBRID`) when `GOOGLE_MAPS_API_KEY` is set; MapLibre GL v5 + AWS Terrarium 3D DEM when online without a key; Canvas2D when `--offline`.
- **`classic-terrain`:** Google 2D `google.maps.Map` (`terrain`) for `"terrain"` legs crossfading with `Map3DElement` (`HYBRID`) for `"globe"` legs.
- **`satellite`:** Clean aerial/3D imagery without map labels.

## 3. Establish → Chase → Layover / Hub Pause → Outro Overview
1. **Establish (`intro`):** Tightly zoomed on the origin stop (`cameraForLeg(leg0, 0)`). Vehicle and initial trace line remain hidden (`legProgress <= 1e-4`, zero trace stub). If the origin stop defines `icon` / `iconUrl`, its illustration pops in (`0.55s`), holds (`1.0s`), and dissolves (`0.55s`) into the city pill.
2. **Chase (`travel`):** Smoothly tracks the moving vehicle along each leg; prior completed legs stay dimmed at `0.48` opacity while the active leg renders at `1.0`. The active leg's completed distance pill reveals cleanly near arrival.
3. **Transition (`transition`):**
   - **Illustrated stop (`stop.icon` / `stop.iconUrl`):** Vehicle fades out while the city illustration pops (`0.55s`), pauses (`1.0s`), and dissolves (`0.55s`), then the camera blends into the next leg.
   - **Same-mode layover stop (no `icon`):** Keeps the vehicle visible on screen (`hideVehicle: false`), pauses `1.0s` at the layover airport with the completed leg's distance badge visible (`finishBadgeOpacity: 1`), then smoothly rotates vehicle heading into the next leg via shortest-angle interpolation (`interpolateAngleDeg`) while fading out the badge and blending camera pose.
4. **Outro Overview (`outro`):**
   - **Final sticker reveal (when final stop has `icon`):** Pops in at `outroPopupScale` (default `1.0`) and holds for `outroPauseSec` (default `1.0s`). By default, the camera shifts north so the destination anchor sits **15% lower** (`outroPopupDownFraction: 0.15`), giving tall city illustrations clean top headroom (overridable via `outroPopupDownFraction` or explicit `outroPopupCameraLatOffset`), before dissolving into the pull-back.
   - **Full-route pull-back (`outroCamera`):** Smoothly zooms out over `min(pullDur, 1.85s)` to either `route.bounds.center` at `route.fullRouteRangeM` or an explicit `outroCamera: { center: { lat, lng }, rangeM, tilt, heading }` (for example a North Pole framing at `lat: 80, heading: -38` so trans-polar arcs sit cleanly above bottom FIDS dashboards). Holds cleanly for the remainder of `outroDurationSec` and fades in `outroSummary` (`outroSummaryOpacity`, `outroSummaryElapsed`).

## Low drive camera (`"camera": "chase"`)
The default overview camera looks north at a `45°` tilt, which flattens mountains. For scenic drives, set `"camera": "chase"` on the trip (every car leg) or on one leg; `"camera": "overview"` turns it off for a leg.
- **Low:** tilt `64°` to `68°`, range set by the ground covered per second of film (`6`–`25 km`).
- **Gradual turns:** the view runs along the drive's overall direction and follows its bends by at most `30°` either side.
- **Between drives:** where the view must swing to the next drive, the stop (and a pull-back outro) lasts longer: about `1 s` per `50°`.
- **Line of sight:** where a mountain would hide the road, the camera looks down more steeply, easing in and out, never below `35°` tilt.
- **Terrain:** `route.mjs` reads public Terrain Tiles on AWS (no key; tile numbers only) for any 3D engine. Credit them (`references/credits.md`).
- **Limits:** car legs in terrain view only. `--offline`, the cartoon style and `classic-terrain` keep the overview camera, with a warning. On MapLibre, relief is drawn at true height, not `1.5×`.
- **Seeing the relief:** on MapLibre use `--style satellite` or `dark`; the default `3d-terrain` colours are flat and unshaded, so a low view shows little.
- **Render time:** on Google every chase frame waits for new tiles, so renders take longer.
- **Fit:** give a drive at least `5s`. Over about `100 km` the camera rushes; split the leg or keep the overview.

## Pin scenes (`stops` without `legs`)
- **Beats:** the camera starts further back and settles over the first 70% of the scene. The first pin drops at `0.35s` and the others follow up to `0.7s` apart, in the order of `stops`. The view then holds. `trip.durationSec` sets the whole length; without it the scene is at least `3.5s`.
- **View:** the 800 km rule uses the width of the smallest circle around the pins. `--view` and `trip.view` override it.
- **Range:** chosen so that every pin and its name fit; one pin shows its town. `trip.pinRangeM` sets it by hand, in metres. On a globe the camera looks at the middle of that circle, so pins on several continents may put north away from the top. Places on opposite sides of the globe cannot share one view: `route.mjs` warns, and two scenes are needed.
- **Names:** each name keeps one side of its pin, picked from the last view so that names and pins do not cover each other.
- **Logos:** a stop with `logo` shows it on a small plate whose tail points at the place, instead of the pin (`references/setup.md`).
- **Not drawn:** the vehicle, the route panel's leg details, and pop-up city pictures (`stop.icon`). The cartoon style still draws each `landmark`.
