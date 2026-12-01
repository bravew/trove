import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { checkFfmpeg, isEntryPoint, parseCliArgs } from './lib/env.mjs';

const SR = 48000;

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

/** Pure-JS synthesized high-speed rail aerodynamic glide + subtle rail seam cadence. */
function addSynthesizedTrainLegCue(L, R, startSec, durSec, panStart, panEnd, seed = 4201) {
  const startIdx = Math.floor(startSec * SR);
  const len = Math.floor(durSec * SR);
  const fade = Math.min(0.65, durSec * 0.2);
  const pink = createPinkNoise(createRng(seed));
  const bp = createBandpass();
  let lastSeam = -1;
  let seamEnv = 0;
  for (let n = 0; n < len; n += 1) {
    const idx = startIdx + n;
    if (idx < 0 || idx >= L.length) continue;
    const t = n / SR;
    const u = len > 1 ? n / (len - 1) : 0.5;
    const env =
      clamp(t / Math.max(0.04, fade), 0, 1) *
      clamp((durSec - t) / Math.max(0.04, fade), 0, 1);
    const aero = bp(pink(), lerp(420, 660, Math.sin(Math.PI * u)), 1.0) * 0.11;
    const seamBucket = Math.floor(t / 0.36);
    if (seamBucket !== lastSeam) {
      lastSeam = seamBucket;
      seamEnv = 1;
    } else {
      seamEnv *= 0.994;
    }
    const pulse = Math.sin(2 * Math.PI * 145 * t) * seamEnv * 0.022;
    addStereoSample(L, R, idx, (aero + pulse) * env, lerp(panStart, panEnd, u));
  }
}

