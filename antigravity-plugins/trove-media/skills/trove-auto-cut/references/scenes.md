# Opening scenes, endings and covers

Run these commands with the same `roughcut` launcher and `--job JOB` as the storyboard. Use full `analyze`, review every photo and video with `analyze --notes`, build the storyboard and resolve pending edits first. Finish cutting and lay out the soundtrack before choosing scenes. Leave the user's existing exports alone.

## Choose the pictures and words

```sh
roughcut scenes plan --job JOB
roughcut scenes intro --catalog --job JOB
roughcut scenes intro --theme road-trip-journal --variants --job JOB
roughcut scenes outro --catalog --job JOB
```

Read `scene-plan.json` locally. It ranks up to 24 sources per side, including gallery panels, considering the story, clarity, shot order and scene variety. Video must fall within the shot, reviewed usable time and unflagged time. It takes one picture per burst. Review notes explain the choices and can contain private information. Never use them as captions by default. Check the suggested pictures for faces, awkward crops, repetition of the first shot and spoilers. Confirm the title, language, names, dates and any numbers. Choose a different closing line if repeating the title feels redundant.

To edit the selection locally, reorder or remove rows under `intro` or `outro` in `scene-plan.json` and fill in `caption`. Preview and apply with `--from-plan` to use the first seven rows in that order. The command checks the cut hash and derives ranges from the current review. Running `scenes plan` again replaces the file.

Show the contact sheets and offer two or three motion previews. The three variants change the arrangement. Preview files under `scenes/` include up to two seconds of the adjacent film and its audio. Compare files with headphones and check the join into the first shot and out of the last. A catalogue shows a representative title frame. Short scenes drop sections to give the words time to settle.

```sh
roughcut scenes intro --compare road-trip-journal cinematic-destination memory-box --seconds 12 --job JOB
roughcut scenes outro --theme final-postcard --title 'Until next time' --seconds 4 --job JOB
```

## A title that rises behind the skyline

This title is optional, so add it only when the user wants it. It adds no sound effect.

For a film that opens on scenery, `derive` writes the title into the shot itself. The letters rise from behind hills or roofs, which pass in front of them while the camera moves. Pick a reviewed wide shot with a bright sky above a darker skyline: a drone shot, a drive or a slow pan.

**Choose the look before making the clip.** The type should suit what the film is about, and the colour should suit the sky it sits on. Draw every theme on the shot itself:

```sh
roughcut derive m042 --from 3 --to 11 --title '山海之间' --caption 'A week on the coast road' --caption '12–19 May' --catalog --job JOB
roughcut derive m042 --from 3 --to 11 --title '山海之间' --caption 'A week on the coast road' --caption '12–19 May' --theme coast --job JOB
```

`--catalog` makes no clip. It writes `sheets/title-themes-<id>.jpg` and reports each theme's fonts, colours, contrast and how much of the title stays in view. Open the sheet. Choose from what `analysis.json` says the film is about (the place, the season, who it is for), then check by eye that the letters read on this sky and the skyline does not swallow a character. Tell the user which theme you chose and why, and show the sheet.

| Theme | Suits |
|---|---|
| `expedition` | mountains, wild country, national parks, road trips |
| `heritage` | old towns, temples, museums, history |
| `classic` | documentary, nature, a quiet retrospective |
| `coast` | sea, lakes, islands, summer holidays |
| `city` | cities, architecture, night views, work trips |
| `journal` | family memories, children, birthdays, days at home |

The themes use fonts already on the machine, mostly macOS ones. Where a face is missing the usual font is used, and the command says so.

