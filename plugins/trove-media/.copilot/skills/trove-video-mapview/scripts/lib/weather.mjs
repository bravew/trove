/**
 * The weather at each stop on the trip's date, from Open-Meteo (no key).
 *
 * Only a trip that gives a date is looked up. The request holds the stop's
 * position rounded to about 10 km and the date, nothing else. Open-Meteo's free
 * service is for non-commercial use, and its data is CC BY 4.0.
 */
export const WEATHER_CREDIT = 'Weather data by Open-Meteo.com (CC BY 4.0)';
export const CONDITIONS = ['clear', 'partly', 'cloudy', 'fog', 'drizzle', 'rain', 'storm', 'snow', 'sleet'];

const FORECAST = 'https://api.open-meteo.com/v1/forecast';
const ARCHIVE = 'https://archive-api.open-meteo.com/v1/archive';
const DAILY = 'weather_code,temperature_2m_max,rain_sum,snowfall_sum,wind_speed_10m_max';
const DAY_MS = 86400000;

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

/** One day's WMO code and totals as a condition with a strength from 0 to 1. */
export function classify({ code, rainMm = 0, snowCm = 0, windKmh = 0 }) {
  let condition =
    code >= 95 ? 'storm'
    : (code >= 71 && code <= 77) || code === 85 || code === 86 ? 'snow'
    : (code >= 61 && code <= 67) || (code >= 80 && code <= 82) ? 'rain'
    : code >= 51 && code <= 57 ? 'drizzle'
    : code === 45 || code === 48 ? 'fog'
    : code === 3 ? 'cloudy'
    : code === 2 ? 'partly'
    : 'clear';
  if (condition === 'snow' && rainMm > 2) condition = 'sleet';
  const strength = {
    storm: 1,
    snow: clamp(0.35 + snowCm / 8, 0.35, 1),
    sleet: clamp(0.4 + (rainMm + snowCm * 3) / 25, 0.4, 1),
    rain: clamp(0.4 + rainMm / 20, 0.4, 1),
    drizzle: 0.25,
    fog: 0.8,
  }[condition];
  return { condition, strength: strength ?? 0.6, wind: clamp(windKmh / 60, 0, 1) };
}

function readDate(value) {
  const text = String(value);
  const time = /^\d{4}-\d{2}-\d{2}$/.test(text) ? Date.parse(`${text}T12:00:00Z`) : Number.NaN;
  if (!Number.isFinite(time) || new Date(time).toISOString().slice(0, 10) !== text) {
    throw new Error(`"${value}" is not a date. Write it as YYYY-MM-DD.`);
  }
  return time;
}

/** A forecast covers about the last three months and the next two weeks. Older days come from the archive. */
export function endpointFor(date, now = Date.now()) {
  const days = (readDate(date) - now) / DAY_MS;
  if (days > 15) return null;
  return days >= -90 ? FORECAST : ARCHIVE;
}

async function lookUp(stop, date, { fetchImpl, now }) {
  const endpoint = endpointFor(date, now);
  if (!endpoint) return { skipped: 'there is no forecast more than two weeks ahead' };
  const url = new URL(endpoint);
  url.search = new URLSearchParams({
    latitude: stop.lat.toFixed(1),
    longitude: stop.lng.toFixed(1),
    daily: DAILY,
    timezone: 'auto',
    start_date: date,
    end_date: date,
  });
  const response = await fetchImpl(url, { signal: AbortSignal.timeout(20000) });
  if (!response.ok) throw new Error(`Open-Meteo answered ${response.status}`);
  const { daily } = await response.json();
  const code = daily?.weather_code?.[0];
  if (code === null || code === undefined) return { skipped: 'Open-Meteo has no weather for that day' };
  return {
    ...classify({ code, rainMm: daily.rain_sum?.[0] ?? 0, snowCm: daily.snowfall_sum?.[0] ?? 0, windKmh: daily.wind_speed_10m_max?.[0] ?? 0 }),
    tempC: daily.temperature_2m_max?.[0] ?? null,
    date,
    source: 'open-meteo',
  };
}

/** Weather written into the trip instead of looked up. */
function written(value, date) {
  const given = typeof value === 'string' ? { condition: value } : value;
  if (!given || !CONDITIONS.includes(given.condition)) {
    throw new Error(`"weather" must be false or one of: ${CONDITIONS.join(', ')} (or { "condition", "tempC" }).`);
  }
  const strength = Number.isFinite(Number(given.strength)) ? clamp(Number(given.strength), 0, 1) : 0.7;
  return { condition: given.condition, strength, wind: 0.2, tempC: given.tempC ?? null, ...(date ? { date } : {}), source: 'trip' };
}

/**
 * Weather by stop id. A stop's own `weather` or `date` wins over the trip's.
 * `"weather": false` on the trip turns it off. A failed lookup warns and leaves
 * that stop without weather.
 */
export async function weatherForStops(trip, stops, { fetchImpl = fetch, now = Date.now(), quiet = false } = {}) {
  if (trip.weather === false) return {};
  const found = {};
  for (const stop of stops) {
    const date = stop.date || trip.date;
    if (date) readDate(date);
    const typed = stop.weather ?? trip.weather;
    if (typed !== undefined) {
      if (typed !== false) found[stop.id] = written(typed, date);
      continue;
    }
    if (!date) continue;
    try {
      const day = await lookUp(stop, date, { fetchImpl, now });
      if (day.skipped) {
        if (!quiet) console.warn(`[route] No weather for "${stop.id}": ${day.skipped}.`);
      } else found[stop.id] = day;
    } catch (error) {
      if (!quiet) console.warn(`[route] No weather for "${stop.id}" (${error.message}).`);
    }
  }
  return found;
}

/** When lightning strikes, shared by the picture and the sound. */
export function flashTimes(weather, duration) {
  if (!Object.values(weather).some((w) => w.condition === 'storm')) return [];
  const times = [];
  for (let t = 1.6, i = 0; t < duration - 0.5; t += 3.1 + (i % 3) * 0.9, i += 1) times.push(Number(t.toFixed(2)));
  return times;
}
