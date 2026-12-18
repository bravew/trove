# Storyboard contract

Create a job with `playbreak init JOB --source FILE --sport volleyball`, then edit
`JOB/project.yaml`. Init is a draft for inspection, not a finished analysis. Adapt
[the full-round example](examples/volleyball-rally.yaml) after reviewing the footage.
Run commands through the installed skill's uv project, resolved from its SKILL.md;
this works on any harness without a global `playbreak` install. `--help` describes each
command. Paths in project YAML resolve relative to JOB; source may be absolute.

```yaml
source: match.mp4
sport: volleyball
language: en
theme: broadcast-pro
segments:
  - id: opening
    type: title
    duration: 3
    title: PLAY BREAKDOWN
    subtitle: Harbour Hawks vs Valley Storm
  - id: contact
    type: breakdown
    duration: 5
    chapter: {title: THE SECOND BALL}
    tag: slomo
    time: [[0, 20.8], [3, 22.4], [5, 22.4]]
    view: [[0, [960, 540, 1]], [1, [400, 520, 2.1]]]
    vo: {role: analyst, text: 'Watch the second contact. The player is still moving.'}
    overlays:
      - type: ring
        at: '@contact'
        until: end
        target: [350, 680]
        color: highlight
      - type: callout
        at: '@moving'
        target: [350, 680]
        box: [1180, 220]
        text: FEET STILL MOVING
        color: accent
```

The source times above are examples; replace them after inspecting the actual clip.
A fixed duration must accommodate narration; otherwise let duration derive from voice.
Project `segments` is an ordered list. IDs must be unique. Types:

- `title` / `outro`: `title`, `subtitle` over broadcast furniture.
- `live` / `breakdown` / `footage`: source with a time map, zoom and overlays.
- `diagram`: sport court and `diagram.players`, plus overlays in court coordinates.
- `keys`: `items: [{title, text}]` for actionable coaching cues.

## Timing

Segment-local cue values can be numbers, `@word`, `@word#2`, `@word+0.3`, `end-0.5`,
`vo_end+0.2` or `src=22.4`. Word cues depend on generated or supplied word timings.
`time` is a list of `[segment_time, source_seconds]`; repeated source times freeze and
backward source jumps replay. Split at discontinuities when mixing original sound.
`freeze: 22.4` holds one source time. Source values can also be `{frame: 1343}`.
A `view` key is `[time, [cx, cy, zoom]]` in the 1920×1080 design canvas. Zoom interpolates
smoothly. Keep the subject and contact inside the camera window.

A segment's `vo` can be text or `{text, role, at}`. `calls` is a list of `{text, role, at}`
for live narration, or `{text, role, sync: {word, src}}` to place a word at a source event.
Use numeric time-map keys for source-synced calls so their placement is resolvable.

## Overlays

Use `overlays` entries with `type`, `at`, optional `until`, `color`, and the following:

| Type | Fields |
| --- | --- |
| ring / marker / cross | `target: [x,y]` or a track name; ring `radii: [x,y]`, `fill` |
| arrow | `from: [x,y]`, `to: [x,y]` |
| path | `points: [[x,y], ...]` |
| ball / trail | track name in `target`; `trail_seconds`, `head` |
| label / banner / lower_third | `text`, optional `sub`, `box: [screen_x,screen_y]` |
| callout | `target`, `box`, `text`, optional `sub` |
| zone | `points` polygon |
| spotlight | `target` |

A ring's `fill` is `true`, `false` or an opacity from 0 to 1. It defaults to off when the
ring follows a ball track and on otherwise; set `fill: false` for a fixed point over a ball.
`ball` draws a marker dot on the position; `trail` leaves the ball uncovered unless
`head: true`. Default delivery uses `type: trail` with `head: false`; run
`playbreak track JOB fit --id NAME --contacts FRAME ...` for each named ball trail.
A nonempty `tracks/NAME.fit.json` must exist before rendering; tracking alone does not
smooth the path. Open ball rings, callouts and a fading trail keep the actual ball visible.
Use `delivery: {fitted_trails: false}` only for an explicitly requested raw/dot diagnostic.

`space: source` is the default for footage and maps positions through the camera zoom.
`space: court` is the diagram default in sport-profile metres/units. Use `space: screen`
for furniture anchored to the output canvas. Text boxes remain in screen design units.
Use theme color keys (`highlight`, `positive`, `negative`) or hex colors.

## Broadcast layout and transitions

Use chapter plates to separate an earlier recoverable play from the decisive sequence.
Place explanatory panels in screen space away from the ball; use tracked rings and
callouts in source space. Reveal each graphic on its narrated cue, then clear it before
the next point. Keep a live/replay tag, eased `view` keys, a court alternative marked
illustrative and an actionable keys card. Do not replace the package with static captions.

The default theme uses a 0.5-second stinger. Each segment may override it with
`transition: {type: stinger, duration: 0.5}`, `flash` or `cut`. Camera pans and zooms ease
between `view` keys. Inspect motion across both sides of each cut, especially into a freeze.

## Portrait coaching storyboards (`portrait-coach`)

For vertical coaching shorts (`output.profile: portrait-coach`, default
`1080x1920`, any aspect from 1:1 to 9:21), see [portrait](portrait.md) and adapt
[the portrait volleyball example](examples/portrait-coaching.yaml) or
[the no-XYZ basketball variant](examples/portrait-coaching-no-xyz.yaml). Portrait
segments use `pane` (`board`, `flight`, `detail`, `drill`, `checklist`), `crop`, `event`,
`earlier`, `optional`/`priority`, `hold`, and closing beats (`outcome`, `team`, `player`,
`drill`, `cue`) instead of the landscape-only keys (`overlays`, `diagram`, `transition`,
`view`, `zoom`, `enhance`), which `playbreak check` rejects under `portrait-coach`.

## Commands

```bash
playbreak doctor
playbreak probe JOB sheet --start 0 --end 24 --step 2
playbreak probe JOB grid --at 22.4
playbreak probe JOB zoom --start 21 --end 23 --step 0.1 --center 380 520 --zoom 2
playbreak check JOB
playbreak voice JOB                 # --provider offline | say | sapi | mlx | kokoro | file
playbreak preview JOB --require-voice
playbreak preview JOB --motion --quality draft   # portrait-coach voiced motion preview (output aspect)
playbreak render JOB --size 4k --fps 30          # or --size 1080x1920 --fps 30 for portrait-coach
playbreak mix JOB
playbreak qa JOB                                 # portrait-coach also accepts --preview build/preview.mp4
```

`build JOB` runs voice, render, mix and QA (portrait-coach also accepts `--keep-rejected`).
Inspect previews before running a full export. Landscape artifacts: `build/video-silent.mp4`,
`build/final.mp4`, `qa/report.json` and `qa/contact-sheet.jpg`. Portrait-coach adds
`build/manifest.json`, `build/final.srt`, `build/preview.mp4`, `build/diagnostic-silent.mp4`
(explicit silent diagnostic only), `qa/preflight.json`, and Reels/LinkedIn masked sheets.
Custom flags and supported track options are in subcommand `--help`.
