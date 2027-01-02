import test from 'node:test';
import assert from 'node:assert/strict';
import { isTroveFilm, isUntouched, mergeFilmValue, planToValue } from '../autocut/film-merge.mjs';

const clip = (id, at, extra = {}) => ({ src: `${id}.mp4`, id, at, time: [0, 2], attrs: { 'data-trove': id }, ...extra });
const track = (role, clips, attrs) => ({ name: role, role, clips, ...(attrs ? { attrs } : {}) });
const plan = (...tracks) => ({ schema: 1, revision: 1, size: [1920, 1080], fps: 30, tracks, keyframes: {} });
const clips = (value) => value.tracks.flatMap((t) => t.clips);
const shot = (value, id) => clips(value).find((c) => c.id === id);
const on = (value, id) => value.tracks.find((t) => t.clips.some((c) => c.id === id));

function checkNoOverlap(value) {
  for (const { clips: row } of value.tracks) for (const [i, c] of row.entries()) {
    if (i === 0) continue;
    const prev = row[i - 1];
    assert.ok(c.at >= (prev.at ?? 0) + (prev.time[1] - prev.time[0]) / (prev.speed ?? 1) - 1e-8, `${prev.id} overlaps ${c.id}`);
  }
}

test('projects the plan and ignores serialized defaults, object order and the previous revision on the untouched path', () => {
  const stamp = { 'data-autocut-revision': '1' };
  const base = plan(track('main', [clip('a', 0, { time: [0, 1.20001], volume: 1 })], stamp));
  const ours = { stage: { h: 1080, w: 1920 }, tracks: [{ attrs: { 'data-autocut-revision': '0' }, clips: [
    { time: [0, 1.2], attrs: { 'data-trove': 'a' }, id: 'a', src: 'a.mp4' },
  ] }] };
  assert.deepEqual(Object.keys(planToValue(base)), ['stage', 'tracks', 'keyframes']);
  assert.ok(isUntouched(ours, base));
  assert.ok(isUntouched(ours, planToValue(base)));
  const next = plan(track('titles', [clip('t', 0)], { 'data-autocut-revision': '2' }), track('main', [clip('b', 4)]));
  const r = mergeFilmValue(planToValue(base), ours, next);
  assert.ok(r.changed);
  assert.deepEqual(r.value, planToValue(next));
  assert.deepEqual(r.applied, ['t', 'b']);
  assert.deepEqual(r.conflicts, []);
  const same = mergeFilmValue(base, ours, { ...base, tracks: [{ ...base.tracks[0], attrs: ours.tracks[0].attrs }] });
  assert.equal(same.changed, false);
  assert.equal(same.value, ours);
});

test('merges photo fields and title overrides by selector and property, with both inputs left unchanged', () => {
  const base = plan(track('main', [clip('a', 1, { volume: 0.5, style: 'opacity: 1; object-fit: cover', box: { x: 0, y: 0, w: 300, h: 300 }, attrs: { 'data-trove': 'a', title: 'Old' } })]),
    track('titles', [clip('title', 0, { src: 'title.html', overrides: [
      { at: '.line.main', text: 'First title', style: { color: 'white', fontSize: 30 } },
      { at: '.line.more', text: 'First subtitle' },
    ] })]));
  const ours = planToValue(base);
  Object.assign(shot(ours, 'a'), { at: 3, time: [0.25, 2], style: 'opacity: 0.5; object-fit: cover', box: { x: 20, y: 0, w: 300, h: 300 }, attrs: { 'data-trove': 'a', title: 'Cut', 'data-user': 'mine' } });
  shot(ours, 'title').overrides[0].text = 'Cut title';
  shot(ours, 'title').overrides[0].style.color = 'red';
  const next = structuredClone(base);
  next.tracks[0].attrs = { 'data-autocut-revision': '2' };
  Object.assign(shot(next, 'a'), { at: 4, volume: 0.25, disabled: true, style: 'opacity: 0.75; object-fit: contain', box: { x: 0, y: 0, w: 400, h: 300 }, attrs: { 'data-trove': 'a', title: 'Trove', 'data-plan': 'new' } });
  shot(next, 'title').overrides[0].text = 'New Trove title';
  shot(next, 'title').overrides[0].style.fontSize = 36;
  shot(next, 'title').overrides[1].text = 'New Trove subtitle';
  const snapshot = structuredClone([base, ours, next]);
  const r = mergeFilmValue(base, ours, next);
  assert.deepEqual([base, ours, next], snapshot);
  assert.equal(shot(r.value, 'a').at, 3);
  assert.deepEqual(shot(r.value, 'a').time, [0.25, 2]);
  assert.equal(shot(r.value, 'a').volume, 0.25);
  assert.equal(shot(r.value, 'a').disabled, true);
  assert.equal(shot(r.value, 'a').style, 'opacity: 0.5; object-fit: contain');
  assert.deepEqual(shot(r.value, 'a').box, { x: 20, y: 0, w: 400, h: 300 });
  assert.deepEqual(shot(r.value, 'a').attrs, { 'data-trove': 'a', title: 'Cut', 'data-user': 'mine', 'data-plan': 'new' });
  assert.deepEqual(shot(r.value, 'title').overrides, [
    { at: '.line.main', text: 'Cut title', style: { color: 'red', fontSize: 36 } },
    { at: '.line.more', text: 'New Trove subtitle' },
  ]);
  assert.equal(on(r.value, 'a').attrs['data-autocut-revision'], '2');
  assert.deepEqual(r.conflicts.sort(), ['a.at', 'a.attrs.title', 'a.style.opacity', 'title.overrides[.line.main].text']);
  assert.deepEqual(r.applied.sort(), ['a', 'title']);
});

