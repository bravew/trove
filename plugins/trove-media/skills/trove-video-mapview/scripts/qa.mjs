import fs from 'node:fs';
import path from 'node:path';
import { execFileSync, spawnSync } from 'node:child_process';
import {
  checkFfmpeg,
  getVideoDecodeHwArgs,
  isEntryPoint,
  loadEnv,
  parseCliArgs,
  resolveCodec,
  resolveFormat,
} from './lib/env.mjs';
import { startProjectServer } from './lib/server.mjs';
import { launchBrowser } from './render.mjs';

/**
 * Audit the HUD overlay DOM boxes in logical CSS viewport pixels.
 */
async function auditHudDom(page, { width, height, aspect }) {
  return page.evaluate(({ width: w, height: h, aspect: asp }) => {
    const issues = [];
    const cards = Array.from(document.querySelectorAll('.hud-card'));
    const boxes = [];

    for (const card of cards) {
      const style = window.getComputedStyle(card);
      if (style.display === 'none' || style.visibility === 'hidden' || Number.parseFloat(style.opacity) < 0.05) {
        continue;
      }
      const rect = card.getBoundingClientRect();
      if (rect.width < 2 || rect.height < 2) continue;

      const label =
        card.tagName.toLowerCase() +
        (card.className ? '.' + String(card.className).trim().split(/\s+/).join('.') : '');

      boxes.push({ label, rect });

      if (rect.left < -1 || rect.top < -1 || rect.right > w + 1 || rect.bottom > h + 1) {
        issues.push({
          type: 'overflow',
          element: label,
          rect: {
            left: Math.round(rect.left),
            top: Math.round(rect.top),
            right: Math.round(rect.right),
            bottom: Math.round(rect.bottom),
          },
          message: `${label} overflows ${w}x${h} logical stage`,
        });
      }

      if (asp === '9:16') {
        if (rect.top < 110) {
          issues.push({
            type: 'safe-zone-top',
            element: label,
            top: Math.round(rect.top),
            message: `${label} enters 9:16 top safe zone (top=${Math.round(rect.top)} < 110)`,
          });
        }
        if (rect.bottom > h - 240) {
          issues.push({
            type: 'safe-zone-bottom',
            element: label,
            bottom: Math.round(rect.bottom),
            message: `${label} enters 9:16 bottom safe zone (bottom=${Math.round(rect.bottom)} > ${h - 240})`,
          });
        }
      } else {
        if (rect.bottom > h - 36) {
          issues.push({
            type: 'attribution-collision',
            element: label,
            bottom: Math.round(rect.bottom),
            message: `${label} encroaches on bottom Google attribution strip`,
          });
        }
      }

      if (card.scrollWidth > card.clientWidth + 4) {
        issues.push({
          type: 'overflow',
          element: label,
          message: `${label} has horizontal scroll overflow (${card.scrollWidth} > ${card.clientWidth})`,
        });
      }
    }

    for (let i = 0; i < boxes.length; i += 1) {
      for (let j = i + 1; j < boxes.length; j += 1) {
        const a = boxes[i].rect;
        const b = boxes[j].rect;
        const overlapX = Math.min(a.right, b.right) - Math.max(a.left, b.left);
        const overlapY = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        if (overlapX > 2 && overlapY > 2) {
          issues.push({
            type: 'hud-overlap',
            elements: [boxes[i].label, boxes[j].label],
            message: `${boxes[i].label} overlaps ${boxes[j].label}`,
          });
        }
      }
    }

    return { issues, cardCount: boxes.length };
  }, { width, height, aspect });
}

/**
 * Check that a captured PNG frame is non-blank (has real tonal variation) using ffmpeg signalstats.
 */
function checkFrameNotBlank(framePath) {
  const res = spawnSync(
    'ffmpeg',
    [
      '-i', framePath,
      '-vf', 'signalstats,metadata=mode=print',
      '-f', 'null', '-',
    ],
    { encoding: 'utf8', windowsHide: true }
  );
  const log = res.stderr || '';
  const minMatch = /lavfi\.signalstats\.YMIN=(\d+(?:\.\d+)?)/.exec(log);
  const maxMatch = /lavfi\.signalstats\.YMAX=(\d+(?:\.\d+)?)/.exec(log);
  if (!minMatch || !maxMatch) {
    return { ok: true, yMin: null, yMax: null };
  }
  const yMin = Number.parseFloat(minMatch[1]);
  const yMax = Number.parseFloat(maxMatch[1]);
  const spread = yMax - yMin;
  return {
    ok: spread >= 18,
    yMin,
    yMax,
    spread,
  };
}

