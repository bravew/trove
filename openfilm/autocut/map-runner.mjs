import { spawn, spawnSync } from 'node:child_process';
import { accessSync, constants, existsSync, readdirSync, realpathSync } from 'node:fs';
import { homedir } from 'node:os';
import path from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath, pathToFileURL } from 'node:url';

export const mapRuntimeDir = fileURLToPath(new URL('./runtime', import.meta.url));
export const googleKeyNames = ['GOOGLE_MAPS_API_KEY', 'GOOGLE_MAPS_SERVER_API_KEY'];
export const mapCacheDir = () => path.resolve(process.env.TROVE_AUTOCUT_CACHE_DIR || path.join(homedir(), '.openfilm', 'trove-autocut-cache'));
const exe = (name) => process.platform === 'win32' ? `${name}.exe` : name;

export function mapEnv(env = process.env) {
  // The OpenFilm command shim already prepends ffmpeg. Also handle action hosts
  // launched directly with the bundled Node (or with OPENFILM_RUNTIME set).
  const bundled = [
    env.OPENFILM_RUNTIME,
    path.resolve(path.dirname(process.execPath), '..'),
    env.PLAYWRIGHT_BROWSERS_PATH && path.dirname(env.PLAYWRIGHT_BROWSERS_PATH),
    process.platform === 'darwin' && '/Applications/OpenFilm.app/Contents/Resources/runtime',
  ].filter(Boolean).map((dir) => path.join(dir, 'ffmpeg')).find((dir) =>
    ['ffmpeg', 'ffprobe'].every((tool) => existsSync(path.join(dir, exe(tool)))));
  const pathKey = Object.keys(env).find((key) => key.toUpperCase() === 'PATH') || 'PATH';
  return {
    ...env,
    [pathKey]: [bundled, env[pathKey]].filter(Boolean).join(path.delimiter),
    npm_config_cache: path.join(mapCacheDir(), 'npm'),
  };
}

export function ffmpegStatus() {
  const env = mapEnv();
  return Object.fromEntries(['ffmpeg', 'ffprobe'].map((tool) => [tool,
    spawnSync(exe(tool), ['-version'], { env, stdio: 'ignore', timeout: 5000, windowsHide: true }).status === 0,
  ]));
}

