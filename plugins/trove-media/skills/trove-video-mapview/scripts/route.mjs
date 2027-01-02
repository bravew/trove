import fs from 'node:fs';
import path from 'node:path';
import {
  SKILL_ROOT,
  isEntryPoint,
  loadEnv,
  parseCliArgs,
  resolveFormat,
} from './lib/env.mjs';
import {
  EARTH_RADIUS_KM,
  buildFlightArc,
  buildSmoothCorridor,
  computeBounds,
  decodeEncodedPolyline,
  easeStationLoops,
  enclosingCap,
  globePinRangeM,
  haversineKm,
  normalizeLng,
  pinRangeM,
  recommendedCameraRangeM,
  recommendedFullRouteRangeM,
  resamplePath,
} from './lib/geo.mjs';
import { buildGeo } from './lib/basemap.mjs';
import { flashTimes, weatherForStops } from './lib/weather.mjs';
import { buildChaseCamera } from './lib/chase.mjs';
import { createElevationSampler } from './lib/terrain.mjs';
import { getHudStrings, normalizeLocale, resolveUnits } from './lib/i18n.mjs';
import {
  DEFAULT_GLOBE_THRESHOLD_KM,
  VALID_MODES,
  resolveVehicle,
  isLocalOnlyStyle,
  resolveCartoon,
  resolveLegView,
  resolveMapStyle,
} from './lib/view-selector.mjs';
import { buildSeaRoute, carMotion, fitVoyageCamera, shipMotion } from './lib/voyage.mjs';

const VALID_ENGINES = new Set(['auto', 'google', 'maplibre', 'offline']);
const VALID_HUD_THEMES = new Set(['cinematic-dark', 'editorial-light', 'minimal-pill', 'cartoon']);

const MODE_COLORS = {
  car: '#F59E0B',
  train: '#06B6D4',
  plane: '#F43F5E',
  ship: '#FBBF24',
};

/**
 * A stop's logo is drawn instead of its marker, so a missing or wrong file stops the build here:
 * a map that quietly shows a plain pin would not be the map that was approved.
 */
function readLogo(stop, iconDir) {
  const name = String(stop.logo);
  if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$/.test(name)) {
    throw new Error(`stop "${stop.id}": "logo" is the name of a PNG in city-icons/, without its folder or ending.`);
  }
  const file = path.join(iconDir, `${name}.png`);
  if (!fs.existsSync(file)) throw new Error(`stop "${stop.id}": the logo city-icons/${name}.png is missing.`);
  const head = Buffer.alloc(24);
  const handle = fs.openSync(file, 'r');
  try {
    fs.readSync(handle, head, 0, 24, 0);
  } finally {
    fs.closeSync(handle);
  }
  if (head.toString('latin1', 0, 8) !== '\x89PNG\r\n\x1a\n' || head.toString('latin1', 12, 16) !== 'IHDR') {
    throw new Error(`stop "${stop.id}": city-icons/${name}.png is not a PNG picture.`);
  }
  const size = [head.readUInt32BE(16), head.readUInt32BE(20)];
  if (!size[0] || !size[1]) throw new Error(`stop "${stop.id}": city-icons/${name}.png is empty.`);
  return { logo: name, logoSize: size, logoGround: stop.logoGround === 'dark' ? 'dark' : 'light' };
}

async function fetchJsonWithTimeout(url, options = {}, timeoutMs = 8000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(url, { ...options, signal: controller.signal });
    if (!res.ok) {
      throw new Error(`HTTP ${res.status} from ${url}`);
    }
    return await res.json();
  } finally {
    clearTimeout(timer);
  }
}

// Nominatim's usage policy allows at most one request per second. Airport lookups can
// try up to three queries per stop, so space the calls out.
const NOMINATIM_MIN_INTERVAL_MS = 1100;
let lastNominatimAt = 0;
async function waitForNominatimSlot() {
  const waitMs = lastNominatimAt + NOMINATIM_MIN_INTERVAL_MS - Date.now();
  if (waitMs > 0) await new Promise((resolve) => setTimeout(resolve, waitMs));
  lastNominatimAt = Date.now();
}

function explicitAirport(stop) {
  const a = stop && stop.airport;
  return a && Number.isFinite(Number(a.lat)) && Number.isFinite(Number(a.lng))
    ? { lat: Number(a.lat), lng: Number(a.lng) }
    : null;
}

