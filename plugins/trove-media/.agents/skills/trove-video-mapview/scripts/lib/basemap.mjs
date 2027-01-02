/**
 * Real geography for the cartoon map: water, borders, mountain ranges and towns.
 *
 * Whole public files are downloaded once and clipped here, so no place of the
 * trip is ever sent to a server. Natural Earth (public domain) gives the shapes
 * and is pinned by release and hash. GeoNames (CC BY 4.0) gives the towns and is
 * updated daily, so it cannot be pinned.
 */
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import zlib from 'node:zlib';

const RELEASE = 'v5.1.2';
const NE_BASE = `https://raw.githubusercontent.com/nvkelso/natural-earth-vector/${RELEASE}/geojson`;
const NE_FILES = {
  ne_10m_land: '1ac90796408bc6ad6911d69448485d3c4dbf2190370080368a09976e1c9f7416',
  ne_10m_lakes: '2d036f53dedec578001c5c30c2959ee7d4eebc1306900fa4367c49929ec8f2d9',
  ne_10m_rivers_lake_centerlines: 'bb854a900ecbd3b408df46d5e16e3e0f974ba55993f9d8b5c26e855273c0905a',
  ne_10m_rivers_north_america: 'dcd2348655a5f3d0ea7be35024073ab24f09115d2e4efb77e7bc0a33567db682',
  ne_10m_admin_0_boundary_lines_land: '74d9c16229c095fde65943a9919e337682f044bcebccb120764f38edf3b70f4a',
  ne_10m_admin_1_states_provinces_lines: '1a1f30ccaaf4cc9c4bde34266f0b8cbb955d3a4cf254b756912255f2ec7c75b6',
  ne_10m_geography_regions_polys: 'b7b26e50ea917d3696aec87f932def2bf5f890f5770e441d59c162c6f4c92a77',
};
const TOWNS_URL = 'https://download.geonames.org/export/dump/cities5000.zip';
export const GEONAMES_CREDIT = 'Town names © GeoNames (geonames.org), CC BY 4.0';

const KM_PER_DEG = 111.32;
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

function cacheDir() {
  const base = process.env.XDG_CACHE_HOME || path.join(os.homedir(), '.cache');
  return path.join(base, 'travelmap', `geodata-${RELEASE}`);
}

async function download(url) {
  const response = await fetch(url, { signal: AbortSignal.timeout(180000) });
  if (!response.ok) throw new Error(`${url} answered ${response.status}`);
  return Buffer.from(await response.arrayBuffer());
}

/** The first file of a zip archive. */
export function unzipFirst(zip) {
  let end = zip.length - 22;
  while (end >= 0 && zip.readUInt32LE(end) !== 0x06054b50) end -= 1;
  if (end < 0) throw new Error('not a zip archive');
  const entry = zip.readUInt32LE(end + 16);
  const method = zip.readUInt16LE(entry + 10);
  const size = zip.readUInt32LE(entry + 20);
  const local = zip.readUInt32LE(entry + 42);
  const start = local + 30 + zip.readUInt16LE(local + 26) + zip.readUInt16LE(local + 28);
  const data = zip.subarray(start, start + size);
  return method === 0 ? data : zlib.inflateRawSync(data);
}

/**
 * One data file, from `TRAVELMAP_GEODATA_DIR` when set (used as it is, never
 * downloaded), else from the user's cache, downloading it the first time.
 */
async function dataFile(name, fetchIt) {
  const given = process.env.TRAVELMAP_GEODATA_DIR;
  if (given) {
    const file = path.join(given, name);
    return fs.existsSync(file) ? fs.readFileSync(file, 'utf8') : null;
  }
  const file = path.join(cacheDir(), name);
  if (fs.existsSync(file)) return fs.readFileSync(file, 'utf8');
  const body = await fetchIt();
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const partial = `${file}.${process.pid}.part`;
  fs.writeFileSync(partial, body);
  fs.renameSync(partial, file);
  return body.toString('utf8');
}

