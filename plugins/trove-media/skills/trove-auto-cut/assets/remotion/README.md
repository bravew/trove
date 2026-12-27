# Rough cut as a Remotion project

Read `LICENCE-NOTE.md` before installing. Then:

```bash
npm ci          # installs the pinned versions; needs the network once
npm run studio  # look at the cut
```

The first render also downloads Remotion's own headless browser.

## Where the cut lives

**The job's `timeline.json` is the source of truth.** This project has no copy of
it: `src/generated/timeline.ts` imports the file by a relative path, so do not
move the project or the job folder apart. The storyboard and the Premiere,
Resolve and MP4 exports read the same file.

- To change the cut (trim, order, titles, photo moves), edit the job's
  `timeline.json`, or edit the storyboard and run `roughcut storyboard apply`.
  Then run `npm run refresh`.
- Title text and photo moves need no refresh. A small trim shows in Studio at
  once, but the sound was mixed for the old cut, so refresh before rendering.
  New shots, longer trims and colour changes need the refresh too.
- A gallery with a curated theme is drawn here from upright, graded copies of
  its photos, by `src/album.js`. The MP4 uses the same file, but a change you
  make to it here reaches only this project. Changing the gallery's photos,
  length, theme or their order among the galleries needs a refresh. Galleries
  with your own page or an older scene, and collages, are video clips.
- A project exported before albums could be edited keeps its old code, so a
  refresh makes its galleries video clips. Export into a new folder instead.
- A snapshot freezes the shot before it, so editing that shot (even a title
  card's text) needs a refresh.
- Styled transitions are drawn as plain cross fades and a loop is not drawn.
  `loss-report.json` lists each one; render those with ffmpeg or Resolve.
- While something is out of date, Studio shows a red note and a render stops.
- A shot's `at` is its place in the programme. When you trim a shot by hand, move
  the later shots too, or a black gap appears (the storyboard does this for you).
- A change to the code in `src/` changes only this project. It does not reach
  `timeline.json`, the preview or the editor exports.
- `src/generated/` and `public/` are rewritten by every refresh. Do not edit them.

`npm run refresh` keeps your edits to `src/`. It needs `uv` and the rough-cut
skill; set `ROUGHCUT_SCRIPTS` to the skill's `scripts` folder if it has moved.

## Components

`src/components/` has one file each for clips, map clips, photos with moves,
galleries, titles and dissolves. The gallery layouts and motion are in
`src/album.js`, the photo maths is in `src/photo.ts`, and the frame rules
(which shot shows on which frame) are in `src/timeline.ts`.

## Special-effect shots

Remotion draws in 8-bit sRGB, so **ffmpeg or Resolve writes the finished film**.
Make an effect on one shot and render only that shot, without sound:

```bash
echo '{"item": "s001"}' > shot.json
npx remotion render Shot out/s001.mp4 --props=shot.json --muted
```

The render has exactly the shot's frames, without the titles or dissolves around
it. To put it in the cut, record it with
`roughcut broll add out/s001.mp4 --own --job <job>`, then use it in place of the
shot in the storyboard. Only that shot loses 10-bit colour this way. Its colour
grade is already in it: if colour is on, the colour step sees new b-roll and may
grade it again, so compare it with its neighbours.

`npm run render` writes the whole cut to `out/cut.mp4` for checking. Its sound is
the preview mix, not loudness-normalised.


## Opening and closing scenes

In a fresh project `src/bookend.js` draws each scene from the title item's `bookend` data. Change the item's `text` for the main title. Change `theme`, `variant`, `subtitle`, `motion`, `accent` and `sections` inside `bookend` to edit its treatment. The project contains upright stills and silent video extracts. The film mix carries the soundtrack. Refresh the export after changing the chosen media, cover or timing in the job. A project with older renderer code keeps its customizations and shows a plain title instead. Export to a new directory to get the new renderer.