async function geocodeStop(stop, { apiKey, language, offline, preferAirport = false }) {
  if (Number.isFinite(stop.lat) && Number.isFinite(stop.lng)) {
    return {
      ...stop,
      lat: Number(stop.lat),
      lng: Number(stop.lng),
      geocodeSource: 'explicit',
    };
  }

  // A plane stop with an explicit airport override needs no lookup.
  const airport = preferAirport ? explicitAirport(stop) : null;
  if (airport) {
    return { ...stop, ...airport, geocodeSource: 'explicit-airport' };
  }

  const query = stop.query || stop.name || stop.id;
  if (!query) {
    throw new Error(`Stop "${stop.id || 'unknown'}" is missing lat/lng and name/query.`);
  }
  if (offline) {
    throw new Error(
      `Cannot geocode "${query}" in --offline mode. Provide explicit lat/lng coordinates in trip.json.`
    );
  }

  const mentionsAirport =
    /\bairport\b|机场|機場|空港|공항|aeropuerto|aéroport|flughafen/i.test(query);
  const candidateQueries =
    preferAirport && !mentionsAirport
      ? [`${query} international airport`, `${query} airport`, query]
      : [query];

  for (const candidateQuery of candidateQueries) {
    if (apiKey) {
      try {
        const url = new URL('https://maps.googleapis.com/maps/api/geocode/json');
        url.searchParams.set('address', candidateQuery);
        url.searchParams.set('language', language || 'en');
        url.searchParams.set('key', apiKey);
        const data = await fetchJsonWithTimeout(url.toString());
        const first = data.results && data.results[0];
        if (first && first.geometry && first.geometry.location) {
          return {
            ...stop,
            name: stop.name || query,
            lat: first.geometry.location.lat,
            lng: first.geometry.location.lng,
            geocodeSource:
              candidateQuery === query ? 'google-geocoding' : 'google-geocoding-airport',
          };
        }
      } catch {
        // Fall through to Nominatim
      }
    }

    try {
      await waitForNominatimSlot();
      const url = new URL('https://nominatim.openstreetmap.org/search');
      url.searchParams.set('q', candidateQuery);
      url.searchParams.set('format', 'json');
      url.searchParams.set('limit', '1');
      url.searchParams.set('accept-language', language || 'en');
      const data = await fetchJsonWithTimeout(url.toString(), {
        headers: { 'User-Agent': 'TravelMapSkill/1.0' },
      });
      const first = Array.isArray(data) && data[0];
      if (first) {
        return {
          ...stop,
          name: stop.name || query,
          lat: Number.parseFloat(first.lat),
          lng: Number.parseFloat(first.lon),
          geocodeSource: candidateQuery === query ? 'nominatim' : 'nominatim-airport',
        };
      }
    } catch {
      // Try next candidate query or throw clear error below
    }
  }

  throw new Error(
    `Could not resolve coordinates for "${query}". Add explicit lat/lng to trip.json.`
  );
}

async function fetchGoogleRoute(from, to, { travelMode, intermediates = [], apiKey, language }) {
  if (!apiKey) return null;
  const body = {
    origin: { location: { latLng: { latitude: from.lat, longitude: from.lng } } },
    destination: { location: { latLng: { latitude: to.lat, longitude: to.lng } } },
    travelMode,
    languageCode: language || 'en',
  };
  if (intermediates.length > 0 && travelMode === 'DRIVE') {
    body.intermediates = intermediates.map((w) => ({
      location: { latLng: { latitude: w.lat, longitude: w.lng } },
    }));
  }
  if (travelMode === 'TRANSIT') {
    body.transitPreferences = {
      allowedTravelModes: ['TRAIN', 'RAIL', 'SUBWAY'],
    };
  }

  const data = await fetchJsonWithTimeout(
    'https://routes.googleapis.com/directions/v2:computeRoutes',
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Goog-Api-Key': apiKey,
        'X-Goog-FieldMask': 'routes.distanceMeters,routes.duration,routes.polyline.encodedPolyline',
      },
      body: JSON.stringify(body),
    },
    9000
  );

  const route = data.routes && data.routes[0];
  if (!route || !route.polyline || !route.polyline.encodedPolyline) {
    return null;
  }
  return {
    points: decodeEncodedPolyline(route.polyline.encodedPolyline),
    distanceKm: Number.isFinite(route.distanceMeters) ? route.distanceMeters / 1000 : null,
    routingSource: `google-routes-${travelMode.toLowerCase()}`,
  };
}

async function fetchOsrmDriveRoute(from, to, waypoints = []) {
  const coords = [from, ...waypoints, to]
    .map((p) => `${p.lng},${p.lat}`)
    .join(';');
  const url = `https://router.project-osrm.org/route/v1/driving/${coords}?overview=full&geometries=polyline`;
  const data = await fetchJsonWithTimeout(url, {}, 7000);
  const route = data.routes && data.routes[0];
  if (!route || !route.geometry) return null;
  return {
    points: decodeEncodedPolyline(route.geometry),
    distanceKm: Number.isFinite(route.distance) ? route.distance / 1000 : null,
    routingSource: 'osrm-drive',
  };
}

async function fetchBrouterRailRoute(from, to, waypoints = []) {
  const lonlats = [from, ...waypoints, to]
    .map((p) => `${p.lng},${p.lat}`)
    .join('|');
  const url = `https://brouter.de/brouter?lonlats=${encodeURIComponent(lonlats)}&profile=rail&alternativeidx=0&format=geojson`;
  const data = await fetchJsonWithTimeout(url, {}, 8000);
  const feature = data.features && data.features[0];
  const coords = feature && feature.geometry && feature.geometry.coordinates;
  if (!Array.isArray(coords) || coords.length < 2) return null;
  const points = coords.map((c) => ({ lat: c[1], lng: c[0], altitude: 0 }));
  const trackLengthM = Number(feature.properties && feature.properties['track-length']);
  return {
    points,
    distanceKm: Number.isFinite(trackLengthM) && trackLengthM > 0 ? trackLengthM / 1000 : null,
    routingSource: 'brouter-rail',
  };
}

