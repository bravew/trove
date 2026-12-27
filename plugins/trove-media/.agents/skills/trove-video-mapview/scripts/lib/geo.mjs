export const EARTH_RADIUS_KM = 6371.0088;

const DEG_TO_RAD = Math.PI / 180;
const RAD_TO_DEG = 180 / Math.PI;

export function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

export function normalizeLng(lng) {
  let x = ((lng + 180) % 360 + 360) % 360 - 180;
  if (x === -180 && lng > 0) x = 180;
  return x;
}

/**
 * Great-circle Haversine distance in kilometers between two { lat, lng } points.
 */
export function haversineKm(a, b) {
  const lat1 = a.lat * DEG_TO_RAD;
  const lat2 = b.lat * DEG_TO_RAD;
  const dLat = (b.lat - a.lat) * DEG_TO_RAD;
  const dLng = (b.lng - a.lng) * DEG_TO_RAD;
  const sinDLat = Math.sin(dLat / 2);
  const sinDLng = Math.sin(dLng / 2);
  const h =
    sinDLat * sinDLat +
    Math.cos(lat1) * Math.cos(lat2) * sinDLng * sinDLng;
  return 2 * EARTH_RADIUS_KM * Math.asin(Math.min(1, Math.sqrt(h)));
}

/**
 * Forward azimuth bearing in degrees [0, 360) from point a to point b.
 */
export function initialBearing(a, b) {
  const lat1 = a.lat * DEG_TO_RAD;
  const lat2 = b.lat * DEG_TO_RAD;
  const dLng = (b.lng - a.lng) * DEG_TO_RAD;
  const y = Math.sin(dLng) * Math.cos(lat2);
  const x =
    Math.cos(lat1) * Math.sin(lat2) -
    Math.sin(lat1) * Math.cos(lat2) * Math.cos(dLng);
  return (Math.atan2(y, x) * RAD_TO_DEG + 360) % 360;
}

/**
 * Shortest-arc angular interpolation between two bearings in degrees.
 */
export function interpolateAngle(aDeg, bDeg, u) {
  const diff = ((((bDeg - aDeg) % 360) + 540) % 360) - 180;
  return ((aDeg + diff * u) % 360 + 360) % 360;
}

function toUnitVec(pt) {
  const lat = pt.lat * DEG_TO_RAD;
  const lng = pt.lng * DEG_TO_RAD;
  const cosLat = Math.cos(lat);
  return [
    cosLat * Math.cos(lng),
    cosLat * Math.sin(lng),
    Math.sin(lat),
  ];
}

function fromUnitVec(v) {
  const len = Math.hypot(v[0], v[1], v[2]) || 1;
  const x = v[0] / len;
  const y = v[1] / len;
  const z = clamp(v[2] / len, -1, 1);
  return {
    lat: Math.asin(z) * RAD_TO_DEG,
    lng: Math.atan2(y, x) * RAD_TO_DEG,
  };
}

/**
 * Spherical linear interpolation along the shortest great-circle arc.
 * Properly handles antimeridian crossings (e.g., SFO -> Tokyo).
 */
export function slerpLatLng(a, b, u) {
  const t = clamp(u, 0, 1);
  if (t === 0) return { lat: a.lat, lng: normalizeLng(a.lng) };
  if (t === 1) return { lat: b.lat, lng: normalizeLng(b.lng) };

  const va = toUnitVec(a);
  const vb = toUnitVec(b);
  const dot = clamp(va[0] * vb[0] + va[1] * vb[1] + va[2] * vb[2], -1, 1);
  const omega = Math.acos(dot);

  if (omega < 1e-6) {
    return {
      lat: a.lat + (b.lat - a.lat) * t,
      lng: normalizeLng(a.lng + ((((b.lng - a.lng + 540) % 360) - 180) * t)),
    };
  }

  const sinOmega = Math.sin(omega);
  const w1 = Math.sin((1 - t) * omega) / sinOmega;
  const w2 = Math.sin(t * omega) / sinOmega;

  return fromUnitVec([
    va[0] * w1 + vb[0] * w2,
    va[1] * w1 + vb[1] * w2,
    va[2] * w1 + vb[2] * w2,
  ]);
}

/**
 * Build an elevated great-circle flight path with parabolic cruise altitude.
 */
export function buildFlightArc(from, to, { samples = 120, cruiseAltitudeM } = {}) {
  const count = Math.max(2, samples);
  const totalKm = haversineKm(from, to);
  const maxAlt = Number.isFinite(cruiseAltitudeM)
    ? cruiseAltitudeM
    : clamp(totalKm * 65, 25000, 650000);

  const pts = [];
  for (let i = 0; i < count; i += 1) {
    const u = i / (count - 1);
    const pos = slerpLatLng(from, to, u);
    const altitude = Math.round(Math.pow(Math.sin(Math.PI * u), 0.75) * maxAlt);
    pts.push({
      lat: Number(pos.lat.toFixed(6)),
      lng: Number(pos.lng.toFixed(6)),
      altitude,
      distanceKm: Number((totalKm * u).toFixed(3)),
      progress: Number(u.toFixed(6)),
    });
  }
  return pts;
}

