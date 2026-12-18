import { expect, test } from "bun:test";
import { checkGeminiValidation, checkVersion } from "./google-native";
import { checkReleases, pins } from "./google-releases";

test("release drift distinguishes stable feeds and changed assets from successful native runs", async () => {
  const responses = new Map<string, unknown>();
  for (const pin of Object.values(pins)) {
    responses.set(pin.github, { tag_name: `v${pin.version}`, assets: [{ name: pin.asset, digest: `sha256:${pin.archiveSha256}` }] });
    responses.set(pin.feed, { version: pin.version });
  }
  const check = () => checkReleases(async url => responses.get(url));
  expect(await check()).toEqual([]);
  responses.set(pins.agy.feed, { version: "99.9.9" });
  responses.set(pins.gemini.github, { tag_name: `v${pins.gemini.version}`, assets: [] });
  const drift = await check();
  expect(drift[0]).toContain("distribution 99.9.9");
  expect(drift[1]).toContain("missing or changed");
  responses.clear();
  await expect(check()).rejects.toThrow("Malformed");
});

test("unverified clients never pass the native gate", () => {
  expect(() => checkVersion("agy", "0.0.0")).toThrow("version mismatch");
  const run = Bun.spawnSync([process.execPath, `${import.meta.dir}/google-native.ts`]);
  expect(run.exitCode).not.toBe(0);
  expect(run.stderr.toString()).toContain("UNVERIFIED");
});

test("only tolerate the exact Gemini CalVer diagnostic for the stamped release", () => {
  const success = "Extension test has been successfully validated.";
  const warning = (version: string) => `Validation warnings:\n  - Warning: Version '${version}' does not appear to be standard semver (e.g., 1.0.0).\n${success}`;
  for (const version of ["2026.5.1", "2026.5.1.1", "2026.12.16", "2026.12.16.1"]) {
    expect(checkGeminiValidation(success, "test", version)).toBe(false);
    expect(checkGeminiValidation(warning(version), "test", version)).toBe(true);
    expect(() => checkGeminiValidation(warning(version), "test", "2026.12.15")).toThrow();
    expect(() => checkGeminiValidation(`unexpected\n${warning(version)}`, "test", version)).toThrow();
  }
});
