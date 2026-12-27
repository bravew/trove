# B-Roll, Host Intros, Motion Graphics & Color Matching Guide

## 1. Authenticity-First B-Roll Decision Tree

Food audiences immediately spot synthetic food replacing the host's real cooking. Follow this strict rule:

1. **NEVER replace hero dish shots** (your real dough rise, real browning, real finished plate, or real bite reaction) with AI-generated food.
2. **DO generate B-roll or reframed host intros** when you need:
   - **Ingredient flat-lays / beauty cutaways** missing from raw footage (e.g., flaky pretzel salt, fresh rosemary sprigs, olive oil pour).
   - **Atmospheric / establishing transitions** (e.g., golden dough billowing inside an oven window).
   - **Host intro compositions** blending the user's real finished dish (extracted from their real footage/photo) with an approved torso/host reference in a bright modern kitchen.
   - **Visual bridges** where your dub runs longer than your available raw clip.

---

## 2. Host Intro Framing & Reframing Rules

When the user asks for an intro still/clip holding the finished dish (via `image-generator`):

1. **Preserve Real Food & Exact Reference Details**: Keep the exact crust texture, toppings, parchment-lined pan, and oven mitts from the user's real dish photo, plus the exact outfit and likeness/framing requested by the user.
2. **Follow Framing Preferences**:
   - **Faceless torso/hands crop** (when requested): crop cleanly at the upper chest / collarbones with zero chin/face visible, relaxed arm posture, and both black oven mitts comfortably inside horizontal margins.
   - **Kitchen backdrop**: place the host in front of clean, sunlit modern white shaker cabinets rather than cluttered backgrounds.
3. **9:16 Tight-Crop Rule (Minimal Table / Zero Long Legs)**:
   - On vertical 9:16 intros, place the dish tray right in the middle-to-lower half of the frame (`~42%–94%` from top) with at most a minimal counter sliver beneath the pan (avoid long legs or huge empty foreground tables).
   - Pair with `HeroPhotoReveal` (`scaleStart: 1.30`, `scaleEnd: 1.15`, `zoomOriginY: 24`) so the upper torso stays in the top zone for `TitleCard` typography while the focaccia/dish fills the lower half cleanly with zero corner border gaps during spring shake/sway.

---

## 3. Generating B-Roll (Two Paths)

### Path A: AI Video Plugins (Gemini API Veo / Kling AI)
If the user has `gemini-api` (Veo) or `kling-ai` installed, generate `4–6s` 16:9 (or 9:16) clips directly into `broll_generated/`. Match the user's real camera look in the prompt:
- **Camera & Lighting**: *"Handheld 35mm documentary food photography, warm natural window light from the side, shallow depth of field, cozy home test kitchen counter, subtle natural camera micro-movement, no text, no watermarks."*
- **Action**: Keep motion slow and tactile (steam drifting, oil glistening, herbs scattered slowly)—fast AI motion looks uncanny next to real footage.

### Path B: Local `image-generator` + `render_ken_burns.py` (Zero Extra Plugins)
1. Invoke the built-in `image-generator` subagent to create a high-resolution `16:9` (or `9:16`) photorealistic culinary still saved to `broll_generated/<name>.png`.
   - Always open and inspect the generated image to verify the recipe toppings, posture, face rules, and framing before proceeding.
2. Animate the still into smooth, warm video using [scripts/render_ken_burns.py](../scripts/render_ken_burns.py):
   ```bash
   python3 ${CLAUDE_SKILL_DIR}/scripts/render_ken_burns.py \
     --image broll_generated/rosemary_salt.png \
     --out broll_generated/rosemary_salt.mp4 \
     --duration 4.0 --fps 30 --aspect 16:9 --motion zoom-in --warmth 0.04
   ```
   - Alternate `--motion` across consecutive B-roll clips (`zoom-in`, `pan-right`, `zoom-out`, `pan-left`).
   - Use `--aspect 9:16` when building assets for `FoodShort9x16`.

---

## 4. Color & Texture Matching

If generated B-roll looks slightly cooler or flatter than the user's real kitchen footage, harmonize it with a lightweight FFmpeg pre-grade before placing it in `remotion/public/`:

```bash
ffmpeg -i broll_generated/raw_broll.mp4 \
  -vf "eq=contrast=1.04:saturation=1.08:brightness=0.01,colorbalance=rs=0.03:gs=0.01:bs=-0.03" \
  -c:v libx264 -pix_fmt yuv420p -crf 18 -c:a copy \
  broll_generated/matched_broll.mp4
```

The default is a high-quality H.264 editing clip. For standalone delivery add `--profile balanced` for HEVC, or choose `compact`, `high` or `master`. `--codec h264` keeps compatibility.

`render_ken_burns.py` already applies a configurable warm grade via `--warmth` (default `0.04`, set `0` to disable).

---

## 5. Remotion Motion Graphic Components

`assets/remotion-template/src/` provides modular transparent overlays and hero layouts driven entirely by `timeline.json`:

| Component | Purpose | Typical Duration / Behavior |
| :--- | :--- | :--- |
| `TitleCard` | Transparent editorial recipe title + doubled circular `ChannelLogo` + `brandColor` series eyebrow | `2.5–3.0s` at intro |
| `ChannelLogo` | Circular cropped channel badge (`border: 3–5px` cream, drop shadow) | `192px`/`164px` Title, `224px`/`176px` End, `136px` 16:9 bug |
| `HeroPhotoReveal` | Animated 9:16 still-photo hero: upper-anchored spring zoom (`zoomOriginY: 24`), pronounced shake/sway, shutter flash, curved arrow, doubled `56px` tilted slogan, sparkles | `2.5–3.5s` on vertical intro (`heroPhoto` clip spec) |
| `ChapterCard` | Transparent numbered step (`01 · MIX & HYDRATE`) with smooth spring slide-in | `2.0–2.5s` at chapter start |
| `IngredientCallout` | Bold transparent text showing exact weight/amount + ingredient name + italic note | `2.5–3.5s` as added |
| `AnnotationPop` | Editorial tip/aside with butter accent tag (`maxWidth: 700` on 9:16) | `1.8–3.4s` |
| `splitStack` (in `FoodVideo.tsx`) | Vertical 2-panel split crop (`top` + `bottom` `CropBox`, `6px` cream divider, subtle `1.04x` zoom) | Wide sliced-dish finales on `FoodShort9x16` |
| `EndCard` | Transparent closing slate with doubled `ChannelLogo`, `brandColor` channel name, headline & CTA | `2.5–6.0s` at finale |

All components adapt automatically between `FoodVideo16x9` (`1920x1080`) and `FoodShort9x16` (`1080x1920`) using the safe-zone tokens in `src/theme.ts`, while `FoodVideo.tsx` renders `ChannelBug` exclusively on 16:9 (`!isVertical` guard).