/** Pure-JS synthesized road / tire wind cruise bed for car legs. */
function addSynthesizedCarLegCue(L, R, startSec, durSec, panStart, panEnd, seed = 5301) {
  const startIdx = Math.floor(startSec * SR);
  const len = Math.floor(durSec * SR);
  const fade = Math.min(0.5, durSec * 0.2);
  const pink = createPinkNoise(createRng(seed));
  const bp = createBandpass();
  for (let n = 0; n < len; n += 1) {
    const idx = startIdx + n;
    if (idx < 0 || idx >= L.length) continue;
    const t = n / SR;
    const u = len > 1 ? n / (len - 1) : 0.5;
    const env =
      clamp(t / Math.max(0.04, fade), 0, 1) *
      clamp((durSec - t) / Math.max(0.04, fade), 0, 1);
    const road = bp(pink(), lerp(220, 340, Math.sin(Math.PI * u)), 0.85) * 0.095;
    addStereoSample(L, R, idx, road * env, lerp(panStart, panEnd, u));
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

/**
 * Generate a pure-SFX stereo WAV track synchronized to `route.json`.
 * Zero background music and zero camera zoom whoosh sweeps.
 */
export async function buildSfx({
  projectDir = '.',
  outPath = null,
  flybyPath = null,
  chimePath = null,
  splitFlap = true,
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

  const resolvedFlyby = flybyPath ? path.resolve(flybyPath) : null;
  if (resolvedFlyby && !fs.existsSync(resolvedFlyby)) {
    throw new Error(`--flyby audio file not found: ${resolvedFlyby}`);
  }
  const flybyDur = resolvedFlyby ? probeDurationSec(resolvedFlyby) : 0;
  if (resolvedFlyby && flybyDur <= 0) {
    throw new Error(`--flyby audio file could not be read by ffprobe: ${resolvedFlyby}`);
  }
  const resolvedChime = chimePath ? path.resolve(chimePath) : null;
  if (resolvedChime && !fs.existsSync(resolvedChime)) {
    throw new Error(`--chime audio file not found: ${resolvedChime}`);
  }

  const resolvedOut = path.resolve(outPath || path.join(absDir, 'audio', 'sfx.wav'));
  fs.mkdirSync(path.dirname(resolvedOut), { recursive: true });

  const legs = route.legs || [];
  const segments = route.segments || [];
  const totalSamples = Math.max(1, Math.ceil(totalDuration * SR));
  const L = new Float64Array(totalSamples);
  const R = new Float64Array(totalSamples);

  // Subtle room tone bed so there is never dead digital silence.
  addGlobeAirBed(L, R, totalDuration);

  // Origin pin lock during intro establish beat.
  const introSeg = segments.find((s) => s.type === 'intro');
  const introDur = introSeg ? Math.max(0.2, Number(introSeg.duration) || 1.0) : 1.0;
  addPinLockCue(L, R, Math.min(0.22, introDur * 0.25), 0.15, 1.0);

  const externalInputs = [];
  const externalFilterChains = [];
  const mixLabels = ['[tactile]'];

  for (let i = 0; i < legs.length; i += 1) {
    const leg = legs[i];
    const legStart = Number(leg.startTime ?? 0);
    const legEnd = Number(leg.endTime ?? legStart);
    const legDur = Math.max(0.2, legEnd - legStart);
    const { panStart, panEnd, eastbound } = legDirectionPan(leg);

    if (leg.mode === 'plane' && resolvedFlyby) {
      const inputIdx = externalInputs.length + 1;
      externalInputs.push(resolvedFlyby);
      const clipDur = Math.max(0.25, Math.min(legDur + 0.1, totalDuration - legStart));
      const clipStart = flybyClipStart(flybyDur, clipDur, i);
      const fadeDur = Math.max(0.05, Math.min(1.1, clipDur * 0.28));
      const fadeOutSt = Math.max(0, clipDur - fadeDur);
      const delayMs = Math.max(0, Math.round(legStart * 1000));
      const panFilter = eastbound ? 'pan=stereo|c0=c1|c1=c0,' : '';
      const label = `[ext_leg_${i}]`;
      externalFilterChains.push(
        `[${inputIdx}:a]atrim=start=${clipStart.toFixed(2)}:duration=${clipDur.toFixed(3)},asetpts=PTS-STARTPTS,` +
          `${panFilter}highpass=f=65,lowpass=f=8500,aresample=${SR},` +
          `afade=t=in:st=0:d=${fadeDur.toFixed(3)},afade=t=out:st=${fadeOutSt.toFixed(3)}:d=${fadeDur.toFixed(3)},` +
          `volume=1.85,adelay=${delayMs}|${delayMs}${label}`
      );
      mixLabels.push(label);
    } else if (leg.mode === 'plane') {
      addSynthesizedJetLegCue(L, R, legStart, legDur, panStart, panEnd, 3101 + i * 17);
    } else if (leg.mode === 'train') {
      addSynthesizedTrainLegCue(L, R, legStart, legDur, panStart, panEnd, 4201 + i * 17);
    } else {
      addSynthesizedCarLegCue(L, R, legStart, legDur, panStart, panEnd, 5301 + i * 17);
    }

    if (legDur >= 0.7) {
      const popAt = Math.max(legStart + 0.35, legEnd - Math.min(1.9, legDur * 0.45));
      addUiPopCue(L, R, popAt, panEnd * 0.5);
    }
  }

  // Intermediate layover or stop reveal transitions.
  for (const seg of segments) {
    if (seg.type !== 'transition') continue;
    const fromLeg = legs[seg.fromLegIndex];
    const segStart = Number(seg.start ?? 0);
    if (fromLeg && stopHasIcon(route, fromLeg.toId)) {
      addIllustrationPopCue(L, R, segStart, 0.06);
    } else {
      addPinLockCue(L, R, segStart, -0.10, 0.72);
    }
  }

  // Final arrival cue (illustration reveal pop or pin lock + optional cabin arrival chime).
  const lastLeg = legs[legs.length - 1];
  const lastLegEnd = lastLeg ? Number(lastLeg.endTime ?? totalDuration * 0.75) : totalDuration * 0.75;
  if (lastLeg && stopHasIcon(route, lastLeg.toId)) {
    addIllustrationPopCue(L, R, lastLegEnd, 0.08);
  } else {
    addPinLockCue(L, R, lastLegEnd, 0.08, 0.9);
  }

  let usedExternalChime = false;
  if (resolvedChime && totalDuration - lastLegEnd > 0.35) {
    const inputIdx = externalInputs.length + 1;
    externalInputs.push(resolvedChime);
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
  } else if (lastLeg && lastLeg.mode === 'plane' && totalDuration - lastLegEnd > 0.35) {
    addSynthesizedArrivalChimeCue(L, R, Math.min(totalDuration - 0.3, lastLegEnd + 0.06), 0.10);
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
      ffmpegArgs.push('-i', ext);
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
      `[sfx] Wrote ${resolvedOut} (${totalDuration.toFixed(2)}s @ ${SR}Hz stereo, pure SFX${hasSplitFlap ? ', fids-splitflap' : ''})`
    );
  }

  return {
    outPath: resolvedOut,
    duration: totalDuration,
    sampleRate: SR,
    usedExternalFlyby: Boolean(resolvedFlyby && legs.some((l) => l.mode === 'plane')),
    usedExternalChime,
    hasSplitFlap,
  };
}

if (isEntryPoint(import.meta.url)) {
  const args = parseCliArgs();
  if (args.help) {
    console.log(
      'Usage: node scripts/sfx.mjs --dir <projectDir> [--out <audio/sfx.wav>] [--flyby <file>] [--chime <file>] [--no-splitflap] [--quiet]'
    );
    process.exit(0);
  }
  buildSfx({
    projectDir: args.dir || '.',
    outPath: args.out || null,
    flybyPath: args.flyby || null,
    chimePath: args.chime || null,
    splitFlap: args.splitflap !== false,
    quiet: Boolean(args.quiet),
  }).catch((err) => {
    console.error(`[sfx] Error: ${err.message}`);
    process.exit(1);
  });
}
