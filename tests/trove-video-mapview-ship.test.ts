import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { startProjectServer } from "../skills/media/trove-video-mapview/scripts/lib/server.mjs";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const SKILL = resolve(import.meta.dir, "../skills/media/trove-video-mapview");
const { buildRoute } = await import(join(SKILL, "scripts/route.mjs"));
const { buildSfx } = await import(join(SKILL, "scripts/sfx.mjs"));
const voyage = await import(join(SKILL, "scripts/lib/voyage.mjs"));
const geo = await import(join(SKILL, "scripts/lib/geo.mjs"));

type Point = { lat: number; lng: number };

const PORTS = [
  { id: "fll", name: "Fort Lauderdale", lat: 26.09, lng: -80.11 },
  { id: "lab", name: "Labadee", lat: 19.78, lng: -72.25 },
  { id: "coz", name: "Cozumel", lat: 20.48, lng: -86.97 },
];
const AT_SEA = { lat: 23.5, lng: -76 };

describe("a cruise", () => {
  let dir = "";
  let route: any;
  beforeAll(async () => {
    dir = mkdtempSync(join(tmpdir(), "mapview-ship-"));
    writeFileSync(
      join(dir, "trip.json"),
      JSON.stringify({
        stops: PORTS,
        legs: [
          { from: "fll", to: "lab", mode: "ship", waypoints: [AT_SEA] },
          { from: "lab", to: "coz", mode: "ship", waypoints: [{ lat: 18.9, lng: -80 }] },
        ],
      }),
    );
    route = await buildRoute({ tripPath: join(dir, "trip.json"), outDir: dir, offline: true, quiet: true });
  });
  afterAll(() => {
    rmSync(dir, { recursive: true, force: true });
  });

  test("sounds the bundled ship recording under a departure horn", async () => {
    // Mean level in dB of a one-second window of a generated track.
    const level = (file: string, startSec: number) => {
      const { stderr } = spawnSync(
        "ffmpeg",
        ["-ss", String(startSec), "-t", "1", "-i", file, "-af", "volumedetect", "-f", "null", "-"],
        { encoding: "utf8" },
      );
      return Number(stderr.match(/mean_volume: (-?[\d.]+) dB/)?.[1]);
    };
    const midVoyage = route.legs[0].startTime + route.legs[0].durationSec / 2;
    for (const synthOnly of [false, true]) {
      const out = join(dir, `sfx-${synthOnly}.wav`);
      await buildSfx({ projectDir: dir, outPath: out, synthOnly, quiet: true });
      expect(level(out, midVoyage)).toBeGreaterThan(-45);
    }
  });

  test("sails past its waypoints, slowly, on the tilted terrain map", () => {
    const [leg] = route.legs;
    const nearest = Math.min(...leg.points.map((p: Point) => geo.haversineKm(p, AT_SEA)));
    expect(nearest).toBeLessThan(10);
    expect(leg.view).toBe("terrain");
    expect(leg.tiltDeg).toBe(45);
    expect(leg.durationSec).toBeGreaterThanOrEqual(12);
  });

  test("holds one camera that has the whole voyage in frame", () => {
    const [first, second] = route.legs;
    expect(second.voyage).toEqual(first.voyage);
    expect(route.outroCamera.rangeM).toBe(first.voyage.rangeM);

    const points = route.legs.flatMap((leg: { points: Point[] }) => leg.points);
    for (const seen of voyage.projectToFrame(points, first.voyage, { width: 1920, height: 1080 })) {
      expect(seen.x).toBeGreaterThan(0.1);
      expect(seen.x).toBeLessThan(0.9);
      expect(seen.y).toBeGreaterThan(0.2);
      expect(seen.y).toBeLessThan(0.92);
    }
  });

  test("slows through a right angle, turns at port and can seek backwards", () => {
    const page: { TravelMap?: any } = {};
    new Function("window", readFileSync(join(SKILL, "assets/templates/clock.js"), "utf8"))(page);
    const sample = (t: number) => page.TravelMap.evaluateStateAtTime(route, t).vehicle.heading;
    const finalTime = route.legs[1].startTime;
    let previous = sample(0);
    for (let frame = 1; frame <= finalTime * 30; frame++) {
      const heading = sample(frame / 30);
      expect(Math.abs(geo.normalizeLng(heading - previous))).toBeLessThan(3);
      previous = heading;
    }
    const points = voyage.buildSeaRoute([{ lat: 0, lng: 0 }, { lat: 1, lng: 0 }, { lat: 1, lng: 1 }]);
    const motion = voyage.shipMotion(points, 12);
    const mid = Math.floor(motion.length / 2);
    expect(motion[mid].time - motion[mid - 1].time).toBeGreaterThan(2 * (motion[20].time - motion[19].time));
    expect(motion[mid].heading).toBeCloseTo(45, -1);
    expect(sample(0)).toBeCloseTo(route.legs[0].motion[0].heading);
  });

  test("bundles and serves an original detailed cruise ship GLB", async () => {
    const path = join(SKILL, "assets/models/oasis-class-cruise-ship.glb");
    const bytes = readFileSync(path);
    expect(bytes.subarray(0, 4).toString()).toBe("glTF");
    expect(bytes.readUInt32LE(4)).toBe(2);
    expect(bytes.readUInt32LE(8)).toBe(bytes.length);
    const document = JSON.parse(bytes.subarray(20, 20 + bytes.readUInt32LE(12)).toString());
    expect(document.meshes.length).toBeGreaterThan(100);
    expect(document.materials.length).toBeGreaterThanOrEqual(10);
    expect(document.images).toBeUndefined();
    expect(JSON.stringify(document)).not.toMatch(/Royal Caribbean|Oasis of the Seas/i);
    expect(document.nodes.some((node: any) => node.extras?.license?.includes("MIT"))).toBe(true);

    const started = await startProjectServer(dir, {});
    try {
      const response = await fetch(new URL("/_travelmap/models/oasis-class-cruise-ship.glb", started.baseUrl));
      expect(response.status).toBe(200);
      expect(response.headers.get("content-type")).toContain("model/gltf-binary");
      expect(Buffer.from(await response.arrayBuffer()).equals(bytes)).toBe(true);
    } finally {
      await started.close();
    }
  });

  test("frames a voyage across the date line", () => {
    const camera = voyage.fitVoyageCamera([
      { lat: -17, lng: 178 },
      { lat: -14, lng: -172 },
    ]);
    expect(Math.abs(camera.center.lng)).toBeGreaterThan(170);
    expect(camera.rangeM).toBeLessThan(6_000_000);
  });
});


