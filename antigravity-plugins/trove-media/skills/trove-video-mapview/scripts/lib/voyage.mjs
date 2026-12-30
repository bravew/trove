/**
 * Sea legs and the whole-route ("voyage") camera.
 *
 * A ship has no road network to route on, so its course is the one the author wrote:
 * the stops and the leg's waypoints. The camera holds still with the whole course in view.
 */
import { initialBearing, haversineKm, normalizeLng, resamplePath, unwrapLongitudes } from './geo.mjs';

const DEG = Math.PI / 180;
const EARTH_RADIUS_M = 6371008.8;
const M_PER_DEG = (Math.PI * EARTH_RADIUS_M) / 180;

/** The lens every map engine uses, top to bottom. */
const VERTICAL_FOV_DEG = 35;

/** The most a corner is rounded off, so that a smoothed course stays close to the waypoints around land. */
const MAX_CORNER_CUT_KM = 8;

/** Where the course may sit in the frame: the title is above it, port names need room at the sides. */
const SAFE_BOX = { left: 0.14, right: 0.86, top: 0.24, bottom: 0.88 };

const MIN_RANGE_M = 4000;

function roundCorners(points) {
  const out = [points[0]];
  for (let i = 1; i < points.length - 1; i += 1) {
    const corner = points[i];
    for (const neighbour of [points[i - 1], points[i + 1]]) {
      const km = haversineKm(corner, neighbour);
      const share = km > 0 ? Math.min(0.25, MAX_CORNER_CUT_KM / km) : 0;
      out.push({
        lat: corner.lat + (neighbour.lat - corner.lat) * share,
        lng: corner.lng + (neighbour.lng - corner.lng) * share,
      });
    }
  }
  out.push(points[points.length - 1]);
  return out;
}

/** A course through the given places, in order, with its corners rounded. */
export function buildSeaRoute(places, samples = 240) {
  let course = unwrapLongitudes(places);
  for (let pass = 0; pass < 3; pass += 1) course = roundCorners(course);
  return resamplePath(course, samples);
}

/** Time along a distance-sampled course. Unwrap before averaging so a turn
 * through north or a near reversal never spins the bow the long way around.
 * Give each degree of rudder response extra screen time without moving the
 * track closer to shore. The clock can seek any frame independently. */
export function vehicleMotion(points, durationSec, { responseDegPerSec = 65, lookAhead = 0.55, sharpness = 1 } = {}) {
  const last = points.length - 1;
  const bearings = [];
  for (let i = 0; i < last; i++) {
    const prev = bearings.at(-1);
    if (haversineKm(points[i], points[i + 1]) < 1e-6) {
      bearings.push(prev ?? initialBearing(points[i], points[i + 1]));
      continue;
    }
    const angle = initialBearing(points[i], points[i + 1]);
    bearings.push((prev ?? angle) + normalizeLng(angle - (prev ?? angle)));
  }
  // A raised cosine spreads the helm change over about one screen second.
  const radius = Math.max(2, Math.round(last * Math.min(0.06, lookAhead / durationSec)));
  let elapsed = 0;
  const motion = [];
  for (let i = 0; i <= last; i++) {
    let heading = 0;
    for (let j = -radius; j < radius; j++) {
      const weight = (1 + Math.cos(Math.PI * (j + 0.5) / radius)) / (2 * radius);
      heading += weight * bearings[Math.max(0, Math.min(last - 1, i + j))];
    }
    if (i) elapsed += durationSec / last + sharpness * Math.abs(heading - motion[i - 1].heading) / responseDegPerSec;
    motion.push({ heading, time: elapsed });
  }
  return motion.map(({ heading, time }) => ({ heading, time: time / elapsed }));
}

export function shipMotion(points, durationSec) {
  return vehicleMotion(points, durationSec);
}

/** Road speed: firm braking at sharp bends, a shorter response than a ship. */
export function carMotion(points, durationSec) {
  return vehicleMotion(points, durationSec, { responseDegPerSec: 45, lookAhead: 0.4, sharpness: 1.3 });
}

/**
 * Where ground points land in the frame for a north-up camera looking at `center`
 * from `rangeM` away, tilted `tilt` degrees from straight down.
 * Returns shares of the frame: 0,0 is the top left corner and 1,1 the bottom right.
 */
export function projectToFrame(points, { center, rangeM, tilt }, { width, height }) {
  const focal = height / 2 / Math.tan((VERTICAL_FOV_DEG * DEG) / 2);
  const sin = Math.sin(tilt * DEG);
  const cos = Math.cos(tilt * DEG);
  const cosLat = Math.cos(center.lat * DEG);
  return points.map((point) => {
    const east = normalizeLng(point.lng - center.lng) * M_PER_DEG * cosLat;
    const north = (point.lat - center.lat) * M_PER_DEG;
    // The ground falls away from the tangent plane as the earth curves.
    const up = -(east * east + north * north) / (2 * EARTH_RADIUS_M);
    const depth = rangeM + north * sin - up * cos;
    const above = north * cos + up * sin;
    return {
      x: 0.5 + (focal * east) / depth / width,
      y: 0.5 - (focal * above) / depth / height,
    };
  });
}

/** The centre and range that put every point inside the safe box of the frame at this tilt. */
export function fitVoyageCamera(points, { tilt = 45, width = 1920, height = 1080 } = {}) {
  const course = unwrapLongitudes(points);
  const lats = course.map((p) => p.lat);
  const lngs = course.map((p) => p.lng);
  const center = {
    lat: (Math.min(...lats) + Math.max(...lats)) / 2,
    lng: (Math.min(...lngs) + Math.max(...lngs)) / 2,
  };
  const spanM = Math.max(
    (Math.max(...lats) - Math.min(...lats)) * M_PER_DEG,
    (Math.max(...lngs) - Math.min(...lngs)) * M_PER_DEG * Math.cos(center.lat * DEG)
  );
  let rangeM = Math.max(MIN_RANGE_M, spanM * 2);
  const focal = height / 2 / Math.tan((VERTICAL_FOV_DEG * DEG) / 2);

  for (let step = 0; step < 24; step += 1) {
    const seen = projectToFrame(course, { center, rangeM, tilt }, { width, height });
    const xs = seen.map((p) => p.x);
    const ys = seen.map((p) => p.y);
    const offsetX = (Math.min(...xs) + Math.max(...xs)) / 2 - (SAFE_BOX.left + SAFE_BOX.right) / 2;
    const offsetY = (Math.min(...ys) + Math.max(...ys)) / 2 - (SAFE_BOX.top + SAFE_BOX.bottom) / 2;
    center.lng += (offsetX * width * rangeM) / focal / (M_PER_DEG * Math.cos(center.lat * DEG));
    center.lat -= (offsetY * height * rangeM) / focal / (M_PER_DEG * Math.cos(tilt * DEG));

    const fill = Math.max(
      (Math.max(...xs) - Math.min(...xs)) / (SAFE_BOX.right - SAFE_BOX.left),
      (Math.max(...ys) - Math.min(...ys)) / (SAFE_BOX.bottom - SAFE_BOX.top)
    );
    rangeM = Math.max(MIN_RANGE_M, rangeM * fill);
  }

  return {
    center: { lat: Number(center.lat.toFixed(6)), lng: Number(normalizeLng(center.lng).toFixed(6)) },
    rangeM: Math.round(rangeM),
    tilt,
  };
}