/**
 * Decode standard Google precision-5 encoded polyline string into [{ lat, lng }].
 */
export function decodeEncodedPolyline(encoded) {
  const points = [];
  let index = 0;
  let lat = 0;
  let lng = 0;

  while (index < encoded.length) {
    let shift = 0;
    let result = 0;
    let byte;
    do {
      byte = encoded.charCodeAt(index++) - 63;
      result |= (byte & 0x1f) << shift;
      shift += 5;
    } while (byte >= 0x20);
    lat += (result & 1) !== 0 ? ~(result >> 1) : result >> 1;

    shift = 0;
    result = 0;
    do {
      byte = encoded.charCodeAt(index++) - 63;
      result |= (byte & 0x1f) << shift;
      shift += 5;
    } while (byte >= 0x20);
    lng += (result & 1) !== 0 ? ~(result >> 1) : result >> 1;

    points.push({ lat: lat / 1e5, lng: lng / 1e5, altitude: 0 });
  }
  return points;
}

/**
 * Unwrap longitudes continuously relative to the first point so interpolation
 * never jumps 360 degrees across the antimeridian.
 */
export function unwrapLongitudes(points) {
  if (!points.length) return [];
  const out = [{ ...points[0] }];
  for (let i = 1; i < points.length; i += 1) {
    const prevLng = out[i - 1].lng;
    let lng = points[i].lng;
    while (lng - prevLng > 180) lng -= 360;
    while (lng - prevLng < -180) lng += 360;
    out.push({ ...points[i], lng });
  }
  return out;
}

/**
 * Build a smooth Catmull-Rom corridor through waypoints (or gentle organic curve for 2 endpoints).
 */
export function buildSmoothCorridor(rawPoints, samples = 120, { bendFactor = 0.06 } = {}) {
  if (!rawPoints || rawPoints.length < 2) {
    throw new Error('buildSmoothCorridor requires at least 2 points.');
  }

  const unwrapped = unwrapLongitudes(rawPoints);
  let controlPoints = unwrapped;

  if (unwrapped.length === 2) {
    const a = unwrapped[0];
    const b = unwrapped[1];
    const dLat = b.lat - a.lat;
    const dLng = b.lng - a.lng;
    const mid = {
      lat: (a.lat + b.lat) / 2 - dLng * bendFactor,
      lng: (a.lng + b.lng) / 2 + dLat * bendFactor,
      altitude: ((a.altitude || 0) + (b.altitude || 0)) / 2,
    };
    controlPoints = [a, mid, b];
  }

  const dense = [];
  const segs = controlPoints.length - 1;
  const stepsPerSeg = Math.max(8, Math.ceil(samples / segs));

  for (let i = 0; i < segs; i += 1) {
    const p0 = controlPoints[Math.max(0, i - 1)];
    const p1 = controlPoints[i];
    const p2 = controlPoints[i + 1];
    const p3 = controlPoints[Math.min(controlPoints.length - 1, i + 2)];

    for (let s = 0; s < stepsPerSeg; s += 1) {
      if (i > 0 && s === 0) continue;
      const t = s / stepsPerSeg;
      const t2 = t * t;
      const t3 = t2 * t;
      const lat =
        0.5 *
        (2 * p1.lat +
          (-p0.lat + p2.lat) * t +
          (2 * p0.lat - 5 * p1.lat + 4 * p2.lat - p3.lat) * t2 +
          (-p0.lat + 3 * p1.lat - 3 * p2.lat + p3.lat) * t3);
      const lng =
        0.5 *
        (2 * p1.lng +
          (-p0.lng + p2.lng) * t +
          (2 * p0.lng - 5 * p1.lng + 4 * p2.lng - p3.lng) * t2 +
          (-p0.lng + 3 * p1.lng - 3 * p2.lng + p3.lng) * t3);
      dense.push({ lat, lng: normalizeLng(lng), altitude: 0 });
    }
  }
  const last = controlPoints[controlPoints.length - 1];
  dense.push({ lat: last.lat, lng: normalizeLng(last.lng), altitude: last.altitude || 0 });

  return resamplePath(dense, samples);
}

/**
 * Resample an arbitrary polyline by cumulative arc length into evenly spaced points
 * with normalized `progress` [0..1] and cumulative `distanceKm`.
 */
