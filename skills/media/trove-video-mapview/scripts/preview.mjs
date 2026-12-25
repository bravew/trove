import fs from 'node:fs';
import path from 'node:path';
import { execFile, spawn } from 'node:child_process';
import { isEntryPoint, loadEnv, parseCliArgs, resolveFormat } from './lib/env.mjs';
import { startProjectServer } from './lib/server.mjs';

function buildPreviewHtml(route, { offline, engine, style, theme, hud }) {
  const fmt = resolveFormat(route.aspect || '16:9', route.resolution || '4k');
  const query = new URLSearchParams();
  if (offline) query.set('offline', '1');
  if (engine) query.set('engine', engine);
  if (style) query.set('style', style);
  if (theme) query.set('theme', theme);
  if (hud === false) query.set('hud', '0');
  const qs = query.toString() ? `?${query.toString()}` : '';
  const initialTheme = theme || route.hudTheme || 'cinematic-dark';
  const initialHud = hud !== null && hud !== undefined ? Boolean(hud) : route.hud !== false;

  const legButtons = (route.legs || [])
    .map(
      (leg, idx) =>
        `<button class="leg-jump" data-time="${leg.startTime}" title="${leg.fromName} -> ${leg.toName}">${idx + 1}. ${leg.mode.toUpperCase()} (${leg.view})</button>`
    )
    .join('');

  return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>TravelMap Preview — ${route.title || 'Journey'}</title>
  <style>
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: #0b0f19;
      color: #e2e8f0;
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', system-ui, sans-serif;
      height: 100vh;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }
    .viewport {
      flex: 1;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 16px;
      overflow: hidden;
    }
    .frame-wrap {
      position: relative;
      box-shadow: 0 24px 64px rgba(0, 0, 0, 0.65);
      border: 1px solid #263147;
      background: #000;
      overflow: hidden;
    }
    iframe {
      border: 0;
      width: ${fmt.viewportWidth}px;
      height: ${fmt.viewportHeight}px;
      transform-origin: top left;
      display: block;
    }
    .hud {
      background: #111827;
      border-top: 1px solid #1f2937;
      padding: 10px 18px;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .row {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
    }
    button, select {
      background: #1f2937;
      color: #e2e8f0;
      border: 1px solid #374151;
      border-radius: 6px;
      padding: 5px 11px;
      cursor: pointer;
      font-size: 13px;
    }
    button:hover, select:hover { background: #2b374b; }
    button.active { background: #0284c7; border-color: #38bdf8; }
    input[type="range"] { flex: 1; min-width: 180px; accent-color: #38bdf8; }
    .mono { font-family: ui-monospace, SFMono-Regular, monospace; font-size: 12px; color: #94a3b8; }
  </style>
</head>
<body>
  <div class="viewport" id="viewport">
    <div class="frame-wrap" id="frameWrap">
      <iframe id="stageFrame" src="/index.html${qs}"></iframe>
    </div>
  </div>
  <div class="hud">
    <div class="row">
      <button id="playBtn">Play (Space)</button>
      <input id="scrubber" type="range" min="0" max="${route.duration}" step="0.01" value="0" />
      <span class="mono" id="timeLabel">0.00s / ${route.duration.toFixed(2)}s</span>
      <button id="hudBtn" class="${initialHud ? 'active' : ''}">HUD (H)</button>
      <select id="themeSelect" title="HUD Theme">
        <option value="cinematic-dark" ${initialTheme === 'cinematic-dark' ? 'selected' : ''}>cinematic-dark</option>
        <option value="editorial-light" ${initialTheme === 'editorial-light' ? 'selected' : ''}>editorial-light</option>
        <option value="minimal-pill" ${initialTheme === 'minimal-pill' ? 'selected' : ''}>minimal-pill</option>
        <option value="cartoon" ${initialTheme === 'cartoon' ? 'selected' : ''}>cartoon</option>
      </select>
      <span class="mono" id="engineLabel">${fmt.outputWidth}x${fmt.outputHeight} (${fmt.aspect})</span>
      <span class="mono">←/→ ±1s · ,/. 1 frame · 1-9 jump leg</span>
    </div>
    <div class="row">${legButtons}</div>
  </div>
  <script>
    const W = ${fmt.viewportWidth};
    const H = ${fmt.viewportHeight};
    const DURATION = ${route.duration};
    const FPS = ${route.fps || 30};
    const viewport = document.getElementById('viewport');
    const frameWrap = document.getElementById('frameWrap');
    const iframe = document.getElementById('stageFrame');
    const playBtn = document.getElementById('playBtn');
    const hudBtn = document.getElementById('hudBtn');
    const themeSelect = document.getElementById('themeSelect');
    const scrubber = document.getElementById('scrubber');
    const timeLabel = document.getElementById('timeLabel');
    const engineLabel = document.getElementById('engineLabel');

    let playing = false;
    let currentTime = 0;
    let lastRaf = 0;
    let seeking = false;
    let hudOn = ${initialHud ? 'true' : 'false'};

    function fitStage() {
      const rect = viewport.getBoundingClientRect();
      const scale = Math.min((rect.width - 24) / W, (rect.height - 24) / H, 1);
      frameWrap.style.width = Math.round(W * scale) + 'px';
      frameWrap.style.height = Math.round(H * scale) + 'px';
      iframe.style.transform = 'scale(' + scale + ')';
    }
    window.addEventListener('resize', fitStage);
    fitStage();

    async function seekTo(t) {
      currentTime = Math.max(0, Math.min(DURATION, t));
      scrubber.value = String(currentTime);
      timeLabel.textContent = currentTime.toFixed(2) + 's / ' + DURATION.toFixed(2) + 's';
      const win = iframe.contentWindow;
      if (win && typeof win.__seek === 'function' && !seeking) {
        seeking = true;
        try {
          await win.__seek(currentTime);
          if (win.__MAP_ENGINE__) {
            engineLabel.textContent = '${fmt.outputWidth}x${fmt.outputHeight} · ' + win.__MAP_ENGINE__;
          }
        } finally {
          seeking = false;
        }
      }
    }

    function toggleHud() {
      hudOn = !hudOn;
      hudBtn.classList.toggle('active', hudOn);
      const doc = iframe.contentDocument;
      const stage = doc && doc.querySelector('.stage');
      if (stage) stage.dataset.hud = hudOn ? 'true' : 'false';
    }

    themeSelect.addEventListener('change', () => {
      const doc = iframe.contentDocument;
      const stage = doc && doc.querySelector('.stage');
      if (stage) stage.dataset.theme = themeSelect.value;
    });

    hudBtn.addEventListener('click', toggleHud);

    function tick(now) {
      if (!playing) return;
      const dt = (now - lastRaf) / 1000;
      lastRaf = now;
      let next = currentTime + dt;
      if (next >= DURATION) {
        next = DURATION;
        playing = false;
        playBtn.textContent = 'Play (Space)';
        playBtn.classList.remove('active');
      }
      seekTo(next);
      if (playing) requestAnimationFrame(tick);
    }

    function togglePlay() {
      playing = !playing;
      playBtn.textContent = playing ? 'Pause (Space)' : 'Play (Space)';
      playBtn.classList.toggle('active', playing);
      if (playing) {
        if (currentTime >= DURATION) currentTime = 0;
        lastRaf = performance.now();
        requestAnimationFrame(tick);
      }
    }

    playBtn.addEventListener('click', togglePlay);
    scrubber.addEventListener('input', () => {
      playing = false;
      playBtn.textContent = 'Play (Space)';
      playBtn.classList.remove('active');
      seekTo(Number.parseFloat(scrubber.value));
    });

    document.querySelectorAll('.leg-jump').forEach((btn) => {
      btn.addEventListener('click', () => seekTo(Number.parseFloat(btn.dataset.time)));
    });

    window.addEventListener('keydown', (e) => {
      if (e.code === 'Space') { e.preventDefault(); togglePlay(); }
      else if (e.key === 'h' || e.key === 'H') toggleHud();
      else if (e.code === 'ArrowLeft') seekTo(currentTime - 1);
      else if (e.code === 'ArrowRight') seekTo(currentTime + 1);
      else if (e.key === ',') seekTo(currentTime - 1 / FPS);
      else if (e.key === '.') seekTo(currentTime + 1 / FPS);
      else if (e.key >= '1' && e.key <= '9') {
        const btns = document.querySelectorAll('.leg-jump');
        const target = btns[Number(e.key) - 1];
        if (target) seekTo(Number.parseFloat(target.dataset.time));
      }
    });
  </script>
</body>
</html>`;
}

function openUrlInBrowser(url) {
  if (process.platform === 'darwin') {
    execFile('open', [url], () => {});
  } else if (process.platform === 'win32') {
    const child = spawn('cmd', ['/c', 'start', '', url], {
      windowsHide: true,
      detached: true,
      stdio: 'ignore',
    });
    child.unref();
  } else {
    execFile('xdg-open', [url], () => {});
  }
}

export async function startPreview({
  projectDir,
  port = 0,
  offline = false,
  engineOverride = null,
  styleOverride = null,
  themeOverride = null,
  hudOverride = null,
  openBrowser = true,
}) {
  const absDir = path.resolve(projectDir);
  loadEnv(absDir);
  const route = JSON.parse(fs.readFileSync(path.join(absDir, 'route.json'), 'utf8'));

  const server = await startProjectServer(absDir, {
    port,
    offline,
    engineOverride,
    styleOverride,
    themeOverride,
    hudOverride,
    extraRoutes: {
      '/__preview': () => ({
        contentType: 'text/html; charset=utf-8',
        body: buildPreviewHtml(route, {
          offline,
          engine: engineOverride,
          style: styleOverride,
          theme: themeOverride,
          hud: hudOverride,
        }),
      }),
    },
  });

  const url = `${server.baseUrl}/__preview`;
  console.log(`[preview] TravelMap interactive preview: ${url}`);
  if (openBrowser) {
    openUrlInBrowser(url);
  }
  return server;
}

if (isEntryPoint(import.meta.url)) {
  const args = parseCliArgs();
  if (!args.dir) {
    console.error('Usage: node scripts/preview.mjs --dir <projectDir> [--port 4173] [--offline] [--engine auto|google|maplibre|offline] [--style <style>] [--theme <theme>] [--no-hud] [--no-open]');
    process.exit(1);
  }
  startPreview({
    projectDir: args.dir,
    port: Number(args.port || 0),
    offline: Boolean(args.offline),
    engineOverride: args.engine || null,
    styleOverride: args.style || null,
    themeOverride: args.theme || null,
    hudOverride: args.hud === false ? false : args.hud === true ? true : null,
    openBrowser: args.open !== false,
  }).catch((err) => {
    console.error(`[preview] Error: ${err.message}`);
    process.exit(1);
  });
}
