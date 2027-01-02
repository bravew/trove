/* The real map under the cartoon: land, water, borders and town names.
 *
 * Shapes come from `route.cartoon.geo` (see scripts/lib/basemap.mjs), already in
 * the map's flat units here. Nothing is invented: with no data, nothing is drawn.
 */
(function () {
  'use strict';

  // Small type and few names: the route is the subject, the names are background.
  const TOWN_FONT = 18;
  const BORDER_FONT = 17;
  const MAX_TOWNS = 8;
  const MAX_BORDER_NAMES = 4;
  const TERRAIN_FONT = 19;
  const MAX_TERRAIN_NAMES = 3;
  const TOWN_ROOM = 40;
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

  function box(points) {
    const b = [Infinity, Infinity, -Infinity, -Infinity];
    for (const p of points) {
      b[0] = Math.min(b[0], p.x);
      b[1] = Math.min(b[1], p.y);
      b[2] = Math.max(b[2], p.x);
      b[3] = Math.max(b[3], p.y);
    }
    return b;
  }

  function within(ring, x, y) {
    let inside = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i, i += 1) {
      const a = ring[i];
      const b = ring[j];
      if (a.y > y !== b.y > y && x < ((b.x - a.x) * (y - a.y)) / (b.y - a.y) + a.x) inside = !inside;
    }
    return inside;
  }

  function distanceTo(line, x, y) {
    let best = Infinity;
    for (let i = 1; i < line.length; i += 1) {
      const a = line[i - 1];
      const b = line[i];
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const u = clamp(((x - a.x) * dx + (y - a.y) * dy) / (dx * dx + dy * dy || 1), 0, 1);
      best = Math.min(best, Math.hypot(a.x + dx * u - x, a.y + dy * u - y));
    }
    return best;
  }

  /** `toMap(lat, lng)` gives flat map units. */
  function prepare(geo, toMap) {
    if (!geo) return null;
    const convert = (points) => points.map(([lng, lat]) => toMap(lat, lng));
    const boxed = (points) => ({ points, box: box(points) });
    return {
      land: (geo.land || []).map((ring) => boxed(convert(ring))),
      lakes: (geo.lakes || []).map((ring) => boxed(convert(ring))),
      terrain: (geo.terrain || []).map((t) => ({ kind: t.kind, name: t.name || '', ...boxed(convert(t.points)) })),
      peaks: (geo.peaks || []).map((p) => ({ ...p, ...toMap(p.lat, p.lng) })),
      rivers: (geo.rivers || []).map((r) => ({ ...r, ...boxed(convert(r.points)) })),
      borders: (geo.borders || []).map((b) => ({ ...b, ...boxed(convert(b.points)) })),
      places: (geo.places || []).map((p) => ({ ...p, ...toMap(p.lat, p.lng) })),
    };
  }

  const holds = (shape, x, y, pad = 0) =>
    x >= shape.box[0] - pad && x <= shape.box[2] + pad && y >= shape.box[1] - pad && y <= shape.box[3] + pad;
  const areaAt = (shapes, x, y) => shapes.some((s) => holds(s, x, y) && within(s.points, x, y));

  /** Where regions overlap, the earlier kind wins. */
  const TERRAIN_ORDER = ['alpine', 'mountains', 'desert', 'wetland', 'highland', 'hills', 'plateau', 'basin', 'plain', 'tundra'];
  /** Which token tints the ground of each kind. */
  const TERRAIN_TINT = {
    alpine: 'mountains', mountains: 'mountains', hills: 'mountains', desert: 'desert', highland: 'plateau', plateau: 'plateau',
    basin: 'plain', plain: 'plain', wetland: 'wetland', tundra: 'tundra',
  };

  function terrainAt(map, x, y) {
    let best = null;
    for (const t of map.terrain) {
      if (best !== null && TERRAIN_ORDER.indexOf(t.kind) >= TERRAIN_ORDER.indexOf(best)) continue;
      if (holds(t, x, y) && within(t.points, x, y)) best = t.kind;
    }
    return best;
  }

  /** Each region's ground is tinted on dry land, with a soft edge. */
  function drawTerrain(ctx, map, { sx, sy, theme }) {
    if (!map.terrain.length) return;
    ctx.save();
    if (map.land.length) {
      ctx.beginPath();
      for (const ring of map.land) {
        ring.points.forEach((p, i) => (i ? ctx.lineTo(sx(p), sy(p)) : ctx.moveTo(sx(p), sy(p))));
        ctx.closePath();
      }
      ctx.clip();
    }
    ctx.lineJoin = 'round';
    const Theme = window.TravelMapCartoonTheme;
    const order = [...map.terrain].sort((a, b) => TERRAIN_ORDER.indexOf(b.kind) - TERRAIN_ORDER.indexOf(a.kind));
    for (const region of order) {
      const colour = theme.colors[TERRAIN_TINT[region.kind]];
      path(ctx, region.points, sx, sy);
      ctx.closePath();
      for (const [width, alpha] of [[44, 0.16], [22, 0.2]]) {
        ctx.strokeStyle = Theme.fade(colour, alpha);
        ctx.lineWidth = width;
        ctx.stroke();
      }
      ctx.fillStyle = Theme.fade(colour, 0.72);
      ctx.fill();
    }
    ctx.restore();
  }

  /**
   * A few region names, each level and fixed, placed once where the whole route is
   * in view. Mountains and deserts come before plains.
   */
  function layoutTerrainNames(terrain, { scale, view, size, measure, taken, onRoute }) {
    const used = [...taken];
    const chosen = [];
    const seen = { x: size.w / 2 / view.scale, y: size.h / 2 / view.scale };
    const area = (t) => (t.box[2] - t.box[0]) * (t.box[3] - t.box[1]);
    const order = terrain.filter((t) => t.name).sort((a, b) => TERRAIN_ORDER.indexOf(a.kind) - TERRAIN_ORDER.indexOf(b.kind) || area(b) - area(a));
    for (const region of order) {
      if (chosen.length >= MAX_TERRAIN_NAMES) break;
      const text = region.name.toUpperCase();
      if (chosen.some((c) => c.text === text)) continue;
      const width = measure(region.name) + 12;
      const height = TERRAIN_FONT + 10;
      // The visible part of the region, and points across it from the middle outwards.
      const left = Math.max(region.box[0], view.x - seen.x * 0.85);
      const right = Math.min(region.box[2], view.x + seen.x * 0.85);
      const top = Math.max(region.box[1], view.y - seen.y * 0.75);
      const bottom = Math.min(region.box[3], view.y + seen.y * 0.8);
      if (left >= right || top >= bottom) continue;
      const steps = [0.5, 0.35, 0.65, 0.2, 0.8];
      const spots = steps.flatMap((u) => steps.map((v) => [left + (right - left) * u, top + (bottom - top) * v]));
      for (const [mx, my] of spots) {
        if (!within(region.points, mx, my)) continue;
        const b = [mx * scale - width / 2, my * scale - height / 2, mx * scale + width / 2, my * scale + height / 2];
        if (onRoute(b) || used.some((o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1])) continue;
        used.push(b);
        chosen.push({ text, x: mx, y: my, width, height });
        break;
      }
    }
    return chosen;
  }

  function drawTerrainNames(ctx, names, { w, h, sx, sy, theme }) {
    for (const name of names) {
      const x = sx(name);
      const y = sy(name);
      const seen = clamp(Math.min(x - name.width / 2, w - x - name.width / 2, y, h - y) / 30, 0, 1);
      if (!seen) continue;
      ctx.save();
      ctx.globalAlpha = seen * 0.85;
      ctx.font = `italic 700 ${TERRAIN_FONT}px ${theme.fonts.label}`;
      ctx.letterSpacing = '4px';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.lineJoin = 'round';
      ctx.lineWidth = 4;
      ctx.strokeStyle = 'rgb(255 255 255 / 0.75)';
      ctx.strokeText(name.text, x, y);
      ctx.fillStyle = 'rgb(112 82 48)';
      ctx.fillText(name.text, x, y);
      ctx.restore();
    }
  }

  /** Whether dry land with no river or border is at this map point, `pad` map units around. */
  function isOpen(map, x, y, pad) {
    if (map.land.length && !areaAt(map.land, x, y)) return false;
    if (areaAt(map.lakes, x, y)) return false;
    return ![...map.rivers, ...map.borders, ...map.lakes].some((s) => holds(s, x, y, pad) && distanceTo(s.points, x, y) < pad);
  }

  function path(ctx, points, sx, sy) {
    ctx.beginPath();
    points.forEach((p, i) => (i ? ctx.lineTo(sx(p), sy(p)) : ctx.moveTo(sx(p), sy(p))));
  }

  /** A river narrows to nothing over its last stretch where it ends on dry land. */
  function river(ctx, r, width, color, sx, sy, fade) {
    const points = r.points.map((p) => ({ x: sx(p), y: sy(p) }));
    ctx.strokeStyle = color;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    if (!r.taperStart && !r.taperEnd) {
      path(ctx, r.points, sx, sy);
      ctx.lineWidth = width;
      ctx.stroke();
      return;
    }
    const lengths = [0];
    for (let i = 1; i < points.length; i += 1) {
      lengths.push(lengths[i - 1] + Math.hypot(points[i].x - points[i - 1].x, points[i].y - points[i - 1].y));
    }
    const total = lengths[lengths.length - 1];
    for (let i = 1; i < points.length; i += 1) {
      const a = points[i - 1];
      const b = points[i];
      const steps = Math.max(1, Math.ceil((lengths[i] - lengths[i - 1]) / 12));
      for (let k = 0; k < steps; k += 1) {
        const s = lengths[i - 1] + ((lengths[i] - lengths[i - 1]) * (k + 0.5)) / steps;
        let size = 1;
        if (r.taperStart) size = Math.min(size, s / fade);
        if (r.taperEnd) size = Math.min(size, (total - s) / fade);
        ctx.beginPath();
        ctx.moveTo(a.x + ((b.x - a.x) * k) / steps, a.y + ((b.y - a.y) * k) / steps);
        ctx.lineTo(a.x + ((b.x - a.x) * (k + 1)) / steps, a.y + ((b.y - a.y) * (k + 1)) / steps);
        ctx.lineWidth = Math.max(0.6, width * clamp(size, 0, 1));
        ctx.stroke();
      }
    }
  }

  function drawGround(ctx, map, { w, h, sx, sy, land, theme }) {
    const islands = map.land.length;
    ctx.fillStyle = islands ? theme.colors.sea : land;
    ctx.fillRect(0, 0, w, h);
    ctx.lineJoin = 'round';
    for (const ring of map.land) {
      path(ctx, ring.points, sx, sy);
      ctx.closePath();
      ctx.strokeStyle = 'rgba(255,255,255,0.55)';
      ctx.lineWidth = 22;
      ctx.stroke();
      ctx.fillStyle = land;
      ctx.fill();
      ctx.strokeStyle = theme.colors.coast;
      ctx.lineWidth = 3;
      ctx.stroke();
    }
  }

  function drawWater(ctx, map, { sx, sy, theme }) {
    const { sea, shore } = theme.colors;
    for (const r of map.rivers) river(ctx, r, 15, shore, sx, sy, 150);
    for (const lake of map.lakes) {
      path(ctx, lake.points, sx, sy);
      ctx.closePath();
      ctx.lineJoin = 'round';
      ctx.strokeStyle = 'rgba(255,255,255,0.7)';
      ctx.lineWidth = 14;
      ctx.stroke();
      ctx.fillStyle = sea;
      ctx.fill();
      ctx.strokeStyle = shore;
      ctx.lineWidth = 3.5;
      ctx.stroke();
    }
    for (const r of map.rivers) river(ctx, r, 9.5, sea, sx, sy, 150);
  }

  function drawBorders(ctx, map, { sx, sy, unit = 1, theme }) {
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    for (const border of map.borders) {
      const country = border.kind === 'country';
      path(ctx, border.points, sx, sy);
      ctx.strokeStyle = 'rgba(255,248,231,0.85)';
      ctx.lineWidth = country ? 13 : 9;
      ctx.stroke();
      ctx.setLineDash((country ? theme.borderDash : [12, 11]).map((d) => d * unit));
      ctx.strokeStyle = country ? theme.colors.border : window.TravelMapCartoonTheme.fade(theme.colors.border, 0.75);
      ctx.lineWidth = country ? 5 : 3.5;
      ctx.stroke();
      ctx.setLineDash([]);
    }
  }

  /**
   * Choose, once, a few border names and where each stays for the whole film:
   * level, on its border, at the clear spot nearest the route. Countries come first.
   */
  function layoutBorderNames(borders, { scale, measure, taken, onRoute, fromRoute, provinces }) {
    const spots = new Map();
    for (const border of borders) {
      if (new Set(border.names).size < 2 || (border.kind !== 'country' && !provinces)) continue;
      const text = border.names.join('  |  ').toUpperCase();
      const list = spots.get(text) || spots.set(text, []).get(text);
      for (let i = 1; i < border.points.length; i += 1) {
        const x = (border.points[i - 1].x + border.points[i].x) / 2;
        const y = (border.points[i - 1].y + border.points[i].y) / 2;
        list.push({ text, x, y, country: border.kind === 'country', d: fromRoute(x, y) });
      }
    }
    const nearest = [...spots.values()]
      .map((list) => list.sort((a, b) => a.d - b.d))
      .filter((list) => list.length)
      .sort((a, b) => Number(b[0].country) - Number(a[0].country) || a[0].d - b[0].d);
    const used = [...taken];
    const chosen = [];
    for (const list of nearest) {
      const width = measure(list[0].text) + 12;
      const height = BORDER_FONT + 10;
      for (const spot of list) {
        const x = spot.x * scale;
        const y = spot.y * scale;
        const b = [x - width / 2, y - height / 2, x + width / 2, y + height / 2];
        if (onRoute(b) || used.some((o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1])) continue;
        used.push(b);
        chosen.push({ text: spot.text, x: spot.x, y: spot.y, width, height });
        break;
      }
      if (chosen.length >= MAX_BORDER_NAMES) break;
    }
    return chosen;
  }

  function drawBorderNames(ctx, names, { w, h, sx, sy, theme }) {
    for (const name of names) {
      const x = sx(name);
      const y = sy(name);
      const seen = clamp(Math.min(x - name.width / 2, w - x - name.width / 2, y, h - y) / 30, 0, 1);
      if (!seen) continue;
      ctx.save();
      ctx.globalAlpha = seen;
      ctx.font = `700 ${BORDER_FONT}px ${theme.fonts.label}`;
      ctx.letterSpacing = `${theme.tracking}px`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.lineJoin = 'round';
      ctx.lineWidth = 5;
      ctx.strokeStyle = 'rgb(255 255 255 / 0.9)';
      ctx.strokeText(name.text, x, y);
      ctx.fillStyle = theme.colors.border;
      ctx.fillText(name.text, x, y);
      ctx.restore();
    }
  }

  /**
   * Choose, once, which towns get a name and on which side of its dot, so that
   * no name covers a stop, a city icon, another name or the route.
   * Boxes are pixels at `scale`.
   */
  function layoutPlaces(places, { scale, measure, taken, onRoute }) {
    const chosen = [];
    const used = [...taken];
    const clash = (b) => used.some((o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1]);
    for (const place of places) {
      const x = place.x * scale;
      const y = place.y * scale;
      const width = measure(place.name) + 18;
      const height = TOWN_FONT + 10;
      const dot = [x - 9, y - 9, x + 9, y + 9];
      if (clash(dot)) continue;
      // Named towns keep their distance from one another.
      if (chosen.some((c) => Math.hypot(c.x * scale - x, c.y * scale - y) < TOWN_ROOM * 2)) continue;
      const sides = [
        [0, 30],
        [0, -30],
        [width / 2 + 13, 0],
        [-width / 2 - 13, 0],
        // Further out and cornerwise, for a town the line runs straight through.
        [width / 2 + 4, 40],
        [-width / 2 - 4, -40],
        [width / 2 + 4, -40],
        [-width / 2 - 4, 40],
        [0, 54],
        [0, -54],
      ];
      for (const [dx, dy] of sides) {
        const b = [x + dx - width / 2, y + dy - height / 2, x + dx + width / 2, y + dy + height / 2];
        if (clash(b) || onRoute(b)) continue;
        used.push(b, dot);
        chosen.push({ ...place, dx, dy, width, height });
        break;
      }
      if (chosen.length >= MAX_TOWNS) break;
    }
    return chosen;
  }

  /** Town names. One the route passes lights up as the vehicle reaches it. */
  /** Draws the places and returns the boxes their names fill. */
  function drawPlaces(ctx, places, { w, h, sx, sy, theme, reached }) {
    const Theme = window.TravelMapCartoonTheme;
    const boxes = [];
    for (const place of places) {
      const x = sx(place);
      const y = sy(place);
      const cx = x + place.dx;
      const cy = y + place.dy;
      const edge = Math.min(cx - place.width / 2, w - cx - place.width / 2, cy - place.height / 2, h - cy - place.height / 2);
      const seen = clamp(edge / 30, 0, 1);
      if (!seen) continue;
      const lit = reached(place);
      const pop = 1 + 0.16 * Math.sin(Math.PI * clamp(lit, 0, 1));
      ctx.save();
      ctx.globalAlpha = seen;
      Theme.dot(ctx, theme, x, y, pop, lit > 0);
      ctx.translate(cx, cy);
      ctx.scale(pop, pop);
      Theme.town(ctx, theme, place.name, TOWN_FONT, place.width, place.height, lit > 0);
      ctx.restore();
      boxes.push({ x: cx - (place.width * pop) / 2, y: cy - (place.height * pop) / 2, w: place.width * pop, h: place.height * pop });
    }
    return boxes;
  }

  window.TravelMapCartoonGeo = { prepare, isOpen, areaAt, terrainAt, drawTerrain, TERRAIN_FONT, layoutTerrainNames, drawTerrainNames, drawGround, drawWater, drawBorders, layoutBorderNames, drawBorderNames, TOWN_FONT, BORDER_FONT, layoutPlaces, drawPlaces };
})();
