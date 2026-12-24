import { expect, test } from "bun:test";
import * as fs from "fs";
import * as path from "path";
import { parse } from "yaml";

const ROOT = path.resolve(import.meta.dir, "..");
const PLUGIN = path.join(ROOT, "plugins", "trove-research");
const SKILL = "trove-deep-research";

function frontmatter(...segments: string[]): string {
  const text = fs.readFileSync(path.join(PLUGIN, ...segments, SKILL, "SKILL.md"), "utf8");
  return text.slice(4, text.indexOf("\n---", 4));
}

test("trove-deep-research targets every host except Claude Code", () => {
  const plugin = parse(fs.readFileSync(path.join(PLUGIN, "plugin.yaml"), "utf8"));
  const entry = plugin.skills.find((skill: { path: string }) => skill.path.endsWith(`/${SKILL}`));
  expect([...entry.platforms].sort()).toEqual([
    "agents", "antigravity", "codex", "copilot", "cursor", "gemini", "opencode",
  ]);
});

// Claude Code scans a plugin's skills/ directory even for skills its manifest
// does not list, so the platform list alone would not keep this one out.
test("the copy Claude Code scans cannot be invoked by the model or the user", () => {
  const fm = frontmatter("skills");
  expect(fm).toMatch(/^disable-model-invocation: true$/m);
  expect(fm).toMatch(/^user-invocable: false$/m);
});

test("the Cursor and Copilot copies stay invocable", () => {
  for (const root of [".agents", ".copilot"]) {
    const fm = frontmatter(root, "skills");
    expect(fm).not.toMatch(/^disable-model-invocation:/m);
    expect(fm).not.toMatch(/^user-invocable:/m);
  }
});