test('keeps the clip override independent of page selectors and does not undo a one-sided trim', () => {
  const base = plan(track('main', [clip('a', 1, { overrides: [{ fade: [0.2, 0.2], volume: [[0, 0.5]] }] })]));
  const ours = planToValue(base);
  shot(ours, 'a').overrides[0].fade = [0.9, 0.8];
  const next = structuredClone(base);
  shot(next, 'a').time = [0, 0.8];
  shot(next, 'a').overrides[0].volume = [[0, 0.8]];
  const r = mergeFilmValue(base, ours, next);
  assert.deepEqual(shot(r.value, 'a').time, [0, 2]);
  assert.deepEqual(shot(r.value, 'a').overrides, [{ fade: [0.9, 0.8], volume: [[0, 0.8]] }]);
  assert.match(r.notes.join(' '), /a.*combined changes/);
});

test('matches new roles and renamed tracks by identity, keeping user moves and user-added tracks', () => {
  const base = plan(track('main', [clip('a', 0), clip('anchor', 6)], { title: 'V1' }), track('titles', [clip('lower', 2)], { title: 'Titles' }));
  const ours = planToValue(base);
  const main = ours.tracks.shift();
  const a = main.clips.shift();
  ours.tracks.push({ attrs: { title: 'User track' }, clips: [a, clip('user-added', 10, { attrs: {} })] }, main);
  const next = plan(track('heads', [clip('head', 0)]),
    { ...base.tracks[0], name: 'Main picture', clips: [clip('new-item', 4), clip('anchor', 7)] },
    { ...base.tracks[1], clips: [clip('lower', 2), clip('a', 5)] });
  const r = mergeFilmValue(base, ours, next);
  assert.equal(on(r.value, 'a').attrs.title, 'User track');
  assert.equal(on(r.value, 'user-added'), on(r.value, 'a'));
  assert.equal(on(r.value, 'new-item'), on(r.value, 'anchor'));
  assert.equal(r.value.tracks.indexOf(on(r.value, 'head')), r.value.tracks.indexOf(on(r.value, 'anchor')) - 1, 'heads stay directly above main');
  assert.equal(shot(r.value, 'a').at ?? 0, 5, 'only Trove changed at, independently of the track conflict');
  assert.ok(r.conflicts.includes('a.track'));
  checkNoOverlap(r.value);
});

test('applies Trove-only track membership, stage and timing changes through Cut track insertions', () => {
  const base = plan(track('main', [clip('a', 0), clip('anchor', 10)]), track('titles', [clip('b', 6)]));
  const ours = planToValue(base);
  ours.tracks.unshift({ clips: [], hidden: true });
  shot(ours, 'anchor').disabled = true;
  const next = structuredClone(base);
  next.size = [3840, 2160];
  next.tracks[1].clips.push(next.tracks[0].clips.shift());
  shot(next, 'a').at = 3;
  const r = mergeFilmValue(base, ours, next);
  assert.equal(on(r.value, 'a'), on(r.value, 'b'));
  assert.equal(shot(r.value, 'a').at, 3);
  assert.deepEqual(r.value.stage, { w: 3840, h: 2160 });
  assert.equal(r.value.tracks[0].hidden, true);
  assert.equal(shot(r.value, 'anchor').disabled, true);
  assert.deepEqual(r.conflicts, []);
  checkNoOverlap(r.value);
});

