import { expect, test } from 'bun:test';
import { schedule, pose, arrange } from '../skills/media/trove-auto-cut/assets/remotion/src/album.js';

const scene = {
  width: 1920, height: 1080, length: 14, motion: 'calm', pace: 'normal',
  photos: [{w: 800, h: 600}, {w: 500, h: 900}, {w: 900, h: 500}],
  album: {variant: 0, presentation: 'detail-each', motions: ['lift', 'fade']},
};
const box = {x: 620, y: 540, w: 800, h: 600};

test('budget holds before motion, never squeeze three features into a short cut', () => {
  expect([14, 7, 3].map(length => schedule({...scene, length}).feature)).toEqual([3, 1, 0]);
  expect(schedule(scene).hold).toBeGreaterThanOrEqual(1.6);
});

test('the same time gives the same pose when seeking at any timeline rate', () => {
  const plan = schedule(scene);
  const at = (frame: number, fps: number) => pose(scene, plan, box, 0, frame / fps);
  for (const fps of [24, 25, 30, 30000/1001, 50, 60, 60000/1001]) {
    const first = at(0, fps);
    expect(first.h).toBeCloseTo(972);
    let last = first;
    for (let i = 1; i < 5 * fps; i++) {
      const p = at(i, fps);
      expect(p.w).toBeLessThanOrEqual(last.w);
      expect(p.x).toBeLessThanOrEqual(last.x);
      expect((last.x - p.x) * fps).toBeLessThan(540);
      expect(p.w / p.h).toBeCloseTo(4/3);
      if (i / fps > plan.hold + .05 && i / fps < plan.hold + plan.move - .05) expect(p.x).toBeLessThan(last.x);
      last = p;
    }
    expect(last).toMatchObject(box);
    expect(at(0, fps)).toEqual(first);
    expect(at(95, fps)).toEqual(at(190, fps * 2));
  }
});

test('large jumps and reduced motion dissolve in place', () => {
  for (const [motion, w] of [['reduced', 800], ['calm', 100]] as const) {
    const plan = schedule({...scene, motion});
    const mid = pose(scene, plan, {...box, w}, 0, plan.hold + plan.move / 2);
    expect(mid.x).toBe(box.x);
    expect(mid.detail.x).toBe(scene.width / 2);
    expect(mid.alpha + mid.detail.alpha).toBeCloseTo(1);
  }
});

test('every mixed-format print fits its page without cropping or collisions', () => {
  for (const [width, height] of [[1920,1080], [1080,1920], [1080,1080]]) {
    for (const layout of ['lead', 'columns', 'split', 'rows', 'spread', 'scatter', 'triptych']) {
      for (let n = 1; n <= 12; n++) {
        const photos = Array.from({length:n}, (_,i) => scene.photos[i%3]);
        const boxes = arrange({width, height, photos, album:{variant:0, layouts:[layout]}});
        expect(boxes).toHaveLength(n);
        for (const [i,b] of boxes.entries()) {
          expect(b.w/b.h).toBeCloseTo(photos[i].w/photos[i].h, 5);
          expect(Math.min(b.x-b.w/2,b.y-b.h/2,width-b.x-b.w/2,height-b.y-b.h/2,b.w,b.h)).toBeGreaterThan(0);
          for (const a of boxes.slice(0,i)) {
            expect(Math.abs(a.x-b.x) >= (a.w+b.w)/2 || Math.abs(a.y-b.y) >= (a.h+b.h)/2).toBe(true);
          }
        }
      }
    }
  }
});


test('a portrait in a mixed lead spread remains readable', () => {
  const photos = [1.5, .67, 1.5, .67].map(w => ({w, h:1}));
  const boxes = arrange({...scene, photos, album:{variant:0, layouts:['lead']}});
  expect(Math.min(...boxes.map(b => b.h))).toBeGreaterThan(280);
});
