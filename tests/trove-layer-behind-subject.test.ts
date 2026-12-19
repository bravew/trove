import { beforeAll, describe, expect, test } from "bun:test";
import { spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import YAML from "yaml";
import { findDescriptionXmlTag, flattenSkillText } from "../scripts/lib/skill-budget";
import { buildOnceForTests } from "./helpers/build";

const ROOT = path.resolve(import.meta.dir, "..");
const SKILL = "trove-layer-behind-subject";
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

/** Directories copied verbatim into every script-bearing bundle. */
const PAYLOAD = ["scripts", "assets", "references"];
const UNOWNED = new Set([
  ".venv", "venv", "__pycache__", ".DS_Store", ".pytest_cache", ".ruff_cache", "node_modules",
  ".cpu", ".sam2", ".vad", "weights", "mask-cache", "runs", ".remotion", ".layer.lock", ".layer-runtime.json",
]);
const BINARY = /\.(onnx|pt|pth|safetensors|bin|ckpt|mp4|mov|mkv|webm|wav|m4a|png|jpe?g|tar|gz|zip|pyc)$/i;

beforeAll(buildOnceForTests, 120_000);

function frontmatter(file: string): Record<string, unknown> {
  const match = fs.readFileSync(file, "utf8").match(/^---\n([\s\S]*?)\n---/);
  if (!match) throw new Error(`missing frontmatter in ${file}`);
  return YAML.parse(match[1]) as Record<string, unknown>;
}

/** Relative paths of every file under `directory`, sorted. */
function files(directory: string, prefix = ""): string[] {
  return fs.readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const relative = path.join(prefix, entry.name);
    return entry.isDirectory() ? files(path.join(directory, entry.name), relative) : [relative];
  }).sort();
}

function names(directory: string): string[] {
  return fs.readdirSync(directory, { withFileTypes: true }).flatMap((entry) =>
    entry.isDirectory() ? [entry.name, ...names(path.join(directory, entry.name))] : [entry.name]);
}

describe("trove-layer-behind-subject registration", () => {
  test("is registered on all eight platforms with no auto-attach", () => {
    const plugin = YAML.parse(fs.readFileSync(path.join(ROOT, "plugins/trove-media/plugin.yaml"), "utf8"));
    const entry = plugin.skills.find((item: { path: string }) => item.path === `./skills/${SKILL}`);
    expect(entry).toBeDefined();
    expect(entry.category).toBe("designs-media");
    expect([...entry.platforms].sort()).toEqual(["agents", "antigravity", "claude", "codex", "copilot", "cursor", "gemini", "opencode"]);
    const metadata = frontmatter(path.join(SOURCE, "SKILL.md.tmpl"));
    expect(metadata.activation).toBeUndefined();
    expect(metadata.auto_attach).toBeUndefined();
    expect(metadata.paths).toBeUndefined();
    expect(metadata["benefits-from"]).toEqual(["trove-ffmpeg", "trove-video-review"]);
  });

  test("is recorded as original in upstream.yaml", () => {
    const manifest = YAML.parse(fs.readFileSync(path.join(ROOT, "upstream.yaml"), "utf8"));
    const row = manifest.skills.find((item: { local_path: string }) => item.local_path === `skills/media/${SKILL}`);
    expect(row?.origin).toBe("original");
  });

  test("states Remotion's license instead of assuming it is open source", () => {
    const notices = fs.readFileSync(path.join(ROOT, "THIRD_PARTY.md"), "utf8");
    const section = notices.slice(notices.indexOf(`## ${SKILL}`));
    expect(section).toContain("Remotion License");
    expect(section).toContain("https://www.remotion.dev/license");
    expect(fs.readFileSync(path.join(SOURCE, "SKILL.md.tmpl"), "utf8")).toContain("https://www.remotion.dev/license");
  });

  test("every locked Python requirement is hash-pinned", () => {
    for (const lock of ["scripts/requirements.txt", "scripts/tracking/requirements.txt"]) {
      const text = fs.readFileSync(path.join(SOURCE, lock), "utf8");
      const pins = text.split("\n").filter((line) => /^[A-Za-z0-9_.-]+(\[[^\]]+\])?==/.test(line));
      expect(pins.length, lock).toBeGreaterThan(3);
      expect(text.match(/--hash=sha256:/g)?.length ?? 0, lock).toBeGreaterThanOrEqual(pins.length);
    }
  });
});

