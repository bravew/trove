/**
 * The `map` action: status, plan, render and place for trove-video-mapview inside
 * an OpenFilm project. Every generated map lives in `<project>/maps/<name>/`.
 */
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { constants, createReadStream, existsSync } from 'node:fs';
import { copyFile, cp, link, mkdir, readdir, readFile, rm, rmdir, stat, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { ffmpegStatus, googleKeyNames, mapBrowser, mapEnv, mapRuntimeDir, redact, runMapScript } from './map-runner.mjs';
import { ensureMapRuntime, mapRuntimeStatus } from './runtime-fetch.mjs';

const MARKER = '.trove-openfilm-output';
const RECORD = 'openfilm-map.json';
const VIDEO = /\.(mp4|mov|webm)$/i;
const MEDIA = /\.(mp4|mov|webm|mkv|avi|m4v|jpe?g|png|heic|webp|gif|mp3|wav|m4a|aac|flac|ogg)$/i;
const EPS = 0.0005;

// value flags take the next word; the others are switches.
const ROUTE_FLAGS = { trip: 'value', engine: 'value', offline: 'switch', style: 'value', view: 'value', lang: 'value', region: 'value', theme: 'value', units: 'value', bilingual: 'switch', 'no-hud': 'switch', aspect: 'value', res: 'value' };
const RENDER_FLAGS = { res: 'value', aspect: 'value', fps: 'value', codec: 'value', profile: 'value', engine: 'value', offline: 'switch', style: 'value', theme: 'value', 'no-hud': 'switch', audio: 'value', 'no-audio': 'switch', out: 'value', hwaccel: 'value', crf: 'value', qa: 'switch' };

const exists = async (file) => Boolean(await stat(file).catch(() => null));
const isFile = async (file) => (await stat(file).catch(() => null))?.isFile() ?? false;
const readJson = async (file) => JSON.parse(await readFile(file, 'utf8'));
const readJsonIf = async (file) => readJson(file).catch(() => null);
const inside = (root, file) => {
  const rel = path.relative(root, file);
  return rel !== '' && rel !== '..' && !rel.startsWith(`..${path.sep}`) && !path.isAbsolute(rel);
};
const posix = (root, file) => path.relative(root, file).split(path.sep).join('/');
const slug = (text) => String(text ?? '').normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-+|-+$/g, '').slice(0, 60);

function parseArgs(args = [], allowed) {
  if (!Array.isArray(args) || args.some((word) => typeof word !== 'string')) throw new Error('args must be an array of strings.');
  const flags = {};
  for (let i = 0; i < args.length; i += 1) {
    const match = /^--([a-z-]+)(?:=(.*))?$/s.exec(args[i]);
    if (!match || !Object.hasOwn(allowed, match[1])) {
      throw new Error(`Unsupported argument "${args[i]}". Supported: ${Object.keys(allowed).map((name) => `--${name}`).join(' ')}`);
    }
    const [, name, inline] = match;
    if (allowed[name] === 'switch') flags[name] = true;
    else {
      const value = inline ?? args[++i];
      if (value === undefined || value === '' || value.startsWith('--')) throw new Error(`--${name} needs a value.`);
      flags[name] = value;
    }
  }
  return flags;
}

/** Key values to keep out of every line and file. `store` also asks the OS credential store (online engines). */
async function keySecrets(runtime, dirs, store = false) {
  const secrets = googleKeyNames.map((name) => process.env[name]);
  for (const dir of dirs) {
    const text = await readFile(path.join(dir, '.env'), 'utf8').catch(() => '');
    for (const match of text.matchAll(/^\s*GOOGLE_MAPS_(?:SERVER_)?API_KEY\s*=\s*["']?([^"'\r\n]+?)["']?\s*$/gm)) secrets.push(match[1]);
  }
  const file = path.join(runtime, 'scripts', 'lib', 'secrets.mjs');
  if (store && existsSync(file)) {
    const { readFromCredentialStore } = await import(pathToFileURL(file).href);
    for (const name of googleKeyNames) secrets.push(readFromCredentialStore(name));
  }
  return secrets.filter(Boolean);
}