test('freezes a dissolve stretch if Cut moved a piece, without freezing unrelated clips', () => {
  const head = clip('a-h', 0, { attrs: { 'data-trove': 'a', 'data-link': 'a' } });
  const base = plan(track('heads', [head]), track('main', [clip('a', 2, { attrs: { 'data-trove': 'a', 'data-link': 'a' } }), clip('b', 8)]));
  const next = structuredClone(base);
  shot(next, 'a').at = 5;
  shot(next, 'a-h').at = 3;
  shot(next, 'b').at = 10;
  const ours = planToValue(base);
  const r = mergeFilmValue(base, ours, next);
  assert.deepEqual(clips(r.value).map((c) => c.at), [3, 5, 10]);
  shot(ours, 'a').at = 3;
  const edited = mergeFilmValue(base, ours, next);
  assert.deepEqual(clips(edited.value).map((c) => c.at), [0, 3, 10]);
  assert.match(edited.notes.join(' '), /dissolve stretch a/);
  assert.ok(edited.conflicts.includes('a.timing'));
});

for (const [way, right] of [
  ['link', clip('linked', 6, { attrs: { 'data-link': 'split' } })],
  ['Trove item', clip('manual', 6, { attrs: { 'data-trove': 'split' } })],
  ['OpenFilm suffix', clip('split-b-2', 6, { attrs: {} })],
]) test(`keeps every piece of a user split detected by ${way}`, () => {
  const base = plan(track('main', [clip('split', 5, { time: [0, 4] }), clip('next', 15)]));
  const ours = planToValue(base);
  shot(ours, 'split').time = [0, 1];
  ours.tracks[0].clips.splice(1, 0, right);
  const next = structuredClone(base);
  shot(next, 'split').at = 4;
  shot(next, 'next').at = 12;
  const r = mergeFilmValue(base, ours, next);
  assert.deepEqual(shot(r.value, 'split'), shot(ours, 'split'));
  assert.deepEqual(shot(r.value, right.id), right);
  assert.equal(shot(r.value, 'next').at, 12);
  assert.match(r.notes.join(' '), /user split of split/);
  checkNoOverlap(r.value);
});

test('respects Cut deletions and keeps user additions and edited Trove removals', () => {
  const base = plan(track('main', [clip('deleted', 1), clip('removed', 5), clip('retained', 9), clip('steady', 13)]));
  const ours = planToValue(base);
  ours.tracks[0].clips.shift();
  shot(ours, 'retained').volume = 0.3;
  ours.tracks[0].clips.push(clip('user-added', 19, { attrs: {} }));
  const next = plan(track('main', [clip('deleted', 1, { src: 'replacement.mp4' }), clip('steady', 12)]));
  const r = mergeFilmValue(base, ours, next);
  assert.deepEqual(clips(r.value).map((c) => c.id), ['retained', 'steady', 'user-added']);
  assert.equal(shot(r.value, 'retained').volume, 0.3);
  assert.deepEqual(r.applied.sort(), ['removed', 'steady']);
  assert.deepEqual(r.kept.sort(), ['deleted', 'retained', 'user-added']);
  assert.match(r.notes.join(' '), /deleted.*deleted in Cut/);
  assert.match(r.notes.join(' '), /Removed removed/);
  assert.match(r.notes.join(' '), /retained.*user edited/);
  const resurrect = mergeFilmValue(base, ours, next, { requestResurrect: true });
  assert.equal(shot(resurrect.value, 'deleted').src, 'replacement.mp4');
  shot(next, 'deleted').src = 'deleted.mp4';
  shot(next, 'deleted').at = 2;
  assert.equal(shot(mergeFilmValue(base, ours, next, { requestResurrect: true }).value, 'deleted'), undefined);
});

