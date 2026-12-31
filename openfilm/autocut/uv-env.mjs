import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { homedir } from 'node:os';
import { delimiter, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

export const pluginRoot = fileURLToPath(new URL('.', import.meta.url));
const windows = process.platform === 'win32';

/** Outside the plugin folder, so reinstalling the plugin keeps the download. */
export const cacheDir = () => resolve(process.env.TROVE_AUTOCUT_CACHE_DIR || join(homedir(), '.openfilm', 'trove-autocut-cache'));
export const venvPython = () => join(cacheDir(), 'venv', ...(windows ? ['Scripts', 'python.exe'] : ['bin', 'python']));

/** The roughcut project: installed beside the plugin, or a Trove checkout. Null when neither is there. */
export function pythonProject() {
  const inCheckout = 'skills/media/trove-auto-cut/scripts';
  return [
    process.env.TROVE_AUTOCUT_PYTHON_DIR,
    join(pluginRoot, 'python-runtime', 'scripts'),
    process.env.TROVE_ROOT && join(process.env.TROVE_ROOT, inCheckout),
    join(pluginRoot, '..', '..', inCheckout),
  ].filter(Boolean).map((dir) => resolve(dir)).find((dir) => existsSync(join(dir, 'uv.lock'))) ?? null;
}

export function environment() {
  // An app opened from the Finder does not get the shell's PATH, where uv usually is.
  const extra = windows ? [join(homedir(), '.local', 'bin')]
    : [join(homedir(), '.local', 'bin'), join(homedir(), '.cargo', 'bin'), '/opt/homebrew/bin', '/usr/local/bin'];
  const env = { ...process.env };
  // Windows spells it Path; two spellings in one environment would lose one of them.
  const key = Object.keys(env).find((name) => name.toUpperCase() === 'PATH') ?? 'PATH';
  env[key] = [env[key], ...extra].filter(Boolean).join(delimiter);
  delete env.VIRTUAL_ENV;
  delete env.PYTHONHOME;
  return {
    ...env,
    UV_CACHE_DIR: join(cacheDir(), 'uv'),
    UV_PYTHON_INSTALL_DIR: join(cacheDir(), 'python'),
    UV_PROJECT_ENVIRONMENT: join(cacheDir(), 'venv'),
    PYTHONPATH: join(pluginRoot, 'python-bridge'),
    PYTHONDONTWRITEBYTECODE: '1',
    PYTHONUNBUFFERED: '1',
    PYTHONUTF8: '1',
  };
}

/** Run a program to its end. Standard error is said as it comes; standard output is returned in lines. */
export function run(command, args, { cwd, say = () => {}, signal } = {}) {
  return new Promise((done) => {
    // Its own process group, so stopping also stops the ffmpeg it started.
    const child = spawn(command, args, { cwd, env: environment(), stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true, detached: !windows });
    const stop = () => {
      try { if (windows) child.kill(); else process.kill(-child.pid, 'SIGTERM'); } catch { /* already gone */ }
    };
    const quit = () => { stop(); process.exit(143); };
    const lines = [], errors = [];
    createInterface({ input: child.stdout }).on('line', (line) => lines.push(line));
    createInterface({ input: child.stderr }).on('line', (line) => {
      errors.push(line);
      if (errors.length > 20) errors.shift();
      say(line);
    });
    const finish = (code, error) => {
      signal?.removeEventListener('abort', stop);
      process.off('SIGTERM', quit);
      process.off('SIGINT', quit);
      done({ ok: code === 0 && !signal?.aborted, code, lines, errors: error ? [error] : errors });
    };
    child.once('error', (e) => finish(null, e.code === 'ENOENT' ? `${command} is not installed or not on PATH` : e.message));
    child.once('close', (code) => finish(code));
    process.once('SIGTERM', quit);
    process.once('SIGINT', quit);
    signal?.addEventListener('abort', stop, { once: true });
    if (signal?.aborted) stop();
  });
}

const NOT_READY = 'The Trove runtime is not installed. Run `openfilm trove-autocut install-runtime` first (it downloads about 200 MB once).';

/** Run a module of the locked Python project. Never downloads: only install-runtime does. */
export async function python(args, options) {
  const project = pythonProject();
  if (!project || !existsSync(venvPython())) return { ok: false, code: null, lines: [], errors: [NOT_READY] };
  return run('uv', ['run', '--frozen', '--offline', '--project', project, '--python', '3.12', 'python', ...args], options);
}

/** A job folder as typed: where the command runs when it is there, else in the project. */
export function jobFolder(job, { cwd = process.cwd(), project } = {}) {
  const here = resolve(cwd, job);
  return existsSync(here) || !project ? here : resolve(project, job);
}
