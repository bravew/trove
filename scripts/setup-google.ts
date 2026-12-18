// Called under setup's lock. Never infer ownership from a name, or replace a
// native refusal with a raw link. Both clients share ~/.gemini but not state.
import * as fs from "node:fs";
import { join, resolve } from "node:path";
import { createHash } from "node:crypto";
import { spawnSync } from "node:child_process";

import { isGoogleHost } from "./lib/platforms";

const [requestedHost, role] = process.argv.slice(2);
if (!isGoogleHost(requestedHost)) throw new Error("Unknown Google host");
const host = requestedHost;
const gemini = host === "gemini";
const method = gemini ? "link" : "install";
const root = fs.realpathSync(resolve(import.meta.dir, ".."));
const home = fs.realpathSync(process.env.HOME!);
const state = process.env.TROVE_HOME || join(home, ".trove");
const ledger = join(state, `installed-${host}.json`);
const links = join(state, "installed-links.tsv");
const packages = join(root, "output", host, "plugins");
const installed = join(home, ".gemini", gemini ? "extensions" : "config/plugins");
const source = (name: string) => join(packages, name);
const destination = (name: string) => join(installed, name);
const stat = (path: string) => fs.lstatSync(path, { throwIfNoEntry: false });
const validName = (s: unknown): s is string => typeof s === "string" && /^[a-z][a-z0-9-]*$/.test(s);
const record = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

function json(file: string): unknown {
  if (!stat(file)?.isFile()) throw new Error(`Expected a regular file: ${file}`);
  try { return JSON.parse(fs.readFileSync(file, "utf8")); }
  catch { throw new Error(`Invalid JSON in ${file}`); }
}

function atomicWrite(file: string, data: string) {
  const tmp = `${file}.${process.pid}.tmp`;
  fs.writeFileSync(tmp, data, { flag: "wx", mode: 0o600 });
  fs.renameSync(tmp, file);
}

function run(command: string, args: string[], capture = false): string {
  // `gemini extensions list` (0.74) prints its inventory on stderr. Link
  // and uninstall always inherit the terminal, including native prompts.
  const captureBoth = command === "gemini" && capture;
  const result = spawnSync(command, args, {
    stdio: ["inherit", capture ? "pipe" : "inherit", captureBoth ? "pipe" : "inherit"], encoding: "utf8",
  });
  const output = (result.stdout ?? "") + (result.stderr ?? "");
  if (result.error || result.status !== 0) {
    if (output) console.error(output);
    throw new Error(`${command} ${args.join(" ")} failed (${result.error?.message ?? result.signal ?? result.status})`);
  }
  return output;
}

// Include paths, lengths and executable bits. Reject links (even dangling
// ones) rather than hashing bytes outside the installation.
function fingerprint(dir: string): string {
  const hash = createHash("sha256");
  function visit(relative: string) {
    const path = join(dir, relative);
    const info = fs.lstatSync(path);
    if (info.isDirectory()) {
      hash.update(JSON.stringify([relative, "dir"]));
      for (const entry of fs.readdirSync(path).sort()) visit(join(relative, entry));
    } else if (info.isFile()) {
      hash.update(JSON.stringify([relative, info.size, info.mode & 0o111]));
      hash.update(fs.readFileSync(path));
    } else throw new Error(`Unsafe entry: ${path}`);
  }
  visit("");
  return hash.digest("hex");
}

type Ownership = {
  name: string; source: string; path: string; identity: string; digest: string;
  restoreDisabled?: true; // Retry a failed disable, not a snapshot of user preferences.
};
const owned = new Map<string, Ownership>();
// Native commands are serialized. Keep the previous ownership row until the
// new copy has been identified or removal has been confirmed by both sources.
type Pending = { kind: "install" | "uninstall"; name: string };
let pending: Pending | undefined;

