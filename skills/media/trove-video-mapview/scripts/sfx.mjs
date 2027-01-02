import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { addCartoonLegCue, addThunder, addWeatherBed } from './lib/cartoon-sfx.mjs';
import { SKILL_ROOT, checkFfmpeg, isEntryPoint, parseCliArgs } from './lib/env.mjs';

const SR = 48000;
const DEFAULT_SFX_DIR = path.join(SKILL_ROOT, 'assets', 'sfx');

function clamp(v, min, max) {
  return Math.max(min, Math.min(max, v));
}

function lerp(a, b, t) {
  return a + (b - a) * t;
}

function unwrapDeltaLng(aLng, bLng) {
  let d = bLng - aLng;
  while (d > 180) d -= 360;
  while (d < -180) d += 360;
  return d;
}

function createRng(seed = 20261201) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function createPinkNoise(rng) {
  let b0 = 0;
  let b1 = 0;
  let b2 = 0;
  let b3 = 0;
  let b4 = 0;
  let b5 = 0;
  let b6 = 0;
  return () => {
    const white = rng() * 2 - 1;
    b0 = 0.99886 * b0 + white * 0.0555179;
    b1 = 0.99332 * b1 + white * 0.0750759;
    b2 = 0.96900 * b2 + white * 0.1538520;
    b3 = 0.86650 * b3 + white * 0.3104856;
    b4 = 0.55000 * b4 + white * 0.5329522;
    b5 = -0.7616 * b5 - white * 0.0168980;
    const pink = (b0 + b1 + b2 + b3 + b4 + b5 + b6 + white * 0.5362) * 0.11;
    b6 = white * 0.115926;
    return pink;
  };
}

function createBandpass() {
  let x1 = 0;
  let x2 = 0;
  let y1 = 0;
  let y2 = 0;
  return (x, freqHz, q = 1.4) => {
    const f = clamp(freqHz, 40, SR * 0.42);
    const w0 = (2 * Math.PI * f) / SR;
    const sinW = Math.sin(w0);
    const cosW = Math.cos(w0);
    const alpha = sinW / (2 * q);
    const b0 = alpha;
    const b2 = -alpha;
    const a0 = 1 + alpha;
    const a1 = -2 * cosW;
    const a2 = 1 - alpha;
    const y = (b0 * x + b2 * x2 - a1 * y1 - a2 * y2) / a0;
    x2 = x1;
    x1 = x;
    y2 = y1;
    y1 = y;
    return y;
  };
}

function addStereoSample(L, R, idx, val, pan = 0) {
  if (idx < 0 || idx >= L.length) return;
  const p = clamp(pan, -1, 1);
  const gL = Math.cos(((p + 1) * Math.PI) / 4);
  const gR = Math.sin(((p + 1) * Math.PI) / 4);
  L[idx] += val * gL;
  R[idx] += val * gR;
}

/** Tactile map pin lock (muted documentary thud + crisp mechanical tick). */
function addPinLockCue(L, R, startSec, pan = 0.0, scale = 1.0) {
  const startIdx = Math.floor(startSec * SR);
  const len = Math.floor(0.24 * SR);
  let phase = 0;
  for (let n = 0; n < len; n += 1) {
    const idx = startIdx + n;
    if (idx < 0 || idx >= L.length) continue;
    const t = n / SR;
    const f = lerp(128, 48, clamp(t / 0.085, 0, 1));
    phase += (2 * Math.PI * f) / SR;
    const thud = Math.sin(phase) * Math.exp(-t * 22) * 0.34;
    const tick = Math.sin(2 * Math.PI * 2100 * t) * Math.exp(-t * 115) * 0.14;
    addStereoSample(L, R, idx, (thud + tick) * scale, pan);
  }
}

/** Clean tactile pop for distance badge arrival. */
function addUiPopCue(L, R, startSec, pan = 0.0) {
  const startIdx = Math.floor(startSec * SR);
  const len = Math.floor(0.18 * SR);
  let phase = 0;
  for (let n = 0; n < len; n += 1) {
    const idx = startIdx + n;
    if (idx < 0 || idx >= L.length) continue;
    const t = n / SR;
    const f = lerp(520, 980, clamp(t / 0.055, 0, 1));
    phase += (2 * Math.PI * f) / SR;
    const pop = Math.sin(phase) * Math.exp(-t * 36) * 0.24;
    const snap = Math.sin(2 * Math.PI * 2550 * t) * Math.exp(-t * 105) * 0.09;
    addStereoSample(L, R, idx, pop + snap, pan);
  }
}

