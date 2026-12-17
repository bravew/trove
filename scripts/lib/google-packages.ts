/** Native directory packages, not marketplace manifests. Build and validation
 * use the same inventory of expected bytes, including the executable bits. */
import * as fs from "node:fs";
import * as path from "node:path";
import { getHost } from "../../hosts";
import { SKILL_DIR_NOTE } from "../../hosts/skill-dir-note";
import { validateAgentSkillFrontmatter } from "./agent-skills-spec";
import { projectPluginLogo } from "./plugin-logo";
import { skillTargetsHost, type GoogleHost } from "./platforms";
import { collectRouting, renderHostFragment, type RoutingRow } from "./routing";
import { findSecretMatches, shouldScanSkillScript } from "./secret-scan";
import { parseTemplate } from "./skill-parser";
import { SKILL_SUPPORT_DIRS } from "./skill-support-dirs";
import { isUnownedSupportName } from "./support-files";

interface PackagePlan {
  plugin: string;
  skills: string[];
  anchor?: string;
}

interface FileEntry {
  bytes: Buffer;
  mode: number;
}

type Tree = Map<string, FileEntry>;

function text(value: string): FileEntry {
  return { bytes: Buffer.from(value), mode: 0o644 };
}

function regularFile(file: string): FileEntry {
  const stat = fs.lstatSync(file, { throwIfNoEntry: false });
  if (!stat?.isFile()) throw new Error(`Missing or unsafe file: ${file}`);
  const bytes = fs.readFileSync(file);
  if (shouldScanSkillScript(file) && findSecretMatches(file, bytes.toString()).length) {
    throw new Error(`Possible secret in ${file}`);
  }
  return { bytes, mode: stat.mode & 0o777 };
}

function checkDirectory(dir: string): void {
  if (!fs.lstatSync(dir, { throwIfNoEntry: false })?.isDirectory()) {
    throw new Error(`Missing or unsafe directory: ${dir}`);
  }
}

/** Never follow a symlink (including at a support directory's root). */
function collectFiles(root: string, relative: string, tree: Tree): void {
  const dir = path.join(root, relative);
  checkDirectory(dir);
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (isUnownedSupportName(entry.name)) continue;
    const file = path.posix.join(relative, entry.name);
    if (entry.isDirectory()) collectFiles(root, file, tree);
    else tree.set(file, regularFile(path.join(root, file)));
  }
}

function supportFiles(dir: string): Tree {
  const tree: Tree = new Map();
  for (const support of SKILL_SUPPORT_DIRS) {
    if (fs.lstatSync(path.join(dir, support), { throwIfNoEntry: false })) collectFiles(dir, support, tree);
  }
  return tree;
}

const guide = "docs/orchestration.md";

