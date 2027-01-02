import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const SKILL = resolve(import.meta.dir, "../skills/media/trove-video-mapview");
const selector = await import(join(SKILL, "scripts/lib/view-selector.mjs"));
const { startProjectServer } = await import(join(SKILL, "scripts/lib/server.mjs"));
const basemap = await import(join(SKILL, "scripts/lib/basemap.mjs"));

/** The page scripts hang their functions on `window`. */
function page(name: string): any {
  const window: Record<string, any> = {};
  new Function("window", readFileSync(join(SKILL, `assets/templates/${name}.js`), "utf8"))(window);
  return Object.values(window)[0];
}

const trip = {
  title: "Picnic",
  mapStyle: "cartoon",
  stops: [
    { id: "a", name: "Kyoto", lat: 35.0116, lng: 135.7681, landmark: "pagoda" },
    { id: "b", name: "Nara", lat: 34.6851, lng: 135.8048, landmark: "park" },
  ],
  legs: [{ from: "a", to: "b", mode: "train", durationSec: 3 }],
};

function route(dir: string, doc: object, ...flags: string[]) {
  writeFileSync(join(dir, "trip.json"), JSON.stringify(doc));
  return spawnSync("node", [join(SKILL, "scripts/route.mjs"), "--trip", join(dir, "trip.json"), "--out", dir, ...flags], {
    encoding: "utf8",
    // A placeholder in the shape of a saved key. The cartoon map must never use one.
    // The run's own folder holds no geography unless a test puts it there, so nothing is downloaded.
    env: { ...process.env, GOOGLE_MAPS_API_KEY: "placeholder-not-a-key", TRAVELMAP_GEODATA_DIR: dir },
  });
}

describe("cartoon map style", () => {
  let dir = "";
  beforeAll(() => {
    dir = mkdtempSync(join(tmpdir(), "mapview-cartoon-"));
  });
  afterAll(() => rmSync(dir, { recursive: true, force: true }));

  test("every landmark the trip may name has a drawing", () => {
    const window: { TravelMapCartoon?: { landmarks: string[] } } = {};
    new Function("window", readFileSync(join(SKILL, "assets/templates/cartoon.js"), "utf8"))(window);
    expect(new Set(window.TravelMapCartoon?.landmarks)).toEqual(selector.VALID_LANDMARKS);
  });

  test("an online engine is refused", () => {
    expect(() => selector.isLocalOnlyStyle("cartoon", "google")).toThrow("drawn on this computer");
    expect(() => selector.isLocalOnlyStyle("cartoon", "maplibre")).toThrow("drawn on this computer");
    expect(selector.isLocalOnlyStyle("cartoon", "offline")).toBe(true);
    expect(selector.isLocalOnlyStyle("satellite", "google")).toBe(false);
  });

  test("the route is resolved without a network service and the page gets no key", async () => {
    const done = route(dir, trip);
    expect(done.stderr).toBe("");
    expect(done.status).toBe(0);
    const written = JSON.parse(readFileSync(join(dir, "route.json"), "utf8"));
    expect(written.mapStyle).toBe("cartoon");
    expect(written.legs[0].routingSource).toStartWith("offline");

    const before = process.env.GOOGLE_MAPS_API_KEY;
    process.env.GOOGLE_MAPS_API_KEY = "placeholder-not-a-key";
    const started = await startProjectServer(dir, {});
    try {
      const config = await (await fetch(new URL("/_travelmap/runtime-config.json", started.baseUrl))).json();
      expect(config).toMatchObject({ apiKey: "", hasApiKey: false, offline: true, mapStyle: "cartoon", hudTheme: "cartoon" });
    } finally {
      if (before === undefined) delete process.env.GOOGLE_MAPS_API_KEY;
      else process.env.GOOGLE_MAPS_API_KEY = before;
      await started.close();
    }
  });

  test("a wrong drawing or river is explained", () => {
    const wrong = { ...trip, stops: [{ ...trip.stops[0], landmark: "castle" }, trip.stops[1]] };
    expect(route(dir, wrong).stderr).toContain('unknown landmark "castle"');
    expect(route(dir, { ...trip, cartoon: { rivers: [{ points: [[1, 2]] }] } }).stderr).toContain("trip.cartoon.rivers");
  });
});