export function resamplePath(rawPoints, targetCount = 120) {
  if (!rawPoints || rawPoints.length === 0) return [];
  if (rawPoints.length === 1) {
    return [{ lat: rawPoints[0].lat, lng: normalizeLng(rawPoints[0].lng), altitude: rawPoints[0].altitude || 0, distanceKm: 0, progress: 0 }];
  }

  const unwrapped = unwrapLongitudes(rawPoints);
  const cum = [0];
  for (let i = 1; i < unwrapped.length; i += 1) {
    cum.push(cum[i - 1] + haversineKm(unwrapped[i - 1], unwrapped[i]));
  }
  const totalKm = cum[cum.length - 1];
  const count = Math.max(2, targetCount);
  const out = [];

  if (totalKm < 1e-6) {
    for (let i = 0; i < count; i += 1) {
      const u = i / (count - 1);
      out.push({
        lat: Number(unwrapped[0].lat.toFixed(6)),
        lng: Number(normalizeLng(unwrapped[0].lng).toFixed(6)),
        altitude: unwrapped[0].altitude || 0,
        distanceKm: 0,
        progress: Number(u.toFixed(6)),
      });
    }
    return out;
  }

  let segIdx = 0;
  for (let i = 0; i < count; i += 1) {
    const u = i / (count - 1);
    const targetDist = totalKm * u;
    while (segIdx < cum.length - 2 && cum[segIdx + 1] < targetDist) {
      segIdx += 1;
    }
    const segStart = cum[segIdx];
    const segEnd = cum[segIdx + 1];
    const span = segEnd - segStart;
    const localT = span > 1e-9 ? clamp((targetDist - segStart) / span, 0, 1) : 0;
    const a = unwrapped[segIdx];
    const b = unwrapped[segIdx + 1];

    const lat = a.lat + (b.lat - a.lat) * localT;
    const lng = normalizeLng(a.lng + (b.lng - a.lng) * localT);
    const alt = (a.altitude || 0) + ((b.altitude || 0) - (a.altitude || 0)) * localT;

    out.push({
      lat: Number(lat.toFixed(6)),
      lng: Number(lng.toFixed(6)),
      altitude: Math.round(alt),
      distanceKm: Number(targetDist.toFixed(3)),
      progress: Number(u.toFixed(6)),
    });
  }

  return out;
}

/** Share of a rail leg, at each end, where a station loop is looked for. The drawn train is about this long. */
const STATION_LOOP_SHARE = 0.15;

/**
 * Ease the loops that a railway makes beside its first and last station.
 *
 * The drawn train is far longer than a real one, so on a loop shorter than the train it
 * would fold over itself. Where the line turns by more than 100 degrees near an end, that
 * part becomes one curve that meets the rest of the line in its own direction. The rest of
 * the line and the total distance do not change.
 */
export function easeStationLoops(points) {
  const span = Math.round((points.length - 1) * STATION_LOOP_SHARE);
  if (span < 4) return points;
  const total = points[points.length - 1].distanceKm;

  const easeStart = (line) => {
    const bearings = [];
    for (let i = 0; i < span; i += 1) {
      if (haversineKm(line[i], line[i + 1]) > 1e-6) bearings.push(initialBearing(line[i], line[i + 1]));
    }
    const turn = (a, b) => Math.abs(((b - a + 540) % 360) - 180);
    if (!bearings.some((a, i) => bearings.slice(i + 1).some((b) => turn(a, b) > 100))) return line;

    const [start, join, next] = unwrapLongitudes([line[0], line[span], line[span + 1]]);
    const stepLat = next.lat - join.lat;
    const stepLng = next.lng - join.lng;
    const squeeze = Math.cos((join.lat * Math.PI) / 180);
    const reach = Math.hypot(join.lat - start.lat, (join.lng - start.lng) * squeeze) / 2;
    const step = Math.hypot(stepLat, stepLng * squeeze) || 1;
    const bend = { lat: join.lat - (stepLat / step) * reach, lng: join.lng - (stepLng / step) * reach };
    return line.map((point, i) => {
      if (i === 0 || i >= span) return point;
      const t = i / span;
      const mix = (key) => (1 - t) ** 2 * start[key] + 2 * t * (1 - t) * bend[key] + t ** 2 * join[key];
      return { ...point, lat: Number(mix('lat').toFixed(6)), lng: Number(normalizeLng(mix('lng')).toFixed(6)) };
    });
  };

  const eased = easeStart([...easeStart(points)].reverse()).reverse();
  if (eased.every((point, i) => point.lat === points[i].lat && point.lng === points[i].lng)) return points;
  const even = resamplePath(eased, points.length);
  const scale = total / (even[even.length - 1].distanceKm || 1);
  return even.map((point) => ({ ...point, distanceKm: Number((point.distanceKm * scale).toFixed(3)) }));
}

