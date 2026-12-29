import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { deflateSync } from "node:zlib";

const SKILL = resolve(import.meta.dir, "../skills/media/trove-video-mapview");
const { buildRoute } = await import(join(SKILL, "scripts/route.mjs"));
const chase = await import(join(SKILL, "scripts/lib/chase.mjs"));
const terrain = await import(join(SKILL, "scripts/lib/terrain.mjs"));
const geo = await import(join(SKILL, "scripts/lib/geo.mjs"));

const turnBetween = (a: number, b: number) => Math.abs(((((b - a) % 360) + 540) % 360) - 180);

/** A 256 px Terrarium tile of one height, using the PNG "up" filter after the first row. */
function tile(metres: number): Buffer {
  const value = metres + 32768;
  const pixel = [Math.floor(value / 256), Math.floor(value % 256), 0];
  const first = Buffer.concat([Buffer.from([0]), Buffer.from(Array.from({ length: 256 }, () => pixel).flat())]);
  const rest = Buffer.concat([Buffer.from([2]), Buffer.alloc(768)]);
  const chunk = (type: string, body: Buffer) => {
    const head = Buffer.alloc(8);
    head.writeUInt32BE(body.length, 0);
    head.write(type, 4, "latin1");
    return Buffer.concat([head, body, Buffer.alloc(4)]);
  };
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(256, 0);
  ihdr.writeUInt32BE(256, 4);
  ihdr.set([8, 2, 0, 0, 0], 8);
  const rows = Buffer.concat([first, ...Array.from({ length: 255 }, () => rest)]);
  return Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    chunk("IHDR", ihdr),
    chunk("IDAT", deflateSync(rows)),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

/** A road that runs east and zigzags, about 35 km. */
const zigzag = geo.resamplePath(
  Array.from({ length: 11 }, (_, i) => ({ lat: 46 + (i % 2) * 0.02, lng: 8 + i * 0.045 })),
  140,
);

describe("terrain tiles", () => {
  test("a Terrarium tile gives its height, and each tile is fetched once", async () => {
    let asked = 0;
    const elevationAt = terrain.createElevationSampler({
      fetchImpl: async () => {
        asked += 1;
        return new Response(tile(1500));
      },
    });
    expect(await elevationAt(46, 8)).toBe(1500);
    expect(await elevationAt(46.0001, 8.0001)).toBe(1500);
    expect(asked).toBe(1);
  });
});

describe("the low drive camera", () => {
  test("eases towards a limit and never passes it", () => {
    const limits = [68, 68, 68, 68, 50, 68, 68, 68, 68];
    const eased: number[] = chase.gentleCeiling(limits, 2);
    eased.forEach((value, i) => expect(value).toBeLessThanOrEqual(limits[i]));
    expect(eased[4]).toBe(50);
    expect(Math.max(...eased.slice(1).map((v, i) => Math.abs(v - eased[i])))).toBeLessThan(8);
  });

  test("turns gradually on a zigzag road and stays low over flat ground", async () => {
    const { frames } = await chase.buildChaseCamera({ points: zigzag, durationSec: 7 }, async () => 1000);
    for (let i = 1; i < frames.length; i += 1) {
      expect(turnBetween(frames[i - 1][5], frames[i][5])).toBeLessThan(2);
    }
    expect(frames[0][4]).toBeCloseTo(64, 0);
    expect(frames.at(-1)[4]).toBeCloseTo(68, 0);
    expect(frames.every((f: number[]) => f[2] === 1000 && f[6] === 1020)).toBe(true);
  });

  test("looks down more steeply only where a ridge stands in the way", async () => {
    // A straight road east with a high wall behind the camera side of its second half.
    const road = geo.resamplePath([{ lat: 46, lng: 8 }, { lat: 46, lng: 8.5 }], 140);
    const wall = async (lat: number, lng: number) => (Math.abs(lat - 46) < 0.01 && lng > 8.2 && lng < 8.23 ? 3200 : 1000);
    const { frames } = await chase.buildChaseCamera({ points: road, durationSec: 7 }, wall);
    const tilts: number[] = frames.map((f: number[]) => f[4]);
    expect(tilts[0]).toBeCloseTo(64, 0);
    expect(Math.min(...tilts)).toBeLessThan(60);
    expect(Math.min(...tilts)).toBeGreaterThanOrEqual(chase.CHASE_TILT.lowest);
    expect(Math.max(...tilts.slice(1).map((v, i) => Math.abs(v - tilts[i])))).toBeLessThan(2);
  });
});

describe("asking for the chase camera", () => {
  let dir = "";
  const realFetch = globalThis.fetch;
  const page: { TravelMap?: any } = {};
  new Function("window", readFileSync(join(SKILL, "assets/templates/clock.js"), "utf8"))(page);
  beforeAll(() => {
    dir = mkdtempSync(join(tmpdir(), "mapview-chase-"));
    // Routing services answer nothing, so the road is the fallback line; terrain is flat.
    globalThis.fetch = (async (input: string | URL | Request) => {
      const url = String(input instanceof Request ? input.url : input);
      return url.includes("elevation-tiles-prod") ? new Response(tile(800)) : new Response("{}", { status: 503 });
    }) as typeof fetch;
  });
  afterAll(() => {
    globalThis.fetch = realFetch;
    rmSync(dir, { recursive: true, force: true });
  });

  const trip = {
    stops: [
      { id: "a", name: "Kyoto", lat: 35.0116, lng: 135.7681 },
      { id: "b", name: "Nara", lat: 34.6851, lng: 135.8048 },
      { id: "c", name: "Osaka", lat: 34.6937, lng: 135.5023 },
    ],
    legs: [
      { from: "a", to: "b", mode: "car", durationSec: 6 },
      { from: "b", to: "c", mode: "car", durationSec: 6 },
    ],
  };
  async function build(extra: object = {}, engine = "maplibre") {
    writeFileSync(join(dir, "trip.json"), JSON.stringify({ ...trip, ...extra }));
    await buildRoute({ tripPath: join(dir, "trip.json"), outDir: dir, engine, quiet: true });
    return JSON.parse(readFileSync(join(dir, "route.json"), "utf8"));
  }

  test("is off unless asked, and a leg can opt out", async () => {
    expect((await build()).legs.map((l: any) => Boolean(l.chase))).toEqual([false, false]);
    const mixed = await build({ camera: "chase", legs: [trip.legs[0], { ...trip.legs[1], camera: "overview" }] });
    expect(mixed.legs.map((l: any) => Boolean(l.chase))).toEqual([true, false]);
  });

  test("keeps the overview camera offline and refuses an unknown name", async () => {
    expect((await build({ camera: "chase" }, "offline")).legs.map((l: any) => Boolean(l.chase))).toEqual([false, false]);
    await expect(build({ camera: "drone" })).rejects.toThrow("Unsupported camera");
  });

  test("the page follows the path with no jump, into the next leg and the outro", async () => {
    const route = await build({ camera: "chase" });
    const states = Array.from({ length: Math.floor(route.duration * 30) }, (_, i) =>
      page.TravelMap.evaluateStateAtTime(route, i / 30),
    );
    const driving = states.find((s: any) => s.phase === "travel" && s.legProgress > 0.5);
    expect(driving.camera.center.altitude).toBeCloseTo(800, 0);
    expect(driving.vehicle.altitude).toBeCloseTo(820, 0);
    expect(driving.camera.tilt).toBeGreaterThan(60);
    expect(turnBetween(driving.camera.heading, 0)).toBeGreaterThan(30);
    for (let i = 1; i < states.length; i += 1) {
      expect(turnBetween(states[i - 1].camera.heading, states[i].camera.heading)).toBeLessThan(6);
    }
  });
});
