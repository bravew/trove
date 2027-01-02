/**
 * The OpenFilm `map` action and its runtime installer. Run with OpenFilm's
 * resolver: `node --import <openfilm>/packages/openfilm/src/kernel-names.mjs --test openfilm/checks/*.check.mjs`.
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { copyFile, mkdir, mkdtemp, readdir, readFile, realpath, rm, symlink, writeFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { after, before, test } from 'node:test';
import { library } from 'openfilm/plugin-command';

import { mapAction } from '../autocut/map-run.mjs';
import { mapEnv } from '../autocut/map-runner.mjs';
import { ensureMapRuntime, MAP_RUNTIME_REF } from '../autocut/runtime-fetch.mjs';

const KEY = 'dummy-secret-test-key';
const saved = { ...process.env };
let scratch;
let fixture;
let footage;
let film;

before(async () => {
  scratch = await realpath(await mkdtemp(path.join(tmpdir(), 'openfilm-map-test-')));
  process.env.TROVE_AUTOCUT_CACHE_DIR = path.join(scratch, 'cache');
  delete process.env.TROVE_ROOT;
  delete process.env.TROVE_OPENFILM_REF;
  delete process.env.GOOGLE_MAPS_API_KEY;
  delete process.env.GOOGLE_MAPS_SERVER_API_KEY;
  fixture = path.join(scratch, 'fixture.mp4');
  footage = path.join(scratch, 'footage.mp4');
  for (const [file, picture] of [[fixture, 'testsrc2'], [footage, 'testsrc']]) {
    execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-f', 'lavfi', '-i', `${picture}=size=320x180:rate=30:duration=2`,
      '-f', 'lavfi', '-i', 'sine=frequency=440:duration=2', '-c:v', 'libx264', '-preset', 'ultrafast',
      '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', file], { env: mapEnv() });
  }
  film = await library('film');
});

after(async () => {
  for (const name of Object.keys(process.env)) if (!(name in saved)) delete process.env[name];
  Object.assign(process.env, saved);
  await rm(scratch, { recursive: true, force: true });
});

const temp = (prefix) => mkdtemp(path.join(scratch, `${prefix}-`));
const json = async (file) => JSON.parse(await readFile(file, 'utf8'));

async function put(file, content = '') {
  await mkdir(path.dirname(file), { recursive: true });
  await writeFile(file, content);
}

async function video(file) {
  await mkdir(path.dirname(file), { recursive: true });
  await copyFile(fixture, file);
  return file;
}

async function walk(dir, base = dir) {
  const found = [];
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    const file = path.join(dir, entry.name);
    if (entry.isDirectory()) found.push(...await walk(file, base));
    else found.push(path.relative(base, file).split(path.sep).join('/'));
  }
  return found.sort();
}

// Stand-ins for mapview's scripts: they record their arguments and write what
// the real ones write, so no browser is needed.
const FAKE = {
  route: `
    const out = argv[argv.indexOf('--out') + 1];
    const trip = JSON.parse(readFileSync(argv[argv.indexOf('--trip') + 1], 'utf8'));
    console.log('key in use: ' + process.env.GOOGLE_MAPS_API_KEY);
    console.log('GET https://maps.example/api?key=' + process.env.GOOGLE_MAPS_API_KEY);
    writeFileSync(path.join(out, 'route.json'), JSON.stringify({ title: trip.title, duration: 4, legs: [{ mode: 'train', routingSource: 'offline' }] }));
    writeFileSync(path.join(out, 'index.html'), '<title>map</title>');`,
  render: `
    const out = argv[argv.indexOf('--out') + 1];
    const engine = argv[argv.indexOf('--engine') + 1];
    console.error('rendering with ' + process.env.GOOGLE_MAPS_API_KEY);
    writeFileSync(out, 'render ' + argv.join(' '));
    writeFileSync(out.replace(/\\.[a-z0-9]+$/, '.render.json'), JSON.stringify({ video: path.basename(out), engine: engine + '-cartoon', style: 'cartoon', size: [1920, 1080], fps: 30 }));`,
  qa: `console.log('qa ' + process.env.GOOGLE_MAPS_API_KEY);`,
};

async function fakeRuntime() {
  const dir = await temp('runtime');
  for (const [name, body] of Object.entries(FAKE)) {
    await put(path.join(dir, 'scripts', `${name}.mjs`), `
      import { appendFileSync, readFileSync, writeFileSync } from 'node:fs';
      import path from 'node:path';
      const argv = process.argv.slice(2);
      appendFileSync(${JSON.stringify(path.join(dir, 'calls.jsonl'))}, JSON.stringify({ script: '${name}', argv }) + '\\n');
      ${body}
    `);
  }
  await mkdir(path.join(dir, 'assets', 'templates'), { recursive: true });
  for (const dep of ['playwright-core', 'three']) await put(path.join(dir, 'scripts', 'node_modules', dep, 'package.json'), '{}');
  await put(path.join(dir, 'scripts', 'node_modules', '.trove-npm-complete'));
  return dir;
}

const calls = async (runtime) => (await readFile(path.join(runtime, 'calls.jsonl'), 'utf8')).trim().split('\n').map((line) => JSON.parse(line));
const flag = (argv, name) => argv[argv.indexOf(name) + 1];
const trip = (extra = {}) => JSON.stringify({ title: 'Beijing to Xian', mapStyle: 'cartoon', stops: [], legs: [], ...extra });

async function projectWithTrip(text = trip()) {
  const project = await temp('project');
  await put(path.join(project, 'trip.json'), text);
  return { project, context: { project, cwd: project, mapRuntimeDir: await fakeRuntime() } };
}

async function filmValue(project) {
  const read = await film.readProjectFilm(project);
  assert.ok(read.value, read.problems?.join(' '));
  return read.value;
}

/** No two clips on one track may share time. */
function assertNoOverlap(value) {
  for (const track of value.tracks) {
    const spans = track.clips.map((clip) => [clip.at ?? 0, (clip.at ?? 0) + clip.time[1] - clip.time[0]]).sort((a, b) => a[0] - b[0]);
    for (let i = 1; i < spans.length; i += 1) assert.ok(spans[i][0] >= spans[i - 1][1] - 0.001, `overlap ${JSON.stringify(spans)}`);
  }
}

