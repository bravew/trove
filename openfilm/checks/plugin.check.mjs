/**
 * The plugin as OpenFilm reads and runs it. These checks are named so `bun test tests` (CI) does not pick them up:
 * `node --import <openfilm>/packages/openfilm/src/kernel-names.mjs --test openfilm/checks/*.check.mjs`.
 * What needs OpenFilm itself uses the checkout in OPENFILM_ROOT (default: beside this repository) and is skipped without one.
 */
import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { after, describe, test } from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { applyPlan } from '../autocut/film-apply.mjs';
import { publishPlan } from '../autocut/export-run.mjs';

const repo = fileURLToPath(new URL('../..', import.meta.url));
const plugin = join(repo, 'openfilm/autocut');
// In a git worktree, "beside the repository" is beside the main checkout.
const common = spawnSync('git', ['rev-parse', '--path-format=absolute', '--git-common-dir'], { cwd: repo, encoding: 'utf8' }).stdout?.trim();
const openfilm = [process.env.OPENFILM_ROOT, join(repo, '../openfilm'), common && join(dirname(common), '../openfilm')]
  .filter(Boolean).map((path) => resolve(path)).find((path) => existsSync(join(path, 'packages/openfilm/bin/openfilm.mjs')));
const skip = openfilm ? false : 'no OpenFilm checkout (set OPENFILM_ROOT)';
const load = (path) => import(pathToFileURL(join(openfilm, path)).href);

const scratch = realpathSync(mkdtempSync(join(tmpdir(), 'trove-openfilm-')));
after(() => rmSync(scratch, { recursive: true, force: true }));
let count = 0;
const folder = () => { const path = join(scratch, `t${++count}`); mkdirSync(path); return path; };

const install = (skills, ...args) => spawnSync('node',[join(repo, 'openfilm/install.mjs'), ...args],
  { encoding: 'utf8', env: { ...process.env, TROVE_OPENFILM_SKILLS_DIR: skills } });

describe('install', () => {
  test('copies a complete plugin, replaces its own copy and removes it', () => {
    const skills = folder(), target = join(skills, 'trove-autocut');
    assert.equal(install(skills).status, 0);
    for (const path of ['plugin.json', 'skills/trove-autocut/SKILL.md', 'python-runtime/scripts/uv.lock', 'python-runtime/assets/labels/label.html',
      'python-runtime/SKILL.md', 'python-runtime/references/story-craft.md', 'python-runtime/trove-video-mapview/references/credits.md',
      'python-runtime/trove-ffmpeg/SKILL.md', 'runtime/scripts/render.mjs']) assert.ok(existsSync(join(target, path)), path);
    const names = readdirSync(target, { recursive: true });
    assert.deepEqual(names.filter((name) => /(^|\/)(\.venv|node_modules|__pycache__|\.env)(\/|$)/.test(name)), []);
    writeFileSync(join(target, 'stale.txt'), '');
    assert.equal(install(skills).status, 0);
    assert.ok(!existsSync(join(target, 'stale.txt')));
    assert.deepEqual(readdirSync(skills), ['trove-autocut']);
    assert.equal(install(skills, '--uninstall').status, 0);
    assert.deepEqual(readdirSync(skills), []);
    assert.equal(install(skills, '--uninstall').status, 0);
  });

  test('goes where OpenFilm looks for skills', () => {
    const home = folder(), library = join(folder(), 'Projects');
    const { TROVE_OPENFILM_SKILLS_DIR, OPENFILM_SKILLS, OPENFILM_LIBRARY, ...env } = process.env;
    const run = (extra, ...args) => spawnSync('node', [join(repo, 'openfilm/install.mjs'), ...args],
      { encoding: 'utf8', env: { ...env, HOME: home, USERPROFILE: home, ...extra } }).status;
    assert.equal(run({}, '--installed'), 1);
    assert.equal(run({}), 0);
    assert.equal(run({}, '--installed'), 0);
    assert.deepEqual(readdirSync(join(home, process.platform === 'darwin' ? 'Movies' : 'Videos', 'OpenFilm/Skills')), ['trove-autocut']);
    assert.equal(run({ OPENFILM_LIBRARY: library }), 0);
    assert.deepEqual(readdirSync(join(library, '../Skills')), ['trove-autocut']);
  });

  test('leaves a folder it did not make alone', () => {
    const skills = folder(), theirs = join(skills, 'trove-autocut');
    mkdirSync(theirs);
    writeFileSync(join(theirs, 'mine.txt'), 'mine');
    for (const args of [[], ['--uninstall']]) assert.notEqual(install(skills, ...args).status, 0);
    assert.deepEqual(readdirSync(theirs), ['mine.txt']);
  });
});

