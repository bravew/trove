// Live tests against OpenFilm's own film library. This process plays Studio (it keeps the person's edits in memory);
// every re-export runs in a fresh Node process, as a plugin action does.
//
//   OPENFILM_PLUGINS=<openfilm>/plugins node --import <openfilm>/packages/openfilm/src/kernel-names.mjs \
//     --test openfilm/checks/film-merge-live.check.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { isTroveFilm, mergeFilmValue, planToValue } from '../autocut/film-merge.mjs';

const plugins = process.env.OPENFILM_PLUGINS;
const film = plugins ? await import('openfilm/plugin-command').then(({ library }) => library('film'), (error) => {
  if (error.code !== 'ERR_MODULE_NOT_FOUND') throw error;
  return null;
}) : null;
// Skips without OpenFilm (set OPENFILM_PLUGINS and preload its kernel-names.mjs). Not the `skip`
// option: `bun test` ignores it.
const live = film ? test : test.skip;

const MERGER = new URL('../autocut/film-merge.mjs', import.meta.url).href;
const REEXPORT = `
  import { readFile } from 'node:fs/promises';
  import { library } from 'openfilm/plugin-command';
  import { mergeFilmValue } from ${JSON.stringify(MERGER)};
  const [root, baseFile, nextFile, exact] = process.argv.slice(1);
  const film = await library('film');
  const [base, next] = await Promise.all([baseFile, nextFile].map(async (f) => JSON.parse(await readFile(f, 'utf8'))));
  let report, sameText;
  const done = await film.changeProjectFilm(root, (value, current) => {
    report = mergeFilmValue(base, value, next, exact === 'exact' ? { film } : {});
    if (report instanceof Promise) throw new Error('mergeFilmValue has to be synchronous');
    sameText = film.filmHtml(report.value, current.text) === current.text;
    return report.changed ? { value: report.value } : null;
  });
  console.log(JSON.stringify({ ...report, sameText, written: Boolean(done) }));
`;

async function project(t) {
  const root = await mkdtemp(join(tmpdir(), 'trove-merge-'));
  t.after(() => rm(root, { recursive: true, force: true, maxRetries: 10, retryDelay: 50 }));
  const read = () => film.readProjectFilm(root);
  const text = () => readFile(join(root, 'film.html'), 'utf8');
  const first = async (plan) => film.changeProjectFilm(root, () => ({ value: planToValue(plan) }));
  const reexport = async (base, next, exact = 'exact') => {
    const files = [join(root, 'base-plan.json'), join(root, 'next-plan.json')];
    await writeFile(files[0], JSON.stringify(base));
    await writeFile(files[1], JSON.stringify(next));
    const kernel = pathToFileURL(resolve(plugins, '../packages/openfilm/src/kernel-names.mjs')).href;
    const run = spawnSync(process.execPath, ['--import', kernel, '--input-type=module', '--eval', REEXPORT, root, ...files, exact], { encoding: 'utf8' });
    assert.equal(run.status, 0, run.stderr);
    return JSON.parse(run.stdout.trim().split('\n').at(-1));
  };
  const edit = async (ops) => film.editProjectFilm(root, (await read()).rev, ops, { asRead: true });
  return { root, read, text, first, reexport, edit };
}

function plan(revision) {
  const trove = (id, extra = {}) => ({ 'data-trove': id, ...extra });
  const video = (id, at, time = [0, 4], extra = {}) => ({ src: `assets/${id}.mp4`, id, at, time, attrs: trove(id), ...extra });
  const title = (id, at, main, more) => ({
    src: `assets/${id}.html`, id, at, time: [0, 3], box: { x: 0, y: 0, w: 1920, h: 1080 },
    overrides: [{ at: '.line.main', text: main }, { at: '.line.more', text: more }], attrs: trove(id),
  });
  const track = (role, name, clips) => ({ role, name, clips, attrs: { 'data-autocut-revision': String(revision) } });
  return {
    schema: 1, revision, size: [1920, 1080], fps: 30,
    tracks: [
      track('heads', 'Dissolve heads', [{ src: 'assets/b.mp4', id: 'b-h', at: 3.5, time: [0, 0.5], overrides: [{ fade: [0.5, 0] }], attrs: trove('b', { 'data-link': 'b' }) }]),
      track('main', 'V1', [
        video('a', 0, [1.23456789, 5.23456789], { volume: 10 ** (-6 / 20) }),
        video('b', 4, [0.5, 4.5], { attrs: trove('b', { 'data-link': 'b' }) }),
        video('c', 10), video('d', 16), video('e', 22),
        {
          src: 'assets/p.jpg', id: 'p', at: 28, time: [0, 4], attrs: trove('p'),
          style: 'object-fit: contain; --of-fill: blur 60; animation: p--scale 4s linear both, p--translate 4s linear both',
        },
      ]),
      track('titles', 'Titles', [title('hello', 1, 'Shanghai', 'Day one'), title('later', 17, 'Beijing', 'Day two')]),
      track('music', 'Music', [{
        src: 'assets/music.mp3', id: 'music', at: 0, time: [0, 40], attrs: trove('music', { 'data-sound-role': 'music' }),
        overrides: [{ volume: [[0, 0.8], [0.25, 0.25118864315095796], [4, 0.8, 'linear']] }],
      }]),
    ],
    keyframes: { 'p--scale': '0% { scale: 1 } 100% { scale: 1.12 }', 'p--translate': '0% { translate: 0px } 100% { translate: 20px }' },
  };
}

