# Exports and what each one keeps

Every export goes to `JOB/exports/r<revision>/<target>/` with a
`loss-report.json`. Read the report and tell the user what was lost before they
open the file. `credits.md` is added when the cut uses b-roll, maps or place
names that ask for a credit.

| Target | You get | Cuts, b-roll and sound | Other angles | Photo moves | Colour |
| --- | --- | --- | --- | --- | --- |
| `resolve`, `otio` | `roughcut.otio` that links the original files | Editable | Disabled tracks | Baked clip | Original clips, `.cube` files and `grade.md` |
| `premiere`, `xml` | `roughcut.xml` that links the original files | Editable | Left out | Baked clip | Original clips, `.cube` files and `grade.md` |
| `mp4` | One finished film, full size | Fixed | Left out | Rendered | Rendered |
| `capcut` | A folder of numbered clips and a list | Placed by hand | Left out | Baked clip | In the clips |
| `remotion` | A project that reads the timeline | Editable in code | In the data | Editable | In the copies |

Neither OTIO nor Premiere XML has a field for a LUT. `grade.md` says which
cube goes on which clip.

A baked photo is a clip that looks like the preview, with spare frames for its
dissolves. A plain photo that already has the shape of the frame stays a photo.

## Review copy and master

Use `preview` for changes. It caches segments and limits the long side to
1280 pixels. `export --to mp4` goes back to the originals. It uses the most
common frame size by time, the dominant H.264 or HEVC codec, and 10-bit when
needed and supported. Unknown codecs and 10-bit H.264 use HEVC. The encoder
aims above the source bitrate per pixel when that rate is known. Actual
bitrate varies. This is a new encode, not stream copy. Check the loss report
for changes to bit depth, HDR, chroma or transfer. Use original-linked exports
when the source bitstream must remain intact.

Before compositing, the renderer converts every shot to one constant rate.
The default minimizes time with uneven cadence. Integer ratios drop or repeat
frames. Other conversions can use motion interpolation. It can distort fast
movement, runs on the CPU and uses 8-bit precision for that shot. Compare the
result with `storyboard build --uneven-rates nearest` if speed, precision or
artifacts matter. Resolve and Premiere conform the linked originals themselves.
They receive standard dissolves rather than styled transitions or a loop.

## DaVinci Resolve and Premiere

Use `resolve` for Resolve 21 and `premiere` for Premiere. In Resolve choose
**File > Import > Timeline** and pick the `.otio` file. If Resolve asks for
the media, point it at the footage folder. In Premiere choose **File > Import**
and pick the `.xml` file. Titles arrive as placeholders with their text.

## CapCut package

CapCut has no documented project import, and 10.x builds are reported to
reject drafts written by other tools. The package works with every build:

- `clips/` holds the main track, numbered. Put the clips on the track in that
  order with no gaps and the length matches the timeline exactly. Every clip has
  a constant frame rate, also when a phone recorded a variable one.
- `overlays/` holds b-roll and other pictures that lie over the main track.
  `list.md` gives each start time.
- `music.wav` and `sounds.wav` start at zero and already contain their gaps.
  The camera sound is in the clips.
- `captions.srt` comes from the transcripts, `titles.srt` from the titles.
- `guide.mp4` shows the finished cut to compare with.

Dissolves, title styles and lowering the music under speech are done by hand
in CapCut.

No draft is written, whatever the installed version, until a person has
opened, edited, saved and reopened one in that build. Never write into
CapCut's own project folder without asking, and never overwrite a draft.