describe('in OpenFilm', { skip }, () => {
  test('the manifest reads as a plugin with no errors', async () => {
    const { checkPlugin } = await load('packages/openfilm/src/plugin-check.mjs');
    const { readManifest } = await load('packages/openfilm/src/plugin-manifest.mjs');
    const checked = await checkPlugin(plugin, {});
    assert.equal(checked.kind, 'plugin');
    assert.deepEqual([checked.errors, checked.warnings], [[], []]);
    assert.deepEqual(readManifest(plugin).manifest.skills, ['trove-autocut']);
  });

  test('actions run by the short name from an installed copy', () => {
    const skills = folder(), project = folder();
    install(skills);
    writeFileSync(join(project, 'film.html'), '');
    const run = (...args) => spawnSync('node',[join(openfilm, 'packages/openfilm/bin/openfilm.mjs'), 'trove-autocut', ...args], {
      cwd: project, encoding: 'utf8',
      env: { ...process.env, OPENFILM_SKILLS: skills, OPENFILM_HOME: folder(), TROVE_AUTOCUT_CACHE_DIR: join(scratch, 'no-cache') },
    });
    const doctor = run('doctor');
    assert.equal(doctor.status, 0, doctor.stderr);
    assert.match(doctor.stdout, /Python packages: missing/);
    assert.ok(!existsSync(join(scratch, 'no-cache')), 'doctor installs nothing');
    const early = run('export', 'autocut/trip');
    assert.equal(early.status, 1);
    assert.match(early.stdout, /install-runtime/);
  });
});

