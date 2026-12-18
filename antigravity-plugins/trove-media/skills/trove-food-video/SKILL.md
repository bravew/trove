---
name: trove-food-video
description: "Produce editorial cooking and recipe videos modeled after Bon Appétit's \"Made in House\" style: timed voiceover/dubbing, preserved kitchen ASMR and foley, gap-filling B-roll, transparent Remotion typography and transitions, audible ducked BGM with ASMR drops, and 16:9 + 9:16 Shorts/Reels deliverables. Use for food or recipe video production; for ordinary transcoding or trimming without editorial assembly use trove-ffmpeg, and for cross-language translation dubbing use trove-voice-dub. Use when: create an editorial food video from my cooking footage; edit a recipe video with voiceover and kitchen asmr; turn my cooking footage into a 16:9 video and 9:16 short; add recipe overlays, b-roll, and ducked bgm to cooking video."
license: MIT
compatibility: "Requires Python 3.11+, ffmpeg/ffprobe on PATH, and Node.js 18+ for optional\nRemotion renders. Optional local voice cloning (MLX) and MusicGen BGM run in\nisolated shared user venvs.\n"
metadata:
  trove-category: food
  trove-category-label: Food
---
<!-- AUTO-GENERATED from SKILL.md.tmpl — do not edit directly -->
<!-- Regenerate: bun run build:skills -->
> **Paths:** `[skill-dir]` is the directory that contains this SKILL.md. It is not an environment variable. Replace it with that directory's absolute path (quoted, since it may contain spaces) before you run a command or open a file.


# Editorial Food & Recipe Video Workflow

Produces warm, personality-driven cooking videos modeled after *Bon Appétit*'s *Made in House* series: handheld authenticity, preserved kitchen ASMR/foley, bold transparent typography with `TEXT_SHADOW`, audible genre-matched BGM with intentional ASMR drops, and dual 16:9 YouTube + 9:16 Shorts/Reels deliverables.

`[skill-dir]` is the directory containing this `SKILL.md` (hosts such as Cursor, Codex, OpenCode, and Gemini rewrite it to `[skill-dir]`). Never write job media or renders inside the skill directory; scaffold a dedicated workspace folder for each video project:

```text
<project>/
├── raw_footage/        # Camera clips (kitchen A-roll, overhead, hands-in-bowl)
├── dub/                # Voiceover / dub track(s), cue JSONs, narration script
├── bgm/                # Background music tracks (user-supplied or MusicGen WAV)
├── broll_generated/    # Gap-filling AI B-roll, host hero intros, Ken Burns renders
├── work/
│   ├── manifest.json   # Media audit from probe_media.py
│   ├── sheets/         # 4x3 contact sheets for visual review
│   ├── stills/         # Checkpoint stills rendered before full export
│   ├── timeline_16x9.json
│   ├── timeline_9x16.json
│   └── master_audio.m4a
├── remotion/           # Copied from [skill-dir]/assets/remotion-template/
└── output/             # Final 16:9 and 9:16 MP4 deliverables
```

Keep reusable shared TTS/ASR runtimes, HuggingFace weights, and speaker voice profiles *outside* per-project folders under `$AI_MEDIA_HOME` (`~/.local/share/ai-media/`) and `$HF_HOME` (`~/.cache/huggingface/hub/`).

## Decision Gate: local ML model downloads

Context: Voice cloning (`chatterbox-turbo` or `f5-tts-mlx`), local ASR (`mlx-whisper`), and local MusicGen BGM (`facebook/musicgen-stereo-small`) require installing runtimes and downloading ~1.4 GB model weights into shared `$AI_MEDIA_HOME` / `$HF_HOME`.
Question: How should we source narration and background music if local ML weights or runtimes are not cached yet?
Options:
- A. Ask the user's explicit consent, stating model name, size, and shared target paths, then install into `~/.local/share/ai-media/venvs/` and `~/.cache/huggingface/hub/`.
- B. Use user-recorded voiceover, royalty-free tracks in `bgm/`, or existing cached runtimes without downloading new weights.
Default: B if user stems are supplied; A with explicit confirmation when voice cloning or local BGM generation is requested.

## Stage 0: Creative Intake & Profile Lookup

1. Audit saved speaker profiles before extracting new voice samples:
   ```bash
   python3 "[skill-dir]/scripts/voice_dub.py" list-profiles
   ```
2. Clarify any missing creative inputs upfront (skip items already specified):
   - **Exact real recipe**: exact gram weights/volumes, oven temperature, fold schedule, and bake times so narration and callouts match reality.
   - **Channel branding**: channel name, circular logo image, and hex `meta.brandColor` sampled from the logo (`ffmpeg` pixel crop).
   - **Host intro & kitchen framing**: faceless collarbone/torso-only vs full-face intro, and kitchen backdrop aesthetic (e.g., bright sunlit modern white cabinets).
   - **BGM genre & mood**: e.g., `teen-pop` (upbeat vlog pop), `cozy-jazz`, or `lofi-kitchen`.
   - **9:16 Shorts / Instagram Reels cover rule**: confirm whether Frame 0 should show only the finished dish (no host in the feed cover) before cutting to the animated host reveal.

