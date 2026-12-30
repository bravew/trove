# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

Trove — an open-source plugin marketplace for AI coding assistants. Plugins and skills are authored once and compiled to platform-specific formats for Claude Code, Cursor, OpenAI Codex, and a generic AGENTS.md fallback (Copilot/Windsurf/others).

## Common Commands

```bash
bun install                   # Install dependencies
bun run build                 # Full 3-stage build (skills → plugins → marketplace)
bun run build:skills          # Stage 1 only: resolve templates → SKILL.md
bun run build:plugins         # Stage 2 only: assemble plugin manifests + copy skills
bun run build:marketplace     # Stage 3 only: generate per-platform marketplace.json + catalog.json
bun run verify:generated      # Build, then fail if it had to repair a committed artifact
bun run validate              # Validate all structure, naming, frontmatter, secrets
bun run validate:plugins      # Validate plugins only
bun run validate:market       # Validate marketplace only
bun run validate:claude-manifests  # claude plugin validate --strict, all plugins
bun run test:acceptance:setup      # Installer link layout in a disposable HOME
bun run dev                   # Watch mode (rebuilds on change)
bun test                      # Run tests

# Scaffolding
bun run scaffold:plugin -- --name trove-testing --role dev
bun run scaffold:skill -- --plugin trove-dev --name trove-debug

# Importing external skills (see CONTRIBUTING.md and docs/upstream-sync.md)
bun run import:skill -- --inspect <git-url> --ref <sha>   # Report only: license, selection, flags
bun run import:skill -- --stage <git-url> --id <name> --plugin <plugin> --category <dir> --mode vendored|adapted
/import-skill <git-url> --ref <sha> --id <name> --plugin <plugin> --category <dir>   # Guided, in Claude Code
bun run sync:upstream -- --check --offline   # Verify locks against local bytes, no network
bun run sync:upstream -- --check             # Compare locks with upstream heads

# Evals
bun run eval:gate             # Quality gate (CI blocker on main)
bun run eval:changed          # Eval only changed skills

# CLI
./bin/trove search "security"
./bin/trove list --role=dev
./bin/trove info trove-dev

# Release
bun run bump-version          # Auto-bump VERSION file
bun run promote-stable        # Promote canary to stable

# Setup (installs to detected hosts)
./setup                       # Auto-detect Claude/Cursor/Codex/Copilot/OpenCode/Antigravity/Gemini
./setup --host claude         # Claude Code only
./setup --host opencode       # OpenCode only
./setup --host antigravity    # Local copies via agy
./setup --host gemini         # Gemini CLI only
./setup --role dev            # Developer plugins only
./setup --uninstall           # Remove managed entries across hosts
```

## Architecture

### Three-Stage Build Pipeline

```
skills/**/*.tmpl  →  gen-skills.ts   →  SKILL.md per platform
plugins/*/plugin.yaml  →  gen-plugins.ts  →  plugin.json + copied skills per platform
marketplace.yaml  →  gen-marketplace.ts  →  marketplace.json per platform + catalog.json
```

Each stage must run in order. `bun run build` runs all three sequentially.

### Host Adapter System (`hosts/`)

Eight host configs (`claude.ts`, `cursor.ts`, `codex.ts`, `copilot.ts`,
`agents.ts`, `opencode.ts`, `antigravity.ts`, `gemini.ts`) each define:
- Where outputs land (`pluginSubdir`, `marketplaceSubdir`)
- Supported features (hooks, agents, MCP, rules, marketplace — varies per platform)
- Which projection profile a `skill` artifact uses (`skillProjection`)
- Content rewrites: e.g., Cursor rewrites `${CLAUDE_SKILL_DIR}` → `[skill-dir]`

Frontmatter is **rebuilt** per host from an explicit allowlist in
`scripts/lib/projection.ts`, never edited in place — a host receives only fields
its profile permits. `strict` emits the six Agent Skills fields (Codex,
OpenCode, Antigravity, Gemini, AGENTS.md); `claude` and `cursor` add each host's documented
extras. `docs/host-matrix.md` records every discovery root, honored field,
source URL, and verification date.

### Skill Authoring

Source of truth: `skills/<category>/<skill-name>/SKILL.md.tmpl`