describe('film-apply', { skip }, () => {
  const plan = (revision, { root = '/project', length = 2 } = {}) => ({
    schema: 1, revision, projectRoot: root, size: [1920, 1080], fps: 30000 / 1001, notes: [], keyframes: { 's1--scale': '0% { scale: 1 } 100% { scale: 1.1 }' },
    tracks: [
      { name: 'B-roll', role: 'overlay', attrs: { 'data-autocut-revision': String(revision), 'data-trove-role': 'overlay' },
        clips: [{ id: 'b1', src: 'assets/b.mp4', at: 1, time: [0, 1], volume: 0, attrs: { 'data-trove': 'b1' } }] },
      { name: 'V1', role: 'main', attrs: { 'data-autocut-revision': String(revision), 'data-trove-role': 'main' },
        clips: [{ id: 's1', src: 'assets/a.mp4', at: 0, time: [1, 1 + length], volume: 1, attrs: { 'data-trove': 's1' },
          style: 'object-fit: cover; --of-lut: url(assets/look.cube); animation: s1--scale 2s linear both' }] },
    ],
  });
  const read = (root, path = 'film.html') => readFileSync(join(root, path), 'utf8');
  const film = async () => load('plugins/film/index.mjs');

  test('makes a film, names its tracks, and does not rewrite the same one', async () => {
    const f = await film(), root = folder();
    const first = await applyPlan({ film: f, root, plan: plan(1) });
    assert.deepEqual([first.action, first.applied], ['created', true]);
    const { value, problems } = await f.readProjectFilm(root);
    assert.deepEqual(problems, []);
    assert.deepEqual(value.tracks.map((track) => track.clips.map((clip) => clip.id)), [['b1'], ['s1']]);
    assert.equal(value.tracks[0].attrs['data-autocut-revision'], '1');
    const settings = await f.readProjectSettings(root);
    assert.equal(settings.fps, 29.97);
    assert.deepEqual(settings.trackNames.map((track) => track.name), ['B-roll', 'V1']);
    const text = read(root);
    assert.equal((await applyPlan({ film: f, root, plan: plan(1), base: plan(1) })).action, 'unchanged');
    assert.equal(read(root), text);
  });

  test('replaces its own film when nobody edited it', async () => {
    const f = await film(), root = folder();
    await applyPlan({ film: f, root, plan: plan(1) });
    assert.equal((await applyPlan({ film: f, root, plan: plan(2, { length: 3 }), base: plan(1) })).action, 'updated');
    assert.match(read(root), /a\.mp4#t=1,4/);
  });

  test('never writes over an edit, a film of unknown origin, or one it cannot read', async () => {
    const f = await film();
    const edited = folder();
    await applyPlan({ film: f, root: edited, plan: plan(1) });
    writeFileSync(join(edited, 'film.html'), read(edited).replace('b.mp4#t=0,1', 'b.mp4#t=0,0.5'));
    const theirs = folder();
    writeFileSync(join(theirs, 'film.html'), f.filmHtml({ stage: { w: 1920, h: 1080 }, tracks: [{ clips: [{ id: 'x', src: 'x.mp4', at: 0, time: [0, 1] }] }] }, ''));
    const lostBase = folder();
    await applyPlan({ film: f, root: lostBase, plan: plan(1) });
    const broken = folder();
    writeFileSync(join(broken, 'film.html'), '<body><section><video></section>');
    for (const [root, base] of [[edited, plan(1)], [theirs, plan(1)], [lostBase, null], [broken, plan(1)]]) {
      const text = read(root);
      const result = await applyPlan({ film: f, root, plan: plan(2), base });
      assert.deepEqual([result.action, result.film, result.applied], ['timeline', 'timelines/trove-r2/film.html', false]);
      assert.equal(read(root), text);
      const again = await applyPlan({ film: f, root, plan: plan(2), base });
      assert.deepEqual([again.action, again.film], ['unchanged', result.film]);
    }
    const beside = (await f.readProjectFilm(join(edited, 'timelines/trove-r2'))).value.tracks[1].clips[0];
    assert.equal(beside.src, '../../assets/a.mp4');
    assert.match(beside.style, /url\(\.\.\/\.\.\/assets\/look\.cube\)/);
  });

  test('hands an edited film to the merge and keeps what it returns', async () => {
    const f = await film(), root = folder();
    await applyPlan({ film: f, root, plan: plan(1) });
    writeFileSync(join(root, 'film.html'), read(root).replace('b.mp4#t=0,1', 'b.mp4#t=0,0.5'));
    const merge = { mergeFilmValue: (base, current, next, { film: given }) => {
      assert.deepEqual([base.revision, next.revision, given], [1, 2, f]);
      return { value: { ...current, tracks: [current.tracks[0]] }, conflicts: ['b1: length'], notes: [], changed: true };
    } };
    const result = await applyPlan({ film: f, root, plan: plan(2), base: plan(1), merge });
    assert.deepEqual([result.action, result.applied, result.conflicts], ['merged', true, ['b1: length']]);
    assert.match(read(root), /b\.mp4#t=0,0\.5/);
  });

  test('an older export with a stale revision falls back to a separate timeline', async () => {
    const f = await film(), root = folder();
    await applyPlan({ film: f, root, plan: plan(2) });
    const text = read(root);
    const result = await publishPlan({ film: f, root, folder: folder(), plan: plan(3, { root }) });
    assert.equal(result.action, 'timeline');
    assert.equal(read(root), text);
    const merge = await import('../autocut/film-merge.mjs');
    const stale = await applyPlan({ film: f, root, base: plan(1), plan: plan(4), merge });
    assert.equal(stale.action, 'timeline');
    assert.equal(read(root), text);
  });

  for (const committed of [true, false]) test(`interrupted export ${committed ? 'after' : 'before'} the film write uses the right base`, async () => {
    const f = await film(), root = folder(), job = folder();
    const publish = (revision, volume, lib = f) => {
      const next = plan(revision, { root });
      next.tracks[1].clips[0].volume = volume;
      return publishPlan({ film: lib, root, folder: job, plan: next });
    };
    await publish(1, 1);
    await assert.rejects(publish(2, 0.5, { ...f, async changeProjectFilm(...args) {
      if (committed) await f.changeProjectFilm(...args);
      throw new Error('interrupted');
    } }), /interrupted/);
    const edit = committed ? 1 : 0.5;
    await f.changeProjectFilm(root, (value) => {
      value.tracks[1].clips[0].volume = edit;
      return { value };
    });
    const report = await publish(3, 0.25);
    assert.ok(report.conflicts.includes('s1.volume'));
    assert.equal((await f.readProjectFilm(root)).value.tracks[1].clips[0].volume ?? 1, edit);
    assert.equal(JSON.parse(read(job, 'openfilm/base-plan.json')).revision, 3);
    const text = read(root);
    assert.equal((await publish(3, 0.25)).action, 'unchanged');
    assert.equal(read(root), text);
  });

  test('removing all the clips in Cut keeps deletions, stage and project settings on re-export', async () => {
    const f = await film(), root = folder();
    const merge = await import('../autocut/film-merge.mjs');
    await applyPlan({ film: f, root, plan: plan(1) });
    await f.changeProjectFilm(root, (value) => {
      for (const track of value.tracks) track.clips = [];
      value.stage = { w: 1280, h: 720 };
      return { value };
    });
    await f.patchProjectSettings(root, { fps: 25 });
    const result = await applyPlan({ film: f, root, plan: plan(2), base: plan(1), merge });
    const { value } = await f.readProjectFilm(root);
    assert.equal(value.tracks.flatMap((track) => track.clips).length, 0);
    assert.deepEqual(value.stage, { w: 1280, h: 720 });
    assert.equal((await f.readProjectSettings(root)).fps, 25);
    assert.match(result.notes.join(' '), /deleted in Cut/);
  });

  test('a named target is always a timeline of its own, inside timelines/', async () => {
    const f = await film(), root = folder();
    assert.equal((await applyPlan({ film: f, root, plan: plan(1), target: 'Short cut' })).film, 'timelines/Short cut/film.html');
    assert.ok(!existsSync(join(root, 'film.html')));
    for (const target of ['../out', 'a/b', '.hidden']) await assert.rejects(applyPlan({ film: f, root, plan: plan(1), target }), /target is/);
  });
});

test('setup installs and removes only the OpenFilm plugin when asked for that host', () => {
  const skills = folder(), home = folder();
  const setup = (...args) => execFileSync('bash', [join(repo, 'setup'), '--host', 'openfilm', ...args],
    { encoding: 'utf8', env: { ...process.env, HOME: home, TROVE_HOME: join(home, '.trove'), TROVE_OPENFILM_SKILLS_DIR: skills } });
  setup();
  assert.deepEqual(readdirSync(skills), ['trove-autocut']);
  setup('--uninstall');
  assert.deepEqual(readdirSync(skills), []);
});
