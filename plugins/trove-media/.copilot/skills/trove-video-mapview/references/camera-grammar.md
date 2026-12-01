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
