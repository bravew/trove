import { describe, expect, test } from 'bun:test';
import { bookend, themes } from '../skills/media/trove-auto-cut/assets/remotion/src/bookend.js';
import type { BookendKind, BookendLayer, BookendSpec } from '../skills/media/trove-auto-cut/assets/remotion/src/bookend.js';

const intro = ['road-trip-journal', 'passport-adventure', 'cinematic-destination', 'living-postcards', 'memory-box', 'filmstrip', 'travel-magazine', 'animated-atlas', 'polaroid-table', 'destination-letters', 'highlights-mosaic', 'summer-memories', 'documentary', 'adventure-pulse', 'watercolour-journey', 'hero-photograph'];
const outro = ['final-postcard', 'journey-complete', 'memory-wall', 'closing-album', 'last-look', 'polaroid-farewell', 'then-and-now', 'trip-in-numbers', 'rolling-memories', 'signature-stamp', 'cinematic-fade', 'creator-end-screen'];
const all = [...intro.map((theme) => ['intro', theme] as const), ...outro.map((theme) => ['outro', theme] as const)];
const sizes = [[1920, 1080], [1080, 1920], [1080, 1080]] as const;

const picks = Array.from({ length: 7 }, (_, i) => ({
  kind: i % 3 === 0 ? 'video' as const : 'photo' as const,
  seconds: i % 3 === 0 ? 2.4 : 0,
  caption: i % 2 ? `Synthetic caption ${i} by the water` : '',
}));
const spec = (kind: BookendKind, theme: string, extra: Partial<BookendSpec> = {}): BookendSpec => ({
  kind, theme, variant: 1, title: 'A synthetic weekend by the northern lakes', subtitle: 'Three quiet days of placeholder places',
  stamp: 'SAMPLE 01', motion: 'gentle', sections: ['hook', 'route', 'prints', 'title'], beats: [44, 97, 150, 203, 260, 311],
  stops: ['First Placeholder', 'Second Placeholder Harbour', 'Third'], cover: false, picks, ...extra,
});

// Every layer is finite, carries no user string in its style and points at real media.
function inspect(layers: BookendLayer[], s: BookendSpec, width: number, height: number, fps: number) {
  const texts: { x: number; y: number; w: number; h: number; text: string }[] = [];
  for (const layer of layers) {
    const style = layer.style as Record<string, string | number>;
    for (const key of ['left', 'top', 'width', 'height']) expect(Number.isFinite(style[key])).toBe(true);
    for (const value of Object.values(style)) expect(String(value)).not.toMatch(/NaN|Infinity|undefined|url\(|Synthetic|Placeholder|SAMPLE/);
    if (layer.type === 'image' || layer.type === 'video') {
      expect(layer.index).toBeGreaterThanOrEqual(s.cover ? -1 : 0);
      expect(layer.index).toBeLessThan(s.picks.length);
    }
    if (layer.type === 'video') {
      const pick = s.picks[layer.index]!;
      expect(pick.kind).toBe('video');
      expect(Number.isInteger(layer.offset)).toBe(true);
      expect(layer.offset).toBeGreaterThanOrEqual(0);
      expect(layer.offset).toBeLessThanOrEqual(Math.max(0, Math.floor(pick.seconds * fps) - 1));
    }
    if (layer.type === 'text' && Number(style.opacity ?? 1) > .05) {
      const size = Number(style.fontSize);
      expect(size).toBeGreaterThanOrEqual(Math.min(width, height) * .012);
      expect(parseFloat(String(style.lineHeight)) * layer.text.split('\n').length).toBeLessThanOrEqual(Number(style.height) + .1);
      texts.push({ x: Number(style.left), y: Number(style.top), w: Number(style.width), h: Number(style.height), text: layer.text });
    }
  }
  return texts;
}

// Every text box stays inside the frame and clear of the other text boxes.
function expectSafe(texts: ReturnType<typeof inspect>, width: number, height: number, label: string) {
  const edge = Math.min(width, height) * .01;
  texts.forEach((a, i) => {
    const where = `${label}: ${a.text}`;
    expect(a.x, where).toBeGreaterThanOrEqual(edge);
    expect(a.y, where).toBeGreaterThanOrEqual(edge);
    expect(a.x + a.w, where).toBeLessThanOrEqual(width - edge);
    expect(a.y + a.h, where).toBeLessThanOrEqual(height - edge);
    for (const b of texts.slice(i + 1)) {
      const overlap = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x) > 1 && Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y) > 1;
      expect(overlap, `${where} / ${b.text}`).toBe(false);
    }
  });
}

