# Scoreboard, cards and transitions

`live-broadcast` extends the `broadcast-pro` playbreak theme. The scoreboard
shows host and guest in their colours, current score, and set/quarter/period.
It changes only when a logged point happens. The opening, matchup, lineup,
recap and final cards use local or approved generated backgrounds, but all
names, logos and scores are rendered locally.

`match.yaml` can override scene transitions:

```yaml
transitions:
  replay_in: {type: logo, mark: play, label_key: replay, duration: 0.8}
  replay_out: {type: logo, mark: game, duration: 0.5}
  scene: {type: logo, mark: game, duration: 0.7}
  rally: {type: cut}
  period: {type: logo, mark: both, duration: 1.5}
```

A logo wipe covers the entire frame at the cut. A replay stinger uses the
scoring team's logo, then the game logo, then the team's short name in its
colour. Missing logos never stop the render. Plain footage segment joins
between consecutive plays cut by default to avoid a logo every few seconds.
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