describe("a road journey", () => {
  test("a car brakes into a right-angle bend, then accelerates out", async () => {
    const dir = mkdtempSync(join(tmpdir(), "mapview-car-"));
    const course = [{ lat: 0, lng: 0 }, { lat: 0.04, lng: 0 }, { lat: 0.04, lng: 0.04 }];
    writeFileSync(join(dir, "trip.json"), JSON.stringify({
      stops: [{ id: "a", name: "A", ...course[0] }, { id: "b", name: "B", ...course[2] }],
      legs: [{ from: "a", to: "b", mode: "car", points: course }],
    }));
    try {
      const route = await buildRoute({ tripPath: join(dir, "trip.json"), outDir: dir, offline: true, quiet: true });
      const page: { TravelMap?: any } = {};
      new Function("window", readFileSync(join(SKILL, "assets/templates/clock.js"), "utf8"))(page);
      const leg = route.legs[0];
      const state = (fraction: number) => page.TravelMap.evaluateStateAtTime(route, leg.startTime + leg.durationSec * fraction);
      const atStraight = state(0.22);
      const beforeBend = state(0.49);
      const atBend = state(0.5);
      const straightSpeed = (state(0.22 + 1 / 30).vehicle.distanceKm - atStraight.vehicle.distanceKm) * 30;
      const bendSpeed = (atBend.vehicle.distanceKm - beforeBend.vehicle.distanceKm) * 30;
      expect(bendSpeed).toBeLessThan(straightSpeed * 0.7);
      expect(route.legs[0].motion[0].heading).toBeCloseTo(0, 0);
      expect(route.legs[0].motion.at(-1).heading).toBeCloseTo(90, 0);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});