function readState() {
  if (!stat(ledger)) return;
  const data = json(ledger);
  if (!record(data) || data.host !== host || data.checkout !== root || data.method !== method || !Array.isArray(data.entries)) {
    throw new Error(`Invalid ledger or different checkout: ${ledger}`);
  }
  for (const row of data.entries) {
    if (!record(row) || !validName(row.name) || owned.has(row.name) || row.source !== source(row.name) ||
        row.path !== destination(row.name) || typeof row.identity !== "string" || typeof row.digest !== "string") {
      throw new Error(`Unverifiable ownership record in ${ledger}`);
    }
    const { name, source: src, path, identity, digest } = row;
    owned.set(name, { name, source: src, path, identity, digest, restoreDisabled: row.restoreDisabled === true || undefined });
  }
  if (data.pending !== undefined) {
    const op = data.pending;
    if (gemini || !record(op) || !validName(op.name) ||
        (op.kind !== "install" && op.kind !== "uninstall") || (op.kind === "uninstall" && !owned.has(op.name))) {
      throw new Error(`Invalid pending operation in ${ledger}`);
    }
    pending = { kind: op.kind, name: op.name };
  }
}

function save() {
  if (!owned.size && !pending) fs.rmSync(ledger, { force: true });
  else atomicWrite(ledger, JSON.stringify({ host, checkout: root, method, pending, entries: [...owned.values()] }, null, 2) + "\n");
}

function inspect(name: string): Ownership {
  const path = destination(name);
  const info = fs.lstatSync(path);
  if (!info.isDirectory()) throw new Error(`Not a native installation: ${path}`);
  if (gemini) {
    const metadata = json(join(path, ".gemini-extension-install.json"));
    if (!record(metadata) || metadata.type !== "link" || metadata.source !== source(name)) {
      throw new Error(`Unverified Gemini link for ${name}: check its source manually`);
    }
  }
  const identity = `${info.dev}:${info.ino}:${info.birthtimeMs}`;
  return { name, path, source: source(name), identity, digest: fingerprint(path) };
}

function verify(entry: Ownership) {
  const current = inspect(entry.name);
  if (entry.identity !== current.identity || entry.digest !== current.digest) {
    throw new Error(`Refusing to modify edited or replaced ${entry.name}; inspect ${entry.path}`);
  }
}

// Only migrate exact, ledger-backed legacy symlinks. Keep the row until the
// native command and read-back both succeed; restore the old link on refusal.
const legacy = new Map<string, string>();
function readLegacy() {
  if (!gemini || !stat(links)) return;
  for (const row of fs.readFileSync(links, "utf8").split("\n")) {
    const [id, target] = row.split("\t");
    if (id !== host || !target) continue;
    const name = target.split("/").pop();
    if (validName(name) && resolve(target) === join(process.env.HOME!, ".gemini/extensions", name) &&
        stat(target)?.isSymbolicLink() && fs.readlinkSync(target) === source(name)) legacy.set(name, row);
  }
}
function unlinkLegacy(name: string) {
  const path = destination(name);
  if (!stat(path)?.isSymbolicLink() || fs.readlinkSync(path) !== source(name)) {
    throw new Error(`Legacy link changed during setup: ${path}`);
  }
  fs.unlinkSync(path);
}
function forgetLegacy(name: string) {
  const rows = fs.readFileSync(links, "utf8").split("\n").filter(row => row !== legacy.get(name));
  atomicWrite(links, rows.join("\n"));
  legacy.delete(name);
}

