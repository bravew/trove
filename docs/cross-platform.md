# Cross-Platform Compatibility

## Platform Support Matrix

| Feature | Claude Code | Cursor | Codex | Copilot CLI | OpenCode | Antigravity | Gemini CLI | AGENTS.md hosts |
|---------|:-----------:|:------:|:-----:|:-----------:|:--------:| :--------: | :----------: |:--------------:|
| **Skills** | Full | Native Agent Skills + scoped rules | Full | Native plugin skills | Full | Plugin skills | Extension skills | AGENTS.md |
| **Bootstrap anchor** | SessionStart | `.mdc` fallback + hook manifest | Scoped `AGENTS.md` + skill | Installed skill; prompt hooks are interactive only | TS plugin system prompt | `rules/AGENTS.md` | `GEMINI.md` | Scoped `AGENTS.md` |
| **Hooks / plugins** | Full | Partial | Native plugins | Native local plugins | TS plugin | Local plugin | Local extension | No |
| **Agents** | Full | Subagents | No | Native | No | No | No | No |
| **MCP servers** | Full | Full | Full | Native | No | No | No | No |
| **Marketplace** | Native | Native | Native | Native | Generated plugin | No | No | Manual |
| **Auto-update** | Yes | Yes | Yes | Yes | Host-dependent | No | No | No |

> Discovery roots, honored frontmatter, the source consulted for each, and the
> date it was verified live in [host-matrix.md](./host-matrix.md). Update that
> table in the same commit as any change here.

## Projection Model

A canonical `SKILL.md.tmpl` is projected into one or more host-native artifact
kinds. Each host declares its projection kinds in `hosts/<name>.ts`:

| Host | Projection kinds | Output location |
|------|------------------|-----------------|
| Claude Code | `skill` | `skills/<category>/<skill>/SKILL.md` (in place) |
| Cursor | `skill` + filtered `rule` | `output/cursor/.agents/skills/<skill>/SKILL.md` + `output/cursor/rules/<skill>.mdc` for glob/always-on rules |
| Codex | `skill` | `output/codex/.agents/skills/<skill>/SKILL.md` |
| GitHub Copilot CLI | `skill` | `plugins/<plugin>/.copilot/skills/<skill>/SKILL.md`, referenced by `.plugin/plugin.json` and `.github/plugin/marketplace.json` |
| OpenCode | `skill` + plugin template | `output/opencode/.agents/skills/<skill>/SKILL.md` + `output/opencode/plugins/<plugin>/index.ts` |
| Antigravity | `skill` + `antigravity-plugin` | `output/antigravity/.agents/skills/<skill>/SKILL.md`, bundled into `output/antigravity/plugins/<plugin>/` with `plugin.json` and optional `rules/AGENTS.md` |
| Gemini CLI | `skill` + `gemini-extension` | `output/gemini/.agents/skills/<skill>/SKILL.md`, bundled into `output/gemini/plugins/<plugin>/skills/` alongside `gemini-extension.json` + `GEMINI.md` |
| Generic (AGENTS.md) | `agents-section` | `output/agents/AGENTS.md` + `output/agents/plugins/<plugin>/AGENTS.md` |

The generator (`scripts/gen-skills.ts`) parses each template once, resolves
placeholders, then fans out across the host's declared projection kinds.

### Cursor skills and Project Rules

Cursor receives native Agent Skills under
`output/cursor/.agents/skills/<skill>/SKILL.md`. The Cursor plugin manifest
points at `./.agents/skills/<skill>` so Cursor gets frontmatter limited to the
fields it reads: `name`, `description`, `paths`, `disable-model-invocation`,
and `metadata` when present. The shared Claude/Codex bundle skills remain under
`plugins/<plugin>/skills/`.

Project Rules are emitted in addition to skills only when they add deterministic
context: file-glob auto-attach (`activation.globs`) or an explicit always-on
anchor such as `using-trove`. Pathless procedural skills ship as SKILL.md
only, so full workflow bodies are not duplicated as both a rule and a skill.
For rule-emitting skills, frontmatter is mapped from canonical metadata:

