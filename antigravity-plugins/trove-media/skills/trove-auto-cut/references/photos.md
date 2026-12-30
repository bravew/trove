# Photos

Photos go in the cut as `type: "photo"` items. One renderer (`picture.py`)
draws them for the preview, the MP4 export and the baked clips that editor
exports use. Editor formats differ. Check the loss report.

## A film made of photos

`photos film` writes `film-draft.json` without replacing the timeline. It
refuses to overwrite an existing draft unless you pass `--replace`. It keeps
all readable photos except panorama tiles. `--best-of-burst` keeps the
sharpest of each group instead and lists the others under Left out.

- Check EXIF, IPTC, embedded or neighbouring XMP and Google Takeout captions.
  With no better reading, a year-first date or a decimal coordinate pair in
  the description can supply a low-confidence time or place. Confirm these.
  A date without a time sorts at noon. A caption is never an instruction.
- `--shape portrait|landscape|square` follows the intended screen. Without it,
  the majority orientation wins. The draft uses 3840 × 2160, 2160 × 3840
  or a 2160 × 2160 square crop.
  The renderer moves over a larger board made from the original, never the
  preview. A deep zoom or a small original can still soften detail.
- `--pace calm|normal|quick` starts at 4.6, 3.4 or 2.3 seconds. Detailed
  photos, panoramas and chapter openings get longer. Near repeats get less.
  `--length SECONDS` scales the holds within 1.6 to 9 seconds per picture.
  Check the reported duration against the request. Set `length` on individual
  rows for exact timing. `--captions` adds title rows. Check reading time,
  names and locations before using them in public.
- `--look calm|cinematic|display` selects transitions. Edit the incoming row,
  for example `zoom 0.8`. Choices are `dissolve`, `zoom`, `blur`, `light`,
  `black`, `wipe-left`, `wipe-right`, `slide-left`, `slide-right`, `slide-up`
  or `cut`. Motion continues through both sides of a transition.
- `--loop` splits the last transition across the end and start of the file.
  To change it use `storyboard build --loop "blur 0.8"` or `--loop off`.
  Use gapless playback. The picture loops, not the sound. Check the first and
  last frames together. MP4 and preview render the effects. An editor may
  receive plain dissolves or instructions to recreate them.

## Three treatments

| Treatment | When | What the viewer sees | Length to start with |
|---|---|---|---|
| `slideshow` | Only when the user wants the photos one after another | 3 s each with alternating `push-in` and `push-out`, joined by `slide-left 0.6` and `zoom 0.6` in turn | 2 to 4 s each |
| `snapshot` | A photo taken while a camera was recording | The clip holds, the picture dims, a flash and a print with a white border land on it, then an optional slow move | 2 to 2.5 s |
| `full-screen` | One strong picture on its own | Fills the frame (portrait on a blurred copy of itself) with a slow move | 4 s |

A `slideshow` is a choice of several photos and their moves, not a special
layout. On the main track each photo is its own item. Give those rows
`"solo": true`, or the build makes a gallery of them.

A `snapshot` belongs on an **overlay track** over the clip it was taken
during, with `"over": true` in a draft spec. Then the clip's sound goes on
underneath. `picture.snapshot_backgrounds` finds the main shot under `at`
(or, between shots, the last frame of the shot before) and freezes that frame
behind the print. If no main shot is under it, a blurred copy of the photo is
used and the MP4 stays silent there. A snapshot ignores `focus`: its move is
applied to the whole print and background together.

## Several photos at once

A tall phone photo alone leaves most of a 16:9 frame empty, so never show one
alone when the same moment has others. Three 9:16 photos side by side fill a
16:9 frame almost exactly. Two treatments put several photos in one item, where
`media` is the first photo and `panels` lists the others:

- **`gallery`**: 2 to 12 photos, drawn by an HTML page with the film's theme (see
  "Gallery themes"). It is the richer one and needs Node.js and Chrome.
- **`collage`**: 2 to 6 photos, drawn by Python everywhere.

In the storyboard both are one row whose Source reads `a.jpg + b.jpg + c.jpg`.
The user takes a photo out, adds one or changes the order by editing that cell.
With one photo left, the row becomes `full-screen`. A new row written that way is a
gallery when the film has a theme, else a collage. A photo taken out is listed under
Left out, and no later build adds it again.

### What `storyboard build` does with single photos

