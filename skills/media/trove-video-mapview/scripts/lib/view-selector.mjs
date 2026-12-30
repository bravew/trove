export const DEFAULT_GLOBE_THRESHOLD_KM = 800;

export const VALID_MODES = new Set(['car', 'train', 'plane', 'ship']);
export const VALID_VIEWS = new Set(['auto', 'globe', 'terrain']);
export const VALID_MAP_STYLES = new Set(['3d-terrain', 'classic-terrain', 'satellite', 'dark', 'dark-3d', 'cartoon']);
export const VALID_LANDMARKS = new Set([
  'city', 'house', 'gate', 'pagoda', 'museum', 'tower', 'bridge', 'station', 'airport', 'food', 'tea',
  'shopping', 'panda', 'mountain', 'beach', 'park', 'lights',
]);

/**
 * Resolve the camera/map view ("globe" or "terrain") for a trip leg.
 * Precedence: cliView > legView > tripView > "auto".
 * Under "auto": "globe" when distanceKm > globeThresholdKm OR mode === "plane", else "terrain".
 */
export function resolveLegView({
  distanceKm,
  mode = 'car',
  legView = 'auto',
  tripView = 'auto',
  cliView,
  globeThresholdKm = DEFAULT_GLOBE_THRESHOLD_KM,
}) {
  const normMode = String(mode || 'car').toLowerCase();
  if (!VALID_MODES.has(normMode)) {
    throw new Error(`Unsupported transport mode "${mode}". Expected "car", "train", "plane", or "ship".`);
  }

  const candidates = [cliView, legView, tripView, 'auto'];
  let chosen = 'auto';
  for (const candidate of candidates) {
    if (candidate === undefined || candidate === null || candidate === '') continue;
    const norm = String(candidate).toLowerCase();
    if (!VALID_VIEWS.has(norm)) {
      throw new Error(`Unsupported view "${candidate}". Expected "auto", "globe", or "terrain".`);
    }
    if (norm !== 'auto') {
      chosen = norm;
      break;
    }
  }

  if (chosen === 'globe' || chosen === 'terrain') {
    return chosen;
  }

  const threshold = Number.isFinite(Number(globeThresholdKm))
    ? Number(globeThresholdKm)
    : DEFAULT_GLOBE_THRESHOLD_KM;

  // A voyage is read on the tilted map, however long it is.
  if (normMode === 'ship') {
    return 'terrain';
  }

  if (normMode === 'plane' || Number(distanceKm) > threshold) {
    return 'globe';
  }
  return 'terrain';
}

/**
 * Validate and resolve the map visual style.
 */
export function resolveMapStyle({ tripStyle, cliStyle } = {}) {
  const raw = cliStyle || tripStyle || '3d-terrain';
  const norm = String(raw).trim().toLowerCase();
  if (!VALID_MAP_STYLES.has(norm)) {
    throw new Error(
      `Unsupported mapStyle "${raw}". Expected "3d-terrain", "classic-terrain", "satellite", "dark", or "cartoon".`
    );
  }
  return norm;
}

/**
 * The cartoon style is drawn in the page and never contacts a map service, so it
 * cannot be combined with an online engine.
 */
export function isLocalOnlyStyle(style, engine) {
  if (String(style || '').trim().toLowerCase() !== 'cartoon') return false;
  const wanted = String(engine || 'auto').trim().toLowerCase();
  if (wanted === 'google' || wanted === 'maplibre') {
    throw new Error(`Map style "cartoon" is drawn on this computer. Remove --engine ${wanted}, or choose another style.`);
  }
  return true;
}

/** Check the drawing on each stop and the rivers of a cartoon trip. */
export function resolveCartoon(trip, stops) {
  for (const stop of stops) {
    if (stop.landmark && !VALID_LANDMARKS.has(stop.landmark)) {
      throw new Error(
        `Stop "${stop.id}" has an unknown landmark "${stop.landmark}". Expected one of: ${[...VALID_LANDMARKS].join(', ')}.`
      );
    }
  }
  const rivers = (trip.cartoon && trip.cartoon.rivers) || [];
  const good = (point) => Array.isArray(point) && point.length === 2 && point.every((v) => Number.isFinite(v));
  if (!Array.isArray(rivers) || !rivers.every((r) => r && Array.isArray(r.points) && r.points.length > 1 && r.points.every(good))) {
    throw new Error('trip.cartoon.rivers must be a list of { "points": [[lat, lng], [lat, lng], ...] } with two points or more.');
  }
  return { rivers: rivers.map((r) => ({ points: r.points })) };
}
