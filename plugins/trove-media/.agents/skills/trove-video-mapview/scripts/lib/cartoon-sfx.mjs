/**
 * Original cartoon sounds, synthesized: a signal and a running sound for each
 * kind of vehicle, and a quiet bed for the weather. No recordings, so nothing to
 * credit, and the same trip always sounds the same.
 *
 * Horn pitches follow the usual ranges: paired car horns near 420 and 500 Hz,
 * the European high-speed two-tone near 370 and 660 Hz, and large ships between
 * 70 and 200 Hz.
 */
const SR = 48000;
const TAU = Math.PI * 2;
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const lerp = (a, b, u) => a + (b - a) * u;

function rng(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** A one-pole low-pass; subtracting two of them leaves a band. */
function lowPass(hz) {
  const a = 1 - Math.exp((-TAU * hz) / SR);
  let y = 0;
  return (x) => (y += a * (x - y));
}
function band(low, high) {
  const under = lowPass(low);
  const over = lowPass(high);
  return (x) => over(x) - under(x);
}

/** Add `sample(t, u)` from `start` for `length` seconds, panned from `from` to `to`. */
function put(buffers, start, length, sample, from = 0, to = from) {
  const [L, R] = buffers;
  const first = Math.floor(start * SR);
  const count = Math.floor(length * SR);
  for (let n = 0; n < count; n += 1) {
    const i = first + n;
    if (i < 0 || i >= L.length) continue;
    const u = count > 1 ? n / (count - 1) : 0;
    const value = sample(n / SR, u);
    const angle = ((lerp(from, to, u) + 1) * Math.PI) / 4;
    L[i] += value * Math.cos(angle) * Math.SQRT2;
    R[i] += value * Math.sin(angle) * Math.SQRT2;
  }
}

const fade = (t, length, rise, fall) => clamp(t / rise, 0, 1) * clamp((length - t) / fall, 0, 1);
/** Slow at both ends, as the vehicle on screen moves. */
const speed = (u) => (u < 0.15 ? Math.sin((u / 0.15) * (Math.PI / 2)) : u > 0.85 ? Math.sin(((1 - u) / 0.15) * (Math.PI / 2)) : 1);

/** A horn or whistle: `notes` sounded together, with a little buzz and wobble. */
function horn(buffers, start, length, notes, { level = 0.14, buzz = 0.25, wobble = 5, depth = 0.004, breath = 0, pan = 0, slide = 0.96 } = {}) {
  const phases = notes.map(() => 0);
  const air = band(900, 5000);
  const random = rng(Math.round(notes[0] * 10));
  put(buffers, start, length, (t) => {
    // The pitch slides up into the note, which is what makes a toot sound drawn.
    const bend = lerp(slide, 1, clamp(t / 0.07, 0, 1)) * (1 + Math.sin(TAU * wobble * t) * depth);
    let value = 0;
    notes.forEach((note, i) => {
      phases[i] += (TAU * note * bend) / SR;
      value += Math.sin(phases[i]) + buzz * Math.sin(2 * phases[i]) + buzz * 0.5 * Math.sin(3 * phases[i]);
    });
    return ((value / notes.length) + air(random() * 2 - 1) * breath) * level * fade(t, length, 0.025, 0.09);
  }, pan);
}

/** A short bright chime. */
function chime(buffers, start, notes, pan = 0, level = 0.11) {
  notes.forEach((note, i) => {
    put(buffers, start + i * 0.17, 0.8, (t) => (Math.sin(TAU * note * t) + 0.3 * Math.sin(TAU * note * 3 * t) * Math.exp(-t * 9)) * Math.exp(-t * 5) * clamp(t / 0.004, 0, 1) * level, pan);
  });
}

/** A run of short events whose rate follows the vehicle's speed. */
function beats(start, length, slow, quick, each) {
  let t = 0.05;
  for (let n = 0; t < length - 0.05; n += 1) {
    const pace = speed(t / length);
    each(start + t, n, pace, t / length);
    t += 1 / lerp(slow, quick, pace);
  }
}

const VOICES = {
  /** Beep-beep, then a bouncy putt-putt engine. */
  car(buffers, start, length, [from, to]) {
    for (const at of [0.05, 0.27]) horn(buffers, start + at, 0.15, [415, 523], { level: 0.17, buzz: 0.45, depth: 0, pan: from });
    beats(start + 0.45, length - 0.45, 7, 15, (at, n, pace, u) => {
      const note = (n % 2 ? 84 : 96) * lerp(0.85, 1.25, pace);
      put(buffers, at, 0.075, (t) => (Math.sin(TAU * note * t) + 0.5 * Math.sin(TAU * note * 2 * t)) * Math.exp(-t * 38) * 0.13, lerp(from, to, u));
    });
    horn(buffers, start + length - 0.28, 0.2, [415, 523], { level: 0.12, buzz: 0.45, depth: 0, pan: to });
  },

  /** A two-tone horn, a rising electric whine and quick light rail joints. */
  highspeed(buffers, start, length, [from, to], seed) {
    horn(buffers, start + 0.05, 0.34, [370], { level: 0.15, pan: from, slide: 1 });
    horn(buffers, start + 0.38, 0.46, [660], { level: 0.12, pan: from, slide: 1 });
    let phase = 0;
    const whoosh = band(500, 2600);
    const random = rng(seed);
    put(buffers, start, length, (t, u) => {
      const pace = speed(u);
      phase += (TAU * lerp(180, 620, pace ** 0.7)) / SR;
      const whine = (Math.sin(phase) + 0.35 * Math.sin(phase * 1.5)) * 0.022;
      return (whine + whoosh(random() * 2 - 1) * 0.22 * pace * pace) * fade(t, length, 0.3, 0.5);
    }, from, to);
    const tick = band(300, 2200);
    beats(start + 0.6, length - 0.9, 2, 5, (at, n, pace, u) => {
      for (const after of [0, 0.075]) put(buffers, at + after, 0.05, (t) => tick(random() * 2 - 1) * Math.exp(-t * 90) * 0.34 * pace, lerp(from, to, u));
    });
    chime(buffers, start + length - 0.35, [784, 1047], to);
  },

  /** Toot-toot on a whistle chord, then chuffs that quicken. */
  train(buffers, start, length, [from, to], seed) {
    const whistle = [523, 659, 784];
    horn(buffers, start + 0.04, 0.26, whistle, { level: 0.15, buzz: 0.1, wobble: 7, depth: 0.012, breath: 0.35, pan: from, slide: 0.9 });
    horn(buffers, start + 0.36, 0.55, whistle, { level: 0.15, buzz: 0.1, wobble: 7, depth: 0.012, breath: 0.35, pan: from, slide: 0.9 });
    const random = rng(seed);
    const chuff = band(250, 1900);
    beats(start + 0.75, length - 1.1, 2.6, 8, (at, n, pace, u) => {
      const strong = n % 4 === 0 ? 1 : 0.65;
      put(buffers, at, 0.13, (t) => chuff(random() * 2 - 1) * clamp(t / 0.012, 0, 1) * Math.exp(-t * 26) * 0.75 * strong, lerp(from, to, u));
    });
    horn(buffers, start + length - 0.45, 0.4, whistle, { level: 0.1, buzz: 0.1, breath: 0.3, pan: to, slide: 0.9 });
  },

  /** Two deep blasts, a slow sea and gulls. */
  cruise(buffers, start, length, [from, to], seed) {
    for (const [at, long] of [[0.05, 0.9], [1.15, 1.3]]) {
      if (at + long <= length) horn(buffers, start + at, long, [98, 123.5, 147], { level: 0.24, buzz: 0.55, wobble: 3, depth: 0.003, pan: from, slide: 0.93 });
    }
    sea(buffers, start, length, [from, to], seed, 0.3);
    for (let at = 2.6, n = 0; at < length - 0.5; at += 1.7 + (n % 3) * 0.6, n += 1) gull(buffers, start + at, lerp(from, to, at / length) * -0.8);
  },

  /** Toot toot, a puttering outboard and splashes. */
  boat(buffers, start, length, [from, to], seed) {
    for (const at of [0.05, 0.36]) horn(buffers, start + at, 0.22, [233, 294], { level: 0.18, buzz: 0.4, pan: from });
    beats(start + 0.65, length - 0.75, 6, 13, (at, n, pace, u) => {
      const note = 118 + (n % 2) * 14;
      put(buffers, at, 0.08, (t) => Math.sin(TAU * note * t * (1 - t * 2)) * Math.exp(-t * 34) * 0.16, lerp(from, to, u));
    });
    sea(buffers, start, length, [from, to], seed, 0.16);
    const random = rng(seed + 9);
    const splash = band(900, 4200);
    for (let at = 0.9; at < length - 0.4; at += 0.8 + random() * 0.6) {
      put(buffers, start + at, 0.28, (t) => splash(random() * 2 - 1) * clamp(t / 0.05, 0, 1) * Math.exp(-t * 13) * 0.24, lerp(from, to, at / length));
    }
  },

  /** A rising whoosh, a buzzy propeller and the seat-belt chime. */
  plane(buffers, start, length, [from, to], seed) {
    const random = rng(seed);
    const air = band(300, 2400);
    let phase = 0;
    let blade = 0;
    put(buffers, start, length, (t, u) => {
      const swell = Math.sin(Math.PI * u);
      phase += (TAU * lerp(92, 132, swell)) / SR;
      blade += (TAU * 27) / SR;
      const drone = (Math.sin(phase) + 0.5 * Math.sin(phase * 2) + 0.25 * Math.sin(phase * 3)) * (0.75 + 0.25 * Math.sin(blade)) * 0.055;
      const rush = air(random() * 2 - 1) * (0.1 + 0.28 * clamp(1 - Math.abs(t - 0.6) / 0.6, 0, 1));
      return (drone + rush) * fade(t, length, 0.35, 0.6);
    }, from, to);
    chime(buffers, start + length - 0.5, [988, 784], to, 0.13);
  },
};

function sea(buffers, start, length, [from, to], seed, level) {
  const random = rng(seed + 3);
  const wash = band(120, 900);
  put(buffers, start, length, (t) => wash(random() * 2 - 1) * (0.65 + 0.35 * Math.sin(TAU * 0.45 * t)) * level * fade(t, length, 0.6, 0.8), from, to);
}

function gull(buffers, start, pan) {
  for (const [after, long] of [[0, 0.24], [0.28, 0.18]]) {
    let phase = 0;
    put(buffers, start + after, long, (t, u) => {
      phase += (TAU * (1250 + Math.sin(Math.PI * u) * 650 - u * 300)) / SR;
      return (Math.sin(phase) + 0.3 * Math.sin(phase * 2)) * Math.sin(Math.PI * u) * 0.04;
    }, pan);
  }
}

/** Which voice a leg has. `leg.vehicle` picks between kinds that share a mode. */
export function voiceFor(leg) {
  if (leg.mode === 'train') return leg.vehicle === 'classic' ? 'train' : 'highspeed';
  if (leg.mode === 'ship') return leg.vehicle === 'boat' ? 'boat' : 'cruise';
  return leg.mode === 'plane' ? 'plane' : 'car';
}

export function addCartoonLegCue(L, R, leg, start, length, pans, seed = 7001) {
  VOICES[voiceFor(leg)]([L, R], start, length, pans, seed);
}

/** A quiet bed for the day's weather between `start` and `start + length`. */
export function addWeatherBed(L, R, day, start, length, seed = 8101) {
  const buffers = [L, R];
  const random = rng(seed);
  const { condition, strength } = day;
  const wind = (level) => {
    const air = band(180, 700);
    put(buffers, start, length, (t) => air(random() * 2 - 1) * (0.6 + 0.4 * Math.sin(TAU * 0.19 * t)) * level * fade(t, length, 0.5, 0.5));
  };
  if (['rain', 'drizzle', 'storm', 'sleet'].includes(condition)) {
    const hiss = band(1800, 7000);
    const amount = condition === 'drizzle' ? 0.25 : strength;
    put(buffers, start, length, (t) => hiss(random() * 2 - 1) * 0.016 * amount * fade(t, length, 0.4, 0.4));
    for (let at = 0.1; at < length - 0.1; at += 0.07 + random() * (0.3 - 0.2 * amount)) {
      const note = 900 + random() * 1500;
      const pan = random() * 1.6 - 0.8;
      put(buffers, start + at, 0.05, (t) => Math.sin(TAU * note * (1 + t * 6) * t) * Math.exp(-t * 80) * 0.007, pan);
    }
  }
  if (condition === 'snow' || condition === 'sleet') {
    wind(0.09);
    // Faint bells, as cartoons mark falling snow.
    const bells = [1568, 1760, 2093, 2349];
    for (let at = 0.4, n = 0; at < length - 0.6; at += 0.55 + random() * 0.5, n += 1) {
      const note = bells[(n * 3) % bells.length];
      put(buffers, start + at, 0.55, (t) => Math.sin(TAU * note * t) * Math.exp(-t * 8) * clamp(t / 0.006, 0, 1) * 0.022, random() * 1.4 - 0.7);
    }
  }
  if (condition === 'cloudy' || condition === 'fog') wind(0.05);
  if (condition === 'clear' || condition === 'partly') {
    for (let at = 0.6; at < length - 0.5; at += 1.1 + random() * 1.4) {
      const base = 2300 + random() * 900;
      const pan = random() * 1.6 - 0.8;
      for (let k = 0; k < 3; k += 1) {
        put(buffers, start + at + k * 0.09, 0.06, (t, u) => Math.sin(TAU * (base + 700 * u) * t) * Math.sin(Math.PI * u) * 0.022, pan);
      }
    }
  }
}

/** A rumble just after each flash. */
export function addThunder(L, R, flashes, seed = 9101) {
  const random = rng(seed);
  flashes.forEach((at, n) => {
    const roll = lowPass(110);
    const crack = band(200, 1400);
    put([L, R], at + 0.22, 2.2, (t) => {
      const white = random() * 2 - 1;
      return (roll(white) * 2.6 * (0.7 + 0.3 * Math.sin(TAU * 7 * t)) * Math.exp(-t * 1.5) + crack(white) * 0.4 * Math.exp(-t * 14)) * clamp(t / 0.02, 0, 1);
    }, n % 2 ? 0.4 : -0.4);
  });
}