- `--ink` is `auto` (default), `light`, `dark` or `#RRGGBB`. `auto` keeps light letters over a shaded top while they can be read, and on a bright sky takes a deep tone of the footage's colour instead. `--accent` colours the rule over the captions; by default it comes from the footage.
- `--title` is one line. `--caption` adds up to three lines in the lower left under a short rule. Use only words the user confirmed.
- `--place X,Y` puts the middle of the title and its baseline (default `0.5,0.18`). Move it so the skyline covers only the foot of a few letters.
- `--font PATH` draws with a font file whose licence allows it, in place of the theme's. With neither, the film's title fonts are used, and else the system's.
- `--sky-level` is the brightness above which a pixel counts as sky (default 0.53). Lower it for a grey or evening sky. `--front` draws the title over everything when there is no skyline to hide behind.
- The command refuses when less than half of the title would be in view. It needs at least four seconds of footage.

The result is a new clip with the sound of its source; `shot ID --sound off` silences it. Put its media id first in the draft or in a new storyboard row, and look at it with `sheet ID` before showing the user. If colour is on, run `color plan` again. Give the film no other opening title or `scenes intro` on top of it. A still sky works best; footage that was already graded to a dark sky may need `--sky-level`.

## Make a background or poster

```sh
roughcut cover --catalog --job JOB
roughcut cover --photo m042 --focus 0.5,0.4 --style cinematic --guides --job JOB
roughcut cover --photo m042 --style cinematic --aspect all --export --job JOB
roughcut cover --image artwork.png --style illustrated --clean --export --job JOB
```

Choose `cinematic`, `editorial`, `split`, `postcard`, `collage` or `illustrated`. Repeat `--photo` for a collage. For video, `--at` selects a reviewed source second. Otherwise the tool samples sharpness. `--image` imports local artwork. Never upload private media or commission artwork without permission. Use `--aspect landscape`, `portrait`, `square` or `all`. Set `--focus X,Y` from 0 to 1 and check `--guides` for safe areas. Preview first. `--export` writes clean PNGs, optional typeset posters, and `covers/cover.json`. `--clean` skips the poster. `--cover` on a scene takes a copy of the saved background so later exports cannot change an existing scene.

## Apply a selection

```sh
roughcut scenes intro --theme road-trip-journal --variant 2 --seconds 14 --title 'Across the valley' --subtitle 'A weekend on the road' --stamp 'June' --accent '#efad63' --stop 'Harbour' --stop 'Pass' --pick m042 --pick m073 --caption 'First light' --caption 'The climb' --cover --apply --job JOB
roughcut scenes outro --theme last-look --title 'Until next time' --motion reduced --apply --job JOB
roughcut scenes intro --remove --job JOB
```

Omit `--apply` to preview the same command first. Add `--cut HASH` using the plan or preview hash to reject changes since review. Applying either end changes the revision, so refresh the plan before applying the other. Reapplying replaces just that scene. Give the full set of desired options each time. Use repeated `--pick` to fix the selection and order. Captions follow that order. With `then-and-now`, verify chronology yourself. Default picks come from the current cut. Use storyboard revisions to restore earlier versions.

- Choose `--motion gentle`, `lively` or `reduced`. For a short film try `--sections title`. For a longer journey try `--sections hook route prints title` and at least two confirmed `--stop` labels. The drawing is schematic. Never infer a route from the theme.
- `--music continuous` uses the film's mix. The first song can start under the opening. Check any warning about a short song. Single-track beat analysis can guide visual changes. Multiple cues do not supply reliable local beats. `--music dedicated --song ID` uses an existing authorized audio item. `--music natural` keeps music off the scene and the scene itself is silent. Remove scenes before rebuilding the score. Recheck dialogue, fades and timing after edits.
- Existing first and last shots stay in place. Ask before omitting either. If trimming or excluding a source, remove or reselect any scene that uses it. Use `--seconds` with `--apply` to change duration. The storyboard's title text remains editable.
- `creator-end-screen` is an optional layout for a film at least 25 seconds long. Use 5–20 seconds and check platform eligibility, including restrictions for made-for-kids videos. Add interactive links separately on the platform.

Chrome or Chromium, Node and FFmpeg are required for MP4 scene capture. A fresh Remotion project keeps the layers editable. Check the loss report when exporting to another editor. Inspect long titles, local fonts and portrait framing at delivery size.
