import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { SECRET_NAMES, readFromCredentialStore } from './secrets.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
/** Skill root: the directory holding SKILL.md, `scripts/`, `assets/`, and `references/`. */
export const SKILL_ROOT = path.resolve(__dirname, '..', '..');

/** Where each secret came from on the last `loadEnv` call: 'env', 'credential-store', or a .env path. */
export const secretSources = {};

/**
 * Resolve settings in this order, never overriding a value that is already set:
 *   1. the process environment
 *   2. the OS credential store (Google Maps keys only; see `scripts/key.mjs set`)
 *   3. `.env` in the project directory, then in the working directory
 *
 * The skill install directory is never read: installed skills may be shared,
 * symlinked, or read-only, so secrets belong with the user, not the skill.
 */
export function loadEnv(projectDir = process.cwd(), { readSecret = readFromCredentialStore } = {}) {
  for (const name of SECRET_NAMES) {
    if (process.env[name]) {
      secretSources[name] = 'env';
      continue;
    }
    const stored = readSecret(name);
    if (stored) {
      process.env[name] = stored;
      secretSources[name] = 'credential-store';
    } else {
      delete secretSources[name];
    }
  }

  const candidates = [
    path.join(path.resolve(projectDir), '.env'),
    path.join(process.cwd(), '.env'),
  ];
  const seen = new Set();
  for (const envPath of candidates) {
    if (seen.has(envPath) || !fs.existsSync(envPath)) continue;
    seen.add(envPath);
    const content = fs.readFileSync(envPath, 'utf8');
    for (const rawLine of content.split(/\r?\n/)) {
      const line = rawLine.trim();
      if (!line || line.startsWith('#')) continue;
      const eq = line.indexOf('=');
      if (eq <= 0) continue;
      const key = line.slice(0, eq).trim();
      let val = line.slice(eq + 1).trim();
      if (
        (val.startsWith('"') && val.endsWith('"')) ||
        (val.startsWith("'") && val.endsWith("'"))
      ) {
        val = val.slice(1, -1);
      }
      if (!(key in process.env) || process.env[key] === '') {
        process.env[key] = val;
        if (SECRET_NAMES.includes(key)) secretSources[key] = envPath;
      }
    }
  }
}

/**
 * Locate a local Chromium / Chrome / Edge executable if available, or return null so
 * playwright-core falls back to its managed browser.
 */
