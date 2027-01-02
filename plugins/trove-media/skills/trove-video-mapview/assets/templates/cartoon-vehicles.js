/* Cartoon ground vehicles and their track.
 *
 * Each road or rail leg is smoothed once, in map units. The line drawn on the
 * map is that same smoothed line, and every car stands on two bogie points on
 * it, so a vehicle turns with the track and never slides off it. Vehicles are
 * drawn from above at a slant, which reads correctly at every heading.
 */
(function () {
  'use strict';

  const INK = '#4E3B2C';
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

  function measured(points) {
    const lengths = [0];
    for (let i = 1; i < points.length; i += 1) {
      lengths.push(lengths[i - 1] + Math.hypot(points[i].x - points[i - 1].x, points[i].y - points[i - 1].y));
    }
    return { points, lengths, total: Math.max(1e-9, lengths[lengths.length - 1]) };
  }

  /** The point `distance` along a path. Past either end the line runs straight on. */
  function along(path, distance) {
    const { points, lengths, total } = path;
    let lo = 0;
    let hi = points.length - 1;
    const d = clamp(distance, 0, total);
    while (lo + 1 < hi) {
      const mid = (lo + hi) >> 1;
      if (lengths[mid] <= d) lo = mid;
      else hi = mid;
    }
    const p = points[lo];
    const q = points[hi];
    const step = lengths[hi] - lengths[lo] || 1e-9;
    const u = (distance - lengths[lo]) / step;
    return { x: p.x + (q.x - p.x) * u, y: p.y + (q.y - p.y) * u, dx: q.x - p.x, dy: q.y - p.y };
  }

  /**
   * Round off corners sharper than a vehicle of length `size` could take:
   * a Gaussian average along the line, which keeps both ends where they are.
   */
  function smoothPath(points, size) {
    const raw = measured(points);
    const count = clamp(Math.ceil(raw.total / (size / 8)) + 1, 2, 2400);
    const even = Array.from({ length: count }, (_, i) => along(raw, (raw.total * i) / (count - 1)));
    const gap = raw.total / (count - 1);
    const sigma = (size * 0.55) / gap;
    const reach = Math.ceil(sigma * 2.5);
    const smoothed = even.map((p, i) => {
      // Reach no further than the nearer end, so the ends stay put.
      const span = Math.min(reach, i, count - 1 - i);
      let x = 0;
      let y = 0;
      let total = 0;
      for (let k = -span; k <= span; k += 1) {
        const weight = Math.exp(-(k * k) / (2 * sigma * sigma));
        x += even[i + k].x * weight;
        y += even[i + k].y * weight;
        total += weight;
      }
      return { x: x / total, y: y / total };
    });
    return measured(smoothed);
  }

  /** Lengths and gaps of a vehicle, in drawing units. */
  const SIZES = {
    train: { cars: 4, length: 82, gap: 6, width: 30, bogie: 26 },
    classic: { cars: 4, length: 66, gap: 10, width: 32, bogie: 20 },
    car: { cars: 1, length: 66, gap: 0, width: 34, bogie: 22 },
  };

  /** Which set of sizes and drawings a leg uses. */
  function kindOf(leg) {
    if (leg.mode !== 'train') return 'car';
    return leg.vehicle === 'classic' ? 'classic' : 'train';
  }

  /** The length of a whole vehicle, in drawing units. */
  function span(mode) {
    const size = SIZES[mode] || SIZES.car;
    return size.cars * size.length + (size.cars - 1) * size.gap;
  }

  /**
   * Where each car stands when the front of the vehicle is `head` along the path.
   * `unit` is map units per drawing unit. The first car is the leading one.
   */
  function layout(path, head, unit, mode) {
    const size = SIZES[mode] || SIZES.car;
    return Array.from({ length: size.cars }, (_, i) => {
      const centre = head - (i * (size.length + size.gap) + size.length / 2) * unit;
      const front = along(path, centre + size.bogie * unit);
      const rear = along(path, centre - size.bogie * unit);
      return {
        front,
        rear,
        x: (front.x + rear.x) / 2,
        y: (front.y + rear.y) / 2,
        angle: Math.atan2(front.y - rear.y, front.x - rear.x),
      };
    });
  }

  // ── drawing ────────────────────────────────────────────────────────────────

  function fillPoly(ctx, points, fill, line = 1.8) {
    ctx.beginPath();
    points.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    ctx.closePath();
    ctx.fillStyle = fill;
    ctx.fill();
    if (line) {
      ctx.strokeStyle = INK;
      ctx.lineWidth = line;
      ctx.lineJoin = 'round';
      ctx.stroke();
    }
  }

  /**
   * A solid with `outline` (local x forwards, y sideways) as its floor plan, turned
   * to `angle` and raised from `base` to `top`. Only the faces towards the viewer
   * are drawn, then the roof.
   */
  function solid(ctx, outline, angle, base, top, colors) {
    const cos = Math.cos(angle);
    const sin = Math.sin(angle);
    const plan = outline.map(([x, y]) => [x * cos - y * sin, x * sin + y * cos]);
    const faces = plan.map((a, i) => {
      const b = plan[(i + 1) % plan.length];
      return { a, b, local: [outline[i], outline[(i + 1) % outline.length]], ny: -(b[0] - a[0]), nx: b[1] - a[1] };
    });
    for (const face of faces.filter((f) => f.ny > 0.01).sort((p, q) => p.a[1] + p.b[1] - q.a[1] - q.b[1])) {
      const { a, b } = face;
      const at = (u, h) => [a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u - h];
      fillPoly(ctx, [at(0, base), at(1, base), at(1, top), at(0, top)], face.nx < 0 ? colors.lit : colors.shade, 0);
      if (colors.paint) colors.paint(ctx, at, face);
      ctx.strokeStyle = INK;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.moveTo(...at(0, base));
      ctx.lineTo(...at(1, base));
      ctx.stroke();
    }
    fillPoly(ctx, plan.map(([x, y]) => [x, y - top]), colors.roof);
    return (x, y, h = top) => [x * cos - y * sin, x * sin + y * cos - h];
  }

  /** A carriage floor plan. The leading car has a long rounded nose. */
  function carriage(length, width, nose) {
    const a = length / 2;
    const b = width / 2;
    const front = nose
      ? [[a - 30, -b], [a - 16, -b * 0.86], [a - 5, -b * 0.55], [a, -b * 0.18], [a, b * 0.18], [a - 5, b * 0.55], [a - 16, b * 0.86], [a - 30, b]]
      : [[a - 5, -b], [a, -b + 5], [a, b - 5], [a - 5, b]];
    return [[-a, -b + 5], [-a + 5, -b], ...front, [-a + 5, b], [-a, b - 5]];
  }

  const sideWindows = (length, every, from, to, low, high) => (ctx, at, face) => {
    const [p, q] = face.local;
    const span = Math.abs(q[0] - p[0]);
    if (span < length * 0.4) return;
    for (let x = -length / 2 + from; x + 7 <= length / 2 - to; x += every) {
      const u0 = (x - p[0]) / (q[0] - p[0]);
      const u1 = (x + 7 - p[0]) / (q[0] - p[0]);
      if (Math.min(u0, u1) < 0 || Math.max(u0, u1) > 1) continue;
      fillPoly(ctx, [at(u0, low), at(u1, low), at(u1, high), at(u0, high)], '#8FD0EA', 0.9);
    }
  };

  function trainCar(ctx, car, index) {
    const size = SIZES.train;
    const lead = index === 0;
    const plan = carriage(size.length, size.width, lead);
    const stripe = (ctxx, at) => fillPoly(ctxx, [at(0, 6), at(1, 6), at(1, 9.5), at(0, 9.5)], '#E4573D', 0);
    const windows = sideWindows(size.length, 12, 8, lead ? 30 : 8, 11, 17);
    const point = solid(ctx, plan, car.angle, 3, 21, {
      lit: '#F6F3EA',
      shade: '#D7D3C7',
      roof: '#FFFFFF',
      paint: (c, at, face) => {
        stripe(c, at);
        windows(c, at, face);
      },
    });
    const a = size.length / 2;
    const end = lead ? a - 32 : a - 7;
    fillPoly(ctx, [point(-a + 7, -5), point(end, -5), point(end, 5), point(-a + 7, 5)], '#C9CFD3', 1);
    fillPoly(ctx, [point(-a + 7, -10.5), point(end, -10.5), point(end, -8), point(-a + 7, -8)], '#E4573D', 0);
    fillPoly(ctx, [point(-a + 7, 8), point(end, 8), point(end, 10.5), point(-a + 7, 10.5)], '#E4573D', 0);
    // The windscreen wraps over the nose, so the front reads at every heading.
    if (lead) fillPoly(ctx, [point(a - 26, -10), point(a - 13, -7), point(a - 10, 0), point(a - 13, 7), point(a - 26, 10)], '#3F6C86', 1.4);
  }

  /** A toy engine with a boiler and chimney, and boxy carriages behind. */
  function classicCar(ctx, car, index) {
    const size = SIZES.classic;
    const a = size.length / 2;
    const b = size.width / 2;
    const plan = [[-a, -b + 3], [-a + 3, -b], [a - 3, -b], [a, -b + 3], [a, b - 3], [a - 3, b], [-a + 3, b], [-a, b - 3]];
    if (index === 0) {
      const point = solid(ctx, plan, car.angle, 3, 12, { lit: '#4B4A55', shade: '#393842', roof: '#5C5B68' });
      const boiler = [[-4, -10], [a - 8, -10], [a - 3, -5], [a - 3, 5], [a - 8, 10], [-4, 10]];
      solid(ctx, boiler, car.angle, 12, 25, { lit: '#2F8F6B', shade: '#23705A', roof: '#46AD86' });
      const cab = [[-a + 2, -b + 2], [-6, -b + 2], [-6, b - 2], [-a + 2, b - 2]];
      solid(ctx, cab, car.angle, 12, 34, { lit: '#E4573D', shade: '#BF432D', roof: '#F27A5E' });
      const [x, y] = point(a - 16, 0, 25);
      ctx.fillStyle = '#2E2D36';
      ctx.strokeStyle = INK;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.rect(x - 5, y - 15, 10, 15);
      ctx.fill();
      ctx.stroke();
      ctx.beginPath();
      ctx.ellipse(x, y - 15, 8, 4, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      return;
    }
    const colors = [['#F5A623', '#D9861A'], ['#3E8EDE', '#2C72BC'], ['#8E6BD1', '#7254B0']][(index - 1) % 3];
    const windows = sideWindows(size.length, 14, 8, 8, 12, 20);
    const point = solid(ctx, plan, car.angle, 3, 24, { lit: colors[0], shade: colors[1], roof: '#FFF8E7', paint: windows });
    fillPoly(ctx, [point(-a + 8, -6), point(a - 8, -6), point(a - 8, 6), point(-a + 8, 6)], '#E8DDC6', 1);
  }

  function roadCar(ctx, car) {
    const size = SIZES.car;
    const a = size.length / 2;
    const b = size.width / 2;
    const cos = Math.cos(car.angle);
    const sin = Math.sin(car.angle);
    const turned = (x, y, h = 0) => [x * cos - y * sin, x * sin + y * cos - h];
    const wheels = [[20, -b], [-20, -b], [20, b], [-20, b]].sort((p, q) => turned(...p)[1] - turned(...q)[1]);
    for (const [x, y] of wheels) {
      fillPoly(ctx, [turned(x - 8, y - 3, 5), turned(x + 8, y - 3, 5), turned(x + 8, y + 3, 5), turned(x - 8, y + 3, 5)], '#3A302A');
    }
    const plan = [[-a, -b + 6], [-a + 6, -b], [a - 10, -b], [a, -b + 9], [a, b - 9], [a - 10, b], [-a + 6, b], [-a, b - 6]];
    const point = solid(ctx, plan, car.angle, 5, 16, { lit: '#F5A623', shade: '#D9861A', roof: '#FFBD45' });
    fillPoly(ctx, [point(a - 4, -b + 7), point(a - 1, -b + 10), point(a - 1, -b + 14), point(a - 4, -b + 13)], '#FFF3C4', 1);
    fillPoly(ctx, [point(a - 4, b - 7), point(a - 1, b - 10), point(a - 1, b - 14), point(a - 4, b - 13)], '#FFF3C4', 1);
    const cabin = [[-22, -b + 4], [10, -b + 4], [16, -b + 9], [16, b - 9], [10, b - 4], [-22, b - 4]];
    const roof = solid(ctx, cabin, car.angle, 16, 28, { lit: '#A8DDF0', shade: '#84C3DB', roof: '#FFD27A' });
    fillPoly(ctx, [roof(-17, -7), roof(6, -7), roof(6, 7), roof(-17, 7)], '#C98A4B', 1.4);
  }

  /**
   * Draw a train or car. `cars` come from `layout`; `toScreen` maps a map point to
   * pixels and `scale` is pixels per drawing unit.
   */
  function draw(ctx, cars, mode, toScreen, scale, opacity) {
    const order = cars.map((car, index) => ({ car, index, at: toScreen(car) })).sort((p, q) => p.at.y - q.at.y);
    const size = SIZES[mode] || SIZES.car;
    ctx.save();
    ctx.globalAlpha = opacity;
    for (const { car, at } of order) {
      ctx.save();
      ctx.translate(at.x, at.y);
      ctx.scale(scale, scale);
      ctx.rotate(car.angle);
      ctx.fillStyle = 'rgba(50,40,30,0.22)';
      ctx.beginPath();
      ctx.roundRect(-size.length / 2 + 2, -size.width / 2 + 5, size.length, size.width, 12);
      ctx.fill();
      ctx.restore();
    }
    for (const { car, index, at } of order) {
      ctx.save();
      ctx.translate(at.x, at.y);
      ctx.scale(scale, scale);
      if (mode === 'train') trainCar(ctx, car, index);
      else if (mode === 'classic') classicCar(ctx, car, index);
      else roadCar(ctx, car);
      ctx.restore();
    }
    ctx.restore();
  }

  // ── planes and ships ───────────────────────────────────────────────────────

  /** Which way the line runs at `distance`, judged over `reach` to either side. */
  function headingAt(path, distance, reach) {
    const ahead = along(path, Math.min(path.total, distance + reach));
    const back = along(path, Math.max(0, distance - reach));
    return Math.atan2(ahead.y - back.y, ahead.x - back.x);
  }

  function hull(ctx, fill, start, curves) {
    ctx.beginPath();
    ctx.moveTo(...start);
    for (const c of curves) ctx.quadraticCurveTo(...c);
    ctx.closePath();
    ctx.fillStyle = fill;
    ctx.fill();
    ctx.stroke();
  }

  /** Seen from above, nose along +x, centred on (0, 0), so it can be turned to any heading. */
  function drawCraft(ctx, kind) {
    ctx.strokeStyle = INK;
    ctx.lineWidth = 3;
    ctx.lineJoin = 'round';
    if (kind === 'plane') {
      fillPoly(ctx, [[14, -8], [-16, -58], [-30, -58], [-14, -8]], '#3E8EDE', 3);
      fillPoly(ctx, [[14, 8], [-16, 58], [-30, 58], [-14, 8]], '#2C72BC', 3);
      for (const y of [-28, 20]) fillPoly(ctx, [[-10, y], [10, y], [10, y + 8], [-10, y + 8]], '#F5A623', 2.4);
      fillPoly(ctx, [[-40, -6], [-56, -26], [-64, -26], [-56, -4]], '#3E8EDE', 3);
      fillPoly(ctx, [[-40, 6], [-56, 26], [-64, 26], [-56, 4]], '#2C72BC', 3);
      hull(ctx, '#FFFFFF', [-62, 0], [[-52, -11, -10, -11], [46, -12, 62, 0], [46, 12, -10, 11], [-52, 11, -62, 0]]);
      fillPoly(ctx, [[42, -6], [50, -3], [50, 3], [42, 6]], '#3F6C86', 1.6);
      fillPoly(ctx, [[-62, 0], [-44, -2.5], [-34, 0], [-44, 2.5]], '#E4573D', 0);
      return;
    }
    if (kind === 'boat') {
      hull(ctx, '#F2664B', [-60, -16], [[10, -26, 68, 0], [10, 26, -60, 16], [-68, 0, -60, -16]]);
      hull(ctx, '#FFF8E7', [-50, -10], [[10, -18, 48, 0], [10, 18, -50, 10], [-55, 0, -50, -10]]);
      fillPoly(ctx, [[-30, -9], [14, -9], [24, 0], [14, 9], [-30, 9]], '#FFFFFF', 2.4);
      fillPoly(ctx, [[-22, -5], [-8, -5], [-8, 5], [-22, 5]], '#FFD27A', 2);
      return;
    }
    // A cruise liner: long dark hull, white decks, lifeboats, pool, bridge and funnel.
    hull(ctx, '#2F5D8A', [-76, -19], [[-20, -23, 40, -21], [72, -17, 86, 0], [72, 17, 40, 21], [-20, 23, -76, 19], [-84, 0, -76, -19]]);
    hull(ctx, '#FFF8E7', [-70, -15], [[10, -18, 42, -16], [66, -11, 74, 0], [66, 11, 42, 16], [10, 18, -70, 15], [-75, 0, -70, -15]]);
    for (const side of [-1, 1]) {
      for (let x = -46; x <= 22; x += 17) fillPoly(ctx, [[x, side * 13], [x + 11, side * 13], [x + 9, side * 19], [x + 2, side * 19]], '#F5A623', 1.6);
    }
    fillPoly(ctx, [[-58, -11], [38, -11], [54, -5], [54, 5], [38, 11], [-58, 11]], '#FFFFFF', 2.4);
    // The bridge's windows wrap round the front.
    fillPoly(ctx, [[37, -9], [50, -4], [50, 4], [37, 9], [40, 0]], '#3F6C86', 1.4);
    // The pool and its deck.
    fillPoly(ctx, [[2, -7], [28, -7], [28, 7], [2, 7]], '#E8C590', 1.4);
    fillPoly(ctx, [[7, -4], [23, -4], [23, 4], [7, 4]], '#5CCBEA', 1.4);
    // The funnel, with a band.
    fillPoly(ctx, [[-36, -8], [-14, -6], [-14, 6], [-36, 8]], '#E4573D', 2);
    fillPoly(ctx, [[-28, -7.3], [-22, -6.8], [-22, 6.8], [-28, 7.3]], '#FFFFFF', 0);
    fillPoly(ctx, [[-34, -4], [-30, -4], [-30, 4], [-34, 4]], '#3A302A', 0);
    for (let x = -54; x <= -42; x += 6) fillPoly(ctx, [[x, -6], [x + 3, -6], [x + 3, 6], [x, 6]], '#8FD0EA', 0);
  }

  /**
   * The wake a ship leaves, following the line it has sailed. `trail(px)` gives the
   * screen point that far behind the ship's middle; `length` is how much there is.
   */
  function drawWake(ctx, trail, length, size, t, alpha) {
    const stern = 70 * size;
    if (length < stern + 24) return;
    const points = [];
    for (let back = stern; back <= length; back += 12) points.push({ back, ...trail(back) });
    const span = points[points.length - 1].back - stern || 1;
    const far = (p) => (p.back - stern) / span;
    ctx.save();
    ctx.lineCap = 'round';
    ctx.strokeStyle = '#FFFFFF';
    ctx.fillStyle = '#FFFFFF';
    // Two waves spreading from the stern.
    for (const side of [-1, 1]) {
      for (let i = 1; i < points.length; i += 1) {
        const [a, b] = [points[i - 1], points[i]];
        const reach = Math.hypot(b.x - a.x, b.y - a.y) || 1;
        const edge = (p) => {
          const wide = (12 + far(p) * 40) * size + Math.sin(p.back / 14 - t * 7) * 2.5;
          return [p.x - ((b.y - a.y) / reach) * wide * side, p.y + ((b.x - a.x) / reach) * wide * side];
        };
        ctx.globalAlpha = alpha * (1 - far(b)) * 0.9;
        ctx.lineWidth = 6 - far(b) * 3;
        ctx.beginPath();
        ctx.moveTo(...edge(a));
        ctx.lineTo(...edge(b));
        ctx.stroke();
      }
    }
    // Churned foam straight behind.
    for (const p of points.slice(0, 14)) {
      ctx.globalAlpha = alpha * (1 - far(p)) * 0.6;
      ctx.beginPath();
      ctx.arc(p.x + Math.sin(p.back + t * 9) * 5 * size, p.y + Math.cos(p.back * 1.7 + t * 8) * 5 * size, (9 - far(p) * 5) * size, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
  }

  // ── the line itself ────────────────────────────────────────────────────────

  function stroke(ctx, points, color, width, dash = []) {
    ctx.beginPath();
    points.forEach((p, i) => (i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y)));
    ctx.setLineDash(dash);
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.stroke();
    ctx.setLineDash([]);
  }

  function offset(points, by) {
    return points.map((p, i) => {
      const a = points[Math.max(0, i - 1)];
      const b = points[Math.min(points.length - 1, i + 1)];
      const length = Math.hypot(b.x - a.x, b.y - a.y) || 1;
      return { x: p.x - ((b.y - a.y) / length) * by, y: p.y + ((b.x - a.x) / length) * by };
    });
  }

  /** Rail or road over screen points: pale where still to be travelled, coloured behind. */
  function drawLine(ctx, mode, points, travelled, color, unit = 1) {
    // Dashes and sleepers scale with the zoom, so each stays on the same ground as the camera moves.
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    if (mode === 'train') {
      stroke(ctx, points, 'rgba(120,96,74,0.35)', 22);
      ctx.lineCap = 'butt';
      stroke(ctx, points, '#8A6A50', 18, [4 * unit, 9 * unit]);
      ctx.lineCap = 'round';
      if (travelled.length > 1) stroke(ctx, travelled, `${color}99`, 24);
      for (const side of [-5.5, 5.5]) stroke(ctx, offset(points, side), INK, 2.6);
    } else {
      stroke(ctx, points, 'rgba(78,59,44,0.75)', 20);
      stroke(ctx, points, '#F3E7CC', 15);
      if (travelled.length > 1) stroke(ctx, travelled, color, 15);
      ctx.lineCap = 'butt';
      stroke(ctx, points, '#FFFFFF', 2.4, [13 * unit, 12 * unit]);
    }
  }

  window.TravelMapCartoonVehicles = { headingAt, drawCraft, drawWake, SIZES, measured, along, smoothPath, kindOf, span, layout, draw, drawLine };
})();
