/**
 * Skill platform eligibility.
 *
 * A skill entry in plugin.yaml either lists its platforms or falls back to
 * DEFAULT_SKILL_PLATFORMS. The Google hosts are deliberately absent from the
 * default: Antigravity and Gemini CLI packages ship only skills that name them
 * explicitly, so adding a host never silently widens an existing entry.
 */

export const DEFAULT_SKILL_PLATFORMS: readonly string[] = ["claude", "cursor", "codex", "agents", "copilot"];

/** Hosts whose packages are assembled by scripts/lib/google-packages.ts. */
export const GOOGLE_HOSTS = ["antigravity", "gemini"] as const;
export type GoogleHost = (typeof GOOGLE_HOSTS)[number];

export function isGoogleHost(value: string): value is GoogleHost {
  return GOOGLE_HOSTS.some((host) => host === value);
}

export function skillTargetsHost(entry: { platforms?: string[] }, host: string): boolean {
  if (entry.platforms !== undefined && !Array.isArray(entry.platforms)) {
    throw new Error("Skill platforms must be an array");
  }
  return (entry.platforms ?? DEFAULT_SKILL_PLATFORMS).includes(host);
}
