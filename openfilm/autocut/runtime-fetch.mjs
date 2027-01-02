import { cp, lstat, mkdir, mkdtemp, realpath, rename, rm, stat, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { googleKeyNames, mapCacheDir, mapEnv, mapRuntimeDir, npmCommand, redact, runCommand } from './map-runner.mjs';

// Trove v2026.12.30: scripts and their lockfile/assets must travel together.
export const MAP_RUNTIME_REF = '93dff6c3ade46fad8406c8652432eb10aa506895';
// The first commit whose ingest skips this plugin's own output. Move it to a release when one has it.
export const PYTHON_RUNTIME_REF = '45968f10c31a3c011f6b4d1adb6a9dbfdb1779cc';
const media = 'skills/media';
const skill = `${media}/trove-video-mapview`;
const sections = ['scripts', 'assets'];
const mapParts = sections.map((part) => [`${skill}/${part}`, part]);
// The layout ../install.mjs makes: roughcut finds its companion skills beside its own scripts folder.
const pythonParts = [
  ...[...sections, 'references', 'SKILL.md'].map((part) => [`${media}/trove-auto-cut/${part}`, part]),
  ...[
    'trove-ffmpeg/scripts', 'trove-ffmpeg/SKILL.md',
    'trove-cinetic-studio/scripts/rhythm.py', 'trove-cinetic-studio/SKILL.md',
    'trove-broll-ingest/assets/luts', 'trove-broll-ingest/SKILL.md',
    'trove-video-mapview/scripts', 'trove-video-mapview/references', 'trove-video-mapview/SKILL.md',
  ].map((part) => [`${media}/${part}`, part]),
];
const limit = 40 * 1024 * 1024;
const pending = new Map();

const is = async (file, kind) => (await stat(file).catch(() => null))?.[kind]() ?? false;
const installedMarker = (dir) => path.join(dir, 'scripts', 'node_modules', '.trove-npm-complete');
const manifestsPresent = async (dir) => (await Promise.all(['playwright-core', 'three'].map((dep) =>
  is(path.join(dir, 'scripts', 'node_modules', dep, 'package.json'), 'isFile')))).every(Boolean);

export async function mapRuntimeStatus(dir) {
  const [route, render, templates, nodeModules, manifests, completed] = await Promise.all([
    is(path.join(dir, 'scripts', 'route.mjs'), 'isFile'),
    is(path.join(dir, 'scripts', 'render.mjs'), 'isFile'),
    is(path.join(dir, 'assets', 'templates'), 'isDirectory'),
    is(path.join(dir, 'scripts', 'node_modules'), 'isDirectory'),
    manifestsPresent(dir), is(installedMarker(dir), 'isFile'),
  ]);
  return { installed: route && render && templates, nodeModules, dependenciesReady: manifests && completed };
}

function safePart(name) {
  return /^[A-Za-z0-9_.-]+$/.test(name) && !name.startsWith('.') && name !== 'node_modules';
}

async function copyRuntime(from, to) {
  for (const part of sections) {
    const dir = path.join(from, part);
    await cp(dir, path.join(to, part), {
      recursive: true,
      filter: async (source) => (source === dir || path.relative(dir, source).split(path.sep).every(safePart)) &&
        !(await lstat(source)).isSymbolicLink(),
    });
  }
}

async function boundedBody(response, max) {
  if (!response.ok || !response.body) throw new Error(`GitHub runtime download failed (HTTP ${response.status}).`);
  const chunks = [];
  const reader = response.body.getReader();
  let size = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return Buffer.concat(chunks, size);
      size += value.byteLength;
      if (size > max) throw new Error('GitHub runtime exceeded its download size limit.');
      chunks.push(value);
    }
  } finally {
    await reader.cancel().catch(() => {});
  }
}

