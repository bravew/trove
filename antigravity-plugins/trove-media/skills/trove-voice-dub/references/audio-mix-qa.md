# Audio Mixing, Multi-Track MP4 & Measured QA Guide

## Mixing Modes

- **`full-dub`:** Uses Demucs-separated `audio/bgm.wav` (music + SFX without original vocals). Sidechain compression (`threshold=0.03`, `ratio=3`) gently ducks `bgm.wav` whenever dubbed dialogue speaks, keeping music and effects intact.
- **`voiceover`:** Fast keyless fallback when Demucs is skipped or when original speech should remain faintly audible underneath (`volume=0.22` + deeper `sidechaincompress`).

Both modes normalize the final stereo track (`audio/mix.wav`) to `-14 LUFS` / `-1.0 dBTP` via FFmpeg `loudnorm`, followed by `aresample=48000,asetpts=N/SR/TB,apad=whole_len=...,atrim=end_sample=...` so the mastered audio matches source duration to `0.0 ms` drift.

### Outdoor Ambient & Nature Sound Recovery (`recover_ambient_bed`)

In `full-dub` mode, `voicedub mix` compares non-speech gaps between `source.wav` and Demucs `bgm.wav`. When Demucs strips quiet wind, room tone, or wildlife sounds (e.g., birds/geese > `6 dB` drop), `recover_ambient_bed()` automatically builds a subtle continuous ambient bed from the quietest room-tone gap and crossfades full original ambience back into every non-speech gap without leaking source vocals.

## Output Modes (`--output-mode`)

`voicedub mix` supports three packaging modes from the same `-14 LUFS` mastered `audio/mix.wav`:

- **`--output-mode video` (default):** Muxes `out.mp4` with `-c:v copy` and:
  - **Audio Track 1 (`default`):** `<Language> (Dubbed)` (AAC 192 kbps, tagged with ISO-639-2 `language`).
  - **Audio Track 2:** `<SourceLanguage> (Original)` (when `--no-original-track` is not set).
  - **Subtitle Track:** Soft `mov_text` (`target.srt`), or `--subtitles hard` to burn captions into video frames.
- **`--output-mode audio-track` (sidecar soundtrack, no video created):**
  - Exports `<source_stem>.<target_lang>.m4a` by default (or `.mp3`, `.wav`, `.opus`, `.flac` via `--out`).
  - Tagged with ISO-639-2 `language` and `<Language> (Dubbed)` metadata without copying or re-encoding the source video.
  - **Sidecar playback (like `.srt` subtitles):** Place `video.zh.m4a` beside `video.mp4` and select/load it via player audio-track menu (**VLC**: Audio → Audio Track / Add Audio Track; **IINA / mpv**: `--audio-file=video.zh.m4a`; **YouTube Studio**: Multi-Language Audio upload).
- **`--output-mode add-track` (stack languages in one container):**
  - Preserves all existing video, audio, and subtitle streams (`-c:v copy -c:a copy`) in `--video <existing.mp4>` and appends the new language as the next selectable audio track (plus soft subtitle stream if `--subtitles soft`).
  - Outputs `<stem>-multilang.mp4` by default (or updates in-place safely via sibling temp file + atomic `os.replace` when `--out` matches `--video`). Pass `--set-default` to make the newly added language track the default playback track.

## Silence-First Alignment & Relative Dynamics

In Stage 5 (`voicedub align`):

1. Overrunning clips first compress internal TTS silences (`compress_internal_silences`) before touching speech speed, preserving natural articulation.
2. Trailing pauses may be borrowed up to `0.35 s`, keeping speech tempo strictly within `0.85x–1.25x`.
3. Each segment is normalized and matched to its source `energy_rel_db` (`±3.5 dB` clamp) so soft and emphatic lines retain original contrast.

## QA Pass Criteria (`qa/qa-report.json`)

All seven automated checks must pass:

1. `streams_valid`: Output contains valid audio stream (`aac` / PCM / MP3 / Opus / FLAC in `audio-track` mode, or `aac` + video stream in `video`/`add-track` modes).
2. `av_duration_sync`: `|out_duration - source_duration| < 50 ms`.
3. `loudness_compliance`: Integrated loudness between `-18.0` and `-11.0 LUFS`; true peak `<= -0.5 dBTP`.
4. `zero_overlaps`: No same-speaker segment overlaps the following segment (`> 5 ms`); cross-speaker overlaps live on separate per-speaker stems (`audio/dialogue-{speaker}.wav`) and are reported in `metrics.cross_speaker_overlaps`.
5. `stretch_bounds`: Every segment `applied_tempo` is within `0.85x–1.25x` and `status != "needs_retranslation"`.
6. `no_unexpected_dead_air`: Every active dubbed segment window has RMS energy `> -50 dBFS`.
7. `speech_coverage`: No stretch `>= 2.0 s` where the source speaker is audibly talking (`>= -38 dBFS`) while `dialogue-dub.wav` is silent (`< -48 dBFS`). Check what the gap holds before fixing it: missed words need a new segment and translation; a laugh, scream, or other sound with no words belongs in `translation.json` `keep_source`, which `align` renders into `audio/source-kept.wav` and the dialogue track. `metrics.keep_source` lists the kept ranges. Never patch `bgm.wav` by hand to silence this check.

Advisory `warnings[]` also flag severe under-fill (`fill_ratio < 0.60` on talking-head slots `>= 2.5 s`) so overly brief translations can be expanded if tighter visual sync is needed.

## Inspecting `qa/timeline-sheet.png`

Always open `qa/timeline-sheet.png` after running `voicedub qa`:

- **SOURCE track:** Confirms speaker turn coloring and original dialogue energy.
- **DUBBED track:** Green bars (`<= 1.10x`), amber bars (`1.11x–1.25x`), red bars (`> 1.25x` outlier requiring re-translation).
- **FINAL MIX track:** Verifies smooth ducked mix with no flatline dropouts or clipped peaks.