/** A project whose main track holds two scenes, 0-2 s and 2-4 s. */
async function cutProject() {
  const project = await temp('cut');
  for (const name of ['a', 'b']) await copyFile(footage, path.join(project, `${name}.mp4`));
  await film.changeProjectFilm(project, (value) => {
    value.stage = { w: 320, h: 180 };
    value.tracks.push({ clips: ['a', 'b'].map((id, i) => ({ id, src: `${id}.mp4`, ...(i ? { at: 2 } : {}), time: [0, 2], attrs: { 'data-trove-scene': `sc00${i + 1}` } })) });
    return { value };
  });
  await video(path.join(project, 'maps', 'trip', 'out.mp4'));
  return { project, context: { project, cwd: project } };
}

const spot = (value, id) => {
  const track = value.tracks.findIndex((t) => t.clips.some((c) => c.id === id));
  return { track, at: value.tracks[track].clips.find((c) => c.id === id).at ?? 0 };
};

test('status says where a key comes from and never what it is', async (t) => {
  process.env.GOOGLE_MAPS_API_KEY = KEY;
  t.after(() => delete process.env.GOOGLE_MAPS_API_KEY);
  const { context } = await projectWithTrip();

  const result = await mapAction({ mode: 'status' }, context);

  assert.equal(result.ok, true);
  assert.deepEqual(result.data.google.GOOGLE_MAPS_API_KEY, { configured: true, source: 'env' });
  assert.equal(result.data.runtime.installed, true);
  assert.equal(result.data.runtime.dependenciesReady, true);
  assert.equal(result.data.ffmpeg, true);
  assert.ok(!JSON.stringify(result).includes(KEY));
});

