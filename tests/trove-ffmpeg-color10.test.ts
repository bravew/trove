import { afterAll, beforeAll, expect, test } from "bun:test";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const scripts = resolve(import.meta.dir, "../skills/media/trove-ffmpeg/scripts");
const width = 1024;
const height = 64;
const yuv420p10 = "yuv420p10le";
const yuv422p10 = "yuv422p10le";
let work: string;

function run(args: string[]) {
  return Bun.spawnSync(args, { cwd: work, env: { PATH: process.env.PATH ?? "" }, timeout: 15_000 });
}

function checked(args: string[]) {
  const result = run(args);
  expect(result.exitCode, result.stderr.toString()).toBe(0);
  return result.stdout;
}

const fixture = (name: string, matrix: string, primaries: string, transfer: string) => checked([
  "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
  // Stop the PQ fixture below 1000 nits so that the default Hable curve needn't clip its top.
  `nullsrc=s=${width}x${height}:r=10:d=0.2,format=yuv444p10le,geq=lum=64+X*${transfer === "smpte2084" ? 610 : 876}/${width - 1}:cb=512:cr=512,` +
  `setparams=range=tv:colorspace=${matrix}:color_primaries=${primaries}:color_trc=${transfer}`,
  "-c:v", "ffv1", name,
]);

beforeAll(() => {
  work = mkdtempSync(join(tmpdir(), "trove-color10-"));
  fixture("ramp.mkv", "bt709", "bt709", "bt709");
  fixture("pq.mkv", "bt2020nc", "bt2020", "smpte2084");
  // A test LUT, not a camera LUT: lower all three channels equally to exercise a real transform.
  writeFileSync(join(work, "neutral.cube"), "LUT_3D_SIZE 2\n0 0 0\n0.8 0 0\n0 0.8 0\n0.8 0.8 0\n0 0 0.8\n0.8 0 0.8\n0 0.8 0.8\n0.8 0.8 0.8\n");
});
afterAll(() => { if (work) rmSync(work, { recursive: true, force: true }); });

function color(args: string[], snapshot = false) {
  const launch = [
    "import runpy, sys",
    "sys.path.insert(0, sys.argv.pop(1))",
    // Snapshot the same CLI arguments even on a build without optional zscale, and pin the
    // FFmpeg-version-dependent spelling of BT.709 tags. Actual renders never use these stubs.
    ...(snapshot ? [
      "from unittest.mock import patch",
      "patch('_common.runner._check_build_components').start()",
      "patch('_common.ffmpeg_version', return_value=(8, 0)).start()",
    ] : []),
    "runpy.run_path(sys.path[0] + '/color.py', run_name='__main__')",
  ].join("\n");
  return checked(["python3", "-I", "-B", "-c", launch, scripts, ...args, "--no-hw", "--json"]);
}

function stream(file: string) {
  return JSON.parse(checked([
    "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", file,
  ]).toString()).streams[0];
}

function checkNeutralRamp(file: string, minLevels: number) {
  const rgb = checked([
    "ffmpeg", "-v", "error", "-i", file, "-frames:v", "1", "-pix_fmt", "rgb48le", "-f", "rawvideo", "-",
  ]);
  const levels = new Set<number>();
  let maxRgbDelta = 0;
  const row = height / 2 * width * 6;
  for (let x = 0; x < width; x++) {
    const i = row + x * 6;
    const [r, g, b] = [0, 2, 4].map((offset) => rgb.readUInt16LE(i + offset));
    levels.add(g);
    maxRgbDelta = Math.max(maxRgbDelta, Math.max(r, g, b) - Math.min(r, g, b));
  }
  expect(maxRgbDelta).toBeLessThanOrEqual(256); // one 8-bit RGB code in 16-bit units
  expect(levels.size).toBeGreaterThan(minLevels);
  return rgb.readUInt16LE(row + (width - 1) * 6 + 2);
}

// Older ProRes decoders leave the range tag unset on studio-range output.
const rec709 = { color_space: "bt709", color_transfer: "bt709", color_primaries: "bt709" };

test("the unflagged LUT, ProRes LUT, HDR conversion and correction argv match upstream", () => {
  const h264 = "-c:v libx264 -preset medium -crf 18 -pix_fmt yuv420p -movflags +faststart -x264-params colorprim=bt709:transfer=bt709:colormatrix=bt709";
  const lut = "scale=in_color_matrix=bt709,format=gbrpf32le,lut3d=file=neutral.cube:interp=tetrahedral,scale=out_color_matrix=bt709:out_range=tv,format=yuv420p";
  const cases = [
    { input: "ramp.mkv", flags: ["--lut", "neutral.cube"], vf: lut, enc: h264 },
    { input: "ramp.mkv", flags: ["--lut", "neutral.cube", "--codec", "prores"], vf: lut,
      enc: `-c:v prores_ks -profile:v 3 -vendor apl0 -pix_fmt ${yuv422p10}` },
    { input: "pq.mkv", flags: ["--to-sdr"],
      vf: "zscale=tin=smpte2084:pin=bt2020:min=bt2020nc:rin=tv:t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0:peak=10,zscale=t=bt709:m=bt709:r=tv,format=yuv420p", enc: h264 },
    { input: "ramp.mkv", flags: ["--correct", "--gamma", "1.2"],
      vf: "scale=in_color_matrix=bt601,format=gbrpf32le,exposure=exposure=0,colorbalance=rs=0:gs=0:bs=0:rm=0:gm=-0:bm=0:rh=0:gh=0:bh=0,scale=out_color_matrix=bt601,format=yuv420p,eq=contrast=1:saturation=1:gamma=1.2", enc: h264 },
  ];
  for (const { input, flags, vf, enc } of cases) {
    const { commands } = JSON.parse(color([input, ...flags, "--dry-run", "-o", "planned.mov"], true).toString());
    expect(commands.map((cmd: string) => cmd.replace(/^.*?(?= -hide_banner)/, "ffmpeg"))).toEqual([
      `ffmpeg -hide_banner -loglevel error -nostdin -y -protocol_whitelist file -i ${input} -vf ${vf} -map 0:v:0 -map '0:a:0?' ${enc} -map '0:s?' -c:s copy -map '0:d?' -c:d copy planned.mov`,
    ]);
  }
});

