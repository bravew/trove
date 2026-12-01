# Google Maps API Key: Setup, Storage & Safety

The key is optional. Without one the skill renders with free MapLibre 3D (online) or the built-in offline renderer. A key adds Google's photorealistic 3D imagery, Google rail and driving routes, and Google geocoding.

`SKILL` below means the skill directory (the folder holding `SKILL.md`).

## 1. Rules for the agent

- **Never ask the user to paste the key into chat.** Chat transcripts are stored and may be logged. The user types the key into their own terminal, at a hidden prompt.
- **Never put a key in a command line you run**, in `trip.json`, `route.json`, `index.html`, any file under `SKILL`, or a shell profile kept in a dotfiles repository.
- **Check with `node "SKILL/scripts/key.mjs" status`.** It prints only the last four characters and where each key came from. It is safe to run and to show.
- **If the user pastes a key into chat anyway:** do not repeat it, do not write it anywhere, and do not run commands containing it. Ask them to store it with `key.mjs set` (§4) and to regenerate the key in Google Cloud (§7), since the transcript now holds a copy.

## 2. Create the Google Cloud project (once)

1. Open <https://console.cloud.google.com/> and sign in.
2. Create a project (project menu → **New project**), for example `travelmap-renders`. A dedicated project keeps quotas and billing for renders separate from other work.
3. Attach a billing account: **Billing** → **Link a billing account**. Google Maps Platform rejects keyless and unbilled projects even inside the free usage caps.
4. Enable the APIs: **APIs & Services → Library**, search each name, click **Enable**.

| API | Needed for | Required? |
|---|---|---|
| Maps JavaScript API | Loading the 3D map in the browser | Yes |
| Map Tiles API | Photorealistic 3D imagery behind the 3D map | Yes, for the 3D look |
| Routes API | Google driving and transit (rail) routes | Optional: falls back to OSRM, BRouter, then station waypoints |
| Geocoding API | Stops given by name without `lat`/`lng` | Optional: falls back to OpenStreetMap Nominatim |

With the gcloud CLI instead:
```bash
gcloud services enable maps-backend.googleapis.com tile.googleapis.com \
  routes.googleapis.com geocoding-backend.googleapis.com --project PROJECT_ID
```

## 3. Create and restrict the key

Google recommends a separate key for browser use and for server use, each restricted to only the APIs it calls. This skill uses the key in both places: Maps JavaScript runs in the local browser page, while Routes and Geocoding run from Node in `route.mjs`.

### Option A: one key (simplest)
1. **Google Maps Platform → Keys & Credentials → Create credentials → API key.**
2. Open the key and set **API restrictions → Restrict key** to the APIs you enabled in §2.
3. Leave **Application restrictions** at **None**. A website restriction would block the Node requests, which send no referrer, and Maps JavaScript does not accept IP restrictions.
4. Store it as `GOOGLE_MAPS_API_KEY` (§4).

### Option B: two keys (recommended)
1. **Browser key**, stored as `GOOGLE_MAPS_API_KEY`:
   - API restrictions: Maps JavaScript API and Map Tiles API.
   - Application restrictions: **Websites**, with the entries `http://127.0.0.1/*` and `http://localhost/*`. An entry without a port matches any port, which the local renderer needs because its port changes per run.
2. **Server key**, stored as `GOOGLE_MAPS_SERVER_API_KEY`:
   - API restrictions: Routes API and Geocoding API.
   - Application restrictions: **IP addresses** with your public IP if it is static; otherwise **None**.

`route.mjs` uses the server key when it is set and the browser key otherwise.

## 4. Store the key

Use the first option that fits. Every script resolves keys in this order: environment variable, then OS credential store, then `PROJECT/.env`, then `.env` in the current directory. A value found earlier is never overridden.

### A. OS credential store (recommended)
Have the user run this in **their own terminal** (it refuses to run without one, so an agent cannot drive it):
```bash
node "SKILL/scripts/key.mjs" set            # GOOGLE_MAPS_API_KEY
node "SKILL/scripts/key.mjs" set --server   # GOOGLE_MAPS_SERVER_API_KEY (Option B only)
```
The key is typed at a hidden prompt and stored encrypted for the current OS user:

| OS | Where | Remove with |
|---|---|---|
| macOS | Keychain, service `travelmap` | `key.mjs delete` |
| Windows | `%APPDATA%\travelmap\*.dpapi`, encrypted with DPAPI for the current user | `key.mjs delete` |
| Linux | Secret Service (GNOME Keyring / KWallet) through `secret-tool` (`libsecret-tools`) | `key.mjs delete` |

### B. Environment variable for one session
macOS / Linux (hidden input, nothing in shell history):
```bash
read -rs GOOGLE_MAPS_API_KEY && export GOOGLE_MAPS_API_KEY
```
PowerShell 7+:
```powershell
$env:GOOGLE_MAPS_API_KEY = Read-Host -MaskInput "Google Maps key"
```
Good for CI, where the value comes from the CI system's secret store.

### C. Project `.env` (least protected)
`PROJECT/.env` with one line, `GOOGLE_MAPS_API_KEY=...`. Plain text on disk, so:
- add `.env` to `.gitignore` before the first commit;
- on macOS/Linux run `chmod 600 PROJECT/.env`.

`key.mjs status` warns when a `.env` holding a key is not git-ignored or is readable by other users.

## 5. Cap spending

- A **budget alert does not stop usage**; it only emails. Set one anyway: **Billing → Budgets & alerts**.
- To set a hard limit, lower the **daily quotas**: **APIs & Services → Enabled APIs → (API) → Quotas & system limits**. Lower the per-day request quotas on Map Tiles API and Maps JavaScript API first; 3D imagery is the expensive part.
- Free usage is counted per SKU per month. Dynamic Maps, Geocoding, and Compute Routes Essentials each include 10,000 free events a month, and Photorealistic 3D Tiles include 1,000 (checked 2026-11-30 on <https://developers.google.com/maps/billing-and-pricing/pricing>; Google changes these, so check before relying on them). A Routes request becomes Pro, with a smaller free cap, if it uses traffic-aware routing or more than 10 waypoints.

## 6. Verify

```bash
node "SKILL/scripts/key.mjs" status --dir PROJECT
```
Then render the 1080p preview. The render log ends with `engine=google-3d` when the key worked. `engine=maplibre-3d` means the browser key was missing or rejected; check §8.

## 7. Rotate or revoke

In **Keys & Credentials**, open the key and choose **Regenerate key** (or delete it), then run `key.mjs set` again. Do this whenever a key was pasted into chat, committed, or shared.

## 8. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `engine=maplibre-3d` with a key set | Browser key rejected | Open `preview.mjs` and read the browser console |
| `ApiNotActivatedMapError` | Maps JavaScript API not enabled | Enable it (§2) |
| `BillingNotEnabledMapError` | No billing account | Link billing (§2) |
| `RefererNotAllowedMapError` | Website restriction does not match | Add `http://127.0.0.1/*` and `http://localhost/*`, or remove the website restriction |
| `InvalidKeyMapError` | Wrong or deleted key | `key.mjs set` again |
| `route.mjs` falls back to OSRM/BRouter, or 403 `PERMISSION_DENIED` from Routes | Routes API not enabled, or the key used by Node has a website restriction | Enable Routes API, or use Option B |