/** Tactile landmark illustration pop-up reveal (crisp pop + soft ground thud, zero zoom whoosh). */
function addIllustrationPopCue(L, R, startSec, pan = 0.08) {
  const startIdx = Math.floor(startSec * SR);
  const len = Math.floor(0.24 * SR);
  let popPhase = 0;
  let thudPhase = 0;
  for (let n = 0; n < len; n += 1) {
    const idx = startIdx + n;
    if (idx < 0 || idx >= L.length) continue;
    const t = n / SR;
    const fPop = lerp(330, 760, 1 - Math.pow(1 - clamp(t / 0.065, 0, 1), 3));
    popPhase += (2 * Math.PI * fPop) / SR;
    const pop = Math.sin(popPhase) * Math.exp(-t * 32) * 0.25;

    const fThud = lerp(92, 50, clamp(t / 0.10, 0, 1));
    thudPhase += (2 * Math.PI * fThud) / SR;
    const thud = Math.sin(thudPhase) * Math.exp(-t * 20) * 0.22;

    addStereoSample(L, R, idx, pop + thud, pan);
  }
}

/** Dry mechanical Solari split-flap cascade (staggered clicks L->R, zero music). */
function addSplitFlapCascadeCue(L, R, startSec, durSec = 1.45) {
  const rng = createRng(7411);
  const bp = createBandpass();
  let tClick = 0;
  let step = 0;
  while (tClick < durSec) {
    const absStart = startSec + tClick;
    const startIdx = Math.floor(absStart * SR);
    const len = Math.floor(0.022 * SR);
    const pan = lerp(-0.35, 0.35, clamp(tClick / Math.max(0.01, durSec), 0, 1));
    const clickFreq = 1650 + (step % 5) * 140;
    const envScale = lerp(0.85, 1.0, Math.sin(Math.PI * clamp(tClick / durSec, 0, 1)));
    for (let n = 0; n < len; n += 1) {
      const idx = startIdx + n;
      if (idx < 0 || idx >= L.length) continue;
      const t = n / SR;
      const burst = bp(rng() * 2 - 1, clickFreq, 2.2) * Math.exp(-t * 210) * 0.24;
      const tap = Math.sin(2 * Math.PI * 430 * t) * Math.exp(-t * 175) * 0.085;
      addStereoSample(L, R, idx, (burst + tap) * envScale, pan);
    }
    tClick += 0.048 + (step % 3) * 0.008;
    step += 1;
  }
}

/** Subtle high-altitude slipstream wind / globe room tone (avoids dead digital silence). */
function addGlobeAirBed(L, R, durSec) {
  const pinkL = createPinkNoise(createRng(9101));
  const pinkR = createPinkNoise(createRng(9102));
  const bpL = createBandpass();
  const bpR = createBandpass();
  const total = Math.min(L.length, Math.floor(durSec * SR));
  const fade = Math.min(0.4, durSec * 0.25);
  for (let i = 0; i < total; i += 1) {
    const t = i / SR;
    const env = clamp(t / Math.max(0.02, fade), 0, 1) * clamp((durSec - t) / Math.max(0.02, fade), 0, 1);
    L[i] += bpL(pinkL(), 340, 0.75) * 0.032 * env;
    R[i] += bpR(pinkR(), 360, 0.75) * 0.032 * env;
  }
}

/** Pure-JS synthesized distant jet-engine Doppler pass-by when no external --flyby file is supplied. */
function addSynthesizedJetLegCue(L, R, startSec, durSec, panStart, panEnd, seed = 3101) {
  const startIdx = Math.floor(startSec * SR);
  const len = Math.floor(durSec * SR);
  const fade = Math.min(1.1, durSec * 0.22);
  const pink = createPinkNoise(createRng(seed));
  const bpAir = createBandpass();
  const bpWhine = createBandpass();
  let turbinePhase = 0;
  for (let n = 0; n < len; n += 1) {
    const idx = startIdx + n;
    if (idx < 0 || idx >= L.length) continue;
    const t = n / SR;
    const u = len > 1 ? n / (len - 1) : 0.5;
    const env =
      clamp(t / Math.max(0.04, fade), 0, 1) *
      clamp((durSec - t) / Math.max(0.04, fade), 0, 1);
    const centerBell = Math.sin(Math.PI * u);
    const doppler = lerp(540, 260, u) + centerBell * 120;
    const sample = pink();
    const rush = bpAir(sample, doppler, 0.85) * (0.14 + 0.10 * centerBell);
    const hiss = bpWhine(sample, doppler * 2.1, 1.3) * 0.038 * centerBell;
    const humFreq = lerp(114, 86, u);
    turbinePhase += (2 * Math.PI * humFreq) / SR;
    const hum = Math.sin(turbinePhase) * 0.028 * (0.5 + 0.5 * centerBell);
    addStereoSample(L, R, idx, (rush + hiss + hum) * env, lerp(panStart, panEnd, u));
  }
}

/** Velocity curve matching clock.js 15% ease-in, 70% steady cruise, 15% ease-out. */
function smoothCruiseVelocity(u) {
  const x = clamp(u, 0, 1);
  if (x < 0.15) return Math.sin(((x / 0.15) * Math.PI) / 2);
  if (x > 0.85) return Math.sin((((1 - x) / 0.15) * Math.PI) / 2);
  return 1;
}