export function findChromeExecutable() {
  if (process.env.CHROME_PATH && fs.existsSync(process.env.CHROME_PATH)) {
    return process.env.CHROME_PATH;
  }

  let candidates = [];
  if (process.platform === 'win32') {
    const localAppData = process.env.LOCALAPPDATA || '';
    const programFiles = process.env.PROGRAMFILES || 'C:\\Program Files';
    const programFilesX86 = process.env['PROGRAMFILES(X86)'] || 'C:\\Program Files (x86)';
    candidates = [
      localAppData ? path.join(localAppData, 'Google', 'Chrome', 'Application', 'chrome.exe') : '',
      path.join(programFiles, 'Google', 'Chrome', 'Application', 'chrome.exe'),
      path.join(programFilesX86, 'Google', 'Chrome', 'Application', 'chrome.exe'),
      localAppData ? path.join(localAppData, 'Google', 'Chrome SxS', 'Application', 'chrome.exe') : '',
      path.join(programFilesX86, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
      path.join(programFiles, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
      localAppData ? path.join(localAppData, 'Microsoft', 'Edge', 'Application', 'msedge.exe') : '',
    ].filter(Boolean);
  } else if (process.platform === 'darwin') {
    candidates = [
      '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
      '/Applications/Chromium.app/Contents/MacOS/Chromium',
      '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
      '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    ];
  }

  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) return candidate;
  }

  if (process.platform === 'win32') {
    for (const bin of ['chrome.exe', 'msedge.exe', 'chromium.exe']) {
      const res = spawnSync('where', [bin], { encoding: 'utf8', windowsHide: true });
      if (res.status === 0 && res.stdout) {
        const lines = res.stdout.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
        const found = lines.find((p) => fs.existsSync(p));
        if (found) return found;
      }
    }
  } else {
    for (const bin of ['google-chrome', 'google-chrome-stable', 'chromium-browser', 'chromium', 'microsoft-edge']) {
      const res = spawnSync('which', [bin], { encoding: 'utf8' });
      if (res.status === 0 && res.stdout) {
        const found = res.stdout.split(/\r?\n/)[0].trim();
        if (found && fs.existsSync(found)) return found;
      }
    }
  }

  return null;
}

/**
 * Verify ffmpeg and ffprobe are available on PATH.
 */
export function checkFfmpeg() {
  const hint =
    process.platform === 'win32'
      ? 'winget install Gyan.FFmpeg (or choco install ffmpeg)'
      : process.platform === 'darwin'
        ? 'brew install ffmpeg'
        : 'sudo apt install ffmpeg';
  for (const bin of ['ffmpeg', 'ffprobe']) {
    const res = spawnSync(bin, ['-version'], { encoding: 'utf8', windowsHide: true });
    if (res.error || res.status !== 0) {
      throw new Error(
        `Required tool "${bin}" was not found on PATH. Install ffmpeg (e.g. "${hint}") and retry.`
      );
    }
  }
}

/**
 * Parse CLI arguments (`--key value`, `--flag`, `--no-flag`) consistently across scripts.
 */
export function parseCliArgs(argv = process.argv.slice(2)) {
  const args = { _: [] };
  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i];
    if (!token.startsWith('--')) {
      args._.push(token);
      continue;
    }
    if (token.startsWith('--no-')) {
      args[token.slice(5)] = false;
      continue;
    }
    const eq = token.indexOf('=');
    if (eq !== -1) {
      args[token.slice(2, eq)] = token.slice(eq + 1);
      continue;
    }
    const key = token.slice(2);
    const next = argv[i + 1];
    if (next !== undefined && !next.startsWith('--')) {
      args[key] = next;
      i += 1;
    } else {
      args[key] = true;
    }
  }
  return args;
}

/**
 * Resolve aspect ratio and target resolution into logical viewport, DPR, and physical output dimensions.
 */
export function resolveFormat(aspect = '16:9', resolution = '4k') {
  const normAspect = String(aspect || '16:9').trim();
  const normRes = String(resolution || '4k').trim().toLowerCase();

  let viewportWidth;
  let viewportHeight;
  if (normAspect === '16:9') {
    viewportWidth = 1920;
    viewportHeight = 1080;
  } else if (normAspect === '9:16') {
    viewportWidth = 1080;
    viewportHeight = 1920;
  } else {
    throw new Error(`Unsupported aspect ratio "${aspect}". Expected "16:9" or "9:16".`);
  }

  let deviceScaleFactor;
  if (normRes === '4k' || normRes === '2160p') {
    deviceScaleFactor = 2;
  } else if (normRes === '1080p' || normRes === 'fhd') {
    deviceScaleFactor = 1;
  } else {
    throw new Error(`Unsupported resolution "${resolution}". Expected "4k" or "1080p".`);
  }

  return {
    aspect: normAspect,
    resolution: deviceScaleFactor === 2 ? '4k' : '1080p',
    viewportWidth,
    viewportHeight,
    deviceScaleFactor,
    outputWidth: viewportWidth * deviceScaleFactor,
    outputHeight: viewportHeight * deviceScaleFactor,
  };
}

const encoderProbeCache = new Map();
const decodeHwSupportCache = new Map();

const BT709_COLOR_ARGS = [
  '-color_range', 'tv',
  '-colorspace', 'bt709',
  '-color_primaries', 'bt709',
  '-color_trc', 'bt709',
];

/**
 * Frames arrive as RGB PNGs. Convert with the BT.709 matrix explicitly: FFmpeg 7.1+
 * derives it from the output tags, but older builds default to BT.601 and would tag
 * BT.709 on BT.601 pixels (a visible hue shift).
 */
const BT709_SCALE_FILTER = ['-vf', 'scale=out_color_matrix=bt709:out_range=tv'];

const DEFAULT_PROBE_SIZE = { width: 1920, height: 1080, fps: 30 };

