# Two-host script and voices

`script.yaml` is an ordered list under `dialogue`. `at` names a segment ID from
`build/rundown.yaml`; `src` anchors the line to source seconds (use when the
score changes); `time` places it inside the segment; omission starts it after
the previous line. `interject: true` permits an intentional brief overlap.
`kind: call` enforces a post-outcome placement on a live play.

```yaml
dialogue:
  - {at: intro, host: lead, energy: normal, text: "Welcome to the Regional Final."}
  - {at: e012, host: lead, energy: peak, src: 818.6, kind: call, text: "{host#7} finishes it!"}
  - {at: e012.replay, host: color, energy: calm, text: "Look at the angle on the set."}
  - {at: final, host: lead, energy: calm, text: "That is our final score."}
```

Use `{host#7}` or `{guest#8}` for a player the event ledger identifies,
`{host}` and `{guest}` for team names, `{score}` for the score shown at that
instant. A player's `say` value replaces their name in the spoken version.
Literal proper names are checked against the roster, team names and notes.
Lint warnings for unfamiliar opening words still need a human read.

- Default: Edge, online, with a different voice per host and calm/normal/peak
  rate and pitch. It sends narration text including player names off device.
- Offline Mac: `voice: {provider: say}` in `match.yaml`; natural energy is limited.
- Recorded hosts: `voice: {provider: file}` and `recordings/intro.1.wav`, etc.
  `gamecast script JOB export` prints clip IDs and exact spoken lines.
- Expressive designed voice: `gamecast script JOB voicedub-export` writes
  `build/voicedub/translation.json` and `dub.json` for `voicedub tts --dir
  JOB/build/voicedub --backend mlx-voice-design` on Apple Silicon. Use the
  `trove-voice-dub` skill for that step, then run `gamecast script JOB
  voicedub-import` and set `voice: {provider: file}`. A real speaker's voice
  may be cloned only with that speaker's consent; voicedub requires
  `--consent-confirmed` every run.

For a second language, translate the verified script and re-synthesise it.
Do not transcribe or translate an unverified score. Check every speaker's
pronunciation and the preview by ear before delivery.