| Skill metadata | MDC frontmatter |
|----------------|-----------------|
| `description:` (block scalar or inline) | `description:` (single quoted line) |
| `paths:` (comma-separated globs) | `globs:` (comma-separated unquoted patterns, single line) |
| no `paths:`, no `user-invocable:` | `globs:` omitted, `alwaysApply: false` (Agent Requested) |
| `user-invocable: true`, no `paths:` | `globs:` omitted, `alwaysApply: false` (Manual / Agent Requested) |
| explicit `user-invocable: false`, no `paths:` | `globs:` omitted, `alwaysApply: true` (discipline anchors only) |

The frontmatter shape follows [Cursor's official docs](https://cursor.com/docs/context/rules): `description` is a quoted string, `globs` is a comma-separated unquoted string (not a YAML array — Cursor's MDC parser splits on commas), and `alwaysApply` is an unquoted boolean.

`alwaysApply: true` ("Always" rules) is intentionally limited to explicit,
pathless, non-user-invocable discipline anchors such as `using-trove`.
Ordinary pathless skills remain agent-requested so they do not burn context on
every request.

The legacy `.cursorrules` flat file is **not** produced.

### Codex skills

Codex skills live under `output/codex/.agents/skills/<skill>/SKILL.md` so
that workflow playbooks stay visually and structurally separate from
plugin/integration metadata, which lives in
`plugins/<plugin>/.codex-plugin/plugin.json` (emitted by `gen-plugins.ts`).
Codex frontmatter is intentionally minimal: `name` and `description` only.

### Scoped AGENTS.md

Tools that consume `AGENTS.md` (Windsurf, Aider, JetBrains
Junie) use **nearest-scope precedence**: the closest file to the working
directory wins. The build mirrors that model:

```
output/agents/
├── AGENTS.md                                  # short index, links only
└── plugins/
    ├── trove-dev/AGENTS.md                     # only trove-dev's skills
    ├── trove-design/AGENTS.md                  # only trove-design's skills
    └── …
```

