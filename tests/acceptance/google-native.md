# Native Google checks

Run manually on **macOS arm64** from a clean, reviewed checkout. Other platforms are unverified, not skipped passes. Use Bun, Node.js (tested with 26.15.0), Python 3 with the Pulse prerequisites, ripgrep, and the system archive tools. No Google account, API keys or production profile are needed. These tests exercise local CLI inventory, not model invocation, rule activation or desktop discovery.

On 2026-12-16 GitHub stable agreed with the [macOS arm64 updater](https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/darwin_arm64.json) and [npm latest](https://registry.npmjs.org/@google%2fgemini-cli/latest). Use the release **bundle** for Gemini, not an unsigned standalone executable. From the repository root:

```sh
set -eu
bun install --frozen-lockfile
bun run build
bun run validate
scratch=$(mktemp -d)
mkdir "$scratch/agy-download" "$scratch/gemini-download" "$scratch/agy" "$scratch/gemini"
curl -fsSL https://github.com/google-antigravity/antigravity-cli/releases/download/1.5.32/agy_cli_mac_arm64.tar.gz -o "$scratch/agy-download/agy.tgz"
curl -fsSL https://github.com/google-gemini/gemini-cli/releases/download/v0.74.0/gemini-cli-bundle.zip -o "$scratch/gemini-download/gemini.zip"
printf '%s  %s\n' 635d63a0ef40890a9f5ed2079278925e3de568ae543e777309ead23b33699c82 "$scratch/agy-download/agy.tgz" | shasum -a 256 -c -
printf '%s  %s\n' b4c6e1f7eec331d17c8b1dc96506953c35c7dc1af3e1b2ecb4d47f62ae2ba552 "$scratch/gemini-download/gemini.zip" | shasum -a 256 -c -
tar -xzf "$scratch/agy-download/agy.tgz" -C "$scratch/agy"
unzip -q "$scratch/gemini-download/gemini.zip" -d "$scratch/gemini"
bun run test:acceptance:google "$scratch/agy/antigravity" "$scratch/gemini/gemini.js"
```

The runner checks the downloaded binary and the full extracted bundle against `google-releases.ts` before launching either client. It copies the built packages into a path with spaces, skips network installation and rebuilding inside `setup`, and runs with isolated state, closed stdin and a fresh home per install order. The first Gemini link must fail without consent. Only the disposable wrapper consents to linking fixture packages. It simulates one failed uninstall before invoking the real client on retry. Delete only your own download directory when finished; the runner removes its temporary profiles automatically.

`bun run check:google-releases` compares release tags, archive digests and distribution versions without executing the releases. The separate weekly and manually dispatched workflow has read-only permissions. A mismatch is a review signal, not a pin update. Compare both feeds, verify new archive digests, recompute the binary SHA-256 and bundle digest (see `bundleDigest`), and rerun the native suite. Update pins, this recipe, verification dates and `docs/host-matrix.md` together. Record the sanitized summary and tested SHA; a pass does not establish a minimum version.
