// The frame rules of the ffmpeg preview (picture.py and soundtrack.py), ported.
// A test compares the two, so change them together.
import type {BookendPick as ScenePick, BookendSpec as Scene} from './bookend.js';

// An opening or closing scene on a main-track title. bookend.js draws it.
// A pick also says which footage it is, so that the export can copy it.
export type BookendPick = ScenePick & {media: string; start: number};
export type BookendSpec = Omit<Scene, 'picks'> & {cover_id?: string; picks: BookendPick[]};

export type Item = {
  id: string;
  type: 'clip' | 'photo' | 'broll' | 'map' | 'title';
  at: number;
  frames: number;
  media?: string;
  in?: string | number;
  text?: string;
  bookend?: BookendSpec;
  treatment?: string;
  move?: string;
  focus?: [number, number] | null;
  panels?: string[];
  layout?: string;
  gain?: number;
  mute?: boolean;
  sound?: 'lead' | 'under';
  transition?: {kind: string; frames?: number; style?: string} | null;
};
export type Track = {id: string; kind: string; role?: string; enabled?: boolean; items?: Item[]};
export type Loop = {frames: number; style?: string};
export type Timeline = {
  rate: string | number;
  size: [number, number];
  tracks: Track[];
  color_hash?: string;
  features?: {loop?: Loop | null; uneven_rates?: string; gallery?: unknown; title_font?: unknown};
};
export type Seen = [number, number];
export type Segment = {
  start: number;
  frames: number;
  a: string | null;
  b: string | null;
  fadeStart: number;
  fadeFrames: number;
  texts: string[];
};

export const fraction = (value: string | number): number => {
  const [num, den] = String(value).split('/');
  return Number(num) / Number(den ?? 1);
};

const visible = (timeline: Timeline, kind: string) =>
  timeline.tracks.filter((track) => track.enabled !== false && track.kind === kind);

export const mainTrack = (timeline: Timeline): Track => {
  const tracks = visible(timeline, 'video');
  const found = tracks.find((t) => t.role === 'main') ?? tracks.find((t) => !t.role);
  if (!found) throw new Error('timeline.json has no enabled main video track');
  return found;
};

export const itemsById = (timeline: Timeline): Map<string, Item> =>
  new Map(timeline.tracks.flatMap((track) => track.items ?? []).map((item) => [item.id, item]));

const dissolveFrames = (item: Item): number =>
  item.transition?.kind === 'dissolve' ? (item.transition.frames ?? 0) : 0;

// Frames each item is seen before and after its own range, because of a dissolve or the loop.
export const reach = (timeline: Timeline): Map<string, Seen> => {
  const found = new Map<string, Seen>();
  for (const track of visible(timeline, 'video')) {
    let previous: Item | null = null;
    for (const item of track.items ?? []) {
      const length = dissolveFrames(item);
      found.set(item.id, [0, 0]);
      if (length && previous && previous.at + previous.frames === item.at) {
        found.get(item.id)![0] = Math.floor(length / 2);
        found.get(previous.id)![1] = length - Math.floor(length / 2);
      }
      previous = item;
    }
  }
  const loop = timeline.features?.loop;
  const main = mainTrack(timeline).items ?? [];
  if (loop && main.length) {
    found.get(main[0]!.id)![0] = Math.floor(loop.frames / 2);
    found.get(main[main.length - 1]!.id)![1] = loop.frames - Math.floor(loop.frames / 2);
  }
  return found;
};

type Span = {start: number; end: number; a: string; b: string | null; fadeStart: number; fadeFrames: number};

// Picture and title spans of one track, with dissolves centred on their cut.
const trackSpans = (track: Track, base: boolean) => {
  const pictures: Span[] = [];
  const texts: {start: number; end: number; id: string}[] = [];
  let previous: Item | null = null;
  for (const item of track.items ?? []) {
    if (item.type === 'title' && !base) {
      texts.push({start: item.at, end: item.at + item.frames, id: item.id});
      continue;
    }
    let start = item.at;
    const end = item.at + item.frames;
    const length = dissolveFrames(item);
    if (length && previous && previous.at + previous.frames === start) {
      const from = start - Math.floor(length / 2);
      pictures[pictures.length - 1]!.end = from;
      pictures.push({start: from, end: from + length, a: previous.id, b: item.id, fadeStart: from, fadeFrames: length});
      start = from + length;
    }
    pictures.push({start, end, a: item.id, b: null, fadeStart: 0, fadeFrames: 0});
    previous = item;
  }
  return {pictures: pictures.filter((span) => span.end > span.start), texts};
};

