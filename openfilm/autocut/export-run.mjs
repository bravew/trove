import { createHash, randomUUID } from 'node:crypto';
import { mkdir, readFile, rename, rm, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { applyPlan, baseStamp } from './film-apply.mjs';
import { jobFolder, python } from './uv-env.mjs';

const readJson = async (path) => {
  try { return JSON.parse(await readFile(path, 'utf8')); }
  catch (e) { if (e.code === 'ENOENT') return null; throw e; }
};
async function writeJson(path, value) {
  await mkdir(dirname(path), { recursive: true });
  const tmp = `${path}.${randomUUID()}.tmp`;
  try {
    await writeFile(tmp, `${JSON.stringify(value, null, 2)}\n`, { flag: 'wx' });
    await rename(tmp, path);
  } finally {
    await rm(tmp, { force: true });
  }
}
const merger = async () => {
  try { return await import('./film-merge.mjs'); }
  catch (e) { if (e.code === 'ERR_MODULE_NOT_FOUND') return null; throw e; }
};

export async function publishPlan({ film, root, folder, plan, target }) {
  if (target && target !== film.FILM_FILE) return applyPlan({ film, root, plan, target });
  const basePath = join(folder, 'openfilm', 'base-plan.json');
  const staged = (id) => join(folder, 'openfilm', `pending-${id}.json`);
  let kept = await readJson(basePath);
  // The film is the commit point. Cut can edit it before we restart, so compare stamps, not bytes.
  const current = baseStamp((await film.readProjectFilm(root)).value);
  if (current && current !== baseStamp(kept) && /^[a-f0-9]{64}$/.test(current)) {
    const pending = await readJson(staged(current));
    if (pending?.projectRoot === plan.projectRoot && baseStamp(pending) === current) {
      await rename(staged(current), basePath);
      kept = pending;
    }
  }
  const base = kept?.projectRoot === plan.projectRoot ? kept : null;
  // Subtitle and mix changes need not advance the storyboard revision. Ignore transient build notes.
  const { projectRoot, jobDir, revision, size, fps, tracks, keyframes } = plan;
  const id = createHash('sha256').update(JSON.stringify({ projectRoot, jobDir, revision, size, fps, tracks, keyframes })).digest('hex');
  const stamped = { ...plan, tracks: tracks.map((track) => ({ ...track, attrs: { ...track.attrs, 'data-autocut-base': id } })) };
  await writeJson(staged(id), stamped);
  const result = await applyPlan({ film, root, plan: stamped, base, merge: await merger() });
  if (result.applied) await rename(staged(id), basePath);
  else await rm(staged(id), { force: true });
  return result;
}

const SAID = {
  created: 'Made', updated: 'Updated', merged: 'Merged the new cut with your edits in',
  unchanged: 'Already up to date:', timeline: 'Made a separate timeline:',
};

export async function exportFilm({ job, target }, context) {
  const root = context.project;
  if (!root) return { ok: false, usage: true, lines: ['Run this inside an OpenFilm project: the film is written there.'] };
  const folder = jobFolder(job, { cwd: context.cwd, project: root });
  const built = await python(['-m', 'trove_openfilm.build', '--job', folder, '--project', root], { cwd: root, say: context.say, signal: context.signal });
  if (!built.ok) return { ok: false, lines: ['The film could not be prepared.', ...built.errors.slice(-5)] };
  const plan = await readJson(JSON.parse(built.lines.at(-1)).path);

  const { library } = await import('openfilm/plugin-command');
  const result = await publishPlan({ film: await library('film'), root, folder, plan, target });
  if (result.conflicts.length) {
    await writeJson(join(folder, 'exports', `r${String(plan.revision).padStart(3, '0')}`, 'openfilm', 'plan.json'), plan);
  }
  return {
    ok: true,
    lines: [
      `${SAID[result.action]} ${result.film}`,
      ...result.notes, ...plan.notes.map((note) => `Note: ${note}`),
      ...result.conflicts.map((conflict) => `Kept your edit: ${conflict}`),
    ],
    data: { action: result.action, film: result.film, conflicts: result.conflicts, notes: plan.notes, fps: plan.fps },
  };
}