/** Whether a key is configured and where, without keeping or showing its value. */
async function keySource(name, dirs) {
  if (process.env[name]) return 'env';
  let stored = false;
  if (process.platform === 'darwin') {
    // No -w: asks whether the item exists and never reads the password.
    stored = spawnSync('security', ['find-generic-password', '-s', 'travelmap', '-a', name], { stdio: 'ignore', timeout: 5000 }).status === 0;
  } else if (process.platform === 'win32') {
    stored = existsSync(path.join(process.env.APPDATA || '', 'travelmap', `${name}.dpapi`));
  } else {
    stored = spawnSync('secret-tool', ['lookup', 'service', 'travelmap', 'account', name], { stdio: 'ignore', timeout: 5000 }).status === 0;
  }
  if (stored) return 'keychain';
  for (const dir of dirs) {
    const text = await readFile(path.join(dir, '.env'), 'utf8').catch(() => '');
    if (new RegExp(`^\\s*${name}\\s*=\\s*["']?[^"'\\s]`, 'm').test(text)) return '.env';
  }
  return 'missing';
}

function projectRoot(input, context) {
  const root = input.projectDir ? path.resolve(context.cwd || process.cwd(), input.projectDir) : context.project;
  if (!root) throw new Error('No OpenFilm project here. Run inside a project, or pass --projectDir.');
  if (!existsSync(root)) throw new Error(`Project folder not found: ${root}`);
  return path.resolve(root);
}

/** `name`, `maps/name` or an absolute path directly inside <project>/maps; null for any other path. */
function mapFolder(project, dir) {
  const maps = path.join(project, 'maps');
  if (!/[\\/]/.test(dir) && dir !== '.' && dir !== '..') {
    const exact = path.join(maps, dir);
    if (!dir.startsWith('.') && existsSync(exact)) return exact;
    if (!slug(dir)) throw new Error(`"${dir}" is not a usable map name.`);
    return path.join(maps, slug(dir));
  }
  const full = path.resolve(project, dir);
  return path.dirname(full) === maps ? full : null;
}

async function listFiles(dir, base = dir) {
  const found = [];
  for (const entry of await readdir(dir, { withFileTypes: true }).catch(() => [])) {
    const file = path.join(dir, entry.name);
    if (entry.isDirectory()) found.push(...await listFiles(file, base));
    else found.push(posix(base, file));
  }
  return found;
}

/** Media in a folder that mapview did not make: hiding or overwriting it would lose the person's work. */
async function foreignMedia(dir) {
  const files = await listFiles(dir);
  const renders = new Set(files.filter((file) => file.endsWith('.render.json')).map((file) => file.slice(0, -'.render.json'.length)));
  return files.filter((file) => MEDIA.test(file) && !/^(city-icons|qa)\//.test(file) && file !== 'audio/sfx.wav' &&
    !(VIDEO.test(file) && renders.has(file.replace(VIDEO, ''))));
}

const usable = async (dir) => (await exists(path.join(dir, MARKER))) || (await foreignMedia(dir)).length === 0;

/** Mark one generated leaf folder (never maps/ itself) so that rough-cut ingest skips it. */
async function claim(dir) {
  if (!(await usable(dir))) {
    throw new Error(`${path.basename(dir)}/ holds media that is not a generated map. Choose another map name; nothing was changed.`);
  }
  await mkdir(dir, { recursive: true });
  await writeFile(path.join(dir, MARKER), 'Generated by the Trove OpenFilm plugin; rough-cut ingest skips this folder.\n', { flag: 'a' });
  return dir;
}

async function filmStage(project) {
  if (!(await isFile(path.join(project, 'film.html')))) return null;
  const { library } = await import('openfilm/plugin-command');
  return (await (await library('film')).readProjectFilm(project)).value?.stage ?? null;
}

async function prepareRuntime(context, say) {
  const dir = context.mapRuntimeDir || mapRuntimeDir;
  const ready = await ensureMapRuntime({ destDir: dir, say, signal: context.signal });
  if (!ready.ok) throw new Error(ready.lines.at(-1) || 'Map runtime setup failed.');
  return dir;
}

function engineOf(flags, record, route) {
  const style = flags.style ?? (flags.engine || flags.offline ? undefined : record?.style ?? (route?.mapStyle === 'cartoon' ? 'cartoon' : undefined));
  const engine = flags.offline || style === 'cartoon' && !flags.engine ? 'offline' : flags.engine ?? record?.engine ?? 'offline';
  if (!['offline', 'maplibre', 'google', 'auto'].includes(engine)) throw new Error(`Unknown engine "${engine}".`);
  // `auto` would pick Google whenever a key is saved; a billed, online service has to be named.
  if (engine === 'auto') throw new Error('Name the engine: offline, maplibre or google.');
  if (style === 'cartoon' && engine !== 'offline') throw new Error(`The cartoon map is drawn on this computer; leave out --engine ${engine}.`);
  const keep = engine === 'offline' && !['cartoon', '3d-terrain', 'classic-terrain', 'dark'].includes(style) ? undefined : style;
  return { engine, style: keep };
}