test('new and shifted Trove clips spill without retiming a slowed user clip or each other', () => {
  const base = plan(track('main', [clip('slow', 0), clip('shifted', 8)], { title: 'Main' }));
  const ours = planToValue(base);
  Object.assign(shot(ours, 'slow'), { at: 2, speed: 0.5 });
  const next = plan(track('main', [clip('slow', 0), clip('new', 2), clip('shifted', 4)], { title: 'Main' }));
  const r = mergeFilmValue(base, ours, next);
  assert.deepEqual(shot(r.value, 'slow'), shot(ours, 'slow'));
  assert.notEqual(on(r.value, 'slow'), on(r.value, 'new'));
  assert.equal(on(r.value, 'new'), on(r.value, 'shifted'));
  assert.equal(shot(r.value, 'new').at, 2);
  assert.equal(shot(r.value, 'shifted').at, 4);
  assert.ok(r.value.tracks.indexOf(on(r.value, 'new')) > r.value.tracks.indexOf(on(r.value, 'slow')), 'spare track is below');
  for (const id of ['new', 'shifted']) assert.match(r.notes.join(' '), new RegExp(`Placed ${id} on a spare track`));
  checkNoOverlap(r.value);
});

test('hybrid placements cannot push one protected Cut clip into another', () => {
  const base = plan(track('main', [clip('a', 0), clip('b', 7)]));
  const ours = planToValue(base);
  shot(ours, 'a').at = 3;
  shot(ours, 'b').at = 6;
  const next = structuredClone(base);
  shot(next, 'a').time = [0, 5];
  const r = mergeFilmValue(base, ours, next);
  assert.equal(r.changed, false);
  assert.equal(r.value, ours);
  assert.match(r.notes.join(' '), /a.*Cut placement/);
  checkNoOverlap(r.value);
});

test('merges keyframes by name, prunes unused generated motion and preserves custom motion', () => {
  const body = 'from { scale: 1 } to { scale: 1.2 }';
  const base = plan(track('main', [clip('p', 1, { src: 'p.jpg', style: 'animation: p--scale 2s linear, p--translate 2s linear' }),
    clip('old', 4, { src: 'old.jpg', style: 'animation: old--scale 2s linear' })]));
  base.keyframes = { 'p--scale': body, 'p--translate': 'to { translate: 1px }', 'old--scale': body };
  const ours = planToValue(base);
  ours.keyframes['p--scale'] = 'to { scale: 1.5 }';
  ours.keyframes['custom'] = 'to { opacity: .5 }';
  ours.keyframes['user--translate'] = 'to { translate: 5px }';
  const next = structuredClone(base);
  next.keyframes['p--scale'] = 'to { scale: 1.8 }';
  next.keyframes['p--translate'] = 'to { translate: 4px }';
  next.tracks[0].clips.pop(); // The new plan still lists the now-unused old keyframe.
  const r = mergeFilmValue(base, ours, next);
  assert.deepEqual(r.value.keyframes, {
    'p--scale': 'to { scale: 1.5 }', 'p--translate': 'to { translate: 4px }', custom: 'to { opacity: .5 }', 'user--translate': 'to { translate: 5px }',
  });
  assert.deepEqual(r.conflicts, ['keyframes.p--scale']);
  const zero = mergeFilmValue(base, planToValue(base), { ...plan(track('main', [clip('replacement', 1)])), keyframes: undefined });
  assert.deepEqual(zero.value.keyframes, {}, 'explicitly tells filmHtml to remove the old keyframes');
});

test('repartitioning audio preserves the edited group without doubling playback', () => {
  const music = (...ends) => plan(track('music', ends.map((end, i) => {
    const start = ends[i - 1] ?? 0;
    return clip(i ? `song--audio-${i + 1}` : 'song', start, { src: 'song.mp3', time: [start, end],
      attrs: { 'data-trove': 'song', 'data-sound-role': 'music' } });
  })));
  for (const [base, next] of [[music(10, 20), music(20)], [music(20), music(10, 20)], [music(10, 20), music(8, 20)]]) {
    const ours = planToValue(base);
    clips(ours).at(-1).volume = 0.3;
    const result = mergeFilmValue(base, ours, next);
    assert.deepEqual(clips(result.value), clips(ours));
    assert.match(result.notes.join(' '), /audio.*song/);
    assert.equal(mergeFilmValue(next, result.value, next).changed, false);
    assert.deepEqual(clips(mergeFilmValue(base, planToValue(base), next).value), clips(next));
  }
});

