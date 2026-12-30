/* Cartoon map: an illustrated Canvas2D map with its own camera.
 *
 * Nothing is fetched. Land, trees, hills and clouds are decoration placed by a
 * fixed hash, so the same route always draws the same picture. Only the stops,
 * the route and any rivers written in trip.json stand for real places.
 */
(function () {
  'use strict';

  const INK = '#5B4636';
  const CREAM = '#FFF8E7';
  const CORAL = '#F2664B';
  const LAND = '#CFE6A9';
  const SEA = '#9BD7E8';
  const FONT =
    '"Arial Rounded MT Bold", "Chalkboard SE", "Comic Sans MS", "Nunito", "PingFang SC", "Hiragino Maru Gothic ProN", "Microsoft YaHei", "Noto Sans CJK SC", "Apple SD Gothic Neo", "Malgun Gothic", sans-serif';
  const PIN_COLORS = ['#F2664B', '#3E8EDE', '#F5A623', '#8E6BD1', '#2FA98C', '#E0588F'];
  // Longer trips than this show the sea and rough continents. Shorter ones are drawn on
  // land everywhere, because the outlines are too crude to say which side of a coast a stop is on.
  const WORLD_SPAN_KM = 1500;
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

  /** Scenery stands on (0, 0) and is about 60 units tall. */
  function scenery(ctx, kind, tone) {
    if (kind === 'tree') {
      box(ctx, '#A8764C', -4, -18, 8, 18, 2);
      disc(ctx, ['#8CC56D', '#79B763', '#A3CF74'][tone], 0, -36, 21, 23);
    } else if (kind === 'pine') {
      box(ctx, '#A8764C', -4, -12, 8, 12, 2);
      shape(ctx, ['#5FA777', '#6BB07A', '#549A72'][tone], [[-21, -11], [0, -40], [21, -11]]);
      shape(ctx, ['#5FA777', '#6BB07A', '#549A72'][tone], [[-15, -31], [0, -62], [15, -31]]);
    } else if (kind === 'hill') {
      ctx.beginPath();
      ctx.moveTo(-62, 0);
      ctx.quadraticCurveTo(-30, -58, 2, -28);
      ctx.quadraticCurveTo(28, -56, 60, 0);
      ctx.closePath();
      ctx.fillStyle = ['#B4D88B', '#A6CF83', '#BFDD94'][tone];
      ctx.fill();
      ctx.stroke();
      curve(ctx, -30, -20, -24, -30, -14, -30);
      curve(ctx, 24, -20, 32, -28, 38, -20);
    } else if (kind === 'home') {
      box(ctx, '#FFF0D2', -18, -22, 36, 22, 2);
      shape(ctx, ['#EE8A6E', '#6FAFD6', '#F2B34F'][tone], [[-25, -20], [0, -44], [25, -20]]);
      box(ctx, '#A8764C', -5, -14, 10, 14, 1);
    } else {
      disc(ctx, ['#9CCB72', '#8CC56D', '#B0D47C'][tone], -9, -8, 12, 10);
      disc(ctx, ['#9CCB72', '#8CC56D', '#B0D47C'][tone], 9, -9, 14, 12);
    }
  }

  function cloud(ctx, size) {
    ctx.beginPath();
    ctx.moveTo(-58 * size, 0);
    ctx.bezierCurveTo(-86 * size, 0, -84 * size, -36 * size, -52 * size, -34 * size);
    ctx.bezierCurveTo(-48 * size, -68 * size, 2 * size, -76 * size, 14 * size, -44 * size);
    ctx.bezierCurveTo(38 * size, -62 * size, 70 * size, -44 * size, 60 * size, -24 * size);
    ctx.bezierCurveTo(84 * size, -22 * size, 80 * size, 0, 58 * size, 0);
    ctx.closePath();
  }

  /** Vehicles face right, centred on (0, 0) at wheel height. */
  function trainCar(ctx, lead) {
    pen(ctx, 3.5);
    ctx.beginPath();
    ctx.moveTo(-46, -6);
    ctx.lineTo(-46, -40);
    ctx.quadraticCurveTo(-46, -46, -40, -46);
    if (lead) {
      ctx.lineTo(8, -46);
      ctx.quadraticCurveTo(44, -42, 60, -12);
      ctx.quadraticCurveTo(62, -6, 54, -6);
    } else {
      ctx.lineTo(40, -46);
      ctx.quadraticCurveTo(46, -46, 46, -40);
      ctx.lineTo(46, -6);
    }
    ctx.closePath();
    ctx.fillStyle = '#FFFFFF';
    ctx.fill();
    ctx.save();
    ctx.clip();
    ctx.fillStyle = CORAL;
    ctx.fillRect(-60, -18, 130, 6);
    ctx.fillStyle = '#5BA8D6';
    ctx.fillRect(-60, -12, 130, 10);
    ctx.restore();
    ctx.stroke();
    for (const x of lead ? [-36, -16] : [-36, -16, 4, 24]) box(ctx, '#A8DDF0', x, -38, 14, 13, 3);
    if (lead) {
      shape(ctx, '#A8DDF0', [[10, -38], [20, -37], [36, -25], [10, -25]]);
      disc(ctx, INK, 44, -20, 2.6, 3.4, false);
      curve(ctx, 45, -13, 51, -10, 54, -14);
    }
    disc(ctx, INK, -28, -3, 6, 6, false);
    disc(ctx, INK, 28, -3, 6, 6, false);
  }
  function drawCar(ctx) {
    pen(ctx, 3.5);
    box(ctx, '#C98A4B', -26, -66, 38, 12, 3);
    ctx.beginPath();
    ctx.moveTo(-34, -30);
    ctx.quadraticCurveTo(-30, -54, -16, -54);
    ctx.lineTo(10, -54);
    ctx.quadraticCurveTo(22, -52, 32, -30);
    ctx.closePath();
    ctx.fillStyle = '#A8DDF0';
    ctx.fill();
    ctx.stroke();
    shape(ctx, null, [[-3, -54], [-3, -30]], false);
    ctx.beginPath();
    ctx.roundRect(-50, -32, 102, 26, 11);
    ctx.fillStyle = '#F5A623';
    ctx.fill();
    ctx.stroke();
    disc(ctx, '#FFF3C4', 46, -21, 5, 6);
    for (const x of [-27, 28]) {
      disc(ctx, INK, x, -5, 12, 12, false);
      disc(ctx, CREAM, x, -5, 5, 5, false);
    }
  }
  function drawPlane(ctx) {
    pen(ctx, 3.5);
    shape(ctx, '#3E8EDE', [[-52, -26], [-66, -58], [-48, -58], [-28, -28]]);
    ctx.beginPath();
    ctx.moveTo(-56, -22);
    ctx.quadraticCurveTo(-40, -42, 20, -40);
    ctx.quadraticCurveTo(60, -38, 64, -20);
    ctx.quadraticCurveTo(56, -4, 14, -6);
    ctx.quadraticCurveTo(-36, -6, -56, -22);
    ctx.fillStyle = '#FFFFFF';
    ctx.fill();
    ctx.stroke();
    for (const x of [-22, -6, 10, 26]) disc(ctx, '#A8DDF0', x, -26, 4.5, 4.5);
    shape(ctx, '#3E8EDE', [[-8, -14], [18, -14], [-14, 22], [-28, 22]]);
    disc(ctx, INK, 50, -24, 2.6, 3.4, false);
  }

  function drawShip(ctx) {
    pen(ctx, 3.5);
    shape(ctx, '#2F5D8A', [[-66, -18], [70, -18], [50, 8], [-54, 8]]);
    shape(ctx, '#FFFFFF', [[-52, -40], [36, -40], [48, -18], [-58, -18]]);
    shape(ctx, '#FFFFFF', [[-36, -56], [16, -56], [26, -40], [-40, -40]]);
    shape(ctx, '#F59E0B', [[-24, -74], [-6, -74], [-2, -56], [-26, -56]]);
    for (const x of [-38, -18, 2, 22]) disc(ctx, '#A8DDF0', x, -29, 4.5, 4.5);
  }

  // ── the map ────────────────────────────────────────────────────────────────

  function create(container, route, { landmasses = [] } = {}) {
    const canvas = document.createElement('canvas');
    canvas.className = 'offline-map-canvas';
    canvas.style.width = '100%';
    canvas.style.height = '100%';
    container.innerHTML = '';
    container.appendChild(canvas);
    const ctx = canvas.getContext('2d');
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
      } else if (/corridor/.test(leg.routingSource || '')) {
        // The offline corridor is not a surveyed line, so it may as well look hand drawn.
        points = points.map((p, i) => {
          const u = i / (points.length - 1);
          const bend = Math.sin(u * Math.PI * 3) * Math.sin(u * Math.PI) * span * 0.045;
          return { x: p.x - ((b.y - a.y) / span) * bend, y: p.y + ((b.x - a.x) / span) * bend };
        });
      }
      const lengths = [0];
      for (let i = 1; i < points.length; i += 1) {
        lengths.push(lengths[i - 1] + Math.hypot(points[i].x - points[i - 1].x, points[i].y - points[i - 1].y));
      }
      return { points, lengths, total: Math.max(1e-6, lengths[lengths.length - 1]) };
    });
    function along(path, distance) {
      const d = clamp(distance, 0, path.total);
      let i = 1;
      while (i < path.lengths.length - 1 && path.lengths[i] < d) i += 1;
      const p = path.points[i - 1];
      const q = path.points[i];
      const step = Math.max(1e-9, path.lengths[i] - path.lengths[i - 1]);
      const u = clamp((d - path.lengths[i - 1]) / step, 0, 1);
      return { x: lerp(p.x, q.x, u), y: lerp(p.y, q.y, u), dx: q.x - p.x, dy: q.y - p.y };
    }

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

    const rivers = ((route.cartoon && route.cartoon.rivers) || []).map((r) => r.points.map(([lat, lng]) => toKm(lat, lng)));
    // Unwrap each outline as a whole and repeat it once each way, so one that crosses the
    // date line keeps its shape.
    const land = [];
    if (world) {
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
      if (!world) return true;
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
      ctx.fillStyle = world ? SEA : LAND;
      ctx.fillRect(0, 0, w, h);
      if (world) {
        for (const ring of land) {
          trace(ring);
          ctx.closePath();
          ctx.lineJoin = 'round';
          ctx.strokeStyle = 'rgba(255,255,255,0.55)';
          ctx.lineWidth = 26;
          ctx.stroke();
          ctx.fillStyle = LAND;
          ctx.fill();
          ctx.strokeStyle = '#8DB56F';
          ctx.lineWidth = 4;
          ctx.stroke();
        }
      } else {
        eachCell(420, 2, 11, (p, alpha, a, b) => {
          ctx.globalAlpha = alpha * 0.55;
          ctx.fillStyle = a < 0.5 ? '#DCEDB9' : '#C2DD9A';
          ctx.beginPath();
          ctx.ellipse(sx(p), sy(p), 170 + b * 120, 90 + a * 70, a * 3, 0, Math.PI * 2);
          ctx.fill();
        });
        ctx.globalAlpha = 1;
      }
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      for (const river of rivers) {
        for (const [color, width] of [['#6FB9D3', 40], ['#93D3E6', 32], ['rgba(255,255,255,0.5)', 4]]) {
          traceSmooth(river);
          ctx.strokeStyle = color;
          ctx.lineWidth = width;
          if (width === 4) ctx.setLineDash([26, 46]);
          ctx.stroke();
          ctx.setLineDash([]);
        }
      }
    }

    function clearance(x, y) {
      let d = Infinity;
      for (const path of paths) {
        for (let i = 0; i < path.points.length; i += 3) {
          d = Math.min(d, Math.hypot(sx(path.points[i]) - x, sy(path.points[i]) - y));
        }
      }
      for (const river of rivers) {
        for (let i = 1; i < river.length; i += 1) {
          const a = { x: sx(river[i - 1]), y: sy(river[i - 1]) };
          const b = { x: sx(river[i]), y: sy(river[i]) };
          const len = Math.max(1, (b.x - a.x) ** 2 + (b.y - a.y) ** 2);
          const u = clamp(((x - a.x) * (b.x - a.x) + (y - a.y) * (b.y - a.y)) / len, 0, 1);
          d = Math.min(d, Math.hypot(lerp(a.x, b.x, u) - x, lerp(a.y, b.y, u) - y));
        }
      }
      for (const stop of stops) {
        const p = at.get(stop.id);
        // The label under a pin and the picture beside it need more space than the pin.
        const side = sides.get(stop.id);
        d = Math.min(d, Math.hypot((sx(p) - x) * 0.55, sy(p) + 40 - y) - 40);
        if (stop.landmark) d = Math.min(d, Math.hypot(sx(p) + side * 130 - x, sy(p) - 30 - y) - 60);
      }
      return d;
    }

    function drawScenery() {
      const items = [];
      eachCell(150, 5, 101, (p, alpha, pick, tone) => {
        if (!onLand(p.x, p.y)) return;
        const x = sx(p);
        const y = sy(p);
        if (x < -90 || x > w + 90 || y < -20 || y > h + 90) return;
        const open = clamp((clearance(x, y - 18) - 48) / 26, 0, 1);
        if (open * alpha < 0.02) return;
        const kind = pick < 0.4 ? 'tree' : pick < 0.62 ? 'pine' : pick < 0.8 ? 'hill' : pick < 0.9 ? 'home' : 'bush';
        items.push({ x, y, kind, alpha: open * alpha, tone: Math.floor(tone * 3) % 3, size: 0.85 + tone * 0.45 });
      });
      items.sort((a, b) => a.y - b.y);
      for (const item of items) {
        ctx.save();
        ctx.translate(item.x, item.y);
        ctx.scale(item.size, item.size);
        ctx.globalAlpha = item.alpha * 0.18;
        disc(ctx, INK, 0, 1, item.kind === 'hill' ? 58 : 22, 6, false);
        ctx.globalAlpha = item.alpha;
        pen(ctx, 3);
        ctx.strokeStyle = 'rgba(91,70,54,0.72)';
        scenery(ctx, item.kind, item.tone);
        ctx.restore();
      }
    }

    function drawRoute(index, done, opacity) {
      const path = paths[index];
      const leg = legs[index];
      const color = PIN_COLORS[index % PIN_COLORS.length];
      ctx.save();
      ctx.globalAlpha = opacity;
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      trace(path.points);
      ctx.setLineDash([2, 22]);
      ctx.strokeStyle = 'rgba(91,70,54,0.55)';
      ctx.lineWidth = 9;
      ctx.stroke();
      ctx.setLineDash([]);
      if (done > 0.001) {
        const stopAt = path.total * done;
        const travelled = path.points.filter((_, i) => path.lengths[i] < stopAt);
        travelled.push(along(path, stopAt));
        if (leg.mode === 'plane') {
          trace(travelled);
          ctx.setLineDash([24, 18]);
          ctx.strokeStyle = color;
          ctx.lineWidth = 9;
          ctx.stroke();
        } else {
          trace(travelled);
          ctx.strokeStyle = INK;
          ctx.lineWidth = 24;
          ctx.stroke();
          trace(travelled);
          ctx.strokeStyle = leg.mode === 'train' ? CREAM : color;
          ctx.lineWidth = 16;
          ctx.stroke();
          trace(travelled);
          ctx.lineCap = 'butt';
          ctx.setLineDash(leg.mode === 'train' ? [14, 14] : [18, 16]);
          ctx.strokeStyle = leg.mode === 'train' ? color : CREAM;
          ctx.lineWidth = leg.mode === 'train' ? 16 : 3.5;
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
      const size = 1.35 * (state.vehicleScale || 1);
      const spacing = (98 * size) / cam.scale;
      const head = path.total * state.legProgress;
      const heading = path.points[path.points.length - 1].x >= path.points[0].x ? 1 : -1;
      const cars = leg.mode === 'train' ? [2, 1, 0] : [0];
      for (const n of cars) {
        const d = head - n * spacing;
        if (d < 0 && n) continue;
        const p = along(path, d);
        const ahead = along(path, d + spacing * 0.5);
        const back = along(path, d - spacing * 0.5);
        const lean = Math.atan2((ahead.y - back.y) * heading, Math.max(1e-9, (ahead.x - back.x) * heading));
        const bob = Math.sin(state.t * 13 + n * 1.3) * (leg.mode === 'plane' ? 4 : 2);
        ctx.save();
        ctx.globalAlpha = show * (n ? clamp(d / (spacing * 0.4), 0, 1) : 1);
        ctx.translate(sx(p), sy(p));
        ctx.fillStyle = 'rgba(91,70,54,0.22)';
        ctx.beginPath();
        ctx.ellipse(0, leg.mode === 'plane' ? 74 : 8, 52 * size, 9 * size, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.scale(heading, 1);
        // Carriages stay on their track however steep it is; a lone car or plane only tips.
        const tip = leg.mode === 'train' ? 1.4 : 0.6;
        ctx.rotate(clamp(lean, -tip, tip));
        ctx.translate(0, bob + (leg.mode === 'plane' ? 20 : 6));
        ctx.scale(size, size);
        if (leg.mode === 'train') trainCar(ctx, n === 0);
        else if (leg.mode === 'plane') drawPlane(ctx);
        else if (leg.mode === 'ship') drawShip(ctx);
        else drawCar(ctx);
        ctx.restore();
      }
      if (leg.mode !== 'plane') {
        const tail = along(path, head - spacing * (cars.length - 0.35));
        for (let k = 0; k < 3; k += 1) {
          const age = (state.t * 1.6 + k / 3) % 1;
          ctx.save();
          ctx.globalAlpha = show * (1 - age) * 0.8;
          pen(ctx, 2.5);
          disc(ctx, '#FFFFFF', sx(tail) - heading * age * 46, sy(tail) - 14 - age * 30, 7 + age * 13);
          ctx.restore();
        }
      }
    }

    /** A name or picture leaves the frame with its pin instead of sticking to the edge. */
    function inFrame(p) {
      return clamp(Math.min(sx(p), w - sx(p), sy(p), h - sy(p)) / 60 + 0.5, 0, 1);
    }

    function drawLandmark(stop, t) {
      const event = events.get(stop.id);
      const draw = LANDMARKS[stop.landmark];
      if (!draw || !event) return;
      const u = (t - event.pop) / 0.5;
      if (u <= 0) return;
      const p = at.get(stop.id);
      const seen = inFrame(p);
      if (!seen) return;
      const grow = outBack(u) * 1.12 * (tall ? 1.1 : 1);
      const x = clamp(sx(p) + sides.get(stop.id) * 138, 110, w - 110);
      ctx.save();
      ctx.translate(x, sy(p) + 18);
      ctx.save();
      ctx.globalAlpha = 0.2 * clamp(u, 0, 1) * seen;
      disc(ctx, INK, 0, 2, 78 * grow, 13, false);
      ctx.restore();
      ctx.globalAlpha = seen;
      ctx.rotate(Math.sin(t * 2.4) * 0.018);
      ctx.scale(grow, grow);
      pen(ctx, 4);
      draw(ctx);
      ctx.restore();
    }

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
      pen(ctx, 4);
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.bezierCurveTo(-8, -24, -31, -34, -31, -60);
      ctx.arc(0, -60, 31, Math.PI, 0);
      ctx.bezierCurveTo(31, -34, 8, -24, 0, 0);
      ctx.closePath();
      ctx.fillStyle = PIN_COLORS[index % PIN_COLORS.length];
      ctx.fill();
      ctx.stroke();
      disc(ctx, CREAM, 0, -60, 13);
      ctx.restore();

      const shown = outBack((u - 0.55) / 0.5);
      const seen = inFrame(p);
      if (u <= 0.55 || !seen) return;
      const name = stop.name || stop.localName || '';
      const local = route.bilingual && stop.localName && stop.localName !== name ? stop.localName : '';
      const big = tall ? 42 : 38;
      ctx.save();
      ctx.font = `700 ${big}px ${FONT}`;
      let width = ctx.measureText(name).width;
      ctx.font = `600 ${big * 0.68}px ${FONT}`;
      if (local) width = Math.max(width, ctx.measureText(local).width);
      width += 46;
      const height = local ? big * 2.25 : big * 1.6;
      const half = width / 2;
      const next = beside.has(stop.id);
      const lx = clamp(next ? x - sides.get(stop.id) * (half + 52) : x, half + 24, w - half - 24);
      const ly = next ? y - 74 - height / 2 : above.has(stop.id) ? Math.max(y - 134 - height, 24) : Math.min(y + 24, h - height - 24);
      ctx.translate(lx, ly);
      ctx.scale(shown, shown);
      ctx.globalAlpha = seen;
      pen(ctx, 4);
      ctx.save();
      ctx.globalAlpha = 0.18 * seen;
      ctx.beginPath();
      ctx.roundRect(-half + 4, 7, width, height, 18);
      ctx.fillStyle = INK;
      ctx.fill();
      ctx.restore();
      box(ctx, CREAM, -half, 0, width, height, 18);
      ctx.fillStyle = INK;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.font = `700 ${big}px ${FONT}`;
      ctx.fillText(name, 0, local ? height * 0.35 : height * 0.53);
      if (local) {
        ctx.font = `600 ${big * 0.68}px ${FONT}`;
        ctx.fillStyle = '#A9653F';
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
        ctx.translate(drift - 250, lane);
        ctx.save();
        ctx.translate(16, 46);
        ctx.globalAlpha = 0.1;
        cloud(ctx, size);
        ctx.fillStyle = INK;
        ctx.fill();
        ctx.restore();
        ctx.globalAlpha = 0.94;
        cloud(ctx, size);
        ctx.fillStyle = '#FFFFFF';
        ctx.fill();
        ctx.strokeStyle = 'rgba(91,70,54,0.35)';
        ctx.lineWidth = 3;
        ctx.stroke();
        ctx.restore();
      }
    }

    async function init() {
      if (document.fonts && document.fonts.ready) await document.fonts.ready;
    }

    async function renderFrame(state) {
      const t = state.t;
      cam = cameraAt(t);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.globalAlpha = 1;
      drawGround();
      drawScenery();
      drawClouds(t);
      const completed = new Set(state.completedLegIndices || []);
      legs.forEach((leg, i) => {
        const current = i === state.legIndex && state.phase === 'travel';
        const done = completed.has(i) && !current ? 1 : current ? state.legProgress : 0;
        const known = events.get(leg.toId).drop;
        const opacity = i < state.legIndex || completed.has(i) ? 1 : clamp((t - known) / 0.5, 0, 1);
        if (opacity > 0) drawRoute(i, done, opacity);
      });
      const order = stops.map((stop, i) => [stop, i]).sort((a, b) => at.get(a[0].id).y - at.get(b[0].id).y);
      order.forEach(([stop]) => drawLandmark(stop, t));
      order.forEach(([stop, i]) => drawPin(stop, i, t));
      drawVehicle(state);
      await new Promise((resolve) => requestAnimationFrame(() => resolve()));
    }

    return { init, renderFrame, spanKm, world };
  }

  window.TravelMapCartoon = { create, landmarks: Object.keys(LANDMARKS) };
})();
