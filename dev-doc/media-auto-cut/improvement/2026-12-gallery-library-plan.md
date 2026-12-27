# Gallery library and motion, 2026-12-27

Approved follow-up on PR #160. Deliver on its existing branch. Preserve existing projects and individual photo edits. Use no external assets or runtime network calls.

## Evidence and design

`themes.py` has seven presets including classic, `stage.html` has seven scene functions, and `_theme_stills` produces separate strips. `_film` already samples rational timestamps. The limitation is choreography and selection, not a missing 60 fps flag. `export_remotion.py` currently bakes galleries. Keep the existing Chrome capture for MP4 and give both it and Remotion the same deterministic scene evaluator. Do not run React for every MP4.

- [Apple Photos](https://support.apple.com/guide/photos/create-slideshows-phtae8c6d40/mac): preview, theme, order and duration are separate decisions. Compare designs using identical photos. Changing the theme must not change the cut length.
- [Flickr](https://code.flickr.net/2015/03/24/much-photos/) and [React Photo Album](https://react-photo-album.com/documentation): allocate geometry from intrinsic ratios, not arbitrary square crops. A film cannot scroll: balance the last row and fit both dimensions.
- [Official Polaroid example](https://github.com/remotion-dev/remotion/blob/b6891efa79254b1f1fda7a2a93f32dd6d00ded14/packages/docs/elements/storytelling/polaroid-pictures/polaroid-pictures.tsx): separate card transforms and scale interpolation. Avoid its moving parent and literal frame offsets. [Car slideshow](https://github.com/remotion-dev/remotion/blob/b6891efa79254b1f1fda7a2a93f32dd6d00ded14/packages/player-example/src/CarSlideshowNew.tsx) illustrates frame-based position, not the desired full-screen sweep. [GitHub Unwrapped](https://github.com/remotion-dev/github-unwrapped/blob/main/remotion/Main.tsx) composes independently timed scenes. Reference only, no copied template or assets.
- [Timing](https://www.remotion.dev/docs/multiple-fps), [determinism](https://www.remotion.dev/docs/flickering), [transition overlap](https://www.remotion.dev/docs/transitions/transitionseries): sample local elapsed seconds independently, wait for images, preserve timeline handles, never subtract a transition twice. Target the bundled 4.0.551 API, not unreleased examples.
- [WebKit](https://webkit.org/blog/7551/responsive-design-for-motion/) and [W3C](https://www.w3.org/WAI/WCAG21/Understanding/animation-from-interactions.html) describe motion triggers in UI. These are design precedents, not medical limits for video. One moving subject, fixed surroundings, no overshoot or zooming background. Use a crossfade if the change is extreme. Reduced motion never moves the pictures. Proposed timing is subject to visual checks.

## Execution order

The manifest is the blocker. Geometry and timing tests can run independently. Both renderers consume the same module; serialize edits to that module and to the CLI. Catalogue and Remotion share photo preparation; build generated copies only after source changes. Seven independently testable steps:

1. **Contract**: versioned opt-in in `features.gallery` for new builds and explicit curated choices. Preserve old themes, explicit layouts and custom pages. Test settings validation and legacy rendering.
2. **Motion**: pure local-time poses for assemble, hero-first, detail-each and reduced motion. Allow at least 1.6 s to study an image, about 1.2 s to settle and 1.5 s for the group when time permits. Shorten the list of featured pictures, not the holds. Test endpoints, monotonicity and seeks.
3. **Layouts**: ratio-preserving grids, asymmetric hero spreads and alternating rows or columns. Test 16:9, 9:16 and square, mixed portrait and landscape, 1–12 images, gaps and margins.
4. **Art direction**: Editorial, Museum, Minimal, Mosaic, Album, Linen, Polaroid, Scrapbook, Atlas, Postmark, Field Notes, Contact Print, Cinema, Lightbox, Washi and Noir. Three compositions, two backgrounds and at least two compatible motions each. Inspect real browser frames. Keep classic and cork outside the catalogue.
5. **Selection**: `photos theme --catalog`, `--theme NAME --variants`, `--compare NAME NAME`. Compare the same photos and aspect; generate only requested previews, never edit the timeline in preview mode. Inspect sheets and a short comparison.
6. **Remotion**: render supported scenes from editable local images and the same plan, with baked fallback for unsupported features. Check asset refresh, sequencing and type compatibility. No change to MP4 install requirements.
7. **Acceptance**: run deterministic 30/60 and fractional-rate comparisons, real 4K60 sampling with frame counts and movement checks, Python regressions, bundle build, freshness, validation and targeted host tests. Record checks and gaps before pushing to #160. No user media or new model evaluations.

## Verification on macOS

- Five Bun motion and layout tests passed, including 252 frame-shape, layout and count combinations. The first contact sheet exposed a 200 px row beside a large portrait at 1080p. Its regression test failed before sharing spare height across rows and passed afterward.
- Inspected the 16-design sheet, six Album variants, reduced-motion strip and four moments in a three-way 60 fps comparison. All photos were synthetic.
- Run `ALBUM_UHD=1` with `test_album_delivery.py` for the UHD check. FFprobe counted 330 frames at 3840×2160 and 60/1 fps, and 330 at 960×540 and 60000/1001 fps. The measured edge moved on every decoded frame from 2.4 to 3.0 seconds. This checks one move, not every theme or the playback speed of a device.
- Build, generated freshness, clean validation, eval structure, installed-copy gallery checks and 81 host and packaging tests passed. No new model evaluation. Windows, HDR and private footage were not tested.
- Python suite: 860 passed, three skipped and one existing Pillow warning. Two skips required Remotion. All 31 Remotion export tests passed separately with the pinned installation. The opt-in network isolation test remains unrun.
- Compared 24 pairs of synthetic 1080p frames across six themes at 60 fps. Mean absolute RGB differences ranged from 0.78 to 1.44 on a 0–255 scale. Native Remotion was not tested at UHD, portrait or fractional rates. Refresh preserves project code, so export to a fresh folder for the latest renderer.