describe("cartoon vehicles", () => {
  const Vehicles = page("cartoon-vehicles");
  // East, then a right-angle turn south.
  const track = Vehicles.smoothPath([{ x: 0, y: 0 }, { x: 600, y: 0 }, { x: 600, y: 600 }], 80);
  const offTrack = (p: { x: number; y: number }) =>
    Math.min(...Array.from({ length: 4000 }, (_, i) => {
      const q = Vehicles.along(track, (track.total * i) / 3999);
      return Math.hypot(q.x - p.x, q.y - p.y);
    }));

  test("smoothing keeps both ends", () => {
    expect(track.points[0]).toEqual({ x: 0, y: 0 });
    expect(track.points.at(-1).x).toBeCloseTo(600, 6);
    expect(track.points.at(-1).y).toBeCloseTo(600, 6);
  });

  test("every car stands on the track and points along it, round the corner", () => {
    const turned: number[] = [];
    for (let head = 450; head <= 900; head += 30) {
      for (const car of Vehicles.layout(track, head, 1, "train")) {
        expect(offTrack(car.front)).toBeLessThan(0.5);
        expect(offTrack(car.rear)).toBeLessThan(0.5);
        expect(car.angle).toBeGreaterThanOrEqual(-0.01);
        expect(car.angle).toBeLessThanOrEqual(Math.PI / 2 + 0.01);
        turned.push(car.angle);
      }
    }
    expect(Math.min(...turned)).toBeLessThan(0.05);
    expect(Math.max(...turned)).toBeGreaterThan(1.5);
  });
});

describe("cartoon scenery", () => {
  const Scenery = page("cartoon-scenery");
  const art = JSON.parse(readFileSync(join(SKILL, "assets/templates/cartoon/art.json"), "utf8"));
  const hash = (a: number, b: number, c: number) => {
    const x = Math.sin(a * 127.1 + b * 311.7 + c * 74.7) * 43758.5453;
    return x - Math.floor(x);
  };

  test("no drawing overlaps another or stands where it may not", () => {
    const kinds = ["mountains", "alpine", "highland", "plateau", "desert", "plain", "basin", "wetland", "tundra", "hills"];
    for (const where of ["country", "town", ...kinds]) {
      const items = Scenery.layoutChunk(art, 0, 0, hash, () => where, (box: number[]) => box[0] > 300);
      expect(items.length).toBeGreaterThan(1);
      for (const [i, one] of items.entries()) {
        expect(one.box[0]).toBeGreaterThan(300);
        for (const two of items.slice(i + 1)) {
          const apart = one.box[2] <= two.box[0] || two.box[2] <= one.box[0] || one.box[3] <= two.box[1] || two.box[3] <= one.box[1];
          expect(apart).toBe(true);
        }
      }
    }
  });

  test("Toronto and London, Ontario have their own landmarks", () => {
    expect(Scenery.cityArt({ lat: 43.6447, lng: -79.383 })).toContain("cn-tower");
    expect(Scenery.cityArt({ lat: 42.98, lng: -81.24 })).toContain("one-london-place");
    expect(Scenery.cityArt({ lat: 51.507, lng: -0.128 })).toBeNull();
    for (const name of selector.VALID_CITY_ART) expect(readdirSync(join(SKILL, "assets/templates/cartoon"))).toContain(`${name}.svg`);
  });
});

describe("cartoon geography", () => {
  const box = [0, 0, 10, 10];

  test("a river tapers only where it ends on dry land", () => {
    const lake = [[8, 4], [9, 4], [9, 6], [8, 6], [8, 4]];
    const [main, branch, off] = basemap.endRivers(
      [
        { points: [[2, 5], [5, 5], [8, 5]] },
        { points: [[5, 8], [5, 5]] },
        { points: [[-1, 2], [11, 2]] },
      ],
      [lake],
      box,
      0.05,
    );
    expect([main.taperStart, main.taperEnd]).toEqual([true, false]);
    expect([branch.taperStart, branch.taperEnd]).toEqual([true, false]);
    expect([off.taperStart, off.taperEnd]).toEqual([false, false]);
  });

  test("shapes are cut to the picture and towns are listed along the way", () => {
    const dir = mkdtempSync(join(tmpdir(), "mapview-geo-"));
    const write = (name: string, geometry: object, properties = {}) =>
      writeFileSync(join(dir, `${name}.geojson`), JSON.stringify({ features: [{ properties, geometry }] }));
    write("ne_10m_lakes", { type: "Polygon", coordinates: [[[135, 34], [136.5, 34], [136.5, 34.5], [135, 34.5], [135, 34]]] });
    const town = (name: string, lat: number, pop: number, code = "PPL") =>
      ["1", name, name, "", lat, 135.79, "P", code, "JP", "", "", "", "", "", pop].join("\t");
    writeFileSync(join(dir, "cities5000.txt"), [town("Uji", 34.89, 180000), town("Hamlet", 34.9, 6000), town("Ward", 34.88, 90000, "PPLX")].join("\n"));
    const done = route(dir, trip);
    expect(done.status).toBe(0);
    const { geo } = JSON.parse(readFileSync(join(dir, "route.json"), "utf8")).cartoon;
    const lats = geo.lakes[0].map((p: number[]) => p[1]);
    expect(Math.min(...lats)).toBeGreaterThanOrEqual(34);
    expect(geo.places.map((p: { name: string }) => p.name)).toEqual(["Uji"]);
    expect(geo.places[0].leg).toBe(0);
    rmSync(dir, { recursive: true, force: true });
  });
});

