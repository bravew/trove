# Sound Effects (`scripts/sfx.mjs`)

`trove-video-mapview` ships a 100% pure-text procedural sound-effects generator (`scripts/sfx.mjs`) with **no bundled binary audio files** so the skill remains text-only.

## 1. Design Philosophy: Pure SFX Only

- **No background music** and **no camera zoom in/out whoosh sweeps**.
- Every cue is anchored strictly to `route.json` timestamps (`intro`, `travel` legs, layover/hub transitions, distance badge pops, landmark sticker reveals, and the ending FIDS board):
  1. **Ambient Room Tone (`addGlobeAirBed`):** Faint `340/360 Hz` bandpassed air bed across the full duration (`route.duration`) so there is never dead digital silence.
  2. **Origin Pin Lock (`addPinLockCue`):** Muted thud + crisp mechanical tick at intro lock-in.
  3. **Per-Leg Mode Bed:**
     - `plane`: Distant Doppler turbine pass-by with automatic L->R or R->L stereo panning inferred from eastbound/westbound longitude delta (or layers `--flyby FILE` when supplied; the clip is taken from the middle of the recording, so any length works).
     - `train`: Smooth high-speed aerodynamic glide + faint rhythmic rail seam pulse.
     - `car`: Subtle low-frequency road/wind cruise bed.
  4. **Distance Badge Micro-Pop (`addUiPopCue`):** Crisp tactile pop synced with each leg's ending distance badge.
  5. **Layover vs. Illustrated Stop Transition:**
     - Illustrated stop (`stop.icon` / `stop.iconUrl`): tactile pop + soft sub thud (`addIllustrationPopCue`).
     - No-icon layover stop: soft pin lock (`addPinLockCue` at `0.72` scale) without hiding the vehicle.
  6. **Final Arrival Reveal & Optional Chime:** Landmark pop (or pin lock), plus a two-tone cabin arrival chime (`--chime FILE` or clean synthesized fallback when the final leg is `plane`).
  7. **Airport FIDS Solari Split-Flap Cascade (`addSplitFlapCascadeCue`):** Staggered dry mechanical L->R clicks automatically timed to `outroStart + POP_IN_SEC + outroPauseSec + 0.50` whenever `route.outroSummary.style === "fids"` (disable with `--no-splitflap`).

## 2. Usage & Provenance

`SKILL_DIR` is the skill directory (the folder holding `SKILL.md`) and `PROJECT` is the trip's project directory.

```bash
# Synthesize pure-SFX stereo 48 kHz WAV matched to route.json duration
node "$SKILL_DIR/scripts/sfx.mjs" --dir "$PROJECT" --out "$PROJECT/audio/sfx.wav"

# Optionally layer external field recordings (CC0 default; CC BY only when credit ships with the video)
node "$SKILL_DIR/scripts/sfx.mjs" \
  --dir "$PROJECT" \
  --out "$PROJECT/audio/sfx.wav" \
  --flyby "$PROJECT/audio/sources/flyby.wav" \
  --chime "$PROJECT/audio/sources/chime.ogg"

# Mux into final video and verify audio stream in QA
node "$SKILL_DIR/scripts/render.mjs" --dir "$PROJECT" --res 4k --fps 60 --codec hevc --audio "$PROJECT/audio/sfx.wav" --out "$PROJECT/out.mp4"
node "$SKILL_DIR/scripts/qa.mjs" --dir "$PROJECT" --video "$PROJECT/out.mp4" --audio --out "$PROJECT/qa"
```

Keep provenance and license files for any external `--flyby` or `--chime` files in `$PROJECT/audio/`. Use CC0 by default, and CC BY only when attribution ships with the finished video. The final FFmpeg pass applies `loudnorm=I=-18:TP=-1.5:LRA=11`, `alimiter=limit=0.89`, a clean tail fade, and `atrim` + `apad=whole_dur` so the `.wav` duration matches `route.duration` to the millisecond and `render.mjs -shortest` never truncates video frames.