function normalizeTripInput(trip) {
  if (Array.isArray(trip.stops) && Array.isArray(trip.legs) && trip.legs.length > 0) {
    return {
      stops: trip.stops,
      legs: trip.legs,
    };
  }

  // Stops without legs are a pin scene: the places, and nothing that travels between them.
  if (Array.isArray(trip.stops) && trip.stops.length > 0 && (trip.legs === undefined || (Array.isArray(trip.legs) && trip.legs.length === 0))) {
    return { stops: trip.stops, legs: [] };
  }

  if (trip.origin && trip.destination) {
    const originStop =
      typeof trip.origin === 'string'
        ? { id: 'origin', name: trip.origin }
        : { id: trip.origin.id || 'origin', ...trip.origin };
    const destStop =
      typeof trip.destination === 'string'
        ? { id: 'destination', name: trip.destination }
        : { id: trip.destination.id || 'destination', ...trip.destination };

    return {
      stops: [originStop, destStop],
      legs: [
        {
          id: 'leg-1',
          from: originStop.id,
          to: destStop.id,
          mode: trip.mode || 'car',
          view: trip.view,
          durationSec: trip.durationSec,
          waypoints: trip.waypoints,
          cruiseAltitudeM: trip.cruiseAltitudeM,
          color: trip.color,
          modelUrl: trip.modelUrl,
        },
      ],
    };
  }

  throw new Error(
    'trip.json must contain "stops" + "legs", "stops" alone for a pin scene, or shorthand "origin" + "destination".'
  );
}

async function resolveLegPath(from, to, leg, { apiKey, language, offline, straight = false }) {
  const mode = String(leg.mode || 'car').toLowerCase();
  if (!VALID_MODES.has(mode)) {
    throw new Error(`Invalid leg mode "${leg.mode}". Expected "car", "train", "plane", or "ship".`);
  }

  const waypoints = Array.isArray(leg.waypoints)
    ? leg.waypoints.filter((w) => Number.isFinite(w.lat) && Number.isFinite(w.lng))
    : [];

  if (Array.isArray(leg.points) && leg.points.length >= 2) {
    const pts = resamplePath(leg.points, 120);
    return {
      points: pts,
      distanceKm: pts[pts.length - 1].distanceKm,
      routingSource: 'explicit-points',
    };
  }

  if (mode === 'ship') {
    if (!waypoints.length) {
      console.warn(`[travelmap] Ship leg ${from.id} -> ${to.id} has no "waypoints", so it sails a straight line. Check that it crosses no land.`);
    }
    const pts = buildSeaRoute([from, ...waypoints, to]);
    return {
      points: pts,
      distanceKm: pts[pts.length - 1].distanceKm,
      routingSource: 'sea-waypoints',
    };
  }

  if (mode === 'plane') {
    const flightFrom = explicitAirport(from) || from;
    const flightTo = explicitAirport(to) || to;
    const pts = buildFlightArc(flightFrom, flightTo, {
      samples: 140,
      cruiseAltitudeM: leg.cruiseAltitudeM,
    });
    return {
      points: pts,
      distanceKm: haversineKm(flightFrom, flightTo),
      routingSource: 'geodesic-flight-arc',
    };
  }

  if (!offline && apiKey) {
    try {
      const travelMode = mode === 'train' ? 'TRANSIT' : 'DRIVE';
      const googleRes = await fetchGoogleRoute(from, to, {
        travelMode,
        intermediates: waypoints,
        apiKey,
        language,
      });
      if (googleRes && googleRes.points.length >= 2) {
        const resampled = resamplePath(googleRes.points, 140);
        return {
          points: resampled,
          distanceKm: googleRes.distanceKm || resampled[resampled.length - 1].distanceKm,
          routingSource: googleRes.routingSource,
        };
      }
    } catch {
      // Fall through to OSRM / smooth corridor
    }
  }

  if (!offline && mode === 'car') {
    try {
      const osrmRes = await fetchOsrmDriveRoute(from, to, waypoints);
      if (osrmRes && osrmRes.points.length >= 2) {
        const resampled = resamplePath(osrmRes.points, 140);
        return {
          points: resampled,
          distanceKm: osrmRes.distanceKm || resampled[resampled.length - 1].distanceKm,
          routingSource: osrmRes.routingSource,
        };
      }
    } catch {
      // Fall through to smooth corridor
    }
  }

  if (!offline && mode === 'train') {
    try {
      const brouterRes = await fetchBrouterRailRoute(from, to, waypoints);
      if (brouterRes && brouterRes.points.length >= 2) {
        const resampled = easeStationLoops(resamplePath(brouterRes.points, 140));
        return {
          points: resampled,
          distanceKm: brouterRes.distanceKm || resampled[resampled.length - 1].distanceKm,
          routingSource: brouterRes.routingSource,
        };
      }
    } catch {
      // Fall through to smooth corridor
    }
  }

  // The cartoon map is read against real water, so its line goes only where it was told to.
  const bend = straight ? 0 : mode === 'car' ? 0.07 : 0.045;
  const corridor = buildSmoothCorridor([from, ...waypoints, to], 120, { bendFactor: bend });
  return {
    points: corridor,
    distanceKm: corridor[corridor.length - 1].distanceKm,
    routingSource: offline ? 'offline-corridor' : 'fallback-corridor',
  };
}