test("LUT renders a neutral, finely stepped ramp in ProRes and Main10 HEVC", () => {
  color(["ramp.mkv", "--lut", "neutral.cube", "-o", "legacy.mov"]);
  expect(stream("legacy.mov")).toMatchObject({ codec_name: "h264", pix_fmt: "yuv420p" });

  color(["ramp.mkv", "--lut", "neutral.cube", "--10bit", "--codec", "prores", "-o", "graded.mov"]);
  expect(stream("graded.mov")).toMatchObject({ codec_name: "prores", pix_fmt: yuv422p10, ...rec709 });
  // More levels than an 8-bit working filter can hold, and the LUT actually darkened white.
  expect(checkNeutralRamp("graded.mov", 500)).toBeLessThan(55_000);

  color(["ramp.mkv", "--lut", "neutral.cube", "--lut-strength", "0.5", "--10bit", "--quality", "6", "-o", "graded.mp4"]);
  expect(stream("graded.mp4")).toMatchObject({ codec_name: "hevc", profile: "Main 10", pix_fmt: yuv420p10,
    color_range: "tv", ...rec709 });
  expect(checkNeutralRamp("graded.mp4", 500)).toBeLessThan(62_000);
});

test("10-bit correction applies contrast, saturation and gamma without an 8-bit EQ stage", () => {
  color(["ramp.mkv", "--correct", "--contrast", "0.9", "--saturation", "0.8", "--gamma", "1.15",
    "--10bit", "--codec", "prores", "-o", "corrected.mov"]);
  expect(stream("corrected.mov")).toMatchObject({ codec_name: "prores", pix_fmt: yuv422p10, ...rec709 });
  checkNeutralRamp("corrected.mov", 500);
});

test("the 10-bit legal clamp and measurement use 10-bit code values", () => {
  const { legalize } = JSON.parse(color(["ramp.mkv", "--correct", "--legalize", "bt709", "--10bit",
    "--codec", "prores", "-o", "legal.mov"]).toString());
  expect(legalize.output.bit_depth).toBe(10);
  expect(legalize.legal).toEqual({ y: [64, 940], c: [64, 960] });
});

test("10-bit hardware lines retain a 10-bit software fallback", () => {
  const launch = `
import sys
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
from _common.decision import COLOR10_FORMATS, color10_args
from _common.runner import STATE, _hw_fallback, videotoolbox_failure

cases = [
    ('Darwin', 'hevc', 'hevc_videotoolbox', 'libx265', 'p010le'),
    ('Darwin', 'prores', 'prores_videotoolbox', 'prores_ks', 'p210le'),
    ('Windows', 'hevc', 'hevc_nvenc', 'libx265', 'p010le'),
]
for system, codec, hardware, software, hw_fmt in cases:
    with patch('_common.decision.platform.system', return_value=system), \\
         patch('_common.decision.hw_platform_reason', return_value=None), \\
         patch('_common.decision.ffmpeg_encoders', return_value={hardware, software}):
        line = color10_args(codec, 18, 'medium')
        assert line[line.index('-c:v') + 1] == hardware, line
        assert line[line.index('-pix_fmt') + 1] == hw_fmt, line
        assert videotoolbox_failure(f'[vost#0:0/{hardware} @ 0x0] Error while opening encoder')
        fallback = _hw_fallback(line, STATE)
        assert fallback[fallback.index('-c:v') + 1] == software, fallback
        assert fallback[fallback.index('-pix_fmt') + 1] == COLOR10_FORMATS[codec], fallback
        STATE.hw_swaps.clear()
`;
  checked(["python3", "-I", "-B", "-c", launch, scripts]);
});

const hasZscale = /\bzscale\b/.test(Bun.spawnSync(["ffmpeg", "-hide_banner", "-filters"]).stdout.toString());
test.skipIf(!hasZscale)("HDR tone mapping writes 10-bit BT.709, not PQ with SDR labels", () => {
  color(["pq.mkv", "--to-sdr", "--10bit", "--codec", "prores", "-o", "sdr.mov"]);
  expect(stream("sdr.mov")).toMatchObject({ codec_name: "prores", pix_fmt: yuv422p10, ...rec709 });
  const white = checkNeutralRamp("sdr.mov", 300);
  expect(white).toBeGreaterThan(50_000);
  expect(white).toBeLessThan(64_000);
});