async function planMap(input, context, say) {
  const project = projectRoot(input, context);
  const flags = parseArgs(input.args, ROUTE_FLAGS);
  let dir = input.dir ? mapFolder(project, input.dir) : null;
  let source = flags.trip ? path.resolve(context.cwd || project, flags.trip) : null;
  if (flags.trip && !(await isFile(source))) source = path.resolve(project, flags.trip);
  if (input.dir && !dir) {
    const folder = path.resolve(project, input.dir);
    source ??= path.join(folder, 'trip.json');
    dir = path.join(project, 'maps', slug(path.basename(folder)) || 'trip');
  }
  source ??= dir && path.join(dir, 'trip.json');
  if (!source) throw new Error('Name the map (--dir NAME) or pass a trip file: --args \'["--trip","trip.json"]\'.');
  if (!(await isFile(source))) throw new Error(`Trip file not found: ${source}. Write trip.json first (stops and legs).`);

  const text = await readFile(source, 'utf8');
  let trip;
  try { trip = JSON.parse(text); } catch (error) { throw new Error(`trip.json is not valid JSON: ${error.message}`); }
  if (!dir) {
    if (path.dirname(path.dirname(source)) === path.join(project, 'maps')) dir = path.dirname(source);
    else {
      const name = slug(trip.title) || slug(path.basename(path.dirname(source))) || 'trip';
      dir = path.join(project, 'maps', name);
      for (let n = 2; await exists(dir); n += 1) dir = path.join(project, 'maps', `${name}-${n}`);
    }
  }
  const runtime = context.mapRuntimeDir || mapRuntimeDir;
  const { engine, style } = engineOf(flags, await readJsonIf(path.join(dir, RECORD)), trip.mapStyle === 'cartoon' ? trip : null);
  await prepareRuntime(context, say);
  const secrets = await keySecrets(runtime, [project, dir, path.dirname(source)], engine !== 'offline');
  if (secrets.some((secret) => text.includes(secret))) throw new Error('trip.json contains a Google Maps key. Remove it; keys are never written into map files.');
  await claim(dir);

  const tripFile = path.join(dir, 'trip.json');
  if (source !== tripFile) {
    await writeFile(tripFile, text);
    const icons = path.join(path.dirname(source), 'city-icons');
    if (existsSync(icons)) await cp(icons, path.join(dir, 'city-icons'), { recursive: true, force: false });
  }
  const args = ['--trip', tripFile, '--out', dir];
  if (engine === 'offline') args.push('--offline');
  else args.push('--engine', engine);
  if (style) args.push('--style', style);
  for (const name of ['view', 'lang', 'region', 'theme', 'units', 'aspect', 'res']) if (flags[name]) args.push(`--${name}`, flags[name]);
  for (const name of ['bilingual', 'no-hud']) if (flags[name]) args.push(`--${name}`);
  await runMapScript(runtime, 'route', args, { cwd: project, say, signal: context.signal, secrets });
  await writeFile(path.join(dir, RECORD), `${JSON.stringify({ engine, ...(style ? { style } : {}) }, null, 2)}\n`);

  const route = await readJson(path.join(dir, 'route.json'));
  const rel = posix(project, dir);
  const lines = [
    `Planned ${rel}/: ${route.legs?.length ?? 0} leg(s), ${route.duration} s, engine ${engine}${style ? ` (${style})` : ''}.`,
    engine === 'offline'
      ? 'Drawn on this computer. For maplibre or google, tell the person first: stop names and positions go to online services.'
      : `Stop names and positions were sent to online routing for ${engine}.`,
    `Render it: map render --dir ${path.basename(dir)}`,
  ];
  if (style === 'satellite') lines.push('Satellite imagery (EOxCloudless) is licensed for non-commercial use only.');
  return { ok: true, lines, data: { dir: rel, trip: `${rel}/trip.json`, route: `${rel}/route.json`, engine } };
}

async function plannedMaps(project) {
  const maps = path.join(project, 'maps');
  const found = [];
  for (const entry of await readdir(maps, { withFileTypes: true }).catch(() => [])) {
    if (entry.isDirectory() && await isFile(path.join(maps, entry.name, 'route.json'))) found.push(entry.name);
  }
  return found;
}

