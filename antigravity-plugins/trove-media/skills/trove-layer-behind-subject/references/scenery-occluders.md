# Rigid scenery as the occluder

Use `--backend track` when the thing in front of the layer is rigid and fixed in the world: rooftops, a skyline, a wall, a sign, a ridge. Segmentation models flicker on such edges and often merge a dark roofline into a night sky. The tracker traces the contour once on one reference frame and moves that same contour through the window. It never resegments.

## Trace the reference contour

1. Pick a reference time inside the window where the edge is sharp and unobstructed. It defaults to the middle active frame. Pass it as `--reference-time`.
2. Export that frame for tracing. For HDR sources this is a tone-mapped proxy, which is fine for geometry:
   `ffmpeg -ss <time> -i <source> -frames:v 1 -vf "scale=out_range=pc,format=gray" ref.png`
   Coordinates are upright display pixels, top left origin. If the source carries a rotation, trace on the rotated (displayed) picture.
3. Trace the occluding edge with sub-pixel vertices and close the shape around the side that should stay in front. Write JSON:
   `{"vertices": [[0, 812.5], [140.2, 790], ..., [3840, 2160], [0, 2160]], "side": "inside"}`
   `side: inside` means the polygon interior occludes the layer. `outside` inverts it. A single-channel 8- or 16-bit mask PNG at display size also works, for example one exported from a rembg or SAM preview of that frame.
4. Follow the edge closely where the layer will pass behind it; elsewhere a loose outline is enough. Antennas, cranes and thin spires need their own vertices or they will cut through the layer.
5. Trace **one depth layer**. When the camera translates, near waterfront blocks and far towers shift by different amounts and no single camera transform fits both; the run fails with a residual error. Leave farther buildings out: the layer then sits in front of them and behind the traced one.
6. The tracker samples features in a band of about a tenth of the picture height around **every** polygon edge, including the closing edges. Close the shape through rigid structure of the same depth layer, such as the facade below the roofline, or along the picture border, which contributes no edge. Never close it through water, sky, trees in wind or crowds.
7. Cover everything the layer overlaps while hidden. `rise-behind` starts letters well below their resting line, so trace down to the base of the occluding building, or they will show in front of its lower floors. When the roofline is all that matters, `--fill-below` treats everything under the traced edge, column by column, as occluder down to the frame edge. The soft top edge is kept. Use it when water, a street or a riverbank lies below the buildings and the layer must never appear there.

## Run and check

Pass `--occluder roofline.json --reference-time T`, and add `--lock-to-scene` so the layer follows the scenery as the camera moves. Lock also works with `rembg` or `sam2`; it then tracks the background around the matte. Preview first, including the reference frame (the launcher rejects a lock preview that omits it). A preview tracks through every frame between the requested ones, exactly as the full render does, so a preview that passes predicts the render's track.

The tracker writes `reference.png` (contrast-stretched reference luma) and `edge.png` (three crops along the contour) into the run's matte folder, plus `track.json` with per-frame inliers, reprojection error and the largest local offset. The result JSON and `qa/report.json` summarize it as `tracking`: the worst mean error and worst local offset against the 2 px and 4 px budgets, and the fewest inliers. A run at more than half the budget is close to failing on a longer window. Inspect the crops at 100% before the full render.

Without `--fill-below`, the compositor counts visible layer pixels below the traced edge in columns that contain occluder. It warns `layer shows below the traced occluder` with the frame numbers, and `composite.json` lists them under `spill`. A letter floating over the river under a skyline is the usual cause. Add `--fill-below`, raise the layer, or retrace the contour to the frame edge.

Per frame it detects Shi-Tomasi corners in a band around the contour, tracks them with pyramidal Lucas-Kanade seeded from the neighbouring frame, drops points that fail a forward-backward check, fits a RANSAC partial affine (or `--homography` for strong perspective), then fits small residual offsets on an 80-pixel grid along the contour. A frame fails with its number when fewer than 10 inliers remain, the reprojection error exceeds 2 px, or a local offset exceeds 4 px.

## When it fails

| Message | Likely cause | Remedy |
| --- | --- | --- |
| `frame N: scene track failed (too few reference features)` | Flat sky, fog, night noise | Move the reference time to a frame with texture along the edge; extend the polygon over textured roofs |
| `(lost forward/backward features)` or `(too few RANSAC inliers)` | A cut, heavy occlusion or motion blur at N | Split the window at the last good frame, or end it before N |
| `(residual exceeds pixel budget)` | Parallax between near and far buildings | Trace only one depth layer, try `--homography`, or shorten the window |
| `(singular camera transform)` | Degenerate fit, usually a cut | Split at N |
| include reference frame R in the scene-lock preview | Preview list misses the pivot | Add R to `--preview-frames` |

## Extra foreground with `--holdout`

`--holdout` adds foreground to whatever the backend found. The holdout is merged with the matte by maximum, so it can only add occlusion.

- A polygon JSON or mask PNG in the format above, drawn on the reference frame, follows the scene track when one exists and stays fixed otherwise. Use it for a spire, crane or antenna the contour missed.
- A folder of upright 8- or 16-bit grayscale PNGs at display size, one per **absolute output frame** named `000390.png`, covers anything that moves on its own. Every active frame must have a file. A missing or wrong-sized frame stops the run with its number.

Moving objects that cross in front of the scenery (birds, boats, people) are not part of the track matte. For one of them to stay in front as well, supply its per-frame masks as a holdout folder, or render a second pass with another occluder.
