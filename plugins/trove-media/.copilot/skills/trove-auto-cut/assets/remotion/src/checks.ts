// Is the prepared media still right for the timeline.json of this moment?
import type {AlbumScene} from './album.js';
import {beneath, bookendSignature, flatten, fraction, itemsById, snapshotSignature, soundSignature} from './timeline.ts';
import type {Item, Timeline} from './timeline.ts';

export type VideoCopy = {media: string; file: string; start: string; frames: number};
export type PhotoCopy = {media: string; file: string; size: [number, number]};
export type BakedCopy = {file: string; head: number; frames: number; signature: unknown[]; bookend?: unknown};
// `picks` follows the scene's picks; `video` starts at the pick's own start and holds `frames` frames.
export type BookendCopy = {picks: {file: string; video?: string; frames?: number}[]; cover?: string; signature: unknown[]};
export type AlbumCopy = {scene: AlbumScene; signature: unknown[]};
export type Manifest = {
  rate: string | number;
  size: [number, number];
  frame: [number, number];
  colour: string | null;
  videos: Record<string, VideoCopy>;
  photos: Record<string, PhotoCopy>;
  baked: Record<string, BakedCopy>;
  albums?: Record<string, AlbumCopy>;
  bookends?: Record<string, BookendCopy>;
  sound: {file: string; signature: unknown[]};
};

// The frames an item is on screen, counted from its first; dissolves reach outside it.
export type Need = [number, number];

export const needs = (timeline: Timeline): Map<string, Need> => {
  const items = itemsById(timeline);
  const found = new Map<string, Need>();
  for (const segment of flatten(timeline)) {
    for (const id of [segment.a, segment.b]) {
      if (!id) continue;
      const low = segment.start - items.get(id)!.at;
      const high = low + segment.frames;
      const known = found.get(id);
      found.set(id, known ? [Math.min(low, known[0]), Math.max(high, known[1])] : [low, high]);
    }
  }
  return found;
};

export const isMovie = (item: Item): boolean =>
  item.type === 'clip' || item.type === 'broll' || item.type === 'map' || item.treatment === 'snapshot' || item.treatment === 'collage' ||
  item.treatment === 'gallery';

// The file and the frame of it that shows the item's first frame, or why there is none.
export const movieOf = (
  timeline: Timeline,
  manifest: Manifest,
  item: Item,
  [low, high]: Need,
): {file: string; first: number} | {problem: string} => {
  let file: string;
  let first: number;
  let frames: number;
  if (item.type === 'photo') {
    const baked = manifest.baked[item.id];
    const scene = item.treatment === 'snapshot' ? beneath(timeline, item)?.item.bookend : undefined;
    if (
      !baked ||
      JSON.stringify(baked.signature) !== JSON.stringify(snapshotSignature(timeline, item)) ||
      JSON.stringify(baked.bookend ?? null) !== JSON.stringify(scene ?? null)
    ) {
      return {problem: `${item.id}: the snapshot clip is out of date`};
    }
    ({file, head: first, frames} = baked);
  } else {
    const copy = manifest.videos[item.id];
    if (!copy || copy.media !== item.media) return {problem: `${item.id}: there is no copy of its footage`};
    const offset = (fraction(item.in ?? 0) - fraction(copy.start)) * fraction(timeline.rate);
    // A copy holds whole timeline frames, so another phase needs a new copy.
    if (Math.abs(offset - Math.round(offset)) > 1e-4) return {problem: `${item.id}: its new In needs a new copy`};
    ({file, frames} = copy);
    first = Math.round(offset);
  }
  if (first + low < 0 || first + high > frames) return {problem: `${item.id}: it now reaches outside its copy`};
  return {file, first};
};

// The scene of a gallery that album.js draws, why it cannot be used, or null for any other item.
export const albumOf = (timeline: Timeline, manifest: Manifest, item: Item): {scene: AlbumScene} | {problem: string} | null => {
  const album = item.treatment === 'gallery' ? manifest.albums?.[item.id] : undefined;
  if (!album) return null;
  if (JSON.stringify(album.signature) !== JSON.stringify(snapshotSignature(timeline, item))) {
    return {problem: `${item.id}: the gallery is out of date`};
  }
  return {scene: album.scene};
};

// The media of an opening or closing scene, why it cannot be used, or null for any other item.
export const bookendOf = (manifest: Manifest, item: Item): {copy: BookendCopy} | {problem: string} | null => {
  if (item.type !== 'title' || !item.bookend) return null;
  const copy = manifest.bookends?.[item.id];
  if (!copy || JSON.stringify(copy.signature) !== JSON.stringify(bookendSignature(item.bookend))) {
    return {problem: `${item.id}: the media of the ${item.bookend.kind} scene is out of date`};
  }
  return {copy};
};

export const problems = (timeline: Timeline, manifest: Manifest, {sound = true} = {}): string[] => {
  const found: string[] = [];
  if (fraction(timeline.rate) !== fraction(manifest.rate)) found.push('the frame rate changed');
  if (JSON.stringify(timeline.size) !== JSON.stringify(manifest.size)) found.push('the frame size changed');
  if ((timeline.color_hash ?? null) !== manifest.colour) found.push('the colour settings changed');
  const items = itemsById(timeline);
  for (const [id, need] of needs(timeline)) {
    const item = items.get(id)!;
    const album = albumOf(timeline, manifest, item);
    const scene = bookendOf(manifest, item);
    if (scene) {
      if ('problem' in scene) found.push(scene.problem);
    } else if (album) {
      if ('problem' in album) found.push(album.problem);
    } else if (isMovie(item)) {
      const movie = movieOf(timeline, manifest, item, need);
      if ('problem' in movie) found.push(movie.problem);
    } else if (item.type === 'photo' && manifest.photos[id]?.media !== item.media) {
      found.push(`${id}: there is no copy of the photo`);
    }
  }
  if (sound && JSON.stringify(soundSignature(timeline)) !== JSON.stringify(manifest.sound.signature)) {
    found.push('the sound was mixed for an earlier cut');
  }
  return found;
};
