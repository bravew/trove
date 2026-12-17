// Opt-in maintainer test. See google-native.md for the pinned binary recipe.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import * as fs from "node:fs";
import { tmpdir, release } from "node:os";
import { dirname, isAbsolute, join, resolve } from "node:path";
import catalog from "../../catalog.json";
import { pins } from "./google-releases";

const repo = resolve(import.meta.dir, "../..");
const version = fs.readFileSync(join(repo, "VERSION"), "utf8").trim();
const workflow = "trove-workflow";
type Host = "antigravity" | "gemini";

function digest(file: string) {
  return createHash("sha256").update(fs.readFileSync(file)).digest("hex");
}

// A checksum of gemini.js alone would miss changes to dynamically loaded chunks.
function bundleDigest(dir: string) {
  const hash = createHash("sha256");
  for (const name of fs.readdirSync(dir, { recursive: true, encoding: "utf8" }).sort()) {
    const file = join(dir, name);
    const stat = fs.lstatSync(file);
    if (stat.isDirectory()) continue;
    assert(stat.isFile(), "Unexpected special file in Gemini bundle");
    hash.update(`${name}\0${digest(file)}\n`);
  }
  return hash.digest("hex");
}

export function checkVersion(client: keyof typeof pins, actual: string) {
  assert.equal(actual, pins[client].version, `${client} version mismatch; native checks unverified`);
}

export function checkGeminiValidation(output: string, dir: string, stamp: string) {
  const success = `Extension ${dir} has been successfully validated.`;
  if (output === success) return false;
  const warning = `Validation warnings:\n  - Warning: Version '${stamp}' does not appear to be standard semver (e.g., 1.0.0).`;
  assert(/^\d{4}\.\d{1,2}\.\d{1,2}(?:\.\d+)?$/.test(stamp) && output === `${warning}\n${success}`,
    "Unexpected Gemini validation diagnostic or wrong version stamp");
  return true;
}

