// Run the real setup and selector against a tiny prebuilt checkout. No network or host clients.
import assert from "node:assert/strict";
import * as fs from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { spawnSync } from "node:child_process";

const repo = resolve(import.meta.dir, "../..");
const tmp = fs.realpathSync(fs.mkdtempSync(join(tmpdir(), "trove google ")));
const checkout = join(tmp, "fixture repo"), bin = join(tmp, "bin"), home = join(tmp, "home"), state = join(tmp, "state");
const ext = join(home, ".gemini/extensions"), plugins = join(home, ".gemini/config/plugins");
const roles = { "trove-one": ["dev"], "trove-two": ["dev", "design"], "trove-three": ["design"] };
const platforms = ["gemini", "antigravity"];
const packages = Object.entries(roles).map(([name, roles]) => ({ name, roles, platforms, version: "1.0.0", skills: [name] }));
const catalog = JSON.stringify({ plugins: packages, skills: packages.map(({ name }) => ({ name, plugin: name, platforms })) });
const source = (host: string, name: string) => join(checkout, "output", host, "plugins", name);
const calls = () => fs.existsSync(join(home, "calls")) ? fs.readFileSync(join(home, "calls"), "utf8") : "";
const names = (dir: string) => fs.readdirSync(dir).sort();
const mkdir = (dir: string) => fs.mkdirSync(dir, { recursive: true });
const write = (file: string, value = "") => fs.writeFileSync(file, value, { mode: 0o755 });
const remove = (file: string) => fs.rmSync(file, { recursive: true, force: true });
function reset() {
  remove(home); remove(state);
  mkdir(home); mkdir(state);
}
function run(args: string, expectedError?: string, fail?: string) {
  const result = spawnSync(join(checkout, "setup"), args ? args.split(" ") : [], {
    cwd: tmp, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"],
    env: { HOME: home, FIXTURE: home, TROVE_HOME: state, PATH: `${bin}:/usr/bin:/bin`, FAIL: fail, BUN: process.execPath },
  });
  const output = result.stdout + result.stderr;
  assert.equal(result.status === 0, !expectedError, `${args}: ${output}`);
  if (expectedError) assert(output.includes(expectedError), `${args}: expected ${expectedError}: ${output}`);
}
function client(name: string) {
  write(join(bin, name), `#!/bin/bash\nexec "$BUN" "${import.meta.dir}/setup-google-client.ts" ${name} "$@"\n`);
}
try {
  mkdir(bin); mkdir(join(checkout, "scripts/lib")); reset();
  // Full generator validation is exercised by the artifact suite.
  fs.copyFileSync(join(repo, "scripts/lib/platforms.ts"), join(checkout, "scripts/lib/platforms.ts"));
  const plans = packages.map(({ name }) => ({ plugin: name }));
  write(join(checkout, "scripts/lib/google-packages.ts"), `export function validateGooglePackages() { return ${JSON.stringify(plans)}; }\n`);
  fs.copyFileSync(join(repo, "setup"), join(checkout, "setup"));
  for (const file of ["select-plugins.ts", "setup-google.ts"]) {
    if (fs.existsSync(join(repo, "scripts", file))) fs.copyFileSync(join(repo, "scripts", file), join(checkout, "scripts", file));
  }
  write(join(checkout, "VERSION"), "1.0.0\n");
  write(join(checkout, "catalog.json"), catalog);
  write(join(bin, "bun"), '#!/bin/bash\ncase "$1" in install|run) exit 0;; esac\nexec "$BUN" "$@"\n');
  for (const host of platforms) for (const { name, version } of packages) {
    const dir = source(host, name);
    mkdir(join(dir, "skills", name));
    write(join(dir, "skills", name, "SKILL.md"), "fixture");
    write(join(dir, host === "gemini" ? "gemini-extension.json" : "plugin.json"), JSON.stringify({ name, version }));
  }
  const gem = "--host gemini --role dev", agy = "--host antigravity --role dev";
  const one = "trove-one", two = "trove-two", three = "trove-three";
  const uninstall = "--uninstall";
  mkdir(join(home, ".gemini"));
  run(""); assert(!fs.existsSync(ext)); // shared directory alone is not Gemini CLI
  run(gem, "gemini"); assert(!fs.existsSync(ext));
  client("gemini");
  run(gem, "fixture refused", "link-trove-one");
  assert(!fs.existsSync(join(ext, one)));
  run(gem, "fixture refused", "link-trove-two");
  assert.deepEqual(names(ext), [one]);
  run(gem); assert.deepEqual(names(ext), [one, two]);
  const before = calls(); run(gem); assert.equal(calls(), before);
  run("--host gemini --role design", "fixture refused", "link-trove-three");
  assert.deepEqual(names(ext), [one, two]); // failed role switch does not prune
  run("--host gemini --role design"); assert.deepEqual(names(ext), [three, two]);
  run(uninstall, "Cannot verify", "wrong-inventory"); assert.deepEqual(names(ext), [three, two]);
  write(join(home, `gemini-${two}.disabled`));
  run(uninstall); assert.deepEqual(names(ext), [two]);
  remove(join(home, `gemini-${two}.disabled`));
  run(uninstall); run(uninstall); assert.deepEqual(names(ext), []);
  reset(); mkdir(join(ext, two));
  run(gem, two); assert.deepEqual(names(ext), [two]);
  reset(); run(gem, one, "wrong"); run(uninstall); assert(fs.existsSync(join(ext, one)));
  reset(); run(gem);
  write(join(ext, one, ".gemini-extension-install.json"), '{"type":"link","source":"/other"}');
  run(uninstall, one); assert(fs.existsSync(join(ext, one)));
  reset(); mkdir(ext);
  fs.symlinkSync(source("gemini", one), join(ext, one));
  const legacy = join(state, "installed-links.tsv");
  write(legacy, `gemini\t${join(ext, one)}\nclaude\t/not-ours\n`);
  run(gem, "fixture refused", "link-trove-one");
  assert(fs.lstatSync(join(ext, one)).isSymbolicLink() && fs.readFileSync(legacy, "utf8").includes(one));
  run(gem); assert(fs.lstatSync(join(ext, one)).isDirectory());
  assert.equal(fs.readFileSync(legacy, "utf8"), "claude\t/not-ours\n");
  remove(join(bin, "gemini")); run(uninstall, "gemini"); assert.deepEqual(names(ext), [one, two]);
  client("gemini"); run(uninstall); assert.deepEqual(names(ext), []);
  reset();
  const manifest = join(source("gemini", two), "gemini-extension.json");
  const original = fs.readFileSync(manifest, "utf8");
  write(manifest, original.replace("1.0.0", "0.0.1")); run(gem, two); assert(!calls()); write(manifest, original);
  write(join(checkout, "catalog.json"), "not json"); run(gem, "catalog"); assert(!calls()); write(join(checkout, "catalog.json"), catalog);
  console.log("Gemini setup: consent, exact selection, ownership, migration and retry passed");

  reset(); remove(join(bin, "gemini"));
  run(agy, "agy"); assert(!fs.existsSync(plugins));
  client("agy");
  run(agy, "agy", "incompatible");
  mkdir(join(state, "google-setup.lock")); run(agy, "locked"); remove(join(state, "google-setup.lock"));
  run(agy, "inventory", "inventory");
  run(agy, "foreign", "imported");
  run(agy, two, `validate-${two}`); assert(!calls());
  mkdir(join(plugins, two)); run(agy, two); assert(!calls());
  remove(join(plugins, two)); fs.symlinkSync("/missing", join(plugins, two)); run(agy, two); assert(!calls());
  remove(join(plugins, two)); fs.cpSync(source("antigravity", two), join(plugins, two), { recursive: true });
  run(agy, two); assert(!calls());
  reset();
  run(agy, "fixture refused", `install-${two}`); assert.deepEqual(names(plugins), [one]);
  run(agy); assert.deepEqual(names(plugins), [one, two]);
  const installed = calls(); run(agy); assert.equal(calls(), installed);
  const disabled = join(home, `agy-${two}.disabled`);
  write(disabled);
  write(join(source("antigravity", two), "updated"), "new bytes");
  run(agy, "fixture refused", `disable-${two}`); run(agy);
  assert.equal(calls(), installed + `agy install ${two}\nagy disable ${two}\nagy disable ${two}\n`);
  assert(fs.existsSync(disabled));
  const modified = join(plugins, two, "updated");
  write(modified, "local edits"); run(agy, two); run(uninstall, two);
  assert.equal(fs.readFileSync(modified, "utf8"), "local edits"); write(modified, "new bytes");
  const agyLedger = join(state, "installed-antigravity.json");
  const rows = fs.readFileSync(agyLedger, "utf8");
  write(agyLedger, rows.replace(checkout, "/other")); run(agy, "checkout"); write(agyLedger, rows);
  run("--host antigravity --role design", "fixture refused", `install-${three}`);
  assert.deepEqual(names(plugins), [one, two]);
  run("--host antigravity --role design"); assert.deepEqual(names(plugins), [three, two]);
  remove(join(bin, "agy")); run(uninstall, "agy"); assert.deepEqual(names(plugins), [three, two]);
  client("agy"); run(uninstall, "fixture refused", `uninstall-${three}`);
  assert.deepEqual(names(plugins), [three]); run(uninstall); run(uninstall); assert.deepEqual(names(plugins), []);
  reset(); run(agy, undefined, "concurrent");
  assert.equal(calls(), `agy install ${one}\nagy install ${two}\n`);
  const unavailable = "inventory unavailable after mutation";
  reset(); run(agy, unavailable, `after-install-${one}`);
  run(agy); assert.equal(calls(), `agy install ${one}\nagy install ${two}\n`);
  write(disabled);
  write(join(source("antigravity", two), "updated"), "refresh");
  run(agy, unavailable, `after-install-${two}`);
  const refreshed = calls();
  write(modified, "local edit"); run(agy, two); assert.equal(calls(), refreshed);
  write(modified, "refresh"); run(agy);
  assert.equal(calls(), refreshed + `agy disable ${two}\n`); assert(fs.existsSync(disabled));
  run(uninstall, unavailable, `after-uninstall-${one}`);
  const removed = calls();
  assert(!fs.existsSync(join(plugins, one)));
  fs.cpSync(source("antigravity", one), join(plugins, one), { recursive: true });
  run(uninstall, one); assert.equal(calls(), removed);
  remove(join(plugins, one)); run(uninstall);
  assert.equal(calls(), removed + `agy uninstall ${two}\n`); assert(!fs.existsSync(agyLedger));
  reset(); run(agy, unavailable, `after-install-${one}`);
  fs.renameSync(join(plugins, one), join(home, "original"));
  fs.cpSync(source("antigravity", one), join(plugins, one), { recursive: true });
  run(uninstall, one); assert.equal(calls(), `agy install ${one}\n`);
  reset(); run(""); assert(!fs.existsSync(ext)); assert.deepEqual(names(plugins), [one, three, two]);
  client("gemini"); run(""); assert(!fs.existsSync(ext)); // no implicit broadening
  mkdir(join(checkout, "bin"));
  write(join(checkout, "bin/trove"), "#!/bin/bash\nprintf 'gemini, antigravity\\n'\n");
  write(join(state, "config.yaml"), "hosts: [gemini, antigravity]"); run("--role dev");
  assert.deepEqual(names(ext), [one, two]); assert.deepEqual(names(plugins), [one, two]);
  for (const order of ["gemini --host antigravity", "antigravity --host gemini"]) {
    reset(); mkdir(join(plugins, "user")); mkdir(join(ext, "user"));
    run(`--host ${order} --role dev`);
    run("--host gemini --role pm"); // valid, empty selection
    assert.deepEqual(names(ext), ["user"]); assert.deepEqual(names(plugins), [one, two, "user"]);
    run(uninstall); assert.deepEqual(names(plugins), ["user"]); assert.deepEqual(names(ext), ["user"]);
  }
  console.log("Antigravity setup: inventory, refresh, disabled state, collisions, retry and coexistence passed");
} finally {
  remove(tmp);
}
