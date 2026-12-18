/**
 * Path guidance for hosts that receive `[skill-dir]` in place of
 * `${CLAUDE_SKILL_DIR}`. Neither Gemini CLI nor Antigravity expands either
 * form in skill prose, so the skill must say how to resolve it.
 */
export const SKILL_DIR_NOTE = {
  token: "[skill-dir]",
  note:
    "> **Paths:** `[skill-dir]` is the directory that contains this SKILL.md. " +
    "It is not an environment variable. Replace it with that directory's absolute path " +
    "(quoted, since it may contain spaces) before you run a command or open a file.",
} as const;

// A native package has its own filtered routing index and no repository fallback.
export function googleRewrites(contextRoute: string) {
  return [
    { from: "${CLAUDE_SKILL_DIR}", to: SKILL_DIR_NOTE.token },
    { from: "<skill-dir>", to: SKILL_DIR_NOTE.token },
    {
      from: "See `AGENTS.md` (or `docs/routing.md` in the marketplace) for the per-plugin routing index.",
      to: "In a native package, read `../../routing.md` relative to this SKILL.md for the available skills.",
    },
    {
      from: "Routing source: read the generated routing fragment `routing.md` next to the plugin manifest when this plugin is installed. The repository aggregate lives at `docs/routing.md`; use it as the fallback when the plugin fragment is not present.",
      to: `Routing source: read \`${contextRoute}\` relative to this file in the installed package. Activate available skills by their descriptions, not as slash commands.`,
    },
    {
      from: "Decision gates use the standard format documented in `scripts/lib/decision-gate.ts`:",
      to: "Decision gates use this format:",
    },
  ];
}