/**
 * Pure-JS synthesized high-speed electric rail (zero ocean-surf pink noise):
 * clean VVVF traction inverter sweeps on launch/decel, subtle electric bogie
 * hum at cruise, and crisp dry double-bogie rail-joint clacks ("da-dum").
 */
function addSynthesizedTrainLegCue(L, R, startSec, durSec, panStart, panEnd, seed = 4201) {
  const startIdx = Math.floor(startSec * SR);
  const len = Math.floor(durSec * SR);
  const fade = Math.min(0.65, durSec * 0.18);
  const rng = createRng(seed);
  const bpTapLow = createBandpass();
  const bpTapHigh = createBandpass();

  let vvvfPhase = 0;
  let tapPhase = 0;
  let tapEnvA = 0;
  let tapEnvB = 0;
  let bogiePending = -1;

  for (let n = 0; n < len; n += 1) {
    const idx = startIdx + n;
    if (idx < 0 || idx >= L.length) continue;
    const t = n / SR;
    const u = len > 1 ? n / (len - 1) : 0.5;
    const env =
      clamp(t / Math.max(0.04, fade), 0, 1) *
      clamp((durSec - t) / Math.max(0.04, fade), 0, 1);
    const vel = smoothCruiseVelocity(u);

    // 1. VVVF electric traction inverter sweep + clean steady electric cruise hum (no surf noise)
    let fVvvf = 196;
    let gainV = 0.016 * vel;
    if (u < 0.22) {
      fVvvf = lerp(196, 440, u / 0.22);
      gainV = 0.022 + 0.018 * Math.sin(Math.PI * (u / 0.22));
    } else if (u > 0.80) {
      fVvvf = lerp(410, 168, (u - 0.80) / 0.20);
      gainV = 0.020 + 0.016 * Math.sin(Math.PI * ((u - 0.80) / 0.20));
    }
    vvvfPhase += (2 * Math.PI * fVvvf) / SR;
    const vvvf = (Math.sin(vvvfPhase) * 0.72 + Math.sin(vvvfPhase * 2) * 0.18) * gainV;

    // 2. Crisp, tight double-bogie rail-joint cadence ("da-dum ... da-dum")
    const stepRate = lerp(1.05, 2.75, vel);
    tapPhase += stepRate / SR;
    if (tapPhase >= 1) {
      tapPhase -= 1;
      tapEnvA = 1;
      bogiePending = Math.round(0.068 * SR);
    }
    if (bogiePending > 0) {
      bogiePending -= 1;
      if (bogiePending === 0) tapEnvB = 0.84;
    }
    const burstNoise = rng() * 2 - 1;
    const clack =
      (bpTapLow(burstNoise, 440, 2.2) * 0.065 +
        bpTapHigh(burstNoise, 1380, 2.4) * 0.032 +
        Math.sin(2 * Math.PI * 165 * t) * 0.018) *
      (tapEnvA + tapEnvB) *
      vel;
    tapEnvA *= 0.9958;
    tapEnvB *= 0.9955;

    addStereoSample(L, R, idx, (vvvf + clack) * env, lerp(panStart, panEnd, u));
  }
}

/**
 * Pure-JS synthesized car cruise (zero ocean-surf pink noise):
 * clean, warm 4-cylinder/V6 engine note with 3 gentle upshifts and coast-down.
 */
function addSynthesizedCarLegCue(L, R, startSec, durSec, panStart, panEnd) {
  const startIdx = Math.floor(startSec * SR);
  const len = Math.floor(durSec * SR);
  const fade = Math.min(0.55, durSec * 0.18);

  let engPhase = 0;
  for (let n = 0; n < len; n += 1) {
    const idx = startIdx + n;
    if (idx < 0 || idx >= L.length) continue;
    const t = n / SR;
    const u = len > 1 ? n / (len - 1) : 0.5;
    const env =
      clamp(t / Math.max(0.04, fade), 0, 1) *
      clamp((durSec - t) / Math.max(0.04, fade), 0, 1);
    const vel = smoothCruiseVelocity(u);

    let rpmHz;
    if (u < 0.06) {
      rpmHz = lerp(58, 106, u / 0.06);
    } else if (u < 0.12) {
      rpmHz = lerp(70, 114, (u - 0.06) / 0.06);
    } else if (u < 0.18) {
      rpmHz = lerp(78, 94, (u - 0.12) / 0.06);
    } else if (u <= 0.84) {
      rpmHz = 86 + Math.sin(u * Math.PI * 5) * 4.5;
    } else {
      rpmHz = lerp(86, 54, (u - 0.84) / 0.16);
    }
    engPhase += (2 * Math.PI * rpmHz) / SR;
    const engine =
      (Math.sin(engPhase) * 0.62 +
        Math.sin(engPhase * 2) * 0.28 +
        Math.sin(engPhase * 3) * 0.10) *
      (0.042 + 0.028 * vel);

    addStereoSample(L, R, idx, engine * env, lerp(panStart, panEnd, u));
  }
}