async function selection() {
  const names = run(process.execPath, [join(root, "scripts/select-plugins.ts"), role, host], true).split("\n").filter(Boolean);
  const catalog = json(join(root, "catalog.json"));
  if (!record(catalog) || !Array.isArray(catalog.plugins) || !catalog.plugins.length) throw new Error("Invalid catalog");
  const version = fs.readFileSync(join(root, "VERSION"), "utf8").trim();
  const { validateGooglePackages } = await import("./lib/google-packages");
  const expected = new Set(validateGooglePackages(root, host).map(plan => plan.plugin));
  const eligible = new Set<string>();
  for (const plugin of catalog.plugins) {
    if (!record(plugin) || !validName(plugin.name) || !Array.isArray(plugin.platforms) || !Array.isArray(plugin.roles) ||
        plugin.version !== version) throw new Error("Invalid or stale catalog entry");
    if (!plugin.platforms.includes(host)) continue;
    if (!expected.delete(plugin.name)) throw new Error(`Unexpected catalog entry: ${plugin.name}`);
    if (role === "all" || plugin.roles.includes(role)) eligible.add(plugin.name);
  }
  if (expected.size || names.length !== eligible.size || names.some(name => !eligible.delete(name))) {
    throw new Error("Selector, catalog and generated packages disagree");
  }
  console.log(`${host}: ${names.join(", ") || "no packages selected"}`);
  for (const name of names) {
    const dir = source(name);
    if (fs.realpathSync(dir) !== dir) throw new Error(`Unexpected package path: ${dir}`);
    const manifest = json(join(dir, gemini ? "gemini-extension.json" : "plugin.json"));
    if (!record(manifest) || manifest.name !== name || manifest.version !== version) throw new Error(`Stale package: ${name}`);
    if (name === "trove-workflow") console.log(`Includes workflow ${gemini ? "context GEMINI.md" : "rule rules/AGENTS.md"}`);
    if (!gemini) {
      const report: unknown = JSON.parse(run("agy", ["plugin", "validate", "--strict", "--json", dir], true));
      if (!record(report) || report.name !== name || report.manifest !== "plugin.json") {
        throw new Error(`Unexpected agy validation result for ${name}`);
      }
    }
    if (!owned.has(name) && stat(destination(name)) && !legacy.has(name)) {
      throw new Error(`Skipping unowned ${name}; resolve the existing installation manually: ${destination(name)}`);
    }
  }
  return new Set(names);
}

function link(name: string) {
  if (owned.has(name)) return;
  const target = destination(name);
  if (legacy.has(name)) unlinkLegacy(name);
  else if (stat(target)) throw new Error(`Unowned extension appeared during setup: ${target}`);
  try {
    console.log(`Linking ${source(name)}`);
    run("gemini", ["extensions", "link", source(name)]);
    owned.set(name, inspect(name));
    save();
    if (legacy.has(name)) forgetLegacy(name);
  } catch (error) {
    if (legacy.has(name) && !stat(target)) fs.symlinkSync(source(name), target);
    throw error;
  }
}

function geminiEnabled(name: string, inventory: string) {
  const entries = inventory.split(/(?=^\S)/m).filter(block => block.startsWith(`✓ ${name} (`));
  const lines = entries[0]?.split("\n").map(line => line.trim()) ?? [];
  const sources = lines.filter(line => line.startsWith("Source: "));
  if (entries.length !== 1 || sources.length !== 1 || sources[0] !== `Source: ${source(name)} (Type: link)`) {
    throw new Error(`Cannot verify ${name} in gemini extensions list`);
  }
  return lines.includes("Enabled (User): true") && lines.includes("Enabled (Workspace): true");
}

type Plugin = { path: string; source: string; version: string; enabled: boolean };
function agyInventory() {
  const output = run("agy", ["plugin", "list", "--json"], true);
  let data: unknown;
  try { data = JSON.parse(output); } catch { throw new Error("Invalid agy inventory JSON"); }
  if (!Array.isArray(data)) throw new Error("Expected an agy inventory array");
  const plugins = new Map<string, Plugin>();
  for (const item of data) {
    if (!record(item) || typeof item.name !== "string" || plugins.has(item.name) || typeof item.enabled !== "boolean" ||
        typeof item.source !== "string" || typeof item.path !== "string" || typeof item.version !== "string") {
      throw new Error("Malformed or duplicate agy inventory entry");
    }
    const { name, source, path, version, enabled } = item;
    plugins.set(name, { source, path, version, enabled });
  }
  return plugins;
}

function verifyPlugin(name: string, plugins: Map<string, Plugin>) {
  const plugin = plugins.get(name);
  const manifest = json(join(destination(name), "plugin.json"));
  if (plugin?.source !== "antigravity" || fs.realpathSync(plugin.path) !== destination(name) ||
      !record(manifest) || manifest.name !== name || manifest.version !== plugin.version) {
    throw new Error(`Cannot verify ${name} in agy inventory`);
  }
  return plugin;
}

