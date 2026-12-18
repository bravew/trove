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
  "output/antigravity/.agents/skills",
  "output/gemini/.agents/skills",
  "output/antigravity/plugins/trove-sports/skills",
  "output/gemini/plugins/trove-sports/skills",
  "output/copilot/.agents/skills",
].map((directory) => path.join(ROOT, directory, SKILL));

const FORBIDDEN_DIRS = new Set([".venv", "__pycache__", ".pytest_cache", ".ruff_cache"]);
const FORBIDDEN_EXTS = new Set([".pyc", ".mp4", ".mov", ".mkv", ".wav", ".mp3", ".m4a", ".aiff"]);
const PRIVATE_PATTERNS = [/\/Users\/[A-Za-z0-9._-]+\//, /\/home\/[A-Za-z0-9._-]+\//, /C:\\Users\\/, /broadcast_work/];

function walkFiles(dir: string): string[] {
  const out: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      expect(FORBIDDEN_DIRS.has(entry.name), `forbidden directory ${full}`).toBe(false);
      out.push(...walkFiles(full));
    } else {
      out.push(full);
    }
  }
  return out;
}

beforeAll(buildOnceForTests, 120_000);

describe("play breakdown portable delivery", () => {
  test("every executable bundle carries identical engine, portrait references, examples and no stray artifacts", () => {
    const syncedFiles = [
      "scripts/playbreak/config.py",
      "scripts/playbreak/delivery.py",
      "scripts/playbreak/cli.py",
      "scripts/playbreak/portrait.py",
      "scripts/playbreak/evidence.py",
      "scripts/playbreak/schedule.py",
      "scripts/playbreak/panes.py",
      "scripts/playbreak/views.py",
      "scripts/playbreak/layout.py",
      "scripts/playbreak/coaching.py",
      "scripts/playbreak/captions.py",
      "scripts/playbreak/shorts.py",
      "scripts/playbreak/fixture.py",
      "scripts/playbreak/qa.py",
      "scripts/playbreak/render.py",
      "scripts/playbreak/mix.py",
      "scripts/playbreak/media.py",
      "scripts/playbreak/probe.py",
      "scripts/playbreak/timeline.py",
      "scripts/playbreak/voice.py",
      "scripts/playbreak/kokoro.py",
      "scripts/playbreak/mlx_voice.py",
      "scripts/playbreak/windows_voice.py",
      "scripts/playbreak/voice_models.py",
      "scripts/playbreak/data/masks.yaml",
      "references/portrait.md",
      "references/offline-voice.md",
      "references/audio.md",
      "references/storyboard.md",
      "references/analysis.md",
      "references/tracking.md",
      "references/examples/volleyball-rally.yaml",
      "references/examples/portrait-coaching.yaml",
      "references/examples/portrait-coaching-no-xyz.yaml",
      "references/examples/candidate-packet.json",
      "scripts/tests/test_delivery.py",
      "scripts/tests/test_motion.py",
      "scripts/tests/test_portrait_config.py",
      "scripts/tests/test_portrait_config_clock.py",
      "scripts/tests/test_portrait_config_fixture.py",
      "scripts/tests/test_evidence.py",
      "scripts/tests/test_portrait_render.py",
      "scripts/tests/test_analysis_views.py",
      "scripts/tests/test_coaching.py",
      "scripts/tests/test_portrait_delivery.py",
    ];
    for (const bundle of BUNDLES) {
      for (const file of syncedFiles) {
        expect(fs.readFileSync(path.join(bundle, file), "utf8"))
          .toBe(fs.readFileSync(path.join(SOURCE, file), "utf8"));
      }
      const skillMd = fs.readFileSync(path.join(bundle, "SKILL.md"), "utf8");
      expect(skillMd).not.toContain("{{");
      expect(skillMd).toContain("portrait-coach");
      expect(fs.existsSync(path.join(bundle, "SKILL.md.tmpl"))).toBe(false);
      for (const file of walkFiles(bundle)) {
        expect(FORBIDDEN_EXTS.has(path.extname(file).toLowerCase()), `forbidden media/cache file ${file}`).toBe(false);
        if (/\.(md|yaml|yml|json|py)$/i.test(file)) {
          const text = fs.readFileSync(file, "utf8");
          for (const pattern of PRIVATE_PATTERNS) {
            expect(pattern.test(text), `private reference ${pattern} in ${file}`).toBe(false);
          }
        }
      }
    }
    const agentsBundle = path.join(ROOT, "output/agents/plugins/trove-sports/skills", SKILL);
    expect(fs.existsSync(path.join(agentsBundle, "references/portrait.md"))).toBe(true);
    expect(fs.existsSync(path.join(agentsBundle, "references/examples/portrait-coaching.yaml"))).toBe(true);
    expect(fs.existsSync(path.join(agentsBundle, "scripts"))).toBe(false);
  });

  const ready = spawnSync("uv", ["--version"], { encoding: "utf8" }).status === 0;
  const mediaReady = ready && ["ffmpeg", "ffprobe"].every(
    (cmd) => spawnSync(cmd, ["-version"], { encoding: "utf8" }).status === 0,
  );
  const speechReady = mediaReady && (
    (process.platform === "darwin" && spawnSync("say", ["-v", "?"], { encoding: "utf8" }).status === 0)
    || spawnSync("espeak-ng", ["--version"], { encoding: "utf8" }).status === 0
    || spawnSync("espeak", ["--version"], { encoding: "utf8" }).status === 0
  );

  test.skipIf(!ready)("passes delivery, portrait and motion regression tests from a fresh Codex bundle", () => {
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "trove-playbreak-bundle-"));
    const bundle = path.join(tmp, SKILL);
    const venv = path.join(tmp, "venv");
    try {
      fs.cpSync(BUNDLES[4], bundle, { recursive: true });
      const scripts = path.join(bundle, "scripts");
      const result = spawnSync("uv", ["run", "--frozen", "--project", scripts,
                                     "python", "-m", "unittest", "discover", "-s", "tests"], {
        // The bundled suite (210 tests) runs about 300 s on its own, plus venv setup.
        cwd: scripts, encoding: "utf8", timeout: 600_000,
        env: { ...process.env, UV_PROJECT_ENVIRONMENT: venv, PYTHONDONTWRITEBYTECODE: "1" },
      });
      expect(result.status, `${result.stdout}\n${result.stderr}`).toBe(0);
      expect(result.stderr).toMatch(/^Ran [1-9]\d* tests? in /m);
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  }, 660_000);

  test.skipIf(!speechReady)("verifies CLI help parity and a clean standalone portrait build from a host bundle", () => {
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "trove-playbreak-install-"));
    const installedSkill = path.join(tmp, SKILL);
    const venv = path.join(tmp, "venv");
    const job = path.join(tmp, "job-no-xyz");
    try {
      fs.cpSync(BUNDLES[4], installedSkill, { recursive: true });
      expect(fs.existsSync(path.join(installedSkill, "SKILL.md"))).toBe(true);
      expect(fs.existsSync(path.join(installedSkill, "references/portrait.md"))).toBe(true);
      const scripts = path.join(installedSkill, "scripts");
      const pyEnv = { ...process.env, UV_PROJECT_ENVIRONMENT: venv, PYTHONDONTWRITEBYTECODE: "1" };

      // Verify actual CLI help matches published commands and options.
      const help = spawnSync("uv", ["run", "--frozen", "--project", scripts, "playbreak", "preview", "--help"], {
        cwd: tmp, encoding: "utf8", timeout: 120_000, env: pyEnv,
      });
      expect(help.status, help.stderr).toBe(0);
      expect(help.stdout).toContain("--motion");
      expect(help.stdout).toContain("720x1280");

      const qaHelp = spawnSync("uv", ["run", "--frozen", "--project", scripts, "playbreak", "qa", "--help"], {
        cwd: tmp, encoding: "utf8", timeout: 60_000, env: pyEnv,
      });
      expect(qaHelp.status, qaHelp.stderr).toBe(0);
      expect(qaHelp.stdout).toContain("--preview");
      expect(qaHelp.stdout).toContain("--keep-rejected");

      // Generate the no-XYZ basketball synthetic job from the standalone skill and run preflight + diagnostic build.
      const gen = spawnSync("uv", ["run", "--frozen", "--project", scripts,
                                   "python", "-m", "playbreak.fixture", job, "--sport", "basketball", "--no-xyz"], {
        cwd: tmp, encoding: "utf8", timeout: 120_000, env: pyEnv,
      });
      expect(gen.status, `${gen.stdout}\n${gen.stderr}`).toBe(0);

      const check = spawnSync("uv", ["run", "--frozen", "--project", scripts, "playbreak", "check", job], {
        cwd: tmp, encoding: "utf8", timeout: 120_000, env: pyEnv,
      });
      expect(check.status, `${check.stdout}\n${check.stderr}`).toBe(0);
      expect(check.stderr).toContain("no flight evidence");

      // Build a fast 120-frame silent portrait diagnostic from the clean install to exercise full encode + QA.
      const diag = path.join(tmp, "diag");
      fs.cpSync(job, diag, { recursive: true });
      const prep = spawnSync("uv", ["run", "--frozen", "--project", scripts, "python", "-c", `
import yaml
from pathlib import Path
p = Path(${JSON.stringify(diag)}) / "project.yaml"
spec = yaml.safe_load(p.read_text())
spec["output"].update(size="720x1280", quality="draft")
spec["portrait"]["frames"] = 120
spec["delivery"] = {"narration": False}
segs = [spec["segments"][0], spec["segments"][-1]]
segs[0].update(duration=1)
segs[1].update(duration=3)
for s in segs:
    s.pop("vo", None)
spec["segments"] = segs
p.write_text(yaml.safe_dump(spec, sort_keys=False))
`], { cwd: tmp, encoding: "utf8", timeout: 30_000, env: pyEnv });
      expect(prep.status, prep.stderr).toBe(0);

      const built = spawnSync("uv", ["run", "--frozen", "--project", scripts, "playbreak", "build", diag], {
        cwd: tmp, encoding: "utf8", timeout: 120_000, env: pyEnv,
      });
      expect(built.status, `${built.stdout}\n${built.stderr}`).toBe(0);
      expect(fs.existsSync(path.join(diag, "build/diagnostic-silent.mp4"))).toBe(true);
      expect(fs.existsSync(path.join(diag, "build/final.mp4"))).toBe(false);
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  }, 240_000);
});
