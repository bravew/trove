import { beforeAll, describe, expect, test } from "bun:test";
import { spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { buildOnceForTests } from "./helpers/build";

const ROOT = path.resolve(import.meta.dir, "..");
const SKILL = "trove-play-breakdown";
const SOURCE = path.join(ROOT, "skills/sports", SKILL);
const BUNDLES = [
  "plugins/trove-sports/skills",
  "plugins/trove-sports/.agents/skills",
  "plugins/trove-sports/.copilot/skills",
  "output/cursor/.agents/skills",
  "output/codex/.agents/skills",
  "output/opencode/.agents/skills",
  "output/gemini/.agents/skills",
  "output/gemini/plugins/trove-sports/skills",
  "output/copilot/.agents/skills",
].map((directory) => path.join(ROOT, directory, SKILL));

beforeAll(buildOnceForTests, 120_000);

describe("play breakdown portable delivery", () => {
  test("every executable bundle carries the same delivery checks, example and references", () => {
    for (const bundle of BUNDLES) {
      for (const file of ["scripts/playbreak/delivery.py", "scripts/playbreak/cli.py",
                          "scripts/playbreak/voice.py", "scripts/playbreak/kokoro.py",
                          "scripts/playbreak/mlx_voice.py", "scripts/playbreak/windows_voice.py", "scripts/playbreak/voice_models.py",
                          "references/offline-voice.md",
                          "references/examples/volleyball-rally.yaml", "references/audio.md", "references/storyboard.md",
                          "references/analysis.md", "scripts/tests/test_delivery.py", "scripts/tests/test_motion.py"]) {
        expect(fs.readFileSync(path.join(bundle, file), "utf8"))
          .toBe(fs.readFileSync(path.join(SOURCE, file), "utf8"));
      }
      expect(fs.readFileSync(path.join(bundle, "SKILL.md"), "utf8")).not.toContain("{{");
      expect(fs.existsSync(path.join(bundle, "scripts/.venv"))).toBe(false);
    }
  });

  const ready = spawnSync("uv", ["--version"], { encoding: "utf8" }).status === 0;
  test.skipIf(!ready)("passes delivery and motion regression tests from a fresh Codex bundle", () => {
    const scripts = path.join(BUNDLES[4], "scripts");
    const venv = fs.mkdtempSync(path.join(os.tmpdir(), "trove-playbreak-bundle-"));
    try {
      const result = spawnSync("uv", ["run", "--frozen", "--project", scripts,
                                     "python", "-m", "unittest", "discover", "-s", "tests"], {
        cwd: scripts, encoding: "utf8", timeout: 120_000,
        env: { ...process.env, UV_PROJECT_ENVIRONMENT: venv, PYTHONDONTWRITEBYTECODE: "1" },
      });
      expect(result.status, `${result.stdout}\n${result.stderr}`).toBe(0);
      expect(result.stderr).toMatch(/^Ran [1-9]\d* tests? in /m);
    } finally {
      fs.rmSync(venv, { recursive: true, force: true });
    }
  }, 180_000);
});