function fixture(root: string, agy: string, gemini: string) {
  const home = join(root, "home"), bin = join(root, "bin"), cwd = join(root, "cwd");
  const checkout = join(root, "built checkout");
  const plugins = join(home, ".gemini/config/plugins");
  const output = (host: Host) => join(checkout, "output", host, "plugins");
  for (const dir of [home, bin, cwd, "config", "cache", "tmp", "data"]) fs.mkdirSync(resolve(root, dir));
  for (const file of ["setup", "scripts", "hosts", "skills", "plugins", "templates", "VERSION", "catalog.json",
      "marketplace.yaml", "categories.yaml", "docs/orchestration.md", "output/antigravity", "output/gemini"]) {
    fs.cpSync(join(repo, file), join(checkout, file), { recursive: true });
  }
  fs.symlinkSync(join(repo, "node_modules"), join(checkout, "node_modules"));
  const env = {
    HOME: home, TROVE_HOME: join(root, "state"), TMPDIR: join(root, "tmp"),
    XDG_CONFIG_HOME: join(root, "config"), XDG_CACHE_HOME: join(root, "cache"), XDG_DATA_HOME: join(root, "data"),
    PATH: `${bin}:/usr/bin:/bin`, NO_COLOR: "1", AGY_CLI_DISABLE_AUTO_UPDATE: "true", PYTHONDONTWRITEBYTECODE: "1",
    FIXTURE: root, AGY: agy, GEMINI: gemini, BUN: process.execPath,
  };
  for (const tool of ["node", "python3", "rg"]) {
    const executable = Bun.which(tool);
    assert(executable, `${tool} required for native smoke tests`);
    fs.symlinkSync(executable, join(bin, tool));
  }
  function wrapper(name: string, body: string) {
    fs.writeFileSync(join(bin, name), `#!/bin/bash\nset -eu\n[[ "$HOME" == "$FIXTURE/home" ]] || exit 90\n${body}\n`, { mode: 0o700 });
  }
  // Exercise the real installer on prebuilt bytes; no dependency downloads or checkout mutation.
  wrapper("bun", `if [[ "$1" == install || "$*" == 'run build' ]]; then exit 0; fi
exec "$BUN" "$@"`);
  wrapper("gemini", `if [[ "$#" == 3 && "$1 $2" == 'extensions link' && "$3" == "$FIXTURE/built checkout/output/gemini/plugins/"trove-* ]]; then
  [[ ! -f "$FIXTURE/consent" ]] || set -- "$@" --consent
  echo "link $3" >> "$FIXTURE/actions"
fi
exec node "$GEMINI" "$@"`);
  wrapper("agy", `if [[ "$1" == plugin ]]; then
  if [[ "$2" == install ]]; then echo "install $3" >> "$FIXTURE/actions"; fi
  if [[ "$2" == uninstall && "$3" == trove-workflow && -f "$FIXTURE/fail" ]]; then echo 'fixture cleanup failed' >&2; exit 91; fi
fi
exec "$AGY" "$@"`);

  function run(command: string, args: string[], failure?: RegExp) {
    const result = spawnSync(command, args, { env, cwd, encoding: "utf8", timeout: 180_000, stdio: ["ignore", "pipe", "pipe"] });
    const text = [result.stdout, result.stderr].filter(Boolean).join("\n").trim();
    const operation = [command, ...args.slice(0, 3)].join(" ");
    assert(!result.error && result.status !== null, `${operation}: could not run or timed out`);
    if (failure) {
      assert(result.status !== 0 && failure.test(text), `${operation}: expected ${failure} (exit ${result.status}) ${text.slice(-700)}`);
    } else {
      assert(result.status === 0, `${operation}: exit ${result.status} ${text.slice(-400)}`);
    }
    return text;
  }
  const ag = (...args: string[]) => run("agy", ["plugin", ...args]);
  const gem = (...args: string[]) => run("gemini", ["extensions", ...args]);
  const setup = (args: string[], failure?: RegExp) => run(join(checkout, "setup"), args, failure);
  const marker = (name: string) => fs.writeFileSync(join(root, name), "");
  const actions = () => fs.readFileSync(join(root, "actions"), "utf8").trim().split("\n").filter(Boolean);
  const selected = (host: Host, role: string) => catalog.plugins.filter(p =>
    p.platforms.includes(host) && (role === "all" || p.roles.includes(role))).map(p => p.name).sort();
  const skills = (host: Host, names: string[]) => catalog.skills.filter(s =>
    names.includes(s.plugin) && s.platforms.includes(host) && s.name !== "using-trove");

  function empty() {
    assert.deepEqual(JSON.parse(ag("list", "--json")), [], "Expected empty agy inventory");
    assert.equal(gem("list"), "No extensions installed.");
    assert(run("gemini", ["skills", "list"]).startsWith("No skills discovered."), "Expected empty Gemini skills");
  }
  function validate() {
    let warnings = 0;
    for (const host of ["antigravity", "gemini"] as const) {
      const names = selected(host, "all");
      assert.deepEqual(fs.readdirSync(output(host)).sort(), names);
      for (const name of names) {
        const dir = join(output(host), name);
        if (host === "antigravity") {
          const report = JSON.parse(ag("validate", "--strict", "--json", dir));
          assert.equal(report.name, name);
          for (const finding of report.findings ?? []) assert.equal(finding.severity, "note");
        } else {
          const result = gem("validate", dir);
          if (checkGeminiValidation(result, dir, version)) warnings++;
        }
      }
      console.log(`${host}: validated ${names.length} packages; ${skills(host, names).length} skills + workflow context`);
    }
    console.log(`Gemini: ${warnings} exact ${version} CalVer diagnostics`);
  }
  function inventory(host: Host, names: string[], disabled = "") {
    const base = host === "antigravity" ? plugins : output(host);
    const expected = skills(host, names);
    if (host === "antigravity") {
      const rows: unknown = JSON.parse(ag("list", "--json"));
      assert(Array.isArray(rows));
      assert.deepEqual(rows.map(row => row.name).sort(), names);
      for (const row of rows) {
        assert.equal(row.source, host);
        assert.equal(row.enabled, row.name !== disabled);
        assert.equal(row.version, version);
        assert.equal(row.path, join(base, row.name));
        assert.deepEqual(row.rules ?? [], row.name === workflow ? ["AGENTS.md"] : []);
        assert.deepEqual((row.skills ?? []).sort(), skills(host, [row.name]).map(s => s.name).sort());
      }
    } else {
      const extensions = gem("list");
      const headers = [...extensions.matchAll(/^\S+ (\S+) \(([^)]+)\)$/gm)];
      assert.deepEqual(headers.map(m => m[1]).sort(), names);
      const lines = extensions.split("\n").map(line => line.trim());
      for (const name of names) {
        assert(lines.includes(`✓ ${name} (${version})`));
        assert(lines.includes(`Source: ${join(base, name)} (Type: link)`));
      }
      if (names.includes(workflow)) assert(lines.includes(join(base, workflow, "GEMINI.md")));
      const listing = run("gemini", ["skills", "list"]);
      const actual = [...listing.matchAll(/^(\S+) \[(\w+)\]\n  Description: .*\n  Location: +(.+)$/gm)];
      assert.equal(actual.length, [...listing.matchAll(/^  Location:/gm)].length);
      assert.deepEqual(actual.map(m => `${m[1]} ${m[2]} ${m[3]}`).sort(), expected.map(s =>
        `${s.name} Enabled ${join(base, s.plugin, "skills", s.name, "SKILL.md")}`).sort());
    }
    for (const name of names) {
      const file = join(base, name, "routing.md");
      assert.equal(digest(file), digest(join(output(host), name, "routing.md")));
      const guide = "docs/orchestration.md";
      if (fs.existsSync(join(output(host), name, guide))) {
        assert.equal(digest(join(base, name, guide)), digest(join(checkout, guide)));
      }
      if (name === workflow) {
        const context = host === "antigravity" ? "rules/AGENTS.md" : "GEMINI.md";
        assert(fs.readFileSync(join(base, name, context), "utf8").includes("routing.md"));
      }
    }
    if (names.includes("trove-media")) {
      const asset = "trove-media/skills/trove-video-mapview/assets/sfx/board-show.ogg";
      assert.equal(digest(join(base, asset)), digest(join(repo, "skills/media/trove-video-mapview/assets/sfx/board-show.ogg")));
    }
    if (names.includes("trove-research")) {
      const helper = join(base, "trove-research/skills/trove-pulse/scripts/last30days.py");
      assert(run("python3", [helper, "--help"]).includes("usage: last30days.py"));
    }
  }

  checkVersion("agy", run("agy", ["--version"]));
  checkVersion("gemini", run("gemini", ["--version"]));
  empty();
  return { ag, setup, marker, actions, selected, empty, validate, inventory, checkout, output };
}