const clips = (value) => value.tracks.flatMap((track) => track.clips);
const shot = (value, id) => clips(value).find((clip) => clip.id === id);
const mainTrack = (value) => value.tracks.findIndex((track) => track.clips.some((clip) => clip.id === 'a'));
const say = (entry, value) => entry.overrides.find((o) => o.at === value).text;

async function assertReads(read) {
  const { value, problems } = await read();
  assert.deepEqual(problems, []);
  assert.deepEqual(film.readFilm(structuredClone(value)).problems, []);
  for (const track of value.tracks) {
    const windows = track.clips.map((clip) => [clip.at ?? 0, (clip.at ?? 0) + film.clipSpan(clip, undefined).length, clip.id])
      .sort((a, b) => a[0] - b[0]);
    for (let i = 1; i < windows.length; i++) assert.ok(windows[i][0] >= windows[i - 1][1] - 1e-6, `${windows[i - 1][2]} overlaps ${windows[i][2]}`);
  }
  return value;
}

live('an unchanged film is left byte for byte, with and without the film library', async (t) => {
  const p = await project(t);
  await p.first(plan(1));
  const before = await p.text();
  assert.equal(isTroveFilm(before, (await p.read()).value), true);
  for (const exact of ['exact', 'exact', 'fallback']) {
    const report = await p.reexport(plan(1), plan(1), exact);
    assert.equal(report.changed, false);
    assert.equal(report.written, false);
    assert.equal(report.sameText, true);
    assert.deepEqual(report.conflicts, []);
    assert.equal(await p.text(), before);
  }
  await assertReads(p.read);
});

live('an untouched film takes the new plan whole', async (t) => {
  const p = await project(t);
  await p.first(plan(1));
  const next = plan(2);
  shot(next, 'c').at = 9;
  delete next.keyframes['p--translate'];
  shot(next, 'p').style = 'object-fit: contain; --of-fill: blur 60; animation: p--scale 4s linear both';
  const report = await p.reexport(plan(1), next);
  assert.equal(report.written, true);
  assert.deepEqual(report.conflicts, []);
  const value = await assertReads(p.read);
  assert.equal(shot(value, 'c').at, 9);
  assert.deepEqual(Object.keys(value.keyframes), ['p--scale']);
  assert.equal(value.tracks[0].attrs['data-autocut-revision'], '2');
  const after = await p.text();
  assert.equal((await p.reexport(next, next)).written, false);
  assert.equal(await p.text(), after);
});

