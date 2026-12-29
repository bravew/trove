# Auto-cut verification, 2026-12-26

[Plan](2026-12-auto-cut-improvement-plan.md) · [Epic #150](https://github.com/bravew/trove/issues/150)

## What the master showed

`tests/python/trove-auto-cut/test_end_to_end.py` used two synthetic 1080p clips with position tags, five photos and a supplied SVG. It ran ingest, analysis, storyboard build, label selection, offline map rendering and placement, preview, check and MP4 export. No size or photo command ran. The test checked the exported pixels for gallery motion, the title entrance and the logo marker. It also checked that credits existed, location tags were absent and the source files were byte-for-byte unchanged.

The inspected master ran for 19 seconds at 3840 × 2160, 30 fps, H.264 with AAC. Sampled frames showed five photos arriving on one page, a readable title and the venue badge. The offline map looked nearly empty. Four zoom tests confirmed that its rough coastline can put a harbour in the water. A regression test now requires a warning for nearby places. Recommend MapLibre with permission for geography, or the cartoon for decoration.

## Checks on macOS

- `bun test tests` in a clean copy: 586 passed, 1 skipped, 0 failed across 45 files. This snapshot predates the final logo approval fix, fixture import cleanup and rubric refinement. It did not include the two new Markdown eval tasks. The final checks below cover those changes.

- Auto-cut Python suite: 831 passed, 2 skipped. One existing Pillow deprecation warning. The two skips were the loopback network test and the Remotion render.
- Four new stale-approval cases failed before the fix and passed after it. `logo use` rejects changes to the venue name, picture, preview or licence. The job keeps its previous state.
- Map motion and cartoon suites: 23 passed. The installed bundle passed a focused rerun of the label and logo tests.
- `bun run verify:generated`, `git diff --check`, focused Ruff F checks on the implementation and new Python files, and `bun run eval:structure` passed. A clean copy with the new files passed `bun run validate`. In the development checkout the validator also picked up three Playwright skills under a locally installed `node_modules` directory. The wider test tree has outstanding fixture and unused-import lint findings.
- The first model evaluation passed 18 of 20 tasks. The new gallery and museum tasks scored 8.1 and 7.0. Mixed log and normal footage scored 6.4 and mixed rates scored 6.8. The judge described hypothetical replies and penalised criteria unrelated to the requests. The revised rubric specifies what to check for technical changes and for edits without photo groups. All weights and the 7.0 threshold stayed the same. Structural checks and 48 eval infrastructure tests passed. No model scores are claimed for the revision.

## Open checks

The direct-IP network test requires permission for its local listener. A real job requires separate permission. Windows, Google 3D logo pins, HDR galleries and labels, and native Premiere and Resolve imports of the 4K timeline were not verified. No private media is needed to repeat the synthetic run.

## Repeat the render

Use a checkout with Chrome, Node.js, ffmpeg, ffprobe, uv and the map renderer's packages installed. From the repository root:

```sh
uv run --frozen --with pytest --project skills/media/trove-auto-cut/scripts \
  pytest -q -rs -p no:cacheprovider tests/python/trove-auto-cut/test_end_to_end.py
```

Check for a pass rather than a skip. The fixture skips if Chrome, Node.js or the map renderer's packages are missing.
