// Offline cross-check: catalog, selectors, CLI and native directories must agree.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import * as fs from "node:fs";
import { join, resolve } from "node:path";
import catalog from "../../catalog.json";
import { validateGooglePackages } from "../../scripts/lib/google-packages";
import { isGoogleHost } from "../../scripts/lib/platforms";

const host = process.argv[2];
assert(isGoogleHost(host), "Expected antigravity or gemini");
const root = resolve(import.meta.dir, "../..");
const plans = validateGooglePackages(root, host);
const packages = join(root, "output", host, "plugins");
const context = host === "gemini" ? "GEMINI.md" : "rules/AGENTS.md";
const plugins = catalog.plugins.filter((p) => p.platforms.includes(host));
const skills = catalog.skills.filter((s) => s.platforms.includes(host));
const names = plugins.map((p) => p.name).sort();
assert.deepEqual(plans.map((p) => p.plugin).sort(), names);
assert.equal(new Set(skills.map((s) => s.name)).size, skills.length, "duplicate logical skill");
const logical: string[] = [];
for (const { plugin, anchor } of plans) {
  const dir = join(packages, plugin);
  const bundled = join(dir, "skills");
  const installed = fs.existsSync(bundled) ? fs.readdirSync(bundled) : [];
  assert(!installed.some((s) => s.startsWith("using-")), `${plugin}: duplicated bootstrap`);
  if (anchor) {
    const body = fs.readFileSync(join(dir, context), "utf8");
    assert.equal(body.split(`# ${anchor}\n`).length, 2);
    assert(body.includes(host === "gemini" ? "`routing.md`" : "`../routing.md`"));
    assert(!body.includes("docs/routing.md"));
    installed.push(anchor);
  }
  logical.push(...installed.map((name) => `${plugin}:${name}`));
}
assert.deepEqual(logical.sort(), skills.map((s) => `${s.plugin}:${s.name}`).sort());
function run(...args: string[]) {
  return execFileSync(process.execPath, args, { cwd: root, encoding: "utf8" }).trimEnd();
}
for (const role of ["all", "dev", "design", "pm", "devops"]) {
  const selected = run("scripts/select-plugins.ts", role, host).split("\n").filter(Boolean);
  assert.deepEqual(selected.sort(), plugins.filter((p) => role === "all" || p.roles.includes(role)).map((p) => p.name).sort());
}
function listed(...args: string[]) {
  return [...run("bin/trove", "list", `--platform=${host}`, ...args).matchAll(/^  (\S+)/gm)].map((m) => m[1]).sort();
}
assert.deepEqual(listed(), names);
assert.deepEqual(listed("--skills"), logical);
console.log(`${host}: ${names.length} packages, ${logical.length} logical skills; catalog, CLI, roles and bootstrap match`);
