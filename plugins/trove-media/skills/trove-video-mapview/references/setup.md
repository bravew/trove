# Setup, API Keys & Project Files

## 1. Runtime
- **Node.js 20+**, **ffmpeg** and **ffprobe** on `PATH`.
  - macOS: `brew install ffmpeg`
  - Windows: `winget install Gyan.FFmpeg` (or `choco install ffmpeg`)
  - Linux: `sudo apt install ffmpeg`
- **Browser:** the scripts look for Chrome, Edge, or Chromium in the usual install locations, then on `PATH`. Set `CHROME_PATH` to override.
- **Dependencies:** `npm ci --prefix "$SKILL_DIR/scripts"` installs `playwright-core` and `three` into `scripts/node_modules`. Run it once per install and again after an update.
- **Headless CI without a GPU:** set `TRAVELMAP_SOFTWARE_WEBGL=1` to use SwiftShader, and `TRAVELMAP_HWACCEL=none` (or `--hwaccel none`) to force software encode and decode.

## 2. Google Maps Key (optional)
Without a key the skill uses MapLibre 3D or `--offline`. To create, restrict, store, and verify a key, follow [google-maps-key.md](google-maps-key.md). Keys resolve in this order: environment variable, OS credential store (`scripts/key.mjs set`), `PROJECT/.env`, `.env` in the working directory. The skill never reads `.env` from its own install directory and never writes a key into `trip.json`, `route.json`, or `index.html`.

Optional: `GOOGLE_MAPS_MAP_ID` for a custom cloud map style.

## 3. Project Directory Layout
```
PROJECT/
├── trip.json            # you write this
├── route.json           # route.mjs
├── index.html           # route.mjs (copied scene; safe to customize per project)
├── .env                 # optional key fallback; git-ignore it and chmod 600
├── audio/               # sfx.wav (built by render.mjs by default, or sfx.mjs) (and any external sources + licenses)
├── city-icons/          # optional: {icon}.png per stop with "icon": "{icon}"
├── models/              # optional: custom .glb referenced by a leg's "modelUrl"
├── preview-1080p.mp4
├── out.mp4
├── CREDITS.txt          # credit lines from references/credits.md
└── qa/                  # qa-report.json, contact-sheet.png, frames/
```

## 4. City Icons
Before building a trip, ask the user whether they have a transparent destination landmark illustration PNG or want you to generate one using an image-generation skill or subagent. Save each transparent RGBA PNG to `PROJECT/city-icons/{icon}.png` and set `"icon": "{icon}"` on the stop (or `"iconUrl"` to any project-relative URL). Stickers render at `528×372` logical px base size (scalable via `outroPopupScale` / `stop.popupScale`), and `outro` automatically shifts the destination 15% lower for clean top headroom. Without a PNG the pin shows its label only; no city icons ship with the skill.

### A venue's logo instead of the pin
Save the logo as a PNG with a transparent background in `PROJECT/city-icons/{logo}.png` and set `"logo": "{logo}"` on the stop: the name only, without folder or ending. It replaces the pin on routes and in pin scenes, on a white plate or, with `"logoGround": "dark"`, on a dark one. `route.mjs` stops when the file is missing or is not a PNG. The cartoon style keeps its own drawings for logos. Use only a logo the user supplied or approved, and never generate one: logos are trademarks.
