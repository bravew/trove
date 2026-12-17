// Never package local settings or credentials. Sync must stop before replacing
// a directory containing these files, even if Git ignores them.
export function isPrivateSupportName(name: string): boolean {
  return name === ".git"
    || /^\.env(?:\.|$)/.test(name)
    || [".npmrc", ".netrc", "settings.local.json", "credentials.json"].includes(name);
}

/**
 * Names that must never enter a skill support-file copy or the upstream lock.
 * Running a vendored Python engine locally creates the bytecode, and installing
 * the Remotion composition creates `node_modules` next to its `package.json`,
 * and `uv sync` on a skill's `scripts/pyproject.toml` creates `.venv` (plus
 * pytest, ruff, and setuptools caches). All are build products of a local run,
 * not skill content.
 */
export function isUnownedSupportName(name: string): boolean {
  return isPrivateSupportName(name)
    || name === "__pycache__"
    || name === ".DS_Store"
    || name === "node_modules"
    || name === ".venv"
    || name === ".pytest_cache"
    || name === ".ruff_cache"
    || name.endsWith(".egg-info")
    || name.endsWith(".pyc");
}
