# Editorial Style Guide (*Bon Appétit* "Made in House" Grammar)

Modeled on *Bon Appétit*'s *Made in House* format (e.g., *No-Knead Focaccia*): warm, tactile, slightly cheeky, documentary-feeling cooking videos where human personality and real kitchen textures shine alongside bold, transparent editorial typography.

---

## 1. Narrative Arc & Pacing

| Segment | Typical Length | Purpose & Vibe |
| :--- | :--- | :--- |
| **Cold Open Hook** | 0.5–8s | Immediate visual payoff (golden crust tear, olive oil shimmer, dish close-up). On 9:16 Instagram Reels/Shorts, keep Frame 0 strictly dish-only (0.5s cover), then cut into the dynamic host reveal. |
| **Title Card** | 2.5–3.0s | Circular channel logo + logo-matched `brandColor` series eyebrow + serif recipe title/subtitle with transparent drop-shadow treatment. |
| **Setup & Ingredients** | 15–30s | Tactile ingredient prep, handheld close-ups, bold transparent `IngredientCallout` typography synced to exact recipe amounts. |
| **Core Technique Chapters** | 3–6s per shot | Numbered `ChapterCard` beats for major recipe phases (e.g., *01 · Mix & Autolyse*, *02 · Fold & Rise*, *03 · Dimple & Bake*). |
| **Montage / Wait Beats** | 1.5–3s cuts | Snappy jump cuts during folds, proofing, or rising time-lapses paired with energetic BGM. |
| **Climax & ASMR Reveal** | 6–12s | Drop music out for 1.5–3s to spotlight crust crackle, knife crunch, or steam rising, then bring music back warmly. |
| **Tasting & End Card** | 2.5–15s | Authentic bite/crumb reveal (use 2-panel `splitStack` for wide sliced dishes in 9:16), followed by a crisp transparent `EndCard` with doubled channel branding. |

---

## 2. Cutting & Camera Grammar

- **J-Cuts & L-Cuts**: Lead the next scene's kitchen sound or dub sentence by `0.3–0.6s` before the picture cuts (J-cut), or let the spoken thought finish over the start of the next shot (L-cut).
- **Comedic / Emphasis Punch-Ins**: On dry jokes, key tips, or "wait—don't skip this" moments, apply a subtle `1.06x` to `1.12x` digital scale punch-in (`punchIn: true` in `timeline.json`).
- **Embrace Kitchen Reality**: Do not cut out small human moments if they add warmth—punctuate them with a crisp `AnnotationPop` or a brief `musicDrop`.
- **Shot Variety Rule**: Avoid cutting between two identical focal lengths consecutively. Alternate **Wide (kitchen context)** → **Medium (torso + hands)** → **Macro (texture/sizzle/dimpling)**.

---

## 3. Color, Typography & Channel Branding Tokens

Warm editorial print-meets-kitchen palette (defined in `remotion-template/src/theme.ts`):

| Token | Hex | Usage |
| :--- | :--- | :--- |
| `cream` | `#FAF5EC` | Primary editorial headline text, split-stack divider, circular logo border |
| `espresso` | `#1F1A17` | Canvas fallback, text-shadow base |
| `terracotta` | `#C8553D` | Optional warm accent highlights |
| `sage` | `#5C7A5B` | Secondary herb accents |
| `butter` | `#E8B858` | Default highlight tags, quantities, tilted intro slogans (`FRESH OUT THE OVEN`), fallback `brandColor` |
| `meta.brandColor` | e.g. `#FA7DB9` | **Logo-sampled channel hex color** applied to the channel name on `TitleCard` & `EndCard` |