// The title is always appended, so frame `IN` of `LONG` is still inside the requested section.
const only = (section: BookendSpec['sections'][number]) => ({ sections: [section] });
const [IN, LONG] = [90, 300];
const hold = (s: BookendSpec, width = 1920, height = 1080) => bookend({ ...s, ...only('title') }, 120, 300, 30, width, height);
const words = (layers: BookendLayer[]) => layers.flatMap((l) => l.type === 'text' ? [l.text.replace(/\n/g, ' ')] : []).join(' | ');

test('the catalogue is the approved sixteen openings and twelve endings', () => {
  expect(themes).toEqual({ intro, outro });
});

describe('every theme and variant', () => {
  for (const [kind, theme] of all) {
    test(`${kind} ${theme}: safe and deterministic in each shape and section`, () => {
      for (const variant of [1, 2, 3] as const) {
        for (const [width, height] of sizes) {
          const s = spec(kind, theme, { variant });
          const label = `${theme} v${variant} ${width}x${height}`;
          for (let frame = 0; frame < 360; frame += 13) {
            const layers = bookend(s, frame, 360, 30, width, height);
            expect(bookend(s, frame, 360, 30, width, height)).toEqual(layers);
            inspect(layers, s, width, height, 30);
          }
          for (const section of ['hook', 'route', 'prints', 'title'] as const) {
            const layers = bookend({ ...s, ...only(section) }, IN, LONG, 30, width, height);
            expectSafe(inspect(layers, s, width, height, 30), width, height, `${label} ${section}`);
          }
        }
      }
    });
  }

  test('three variants differ in the title hold and in the prints or highlights', () => {
    for (const [kind, theme] of all) {
      for (const [width, height] of sizes) {
        const shown = ([1, 2, 3] as const).map((variant) => JSON.stringify(hold(spec(kind, theme, { variant }), width, height)));
        expect(new Set(shown).size, `${theme} title ${width}x${height}`).toBe(3);
      }
    }
  });

  test('no two themes of one kind draw the same title', () => {
    for (const kind of ['intro', 'outro'] as const) {
      const shown = themes[kind].map((theme) => JSON.stringify(hold(spec(kind, theme))));
      expect(new Set(shown).size).toBe(shown.length);
    }
  });
});

test('the whole title is shown and held still in every theme', () => {
  for (const [kind, theme] of all) {
    for (const variant of [1, 2, 3] as const) {
      for (const [width, height] of sizes) {
        const s = spec(kind, theme, { variant, motion: 'lively', ...only('title') });
        const type = (frame: number) => bookend(s, frame, 300, 30, width, height).filter((l) => l.type === 'text');
        const settled = type(90);
        expect(words(settled).toLowerCase(), `${theme} v${variant} ${width}x${height}`).toContain('a synthetic weekend by the northern lakes');
        expect(type(200)).toEqual(settled);
      }
    }
  }
});

test('short, single-source, video-only and empty material stays safe', () => {
  const material = {
    photo: [{ kind: 'photo' as const, seconds: 0, caption: 'Only one' }],
    video: [{ kind: 'video' as const, seconds: .4, caption: '' }],
    videos: Array.from({ length: 3 }, () => ({ kind: 'video' as const, seconds: 1, caption: '' })),
    none: [],
  };
  for (const [kind, theme] of all) {
    for (const [name, chosen] of Object.entries(material)) {
      for (const [width, height] of sizes) {
        for (const variant of [1, 2, 3] as const) {
          const s = spec(kind, theme, { variant, picks: chosen, cover: name === 'video', stops: [] });
          for (const frames of [1, 45, 100, 420]) {
            for (const frame of [0, Math.floor(frames / 2), frames - 1]) {
              const texts = inspect(bookend(s, frame, frames, 30, width, height), s, width, height, 30);
              expectSafe(texts, width, height, `${theme} v${variant} ${name} ${frames}@${frame} ${width}x${height}`);
            }
          }
        }
      }
    }
  }
});

test('a short scene keeps only the title, and a longer one follows the requested order', () => {
  const s = spec('intro', 'documentary', { sections: ['title', 'hook'], beats: [] });
  const short = bookend(s, 0, 60, 30, 1920, 1080);
  expect(bookend({ ...s, sections: ['title'] }, 0, 60, 30, 1920, 1080)).toEqual(short);
  expect(words(bookend(s, 60, 360, 30, 1920, 1080))).toContain('northern');
  expect(words(bookend(s, 340, 360, 30, 1920, 1080))).not.toContain('northern');
});