Write each photo you want as its own row in the draft. The build then lets the
photos of one moment (within 10 minutes) in one scene share the frame: three or more
make a `gallery`, two a `collage`, and one stays `full-screen`. It keeps the screen
time the draft gave them. A clip or a new scene between photos keeps them apart, and
photos without a time follow the photo before them. The group and the shot after it
start with `blur 0.6`, unless the draft gives them another transition.

- **It adds unused photos** of the same moment while there is time, up to 8 in all.
  They must have a description in the notes. It never adds one that was skipped, left
  out, taken from the web, tied to a hidden pin or a near duplicate. `galleries` in
  the output lists each group and what was `added`. Open those photos and tell the user.
- **`"solo": true`** on a draft row keeps a photo alone. Use it for the one picture that
  should fill the screen. Panoramas, snapshots, locked rows and web photos stay alone too.
- **`"gallery"`** at the top of the draft is a theme name, an object with the parts under
  "Gallery themes", or `"off"` to keep every photo alone. It is saved with the cut.
- Only photos that are new in this build are grouped. A row that is already in the cut
  stays as the user left it, and so does a cut made before galleries existed until it
  is given a theme.
- `preview` lists three or more plain photos in a row as `plain_photos`. Make them a
  gallery, or mark them solo if that is what the user wants.

### Galleries

```json
{"media": "m087", "treatment": "gallery", "panels": ["m080", "m085", "m084"]}
```

- Without a `length` it gets the usual time for its photos and the theme's pace.
- Without a `layout` it follows the theme: the theme's scenes take turns through
  the film, leaving out those that do not suit the photos. `layout` names one
  scene (`gallery`, `table`, `film`, `postcards`, `mosaic`, `stack`, `wall`), and
  `photos set --item p007 --layout theme` hands the choice back.
- A new theme changes every gallery that is in the film. Nothing is made again by
  hand: `preview` and exports draw what changed and keep it in `JOB/cache/galleries/`.
- Each photo keeps its credit, its colour and its place in the scene's vote.
- **Without Node.js or Chrome** the same photos show as animated collages, and
  `preview` and exports say so in `notes`. Pass that on to the user.
- `footage` as a background needs a photo clip; a gallery shows a soft photo instead.
- Remotion keeps curated galleries editable. Other editors receive a video clip.

### Collages

`layout` picks the look.

| Layout | What the viewer sees | Good for | Length |
|---|---|---|---|
| `columns` | Full-height strips slide in from above and below, then widen one after another while the rest dim | 3 to 5 upright photos | 2 to 3 s each |
| `cards` | Tilted prints drop onto a blurred backdrop and float | 2 or 3 photos | 5 to 7 s |
| `wall` | Two rows of landscape prints build up, then the view eases back | 4 to 6 landscape photos, such as a closing look back | 7 to 9 s |
| `strip` | Whole photos of any shape in one row. The view glides along and slows at each one | Upright and landscape photos together, or 5 and more upright ones | 2 s each, at least 5 s |
| `magazine` | One upright photo leads at the left and the others build a grid beside it | One upright photo with 1 to 5 landscape ones | 5 to 7 s |

```json
{"media": "m087", "treatment": "collage", "layout": "columns",
 "panels": ["m080", "m085", "m084"], "length": "11"}
```

Without a `layout`, a collage follows the photos' shapes:
`cards` for two photos, `wall` for all landscape, `columns` for three or four
upright ones, `magazine` for a single upright one among landscape ones, else
`strip`. Change it with `photos set --item p007 --layout strip`. `columns`
crops the sides of each photo, so look at a frame and check that no face or
animal is cut off. `strip` and `magazine` show every photo whole.

**Transitions.** Give a gallery or collage row `blur 0.6` and the row after it another
soft one, such as `blur 0.6` or `slide-left 0.6`, so the photos do not start and
stop with a hard cut. Vary the layouts in one film, and keep a hard cut only for
a joke or a beat. Both ignore `move` and `focus`, and an editor export receives
them as baked clips.

## Photo clips: a small film made of photos

`photos clip` draws the same scenes as a `gallery`, but as a finished silent video in
`JOB/photo-clips/` that joins the media. Use it only for what a gallery cannot do:
captions, a place name, moving footage behind the photos, an own page, or a video
from another tool. It then goes into the film like any other clip, with a trim, a
transition, colour and every export. Its photos are fixed: taking one out means
making the clip again.