/** Download `parts` ([path in the repo, path in dir]) at one commit. */
async function fetchRuntime(dir, parts, ref, fetchImpl, signal) {
  // Select plain files from the git tree instead of extracting an entire repo
  // or trusting archive permissions, links, paths, or unrelated contents.
  const opts = { signal };
  const encodedRef = encodeURIComponent(ref);
  const url = `https://api.github.com/repos/bravew/trove/git/trees/${encodedRef}?recursive=1`;
  const tree = JSON.parse(await boundedBody(await fetchImpl(url, opts), 10 * 1024 * 1024));
  if (!Array.isArray(tree.tree) || tree.truncated) throw new Error('GitHub did not return a complete runtime tree.');
  let bytes = 0;
  for (const entry of tree.tree) {
    if (entry.type !== 'blob') continue;
    const part = parts.find(([from]) => entry.path === from || entry.path.startsWith(`${from}/`));
    if (!part) continue;
    const rel = `${part[1]}${entry.path.slice(part[0].length)}`.split('/');
    if (!rel.every(safePart)) continue;
    if (!['100644', '100755'].includes(entry.mode) || !Number.isSafeInteger(entry.size) || entry.size < 0) {
      throw new Error('GitHub runtime contains an unexpected file type or size.');
    }
    bytes += entry.size;
    if (bytes > limit) throw new Error('GitHub runtime exceeded its download size limit.');
    const rawUrl = `https://raw.githubusercontent.com/bravew/trove/${encodedRef}/${entry.path.split('/').map(encodeURIComponent).join('/')}`;
    const content = await boundedBody(await fetchImpl(rawUrl, opts), entry.size);
    if (content.byteLength !== entry.size) throw new Error('GitHub runtime file size did not match its tree entry.');
    const target = path.join(dir, ...rel);
    await mkdir(path.dirname(target), { recursive: true });
    await writeFile(target, content, { flag: 'wx' });
  }
}

async function installDeps(dir, { execImpl, say, signal }) {
  if ((await mapRuntimeStatus(dir)).dependenciesReady) return;
  signal?.throwIfAborted();
  const env = mapEnv();
  for (const name of googleKeyNames) delete env[name];
  await mkdir(path.join(mapCacheDir(), 'npm'), { recursive: true });
  // npm ci reports the package as missing from its own lockfile when the prefix
  // goes through a symlink (macOS /tmp, a linked plugin folder).
  const scripts = await realpath(path.join(dir, 'scripts'));
  say('Installing map runtime dependencies (npm ci)…');
  const [command, ...head] = execImpl ? ['npm'] : npmCommand(env);
  const args = [...head, 'ci', '--prefix', scripts, '--no-audit', '--no-fund', '--ignore-scripts'];
  // npm can unpack both manifests before it has written the packages' entrypoints.
  await rm(installedMarker(dir), { force: true });
  const result = await (execImpl || runCommand)(command, args, { cwd: scripts, env, say, signal });
  signal?.throwIfAborted();
  if (result?.status != null && result.status !== 0) throw new Error(`npm ci failed (exit ${result.status}).`);
  if (!(await manifestsPresent(dir))) throw new Error('npm ci did not install the map runtime dependencies.');
  await writeFile(installedMarker(dir), '', { flag: 'wx' });
}