async function naturalEarth(id) {
  const text = await dataFile(`${id}.geojson`, async () => {
    const body = await download(`${NE_BASE}/${id}.geojson`);
    const hash = crypto.createHash('sha256').update(body).digest('hex');
    if (hash !== NE_FILES[id]) throw new Error(`${id} does not match its recorded hash`);
    return body;
  });
  return text ? JSON.parse(text).features : [];
}

async function towns() {
  const text = await dataFile('cities5000.txt', async () => unzipFirst(await download(TOWNS_URL)));
  return (text || '').split('\n').flatMap((line) => {
    const f = line.split('\t');
    // PPLX is a part of a town, not a town of its own.
    return f.length > 14 && f[7] !== 'PPLX' && Number(f[14]) >= 10000 ? [{ name: f[1], lat: Number(f[4]), lng: Number(f[5]), country: f[8], pop: Number(f[14]) }] : [];
  });
}

// ── clipping ────────────────────────────────────────────────────────────────

/** Longitudes made continuous along a line, then moved by whole turns next to `lng0`. */
function unwrap(line, lng0) {
  let last = line[0][0];
  const out = line.map(([lng, lat]) => {
    last += ((((lng - last) % 360) + 540) % 360) - 180;
    return [last, lat];
  });
  const mid = (Math.min(...out.map((p) => p[0])) + Math.max(...out.map((p) => p[0]))) / 2;
  const turn = Math.round((lng0 - mid) / 360) * 360;
  return turn ? out.map(([lng, lat]) => [lng + turn, lat]) : out;
}

function bounds(points) {
  const box = [Infinity, Infinity, -Infinity, -Infinity];
  for (const [x, y] of points) {
    box[0] = Math.min(box[0], x);
    box[1] = Math.min(box[1], y);
    box[2] = Math.max(box[2], x);
    box[3] = Math.max(box[3], y);
  }
  return box;
}
const touches = (a, b) => a[0] <= b[2] && a[2] >= b[0] && a[1] <= b[3] && a[3] >= b[1];
const inside = ([x, y], box) => x >= box[0] && x <= box[2] && y >= box[1] && y <= box[3];

export function clipRing(ring, box) {
  let out = ring;
  const edges = [
    [0, box[0], 1],
    [1, box[1], 1],
    [0, box[2], -1],
    [1, box[3], -1],
  ];
  for (const [axis, limit, sign] of edges) {
    const source = out;
    out = [];
    for (let i = 0; i < source.length; i += 1) {
      const a = source[(i + source.length - 1) % source.length];
      const b = source[i];
      const ain = (a[axis] - limit) * sign >= 0;
      const bin = (b[axis] - limit) * sign >= 0;
      if (ain !== bin) {
        const u = (limit - a[axis]) / (b[axis] - a[axis]);
        out.push([a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u]);
      }
      if (bin) out.push(b);
    }
    if (!out.length) break;
  }
  return out;
}

/** The pieces of a line inside the box, keeping the first point beyond each edge. */
export function clipLine(line, box) {
  const parts = [];
  let part = [];
  for (let i = 0; i < line.length; i += 1) {
    const near = inside(line[i], box) || (i > 0 && inside(line[i - 1], box)) || (i + 1 < line.length && inside(line[i + 1], box));
    if (near) part.push(line[i]);
    else if (part.length) {
      parts.push(part);
      part = [];
    }
  }
  if (part.length) parts.push(part);
  return parts.filter((p) => p.length > 1);
}

/** Douglas-Peucker. */
export function simplify(points, tolerance) {
  if (points.length < 3) return points;
  const keep = new Uint8Array(points.length);
  keep[0] = keep[points.length - 1] = 1;
  const stack = [[0, points.length - 1]];
  while (stack.length) {
    const [a, b] = stack.pop();
    let far = 0;
    let at = 0;
    for (let i = a + 1; i < b; i += 1) {
      const d = toSegment(points[i], points[a], points[b]);
      if (d > far) {
        far = d;
        at = i;
      }
    }
    if (far > tolerance) {
      keep[at] = 1;
      stack.push([a, at], [at, b]);
    }
  }
  return points.filter((_, i) => keep[i]);
}