- **Transparent Overlays (No Boxes)**: All text overlays (`TitleCard`, `ChapterCard`, `IngredientCallout`, `AnnotationPop`, `EndCard`) use `backgroundColor: "transparent"` backed by high-contrast `TEXT_SHADOW` (`0 4px 18px rgba(0, 0, 0, 0.82), 0 1px 4px rgba(0, 0, 0, 0.95)`) so kitchen footage stays unobstructed.
- **Display Font**: High-contrast editorial serif (`Playfair Display`, `Georgia`, `Times New Roman`).
- **Body / UI Font**: Clean geometric sans (`Inter`, `Helvetica Neue`, Arial) in bold tracked uppercase for channel names, chapter tags, and slogans.
- **Doubled Branding & Process Type Scales**:
  - **`TitleCard` branding**: Circular logo `192px` (16:9) / `164px` (9:16); channel series text `56px` (16:9) / `52px` (9:16).
  - **`EndCard` branding**: Circular logo `224px` (16:9) / `176px` (9:16); channel name `52px` (16:9) / `48px` (9:16).
  - **Making-process callouts**: Mobile-readable `2×` scales (`IngredientCallout`: `104px`/`76px` display, `76px`/`58px` amounts, `56px`/`44px` notes; `AnnotationPop`: `72px`/`56px` text, `44px`/`36px` tag; `ChapterCard`: `108px`/`84px` numbers, `84px`/`64px` titles).
- **16:9 vs. 9:16 Logo Visibility Rules**:
  - **16:9 Widescreen**: Show the **circular logo only** (no text label) as a large `136px` bottom-right `ChannelBug` during the making process (`opacity: 0.92`), plus full logo + text on `TitleCard` and `EndCard`.
  - **9:16 Vertical**: **Hide** `ChannelBug` during the making process (`!isVertical` guard in `FoodVideo.tsx`), keeping the circular logo + `brandColor` channel text cleanly on `TitleCard` (start) and `EndCard` (end) only.

---

## 4. Graphic Restraint Rules

1. **One Overlay at a Time**: Never stack an `IngredientCallout` and an `AnnotationPop` on screen simultaneously.
2. **Protect the Dish**: Keep `IngredientCallout` in the bottom-left and `AnnotationPop` in the top-right (`maxWidth: 700` on vertical so wide lines never stretch too far left).
3. **Verify Exact Recipe Details**: Never guess flour/water weights, yeast grams, oven temperature, or bake times—bind every ingredient badge and annotation directly to the user's verified recipe.
4. **Sample Channel Color Directly**: Extract the dominant signature hex color from the user's circular logo image (e.g., via `ffmpeg` pixel crop) rather than guessing approximate hues.

---

## 5. Transition Taxonomy

| Transition | Duration | When to Use |
| :--- | :--- | :--- |
| **Hard Cut / J-Cut** | `0s` | Continuous actions, dialogue pacing, snappy prep montages. |
| **Warm Fade (`fade`)** | `0.25–0.30s` | Time-skips (overnight cold proof, bake intervals), intro-to-process cuts. |
| **Editorial Slide (`slide`)** | `0.30–0.35s` | Moving between prep stations or pan transfers. |
| **Crisp Wipe (`wipe`)** | `0.30s` | Before/after reveals (dimpled raw dough → golden baked focaccia). |

---

## 6. 9:16 Shorts & Instagram Reels Rules (`1080x1920`)

1. **Safe Zones**: Top `>= 180px`, Bottom `>= 320px`, Right `>= 140px`, Left `>= 64px` (with vertical `TitleCard` using `padding: "135px 72px 320px 72px"` when paired with a centered middle-frame dish hero).
2. **Frame 0 Cover Rule**: Start with `0.5s` of bright baked bread/dish close-up before cutting to the host so Instagram/Shorts feed thumbnails lead with appetizing food rather than a person.
3. **Hero Framing (`HeroPhotoReveal`)**: Keep the dish gripped in front of the torso at center-screen with minimal table/legs (`scaleStart: 1.30`, `scaleEnd: 1.15`, `zoomOriginY: 24`), pronounced spring shake/sway, shutter flash, sparkles, curved hand-drawn arrow, and doubled `56px` tilted slogan (`FRESH OUT THE OVEN`).
4. **Dish-Centered Horizontal Panning**: Inspect raw 16:9 shots and set per-clip `cropX` and `cropXEnd` (`0`–`100%`) so hands, mixing bowls, and sheet pans stay centered throughout every vertical clip.
5. **Two-Panel `splitStack` Finale**: When slicing or plating a wide loaf/pan horizontally on 16:9 source footage, stack two cropped panels vertically (`top` + `bottom` `CropBox` separated by a `6px` `#FAF5EC` divider) and align the `EndCard` neatly inside the lower panel below the divider.
