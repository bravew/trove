/* Cartoon art: the SVG drawings, where the scenery stands, and the city icons.
 *
 * Scenery is laid out once per square of the map, in clusters, and a drawing is
 * only placed where its box is clear of every other drawing and of whatever the
 * map says is there (water, route, names). The same route gives the same picture.
 */
(function () {
  'use strict';

  const CHUNK = 960;
  const GAP = 7;

  /** Cities with their own skyline. A stop within `km` of one uses it. */
  const CITIES = [
    { name: 'toronto', lat: 43.6487, lng: -79.3854, km: 15, art: ['cn-tower', 'rogers-centre', 'towers-tall'] },
    { name: 'london-ontario', lat: 42.9837, lng: -81.2497, km: 10, art: ['one-london-place', 'st-peters', 'courthouse', 'towers-low'] },
  ];

  /** Where each drawing of a city stands, relative to the middle of its base. */
  const SPOTS = {
    1: [[0, 0, 0.92]],
    2: [[-18, 0, 0.86], [28, 8, 0.72]],
    3: [[-2, -8, 0.86], [28, 10, 0.7], [-32, 4, 0.66]],
    4: [[2, -12, 0.84], [-34, 6, 0.64], [35, 11, 0.62], [28, -16, 0.58]],
  };

  function cityArt(stop) {
    if (Array.isArray(stop.landmarks) && stop.landmarks.length) return stop.landmarks.slice(0, 4);
    if (stop.landmark && stop.landmark !== 'city') return null;
    const city = CITIES.find(
      (c) => Math.hypot((stop.lat - c.lat) * 110.57, (stop.lng - c.lng) * 111.32 * Math.cos((c.lat * Math.PI) / 180)) <= c.km
    );
    if (city) return city.art;
    return stop.landmark === 'city' ? ['downtown'] : null;
  }

  const CITY_SIZE = 1.2;

  /** The drawings of a city as `{ name, x, y, scale }`, back to front, with the box around them. */
  function cityGroup(names, art) {
    const spots = SPOTS[names.length] || SPOTS[1];
    const parts = names
      .map((name, i) => ({ name, x: spots[i][0] * CITY_SIZE, y: spots[i][1] * CITY_SIZE, scale: spots[i][2] * CITY_SIZE }))
      .filter((part) => art[part.name])
      .sort((a, b) => a.y - b.y);
    const box = [Infinity, Infinity, -Infinity, -Infinity];
    for (const part of parts) {
      const b = art[part.name];
      box[0] = Math.min(box[0], part.x + b.x * part.scale);
      box[1] = Math.min(box[1], part.y + b.y * part.scale);
      box[2] = Math.max(box[2], part.x + (b.x + b.w) * part.scale);
      box[3] = Math.max(box[3], part.y + (b.y + b.h) * part.scale);
    }
    // The paving under them, a little wider than the buildings' feet.
    const ground = { x: (box[0] + box[2]) / 2, y: 4, rx: (box[2] - box[0]) / 2 + 6, ry: 22 };
    box[0] = Math.min(box[0], ground.x - ground.rx);
    box[2] = Math.max(box[2], ground.x + ground.rx);
    box[3] = Math.max(box[3], ground.y + ground.ry + 6);
    return { parts, box, ground };
  }

  /** `restyle` redraws each drawing's SVG in the map's style. */
  async function load(base = '/_travelmap/cartoon', colour = null, restyle = null) {
    const art = await (await fetch(`${base}/art.json`)).json();
    const images = {};
    await Promise.all(
      Object.keys(art).map(async (name) => {
        const image = new Image();
        if (restyle || colour) {
          const svg = await (await fetch(`${base}/${name}.svg`)).text();
          const styled = restyle ? restyle(svg) : svg.replace(/#[0-9a-f]{6}\b/gi, (hex) => colour(hex));
          image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(styled)}`;
        } else image.src = `${base}/${name}.svg`;
        await image.decode();
        images[name] = image;
      })
    );
    return { art, images };
  }

  /** Draw `name` standing on the current origin. */
  function stamp(ctx, { art, images }, name, x = 0, y = 0, scale = 1) {
    const b = art[name];
    if (b) ctx.drawImage(images[name], x + b.x * scale, y + b.y * scale, b.w * scale, b.h * scale);
  }

  const overlaps = (a, b) => a[0] < b[2] && a[2] > b[0] && a[1] < b[3] && a[3] > b[1];

  /** The box a drawing covers, without the soft margin its shadow falls in. */
  function footprint(art, name, x, y, scale) {
    const b = art[name];
    return [x + b.x * scale * 0.9, y + b.y * scale, x + (b.x + b.w) * scale * 0.9, y + 6 * scale];
  }

  const CLUSTERS = {
    forest: { names: ['tree1', 'tree2', 'tree3'], count: [3, 7], spread: 95 },
    pines: { names: ['pine1', 'pine2', 'pine3'], count: [3, 7], spread: 90 },
    grove: { names: ['grove', 'bush', 'tree1'], count: [1, 3], spread: 80 },
    farm: { names: ['farm', 'tree3', 'bush', 'house3'], count: [2, 3], spread: 95 },
    hills: { names: ['hill1', 'hill2', 'pine2', 'bush'], count: [2, 4], spread: 110 },
    village: { names: ['house1', 'house2', 'house3', 'hamlet', 'tree2'], count: [3, 7], spread: 100 },
    mountains: { names: ['mountain1', 'mountain2', 'pine1', 'pine3'], count: [2, 5], spread: 130, lead: true },
    alpine: { names: ['peak1', 'peak2', 'mountain1', 'pine2'], count: [2, 4], spread: 125, lead: true },
    highland: { names: ['peak2', 'mesa1', 'rocks', 'pine3', 'mesa2'], count: [1, 3], spread: 120 },
    plateau: { names: ['mesa1', 'mesa2', 'rocks', 'shrub'], count: [1, 3], spread: 115, lead: true },
    desert: { names: ['dune1', 'dune2', 'dune1', 'dune2', 'rocks', 'shrub', 'camel'], count: [2, 5], spread: 125, lead: true },
    cactus: { names: ['dune2', 'cactus', 'cactus', 'rocks', 'mesa2', 'shrub'], count: [2, 5], spread: 120 },
    plain: { names: ['field', 'paddy', 'field', 'farm', 'tree1', 'house1'], count: [2, 4], spread: 120 },
    basin: { names: ['paddy', 'paddy', 'field', 'grove', 'bush'], count: [2, 4], spread: 115 },
    wetland: { names: ['reeds', 'reeds', 'bush'], count: [2, 5], spread: 100 },
    tundra: { names: ['drift', 'pine2', 'rocks', 'drift'], count: [2, 4], spread: 110 },
  };

  /** What may fill a square of country with no named terrain, by a hash in 0..1. */
  const COUNTRY = [[0.28, 'forest'], [0.44, 'pines'], [0.6, 'grove'], [0.74, 'farm'], [0.86, 'hills']];

  /** The drawings that say what a region is. `u` in 0..1 picks one. */
  const SYMBOLS = {
    alpine: ['peak1', 'peak2'],
    mountains: ['mountain1', 'mountain2'],
    highland: ['peak2', 'mesa1', 'mesa2'],
    plateau: ['mesa1', 'mesa2'],
    hills: ['hill1', 'hill2'],
    desert: ['dune1', 'dune2', 'dune1', 'dune2', 'camel'],
    cactus: ['dune2', 'cactus', 'mesa2', 'cactus'],
    plain: ['field', 'paddy', 'field'],
    basin: ['paddy', 'field', 'paddy'],
    wetland: ['reeds'],
    tundra: ['drift'],
  };

  function symbol(kind, americas, u) {
    const names = SYMBOLS[kind === 'desert' && americas ? 'cactus' : kind];
    return names ? names[Math.floor(u * names.length)] : null;
  }

  /**
   * The scenery of one square of the map. Coordinates are pixels at the layout's
   * scale. `at(x, y)` says what is there: 'town', 'sea', a kind of terrain or
   * 'country'. `clear(box, sea)` says whether a drawing may stand in that box.
   * `americas` puts cactus in the deserts, which Asia and Africa do not have.
   */
  function layoutChunk(art, i, j, hash, at, clear, americas = false) {
    const left = i * CHUNK;
    const top = j * CHUNK;
    const placed = [];
    const put = (name, x, y, scale, sea) => {
      if (!art[name]) return false;
      const box = footprint(art, name, x, y, scale);
      if (box[0] < left || box[2] > left + CHUNK || box[1] < top || box[3] > top + CHUNK) return false;
      const roomy = [box[0] - GAP, box[1] - GAP, box[2] + GAP, box[3] + GAP];
      if (placed.some((other) => overlaps(roomy, other.box)) || !clear(box, sea)) return false;
      placed.push({ name, x, y, scale, box });
      return true;
    };
    // Cluster centres on a jittered grid, so that country is neither even nor bare.
    const cell = CHUNK / 4;
    for (let n = 0; n < 16; n += 1) {
      const cx = left + ((n % 4) + 0.2 + 0.6 * hash(i, j, n * 11 + 1)) * cell;
      const cy = top + (Math.floor(n / 4) + 0.2 + 0.6 * hash(i, j, n * 11 + 2)) * cell;
      const where = at(cx, cy);
      const pick = hash(i, j, n * 11 + 3);
      // The open sea is mostly bare: a few waves, and now and then a whale or a sail.
      if (where === 'sea') {
        const name = pick < 0.08 ? 'whale' : pick < 0.18 ? 'sailboat' : pick < 0.66 ? 'waves' : null;
        if (name) put(name, cx, cy, 0.8 + hash(i, j, n * 11 + 4) * 0.3, true);
        continue;
      }
      let kind =
        where === 'town' ? 'village'
        : where === 'country' ? (COUNTRY.find(([under]) => pick < under) || [])[1]
        : where;
      if (kind === 'desert' && americas) kind = 'cactus';
      if (!kind) continue;
      const cluster = CLUSTERS[kind];
      const wanted = cluster.count[0] + Math.floor(hash(i, j, n * 11 + 4) * (cluster.count[1] - cluster.count[0] + 1));
      let made = 0;
      for (let tries = 0; tries < wanted * 6 && made < wanted; tries += 1) {
        const seed = n * 131 + tries;
        const angle = hash(i, seed, j) * Math.PI * 2;
        const reach = Math.sqrt(hash(j, seed, i)) * cluster.spread;
        // The first drawing of a farm or mountain cluster is the farm or mountain itself.
        const name = (kind === 'farm' || cluster.lead) && !made ? cluster.names[0] : cluster.names[Math.floor(hash(seed, i, j) * cluster.names.length)];
        if (kind === 'farm' && made && name === 'farm') continue;
        const scale = 0.72 + hash(seed, j, i) * 0.24;
        if (put(name, cx + Math.cos(angle) * reach, cy + Math.sin(angle) * reach * 0.7, scale)) made += 1;
      }
    }
    return placed.sort((a, b) => a.y - b.y);
  }

  window.TravelMapCartoonScenery = { CHUNK, CITIES, cityArt, cityGroup, footprint, layoutChunk, load, stamp, symbol };
})();