// The lines of trove-video-mapview's references/credits.md.
const SOUND_CREDITS = {
  plane: '"Airplane, Boeing, Flyby, Right to Left, A" by InspectorJ (www.jshaw.co.uk), CC BY 4.0, via Wikimedia Commons',
  car: '"SB-I-55-Stevenson@68MPH" by Illinois_Roadbuff, CC BY 4.0, via Wikimedia Commons',
  train: '"Northern Trains 323239" by TheFrog001, CC0 (optional)',
  ship: '"LS_34803-2_FR_ShipCruising" by kevp888, CC BY 4.0, via Freesound',
};

function creditLines(record, route, bundledSound) {
  const engine = record?.engine ?? '';
  const lines = [];
  if (engine.startsWith('google')) lines.push('Map: Google Maps. Keep the on-screen Google logo and attribution visible.');
  else if (engine.startsWith('maplibre')) {
    lines.push('Map data © OpenStreetMap contributors (openstreetmap.org/copyright). Map tiles: OpenFreeMap © OpenMapTiles.');
    if (record.style === 'satellite') lines.push('EOxCloudless https://cloudless.eox.at by EOX IT Services GmbH (Contains modified Copernicus Sentinel data 2024). CC BY-NC-SA 4.0: non-commercial use only.');
    else lines.push('Terrain: Terrain Tiles by Mapzen on AWS Open Data; sources: github.com/tilezen/joerd/blob/master/docs/attribution.md');
  } else if (record?.style === 'cartoon') lines.push('Map is an illustration, not to scale. Drawn by trove-video-mapview (MIT).');
  else lines.push('Map drawn offline by trove-video-mapview (MIT).');
  const legs = route?.legs ?? [];
  if (legs.some((leg) => ['osrm-drive', 'brouter-rail', 'nominatim', 'nominatim-airport'].includes(leg.routingSource))) {
    lines.push('Routing and geocoding data © OpenStreetMap contributors');
  }
  if (bundledSound) for (const leg of legs) if (SOUND_CREDITS[leg.mode]) lines.push(SOUND_CREDITS[leg.mode]);
  return [...new Set(lines)];
}

/** Add lines to CREDITS.txt, keeping what is there. */
async function addCredits(dir, lines) {
  const file = path.join(dir, 'CREDITS.txt');
  const old = (await readFile(file, 'utf8').catch(() => '')).split(/\r?\n/).filter(Boolean);
  await writeFile(file, `${[...new Set([...old, ...lines])].join('\n')}\n`);
}

/** The staging directory reserves the stem: .mov and .mp4 share a render record. */
async function reserveRender(dir, asked, ext) {
  for (let n = 1; ; n += 1) {
    const stem = n === 1 ? asked : `${asked}-${n}`;
    const stage = path.join(dir, `.partial-${stem}`);
    const video = path.join(dir, `${stem}${ext}`);
    const metadata = path.join(dir, `${stem}.render.json`);
    try {
      await mkdir(stage);
    } catch (error) {
      if (error.code === 'EEXIST') continue;
      throw error;
    }
    if (!(await exists(video)) && !(await exists(metadata))) return { stage, video, metadata };
    await rmdir(stage);
  }
}

// Publish complete files without replacing anything created while the renderer ran.
async function publishNew(source, target) {
  try {
    await link(source, target);
  } catch (error) {
    // External drives such as exFAT may not support hard links.
    if (!['EPERM', 'ENOSYS', 'ENOTSUP'].includes(error.code)) throw error;
    await copyFile(source, target, constants.COPYFILE_EXCL);
  }
}