describe("cartoon details that must hold still", () => {
  test("sleepers scale with the zoom, so they stay on the same ground", () => {
    const vehicles = page("cartoon-vehicles");
    const dashes = (unit: number) => {
      const set: number[][] = [];
      const ctx = { beginPath() {}, moveTo() {}, lineTo() {}, stroke() {}, setLineDash: (d: number[]) => d.length && set.push(d) };
      vehicles.drawLine(ctx, "train", [{ x: 0, y: 0 }, { x: 100, y: 0 }], [], "#000000", unit);
      return set;
    };
    expect(dashes(1)).toEqual([[4, 9]]);
    expect(dashes(2)).toEqual([[8, 18]]);
  });

  test("a city's buildings stand together on one patch of ground", () => {
    const scenery = page("cartoon-scenery");
    const art = JSON.parse(readFileSync(join(SKILL, "assets/templates/cartoon/art.json"), "utf8"));
    const group = scenery.cityGroup(["one-london-place", "st-peters", "courthouse", "towers-low"], art);
    const xs = group.parts.map((p: { x: number }) => p.x);
    expect(Math.max(...xs) - Math.min(...xs)).toBeLessThan(100);
    expect(group.box[0]).toBeLessThanOrEqual(group.ground.x - group.ground.rx);
  });
});

