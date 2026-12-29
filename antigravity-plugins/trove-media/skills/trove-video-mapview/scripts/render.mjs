import fs from 'node:fs';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { chromium } from 'playwright-core';
import {
  checkFfmpeg,
  findChromeExecutable,
  isEntryPoint,
  loadEnv,
  parseCliArgs,
  resolveCodec,
  resolveFormat,
} from './lib/env.mjs';
import { startProjectServer } from './lib/server.mjs';
import { buildSfx } from './sfx.mjs';

/**
 * Resolve the audio track to mux. SFX is the default:
 * - `false` / `null`: silent (video-only, `-an`).
 * - `'auto'` / `true`: reuse `audio/sfx.wav` when it is newer than `route.json`
 *   (so a track built earlier with cue overrides is kept), otherwise build it
 *   with the bundled defaults.
 * - any other string: that file.
 */
async function resolveAudioTrack(absDir, audioPath, quiet) {
  if (audioPath === false || audioPath === null) return null;
  if (audioPath !== 'auto' && audioPath !== true) return audioPath;
  const sfxPath = path.join(absDir, 'audio', 'sfx.wav');
  const routeMtime = fs.statSync(path.join(absDir, 'route.json')).mtimeMs;
  if (fs.existsSync(sfxPath) && fs.statSync(sfxPath).mtimeMs >= routeMtime) {
    if (!quiet) console.log(`[render] Using existing SFX track ${sfxPath}`);
    return sfxPath;
  }
  if (!quiet) console.log('[render] No current SFX track; building audio/sfx.wav with bundled defaults');
  const res = await buildSfx({ projectDir: absDir, outPath: sfxPath, quiet });
  return res.outPath;
}

export function formatTimestamp(date = new Date()) {
  const pad = (n) => String(n).padStart(2, '0');
  return `[${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}]`;
}

function formatDuration(sec) {
  if (!Number.isFinite(sec) || sec < 0) return '--';
  const s = Math.round(sec);
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return m > 0 ? `${m}m${String(rem).padStart(2, '0')}s` : `${rem}s`;
}

export async function launchBrowser() {
  const executablePath = findChromeExecutable();
  const args = [
    '--no-sandbox',
    '--disable-gpu-sandbox',
    '--enable-webgl',
    '--ignore-gpu-blocklist',
    '--autoplay-policy=no-user-gesture-required',
  ];
  if (process.platform === 'linux') {
    args.push('--disable-dev-shm-usage');
  }
  if (process.platform === 'darwin') {
    args.push('--use-gl=angle');
  } else if (process.platform === 'win32') {
    args.push('--use-gl=angle');
    if (process.env.TRAVELMAP_SOFTWARE_WEBGL === '1') {
      args.push('--use-angle=swiftshader', '--enable-unsafe-swiftshader');
    } else {
      args.push('--use-angle=d3d11');
    }
  }
  const launchOpts = { headless: true, args };
  if (executablePath) {
    launchOpts.executablePath = executablePath;
  }
  return chromium.launch(launchOpts);
}

/**
 * Render a TravelMap project directory deterministically frame-by-frame into a 4K (or 1080p) video.
 * Muxes the pure-SFX track by default (`audioPath: 'auto'`, built on demand);
 * pass `audioPath` as a file to use that track, or `false` for a silent video.
 */
