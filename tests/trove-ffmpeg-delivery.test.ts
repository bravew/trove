import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { chmodSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const exporter = resolve(import.meta.dir, "../skills/media/trove-ffmpeg/scripts/export.py");
let work: string;

function run(args: string[], env: Record<string, string> = {}) {
  return Bun.spawnSync(args, { cwd: work, env: { PATH: process.env.PATH ?? "", ...env }, timeout: 60_000 });
}

function checked(args: string[]) {
  const result = run(args);
  expect(result.exitCode, result.stderr.toString()).toBe(0);
  return result.stdout.toString();
}

function exportJson(args: string[], env: Record<string, string> = {}) {
  const result = run(["python3", "-B", exporter, ...args, "--json"], env);
  return { code: result.exitCode, doc: JSON.parse(result.stdout.toString()) };
}

/** The planned encode of a dry run. */
function plan(args: string[], env: Record<string, string> = {}) {
  const { code, doc } = exportJson([...args, "--dry-run"], env);
  expect(code, JSON.stringify(doc.error)).toBe(0);
  return { doc, command: doc.commands.at(-1) as string };
}

const fixture = (name: string, size: string) => checked([
  "ffmpeg", "-v", "error", "-f", "lavfi", "-i", `color=c=gray:s=${size}:r=30:d=0.2`,
  "-f", "lavfi", "-i", "sine=duration=0.2", "-c:v", "ffv1", "-c:a", "flac", "-shortest", name,
]);

beforeAll(() => {
  work = mkdtempSync(join(tmpdir(), "trove-delivery-"));
  fixture("uhd.mkv", "3840x2160");
  fixture("small.mkv", "320x180");
  checked([
    "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=320x180:r=30:d=0.2",
    "-vf", "format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc", "-c:v", "ffv1", "hlg.mkv",
  ]);
});
afterAll(() => { if (work) rmSync(work, { recursive: true, force: true }); });

describe("export.py final delivery default", () => {
  test("no --preset plans balanced HEVC at a target bitrate with an estimate", () => {
    const { doc, command } = plan(["uhd.mkv"]);
    expect(command).toMatch(/-c:v (hevc_videotoolbox|hevc_nvenc|hevc_qsv|hevc_amf|libx265) /);
    expect(command).toContain("-b:v 22M");
    expect(command).toContain("-tag:v hvc1");
    expect(command).not.toMatch(/ -(crf|q:v|cq) /);
    expect(doc.estimate).toMatchObject({ profile: "balanced", video_mbps: 22 });
    expect(doc.estimate.estimated_mb).toBeGreaterThan(0);
  });

  test("--profile sets the bitrate", () => {
    for (const [profile, mbps] of [["compact", 16], ["high", 32]] as const) {
      expect(plan(["uhd.mkv", "--preset", "delivery", "--profile", profile]).command).toContain(`-b:v ${mbps}M`);
    }
  });

  test("--no-hw and a house hw=0 keep the encode on libx265", () => {
    for (const { command } of [
      plan(["uhd.mkv", "--no-hw"]),
      plan(["uhd.mkv"], { FFMPEG_SKILL_ENCODE: "hw=0" }),
    ]) {
      expect(command).toContain("-c:v libx265");
      expect(command).toContain("-b:v 22M -maxrate 33M -bufsize 44M");
    }
  });

  test("keeps an HDR source in Main10 without an SDR warning", () => {
    for (const flags of [[], ["--no-hw"]]) {
      const { doc, command } = plan(["hlg.mkv", ...flags]);
      expect(command).toContain("-color_trc arib-std-b67");
      expect(command).toMatch(/main10|p010le|10le/);
      const { notes = [] } = doc;
      expect(notes.join(" ")).not.toContain("run color.py --to-sdr");
    }
  });

  test("warns when an SDR preset would retag an HDR source", () => {
    const { doc } = plan(["hlg.mkv", "--preset", "youtube"]);
    expect(doc.notes.join(" ")).toContain("run color.py --to-sdr");
  });

  test("writes a verified hvc1 MP4", () => {
    const { code, doc } = exportJson(["small.mkv", "-o", "final.mp4", "--no-hw"]);
    expect(code, JSON.stringify(doc.error)).toBe(0);
    expect(doc.verified).toBe(true);
    const stream = JSON.parse(checked([
      "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", "final.mp4",
    ])).streams[0];
    expect(stream).toMatchObject({ codec_name: "hevc", codec_tag_string: "hvc1", width: 320, height: 180 });
  });

  test("--codec h264 plans H.264 High at 36 Mbps for UHD30, with hardware decode", () => {
    const { doc, command } = plan(["uhd.mkv", "--codec", "h264"]);
    expect(command).toMatch(/-c:v (h264_videotoolbox|h264_nvenc|h264_qsv|h264_amf|libx264) /);
    expect(command).toContain("-b:v 36M");
    expect(command).toMatch(/-hwaccel (videotoolbox|auto) .*-i /);
    expect(doc.estimate).toMatchObject({ codec: "h264", video_mbps: 36 });
  });

  test("--no-hw and FFMPEG_SKILL_HW=0 decode and encode on the CPU", () => {
    for (const { command } of [
      plan(["uhd.mkv", "--codec", "h264", "--no-hw"]),
      plan(["uhd.mkv", "--codec", "h264"], { FFMPEG_SKILL_HW: "0" }),
    ]) {
      expect(command).toContain("-c:v libx264");
      expect(command).not.toContain("-hwaccel");
    }
  });

  test("a house codec applies and a lock refuses another", () => {
    expect(plan(["uhd.mkv"], { FFMPEG_SKILL_ENCODE: "codec=h264" }).doc.estimate.codec).toBe("h264");
    const locked = exportJson(["uhd.mkv", "--codec", "hevc", "--dry-run"], { FFMPEG_SKILL_ENCODE: "codec=h264,locked" });
    expect(locked.code).not.toBe(0);
    expect(locked.doc.error.reason).toBe("encode_policy");
  });

  test("H.264 refuses an HDR source", () => {
    const { code, doc } = exportJson(["hlg.mkv", "--codec", "h264", "--dry-run"]);
    expect(code).not.toBe(0);
    expect(doc.error.message).toContain("cannot carry HDR");
  });

  test("a job that fails with hardware decode is rerun with software decode", () => {
    const ffmpeg = Bun.which("ffmpeg")!;
    writeFileSync(join(work, "ffmpeg"), `#!/bin/sh\ncase " $* " in *" -hwaccel "*) echo "hwaccel broke" >&2; exit 1;; esac\nexec "${ffmpeg}" "$@"\n`);
    chmodSync(join(work, "ffmpeg"), 0o755);
    try {
      const { code, doc } = exportJson(["small.mkv", "-o", "retried.mp4"], { PATH: `${work}:${process.env.PATH}` });
      expect(code, JSON.stringify(doc.error)).toBe(0);
      expect(doc.verified).toBe(true);
      expect(doc.commands.at(-1)).not.toContain("-hwaccel");
      expect(doc.diagnostics.fallbacks.map((f: { code: string }) => f.code)).toContain("hwaccel_decode_failed");
    } finally {
      rmSync(join(work, "ffmpeg"));
    }
  });

  test("render.py forwards export.codec and export.profile", () => {
    const project = { clips: [{ src: "uhd.mkv" }], export: { preset: "delivery", codec: "h264", profile: "compact" }, output: "render.mp4" };
    writeFileSync(join(work, "project.json"), JSON.stringify(project));
    const render = resolve(exporter, "../render.py");
    const out = JSON.parse(checked(["python3", "-B", render, "project.json", "--dry-run", "--json"]));
    expect((out.commands as string[]).join("\n")).toMatch(/-c:v (h264_videotoolbox|h264_nvenc|h264_qsv|h264_amf|libx264) .*-b:v 24M/);
    writeFileSync(join(work, "bad.json"), JSON.stringify({ ...project, export: { preset: "youtube", codec: "h264" } }));
    expect(run(["python3", "-B", render, "bad.json", "--dry-run", "--json"]).exitCode).not.toBe(0);
  });

  test("named presets keep their own encoder settings", () => {
    const youtube = plan(["uhd.mkv", "--preset", "youtube4k"]);
    expect(youtube.command).toContain("-c:v libx264 -preset slow -crf 18");
    expect(youtube.doc.estimate).toBeUndefined();
    expect(plan(["uhd.mkv", "--preset", "h265"]).command).toContain("-c:v libx265 -preset medium -crf 24");
    expect(plan(["uhd.mkv", "--preset", "copy"]).command).toContain("-c:v copy");
  });

  test("refuses options that do not apply to the chosen preset", () => {
    for (const args of [
      ["uhd.mkv", "--preset", "youtube4k", "--profile", "compact"],
      ["uhd.mkv", "--preset", "youtube4k", "--codec", "hevc"],
      ["uhd.mkv", "--crf", "20"],
      ["uhd.mkv", "--max-mb", "5"],
    ]) {
      const { code, doc } = exportJson([...args, "--dry-run"]);
      expect(code, args.join(" ")).not.toBe(0);
      expect(doc.status).not.toBe("completed");
    }
  });
});


test("Windows delivery tries installed devices and retains CPU bitrate on fallback", () => {
  checked(["python3", "-B", "-c", `
import sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(sys.argv[1]).parent))
import export as e
from _common.runner import gpu_family, videotoolbox_failure
for codec, lib, rate in [("h264", "libx264", 36), ("hevc", "libx265", 22)]:
    cpu = ["-c:v", lib, "-b:v", f"{rate}M"]
    have = {codec + "_" + name for name in ("nvenc", "qsv", "amf")}
    for succeeds in (2, 3, 0):
        e.STATE.hw_swaps.clear()
        with patch.object(e, "ffmpeg_encoders", return_value=have), patch.object(e.subprocess, "run") as run:
            run.side_effect = lambda *a, **kw: type("Result", (), {"returncode": int(run.call_count != succeeds)})
            result = e._windows_delivery(cpu, codec, rate, {"width":3840, "height":2160, "fps":60})
            assert f"{rate}M" in result
            if succeeds:
                assert result[1] == codec + ("_qsv" if succeeds == 2 else "_amf")
                assert gpu_family(result[1]) and e.STATE.hw_swaps == [(result, cpu)]
                assert videotoolbox_failure(f"[{result[1]} @ 0x1] Error while opening encoder")
            else:
                assert result == cpu and not e.STATE.hw_swaps
`, exporter]);
});