function defaultLegDurationSec(distanceKm, mode) {
  // A ship that hurries across the map does not look like a ship.
  if (mode === 'ship') return Math.min(20, Math.max(12, 10 + distanceKm / 150));
  if (mode === 'plane') return Math.min(9, Math.max(5.5, 4.5 + distanceKm / 2500));
  if (mode === 'train') return Math.min(8, Math.max(5.0, 4.2 + distanceKm / 220));
  return Math.min(7.5, Math.max(4.5, 3.8 + distanceKm / 150));
}

const PIN_FIRST_SEC = 0.35;
const PIN_STEP_SEC = 0.7;
const PIN_POP_SEC = 0.55;
const PIN_HOLD_SEC = 1.8;

/** When each pin drops, and how long the scene lasts. A short scene drops its pins faster and still leaves time to read. */
function pinTiming(count, wantedSec) {
  const wanted = Number(wantedSec);
  const natural = PIN_FIRST_SEC + (count - 1) * PIN_STEP_SEC + PIN_POP_SEC + PIN_HOLD_SEC;
  const duration = Number.isFinite(wanted) && wanted > 0 ? wanted : Math.max(3.5, natural);
  const room = Math.max(0, duration - PIN_FIRST_SEC - PIN_POP_SEC - Math.min(PIN_HOLD_SEC, duration * 0.35));
  const step = count > 1 ? Math.min(PIN_STEP_SEC, room / (count - 1)) : 0;
  return {
    duration: Number(duration.toFixed(3)),
    appearAt: Array.from({ length: count }, (_, i) => Number((PIN_FIRST_SEC + i * step).toFixed(3))),
  };
}

/** Where the camera looks in a pin scene. */
const KM_PER_DEGREE = (Math.PI * EARTH_RADIUS_KM) / 180;

function pinCamera(trip, stops, bounds, { aspect, cliView, globeThresholdKm }) {
  const asked = [cliView, trip.view].map((v) => String(v || 'auto').toLowerCase()).find((v) => v !== 'auto');
  const cap = enclosingCap(stops);
  // resolveLegView checks the word and applies the same distance rule as a trip.
  const view = resolveLegView({ distanceKm: 2 * cap.radiusDeg * KM_PER_DEGREE, cliView: asked, globeThresholdKm });
  const globe = view === 'globe';
  if (globe && cap.radiusDeg > 75) {
    console.warn('[travelmap] These places are on opposite sides of the globe: one view cannot show every pin. Use two pin scenes.');
  }
  const natural = globe ? globePinRangeM(cap.radiusDeg, aspect) : pinRangeM(bounds, aspect);
  const rangeM = Number(trip.pinRangeM) > 0 ? Number(trip.pinRangeM) : natural;
  return { center: globe ? cap.center : bounds.center, rangeM, view, tilt: globe ? 10 : 26 };
}

/**
 * Resolve trip.json into deterministic route.json (and scaffold index.html if needed).
 */
const LEG_CAMERAS = new Set(['overview', 'chase', 'voyage']);

/** Degrees from straight down for a terrain map. */
const DEFAULT_TILT_DEG = 45;

function readTilt(value) {
  const tilt = value === undefined ? DEFAULT_TILT_DEG : Number(value);
  if (!(tilt >= 0 && tilt <= 67)) throw new Error(`"tilt" is a number of degrees from 0 to 67, not "${value}".`);
  return tilt;
}

const askedCamera = (rawLeg, trip, mode) =>
  String(rawLeg.camera || trip.camera || (mode === 'ship' ? 'voyage' : 'overview')).toLowerCase();

/** The compass direction the camera looks at one end of a leg (`index` 0 or -1). */
const chaseHeading = (leg, index) => (leg.chase ? leg.chase.frames.at(index)[5] : 0);

/** Seconds for a low camera to swing between two headings; eased, it peaks near 150° a second. */
function chaseTurnSec(from, to, chasing) {
  if (!chasing) return 0;
  return Math.abs((((to - from) % 360) + 540) % 360 - 180) / 50;
}

