import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join, resolve } from "node:path";

const SKILL = resolve(import.meta.dir, "../skills/media/trove-video-mapview");
const weather = await import(join(SKILL, "scripts/lib/weather.mjs"));
const sounds = await import(join(SKILL, "scripts/lib/cartoon-sfx.mjs"));
const selector = await import(join(SKILL, "scripts/lib/view-selector.mjs"));

const NOW = Date.parse("2027-01-01T12:00:00Z");
const stops = [{ id: "a", lat: 43.6453, lng: -79.3806 }];

/** Stands in for Open-Meteo and records what was asked. */
function service(daily: Record<string, unknown[]>, asked: URL[] = []) {
  return async (url: URL) => {
    asked.push(url);
    return { ok: true, json: async () => ({ daily }) };
  };
}

describe("trip weather", () => {
  test("weather codes become conditions", () => {
    const of = (code: number, extra = {}) => weather.classify({ code, ...extra }).condition;
    expect([0, 2, 3, 45, 53, 63, 73, 95].map((c) => of(c))).toEqual(
      ["clear", "partly", "cloudy", "fog", "drizzle", "rain", "snow", "storm"],
    );
    expect(of(73, { rainMm: 6 })).toBe("sleet");
  });

  test("the date picks the forecast, the archive or nothing", () => {
    expect(weather.endpointFor("2027-01-10", NOW)).toContain("//api.open-meteo.com");
    expect(weather.endpointFor("2025-06-01", NOW)).toContain("archive-api");
    expect(weather.endpointFor("2027-03-01", NOW)).toBeNull();
    expect(() => weather.endpointFor("2027-02-30", NOW)).toThrow("not a date");
  });

  test("a trip without a date asks nothing", async () => {
    const asked: URL[] = [];
    expect(await weather.weatherForStops({}, stops, { fetchImpl: service({}, asked), now: NOW })).toEqual({});
    expect(asked).toHaveLength(0);
  });

  test("a dated trip sends only a rounded position and the date", async () => {
    const asked: URL[] = [];
    const found = await weather.weatherForStops({ date: "2027-01-01" }, stops, {
      fetchImpl: service({ weather_code: [73], temperature_2m_max: [2.8], snowfall_sum: [0.3], rain_sum: [0] }, asked),
      now: NOW,
    });
    expect(found.a).toMatchObject({ condition: "snow", tempC: 2.8, date: "2027-01-01" });
    expect(asked[0].searchParams.get("latitude")).toBe("43.6");
    expect(asked[0].searchParams.get("longitude")).toBe("-79.4");
  });

  test("written weather and false need no service", async () => {
    const fetchImpl = () => {
      throw new Error("should not be called");
    };
    expect(await weather.weatherForStops({ date: "2027-01-01", weather: false }, stops, { fetchImpl })).toEqual({});
    const found = await weather.weatherForStops({ weather: "storm" }, stops, { fetchImpl });
    expect(found.a.condition).toBe("storm");
    expect(weather.flashTimes(found, 10).length).toBeGreaterThan(0);
  });

  test("a failed lookup leaves the stop without weather", async () => {
    const found = await weather.weatherForStops({ date: "2027-01-01" }, stops, {
      fetchImpl: async () => ({ ok: false, status: 429 }),
      now: NOW,
      quiet: true,
    });
    expect(found).toEqual({});
  });

  test("every condition has a label and something to draw", () => {
    const window: Record<string, any> = {};
    new Function("window", readFileSync(join(SKILL, "assets/templates/cartoon-weather.js"), "utf8"))(window);
    const page = window.TravelMapCartoonWeather;
    for (const condition of weather.CONDITIONS) {
      expect(page.LABELS[condition]).toBeString();
      expect(Object.values(page.amounts({ condition, strength: 0.7 })).some((v) => (v as number) > 0)).toBe(true);
    }
  });
});

describe("cartoon sounds", () => {
  const kinds = [
    [{ mode: "car" }, "car"],
    [{ mode: "train" }, "highspeed"],
    [{ mode: "train", vehicle: "classic" }, "train"],
    [{ mode: "ship" }, "cruise"],
    [{ mode: "ship", vehicle: "boat" }, "boat"],
    [{ mode: "plane" }, "plane"],
  ] as const;

  const peak = (samples: Float32Array) => samples.reduce((m, v) => Math.max(m, Math.abs(v)), 0);

  test.each(kinds)("%o sounds the same every time", (leg, voice) => {
    expect(sounds.voiceFor(leg)).toBe(voice);
    const make = () => {
      const L = new Float32Array(48000 * 4);
      const R = new Float32Array(48000 * 4);
      sounds.addCartoonLegCue(L, R, leg, 0, 4, [-0.4, 0.4]);
      return L;
    };
    const first = make();
    expect(peak(first)).toBeGreaterThan(0.05);
    expect(peak(first)).toBeLessThan(1);
    expect(make()).toEqual(first);
  });

  test("a vehicle must suit its mode", () => {
    expect(selector.resolveVehicle("ship", "boat")).toBe("boat");
    expect(() => selector.resolveVehicle("car", "boat")).toThrow("has no vehicle");
  });
});