describe("trove-layer-behind-subject bundles", () => {
  test("every scripts bundle carries scripts, assets and references byte for byte", () => {
    for (const bundle of SCRIPT_BUNDLES) {
      for (const directory of PAYLOAD) {
        const expected = files(path.join(SOURCE, directory));
        expect(files(path.join(bundle, directory)), `${bundle}/${directory}`).toEqual(expected);
        for (const file of expected) {
          const same = fs.readFileSync(path.join(SOURCE, directory, file)).equals(fs.readFileSync(path.join(bundle, directory, file)));
          expect(same, `${bundle}/${directory}/${file} differs from source`).toBe(true);
        }
      }
      expect(fs.existsSync(path.join(bundle, "SKILL.md.tmpl"))).toBe(false);
    }
  });

  test("the agents bundle carries references only", () => {
    expect(files(path.join(AGENTS_BUNDLE, "references"))).toEqual(files(path.join(SOURCE, "references")));
    expect(fs.existsSync(path.join(AGENTS_BUNDLE, "scripts"))).toBe(false);
    expect(fs.existsSync(path.join(AGENTS_BUNDLE, "assets"))).toBe(false);
    expect(fs.existsSync(path.join(AGENTS_BUNDLE, "SKILL.md.tmpl"))).toBe(false);
  });

  test("no weights, footage, environments, caches or run state leak into the source or a bundle", () => {
    for (const bundle of [SOURCE, ...SCRIPT_BUNDLES, AGENTS_BUNDLE]) {
      const leaked = names(bundle).filter((name) => UNOWNED.has(name) || BINARY.test(name) || name.endsWith(".egg-info"));
      expect(leaked, `${bundle} carries ${leaked.join(", ")}`).toEqual([]);
      const size = files(bundle).reduce((total, file) => total + fs.statSync(path.join(bundle, file)).size, 0);
      expect(size, bundle).toBeLessThan(2_000_000);
    }
  });

  test("no private paths or unresolved tokens in shipped text", () => {
    const privatePath = /(\/Users\/|\/Volumes\/|\/home\/[a-z]|C:\\Users\\)/;
    for (const bundle of [...SCRIPT_BUNDLES, AGENTS_BUNDLE]) {
      for (const file of files(bundle)) {
        const text = fs.readFileSync(path.join(bundle, file), "utf8");
        expect(privatePath.test(text), `${bundle}/${file} has a private path`).toBe(false);
        if (file.endsWith(".md")) expect(text.includes("{{"), `${bundle}/${file} has an unresolved token`).toBe(false);
      }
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

describe("trove-layer-behind-subject Python suite", () => {
  const has = (command: string, args: string[]) => spawnSync(command, args, { encoding: "utf8" }).status === 0;
  const encoders = spawnSync("ffmpeg", ["-hide_banner", "-encoders"], { encoding: "utf8" }).stdout ?? "";
  const ready = has("uv", ["--version"]) && has("ffprobe", ["-version"]) &&
    ["libx264", "libx265", "libvpx-vp9", "prores_ks"].every((name) => encoders.includes(name));
  if (!ready) console.warn("skipping the layer-behind-subject unittest suite: uv, ffprobe or an ffmpeg encoder is missing");

  /** The offline suite needs only these four of the CPU lock's packages, at the locked versions. */
  function pins(): string[] {
    const text = fs.readFileSync(path.join(SOURCE, "scripts/requirements.txt"), "utf8");
    return ["numpy", "opencv-python-headless", "pillow", "jsonschema"].map((name) => {
      const match = text.match(new RegExp(`^${name}==([^\\s\\\\]+)`, "m"));
      if (!match) throw new Error(`${name} is not pinned in scripts/requirements.txt`);
      return `${name}==${match[1]}`;
    });
  }

  test.skipIf(!ready)(
    "passes offline from an installed copy whose path has spaces",
    () => {
      // Run against a copy outside the checkout so no source-tree path is assumed.
      const install = fs.mkdtempSync(path.join(os.tmpdir(), "layer skill "));
      try {
        const skill = path.join(install, "skills", "media", SKILL);
        const tests = path.join(install, "tests", "python", SKILL);
        fs.cpSync(path.join(ROOT, "plugins/trove-media/skills", SKILL), skill, { recursive: true });
        fs.cpSync(PYTHON_TESTS, tests, { recursive: true });
        const result = spawnSync(
          "uv",
          [
            "run", "--no-project", "--python", "3.12", ...pins().flatMap((pin) => ["--with", pin]),
            "python", "-B", "-m", "unittest", "discover", "-s", tests, "-p", "test_*.py",
          ],
          {
            cwd: os.tmpdir(),
            encoding: "utf8",
            env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1", LAYER_JOB: "", LAYER_BROWSER_PROJECT: "" },
            timeout: 900_000,
          },
        );
        expect(result.status, `${result.stdout}\n${result.stderr}`).toBe(0);
        expect(result.stderr).toMatch(/Ran \d+ tests/);
      } finally {
        fs.rmSync(install, { recursive: true, force: true });
      }
    },
    900_000,
  );
});
