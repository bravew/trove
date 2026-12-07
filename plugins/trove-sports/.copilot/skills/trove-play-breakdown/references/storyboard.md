# Storyboard contract

Create a job with `playbreak init JOB --source FILE --sport volleyball`, then edit
`JOB/project.yaml`. Run commands through the skill's uv project. `--help` describes each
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
`head: true`.

`space: source` is the default for footage and maps positions through the camera zoom.
`space: court` is the diagram default in sport-profile metres/units. Use `space: screen`
for furniture anchored to the output canvas. Text boxes remain in screen design units.
Use theme color keys (`highlight`, `positive`, `negative`) or hex colors.

## Commands

```bash
playbreak doctor
playbreak probe JOB sheet --start 0 --end 24 --step 2
playbreak probe JOB grid --at 22.4
playbreak probe JOB zoom --start 21 --end 23 --step 0.1 --center 380 520 --zoom 2
playbreak voice JOB
playbreak preview JOB
playbreak render JOB --size 4k --fps 30
playbreak mix JOB
playbreak qa JOB
```

`build JOB` runs voice, render, mix and QA. Inspect previews before using it for a long job.
Default artifacts: `build/video-silent.mp4`, `build/final.mp4`, `qa/report.json` and
`qa/contact-sheet.jpg`. Custom flags and supported track options are in subcommand help.