test('plan writes into maps/<title>/ and defaults to the offline engine', async () => {
  const { project, context } = await projectWithTrip();

  const result = await mapAction({ mode: 'plan', args: ['--trip', 'trip.json'] }, context);

  assert.equal(result.ok, true, result.lines.join('\n'));
  assert.deepEqual(result.data, { dir: 'maps/beijing-to-xian', trip: 'maps/beijing-to-xian/trip.json', route: 'maps/beijing-to-xian/route.json', engine: 'offline' });
  const [{ script, argv }] = await calls(context.mapRuntimeDir);
  const dir = path.join(project, 'maps', 'beijing-to-xian');
  assert.equal(script, 'route');
  assert.deepEqual(argv, ['--trip', path.join(dir, 'trip.json'), '--out', dir, '--offline', '--style', 'cartoon']);
  assert.ok(existsSync(path.join(dir, '.trove-openfilm-output')));
  assert.ok(!existsSync(path.join(project, 'maps', '.trove-openfilm-output')), 'maps/ itself is never hidden from ingest');
});

test('plan passes an online engine only when it is named, and rejects unknown arguments', async () => {
  const { context } = await projectWithTrip(trip({ mapStyle: undefined }));

  const online = await mapAction({ mode: 'plan', args: ['--trip', 'trip.json', '--engine', 'maplibre', '--lang=zh'] }, context);
  assert.equal(online.ok, true, online.lines.join('\n'));
  const { argv } = (await calls(context.mapRuntimeDir))[0];
  assert.equal(flag(argv, '--engine'), 'maplibre');
  assert.equal(flag(argv, '--lang'), 'zh');

  for (const args of [['--out', '/tmp/elsewhere'], ['--engine', 'auto'], ['--style', 'cartoon', '--engine', 'google'], ['--trip']]) {
    const refused = await mapAction({ mode: 'plan', args: ['--trip', 'trip.json', ...args] }, context);
    assert.equal(refused.ok, false, args.join(' '));
  }
  assert.equal((await calls(context.mapRuntimeDir)).length, 1);
});

test('render keeps the planned engine, never overwrites a render, and runs QA on request', async () => {
  const { project, context } = await projectWithTrip();
  await mapAction({ mode: 'plan', args: ['--trip', 'trip.json'] }, context);

  const first = await mapAction({ mode: 'render', args: ['--res', '1080p', '--qa'] }, context);
  const second = await mapAction({ mode: 'render', dir: 'beijing-to-xian' }, context);

  assert.equal(first.ok, true, first.lines.join('\n'));
  assert.equal(first.data.video, 'maps/beijing-to-xian/out.mp4');
  assert.equal(second.data.video, 'maps/beijing-to-xian/out-2.mp4');
  const [, render, qa] = await calls(context.mapRuntimeDir);
  assert.equal(render.script, 'render');
  assert.equal(flag(render.argv, '--engine'), 'offline');
  assert.equal(flag(render.argv, '--style'), 'cartoon');
  assert.equal(flag(render.argv, '--res'), '1080p');
  assert.equal(flag(render.argv, '--codec'), 'h264');
  assert.ok(!render.argv.includes('--no-audio'), 'the map keeps its sound effects');
  assert.equal(qa.script, 'qa');
  assert.equal(flag(qa.argv, '--video'), path.join(project, 'maps', 'beijing-to-xian', 'out.mp4'));
  const dir = path.join(project, 'maps', 'beijing-to-xian');
  assert.equal((await json(path.join(dir, 'out-2.render.json'))).video, 'out-2.mp4');
  assert.match(await readFile(path.join(dir, 'CREDITS.txt'), 'utf8'), /illustration, not to scale/);
  assert.deepEqual((await readdir(dir)).filter((name) => name.startsWith('.partial')), []);
});

test('concurrent renders reserve distinct videos and records, even across codecs', async () => {
  const { project, context } = await projectWithTrip();
  await mapAction({ mode: 'plan', args: ['--trip', 'trip.json'] }, context);
  const results = await Promise.all(['h264', 'h264', 'prores'].map((codec) =>
    mapAction({ mode: 'render', args: ['--codec', codec] }, context)));
  const records = new Set();
  for (const [i, result] of results.entries()) {
    assert.equal(result.ok, true, result.lines.join('\n'));
    const file = path.join(project, result.data.video);
    const record = file.replace(/\.(mov|mp4)$/, '.render.json');
    records.add(record);
    assert.equal((await json(record)).video, path.basename(file));
    assert.match(await readFile(file, 'utf8'), i === 2 ? /--codec prores/ : /--codec h264/);
  }
  assert.equal(records.size, results.length);
});

