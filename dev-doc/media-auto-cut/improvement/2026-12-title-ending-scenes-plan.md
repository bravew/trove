# Opening scenes, endings and covers

Build the film first. Only propose scenes when the current photos and videos have been measured and reviewed and a saved storyboard has no unapplied edits. Select from the actual cut and respect exclusions. Do not publish source material, infer names or invent dates, trip statistics or routes.

## Work order

The blocking contract is a main-track title with normal id, scene, text, at and frames plus an editable `bookend` object. It carries kind, theme, variant, media references, optional cover, captions, motion, sections and timing. Older titles keep their renderer. Use one deterministic scene evaluator for browser capture and editable Remotion. Media paths are resolved by the host, never by theme text. The renderer makes silent pictures. The programme mixer owns music.

Independent work after agreeing this contract includes cover art, theme design, asset preparation, soundtrack timing and editor integration. Keep timeline writes in the command layer, use storyboard revisions and serialize the final build. Use synthetic media for tests. Each checkpoint below has a separate observable result.

| Step | Implementation | Check |
| --- | --- | --- |
| 1 | `roughcut` planner, analysis and storyboard gate. Rank usable clip ranges and individual photos by relevance, clarity, diversity and placement. Explain selections. | Missing or stale reviews, excluded material and pending edits block inappropriate choices. A saved plan can be edited and is tied to its cut. |
| 2 | Cover Studio, source frames, user pictures, collages, illustrated grounds, optional approved external artwork imported locally. | Compare candidates, export clean and typeset images in landscape, portrait and square. Inspect focus and text bounds. |
| 3 | Shared frame evaluator and capture adapter. Motion, typography, highlights, printed photos, optional schematic route, title reveal. | Inspect synthetic frames, reduced motion and safe margins. Check cache invalidation and asset paths. |
| 4 | Sixteen opening themes with three variants each. | Render a catalogue using the same sources for every theme and compare shortlisted motion. |
| 5 | Twelve coordinated closing themes with three variants each. | Check 36 layouts, short durations, single-photo and video-only material. |
| 6 | Apply, replace and remove with revision history. Reconcile beat points and programme music, preserve dialogue and clip-relative overlays. Expose editable Remotion scenes. | Check cue positions, no duplicate audio, reversible edits and exported project media. |
| 7 | Package docs, regression tests and generated hosts. | Run real synthetic exports at 4K60 and fractional rates, inspect frames, check older cuts, build, validate and verify generated artifacts. Record gaps. |

## Editing decisions

Prefer a brief hook and a readable hold. For longer travel films allow a 10–15 second opening and a 6–10 second close. Shorten for short films. Match important beats where possible and keep the camera calm. Reuse a colour, image or emblem across the pair. A creator end screen is optional. A schematic route must be labelled and based on user-approved stops. Show proposed replacements before removing an existing shot. No automatic network generation or uploads.

## Design references

- [Apple Storyboards](https://www.apple.com/newsroom/2022/04/apple-introduces-new-version-of-imovie-featuring-storyboards-and-magic-movie/) informs editable shot selection independent of style.
- [YouTube retention](https://support.google.com/youtube/answer/9314415) supports introducing compelling moments early. The 30-second metric does not prescribe title length.
- [YouTube end screens](https://support.google.com/youtube/answer/6388789) specify the optional 5–20 second end-screen window and eligibility limits.
- [Art of the Title](https://www.artofthetitle.com/title/catch-me-if-you-can/) discusses hand-drawn type, stamps and colour transitions. Use original graphics.
- [Adobe safe margins](https://helpx.adobe.com/si/premiere/desktop/get-started/source-and-program-monitor-adjustments/view-safe-zones-in-the-monitors.html) and [W3C contrast](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html) guide text placement over imagery.
- [Remotion transitions](https://www.remotion.dev/docs/transitions/transitionseries) explains overlap and frame accounting.

## Verification on macOS, 2026-12-27

- The full auto-cut run on a clean snapshot used `SCENE_UHD=1` and `TROVE_ROUGHCUT_REMOTION_NODE_MODULES` pointing at a local installation. 905 tests passed, eight skipped, one warning. Seven skipped map cases passed separately in the development checkout with the map packages installed. The opt-in network listener test was left off.
- After adding `--from-plan`, 24 tests passed against the generated plugin, covering selection, saved edits, covers, audio and fractional-rate delivery. The full suite preceded that option. The scene delivery fixture runs from synthetic media through analysis, storyboard, scene comparison, apply and HEVC export. It checks exact frames, rate, size and changing decoded frames at 3840×2160 60 fps or 640×360 30000/1001 fps. Sampled the latter's opening, body and ending visually.
- 46 album and scene tests passed, including the 84 arrangements. 46 media and packaging tests passed. Build, deterministic regeneration, clean validation, eval structure, Python F checks and whitespace checks passed. Checked matching resources across four committed host packages.
- The route is a schematic drawing. Multiple music cues preserve timing but do not drive visual beat markers. Natural mode leaves the silent card without music. The main film retains its own mix. Verify listening quality and crop choices with the editor.
- No private production film was rendered. Windows, HDR colour fidelity, native Remotion at UHD60 and imports into external editors remain unverified.