async function prepare(dir, { ref, fetchImpl, execImpl, say, signal }) {
  const lines = [];
  const secrets = googleKeyNames.map((name) => process.env[name]);
  const report = (text) => {
    const line = redact(text, secrets);
    if (lines.length >= 40) lines.shift();
    lines.push(line);
    say?.(line);
  };
  let stage;
  try {
    signal?.throwIfAborted();
    let source = 'bundled';
    const local = process.env.TROVE_ROOT && path.resolve(process.env.TROVE_ROOT, skill);
    if (local) {
      const localReal = await realpath(local).catch(() => local);
      const target = await realpath(dir).catch(async () => path.join(await realpath(path.dirname(dir)).catch(() => path.dirname(dir)), path.basename(dir)));
      if (target === localReal || target.startsWith(`${localReal}${path.sep}`)) {
        throw new Error('The OpenFilm runtime must not be installed into the Trove mapview skill.');
      }
    }
    if (!(await mapRuntimeStatus(dir)).installed) {
      await mkdir(path.dirname(dir), { recursive: true });
      stage = await mkdtemp(path.join(path.dirname(dir), '.map-runtime-'));
      if (local && (await mapRuntimeStatus(local)).installed) {
        source = 'local';
        report('Copying map runtime from TROVE_ROOT…');
        await copyRuntime(local, stage);
      } else {
        source = 'github';
        report('Downloading the Trove map runtime…');
        await fetchRuntime(stage, mapParts, ref, fetchImpl, signal);
      }
      if (!(await mapRuntimeStatus(stage)).installed) throw new Error('The map runtime source is incomplete.');
      await installDeps(stage, { execImpl, say: report, signal });
      signal?.throwIfAborted();
      try {
        await rename(stage, dir);
      } catch (error) {
        if (!['EEXIST', 'ENOTEMPTY', 'EPERM'].includes(error.code)) throw error;
        if (!(await mapRuntimeStatus(dir)).installed) {
          // Repair an incomplete bundled directory without replacing its other files.
          for (const section of sections) await cp(path.join(stage, section), path.join(dir, section), { recursive: true });
        }
      }
    }
    await installDeps(dir, { execImpl, say: report, signal });
    report(`Map runtime ready (${source}).`);
    return { ok: true, dir, source, lines };
  } catch (error) {
    report(signal?.aborted ? 'Map runtime setup cancelled.' : `Map runtime setup failed: ${error.message}`);
    return { ok: false, dir, lines };
  } finally {
    if (stage) await rm(stage, { recursive: true, force: true }).catch(() => {});
  }
}

export async function ensureMapRuntime({ destDir = mapRuntimeDir, ref = process.env.TROVE_OPENFILM_REF || MAP_RUNTIME_REF, fetchImpl = fetch, say, execImpl, signal } = {}) {
  const dir = path.resolve(destDir);
  if (pending.has(dir)) return pending.get(dir);
  const task = prepare(dir, { ref, fetchImpl, execImpl, say, signal });
  pending.set(dir, task);
  try { return await task; } finally { pending.delete(dir); }
}

const pythonReady = async (dir) => (await Promise.all([
  'scripts/uv.lock', 'scripts/roughcut/cli.py', 'assets/labels/label.html', 'trove-ffmpeg/SKILL.md',
].map((file) => is(path.join(dir, file), 'isFile')))).every(Boolean);

async function preparePython(dir, { ref, fetchImpl, say, signal }) {
  const lines = [];
  const report = (line) => { lines.push(line); say?.(line); };
  let stage;
  try {
    signal?.throwIfAborted();
    if (await pythonReady(dir)) return { ok: true, dir, source: 'bundled', lines };
    await mkdir(path.dirname(dir), { recursive: true });
    stage = await mkdtemp(path.join(path.dirname(dir), '.python-runtime-'));
    report("Downloading Trove's rough-cut code (about 9 MB)…");
    await fetchRuntime(stage, pythonParts, ref, fetchImpl, signal);
    if (!(await pythonReady(stage))) throw new Error('The downloaded code is incomplete.');
    signal?.throwIfAborted();
    // Only an incomplete copy can be here, and nothing in this folder is the person's.
    await rm(dir, { recursive: true, force: true });
    await rename(stage, dir);
    report("Trove's rough-cut code: ready.");
    return { ok: true, dir, source: 'github', lines };
  } catch (error) {
    report(signal?.aborted ? 'Download of the rough-cut code cancelled.' : `Trove's rough-cut code could not be downloaded: ${error.message}`);
    return { ok: false, dir, lines };
  } finally {
    if (stage) await rm(stage, { recursive: true, force: true }).catch(() => {});
  }
}

/** Trove's Python code, for a plugin added from its GitHub folder: that copies only the folder itself. */
export async function ensurePythonRuntime({ destDir = fileURLToPath(new URL('./python-runtime', import.meta.url)), ref = process.env.TROVE_OPENFILM_REF || PYTHON_RUNTIME_REF, fetchImpl = fetch, say, signal } = {}) {
  const dir = path.resolve(destDir);
  if (pending.has(dir)) return pending.get(dir);
  const task = preparePython(dir, { ref, fetchImpl, say, signal });
  pending.set(dir, task);
  try { return await task; } finally { pending.delete(dir); }
}
