// Written by `roughcut export --to remotion`. The export points this at the job's
// timeline.json; this empty one only lets the template type-check.
import type {Timeline} from '../timeline.ts';

export const timeline: Timeline = {rate: '30000/1001', size: [1920, 1080], tracks: [{id: 'V1', kind: 'video', items: []}]};
