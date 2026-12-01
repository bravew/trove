# Camera Grammar & Globe/Terrain View Switching

## 1. Distance-Adaptive View Rule (`800 km` Default)
1. **Precedence:** `--view` CLI flag > `leg.view` > `trip.view` > `"auto"`.
2. **Under `"auto"`:** `"globe"` when `leg.distanceKm > globeThresholdKm` (default `800`) **OR** `leg.mode === "plane"`; otherwise `"terrain"`.

## 2. Map Styles (`mapStyle`) & 3-Tier Engine
- **`3d-terrain` *(default)*:** Google `Map3DElement` (`HYBRID`) when `GOOGLE_MAPS_API_KEY` is set; MapLibre GL v5 + AWS Terrarium 3D DEM when online without a key; Canvas2D when `--offline`.
- **`classic-terrain`:** Google 2D `google.maps.Map` (`terrain`) for `"terrain"` legs crossfading with `Map3DElement` (`HYBRID`) for `"globe"` legs.
- **`satellite`:** Clean aerial/3D imagery without map labels.

## 3. Establish → Chase → Hub Pause → Full-Route Pull-Back
1. **Establish (`intro`):** Tightly zoomed on the origin stop (`0.65×` endpoint range), easing into Leg 1.
2. **Chase (`travel`):** Tracks the moving vehicle smoothly along each leg; prior completed legs remain visible at `0.48` opacity while the active leg glows at `1.0`.
3. **Hub Pause (`transition`):** Holds the first 40% of the transition segment over the arrival stop with a pulsing hub ring, then smoothly blends camera pose into the next leg over the remaining 60%.
4. **Full-Route Pull-Back (`outro`):** Smoothly zooms out to `route.bounds.center` at `route.fullRouteRangeM` so the entire multi-leg journey is framed cleanly.