// Later tracks cover earlier ones. A title on an upper track is drawn over the picture.
export const flatten = (timeline: Timeline): Segment[] => {
  const base = mainTrack(timeline);
  const layers = visible(timeline, 'video').map((track) => trackSpans(track, track === base));
  const pictures = layers.flatMap((layer) => layer.pictures);
  const texts = layers.flatMap((layer) => layer.texts);
  const end = Math.max(0, ...pictures.map((s) => s.end), ...texts.map((s) => s.end));
  const edges = new Set([0, end]);
  for (const span of [...pictures, ...texts]) {
    for (const edge of [span.start, span.end]) if (edge > 0 && edge < end) edges.add(edge);
  }
  const ordered = [...edges].sort((x, y) => x - y);
  const segments: Segment[] = [];
  const same = (s: Segment) => JSON.stringify([s.a, s.b, s.fadeStart, s.fadeFrames, s.texts]);
  for (let index = 0; index + 1 < ordered.length; index++) {
    const start = ordered[index]!;
    const stop = ordered[index + 1]!;
    let shown: Span | undefined;
    for (let layer = layers.length - 1; layer >= 0 && !shown; layer--) {
      shown = layers[layer]!.pictures.find((s) => s.start <= start && start < s.end);
    }
    const segment: Segment = {
      start,
      frames: stop - start,
      a: shown?.a ?? null,
      b: shown?.b ?? null,
      fadeStart: shown?.fadeStart ?? 0,
      fadeFrames: shown?.fadeFrames ?? 0,
      texts: texts.filter((s) => s.start <= start && start < s.end).map((s) => s.id),
    };
    const previous = segments[segments.length - 1];
    if (previous && same(previous) === same(segment)) previous.frames += segment.frames;
    else segments.push(segment);
  }
  return segments;
};

export const programmeFrames = (timeline: Timeline): number => {
  const last = flatten(timeline).at(-1);
  return last ? last.start + last.frames : 0;
};

// Everything that decides the mixed sound. The export records it, so a later
// edit that would need another mix is noticed. export_remotion.py builds the same.
export const soundSignature = (timeline: Timeline): unknown[] => {
  const tracks = [mainTrack(timeline), ...visible(timeline, 'audio')];
  const items = tracks.flatMap((track) =>
    (track.items ?? [])
      .filter((i) => i.media)
      .map((i) => [track.role ?? null, i.media, i.in ?? null, i.at, i.frames, dissolveFrames(i), i.gain ?? null, Boolean(i.mute), i.sound ?? null]),
  );
  return [programmeFrames(timeline), items];
};

// What decides a scene's copied media. Words, theme and motion are drawn live.
export const bookendSignature = (spec: BookendSpec): unknown[] => [
  spec.cover ? (spec.cover_id ?? null) : null,
  spec.picks.map((p) => [p.media, p.kind, p.start, p.seconds]),
];

// For each snapshot, the main shot and programme frame that freeze behind it.
export const beneath = (timeline: Timeline, item: Item): {item: Item; frame: number} | null => {
  const main = mainTrack(timeline).items ?? [];
  const over = main.find((m) => m.id !== item.id && m.at <= item.at && item.at < m.at + m.frames);
  if (over) return {item: over, frame: item.at};
  const before = main.find((m) => m.at + m.frames === item.at);
  return before ? {item: before, frame: item.at - 1} : null;
};

// Galleries without a scene of their own take the theme's scenes in turn, so an earlier one decides this one.
const galleryTurn = (timeline: Timeline, item: Item): number =>
  [...itemsById(timeline).values()].filter(
    (other) =>
      other.treatment === 'gallery' && !other.layout && (other.at < item.at || (other.at === item.at && other.id < item.id)),
  ).length;

// Everything in timeline.json that decides a baked snapshot clip.
export const snapshotSignature = (timeline: Timeline, item: Item): unknown[] => {
  const seen = reach(timeline);
  const under = item.treatment === 'snapshot' ? beneath(timeline, item) : null; // only a snapshot shows the shot behind it
  const u = under?.item;
  return [
    item.media ?? null,
    item.frames,
    item.move ?? null,
    item.focus ?? null,
    seen.get(item.id) ?? [0, 0],
    under && u
      ? [
          u.type,
          u.media ?? null,
          u.in ?? null,
          under.frame - u.at,
          u.frames,
          u.text ?? null,
          u.move ?? null,
          u.focus ?? null,
          u.treatment ?? null,
          seen.get(u.id) ?? [0, 0],
        ]
      : null,
    ...(item.treatment === 'collage' || item.treatment === 'gallery' ? [item.panels ?? null, item.layout ?? null] : []),
    ...(item.treatment === 'gallery'
      ? [timeline.features?.gallery ?? null, timeline.features?.title_font ?? null, galleryTurn(timeline, item)]
      : []),
  ];
};