export async function renderVideo({
  projectDir,
  outPath,
  aspectOverride,
  resolutionOverride,
  fpsOverride,
  styleOverride,
  themeOverride,
  hudOverride = null,
  codec = 'hevc',
  hwaccel = process.env.TRAVELMAP_HWACCEL || 'auto',
  offline = false,
  engineOverride = null,
  audioPath = 'auto',
  profile = 'balanced',
  crf = null,
  quiet = false,
}) {
  checkFfmpeg();
  const absDir = path.resolve(projectDir);
  loadEnv(absDir);

  const routePath = path.join(absDir, 'route.json');
  if (!fs.existsSync(routePath)) {
    throw new Error(`route.json not found in ${absDir}. Run scripts/route.mjs first.`);
  }
  const indexPath = path.join(absDir, 'index.html');
  if (!fs.existsSync(indexPath)) {
    throw new Error(`index.html not found in ${absDir}.`);
  }

  // Resolve audio before the slow frame capture so a bad track fails fast.
  audioPath = await resolveAudioTrack(absDir, audioPath, quiet);

  const route =JSON.parse(fs.readFileSync(routePath, 'utf8'));
  const fmt = resolveFormat(
    aspectOverride || route.aspect || '16:9',
    resolutionOverride || route.resolution || '4k'
  );
  const fps = Number(fpsOverride || route.fps || 30);
  const codecCfg = resolveCodec(codec, crf, {
    hwaccel, profile,
    width: fmt.outputWidth,
    height: fmt.outputHeight,
    fps,
  });
  const encoderTag = `${codecCfg.encoder} (${codecCfg.hardwareAccelerated ? 'HW' : 'SW'})`;
  const duration = Number(route.duration);
  if (!Number.isFinite(duration) || duration <= 0) {
    throw new Error(`Invalid route duration: ${route.duration}`);
  }

  const estimatedMB = codecCfg.targetMbps ? Math.ceil(duration * (codecCfg.targetMbps + (audioPath ? 0.192 : 0)) / 8) : null;
  if (!quiet && estimatedMB) console.log(`[render] ${profile}: ${codecCfg.targetMbps} Mb/s, estimated ${estimatedMB} MB`);
  const resolvedOut = outPath || path.join(absDir, `out${codecCfg.defaultExt}`);
  const absOut = path.resolve(resolvedOut);
  if (codecCfg.name === 'prores' && absOut.toLowerCase().endsWith('.mp4') && !quiet) {
    console.warn('[render] Warning: ProRes typically requires a .mov container; consider --out out.mov.');
  }
  fs.mkdirSync(path.dirname(absOut), { recursive: true });

  // Google can fall back to MapLibre and MapLibre to the offline drawing, so what really drew the
  // video is written beside it. Credits must name that service and not the one that was asked for.
  const recordPath = `${absOut.slice(0, absOut.length - path.extname(absOut).length)}.render.json`;
  fs.rmSync(recordPath, { force: true });

  const totalFrames = Math.max(1, Math.ceil(duration * fps));
  const startTime = Date.now();

  const server = await startProjectServer(absDir, {
    offline,
    engineOverride,
    styleOverride,
    themeOverride,
    hudOverride,
  });
  let browser;
  let mapEngine = 'unknown';

  try {
    browser = await launchBrowser();
    const context = await browser.newContext({
      viewport: { width: fmt.viewportWidth, height: fmt.viewportHeight },
      deviceScaleFactor: fmt.deviceScaleFactor,
    });
    const page = await context.newPage();

    const pageErrors = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    const query = new URLSearchParams();
    if (offline) query.set('offline', '1');
    if (engineOverride) query.set('engine', engineOverride);
    if (styleOverride) query.set('style', styleOverride);
    if (themeOverride) query.set('theme', themeOverride);
    if (hudOverride === false) query.set('hud', '0');
    if (hudOverride === true) query.set('hud', '1');
    if (aspectOverride) query.set('aspect', fmt.aspect);
    const qs = query.toString() ? `?${query.toString()}` : '';

    await page.goto(`${server.baseUrl}/index.html${qs}`, { waitUntil: 'load' });
    await page.evaluate(() => window.__READY__);
    mapEngine = await page.evaluate(() => window.__MAP_ENGINE__ || 'unknown');
    const cdp = await context.newCDPSession(page);

    if (!quiet) {
      console.log(
        `${formatTimestamp()} [render] Start: ${totalFrames} frames @ ${fmt.outputWidth}x${fmt.outputHeight} ${fps}fps ${codecCfg.name} via ${encoderTag} (engine=${mapEngine})`
      );
    }

    if (pageErrors.length > 0) {
      throw new Error(`Page runtime error(s) in index.html:\n${pageErrors.join('\n')}`);
    }

    const ffmpegArgs = [
      '-y',
      '-f', 'image2pipe',
      '-vcodec', 'png',
      '-r', String(fps),
      '-i', '-',
    ];

    if (audioPath) {
      const absAudio = path.resolve(audioPath);
      if (!fs.existsSync(absAudio)) {
        throw new Error(`Audio file not found: ${absAudio}`);
      }
      ffmpegArgs.push('-i', absAudio);
    }

    ffmpegArgs.push(...codecCfg.ffmpegArgs);

    if (audioPath) {
      ffmpegArgs.push('-c:a', 'aac', '-b:a', '192k', '-shortest');
    } else {
      ffmpegArgs.push('-an');
    }

    ffmpegArgs.push(absOut);

    const ffmpeg = spawn('ffmpeg', ffmpegArgs, { stdio: ['pipe', 'ignore', 'pipe'], windowsHide: true });
    let ffmpegStderr = '';
    let ffmpegExited = false;
    let ffmpegExitCode = null;
    ffmpeg.stderr.on('data', (chunk) => {
      ffmpegStderr += chunk.toString();
    });
    ffmpeg.stdin.on('error', () => {
      // Handled below via ffmpegDone + ffmpegExited checks (prevents unhandled EPIPE)
    });

    const ffmpegDone = new Promise((resolve, reject) => {
      ffmpeg.on('error', reject);
      ffmpeg.on('close', (code) => {
        ffmpegExited = true;
        ffmpegExitCode = code;
        if (code === 0) resolve();
        else reject(new Error(`ffmpeg exited with code ${code}:\n${ffmpegStderr.slice(-1500)}`));
      });
    });

    let seekAccumMs = 0;
    let captureAccumMs = 0;
    let writeAccumMs = 0;
    let windowCount = 0;
    const logEveryFrames = Math.max(1, Math.min(Math.floor(fps * 2), Math.max(1, Math.floor(totalFrames / 20))));

    for (let frame = 0; frame < totalFrames; frame += 1) {
      const t = Math.min(duration, frame / fps);

      const tSeek0 = performance.now();
      await page.evaluate((seekTime) => window.__seek(seekTime), t);
      const tSeek1 = performance.now();

      let pngBuffer;
      try {
        const res = await cdp.send('Page.captureScreenshot', {
          format: 'png',
          optimizeForSpeed: true,
          clip: {
            x: 0,
            y: 0,
            width: fmt.viewportWidth,
            height: fmt.viewportHeight,
            scale: fmt.deviceScaleFactor,
          },
        });
        pngBuffer = Buffer.from(res.data, 'base64');
      } catch {
        pngBuffer = await page.screenshot({ type: 'png' });
      }
      const tCap1 = performance.now();

      if (ffmpegExited) {
        await ffmpegDone;
        throw new Error(`ffmpeg exited early (code=${ffmpegExitCode}) at frame ${frame}:\n${ffmpegStderr.slice(-1500)}`);
      }
      if (!ffmpeg.stdin.write(pngBuffer)) {
        await once(ffmpeg.stdin, 'drain');
      }
      const tWrite1 = performance.now();

      seekAccumMs += tSeek1 - tSeek0;
      captureAccumMs += tCap1 - tSeek1;
      writeAccumMs += tWrite1 - tCap1;
      windowCount += 1;

      if (!quiet && (frame === totalFrames - 1 || (frame + 1) % logEveryFrames === 0)) {
        const doneFrames = frame + 1;
        const pct = Math.round((doneFrames / totalFrames) * 100);
        const seekAvg = Math.round(seekAccumMs / windowCount);
        const capAvg = Math.round(captureAccumMs / windowCount);
        const writeAvg = Math.round(writeAccumMs / windowCount);
        const elapsedSec = (Date.now() - startTime) / 1000;
        const avgPerFrameMs = Math.round((elapsedSec * 1000) / doneFrames);
        const etaSec = doneFrames > 0 ? (elapsedSec / doneFrames) * (totalFrames - doneFrames) : 0;
        console.log(
          `${formatTimestamp()} [render] ${pct}% (${doneFrames}/${totalFrames}) | seek=${seekAvg}ms capture=${capAvg}ms write=${writeAvg}ms | avg=${avgPerFrameMs}ms/f | elapsed=${elapsedSec.toFixed(1)}s | ETA=${formatDuration(etaSec)}`
        );
        seekAccumMs = 0;
        captureAccumMs = 0;
        writeAccumMs = 0;
        windowCount = 0;
      }
    }

    ffmpeg.stdin.end();
    await ffmpegDone;

    if (pageErrors.length > 0) {
      throw new Error(`Page runtime error(s) during render:\n${pageErrors.join('\n')}`);
    }

    const mapStyle = mapEngine === 'offline-cartoon' ? 'cartoon' : styleOverride || route.mapStyle || null;
    fs.writeFileSync(
      recordPath,
      `${JSON.stringify({ video: path.basename(absOut), engine: mapEngine, style: mapStyle, size: [fmt.outputWidth, fmt.outputHeight], fps }, null, 2)}\n`
    );

    const elapsedSec = ((Date.now() - startTime) / 1000).toFixed(1);
    if (!quiet) {
      console.log(
        `${formatTimestamp()} [render] Done in ${elapsedSec}s -> ${absOut} (${fmt.outputWidth}x${fmt.outputHeight}, ${fps}fps, ${codecCfg.name} via ${encoderTag}, engine=${mapEngine})`
      );
    }

    return {
      outPath: absOut,
      recordPath,
      totalFrames,
      fps,
      duration,
      codec: codecCfg.name, targetMbps: codecCfg.targetMbps, estimatedMB,
      encoder: codecCfg.encoder,
      hardwareAccelerated: codecCfg.hardwareAccelerated,
      mapEngine,
      format: fmt,
    };
  } finally {
    if (browser) await browser.close();
    await server.close();
  }
}

