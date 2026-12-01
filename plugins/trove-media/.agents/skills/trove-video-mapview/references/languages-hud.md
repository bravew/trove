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
- **`--no-hud` (`hud: false`):** Hides `.hud-overlay` completely for clean map-only 4K editor plates.
