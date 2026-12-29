import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join, resolve } from "node:path";

const SKILL = resolve(import.meta.dir, "../skills/media/trove-video-mapview");
const geo = await import(join(SKILL, "scripts/lib/geo.mjs"));

const page: { TravelMapVehicle3D?: any; TravelMapEngine?: any } = {};
for (const name of ["vehicle-3d", "map-engine"]) {
  new Function("window", readFileSync(join(SKILL, `assets/templates/${name}.js`), "utf8"))(page);
}
const { layoutTrain, TRAIN } = page.TravelMapVehicle3D;

type Place = { x: number; z: number };
const apart = (a: Place, b: Place) => Math.hypot(a.x - b.x, a.z - b.z);
const turn = (a: number, b: number) => Math.abs(((b - a + 540) % 360) - 180);

// West out of a station, then back north-north-east: a tighter corner than a real line has.
const line = geo.resamplePath(
  [
    { lat: 31.2, lng: 121.32 },
    { lat: 31.19, lng: 121.29 },
    { lat: 31.29, lng: 121.31 },
    { lat: 31.33, lng: 120.9 },
  ],
  140,
);
const lengthKm: number = line[line.length - 1].distanceKm;

describe("a train in a sharp turn", () => {
  // Worst bend between cars and worst turn per step, in degrees. A closer map makes the same corner
  // sharper for the train. The round bellows on a joint closes the gap up to about 85 degrees.
  for (const [metresPerUnit, maxBend, maxTurn] of [
    [3000, 95, 16],
    [10_000, 60, 10],
    [30_000, 45, 10],
  ]) {
    test(`stays in one piece and moves evenly at ${metresPerUnit} m per unit`, () => {
      let before: any = null;
      for (let step = 0; step <= 600; step += 1) {
        const { cars, joints } = layoutTrain(line, (lengthKm * step) / 600, metresPerUnit);
        expect(cars.length).toBe(TRAIN.cars);
        for (let i = 0; i < cars.length; i += 1) {
          expect(apart(joints[i], joints[i + 1])).toBeCloseTo(TRAIN.pitch, 4);
          if (i > 0) expect(turn(cars[i - 1].headingDeg, cars[i].headingDeg)).toBeLessThan(maxBend);
          if (before) {
            expect(turn(before.cars[i].headingDeg, cars[i].headingDeg)).toBeLessThan(maxTurn);
            // A car may swing faster than the head moves in a corner, but never jumps.
            expect(apart(before.cars[i], cars[i])).toBeLessThan((4 * lengthKm * 1000) / metresPerUnit / 600);
          }
        }
        before = { cars };
      }
    });
  }

  test("turns with the camera", () => {
    const north = layoutTrain(line, lengthKm / 2, 10_000, 0);
    const turned = layoutTrain(line, lengthKm / 2, 10_000, 90);
    north.cars.forEach((car: { headingDeg: number }, i: number) => {
      expect(turn(car.headingDeg - 90, turned.cars[i].headingDeg)).toBeLessThan(0.01);
    });
    expect(turned.center.lat).toBeCloseTo(north.center.lat, 6);
    expect(turned.center.lng).toBeCloseTo(north.center.lng, 6);
  });
});

describe("a train through a stop", () => {
  const rail = (from: number[], to: number[]) => ({
    mode: "train",
    points: geo.resamplePath([{ lat: from[0], lng: from[1] }, { lat: to[0], lng: to[1] }], 40),
  });
  const legs = [rail([30, 104], [30, 105]), rail([30, 105], [30.5, 105.8])];
  const { trainTrack } = page.TravelMapEngine;

  test("leaves a stop exactly as it arrived", () => {
    const arriving = trainTrack(legs, 0);
    const leaving = trainTrack(legs, 1);
    const stopKm = legs[0].points[39].distanceKm;
    const a = layoutTrain(arriving.points, arriving.offsetKm + stopKm, 10_000);
    const b = layoutTrain(leaving.points, leaving.offsetKm, 10_000);
    a.cars.forEach((car: Place, i: number) => expect(apart(car, b.cars[i])).toBeLessThan(1e-6));
  });

  test("does not fold back along the line when it reverses out", () => {
    const back = [legs[0], rail([30, 105], [30.2, 104])];
    expect(trainTrack(back, 1).offsetKm).toBe(0);
    expect(trainTrack(back, 0).points.length).toBe(40);
  });
});
