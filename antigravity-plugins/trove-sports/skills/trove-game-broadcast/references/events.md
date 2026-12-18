# Score and event ledger

A provider timestamp CSV should have `time,team,type` and may have `player`,
`highlight`, `start`, `end`, `period`, `points`, and `note`. `time` may be seconds
or `m:ss`. Import writes `events.yaml`; review the candidate windows and marks,
then set `confirmed: true` after comparing the scoreboard or provider scoresheet.
`--confirmed` on import is only for a list the provider already verified.

```yaml
- id: e012
  src: [812.4, 821.0]
  peak: 818.6
  type: kill
  team: host
  player: 7
  id_confidence: provided       # or seen, when the jersey is readable
  set: 1
  score: {host: 14, guest: 11} # optional check against the computed result
  highlight: 3                 # 0-1 no replay, 2 one replay, 3 slow-motion zoom
  focus: [960, 540]            # optional design-canvas point for replay zoom
  confirmed: true
```

Volleyball's `set` is derived by counting confirmed points to the win-by-two
threshold (25, deciding set 15); `score` checks the current *point* score.
Basketball accepts `period` 1–4 and beyond for overtime, with 1/2/3-point
events. The scoreboard on an event holds the pre-play score until `peak`, then
shows the post-play score. A final score that differs from the computed tally
blocks the rundown unless partial footage is marked:

```yaml
opening: {score: {host: 12, guest: 9}, sets: {host: 1, guest: 0}, period: 2}
```

Or insert `{type: gap, score: {host: 19, guest: 20}, set: 2}` in the list before
the first event after missing footage. Do not make up the intervening plays.
A partial final card is marked "score at end of footage", and player totals
are labelled "from logged plays". Counts do not include unlogged events.
`gamecast scan JOB` only proposes audio/cut moments for inspection; recall
must be measured on real footage before it is treated as a search aid.
