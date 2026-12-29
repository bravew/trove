import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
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

describe("a map of pins without a route", () => {
  let dir = "";
  beforeAll(() => {
    dir = mkdtempSync(join(tmpdir(), "mapview-pins-"));
  });
  afterAll(() => rmSync(dir, { recursive: true, force: true }));

  const near = [
    { id: "a", name: "North Quay", lat: 45.1, lng: -70.2 },
    { id: "b", name: "Old Market", lat: 45.13, lng: -70.15 },
    { id: "c", name: "Railway Halt", lat: 45.11, lng: -70.17 },
  ];
  async function pins(stops: object[], extra: object = {}) {
    writeFileSync(join(dir, "trip.json"), JSON.stringify({ stops, ...extra }));
    await buildRoute({ tripPath: join(dir, "trip.json"), outDir: dir, engine: "offline" });
    return JSON.parse(readFileSync(join(dir, "route.json"), "utf8"));
  }
  const page: { TravelMap?: any; TravelMapEngine?: any } = {};
  new Function("window", readFileSync(join(SKILL, "assets/templates/clock.js"), "utf8"))(page);
  new Function("window", readFileSync(join(SKILL, "assets/templates/map-engine.js"), "utf8"))(page);

  test("stops without legs become one scene in which each pin arrives in turn", async () => {
    const route = await pins(near);
    expect(route.legs).toEqual([]);
    expect(route.segments.filter((s: { type: string }) => s.type === "pins").length).toBe(1);
    const times = route.stops.map((s: { appearAt: number }) => s.appearAt);
    expect(times).toEqual([...times].sort((x: number, y: number) => x - y));
    const state = page.TravelMap.evaluateStateAtTime(route, times[1] - 0.05);
    expect([...state.revealedStopIds]).toEqual(["a"]);
    expect(state.hideVehicle).toBe(true);
    const last = page.TravelMap.evaluateStateAtTime(route, route.duration);
    expect([...last.revealedStopIds].sort()).toEqual(["a", "b", "c"]);
  });

  test("the asked length is kept and every pin still arrives before the end", async () => {
    const route = await pins([...near, { id: "d", name: "Hill Garden", lat: 45.12, lng: -70.22 }], { durationSec: 3 });
    expect(route.duration).toBeCloseTo(3, 1);
    expect(Math.max(...route.stops.map((s: { appearAt: number }) => s.appearAt))).toBeLessThan(2.4);
  });

  test("one pin shows its town, not its street", async () => {
    const route = await pins(near.slice(0, 1));
    expect(route.pins.rangeM).toBe(14000);
    expect(route.pins.view).toBe("terrain");
  });

  test("places oceans apart are framed from the middle of the globe between them", async () => {
    const far = [
      { id: "l", name: "Lisbon", lat: 38.72, lng: -9.14 },
      { id: "b", name: "Boston", lat: 42.36, lng: -71.06 },
      { id: "s", name: "Shanghai", lat: 31.23, lng: 121.47 },
    ];
    const route = await pins(far);
    expect(route.pins.view).toBe("globe");
    const halfViewKm = (route.pins.rangeM * geo.VIEW_HEIGHT_PER_RANGE) / 2000;
    for (const stop of far) {
      const deg = (geo.haversineKm(route.pins.center, stop) / geo.EARTH_RADIUS_KM) * (180 / Math.PI);
      expect(deg).toBeLessThan(75);
      expect(geo.EARTH_RADIUS_KM * Math.sin((deg * Math.PI) / 180)).toBeLessThan(halfViewKm * 0.7);
    }
  });

  test("the circle around places crosses the date line", () => {
    const cap = geo.enclosingCap([{ lat: 0, lng: 170 }, { lat: 0, lng: -170 }]);
    expect(Math.abs(cap.center.lng)).toBeGreaterThan(179);
    expect(cap.radiusDeg).toBeCloseTo(10, 0);
  });

  /** The start of a PNG file: enough for its size to be read. */
  function pngHead(w: number, h: number): Buffer {
    const head = Buffer.alloc(33);
    head.write("\x89PNG\r\n\x1a\n", 0, "latin1");
    head.writeUInt32BE(13, 8);
    head.write("IHDR", 12, "latin1");
    head.writeUInt32BE(w, 16);
    head.writeUInt32BE(h, 20);
    return head;
  }

  test("a stop's logo is read from city-icons with its size and ground", async () => {
    mkdirSync(join(dir, "city-icons"), { recursive: true });
    writeFileSync(join(dir, "city-icons", "quay.png"), pngHead(400, 100));
    const route = await pins([{ ...near[0], logo: "quay", logoGround: "dark" }, near[1]]);
    expect(route.stops[0]).toMatchObject({ logo: "quay", logoSize: [400, 100], logoGround: "dark" });
    expect(route.stops[1].logo).toBeUndefined();
    const plain = await pins([{ ...near[0], logo: "quay", logoGround: "url(x)" }]);
    expect(plain.stops[0].logoGround).toBe("light");
  });

  test("a logo that is missing, elsewhere or no PNG stops the build", async () => {
    mkdirSync(join(dir, "city-icons"), { recursive: true });
    writeFileSync(join(dir, "city-icons", "page.png"), "<html>not a picture at all</html>");
    writeFileSync(join(dir, "city-icons", "empty.png"), pngHead(0, 0));
    for (const [logo, why] of [["gone", "is missing"], ["../trip", "without its folder"], ["page", "not a PNG"], ["empty", "is empty"]]) {
      await expect(pins([{ ...near[0], logo }])).rejects.toThrow(why);
    }
  });

  test("a round logo and a wide one both fit their badge, and names keep clear of it", () => {
    const { logoBadge, choosePinSides } = page.TravelMapEngine;
    expect(logoBadge({ id: "a" })).toBeNull();
    for (const logoSize of [[800, 800], [800, 90], [64, 800]]) {
      const badge = logoBadge({ id: "a", logo: "x", logoSize });
      expect(badge.logoW / badge.logoH).toBeCloseTo(logoSize[0] / logoSize[1], 5);
      expect(badge.logoW).toBeLessThanOrEqual(168.01);
      expect(badge.logoH).toBeLessThanOrEqual(72.01);
      expect(badge.w).toBeGreaterThan(badge.logoW);
      expect(badge.plateH).toBeGreaterThan(badge.logoH);
    }
    // The badge of b stands where the name of a would go; a plain pin there would leave room.
    const points = [{ x: 900, y: 500 }, { x: 1040, y: 590 }];
    const size = () => [180, 44];
    const plain = choosePinSides([{ id: "a" }, { id: "b" }], points, size, 1920, 1080);
    const badged = choosePinSides([{ id: "a" }, { id: "b", logo: "x", logoSize: [800, 200] }], points, size, 1920, 1080);
    expect(plain.get("a")).toBe("below");
    expect(badged.get("a")).not.toBe("below");
  });

  test("a name moves aside when another pin stands where it would go", () => {
    const choose = page.TravelMapEngine.choosePinSides;
    const size = () => [180, 44];
    const alone = choose([{ id: "a" }], [{ x: 900, y: 500 }], size, 1920, 1080);
    expect(alone.get("a")).toBe("below");
    const close = choose([{ id: "a" }, { id: "b" }], [{ x: 900, y: 500 }, { x: 910, y: 600 }], size, 1920, 1080);
    expect(close.get("a")).not.toBe("below");
  });

  test("no stops at all is explained", async () => {
    await expect(pins([])).rejects.toThrow();
  });
});