// Resolve only known package resources. A Markdown link must never choose a
// filesystem path to read from the checkout.
function includeDocuments(root: string, plugin: string, body: string, files: Tree) {
  for (const [, ref] of body.matchAll(/\]\((\.\.\/[^)#]+)(?:#[^)]*)?\)/g)) {
    if (ref === "../../routing.md") continue;
    if (ref !== `../../${guide}`) throw new Error(`${plugin}: unsupported package link ${ref}`);
    checkDirectory(path.join(root, "docs"));
    files.set(`${plugin}/${guide}`, regularFile(path.join(root, guide)));
  }
}

function contextBody(body: string, context: string): string {
  const prefix = path.posix.dirname(context) === "." ? "" : "../";
  return body
    .replace(SKILL_DIR_NOTE.note, SKILL_DIR_NOTE.note.replace("this SKILL.md", `this ${path.posix.basename(context)}`))
    .replace(/(\]\(|\[skill-dir\]\/)(?:\.\/)?(?=(?:references|scripts|assets)\/)/g, `$1${prefix}bootstrap/`)
    .replaceAll(`](../../${guide}`, `](${prefix}${guide}`)
    .replaceAll("../../routing.md", `${prefix}routing.md`);
}

/** Check concrete resource paths, not illustrative filenames like <tool>.py. */
function checkReferences(skill: string, body: string, files: Tree): void {
  const paths = [
    /\[skill-dir\]\/([\w./-]+)/g,
    /\]\((?:\.\/)?((?:references|scripts|assets)\/[^)#]+)(?:#.*?)?\)/g,
  ];
  for (const pattern of paths) {
    for (const match of body.matchAll(pattern)) {
      const ref = match[1].replace(/[./]+$/, "");
      if (!files.has(ref) && ![...files.keys()].some((file) => file.startsWith(`${ref}/`))) {
        throw new Error(`${skill}/SKILL.md references missing resource: ${ref}`);
      }
    }
  }
}

function stagedSkill(dir: string, row: RoutingRow): { files: Tree; body: string } {
  checkDirectory(dir);
  const markdown = regularFile(path.join(dir, "SKILL.md"));
  const parsed = parseTemplate(markdown.bytes.toString());
  const { errors } = validateAgentSkillFrontmatter(parsed.frontmatter, row.name);
  if (errors.length || !parsed.body.trim()) {
    throw new Error(`${dir}/SKILL.md: ${errors.map((e) => e.message).join(", ") || "empty body"}`);
  }
  const files = supportFiles(dir);
  // A removed staged helper must not go unnoticed even if the template
  // references it indirectly (e.g. a Python module imported by a script).
  const authored = supportFiles(path.dirname(row.template));
  for (const file of new Set([...authored.keys(), ...files.keys()])) {
    const a = authored.get(file), b = files.get(file);
    if (!a || !b || !a.bytes.equals(b.bytes) || ((a.mode ^ b.mode) & 0o111)) {
      throw new Error(`Missing or stale staged resource: ${row.name}/${file}`);
    }
  }
  checkReferences(row.name, parsed.body, files);
  files.set("SKILL.md", markdown);
  return { files, body: parsed.body.trimStart() };
}

function expectedPackages(root: string, host: GoogleHost) {
  const config = getHost(host);
  const version = fs.readFileSync(path.join(root, "VERSION"), "utf8").trim();
  if (!version) throw new Error("Empty VERSION");
  const routing = collectRouting(root);
  const hostDir = path.join(root, "output", host);
  const staged = path.join(hostDir, config.skillOutputDir!);
  const packages = path.join(hostDir, "plugins");
  const plans: PackagePlan[] = [];
  const files: Tree = new Map();
  const shipped = new Set<string>();
  for (const { name, description, yaml } of routing.plugins) {
    const selected = (yaml.skills ?? []).filter((entry) => skillTargetsHost(entry, host));
    if (!selected.length) continue;
    if (!/^[a-z0-9-]+$/.test(name) || name !== yaml.name || !description?.trim()) {
      throw new Error(`Invalid ${host} plugin name or description: ${name}`);
    }
    const plan: PackagePlan = { plugin: name, skills: [] };
    const routes = routing.byPlugin.get(name) ?? [];
    checkDirectory(path.dirname(staged));
    checkDirectory(staged);
    for (const entry of selected) {
      const skill = /^\.\/skills\/([a-z0-9-]+)$/.exec(entry.path)?.[1];
      if (!skill) throw new Error(`${name}: invalid skill path ${entry.path}`);
      if (shipped.has(skill)) throw new Error(`${host}: duplicate skill ${skill}`);
      shipped.add(skill);
      const rows = routes.filter((row) => row.name === skill && row.platforms.includes(host));
      if (rows.length !== 1) throw new Error(`${host}: missing or duplicate template for ${skill} (${rows.length})`);
      if (rows[0].manualOnly) {
        throw new Error(`${skill} is manual-only. Remove ${host} from its platforms; strict skills cannot enforce this.`);
      }
      const source = stagedSkill(path.join(staged, skill), rows[0]);
      includeDocuments(root, name, source.body, files);
      if (skill.startsWith("using-")) {
        if (plan.anchor || !source.body.includes(`# ${skill}\n`)) throw new Error(`${name}: invalid or duplicate bootstrap`);
        plan.anchor = skill;
        const context = host === "gemini" ? "GEMINI.md" : "rules/AGENTS.md";
        files.set(`${name}/${context}`, text(contextBody(source.body, context)));
        for (const [file, contents] of source.files) {
          if (file !== "SKILL.md") files.set(`${name}/bootstrap/${file}`, contents);
        }
      } else {
        plan.skills.push(skill);
        for (const [file, contents] of source.files) files.set(`${name}/skills/${skill}/${file}`, contents);
      }
    }
    const common = { name, version, description };
    let manifest;
    if (host === "antigravity") {
      const pluginDir = path.join(root, "plugins", name);
      const logo = projectPluginLogo(pluginDir, yaml).cursorLogo;
      if (logo) files.set(`${name}/${logo}`, regularFile(path.join(pluginDir, logo)));
      manifest = { $schema: "https://antigravity.google/schemas/v1/plugin.json", ...common, logo };
    } else {
      manifest = { ...common, contextFileName: plan.anchor ? "GEMINI.md" : undefined };
    }
    files.set(`${name}/${config.manifestFile}`, text(JSON.stringify(manifest, null, 2) + "\n"));
    files.set(`${name}/routing.md`, text(renderHostFragment(routing, name, host)));
    plans.push(plan);
  }
  return { packages, plans, files };
}

/** Compare the whole tree, including empty stray package/skill directories. */
function checkTree(root: string, expected: Tree): void {
  const dirs = new Set<string>();
  for (const file of expected.keys()) {
    for (let dir = path.posix.dirname(file); dir !== "."; dir = path.posix.dirname(dir)) dirs.add(dir);
  }
  const missing = new Set(expected.keys());
  function visit(relative: string): void {
    const dir = path.join(root, relative);
    checkDirectory(dir);
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const file = path.posix.join(relative, entry.name);
      if (entry.isDirectory() && dirs.has(file)) {
        visit(file);
        continue;
      }
      const target = expected.get(file);
      if (!target || !entry.isFile()) throw new Error(`Unexpected package entry: ${file}`);
      const full = path.join(root, file);
      if (!fs.readFileSync(full).equals(target.bytes) || ((fs.statSync(full).mode ^ target.mode) & 0o111)) {
        throw new Error(`Stale package file: ${file}`);
      }
      missing.delete(file);
    }
  }
  visit("");
  if (missing.size) throw new Error(`Missing package file: ${missing.values().next().value}`);
}

export function validateGooglePackages(root: string, host: GoogleHost): PackagePlan[] {
  const { packages, plans, files } = expectedPackages(root, host);
  checkTree(packages, files);
  return plans;
}

/** Only the generated plugins/ subtree belongs to this writer. Build and check
 * a complete replacement on the same filesystem before retiring the old one. */
export function buildGooglePackages(root: string, host: GoogleHost): PackagePlan[] {
  const { packages, plans, files } = expectedPackages(root, host);
  const parent = path.dirname(packages);
  fs.mkdirSync(parent, { recursive: true });
  const temp = fs.mkdtempSync(path.join(parent, ".packages-"));
  const next = path.join(temp, "next");
  const previous = path.join(temp, "previous");
  try {
    fs.mkdirSync(next);
    for (const [file, { bytes, mode }] of files) {
      const dest = path.join(next, file);
      fs.mkdirSync(path.dirname(dest), { recursive: true });
      fs.writeFileSync(dest, bytes, { mode });
      if (mode & 0o111) fs.chmodSync(dest, mode);
    }
    checkTree(next, files);
    if (fs.existsSync(packages)) {
      checkDirectory(packages);
      fs.renameSync(packages, previous);
    }
    try {
      fs.renameSync(next, packages);
    } catch (error) {
      if (fs.existsSync(previous)) fs.renameSync(previous, packages);
      throw error;
    }
    fs.rmSync(previous, { recursive: true, force: true });
  } finally {
    // Preserve the backup even if rollback itself failed.
    if (!fs.existsSync(previous)) fs.rmSync(temp, { recursive: true, force: true });
  }
  return plans;
}
