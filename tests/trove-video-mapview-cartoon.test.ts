import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const SKILL = resolve(import.meta.dir, "../skills/media/trove-video-mapview");
const selector = await import(join(SKILL, "scripts/lib/view-selector.mjs"));
const { startProjectServer } = await import(join(SKILL, "scripts/lib/server.mjs"));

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
    env: { ...process.env, GOOGLE_MAPS_API_KEY: "placeholder-not-a-key" },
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