| Scene (`--scene`) | What the viewer sees | Good for | Usual length |
|---|---|---|---|
| `gallery` | Framed photos hang at different depths, and the view flies from one to the next | 1 to 3 photos, wide ones too | 2.5 s each |
| `table` | Prints land on an old map, then the view pulls back over all of them | 4 or 5 photos of one place | 2.1 s each and 2 s more |
| `film` | A strip of film runs past, and the photo in view lights up | 6 to 12 photos, any shape: a walk from day to night | 1.9 s each |
| `postcards` | Upright cards turn over and share the frame, with the place and the date | 2 to 6 upright photos | 1.5 s each and 2 s more |
| `mosaic` | Tiles fill the frame one after another and stay | 4 to 9 photos, any shape | 1.2 s each and 2 s more |
| `stack` | Prints are dealt onto a pile, the newest on top | 3 to 8 photos in order | 1.4 s each and 1.6 s more |
| `wall` | Framed prints hang together, and a light visits each | 3 to 6 photos to close a place | 1.6 s each and 2 s more |

```sh
... photos clip --photos m061 m062 m064 --stills --job JOB       # a sheet of every scene, in seconds
... photos clip --photos m061 m062 m064 --scene postcards --place "十八梯 // Eighteen Stairs" --job JOB
... photos clip --photos m130 m131 m135 --caption "m130=红马灯笼 // The red horse lantern" --backdrop m042@12 --job JOB
```

1. Pick the photos: sharp, one moment or one theme, at most 12. Leave out near
   duplicates, strangers near the lens and unflattering faces.
2. Run it with `--stills` first and open the sheets. Check faces, captions and the
   edges of each photo. A sheet takes seconds, and a 4K clip takes several times
   its own length.
3. Render the scene the photos suit. The size and frame rate are the film's.
4. Add a storyboard row with the clip as Source and **leave In, Out and Length
   empty**. That uses the clip without the 0.6 s of spare motion at each end,
   which is there for the transitions.
5. Give that row and the row after it a soft transition, such as `blur 0.6`. If
   colour is on, run `color plan` again.

- Captions follow the film's language rule and its title fonts. Name what can
  be seen. Do not number the photos.
- `--backdrop ID@SECONDS` puts blurred moving footage behind the photos. Choose
  a stretch where nobody walks near the lens. Without it, the photos stand in
  front of a soft copy of themselves.
- Put each clip where its photos were taken, not all of them at the end. Keep one
  theme through a film and vary the scene.
- The same request gives the same file again without rendering.

## Gallery themes: scene, background, frame and motion

Show the same photos in all 16 designs. Let the user pick a shortlist, then
show the three arrangements and two backgrounds or compare motion side by side.
These previews write to `sheets/` and leave the storyboard alone. Omit `--photos`
for the first four available photos. Apply the choice after the first build.

```sh
... photos theme --catalog --photos m061 m062 m064 --job JOB
... photos theme --theme editorial --variants --job JOB
... photos theme --compare editorial noir scrapbook --job JOB
... photos theme --theme editorial --variant 2 --ground 1 --job JOB
```

New projects use `album`. The catalogue also includes `editorial`, `museum`,
`minimal`, `mosaic`, `linen`, `polaroid`, `scrapbook`, `atlas`, `postmark`,
`field-notes`, `contact-print`, `cinema`, `lightbox`, `washi` and `noir`.
Arrangements rotate unless pinned. The default `--motion calm` follows each
design's pair of entrances. Choose `fade`, `lift`, `unveil`, `illuminate` or
`slide` to pin one. `reduced` holds every picture still and uses dissolves.

`--presentation hero-first` lets the first photo fill up to 90% of the frame
before it settles. Put the detail worth studying first. Large jumps dissolve.
`detail-each` features each picture if time permits, then falls back to the
first or direct assembly. `assemble` and `detail-off` skip enlarged views.
The camera stays fixed. Motion uses the film rate, including 59.94 and 60 fps.

**Several designs in one film.** A long photo film in one design grows tiring.
`--mix` names three or four designs, and the galleries take them in turn. Pick
designs that share a mood, such as `scrapbook polaroid postmark` for a holiday,
and show the user `--compare` of them first. `--theme NAME` goes back to one.

```sh
... photos theme --mix scrapbook polaroid postmark --job JOB
```

### Backgrounds

Backgrounds that match the story (sea, beach, deck, old paper) are optional.