function reconcilePending(plugins: Map<string, Plugin>) {
  if (!pending) return;
  const { kind, name } = pending;
  const entry = owned.get(name);
  if (!stat(destination(name)) && !plugins.has(name)) {
    if (kind === "uninstall") owned.delete(name);
    else if (entry) throw new Error(`Missing owned installation: ${name}`);
  } else {
    // An intent alone cannot establish ownership, even for identical bytes.
    if (!entry) throw new Error(`Unverified installation of ${name}; inspect ${destination(name)}`);
    verify(entry);
    if (!verifyPlugin(name, plugins).enabled) delete entry.restoreDisabled;
  }
  pending = undefined;
  save();
}

function install(name: string) {
  let entry = owned.get(name);
  const digest = fingerprint(source(name));
  if (entry?.digest !== digest) {
    // Local installs replace existing plugins. Recheck immediately before
    // writing, since earlier packages may have taken some time.
    const current = agyInventory();
    if (entry) {
      verify(entry);
      verifyPlugin(name, current);
    } else if (current.has(name) || stat(destination(name))) {
      throw new Error(`Unowned ${name} appeared during setup`);
    }
    const disabled = entry?.restoreDisabled || current.get(name)?.enabled === false;
    pending = { kind: "install", name };
    save();
    run("agy", ["plugin", "install", source(name)]);
    entry = inspect(name);
    if (entry.digest !== digest) throw new Error(`Installed ${name} differs from the built package`);
    // Record the exact post-command identity before the fallible inventory read.
    if (disabled) entry.restoreDisabled = true;
    owned.set(name, entry);
    save();
    reconcilePending(agyInventory());
  }
  if (entry.restoreDisabled) {
    run("agy", ["plugin", "disable", name]);
    if (verifyPlugin(name, agyInventory()).enabled) throw new Error(`Failed to restore disabled state for ${name}`);
    delete entry.restoreDisabled;
    save();
  }
}

async function main() {
  for (const path of [join(home, ".gemini"), ...(gemini ? [] : [join(home, ".gemini/config")]), installed]) {
    if (stat(path)?.isSymbolicLink()) throw new Error(`Refusing symlinked install root: ${path}`);
  }
  readState();
  readLegacy();
  const plugins = gemini ? new Map<string, Plugin>() : agyInventory();
  reconcilePending(plugins);
  const selected = role === "--uninstall" ? new Set<string>() : await selection();
  for (const entry of owned.values()) {
    verify(entry);
    if (!gemini) verifyPlugin(entry.name, plugins);
  }
  for (const name of selected) {
    if (plugins.has(name) && !owned.has(name)) throw new Error(`Skipping foreign agy plugin ${name}`);
  }
  for (const name of selected) {
    if (gemini) link(name);
    else install(name);
  }
  // Do not prune the previous role until all selected installs have succeeded.
  const obsolete = [...owned.keys()].filter(name => !selected.has(name));
  const inventory = gemini && obsolete.length ? run("gemini", ["extensions", "list"], true) : "";
  for (const name of obsolete) {
    if (gemini && !geminiEnabled(name, inventory)) {
      console.warn(`Keeping disabled Gemini extension ${name}; enable it to allow cleanup.`);
      continue;
    }
    verify(owned.get(name)!);
    if (gemini) run("gemini", ["extensions", "uninstall", name]);
    else {
      verifyPlugin(name, agyInventory());
      pending = { kind: "uninstall", name };
      save();
      run("agy", ["plugin", "uninstall", name]);
    }
    if (stat(destination(name)) || (!gemini && agyInventory().has(name))) throw new Error(`Failed to remove ${name}`);
    owned.delete(name);
    pending = undefined;
    save();
  }
  for (const name of legacy.keys()) {
    unlinkLegacy(name);
    forgetLegacy(name);
  }
}

main().catch(error => {
  console.error(`${host}: ${error instanceof Error ? error.message : String(error)}`);
  process.exitCode = 1;
});