/**
 * Audit rendered video streams against expected format, codec, and video-only/audio contract.
 */
function auditVideoFile(videoPath, route, fmt, codecCfg, { expectAudio = false, hwaccel = 'auto' } = {}) {
  const probeRaw = execFileSync(
    'ffprobe',
    ['-v', 'error', '-show_format', '-show_streams', '-print_format', 'json', videoPath],
    { encoding: 'utf8', windowsHide: true }
  );
  const probe = JSON.parse(probeRaw);
  const streams = probe.streams || [];
  const videoStream = streams.find((s) => s.codec_type === 'video');
  const audioStream = streams.find((s) => s.codec_type === 'audio');

  const issues = [];
  const warnings = [];

  if (!videoStream) {
    issues.push({ type: 'missing-video-stream', message: 'Output file has no video stream' });
  } else {
    if (videoStream.codec_name !== codecCfg.ffprobeCodec) {
      issues.push({
        type: 'video-codec',
        message: `Expected ${codecCfg.ffprobeCodec}, got ${videoStream.codec_name}`,
      });
    }
    if (videoStream.width !== fmt.outputWidth || videoStream.height !== fmt.outputHeight) {
      issues.push({
        type: 'video-dimensions',
        message: `Expected ${fmt.outputWidth}x${fmt.outputHeight}, got ${videoStream.width}x${videoStream.height}`,
      });
    }
    if (videoStream.pix_fmt !== codecCfg.expectedPixFmt) {
      issues.push({
        type: 'pixel-format',
        message: `Expected ${codecCfg.expectedPixFmt}, got ${videoStream.pix_fmt}`,
      });
    }
  }

  if (!expectAudio && audioStream) {
    warnings.push({
      type: 'unexpected-audio-stream',
      message: 'Video-only output contains an audio stream',
    });
  }
  if (expectAudio && !audioStream) {
    issues.push({
      type: 'missing-audio-stream',
      message: 'Expected an SFX audio stream (pass --no-audio to QA a silent render)',
    });
  }

  const videoDur = Number.parseFloat(videoStream?.duration || probe.format?.duration || '0');
  if (Math.abs(videoDur - route.duration) > 0.35) {
    issues.push({
      type: 'duration-mismatch',
      message: `Video duration (${videoDur.toFixed(2)}s) differs from route (${route.duration.toFixed(2)}s)`,
    });
  }

  const decodeOnce = (hwArgs) =>
    spawnSync(
      'ffmpeg',
      ['-hide_banner', '-loglevel', 'error', ...hwArgs, '-i', videoPath, '-frames:v', '1', '-f', 'null', '-'],
      { encoding: 'utf8', windowsHide: true }
    );
  // A listed hwaccel is compiled in, not necessarily usable (no GPU, VM, old driver).
  let hwDecodeArgs = getVideoDecodeHwArgs(hwaccel);
  let decProbe = decodeOnce(hwDecodeArgs);
  if ((decProbe.error || decProbe.status !== 0) && hwDecodeArgs.length > 0) {
    warnings.push({
      type: 'hw-decode-unavailable',
      message: `Hardware decode (${hwDecodeArgs.join(' ')}) failed; checked with CPU decode instead.`,
    });
    hwDecodeArgs = [];
    decProbe = decodeOnce(hwDecodeArgs);
  }
  if (decProbe.error || decProbe.status !== 0) {
    issues.push({
      type: 'video-decode-failed',
      message: `Video decode check failed: ${(decProbe.stderr || '').trim()}`,
    });
  }

  return {
    videoCodec: videoStream?.codec_name || null,
    width: videoStream?.width || null,
    height: videoStream?.height || null,
    pixFmt: videoStream?.pix_fmt || null,
    hwDecodeArgs,
    hasAudio: Boolean(audioStream),
    videoDuration: videoDur,
    bitRate: Number(probe.format?.bit_rate || 0),
    issues,
    warnings,
  };
}

function buildSampleCheckpoints(route) {
  const checkpoints = [];
  checkpoints.push({ label: 'intro', t: Math.min(0.4, route.duration * 0.1) });

  for (const leg of route.legs || []) {
    checkpoints.push({
      label: `${leg.id}_${leg.mode}_${leg.view}`,
      t: leg.midpointTime ?? (leg.startTime + leg.endTime) / 2,
    });
  }

  for (const seg of route.segments || []) {
    if (seg.type === 'transition' || seg.type === 'pins') {
      checkpoints.push({
        label: seg.id,
        t: (seg.start + seg.end) / 2,
      });
    }
  }

  checkpoints.push({
    label: 'outro',
    t: Math.max(0, route.duration - 0.25),
  });

  const unique = [];
  for (const cp of checkpoints) {
    if (!unique.some((u) => Math.abs(u.t - cp.t) < 0.08)) {
      unique.push(cp);
    }
  }
  return unique;
}

