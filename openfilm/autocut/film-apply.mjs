import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const REVISION = 'data-autocut-revision';

/** Legacy films have no stamp. Mixed stamps are not a safe merge base. */
export function baseStamp(value) {
  const ids = new Set(value?.tracks.map((track) => track.attrs?.['data-autocut-base']).filter(Boolean));
  return ids.size > 1 ? null : ids.values().next().value;
}

/** A plan as the film library takes a film. The track names go to the project's settings, not the film. */
export const filmValue = (plan) => structuredClone({
  stage: { w: plan.size[0], h: plan.size[1] },
  tracks: plan.tracks.map(({ clips, attrs }) => ({ clips, ...(attrs ? { attrs } : {}) })),
  keyframes: plan.keyframes ?? {},
});

/** The same film as its file is read back, so a value Studio has rewritten compares equal. */
const written = (film, value) => film.readFilmFile(film.filmHtml(value, '')).value;
const stable = (value) => JSON.stringify(value, (_key, x) => (x && typeof x === 'object' && !Array.isArray(x)
  ? Object.fromEntries(Object.entries(x).sort(([a], [b]) => (a < b ? -1 : 1))) : x));
const same = (film, a, b) => stable(written(film, a)) === stable(written(film, b));

const isEmpty = (current) => current.value && !current.value.tracks.some((track) => track.clips.length);

/** A film for `timelines/<name>/`: its files are two folders up. */
function inTimeline(value) {
  const moved = (address) => (/^(?:[a-z][a-z0-9+.-]*:|\/|#)/i.test(address) ? address : `../../${address}`);
  const css = (text) => text.replace(/url\(\s*(["']?)(.*?)\1\s*\)/g, (_all, quote, address) => `url(${quote}${moved(address)}${quote})`);
  const styled = (row) => (typeof row.style === 'string' ? { ...row, style: css(row.style) } : row);
  return {
    ...value,
    tracks: value.tracks.map((track) => ({
      ...track,
      clips: track.clips.map((clip) => ({
        ...styled(clip), src: moved(clip.src),
        ...(clip.overrides ? { overrides: clip.overrides.map(styled) } : {}),
      })),
    })),
  };
}

/** The editor's frame rate and track names, for a film just made. */
async function nameTracks(film, root, plan) {
  const fps = film.FRAME_RATES.find((rate) => Math.abs(rate - plan.fps) < 0.01);
  await film.patchProjectSettings(root, {
    ...(fps ? { fps } : {}),
    trackNames: plan.tracks.map((track, index) => ({ name: track.name, index, clips: track.clips.map((clip) => clip.id) })),
  });
}

/** Write the plan as a timeline of its own, beside a film that must not be touched. */
async function newTimeline(film, root, plan, name) {
  const value = inTimeline(filmValue(plan));
  await mkdir(join(root, 'timelines'), { recursive: true });
  for (let n = 1; ; n++) {
    const folder = `timelines/${name}${n > 1 ? `-${n}` : ''}`;
    const path = `${folder}/film.html`;
    try { await mkdir(join(root, folder)); }
    catch (e) {
      if (e.code !== 'EEXIST') throw e;
      const there = await film.readProjectFilm(join(root, folder));
      // The same export again: that timeline is already the answer.
      if (there.value && same(film, there.value, value)) return { action: 'unchanged', film: path };
      continue;
    }
    await film.changeProjectFilm(join(root, folder), () => ({ value }));
    await nameTracks(film, join(root, folder), plan);
    return { action: 'timeline', film: path };
  }
}

/**
 * Put a plan in a project's film without losing an edit made there.
 * `base` is the plan last applied to this film (null: unknown); `merge` is film-merge.mjs when it is there.
 * Returns { action, film, conflicts, notes, applied }: `applied` says the plan is now this film's base.
 */
export async function applyPlan({ film, root, plan, base = null, merge = null, target }) {
  const aside = async (name, why) => ({ conflicts: [], notes: why ? [why] : [], applied: false, ...await newTimeline(film, root, plan, name) });
  if (target && target !== film.FILM_FILE) {
    if (!/^[\p{L}\p{N}][\p{L}\p{N} _-]{0,59}$/u.test(target)) throw new Error('target is film.html or the name of a new timeline (letters, numbers, spaces, - and _).');
    return aside(target);
  }
  const next = filmValue(plan);
  let result;
  await film.changeProjectFilm(root, (value, current) => {
    // Runs again when the film changes meanwhile, so each try starts over.
    result = { action: 'unchanged', film: film.FILM_FILE, conflicts: [], notes: [], applied: true };
    if (!current.text.trim() || (!base && isEmpty(current))) {
      result.action = 'created';
      return { value: next };
    }
    result = null;
    if (!current.value || !base) return null;
    const ours = current.value.tracks.some((track) => track.attrs?.[REVISION] !== undefined || track.clips.some((clip) => clip.attrs?.['data-trove']));
    // Recheck inside Studio's retry loop in case another export won the write.
    const stamp = baseStamp(value);
    if (!ours || stamp === null || stamp !== baseStamp(base)) return null;
    // Before content stamps, an interrupted export left only the storyboard revision as evidence.
    if (!stamp && value.tracks.some(({ attrs }) => attrs?.[REVISION] != null && attrs[REVISION] !== String(base.revision))) return null;
    if (same(film, value, filmValue(base))) {
      const action = same(film, value, next) ? 'unchanged' : 'updated';
      result = { action, film: film.FILM_FILE, conflicts: [], notes: [], applied: true };
      return action === 'updated' ? { value: next } : null;
    }
    if (!merge) return null;
    const merged = merge.mergeFilmValue(base, value, plan, { film });
    result = { action: merged.changed ? 'merged' : 'unchanged', film: film.FILM_FILE, conflicts: merged.conflicts, notes: merged.notes, applied: true };
    return merged.changed ? { value: merged.value } : null;
  });
  if (!result) return aside(`trove-r${plan.revision}`, 'film.html has edits this export cannot merge, so it was left as it is.');
  if (result.action === 'created') await nameTracks(film, root, plan);
  return result;
}