/** Pure-JS synthesized hull wash and low engine rumble when no recording is available. */
function addSynthesizedShipWakeCue(L, R, startSec, durSec, pan, seed = 5301) {
  const startIdx = Math.floor(startSec * SR);
  const fade = Math.min(1.2, durSec * 0.22);
  const pink = createPinkNoise(createRng(seed));
  const bpWake = createBandpass();
  for (let n = 0; n < Math.floor(durSec * SR); n += 1) {
    const t = n / SR;
    const env = clamp(t / fade, 0, 1) * clamp((durSec - t) / fade, 0, 1);
    const swell = 0.85 + 0.15 * Math.sin(2 * Math.PI * 0.23 * t);
    const wake = bpWake(pink(), 420, 0.7) * 0.11 * swell;
    const engine = Math.sin(2 * Math.PI * 55 * t) * 0.03;
    addStereoSample(L, R, startIdx + n, (wake + engine) * env, pan);
  }
}

/** A ship's horn, sounded once as the ship leaves port, over the voyage sound. */
function addSynthesizedShipHornCue(L, R, startSec, durSec, pan) {
  const startIdx = Math.floor(startSec * SR);
  const hornSec = Math.min(1.8, durSec);
  for (let n = 0; n < Math.floor(hornSec * SR); n += 1) {
    const idx = startIdx + n;
    if (idx < 0 || idx >= L.length) continue;
    const t = n / SR;
    const env = clamp(t / 0.18, 0, 1) * clamp((hornSec - t) / 0.6, 0, 1);
    const tone =
      Math.sin(2 * Math.PI * 138.6 * t) * 0.6 +
      Math.sin(2 * Math.PI * 174.6 * t) * 0.4 +
      Math.sin(2 * Math.PI * 277.2 * t) * 0.15;
    addStereoSample(L, R, idx, tone * env * 0.09, pan);
  }
}

/** Clean two-tone cabin arrival chime fallback when no external --chime file is supplied. */
function addSynthesizedArrivalChimeCue(L, R, startSec, pan = 0.10) {
  const notes = [
    { offsetSec: 0, freq: 587.33, dur: 0.42 },
    { offsetSec: 0.21, freq: 880.0, dur: 0.95 },
  ];
  for (const note of notes) {
    const sIdx = Math.floor((startSec + note.offsetSec) * SR);
    const len = Math.floor(note.dur * SR);
    for (let n = 0; n < len; n += 1) {
      const idx = sIdx + n;
      if (idx < 0 || idx >= L.length) continue;
      const t = n / SR;
      const attack = clamp(t / 0.008, 0, 1);
      const decay = Math.exp(-t * 3.8);
      const tone =
        (Math.sin(2 * Math.PI * note.freq * t) * 0.72 +
          Math.sin(2 * Math.PI * note.freq * 2 * t) * 0.16) *
        attack *
        decay *
        0.13;
      addStereoSample(L, R, idx, tone, pan);
    }
  }
}

function writeWavStereo16(outPath, L, R, sampleRate = SR) {
  const numSamples = L.length;
  const dataBytes = numSamples * 4;
  const buf = Buffer.alloc(44 + dataBytes);
  buf.write('RIFF', 0);
  buf.writeUInt32LE(36 + dataBytes, 4);
  buf.write('WAVE', 8);
  buf.write('fmt ', 12);
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(1, 20);
  buf.writeUInt16LE(2, 22);
  buf.writeUInt32LE(sampleRate, 24);
  buf.writeUInt32LE(sampleRate * 4, 28);
  buf.writeUInt16LE(4, 32);
  buf.writeUInt16LE(16, 34);
  buf.write('data', 36);
  buf.writeUInt32LE(dataBytes, 40);

  let off = 44;
  for (let i = 0; i < numSamples; i += 1) {
    const sL = Math.round(clamp(Math.tanh(L[i]), -0.99, 0.99) * 32767);
    const sR = Math.round(clamp(Math.tanh(R[i]), -0.99, 0.99) * 32767);
    buf.writeInt16LE(sL, off);
    buf.writeInt16LE(sR, off + 2);
    off += 4;
  }
  fs.writeFileSync(outPath, buf);
}

/** Duration of an audio file in seconds via ffprobe, or 0 when it cannot be read. */
function probeDurationSec(file) {
  try {
    const out = execFileSync(
      'ffprobe',
      ['-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', file],
      { encoding: 'utf8', windowsHide: true }
    );
    const d = Number.parseFloat(out);
    return Number.isFinite(d) && d > 0 ? d : 0;
  } catch {
    return 0;
  }
}

/**
 * Where to start reading a fly-by recording for a clip of `clipDur` seconds. Centers the
 * clip on the recording (where a pass-by usually peaks) and staggers later legs slightly,
 * staying inside the file so short recordings never trim to silence.
 */
export function flybyClipStart(fileDur, clipDur, legIndex = 0) {
  const room = Math.max(0, fileDur - clipDur);
  if (room <= 0) return 0;
  const centered = room / 2 + legIndex * 0.7;
  return Math.min(room, Math.max(0, centered));
}

