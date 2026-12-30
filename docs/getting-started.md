# Getting Started

Trove delivers coding skills, workflow bootstrap, hooks, agents, and MCP server hookups to your AI coding assistant. One marketplace projects to Claude Code, Cursor, OpenAI Codex, GitHub Copilot CLI, OpenCode, Google Antigravity, Gemini CLI, and generic `AGENTS.md` hosts.

## Install

### Google clients

For a new consumer install, choose **Antigravity**. Its CLI is `agy`. Google [moved consumer access on June 18, 2026](https://developers.google.com/gemini-code-assist/docs/deprecations/code-assist-individuals). If you use `gemini`, check [Gemini CLI organizational and legacy paid access](https://github.com/google-gemini/gemini-cli/blob/v0.74.0/README.md) and the [separate enterprise timeline](https://docs.cloud.google.com/gemini/docs/codeassist/sunset). Installing packages grants no model access. `gemini-api` is a different command.

Install [Bun](https://bun.sh/) and the CLI you chose. Use a fresh clone or your existing checkout:

```sh
git clone https://github.com/bravew/trove.git
cd trove
bun install --frozen-lockfile
./bin/trove list --platform=antigravity
./bin/trove list --skills --platform=gemini
./bin/trove info trove-workflow
```

Choose **one** of the following methods per package and client. The catalog counts `using-trove` as a logical entry. The workflow package supplies it once as a rule or context file, so it no longer appears as a separate Gemini skill.

#### Managed role

Run the block for your client. Setup builds the packages. Review each path and trust prompt. If you decline a Gemini link, setup stops without creating a fallback link. Rerun interactively when ready.

```sh
./setup --host antigravity --role dev
agy plugin list --json
```

```sh
./setup --host gemini --role dev
gemini extensions list
gemini skills list
```

Compare names with `./bin/trove list --role=dev --platform=antigravity` or substitute `gemini`. Use both `--host` flags if you want both clients. After pulling changes, repeat the **same host and role**. Omitting the role selects all packages. Changing roles installs the new selection before removing previously managed packages for that client. A failed run keeps successes for retry. Antigravity refreshes changed copies and restores disabled status. Gemini live links follow rebuilds. Restart the client or open a fresh session to reload.

`./setup --uninstall` acts on **all managed hosts**, including tracked symlinks and Copilot registrations. It does not uninstall manual packages. Enable disabled Gemini extensions first if you want setup to remove them. If a CLI is missing or ownership cannot be verified, inspect the reported path, restore the original client or checkout and retry. See [installer state](user-config.md#google-installer-state).

#### Install from GitHub (no clone)

The validated Antigravity packages are committed under [`antigravity-plugins/`](../antigravity-plugins). Install one by its GitHub subfolder URL:

```sh
agy plugin validate --strict https://github.com/bravew/trove/tree/main/antigravity-plugins/trove-workflow
agy plugin install https://github.com/bravew/trove/tree/main/antigravity-plugins/trove-workflow
```

`agy` has no `marketplace add`, so install each package you want. `bun run build` regenerates the folder and `bun run verify:generated` fails if it is stale.

#### Manual single package

Run `bun run build` first. Choose one block. Run its last command only when you want to remove the package.

```sh
agy plugin validate --strict --json ./output/antigravity/plugins/trove-workflow
agy plugin install ./output/antigravity/plugins/trove-workflow
agy plugin list --json
# Remove this manual copy:
agy plugin uninstall trove-workflow
```

```sh
gemini extensions validate ./output/gemini/plugins/trove-workflow
gemini extensions link ./output/gemini/plugins/trove-workflow
gemini extensions list
gemini skills list
# Remove this manual link:
gemini extensions uninstall trove-workflow
```

Rebuild and reinstall to refresh a manual Antigravity copy. Check the existing path first because installation can replace it. A manual Gemini link needs only a rebuild. Unlink with native uninstall **before** moving the checkout, then link from the new path. For managed installs, uninstall from the old checkout and rerun setup from the new one. Keep the checkout available for future refresh and removal.

#### Conflicts and other surfaces

- Both clients use `~/.gemini`. Antigravity plugins live in `~/.gemini/config/plugins/`; Gemini CLI links have metadata under `~/.gemini/extensions/`. Never clear the shared directory. Check inventories for prior [imports](https://antigravity.google/docs/cli/gcli-migration/), manual installs or untracked links. Setup will not adopt them. Remove an entry through its original client only after verifying ownership. Setup migrates matching old Trove symlinks recorded in `installed-links.tsv`.
- Without `agy`, the [App and IDE plugin docs](https://antigravity.google/docs/plugins/) describe placing a complete generated package under `.agents/plugins/` in one workspace or `~/.gemini/config/plugins/` globally. [Loose skills](https://antigravity.google/docs/skills/) under `.agents/skills/` have no plugin bootstrap. Test these separately in a clean workspace. Don't copy the staging tree alongside a package. Shared discovery roots can shadow or duplicate skills. Desktop behavior remains [unverified](host-matrix.md#google-verification).
- For a missing helper, check the loaded skill location, rebuild, refresh the package and check the skill's runtime prerequisites. Resolve relative paths beside the installed `SKILL.md`, not in the working directory. Quote paths with spaces.
- Trove generates local directories under ignored `output/`. The Claude marketplace and Codex's `.agents/plugins/marketplace.json` cannot deliver them, so the validated Antigravity packages are also committed under `antigravity-plugins/` for GitHub URL installs (see above). Gemini has no equivalent. [Antigravity partner review](https://antigravity.google/docs/build-plugins/) and [Gemini gallery distribution](https://github.com/google-gemini/gemini-cli/blob/v0.74.0/docs/extensions/releasing.md) are separate work. Gemini gallery discovery requires a public repository with the `gemini-cli-extension` topic and a manifest at the repository or release archive root.

### Claude Code

```bash
# Add the marketplace
/plugin marketplace add bravew/trove

# Install plugins by role
/plugin install trove-dev@trove        # Engineers
/plugin install trove-workflow@trove   # Workflow bootstrap
/plugin install trove-design@trove     # Designers
/plugin install trove-product@trove    # PMs
/plugin install trove-security@trove   # Everyone
/plugin install trove-infra@trove      # DevOps
/plugin install trove-research@trove   # Last-30-days research
```

### Cursor

```bash
cursor plugin marketplace add bravew/trove
cursor plugin install trove-dev@trove
cursor plugin install trove-workflow@trove
```

### GitHub Copilot CLI

```bash
copilot plugin marketplace add bravew/trove
copilot plugin marketplace browse trove
copilot plugin install trove-dev@trove
copilot plugin install trove-workflow@trove
# Later: copilot plugin uninstall trove-dev@trove
# Remove the catalog after its plugins are gone: copilot plugin marketplace remove trove
```

For local development, replace `bravew/trove` with an absolute path to this
checkout. Copilot reads `.github/plugin/marketplace.json`, then each plugin's
`.plugin/plugin.json` and `.copilot/skills/` bundle.

### Universal — auto-detect

```bash
git clone https://github.com/bravew/trove.git ~/.trove
cd ~/.trove && ./setup
```

The `setup` script auto-detects supported local installers. Scope it with flags:

```bash
./setup --host claude                # only Claude Code
./setup --host cursor --host codex   # multiple hosts
./setup --host copilot --role dev    # native Copilot plugins for developers
./setup --host agents                # explicit generic AGENTS.md fallback
```

Repeated Copilot setup refreshes the local marketplace and converges the
plugins owned by setup to the selected role. It does not claim an existing
plugin. `./setup --uninstall` removes only the marketplace, plugins, and links
recorded under `~/.trove/`; if another plugin still uses the marketplace, the
marketplace remains registered.

## What you get

| Plugin | For | Skill highlights |
|--------|-----|------------------|
| `trove-dev` | Engineers | Python · React · Vue · Swift · Lambda · TypeScript · TDD · architect · perf · review · commit · explain |
| `trove-workflow` | Engineers | using-trove bootstrap · brainstorm · plan · execute · debug · dispatch · verify · worktree · ship · autoplan · why · refactor · unslop · reflect · show-work · arena · 6 design-discipline principles |
| `trove-design` | Designers | Component specs · accessibility · design review · visual parity |
| `trove-product` | PMs | Specs · user stories · release notes |
| `trove-security` | All | Security review · secret scanning |
| `trove-infra` | DevOps | Terraform · AWS CDK · Docker |
| `trove-research` | PMs and engineers | Last-30-days pulse · global + Chinese platforms |

The [catalog](../catalog.json) also includes `trove-doc`, `trove-media` and `trove-sports`. Optional MCP connector metadata lives on the role plugins; curated third-party entries are added only after they project as real installable plugins.

For the full skill inventory with file-glob auto-attach and natural-language triggers, see [routing.md](./routing.md) — it's auto-generated from skill frontmatter.

## How it works

1. **Skills** are Markdown files with YAML frontmatter (`SKILL.md.tmpl`) — coding conventions, review checklists, workflow playbooks.
2. **Plugins** bundle related skills, hooks, agents, and MCP servers (e.g., `trove-dev` ships coding conventions while `trove-workflow` ships methodology and bootstrap).
3. The **marketplace** is a catalog (`marketplace.yaml`) used to build host-specific outputs. Google clients install from the generated directories.
4. Skills **activate** in three ways depending on frontmatter:
   - **Auto-attach** by file glob — `trove-python` activates whenever `**/*.py` is open
   - **Trigger phrases** — `trove-review` fires on "review this diff" or "code review"
   - **Manual** — `activation.manual: true` requires explicit invocation on hosts that support it

## Updating

Releases are automated. Once a merge to `main` passes `validate.yml`, `release.yml` runs version bump → build → validate → tag → force-push to the `canary` branch. Users tracking `canary` get updates as soon as they land.

To force a refresh:

```bash
# Claude Code
/plugin marketplace update trove

# Cursor
cursor plugin marketplace add bravew/trove
cursor plugin install trove-dev@trove
cursor plugin install trove-workflow@trove

# GitHub Copilot CLI
copilot plugin marketplace update trove
copilot plugin update trove-dev@trove
copilot plugin update trove-workflow@trove

# Universal install with all roles. For a scoped install repeat your --host and --role.
cd ~/.trove && git pull && ./setup
```

After this upgrade, `trove-dev` no longer ships legacy Claude command prompts
or the deprecated `trove-autoplan` / `trove-ship` aliases. Invoke the replacement
skills directly: `trove-commit`, `trove-ship`, `trove-review`,
`trove-release-notes`, `trove-worktree`, `trove-plan`, and
`trove-execute-plan`. Cursor users should refresh to pick up native
`.agents/skills/` bundles and the reduced `.mdc` rule set.

For the `stable` channel, the marketplace is promoted from `canary` after a 48-hour soak — see [contributing.md](./contributing.md#release-channels).

## Browse the catalog

```bash
# CLI search (alias: ./bin/trove)
trove search "security"
trove list --role=dev
trove info trove-dev
```

The CLI reads `catalog.json` — generated at build time from every plugin's manifest, with skill descriptions, triggers, paths, and `benefits-from` cross-references.

## Health check & upgrade

The `trove` umbrella CLI manages the local install:

```bash
trove doctor      # read-only — Bun toolchain, generated outputs, host adapter dirs, config
trove upgrade     # detection-first — handles git-backed vs vendored vs marketplace-managed
trove config list # ~/.trove/config.yaml — auto-update prefs, learnings cap, host list
```

Doctor never modifies state. Upgrade refuses to act when it can't tell which install path applies.

## Next

- [Plugin Authoring](./plugin-authoring.md) — create your own plugin
- [Skill Authoring](./skill-authoring.md) — frontmatter v2 fields and projection rules
- [Cross-Platform Guide](./cross-platform.md) — what works where
- [Contributing](./contributing.md) — PR flow and release channels