describe("cartoon graphic styles", () => {
  const styles = page("cartoon-styles");

  test("the page and the route script know the same styles", () => {
    expect(styles.NAMES).toEqual(selector.ART_STYLES);
  });

  test("every style but storybook recolours, and leaves white alone", () => {
    expect(styles.get("storybook").colour).toBeNull();
    for (const name of styles.NAMES.slice(1)) {
      const colour = styles.recolour(name);
      expect(colour("#9BD7E8")).toMatch(/^#[0-9a-f]{6}$/);
      expect(colour("#9BD7E8").toUpperCase()).not.toBe("#9BD7E8");
      expect(colour("#FFFFFF").toUpperCase()).toBe("#FFFFFF");
      expect(colour("rgba(255,255,255,0.5)")).toBe("rgba(255,255,255,0.5)");
    }
  });

  test("every style but storybook also treats the vehicles", () => {
    expect(styles.VEHICLE_STYLES).toEqual(styles.NAMES.slice(1));
  });

  test("an unknown style is refused", () => {
    expect(() => selector.resolveCartoon({ cartoon: { artStyle: "oil" } }, [])).toThrow("artStyle");
  });
});

describe("towns passed on a long trip", () => {
  test("a town far off the line is not one the trip went through", () => {
    // A 500 km line due east. One town lies on it, one 50 km to the south.
    const legs = [{ points: Array.from({ length: 101 }, (_, i) => ({ lat: 44, lng: -79 + i * 0.062, distanceKm: i * 5 })) }];
    const towns = [
      { name: "On the line", lat: 44.02, lng: -76.5, pop: 120000 },
      { name: "Far off", lat: 43.55, lng: -76.5, pop: 30000 },
    ];
    const view = { box: [-85, 40, -70, 48], lng0: -76, widthKm: 1600, squeeze: 0.72 };
    const found = basemap.pickPlaces(towns, view, legs, []);
    expect(found.map((p: { name: string }) => p.name)).toEqual(["On the line"]);
    expect(found[0].leg).toBe(0);
  });
});

describe("cartoon planes and ships", () => {
  const Vehicles = page("cartoon-vehicles");

  test("they point along the line however steep it is", () => {
    for (const degrees of [0, 60, 90, 145, -120]) {
      const angle = (degrees * Math.PI) / 180;
      const line = Vehicles.measured([{ x: 0, y: 0 }, { x: 500 * Math.cos(angle), y: 500 * Math.sin(angle) }]);
      expect(Vehicles.headingAt(line, 250, 40)).toBeCloseTo(angle, 6);
    }
  });
});

describe("cartoon labels", () => {
  const Geo = page("cartoon-geo");
  const line = (y: number) => [{ x: 0, y }, { x: 100, y }, { x: 200, y }];
  const borders = [
    ...Array.from({ length: 12 }, (_, i) => ({ kind: "province", names: [`P${i}`, "Q"], points: line(100 + i * 100) })),
    { kind: "country", names: ["China", "Laos"], points: line(2000) },
  ];
  const options = { scale: 1, measure: () => 80, taken: [], onRoute: () => false, fromRoute: (x: number) => x };

  test("few border names are chosen, countries first, each at one fixed place", () => {
    const names = Geo.layoutBorderNames(borders, { ...options, provinces: true });
    expect(names).toHaveLength(4);
    expect(names[0]).toMatchObject({ text: "CHINA  |  LAOS", x: 50, y: 2000 });
  });

  test("a long trip names countries only", () => {
    const names = Geo.layoutBorderNames(borders, { ...options, provinces: false });
    expect(names.map((n: { text: string }) => n.text)).toEqual(["CHINA  |  LAOS"]);
  });

  test("a flight passes no towns", () => {
    const points = [{ lat: 0, lng: 0, distanceKm: 0 }, { lat: 0, lng: 10, distanceKm: 1100 }];
    const view = basemap.viewBox(points);
    const town = [{ name: "Under", lat: 0, lng: 10, pop: 3e6 }];
    expect(basemap.pickPlaces(town, view, [{ mode: "train", points }], [])[0].leg).toBe(0);
    expect(basemap.pickPlaces(town, view, [{ mode: "plane", points }], [])[0].leg).toBeUndefined();
  });
});

describe("cartoon terrain", () => {
  const Scenery = page("cartoon-scenery");
  const art = JSON.parse(readFileSync(join(SKILL, "assets/templates/cartoon/art.json"), "utf8"));

  test("Natural Earth regions become the terrain they look like", () => {
    expect(basemap.terrainKind("Range/mtn", "Himalayas")).toBe("alpine");
    expect(basemap.terrainKind("Range/mtn", "Qinling Mountains")).toBe("mountains");
    expect(basemap.terrainKind("Plateau", "Plateau of Tibet")).toBe("highland");
    expect(basemap.terrainKind("Desert", "Gobi")).toBe("desert");
    expect(basemap.terrainKind("Island", "Honshu")).toBeNull();
  });

  test("every terrain drawing a region may show exists", () => {
    for (const kind of ["mountains", "alpine", "highland", "plateau", "desert", "plain", "basin", "wetland", "tundra"]) {
      for (const u of [0, 0.5, 0.99]) {
        for (const americas of [false, true]) {
          const name = Scenery.symbol(kind, americas, u);
          expect(Object.keys(art)).toContain(name);
        }
      }
    }
    expect(Scenery.symbol(null, false, 0.5)).toBeNull();
  });
});

describe("cartoon themes", () => {
  const Theme = page("cartoon-theme");

  test("each art style shapes its names and pins its own way", () => {
    const shapes = selector.ART_STYLES.map((name: string) => {
      const theme = Theme.resolve(name);
      return `${theme.label} ${theme.pin} ${theme.town}`;
    });
    expect(new Set(shapes).size).toBe(selector.ART_STYLES.length);
  });

  test("a trip's own tokens replace the style's and are drawn as asked", () => {
    const custom = { colors: { sea: "#102030", routes: ["#405060"] }, fonts: { label: "'Futura'" }, pin: "flag", caps: true };
    const theme = Theme.resolve("anime", custom, () => "#000000");
    expect(theme.colors.sea).toBe("rgb(16 32 48)");
    expect(theme.routes).toEqual(["rgb(64 80 96)"]);
    expect(theme.fonts.label.startsWith("'Futura', ")).toBe(true);
    expect([theme.pin, theme.label, theme.caps]).toEqual(["flag", "banner", true]);
  });

  test("the route script accepts a theme and starts from the style it extends", () => {
    const made = selector.resolveCartoon({ cartoon: { theme: { extends: "vintage", label: "card" } } }, []);
    expect(made.artStyle).toBe("vintage");
    expect(made.theme.label).toBe("card");
  });

  test.each([
    [{ colour: {} }, "unknown key"],
    [{ colors: { sea: "blue" } }, "#rrggbb"],
    [{ fonts: { title: "a; } body {" } }, "font family"],
    [{ fontFiles: [{ family: "Mine", file: "../mine.ttf" }] }, "fontFiles"],
    [{ pin: "star" }, "must be one of"],
    [{ extends: "oil" }, "must be one of"],
  ])("refuses %j", (theme, why) => {
    expect(() => selector.resolveTheme(theme)).toThrow(why);
  });
});
