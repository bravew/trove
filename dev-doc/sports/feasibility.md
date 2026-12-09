# Gamecast feasibility — synthetic baseline (2026-12-07)

**Status:** Limited. No real game recording, provider scoresheet, roster or logos were supplied. The user chose "build now, test later" and accepted synthetic verification, so no claim about automatic play detection, jersey readability, live-show voice delivery or a complete match is supported yet. CP1's real-footage gate remains open for a later run.

## Measured here

| Check | Result |
|---|---|
| Existing playbreak video path | 20 s, 1080p30, VideoToolbox, synthetic `testsrc2`: 600 frames in 11.64 s on Apple M4 Pro; about 50 fps. A 90 min match would be ~50 min at this rate, and likely hours at 4K. Estimates only |
| Engine extension regression | 360-frame pinned `playbreak` MP4 decoded to identical per-frame MD5; mixed output decoded to identical 4,608,000-byte float audio buffer before and after hooks |
| `gamecast` offline path | Synthetic 12 s 720p source, 2 confirmed volleyball plays from CSV, 8 segments with local fake voice files; preview, 540p silent render, 48 kHz mix and QA pass |
| Cache on rerun | Second render: `rendered: 0, reused: 8`; speech clips cached; source unchanged |
| Current match preview | `qa/contact-sheet.jpg` opened and checked; intro, scoreboard, replay tag, final card and signoff present. The initially wrong 0–0 sets at the end of an unfinished set was changed to current point score |
| Existing repository tests | `bun test ./tests/` before changes: 512 pass, 0 fail. Existing playbreak Python tests: 10 pass |
| gflow availability | CLI 0.115.0 installed and MCP connected, but no generation was attempted: no supplied logos/assets and no media generated or credits spent |

## Open measurements on a real game

1. Hand-mark at least one full set or period against `gamecast scan` candidates; measure scoring-play recall (target ≥90%). Below target, require provider scoresheet/timestamps.
2. Check jersey readability at scoring moments and whether score overlay is visible. Restrict player identities to those the provider confirms.
3. Audition the default Edge hosts and, if available, a designed voice with the user; check pace, pronunciation, crowd mix and energy. For a youth game, decide whether online speech is acceptable before submitting names.
4. Check a logo transition with a supplied game/team logo, slow replay contact fidelity and complete-game rendering and mix times. Record hardware and QA results.
5. For optional generated assets only when the user asks, agree on slots, count and credits first; review one image and one video for artefacts/watermarks/upscale quality.

No media or generated binaries belong in the repository; the synthetic job was kept under the session scratchpad.
