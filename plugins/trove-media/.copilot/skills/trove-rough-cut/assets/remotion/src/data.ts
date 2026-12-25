import type {Manifest} from './checks.ts';
import generated from './generated/media.json';

export {timeline} from './generated/timeline.ts';
export const manifest = generated as unknown as Manifest;
