import assert from 'node:assert/strict';
import { mkdir, mkdtemp, readdir, readFile, rm, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { after, test } from 'node:test';
import { ensurePythonRuntime, PYTHON_RUNTIME_REF } from '../autocut/runtime-fetch.mjs';

const made = [];
const temp = async () => { const dir = await mkdtemp(path.join(os.tmpdir(), 'trove-python-')); made.push(dir); return dir; };
after(() => Promise.all(made.map((dir) => rm(dir, { recursive: true, force: true }))));

const media = 'skills/media/';
const wanted = {
  'trove-auto-cut/scripts/uv.lock': 'lock', 'trove-auto-cut/scripts/roughcut/cli.py': 'cli', 'trove-auto-cut/assets/labels/label.html': 'page',
  'trove-auto-cut/SKILL.md': 'guide', 'trove-auto-cut/references/music.md': 'music', 'trove-video-mapview/references/credits.md': 'credits',
  'trove-ffmpeg/scripts/a.py': 'a', 'trove-ffmpeg/SKILL.md': 'skill', 'trove-cinetic-studio/scripts/rhythm.py': 'beat',
};
const unwanted = {
  'trove-auto-cut/scripts/../../x.py': 'no', 'trove-auto-cut/scripts-old/x.py': 'no',
  'trove-cinetic-studio/scripts/other.py': 'no', 'trove-voice-dub/scripts/x.py': 'no',
};

const github = (files, requested = []) => async (url) => {
  requested.push(url);
  if (url.startsWith('https://api.github.com/')) {
    const tree = Object.entries(files).map(([name, body]) => ({ type: 'blob', mode: '100644', size: Buffer.byteLength(body), path: media + name }));
    return new Response(JSON.stringify({ tree, truncated: false }));
  }
  return new Response(files[url.split(media)[1]]);
};

test('the rough-cut code is downloaded in the layout the installer makes', async () => {
  const plugin = await temp();
  const destDir = path.join(plugin, 'python-runtime');
  await mkdir(destDir);
  await writeFile(path.join(destDir, 'half'), 'an interrupted copy');
  const requested = [];

  const result = await ensurePythonRuntime({ destDir, fetchImpl: github({ ...wanted, ...unwanted }, requested) });

  assert.deepEqual([result.ok, result.source], [true, 'github'], result.lines.join('\n'));
  const files = (await readdir(destDir, { recursive: true, withFileTypes: true })).filter((entry) => entry.isFile())
    .map((entry) => path.relative(destDir, path.join(entry.parentPath, entry.name)).split(path.sep).join('/')).sort();
  assert.deepEqual(files, Object.keys(wanted).map((name) => name.replace(/^trove-auto-cut\//, '')).sort());
  assert.equal(await readFile(path.join(destDir, 'trove-cinetic-studio/scripts/rhythm.py'), 'utf8'), 'beat');
  assert.ok(requested.every((url) => url.includes(PYTHON_RUNTIME_REF)));
  assert.deepEqual(await readdir(plugin), ['python-runtime']);

  const again = await ensurePythonRuntime({ destDir, fetchImpl: () => assert.fail('no second download') });
  assert.deepEqual([again.ok, again.source], [true, 'bundled']);
});

test('a failed or incomplete download is a reply and leaves nothing behind', async () => {
  const { 'trove-auto-cut/scripts/uv.lock': _, ...incomplete } = wanted;
  for (const fetchImpl of [github(incomplete), async () => new Response('no', { status: 403 })]) {
    const plugin = await temp();
    const result = await ensurePythonRuntime({ destDir: path.join(plugin, 'python-runtime'), fetchImpl });
    assert.equal(result.ok, false);
    assert.match(result.lines.at(-1), /could not be downloaded/);
    assert.deepEqual(await readdir(plugin), []);
  }
});