for (const exact of ['exact', 'fallback']) {
  live(`hand edits made in Studio survive a re-export (${exact === 'exact' ? 'film library passed in' : 'no film library'})`, async (t) => {
    const p = await project(t);
    await p.first(plan(1));
    await film.settleProjectFilm(p.root);
    const main = mainTrack((await p.read()).value);

    await p.edit([{ op: 'props', edits: [{ clip: 'b', prop: 'start', value: 1 }, { clip: 'b', prop: 'at', value: 4.5 }] }]);
    await p.edit([{ op: 'move', clip: 'c', at: 11 }]);
    await p.edit([{ op: 'set', clip: 'hello', field: 'overrides', value: [{ at: '.line.main', text: 'My own title' }, { at: '.line.more', text: 'Day one' }] }]);
    await p.edit([{ op: 'keyframes', set: { 'p--scale': '0% { scale: 1 } 100% { scale: 1.4 }' } }]);
    await p.edit([{ op: 'split', clip: 'd', left: { end: 2 }, right: { at: 18, start: 2 } }]);
    await p.edit([{ op: 'remove', clip: 'e' }]);
    await p.edit([{ op: 'insert', clip: { src: 'assets/mine.mp4', id: 'mine', time: [0, 1.5] }, at: 8.5, track: main }]);
    const edited = (await p.read()).value;
    assert.ok(shot(edited, 'd-b'), 'Studio names the right half of a split <id>-b');

    const next = plan(2);
    shot(next, 'a').volume = 0.4; // a change to a shot the user left alone
    shot(next, 'c').at = 9; // both moved: the user wins
    shot(next, 'd').at = 15; // the user split it
    shot(next, 'e').volume = 0.2; // the user deleted it
    shot(next, 'hello').overrides = [{ at: '.line.main', text: 'Shanghai!' }, { at: '.line.more', text: 'First day' }];
    next.keyframes['p--scale'] = '0% { scale: 1 } 100% { scale: 1.2 }';
    next.keyframes['p--translate'] = '0% { translate: 0px } 100% { translate: 40px }';
    shot(next, 'music').overrides = [{ volume: [[0, 0.5], [4, 0.5]] }];
    next.tracks[1].clips.push({ src: 'assets/g.mp4', id: 'g', at: 8.5, time: [0, 1], attrs: { 'data-trove': 'g' } });

    const report = await p.reexport(plan(1), next, exact);
    assert.equal(report.written, true);
    const value = await assertReads(p.read);

    assert.equal(shot(value, 'b').at, 4.5);
    assert.deepEqual(shot(value, 'b').time, [1, 4.5]);
    assert.equal(shot(value, 'a').volume, 0.4);
    assert.equal(shot(value, 'c').at, 11);
    assert.ok(report.conflicts.includes('c.at'), report.conflicts.join());
    assert.equal(say(shot(value, 'hello'), '.line.main'), 'My own title');
    assert.equal(say(shot(value, 'hello'), '.line.more'), 'First day');
    assert.ok(report.conflicts.includes('hello.overrides[.line.main].text'));
    assert.equal(value.keyframes['p--scale'].trim(), '0% { scale: 1 } 100% { scale: 1.4 }');
    assert.equal(value.keyframes['p--translate'].trim(), '0% { translate: 0px } 100% { translate: 40px }');
    assert.ok(report.conflicts.includes('keyframes.p--scale'));
    for (const id of ['d', 'd-b']) assert.deepEqual(shot(value, id), shot(edited, id));
    assert.match(report.notes.join('\n'), /user split of d/);
    assert.equal(shot(value, 'e'), undefined);
    assert.match(report.notes.join('\n'), /Kept e deleted/);
    assert.deepEqual(shot(value, 'mine'), shot(edited, 'mine'));
    assert.equal(mainTrack(value), value.tracks.findIndex((track) => track.clips.some((clip) => clip.id === 'mine')));
    assert.equal(shot(value, 'g').at, 8.5);
    assert.ok(value.tracks.findIndex((track) => track.clips.some((clip) => clip.id === 'g')) > mainTrack(value), 'g is on a spare track below the user clip');
    assert.deepEqual(shot(value, 'music').overrides, [{ volume: [[0, 0.5], [4, 0.5]] }]);

    // Studio now takes in the action's write, over the person's edits it remembers: it must not undo the merge.
    const written = await p.text();
    await film.settleProjectFilm(p.root);
    assert.equal(await p.text(), written);

    // The same plan again, from another fresh process (a restart): nothing to do.
    const again = await p.reexport(next, next, exact);
    assert.equal(again.changed, false);
    assert.equal(again.written, false);
    assert.equal(await p.text(), written);

    // A further revision still knows what the person changed.
    const third = structuredClone(next);
    third.revision = 3;
    for (const track of third.tracks) track.attrs['data-autocut-revision'] = '3';
    shot(third, 'later').overrides[0].text = 'Beijing at last';
    await p.reexport(next, third, exact);
    const final = await assertReads(p.read);
    assert.equal(say(shot(final, 'later'), '.line.main'), 'Beijing at last');
    assert.equal(say(shot(final, 'hello'), '.line.main'), 'My own title');
    assert.equal(shot(final, 'c').at, 11);
    assert.equal(shot(final, 'e'), undefined);
    assert.ok(shot(final, 'd-b') && shot(final, 'mine') && shot(final, 'g'));
  });
}

live('a hand-made film is not taken for Trove\'s', async (t) => {
  const p = await project(t);
  await writeFile(join(p.root, 'film.html'), '<!doctype html>\n<html>\n<head>\n<meta name="viewport" content="width=1920, height=1080">\n</head>\n<body>\n<section>\n  <video id="x" src="x.mp4#t=0,2"></video>\n</section>\n</body>\n</html>\n');
  const current = await p.read();
  assert.equal(isTroveFilm(current.text, current.value), false);
});

test('merging is synchronous, as changeProjectFilm requires', () => {
  const value = planToValue(plan(1));
  assert.equal(typeof mergeFilmValue(plan(1), value, plan(1)).then, 'undefined');
});