The root file deliberately stays under 50 lines — it's an index, not an
aggregate — and per-plugin files include only the skills owned by that
plugin (resolved via each plugin's `plugin.yaml > skills`). A skill that
declares `platforms:` excluding `agents` does not appear in any scoped file.

### OpenCode plugin bootstrap

OpenCode does not consume the Claude/Cursor hook envelope. For plugins with a
`using-*` anchor, the build emits `output/opencode/plugins/<plugin>/index.ts`.
That TypeScript plugin reads the generated anchor skill, prepends it through
the host's system-prompt path, and exposes a `use_skill` tool for the plugin's
skills.

### Google packages

Both writers select only explicitly targeted skills from their own strict staging trees. The build ships `routing.md` from current triggers, the skill directories with their resources, and at most one `using-*` anchor as context. Neither writer converts commands, custom agents, MCP, hooks or credentials. See [installation and migration](getting-started.md#google-clients).

Antigravity uses a root [plugin.json](https://antigravity.google/schemas/v1/plugin.json) with `$schema`, `name`, `description`, `version`, and optional copied `logo`. The workflow rule lives in `rules/AGENTS.md`. Only Codex generates `.agents/plugins/marketplace.json`.

### Gemini extension context

A Gemini extension carries two things: persistent bootstrap context, and the
plugin's on-demand skills.

- `gemini-extension.json` declares the required `name`, `version`, and
  `description`, plus `contextFileName: "GEMINI.md"` for plugins with a
  `using-*` anchor.
- `GEMINI.md` is the compiled anchor body — bootstrap context only.
- `skills/<skill>/SKILL.md` inside the extension carries every other skill, so
  Gemini can load them on demand instead of receiving only the anchor.

The same files are also written to `output/gemini/.agents/skills/`, the
workspace discovery root Gemini prefers over `.gemini/skills/`.

### GitHub Copilot CLI plugins

Copilot discovers `.plugin/plugin.json` before Claude-compatible fallback
manifests. Trove points the manifest at `.copilot/skills/`, optional agents,
`${PLUGIN_ROOT}` command hooks, and non-optional MCP servers. Project and
personal skills or agents use first-found precedence and can shadow a plugin
component with the same name; MCP servers use last-found precedence.

Plugin hooks run in the local CLI. A prompt hook can contribute context only
at interactive `sessionStart`; programmatic mode skips prompt hooks. Command
hook stdout is parsed as JSON, and Trove's `sessionStart` hook emits
`additionalContext`. The cloud coding agent uses
repository hooks from `.github/hooks/*.json` and does not load a local CLI
plugin's hooks. Trove also ships `using-trove` as an installed skill so the
workflow remains discoverable outside command-hook context injection.

## Frontmatter projection per host

Frontmatter is **rebuilt** from an explicit per-host allowlist in
`scripts/lib/projection.ts`, not edited in place — a field a profile does not
list simply never appears. Authoring vocabulary (`preamble-tier`, `activation`,
`triggers`, `benefits-from`, `host-overrides`) is a build input and reaches no
host.

| Authoring field | Claude | Cursor skill | Cursor rule | Strict hosts (Codex, OpenCode, Gemini) | Copilot CLI | Generic section |
|---|---|---|---|---|---|---|
| `name:` | Keep | Keep | Drop | Keep | Keep | Section heading |
| `description:` | Flatten to one line | Flatten | Flatten | Flatten, plus folded trigger language | Same strict projection | Italicized one-liner |
| `activation.globs` | -> `paths:` | -> `paths:` | -> `globs:` | Omitted | Omitted | Omitted |
| `triggers` | -> `when_to_use:` | Omitted | Omitted | Folded into `description` | Folded into `description` | Omitted |
| `activation.manual: true` | -> `disable-model-invocation: true` | -> `disable-model-invocation: true` | Omitted | Omitted | Omitted | Omitted |
| `user-invocable:` | Keep | Omitted | Read for always-on selection | Omitted | Omitted | Omitted |
| `allowed-tools` | Keep (YAML list) | Omitted | Omitted | Omitted | Omitted initially; no pre-approval | Omitted |
| `license`, `compatibility`, `metadata` | Keep | `metadata` only | Omitted | Keep | `license` only | Omitted |
| `context:`, `model:`, `effort:` | Keep | Omitted | Omitted | Omitted | Omitted | Omitted |
| `${CLAUDE_SKILL_DIR}` | Keep | Rewrite -> `[skill-dir]` | Rewrite -> `[skill-dir]` | Rewrite -> `[skill-dir]` | Rewrite -> `[skill-dir]` | Strip |

## Build pipeline

```
SKILL.md.tmpl
  └─ resolve placeholders ({{PREAMBLE}}, …)
       ├─ Claude Code   → SKILL.md (in-place)
       ├─ Cursor        → output/cursor/.agents/skills/<skill>/SKILL.md
       │                  + output/cursor/rules/<skill>.mdc where needed
       ├─ OpenAI Codex  → output/codex/.agents/skills/<skill>/SKILL.md
       ├─ Copilot CLI   → plugins/<plugin>/.copilot/skills/<skill>/SKILL.md
       ├─ OpenCode      → output/opencode/.agents/skills/<skill>/SKILL.md + plugin TS
       ├─ Antigravity   → output/antigravity/plugins/<plugin>/{plugin.json,skills/,routing.md,rules/}
       ├─ Gemini CLI    → output/gemini/.agents/skills/<skill>/SKILL.md
       │                  + output/gemini/plugins/<plugin>/{skills/,GEMINI.md}
       └─ Generic       → output/agents/{AGENTS.md, plugins/<plugin>/AGENTS.md}
```

Skills are written once and projected to each host's native surface. Authors
edit only the `.tmpl` file.

## Adding a new platform

1. Create `hosts/<platform>.ts` implementing `HostConfig`. Declare its
   `projections` array — pick from `skill`, `rule`, `agents-section`,
   `antigravity-plugin`, or `gemini-extension`. Add a new kind only if the platform truly does not fit
   an existing projection.
2. Register in `hosts/index.ts`.
3. If the platform consumes a marketplace catalog, add a generator in
   `scripts/gen-marketplace.ts`. Add a `plugin.json` generator in
   `scripts/gen-plugins.ts` if it has plugin-level metadata.
4. Update the setup script and add a projection snapshot test.
