# Host Matrix

What each supported host discovers, where, and which frontmatter it honors —
with the source consulted and the date it was verified.

This file is the reference the projection code is written against. When a
vendor changes something, update the row **and** its `Verified` date in the
same commit as the code change, so drift is deliberate rather than silent.

Related: `scripts/lib/projection.ts` (per-host field allowlists),
`scripts/lib/agent-skills-spec.ts` (`SPEC_REVISION`, the blocking spec gate).

## Projection profiles

| Profile | Emitted frontmatter | Used by |
|---|---|---|
| `strict` | `name`, `description`, `license`, `compatibility`, `metadata`, `allowed-tools` | Codex, OpenCode, Antigravity, Gemini, AGENTS.md, uploads; Copilot starts here and narrows to its four documented fields |
| `claude` | spec fields plus Claude Code's documented fields (`paths`, `when_to_use`, invocation controls, `context`, `model`, `hooks`, …) | Claude Code |
| `cursor` | `name`, `description`, `paths`, `disable-model-invocation`, `icon`, `color`, `metadata` | Cursor |

Trove's authoring vocabulary — `preamble-tier`, `activation`, `triggers`,
`benefits-from`, `host-overrides` — is a build input and reaches no host.
`activation.globs` becomes `paths`; `triggers` becomes `when_to_use` for Claude
and folds into `description` for strict hosts, which have no equivalent field.

## Hosts

