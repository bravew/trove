import { existsSync } from 'node:fs';
import { cp } from 'node:fs/promises';
import { basename, join } from 'node:path';
import { pluginRoot, pythonProject, run } from './uv-env.mjs';

/** Optional downloader: absent in a plugin that carries everything it needs. */
const fetcher = async () => {
  try { return await import('./runtime-fetch.mjs'); }
  catch (e) { if (e.code === 'ERR_MODULE_NOT_FOUND') return {}; throw e; }
};

async function prepareMaps(options) {
  const destDir = join(pluginRoot, 'runtime');
  try {
    const { ensureMapRuntime } = await fetcher();
    if (ensureMapRuntime) return await ensureMapRuntime({ destDir, ...options });
    const local = process.env.TROVE_ROOT && join(process.env.TROVE_ROOT, 'skills/media/trove-video-mapview');
    if (!existsSync(join(destDir, 'scripts')) && local && existsSync(local)) {
      await cp(local, destDir, { recursive: true, filter: (path) => !['node_modules', '.env'].includes(basename(path)) });
    }
    return { ok: false, lines: ['Map tools are not part of this version yet.'] };
  } catch (e) {
    return { ok: false, lines: [`Map tools: ${e.message}`] };
  }
}

export async function installRuntime({ force = false } = {}, { say = () => {}, signal } = {}) {
  if (!pythonProject()) {
    const { ensurePythonRuntime } = await fetcher();
    const got = await ensurePythonRuntime?.({ destDir: join(pluginRoot, 'python-runtime'), say, signal });
    if (!got?.ok || !pythonProject()) {
      return { ok: false, lines: got?.lines ?? ['Trove\'s Python code is not in this plugin. Install it from a Trove checkout with `./setup --host openfilm`.'] };
    }
  }
  if (!(await run('uv', ['--version'], { signal })).ok) {
    return { ok: false, lines: ['uv is needed to install Python. Install it from https://docs.astral.sh/uv/getting-started/installation/ and run this again.'] };
  }
  say('Preparing Python 3.12 and the locked packages');
  const synced = await run('uv', ['sync', '--frozen', '--project', pythonProject(), '--python', '3.12', ...(force ? ['--reinstall'] : [])], { say, signal });
  if (!synced.ok) return { ok: false, lines: ['Python could not be prepared.', ...synced.errors.slice(-5)] };
  // Maps are optional: a rough cut works without them, so their failure is reported and not fatal.
  const maps = await prepareMaps({ say, signal });
  return { ok: true, lines: ['Python runtime: ready', `Map tools: ${maps.ok ? 'ready' : 'not ready'}`, ...(maps.ok ? [] : maps.lines)], data: { python: true, maps: maps.ok } };
}
