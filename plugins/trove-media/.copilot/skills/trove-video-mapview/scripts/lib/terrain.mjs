/**
 * Ground heights from the public Terrain Tiles on AWS Open Data (Terrarium PNG, no key), the same
 * source the MapLibre engine draws its relief from. Only tile numbers are sent, never a coordinate.
 */
import zlib from 'node:zlib';

const TILE_URL = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium';
const TILE_PX = 256;

/** Decode the 8-bit, non-interlaced RGB or RGBA PNG that Terrarium tiles are. */
export function decodePng(buffer) {
  let offset = 8;
  let width = 0;
  let height = 0;
  let channels = 0;
  const data = [];
  while (offset < buffer.length) {
    const length = buffer.readUInt32BE(offset);
    const type = buffer.toString('latin1', offset + 4, offset + 8);
    const body = buffer.subarray(offset + 8, offset + 8 + length);
    if (type === 'IHDR') {
      width = body.readUInt32BE(0);
      height = body.readUInt32BE(4);
      channels = body[9] === 2 ? 3 : body[9] === 6 ? 4 : 0;
      if (body[8] !== 8 || !channels || body[12] !== 0) throw new Error('Unsupported PNG layout in a terrain tile.');
    } else if (type === 'IDAT') {
      data.push(body);
    }
    offset += 12 + length;
  }
  const raw = zlib.inflateSync(Buffer.concat(data));
  const stride = width * channels;
  const pixels = Buffer.alloc(stride * height);
  for (let y = 0; y < height; y += 1) {
    const filter = raw[y * (stride + 1)];
    for (let x = 0; x < stride; x += 1) {
      const left = x >= channels ? pixels[y * stride + x - channels] : 0;
      const up = y ? pixels[(y - 1) * stride + x] : 0;
      const corner = y && x >= channels ? pixels[(y - 1) * stride + x - channels] : 0;
      let guess = 0;
      if (filter === 1) guess = left;
      else if (filter === 2) guess = up;
      else if (filter === 3) guess = (left + up) >> 1;
      else if (filter === 4) {
        const p = left + up - corner;
        const pa = Math.abs(p - left);
        const pb = Math.abs(p - up);
        const pc = Math.abs(p - corner);
        guess = pa <= pb && pa <= pc ? left : pb <= pc ? up : corner;
      }
      pixels[y * stride + x] = (raw[y * (stride + 1) + 1 + x] + guess) & 255;
    }
  }
  return { width, height, channels, pixels };
}

/** A function giving the height in metres at (lat, lng). Tiles are fetched once and kept in memory. */
export function createElevationSampler({ zoom = 12, fetchImpl = fetch } = {}) {
  const tiles = new Map();
  const count = 2 ** zoom;

  function load(x, y) {
    const key = `${x}/${y}`;
    if (!tiles.has(key)) {
      tiles.set(
        key,
        (async () => {
          const res = await fetchImpl(`${TILE_URL}/${zoom}/${key}.png`, { signal: AbortSignal.timeout(20_000) });
          if (!res.ok) throw new Error(`Terrain tile request failed (HTTP ${res.status}).`);
          return decodePng(Buffer.from(await res.arrayBuffer()));
        })()
      );
    }
    return tiles.get(key);
  }

  return async function elevationAt(lat, lng) {
    const rad = (Math.max(-85, Math.min(85, lat)) * Math.PI) / 180;
    const fx = ((((lng + 180) / 360) % 1) + 1) % 1;
    const fy = (1 - Math.log(Math.tan(rad) + 1 / Math.cos(rad)) / Math.PI) / 2;
    const px = Math.floor(fx * count * TILE_PX);
    const py = Math.max(0, Math.min(count * TILE_PX - 1, Math.floor(fy * count * TILE_PX)));
    const tile = await load(Math.floor(px / TILE_PX), Math.floor(py / TILE_PX));
    const i = ((py % TILE_PX) * tile.width + (px % TILE_PX)) * tile.channels;
    return tile.pixels[i] * 256 + tile.pixels[i + 1] + tile.pixels[i + 2] / 256 - 32768;
  };
}
