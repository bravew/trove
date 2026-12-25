import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const SKILL = resolve(import.meta.dir, "../skills/media/trove-video-mapview");
const { buildRoute } = await import(join(SKILL, "scripts/route.mjs"));
const geo = await import(join(SKILL, "scripts/lib/geo.mjs"));

type Point = { lat: number; lng: number; distanceKm: number };

function bearings(points: Point[]): number[] {
  return points.slice(1).map((p, i) => geo.initialBearing(points[i], p));
}

function sharpest(points: Point[]): number {
  const all = bearings(points);
  return Math.max(...all.slice(1).map((b, i) => Math.abs(((b - all[i] + 540) % 360) - 180)));
}

describe("choosing the map service", () => {
  let dir = "";
  const realFetch = globalThis.fetch;
  const realKey = process.env.GOOGLE_MAPS_API_KEY;
  beforeAll(() => {
    dir = mkdtempSync(join(tmpdir(), "mapview-motion-"));
  });
  afterAll(() => {
    globalThis.fetch = realFetch;
    if (realKey === undefined) delete process.env.GOOGLE_MAPS_API_KEY;
    else process.env.GOOGLE_MAPS_API_KEY = realKey;
    rmSync(dir, { recursive: true, force: true });
  });

  async function hostsAsked(engine: string, extra: object = {}): Promise<string[]> {
    const trip = {
      title: "Picnic",
      stops: [
        { id: "a", name: "Kyoto", lat: 35.0116, lng: 135.7681 },
        { id: "b", name: "Nara", lat: 34.6851, lng: 135.8048 },
      ],
      legs: [{ from: "a", to: "b", mode: "car", durationSec: 3 }],
      ...extra,
    };
    writeFileSync(join(dir, "trip.json"), JSON.stringify(trip));
    const hosts: string[] = [];
    globalThis.fetch = (async (input: string | URL | Request) => {
      hosts.push(new URL(input instanceof Request ? input.url : String(input)).hostname);
      return new Response("{}", { status: 503 });
    }) as typeof fetch;
    process.env.GOOGLE_MAPS_API_KEY = "placeholder-not-a-key";
    await buildRoute({ tripPath: join(dir, "trip.json"), outDir: dir, engine });
    return hosts;
  }

  test("maplibre never contacts Google, even with a saved key", async () => {
    const hosts = await hostsAsked("maplibre");
    expect(hosts.length).toBeGreaterThan(0);
    expect(hosts.filter((h) => h.includes("google"))).toEqual([]);
  });

  test("offline contacts nobody", async () => {
    expect(await hostsAsked("offline")).toEqual([]);
  });

  test("an unknown engine and an online cartoon are refused", async () => {
    await expect(hostsAsked("bing")).rejects.toThrow("Unsupported engine");
    await expect(hostsAsked("maplibre", { mapStyle: "cartoon" })).rejects.toThrow("drawn on this computer");
  });
});

describe("camera and rail line", () => {
  test("a drive across a city gets a close camera, a trip between cities keeps its own", () => {
    const city = geo.recommendedCameraRangeM(17, "terrain");
    expect(city.chaseRangeM).toBeLessThan(40_000);
    expect(city.endpointRangeM).toBeLessThan(city.chaseRangeM);
    expect(geo.recommendedCameraRangeM(320, "terrain")).toEqual({ endpointRangeM: 102_400, chaseRangeM: 198_400 });
    expect(geo.recommendedCameraRangeM(100, "terrain")).toEqual({ endpointRangeM: 85_000, chaseRangeM: 145_000 });
  });

  test("a loop beside a station is eased and the rest of the line stays", () => {
    // North out of the station, round a hairpin, then a long way south-west.
    const raw = [
      { lat: 30.0, lng: 106.0 },
      { lat: 30.08, lng: 106.0 },
      { lat: 30.08, lng: 105.97 },
      { lat: 29.95, lng: 105.95 },
      { lat: 29.0, lng: 104.5 },
    ];
    const line: Point[] = geo.resamplePath(raw, 140);
    const eased: Point[] = geo.easeStationLoops(line);
    expect(sharpest(line)).toBeGreaterThan(60);
    expect(sharpest(eased)).toBeLessThan(30);
    expect(eased.length).toBe(line.length);
    expect(eased[0].lat).toBeCloseTo(line[0].lat, 5);
    expect(eased[139].lng).toBeCloseTo(line[139].lng, 5);
    expect(eased[139].distanceKm).toBeCloseTo(line[139].distanceKm, 1);
    // From the middle on, the line is where it was: every new point lies beside an old one.
    for (const p of eased.slice(70)) {
      expect(Math.min(...line.map((q) => geo.haversineKm(p, q)))).toBeLessThan(1.5);
    }
  });

  test("a line without a loop is left alone", () => {
    const line: Point[] = geo.resamplePath([{ lat: 30, lng: 106 }, { lat: 30.2, lng: 105.2 }, { lat: 30.6, lng: 104.1 }], 140);
    expect(geo.easeStationLoops(line)).toBe(line);
  });
});

describe("a map without the route panel", () => {
  test("names the stops in larger type than a map with the panel", () => {
    const css = readFileSync(join(SKILL, "assets/templates/hud.css"), "utf8");
    const size = (selector: string) => {
      const start = css.indexOf(`\n${selector} {`);
      expect(start).toBeGreaterThan(-1);
      return Number(/font-size: (\d+)px/.exec(css.slice(start, css.indexOf("}", start)))?.[1]);
    };
    for (const pill of [".map-stop-label", ".map-finish-toast", ".map-leg-distance"]) {
      expect(size(`.stage[data-hud='false'] ${pill}`)).toBeGreaterThan(size(pill) * 1.4);
    }
  });
});

describe("where a stop's name goes", () => {
  const sandbox: { TravelMapEngine?: { stopLabelSide: (stop: object, legs: object[]) => string } } = {};
  new Function("window", readFileSync(join(SKILL, "assets/templates/map-engine.js"), "utf8"))(sandbox);
  const side = sandbox.TravelMapEngine!.stopLabelSide;
  const line = (fromId: string, toId: string, a: number[], b: number[]) => ({
    fromId,
    toId,
    points: Array.from({ length: 21 }, (_, i) => ({
      lat: a[0] + ((b[0] - a[0]) * i) / 20,
      lng: a[1] + ((b[1] - a[1]) * i) / 20,
    })),
  });

  test("the name stays on the side the vehicle does not use", () => {
    const north = [line("a", "b", [30, 104], [31, 104.2])];
    expect(side({ id: "a" }, north)).toBe("below");
    expect(side({ id: "b" }, north)).toBe("above");
    const south = [line("a", "b", [31, 104], [30, 104])];
    expect(side({ id: "a" }, south)).toBe("above");
    expect(side({ id: "b" }, south)).toBe("below");
  });

  test("a stop with roads on both sides, or none, keeps the usual place", () => {
    const through = [line("a", "b", [30, 104], [31, 104]), line("b", "c", [31, 104], [32, 104])];
    expect(side({ id: "b" }, through)).toBe("below");
    expect(side({ id: "z" }, through)).toBe("below");
  });
});