/**
 * Probe whether an encoder opens and encodes with the exact arguments the render will
 * use, at the real output size. Hardware encoders fail on things a generic probe never
 * exercises: VideoToolbox rejects `-q:v` on Intel Macs, QSV rejects ICQ on older iGPUs,
 * and every engine has its own size limits.
 */
export function isEncoderUsable(encoderName, encoderArgs = ['-c:v', encoderName], size = DEFAULT_PROBE_SIZE) {
  const width = size.width || DEFAULT_PROBE_SIZE.width;
  const height = size.height || DEFAULT_PROBE_SIZE.height;
  const key = `${encoderArgs.join(' ')}@${width}x${height}`;
  if (encoderProbeCache.has(key)) {
    return encoderProbeCache.get(key);
  }
  const res = spawnSync(
    'ffmpeg',
    [
      '-hide_banner',
      '-loglevel', 'error',
      '-f', 'lavfi',
      '-i', `testsrc2=s=${width}x${height}:r=${size.fps || 30}:d=0.2`,
      '-frames:v', '3',
      ...encoderArgs,
      '-f', 'null',
      '-',
    ],
    { encoding: 'utf8', windowsHide: true, timeout: 20000 }
  );
  const ok = !res.error && res.status === 0;
  encoderProbeCache.set(key, ok);
  return ok;
}

/**
 * Return FFmpeg hardware-accelerated decode input args on macOS / Windows when usable.
 * Callers should still fall back to `[]` if a decode with these args fails.
 */
export function getVideoDecodeHwArgs(hwaccel = 'auto', { platform = process.platform } = {}) {
  if (String(hwaccel || 'auto').toLowerCase() === 'none') {
    return [];
  }
  if (platform !== 'darwin' && platform !== 'win32') {
    return [];
  }
  if (decodeHwSupportCache.has(platform)) {
    return decodeHwSupportCache.get(platform);
  }

  const res = spawnSync('ffmpeg', ['-hide_banner', '-hwaccels'], {
    encoding: 'utf8',
    windowsHide: true,
    timeout: 8000,
  });
  let selected = [];
  if (!res.error && res.status === 0) {
    const out = res.stdout || '';
    if (platform === 'darwin' && /\bvideotoolbox\b/i.test(out)) {
      selected = ['-hwaccel', 'videotoolbox'];
    } else if (platform === 'win32') {
      if (/\bd3d11va\b/i.test(out)) {
        selected = ['-hwaccel', 'd3d11va'];
      } else if (/\bcuda\b/i.test(out)) {
        selected = ['-hwaccel', 'cuda'];
      }
    }
  }
  decodeHwSupportCache.set(platform, selected);
  return selected;
}

/** Smallest H.264 level that covers the frame size and macroblock rate (Table A-1). */
function h264LevelFor(width, height, fps) {
  const mbs = Math.ceil(width / 16) * Math.ceil(height / 16);
  const mbps = mbs * fps;
  if (mbs <= 8192 && mbps <= 245760) return '4.1';
  if (mbs <= 8704 && mbps <= 522240) return '4.2';
  if (mbs <= 22080 && mbps <= 589824) return '5.0';
  if (mbs <= 36864 && mbps <= 983040) return '5.1';
  if (mbs <= 36864 && mbps <= 2073600) return '5.2';
  return '6.2';
}

/** Average bitrate for encoders that cannot run in constant-quality mode. */
function targetBitrate(width, height, fps, bitsPerPixel) {
  const mbit = Math.max(4, Math.round((width * height * fps * bitsPerPixel) / 1e6));
  return `${mbit}M`;
}

const MAC_VT = (platform) => platform === 'darwin';
const NON_MAC = (platform) => platform === 'win32' || platform === 'linux';

/**
 * Hardware candidates in preference order. Each is probed with its full argument list;
 * the first that encodes wins, and software is the final fallback.
 */