/**
 * Compute geographic bounds and center across a list of points.
 */
export function computeBounds(points) {
  const unwrapped = unwrapLongitudes(points);
  let minLat = 90;
  let maxLat = -90;
  let minLng = Infinity;
  let maxLng = -Infinity;
  for (const p of unwrapped) {
    if (p.lat < minLat) minLat = p.lat;
    if (p.lat > maxLat) maxLat = p.lat;
    if (p.lng < minLng) minLng = p.lng;
    if (p.lng > maxLng) maxLng = p.lng;
  }
  return {
    minLat,
    maxLat,
    minLng: normalizeLng(minLng),
    maxLng: normalizeLng(maxLng),
    center: {
      lat: (minLat + maxLat) / 2,
      lng: normalizeLng((minLng + maxLng) / 2),
    },
  };
}

/**
 * Recommended camera range (meters) for overview and chase phases.
 */
export function recommendedCameraRangeM(distanceKm, view) {
  if (view === 'globe') {
    return {
      endpointRangeM: clamp(distanceKm * 280, 280000, 1400000),
      peakRangeM: clamp(distanceKm * 1050, 1400000, 11500000),
    };
  }
  // A drive across one city needs a much closer camera than a trip between cities,
  // or the vehicle covers the whole route and hardly seems to move.
  return {
    endpointRangeM: clamp(distanceKm * 320, clamp(distanceKm * 1200, 6000, 85000), 280000),
    chaseRangeM: clamp(distanceKm * 620, clamp(distanceKm * 2100, 10000, 145000), 440000),
  };
}

/** Height of the ground seen, as a share of the camera range, through the 35 degree lens every engine uses. */
export const VIEW_HEIGHT_PER_RANGE = 2 * Math.tan((35 * DEG_TO_RAD) / 2);

/**
 * The smallest circle on the globe around some places: its middle, and its radius in degrees.
 * The middle of the latitude and longitude ranges is far from this one when places are oceans apart.
 */
export function enclosingCap(points) {
  const farthestFrom = (centre) => {
    let far = { point: points[0], km: -1 };
    for (const point of points) {
      const km = haversineKm(centre, point);
      if (km > far.km) far = { point, km };
    }
    return far;
  };
  // Step towards the farthest place by less each time (Badoiu and Clarkson's method).
  let center = { lat: points[0].lat, lng: normalizeLng(points[0].lng) };
  for (let i = 1; i <= 400; i += 1) center = slerpLatLng(center, farthestFrom(center).point, 1 / (i + 1));
  return { center, radiusDeg: farthestFrom(center).km / EARTH_RADIUS_KM / DEG_TO_RAD };
}

/** Camera range that shows every pin with room for its name. One pin gets its town, not its street. */
export function pinRangeM(bounds, aspect = 16 / 9) {
  let dLng = Math.abs(bounds.maxLng - bounds.minLng);
  if (dLng > 180) dLng = 360 - dLng;
  const highKm = (bounds.maxLat - bounds.minLat) * 111.32;
  const wideKm = dLng * 111.32 * Math.max(0.2, Math.cos(bounds.center.lat * DEG_TO_RAD));
  const viewKm = Math.max(highKm / 0.5, wideKm / (0.58 * aspect));
  return Math.round(clamp((viewKm * 1000) / VIEW_HEIGHT_PER_RANGE, 14000, 13800000));
}

/** The same for a globe, where the pins lie inside a circle seen from above its middle. */
export function globePinRangeM(radiusDeg, aspect = 16 / 9) {
  const acrossKm = 2 * EARTH_RADIUS_KM * Math.sin(Math.min(90, radiusDeg) * DEG_TO_RAD);
  const viewKm = acrossKm / Math.min(0.62, 0.62 * aspect);
  return Math.round(clamp((viewKm * 1000) / VIEW_HEIGHT_PER_RANGE, 14000, 34000000));
}

/**
 * Compute full-route outro camera range to frame all completed legs cleanly.
 */
export function recommendedFullRouteRangeM(bounds, totalDistanceKm) {
  const spanLatKm = Math.abs((bounds.maxLat || 0) - (bounds.minLat || 0)) * 111.32;
  let dLng = Math.abs((bounds.maxLng || 0) - (bounds.minLng || 0));
  if (dLng > 180) dLng = 360 - dLng;
  const midLat = ((bounds.minLat || 0) + (bounds.maxLat || 0)) / 2;
  const spanLngKm = dLng * 111.32 * Math.max(0.2, Math.cos(midLat * DEG_TO_RAD));
  const spanKm = Math.max(spanLatKm * 1.65, spanLngKm, Number(totalDistanceKm || 0) * 0.65);
  return clamp(spanKm * 1550, 35000, 13800000);
}
