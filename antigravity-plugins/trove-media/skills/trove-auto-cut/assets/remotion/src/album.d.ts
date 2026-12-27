// Types for album.js, which stays plain JavaScript because the MP4 capture page loads it too.
import type {CSSProperties} from 'react';

export type AlbumPhoto = {id: string; src: string; w: number; h: number; caption: string[]};
export type AlbumScene = {
  width: number;
  height: number;
  length: number;
  handle: number;
  fps: number;
  photos: AlbumPhoto[];
  album: Record<string, unknown>;
  background: {kind: string; colors: string[]; src?: string};
  [key: string]: unknown;
};
export type AlbumElement<T> = (tag: 'div' | 'img', style: CSSProperties, children?: T[], text?: string, src?: string) => T;

// The whole picture `seconds` after the item's first frame, `scene.width` by `scene.height` pixels.
export function albumScene<T>(scene: AlbumScene, seconds: number, h: AlbumElement<T>): T;
