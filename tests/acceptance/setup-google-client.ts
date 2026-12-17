// Native command doubles. Only run in setup-google.ts's disposable profile.
import assert from "node:assert/strict";
import * as fs from "node:fs";
import { spawnSync } from "node:child_process";
import { basename, join, resolve } from "node:path";

const { HOME, FAIL, FIXTURE } = process.env;
assert(HOME && HOME === FIXTURE);
const [client, group, cmd, arg, ...rest] = process.argv.slice(2);
const gemini = client === "gemini";
assert.equal(group, gemini ? "extensions" : "plugin");
if (arg === "--help" || cmd === "--help") {
  if (!gemini) console.log("list --json\ninstall <target>\nuninstall <name>\nvalidate --strict\ndisable <name>");
  process.exit(FAIL === "incompatible" ? 1 : 0);
}
const root = join(HOME, ".gemini", gemini ? "extensions" : "config/plugins");
const name = basename(arg ?? "");
const dir = join(root, name);
const disabled = join(HOME, `${client}-${name}.disabled`);
const failList = join(HOME, "fail-next-inventory");
if (cmd === "list") {
  if (fs.existsSync(failList)) {
    fs.unlinkSync(failList);
    console.error("inventory unavailable after mutation");
    process.exit(1);
  }
  if (FAIL === "inventory") console.log("unavailable");
  else {
    const entries = fs.existsSync(root) ? fs.readdirSync(root) : [];
    const list = [];
    if (FAIL === "imported") list.push({ name: "trove-two", enabled: true, path: join(HOME, "import"), source: "gemini", version: "1.0.0" });
    for (const entry of entries) {
      const path = join(root, entry);
      const enabled = !fs.existsSync(join(HOME, `${client}-${entry}.disabled`));
      if (gemini) {
        if (fs.existsSync(join(path, ".gemini-extension-install.json"))) {
          // Gemini CLI 0.74 sends its inventory to stderr.
          const metadata = JSON.parse(fs.readFileSync(join(path, ".gemini-extension-install.json"), "utf8"));
          const source = FAIL === "wrong-inventory" ? "/other" : metadata.source;
          console.error(`✓ ${entry} (1.0.0)\n Source: ${source} (Type: link)\n Enabled (User): ${enabled}\n Enabled (Workspace): true`);
        }
      } else if (fs.existsSync(join(path, "plugin.json"))) {
        const { version } = JSON.parse(fs.readFileSync(join(path, "plugin.json"), "utf8"));
        list.push({ name: entry, enabled, version, path, source: "antigravity", skills: [entry] });
      }
    }
    if (!gemini) console.log(JSON.stringify(list));
  }
} else if (cmd === "validate") {
  assert(!gemini && arg === "--strict" && rest[0] === "--json");
  if (FAIL === `validate-${basename(rest[1])}`) process.exit(1);
  console.log(JSON.stringify({ name: basename(rest[1]), manifest: "plugin.json", findings: [] }));
} else {
  fs.appendFileSync(join(HOME, "calls"), `${client} ${cmd} ${name}\n`);
  if (FAIL === `${cmd}-${name}`) {
    console.error("fixture refused");
    process.exit(1);
  }
  switch (cmd) {
    case "link":
      assert(gemini && arg.startsWith("/") && !rest.length);
      fs.mkdirSync(root, { recursive: true });
      fs.mkdirSync(dir);
      fs.writeFileSync(join(dir, ".gemini-extension-install.json"), JSON.stringify({ type: "link", source: FAIL === "wrong" ? "/other" : arg }));
      break;
    case "install":
      assert(!gemini && arg.startsWith("/"));
      if (FAIL === "concurrent" && name === "trove-one") {
        // A second setup starts between the first one's absence check and native write.
        const second = spawnSync(resolve(arg, "../../../../setup"), ["--host", "antigravity", "--role", "dev"], {
          env: { ...process.env, TROVE_HOME: join(HOME, "other-state"), FAIL: "" }, encoding: "utf8",
        });
        assert.match(second.stdout + second.stderr, /Google setup is locked/);
      }
      fs.rmSync(dir, { recursive: true, force: true }); // agy replaces existing installs
      fs.cpSync(arg, dir, { recursive: true });
      fs.rmSync(disabled, { force: true }); // exercise state restoration
      break;
    case "disable": fs.writeFileSync(disabled, ""); break;
    case "uninstall": fs.rmSync(dir, { recursive: true }); break;
    default: throw new Error(`Unexpected command: ${cmd}`);
  }
  if (FAIL === `after-${cmd}-${name}`) fs.writeFileSync(failList, "");
}