export function redact(text, secrets = []) {
  let result = String(text);
  for (const secret of secrets.filter(Boolean).sort((a, b) => b.length - a.length)) {
    for (const spelling of new Set([secret, encodeURIComponent(secret)])) result = result.replaceAll(spelling, '[redacted]');
  }
  // Online routing/browser diagnostics can include a Google request URL.
  return result.replace(/([?&](?:key|api_key)=)[^&\s"'<>]+/gi, '$1[redacted]');
}

export function runCommand(command, args, { cwd, env, signal, say, secrets = [] } = {}) {
  signal?.throwIfAborted();
  return new Promise((resolve, reject) => {
    const windows = process.platform === 'win32';
    const child = spawn(command, args, { cwd, env, windowsHide: true, detached: !windows, stdio: ['ignore', 'pipe', 'pipe'] });
    const lines = [];
    for (const input of [child.stdout, child.stderr]) {
      const stream = createInterface({ input, crlfDelay: Infinity });
      stream.on('line', (raw) => {
        const line = redact(raw, secrets);
        if (!line.trim()) return;
        lines.push(line);
        if (lines.length > 40) lines.shift();
        say?.(line);
      });
    }
    let finished = false;
    const abort = () => {
      if (!child.pid || finished) return;
      if (windows) {
        const killer = spawn('taskkill.exe', ['/pid', String(child.pid), '/T', '/F'], { stdio: 'ignore', windowsHide: true });
        killer.on('error', () => child.kill());
      } else {
        // Chrome and FFmpeg are grandchildren; killing Node alone would keep
        // both the renderer and its pipes alive after the action is cancelled.
        try { process.kill(-child.pid, 'SIGKILL'); } catch (error) {
          if (error.code !== 'ESRCH') child.kill('SIGKILL');
        }
      }
    };
    signal?.addEventListener('abort', abort, { once: true });
    if (signal?.aborted) abort();
    // OpenFilm runs this action in its own process and cancels it with a
    // signal; the detached render group would otherwise outlive it.
    const handlers = ['SIGTERM', 'SIGINT', 'SIGHUP'].map((name) => {
      const handler = () => { abort(); process.kill(process.pid, name); };
      process.once(name, handler);
      return [name, handler];
    });
    const settle = () => {
      finished = true;
      signal?.removeEventListener('abort', abort);
      for (const [name, handler] of handlers) process.off(name, handler);
    };
    child.once('error', (error) => { settle(); reject(error); });
    child.once('close', (code, killedBy) => {
      settle();
      if (signal?.aborted) reject(new Error('Map operation cancelled.'));
      else if (code === 0) resolve(lines);
      else reject(new Error(`${path.basename(command)} exited with ${killedBy || code}${lines.length ? `: ${lines.at(-1)}` : ''}`));
    });
  });
}

function bundledShell(env) {
  const browsers = [
    env.PLAYWRIGHT_BROWSERS_PATH,
    env.OPENFILM_RUNTIME && path.join(env.OPENFILM_RUNTIME, 'ms-playwright'),
    path.resolve(path.dirname(process.execPath), '..', 'ms-playwright'),
    process.platform === 'darwin' && '/Applications/OpenFilm.app/Contents/Resources/runtime/ms-playwright',
  ].filter(Boolean);
  for (const root of browsers) {
    let builds;
    try { builds = readdirSync(root).filter((name) => name.startsWith('chromium_headless_shell-')).sort().reverse(); } catch { continue; }
    for (const build of builds) {
      for (const dir of readdirSync(path.join(root, build)).filter((name) => name.startsWith('chrome-'))) {
        const file = path.join(root, build, dir, exe('chrome-headless-shell'));
        if (existsSync(file)) return file;
      }
    }
  }
  return null;
}

// Mapview finds CHROME_PATH or an installed Chrome/Edge. OpenFilm's own shell is
// usually another revision than mapview's playwright-core expects, so name it.
export async function mapBrowser(runtime, env = mapEnv()) {
  if (env.CHROME_PATH && existsSync(env.CHROME_PATH)) return { path: env.CHROME_PATH, source: 'CHROME_PATH' };
  const file = path.join(runtime, 'scripts', 'lib', 'env.mjs');
  if (!existsSync(file)) return { path: null, source: 'unchecked' };
  const found = (await import(pathToFileURL(file).href)).findChromeExecutable();
  if (found) return { path: found, source: 'system' };
  const shell = bundledShell(env);
  return shell ? { path: shell, source: 'openfilm' } : { path: null, source: 'missing' };
}

export async function runMapScript(runtime, script, args, { cwd, signal, say, secrets = [] } = {}) {
  const env = mapEnv();
  if (script !== 'route') {
    const browser = await mapBrowser(runtime, env);
    if (browser.path) env.CHROME_PATH = browser.path;
  }
  return runCommand(process.execPath, [path.join(runtime, 'scripts', `${script}.mjs`), ...args], { cwd, signal, say, env, secrets });
}

export function npmCommand(env) {
  const bin = path.dirname(process.execPath);
  const pathValue = Object.entries(env).find(([key]) => key.toUpperCase() === 'PATH')?.[1] || '';
  // Avoid a shell for npm.cmd on Windows: invoke its npm-cli.js directly.
  for (const dir of [bin, ...pathValue.split(path.delimiter).filter(Boolean)]) {
    for (const candidate of [path.join(dir, 'node_modules', 'npm', 'bin', 'npm-cli.js'), path.join(dir, '..', 'lib', 'node_modules', 'npm', 'bin', 'npm-cli.js')]) {
      if (existsSync(candidate)) return [process.execPath, candidate];
    }
    if (process.platform !== 'win32') {
      const command = path.join(dir, 'npm');
      try {
        accessSync(command, constants.X_OK);
        const target = realpathSync(command);
        return path.basename(target) === 'npm-cli.js' ? [process.execPath, target] : [command];
      } catch { /* continue along PATH */ }
    }
  }
  throw new Error('npm is required to install the OpenFilm map runtime. Install Node.js with npm, then retry.');
}
