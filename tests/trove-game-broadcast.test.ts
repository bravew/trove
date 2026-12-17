import { beforeAll, describe, expect, test } from "bun:test";
import { spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import YAML from "yaml";
import { buildOnceForTests } from "./helpers/build";

const ROOT = path.resolve(import.meta.dir, "..");
const SKILL = "trove-game-broadcast";
const SOURCE = path.join(ROOT, "skills/sports", SKILL);
const BUNDLES = [
  "plugins/trove-sports/skills",
  "plugins/trove-sports/.agents/skills",
  "plugins/trove-sports/.copilot/skills",
  "output/cursor/.agents/skills",
  "output/codex/.agents/skills",
  "output/opencode/.agents/skills",
  "output/antigravity/.agents/skills",
  "output/gemini/.agents/skills",
  "output/antigravity/plugins/trove-sports/skills",
  "output/gemini/plugins/trove-sports/skills",
  "output/copilot/.agents/skills",
].map((directory) => path.join(ROOT, directory));

beforeAll(buildOnceForTests, 120_000);

describe("game broadcast registration", () => {
  test("is discoverable on every host without auto-attach", () => {
    const plugin = YAML.parse(fs.readFileSync(path.join(ROOT, "plugins/trove-sports/plugin.yaml"), "utf8"));
    const row = plugin.skills.find((item: { path: string }) => item.path === `./skills/${SKILL}`);
    expect([...row.platforms].sort()).toEqual(["agents", "antigravity", "claude", "codex", "copilot", "cursor", "gemini", "opencode"]);
    const template = fs.readFileSync(path.join(SOURCE, "SKILL.md.tmpl"), "utf8");
    expect(template).not.toMatch(/activation:|auto_attach:|paths:/);
    const upstream = YAML.parse(fs.readFileSync(path.join(ROOT, "upstream.yaml"), "utf8"));
    expect(upstream.skills.find((item: { local_path: string }) => item.local_path === `skills/sports/${SKILL}`)?.origin).toBe("original");
  });

  test("every script bundle has the sibling engine for the uv path dependency", () => {
    for (const directory of BUNDLES) {
      const skill = path.join(directory, SKILL);
      expect(fs.existsSync(path.join(skill, "scripts/gamecast/cli.py"))).toBe(true);
      expect(fs.existsSync(path.join(skill, "scripts/gamecast/data/themes/live-broadcast.yaml"))).toBe(true);
      expect(fs.existsSync(path.join(directory, "trove-play-breakdown/scripts/playbreak/render.py"))).toBe(true);
      expect(fs.readFileSync(path.join(skill, "SKILL.md"), "utf8")).not.toContain("{{");
      expect(fs.existsSync(path.join(skill, "SKILL.md.tmpl"))).toBe(false);
      expect(fs.existsSync(path.join(skill, "scripts/.venv"))).toBe(false);
      expect(fs.existsSync(path.join(skill, "scripts/__pycache__"))).toBe(false);
    }
    const agents = path.join(ROOT, "output/agents/plugins/trove-sports/skills", SKILL);
    expect(fs.existsSync(path.join(agents, "references/events.md"))).toBe(true);
    expect(fs.existsSync(path.join(agents, "scripts"))).toBe(false);
  });

  test.skipIf(spawnSync("uv", ["--version"], { encoding: "utf8" }).status !== 0)(
    "starts from the Claude and Codex bundles without copying the engine",
    () => {
      for (const directory of [BUNDLES[0], BUNDLES[4]]) {
        const venv = path.join(os.tmpdir(), `gamecast-bundle-${path.basename(path.dirname(directory))}`);
        const result = spawnSync("uv", ["run", "--frozen", "--project", path.join(directory, SKILL, "scripts"),
                                       "gamecast", "--help"], {
          cwd: ROOT, encoding: "utf8", timeout: 120_000,
          env: { ...process.env, UV_PROJECT_ENVIRONMENT: venv, PYTHONDONTWRITEBYTECODE: "1" },
        });
        expect(result.status, result.stderr).toBe(0);
        expect(result.stdout).toContain("gamecast");
      }
    },
    180_000,
  );
});

describe("game broadcast Python suite", () => {
  const ready = ["uv", "ffmpeg", "ffprobe"].every((cmd) => spawnSync(cmd, [cmd === "uv" ? "--version" : "-version"], { encoding: "utf8" }).status === 0);
  test.skipIf(!ready)("passes offline against the source skill", () => {
    const result = spawnSync("uv", ["run", "--frozen", "--project", path.join(SOURCE, "scripts"),
                                  "python", "-m", "unittest", "discover", "-s", "tests"], {
      cwd: path.join(SOURCE, "scripts"), encoding: "utf8", timeout: 120_000,
      env: { ...process.env, UV_PROJECT_ENVIRONMENT: path.join(os.tmpdir(), "trove-gamecast-test-venv"),
             PYTHONDONTWRITEBYTECODE: "1" },
    });
    expect(result.status, `${result.stdout}\n${result.stderr}`).toBe(0);
    expect(result.stderr).toMatch(/^Ran [1-9]\d* tests? in /m);
  }, 180_000);
});