function hardwareCandidates(norm, { cq, vtQuality, width, height, fps, platform }) {
  const list = [];
  if (norm === 'h264') {
    const level = h264LevelFor(width, height, fps);
    if (MAC_VT(platform)) {
      // Constant quality needs Apple Silicon; Intel Macs take the bitrate variant.
      list.push({ encoder: 'h264_videotoolbox', args: ['-profile:v', 'high', '-level:v', level, '-q:v', String(vtQuality), '-spatial_aq', '1'] });
      list.push({ encoder: 'h264_videotoolbox', args: ['-profile:v', 'high', '-level:v', level, '-b:v', targetBitrate(width, height, fps, 0.12)] });
    }
    if (NON_MAC(platform)) {
      list.push({ encoder: 'h264_nvenc', args: ['-preset', 'p5', '-tune', 'hq', '-rc', 'vbr', '-cq', String(cq), '-b:v', '0', '-spatial-aq', '1', '-rc-lookahead', '20', '-profile:v', 'high'] });
      list.push({ encoder: 'h264_qsv', args: ['-preset', 'medium', '-global_quality', String(cq + 2), '-profile:v', 'high'] });
      list.push({ encoder: 'h264_amf', args: ['-quality', 'quality', '-rc', 'cqp', '-qp_i', String(cq), '-qp_p', String(cq + 2), '-qp_b', String(cq + 4), '-profile:v', 'high'] });
    }
  } else if (norm === 'hevc') {
    if (MAC_VT(platform)) {
      list.push({ encoder: 'hevc_videotoolbox', args: ['-q:v', String(vtQuality - 2), '-spatial_aq', '1'] });
      list.push({ encoder: 'hevc_videotoolbox', args: ['-b:v', targetBitrate(width, height, fps, 0.08)] });
    }
    if (NON_MAC(platform)) {
      list.push({ encoder: 'hevc_nvenc', args: ['-preset', 'p5', '-tune', 'hq', '-rc', 'vbr', '-cq', String(cq), '-b:v', '0', '-spatial-aq', '1', '-rc-lookahead', '20'] });
      list.push({ encoder: 'hevc_qsv', args: ['-preset', 'medium', '-global_quality', String(cq + 2)] });
      list.push({ encoder: 'hevc_amf', args: ['-quality', 'quality', '-rc', 'cqp', '-qp_i', String(cq), '-qp_p', String(cq + 2)] });
    }
  } else if (norm === 'prores' && MAC_VT(platform)) {
    // Needs a ProRes engine (M1 Pro/Max/Ultra, M2 Pro and later); the probe falls back otherwise.
    list.push({ encoder: 'prores_videotoolbox', args: ['-profile:v', 'hq'] });
  }
  return list;
}

/**
 * Resolve output codec settings across macOS, Windows, and Linux. Pass the real output
 * `width`, `height`, and `fps` so the hardware probe tests the job that will actually run.
 * `ffmpegArgs` includes the BT.709 conversion filter and must follow the inputs.
 */
