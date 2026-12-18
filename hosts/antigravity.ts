import type { HostConfig } from "./types";
import { googleRewrites, SKILL_DIR_NOTE } from "./skill-dir-note";

/**
 * Google Antigravity host (App, IDE, and the `agy` CLI).
 *
 * The platform name is `antigravity`; `agy` is only the CLI executable.
 *
 *   - gen-skills stages strict-projection skills in `output/antigravity/.agents/skills`.
 *     That tree is build input, not something to install beside a plugin.
 *   - gen-plugins assembles one native plugin per eligible Trove plugin in
 *     `output/antigravity/plugins/<name>/`: a root `plugin.json`, `skills/`,
 *     `routing.md`, and for trove-workflow the anchor as `rules/AGENTS.md`.
 *
 * There is no registered marketplace. Packages install from a local
 * directory with `agy plugin install <dir>`, or from the committed mirror
 * `antigravity-plugins/<name>` by GitHub tree URL, so `features.marketplace`
 * is false and the host never writes Codex's `.agents/plugins/marketplace.json`.
 *
 * Verified against antigravity.google/docs/plugins, /docs/build-plugins,
 * /docs/skills, and schemas/v1/plugin.json — see docs/host-matrix.md.
 */
const antigravity: HostConfig = {
  name: "antigravity",
  displayName: "Google Antigravity",
  pluginSubdir: "antigravity",
  manifestFile: "plugin.json",
  marketplaceSubdir: "output/antigravity/plugins",

  projections: ["skill", "antigravity-plugin"],
  skillProjection: "strict",
  skillOutputDir: ".agents/skills",

  features: {
    skills: true,
    commands: false,
    hooks: false,
    agents: false,
    mcp: false,
    rules: true,
    marketplace: false,
    autoUpdate: false,
  },

  capabilities: {
    supportsInlineSkill: true,
    supportsRuleFiles: true,
    supportsImportedMemory: false,
    supportsAgentsMd: false,
    supportsToolAllowlistMetadata: false,
  },

  contentRewrites: googleRewrites("../routing.md"),

  stripPluginFields: ["hooks", "agents", "mcp_servers", "commands"],

  skillDirNote: SKILL_DIR_NOTE,
};

export default antigravity;