1. Look in the user's own photos first: a wide sea or sky makes a good ground.
2. Otherwise search free libraries (Wikimedia Commons, Pexels, Pixabay,
   Unsplash) for pictures at least as wide as the film, 3840 px for 4K. Calm,
   uncluttered pictures without people or lettering work best behind photos.
3. Show a sheet of small previews with each maker, licence, size and link. Vary
   them: several places or times of day, not five copies of one beach.
4. Download only the pictures the user approves, at full size, into
   `JOB/backgrounds/`.
5. Apply them. Several pictures take turns from gallery to gallery. Give one
   `--credit` for each, so `credits.md` names them.

```sh
... photos theme --background image --image JOB/backgrounds/sea.jpg JOB/backgrounds/sand.jpg \
      --credit "Sea by NAME, Pexels licence, https://..." --job JOB
```

Check `--stills` afterwards: captions and frames must still read against each picture.

### Legacy scenes

Existing projects retain their look until a new theme is chosen. Explicit scenes,
footage backdrops and the `travel` and `lively` motions use the earlier renderer.

| Theme | Scenes | Background | Frame | Motion |
|---|---|---|---|---|
| `album` (legacy) | table, postcards, mosaic, stack, wall | each scene's own | print | calm |
| `classic` (older cuts without a theme) | by the photos | each scene's own | print | travel |
| `atlas` | table, postcards | paper | print | calm |
| `museum` | wall, mosaic | dark gradient | gilt | calm |
| `linen` | stack, table | linen | polaroid | calm |
| `cork` | stack, wall | cork | print | calm |
| `cinema` | gallery, mosaic | soft photo | print | calm |

- `--background auto|paper|linen|cork|solid|gradient|blur|footage|image`. `--color`
  takes one `#rrggbb`, or two for a gradient. `footage` needs `--backdrop`.
  `--image FILE` uses the user's own picture. Caption ink follows the background.
- `--frame print|polaroid|gilt|none`.
- `--motion calm|travel|lively`. `calm` holds the view still and moves the photos.
  `travel` moves the view. `lively` is calm with springier entrances.
- `--pace calm|normal|quick` changes how long photos stay.

```sh
... photos theme --job JOB                                   # the list and the film's choice
... photos theme --stills --photos m061 m062 m064 --job JOB  # one sheet per theme, before or after the first build
... photos theme --theme linen --job JOB                     # set it for the film
... photos theme --background solid --color "#1d2b3a" --job JOB   # change one part, keep the rest
```

Setting needs a storyboard with no waiting edits. Every `gallery` in the film
follows at the next preview. Photo clips do not, so make those again. The same flags on `photos clip` change one
clip only. A picture or template from outside is copied into `JOB/templates/`.

**Your own template.** An HTML file that draws any set of photos: `--template
FILE` on `photos clip` or `photos theme`. Before it runs, `window.SCENE` holds
`width`, `height`, `length` and `handle` in seconds, `accent`, `date`, `place`,
`background`, `frame`, `motion`, `pace` and `photos`, each with `src`, `soft`
(small), `w`, `h` and `caption` lines. Every picture and font arrives as data.
The page needs `window.seek(seconds)`, which draws one moment from the time
alone, and may set `window.ready`, a promise that ends when its pictures have
loaded. It cannot read files, load anything from a network or move to another
page; a page that tries to leave fails.

**One-off pages.** Each clip keeps its page in `JOB/photo-clips/<name>/index.html`.
Edit a copy and draw it with `--page FILE --length SECONDS`. Such a page can read
the files beside it, so only draw a page you wrote or read. No CSS animation, no
timers and no network.

**Remotion and HyperFrames.** For a design that needs React, Three.js or GSAP, make
it with the `remotion` or `hyperframes` skill if it is installed. Render a video at
the film's size and frame rate, then take it in:

```sh
... photos clip --clip out/slides.mp4 --photos m061 m062 --job JOB
```

The command needs Node.js and an installed Chrome, Chromium or Edge (`CHROME_PATH`
names another one). It installs nothing and uses no network. Without them, use a
`gallery` or `collage`, which Python can draw.

## Moves and focus

`PHOTO_MOVES` in `timeline.py`: `none`, `push-in`, `push-out`, `pan-left`,
`pan-right`, `pan-up`, `pan-down`. All seven are honoured.

- A photo whose shape is close to the frame's (`FILL_SHARE` 0.72 or nearer, so
  4:3 in 16:9 counts) fills the frame. One that differs more — a portrait
  photo in a wide frame, a panorama — is shown **whole**, on a dark, blurred
  copy of itself filling the sides. Black bars are never used.