test('an edited camera clip never plays over a new detached copy of its own sound', () => {
  const base = plan(track('main', [clip('cam', 0)]));
  const ours = planToValue(base);
  shot(ours, 'cam').volume = 0.4;
  const next = structuredClone(base);
  const link = { 'data-trove': 'cam', 'data-link': 'cam' };
  Object.assign(shot(next, 'cam'), { volume: 0, attrs: link });
  next.tracks.push(track('sfx', [0, 1].map((i) => clip(`cam--audio-${i + 1}`, i, {
    src: 'cam.mp4', sound: true, time: [i, i + 1], attrs: { ...link, 'data-sound-role': 'footage' },
  }))));
  const result = mergeFilmValue(base, ours, next);
  assert.deepEqual(clips(result.value), clips(ours));
  assert.equal(mergeFilmValue(next, result.value, next).changed, false);
});

test('removing photo motion cannot detach keyframes edited in Cut', () => {
  const base = plan(track('main', [clip('p', 0, { src: 'p.jpg', style: 'object-fit: contain; animation: p--scale 2s linear' })]));
  base.keyframes['p--scale'] = 'to { scale: 1.1 }';
  const ours = planToValue(base);
  ours.keyframes['p--scale'] = 'to { scale: 1.5 }';
  const next = structuredClone(base);
  next.keyframes = {};
  shot(next, 'p').style = 'object-fit: cover';
  const result = mergeFilmValue(base, ours, next);
  assert.match(shot(result.value, 'p').style, /animation: p--scale/);
  assert.match(shot(result.value, 'p').style, /object-fit: cover/);
  assert.deepEqual(result.value.keyframes, ours.keyframes);
  assert.ok(result.conflicts.includes('keyframes.p--scale'));
  assert.equal(mergeFilmValue(next, result.value, next).changed, false);
});

test('detects Trove films from track or clip attrs, not paths, user links or text mentions', () => {
  const value = { tracks: [{ clips: [clip('a', 0, { attrs: { title: 'data-autocut-revision', 'data-link': 'a' } })] }] };
  assert.equal(isTroveFilm('<!-- <body data-autocut-revision="5"> --><body title="data-autocut-revision">', value), false);
  assert.equal(isTroveFilm('<body DATA-AUTOCUT-REVISION="2">', value), true);
  assert.equal(isTroveFilm('', planToValue(plan(track('main', [clip('a', 0)])))), true);
  value.tracks[0].attrs = { 'data-autocut-revision': '2' };
  assert.equal(isTroveFilm('', value), true);
  delete value.tracks[0].attrs;
  shot(value, 'a').attrs['data-autocut-revision'] = '2';
  assert.equal(isTroveFilm('', value), true);
});

test('a no-change re-export leaves alone neighbours of a user clip whose length is unknown', () => {
  const base = plan(track('main', [clip('a', 0), clip('b', 6)]));
  const ours = planToValue(base);
  ours.tracks[0].clips.splice(1, 0, { src: 'mine.mp4', id: 'mine', at: 3 });
  const r = mergeFilmValue(base, ours, base);
  assert.equal(r.changed, false);
  assert.equal(r.value, ours);
  assert.deepEqual(r.notes, []);
});

test('the track holding most of a base track\'s clips stays that track, even when it is not the pure one', () => {
  const base = plan(track('main', [clip('a', 0), clip('b', 4), clip('c', 8)]), track('titles', [clip('t', 14), clip('u', 18)]));
  const ours = planToValue(base);
  const [main, titles] = ours.tracks;
  ours.tracks.unshift({ clips: main.clips.splice(1, 1) }); // lift b onto a track of its own
  main.clips.push(...titles.clips.splice(0, 1)); // and drop t onto main
  const next = structuredClone(base);
  next.tracks[0].clips.push(clip('new', 24));
  const r = mergeFilmValue(base, ours, next);
  assert.equal(on(r.value, 'new'), on(r.value, 'a'), 'the new main clip joins main');
  assert.notEqual(on(r.value, 'b'), on(r.value, 'a'));
  assert.equal(on(r.value, 't'), on(r.value, 'a'));
  assert.deepEqual(r.conflicts, []);
});

test('track attributes changed on different keys by each side are not a conflict', () => {
  const base = plan(track('main', [clip('a', 0)], { title: 'V1', 'data-autocut-revision': '1' }));
  const ours = planToValue(base);
  ours.tracks[0].attrs['data-user'] = 'mine';
  const next = structuredClone(base);
  next.tracks[0].attrs.title = 'Main';
  const r = mergeFilmValue(base, ours, next);
  assert.deepEqual(r.value.tracks[0].attrs, { title: 'Main', 'data-user': 'mine', 'data-autocut-revision': '1' });
  assert.deepEqual(r.conflicts, []);
});