function stopHasIcon(route, stopId) {
  const stop = (route.stops || []).find((s) => s.id === stopId);
  return Boolean(stop && (stop.icon || stop.iconUrl));
}

function legDirectionPan(leg) {
  const pts = leg.points || [];
  if (pts.length < 2) return { panStart: -0.25, panEnd: 0.25, eastbound: true };
  const dLng = unwrapDeltaLng(pts[0].lng, pts[pts.length - 1].lng);
  if (dLng >= 0) return { panStart: -0.35, panEnd: 0.35, eastbound: true };
  return { panStart: 0.35, panEnd: -0.35, eastbound: false };
}

function resolveExternalAudio(flagName, rawPath) {
  if (!rawPath) return { path: null, duration: 0 };
  const resolved = path.resolve(rawPath);
  if (!fs.existsSync(resolved)) {
    throw new Error(`${flagName} audio file not found: ${resolved}`);
  }
  const dur = probeDurationSec(resolved);
  if (dur <= 0) {
    throw new Error(`${flagName} audio file could not be read by ffprobe: ${resolved}`);
  }
  return { path: resolved, duration: dur };
}

function defaultSfxFile(filename, synthOnly) {
  if (synthOnly) return null;
  const candidate = path.join(DEFAULT_SFX_DIR, filename);
  return fs.existsSync(candidate) ? candidate : null;
}

function stopHasRenderableBoard(route, absDir, stopId) {
  const stop = (route.stops || []).find((s) => s.id === stopId);
  if (!stop) return false;
  if (stop.iconUrl) return true;
  if (stop.icon) {
    return fs.existsSync(path.join(absDir, 'city-icons', `${stop.icon}.png`));
  }
  return false;
}

function scheduleBoardCues(inputIdx, times, volume, prefix, externalFilterChains, mixLabels) {
  const valid = times.filter((t) => Number.isFinite(t) && t >= 0);
  if (valid.length === 0) return 0;
  if (valid.length === 1) {
    const delayMs = Math.round(valid[0] * 1000);
    const outLabel = `[${prefix}_0]`;
    externalFilterChains.push(
      `[${inputIdx}:a]aresample=${SR},volume=${volume},adelay=${delayMs}|${delayMs}${outLabel}`
    );
    mixLabels.push(outLabel);
    return 1;
  }
  const splitLabels = valid.map((_, i) => `[${prefix}_s${i}]`).join('');
  externalFilterChains.push(
    `[${inputIdx}:a]aresample=${SR},volume=${volume},asplit=${valid.length}${splitLabels}`
  );
  for (let i = 0; i < valid.length; i += 1) {
    const delayMs = Math.round(valid[i] * 1000);
    const outLabel = `[${prefix}_${i}]`;
    externalFilterChains.push(`[${prefix}_s${i}]adelay=${delayMs}|${delayMs}${outLabel}`);
    mixLabels.push(outLabel);
  }
  return valid.length;
}

/**
 * Generate a pure-SFX stereo WAV track synchronized to `route.json`.
 * Uses bundled compact default assets in `assets/sfx/` when available (or `--synth-only`),
 * with zero background music, zero wave wash, and zero engine crank/start sounds.
 */
