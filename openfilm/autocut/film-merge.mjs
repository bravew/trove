import { isDeepStrictEqual as equal } from 'node:util';

const REV = 'data-autocut-revision';
const BASE = 'data-autocut-base';
const TROVE = 'data-trove';
const LINK = 'data-link';
const has = (object, key) => Object.hasOwn(object ?? {}, key);
const record = (value) => value != null && typeof value === 'object' && !Array.isArray(value);
const keysOf = (...objects) => new Set(objects.flatMap((object) => Object.keys(object ?? {})));
const timing = ['at', 'time', 'speed', 'speedCurve'];
const at = (clip) => clip.at ?? 0;

/** Plan metadata (including fps and track labels) lives outside film.html. */
export function planToValue(plan) {
  if (!plan || !Array.isArray(plan.tracks)) throw new TypeError('Expected an OpenFilm plan or FilmValue');
  if (!Array.isArray(plan.size)) return structuredClone(plan);
  return structuredClone({
    stage: { w: plan.size[0], h: plan.size[1] },
    tracks: plan.tracks.map(({ clips, attrs }) => ({ clips, ...(attrs ? { attrs } : {}) })),
    keyframes: plan.keyframes,
  });
}

export function isTroveFilm(currentText, currentValue) {
  if (currentValue?.tracks.some((track) => has(track.attrs, REV)
    || track.clips.some((clip) => has(clip.attrs, REV) || has(clip.attrs, TROVE)))) return true;
  // Early exporters proposed a body marker, which OpenFilm does not expose in FilmValue.
  const body = currentText?.replace(/<!--[\s\S]*?-->|<(style|title)\b[^>]*>[\s\S]*?<\/\1\s*>/gi, '')
    .match(/<body\b((?:[^"'>]|"[^"]*"|'[^']*')*)>/i)?.[1];
  return Boolean(body && [...body.matchAll(/([^\s=]+)(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s]+))?/g)]
    .some((m) => m[1].toLowerCase() === REV));
}

const ms = (seconds) => Math.round(seconds * 1000) / 1000 || 0;
// Match the media clock spellings readFilm preserves even on clips without a Cut frame marker.
const mediaRates = [24, 25, 30, 48, 50, 60, 100, 120, ...[24, 30, 48, 60, 120].map((n) => n * 1000 / 1001)];
function mediaTime(seconds) {
  if (seconds === ms(seconds)) return seconds;
  for (const rate of mediaRates) {
    const frame = Math.round(seconds * rate) / rate;
    if (Math.abs(frame - seconds) < 1e-12 || seconds === Number(frame.toFixed(9))) return frame;
  }
  return ms(seconds);
}

function styleParts(style, film) {
  // Keep CSS fallback declarations and their order, not just the final value for a property.
  return film?.declarations?.(style ?? '') ?? (style ?? '').split(/;(?=(?:[^"']|"[^"]*"|'[^']*')*$)(?![^()]*\))/)
    .filter((part) => part.trim()).map((part) => {
      const colon = part.indexOf(':');
      return colon < 0 ? [part.trim().toLowerCase(), ''] : [part.slice(0, colon).trim().toLowerCase(), part.slice(colon + 1).trim()];
    });
}
const styleText = (entries) => entries.map(([key, value]) => value ? `${key}: ${value}` : key).join('; ');

function normal(value, film) {
  const copy = structuredClone(value);
  const checked = film?.readFilm?.(copy);
  if (checked && !checked.doc) throw new Error(`Cannot merge invalid OpenFilm value: ${checked.problems.join('; ')}`);
  const out = checked?.doc ?? copy;
  out.stage ??= { w: 1920, h: 1080 };
  if (!Object.keys(out.keyframes ?? {}).length) delete out.keyframes;
  else out.keyframes = Object.fromEntries(Object.entries(out.keyframes).map(([name, css]) => [name, css.trim()]));
  for (const track of out.tracks) {
    for (const flag of ['hidden', 'muted', 'locked']) if (!track[flag]) delete track[flag];
    if (!Object.keys(track.attrs ?? {}).length) delete track.attrs;
    for (const clip of track.clips) {
      // FilmValue read from HTML omits defaults that a JSON plan may spell explicitly.
      if (!checked) {
        clip.src = clip.src.replace(/\\/g, '/');
        const marked = Number(clip.attrs?.['data-openfilm-frame-cut']);
        if (!(marked >= 1 && marked <= 120)) {
          if (clip.at != null) clip.at = ms(clip.at);
          const kind = /\.(?:html?|avif|bmp|gif|heic|jpe?g|png|svg|webp)(?:[?#]|$)/i.test(clip.src);
          if (clip.time) clip.time = clip.time.map(kind ? ms : mediaTime);
        }
        for (const o of clip.overrides ?? []) {
          if (o.fade) o.fade = o.fade.map(ms);
          if (!o.at && Array.isArray(o.volume)) o.volume = o.volume.map(([t, v, ease]) => {
            const point = [ms(t), Math.round(v * 1e4) / 1e4];
            return ease && ease !== 'linear' ? [...point, ease] : point;
          });
        }
      }
      for (const [field, value] of Object.entries({ at: 0, speed: 1, volume: 1, stream: 1 })) {
        if (clip[field] === value) delete clip[field];
      }
      if (clip.box) {
        clip.box = Object.fromEntries(Object.entries(clip.box).filter(([field, value]) => field !== 'r' || ms(value))
          .map(([field, value]) => [field, ms(value)]));
      }
      if (clip.style) clip.style = styleText(styleParts(clip.style, film));
      if (!clip.style) delete clip.style;
      if (!clip.overrides?.length) delete clip.overrides;
      if (!Object.keys(clip.attrs ?? {}).length) delete clip.attrs;
    }
  }
  return out;
}

function withoutRevision(row) {
  const { attrs, ...other } = row;
  const rest = Object.fromEntries(Object.entries(attrs ?? {}).filter(([name]) => name !== REV && name !== BASE));
  return Object.keys(rest).length ? { ...other, attrs: rest } : other;
}
const semanticFilm = (value) => ({ ...value, tracks: value.tracks.map((track) => ({
  ...withoutRevision(track), clips: track.clips.map(withoutRevision),
})) });

/** Would only Trove be changing this film? Track/clip revision stamps are not user edits. */
export function isUntouched(currentValue, basePlan, { film } = {}) {
  return equal(semanticFilm(normal(currentValue, film)), semanticFilm(normal(planToValue(basePlan), film)));
}

function trackLabels(plan, track, index) {
  const meta = plan.tracks[index];
  return {
    role: meta.role ?? track.attrs?.['data-trove-role'] ?? track.attrs?.['data-autocut-role'],
    names: [meta.name, track.attrs?.title, track.attrs?.id].filter(Boolean),
  };
}

// One-to-one matching: identity labels first, then surviving clip membership, and only then a safe index fallback.
function matchTracks(base, side, basePlan, sidePlan, planned) {
  const homes = new Map(base.tracks.flatMap((track, i) => track.clips.map((clip) => [clip.id, i])));
  const labels = base.tracks.map((track, i) => trackLabels(basePlan, track, i));
  const pairs = [];
  side.tracks.forEach((track, i) => {
    const counts = new Map();
    for (const clip of track.clips) {
      if (homes.has(clip.id)) counts.set(homes.get(clip.id), (counts.get(homes.get(clip.id)) ?? 0) + 1);
    }
    const sideLabel = trackLabels(sidePlan, track, i);
    const total = [...counts.values()].reduce((sum, n) => sum + n, 0);
    base.tracks.forEach((prior, b) => {
      if (Boolean(track.captions) !== Boolean(prior.captions)) return;
      const label = labels[b];
      if (sideLabel.role && label.role && sideLabel.role !== label.role) return;
      const n = counts.get(b) ?? 0;
      const score = track.captions ? (track.captions.src === prior.captions.src ? 5 : 0)
        : sideLabel.role && sideLabel.role === label.role ? 5
          : sideLabel.names.some((name) => label.names.includes(name)) ? 4
            : n ? 2
              : b === i && (planned || !track.clips.length) ? 1 : 0;
      if (score) pairs.push({ i, b, n, score, pure: n === total });
    });
  });
  pairs.sort((a, b) => b.score - a.score || b.n - a.n || b.pure - a.pure || Math.abs(a.i - a.b) - Math.abs(b.i - b.b) || a.i - b.i || a.b - b.b);
  const found = new Map(), taken = new Set();
  for (const { i, b } of pairs) if (!found.has(i) && !taken.has(b)) {
    found.set(i, b);
    taken.add(b);
  }
  return found;
}

function clipIndex(value, trackKeys) {
  return new Map(value.tracks.flatMap((track, i) => track.clips.map((clip) => [clip.id, { clip, track: trackKeys[i] }])));
}

function overrideEntries(list) {
  // `n` addresses an individual match of the same selector in OpenFilm. Keep repeated entries too.
  const seen = new Map();
  return new Map((list ?? []).map((entry) => {
    const key = entry.at == null ? 'clip' : `${entry.at}${entry.n == null ? '' : ` [match ${entry.n}]`}`;
    const duplicate = seen.get(key) ?? 0;
    seen.set(key, duplicate + 1);
    return [duplicate ? `${key} [entry ${duplicate + 1}]` : key, entry];
  }));
}

function mergeRecord(b, o, n, label, pick) {
  const out = [];
  for (const key of keysOf(o, n, b)) {
    const value = pick(b?.[key], o?.[key], n?.[key], `${label}.${key}`);
    if (value !== undefined) out.push([key, value]);
  }
  return out.length ? Object.fromEntries(out) : undefined;
}

function mergeStyle(b, o, n, label, pick, film) {
  if (equal(b, o) || equal(b, n) || equal(o, n)) return pick(b, o, n, label);
  const group = (style) => {
    const out = new Map();
    for (const [key, value] of styleParts(style, film)) out.set(key, [...(out.get(key) ?? []), value]);
    return out;
  };
  const [base, ours, next] = [b, o, n].map(group);
  return styleText([...new Set([...ours.keys(), ...next.keys()])].flatMap((key) =>
    (pick(base.get(key), ours.get(key), next.get(key), `${label}.${key}`) ?? []).map((value) => [key, value]))) || undefined;
}

function mergeOverrides(b, o, n, label, pick) {
  const [base, ours, next] = [b, o, n].map(overrideEntries);
  const order = [...ours.keys()];
  let after = null;
  for (const name of next.keys()) {
    if (!ours.has(name)) order.splice(after === null ? order.length : order.indexOf(after) + 1, 0, name);
    after = name;
  }
  const out = order.flatMap((name) => {
    const [B, O, N] = [base.get(name), ours.get(name), next.get(name)];
    const path = `${label}[${name}]`;
    if (!O || !N) return pick(B, O, N, path) ?? [];
    const merged = [];
    for (const key of keysOf(O, N, B)) {
      const value = key === 'style' ? mergeRecord(B?.style, O.style, N.style, `${path}.style`, pick)
        : pick(B?.[key], O[key], N[key], `${path}.${key}`);
      if (value !== undefined) merged.push([key, value]);
    }
    return [Object.fromEntries(merged)];
  });
  out.sort((a, b) => Number(a.at != null) - Number(b.at != null));
  return out.length ? out : undefined;
}

function mergeClip(b, o, n, pick, film) {
  const fields = [];
  for (const key of keysOf(o, n, b)) {
    const label = `${o.id}.${key}`;
    const value = key === 'overrides' ? mergeOverrides(b.overrides, o.overrides, n.overrides, label, pick)
      : key === 'style' ? mergeStyle(b.style, o.style, n.style, label, pick, film)
        : key === 'box' && (o.box === undefined || n.box === undefined) ? pick(b.box, o.box, n.box, label)
          : key === 'box' || key === 'attrs' ? mergeRecord(b[key], o[key], n[key], label, pick)
            : pick(b[key], o[key], n[key], label);
    if (value !== undefined) fields.push([key, value]);
  }
  return Object.fromEntries(fields);
}

const isHead = (clip) => [clip.attrs?.[TROVE], clip.attrs?.[LINK]].some((id) => id && clip.id === `${id}-h`);
const clipGroup = (clip) => clip.attrs?.[LINK] || clip.attrs?.[TROVE] || clip.id;
function protectedGroups(base, ours, next, placementChanged, clipChanged, notes) {
  const aliases = new Map();
  for (const { clip } of base.values()) for (const key of [clip.id, clip.attrs?.[TROVE], clip.attrs?.[LINK]]) {
    if (key) aliases.set(key, clipGroup(clip));
  }
  const groupOf = (clip) => aliases.get(clip.id) ?? aliases.get(clip.attrs?.[LINK]) ?? aliases.get(clip.attrs?.[TROVE])
    ?? aliases.get(clip.id.replace(/(?:-b(?:-\d+)?)+$/, '')) ?? clipGroup(clip);
  const membership = (index) => {
    const out = new Map();
    for (const entry of index.values()) {
      const key = groupOf(entry.clip);
      if (!out.has(key)) out.set(key, []);
      out.get(key).push(entry);
    }
    return out;
  };
  const [before, current, wanted] = [base, ours, next].map(membership);
  const frozen = new Set();
  for (const [group, original] of before) {
    const present = current.get(group) ?? [];
    const planned = wanted.get(group) ?? [];
    const split = present.some(({ clip, track }) => !base.has(clip.id) && !isHead(clip) && (
      (clip.attrs?.[LINK] && aliases.has(clip.attrs[LINK]))
      || (clip.attrs?.[TROVE] && present.some((other) => other.clip.id !== clip.id && !isHead(other.clip)
        && other.track === track && other.clip.attrs?.[TROVE] === clip.attrs[TROVE]))
      || (clip.id !== clip.id.replace(/(?:-b(?:-\d+)?)+$/, '') && aliases.has(clip.id.replace(/(?:-b(?:-\d+)?)+$/, '')))
    ));
    const dissolve = [...original, ...planned].some(({ clip }) => isHead(clip))
      && original.some((entry) => !ours.has(entry.clip.id) || placementChanged(entry, ours.get(entry.clip.id)));
    // A chunk's id is positional, not a stable source interval. Mixing two partitions can play audio twice.
    const audio = (original.length > 1 || planned.length > 1)
      && [...original, ...planned].some(({ clip }) => clip.attrs?.['data-sound-role'])
      && (original.length !== planned.length || original.some(({ clip }) => !next.has(clip.id)
        || !equal(clip.time, next.get(clip.id).clip.time)))
      && original.some((entry) => !ours.has(entry.clip.id) || clipChanged(entry, ours.get(entry.clip.id)));
    if (split || dissolve || audio) {
      frozen.add(group);
      notes.push(split ? `Kept the user split of ${group} and all its pieces`
        : audio ? `Kept the edited audio group ${group} because its chunk boundaries changed`
          : `Kept the user-edited dissolve stretch ${group}`);
    }
  }
  return (clip) => frozen.has(groupOf(clip));
}

const animation = ([key]) => key === 'animation' || key === 'animation-name';
function animatedNames(clip, film) {
  const values = styleParts(clip.style, film).filter(animation).map(([, value]) => value);
  for (const override of clip.overrides ?? []) values.push(override.style?.animation, override.style?.animationName, override.split?.animation);
  return values.filter((value) => typeof value === 'string').flatMap((value) => value.match(/[\w-]+/g) ?? []);
}

function mergeKeyframes(b, o, n, clips, frozen, pick, film) {
  const present = new Set(clips.flatMap((clip) => animatedNames(clip, film)));
  const frozenNames = new Set(clips.filter(frozen).flatMap((clip) => animatedNames(clip, film)));
  const plannedIds = new Set([...b.tracks, ...n.tracks].flatMap((track) => track.clips.map((clip) => clip.id)));
  const planned = (name) => (has(b.keyframes, name) || has(n.keyframes, name))
    && [...name.matchAll(/--/g)].some(({ index }) => plannedIds.has(name.slice(0, index)));
  const entries = [];
  for (const name of keysOf(o.keyframes, n.keyframes, b.keyframes)) {
    if (planned(name) && !present.has(name)) continue;
    const [base, ours, next] = [b, o, n].map((value) => value.keyframes?.[name]);
    const merged = pick(base, ours, next, `keyframes.${name}`);
    // A kept clip can still reference a keyframe the new plan dropped with its old style or clip.
    const value = frozenNames.has(name) || (present.has(name) && next === undefined && ours === base) ? ours : merged;
    if (value !== undefined) entries.push([name, value]);
  }
  // filmHtml interprets undefined as "leave existing keyframes alone", not "remove them".
  return entries.length || o.keyframes ? Object.fromEntries(entries) : undefined;
}

function span(clip, film) {
  if (clip.time?.length !== 2) return Infinity; // No source duration is available in this synchronous merge.
  if (film?.clipSpan) return film.clipSpan(clip, undefined).length;
  return (clip.time[1] - clip.time[0]) / (clip.speed ?? 1);
}
const overlaps = (a, b) => a.start < b.end - 1e-8 && b.start < a.end - 1e-8;
const windowOf = (clip, film) => {
  const length = span(clip, film);
  return { start: at(clip), end: film?.clipEnd?.(clip, length) ?? at(clip) + length };
};
function clearTrack(clips, film) {
  const ordered = clips.map((clip) => windowOf(clip, film)).sort((a, b) => a.start - b.start);
  return ordered.every((window, i) => i === 0 || !overlaps(window, ordered[i - 1]));
}

function fitClip(clip, ours, theirs, stage, film, notes) {
  if (equal(clip, ours) || equal(clip, theirs)) return clip;
  const reads = (candidate) => {
    if (film?.readFilm) return Boolean(film.readFilm({ stage, tracks: [{ clips: [structuredClone(candidate)] }] }).doc);
    const fade = candidate.overrides?.find((o) => o.at == null)?.fade;
    return !fade || fade[0] + fade[1] <= span(candidate, film) + 1e-3;
  };
  if (reads(clip)) return clip;
  // Restore coupled properties before reverting the whole clip: e.g. a Trove trim that would cut off a user's fade.
  for (const fields of [timing, ['overrides'], ['src', 'sound', 'stream']]) {
    const restored = { ...clip };
    for (const field of fields) if (has(ours, field)) restored[field] = ours[field]; else delete restored[field];
    if (reads(restored)) {
      notes.push(`Kept ${clip.id}'s Cut ${fields.join('/')} because the combined changes would not read`);
      return restored;
    }
  }
  notes.push(`Kept ${clip.id} as edited in Cut because the combined changes would not read`);
  return ours;
}

function placeClips(rows, placements, film, notes) {
  const byId = new Map(rows.map((row) => [row.key, row]));
  for (const row of rows) row.windows = new Map();
  // A clip staying exactly where Cut has it cannot introduce an overlap, so it is never moved aside. That also
  // covers clips whose length is unknown here (no #t= end) and any overlap the user made by hand.
  const stays = (p) => p.ours && p.track === p.ours.track && equal(windowOf(p.clip, film), windowOf(p.ours.clip, film));
  const first = placements.filter((p) => p.protect || stays(p));
  // Reserve those intervals first. If a hybrid of two individually valid edits would run into another of them,
  // fall back to the exact placement in Cut instead of moving either clip.
  for (const { ours } of first) byId.get(ours.track).windows.set(ours.clip.id, windowOf(ours.clip, film));
  for (const p of first) {
    if (!stays(p)) {
      const window = windowOf(p.clip, film);
      if ([...byId.get(p.track).windows].some(([id, other]) => id !== p.clip.id && overlaps(window, other))) {
        const clip = { ...p.clip };
        for (const field of timing) if (has(p.ours.clip, field)) clip[field] = p.ours.clip[field]; else delete clip[field];
        p.clip = fitClip(clip, p.ours.clip, undefined, undefined, film, notes);
        p.track = p.ours.track;
        notes.push(`Kept ${p.clip.id}'s Cut placement to avoid overlapping another clip`);
      }
    }
    byId.get(p.ours.track).windows.delete(p.clip.id);
    const row = byId.get(p.track);
    row.windows.set(p.clip.id, windowOf(p.clip, film));
    row.clips.push(p.clip);
  }
  const spare = new Map();
  for (const p of placements.filter((p) => !first.includes(p))) {
    const home = byId.get(p.track);
    const window = windowOf(p.clip, film);
    const fits = (row) => [...row.windows.values()].every((other) => !overlaps(window, other));
    let row = home;
    if (!fits(home)) {
      if (!spare.has(home)) spare.set(home, []);
      const spares = spare.get(home);
      row = spares.find(fits);
      if (!row) {
        row = { clips: [], windows: new Map(), meta: Object.fromEntries(['hidden', 'muted', 'locked']
          .filter((flag) => home.meta[flag]).map((flag) => [flag, true])) };
        // Below its home track (the first section is on top), so what the user has there stays visible.
        rows.splice(rows.indexOf(spares.at(-1) ?? home) + 1, 0, row);
        spares.push(row);
      }
      notes.push(`Placed ${p.clip.id} on a spare track below at ${at(p.clip)}s to avoid an overlap`);
    }
    row.clips.push(p.clip);
    row.windows.set(p.clip.id, window);
  }
  for (const row of rows) row.clips.sort((a, b) => at(a) - at(b));
}

const trackMeta = ({ clips, ...meta }) => meta;

/** Synchronous and pure so this can run inside changeProjectFilm's retried callback. */
export function mergeFilmValue(basePlan, currentValue, newPlan, opts = {}) {
  const { film } = opts;
  const b = normal(planToValue(basePlan), film);
  const o = normal(currentValue, film);
  const newValue = planToValue(newPlan);
  const n = normal(newValue, film);
  const conflicts = new Set(), applied = new Set(), kept = new Set(), notes = [];
  const result = (value, changed) => ({ value, changed, conflicts: [...conflicts], applied: [...applied], kept: [...kept], notes });
  if (equal(o, n)) return result(currentValue, false);
  if (equal(semanticFilm(b), semanticFilm(o)) && n.tracks.every((track) => clearTrack(track.clips, film))) {
    for (const track of n.tracks) for (const clip of track.clips) applied.add(clip.id);
    const keyframes = mergeKeyframes(b, o, n, n.tracks.flatMap((t) => t.clips), () => false, (_b, _o, next) => next, film);
    return result({ ...newValue, keyframes: keyframes ?? (newValue.keyframes && {}) }, true);
  }

  const pick = (base, ours, next, label) => {
    if (equal(ours, base)) return next;
    if (!equal(ours, next) && !equal(next, base)) conflicts.add(label);
    return ours;
  };
  const baseKeys = b.tracks.map((_, i) => `base:${i}`);
  const keysFor = (side, sidePlan, tag) => {
    const matched = matchTracks(b, side, basePlan, sidePlan, tag === 'next');
    return side.tracks.map((_, i) => baseKeys[matched.get(i)] ?? `${tag}:${i}`);
  };
  const ourKeys = keysFor(o, currentValue, 'ours');
  const nextKeys = keysFor(n, newPlan, 'next');
  const trackMap = (value, keys) => new Map(keys.map((key, i) => [key, value.tracks[i]]));
  const [BT, OT, NT] = [trackMap(b, baseKeys), trackMap(o, ourKeys), trackMap(n, nextKeys)];
  const [B, O, N] = [clipIndex(b, baseKeys), clipIndex(o, ourKeys), clipIndex(n, nextKeys)];
  const rawO = clipIndex(currentValue, ourKeys);
  const placementChanged = (from, to) => from.track !== to.track || timing.some((field) => !equal(from.clip[field], to.clip[field]));
  const clipChanged = (base, ours) => placementChanged(base, ours) || !equal(withoutRevision(base.clip), withoutRevision(ours.clip));
  const frozen = protectedGroups(B, O, N, placementChanged, clipChanged, notes);
  const stage = pick(b.stage, o.stage, n.stage, 'stage');
  const revision = newPlan.revision == null ? undefined : String(newPlan.revision);
  const baseId = newPlan.tracks[0]?.attrs?.[BASE];
  const refreshRevision = (row, next, previous) => {
    const stamp = next?.attrs?.[REV] ?? (has(previous?.attrs, REV) ? revision ?? previous.attrs[REV] : undefined);
    return stamp === undefined ? row : { ...row, attrs: { ...row.attrs, [REV]: stamp, ...(baseId ? { [BASE]: baseId } : {}) } };
  };
  const common = (keys) => keys.filter((key) => BT.has(key) && OT.has(key) && NT.has(key));
  const [bo, oo, no] = [baseKeys, ourKeys, nextKeys].map(common);
  const chosen = pick(bo, oo, no, 'track order');
  let preceding = 0;
  const order = ourKeys.map((key) => oo.includes(key) ? chosen[preceding++] : key);
  for (const [i, key] of nextKeys.entries()) {
    if (OT.has(key)) continue;
    const after = nextKeys.slice(i + 1).find((k) => order.includes(k));
    const before = nextKeys.slice(0, i).findLast((k) => order.includes(k));
    order.splice(after ? order.indexOf(after) : before ? order.indexOf(before) + 1 : order.length, 0, key);
  }
  const rows = order.map((key) => {
    const [base, ours, next] = [BT.get(key), OT.get(key), NT.get(key)];
    const label = `track ${key}`;
    let meta = trackMeta(ours ?? next);
    if (base && ours && next) {
      const flags = [base, ours, next].map(({ clips, attrs, ...rest }) => rest);
      meta = mergeRecord(...flags, label, pick) ?? {};
      const attrs = mergeRecord(withoutRevision(base).attrs, withoutRevision(ours).attrs, withoutRevision(next).attrs, `${label}.attrs`, pick);
      if (attrs) meta.attrs = attrs;
    }
    return { key, meta: refreshRevision(meta, next, ours), clips: [],
      keepEmpty: (!base && Boolean(ours)) || Boolean(next && !next.clips.length) || Boolean(ours && !ours.clips.length)
        || Boolean(base && ours && !equal(trackMeta(withoutRevision(base)), trackMeta(withoutRevision(ours)))) };
  });
  const placements = [];
  for (const id of new Set([...O.keys(), ...B.keys(), ...N.keys()])) {
    const [base, ours, next] = [B.get(id), O.get(id), N.get(id)];
    const freeze = frozen((ours ?? base ?? next).clip);
    if (freeze) {
      if (ours) placements.push({ clip: rawO.get(id).clip, track: ours.track, ours, protect: true });
      kept.add(id);
      if (base && ours && next && timing.some((field) => !equal(base.clip[field], ours.clip[field])
        && !equal(base.clip[field], next.clip[field]) && !equal(ours.clip[field], next.clip[field]))) conflicts.add(`${id}.timing`);
      if (base && ours && next && base.track !== ours.track && base.track !== next.track && ours.track !== next.track) conflicts.add(`${id}.track`);
    } else if (!base && ours) {
      placements.push({ clip: rawO.get(id).clip, track: ours.track, ours, protect: true });
      kept.add(id);
      if (next && clipChanged(ours, next)) {
        conflicts.add(`${id}.id`);
        notes.push(`Kept the user-added clip ${id}; the new Trove clip uses the same id`);
      }
    } else if (!ours && next) {
      if (base && !(opts.requestResurrect && !equal(withoutRevision({ ...base.clip, at: undefined }), withoutRevision({ ...next.clip, at: undefined })))) {
        kept.add(id);
        notes.push(`Kept ${id} deleted in Cut`);
      } else placements.push({ ...next, protect: false });
    } else if (base && ours && !next) {
      const changedMotion = [...keysOf(b.keyframes, o.keyframes)].some((name) => name.startsWith(`${id}--`) && b.keyframes?.[name] !== o.keyframes?.[name]);
      if (clipChanged(base, ours) || changedMotion) {
        placements.push({ clip: rawO.get(id).clip, track: ours.track, ours, protect: true });
        kept.add(id);
        notes.push(`Kept ${id}, which Trove removed but the user edited in Cut`);
      } else {
        applied.add(id);
        notes.push(`Removed ${id}: Trove dropped it and it was unchanged in Cut`);
      }
    } else if (base && ours && next) {
      const edited = clipChanged(base, ours);
      if (edited) kept.add(id);
      const candidate = mergeClip(withoutRevision(base.clip), withoutRevision(ours.clip), withoutRevision(next.clip), pick, film);
      // A Cut keyframe edit also owns its animation reference. Keep the other CSS changes from Trove.
      if (candidate.style !== ours.clip.style) {
        const names = new Set(animatedNames(candidate, film));
        const lost = animatedNames({ style: ours.clip.style }, film).filter((name) => !names.has(name)
          && has(o.keyframes, name) && o.keyframes[name] !== b.keyframes?.[name]);
        if (lost.length) {
          candidate.style = styleText([...styleParts(candidate.style, film).filter((entry) => !animation(entry)),
            ...styleParts(ours.clip.style, film).filter(animation)]);
          for (const name of lost) conflicts.add(`keyframes.${name}`);
          kept.add(id);
        }
      }
      const clip = refreshRevision(fitClip(candidate, withoutRevision(ours.clip), withoutRevision(next.clip), stage, film, notes), next.clip, ours.clip);
      const track = pick(base.track, ours.track, next.track, `${id}.track`);
      placements.push({ clip: equal(clip, ours.clip) ? rawO.get(id).clip : clip, track, ours, protect: edited });
    }
  }

  placeClips(rows, placements, film, notes);
  const tracks = rows.filter((row) => row.clips.length || row.keepEmpty).map((row) => ({ clips: row.clips, ...row.meta }));
  const keyframes = mergeKeyframes(b, o, n, tracks.flatMap((track) => track.clips), frozen, pick, film);
  const value = { stage, tracks, ...(keyframes === undefined ? {} : { keyframes }) };
  const normalized = normal(value, film);
  if (equal(o, normalized)) return result(currentValue, false);
  const clipDiff = new Map(normalized.tracks.flatMap((track) => track.clips.map((clip) => [clip.id, clip])));
  for (const p of placements) {
    if (!p.ours && !O.has(p.clip.id) || (p.ours && (p.track !== p.ours.track || !equal(clipDiff.get(p.clip.id), p.ours.clip)))) applied.add(p.clip.id);
  }
  return result(value, true);
}
