# Camera Grammar & Globe/Terrain View Switching

## 1. Distance-Adaptive View Rule (`800 km` Default)
1. **Precedence:** `--view` CLI flag > `leg.view` > `trip.view` > `"auto"`.
2. **Under `"auto"`:** `"globe"` when `leg.distanceKm > globeThresholdKm` (default `800`) **OR** `leg.mode === "plane"`; otherwise `"terrain"`.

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

## Pin scenes (`stops` without `legs`)
- **Beats:** the camera starts further back and settles over the first 70% of the scene. The first pin drops at `0.35s` and the others follow up to `0.7s` apart, in the order of `stops`. The view then holds. `trip.durationSec` sets the whole length; without it the scene is at least `3.5s`.
- **View:** the 800 km rule uses the width of the smallest circle around the pins. `--view` and `trip.view` override it.
- **Range:** chosen so that every pin and its name fit; one pin shows its town. `trip.pinRangeM` sets it by hand, in metres. On a globe the camera looks at the middle of that circle, so pins on several continents may put north away from the top. Places on opposite sides of the globe cannot share one view: `route.mjs` warns, and two scenes are needed.
- **Names:** each name keeps one side of its pin, picked from the last view so that names and pins do not cover each other.
- **Logos:** a stop with `logo` shows it on a small plate whose tail points at the place, instead of the pin (`references/setup.md`).
- **Not drawn:** the vehicle, the route panel's leg details, and pop-up city pictures (`stop.icon`). The cartoon style still draws each `landmark`.