async function renderMap(input, context, say) {
  const project = projectRoot(input, context);
  const flags = parseArgs(input.args, RENDER_FLAGS);
  let dir = input.dir ? mapFolder(project, input.dir) : null;
  if (input.dir && !dir) throw new Error(`Render takes a map in ${path.join(project, 'maps')}. Plan it there first.`);
  if (!dir) {
    const planned = await plannedMaps(project);
    if (planned.length !== 1) throw new Error(planned.length ? `Pass --dir with one of: ${planned.join(', ')}` : 'No planned map yet. Run map plan first.');
    dir = path.join(project, 'maps', planned[0]);
  }
  const rel = posix(project, dir);
  const route = await readJsonIf(path.join(dir, 'route.json'));
  if (!route) throw new Error(`${rel}/route.json is missing or unreadable. Run map plan first.`);
  const trip = await readJsonIf(path.join(dir, 'trip.json'));
  const { engine, style } = engineOf(flags, await readJsonIf(path.join(dir, RECORD)), route);
  const canvas = await filmStage(project);
  const resolution = flags.res ?? (canvas && Math.max(canvas.w, canvas.h) > 1920 ? '4k' : '1080p');
  const aspect = flags.aspect ?? (canvas && canvas.h > canvas.w && !trip?.aspect ? '9:16' : undefined);
  const codec = flags.codec ?? 'h264';
  const ext = codec === 'prores' ? '.mov' : '.mp4';
  const asked = flags.out ? path.basename(flags.out, path.extname(flags.out)) : 'out';
  if (flags.out && (flags.out !== path.basename(flags.out) || asked.startsWith('.'))) throw new Error('--out is a file name inside the map folder.');

  const runtime = context.mapRuntimeDir || mapRuntimeDir;
  await prepareRuntime(context, say);
  const secrets = await keySecrets(runtime, [project, dir], engine !== 'offline');
  await claim(dir);

  const shared = ['--engine', engine, ...(style ? ['--style', style] : []), '--res', resolution, '--codec', codec, ...(aspect ? ['--aspect', aspect] : [])];
  if (flags.theme) shared.push('--theme', flags.theme);
  if (flags['no-hud']) shared.push('--no-hud');
  const args = ['--dir', dir, ...shared, '--profile', flags.profile ?? 'high'];
  for (const flag of ['fps', 'hwaccel', 'crf']) if (flags[flag]) args.push(`--${flag}`, flags[flag]);
  if (flags['no-audio']) args.push('--no-audio');
  else if (flags.audio) args.push('--audio', path.resolve(context.cwd || project, flags.audio));
  const { stage, video, metadata } = await reserveRender(dir, asked, ext);
  const name = path.basename(video);
  const partial = path.join(stage, name);
  const partialRecord = path.join(stage, path.basename(metadata));
  let record;
  try {
    args.push('--out', partial);
    await runMapScript(runtime, 'render', args, { cwd: project, say, signal: context.signal, secrets });
    record = await readJson(partialRecord);
    if (record.video !== name) throw new Error(`Render record does not match ${name}.`);
    await publishNew(partialRecord, metadata);
    try {
      await publishNew(partial, video);
    } catch (error) {
      await rm(metadata, { force: true });
      throw error;
    }
  } finally {
    await rm(stage, { recursive: true, force: true });
  }
  await addCredits(dir, creditLines(record, route, !flags['no-audio'] && !flags.audio));

  const out = `${rel}/${name}`;
  const lines = [`Rendered ${out} (${record.engine}, ${record.size?.join('x')}, ${record.fps} fps${flags['no-audio'] ? ', silent' : ', with sound'}).`];
  if (!record.engine.startsWith(engine)) lines.push(`Asked for ${engine}, but ${record.engine} drew the map.`);
  if (record.style === 'satellite') lines.push('Satellite imagery (EOxCloudless) is licensed for non-commercial use only.');
  lines.push(`Credits: ${rel}/CREDITS.txt`, `Place it: map place --clip ${out}`);
  const data = { dir: rel, video: out, engine: record.engine, size: record.size, credits: `${rel}/CREDITS.txt` };
  if (flags.qa) {
    const qa = ['--dir', dir, '--video', video, ...shared, ...(flags['no-audio'] ? ['--no-audio'] : []), '--out', path.join(dir, 'qa')];
    try {
      await runMapScript(runtime, 'qa', qa, { cwd: project, say, signal: context.signal, secrets });
      lines.push(`QA passed. Look at ${rel}/qa/contact-sheet.png.`);
    } catch (error) {
      return { ok: false, lines: [...lines, `QA failed: ${error.message}. See ${rel}/qa/qa-report.json.`], data };
    }
  }
  return { ok: true, lines, data };
}

async function digest(file) {
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(file)) hash.update(chunk);
  return hash.digest('hex');
}

async function sameFile(a, b) {
  const [x, y] = await Promise.all([stat(a).catch(() => null), stat(b).catch(() => null)]);
  if (!x?.isFile() || !y?.isFile() || x.size !== y.size) return false;
  return (x.dev === y.dev && x.ino === y.ino) || (await digest(a)) === (await digest(b));
}