test('render refuses a video created during rendering and releases its reservation', async () => {
  const { project, context } = await projectWithTrip();
  await mapAction({ mode: 'plan', args: ['--trip', 'trip.json'] }, context);
  const dir = path.join(project, 'maps', 'beijing-to-xian');
  const render = path.join(context.mapRuntimeDir, 'scripts', 'render.mjs');
  const script = await readFile(render, 'utf8');
  await writeFile(render, script + `\nwriteFileSync(path.join(argv[argv.indexOf('--dir') + 1], 'out.mp4'), 'other video');`);
  const result = await mapAction({ mode: 'render' }, context);
  assert.equal(result.ok, false);
  assert.equal(await readFile(path.join(dir, 'out.mp4'), 'utf8'), 'other video');
  assert.ok(!existsSync(path.join(dir, 'out.render.json')));
  await rm(path.join(dir, 'out.mp4'));
  await writeFile(render, script);
  const retry = await mapAction({ mode: 'render' }, context);
  assert.equal(retry.data.video, 'maps/beijing-to-xian/out.mp4');
});

test('plan and render refuse a map folder that holds the person’s own media', async () => {
  const { project, context } = await projectWithTrip();
  const mine = path.join(project, 'maps', 'holiday');
  await video(path.join(mine, 'IMG_0001.mp4'));
  await put(path.join(mine, 'trip.json'), trip());
  await put(path.join(mine, 'route.json'), '{"legs":[]}');

  for (const mode of ['plan', 'render']) {
    const result = await mapAction({ mode, dir: 'holiday' }, context);
    assert.equal(result.ok, false);
    assert.match(result.lines.join(' '), /not a generated map/);
  }
  assert.ok(!existsSync(path.join(mine, '.trove-openfilm-output')));
});

test('a Google key never reaches a project file, the film or a reply', async (t) => {
  process.env.GOOGLE_MAPS_API_KEY = KEY;
  t.after(() => delete process.env.GOOGLE_MAPS_API_KEY);
  const { project, context } = await projectWithTrip();
  const said = [];
  context.say = (line) => said.push(line);

  const results = [];
  results.push(await mapAction({ mode: 'status' }, context));
  results.push(await mapAction({ mode: 'plan', args: ['--trip', 'trip.json'] }, context));
  results.push(await mapAction({ mode: 'render', args: ['--qa'] }, context));
  // The fake render is not a video; stand a real one in before placing it.
  await video(path.join(project, 'maps', 'beijing-to-xian', 'out.mp4'));
  results.push(await mapAction({ mode: 'place', clip: 'maps/beijing-to-xian/out.mp4' }, context));

  assert.deepEqual(results.map((result) => result.ok), [true, true, true, true], JSON.stringify(results));
  assert.ok(said.some((line) => line.includes('[redacted]')), 'the scripts did print the key');
  assert.ok(!said.join('\n').includes(KEY));
  assert.ok(!JSON.stringify(results).includes(KEY));
  const files = await walk(project);
  assert.ok(files.includes('film.html'));
  for (const file of files) assert.ok(!(await readFile(path.join(project, file))).includes(KEY), file);

  await put(path.join(project, 'leaky.json'), trip({ note: KEY }));
  const refused = await mapAction({ mode: 'plan', args: ['--trip', 'leaky.json'] }, context);
  assert.equal(refused.ok, false);
  assert.ok(!refused.lines.join(' ').includes(KEY));
});

test('place starts a film from a rendered map and does not place it twice', async () => {
  const project = await temp('empty');
  await video(path.join(project, 'maps', 'trip', 'out.mp4'));
  const context = { project, cwd: project };

  const result = await mapAction({ mode: 'place', dir: 'trip' }, context);

  assert.equal(result.ok, true, result.lines.join('\n'));
  assert.ok(result.lines.join('\n').includes('film.html#map-trip'));
  const value = await filmValue(project);
  assert.deepEqual(value.stage, { w: 320, h: 180 });
  assert.ok(film.readFilm(value).doc);
  const [clip] = value.tracks[0].clips;
  assert.equal(clip.id, 'map-trip');
  assert.ok(clip.src.startsWith('maps/trip/out.mp4'));
  assert.equal(clip.attrs['data-map'], 'trip');

  const again = await mapAction({ mode: 'place', clip: 'maps/trip/out.mp4' }, context);
  assert.equal(again.data.placed, false);
  assert.equal((await filmValue(project)).tracks.flatMap((track) => track.clips).length, 1);
});