function exercise(root: string, agy: string, gemini: string, first: Host) {
  const { ag, setup, marker, actions, selected, empty, validate, inventory, checkout, output } = fixture(root, agy, gemini);
  const role = first === "antigravity" ? "all" : "dev";
  const other = first === "antigravity" ? "gemini" : "antigravity";
  if (role === "all") {
    validate();
    setup(["--host", "gemini", "--role", "dev"], /not trusted|cancelled/i);
    empty();
    ag("install", join(output("antigravity"), workflow));
    inventory("antigravity", [workflow]);
    setup(["--host", "antigravity", "--role", "dev"], /foreign|already|unmanaged|conflict|owned/i);
    setup(["--uninstall"]);
    inventory("antigravity", [workflow]); // The manual install is not ours.
    ag("uninstall", workflow);
    empty();
    console.log("Native Gemini refusal and manual Antigravity collision preserved");
  }
  marker("consent");
  for (const host of [first, other] as const) {
    setup(["--host", host, "--role", role]);
    inventory(host, selected(host, role));
  }
  const both = ["--host", first, "--host", other, "--role", role];
  marker("actions");
  setup(both);
  assert.deepEqual(actions(), [], "Repeat setup replaced a package");
  const agyNames = selected("antigravity", role);
  inventory("antigravity", agyNames);
  inventory("gemini", selected("gemini", role));
  if (role === "all") {
    const name = "trove-security", skill = "trove-secret-scan";
    ag("disable", name);
    const path = join(output("antigravity"), name);
    for (const dir of [path, join(checkout, "output/antigravity/.agents")]) {
      fs.appendFileSync(join(dir, "skills", skill, "SKILL.md"), "\n");
    }
    setup(["--host", "antigravity"]);
    assert.deepEqual(actions(), [`install ${path}`]);
    inventory("antigravity", agyNames, name);
    ag("enable", name);
    inventory("antigravity", agyNames);
    for (const host of [first, other] as const) {
      setup(["--host", host, "--role", "dev"]);
      inventory(host, selected(host, "dev"));
    }
    marker("fail"); // Simulate a CLI failure before deletion, then retry against the real client.
    setup(["--uninstall"], /fixture cleanup failed|failed to uninstall|unresolved/i);
    const remaining = JSON.parse(ag("list", "--json"));
    assert(Array.isArray(remaining) && remaining.some(row => row.name === workflow), "Failed cleanup lost the retry target");
    fs.unlinkSync(join(root, "fail"));
  }
  setup(["--uninstall"]);
  empty();
  console.log(`${first} → ${other} (${role}): actual inventories match, repeat unchanged, baseline restored`);
}

if (import.meta.main) {
  const [agy, gemini] = process.argv.slice(2);
  const tmp = fs.realpathSync(fs.mkdtempSync(join(tmpdir(), "google-native-")));
  try {
    assert(agy && gemini && [agy, gemini].every(f => isAbsolute(f) && fs.existsSync(f)),
      "UNVERIFIED: pass absolute paths to antigravity and gemini.js; see tests/acceptance/google-native.md");
    assert(process.platform === "darwin" && process.arch === "arm64", "UNVERIFIED: no approved pins for this OS/architecture");
    assert.equal(digest(agy), pins.agy.binarySha256, "Antigravity version/checksum mismatch");
    assert(gemini.endsWith("/gemini.js") && bundleDigest(dirname(gemini)) === pins.gemini.bundleSha256,
      "Gemini version/bundle checksum mismatch");
    const git = spawnSync("git", ["rev-parse", "HEAD"], { cwd: repo, encoding: "utf8", env: { PATH: "/usr/bin:/bin", HOME: tmp } });
    assert.equal(git.status, 0, "Cannot identify checkout SHA");
    console.log(`${new Date().toISOString()} ${process.platform} ${release()} ${process.arch} ${git.stdout.trim()} Trove ${version}`);
    console.log(`Pinned agy ${pins.agy.version}, Gemini CLI ${pins.gemini.version}`);
    for (const host of ["antigravity", "gemini"] as const) {
      const root = join(tmp, host);
      fs.mkdirSync(root);
      exercise(root, agy, gemini, host);
    }
    console.log("PASS: local CLI validation and discovery only. No sign-in, model or desktop tests.");
  } catch (error) {
    let message = error instanceof Error ? error.message : "Unknown native test failure";
    for (const path of [tmp, repo, agy, gemini, process.env.HOME]) if (path) message = message.replaceAll(path, "<path>");
    console.error(`Native checks failed: ${message}`);
    process.exitCode = 1;
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
}