/** Give each drive that asks for `"camera": "chase"` its low camera path. */
async function addChaseCameras(resolvedLegs, rawLegs, trip, { offline, mapStyle, quiet }) {
  const wanted = resolvedLegs.filter((leg, i) => {
    const camera = askedCamera(rawLegs[i], trip, leg.mode);
    if (!LEG_CAMERAS.has(camera)) {
      throw new Error(`Unsupported camera "${camera}". Expected "overview", "chase", or "voyage".`);
    }
    return camera === 'chase' && leg.mode === 'car' && leg.view === 'terrain';
  });
  if (!wanted.length) return;
  if (offline || mapStyle === 'classic-terrain') {
    if (!quiet) console.warn('⚠️ The chase camera needs a 3D engine and online terrain. Using the overview camera.');
    return;
  }
  const elevationAt = createElevationSampler();
  for (const leg of wanted) {
    try {
      leg.chase = await buildChaseCamera(leg, elevationAt);
    } catch (error) {
      if (!quiet) console.warn(`⚠️ No terrain for ${leg.id} (${error.message}). Using the overview camera.`);
    }
  }
}

export async function buildRoute({
  tripPath,
  outDir,
  offline: offlineRequested = false,
  engine = null,
  cliView,
  cliStyle,
  cliArt = null,
  cliTheme,
  cliHud,
  cliBilingual,
  cliUnits,
  cliLang,
  cliRegion,
  aspectOverride,
  resolutionOverride,
  scaffoldHtml = true,
  quiet = false,
}) {
  const trip = JSON.parse(fs.readFileSync(path.resolve(tripPath), 'utf8'));
  const mapStyle = resolveMapStyle({ tripStyle: trip.mapStyle, cliStyle });
  const cartoon = isLocalOnlyStyle(mapStyle);
  const wantedEngine = String(engine || 'auto').trim().toLowerCase();
  if (!VALID_ENGINES.has(wantedEngine)) {
    throw new Error(`Unsupported engine "${engine}". Expected "auto", "google", "maplibre", or "offline".`);
  }
  isLocalOnlyStyle(mapStyle, wantedEngine); // Throws when an online engine is asked to draw the cartoon.
  const offline = cartoon || wantedEngine === 'offline' || Boolean(offlineRequested);
  loadEnv(path.dirname(path.resolve(tripPath)));
  // Geocoding and Routes run from Node, so they prefer the server key; the browser key
  // can then carry a website restriction that a server request could not satisfy.
  // Choosing MapLibre means no request reaches Google, even when a key is saved.
  const apiKey = offline || wantedEngine === 'maplibre'
    ? ''
    : process.env.GOOGLE_MAPS_SERVER_API_KEY || process.env.GOOGLE_MAPS_API_KEY || '';

  const locale = normalizeLocale(
    cliLang || trip.language || 'en',
    cliRegion || trip.region || ''
  );
  const hudStrings = getHudStrings(locale.language);
  const units = resolveUnits(cliUnits || trip.units, locale.region);
  const bilingual =
    cliBilingual !== undefined && cliBilingual !== null
      ? Boolean(cliBilingual)
      : Boolean(trip.bilingual);
  const hudTheme = String(cliTheme || trip.hudTheme || (cartoon ? 'cartoon' : 'cinematic-dark')).trim().toLowerCase();
  if (!VALID_HUD_THEMES.has(hudTheme)) {
    throw new Error(
      `Unsupported hudTheme "${hudTheme}". Expected "cinematic-dark", "editorial-light", "minimal-pill", or "cartoon".`
    );
  }
  const hudEnabled = cliHud !== undefined && cliHud !== null ? Boolean(cliHud) : trip.hud !== false;
  const format = resolveFormat(
    aspectOverride || trip.aspect || '16:9',
    resolutionOverride || trip.resolution || '4k'
  );
  const globeThresholdKm = Number.isFinite(Number(trip.globeThresholdKm))
    ? Number(trip.globeThresholdKm)
    : DEFAULT_GLOBE_THRESHOLD_KM;
  const fps = Number(trip.fps || 30);

  const normalized = normalizeTripInput(trip);
  const planeStopIds = new Set();
  for (const rawLeg of normalized.legs) {
    if (String(rawLeg.mode || '').toLowerCase() === 'plane') {
      if (rawLeg.from) planeStopIds.add(rawLeg.from);
      if (rawLeg.to) planeStopIds.add(rawLeg.to);
    }
  }
  const resolvedStops = [];
  const stopMap = new Map();

  for (const rawStop of normalized.stops) {
    const stop = await geocodeStop(rawStop, {
      apiKey,
      language: locale.language,
      offline,
      preferAirport: planeStopIds.has(rawStop.id),
    });
    if (stop.logo) Object.assign(stop, readLogo(stop, path.join(path.resolve(outDir), 'city-icons')));
    resolvedStops.push(stop);
    stopMap.set(stop.id, stop);
  }

  const resolvedLegs = [];
  let cumulativeDistanceKm = 0;

  for (let i = 0; i < normalized.legs.length; i += 1) {
    const rawLeg = normalized.legs[i];
    const from = stopMap.get(rawLeg.from);
    const to = stopMap.get(rawLeg.to);
    if (!from || !to) {
      throw new Error(`Leg ${i + 1} references unknown stop "${rawLeg.from}" -> "${rawLeg.to}".`);
    }

    const mode = String(rawLeg.mode || 'car').toLowerCase();
    const geometry = await resolveLegPath(from, to, rawLeg, {
      apiKey,
      language: locale.language,
      offline,
      straight: cartoon,
    });
    const distanceKm = Number(geometry.distanceKm.toFixed(2));
    const view = resolveLegView({
      distanceKm,
      mode,
      legView: rawLeg.view,
      tripView: trip.view,
      cliView,
      globeThresholdKm,
    });

    const durationSec = Number(
      (Number.isFinite(Number(rawLeg.durationSec))
        ? Number(rawLeg.durationSec)
        : defaultLegDurationSec(distanceKm, mode)
      ).toFixed(2)
    );

    const bounds = computeBounds(geometry.points);
    const cameraHints = recommendedCameraRangeM(distanceKm, view);
    const startCumulativeKm = Number(cumulativeDistanceKm.toFixed(2));
    cumulativeDistanceKm += distanceKm;

    resolvedLegs.push({
      id: rawLeg.id || `leg-${i + 1}`,
      index: i,
      fromId: from.id,
      toId: to.id,
      fromName: from.name,
      fromLocalName: from.localName || from.name,
      toName: to.name,
      toLocalName: to.localName || to.name,
      mode,
      modeLabel: hudStrings.modes[mode] || mode,
      view,
      viewLabel: hudStrings.views[view] || view,
      color: rawLeg.color || MODE_COLORS[mode] || '#38BDF8',
      modelUrl: rawLeg.modelUrl || null,
      ...(Number.isFinite(Number(rawLeg.modelYawDeg)) ? { modelYawDeg: Number(rawLeg.modelYawDeg) } : {}),
      tiltDeg: readTilt(rawLeg.tilt ?? trip.tilt),
      distanceKm,
      startCumulativeKm,
      endCumulativeKm: Number(cumulativeDistanceKm.toFixed(2)),
      durationSec,
      routingSource: geometry.routingSource,
      bounds,
      cameraHints,
      points: geometry.points,
      ...(rawLeg.vehicle !== undefined ? { vehicle: resolveVehicle(mode, rawLeg.vehicle) } : {}),
      ...(mode === 'ship' ? { motion: shipMotion(geometry.points, durationSec) } : {}),
      ...(mode === 'car' ? { motion: carMotion(geometry.points, durationSec) } : {}),
    });
  }

  await addChaseCameras(resolvedLegs, normalized.legs, trip, { offline, mapStyle, quiet });

  // Every voyage leg shares one camera that holds all of them, so the whole route can be read.
  const voyageLegs = resolvedLegs.filter(
    (leg, i) => askedCamera(normalized.legs[i], trip, leg.mode) === 'voyage' && leg.view === 'terrain'
  );
  let voyageCamera = null;
  if (voyageLegs.length) {
    voyageCamera = fitVoyageCamera(
      voyageLegs.flatMap((leg) => leg.points),
      { tilt: voyageLegs[0].tiltDeg, width: format.viewportWidth, height: format.viewportHeight }
    );
    for (const leg of voyageLegs) leg.voyage = voyageCamera;
  }

  const introDurationSec = Number(
    Number.isFinite(Number(trip.introDurationSec)) ? Number(trip.introDurationSec) : 1.0
  );
  const transitionDurationSec = Number(
    Number.isFinite(Number(trip.transitionDurationSec)) ? Number(trip.transitionDurationSec) : 0.8
  );
  const outroDurationSec = Number(
    Number.isFinite(Number(trip.outroDurationSec)) ? Number(trip.outroDurationSec) : 1.2
  );
  const outroPauseSec =
    Number.isFinite(Number(trip.outroPauseSec)) && Number(trip.outroPauseSec) >= 0
      ? Number(trip.outroPauseSec)
      : undefined;
  const outroPopupScale =
    Number.isFinite(Number(trip.outroPopupScale)) && Number(trip.outroPopupScale) > 0
      ? Number(trip.outroPopupScale)
      : undefined;
  const outroPopupCameraLatOffset = Number.isFinite(Number(trip.outroPopupCameraLatOffset))
    ? Number(trip.outroPopupCameraLatOffset)
    : undefined;
  const outroPopupDownFraction = Number.isFinite(Number(trip.outroPopupDownFraction))
    ? Number(trip.outroPopupDownFraction)
    : undefined;

  const segments = [];
  let cursor = 0;
  const isPins = resolvedLegs.length === 0;

  if (isPins) {
    const timing = pinTiming(resolvedStops.length, trip.durationSec);
    resolvedStops.forEach((stop, i) => {
      stop.appearAt = timing.appearAt[i];
    });
    segments.push({ id: 'pins', type: 'pins', legIndex: -1, start: 0, end: timing.duration, duration: timing.duration });
    cursor = timing.duration;
  } else if (introDurationSec > 0) {
    segments.push({
      id: 'intro',
      type: 'intro',
      legIndex: 0,
      start: 0,
      end: Number(introDurationSec.toFixed(3)),
      duration: introDurationSec,
    });
    cursor += introDurationSec;
  }

  for (let i = 0; i < resolvedLegs.length; i += 1) {
    const leg = resolvedLegs[i];
    const start = Number(cursor.toFixed(3));
    const end = Number((cursor + leg.durationSec).toFixed(3));
    leg.startTime = start;
    leg.endTime = end;
    leg.midpointTime = Number(((start + end) / 2).toFixed(3));
    segments.push({
      id: leg.id,
      type: 'travel',
      legIndex: i,
      start,
      end,
      duration: leg.durationSec,
    });
    cursor = end;

    if (i < resolvedLegs.length - 1 && transitionDurationSec > 0) {
      const trStart = Number(cursor.toFixed(3));
      // A low camera that has to swing round gets the time to do it gently.
      const next = resolvedLegs[i + 1];
      const turnSec = chaseTurnSec(chaseHeading(leg, -1), chaseHeading(next, 0), leg.chase || next.chase);
      const stopSec = turnSec ? turnSec + (stopMap.get(leg.toId)?.icon ? 1.55 : 1.0) : 0;
      // Leave a second alongside, then swing the bow through the shorter arc.
      let dockSec = 0;
      if (leg.motion && next.motion) {
        const delta = next.motion[0].heading - leg.motion.at(-1).heading;
        dockSec = 1 + Math.max(0.8, Math.abs(normalizeLng(delta)) / 45);
      }
      const durationSec = Number(Math.max(transitionDurationSec, stopSec, dockSec).toFixed(3));
      const trEnd = Number((cursor + durationSec).toFixed(3));
      segments.push({
        id: `transition-${i + 1}`,
        type: 'transition',
        fromLegIndex: i,
        toLegIndex: i + 1,
        legIndex: i + 1,
        start: trStart,
        end: trEnd,
        duration: durationSec,
      });
      cursor = trEnd;
    }
  }

  if (!isPins && outroDurationSec > 0) {
    const last = resolvedLegs[resolvedLegs.length - 1];
    const pauseSec = 0.55 + (outroPauseSec ?? 1.0);
    const turnSec = chaseTurnSec(chaseHeading(last, -1), Number(trip.outroCamera?.heading) || 0, last.chase);
    // Only a trip that already pulls back is lengthened.
    const outroSec = outroDurationSec > pauseSec ? Math.max(outroDurationSec, pauseSec + turnSec) : outroDurationSec;
    const outStart = Number(cursor.toFixed(3));
    const outEnd = Number((cursor + outroSec).toFixed(3));
    segments.push({
      id: 'outro',
      type: 'outro',
      legIndex: resolvedLegs.length - 1,
      start: outStart,
      end: outEnd,
      duration: outroSec,
    });
    cursor = outEnd;
  }

  const allPoints = isPins ? resolvedStops : resolvedLegs.flatMap((l) => l.points);
  const totalBounds = computeBounds(allPoints);
  const pins = isPins
    ? pinCamera(trip, resolvedStops, totalBounds, { aspect: format.viewportWidth / format.viewportHeight, cliView, globeThresholdKm })
    : null;
  const fullRouteRangeM = pins ? pins.rangeM : recommendedFullRouteRangeM(totalBounds, cumulativeDistanceKm);
  const names = resolvedStops.map((stop) => stop.name).filter(Boolean);
  const plainTitle = pins
    ? names.slice(0, 3).join(' · ')
    : `${resolvedStops[0].name} ${hudStrings.arrow} ${resolvedStops[resolvedStops.length - 1].name}`;

  let cartoonData = null;
  if (cartoon) {
    // A theme kept in its own file is found beside trip.json, so that trips can share it.
    let theme = trip.cartoon?.theme;
    if (typeof theme === 'string') {
      const file = path.resolve(path.dirname(path.resolve(tripPath)), theme);
      try {
        theme = JSON.parse(fs.readFileSync(file, 'utf8'));
      } catch (error) {
        throw new Error(`trip.cartoon.theme: cannot read ${file} (${error.message}).`);
      }
    }
    const artStyle = cliArt || trip.cartoon?.artStyle;
    const asked = { ...trip.cartoon, ...(theme === undefined ? {} : { theme }), ...(artStyle ? { artStyle } : {}) };
    cartoonData = resolveCartoon({ ...trip, cartoon: asked }, resolvedStops);
    for (const font of cartoonData.theme?.fontFiles || []) {
      const file = path.join(path.resolve(outDir), 'fonts', font.file);
      if (!fs.existsSync(file)) throw new Error(`trip.cartoon.theme.fontFiles: ${file} does not exist.`);
    }
    if (trip.cartoon?.geography !== false) {
      const geo = await buildGeo({
        legs: resolvedLegs,
        stops: resolvedStops,
        aspect: format.viewportWidth / format.viewportHeight,
        handRivers: cartoonData.rivers,
        quiet,
      });
      if (geo) cartoonData.geo = geo;
    }
    const weather = await weatherForStops(trip, resolvedStops, { quiet });
    if (Object.keys(weather).length) {
      cartoonData.weather = { stops: weather, flashes: flashTimes(weather, cursor) };
    }
  }

  const routeOutput = {
    version: '1.0.0',
    title: trip.title || plainTitle,
    subtitle: trip.subtitle || '',
    aspect: format.aspect,
    resolution: format.resolution,
    viewportWidth: format.viewportWidth,
    viewportHeight: format.viewportHeight,
    deviceScaleFactor: format.deviceScaleFactor,
    outputWidth: format.outputWidth,
    outputHeight: format.outputHeight,
    fps,
    language: locale.language,
    region: locale.region,
    rtl: locale.rtl,
    units,
    bilingual,
    hudTheme,
    hud: hudEnabled,
    mapStyle,
    ...(cartoonData ? { cartoon: cartoonData } : {}),
    mapId: trip.mapId || '',
    referenceCities: Array.isArray(trip.referenceCities) ? trip.referenceCities : [],
    viewPreference: cliView || trip.view || 'auto',
    globeThresholdKm,
    ...(outroPauseSec !== undefined ? { outroPauseSec } : {}),
    ...(outroPopupScale !== undefined ? { outroPopupScale } : {}),
    ...(outroPopupCameraLatOffset !== undefined ? { outroPopupCameraLatOffset } : {}),
    ...(outroPopupDownFraction !== undefined ? { outroPopupDownFraction } : {}),
    ...(trip.outroCamera && typeof trip.outroCamera === 'object'
      ? { outroCamera: trip.outroCamera }
      : voyageLegs.length && voyageLegs.length === resolvedLegs.length
        ? { outroCamera: { ...voyageCamera, heading: 0 } }
        : {}),
    ...(trip.outroSummary && typeof trip.outroSummary === 'object' ? { outroSummary: trip.outroSummary } : {}),
    duration: Number(cursor.toFixed(3)),
    totalDistanceKm: Number(cumulativeDistanceKm.toFixed(2)),
    fullRouteRangeM,
    hudStrings,
    bounds: totalBounds,
    ...(pins ? { pins } : {}),
    stops: resolvedStops,
    legs: resolvedLegs,
    segments,
  };

  const absOutDir = path.resolve(outDir);
  fs.mkdirSync(absOutDir, { recursive: true });
  const routeJsonPath = path.join(absOutDir, 'route.json');
  fs.writeFileSync(routeJsonPath, JSON.stringify(routeOutput, null, 2));

  const indexHtmlPath = path.join(absOutDir, 'index.html');
  if (scaffoldHtml && !fs.existsSync(indexHtmlPath)) {
    const tplPath = path.join(SKILL_ROOT, 'assets', 'templates', 'map-scene.html');
    fs.copyFileSync(tplPath, indexHtmlPath);
  }

  if (!quiet) {
    console.log(
      pins
        ? `[route] Wrote ${routeJsonPath} (pin scene, ${resolvedStops.length} stop(s), ${pins.view}, ${routeOutput.duration}s)`
        : `[route] Wrote ${routeJsonPath} (${resolvedLegs.length} leg(s), ${routeOutput.totalDistanceKm} km, ${routeOutput.duration}s)`
    );
    for (const leg of resolvedLegs) {
      console.log(
        `  - ${leg.id}: ${leg.fromName} -> ${leg.toName} [${leg.mode}] ${leg.distanceKm} km -> ${leg.view} (${leg.routingSource})`
      );
    }
  }

  return routeOutput;
}