export async function buildSfx({
  projectDir = '.',
  outPath = null,
  flybyPath = null,
  trainPath = null,
  carPath = null,
  shipPath = null,
  chimePath = null,
  boardShowPath = null,
  boardHidePath = null,
  boardSfx = true,
  splitFlap = true,
  synthOnly = false,
  style = null,
  quiet = false,
} = {}) {
  checkFfmpeg();
  const absDir = path.resolve(projectDir);
  const routePath = path.join(absDir, 'route.json');
  if (!fs.existsSync(routePath)) {
    throw new Error(`route.json not found in ${absDir}. Run scripts/route.mjs first.`);
  }
  const route = JSON.parse(fs.readFileSync(routePath, 'utf8'));
  const totalDuration = Number(route.duration);
  if (!Number.isFinite(totalDuration) || totalDuration <= 0) {
    throw new Error(`Invalid route duration in ${routePath}: ${route.duration}`);
  }

  // The cartoon map has cartoon sounds unless asked otherwise; a recording given by name still wins.
  const sfxStyle = String(style || (route.mapStyle === 'cartoon' ? 'cartoon' : 'real'));
  if (!['cartoon', 'real'].includes(sfxStyle)) throw new Error(`--style must be "cartoon" or "real", not "${sfxStyle}".`);
  const cartoon = sfxStyle === 'cartoon';
  const noRecordings = synthOnly || cartoon;

  const extFlyby = resolveExternalAudio('--flyby', flybyPath || defaultSfxFile('plane-flyby.ogg', noRecordings));
  const extTrain = resolveExternalAudio('--train', trainPath || defaultSfxFile('train-cruise.ogg', noRecordings));
  const extCar = resolveExternalAudio('--car', carPath || defaultSfxFile('car-driving.ogg', noRecordings));
  const extShip = resolveExternalAudio('--ship', shipPath || defaultSfxFile('ship-cruise.ogg', noRecordings));
  const extChime = resolveExternalAudio('--chime', chimePath);
  const extBoardShow = boardSfx
    ? resolveExternalAudio('--board-show', boardShowPath || defaultSfxFile('board-show.ogg', synthOnly))
    : { path: null, duration: 0 };
  const extBoardHide = boardSfx
    ? resolveExternalAudio('--board-hide', boardHidePath || defaultSfxFile('board-hide.ogg', synthOnly))
    : { path: null, duration: 0 };
  const resolvedFlyby = extFlyby.path;
  const flybyDur = extFlyby.duration;
  const resolvedChime = extChime.path;

  const resolvedOut = path.resolve(outPath || path.join(absDir, 'audio', 'sfx.wav'));
  fs.mkdirSync(path.dirname(resolvedOut), { recursive: true });

  const legs = route.legs || [];
  const segments = route.segments || [];
  const totalSamples = Math.max(1, Math.ceil(totalDuration * SR));
  const L = new Float64Array(totalSamples);
  const R = new Float64Array(totalSamples);

  // Keep quiet intervals genuinely silent & clean (no ambient ocean-wave background wash).

  const externalInputs = [];
  const externalFilterChains = [];
  const mixLabels = ['[tactile]'];
  const externalLegMap = {
    plane: extFlyby.path ? { path: resolvedFlyby, dur: flybyDur, volume: 1.85 } : null,
    train: extTrain.path ? { path: extTrain.path, dur: extTrain.duration, volume: 1.35 } : null,
    car: extCar.path ? { path: extCar.path, dur: extCar.duration, volume: 1.35 } : null,
    ship: extShip.path ? { path: extShip.path, dur: extShip.duration, volume: 1.2 } : null,
  };

  for (let i = 0; i < legs.length; i += 1) {
    const leg = legs[i];
    const legStart = Number(leg.startTime ?? 0);
    const legEnd = Number(leg.endTime ?? legStart);
    const legDur = Math.max(0.2, legEnd - legStart);
    const { panStart, panEnd, eastbound } = legDirectionPan(leg);
    const extLeg = externalLegMap[leg.mode] || null;
    if (cartoon && !extLeg) {
      addCartoonLegCue(L, R, leg, legStart, legDur, [panStart, panEnd], 7001 + i * 17);
      continue;
    }
    if (leg.mode === 'ship') {
      addSynthesizedShipHornCue(L, R, legStart, legDur, panStart);
    }

    if (extLeg) {
      const inputIdx = externalInputs.length + 1;
      const clipDur = Math.max(0.25, Math.min(legDur + 0.1, totalDuration - legStart));
      let clipStart = 0;
      if (leg.mode === 'plane') {
        clipStart = flybyClipStart(extLeg.dur, clipDur, i);
      } else if (leg.mode === 'car') {
        clipStart = extLeg.dur > 20 ? Math.min(Math.max(0, extLeg.dur - clipDur), 9.2) : 0;
      } else {
        clipStart =
          extLeg.dur > 500
            ? Math.min(Math.max(0, extLeg.dur - clipDur), 420 + i * 25)
            : extLeg.dur >= clipDur + 2
              ? Math.min(extLeg.dur - clipDur, (i % 3) * 1.5)
              : 0;
      }
      const needsLoop = extLeg.dur < clipStart + clipDur + 0.05;
      externalInputs.push({ path: extLeg.path, loop: needsLoop });
      const fadeDur =
        leg.mode === 'plane'
          ? Math.max(0.05, Math.min(1.1, clipDur * 0.28))
          : Math.max(0.05, Math.min(0.45, clipDur * 0.22));
      const fadeOutSt = Math.max(0, clipDur - fadeDur);
      const delayMs = Math.max(0, Math.round(legStart * 1000));
      const panFilter = eastbound ? 'aformat=channel_layouts=stereo,pan=stereo|c0=c1|c1=c0,' : 'aformat=channel_layouts=stereo,';
      // A ship's engine sits lower than a car or train, so its high-pass leaves that rumble in.
      const freqBand = {
        plane: 'highpass=f=65,lowpass=f=8500',
        ship: 'highpass=f=45,lowpass=f=7000',
      }[leg.mode] || 'highpass=f=80,lowpass=f=7500';
      const label = `[ext_leg_${i}]`;
      externalFilterChains.push(
        `[${inputIdx}:a]atrim=start=${clipStart.toFixed(2)}:duration=${clipDur.toFixed(3)},asetpts=PTS-STARTPTS,` +
          `${panFilter}${freqBand},aresample=${SR},` +
          `afade=t=in:st=0:d=${fadeDur.toFixed(3)},afade=t=out:st=${fadeOutSt.toFixed(3)}:d=${fadeDur.toFixed(3)},` +
          `volume=${extLeg.volume},adelay=${delayMs}|${delayMs}${label}`
      );
      mixLabels.push(label);
    } else if (leg.mode === 'plane') {
      addSynthesizedJetLegCue(L, R, legStart, legDur, panStart, panEnd, 3101 + i * 17);
    } else if (leg.mode === 'ship') {
      addSynthesizedShipWakeCue(L, R, legStart, legDur, panStart, 5301 + i * 17);
    } else if (leg.mode === 'train') {
      addSynthesizedTrainLegCue(L, R, legStart, legDur, panStart, panEnd, 4201 + i * 17);
    } else {
      addSynthesizedCarLegCue(L, R, legStart, legDur, panStart, panEnd);
    }
  }

  const weather = route.cartoon?.weather;
  if (weather) {
    // Each stop's weather sounds over its share of the video.
    legs.forEach((leg, i) => {
      const from = i ? Number(leg.startTime) : 0;
      const until = i === legs.length - 1 ? totalDuration : Number(legs[i + 1].startTime);
      const half = (until - from) / 2;
      const first = weather.stops[leg.fromId] || weather.stops[leg.toId];
      const last = weather.stops[leg.toId] || first;
      if (first) addWeatherBed(L, R, first, from, half + 0.4, 8101 + i * 31);
      if (last) addWeatherBed(L, R, last, from + half - 0.4, until - from - half + 0.4, 8111 + i * 31);
    });
    addThunder(L, R, weather.flashes || []);
  }

  // Mild city illustration board show/hide cues synchronized with clock.js sticker timing.
  const boardShowTimes = [];
  const boardHideTimes = [];
  if (boardSfx && (extBoardShow.path || extBoardHide.path)) {
    for (const seg of segments) {
      const segStart = Number(seg.start ?? 0);
      const segDur = Math.max(0, Number(seg.duration) || 0);
      if (seg.type === 'intro' && legs[0] && stopHasRenderableBoard(route, absDir, legs[0].fromId)) {
        boardShowTimes.push(segStart + 0.02);
        if (segDur > 1.55 && segStart + 1.55 < totalDuration - 0.15) {
          boardHideTimes.push(segStart + 1.55);
        }
      } else if (seg.type === 'transition') {
        const fromLeg = legs[seg.fromLegIndex];
        if (fromLeg && stopHasRenderableBoard(route, absDir, fromLeg.toId)) {
          const pauseEnd = Math.min(segDur * 0.72, 1.55);
          boardShowTimes.push(segStart);
          if (segStart + pauseEnd < totalDuration - 0.15) {
            boardHideTimes.push(segStart + pauseEnd);
          }
        }
      } else if (seg.type === 'outro') {
        const lastIdx = legs.length - 1;
        if (lastIdx >= 0 && stopHasRenderableBoard(route, absDir, legs[lastIdx].toId)) {
          const outroPauseSec =
            Number.isFinite(Number(route.outroPauseSec)) && Number(route.outroPauseSec) >= 0
              ? Number(route.outroPauseSec)
              : 1.0;
          boardShowTimes.push(segStart);
          const hideAt = segStart + 0.55 + outroPauseSec;
          if (hideAt < totalDuration - 0.15) {
            boardHideTimes.push(hideAt);
          }
        }
      }
    }
  }

  let boardCueCount = 0;
  if (extBoardShow.path && boardShowTimes.length > 0) {
    const inputIdx = externalInputs.length + 1;
    externalInputs.push({ path: extBoardShow.path, loop: false });
    boardCueCount += scheduleBoardCues(inputIdx, boardShowTimes, 0.85, 'bshow', externalFilterChains, mixLabels);
  }
  if (extBoardHide.path && boardHideTimes.length > 0) {
    const inputIdx = externalInputs.length + 1;
    externalInputs.push({ path: extBoardHide.path, loop: false });
    boardCueCount += scheduleBoardCues(inputIdx, boardHideTimes, 0.80, 'bhide', externalFilterChains, mixLabels);
  }

  // Final arrival chime only when --chime <file> is explicitly supplied.
  const lastLeg = legs[legs.length - 1];
  const lastLegEnd = lastLeg ? Number(lastLeg.endTime ?? totalDuration * 0.75) : totalDuration * 0.75;

  let usedExternalChime = false;
  if (resolvedChime && totalDuration - lastLegEnd > 0.35) {
    const inputIdx = externalInputs.length + 1;
    externalInputs.push({ path: resolvedChime, loop: false });
    const chimeStart = Math.min(totalDuration - 0.3, lastLegEnd + 0.06);
    const chimeDelayMs = Math.max(0, Math.round(chimeStart * 1000));
    const chimeDur = Math.max(0.25, Math.min(2.65, totalDuration - chimeStart - 0.05));
    const fadeOutDur = Math.min(0.45, chimeDur * 0.4);
    const fadeOutSt = Math.max(0, chimeDur - fadeOutDur);
    externalFilterChains.push(
      `[${inputIdx}:a]atrim=0:${chimeDur.toFixed(3)},asetpts=PTS-STARTPTS,aresample=${SR},` +
        `afade=t=in:st=0:d=0.015,afade=t=out:st=${fadeOutSt.toFixed(3)}:d=${fadeOutDur.toFixed(3)},` +
        `stereotools=balance_out=0.12,volume=0.88,adelay=${chimeDelayMs}|${chimeDelayMs}[ext_chime]`
    );
    mixLabels.push('[ext_chime]');
    usedExternalChime = true;
  }

  // Airport FIDS split-flap cascade synchronized with clock.js outroSummary flip reveal.
  const hasSplitFlap = Boolean(splitFlap && route.outroSummary?.style === 'fids');
  if (hasSplitFlap) {
    const outroPauseSec =
      Number.isFinite(Number(route.outroPauseSec)) && Number(route.outroPauseSec) >= 0
        ? Number(route.outroPauseSec)
        : 1.0;
    const summaryCueTime = Math.min(
      Math.max(0, totalDuration - 0.6),
      lastLegEnd + 0.55 + outroPauseSec + 0.50
    );
    const cascadeDur = Math.min(1.45, Math.max(0.35, totalDuration - summaryCueTime - 0.25));
    addSplitFlapCascadeCue(L, R, summaryCueTime, cascadeDur);
  }

  const tmpWav = path.join(os.tmpdir(), `travelmap-sfx-${process.pid}-${Date.now()}.wav`);
  try {
    writeWavStereo16(tmpWav, L, R, SR);
    const tailFadeDur = Math.min(0.22, totalDuration * 0.25);
    const tailFadeStart = Math.max(0, totalDuration - tailFadeDur);

    const mixStage =
      mixLabels.length > 1
        ? `${mixLabels.join('')}amix=inputs=${mixLabels.length}:duration=first:dropout_transition=0:normalize=0,`
        : `${mixLabels[0]}`;

    const filterComplex = [
      `[0:a]atrim=0:${totalDuration.toFixed(3)},asetpts=PTS-STARTPTS[tactile]`,
      ...externalFilterChains,
      `${mixStage}loudnorm=I=-18:TP=-1.5:LRA=11,alimiter=limit=0.89,` +
        `afade=t=out:st=${tailFadeStart.toFixed(3)}:d=${tailFadeDur.toFixed(3)},` +
        `atrim=0:${totalDuration.toFixed(3)},apad=whole_dur=${totalDuration.toFixed(3)}[out]`,
    ].join(';');

    const ffmpegArgs = ['-y', '-i', tmpWav];
    for (const ext of externalInputs) {
      if (ext.loop) ffmpegArgs.push('-stream_loop', '-1');
      ffmpegArgs.push('-i', ext.path);
    }
    ffmpegArgs.push(
      '-filter_complex', filterComplex,
      '-map', '[out]',
      '-ar', String(SR),
      '-ac', '2',
      '-c:a', 'pcm_s16le',
      resolvedOut
    );

    execFileSync('ffmpeg', ffmpegArgs, { stdio: 'pipe', windowsHide: true });
  } finally {
    fs.rmSync(tmpWav, { force: true });
  }

  if (!quiet) {
    console.log(
      `[sfx] Wrote ${resolvedOut} (${totalDuration.toFixed(2)}s @ ${SR}Hz stereo, pure SFX${boardCueCount ? `, ${boardCueCount} board-cues` : ''}${hasSplitFlap ? ', fids-splitflap' : ''})`
    );
  }

  return {
    outPath: resolvedOut,
    duration: totalDuration,
    sampleRate: SR,
    usedDefaultAssets: !noRecordings,
    style: sfxStyle,
    usedExternalFlyby: Boolean(resolvedFlyby && legs.some((l) => l.mode === 'plane')),
    usedExternalChime,
    boardCueCount,
    hasSplitFlap,
  };
}

if (isEntryPoint(import.meta.url)) {
  const args = parseCliArgs();
  if (args.help) {
    console.log(
      'Usage: node scripts/sfx.mjs --dir <projectDir> [--out <audio/sfx.wav>] [--flyby <file>] [--train <file>] [--car <file>] [--ship <file>] [--chime <file>] [--board-show <file>] [--board-hide <file>] [--no-board-sfx] [--no-splitflap] [--synth-only] [--style cartoon|real] [--quiet]'
    );
    process.exit(0);
  }
  buildSfx({
    projectDir: args.dir || '.',
    outPath: args.out || null,
    flybyPath: args.flyby || null,
    trainPath: args.train || null,
    carPath: args.car || null,
    shipPath: args.ship || null,
    chimePath: args.chime || null,
    boardShowPath: args['board-show'] || null,
    boardHidePath: args['board-hide'] || null,
    boardSfx: args['board-sfx'] !== false,
    splitFlap: args.splitflap !== false,
    synthOnly: Boolean(args['synth-only']),
    style: typeof args.style === 'string' ? args.style : null,
    quiet: Boolean(args.quiet),
  }).catch((err) => {
    console.error(`[sfx] Error: ${err.message}`);
    process.exit(1);
  });
}
