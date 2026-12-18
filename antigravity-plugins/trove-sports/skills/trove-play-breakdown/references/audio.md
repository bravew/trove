# Commentary and audio

`voice.provider` selects `edge` (online), `offline`, `say`, `sapi`, `mlx`, `kokoro` or
`file`. Edge sends narration to its online TTS service. Narration is on by default, even
when the user only says "analyse this play". Write live `calls` and analyst `vo`, present
the exact script, then synthesize and mix. If Edge fails or the user is offline, use
`--provider offline` (the installed macOS or Windows voice), or a local model; see
[offline voice](offline-voice.md). Otherwise use supplied files or report the missing
backend. Do not deliver silence as an unnoticed fallback. A text-only diagnostic needs
explicit user intent and `delivery: {narration: false}` in project.yaml.

```yaml
voice:
  provider: edge
  roles:
    pbp: {voice: en-US-GuyNeural, rate: '+16%', pitch: '+5Hz'}
    analyst: {voice: en-US-RogerNeural, rate: '+10%', pitch: '+2Hz'}
```

Listen to a sample before a long render. Faster rate and pitch alone do not guarantee a
convincing live call; write short phrases with natural emphasis and pauses. Analyst speech
should leave room to see the movement. Verify names and pronunciations before synthesis.

For offline Mac speech set `provider: offline` and `say_voice` for each role. Offline word
timings are estimates; align decisive cues by ear or supply timings. File clips can supply a word
JSON list with `{w, t, d}` in seconds. Clip IDs are the segment ID for `vo`, and
`SEGMENT.1`, `SEGMENT.2` for live `calls`.

```yaml
voice:
  provider: file
  files:
    contact:
      audio: commentary/contact.wav
      words: commentary/contact.words.json
```

The mixer places commentary on the segment timeline and follows playable source-time
intervals for venue audio. Only `live` segments carry it by default (`audio.live_bed`).
Replays and freezes are commentary only, because venue sound slowed with the picture turns
shouts and whistles into a distracting drone. If the user wants it, raise
`audio.replay_bed` or `audio.room_tone`, or set `audio: {bed: 0.2}` on one real-time
segment. Duck venue sound under voice and use transitions sparingly.
Final output should have a stable integrated loudness (default -16 LUFS) with headroom.
Inspect QA's measured loudness/peaks and listen at transitions; silence detection may
flag an intentional freeze or an unvoiced diagram. Report that distinction explicitly.

## Portrait coaching shorts

These rules apply only with `output.profile: portrait-coach`.

**Script review.** Show the exact narration and get it approved before synthesis. Keep the
observed `beat: outcome`, then close with `team`, `player`, `drill` (with `reps` and
`target`) and `cue`. The closing items are recommendations, so word them as advice and
keep them apart from what the footage shows. Each `instruction` is at most 80 characters
(40 in unspaced scripts), and the final list stays up for at least three seconds.

**Voice.** Portrait defaults to a brisk reporter read: Edge `rate: +18%`, `say_rate: 205`,
`windows_rate: 2`, `kokoro_speed: 1.12`, and MLX Qwen3-TTS `instruct` (fast-paced sports
reporter with short pauses and edge silence trimming). Role settings in the project or theme
win, `voice.style: neutral` turns the reporter defaults off, `voice.pronounce` maps phonetic
spellings for TTS only (captions and SRT keep the authored spelling), and an optional
role `tempo` (`0.85..1.25`) sets synthesis playback speed before budgeting. Supplied files
keep their own pace. With local MLX, set the role's `takes: 3` (or more) to keep the
clearest, tightest of several seeded reads (see [offline voice](offline-voice.md)).

**Script style.** Write the whole short as one connected commentary before dividing it
into segments. Explain how one touch leads to the next, then connect the coaching advice
to what happened. Use natural sentences with a mix of lengths and brief transitions such
as "but", "that leaves" and "on the next touch". Avoid a string of isolated calls or spoken
section labels such as "Team fix" and "Player fix". Read it aloud across each segment
boundary. Remove filler such as "as you can see" and unsupported judgments. Keep clauses
short enough for captions, and include the spoken words that drive visual cues.

**Timing.** Every take is reported as `provider` (Edge word boundaries), `supplied` (your
words file, which must spell the script), `aligned` (offline local `faster-whisper` alignment
when installed with a local cached Whisper snapshot, giving real word-by-word caption
highlights on local MLX/Kokoro/system voices), or `estimated`. Estimated takes get phrase
captions with no word highlight, and their whole audio length is reserved. Editing the
text, voice settings or audio makes a take stale; run `playbreak voice` again. Supplied
takes are fingerprinted by content, so the job folder can move.

**Fitting the duration.** `portrait.frames` is exact. Speech is never cut or sped up to
fit. If it is too long, the error gives the deficit: shorten the script. Mark a whole
extra segment `optional: true` with an integer `priority` (higher is kept first); it is
dropped with its audio and captions when it does not fit, and the report lists it. Mark a
`freeze` segment `hold: true` to absorb unused frames. After a drop, a frozen `cue`
segment absorbs them by default.

**Names.** `portrait.names` maps subject IDs to aliases. Only the `portrait.focus`
aliases may appear in narration, on-screen text, captions or SRT, and narration may say
them `portrait.mentions` times (default 1). A segment that cites an event may name the
focus player only if that event is confirmed as theirs, except in the closing beats. The
check reads configured aliases in text. It cannot see names on jerseys, scoreboards or
burned-in graphics, so review the footage and set `embedded_names: true` on segments that
need a second look.

**Captions and mix.** Captions and SRT are cut from the retained script. Portrait masters
to -14 LUFS with a -1 dBTP ceiling and leaves 1 dB of headroom for AAC
(`audio.target_lufs`, `audio.true_peak`, `audio.aac_headroom`). Listen to the whole mix
before delivery. A silent diagnostic has no speech, captions, venue sound or effects.
