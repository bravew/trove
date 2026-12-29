/**
 * The low drive camera (`"camera": "chase"`): it follows a car low over 3D terrain, turns only
 * gradually, and looks down more steeply only where a mountain would otherwise hide the road.
 * The whole path is computed here, once, so the page only interpolates between keyframes.
 */
import { haversineKm, initialBearing } from './geo.mjs';

const DEG = Math.PI / 180;
const EARTH_M = 6371008.8;
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const lerp = (a, b, u) => a + (b - a) * u;
const ease = (u) => u * u * (3 - 2 * u);
/** Shortest signed angle from one bearing to another, in degrees. */
const turn = (from, to) => ((((to - from) % 360) + 540) % 360) - 180;

export const CHASE_TILT = { start: 64, end: 68, lowest: 35 };
/** Degrees of clear air asked for between the line of sight and the ground under it. */
const CLEARANCE_DEG = 4;
const RAY_STEPS = Array.from({ length: 24 }, (_, i) => 0.04 + i * 0.026);

/** The road as a function of metres travelled. Longitudes run on across the date line. */
function roadOf(points) {
  const line = [{ lat: points[0].lat, lng: points[0].lng }];
  const dist = [0];
  for (let i = 1; i < points.length; i += 1) {
    const before = line[i - 1].lng;
    line.push({ lat: points[i].lat, lng: before + turn(before, points[i].lng) });
    dist.push(dist[i - 1] + haversineKm(points[i - 1], points[i]) * 1000);
  }
  const total = dist[dist.length - 1] || 1;
  const at = (s) => {
    const d = clamp(s, 0, total);
    let i = 1;
    while (i < dist.length - 1 && dist[i] < d) i += 1;
    const f = clamp((d - dist[i - 1]) / Math.max(1e-6, dist[i] - dist[i - 1]), 0, 1);
    return { lat: lerp(line[i - 1].lat, line[i].lat, f), lng: lerp(line[i - 1].lng, line[i].lng, f) };
  };
  return { line, total, at };
}

/** Gaussian average along the road, so bends and switchbacks do not shake the view. */
function smoothed(road, s, sigma) {
  let lat = 0;
  let lng = 0;
  let sum = 0;
  for (let k = -12; k <= 12; k += 1) {
    const z = k / 5;
    const w = Math.exp(-0.5 * z * z);
    const p = road.at(s + z * sigma);
    lat += p.lat * w;
    lng += p.lng * w;
    sum += w;
  }
  return { lat: lat / sum, lng: lng / sum };
}

const neighbours = (list, i, w) => list.slice(Math.max(0, i - w), i + w + 1);
const mean = (list) => list.reduce((a, b) => a + b, 0) / list.length;

/** The lowest value nearby, then averaged: it changes gently and never exceeds any input. */
export function gentleCeiling(values, w) {
  const low = values.map((_, i) => Math.min(...neighbours(values, i, w)));
  return low.map((_, i) => mean(neighbours(low, i, w)));
}

/** The one compass direction the drive is filmed along. A round trip uses its farthest point. */
function overallBearing(road, sigma) {
  const start = smoothed(road, 0, sigma);
  const end = smoothed(road, road.total, sigma);
  if (haversineKm(start, end) * 1000 >= road.total * 0.3) return initialBearing(start, end);
  let far = end;
  for (const p of road.line) if (haversineKm(start, p) > haversineKm(start, far)) far = p;
  return initialBearing(start, far);
}

/**
 * Keyframes for one drive, evenly spaced over its progress:
 * `[lat, lng, groundM, rangeM, tilt, heading, vehicleAltitudeM]`.
 * Headings are continuous (they may pass 360), so they can be interpolated directly.
 */
export async function buildChaseCamera({ points, durationSec }, elevationAt) {
  const road = roadOf(points);
  // The ground covered per second of film sets how far back the camera must be.
  const base = clamp((road.total / Math.max(1, durationSec)) * 2.3, 6000, 25000);
  const sigma = clamp(road.total * 0.07, base * 0.08, base * 0.3);
  const overall = overallBearing(road, road.total * 0.04);
  const count = clamp(Math.round(durationSec * 17), 31, 181);
  const window = Math.round((count - 1) * 0.1);

  const shots = [];
  for (let i = 0; i < count; i += 1) {
    const u = i / (count - 1);
    const s = u * road.total;
    const target = smoothed(road, s + base * 0.11, sigma);
    const local = initialBearing(
      smoothed(road, s - road.total * 0.15, sigma),
      smoothed(road, s + road.total * 0.3, sigma)
    );
    shots.push({
      car: road.at(s),
      target,
      range: lerp(base * 1.2, base * 0.95, ease(u)),
      nominal: lerp(CHASE_TILT.start, CHASE_TILT.end, ease(u)),
      turnBy: clamp(0.6 * turn(overall, local), -30, 30),
    });
  }
  const turns = shots.map((_, i) => mean(neighbours(shots.map((x) => x.turnBy), i, window)));
  shots.forEach((shot, i) => {
    shot.heading = overall + turns[i];
  });

  for (const shot of shots) {
    shot.ground = await elevationAt(shot.target.lat, shot.target.lng);
    shot.carGround = await elevationAt(shot.car.lat, shot.car.lng);
    shot.clear = await clearTilt(shot, base, elevationAt);
  }
  const tilts = gentleCeiling(shots.map((shot) => shot.clear), window);
  // Terrain under the camera target is averaged so the view does not bob with every dip.
  const grounds = shots.map((_, i) => mean(neighbours(shots.map((x) => x.ground), i, window)));

  return {
    frames: shots.map((shot, i) => [
      Number(shot.target.lat.toFixed(6)),
      Number(shot.target.lng.toFixed(6)),
      Number(grounds[i].toFixed(1)),
      Math.round(shot.range),
      Number(Math.min(tilts[i], shot.nominal).toFixed(2)),
      Number(shot.heading.toFixed(2)),
      Number((shot.carGround + 20).toFixed(1)),
    ]),
  };
}

/** The steepest tilt, up to the nominal one, from which the camera sees the car over the ground. */
async function clearTilt(shot, base, elevationAt) {
  const { car, target, range, nominal, heading, ground, carGround } = shot;
  const kx = DEG * EARTH_M * Math.cos(car.lat * DEG);
  const ky = DEG * EARTH_M;
  const back = range * Math.sin(nominal * DEG);
  // Camera position in metres east and north of the car.
  const east = (target.lng - car.lng) * kx - back * Math.sin(heading * DEG);
  const north = (target.lat - car.lat) * ky - back * Math.cos(heading * DEG);
  const away = Math.hypot(east, north);
  const eye = carGround + 20;

  const ray = [];
  for (const step of RAY_STEPS) {
    const dist = step * away;
    if (dist < base * 0.05) continue;
    const h = await elevationAt(car.lat + (north * step) / ky, car.lng + (east * step) / kx);
    ray.push({ dist, angle: Math.atan2(h - eye, dist) });
  }

  for (let tilt = nominal; tilt > CHASE_TILT.lowest; tilt -= 1) {
    const reach = away - back + range * Math.sin(tilt * DEG);
    const sight = Math.atan2(ground + range * Math.cos(tilt * DEG) - eye, reach);
    if (ray.every((p) => p.dist >= reach || sight - p.angle >= CLEARANCE_DEG * DEG)) return tilt;
  }
  return CHASE_TILT.lowest;
}
