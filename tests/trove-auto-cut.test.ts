import { describe, expect, test } from "bun:test";
import { spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

const ROOT = path.resolve(import.meta.dir, "..");
const SKILL = "trove-auto-cut";
// Skills whose scripts it runs. Every host installs them side by side.
const SIBLINGS = ["trove-ffmpeg", "trove-cinetic-studio", "trove-broll-ingest", "trove-video-mapview"];

// The suite renders real video, so it runs on several workers. CI also splits it with TROVE_TEST_SHARD.
const LIMIT_MS = 1_800_000;
const WORKERS = Math.min(4, os.availableParallelism());

describe("trove-auto-cut Python suite", () => {
  const has = (command: string, args: string[]) =>
    spawnSync(command, args, { encoding: "utf8" }).status === 0;
  const ready = has("uv", ["--version"]) && has("ffmpeg", ["-version"]) && has("ffprobe", ["-version"]);
  if (!ready) {
    console.warn("skipping the rough-cut Python suite: uv, ffmpeg or ffprobe is missing");
  }

  test.skipIf(!ready)(
    "passes from an installed copy whose path has spaces",
    () => {
      // Run against the built bundle when present, otherwise the source skill, in a path with spaces.
      const bundled = path.join(ROOT, "plugins/trove-media/skills", SKILL);
      const source = fs.existsSync(path.join(bundled, "scripts"))
        ? bundled
        : path.join(ROOT, "skills/media", SKILL);
      const install = fs.mkdtempSync(path.join(os.tmpdir(), "roughcut skill "));
      const environment = fs.mkdtempSync(path.join(os.tmpdir(), "roughcut env "));
      try {
        const installedSkill = path.join(install, "skills/media", SKILL);
        fs.cpSync(source, installedSkill, { recursive: true });
        for (const sibling of SIBLINGS) {
          fs.cpSync(path.join(path.dirname(source), sibling), path.join(install, "skills/media", sibling), { recursive: true });
        }
        const tests = path.join(install, "tests/python", SKILL);
        fs.cpSync(path.join(ROOT, "tests/python", SKILL), tests, { recursive: true });
        const result = spawnSync(
          "uv",
          [
            "run", "--frozen", "--with", "pytest", "--with", "pytest-xdist==3.8.0",
            "--project", path.join(installedSkill, "scripts"),
            "pytest", "-q", "-p", "no:cacheprovider", "-n", String(WORKERS), "--dist", "worksteal", tests,
          ],
          {
            cwd: install,
            encoding: "utf8",
            env: { ...process.env, UV_PROJECT_ENVIRONMENT: environment },
            timeout: LIMIT_MS,
          },
        );
        expect(result.status, `${result.stdout}\n${result.stderr}`).toBe(0);
        expect(result.stdout).toMatch(/\d+ passed/);
      } finally {
        fs.rmSync(install, { recursive: true, force: true });
        fs.rmSync(environment, { recursive: true, force: true });
      }
    },
    LIMIT_MS,
  );
});
