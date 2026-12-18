import { afterEach, beforeEach, expect, test } from "bun:test";
import * as fs from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { execFileSync } from "node:child_process";
import { buildGooglePackages, validateGooglePackages } from "../scripts/lib/google-packages";
import { GOOGLE_HOSTS } from "../scripts/lib/platforms";

const repo = resolve(import.meta.dir, "..");
let root: string;
function write(file: string, value: string, mode = 0o644) {
  const target = join(root, file);
  fs.mkdirSync(dirname(target), { recursive: true });
  fs.writeFileSync(target, value, { mode });
  if (mode & 0o111) fs.chmodSync(target, mode);
}
const targets = ["gemini", "antigravity"];
const entry = { path: "./skills/trove-demo", platforms: targets };
const anchor = { path: "./skills/using-demo", platforms: targets };
const excluded = [{ path: "./skills/other", platforms: ["claude"] }, { path: "./skills/implicit" }];
function register(skills: { path: string; platforms?: string[]; category?: string }[], name = "trove-demo") {
  write(`plugins/${name}/plugin.yaml`, JSON.stringify({ name, description: "Fixture", skills }));
}
function build() {
  execFileSync(process.execPath, [join(repo, "scripts/gen-plugins.ts")], {
    cwd: tmpdir(), env: { ...process.env, TROVE_GENERATOR_ROOT: root }, stdio: "pipe",
  });
}
const template = "skills/tools/trove-demo/SKILL.md.tmpl";
const demo = "---\nname: trove-demo\ndescription: Example\nuser-invocable: false\ntriggers: [find example]\n---\n# Demo\n";
const helper = "scripts/sub/helper.sh";
const workflow = "---\nname: using-demo\ndescription: Example bootstrap\n---\n# using-demo\nRead routing.md.\n";
beforeEach(() => {
  root = fs.mkdtempSync(join(tmpdir(), "google packages "));
  write("VERSION", "2026.5.1.1");
  register([entry, anchor, ...excluded]);
  register(excluded, "trove-empty");
  write(template, demo);
  write("skills/tools/using-demo/SKILL.md.tmpl", workflow);
  for (const dir of ["skills/tools", ...targets.map((h) => `output/${h}/.agents/skills`)]) {
    write(`${dir}/trove-demo/${helper}`, "#!/bin/sh\nexit 0\n", 0o755);
    write(`${dir}/trove-demo/scripts/.env`, "not shipped");
    write(`${dir}/trove-demo/scripts/__pycache__/cached.pyc`, "not shipped");
    write(`${dir}/trove-demo/SKILL.md`, `---\nname: trove-demo\ndescription: Example\n---\n${dir}\n[helper](${helper})\n`);
    write(`${dir}/using-demo/SKILL.md`, workflow);
  }
});
afterEach(() => fs.rmSync(root, { force: true, recursive: true }));

test("one build renders current host-only routing, preserves executable helpers and prunes obsolete output", () => {
  build();
  for (const host of GOOGLE_HOSTS) {
    const plans = validateGooglePackages(root, host);
    expect(plans).toEqual([{ plugin: "trove-demo", skills: ["trove-demo"], anchor: "using-demo" }]);
    const dir = join(root, `output/${host}/plugins/trove-demo`);
    const routing = fs.readFileSync(join(dir, "routing.md"), "utf8");
    expect(routing).toContain("find example");
    expect(routing).not.toMatch(/other|implicit|using-demo/);
    const skill = join(dir, "skills/trove-demo");
    expect(fs.readFileSync(join(skill, "SKILL.md"), "utf8")).toContain(`output/${host}/`);
    expect(fs.statSync(join(skill, helper)).mode & 0o111).toBe(0o111);
    expect(fs.readdirSync(join(skill, "scripts"))).toEqual(["sub"]);
  }
  write("VERSION", "2026.5.2");
  write(template, demo.replace("find example", "new trigger"));
  register([{ ...entry, platforms: ["antigravity"] }]);
  build();
  expect(fs.readdirSync(join(root, "output/gemini/plugins"))).toEqual([]);
  const dir = join(root, "output/antigravity/plugins/trove-demo");
  expect(fs.existsSync(join(dir, "rules"))).toBe(false);
  expect(fs.readFileSync(join(dir, "routing.md"), "utf8")).toContain("new trigger");
  expect(JSON.parse(fs.readFileSync(join(dir, "plugin.json"), "utf8")).version).toBe("2026.5.2");
});

