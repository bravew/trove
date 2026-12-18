# Scoreboard, cards and transitions

`live-broadcast` extends the `broadcast-pro` playbreak theme. The scoreboard
shows host and guest in their colours, current score, and set/quarter/period.
It changes only when a logged point happens. The opening, matchup, lineup,
recap and final cards use local or approved generated backgrounds, but all
names, logos and scores are rendered locally.

`match.yaml` can override scene transitions:

```yaml
transitions:
  replay_in: {type: stinger, text_key: replay, duration: 1.0}
  replay_out: {type: stinger, text_key: back_to_live, duration: 1.0}
  scene: {type: logo, mark: game, duration: 0.7}
  rally: {type: cut}
  period: {type: logo, mark: both, duration: 1.5}
```

A logo wipe covers the entire frame at the cut. A `stinger` is a full-frame
diagonal wipe with a localised label; one second gives the viewer time to read
"REPLAY" or "BACK TO LIVE". A logo transition uses the scoring team's logo,
then the game logo, then the team's short name in its colour. Missing logos
never stop the render. Plain footage segment joins between consecutive plays
cut by default to avoid a logo every few seconds.

Every replay also carries a persistent indicator: the `slomo` tag at the top
right, a progress rail across the bottom, and the playback speed (for example
"SLOW MOTION 0.4×"). Set `replay: {progress: true, speed_label: true}` in the
theme or `theme_overrides` to change it. The replay segment records its own
`speed`, so the label matches the time map. The lineup card is titled "ROSTER"
and lists every rostered player up to 14 per side; read the names from
`match.yaml`, never from the footage.

Transition audio defaults to `audio.transition_sound: swell`, a short
low-frequency swell under the venue sound. `whoosh` restores the older noise
sweep and `none` removes it; keep the level low enough that the cut stays
softer than the play.
The narrator must not start a result call before the contact happens on screen.
Replays use native pixels, a slower source-time map and no time-warped venue
sound. Inspect ball, arms and contacts against the original frames before
using interpolated slow motion. An optional `focus: [x, y]` on the event
zooms into that location; leave it out when tracking is uncertain.

For a supplied video transition, set `clip: brand/transition.mp4` in the
transition config. The clip must include its alpha channel; otherwise it
covers the game throughout the transition. Supplied audio stings are used
only when the provider has permission. Always watch a motion preview of
replay entry and exit at the final size.
