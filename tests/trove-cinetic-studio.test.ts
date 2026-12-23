import { beforeAll, describe, expect, test } from "bun:test";
import { spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { buildOnceForTests } from "./helpers/build";

const ROOT = path.resolve(import.meta.dir, "..");
const SKILL = "trove-cinetic-studio";
// Pillow only supplies the font that the lettering test sets its words in.
const PACKAGES = ["numpy==2.5.5", "skia-python==144.1", "uharfbuzz==0.57.0", "pillow==13.0.0"];

beforeAll(buildOnceForTests, 120_000);

describe("trove-cinetic-studio Python suite", () => {
  const has = (command: string, args: string[]) => spawnSync(command, args, { encoding: "utf8" }).status === 0;
  const encoders = spawnSync("ffmpeg", ["-hide_banner", "-encoders"], { encoding: "utf8" }).stdout ?? "";
  const ready = has("uv", ["--version"]) && has("ffprobe", ["-version"]) && encoders.includes("libx264");
  if (!ready) console.warn("skipping the cinetic-studio unittest suite: uv, ffprobe or ffmpeg with libx264 is missing");

  test.skipIf(!ready)(
    "holds in an installed copy whose path has spaces",
    () => {
      // Run against the built bundle outside the checkout, so a missing file or a source path shows up.
      const install = fs.mkdtempSync(path.join(os.tmpdir(), "cinetic skill "));
      try {
        const tests = path.join(install, "tests/python", SKILL);
        fs.cpSync(path.join(ROOT, "plugins/trove-media/skills", SKILL), path.join(install, "skills/media", SKILL), { recursive: true });
        fs.cpSync(path.join(ROOT, "tests/python", SKILL), tests, { recursive: true });
        const result = spawnSync(
          "uv",
          [
            "run", "--no-project", "--python", "3.12", ...PACKAGES.flatMap((pin) => ["--with", pin]),
            "python", "-B", "-m", "unittest", "discover", "-v", "-s", tests, "-p", "test_*.py",
          ],
          { cwd: os.tmpdir(), encoding: "utf8", env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" }, timeout: 300_000 },
        );
        expect(result.status, `${result.stdout}\n${result.stderr}`).toBe(0);
        expect(result.stderr).toMatch(/Ran \d+ tests/);
        const skipped = result.stderr.match(/^.* skipped .*$/gm);
        if (skipped) console.warn(`the cinetic-studio unittest suite skipped part of itself:\n${skipped.join("\n")}`);
      } finally {
        fs.rmSync(install, { recursive: true, force: true });
      }
    },
    300_000,
  );
});
