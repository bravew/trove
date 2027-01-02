# Sound Effects (`scripts/sfx.mjs`)

`trove-video-mapview` bundles compact (`~440 KB` total) open-licensed `48 kHz` stereo Opus/Ogg default sound effects under `assets/sfx/` (`ATTRIBUTION.md`), plus deterministic pure-Node fallbacks (`--synth-only`). Two bundled recordings are CC BY 4.0, so a video that uses them must credit their authors; the lines are in [credits.md](credits.md). `--synth-only` uses no recordings and needs no credit.

## 1. Design Philosophy: Pure SFX Only

- **No background music**, **no ambient ocean-wave noise**, **no arrival pop/chime spikes**, and **no car engine crank/start sounds** (driving-only cruise).
- Every cue is anchored directly to `route.json` timestamps:
  1. **Per-Leg Mode Sound (using bundled `assets/sfx/` by default):**
     - `plane` (`assets/sfx/plane-flyby.ogg`, `CC BY 4.0`): Jet pass-by with automatic L->R or R->L stereo panning inferred from eastbound/westbound longitude delta (or override with `--flyby FILE`).
     - `train` (`assets/sfx/train-cruise.ogg`, `CC0`): Steady electric EMU rail cruise (or override with `--train FILE`).
     - `car` (`assets/sfx/car-driving.ogg`, `CC BY 4.0`): Steady 68 MPH highway pavement driving cruise with balanced L/R stereo (`0.0 dB` balance) and zero engine crank/start noise (or override with `--car FILE`).
     - `ship` (`assets/sfx/ship-cruise.ogg`, `CC BY 4.0`): Steady engine rumble and hull wake for the whole leg, with a synthesized horn at departure (or override the recording with `--ship FILE`).
  2. **Warm Wooden Marimba Board Show & Hide (`board-show.ogg` / `board-hide.ogg`, `CC0`):**
     - Travel-friendly rosewood marimba reveal (`C5 → G5`) and softer lower settle touch (`G4`) triggered automatically when any rendered landmark sticker (`city-icons/*.png` or `stop.iconUrl`) appears and dissolves (disable with `--no-board-sfx` or override with `--board-show` / `--board-hide`).
  3. **Optional Cabin Chime (`--chime FILE`):** Included only when explicitly passed via `--chime`.
  4. **Airport FIDS Solari Split-Flap Cascade (`addSplitFlapCascadeCue`):** Staggered dry mechanical L->R clicks automatically timed to `outroStart + POP_IN_SEC + outroPauseSec + 0.50` whenever `route.outroSummary.style === "fids"` (disable with `--no-splitflap`).

## Cartoon sounds

A cartoon map uses synthesized sounds instead of the recordings, so they need no credit:

| Vehicle | Sound |
| --- | --- |
| Car | Beep-beep, putt-putt engine |
| High-speed train | Two-tone horn, rising whine, rail joints, arrival chime |
| Classic train (`"vehicle": "classic"`) | Whistle chord, chuffs that quicken |
| Cruise ship | Two deep blasts, sea, gulls |
| Boat (`"vehicle": "boat"`) | Toots, outboard, splashes |
| Plane | Whoosh, propeller drone, seat-belt chime |

Weather adds a quiet bed (very faint rain, wind and bells for snow, birds for clear) and thunder after each
flash. `--style real` uses the recordings instead; a recording given by name, such as `--train`,
also replaces the cartoon voice.

## 2. Usage

`SKILL_DIR` is the skill directory (the folder holding `SKILL.md`) and `PROJECT` is the trip's project directory.

```bash
# Build pure-SFX stereo 48 kHz WAV using bundled default assets in assets/sfx/
node "$SKILL_DIR/scripts/sfx.mjs" --dir "$PROJECT" --out "$PROJECT/audio/sfx.wav"

# Optionally override any cue or force pure-JS synthesis (--synth-only)
node "$SKILL_DIR/scripts/sfx.mjs" \
  --dir "$PROJECT" \
  --out "$PROJECT/audio/sfx.wav" \
  --flyby "$PROJECT/audio/sources/flyby.wav" \
  --train "$PROJECT/audio/sources/train.ogg" \
  --car "$PROJECT/audio/sources/car.wav" \
  --ship "$PROJECT/audio/sources/ship.wav"

# Render: muxes audio/sfx.wav by default (built on demand if missing or older than route.json)
node "$SKILL_DIR/scripts/render.mjs" --dir "$PROJECT" --res 4k --fps 60 --codec hevc --out "$PROJECT/out.mp4"
# QA expects the audio stream by default
node "$SKILL_DIR/scripts/qa.mjs" --dir "$PROJECT" --video "$PROJECT/out.mp4" --out "$PROJECT/qa"
```

SFX is the default: `render.mjs` and `qa.mjs` both assume an audio stream. Pass `--no-audio` to both for a silent video, or `--audio <file>` to `render.mjs` to mux a different track.

The final FFmpeg pass applies `loudnorm=I=-18:TP=-1.5:LRA=11`, `alimiter=limit=0.89`, a clean tail fade, and `atrim` + `apad=whole_dur` so the `.wav` duration matches `route.duration` to the millisecond and `render.mjs -shortest` never truncates video frames.
