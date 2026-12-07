# Commentary and audio

`voice.provider` selects `edge`, `say` or `file`. Edge sends narration to its online TTS
service. Use `say` on Mac for offline synthesis, or supply prerecorded files. No voice
backend is required when the storyboard contains no narration.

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

For offline Mac speech set `provider: say` and `say_voice` for each role. Its word timings
are estimates; align decisive cues by ear or supply timings. File clips can supply a word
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
