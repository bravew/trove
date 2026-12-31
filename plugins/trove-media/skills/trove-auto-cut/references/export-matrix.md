# Exports and what each one keeps

The usual result is `mp4`. Every other target is a project for another program:
make it only when the user asks for it by name.

Every export goes to `JOB/exports/r<revision>/<target>/` with a
`loss-report.json`. Read the report and tell the user what was lost before they
open the file. `credits.md` is added when the cut uses b-roll, maps or place
names that ask for a credit.

| Target | You get | Cuts, b-roll and sound | Other angles | Photo moves | Colour |
| --- | --- | --- | --- | --- | --- |
| `resolve` | `autocut.otio` plus `media/`, one folder holding a link to every file it uses | Editable | Disabled tracks | Baked clip | Original clips, `.cube` files and `grade.md` |
| `otio` | `autocut.otio` that links the original files | Editable | Disabled tracks | Baked clip | Original clips, `.cube` files and `grade.md` |
| `premiere`, `xml` | `autocut.xml` that links the original files | Editable | Left out | Baked clip | Original clips, `.cube` files and `grade.md` |
| `mp4` | One finished film, full size | Fixed | Left out | Rendered | Rendered |
| `capcut` | A folder of numbered clips and a list | Placed by hand | Left out | Baked clip | In the clips |
| `remotion` | A project that reads the timeline | Editable in code | In the data | Editable | In the copies |

Neither OTIO nor Premiere XML has a field for a LUT. `grade.md` says which
cube goes on which clip.

A baked photo is a clip that looks like the preview, with spare frames for its
dissolves. A plain photo that already has the shape of the frame stays a photo.

Titles are baked too for `resolve`, `otio`, `premiere` and `xml`, because no
editor shows a title from another program. A title over the picture is a
transparent ProRes 4444 clip with its whole animation; a card is an ordinary clip. To
change the words, change the storyboard and export again, or put the editor's
own title in its place.

Source starts are on whole timeline frames, so a cut can show a picture up to
half a frame away from the preview. Resolve rounds down to a timeline frame by
itself, and the export allows for that.

## Review copy and master

Use `preview` for changes. It caches segments and limits the long side to
1280 pixels. `export --to mp4` goes back to the originals. The film
has the shape that most of the cut has. See "4K and enlarging" below for its
size. Use `export --to mp4 --estimate --job JOB` to compare approximate decimal
MB including 320 kb/s audio. No film is written. Use `--profile` to choose:

| Profile | Native UHD24/30 | Mostly enlarged UHD24/30 | UHD50/60 |
|---|---:|---:|---:|
| compact | 16 | 18 | 24 |
| balanced (default) | 22 | 28 | 38 |
| high | 32 | 36 | 52 |
| master | source-based | source-based | source-based |

Rates are HEVC targets in Mb/s, not caps. `master` restores source codec and
bitrate density with headroom. `--codec h264` is for compatible 8-bit playback
and targets 36, 42 and 58 Mb/s in the balanced 4K columns. Keep HEVC for 10-bit and HDR. On
Mac, compact and balanced HEVC try VideoToolbox speed priority. Check `delivery`
for the selected encoder, actual bytes and picture, join and audio timings.
This is a new encode, not stream copy. Check the loss report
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

## 4K and enlarging

A new cut is 4K when its footage is at least 1920 pixels on the long side: a
long side of 3840 in the footage's own shape, so 16:9 gives 3840 × 2160 and 4:3
gives 3840 × 2880. Footage larger than that is not reduced. The footage is the
largest of that shape among the user's own clips, including clips left out of
the cut. Downloaded clips and maps do not count. A cut of photos alone is as
large as its photos stay sharp.

Enlarging adds no detail to the footage. What gets better is everything drawn
for the film: photos, galleries, titles and maps. Balanced HEVC targets 22 Mb/s at native
4K30 and 8 Mb/s at 1080p30. Compare estimates before choosing. Hardware decoding uses
FFmpeg auto selection for footage and gallery video. Set `TROVE_ROUGHCUT_SOFTWARE=1`
to turn off acceleration in the auto-cut picture renderer.

| To | Do this |
|---|---|
| Keep the size of the footage | `"resolution": "source"` in the draft |
| Set an exact size | `"size": [1920, 1080]` in the draft. It wins over an earlier choice whenever that draft is built |
| Change a film that exists | `storyboard size 4k` or `storyboard size source`, which makes a new revision |
| Sharpen enlarged footage more or less | `storyboard size --sharpen 0.2`; the default is 0.4, and 0 turns it off |

Only footage that is smaller than the film is touched. It is scaled with Lanczos
and then sharpened with ffmpeg's `cas` filter. Sharpening also brings out noise,
so compare a still of a dark shot before keeping a high value. An ffmpeg without
`cas` scales without it, and the preview and export say so. A preview made of
small proxies is not sharpened; `preview --full` is. A film made before this
existed keeps its size and its picture until `storyboard size` is run.

The build, the storyboard and `check` list the enlarged clips and how much each
one grows. Maps and photo clips that were drawn for another size are named, with
the command that draws them again.

The encoder is tested at the film's own size first, and software takes over when
the hardware refuses it. The export stops before it starts when the disk cannot
hold it: the pieces, the joined film and its copies with sound exist side by
side until it is finished.

## DaVinci Resolve and Premiere

Both get the original clips at their own size. The loss report names the clips
that are smaller than the timeline. When the editor shows one with black around
it, use **Set to Frame Size** in Premiere, or **Scale entire image to fit** in
the image scaling settings of Resolve.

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

The `resolve` export writes absolute paths to `media/` beside `autocut.otio`.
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

Dissolves, title styles, animated labels and lowering the music under speech are done by hand
in CapCut.

No draft is written, whatever the installed version, until a person has
opened, edited, saved and reopened one in that build. Never write into
CapCut's own project folder without asking, and never overwrite a draft.

## Remotion project

`autocut export --to remotion --job <job>` writes a small TypeScript project to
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
| Curated galleries | Editable local photos and frame-driven `src/album.js` in new projects |
| Snapshots, collages, legacy galleries and custom pages | A baked video clip |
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
  from the preview. Animated labels become plain titles there; `loss-report`
  names them.
- Styled joins become plain dissolves. The project plays once, without the
  loop seam. Use the MP4 export for a display that needs those effects.

## OpenFilm (plugin)

To continue in Cut, install and enable the separate [OpenFilm plugin](https://github.com/bravew/trove/tree/main/openfilm)
then run `openfilm trove-autocut export --job JOB` in the OpenFilm project.
Edit `film.html` from then on. The plugin merges later exports with Cut edits,
but those edits do not travel back to the storyboard or other Trove exports.
Finish the edited film in OpenFilm.