/**
 * Run full pre/post-render QA: HUD DOM audit, blank-frame check, contact-sheet.png, and optional video audit.
 */
export async function runQa({
  projectDir,
  videoPath,
  outDir,
  aspectOverride,
  resolutionOverride,
  styleOverride,
  themeOverride,
  hudOverride = null,
  codec = 'h264',
  hwaccel = process.env.TRAVELMAP_HWACCEL || 'auto',
  offline = false,
  engineOverride = null,
  expectAudio = false,
  quiet = false,
}) {
  checkFfmpeg();
  const absDir = path.resolve(projectDir);
  loadEnv(absDir);

  const routePath = path.join(absDir, 'route.json');
  if (!fs.existsSync(routePath)) {
    throw new Error(`route.json not found in ${absDir}`);
  }
  const route = JSON.parse(fs.readFileSync(routePath, 'utf8'));
  const fmt = resolveFormat(
    aspectOverride || route.aspect || '16:9',
    resolutionOverride || route.resolution || '4k'
  );
  // QA checks codec name and pixel format only; no encoder probe needed.
  const codecCfg = resolveCodec(codec, null, { hwaccel: 'none' });
  const hudExpected =
    hudOverride !== null && hudOverride !== undefined
      ? Boolean(hudOverride)
      : route.hud !== false;

  const qaDir = path.resolve(outDir || path.join(absDir, 'qa'));
  const framesDir = path.join(qaDir, 'frames');
  fs.mkdirSync(framesDir, { recursive: true });

  const server = await startProjectServer(absDir, {
    offline,
    engineOverride,
    styleOverride,
    themeOverride,
    hudOverride,
  });
  let browser;
  const domIssues = [];
  const frameIssues = [];
  const capturedFrames = [];
  let mapEngine = 'unknown';

  try {
    browser = await launchBrowser();
    const context = await browser.newContext({
      viewport: { width: fmt.viewportWidth, height: fmt.viewportHeight },
      deviceScaleFactor: 1,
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

    for (const err of pageErrors) {
      domIssues.push({ type: 'pageerror', message: err });
    }

    const checkpoints = buildSampleCheckpoints(route);
    for (let i = 0; i < checkpoints.length; i += 1) {
      const cp = checkpoints[i];
      await page.evaluate((t) => window.__seek(t), cp.t);

      if (hudExpected) {
        const audit = await auditHudDom(page, {
          width: fmt.viewportWidth,
          height: fmt.viewportHeight,
          aspect: fmt.aspect,
        });

        if (audit.cardCount === 0) {
          domIssues.push({
            type: 'missing-hud',
            checkpoint: cp.label,
            time: cp.t,
            message: `No visible HUD cards at ${cp.label} (t=${cp.t.toFixed(2)}s)`,
          });
        }

        for (const issue of audit.issues) {
          domIssues.push({
            checkpoint: cp.label,
            time: Number(cp.t.toFixed(2)),
            ...issue,
          });
        }
      }

      const framePath = path.join(framesDir, `sample_${String(i + 1).padStart(2, '0')}_${cp.label}.png`);
      await page.screenshot({ path: framePath, type: 'png' });
      capturedFrames.push(framePath);

      const blankCheck = checkFrameNotBlank(framePath);
      if (!blankCheck.ok) {
        frameIssues.push({
          type: 'blank-frame',
          checkpoint: cp.label,
          time: Number(cp.t.toFixed(2)),
          yMin: blankCheck.yMin,
          yMax: blankCheck.yMax,
          message: `Frame ${cp.label} appears blank/solid (luma spread=${blankCheck.spread})`,
        });
      }
    }
  } finally {
    if (browser) await browser.close();
    await server.close();
  }

  const contactSheetPath = path.join(qaDir, 'contact-sheet.png');
  if (capturedFrames.length > 0) {
    const cols = fmt.aspect === '9:16' ? Math.min(capturedFrames.length, 5) : Math.min(capturedFrames.length, 3);
    const tileW = fmt.aspect === '9:16' ? 360 : 640;

    if (capturedFrames.length === 1) {
      execFileSync(
        'ffmpeg',
        ['-y', '-i', capturedFrames[0], '-vf', `scale=${tileW}:-1`, contactSheetPath],
        { stdio: 'pipe', windowsHide: true }
      );
    } else {
      const inputs = [];
      const scaleFilters = [];
      for (let i = 0; i < capturedFrames.length; i += 1) {
        inputs.push('-i', capturedFrames[i]);
        scaleFilters.push(`[${i}:v]scale=${tileW}:-1[v${i}]`);
      }
      const stackInputs = capturedFrames.map((_, i) => `[v${i}]`).join('');
      const filter = `${scaleFilters.join(';')};${stackInputs}xstack=inputs=${capturedFrames.length}:layout=${capturedFrames
        .map((_, i) => {
          const col = i % cols;
          const row = Math.floor(i / cols);
          const xExpr = col === 0 ? '0' : Array.from({ length: col }, (__, c) => `w${c}`).join('+');
          const yExpr = row === 0 ? '0' : Array.from({ length: row }, (__, r) => `h${r * cols}`).join('+');
          return `${xExpr}_${yExpr}`;
        })
        .join('|')}:fill=black[sheet]`;

      execFileSync(
        'ffmpeg',
        ['-y', ...inputs, '-filter_complex', filter, '-map', '[sheet]', contactSheetPath],
        { stdio: 'pipe', windowsHide: true }
      );
    }
  }

  let mediaAudit = null;
  const mediaIssues = [];
  const mediaWarnings = [];
  if (videoPath) {
    const absVideo = path.resolve(videoPath);
    if (!fs.existsSync(absVideo)) {
      mediaIssues.push({ type: 'missing-video-file', message: `Video file not found: ${absVideo}` });
    } else {
      mediaAudit = auditVideoFile(absVideo, route, fmt, codecCfg, { expectAudio, hwaccel });
      mediaIssues.push(...mediaAudit.issues);
      mediaWarnings.push(...mediaAudit.warnings);
    }
  }

  const passed = domIssues.length === 0 && frameIssues.length === 0 && mediaIssues.length === 0;
  const report = {
    passed,
    projectDir: absDir,
    mapEngine,
    hudEnabled: hudExpected,
    codec: codecCfg.name,
    format: fmt,
    checkpointsChecked: capturedFrames.length,
    contactSheetPath: capturedFrames.length > 0 ? contactSheetPath : null,
    domIssues,
    frameIssues,
    mediaAudit,
    warnings: mediaWarnings,
  };

  const reportPath = path.join(qaDir, 'qa-report.json');
  fs.writeFileSync(reportPath, JSON.stringify(report, null, 2) + '\n', 'utf8');

  if (!quiet) {
    console.log(`[qa] Report: ${reportPath}`);
    if (capturedFrames.length > 0) console.log(`[qa] Contact sheet: ${contactSheetPath}`);
    console.log(
      `[qa] Status: ${passed ? 'PASSED' : 'FAILED'} (${domIssues.length} DOM, ${frameIssues.length} frame, ${mediaIssues.length} media issue(s))`
    );
  }

  return report;
}

if (isEntryPoint(import.meta.url)) {
  const args = parseCliArgs();
  if (!args.dir) {
    console.error(
      'Usage: node scripts/qa.mjs --dir <projectDir> [--video <out.mp4>] [--out <qaDir>] [--aspect 16:9|9:16] [--res 4k|1080p] [--codec h264|hevc|prores] [--engine auto|google|maplibre|offline] [--style <style>] [--theme <theme>] [--no-hud] [--offline] [--no-audio]'
    );
    process.exit(1);
  }
  runQa({
    projectDir: args.dir,
    videoPath: args.video,
    outDir: args.out,
    aspectOverride: args.aspect,
    resolutionOverride: args.res,
    engineOverride: args.engine || null,
    styleOverride: args.style,
    themeOverride: args.theme,
    hudOverride: args.hud === false ? false : args.hud === true ? true : null,
    codec: args.codec || 'h264',
    hwaccel: args.hwaccel || process.env.TRAVELMAP_HWACCEL || 'auto',
    offline: Boolean(args.offline),
    // SFX is muxed by default; only `--no-audio` (a silent render) expects no audio stream.
    expectAudio: args.audio !== false,
    quiet: Boolean(args.quiet),
  })
    .then((report) => {
      if (!report.passed) process.exit(1);
    })
    .catch((err) => {
      console.error(`[qa] Error: ${err.message}`);
      process.exit(1);
    });
}