if (isEntryPoint(import.meta.url)) {
  const args = parseCliArgs();
  if (!args.dir) {
    console.error(
      'Usage: node scripts/render.mjs --dir <projectDir> [--out <out.mp4>] [--aspect 16:9|9:16] [--res 4k|1080p] [--fps 30|60] [--codec h264|hevc|prores] [--profile compact|balanced|high|master] [--engine auto|google|maplibre|offline] [--style 3d-terrain|classic-terrain|satellite|dark|cartoon] [--theme cinematic-dark|editorial-light|minimal-pill|cartoon] [--no-hud] [--offline] [--audio <file> | --no-audio]  (SFX track is built and muxed by default)'
    );
    process.exit(1);
  }
  const hwaccel = args.hwaccel || process.env.TRAVELMAP_HWACCEL || 'auto';
  // Only the container extension is needed here; renderVideo probes encoders itself.
  const codecCfg = resolveCodec(args.codec || 'hevc', null, { hwaccel: 'none' });
  const outPath = args.out || path.join(path.resolve(args.dir), `out${codecCfg.defaultExt}`);
  renderVideo({
    projectDir: args.dir,
    outPath,
    aspectOverride: args.aspect,
    resolutionOverride: args.res,
    fpsOverride: args.fps,
    engineOverride: args.engine || null,
    styleOverride: args.style,
    themeOverride: args.theme,
    hudOverride: args.hud === false ? false : args.hud === true ? true : null,
    codec: args.codec || 'hevc',
    hwaccel,
    offline: Boolean(args.offline),
    audioPath: args.audio === false ? false : typeof args.audio === 'string' ? args.audio : 'auto',
    profile: args.profile || 'balanced',
    crf: args.crf ? Number(args.crf) : null,
    quiet: Boolean(args.quiet),
  }).catch((err) => {
    console.error(`[render] Error: ${err.message}`);
    process.exit(1);
  });
}