| Host | Generated output | Install target | Discovery root (documented) | Honored frontmatter | How it is tested | Source | Verified |
|---|---|---|---|---|---|---|---|
| Claude Code | `skills/**/SKILL.md` in place, `plugins/*/.claude-plugin/plugin.json` | marketplace, else `~/.claude/skills/<skill>/` | `~/.claude/skills/<skill>/SKILL.md`; `.claude/skills/` per project | full Claude reference (see profile above) | `claude plugin validate --strict`; `tests/acceptance/setup-links.sh` | code.claude.com/docs/en/skills, /sub-agents, /plugins-reference, /plugin-evals | 2026-11-09 |
| Cursor | `output/cursor/.agents/skills/<skill>/SKILL.md` + `output/cursor/rules/<skill>.mdc` | `~/.cursor/skills/trove/<skill>/` | Cursor skills root, **recursive grouping supported** | `name`, `description`, `paths`, `disable-model-invocation`, `icon`, `color`, `metadata` | `tests/projection.test.ts`; `tests/acceptance/setup-links.sh` | cursor.com/docs/skills, /docs/context/rules | 2026-08-28 |
| OpenAI Codex | `output/codex/.agents/skills/<skill>/SKILL.md`, `plugins/*/.codex-plugin/plugin.json` | `~/.agents/skills/<skill>/` | `~/.agents/skills/<skill>/SKILL.md` (USER scope) | Agent Skills spec fields | in-repo spec gate in `bun run validate`; `tests/acceptance/setup-links.sh` | developers.openai.com/codex/skills, /plugins/build/plugins | 2026-08-28 |
| OpenCode | `output/opencode/.agents/skills/<skill>/SKILL.md`, `output/opencode/plugins/<plugin>/index.ts` | `~/.config/opencode/skills/<skill>/` | project: `.opencode/skills`, `.claude/skills`, `.agents/skills`; global: `~/.config/opencode/skills`, `~/.claude/skills`, `~/.agents/skills` | `name`, `description`, `license`, `compatibility`, `metadata` — "unknown frontmatter fields are ignored" | in-repo spec gate; `tests/acceptance/setup-links.sh` | opencode.ai/docs/skills | 2026-08-28 |
| Antigravity | `output/antigravity/plugins/<plugin>/plugin.json` | `agy plugin install <dir>` local copy, or `agy plugin install <github tree url>/antigravity-plugins/<plugin>` | `~/.gemini/config/plugins/`, project `.agents/plugins/`; loose skills in `.agents/skills/` | strict projection | `agy plugin validate --strict --json`, installed inventory | [plugins](https://antigravity.google/docs/plugins/), [skills](https://antigravity.google/docs/skills/) | 2026-12-16 CLI |
| Gemini CLI | `output/gemini/plugins/<plugin>/gemini-extension.json` | `gemini extensions link` | `~/.gemini/extensions/`; extension `skills/<skill>/SKILL.md`; workspace `.agents/skills` precedes `.gemini/skills` | strict projection | `gemini extensions validate`, installed extension and skill listings | [extensions](https://geminicli.com/docs/extensions/reference/), [skills](https://geminicli.com/docs/cli/skills/) | 2026-12-16 CLI |
| GitHub Copilot CLI | `output/copilot/.agents/skills/<skill>/SKILL.md`, `plugins/*/.plugin/plugin.json`, `plugins/*/.copilot/skills/`, `.github/plugin/marketplace.json` | `copilot plugin`; `./setup --host copilot`; explicit `--host agents` fallback | project: `.github/skills`, `.claude/skills`, `.agents/skills`; personal: `~/.copilot/skills`, `~/.agents/skills`; plugin manifest: `.plugin/plugin.json` first, `.claude-plugin/plugin.json` last | `name`, `description`, `license`, `allowed-tools`; Trove initially omits tool pre-approval | `tests/copilot-contract.test.ts`; native artifact validation; `tests/acceptance/setup-links.sh` | docs.github.com/copilot/reference/copilot-cli-reference/cli-plugin-reference, /how-tos/copilot-cli/customize-copilot/agents/agent-skills | 2026-11-09 |
| Generic (AGENTS.md) | `output/agents/AGENTS.md` + `output/agents/plugins/<plugin>/AGENTS.md` | copied into project roots | nearest-scope `AGENTS.md` | n/a — prose only | `tests/projection.test.ts` | AGENTS.md convention (Copilot, Windsurf, Aider, Junie) | 2026-08-28 |

## Google verification

2026-12-16, macOS arm64, Darwin 27.3.0, Trove `2026.12.16.1`. These are tested versions, not minimum versions. See the [pinned smoke test and checksums](../tests/acceptance/google-native.md) and [release checks](https://github.com/bravew/trove/issues/101).

| Surface | Version | Evidence and limits |
|---|---|---|
| Antigravity CLI | 1.5.32 | Strict validation, 10 copies, 73 skills plus one workflow rule, disabled refresh and removal. `trove-workflow` listed 23 skills and `AGENTS.md`. |
| Gemini CLI | 0.74.0 | 10 validated live links, 73 skills plus workflow context, refusal without consent, role change and removal. Each validation warned about the exact four-part CalVer. |
| Antigravity App | 2.41.1 | [Release notes](https://antigravity.google/changelog) and local version only. Clean-profile discovery and rule activation unverified. |
| Antigravity IDE | 2.10.0 | Release notes only. No isolated IDE available. |

Both CLI install orders restored empty inventories. Checks covered installed routing, a nested licensed audio file and Pulse's `--help` outside the checkout. No sign-in, model call, actual skill invocation or bootstrap timing test ran. No claim covers remote agents. Before claiming activation, use an authorized clean profile for **each** surface, inspect the workflow rule or context, ask for a harmless brainstorm in a fresh session, check that routing precedes tool use, locate a bundled resource, then disable or remove and verify disappearance. Repeat with a workspace-only plugin separately. Recheck stable feeds before announcing support.

## Agents

| Host | Projection | Model handling | Verified |
|---|---|---|---|
| Claude Code | `plugins/*/agents/*.md` through `plugin.json` `agents` | `sonnet`, `opus`, `haiku`, `fable`, full IDs, and `inherit` are documented. `code-reviewer` keeps `sonnet`; `security-reviewer` uses `opus`. | 2026-11-09 |
| Cursor | not emitted (`supports.agents: false`; `agents` stripped) | No Cursor agent-model contract is projected. | 2026-11-09 |
| Codex | not emitted (`supports.agents: false`; `agents` stripped) | No Codex agent-model contract is projected. | 2026-11-09 |
| Copilot CLI | the same source files are referenced by `.plugin/plugin.json` | Copilot documents `agents/*.agent.md` and model inheritance, but does not document Claude's family aliases. Sending `opus` or `sonnet` unchanged is therefore an unresolved portability risk; no rewrite is inferred. | 2026-11-09 |

`claude plugin eval` (behavioral graders and no-plugin baseline) and `/skill-doctor` (context-cost and invocation stats) complement, but do not replace, `eval:gate` or `validate:claude-manifests`. Trove's judge scores imagined responses; plugin eval runs Claude. Verified 2026-11-09.

Copilot CLI 1.0.69 is the minimum version tested for this contract. It exposes
the singular `copilot plugin install|list|uninstall|update` lifecycle. Skills
and agents resolve first-found, so project or personal customizations can
silently shadow an installed plugin component. MCP servers resolve last-found.
Plugin hooks run in the local CLI only; the cloud agent loads repository hooks
from `.github/hooks/*.json`. Prompt hooks run only for interactive
`sessionStart`, while command hooks can be exercised with fixture payloads.

## Naming

A skill `name` must equal its parent directory name (Agent Skills spec), and
the Google packages preserve that directory inside `skills/`. Four other
targets are flat roots shared with every other publisher — Codex
`~/.agents/skills/`, OpenCode `~/.config/opencode/skills/`, Copilot personal
`~/.copilot/skills`, and the `~/.claude/skills/` fallback — with no namespace
available and first-found resolution. The `trove-` prefix is what keeps a name
unique there, so it is enforced as an error by `bun run validate`. Commands are
the opposite case and are warned about the *redundant* prefix instead: they
exist only inside a plugin namespace. Analysis:
`dev-doc/2026-09-skill-name-prefix-plan.md`.

## Plugin logos

`plugin.yaml` `logo` is the only authoring field for a plugin mark. One square
file (`assets/logo.svg`, `viewBox="0 0 512 512"`) is projected by the build:

| Host | Emitted | Field |
|---|---|---|
| Antigravity | `plugin.json` | `logo` points to a verified relative asset copied into the package. |
| Cursor | `.cursor-plugin/plugin.json` and `.cursor-plugin/marketplace.json` | `logo` (`assets/logo.svg`). Relative paths are fetched from GitHub raw, so the file has to be committed. |
| Codex | `.codex-plugin/plugin.json` `interface` | `logo` and `composerIcon` (`./assets/logo.svg`); `brandColor` when `plugin.yaml` sets it |
| Claude Code, Copilot, OpenCode, Gemini | not emitted | No documented plugin-logo field. An unknown key would fail strict validation or be ignored. |

Cursor skill frontmatter `icon` is a skill glyph, not this plugin mark.
[agentplugins/agent-plugins-spec#19](https://github.com/agentplugins/agent-plugins-spec/pull/19)
proposes a portable `icon`; project it only after that field is in the spec
this repo validates against. Verified 2026-09-28 against
[Cursor's plugin reference](https://cursor.com/docs/reference/plugins) and
[Codex plugin packaging](https://developers.openai.com/plugins/build/plugins).

## Fields that are deliberately not emitted

| Field | Where | Why |
|---|---|---|
| `allowed-tools` | Codex, OpenCode, Antigravity, Gemini, AGENTS.md | The spec encodes it as a space-separated list, which cannot represent an authored pattern containing whitespace such as `Bash(git *)`. Hosts that ignore the field get nothing rather than a corrupt token. Tracked by `HostCapabilities.supportsToolAllowlistMetadata`. |
| `disable-model-invocation` | everywhere, unless explicitly authored | It means manual-only. `user-invocable: false` means the opposite — model-only. Translating one into the other inverted 22 skills in Cursor. Author manual-only intent as `activation.manual: true`, or per host via `host-overrides`. |
| `version` | everywhere | Removed from the authoring vocabulary: it reached no host and duplicated the repository `VERSION`, which is what every generated manifest is stamped from. |
| `logo` | Claude Code, Copilot, OpenCode, Gemini plugin manifests | Those hosts have no documented plugin-logo field. Antigravity, Cursor and Codex receive the projection in Plugin logos above. |

## Installer layout

`./setup` records every symlink it creates in `~/.trove/installed-links.tsv`,
never overwrites an entry it did not create, and `./setup --uninstall` removes
exactly what it installed. `tests/acceptance/setup-links.sh` proves all three in
a disposable `HOME`. Copilot plugin ownership is recorded separately in
`installed-copilot-plugins.txt`; a marketplace sentinel is written only when
setup registered it. Existing plugins are left user-owned, role changes remove
only setup-owned plugins, and marketplace removal never uses `--force`.

Google setup uses native commands and [per-client ownership ledgers](user-config.md#google-installer-state). The offline lifecycle tests run with `bun run test:acceptance:setup`. Native CLI tests run separately.
