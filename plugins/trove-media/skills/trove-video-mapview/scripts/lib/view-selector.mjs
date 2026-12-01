export const DEFAULT_GLOBE_THRESHOLD_KM = 800;

export const VALID_MODES = new Set(['car', 'train', 'plane']);
export const VALID_VIEWS = new Set(['auto', 'globe', 'terrain']);
export const VALID_MAP_STYLES = new Set(['3d-terrain', 'classic-terrain', 'satellite', 'dark', 'dark-3d']);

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
    throw new Error(`Unsupported transport mode "${mode}". Expected "car", "train", or "plane".`);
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
      `Unsupported mapStyle "${raw}". Expected "3d-terrain", "classic-terrain", "satellite", or "dark".`
    );
  }
  return norm;
}