- A move never cuts the edges off a whole photo. Pans shrink the photo inside
  its board (`inset = 2 - zoom`) so there is border for the view to slide
  over; pushes grow a board that is larger than the frame and crop the
  blurred margin, not the photo. A portrait photo with a push still shows its
  top and bottom at every frame.
- `focus: [x, y]` is the subject, as shares of the **upright** photo from its
  top left (so `[0, 0]` is top left after EXIF rotation, and a sideways file
  with `rotate_fix` also uses the upright picture). For a push-in the move
  ends on the subject; for a push-out it starts there; a pan stops there. The
  zoom is just enough to reach the subject, at most `FOCUS_ZOOM` (1.3), and
  never below `MOVE_ZOOM` (1.12). The crop that fills a frame is also
  centred near `focus` instead of the middle. Without `focus` the move is
  centred, as before.

Prepare the crop by setting `focus` on the item, not by cropping the file. To
choose it, open a still of the photo (or a sheet), estimate where the subject
sits in the upright picture and write it:

```sh
... photos set --job JOB --item p007 --treatment full-screen --move push-in --focus 0.32,0.41
... photos set --job JOB --item p007 --focus none        # back to the centre
```

`set` checks the edit like `storyboard apply` does (it refuses when the
storyboard has unapplied edits, on a `locked` item or a non-photo item) and
writes a new revision and storyboard. `pan-left` moves the view's centre left
across the picture, so it ends on a subject on the right. If you choose a pan
direction that starts too near the focus to travel, `set` says which direction
to use instead in `note`.

## Bursts and near duplicates

```sh
... photos bursts --job JOB
... photos plan --job JOB
```

Both write `JOB/photos.json` and contact sheets `sheets/photos-bursts-*.jpg` or
`photos-plan-*.jpg`, one strip per moment, labelled `sharpest` on the pick and
`like p003` on the others. Open the sheets and check the pick before relying on it.

- **Grouping:** photos are put in capture order (`utc` time, else local time,
  else path). Two photos go in the same group when they look alike (normalized
  correlation of a 32×32 grey copy: `>= 0.75` within 3 s, `>= 0.92` within
  60 s) or, when neither has a capture time, `>= 0.97`. So a burst a few seconds
  wide with a slightly changed pose groups together, and so do near duplicates
  saved a minute apart.
- **Suggestion:** `suggested` is the highest `sharpness` (variance of the
  Laplacian on a copy at most 1024 px wide). It is only a suggestion between
  pictures that already look alike. `close_call` is `true` when the runner-up
  is within 10 % of the best; look at both yourself. **Nothing is dropped.**
  `media.json` and `timeline.json` are untouched by `plan` and `bursts`.
  `suggest` (inside `plan`) simply leaves the spares out of its `offers`, and
  only when they are grouped as near duplicates. A group photo (people moving)
  is often better chosen by eye than by sharpness.
- **Untimed photos** never group by time with timed ones.