export function resolveCodec(
  codec = 'hevc',
  crfOverride = null,
  { hwaccel = 'auto', platform = process.platform, width, height, fps, profile = 'balanced' } = {}
) {
  const raw = String(codec || 'hevc').trim().toLowerCase();
  const norm = raw === 'avc' ? 'h264' : raw === 'h265' ? 'hevc' : raw;
  if (!['h264', 'hevc', 'prores'].includes(norm)) {
    throw new Error(`Unsupported codec "${codec}". Expected "h264", "hevc", or "prores".`);
  }
  const useHw = String(hwaccel || 'auto').toLowerCase() !== 'none';
  const size = {
    width: width || 3840,
    height: height || 2160,
    fps: Number(fps) || 30,
  };
  const hasCrf = crfOverride !== null && crfOverride !== undefined;
  // Match the standalone delivery policy. Explicit CRF and ProRes bypass rate targeting.
  const rates = {compact: [16, 24], balanced: [20, 32], high: [32, 52], master: [50, 100]};
  if (!Object.hasOwn(rates, profile)) throw new Error(`Unknown delivery profile: ${profile}`);
  const balancedUhd = profile === 'balanced' && size.width * size.height >= 3840 * 2160;
  const targets = balancedUhd ? (norm === 'h264' ? [36, 58] : [22, 38]) : rates[profile];
  const targetMbps = hasCrf || norm === 'prores' ? null : Math.max(2, Math.round(
    targets[size.fps >= 48 ? 1 : 0] * ((size.width * size.height) / (3840 * 2160)) ** 0.7 *
    Math.max(1, size.fps / 60) * (norm === 'h264' && !balancedUhd ? 1.5 : 1)));
  const rateArgs = ['-b:v', `${targetMbps}M`];
  const cq = hasCrf ? Number(crfOverride) : norm === 'hevc' ? 20 : 18;
  const vtQuality = hasCrf ? Math.round(Math.max(35, Math.min(88, 100 - Number(crfOverride) * 1.7))) : 68;

  const meta = {
    h264: { ffprobeCodec: 'h264', expectedPixFmt: 'yuv420p', defaultExt: '.mp4' },
    hevc: { ffprobeCodec: 'hevc', expectedPixFmt: 'yuv420p', defaultExt: '.mp4' },
    prores: { ffprobeCodec: 'prores', expectedPixFmt: 'yuv422p10le', defaultExt: '.mov' },
  }[norm];

  const outputArgs = (hardware) => {
    if (norm === 'prores') {
      return ['-pix_fmt', hardware ? 'p210le' : 'yuv422p10le', ...BT709_COLOR_ARGS];
    }
    // Every hardware encoder accepts NV12 (QSV accepts only NV12); it decodes as yuv420p.
    return [
      '-pix_fmt', hardware ? 'nv12' : 'yuv420p',
      ...BT709_COLOR_ARGS,
      ...(norm === 'hevc' ? ['-tag:v', 'hvc1'] : []),
      '-movflags', '+faststart',
    ];
  };

  if (useHw) {
    const candidates = hardwareCandidates(norm, { cq, vtQuality, ...size, platform });
    if (targetMbps) {
      const encoders = [...new Set(candidates.map(c => c.encoder))];
      candidates.length = 0;
      for (const encoder of encoders) {
        if (encoder === 'hevc_videotoolbox' && ['compact', 'balanced'].includes(profile)) {
          candidates.push({encoder, args: [...rateArgs, '-prio_speed', '1']});
        }
        const args = encoder === 'h264_videotoolbox'
          ? ['-profile:v', 'high', '-level:v', h264LevelFor(size.width, size.height, size.fps), ...rateArgs]
          : rateArgs;
        candidates.push({encoder, args});
      }
    }
    for (const candidate of candidates) {
      const encoderArgs = ['-c:v', candidate.encoder, ...candidate.args, ...outputArgs(true)];
      if (isEncoderUsable(candidate.encoder, [...BT709_SCALE_FILTER, ...encoderArgs], size)) {
        return {
          name: norm,
          encoder: candidate.encoder,
          hardwareAccelerated: true, targetMbps,
          ...meta,
          ffmpegArgs: [...BT709_SCALE_FILTER, ...encoderArgs],
        };
      }
    }
  }

  const software = {
    h264: ['-c:v', 'libx264', '-profile:v', 'high', '-level:v', h264LevelFor(size.width, size.height, size.fps), ...(targetMbps ? rateArgs : ['-crf', String(cq)]), '-preset', 'medium'],
    hevc: ['-c:v', 'libx265', ...(targetMbps ? rateArgs : ['-crf', String(cq)]), '-preset', 'medium'],
    prores: ['-c:v', 'prores_ks', '-profile:v', '3'],
  }[norm];
  return {
    name: norm,
    encoder: software[1],
    hardwareAccelerated: false, targetMbps,
    ...meta,
    ffmpegArgs: [...BT709_SCALE_FILTER, ...software, ...outputArgs(false)],
  };
}

/**
 * Determine whether the current module is the invoked CLI entrypoint, resolving symlinks
 * and comparing case-insensitively on Windows (drive-letter / casing differences).
 */
export function isEntryPoint(importMetaUrl) {
  if (!process.argv[1]) return false;
  try {
    const a = fs.realpathSync(fileURLToPath(importMetaUrl));
    const b = fs.realpathSync(path.resolve(process.argv[1]));
    if (process.platform === 'win32') {
      return a.toLowerCase() === b.toLowerCase();
    }
    return a === b;
  } catch {
    return false;
  }
}