Templates use YAML frontmatter and `{{PLACEHOLDER}}` tokens resolved via
`scripts/resolvers/index.ts`. Currently only `{{PREAMBLE}}` exists (injects
`templates/preamble.md`). New placeholders are added by adding a key to the
resolvers map.

The authoring vocabulary is **private**: `preamble-tier`, `activation`,
`triggers`, `benefits-from`, and `host-overrides` are build inputs and never
appear in a generated artifact. `activation.globs` becomes `paths`; `triggers`
becomes Claude's `when_to_use` and folds into `description` for strict hosts.
Manual-only intent is authored as `activation.manual: true` — never inferred
from `user-invocable: false`, which means the opposite.

Generated output: Claude gets `SKILL.md` in-place next to the template. Other
hosts get `output/<host>/<skillOutputDir>/<skill>/SKILL.md` — `.agents/skills`
for Cursor, Codex, OpenCode, Antigravity, and Gemini, which all document it as a discovery
root.

For Google packages, explicitly list `antigravity` and/or `gemini` on each skill. `scripts/lib/google-packages.ts` assembles `output/<host>/plugins/<plugin>/` with filtered routing and a context-only workflow anchor. Run `bun run test:acceptance:artifacts` and `bun run test:acceptance:setup`; native checks require [pinned clients](tests/acceptance/google-native.md).

### Plugin Structure (`plugins/<name>/`)

```
plugin.yaml          # Manifest: name, skills[], hooks{}, platforms{}
                     # (no version — generated manifests are stamped from VERSION)
skills/              # Generated — SKILL.md files copied here by build:plugins
hooks/               # Shell scripts (e.g., auto-lint.sh)
rules/               # Cursor-specific rule files
agents/              # Agent definitions
mcp/                 # MCP server configs
```

Plugin names must use `trove-` prefix (enforced by validation as a warning). Platform filtering is per-skill — a single plugin can contain skills targeting different platform subsets via `platforms: [claude, cursor]` in the skill's plugin.yaml entry. Skills auto-attach via `auto_attach.globs` (e.g., `**/*.py` activates trove-python).

### Curated Third-Party Plugins (`curated/`)

JSON stubs for external plugins (figma, linear, sentry) not yet in `marketplace.yaml`. Each requires a SHA pin on `source.ref` before inclusion. This is a staging area before official adoption.

### Output Layout

- `.claude-plugin/marketplace.json` — Claude Code marketplace manifest
- `.cursor-plugin/marketplace.json` — Cursor marketplace manifest
- `output/agents/`, `output/cursor/`, `output/codex/` — per-platform skill outputs
- `catalog.json` — flat catalog used by the CLI (the CLI's only data source at runtime)

### Validation Rules (`scripts/validate.ts`)

- Frontmatter required with `name` + `description`
- Skill names: lowercase kebab-case, no colons, max 64 chars
- Body under 500 lines (warning)
- No unresolved `{{...}}` in generated `.md` files
- No `..` path traversal in sources
- Secret scanning (strips code blocks to reduce false positives)
- Curated external plugins must have SHA pins
- Every strict artifact is checked against the Agent Skills spec by
  `scripts/lib/agent-skills-spec.ts`, written in-repo from the published
  specification and pinned to a recorded `SPEC_REVISION`. `skills-ref` runs as
  a non-blocking advisory cross-check in CI only.

### Eval System (`evals/`)

LLM-as-judge evaluation: `evals/judge-prompts/code-quality-judge.md` scores 0–10 per criterion, outputs JSON with `weighted_average` and `pass: bool`. Skill-specific evals live in `evals/skill-evals/<skill>/` with `rubric.yaml` + `tasks/`. CI runs `eval:gate` on push to main as a release quality gate.

### CI/CD (`.github/workflows/`)

- **validate.yml** (PR/push): `checks` (copilot install smoke → verify:generated: build, clean-worktree freshness gate, generator determinism dry-runs → validate) in parallel with `tests` (split across runners) → required `validate` result → eval:gate (main only)
- **release.yml** (after validate.yml passes on main): auto-bump VERSION → build → validate → commit + tag → force-push to `canary` branch
