/* Cartoon map: an illustrated Canvas2D map with its own camera.
 *
 * The page fetches nothing outside the project. Water, borders and town names are
 * real (`route.cartoon.geo`, see cartoon-geo.js). Trees, houses and clouds are
 * decoration placed by a fixed hash, so the same route draws the same picture.
 */
(function () {
  'use strict';

  const INK = '#5B4636';
  const CREAM = '#FFF8E7';
  const CORAL = '#F2664B';
  // Longer trips than this show the sea and rough continents. Shorter ones are drawn on
  // land everywhere, because the outlines are too crude to say which side of a coast a stop is on.
  const WORLD_SPAN_KM = 1500;
  const PROVINCE_SPAN_KM = 1200;
  const DROP_SEC = 0.75;

  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const lerp = (a, b, u) => a + (b - a) * u;
  const smooth = (u) => {
    const x = clamp(u, 0, 1);
    return x * x * (3 - 2 * x);
  };
  const outBack = (u) => {
    const x = clamp(u, 0, 1) - 1;
    return 1 + 2.4 * x * x * x + 1.4 * x * x;
  };
  function outBounce(u) {
    let x = clamp(u, 0, 1);
    if (x < 1 / 2.75) return 7.5625 * x * x;
    if (x < 2 / 2.75) return 7.5625 * (x -= 1.5 / 2.75) * x + 0.75;
    if (x < 2.5 / 2.75) return 7.5625 * (x -= 2.25 / 2.75) * x + 0.9375;
    return 7.5625 * (x -= 2.625 / 2.75) * x + 0.984375;
  }
  function hash(a, b, c) {
    let h = Math.imul(a | 0, 374761393) ^ Math.imul(b | 0, 668265263) ^ Math.imul(c | 0, 2147483647);
    h = Math.imul(h ^ (h >>> 13), 1274126177);
    return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
  }

  // ── drawings ───────────────────────────────────────────────────────────────

  function pen(ctx, width = 4) {
    ctx.strokeStyle = INK;
    ctx.lineWidth = width;
    ctx.lineJoin = 'round';
    ctx.lineCap = 'round';
  }
  function shape(ctx, fill, points, close = true) {
    ctx.beginPath();
    points.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    if (close) ctx.closePath();
    if (fill) {
      ctx.fillStyle = fill;
      ctx.fill();
    }
    ctx.stroke();
  }
  function box(ctx, fill, x, y, w, h, r = 4, line = true) {
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, r);
    ctx.fillStyle = fill;
    ctx.fill();
    if (line) ctx.stroke();
  }
  function disc(ctx, fill, x, y, rx, ry = rx, line = true) {
    ctx.beginPath();
    ctx.ellipse(x, y, rx, ry, 0, 0, Math.PI * 2);
    ctx.fillStyle = fill;
    ctx.fill();
    if (line) ctx.stroke();
  }
  function curve(ctx, x0, y0, cx, cy, x1, y1) {
    ctx.beginPath();
    ctx.moveTo(x0, y0);
    ctx.quadraticCurveTo(cx, cy, x1, y1);
    ctx.stroke();
  }
  function windows(ctx, x, y, cols, rows, dx, dy, w = 8, h = 10, fill = '#FFE9A8') {
    ctx.fillStyle = fill;
    for (let r = 0; r < rows; r += 1) {
      for (let c = 0; c < cols; c += 1) ctx.fillRect(x + c * dx, y + r * dy, w, h);
    }
  }
  function eaves(ctx, fill, y, half, rise) {
    ctx.beginPath();
    ctx.moveTo(-half - 12, y - 6);
    ctx.quadraticCurveTo(-half + 6, y, -half * 0.55, y - rise);
    ctx.lineTo(half * 0.55, y - rise);
    ctx.quadraticCurveTo(half - 6, y, half + 12, y - 6);
    ctx.quadraticCurveTo(half, y + 7, half - 4, y + 6);
    ctx.lineTo(-half + 4, y + 6);
    ctx.quadraticCurveTo(-half, y + 7, -half - 12, y - 6);
    ctx.fillStyle = fill;
    ctx.fill();
    ctx.stroke();
  }

  /** Each landmark stands on (0, 0) and is about 150 units tall. */
  const LANDMARKS = {
    city(ctx) {
      box(ctx, '#8FC1E3', -66, -92, 38, 92);
      box(ctx, '#F7B267', -26, -140, 44, 140);
      box(ctx, '#F27F6B', 20, -108, 40, 108);
      windows(ctx, -58, -80, 2, 5, 14, 16);
      windows(ctx, -17, -126, 2, 7, 16, 17);
      windows(ctx, 28, -95, 2, 5, 14, 18);
      shape(ctx, null, [[-4, -140], [-4, -160]], false);
    },
    house(ctx) {
      box(ctx, '#FFE3B3', -48, -66, 96, 66);
      shape(ctx, '#E8674F', [[-62, -62], [0, -120], [62, -62]]);
      box(ctx, '#8A5A3C', -12, -40, 26, 40);
      box(ctx, '#A8DDF0', 22, -48, 18, 18);
      box(ctx, '#A8DDF0', -40, -48, 18, 18);
    },
    gate(ctx) {
      box(ctx, '#D8503F', -62, -104, 14, 104);
      box(ctx, '#D8503F', -22, -112, 12, 112);
      box(ctx, '#D8503F', 10, -112, 12, 112);
      box(ctx, '#D8503F', 48, -104, 14, 104);
      box(ctx, '#F7C65B', -24, -110, 48, 22);
      eaves(ctx, '#3F9C8C', -104, 74, 16);
      eaves(ctx, '#3F9C8C', -128, 40, 18);
      disc(ctx, '#F2553D', -36, -76, 9, 11);
      disc(ctx, '#F2553D', 36, -76, 9, 11);
    },
    pagoda(ctx) {
      box(ctx, '#F4D9A6', -40, -40, 80, 40);
      box(ctx, '#8A5A3C', -11, -28, 22, 28);
      eaves(ctx, '#C9493B', -40, 52, 14);
      box(ctx, '#F4D9A6', -30, -80, 60, 26);
      eaves(ctx, '#C9493B', -80, 42, 14);
      box(ctx, '#F4D9A6', -20, -118, 40, 24);
      eaves(ctx, '#C9493B', -118, 32, 20);
      shape(ctx, null, [[0, -138], [0, -156]], false);
      disc(ctx, '#F7C65B', 0, -158, 5);
    },
    museum(ctx) {
      box(ctx, '#EADFC8', -66, -14, 132, 14);
      for (const x of [-52, -24, 4, 32]) box(ctx, '#FFF8E7', x, -74, 18, 60, 3);
      box(ctx, '#EADFC8', -64, -88, 128, 16);
      shape(ctx, '#F7C65B', [[-70, -88], [0, -130], [70, -88]]);
      disc(ctx, '#FFF8E7', 0, -102, 9);
    },
    tower(ctx) {
      shape(ctx, '#F27F6B', [[-30, 0], [-8, -112], [8, -112], [30, 0], [14, 0], [0, -46], [-14, 0]]);
      box(ctx, '#FFF8E7', -22, -122, 44, 14);
      shape(ctx, '#F27F6B', [[-8, -122], [0, -164], [8, -122]]);
      shape(ctx, null, [[-17, -58], [17, -58]], false);
    },
    bridge(ctx) {
      box(ctx, '#7FCBE0', -76, -18, 152, 18, 8);
      box(ctx, '#F27F6B', -44, -116, 12, 104);
      box(ctx, '#F27F6B', 32, -116, 12, 104);
      curve(ctx, -78, -48, -46, -100, -38, -112);
      curve(ctx, -38, -112, 0, -20, 38, -112);
      curve(ctx, 38, -112, 46, -100, 78, -48);
      box(ctx, '#FFF8E7', -80, -50, 160, 11);
    },
    station(ctx) {
      box(ctx, '#FFE3B3', -70, -62, 140, 62);
      ctx.beginPath();
      ctx.moveTo(-80, -60);
      ctx.quadraticCurveTo(0, -140, 80, -60);
      ctx.closePath();
      ctx.fillStyle = '#5BA8D6';
      ctx.fill();
      ctx.stroke();
      disc(ctx, CREAM, 0, -82, 15);
      shape(ctx, null, [[0, -91], [0, -82], [7, -78]], false);
      for (const x of [-54, -14, 26]) box(ctx, '#A8DDF0', x, -46, 28, 46, 10);
    },
    airport(ctx) {
      box(ctx, '#DCEBF2', -70, -44, 100, 44);
      windows(ctx, -60, -32, 5, 1, 18, 0, 11, 16, '#7FCBE0');
      box(ctx, '#FFF8E7', 40, -96, 18, 96);
      shape(ctx, '#5BA8D6', [[28, -122], [70, -122], [62, -94], [36, -94]]);
    },
    food(ctx) {
      curve(ctx, -22, -78, -36, -96, -22, -112);
      curve(ctx, 2, -82, -12, -102, 2, -122);
      curve(ctx, 26, -78, 12, -96, 26, -112);
      disc(ctx, '#E8573F', 0, -62, 60, 15);
      disc(ctx, '#FFD27A', -20, -64, 11, 6);
      disc(ctx, '#7FB85A', 18, -62, 10, 5);
      ctx.beginPath();
      ctx.moveTo(-60, -60);
      ctx.quadraticCurveTo(-52, -2, 0, -2);
      ctx.quadraticCurveTo(52, -2, 60, -60);
      ctx.quadraticCurveTo(0, -36, -60, -60);
      ctx.fillStyle = CREAM;
      ctx.fill();
      ctx.stroke();
      shape(ctx, null, [[34, -70], [78, -124]], false);
      shape(ctx, null, [[44, -66], [88, -114]], false);
    },
    tea(ctx) {
      curve(ctx, -10, -84, -22, -100, -10, -116);
      curve(ctx, 12, -84, 0, -100, 12, -116);
      ctx.beginPath();
      ctx.ellipse(48, -48, 18, 15, 0, 0, Math.PI * 2);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(-46, -76);
      ctx.lineTo(46, -76);
      ctx.quadraticCurveTo(44, -14, 0, -12);
      ctx.quadraticCurveTo(-44, -14, -46, -76);
      ctx.fillStyle = '#8CCFB7';
      ctx.fill();
      ctx.stroke();
      disc(ctx, '#C98A4B', 0, -76, 46, 9);
      disc(ctx, CREAM, 0, -7, 58, 8);
    },
    shopping(ctx) {
      ctx.beginPath();
      ctx.arc(0, -88, 20, Math.PI, 0);
      ctx.stroke();
      shape(ctx, '#F27F9B', [[-42, -88], [42, -88], [52, 0], [-52, 0]]);
      disc(ctx, INK, -14, -52, 4, 5, false);
      disc(ctx, INK, 14, -52, 4, 5, false);
      curve(ctx, -14, -36, 0, -22, 14, -36);
    },
    panda(ctx) {
      disc(ctx, '#3A332E', -38, -106, 19);
      disc(ctx, '#3A332E', 38, -106, 19);
      disc(ctx, '#FFFFFF', 0, -62, 60, 55);
      ctx.save();
      ctx.translate(-24, -66);
      ctx.rotate(0.45);
      disc(ctx, '#3A332E', 0, 0, 13, 18, false);
      ctx.restore();
      ctx.save();
      ctx.translate(24, -66);
      ctx.rotate(-0.45);
      disc(ctx, '#3A332E', 0, 0, 13, 18, false);
      ctx.restore();
      disc(ctx, '#FFFFFF', -21, -68, 4.5, 4.5, false);
      disc(ctx, '#FFFFFF', 21, -68, 4.5, 4.5, false);
      disc(ctx, '#3A332E', 0, -47, 8, 5.5, false);
      curve(ctx, -11, -36, -5, -29, 0, -38);
      curve(ctx, 0, -38, 5, -29, 11, -36);
      disc(ctx, 'rgba(242,127,107,0.45)', -40, -42, 9, 6, false);
      disc(ctx, 'rgba(242,127,107,0.45)', 40, -42, 9, 6, false);
      ctx.save();
      ctx.lineWidth = 9;
      ctx.strokeStyle = '#7FB85A';
      curve(ctx, 58, 0, 70, -46, 64, -96);
      ctx.restore();
      shape(ctx, '#7FB85A', [[65, -84], [92, -100], [80, -78]]);
      shape(ctx, '#7FB85A', [[66, -58], [96, -62], [78, -46]]);
    },
    mountain(ctx) {
      shape(ctx, '#8FB6A0', [[-86, 0], [-32, -92], [10, 0]]);
      shape(ctx, '#6E9C88', [[-40, 0], [24, -136], [88, 0]]);
      shape(ctx, '#FFFFFF', [[24, -136], [4, -94], [16, -102], [26, -90], [36, -102], [44, -94]]);
    },
    beach(ctx) {
      disc(ctx, '#F7DDA0', 0, -8, 78, 14);
      ctx.save();
      ctx.lineWidth = 11;
      ctx.strokeStyle = '#A8764C';
      curve(ctx, -28, -10, -34, -70, -12, -108);
      ctx.restore();
      for (const [x, y] of [[-66, -96], [-50, -132], [14, -138], [42, -104]]) {
        ctx.beginPath();
        ctx.moveTo(-12, -110);
        ctx.quadraticCurveTo((x - 12) / 2, y - 18, x, y);
        ctx.quadraticCurveTo((x - 12) / 2 + 4, y + 8, -12, -110);
        ctx.fillStyle = '#6DB56B';
        ctx.fill();
        ctx.stroke();
      }
      shape(ctx, null, [[40, -8], [48, -66]], false);
      ctx.beginPath();
      ctx.moveTo(14, -58);
      ctx.quadraticCurveTo(46, -100, 82, -52);
      ctx.closePath();
      ctx.fillStyle = CORAL;
      ctx.fill();
      ctx.stroke();
    },
    park(ctx) {
      box(ctx, '#A8764C', -40, -46, 12, 46);
      disc(ctx, '#7DBE6C', -34, -78, 36, 38);
      box(ctx, '#A8764C', 26, -36, 10, 36);
      disc(ctx, '#9BCB6B', 31, -62, 28, 30);
      disc(ctx, '#F27F6B', -46, -84, 5, 5, false);
      disc(ctx, '#F27F6B', -24, -68, 5, 5, false);
      disc(ctx, '#F7C65B', 26, -66, 5, 5, false);
    },
    lights(ctx) {
      const glow = ['#7BD3A8', '#8AB4F8', '#F29BC1'];
      [[-46, 96], [0, 138], [46, 110]].forEach(([x, h], i) => {
        disc(ctx, `${glow[i]}66`, x, -h, 34, 34, false);
        shape(ctx, glow[i], [[x - 14, 0], [x - 9, -h + 14], [x - 20, -h], [x + 20, -h], [x + 9, -h + 14], [x + 14, 0]]);
        disc(ctx, '#FFF3C4', x, -h, 20, 7);
      });
    },
  };

  // ── the map ────────────────────────────────────────────────────────────────

  function create(container, route, { landmasses = [] } = {}) {
    const Vehicles = window.TravelMapCartoonVehicles;
    const Scenery = window.TravelMapCartoonScenery;
    const Geo = window.TravelMapCartoonGeo;
    const Weather = window.TravelMapCartoonWeather;
    const style = window.TravelMapCartoonStyles.get(route.cartoon?.artStyle);
    const Theme = window.TravelMapCartoonTheme;
    const theme = Theme.resolve(style.name, route.cartoon?.theme, style.colour);
    const FONT = theme.fonts.label;
    const colors = theme.colors;
    if (route.hudTheme === 'cartoon' && container.closest) Theme.dress(container.closest('.stage'), theme);
    let sky = null;
    let drawings = null;
    const canvas = document.createElement('canvas');
    canvas.className = 'offline-map-canvas';
    canvas.style.width = '100%';
    canvas.style.height = '100%';
    container.innerHTML = '';
    container.appendChild(canvas);
    const ctx = canvas.getContext('2d');
    style.apply(ctx);
    const w = route.viewportWidth || 1920;
    const h = route.viewportHeight || 1080;
    const tall = h > w;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = w * dpr;
    canvas.height = h * dpr;

    // A flat local projection in km. Longitudes are unwrapped around the first stop.
    const stops = route.stops || [];
    const legs = route.legs || [];
    const lng0 = stops[0].lng;
    const near = (lng) => lng0 + ((((lng - lng0) % 360) + 540) % 360) - 180;
    const lats = legs.flatMap((l) => l.points.map((p) => p.lat)).concat(stops.map((s) => s.lat));
    const lat0 = (Math.min(...lats) + Math.max(...lats)) / 2;
    const squeeze = Math.max(0.2, Math.cos((lat0 * Math.PI) / 180));
    const toKm = (lat, lng) => ({ x: (near(lng) - lng0) * 111.32 * squeeze, y: (lat0 - lat) * 110.57 });
    const at = new Map(stops.map((s) => [s.id, toKm(s.lat, s.lng)]));

    const paths = legs.map((leg) => {
      let points = leg.points.map((p) => toKm(p.lat, p.lng));
      points[0] = { ...at.get(leg.fromId) };
      points[points.length - 1] = { ...at.get(leg.toId) };
      const a = points[0];
      const b = points[points.length - 1];
      const span = Math.max(1e-6, Math.hypot(b.x - a.x, b.y - a.y));
      if (leg.mode === 'plane') {
        points = points.map((p, i) => ({ x: p.x, y: p.y - Math.sin((Math.PI * i) / (points.length - 1)) * span * 0.16 }));
      }
      const lengths = [0];
      for (let i = 1; i < points.length; i += 1) {
        lengths.push(lengths[i - 1] + Math.hypot(points[i].x - points[i - 1].x, points[i].y - points[i - 1].y));
      }
      return { points, lengths, total: Math.max(1e-6, lengths[lengths.length - 1]) };
    });
    const along = (path, distance) => Vehicles.along(path, clamp(distance, 0, path.total));

    // ── camera: near the start, the whole leg, near the end ──
    const room = tall ? { x: 0.62, y: 0.4 } : { x: 0.6, y: 0.42 };
    function fit(points, leastKm = 1e-3) {
      const xs = points.map((p) => p.x);
      const ys = points.map((p) => p.y);
      const x = (Math.min(...xs) + Math.max(...xs)) / 2;
      const y = (Math.min(...ys) + Math.max(...ys)) / 2;
      const scale = Math.min(
        (w * room.x) / Math.max(leastKm, Math.max(...xs) - Math.min(...xs)),
        (h * room.y) / Math.max(leastKm, Math.max(...ys) - Math.min(...ys))
      );
      return { x, y: y - (h * 0.03) / scale, scale };
    }
    const legViews = paths.map((p) => fit(p.points));
    const ground = (leg) => leg.mode === 'train' || leg.mode === 'car';
    // One drawing unit of each leg's vehicle, in map units. The line is smoothed to suit it.
    const units = legViews.map((view) => (tall ? 1.05 : 0.88) / view.scale);
    legs.forEach((leg, i) => {
      if (ground(leg)) paths[i] = Vehicles.smoothPath(paths[i].points, Vehicles.SIZES[Vehicles.kindOf(leg)].length * units[i]);
    });
    // A trip without legs is a pin scene: its stops only. One stop still needs some country around it.
    const pins = !legs.length;
    const whole = pins ? fit([...at.values()], 6) : fit(paths.flatMap((p) => p.points));
    const spanKm = Math.min(w / whole.scale, 40000);
    const world = Math.max((w * room.x) / whole.scale, (h * room.y) / whole.scale) > WORLD_SPAN_KM;
    function closeTo(stopId, view) {
      const p = at.get(stopId);
      const scale = view.scale * 1.55;
      // Lean towards the stop but keep some of the leg in the picture.
      return { x: lerp(p.x, view.x, 0.3), y: lerp(p.y, view.y, 0.3) - (h * 0.04) / scale, scale };
    }
    function blend(a, b, u) {
      const e = smooth(u);
      const scale = Math.exp(lerp(Math.log(a.scale), Math.log(b.scale), e));
      return { x: lerp(a.x, b.x, e), y: lerp(a.y, b.y, e), scale };
    }
    function cameraAt(t) {
      const segments = route.segments || [];
      const seg = segments.find((s) => t <= s.end + 1e-6) || segments[segments.length - 1];
      if (pins) return blend({ ...whole, scale: whole.scale * 0.6 }, whole, (t - seg.start) / Math.max(0.001, seg.duration * 0.7));
      if (seg.type === 'intro') return closeTo(legs[0].fromId, legViews[0]);
      if (seg.type === 'transition') {
        const a = legs[seg.fromLegIndex];
        const b = legs[seg.toLegIndex];
        return blend(closeTo(a.toId, legViews[seg.fromLegIndex]), closeTo(b.fromId, legViews[seg.toLegIndex]),
          (t - seg.start) / Math.max(0.001, seg.duration));
      }
      const last = legs.length - 1;
      if (seg.type === 'outro') {
        const from = closeTo(legs[last].toId, legViews[last]);
        if (legs.length < 2) return from;
        return blend(from, whole, (t - seg.start - 0.9) / Math.max(0.4, seg.duration - 1.6));
      }
      const leg = legs[seg.legIndex];
      const u = (t - seg.start) / Math.max(0.001, seg.duration);
      const view = legViews[seg.legIndex];
      if (u < 0.5) return blend(closeTo(leg.fromId, view), view, u / 0.38);
      return blend(view, closeTo(leg.toId, view), (u - 0.62) / 0.38);
    }

    // ── when each stop appears, and when its picture pops up ──
    const events = new Map();
    legs.forEach((leg, i) => {
      if (!events.has(leg.fromId)) events.set(leg.fromId, { drop: i ? leg.startTime : 0.1, pop: (i ? leg.startTime : 0.1) + 0.45 });
      if (!events.has(leg.toId)) {
        events.set(leg.toId, { drop: leg.startTime + leg.durationSec * 0.16, pop: leg.endTime - Math.min(0.25, leg.durationSec * 0.1) });
      }
    });
    if (pins) stops.forEach((stop) => events.set(stop.id, { drop: stop.appearAt || 0.1, pop: (stop.appearAt || 0.1) + 0.45 }));
    // A picture stands on the side of its stop that faces away from the route.
    // Its name goes above the pin when the route leaves or arrives from below.
    const sides = new Map();
    const above = new Set();
    // Only pin scenes put a name beside its pin, on the side away from the picture.
    const beside = new Set();
    stops.forEach((stop) => {
      const p = at.get(stop.id);
      let pull = 0;
      let sink = 0;
      legs.forEach((leg, i) => {
        const start = along(paths[i], paths[i].total * 0.25);
        const end = along(paths[i], paths[i].total * 0.75);
        if (leg.fromId === stop.id) {
          pull += start.x - p.x;
          sink = Math.max(sink, start.y - p.y - Math.abs(start.x - p.x));
        }
        if (leg.toId === stop.id) {
          pull += end.x - p.x;
          sink = Math.max(sink, end.y - p.y - Math.abs(end.x - p.x));
        }
      });
      sides.set(stop.id, pull > 0 ? -1 : 1);
      if (sink > 0) above.add(stop.id);
    });
    if (pins) {
      // Pins close together: choose for each the name and picture places that cover the least of the others.
      // Boxes are [left, top, right, bottom] in the final view, and the name's width is an estimate.
      const big = tall ? 42 : 38;
      const boxes = (stop, side, where) => {
        const x = at.get(stop.id).x * whole.scale;
        const y = at.get(stop.id).y * whole.scale;
        const name = String(stop.name || stop.localName || '');
        const two = route.bilingual && stop.localName && stop.localName !== name;
        const half = ([...name].reduce((sum, c) => sum + (c > '\u2e7f' ? 1 : 0.58), 0) * big + 46) / 2;
        const high = two ? big * 2.25 : big * 1.6;
        const top = where === 'above' ? y - 134 - high : where === 'beside' ? y - 74 - high / 2 : y + 24;
        const mid = where === 'beside' ? x - side * (half + 52) : x;
        const found = [[x - 44, y - 122, x + 44, y + 8], [mid - half, top, mid + half, top + high]];
        if (stop.landmark) found.push([x + side * 138 - 82, y - 110, x + side * 138 + 82, y + 14]);
        return found;
      };
      const shared = (a, b) => Math.max(0, Math.min(a[2], b[2]) - Math.max(a[0], b[0])) * Math.max(0, Math.min(a[3], b[3]) - Math.max(a[1], b[1]));
      const choices = ['below', 'above', 'beside'].flatMap((place) => [[1, place], [-1, place]]);
      const spots = stops.map((stop) => choices.map(([side, place]) => boxes(stop, side, place)));
      const clash = (mine, theirs) => mine.reduce((sum, one) => sum + theirs.reduce((all, two) => all + shared(one, two), 0), 0);
      let best = { cost: Infinity, picks: stops.map(() => 0) };
      let looked = 0;
      // Try the cheapest place first and give up on a branch once it covers more than the best so far.
      // The limit keeps a map with many pins quick; the first full answer is already a sensible one.
      const place = (index, picks, cost) => {
        looked += 1;
        if (cost >= best.cost || looked > 20000) return;
        if (index === stops.length) {
          best = { cost, picks: [...picks] };
          return;
        }
        choices
          .map((_, pick) => ({ pick, cost: cost + picks.reduce((sum, other, n) => sum + clash(spots[index][pick], spots[n][other]), 0) }))
          .sort((one, two) => one.cost - two.cost || one.pick - two.pick)
          .forEach((next) => place(index + 1, [...picks, next.pick], next.cost));
      };
      place(0, [], 0);
      stops.forEach((stop, i) => {
        const [side, where] = choices[best.picks[i]];
        sides.set(stop.id, side);
        above.delete(stop.id);
        if (where === 'above') above.add(stop.id);
        if (where === 'beside') beside.add(stop.id);
      });
    }

    const map = Geo.prepare(route.cartoon && route.cartoon.geo, toKm);
    if (map && spanKm > PROVINCE_SPAN_KM) map.borders = map.borders.filter((b) => b.kind === 'country');
    // Without geography, rivers typed into trip.json are all the water there is.
    const typed = map ? [] : ((route.cartoon && route.cartoon.rivers) || []).map((r) => r.points.map(([lat, lng]) => toKm(lat, lng)));
    // Unwrap each outline as a whole and repeat it once each way, so one that crosses the
    // date line keeps its shape.
    const land = [];
    if (world && !(map && map.land.length)) {
      for (const ring of landmasses) {
        let lng = ring[0][0];
        const outline = ring.map(([next, lat]) => {
          lng += ((((next - lng) % 360) + 540) % 360) - 180;
          return { x: (lng - lng0) * 111.32 * squeeze, y: (lat0 - lat) * 110.57 };
        });
        for (const turn of [-1, 0, 1]) land.push(outline.map((q) => ({ x: q.x + turn * 360 * 111.32 * squeeze, y: q.y })));
      }
    }
    function onLand(x, y) {
      if (!land.length) return true;
      return land.some((ring) => {
        let inside = false;
        for (let i = 0, j = ring.length - 1; i < ring.length; j = i, i += 1) {
          const a = ring[i];
          const b = ring[j];
          if (a.y > y !== b.y > y && x < ((b.x - a.x) * (y - a.y)) / (b.y - a.y) + a.x) inside = !inside;
        }
        return inside;
      });
    }

    let cam = legViews[0] || whole;
    const sx = (p) => w / 2 + (p.x - cam.x) * cam.scale;
    const sy = (p) => h / 2 + (p.y - cam.y) * cam.scale;

    function trace(points) {
      ctx.beginPath();
      points.forEach((p, i) => (i ? ctx.lineTo(sx(p), sy(p)) : ctx.moveTo(sx(p), sy(p))));
    }
    function traceSmooth(points) {
      ctx.beginPath();
      ctx.moveTo(sx(points[0]), sy(points[0]));
      for (let i = 1; i < points.length - 1; i += 1) {
        const p = points[i];
        const q = points[i + 1];
        ctx.quadraticCurveTo(sx(p), sy(p), (sx(p) + sx(q)) / 2, (sy(p) + sy(q)) / 2);
      }
      const end = points[points.length - 1];
      ctx.lineTo(sx(end), sy(end));
    }

    /** Hashed cells at doubling sizes, so zooming fades detail in instead of popping. */
    function eachCell(size, levels, seed, visit) {
      const wanted = Math.log2(size / cam.scale);
      const base = Math.floor(wanted);
      for (let level = base + levels - 1; level >= base; level -= 1) {
        const alpha = level === base ? 1 - (wanted - base) : 1;
        if (alpha < 0.02) continue;
        const cell = 2 ** level;
        const left = cam.x - w / 2 / cam.scale;
        const top = cam.y - h / 2 / cam.scale;
        for (let i = Math.floor(left / cell) - 1; i <= Math.ceil((left + w / cam.scale) / cell) + 1; i += 1) {
          for (let j = Math.floor(top / cell) - 1; j <= Math.ceil((top + h / cam.scale) / cell) + 1; j += 1) {
            const n = level * 7 + seed;
            const p = { x: (i + 0.15 + 0.7 * hash(i, j, n)) * cell, y: (j + 0.15 + 0.7 * hash(j, i, n + 1)) * cell };
            visit(p, alpha, hash(i, j, n + 2), hash(i, j, n + 3));
          }
        }
      }
    }

    function drawGround() {
      const ground = sky ? Theme.rgb(Weather.groundColor(theme.hex.land, sky.amounts)) : colors.land;
      const view = { w, h, sx, sy, theme, land: ground };
      if (map && map.land.length) {
        Geo.drawGround(ctx, map, view);
      } else {
        ctx.fillStyle = land.length ? colors.sea : ground;
        ctx.fillRect(0, 0, w, h);
        for (const ring of land) {
          trace(ring);
          ctx.closePath();
          ctx.lineJoin = 'round';
          ctx.strokeStyle = 'rgba(255,255,255,0.55)';
          ctx.lineWidth = 26;
          ctx.stroke();
          ctx.fillStyle = ground;
          ctx.fill();
          ctx.strokeStyle = colors.coast;
          ctx.lineWidth = 4;
          ctx.stroke();
        }
      }
      // Soft patches of darker and lighter country, on land only.
      eachCell(420, 2, 11, (p, alpha, a, b) => {
        if (map ? !Geo.isOpen(map, p.x, p.y, 190 / cam.scale) : !onLand(p.x, p.y)) return;
        ctx.globalAlpha = alpha * 0.45;
        ctx.fillStyle = a < 0.5 ? colors.landLight : colors.landDark;
        ctx.beginPath();
        ctx.ellipse(sx(p), sy(p), 130 + b * 60, 70 + a * 40, a * 3, 0, Math.PI * 2);
        ctx.fill();
      });
      ctx.globalAlpha = 1;
      if (map) {
        Geo.drawTerrain(ctx, map, view);
        Geo.drawWater(ctx, map, view);
        const sized = tiers.reduce((a, b) => (Math.abs(Math.log(b / cam.scale)) < Math.abs(Math.log(a / cam.scale)) ? b : a));
        Geo.drawBorders(ctx, map, { ...view, unit: cam.scale / sized });
      }
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      for (const river of typed) {
        for (const [color, width] of [[colors.shore, 15], [colors.sea, 10]]) {
          traceSmooth(river);
          ctx.strokeStyle = color;
          ctx.lineWidth = width;
          ctx.stroke();
        }
      }
    }

    // ── city icons and pictures ──
    const groups = new Map();
    const pictures = new Map();
    const spots = new Map();
    let places = [];
    let borderNames = [];
    let terrainNames = [];
    let weatherCard = null;
    const layouts = new Map();
    let tiers = [];

    /** The box a stop's city icon or picture covers, in pixels from its place. */
    function artBox(stop) {
      const group = groups.get(stop.id);
      const picture = pictures.get(stop.id);
      let box = null;
      if (picture) box = [-picture.w / 2, -picture.h, picture.w / 2, 8];
      else if (group) box = group.box;
      else if (stop.landmark) box = [-80, -170, 80, 12];
      if (!box) return null;
      return spots.get(stop.id) || standing(box, sides.get(stop.id) > 0 ? 'right' : 'left', stop);
    }

    /** `box` moved to one side of the pin, or above it. */
    function standing(box, where, stop) {
      const dx = /right/.test(where) ? 46 - box[0] : /left/.test(where) ? -46 - box[2] : -(box[0] + box[2]) / 2;
      // Level with the place it stays above the name card; 'high' lifts it clear of the pin's head.
      const dy = (where === 'above' ? -(above.has(stop.id) ? 232 : 132) : /high/.test(where) ? -70 : 12) - box[3];
      return { dx, dy, box: [box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy] };
    }

    /** Choose where each city icon stands, judged at the closest the camera comes to it. */
    function placeArt() {
      for (const stop of stops) {
        const own = artBox(stop);
        if (!own) continue;
        const plain = [own.box[0] - own.dx, own.box[1] - own.dy, own.box[2] - own.dx, own.box[3] - own.dy];
        const views = legs.flatMap((leg, i) => (leg.fromId === stop.id || leg.toId === stop.id ? [legViews[i]] : []));
        const scale = views.length ? Math.max(...views.map((v) => v.scale)) : whole.scale;
        const p = at.get(stop.id);
        const first = sides.get(stop.id) > 0 ? 'right' : 'left';
        let best = null;
        const second = first === 'right' ? 'left' : 'right';
        const view = views[0] || whole;
        for (const where of [first, second, `high-${first}`, `high-${second}`, 'above']) {
          const spot = standing(plain, where, stop);
          const b = [p.x * scale + spot.box[0], p.y * scale + spot.box[1], p.x * scale + spot.box[2], p.y * scale + spot.box[3]];
          let wet = 0;
          for (let i = 0; i <= 4; i += 1) {
            for (let j = 0; j <= 4; j += 1) {
              const x = lerp(b[0], b[2], i / 4) / scale;
              const y = lerp(b[1], b[3], j / 4) / scale;
              if (map && (Geo.areaAt(map.lakes, x, y) || (map.land.length && !Geo.areaAt(map.land, x, y)))) wet += 1 / 25;
            }
          }
          // Room in the picture is judged with the whole leg in view.
          const sx0 = w / 2 + (p.x - view.x) * view.scale;
          const sy0 = h / 2 + (p.y - view.y) * view.scale;
          const cut = sx0 + spot.box[0] < 0 || sx0 + spot.box[2] > w || sy0 + spot.box[1] < 0 || sy0 + spot.box[3] > h;
          const hides = (map ? map.peaks : []).some((q) => q.x * scale > b[0] - 60 && q.x * scale < b[2] + 60 && q.y * scale > b[1] && q.y * scale < b[3] + 100);
          const cost = wet + (nearRoute(b, scale, 8) ? 0.7 : 0) + (cut ? 1 : 0) + (hides ? 0.5 : 0);
          if (!best || cost < best.cost - 0.05) best = { cost, spot };
        }
        spots.set(stop.id, best.spot);
      }
    }

    /** Boxes of pins, names and city art at `scale`, which scenery and town names keep clear of. */
    function stopBoxes(scale) {
      return stops.flatMap((stop) => {
        const p = at.get(stop.id);
        const x = p.x * scale;
        const y = p.y * scale;
        const half = ([...String(stop.name || '')].length * (tall ? 24 : 22) + 60) / 2;
        const found = [
          [x - 46, y - 128, x + 46, y + 12],
          above.has(stop.id) ? [x - half, y - 220, x + half, y - 124] : [x - half, y + 18, x + half, y + 100],
        ];
        const art = artBox(stop);
        if (art) found.push([x + art.box[0], y + art.box[1], x + art.box[2], y + art.box[3]]);
        return found;
      });
    }

    const routeSamples = paths.map((path) =>
      Array.from({ length: 240 }, (_, i) => Vehicles.along(path, (path.total * i) / 239))
    );
    const nearRoute = (box, scale, pad) =>
      routeSamples.some((samples) =>
        samples.some((p) => p.x * scale > box[0] - pad && p.x * scale < box[2] + pad && p.y * scale > box[1] - pad && p.y * scale < box[3] + pad)
      );

    /**
     * Scenery is laid out at one zoom where the camera stays near it, and at a few
     * zooms, cross-faded, where a trip zooms a long way.
     */
    function planLayouts() {
      const scales = legViews.map((v) => v.scale).concat(whole.scale);
      const low = Math.min(...scales);
      const high = Math.max(...scales) * 1.55;
      if (high / low <= 3) return [Math.sqrt(low * high)];
      const count = Math.ceil(Math.log(high / low) / Math.log(4)) + 1;
      return Array.from({ length: count }, (_, i) => low * (high / low) ** (i / (count - 1)));
    }

    const sceneSize = spanKm > 1500 ? 0.62 : spanKm > 700 ? 0.8 : 1;

    function chunkItems(tier, i, j) {
      const key = `${tier}:${i}:${j}`;
      if (layouts.has(key)) return layouts.get(key);
      const scale = tiers[tier];
      const fixed = stopBoxes(scale).concat(
        places.map((q) => [q.x * scale + q.dx - q.width / 2, q.y * scale + q.dy - q.height / 2, q.x * scale + q.dx + q.width / 2, q.y * scale + q.dy + q.height / 2]),
        places.map((q) => [q.x * scale - 12, q.y * scale - 12, q.x * scale + 12, q.y * scale + 12])
      );
      const busy = fixed.concat(
        terrainNames.map((q) => [q.x * scale - q.width / 2, q.y * scale - q.height / 2, q.x * scale + q.width / 2, q.y * scale + q.height / 2])
      );
      const towns = map ? map.places : [];
      const atPoint = (x, y) => {
        if (map && map.land.length && !Geo.areaAt(map.land, x / scale, y / scale)) return 'sea';
        if (stops.some((s) => Math.hypot(at.get(s.id).x * scale - x, at.get(s.id).y * scale - y) < 190)) return 'town';
        const terrain = map && Geo.terrainAt(map, x / scale, y / scale);
        if (terrain) return terrain;
        return towns.some((t) => Math.hypot(t.x * scale - x, t.y * scale - y) < 90) ? 'town' : 'country';
      };
      const clear = (box, sea) => {
        if (busy.some((o) => box[0] < o[2] && box[2] > o[0] && box[1] < o[3] && box[3] > o[1])) return false;
        if (nearRoute(box, scale, sea ? 60 : 26)) return false;
        const xs = [box[0], (box[0] + box[2]) / 2, box[2]];
        const ys = [box[1], (box[1] + box[3]) / 2, box[3]];
        return xs.every((x) => ys.every((y) => {
          if (sea) return !Geo.areaAt(map.land, x / scale, y / scale);
          if (map) return Geo.isOpen(map, x / scale, y / scale, (22 * sceneSize) / scale);
          if (!onLand(x / scale, y / scale)) return false;
          return !typed.some((r) => r.some((p, n) => n && segment(x / scale, y / scale, r[n - 1], p) < 30 / scale));
        }));
      };
      // Laid out on a grid of full-sized drawings, then brought down to size.
      const k = sceneSize;
      const items = Scenery.layoutChunk(drawings.art, i, j, (a, b, c) => hash(a, b, c + tier * 977),
        (x, y) => atPoint(x * k, y * k), (box, sea) => clear(box.map((v) => v * k), sea), lng0 < -30)
        .map((item) => ({ name: item.name, x: item.x * k, y: item.y * k, scale: item.scale * k, box: item.box.map((v) => v * k) }));
      // Each region shows what it is on an even grid, and a named summit stands where it
      // really is. Both come before whatever else grows there.
      const chunk = Scenery.CHUNK * k;
      const marks = [];
      const clashes = (box) => marks.some((m) => box[0] < m.box[2] && box[2] > m.box[0] && box[1] < m.box[3] && box[3] > m.box[1]);
      const mark = (name, x, y, size, fits) => {
        const box = Scenery.footprint(drawings.art, name, x, y, size);
        if (clashes(box) || !fits(box)) return false;
        marks.push({ name, x, y, scale: size, box });
        return true;
      };
      const clear_of = (taken) => (box) => !taken.some((o) => box[0] < o[2] && box[2] > o[0] && box[1] < o[3] && box[3] > o[1]) && !nearRoute(box, scale, 12);
      const away = clear_of(busy);
      const summit = clear_of(fixed);
      for (const peak of map ? map.peaks : []) {
        const x = peak.x * scale;
        const y = peak.y * scale;
        if (Math.floor(x / chunk) !== i || Math.floor(y / chunk) !== j) continue;
        const size = 0.35 + 0.75 * k;
        // A little aside, or a little smaller, where its own spot is taken.
        [[0, 0, 1], [-40, 0, 1], [0, -30, 1], [-50, -30, 0.8], [40, -40, 0.8], [-80, 10, 0.75], [-120, 0, 0.75], [-110, -50, 0.75], [-60, -90, 0.75]]
          .some(([dx, dy, by]) => mark(peak.art, x + dx, y + dy, size * by, summit));
      }
      const step = 150 * k;
      for (let a = Math.floor((i * chunk) / step); map && a * step < (i + 1) * chunk; a += 1) {
        for (let b = Math.floor((j * chunk) / step); b * step < (j + 1) * chunk; b += 1) {
          const x = (a + 0.2 + 0.6 * hash(a, b, 41 + tier)) * step;
          const y = (b + 0.2 + 0.6 * hash(a, b, 43 + tier)) * step;
          if (Math.floor(x / chunk) !== i || Math.floor(y / chunk) !== j || hash(a, b, 47) > 0.8) continue;
          if (map.land.length && !Geo.areaAt(map.land, x / scale, y / scale)) continue;
          const name = Scenery.symbol(Geo.terrainAt(map, x / scale, y / scale), lng0 < -30, hash(a, b, 53));
          if (!name) continue;
          // Only its foot must be dry, so that a peak can stand on a narrow island.
          mark(name, x, y, (0.75 + 0.3 * hash(a, b, 59)) * k, (box) => away(box) &&
            [box[0] + (box[2] - box[0]) * 0.25, x, box[2] - (box[2] - box[0]) * 0.25].every((px) => Geo.isOpen(map, px / scale, y / scale, (10 * k) / scale)));
        }
      }
      for (let n = items.length - 1; n >= 0; n -= 1) if (clashes(items[n].box)) items.splice(n, 1);
      items.push(...marks);
      items.sort((a, b) => a.y - b.y);
      layouts.set(key, items);
      return items;
    }

    function segment(x, y, a, b) {
      const len = (b.x - a.x) ** 2 + (b.y - a.y) ** 2 || 1e-9;
      const u = clamp(((x - a.x) * (b.x - a.x) + (y - a.y) * (b.y - a.y)) / len, 0, 1);
      return Math.hypot(lerp(a.x, b.x, u) - x, lerp(a.y, b.y, u) - y);
    }

    function drawScenery() {
      const here = Math.log(cam.scale);
      let upper = tiers.findIndex((s) => Math.log(s) >= here);
      if (upper < 0) upper = tiers.length - 1;
      const lower = Math.max(0, upper - 1);
      const span = Math.log(tiers[upper]) - Math.log(tiers[lower]);
      // Change over in the middle fifth between two layouts.
      const mix = span ? smooth(((here - Math.log(tiers[lower])) / span - 0.4) / 0.2) : 1;
      for (const [tier, alpha] of lower === upper ? [[upper, 1]] : [[lower, 1 - mix], [upper, mix]]) {
        if (alpha < 0.02) continue;
        const ratio = cam.scale / tiers[tier];
        const size = Scenery.CHUNK * sceneSize * ratio;
        const ox = w / 2 - cam.x * cam.scale;
        const oy = h / 2 - cam.y * cam.scale;
        const items = [];
        for (let i = Math.floor(-ox / size); i <= Math.floor((w - ox) / size); i += 1) {
          for (let j = Math.floor(-oy / size); j <= Math.floor((h - oy) / size); j += 1) items.push(...chunkItems(tier, i, j));
        }
        items.sort((a, b) => a.y - b.y);
        for (const item of items) {
          const box = item.box.map((v, n) => v * ratio + (n % 2 ? oy : ox));
          // A drawing leaves the picture by fading, not by being sliced at its edge or under the title.
          let seen = clamp(Math.min(box[0], box[1], w - box[2], h - box[3]) / 24 + 0.2, 0, 1);
          if (box[0] < 700 && box[1] < 150) seen = 0;
          if (sky && box[2] > w - 430 && box[1] < 160) seen = 0;
          if (seen < 0.02) continue;
          ctx.globalAlpha = seen * alpha;
          Scenery.stamp(ctx, drawings, item.name, item.x * ratio + ox, item.y * ratio + oy, item.scale * ratio);
        }
      }
      ctx.globalAlpha = 1;
    }

    function drawRoute(index, done, opacity) {
      const path = paths[index];
      const leg = legs[index];
      const color = theme.hex.routes[index % theme.hex.routes.length];
      ctx.save();
      ctx.globalAlpha = opacity;
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      const unit = cam.scale / legViews[index].scale;
      if (ground(leg)) {
        const screen = (p) => ({ x: sx(p), y: sy(p) });
        const stopAt = path.total * done;
        const behind = done > 0.001 ? path.points.filter((_, i) => path.lengths[i] < stopAt).concat(along(path, stopAt)) : [];
        Vehicles.drawLine(ctx, leg.mode, path.points.map(screen), behind.map(screen), color, unit);
        ctx.restore();
        return;
      }
      trace(path.points);
      ctx.setLineDash([2 * unit, 22 * unit]);
      ctx.strokeStyle = Theme.fade(theme.name === 'anime' ? colors.border : colors.ink, 0.6);
      ctx.lineWidth = 9;
      ctx.stroke();
      ctx.setLineDash([]);
      if (done > 0.001) {
        const stopAt = path.total * done;
        const travelled = path.points.filter((_, i) => path.lengths[i] < stopAt);
        travelled.push(along(path, stopAt));
        if (leg.mode === 'plane') {
          trace(travelled);
          ctx.setLineDash([24 * unit, 18 * unit]);
          ctx.strokeStyle = color;
          ctx.lineWidth = 9;
          ctx.stroke();
        } else {
          trace(travelled);
          ctx.strokeStyle = color;
          ctx.lineWidth = 12;
          ctx.stroke();
        }
      }
      ctx.restore();
    }

    function drawVehicle(state) {
      if (pins) return;
      const index = state.legIndex;
      const leg = legs[index];
      const path = paths[index];
      const show = clamp(state.vehicleOpacity === undefined ? 1 : state.vehicleOpacity, 0, 1);
      if (state.hideVehicle || show < 0.02) return;
      if (ground(leg)) {
        const unit = units[index];
        // It sets off standing wholly on the line and stops with its front at the place.
        const long = Math.min(path.total, Vehicles.span(Vehicles.kindOf(leg)) * unit);
        const cars = Vehicles.layout(path, long + (path.total - long) * state.legProgress, unit, Vehicles.kindOf(leg));
        const lead = cars[0];
        const scale = unit * cam.scale * (state.vehicleScale || 1);
        const where = { x: sx(lead), y: sy(lead), angle: lead.angle, size: scale, t: state.t, w, h, alpha: show, flying: false };
        style.vehicle(ctx, where, (g) => Vehicles.draw(g, cars, Vehicles.kindOf(leg), (p) => ({ x: sx(p), y: sy(p) }), scale, 1));
        return;
      }
      const size = 1.35 * (state.vehicleScale || 1);
      const head = path.total * state.legProgress;
      const p = along(path, head);
      const angle = Vehicles.headingAt(path, head, (49 * size) / cam.scale);
      const flying = leg.mode === 'plane';
      const kind = flying ? 'plane' : leg.vehicle === 'boat' ? 'boat' : 'ship';
      const where = { x: sx(p), y: sy(p), angle, size, t: state.t, w, h, alpha: show, flying };
      const craft = (grow) => (g) => {
        g.save();
        g.translate(where.x, where.y);
        g.rotate(angle);
        g.scale(size * grow, size * grow);
        Vehicles.drawCraft(g, kind);
        g.restore();
      };
      if (!flying) {
        const trail = (back) => {
          const q = along(path, Math.max(0, head - back / cam.scale));
          return { x: sx(q), y: sy(q) };
        };
        Vehicles.drawWake(ctx, trail, Math.min(340, head * cam.scale), size, state.t, show);
      }
      // A plane climbs away from its shadow after take-off and meets it again on landing.
      const height = flying ? smooth(Math.min(state.legProgress, 1 - state.legProgress) / 0.16) : 0;
      style.shadow(ctx, where, craft(flying ? 1 - 0.18 * height : 1.02), flying ? { x: 16 + 44 * height, y: 20 + 66 * height } : { x: 7, y: 9 });
      // A ship rolls gently on the swell.
      const roll = flying ? 1 : 1 + 0.018 * Math.sin(state.t * 3.1);
      style.vehicle(ctx, where, craft(roll));
    }

    /** A name or picture leaves the frame with its pin instead of sticking to the edge. */
    function inFrame(p) {
      return clamp(Math.min(sx(p), w - sx(p), sy(p), h - sy(p)) / 60 + 0.5, 0, 1);
    }

    function drawLandmark(stop, t, popup) {
      const event = events.get(stop.id);
      const art = artBox(stop);
      if (!art || !event) return;
      const u = (t - event.pop) / 0.5;
      if (u <= 0) return;
      const p = at.get(stop.id);
      const seen = inFrame(p);
      if (!seen) return;
      // A picture made for the trip may be enlarged, as stickers are on the other maps.
      const size = pictures.has(stop.id) ? clamp(Number((popup && popup.sizeScale) || stop.popupScale || 1), 0.5, 2.5) : 1;
      const grow = outBack(u) * size;
      const reach = art.box.map((v, n) => (v - (n % 2 ? art.dy : art.dx)) * size);
      // Keep the whole of it inside the picture.
      const x = clamp(sx(p) + art.dx * size, 12 - reach[0], w - 12 - reach[2]);
      const y = Math.max(sy(p) + art.dy, 12 - reach[1]);
      // Step left of the weather card rather than go under it.
      const covered = weatherCard && x + reach[2] > weatherCard.x - 16 && y + reach[1] < weatherCard.y + weatherCard.height + 12;
      const left = covered ? weatherCard.x - 16 - reach[2] : x;
      const shown = grow / size;
      pictured.push([left + reach[0] * shown, y + reach[1] * shown, (reach[2] - reach[0]) * shown, (reach[3] - reach[1]) * shown]);
      ctx.save();
      ctx.translate(left, y);
      ctx.globalAlpha = seen;
      ctx.scale(grow, grow);
      const picture = pictures.get(stop.id);
      const group = groups.get(stop.id);
      if (picture) ctx.drawImage(picture.image, -picture.w / 2, -picture.h, picture.w, picture.h);
      else if (group) {
        const { x: gx, y: gy, rx, ry } = group.ground;
        ctx.save();
        // A shared shadow and one patch of paving tie the buildings into a town.
        ctx.globalAlpha *= 0.22;
        disc(ctx, INK, gx + 4, gy + 6, rx, ry, false);
        ctx.restore();
        disc(ctx, '#E9DFC8', gx, gy, rx, ry, false);
        for (const part of group.parts) Scenery.stamp(ctx, drawings, part.name, part.x, part.y, part.scale);
      } else if (LANDMARKS[stop.landmark]) {
        pen(ctx, 4);
        LANDMARKS[stop.landmark](ctx);
      }
      ctx.restore();
    }

    /** Where city art stands this frame, so that map lettering stays off it. */
    let pictured = [];

    /** Where names are written this frame, so that rain and snow can leave them clear. */
    let labels = [];

    function drawPin(stop, index, t) {
      const event = events.get(stop.id);
      if (!event || t < event.drop) return;
      const u = (t - event.drop) / DROP_SEC;
      const p = at.get(stop.id);
      const x = sx(p);
      const y = sy(p);
      const fall = (1 - outBounce(u)) * 320;
      const squash = u > 0.36 && u < 0.62 ? 1 - 0.22 * Math.sin(((u - 0.36) / 0.26) * Math.PI) : 1;
      ctx.save();
      ctx.globalAlpha = 0.26 * clamp(1 - fall / 420, 0.25, 1);
      disc(ctx, INK, x, y + 2, 30 - fall * 0.04, 9, false);
      ctx.restore();
      ctx.save();
      ctx.translate(x, y - fall);
      ctx.scale(1.3 * (2 - squash), 1.3 * squash);
      ctx.globalAlpha = clamp(u * 6, 0, 1);
      Theme.pin(ctx, theme, theme.routes[index % theme.routes.length], t);
      ctx.restore();

      const shown = outBack((u - 0.55) / 0.5);
      const seen = inFrame(p);
      if (u <= 0.55 || !seen) return;
      const raw = stop.name || stop.localName || '';
      const name = Theme.text(theme, raw);
      const local = route.bilingual && stop.localName && stop.localName !== raw ? stop.localName : '';
      const big = tall ? 42 : 38;
      ctx.save();
      Theme.font(ctx, theme, big);
      let width = ctx.measureText(name).width;
      Theme.font(ctx, theme, big * 0.68, 600);
      if (local) width = Math.max(width, ctx.measureText(local).width);
      width += 58;
      const height = local ? big * 2.25 : big * 1.6;
      const half = width / 2;
      const next = beside.has(stop.id);
      const lx = clamp(next ? x - sides.get(stop.id) * (half + 52) : x, half + 44, w - half - 44);
      const ly = next ? y - 74 - height / 2 : above.has(stop.id) ? Math.max(y - 140 - height, 34) : Math.min(y + 24, h - height - 34);
      labels.push({ x: lx - half * shown, y: ly, w: width * shown, h: height * shown });
      ctx.translate(lx, ly);
      ctx.scale(shown, shown);
      ctx.globalAlpha = seen;
      Theme.card(ctx, theme, -half, 0, width, height);
      ctx.fillStyle = colors.text;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      Theme.font(ctx, theme, big);
      ctx.fillText(name, 0, local ? height * 0.35 : height * 0.53);
      if (local) {
        Theme.font(ctx, theme, big * 0.68, 600);
        ctx.fillStyle = colors.subtext;
        ctx.fillText(local, 0, height * 0.73);
      }
      ctx.restore();
    }

    function drawClouds(t) {
      const wide = w + 500;
      for (let i = 0; i < 5; i += 1) {
        const size = 0.8 + hash(i, 5, 1) * 0.7;
        const lane = i % 2 ? h * (0.93 + 0.05 * hash(i, 2, 9)) : h * (0.1 + 0.07 * hash(i, 3, 9));
        const drift = ((hash(i, 7, 3) * wide + t * (14 + 10 * size) - cam.x * cam.scale * 0.12) % wide + wide) % wide;
        ctx.save();
        ctx.globalAlpha = 0.9;
        Scenery.stamp(ctx, drawings, `cloud${(i % 2) + 1}`, drift - 250, lane, size * 0.8);
        ctx.restore();
      }
    }

    async function init() {
      // A font the trip brings with it must be in before any name is measured.
      for (const own of route.cartoon?.theme?.fontFiles || []) {
        const face = new FontFace(own.family, `url("/_travelmap/fonts/${encodeURIComponent(own.file)}")`);
        document.fonts.add(await face.load());
      }
      if (document.fonts && document.fonts.ready) await document.fonts.ready;
      drawings = await Scenery.load(undefined, style.colour, (svg) => style.restyle(svg, theme.foliage));
      for (const stop of stops) {
        if (stop.icon || stop.iconUrl) {
          // A picture made for this trip takes the place of the built-in drawings.
          const image = new Image();
          image.src = stop.iconUrl || `/_travelmap/city-icons/${encodeURIComponent(stop.icon)}.png`;
          await image.decode();
          const fit = Math.min(260 / image.naturalWidth, 190 / image.naturalHeight);
          pictures.set(stop.id, { image, w: image.naturalWidth * fit, h: image.naturalHeight * fit });
          continue;
        }
        const names = Scenery.cityArt(stop);
        if (names) groups.set(stop.id, Scenery.cityGroup(names, drawings.art));
      }
      placeArt();
      tiers = planLayouts();
      if (map) {
        const scale = Math.min(...legViews.map((v) => v.scale).concat(whole.scale));
        // The title, weather card and compass sit on the picture, not the map: keep out from under them.
        const onScreen = (x0, y0, x1, y1) => {
          const x = whole.x * whole.scale - w / 2;
          const y = whole.y * whole.scale - h / 2;
          return [x + x0, y + y0, x + x1, y + y1];
        };
        const overlays = [onScreen(0, 0, Math.min(w * 0.55, 140 + [...String(route.title || '')].length * 28), 180)];
        if (route.cartoon?.weather) overlays.push(onScreen(w - 460, 0, w, tall ? 270 : 170));
        if (theme.ornament === 'atlas') overlays.push(onScreen(0, h - 250, 230, h));
        const under = overlays.map((box) => box.map((v) => (v / whole.scale) * scale));
        // A ship is broad: a town name needs more water beside it than beside a road.
        const berth = legs.some((leg) => leg.mode === 'ship') ? 45 : 12;
        Theme.font(ctx, theme, Geo.TOWN_FONT);
        places = Geo.layoutPlaces(map.places, {
          scale,
          measure: (name) => ctx.measureText(Theme.text(theme, name)).width,
          taken: stopBoxes(scale).concat(under),
          onRoute: (box) => nearRoute(box, scale, berth),
        });
        Theme.font(ctx, theme, Geo.BORDER_FONT);
        borderNames = Geo.layoutBorderNames(map.borders, {
          scale,
          measure: (name) => ctx.measureText(name).width,
          taken: stopBoxes(scale).concat(under, places.map((q) => [q.x * scale + q.dx - q.width / 2, q.y * scale + q.dy - q.height / 2, q.x * scale + q.dx + q.width / 2, q.y * scale + q.dy + q.height / 2])),
          onRoute: (box) => nearRoute(box, scale, 12),
          fromRoute: (x, y) => Math.min(...routeSamples.flat().map((q) => Math.hypot(q.x - x, q.y - y))),
          // On a long trip only countries are named: dozens of provinces bury the map.
          provinces: spanKm <= 600,
        });
        // Natural Earth names its regions in English, so other languages go without.
        if (String(route.language || 'en').startsWith('en')) {
          const taken = stopBoxes(whole.scale).concat(
            overlays,
            // A named summit keeps its place.
            map.peaks.map((q) => [q.x * whole.scale - 90, q.y * whole.scale - 100, q.x * whole.scale + 50, q.y * whole.scale + 20]),
            places.map((q) => [q.x * whole.scale - 12, q.y * whole.scale - 12, q.x * whole.scale + 12, q.y * whole.scale + 12]),
            places.map((q) => [q.x * whole.scale + q.dx - q.width / 2, q.y * whole.scale + q.dy - q.height / 2, q.x * whole.scale + q.dx + q.width / 2, q.y * whole.scale + q.dy + q.height / 2]),
            borderNames.map((q) => [q.x * whole.scale - q.width / 2, q.y * whole.scale - q.height / 2, q.x * whole.scale + q.width / 2, q.y * whole.scale + q.height / 2])
          );
          Theme.font(ctx, theme, Geo.TERRAIN_FONT);
          terrainNames = Geo.layoutTerrainNames(map.terrain, {
            scale: whole.scale,
            view: whole,
            size: { w, h },
            measure: (name) => ctx.measureText(name.toUpperCase()).width + name.length * 4,
            taken,
            onRoute: (box) => nearRoute(box, whole.scale, 10),
          });
        }
        ctx.letterSpacing = '0px';
      }
    }

    async function renderFrame(state) {
      const t = state.t;
      cam = cameraAt(t);
      sky = route.cartoon && route.cartoon.weather ? Weather.at(route, state) : null;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.globalAlpha = 1;
      ctx.letterSpacing = '0px';
      weatherCard = sky ? Weather.cardBox(ctx, { w, h }, route, state, FONT) : null;
      drawGround();
      drawScenery();
      drawClouds(t);
      const reached = (place) => {
        if (place.leg === undefined) return 0;
        if ((state.completedLegIndices || []).includes(place.leg) || place.leg < state.legIndex || state.phase === 'outro') return 1;
        if (place.leg > state.legIndex || state.phase !== 'travel') return 0;
        return (state.legProgress - place.u) * 12;
      };
      const completed = new Set(state.completedLegIndices || []);
      legs.forEach((leg, i) => {
        const current = i === state.legIndex && state.phase === 'travel';
        const done = completed.has(i) && !current ? 1 : current ? state.legProgress : 0;
        const known = events.get(leg.toId).drop;
        const opacity = i < state.legIndex || completed.has(i) ? 1 : clamp((t - known) / 0.5, 0, 1);
        if (opacity > 0) drawRoute(i, done, opacity);
      });
      const order = stops.map((stop, i) => [stop, i]).sort((a, b) => at.get(a[0].id).y - at.get(b[0].id).y);
      pictured = [];
      order.forEach(([stop]) => drawLandmark(stop, t, (state.cityPopups || {})[stop.id]));
      // A painted or pixelled finish covers the drawings but not the names, which stay crisp.
      const water = (x, y) => Boolean(map && (Geo.areaAt(map.lakes, x, y) || (map.land.length && !Geo.areaAt(map.land, x, y))));
      const view = { w, h, t, cam, canvas, water };
      style.finish(ctx, view);
      // Map lettering lies under the city art, not across it.
      ctx.save();
      for (const box of pictured) {
        ctx.beginPath();
        ctx.rect(0, 0, w, h);
        ctx.rect(...box);
        ctx.clip('evenodd');
      }
      Geo.drawTerrainNames(ctx, terrainNames, { w, h, sx, sy, theme });
      Geo.drawBorderNames(ctx, borderNames, { w, h, sx, sy, theme });
      labels = Geo.drawPlaces(ctx, places, { w, h, sx, sy, theme, reached });
      ctx.restore();
      Theme.ornament(ctx, theme, { w, h });
      order.forEach(([stop, i]) => drawPin(stop, i, t));
      drawVehicle(state);
      Weather.draw(ctx, { w, h }, route, state, FONT, labels, theme);
      await new Promise((resolve) => requestAnimationFrame(() => resolve()));
    }

    return { init, renderFrame, spanKm, world };
  }

  window.TravelMapCartoon = { create, landmarks: Object.keys(LANDMARKS) };
})();