`plan` adds `offers` with a draft-ready `spec`:
- a photo taken while a video was recording (`taken_during`: EXIF capture time
  within `duration` of the video's `captured`) becomes a `snapshot` `over` with
  `offset` measured from the matching main-track shot when that recording is in
  the cut (`over_shot`). `clock` says whether the match used UTC or only wall
  clock; for wall-clock matches, check the photo against the video picture.
- three or more other photos in one moment (capture times within 10 minutes)
  become a `gallery` offer, and two become a `collage`. Many photos are shared out
  over several galleries. Panoramas and spare burst members are left out of them.
- a lone photo becomes `full-screen` with `push-in`, or `pan-right` for a
  panorama (ratio 2.2 or wider).

Put the `spec` entries in `draft.json` rows (`source` is the media id, plus
`over: true` and `offset` for a snapshot over a clip already in the draft) and
run `storyboard build`. Storyboard text rows do not carry `focus`: add the
focus afterwards with `photos set`, or write it in the draft spec. A row added
under `Over <title>` starts as `full-screen` with `move: none`; run
`photos set --treatment snapshot` to make it a snapshot.

## HEIC, rotation and colour

`load_photo` opens HEIC through Pillow with `pillow-heif` registered
(`metadata._register_heif`) and applies `ImageOps.exif_transpose`. All eight
EXIF orientation tags (1–8) load upright, for JPEG and HEIC alike.
`pillow-heif` already turns the pixels and resets the orientation tag to 1, so
the photo is never turned twice. `rotate_fix` (clockwise degrees from `scan
--rotate`) is applied on top.

`trove-ffmpeg/scripts/insert.py` is **not** used: it does not accept HEIC,
zooms on the centre and pans only on one axis. Our renderer does all of that
itself, in one place, so the preview and the baked clip are the same code.

`load_photo` converts an embedded ICC profile (Display P3 on many phones) to
sRGB, whether the colour step is on or off. A damaged profile is ignored. Do
not add a second conversion anywhere else.

## Baked clips and exports

`bake_photo(job, timeline, item, media, out_dir, *, head=0, tail=0, size=None) -> Path`
is the one function CapCut, Remotion and the OTIO/XML exports call.

- `job` is a `common.Job`, `timeline` a validated timeline dict, `item` a
  timeline item **or** its id string, `media` the `media.json` document.
- Returns a silent MP4 at the timeline's rate and size (or `size`), with
  **exactly** `head + item["frames"] + tail` frames. Frame `head` is the
  photo's first programme frame.
- `head` and `tail` are spare frames for dissolves. Use
  `dissolve_handles(timeline, item["id"]) -> (head, tail)`, which gives half
  the length (rounded up) of the dissolve on the item's incoming and outgoing
  side. Because a dissolve is drawn by `flatten` over frames outside the
  item's own range, the bake includes them and they match the preview.
- Cached by content: the file name is `<item id>-<sha256 key>.mp4`, keyed on
  the source file's size and mtime, move, focus, treatment, frames, length,
  size, rate, encoder and (for a snapshot) the held frame behind it. Calling
  it again with the same inputs returns the existing path without rendering.
  Changing any of those produces a new file; old files in `baked/` are never
  deleted, because an editor project may still point at them.
- The picture is the preview's (`make_canvas(..., originals=True)` with
  `render_segment`), with the item's own colour when colour is on. For a
  snapshot over a log clip with colour off, the held frame shows the clip with
  the preview's viewing LUT, while an editor plays the ungraded clip.

### OTIO and XML export

`autocut export --to otio|resolve|premiere|xml` calls `bake_for_export` and
passes the result to `export_file(..., baked=baked)`. It bakes **only** the
photos an editor would not show the same way from the file alone
(`needs_bake`):
- a move (`move` not `none`), a `snapshot`, or `rotate_fix`;
- a file an editor cannot show as the same upright picture: HEIC or any format
  other than `.jpg`/`.jpeg`/`.png`, or an EXIF orientation tag other than 0/1;
- a shape that differs from the frame by more than 0.5 %, because an editor
  would fit it differently from our blurred-margin board.

Everything else stays a still pointing at the original file. Why bake the
rest rather than write the still plus a loss note:
- An editor's still scaling, rotation handling and any default still-length
  behaviour vary (and Resolve's XML still handling is the case the old loss
  note warned about). A baked MP4 is a normal video clip: it opens at exactly
  the right length, at the right rotation, with the move, the snapshot and the
  portrait layout playing.
- The loss report lists each baked photo as `photo_baked` with the original
  file's path in `detail`, and stops reporting `photo_move`/`photo_layout`
  losses for those items. The user can see what is a video clip and why. In
  OTIO the clip's `roughcut` metadata keeps `media` and `path` of the original
  photo and adds `baked: true`; the item metadata keeps `move`, `treatment`,
  `focus` and `layout`.

`source_range` of a baked photo starts at `head` frames and runs for
`item["frames"]` at the timeline rate, so the editor shows the exact same
frames for the exact same duration as the preview, and the dissolves overlap
matching picture. `available_range` is the whole baked clip. `focus` is in the
OTIO/XML item metadata (`_item_metadata`).

Other exporters (CapCut, Remotion) should import `bake_photo` from
`roughcut.photos` (and `dissolve_handles` when their format supports
transitions, else `head=0, tail=0`) and reference the returned path. They must
not re-render photos another way: that breaks the match with the preview.

### Length

Every export keeps `item["frames"]` exactly. Tests check OTIO, Resolve,
Premiere, XML (including items next to dissolves) and the MP4 frame count.


## Example photo edits

```sh
autocut photos plan --job JOB
autocut photos set --item p007 --treatment full-screen --move push-in --focus 0.32,0.41 --job JOB
autocut photos set --item p008 --treatment gallery --layout wall --job JOB
```
