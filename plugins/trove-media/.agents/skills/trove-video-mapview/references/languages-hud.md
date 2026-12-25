# Multilingual Maps, Region Units & HUD Themes

## 1. Single-Language Default vs. Bilingual Labels
- By default (`"bilingual": false`), map tiles, stop pins, and HUD labels render strictly in `trip.language` (using `stop.name`).
- Set `"bilingual": true` (or pass `--bilingual`) to display `${stop.name} · ${stop.localName}` on pins and HUD headers when `localName` differs from `name`.

## 2. Region-Aware Distance Units
- `"units": "auto"` (default) selects **`imperial` (`mi`)** when `region` is `US`, `GB`, `LR`, or `MM`, and **`metric` (`km`)** elsewhere. Override explicitly with `"metric"` or `"imperial"`.

## 3. Curated HUD Themes & Clean-Feed (`--no-hud`)
- **`cinematic-dark` *(default)*:** Deep glassmorphic slate cards (`rgba(9,15,29,0.78)`), cyan/rose progress gradient.
- **`editorial-light`:** Crisp light frosted cards (`rgba(248,250,252,0.90)`) with dark slate typography.
- **`minimal-pill`:** Compact rounded title and progress pills with subtitle hidden.
- **`cartoon`:** Cream title card with a thick brown border. The default with `--style cartoon`; the mode pill and progress card are hidden.
- **`--no-hud` (`hud: false`):** Hides `.hud-overlay` completely for clean map-only 4K editor plates. The stop names and distances on the map are drawn larger, because nothing else names the places. This applies to the MapLibre engine.

## 4. Outro Summary & Airport FIDS Split-Flap Dashboard (`outroSummary`)
Configure `trip.outroSummary` to reveal a summary overlay during the ending overview hold. It renders independently of `--no-hud` so clean-feed map animations can still conclude with a route summary or departure/arrival board:

- **Airport FIDS Split-Flap Dashboard (`"style": "fids"`):** Renders a scalable (via `"scale"`, e.g. `1.5`) dark split-flap telemetry board with header badge, optional SVG/PNG `"logoUrl"` (stored in your project directory), `"airlineName"`, `"title"`, `"routeLabel"`, per-flight rows, and footer `"totalDistanceText"` + `"durationText"`. Each entry in `"flights"` takes `"flightNo"`, `"fromCode"` / `"toCode"` (split-flap IATA codes, e.g. `"PVG"`), `"fromCity"` / `"toCity"` (plain text; `"from"` / `"to"` also work), `"distanceText"`, `"status"` (badge text, default `ARRIVED`), and `"statusType"` (`"arrived"` or `"transit"`, which sets the badge color). Override the footer labels with `"distanceLabel"` and `"timeLabel"`. The board needs at least one flight; without `"flights"` the classic card is shown. Split-flap cells show A–Z, 0–9, and space while flipping, then lock to the target character (any other character, such as `·` or CJK, appears when it locks). Each character steps through an uppercase alphanumeric drum (`55ms` intervals) before locking deterministically with `0.36s` wave stagger.
- **Classic Summary Card (default when `style` is omitted):** Centered compact summary pill showing `"title"`, `"routeLabel"`, `"totalDistanceText"`, `"durationText"`, `"airlineName"`, and optional `"logoUrl"`.