test('place appends to the end of the main track by default', async () => {
  const { project, context } = await cutProject();

  const result = await mapAction({ mode: 'place', clip: 'maps/trip/out.mp4' }, context);

  assert.equal(result.ok, true, result.lines.join('\n'));
  const value = await filmValue(project);
  assert.deepEqual(spot(value, 'map-trip'), { track: 0, at: 4 });
  assert.equal(value.tracks.length, 1);
  assertNoOverlap(value);
});

test('place --at over footage uses a new track and moves nothing', async () => {
  const { project, context } = await cutProject();

  const result = await mapAction({ mode: 'place', clip: 'maps/trip/out.mp4', at: 1 }, context);

  assert.equal(result.ok, true, result.lines.join('\n'));
  const value = await filmValue(project);
  assert.deepEqual(spot(value, 'map-trip'), { track: 0, at: 1 });
  assert.equal(value.tracks.length, 2);
  assert.deepEqual([spot(value, 'a').at, spot(value, 'b').at], [0, 2]);
  assertNoOverlap(value);
});

test('place --beforeScene makes room and shifts what follows', async () => {
  const { project, context } = await cutProject();

  const result = await mapAction({ mode: 'place', clip: 'maps/trip/out.mp4', beforeScene: 'sc002' }, context);

  assert.equal(result.ok, true, result.lines.join('\n'));
  const value = await filmValue(project);
  assert.deepEqual([spot(value, 'a'), spot(value, 'map-trip'), spot(value, 'b')], [{ track: 0, at: 0 }, { track: 0, at: 2 }, { track: 0, at: 4 }]);
  assertNoOverlap(value);

  await video(path.join(project, 'maps', 'back', 'out.mp4'));
  await writeFile(path.join(project, 'maps', 'back', 'out.mp4'), 'x', { flag: 'a' });
  const unknown = await mapAction({ mode: 'place', clip: 'maps/back/out.mp4', beforeScene: 'sc009' }, context);
  assert.equal(unknown.ok, false);
  assert.match(unknown.lines.join(' '), /No scene "sc009" on the main track\. Scenes: sc001, sc002/);
});

test('place --beforeScene refuses to separate a dissolve head from its main clip', async () => {
  const { project, context } = await cutProject();
  await film.changeProjectFilm(project, (value) => {
    const incoming = value.tracks[0].clips[1];
    incoming.attrs = { ...incoming.attrs, 'data-trove': 'b', 'data-link': 'b' };
    incoming.time = [0.5, 2];
    value.tracks.unshift({ clips: [{ ...incoming, id: 'b-h', at: 1.5, time: [0, 0.5] }] });
    return { value };
  });
  const before = await filmValue(project);
  const result = await mapAction({ mode: 'place', clip: 'maps/trip/out.mp4', beforeScene: 'sc002' }, context);
  assert.equal(result.ok, false);
  assert.match(result.lines.join(' '), /linked/);
  assert.deepEqual(await filmValue(project), before);
});

test('place copies a job map into the project with its credits and nothing private', async () => {
  const job = await temp('job');
  const from = path.join(job, 'maps', 'p001-p002-car');
  await video(path.join(from, 'map.mp4'));
  await put(path.join(from, 'CREDITS.txt'), 'Map data credit line\n');
  await put(path.join(from, '.env'), `GOOGLE_MAPS_API_KEY=${KEY}\n`);
  await put(path.join(from, 'route.json'), '{"title":"A to B","legs":[]}');
  const before = await walk(job);
  const project = await temp('project');
  await video(path.join(project, 'maps', 'source-footage.mp4'));
  const context = { project, cwd: project };

  const result = await mapAction({ mode: 'place', job }, context);

  assert.equal(result.ok, true, result.lines.join('\n'));
  assert.equal(result.data.src.split('#')[0], 'maps/p001-p002-car/map.mp4');
  assert.deepEqual(await walk(path.join(project, 'maps', 'p001-p002-car')), ['.trove-openfilm-output', 'CREDITS.txt', 'map.mp4']);
  assert.equal(await readFile(path.join(project, 'maps', 'p001-p002-car', 'CREDITS.txt'), 'utf8'), 'Map data credit line\n');
  assert.ok(!existsSync(path.join(project, 'maps', '.trove-openfilm-output')));
  assert.deepEqual(await walk(job), before);
});

