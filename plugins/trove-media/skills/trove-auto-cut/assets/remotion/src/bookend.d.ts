// Types for bookend.js, which stays plain JavaScript because the MP4 capture page loads it too.
import type {CSSProperties} from 'react';

export type BookendKind = 'intro' | 'outro';
export type BookendMotion = 'gentle' | 'reduced' | 'lively';
export type BookendSection = 'hook' | 'route' | 'prints' | 'title';
export type BookendPick = {kind: 'video' | 'photo'; seconds: number; caption: string};
// Replaces the few fixed words a theme draws, for films in another language.
export type BookendLabels = {schematic: string; stops: string; photos: string; clips: string; then: string; now: string};

export type BookendSpec = {
  kind: BookendKind;
  theme: string;
  variant: 1 | 2 | 3;
  title: string;
  subtitle: string;
  stamp: string;
  accent?: string;
  motion: BookendMotion;
  sections: BookendSection[];
  beats: number[];
  stops: string[];
  cover: boolean;
  picks: BookendPick[];
  labels?: Partial<BookendLabels>;
};

// Numeric style values follow React: pixels, except opacity and fontWeight. `lineHeight` is a px string.
// `index` is 0-based into `picks`, or -1 for the cover. `offset` counts output frames from the pick's start.
export type BookendLayer =
  | {type: 'shape'; style: CSSProperties}
  | {type: 'text'; style: CSSProperties; text: string}
  | {type: 'image'; style: CSSProperties; index: number}
  | {type: 'video'; style: CSSProperties; index: number; offset: number};

export const themes: Readonly<Record<BookendKind, readonly string[]>>;

// The layers of frame `frame` of `frames`, in drawing order, to be placed on a black parent that clips.
export function bookend(spec: BookendSpec, frame: number, frames: number, fps: number, width: number, height: number): BookendLayer[];
