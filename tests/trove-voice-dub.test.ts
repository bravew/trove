import { beforeAll, describe, expect, test } from "bun:test";
import { spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import YAML from "yaml";
import { findDescriptionXmlTag, flattenSkillText } from "../scripts/lib/skill-budget";
import { buildOnceForTests } from "./helpers/build";

const ROOT = path.resolve(import.meta.dir, "..");
const SKILL = "trove-voice-dub";
const SOURCE = path.join(ROOT, "skills/media", SKILL);
const PYTHON_TESTS = path.join(ROOT, "tests/python", SKILL);

/** Bundles that carry `scripts/`; mirrors `BUNDLES` in trove-media.test.ts. */
const SCRIPT_BUNDLES = [
  "plugins/trove-media/skills",
  "plugins/trove-media/.agents/skills",
  "plugins/trove-media/.copilot/skills",
  "output/cursor/.agents/skills",
  "output/codex/.agents/skills",
  "output/opencode/.agents/skills",
  "output/antigravity/.agents/skills",
  "output/gemini/.agents/skills",
  "output/antigravity/plugins/trove-media/skills",
  "output/gemini/plugins/trove-media/skills",
  "output/copilot/.agents/skills",
].map((root) => path.join(ROOT, root, SKILL));
const AGENTS_BUNDLE = path.join(ROOT, "output/agents/plugins/trove-media/skills", SKILL);

const REFERENCES = ["audio-mix-qa.md", "engine-tiers.md", "ethics-credits.md", "translation-timing.md"];
const SCRIPTS = ["pyproject.toml", "uv.lock", ".python-version", "voicedub/cli.py", "voicedub/stages/mix.py"];
const UNOWNED = new Set([".venv", "__pycache__", ".DS_Store", ".pytest_cache", ".ruff_cache"]);

beforeAll(buildOnceForTests, 120_000);

function frontmatter(file: string): Record<string, unknown> {
  const match = fs.readFileSync(file, "utf8").match(/^---\n([\s\S]*?)\n---/);
  if (!match) throw new Error(`missing frontmatter in ${file}`);
  return YAML.parse(match[1]) as Record<string, unknown>;
}

function entries(directory: string): string[] {
  return fs.readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const absolute = path.join(directory, entry.name);
    return entry.isDirectory() ? [entry.name, ...entries(absolute)] : [entry.name];
  });
}

describe("trove-voice-dub registration", () => {
  test("is registered on all eight platforms with no auto-attach", () => {
    const plugin = YAML.parse(fs.readFileSync(path.join(ROOT, "plugins/trove-media/plugin.yaml"), "utf8"));
    const entry = plugin.skills.find((item: { path: string }) => item.path === `./skills/${SKILL}`);
    expect(entry).toBeDefined();
    expect([...entry.platforms].sort()).toEqual(["agents", "antigravity", "claude", "codex", "copilot", "cursor", "gemini", "opencode"]);
    const metadata = frontmatter(path.join(SOURCE, "SKILL.md.tmpl"));
    expect(metadata.activation).toBeUndefined();
    expect(metadata.auto_attach).toBeUndefined();
    expect(metadata.paths).toBeUndefined();
  });

  test("is recorded as original in upstream.yaml", () => {
    const manifest = YAML.parse(fs.readFileSync(path.join(ROOT, "upstream.yaml"), "utf8"));
    const row = manifest.skills.find((item: { local_path: string }) => item.local_path === `skills/media/${SKILL}`);
    expect(row?.origin).toBe("original");
  });

  test("the lock stays small because ML backends are isolated workers, not extras", () => {
    const pyproject = fs.readFileSync(path.join(SOURCE, "scripts/pyproject.toml"), "utf8");
    expect(pyproject).not.toContain("optional-dependencies");
    expect(fs.statSync(path.join(SOURCE, "scripts/uv.lock")).size).toBeLessThan(200_000);
  });
});

describe("trove-voice-dub bundles", () => {
  test("every scripts bundle carries the Python project and references", () => {
    for (const bundle of SCRIPT_BUNDLES) {
      for (const file of [...SCRIPTS.map((name) => `scripts/${name}`), ...REFERENCES.map((name) => `references/${name}`)]) {
        expect(fs.existsSync(path.join(bundle, file)), `${bundle} is missing ${file}`).toBe(true);
      }
      expect(fs.existsSync(path.join(bundle, "SKILL.md.tmpl"))).toBe(false);
    }
  });

  test("the agents bundle carries references only", () => {
    for (const name of REFERENCES) expect(fs.existsSync(path.join(AGENTS_BUNDLE, "references", name))).toBe(true);
    expect(fs.existsSync(path.join(AGENTS_BUNDLE, "scripts"))).toBe(false);
    expect(fs.existsSync(path.join(AGENTS_BUNDLE, "SKILL.md.tmpl"))).toBe(false);
  });

  test("no local run state leaks into a bundle", () => {
    for (const bundle of [...SCRIPT_BUNDLES, AGENTS_BUNDLE]) {
      const leaked = entries(bundle).filter((name) => UNOWNED.has(name) || name.endsWith(".pyc") || name.endsWith(".egg-info"));
      expect(leaked, `${bundle} carries ${leaked.join(", ")}`).toEqual([]);
    }
  });

  test("the generated front resolves placeholders and keeps tags out of the description", () => {
    const generated = path.join(ROOT, "plugins/trove-media/skills", SKILL, "SKILL.md");
    const text = fs.readFileSync(generated, "utf8");
    expect(text.includes("{{")).toBe(false);
    const metadata = frontmatter(generated);
    expect(metadata.name).toBe(SKILL);
    expect(findDescriptionXmlTag(flattenSkillText(metadata.description as string))).toBeNull();
  });
});

describe("trove-voice-dub Python suite", () => {
  const has = (command: string, args: string[]) => spawnSync(command, args, { encoding: "utf8" }).status === 0;
  const ready = has("uv", ["--version"]) && has("ffmpeg", ["-version"]) && has("ffprobe", ["-version"]);
  if (!ready) console.warn("skipping the voicedub pytest suite: uv, ffmpeg, or ffprobe is not on PATH");

  test.skipIf(!ready)(
    "passes offline against the bundled scripts",
    () => {
      // Keep the venv and caches out of the source tree so the run cannot
      // leave files a later build would have to ignore.
      const venv = path.join(os.tmpdir(), "trove-voice-dub-test-venv");
      const result = spawnSync(
        "uv",
        [
          "run", "--project", path.join(SOURCE, "scripts"), "--frozen", "--with", "pytest",
          "pytest", "-q", "-p", "no:cacheprovider", PYTHON_TESTS,
        ],
        {
          cwd: ROOT,
          encoding: "utf8",
          env: { ...process.env, UV_PROJECT_ENVIRONMENT: venv, PYTHONDONTWRITEBYTECODE: "1" },
          timeout: 600_000,
        },
      );
      expect(result.status, `${result.stdout}\n${result.stderr}`).toBe(0);
      expect(result.stdout).toMatch(/\d+ passed/);
    },
    600_000,
  );
});