test('place never writes over the person’s media that has the same name', async () => {
  const outside = await temp('render');
  await video(path.join(outside, 'trip', 'out.mp4'));
  const project = await temp('project');
  await put(path.join(project, 'maps', 'trip', 'out.mp4'), 'their own file');
  const context = { project, cwd: project };

  const result = await mapAction({ mode: 'place', clip: path.join(outside, 'trip', 'out.mp4') }, context);

  assert.equal(result.ok, true, result.lines.join('\n'));
  assert.equal(result.data.src.split('#')[0], 'maps/trip-2/out.mp4');
  assert.equal(await readFile(path.join(project, 'maps', 'trip', 'out.mp4'), 'utf8'), 'their own file');
  assert.ok(!existsSync(path.join(project, 'maps', 'trip', '.trove-openfilm-output')));
});

test('a bad request is a reply, not a crash', async () => {
  const project = await temp('project');
  const context = { project, cwd: project };
  for (const input of [{ mode: 'fly' }, { mode: 'place' }, { mode: 'place', clip: 'no.mp4' }, { mode: 'render' },
    { mode: 'place', clip: 'no.mp4', at: 1, end: true }, { mode: 'plan' }]) {
    const result = await mapAction(input, context);
    assert.equal(result.ok, false, JSON.stringify(input));
    assert.ok(result.lines.length);
  }
  assert.ok(!existsSync(path.join(project, 'film.html')));
});

const noNetwork = () => { throw new Error('no network expected'); };

/** An execImpl that stands for `npm ci`. */
function fakeNpm(runs) {
  return async (command, args, options) => {
    runs.push({ command, args, env: options.env });
    const scripts = args[args.indexOf('--prefix') + 1];
    for (const dep of ['playwright-core', 'three']) await put(path.join(scripts, 'node_modules', dep, 'package.json'), '{}');
  };
}

test('retry repairs an interrupted npm install even if both manifests exist', async () => {
  const destDir = await fakeRuntime();
  const modules = path.join(destDir, 'scripts', 'node_modules');
  await rm(modules, { recursive: true });
  const runs = [];
  const failed = await ensureMapRuntime({ destDir, fetchImpl: noNetwork, execImpl: async (...args) => {
    await fakeNpm(runs)(...args);
    return { status: 1 };
  } });
  assert.equal(failed.ok, false);
  const retry = await ensureMapRuntime({ destDir, fetchImpl: noNetwork, execImpl: fakeNpm(runs) });
  assert.equal(retry.ok, true);
  assert.equal(runs.length, 2);
  assert.equal((await ensureMapRuntime({ destDir, fetchImpl: noNetwork, execImpl: noNetwork })).ok, true);
});

test('a bundled runtime needs no download, and no npm once installed', async () => {
  const destDir = await fakeRuntime();

  const result = await ensureMapRuntime({ destDir, fetchImpl: noNetwork, execImpl: noNetwork });

  assert.deepEqual([result.ok, result.source, result.dir], [true, 'bundled', destDir]);
});

test('a bundled runtime without dependencies runs npm ci with the cache outside the plugin and no key', async (t) => {
  process.env.GOOGLE_MAPS_API_KEY = KEY;
  t.after(() => delete process.env.GOOGLE_MAPS_API_KEY);
  const destDir = await fakeRuntime();
  await rm(path.join(destDir, 'scripts', 'node_modules'), { recursive: true });
  const linked = path.join(await temp('link'), 'runtime');
  await symlink(destDir, linked, 'junction');
  const runs = [];

  const result = await ensureMapRuntime({ destDir: linked, fetchImpl: noNetwork, execImpl: fakeNpm(runs) });

  assert.equal(result.ok, true, result.lines.join('\n'));
  assert.equal(runs.length, 1);
  assert.equal(runs[0].command, 'npm');
  assert.deepEqual(runs[0].args.slice(0, 3), ['ci', '--prefix', path.join(destDir, 'scripts')]);
  assert.equal(runs[0].env.npm_config_cache, path.join(scratch, 'cache', 'npm'));
  assert.equal(runs[0].env.GOOGLE_MAPS_API_KEY, undefined);
});

