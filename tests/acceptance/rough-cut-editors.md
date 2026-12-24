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

The timeline is 29.97 fps, 320 × 180, 1349 frames long. Frame 0 is the first frame.

| Check | Expected | OTIO | XML |
| --- | --- | --- | --- |
| Media links | Nothing offline, although names contain `#`, spaces and accents | | |
| Cuts on the first video track | 90, 180, 300, 390, 480, 600, 660, 750, 870, 960, 1080, 1170; end at 1349 | | |
| First source frame of the first clip | 1 s into `clip 23976.mp4` (the picture shows its own clock) | | |
| Drop-frame source | The clip at 180 starts 10 s into `clip 2997.mp4` | | |
| Photo | 390 to 480, 90 frames, still | | |
| B-roll on the second video track | 120 to 240 and 720 to 810 | | |
| Dissolves | 12 frames at 180, 15 frames at 480 | | |
| Title | 600 to 660, "Old Port at sunset" | | |
| Camera sound | Present on its own track, under the b-roll too | | |
| Music | One clip, 0 to 1349 | | |
| Markers | "Sunset" at 180, "Bar 17" at 900 | | |
| Second camera angle | OTIO: on a disabled track. XML: absent, listed in `loss-report.json` | | |

If both files are rejected, the exports must be fixed before anything else.

## Scripts in the free edition

Save this as `trove-check.lua` in Resolve's `Scripts/Utility` folder and run it from Workspace > Scripts with the console open:

```lua
local project = resolve:GetProjectManager():GetCurrentProject()
print("trove-check", project:GetName(), project:GetTimelineCount())
```

Record whether the menu entry appears and whether the line is printed.

## Record

App version, edition (free or Studio, App Store or download), system version, the filled table, and anything not tested.

| Editor | Status |
| --- | --- |
| DaVinci Resolve 21 | Not run yet |
| Adobe Premiere 26 or later | Not run yet |

## Automated coverage

The rough-cut tests build synthetic clips and photos and check the exports without an editor:

- The OTIO, FCPXML and CapCut files carry the expected cuts, tracks, markers and losses.
- The MP4 review copy and master run to completion and match the timeline length.
- The Remotion project type-checks and renders in the test that has its node modules installed.

These checks prove the files are well formed. Only a person opening them in Resolve or Premiere can fill in the table above.
