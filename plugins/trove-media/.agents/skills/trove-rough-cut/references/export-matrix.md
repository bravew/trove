# Exports and what each one keeps

The usual result is `mp4`. Every other target is a project for another program:
make it only when the user asks for it by name.

Every export goes to `JOB/exports/r<revision>/<target>/` with a
`loss-report.json`. Read the report and tell the user what was lost before they
open the file. `credits.md` is added when the cut uses b-roll, maps or place
names that ask for a credit.

| Target | You get | Cuts, b-roll and sound | Other angles | Photo moves | Colour |
| --- | --- | --- | --- | --- | --- |
| `resolve` | `roughcut.otio` plus `media/`, one folder holding a link to every file it uses | Editable | Disabled tracks | Baked clip | Original clips, `.cube` files and `grade.md` |
| `otio` | `roughcut.otio` that links the original files | Editable | Disabled tracks | Baked clip | Original clips, `.cube` files and `grade.md` |
| `premiere`, `xml` | `roughcut.xml` that links the original files | Editable | Left out | Baked clip | Original clips, `.cube` files and `grade.md` |
| `mp4` | One finished film, full size | Fixed | Left out | Rendered | Rendered |
| `capcut` | A folder of numbered clips and a list | Placed by hand | Left out | Baked clip | In the clips |
| `remotion` | A project that reads the timeline | Editable in code | In the data | Editable | In the copies |

Neither OTIO nor Premiere XML has a field for a LUT. `grade.md` says which
cube goes on which clip.

A baked photo is a clip that looks like the preview, with spare frames for its
dissolves. A plain photo that already has the shape of the frame stays a photo.

Titles are baked too for `resolve`, `otio`, `premiere` and `xml`, because no
editor shows a title from another program. A title over the picture is a
transparent ProRes 4444 clip with its fades; a card is an ordinary clip. To
change the words, change the storyboard and export again, or put the editor's
own title in its place.

Source starts are on whole timeline frames, so a cut can show a picture up to
half a frame away from the preview. Resolve rounds down to a timeline frame by
itself, and the export allows for that.

## Review copy and master

Use `preview` for changes. It caches segments and limits the long side to
1280 pixels. `export --to mp4` goes back to the originals. The film
has the shape that most of the cut has, at the highest resolution of that shape
anywhere in the user's own footage, including clips left out of the cut.
Downloaded clips and maps do not count. `size` in the draft overrides it. The
file uses the dominant H.264 or HEVC codec, and 10-bit when needed and
supported. Unknown codecs and 10-bit H.264 use HEVC. The encoder
aims above the source bitrate per pixel when that rate is known. Actual
bitrate varies. This is a new encode, not stream copy. Check the loss report
for changes to bit depth, HDR, chroma or transfer. Use original-linked exports
when the source bitstream must remain intact.

Before compositing, the renderer converts every shot to one constant rate.
The default minimizes time with uneven cadence. Integer ratios drop or repeat
frames. Other conversions can use motion interpolation. It can distort fast
movement, runs on the CPU and uses 8-bit precision for that shot. The loss report
names each 10-bit shot this happened to. Compare the
result with `storyboard build --uneven-rates nearest` if speed, precision or
artifacts matter. Resolve and Premiere conform the linked originals themselves.
They receive standard dissolves rather than styled transitions or a loop.

## DaVinci Resolve and Premiere

Use `resolve` for Resolve 21 and `premiere` for Premiere. In Resolve choose
**File > Import > Timeline** and pick the `.otio` file. The `.otio` file has no
frame size: type the film's size into the import window, which offers
1920 × 1080. Both files were checked in Resolve 21.2.

The Mac App Store edition can open an OTIO file while seeing none of the
media beside it. Check the **Media Storage** browser on the Media page. If
Resolve cannot see the job folder, export to a new or empty folder under a
private location it already lists. Leave the user's storage settings alone.

```sh
... export --to resolve --job JOB --into "/path/to/media storage/film-r012"
```

The `resolve` export writes absolute paths to `media/` beside `roughcut.otio`.
Pick a stable location on the source drive. The exporter uses hard links where
possible and reports copies as `media_copied`. A symlink to a folder outside
Resolve's access can still leave clips offline. The `otio` target links the
original files in place.

Check that Resolve can see the files in `media_folder`. Import the returned
`output` path with automatic source import on. If prompted to search, pick
that exact media folder. After import, check the linked paths and offline
status, including titles, maps and music. Reopen the project to check again.
Keep the folder in place. If you move it, relink the affected Media Pool
clips to the new `media/` folder. Re-exporting does not update old timelines.

In Premiere choose **File > Import**
and pick the `.xml` file. The import into Premiere has not been checked.
Subtitles are in the `.srt` file beside the project; import that as well.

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

## Remotion project

`roughcut export --to remotion --job <job>` writes a small TypeScript project to
`exports/r<NNN>/remotion/` that AI tools can keep editing. It installs nothing.

**Licence.** Tell the user before they install. Remotion is free for individuals,
non-profits, for-profit organisations of up to 3 people, and for evaluation.
Others need a paid Company License, and the terms change in Remotion 5.0. This
is a notice, not legal advice: the
[licence text](https://github.com/remotion-dev/remotion/blob/main/LICENSE.md)
decides.

| In the project | What happens |
|---|---|
| Cuts, order, titles, photo moves, dissolves | Read straight from the job's `timeline.json` |
| Clips, b-roll, maps | Constant-rate H.264 copies of the ranges used, up to 1920 on the long side, with up to 1 s spare each side |
| Photos | Upright sRGB copies; the moves are code |
| Snapshot photos | A baked video clip |
| Sound | The preview mix as one WAV, not loudness-normalised |
| Colour | Burnt into the copies and photos |
| Markers, other angles | Not shown; they stay in `timeline.json` |

- **One source of truth.** The project holds no timeline, so it cannot disagree
  with the storyboard or the editor exports. Code changes stay in the project.
- **After an edit**, run `npm run refresh` in the project. Out-of-date media shows
  a red note in Studio and stops a render.
- **A new revision** exported without `--into` makes a new project from the
  template. To keep code changes, refresh the old one (`--into <project>`).
- **Finished film.** Remotion draws in 8-bit sRGB, so ffmpeg or Resolve writes
  it. Render one effect shot with the `Shot` composition and place it back as
  b-roll; the project's README has the commands.
- Title letters come from the browser's fonts, so wrapping can differ slightly
  from the preview.
- Styled joins become plain dissolves. The project plays once, without the
  loop seam. Use the MP4 export for a display that needs those effects.