test('a missing runtime is copied from TROVE_ROOT without touching the skill', async (t) => {
  const root = await temp('trove');
  const skill = path.join(root, 'skills', 'media', 'trove-video-mapview');
  for (const file of ['scripts/route.mjs', 'scripts/render.mjs', 'scripts/lib/env.mjs', 'assets/templates/a.html',
    'scripts/node_modules/junk/index.js', 'scripts/.env']) await put(path.join(skill, file), file);
  const before = await walk(skill);
  process.env.TROVE_ROOT = root;
  t.after(() => delete process.env.TROVE_ROOT);
  const destDir = path.join(await temp('plugin'), 'runtime');

  const result = await ensureMapRuntime({ destDir, fetchImpl: noNetwork, execImpl: fakeNpm([]) });

  assert.deepEqual([result.ok, result.source], [true, 'local'], result.lines.join('\n'));
  assert.deepEqual((await walk(destDir)).filter((file) => !file.includes('node_modules')),
    ['assets/templates/a.html', 'scripts/lib/env.mjs', 'scripts/render.mjs', 'scripts/route.mjs']);
  assert.ok(!existsSync(path.join(destDir, 'scripts', 'node_modules', 'junk')));
  assert.deepEqual(await walk(skill), before);
  assert.deepEqual(await readdir(path.dirname(destDir)), ['runtime']);

  const inside = await ensureMapRuntime({ destDir: path.join(skill, 'runtime'), fetchImpl: noNetwork, execImpl: noNetwork });
  assert.equal(inside.ok, false);
  assert.deepEqual(await walk(skill), before);
});

function fakeGitHub(files, requested, mode = '100644') {
  const prefix = 'skills/media/trove-video-mapview/';
  return async (url) => {
    requested.push(url);
    if (url.startsWith('https://api.github.com/')) {
      const tree = Object.entries(files).map(([name, body]) => ({ type: 'blob', mode, size: Buffer.byteLength(body), path: name.startsWith('/') ? name.slice(1) : prefix + name }));
      return new Response(JSON.stringify({ tree, truncated: false }));
    }
    const name = url.split(prefix)[1];
    return new Response(files[name]);
  };
}

test('a missing runtime is downloaded file by file at the pinned ref', async () => {
  const destDir = path.join(await temp('plugin'), 'runtime');
  const requested = [];
  const files = {
    'scripts/route.mjs': 'route', 'scripts/render.mjs': 'render', 'assets/templates/a.html': 'page',
    'SKILL.md': 'not runtime', 'scripts/node_modules/x/index.js': 'no', 'scripts/../escape.mjs': 'no', '/README.md': 'no',
  };

  const result = await ensureMapRuntime({ destDir, fetchImpl: fakeGitHub(files, requested), execImpl: fakeNpm([]) });

  assert.deepEqual([result.ok, result.source], [true, 'github'], result.lines.join('\n'));
  assert.deepEqual((await walk(destDir)).filter((file) => !file.includes('node_modules')),
    ['assets/templates/a.html', 'scripts/render.mjs', 'scripts/route.mjs']);
  assert.equal(requested.length, 4);
  assert.ok(requested.every((url) => url.includes(MAP_RUNTIME_REF)));
});

test('a failed or unsafe download leaves nothing behind', async () => {
  for (const fetchImpl of [
    async () => new Response('missing', { status: 404 }),
    fakeGitHub({ 'scripts/route.mjs': 'target' }, [], '120000'),
    fakeGitHub({ 'scripts/route.mjs': 'route' }, []),
  ]) {
    const plugin = await temp('plugin');

    const result = await ensureMapRuntime({ destDir: path.join(plugin, 'runtime'), ref: 'v1', fetchImpl, execImpl: noNetwork });

    assert.equal(result.ok, false);
    assert.deepEqual(await readdir(plugin), []);
  }
});