test("only the supported orchestration guide is bundled and verified", () => {
  const doc = "docs/orchestration.md";
  write(doc, "# Guide\n");
  for (const host of GOOGLE_HOSTS) {
    const md = `output/${host}/.agents/skills/trove-demo/SKILL.md`;
    const content = fs.readFileSync(join(root, md), "utf8");
    write(md, content + `[guide](../../${doc}#example)\n`);
    buildGooglePackages(root, host);
    const guide = join(root, `output/${host}/plugins/trove-demo`, doc);
    expect(fs.readFileSync(guide, "utf8")).toBe("# Guide\n");
    fs.unlinkSync(guide);
    expect(() => validateGooglePackages(root, host)).toThrow(doc);
    write(md, content + "[other](../../docs/../VERSION)\n");
    expect(() => buildGooglePackages(root, host)).toThrow("VERSION");
  }
});

test("bootstrap resources resolve from each context without exposing a second skill", () => {
  const checklist = "references/checklist.md";
  for (const dir of ["skills/tools", ...targets.map(h => `output/${h}/.agents/skills`)]) {
    write(`${dir}/using-demo/${checklist}`, "# Checklist");
    write(`${dir}/using-demo/SKILL.md`, workflow + `[tasks](./${checklist}#items)\n[skill-dir]/${checklist}\n`);
  }
  for (const host of GOOGLE_HOSTS) {
    buildGooglePackages(root, host);
    const dir = join(root, `output/${host}/plugins/trove-demo`);
    const context = join(dir, host === "gemini" ? "GEMINI.md" : "rules/AGENTS.md");
    const body = fs.readFileSync(context, "utf8");
    const link = body.match(/\[tasks\]\(([^)]+)#items\)/)![1];
    const resource = resolve(dirname(context), link);
    expect(fs.readFileSync(resource, "utf8")).toBe("# Checklist");
    expect(body).toContain(`[skill-dir]/${link}`);
    expect(fs.readdirSync(join(dir, "skills"))).toEqual(["trove-demo"]);
    fs.unlinkSync(resource);
    expect(() => validateGooglePackages(root, host)).toThrow(checklist);
  }
});

test("package files retain their recorded permissions under umask 077", () => {
  const previous = process.umask(0o077);
  try {
    for (const host of GOOGLE_HOSTS) {
      buildGooglePackages(root, host);
      const dir = join(root, `output/${host}/plugins/trove-demo`);
      expect(fs.statSync(join(dir, "skills/trove-demo", helper)).mode & 0o777).toBe(0o755);
      expect(fs.statSync(join(dir, "routing.md")).mode & 0o777).toBe(0o644);
    }
  } finally {
    process.umask(previous);
  }
});

test("plugin-local templates produce strict staged skills, resources and routing", () => {
  const local = "plugins/trove-demo/skills/trove-local";
  register([entry, { path: "./skills/trove-local", platforms: targets, category: "code" }]);
  write("marketplace.yaml", JSON.stringify({
    name: "fixture", owner: { name: "Fixture" }, metadata: { version: "2026.5.1.1" },
    plugins: [{ name: "trove-demo", source: "trove-demo", description: "Demo", tags: [], roles: [] }],
  }));
  write(`${local}/SKILL.md.tmpl`, demo.replace("trove-demo", "trove-local").replace("find example", "local trigger") + `[helper](${helper})\n`);
  write(`${local}/${helper}`, "local helper\n", 0o755);
  for (const file of ["scripts", "hosts", "templates", "categories.yaml"]) {
    fs.cpSync(join(repo, file), join(root, file), { recursive: true });
  }
  fs.symlinkSync(join(repo, "node_modules"), join(root, "node_modules"));
  for (const host of GOOGLE_HOSTS) {
    execFileSync(process.execPath, [join(root, "scripts/gen-skills.ts"), "--host", host], { cwd: root, stdio: "pipe" });
    expect(fs.existsSync(join(root, `output/${host}/.agents/skills/trove-local/SKILL.md`))).toBe(true);
  }
  build();
  execFileSync(process.execPath, [join(root, "scripts/gen-marketplace.ts")], { cwd: root, stdio: "pipe" });
  const catalog = JSON.parse(fs.readFileSync(join(root, "catalog.json"), "utf8"));
  expect(catalog.skills[0]).toMatchObject({ name: "trove-local", description: "Example", platforms: targets });
  for (const host of GOOGLE_HOSTS) {
    expect(validateGooglePackages(root, host)[0].skills).toEqual(["trove-demo", "trove-local"]);
    const dir = join(root, `output/${host}/plugins/trove-demo`);
    expect(fs.readFileSync(join(dir, "routing.md"), "utf8")).toContain("local trigger");
    expect(fs.readFileSync(join(dir, "skills/trove-local", helper), "utf8")).toBe("local helper\n");
  }
});

test("invalid declarations, unsafe trees and missing references never replace a valid package", () => {
  const generate = () => buildGooglePackages(root, "gemini");
  generate();
  register([entry, entry]);
  expect(generate).toThrow(/duplicate/);
  register([{ ...entry, path: "./skills/../trove-demo" }]);
  expect(generate).toThrow(/invalid skill path/);
  register([entry]);
  write(template, demo.replace("user-invocable: false", "activation: {manual: true}"));
  expect(generate).toThrow(/manual-only/);
  write(template, demo);
  const base = "output/gemini/.agents/skills/trove-demo";
  const md = `${base}/SKILL.md`;
  fs.unlinkSync(join(root, md));
  expect(generate).toThrow(/SKILL.md/);
  write(md, "---\nname: wrong\ndescription: Example\n---\nBody");
  expect(generate).toThrow(/name/);
  write(md, "---\nname: trove-demo\ndescription: Example\n---\n[skill-dir]/scripts/gone.py");
  expect(generate).toThrow(/gone.py/);
  fs.symlinkSync(join(root, "VERSION"), join(root, base, "scripts/link"));
  expect(generate).toThrow(/unsafe file/);
  expect(fs.existsSync(join(root, "output/gemini/plugins/trove-demo/GEMINI.md"))).toBe(true);
});

test("offline validation rejects tampered resources, context, manifests, extras and stale versions", () => {
  const check = () => validateGooglePackages(root, "gemini");
  const base = "output/gemini/plugins/trove-demo";
  for (const file of ["GEMINI.md", "gemini-extension.json", "routing.md", "skills/using-demo/SKILL.md", "rules/AGENTS.md"]) {
    buildGooglePackages(root, "gemini");
    write(`${base}/${file}`, "invalid");
    // Stray directories are rejected before the walker reads their contents.
    expect(check).toThrow(file.includes("/") ? dirname(file) : file);
  }
  buildGooglePackages(root, "gemini");
  fs.unlinkSync(join(root, base, "skills/trove-demo", helper));
  expect(check).toThrow(helper);
  buildGooglePackages(root, "gemini");
  write("VERSION", "2026.5.2");
  expect(check).toThrow("gemini-extension.json");
});

test("info advertises only catalog-eligible install commands", () => {
  fs.mkdirSync(join(root, "bin"));
  fs.copyFileSync(join(repo, "bin/trove"), join(root, "bin/trove"));
  for (const dir of ["scripts", "node_modules"]) fs.symlinkSync(join(repo, dir), join(root, dir));
  for (const host of GOOGLE_HOSTS) {
    write("catalog.json", JSON.stringify({ plugins: [{ name: "trove-demo", skills: [], platforms: [host] }] }));
    const info = execFileSync(process.execPath, [join(root, "bin/trove"), "info", "trove-demo"], { encoding: "utf8" });
    expect(info).toContain(`./output/${host}/plugins/trove-demo`);
    expect(info.includes("agy plugin install")).toBe(host === "antigravity");
    expect(info.includes("gemini extensions link")).toBe(host === "gemini");
    expect(info).not.toContain("@trove");
  }
});
