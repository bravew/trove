# Rough cut: hand check in an editor

No automated test opens an editor. This page checks that `trove-rough-cut` exports open correctly. It uses generated media only.

## Prepare

```bash
uv run --frozen --project skills/media/trove-rough-cut/scripts \
  python tests/acceptance/build-rough-cut-fixture.py ~/Movies/trove-import-check
```

Use a folder inside `~/Movies`. The App Store edition of Resolve runs in a sandbox and may not see media elsewhere until you add its folder as a media location.

## Import in DaVinci Resolve

1. In the Project Manager, create a new, empty project called `trove-check-otio`.
2. Choose File > Import > Timeline and pick `export/otio/roughcut.otio`. If Resolve asks for source folders, pick `fixture media #é`.
3. Fill in the table, then repeat with a second project, `trove-check-xml`, and `export/xml/roughcut.xml`.
4. For the `resolve` export, build the fixture under an existing Media Storage location. Check that the Media page lists the files in `export/resolve/media`. Import `export/resolve/roughcut.otio` into a third empty project with automatic source import on. Check that each clip is online and points into that folder. Save, close, reopen and repeat the check. Dissolves have no media file.
5. For a job outside Resolve's reach, run `export --to resolve --job JOB --into DIR` with a new directory under a visible Media Storage location. Repeat step 4 with `DIR/media` and `DIR/roughcut.otio`. Leave preferences unchanged.

The timeline is 29.97 fps, 320 × 180, 1349 frames long. Frame 0 is the first frame. An OTIO file carries no frame size, so Resolve offers 1920 × 1080. Type the real size in the import window.

The last two columns hold the result of the run recorded below.

| Check | Expected | OTIO | XML |
| --- | --- | --- | --- |
| Media links | Nothing offline, although names contain `#`, spaces and accents | OK | OK |
| Cuts on the first video track | 90, 180, 300, 390, 480, 600, 660, 750, 870, 960, 1080, 1170; end at 1349 | OK | OK |
| First source frame of the first clip | Frame 24, 1 s into `clip 23976.mp4` (the picture shows its own clock) | OK | OK |
| Other source rates | The clip at 90 starts on frame 50 of `clip 25.mp4`, the one at 300 on frame 60 of `clip 5994.mp4` | OK | OK |
| Drop-frame source | The clip at 180 starts on frame 300 of `clip 2997.mp4` | OK | OK |
| Photo | 390 to 480, 90 frames, still | OK | OK |
| B-roll on the second video track | 120 to 240 and 720 to 810 | OK | OK |
| Dissolves | 12 frames at 180, 15 frames at 480 | OK | OK |
| Title card | 600 to 660, "Old Port at sunset" on black | OK | OK |
| Title over the picture | 990 to 1050 on the second video track, clear around the words, fading out at the end | OK | OK |
| Camera sound | Present on its own track, under the b-roll too | OK | OK |
| Music | One clip, 0 to 1349 | OK | OK |
| Markers | "Sunset" at 180, "Bar 17" at 900 | OK | OK |
| Second camera angle | OTIO: on a disabled track. XML: absent, listed in `loss-report.json` | OK | OK |

If both files are rejected, the exports must be fixed before anything else.

## Reading the timeline in the free edition

The Lua console under Workspace > Console works in the free App Store edition. It has no `dofile` and cannot open files, so paste one line:

```lua
local t = resolve:GetProjectManager():GetCurrentProject():GetCurrentTimeline(); for _, k in ipairs({"video", "audio"}) do for n = 1, t:GetTrackCount(k) do for _, i in ipairs(t:GetItemListInTrack(k, n) or {}) do local m = i:GetMediaPoolItem(); print(k, n, i:GetStart(), i:GetEnd(), i:GetName(), i:GetSourceStartFrame(), m and m:GetClipProperty("Online Status")) end end end
```

It prints each clip with its place, its first source frame and whether its file was found.

## Record

App version, edition (free or Studio, App Store or download), system version, the filled table, and anything not tested.

| Editor | Status |
| --- | --- |
| DaVinci Resolve 21.2.2, free, App Store, macOS 27.3 | Passed on 2026-12-24 with the generated media, OTIO and XML. The first run found late or early source starts and missing titles; the exporter was fixed and both files were imported again. A real five-minute film also passed as OTIO, with two map clips, two songs and small stand-in copies of the camera files. All 29 generated clips linked under a readable location. On a real job, Resolve could open the timeline but saw no files in the gathered folder. Exporting under an existing Media Storage location brought all original and generated media online. Every linked path still matched after closing and reopening the project. |
| Adobe Premiere 26 or later | Not run yet |

## Automated coverage

The rough-cut tests build synthetic clips and photos and check the exports without an editor:

- The OTIO, FCPXML and CapCut files carry the expected cuts, tracks, markers and losses.
- The MP4 review copy and master run to completion and match the timeline length.
- The Remotion project type-checks and renders in the test that has its node modules installed.

These checks prove the files are well formed. Only an import into the editor itself can fill in the table above.