const srcFile = (project, src) => {
  if (/^[a-z][a-z0-9+.-]*:/i.test(src)) return null;
  try { return path.resolve(project, decodeURIComponent(src.split(/[?#]/)[0])); } catch { return path.resolve(project, src); }
};

/** The clip already showing this video (the same file or a byte-identical copy). */
async function placedClip(project, value, file) {
  for (const clip of value?.tracks.flatMap((track) => track.clips) ?? []) {
    const shown = VIDEO.test(clip.src) && srcFile(project, clip.src);
    if (shown && await sameFile(shown, file)) return clip;
  }
  return null;
}

async function videosIn(dir) {
  const videos = [];
  for (const entry of await readdir(dir, { withFileTypes: true }).catch(() => [])) {
    if (!entry.isFile() || entry.name.startsWith('.') || !VIDEO.test(entry.name)) continue;
    const file = path.join(dir, entry.name);
    videos.push({ file, time: (await stat(file)).mtimeMs });
  }
  return videos.sort((a, b) => b.time - a.time).map((video) => video.file);
}

/** The newest render of each map folder under `maps` that the film does not show yet. */
async function unplaced(project, maps, value) {
  const found = [];
  for (const entry of await readdir(maps, { withFileTypes: true }).catch(() => [])) {
    if (!entry.isDirectory() || entry.name.startsWith('.')) continue;
    const videos = await videosIn(path.join(maps, entry.name));
    let shown = false;
    for (const video of videos) shown ||= Boolean(await placedClip(project, value, video));
    if (videos.length && !shown) found.push(videos[0]);
  }
  return found;
}

async function sourceVideo(input, context, project, value) {
  const cwd = context.cwd || project;
  const job = input.job ? path.resolve(cwd, input.job) : null;
  if (input.clip) {
    for (const base of [cwd, project, job].filter(Boolean)) {
      const file = path.resolve(base, input.clip);
      if (VIDEO.test(file) && await isFile(file)) return file;
    }
    throw new Error(`Map video not found: ${input.clip}`);
  }
  if (input.dir) {
    const folder = mapFolder(project, input.dir) ?? path.resolve(cwd, input.dir);
    const [newest] = await videosIn(folder);
    if (!newest) throw new Error(`No rendered video in ${folder}.`);
    return newest;
  }
  if (job && !(await exists(path.join(job, 'maps')))) throw new Error(`No maps folder in the job ${job}.`);
  const found = await unplaced(project, path.join(job ?? project, 'maps'), value);
  if (found.length === 1) return found[0];
  const where = job ? 'the job' : 'the project';
  throw new Error(found.length
    ? `Several maps in ${where} are not in the film; pass --clip with one of:\n${found.join('\n')}`
    : `No rendered map in ${where} is waiting to be placed. Pass --clip or --dir.`);
}

/** A source outside <project>/maps is copied there, with its credits and nothing else from its folder. */
async function adoptVideo(project, source) {
  const maps = path.join(project, 'maps');
  if (inside(maps, source)) return source;
  const from = path.dirname(source);
  const ext = path.extname(source);
  const stem = path.basename(source, ext);
  const name = slug(path.basename(from) === 'maps' ? stem : path.basename(from)) || 'map';
  let dir = path.join(maps, name);
  for (let n = 2; !(await usable(dir)); n += 1) dir = path.join(maps, `${name}-${n}`);
  let target = path.join(dir, `${stem}${ext}`);
  for (let n = 2; await exists(target) && !(await sameFile(source, target)); n += 1) target = path.join(dir, `${stem}-${n}${ext}`);
  await claim(dir);
  if (!(await exists(target))) await copyFile(source, target, constants.COPYFILE_EXCL);

  const record = await readJsonIf(path.join(from, `${stem}.render.json`));
  if (record) await writeFile(`${target.slice(0, -ext.length)}.render.json`, `${JSON.stringify({ ...record, video: path.basename(target) }, null, 2)}\n`);
  const kept = (await readFile(path.join(from, 'CREDITS.txt'), 'utf8').catch(() => '')).split(/\r?\n/).filter(Boolean);
  const route = await readJsonIf(path.join(from, 'route.json'));
  const lines = kept.length ? kept : record ? creditLines(record, route, await exists(path.join(from, 'audio', 'sfx.wav'))) : [];
  if (lines.length) await addCredits(dir, lines);
  return target;
}

const lengthOf = (clip, durations) => {
  const span = clip.time ? clip.time[1] - clip.time[0] : durations.get(clip.src) ?? 0;
  return span / (clip.speed || 1);
};
const startOf = (clip) => clip.at ?? 0;
const free = (track, from, to, durations) =>
  track.clips.every((clip) => startOf(clip) >= to - EPS || startOf(clip) + lengthOf(clip, durations) <= from + EPS);

/** The track that carries the programme: the one with Trove scenes, else the most video and stills. */
function mainTrack(value, clipKind, durations) {
  let best = -1;
  let score = 0;
  value.tracks.forEach((track, index) => {
    const pictures = track.clips.filter((clip) => ['video', 'still'].includes(clipKind(clip.src)));
    const seconds = pictures.reduce((sum, clip) => sum + lengthOf(clip, durations), 0) +
      (pictures.some((clip) => clip.attrs?.['data-trove-scene'] !== undefined) ? 1e9 : 0);
    if (seconds > score) [best, score] = [index, seconds];
  });
  return best;
}

async function placeMap(input, context) {
  const project = projectRoot(input, context);
  const modes = [input.at !== undefined && '--at', input.beforeScene !== undefined && '--beforeScene', input.end && '--end'].filter(Boolean);
  if (modes.length > 1) throw new Error(`Choose one of ${modes.join(', ')}.`);
  if (input.at !== undefined && !(Number.isFinite(input.at) && input.at >= 0)) throw new Error('--at is seconds from 0.');
  const volume = input.volume ?? 1;
  if (!(Number.isFinite(volume) && volume >= 0)) throw new Error('volume has to be 0 or more.');

  // film.mediaFacts runs ffprobe from PATH.
  const env = mapEnv();
  const pathKey = Object.keys(env).find((key) => key.toUpperCase() === 'PATH');
  process.env[pathKey] = env[pathKey];
  const { library } = await import('openfilm/plugin-command');
  const film = await library('film');
  const before = (await isFile(path.join(project, 'film.html'))) ? await film.readProjectFilm(project) : null;
  if (before && !before.value && before.text.trim()) throw new Error(`film.html does not read: ${before.problems.join(' ')}`);

  const source = await sourceVideo(input, context, project, before?.value);
  const shown = await placedClip(project, before?.value, source);
  if (shown) {
    return { ok: true, lines: [`Already in the film: film.html#${shown.id}. Move or remove it in Cut.`], data: { id: shown.id, src: shown.src, placed: false } };
  }
  const facts = await film.mediaFacts(source);
  const duration = Math.floor((facts?.duration ?? 0) * 1000 + 1e-6) / 1000;
  if (!(duration > 0)) throw new Error(`Cannot read the length of ${source}. Is it a finished video, and is ffprobe available?`);
  // Lengths of clips that say no `time`, read before the (synchronous) edit.
  const durations = new Map();
  for (const clip of before?.value?.tracks.flatMap((track) => track.clips) ?? []) {
    const file = !clip.time && srcFile(project, clip.src);
    if (file) durations.set(clip.src, (await film.mediaFacts(file))?.duration ?? 0);
  }

  const video = await adoptVideo(project, source);
  const src = posix(project, video);
  const name = posix(path.join(project, 'maps'), path.dirname(video)) || path.basename(video, path.extname(video));
  const title = (await readJsonIf(path.join(path.dirname(video), 'route.json')))?.title;

  let placed;
  const done = await film.changeProjectFilm(project, (value) => {
    const ids = new Set(value.tracks.flatMap((track) => track.clips.map((clip) => clip.id)));
    const base = `map-${name.replace(/[^A-Za-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '') || 'clip'}`;
    let id = base;
    for (let n = 2; ids.has(id); n += 1) id = `${base}-${n}`;
    if (!value.tracks.length && facts.w && facts.h) value.stage = { w: facts.w, h: facts.h };

    const index = mainTrack(value, film.clipKind, durations);
    const main = value.tracks[index];
    const writable = main && !main.locked && !main.hidden && !main.muted;
    const end = main ? Math.ceil(main.clips.reduce((max, clip) => Math.max(max, startOf(clip) + lengthOf(clip, durations)), 0) * 1000 - 1e-6) / 1000 : 0;
    const notes = [];
    let at = input.at !== undefined ? Math.round(input.at * 1000) / 1000 : end;

    if (input.beforeScene !== undefined) {
      const scene = main?.clips.filter((clip) => clip.attrs?.['data-trove-scene'] === String(input.beforeScene)) ?? [];
      if (!scene.length) {
        const known = [...new Set((main?.clips ?? []).map((clip) => clip.attrs?.['data-trove-scene']).filter((s) => s !== undefined))];
        throw new Error(`No scene "${input.beforeScene}" on the main track.${known.length ? ` Scenes: ${known.join(', ')}` : ''}`);
      }
      if (!writable) throw new Error('The main track is locked, hidden or muted; unlock it in Cut, or place the map with --at.');
      at = Math.min(...scene.map(startOf));
      if (main.clips.some((clip) => startOf(clip) < at - EPS && startOf(clip) + lengthOf(clip, durations) > at + EPS)) {
        throw new Error(`A clip runs across the start of scene "${input.beforeScene}"; place the map with --at.`);
      }
      const later = (clip) => startOf(clip) >= at - EPS;
      // A dissolve head overlaps the outgoing picture. Moving just the main piece
      // splits the shot, and moving both would put the head over the map.
      const linked = new Map();
      for (const track of value.tracks) for (const clip of track.clips) {
        const group = clip.attrs?.['data-link'];
        if (!group) continue;
        if (linked.has(group) && linked.get(group) !== later(clip)) {
          throw new Error(`Inserting here would separate linked clips in "${group}"; place the map with --at instead.`);
        }
        linked.set(group, later(clip));
      }
      if (value.tracks.some((track) => track.locked && track.clips.some(later))) {
        throw new Error('A locked track has clips after that scene start; unlock it in Cut first.');
      }
      let moved = 0;
      for (const track of value.tracks) for (const clip of track.clips) if (later(clip)) {
        clip.at = Math.round((startOf(clip) + duration) * 1e6) / 1e6;
        moved += 1;
      }
      notes.push(`Moved ${moved} later clip(s) by ${duration} s to make room.`);
      if (value.tracks.some((track) => track.captions)) notes.push('The caption file keeps its own times: check captions after this point.');
    }

    const clip = {
      src, id, ...(at ? { at } : {}), time: [0, duration], volume,
      attrs: { 'data-map': name, ...(title ? { title: String(title) } : {}) },
    };
    if (writable && free(main, at, at + duration, durations)) {
      main.clips.push(clip);
      main.clips.sort((a, b) => startOf(a) - startOf(b));
    } else if (main) {
      value.tracks.unshift({ clips: [clip] });
      notes.push('It is on a new top track, over the footage there.');
    } else {
      value.tracks.push({ clips: [clip] });
    }
    const { doc, problems } = film.readFilm(value);
    if (!doc) throw new Error(problems.join(' '));
    placed = { id, at, notes };
    return { value };
  });
  if (!done) throw new Error('film.html was not changed.');
  const link = `film.html#${placed.id}`;
  return {
    ok: true,
    lines: [`Placed ${src} (${duration} s${facts.audio ? ', with sound' : ', silent'}) at ${placed.at} s: ${link}`, ...placed.notes],
    data: { id: placed.id, src, at: placed.at, duration, link, placed: true },
  };
}

async function mapStatus(input, context) {
  const runtime = context.mapRuntimeDir || mapRuntimeDir;
  const project = input.projectDir ? path.resolve(context.cwd || process.cwd(), input.projectDir) : context.project;
  const dirs = [input.dir && project && mapFolder(project, input.dir), project, context.cwd].filter(Boolean);
  const [installed, tools, browser] = await Promise.all([mapRuntimeStatus(runtime), ffmpegStatus(), mapBrowser(runtime)]);
  const keys = {};
  for (const name of googleKeyNames) keys[name] = await keySource(name, dirs);
  const lines = [
    `Map runtime: ${installed.installed ? 'installed' : 'not installed (plan and render install it)'}; dependencies ${installed.dependenciesReady ? 'ready' : 'missing'}.`,
    `ffmpeg: ${tools.ffmpeg ? 'found' : 'missing'}; ffprobe: ${tools.ffprobe ? 'found' : 'missing'}.`,
    `Browser: ${browser.path ? `${browser.source} (${browser.path})` : browser.source === 'unchecked' ? 'checked once the map runtime is installed' : 'none found; install Google Chrome or set CHROME_PATH'}.`,
    ...googleKeyNames.map((name) => `${name}: ${keys[name] === 'missing' ? 'missing' : `configured (${keys[name]})`}.`),
    'Engines: offline needs no key or network for the map; maplibre and google are online.',
  ];
  return {
    ok: true,
    lines,
    data: {
      runtime: { dir: runtime, ...installed }, ...tools, browser,
      google: Object.fromEntries(googleKeyNames.map((name) => [name, { configured: keys[name] !== 'missing', source: keys[name] }])),
    },
  };
}

export async function mapAction(input = {}, context = {}) {
  const mode = input.mode ?? 'status';
  const say = (line) => context.say?.(line);
  try {
    const actions = { status: mapStatus, plan: planMap, render: renderMap, place: placeMap };
    if (!Object.hasOwn(actions, mode)) return { ok: false, usage: true, lines: [`Unknown map mode "${mode}": status, plan, render or place.`] };
    return await actions[mode](input, context, say);
  } catch (error) {
    const secrets = googleKeyNames.map((name) => process.env[name]);
    return { ok: false, lines: [redact(`map ${mode}: ${error?.message ?? error}`, secrets)] };
  }
}