test('highlights cut on nearby beats and play each video from its start', () => {
  const s = spec('intro', 'documentary', {
    sections: ['hook', 'title'], beats: [57], picks: [0, 1].map(() => ({ kind: 'video' as const, seconds: 5, caption: '' })),
  });
  const video = (frame: number) => bookend(s, frame, 300, 30, 1920, 1080).find((l) => l.type === 'video') as Extract<BookendLayer, { type: 'video' }>;
  expect(video(0)).toMatchObject({ index: 0, offset: 0 });
  expect(video(56)).toMatchObject({ index: 0, offset: 56 });
  expect(video(57)).toMatchObject({ index: 1, offset: 0 });
});

test('timing holds at fractional and high frame rates', () => {
  for (const fps of [24000 / 1001, 25, 30000 / 1001, 50, 60000 / 1001, 60]) {
    for (const [kind, theme] of all) {
      const s = spec(kind, theme, { beats: [] });
      const frames = Math.round(12 * fps);
      for (let i = 0; i < 12; i++) inspect(bookend(s, Math.floor(i * frames / 12), frames, fps, 3840, 2160), s, 3840, 2160, fps);
    }
  }
});

test('reduced motion only fades: no layer travels, turns or grows', () => {
  for (const [kind, theme] of all) {
    for (const variant of [1, 2, 3] as const) {
      for (const section of ['hook', 'route', 'prints', 'title'] as const) {
        const s = spec(kind, theme, { variant, motion: 'reduced', ...only(section), picks: picks.slice(1, 2) });
        const geometry = (frame: number) => bookend(s, frame, 240, 30, 1920, 1080)
          // Rules and route lines draw on; they are not camera or object motion.
          .filter((l) => l.type !== 'shape')
          .map((l) => [l.style.left, l.style.top, l.style.width, l.style.height, l.style.transform]);
        expect(geometry(60), `${theme} v${variant} ${section}`).toEqual(geometry(3));
        expect(geometry(IN)).toEqual(geometry(3));
      }
    }
  }
});

test('the route is labelled, uses only the confirmed stops and needs two of them', () => {
  const s = spec('intro', 'animated-atlas', only('route'));
  const shown = words(bookend(s, IN, LONG, 30, 1920, 1080));
  for (const stop of s.stops) expect(shown).toContain(stop);
  expect(shown.toLowerCase()).toContain('schematic route · not to scale');
  expect(words(bookend({ ...s, stops: ['Alone'] }, IN, LONG, 30, 1920, 1080))).not.toContain('Alone');
  const many = { ...s, stops: Array.from({ length: 11 }, (_, i) => `Stop ${i + 1}`) };
  expect(words(bookend(many, IN, LONG, 30, 1920, 1080))).toContain('7 / 11');
});

test('numbers are only counts of confirmed stops and featured picks, with replaceable labels', () => {
  const s = spec('outro', 'trip-in-numbers', { ...only('title'), labels: { stops: 'Étapes' } });
  const shown = words(bookend(s, 100, 150, 30, 1920, 1080)).toLowerCase();
  expect(shown).toContain('3 | étapes');
  expect(shown).toContain('4 | photos featured');
  expect(shown).toContain('3 | clips featured');
});

test('accent accepts only six-digit hex, long text is fitted and unknown themes fail', () => {
  const s = spec('intro', 'adventure-pulse', only('title'));
  expect(bookend({ ...s, accent: 'red; background:url(x)' }, 90, 150, 30, 1920, 1080)).toEqual(bookend(s, 90, 150, 30, 1920, 1080));
  expect(JSON.stringify(bookend({ ...s, accent: '#00ff88' }, 90, 150, 30, 1920, 1080))).toContain('#00ff88');
  const long = { ...s, title: 'W'.repeat(400), subtitle: '湖畔の静かな週末'.repeat(30), stamp: 'x '.repeat(200) };
  for (const [width, height] of sizes) expectSafe(inspect(bookend(long, 90, 150, 30, width, height), long, width, height, 30), width, height, 'long');
  expect(() => bookend({ ...s, theme: 'toString' }, 0, 30, 30, 100, 100)).toThrow('Unknown intro theme');
});

test('only the closing themes that ask for it fade to black', () => {
  const last = (theme: string) => bookend(spec('outro', theme, only('title')), 299, 300, 30, 1920, 1080).at(-1)!;
  expect(last('cinematic-fade').style).toMatchObject({ backgroundColor: '#000000', opacity: 1 });
  expect(last('creator-end-screen').type).toBe('text');
});