function toSegment(p, a, b) {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const u = clamp(((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy || 1), 0, 1);
  return Math.hypot(a[0] + dx * u - p[0], a[1] + dy * u - p[1]);
}

const lines = (geometry) => {
  if (!geometry) return [];
  const { type, coordinates: c } = geometry;
  return type === 'LineString' ? [c] : type === 'MultiLineString' ? c : [];
};
const rings = (geometry) => {
  if (!geometry) return [];
  const { type, coordinates: c } = geometry;
  return type === 'Polygon' ? c : type === 'MultiPolygon' ? c.flat() : [];
};
const round = (points) => points.map(([x, y]) => [Number(x.toFixed(4)), Number(y.toFixed(4))]);

/**
 * A river may leave the picture, reach water or join another river. Any other end
 * is drawn tapering to nothing, as a headwater does.
 */
export function endRivers(rivers, waters, box, tolerance) {
  const meets = (point, shape) => shape.some((q, i) => i && toSegment(point, shape[i - 1], q) <= tolerance);
  return rivers.map((river, n) => {
    const settled = (point) =>
      !inside(point, box) ||
      waters.some((ring) => meets(point, ring)) ||
      rivers.some((other, m) => m !== n && meets(point, other.points));
    return { ...river, taperStart: !settled(river.points[0]), taperEnd: !settled(river.points[river.points.length - 1]) };
  });
}

/**
 * The area the cartoon camera can show, as [west, south, east, north] with
 * longitudes continuous around `lng0`.
 */
export function viewBox(points, aspect = 16 / 9) {
  const lng0 = points[0].lng;
  const near = (lng) => lng0 + ((((lng - lng0) % 360) + 540) % 360) - 180;
  const lngs = points.map((p) => near(p.lng));
  const lats = points.map((p) => p.lat);
  const lat = (Math.min(...lats) + Math.max(...lats)) / 2;
  const lng = (Math.min(...lngs) + Math.max(...lngs)) / 2;
  const squeeze = Math.max(0.2, Math.cos((lat * Math.PI) / 180));
  const spanX = (Math.max(...lngs) - Math.min(...lngs)) * KM_PER_DEG * squeeze;
  const spanY = (Math.max(...lats) - Math.min(...lats)) * KM_PER_DEG;
  // The same room the camera leaves around a route, then as much again for its moves.
  const [roomX, roomY] = aspect < 1 ? [0.62, 0.4] : [0.6, 0.42];
  const width = Math.max(12, spanX / roomX, (spanY / roomY) * aspect) * 2;
  const height = width / aspect;
  const dx = width / 2 / (KM_PER_DEG * squeeze);
  const dy = height / 2 / KM_PER_DEG;
  return { lng0: lng, box: [lng - dx, clamp(lat - dy, -85, 85), lng + dx, clamp(lat + dy, -85, 85)], widthKm: width, squeeze };
}

/** Towns along the way, largest first, plus large cities elsewhere in the picture. */
export function pickPlaces(all, { box, lng0, widthKm, squeeze }, legs, stops) {
  // A town counts as passed only when the line all but goes through it, however long the trip.
  const reach = clamp(widthKm * 0.015, 10, 20);
  const km = (a, b) => Math.hypot((a.lng - b.lng) * KM_PER_DEG * squeeze, (a.lat - b.lat) * KM_PER_DEG);
  const found = [];
  for (const town of all) {
    const lng = lng0 + ((((town.lng - lng0) % 360) + 540) % 360) - 180;
    if (!inside([lng, town.lat], box)) continue;
    const here = { lat: town.lat, lng };
    if (stops.some((stop) => km(here, { lat: stop.lat, lng: lng0 + ((((stop.lng - lng0) % 360) + 540) % 360) - 180 }) < reach)) continue;
    let best = { d: Infinity };
    legs.forEach((leg, index) => {
      // A flight passes over towns, not through them.
      if (leg.mode === 'plane') return;
      const total = leg.points[leg.points.length - 1].distanceKm || 1;
      for (const p of leg.points) {
        const d = km(here, p);
        if (d < best.d) best = { d, leg: index, u: (p.distanceKm || 0) / total };
      }
    });
    const passed = best.d <= reach;
    if (!passed && town.pop < (widthKm > 1500 ? 2e6 : 1e5)) continue;
    found.push({ name: town.name, lat: town.lat, lng: Number(lng.toFixed(4)), pop: town.pop, ...(passed ? { leg: best.leg, u: Number(best.u.toFixed(3)) } : {}) });
  }
  found.sort((a, b) => Number(b.leg !== undefined) - Number(a.leg !== undefined) || b.pop - a.pop);
  return found.slice(0, 60);
}

/** Ranges high enough to carry snow all year. */
const ALPINE = /himalaya|kunlun|tian ?shan|qil+ian|quil+ian|karakoram|pamir|hindu kush|altay|altai|hengduan|\balps\b|andes|rocky|caucasus|alaska/i;

/** What a Natural Earth region looks like on the cartoon, or null for one it does not draw. */
export function terrainKind(featurecla, name) {
  // The Appalachian outline takes in much gentle country, which peaks would misstate.
  if (/appalach/i.test(name)) return null;
  if (featurecla === 'Range/mtn') return ALPINE.test(name) ? 'alpine' : 'mountains';
  // The Tibetan plateau is a tableland under snow peaks.
  if (featurecla === 'Plateau') return /tibet|qing.?hai/i.test(name) ? 'highland' : 'plateau';
  return { Desert: 'desert', Plain: 'plain', Lowland: 'plain', Basin: 'basin', Depression: 'basin', Foothills: 'hills', Wetlands: 'wetland', Delta: 'wetland', Tundra: 'tundra' }[featurecla] || null;
}

/** Natural Earth writes some names all in capitals and misspells the Qilian range. */
const terrainName = (name) => name.replace(/quilian/i, 'Qilian');

/** Well-known country Natural Earth's regions leave out, outlined roughly by hand. */
const EXTRA_REGIONS = [
  { kind: 'mountains', name: 'Japanese Alps', ring: [[136.9, 35.2], [137.9, 35.0], [138.5, 35.5], [138.7, 36.4], [138.1, 37.0], [137.3, 36.7], [136.8, 35.9], [136.9, 35.2]] },
  { kind: 'mountains', name: '', ring: [[139.9, 37.2], [140.8, 37.4], [141.5, 39.6], [141.0, 40.6], [140.2, 40.0], [139.9, 38.3], [139.9, 37.2]] },
  { kind: 'mountains', name: '', ring: [[130.9, 32.1], [131.6, 32.4], [131.5, 33.1], [130.9, 32.9], [130.9, 32.1]] },
  { kind: 'mountains', name: '', ring: [[132.7, 33.5], [134.5, 33.7], [134.3, 34.0], [132.8, 33.9], [132.7, 33.5]] },
];

/** Summits people know by sight. */
const PEAKS = [
  { name: 'Mount Fuji', lat: 35.3606, lng: 138.7274, art: 'fuji' },
  { name: 'Jade Dragon Snow Mountain', lat: 27.1, lng: 100.18, art: 'peak1' },
  { name: 'Mount Everest', lat: 27.9881, lng: 86.925, art: 'peak1' },
  { name: 'Kilimanjaro', lat: -3.0674, lng: 37.3556, art: 'fuji' },
  { name: 'Mont Blanc', lat: 45.8326, lng: 6.8652, art: 'peak2' },
  { name: 'Matterhorn', lat: 45.9766, lng: 7.6585, art: 'peak1' },
  { name: 'Mount Rainier', lat: 46.8523, lng: -121.7603, art: 'fuji' },
  { name: 'Denali', lat: 63.0695, lng: -151.0074, art: 'peak2' },
];

/**
 * `route.cartoon.geo`: everything real the cartoon map draws under the route.
 * Returns null, with a warning, when the data cannot be had.
 */
export async function buildGeo({ legs, stops, aspect = 16 / 9, handRivers = [], quiet = false }) {
  const points = legs.flatMap((leg) => leg.points).concat(stops);
  const view = viewBox(points, aspect);
  const { box, lng0, widthKm } = view;
  const tolerance = (box[2] - box[0]) / 2500;

  let data;
  try {
    const [land, lakes, rivers, northAmerica, countries, provinces, regions, places] = await Promise.all([
      ...Object.keys(NE_FILES).map(naturalEarth),
      towns(),
    ]);
    data = { land, lakes, rivers: [...rivers, ...northAmerica], countries, provinces, regions, places };
  } catch (error) {
    if (!quiet) console.warn(`[route] No geography for the cartoon map (${error.message}). It is drawn without water, borders or towns.`);
    return null;
  }

  const areas = (features, keep = () => true) =>
    features.filter(keep).flatMap((f) =>
      rings(f.geometry).flatMap((ring) => {
        const moved = unwrap(ring, lng0);
        if (!touches(bounds(moved), box)) return [];
        const cut = clipRing(moved, box);
        return cut.length > 2 ? [round(simplify(cut, tolerance))] : [];
      })
    );
  const cut = (geometry) =>
    lines(geometry).flatMap((line) => {
      const moved = unwrap(line, lng0);
      return touches(bounds(moved), box) ? clipLine(moved, box).map((p) => round(simplify(p, tolerance))) : [];
    });

  const land = areas(data.land);
  const lakes = areas(data.lakes);
  const terrain = data.regions.flatMap((f) => {
    const name = String(f.properties.NAME || f.properties.name || '');
    const kind = terrainKind(String(f.properties.FEATURECLA || f.properties.featurecla || ''), name);
    return kind ? areas([f]).map((points) => ({ kind, name: terrainName(name), points })) : [];
  });
  for (const extra of EXTRA_REGIONS) {
    for (const points of areas([{ geometry: { type: 'Polygon', coordinates: [extra.ring] } }])) terrain.push({ kind: extra.kind, name: extra.name, points });
  }
  const peaks = PEAKS.filter((p) => {
    const lng = lng0 + ((((p.lng - lng0) % 360) + 540) % 360) - 180;
    return lng >= box[0] && lng <= box[2] && p.lat >= box[1] && p.lat <= box[3];
  }).map((p) => ({ ...p, lng: Number((lng0 + ((((p.lng - lng0) % 360) + 540) % 360) - 180).toFixed(4)) }));
  // A wide picture keeps only the large rivers.
  const rankLimit = widthKm > 3000 ? 3 : widthKm > 900 ? 6 : 99;
  const found = data.rivers
    .filter((f) => Number(f.properties.scalerank || 0) <= rankLimit && !/canal/i.test(String(f.properties.featurecla || f.properties.name || '')))
    .flatMap((f) => cut(f.geometry).map((p) => ({ name: f.properties.name || '', points: p })));
  const typed = handRivers.map((r) => ({ name: '', points: r.points.map(([lat, lng]) => [lng0 + ((((lng - lng0) % 360) + 540) % 360) - 180, lat]) }));
  const rivers = endRivers([...found, ...typed], [...lakes, ...land], box, Math.max(tolerance * 4, 0.02));

  const borders = [
    ...data.countries.flatMap((f) =>
      cut(f.geometry).map((p) => ({ kind: 'country', names: [f.properties.ADM0_LEFT, f.properties.ADM0_RIGHT].filter(Boolean), points: p }))
    ),
    ...data.provinces.flatMap((f) =>
      cut(f.geometry).map((p) => ({ kind: 'province', names: String(f.properties.NAME || '').split(' - ').filter(Boolean), points: p }))
    ),
  ];

  return { land, lakes, terrain, peaks, rivers, borders, places: pickPlaces(data.places, view, legs, stops), credit: GEONAMES_CREDIT };
}