if (isEntryPoint(import.meta.url)) {
  const args = parseCliArgs();
  if (!args.trip) {
    console.error(
      'Usage: node scripts/route.mjs --trip <trip.json> --out <dir> [--engine auto|google|maplibre|offline] [--offline] [--view auto|globe|terrain] [--style 3d-terrain|classic-terrain|satellite|dark|cartoon] [--art storybook|anime|watercolor|vintage|pixel] [--lang <code>] [--region <code>]'
    );
    process.exit(1);
  }
  const outDir = args.out || path.dirname(path.resolve(args.trip));
  buildRoute({
    tripPath: args.trip,
    outDir,
    offline: Boolean(args.offline),
    engine: args.engine || null,
    cliView: args.view,
    cliStyle: args.style,
    cliArt: args.art,
    cliTheme: args.theme,
    cliHud: args.hud === false ? false : args.hud === true ? true : undefined,
    cliBilingual: args.bilingual === true ? true : args.bilingual === false ? false : undefined,
    cliUnits: args.units,
    cliLang: args.lang,
    cliRegion: args.region,
    aspectOverride: args.aspect,
    resolutionOverride: args.res,
    scaffoldHtml: args.scaffold !== false,
    quiet: Boolean(args.quiet),
  }).catch((err) => {
    console.error(`[route] Error: ${err.message}`);
    process.exit(1);
  });
}
