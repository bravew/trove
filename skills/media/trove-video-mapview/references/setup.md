# Setup, API Keys & Project Files

## 1. Runtime
- **Node.js 20+**, **ffmpeg** and **ffprobe** on `PATH`.
  - macOS: `brew install ffmpeg`
  - Windows: `winget install Gyan.FFmpeg` (or `choco install ffmpeg`)
  - Linux: `sudo apt install ffmpeg`
- **Browser:** the scripts look for Chrome, Edge, or Chromium in the usual install locations, then on `PATH`. Set `CHROME_PATH` to override.
- **Dependencies:** `npm ci --prefix "$SKILL_DIR/scripts"` installs `playwright-core` and `three` into `scripts/node_modules`. Run it once per install and again after an update.
- **Headless CI without a GPU:** set `TRAVELMAP_SOFTWARE_WEBGL=1` to use SwiftShader, and `TRAVELMAP_HWACCEL=none` (or `--hwaccel none`) to force software encode and decode.

## 2. Google Maps 3D Key
1. In Google Cloud Console, create an API key and enable **Maps JavaScript API** and **Map Tiles API**. **Routes API** is optional and improves car and rail routing.
2. Attach a billing account.
3. Do not add an HTTP referrer restriction that blocks `http://127.0.0.1:*`; the renderer serves the scene locally.
4. Provide the key in one of these places (first match wins; an already-set variable is never overridden):
   - the shell environment: `GOOGLE_MAPS_API_KEY=...`
   - `PROJECT/.env`
   - `.env` in the current working directory
5. Optional: `GOOGLE_MAPS_MAP_ID` for a custom cloud map style.

The key is served to the local page at runtime only. It is never written to `trip.json`, `route.json`, or `index.html`, and the skill never reads `.env` from its own install directory.

Google Maps Platform free monthly caps (per SKU, subject to change): about 5,000 3D map loads, 10,000 Dynamic Maps loads, and 10,000 Routes API (Essentials) calls.

## 3. Project Directory Layout
```
PROJECT/
├── trip.json            # you write this
├── route.json           # route.mjs
├── index.html           # route.mjs (copied scene; safe to customize per project)
├── .env                 # optional, holds GOOGLE_MAPS_API_KEY
├── city-icons/          # optional: {icon}.png per stop with "icon": "{icon}"
├── models/              # optional: custom .glb referenced by a leg's "modelUrl"
├── preview-1080p.mp4
├── out.mp4
└── qa/                  # qa-report.json, contact-sheet.png, frames/
```

## 4. City Icons
Set `"icon": "kyoto"` on a stop to show `PROJECT/city-icons/kyoto.png` (a transparent PNG) beside its pin, or set `"iconUrl"` to any project-relative URL. Without a PNG the pin shows its label only. No icons ship with the skill.