## Stage 1: Media Audit & Speech Detection

Run `probe_media.py` on `raw_footage/`, `dub/`, and `bgm/` to collect streams, silences, and contact sheets:

```bash
python3 "[skill-dir]/scripts/probe_media.py" \
  --input raw_footage dub bgm \
  --out work/manifest.json \
  --sheets-dir work/sheets \
  --detect-video-speech
```

Open the PNGs in `work/sheets/` to select hero reveals, map dub beats against visual cuts, and plan per-clip `cropX` / `cropXEnd` / `splitStack` framing for 9:16.

## Stage 2: Editorial Timeline (`timeline.json`)

Read [references/editorial-style-guide.md](references/editorial-style-guide.md) and `[skill-dir]/assets/timeline.schema.json`.
- Build a tight arc: Cold Open (or 0.5s dish-only cover on 9:16) → Title Card (`2.5–3s`) → 3–6s J-cut/L-cut steps with max 1 transparent overlay at a time → Climax ASMR music drop → Finale (`splitStack` when slicing wide loaves on 9:16) → End Card (`2.5–6s`).
- Keep `ChannelBug` logo-only (`136px` bottom-right) on 16:9 process steps; `FoodVideo.tsx` automatically hides it on 9:16 (`!isVertical`) so the circular logo appears on start and end cards only.

## Stage 3: Authenticity-First B-Roll & Host Intros

Read [references/broll-and-motion-guide.md](references/broll-and-motion-guide.md). Never replace real finished dishes or cooking steps with synthetic food. Generate stills only for missing flat-lays, establishing oven/oil shots, or reframed host intros built from the user's real dish photo; inspect every generated still before animating via `render_ken_burns.py` or `HeroPhotoReveal` (`scaleStart: 1.30`, `scaleEnd: 1.15`, `zoomOriginY: 24` to fill the lower half and minimize legs/table on 9:16).

## Stage 4: Voice Dubbing, BGM & `-14 LUFS` Mix

Read [references/audio-dub-and-music-guide.md](references/audio-dub-and-music-guide.md).
1. Run `voice_dub.py check` first. Voice cloning needs the speaker's permission: `voice_dub.py synthesize` refuses to run without `--consent-confirmed`, so pass it only once the user confirms that permission. When cloning, pass `--engine chatterbox-turbo` for natural native-English narration even from accented samples, or `--engine f5-tts-mlx`. Save newly extracted voices with `voice_dub.py save-profile`.
2. Generate custom instrumental BGM if needed with `scripts/generate_bgm.py --style teen-pop`.
3. Mix dub + preserved `150 Hz`-highpassed kitchen foley + audible BGM (`--bgm-gain -7.5 --duck-threshold 0.05 --duck-ratio 2.6`), scheduling `--music-drops` and `--foley-boosts` on crunch/sizzle reveals at `-14 LUFS`:
   ```bash
   python3 "[skill-dir]/scripts/mix_audio.py" \
     --dub dub/voiceover.wav --foley work/foley_stem.wav --bgm bgm/teen_upbeat_pop.wav \
     --music-drops "18.5-21.0" --foley-boosts "18.5-21.0:6" --out work/master_audio.m4a
   ```

## Stages 5–7: Remotion Assembly, Inspection & Delivery

Immediately before the first render, state once that Remotion is free for individuals and small teams while companies may need a paid license ([Remotion license](https://github.com/remotion-dev/remotion/blob/main/LICENSE.md)).

1. Copy `[skill-dir]/assets/remotion-template/` into `<project>/remotion/`, install packages (`npm install`), overwrite `remotion/src/timeline_16x9.json` and `remotion/src/timeline_9x16.json` with the project timelines (`FoodVideo16x9` and `FoodShort9x16` each read their own file), and place assets in `remotion/public/`.
2. **Bundle once, inspect stills, then render**:
   ```bash
   cd remotion && npx remotion bundle --out-dir build
   npx remotion still build FoodVideo16x9 ../work/stills/16x9_title.png --frame=200
   npx remotion still build FoodShort9x16 ../work/stills/9x16_title.png --frame=55
   ```
   Verify Frame 0, sway peaks, Title Card, mid-process overlays, and End Card stills for contrast, zero text wrapping/overlap, and accurate `brandColor` / logo visibility.
3. Render final masters with `npx remotion render build <FoodVideo16x9|FoodShort9x16> ... --concurrency=4`, verify streams with `ffprobe` (`h264`, `aac` `48000 Hz` stereo) and `loudnorm` (`-14.0 LUFS`, `<= -1.0 dBTP`), run `trove-video-review` when available, and remove `remotion/build`.
