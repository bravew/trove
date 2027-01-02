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

/** Drawings a stop may name in `landmarks` to make up its city icon. */
export const VALID_CITY_ART = new Set([
  'cn-tower',
  'rogers-centre',
  'one-london-place',
  'st-peters',
  'courthouse',
  'downtown',
  'towers-tall',
  'towers-low',
]);

/** The kinds of vehicle a leg of each mode may name in `vehicle`; the first is the default. */
export const VEHICLE_KINDS = { train: ['highspeed', 'classic'], ship: ['cruise', 'boat'] };

export function resolveVehicle(mode, vehicle) {
  if (vehicle === undefined) return undefined;
  const kinds = VEHICLE_KINDS[mode] || [];
  if (!kinds.includes(vehicle)) {
    const choices = kinds.length ? `Expected one of: ${kinds.join(', ')}.` : 'Only train and ship legs take one.';
    throw new Error(`A ${mode} leg has no vehicle "${vehicle}". ${choices}`);
  }
  return vehicle;
}

export const ART_STYLES = ['storybook', 'anime', 'watercolor', 'vintage', 'pixel'];

/** Check the drawing on each stop and the rivers of a cartoon trip. */
export function resolveCartoon(trip, stops) {
  for (const stop of stops) {
    if (stop.landmark && !VALID_LANDMARKS.has(stop.landmark)) {
      throw new Error(
        `Stop "${stop.id}" has an unknown landmark "${stop.landmark}". Expected one of: ${[...VALID_LANDMARKS].join(', ')}.`
      );
    }
  }
  for (const stop of stops) {
    if (stop.landmarks === undefined) continue;
    const named = stop.landmarks;
    if (!Array.isArray(named) || named.length < 1 || named.length > 4 || !named.every((name) => VALID_CITY_ART.has(name))) {
      throw new Error(`Stop "${stop.id}": "landmarks" must list one to four of: ${[...VALID_CITY_ART].join(', ')}.`);
    }
  }
  const rivers = (trip.cartoon && trip.cartoon.rivers) || [];
  const good = (point) => Array.isArray(point) && point.length === 2 && point.every((v) => Number.isFinite(v));
  if (!Array.isArray(rivers) || !rivers.every((r) => r && Array.isArray(r.points) && r.points.length > 1 && r.points.every(good))) {
    throw new Error('trip.cartoon.rivers must be a list of { "points": [[lat, lng], [lat, lng], ...] } with two points or more.');
  }
  const theme = resolveTheme(trip.cartoon?.theme);
  const artStyle = trip.cartoon?.artStyle ?? theme?.extends ?? 'storybook';
  if (!ART_STYLES.includes(artStyle)) {
    throw new Error(`trip.cartoon.artStyle "${artStyle}" is unknown. Expected one of: ${ART_STYLES.join(', ')}.`);
  }
  return { artStyle, rivers: rivers.map((r) => ({ points: r.points })), ...(theme ? { theme } : {}) };
}

export const THEME_COLORS = [
  'ink', 'paper', 'text', 'subtext', 'accent', 'lit', 'land', 'landLight', 'landDark', 'coast', 'sea', 'shore', 'border',
  'desert', 'plateau', 'mountains', 'plain', 'wetland', 'tundra', 'foliage',
];
export const THEME_SHAPES = {
  label: ['card', 'banner', 'wash', 'ribbon', 'block'],
  pin: ['drop', 'orb', 'dab', 'flag', 'block'],
  town: ['pill', 'outline', 'script', 'serif', 'block'],
};
const HEX = /^#[0-9a-f]{6}$/i;
// Family names, quotes and commas: nothing that could end the CSS value it is written into.
const FAMILY = /^[\p{L}\p{N} ,'"_.-]{1,200}$/u;
const FONT_FILE = /^[\p{L}\p{N} _.-]+\.(ttf|otf|woff2?)$/iu;

/** `trip.cartoon.theme`, checked. Every token is optional; an unknown one is an error. */
export function resolveTheme(theme) {
  if (theme === undefined || theme === null) return null;
  const fail = (why) => {
    throw new Error(`trip.cartoon.theme${why}`);
  };
  const object = (value, where, keys) => {
    if (!value || typeof value !== 'object' || Array.isArray(value)) fail(`${where} must be an object.`);
    const unknown = Object.keys(value).find((key) => !keys.includes(key));
    if (unknown) fail(`${where} has an unknown key "${unknown}". Expected: ${keys.join(', ')}.`);
    return value;
  };
  object(theme, '', ['extends', 'colors', 'fonts', 'fontFiles', 'label', 'pin', 'town', 'caps']);
  if (theme.extends !== undefined && !ART_STYLES.includes(theme.extends)) fail(`.extends must be one of: ${ART_STYLES.join(', ')}.`);
  if (theme.colors !== undefined) {
    for (const [key, value] of Object.entries(object(theme.colors, '.colors', [...THEME_COLORS, 'routes']))) {
      if (key === 'routes') {
        if (!Array.isArray(value) || !value.length || !value.every((v) => HEX.test(v))) fail('.colors.routes must be a list of "#rrggbb" colours.');
      } else if (!HEX.test(value)) fail(`.colors.${key} must be a "#rrggbb" colour.`);
    }
  }
  if (theme.fonts !== undefined) {
    for (const [key, value] of Object.entries(object(theme.fonts, '.fonts', ['title', 'label']))) {
      if (typeof value !== 'string' || !FAMILY.test(value)) fail(`.fonts.${key} must be a font family list such as "'Futura', sans-serif".`);
    }
  }
  if (theme.fontFiles !== undefined) {
    const good = (f) => f && typeof f.family === 'string' && FAMILY.test(f.family) && typeof f.file === 'string' && FONT_FILE.test(f.file);
    if (!Array.isArray(theme.fontFiles) || !theme.fontFiles.every(good)) {
      fail('.fontFiles must list { "family": "...", "file": "name.ttf|otf|woff|woff2" } kept in the project\'s fonts/ folder.');
    }
  }
  for (const [key, values] of Object.entries(THEME_SHAPES)) {
    if (theme[key] !== undefined && !values.includes(theme[key])) fail(`.${key} must be one of: ${values.join(', ')}.`);
  }
  if (theme.caps !== undefined && typeof theme.caps !== 'boolean') fail('.caps must be true or false.');
  return theme;
}
