/* Graphic styles of the cartoon map.
 *
 * A style is a colour rule applied both to the canvas and to the SVG drawings,
 * and a finish laid over the map (light, paper, pixels). Anything that should
 * stay on the ground is placed in map coordinates, so it does not swim when the
 * camera moves.
 */
(function () {
  'use strict';

  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const noise = (i, n) => {
    const x = Math.sin(i * 127.1 + n * 311.7) * 43758.5453;
    return x - Math.floor(x);
  };

  function toHsl(r, g, b) {
    const max = Math.max(r, g, b) / 255;
    const min = Math.min(r, g, b) / 255;
    const l = (max + min) / 2;
    const d = max - min;
    if (!d) return [0, 0, l];
    const s = d / (1 - Math.abs(2 * l - 1));
    const [x, y, z] = [r / 255, g / 255, b / 255];
    const h = max === x ? ((y - z) / d + 6) % 6 : max === y ? (z - x) / d + 2 : (x - y) / d + 4;
    return [h * 60, s, l];
  }

  function toRgb(h, s, l) {
    const a = s * Math.min(l, 1 - l);
    const channel = (n) => {
      const k = (n + h / 30) % 12;
      return Math.round(255 * (l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1))));
    };
    return [channel(0), channel(8), channel(4)];
  }

  // Each rule takes and returns [hue, saturation, lightness].
  const RULES = {
    // Saturated, cool shadows, navy line work.
    anime: (h, s, l) => {
      if (l < 0.38) return [228, 0.5, l * 0.86];
      if (h > 170 && h < 230) return [206, clamp(s * 1.35, 0, 0.95), l * 0.95];
      if (h > 70 && h < 160) return [h + 14, clamp(s * 1.3, 0, 0.85), l * 0.98];
      return [h, clamp(s * 1.25, 0, 1), l];
    },
    // Thin pigment on paper: muted and light, with soft brown lines.
    watercolor: (h, s, l) => [h, s * 0.82, l < 0.5 ? 0.22 + l * 0.75 : l + (1 - l) * 0.28],
    // An old printed map: everything in sepia, water a faded green-grey.
    vintage: (h, s, l) => {
      if (h > 170 && h < 235 && s > 0.3) return [160, 0.22, l * 1.02];
      if (h > 60 && h < 170) return [48, s * 0.55, l + (1 - l) * 0.08];
      return [h < 60 || h > 320 ? h * 0.7 + 8 : 32, s * 0.62, l];
    },
    pixel: (h, s, l) => [h, clamp(s * 1.2, 0, 1), l < 0.4 ? l * 0.8 : l],
  };

  const HEX = /^#([0-9a-f]{6})([0-9a-f]{2})?$/i;
  const RGBA = /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)$/i;

  function recolour(rule) {
    const seen = new Map();
    return (value) => {
      if (typeof value !== 'string') return value;
      let out = seen.get(value);
      if (out !== undefined) return out;
      const hex = HEX.exec(value);
      const rgba = hex ? null : RGBA.exec(value);
      if (!hex && !rgba) return value;
      const rgb = hex ? [0, 2, 4].map((i) => parseInt(hex[1].slice(i, i + 2), 16)) : rgba.slice(1, 4).map(Number);
      // White stays white: it is snow, foam and paper highlights.
      const next = Math.min(...rgb) > 250 ? rgb : toRgb(...rule(...toHsl(...rgb)));
      out = hex
        ? `#${next.map((v) => v.toString(16).padStart(2, '0')).join('')}${hex[2] || ''}`
        : `rgba(${next.join(',')},${rgba[4] ?? 1})`;
      seen.set(value, out);
      return out;
    };
  }

  /** Make every colour set on `ctx` pass through the style. */
  function tintContext(ctx, colour) {
    const proto = Object.getPrototypeOf(ctx);
    for (const name of ['fillStyle', 'strokeStyle']) {
      const native = Object.getOwnPropertyDescriptor(proto, name);
      Object.defineProperty(ctx, name, {
        configurable: true,
        get: () => native.get.call(ctx),
        set: (value) => native.set.call(ctx, colour(value)),
      });
    }
  }

  /** Paper grain, made once. It belongs to the screen, as the paper does. */
  let grain = null;
  function paper(ctx, w, h, alpha, mode = 'multiply') {
    if (!grain) {
      grain = document.createElement('canvas');
      grain.width = grain.height = 256;
      const g = grain.getContext('2d');
      const data = g.createImageData(256, 256);
      for (let i = 0; i < 256 * 256; i += 1) {
        const v = Math.round(225 + noise(i, 5) * 30);
        data.data.set([v, v - 4, v - 14, 255], i * 4);
      }
      g.putImageData(data, 0, 0);
    }
    ctx.save();
    ctx.globalCompositeOperation = mode;
    ctx.globalAlpha = alpha;
    ctx.fillStyle = ctx.createPattern(grain, 'repeat');
    ctx.fillRect(0, 0, w, h);
    ctx.restore();
  }

  function vignette(ctx, w, h, colour) {
    const shade = ctx.createRadialGradient(w / 2, h / 2, Math.min(w, h) * 0.45, w / 2, h / 2, Math.hypot(w, h) / 2);
    shade.addColorStop(0, `rgba(${colour},0)`);
    shade.addColorStop(1, `rgba(${colour},0.26)`);
    ctx.fillStyle = shade;
    ctx.fillRect(0, 0, w, h);
  }

  /** Call `each(x, y, a, b)` for points fixed on the map, about `gap` screen pixels apart. */
  function onGround({ w, h, cam }, gap, each) {
    const size = 2 ** Math.round(Math.log2(gap / cam.scale));
    const left = cam.x - w / 2 / cam.scale;
    const top = cam.y - h / 2 / cam.scale;
    for (let a = Math.floor(left / size) - 1; a <= (left + w / cam.scale) / size + 1; a += 1) {
      for (let b = Math.floor(top / size) - 1; b <= (top + h / cam.scale) / size + 1; b += 1) {
        const px = (a + noise(a * 31 + b, 1)) * size;
        const py = (b + noise(a * 17 + b, 2)) * size;
        each((px - cam.x) * cam.scale + w / 2, (py - cam.y) * cam.scale + h / 2, a, b, px, py);
      }
    }
  }

  const FINISH = {
    anime(ctx, view) {
      const { w, h, t, water } = view;
      // Glints on the water.
      onGround(view, 150, (x, y, a, b, px, py) => {
        if (!water(px, py)) return;
        const shine = Math.max(0, Math.sin(t * 2.2 + noise(a, b) * 6.283));
        const r = 4 + 11 * shine;
        ctx.fillStyle = `rgba(255,255,255,${0.9 * shine})`;
        ctx.beginPath();
        ctx.moveTo(x, y - r);
        ctx.quadraticCurveTo(x, y, x + r, y);
        ctx.quadraticCurveTo(x, y, x, y + r);
        ctx.quadraticCurveTo(x, y, x - r, y);
        ctx.quadraticCurveTo(x, y, x, y - r);
        ctx.fill();
      });
      // A bright sky from above and warm light from one corner.
      ctx.save();
      ctx.globalCompositeOperation = 'screen';
      const sky = ctx.createLinearGradient(0, 0, 0, h * 0.6);
      sky.addColorStop(0, 'rgba(70,140,255,0.34)');
      sky.addColorStop(1, 'rgba(70,140,255,0)');
      ctx.fillStyle = sky;
      ctx.fillRect(0, 0, w, h);
      const glow = ctx.createRadialGradient(w, 0, 0, w, 0, w * 0.75);
      glow.addColorStop(0, 'rgba(255,214,150,0.55)');
      glow.addColorStop(1, 'rgba(255,214,150,0)');
      ctx.fillStyle = glow;
      ctx.fillRect(0, 0, w, h);
      // Slanting shafts of light.
      for (let i = 0; i < 4; i += 1) {
        const x = w * (0.28 + i * 0.22) + Math.sin(t * 0.5 + i) * 30;
        ctx.fillStyle = 'rgba(255,240,210,0.07)';
        ctx.beginPath();
        ctx.moveTo(x, 0);
        ctx.lineTo(x + 90 + i * 25, 0);
        ctx.lineTo(x - h * 0.45 + 90, h);
        ctx.lineTo(x - h * 0.45 - 40, h);
        ctx.fill();
      }
      ctx.restore();
    },

    watercolor(ctx, view) {
      const { w, h } = view;
      // Uneven washes of pigment.
      ctx.save();
      ctx.globalCompositeOperation = 'multiply';
      onGround(view, 260, (x, y, a, b) => {
        const r = 110 + noise(a, b + 3) * 170;
        const hue = noise(a, b + 5) > 0.5 ? '150,190,170' : '225,190,150';
        const wash = ctx.createRadialGradient(x, y, r * 0.2, x, y, r);
        wash.addColorStop(0, `rgba(${hue},0.06)`);
        wash.addColorStop(0.85, `rgba(${hue},0.11)`);
        wash.addColorStop(1, `rgba(${hue},0)`);
        ctx.fillStyle = wash;
        ctx.fillRect(x - r, y - r, 2 * r, 2 * r);
      });
      ctx.restore();
      paper(ctx, w, h, 0.6);
    },

    vintage(ctx, { w, h }) {
      paper(ctx, w, h, 0.8);
      vignette(ctx, w, h, '140,100,50');
    },

    pixel(ctx, { canvas, buffer }) {
      // Down to a small picture and back up without smoothing, in fewer colours.
      const block = 3 * (canvas.width / buffer.screen);
      const small = buffer.canvas;
      small.width = Math.round(canvas.width / block);
      small.height = Math.round(canvas.height / block);
      const s = small.getContext('2d', { willReadFrequently: true });
      s.drawImage(canvas, 0, 0, small.width, small.height);
      const data = s.getImageData(0, 0, small.width, small.height);
      for (let i = 0; i < data.data.length; i += 4) {
        for (let k = 0; k < 3; k += 1) data.data[i + k] = Math.round(data.data[i + k] / 24) * 24;
      }
      s.putImageData(data, 0, 0);
      ctx.save();
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(small, 0, 0, canvas.width, canvas.height);
      ctx.restore();
    },
  };

  /* Vehicles are painted on a layer of their own, so that a style can treat them
   * without touching the map. `paint` draws the vehicle; `view` says where its
   * nose is (`x`, `y`), which way it heads (`angle`) and how big it is (`size`). */
  const layers = {};
  function layer(name, width, height) {
    const canvas = layers[name] || (layers[name] = document.createElement('canvas'));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    const g = canvas.getContext('2d');
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.globalCompositeOperation = 'source-over';
    g.globalAlpha = 1;
    g.clearRect(0, 0, width, height);
    return g;
  }

  /** Copy a layer to the picture, pixel for pixel. */
  function stamp(ctx, source, dx = 0, dy = 0) {
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.drawImage(source, dx, dy);
    ctx.restore();
  }

  /** The edge of a shape on the side away from (dx, dy), filled with one colour. */
  function rim(shape, name, dx, dy, colour) {
    const g = layer(name, shape.width, shape.height);
    g.drawImage(shape, 0, 0);
    g.globalCompositeOperation = 'destination-out';
    g.drawImage(shape, dx, dy);
    g.globalCompositeOperation = 'source-in';
    g.fillStyle = colour;
    g.fillRect(0, 0, shape.width, shape.height);
    return g.canvas;
  }

  /** Tapering white streaks behind, and for a plane one from each wing. */
  function streaks(ctx, { x, y, angle, size, t, flying }) {
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(angle);
    ctx.scale(size, size);
    const lines = flying ? [[-26, -54, 110], [-26, 54, 110], [-62, 0, 70]] : [[-66, -18, 60], [-72, 2, 85], [-66, 20, 55]];
    for (const [i, [sx, sy, long]] of lines.entries()) {
      const length = long * (1 + 0.18 * Math.sin(t * 9 + i * 2));
      const fade = ctx.createLinearGradient(sx, 0, sx - length, 0);
      fade.addColorStop(0, 'rgba(255,255,255,0.95)');
      fade.addColorStop(1, 'rgba(255,255,255,0)');
      ctx.fillStyle = fade;
      ctx.beginPath();
      ctx.moveTo(sx, sy - 5);
      ctx.lineTo(sx - length, sy);
      ctx.lineTo(sx, sy + 5);
      ctx.fill();
    }
    ctx.restore();
  }

  const VEHICLE = {
    anime(ctx, art, view) {
      const k = art.width / view.w;
      streaks(ctx, view);
      // Hard-edged shadow and light, as cels are painted.
      const shade = rim(art, 'shade', -6 * k, -8 * k, 'rgba(46,38,130,0.42)');
      const light = rim(art, 'light', 3 * k, 5 * k, 'rgba(255,255,255,0.85)');
      const g = art.getContext('2d');
      g.setTransform(1, 0, 0, 1, 0, 0);
      g.globalCompositeOperation = 'source-atop';
      g.drawImage(shade, 0, 0);
      g.drawImage(light, 0, 0);
      ctx.save();
      ctx.shadowColor = 'rgba(255,255,255,0.95)';
      ctx.shadowBlur = 14 * k;
      stamp(ctx, art);
      ctx.restore();
      // A glint that comes and goes.
      const r = 15 * view.size * Math.max(0, Math.sin(view.t * 4));
      const { x, y } = view;
      ctx.save();
      ctx.fillStyle = '#FFFFFF';
      ctx.beginPath();
      ctx.moveTo(x, y - r);
      for (const [px, py] of [[x + r, y], [x, y + r], [x - r, y], [x, y - r]]) ctx.quadraticCurveTo(x, y, px, py);
      ctx.fill();
      ctx.restore();
    },

    watercolor(ctx, art, view) {
      const k = art.width / view.w;
      const g = art.getContext('2d');
      g.setTransform(k, 0, 0, k, 0, 0);
      g.globalCompositeOperation = 'source-atop';
      // Pigment pools unevenly.
      for (let i = 0; i < 12; i += 1) {
        const px = view.x + (noise(i, 11) - 0.5) * 190 * view.size;
        const py = view.y + (noise(i, 12) - 0.5) * 190 * view.size;
        g.fillStyle = i % 2 ? 'rgba(255,250,235,0.14)' : 'rgba(70,100,130,0.18)';
        g.beginPath();
        g.arc(px, py, (8 + noise(i, 13) * 18) * view.size, 0, Math.PI * 2);
        g.fill();
      }
      paper(g, view.w, view.h, 0.28, 'source-atop');
      // A soft bleed of pigment round a solid middle.
      ctx.save();
      ctx.filter = `blur(${5 * k}px)`;
      stamp(ctx, art);
      ctx.restore();
      stamp(ctx, art);
    },

    vintage(ctx, art, view) {
      const k = art.width / view.w;
      const g = art.getContext('2d');
      g.setTransform(k, 0, 0, k, 0, 0);
      g.globalCompositeOperation = 'source-atop';
      // Engraver's hatching.
      g.strokeStyle = 'rgba(74,46,20,0.38)';
      g.lineWidth = 1.4;
      const reach = 220 * view.size;
      for (let d = -reach; d <= reach; d += 6) {
        g.beginPath();
        g.moveTo(view.x + d - reach, view.y + reach);
        g.lineTo(view.x + d + reach, view.y - reach);
        g.stroke();
      }
      paper(g, view.w, view.h, 0.3, 'source-atop');
      stamp(ctx, art);
    },

    pixel(ctx, art, view) {
      const block = 5 * (art.width / view.w);
      const g = layer('blocks', Math.round(art.width / block), Math.round(art.height / block));
      g.drawImage(art, 0, 0, g.canvas.width, g.canvas.height);
      const data = g.getImageData(0, 0, g.canvas.width, g.canvas.height);
      // No half-seen blocks: each is there or it is not.
      for (let i = 0; i < data.data.length; i += 4) {
        for (let c = 0; c < 3; c += 1) data.data[i + c] = Math.round(data.data[i + c] / 32) * 32;
        data.data[i + 3] = data.data[i + 3] > 110 ? 255 : 0;
      }
      g.putImageData(data, 0, 0);
      ctx.save();
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(g.canvas, 0, 0, art.width, art.height);
      ctx.restore();
    },
  };

  const NAMES = ['storybook', 'anime', 'watercolor', 'vintage', 'pixel'];

  const channels = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
  const toHex = (rgb) => `#${rgb.map((v) => Math.round(v).toString(16).padStart(2, '0')).join('')}`;
  const mix = (a, b, u) => {
    const [x, y] = [channels(a), channels(b)];
    return toHex(x.map((v, i) => v * (1 - u) + y[i] * u));
  };
  const heavier = (svg, by) => svg.replace(/stroke-width="([\d.]+)"/g, (_, v) => `stroke-width="${(Number(v) * by).toFixed(2)}"`);

  /* How each style draws the lines and fills of the map's pictures. Colours are
   * already the style's own by this point. */
  const LINEWORK = {
    // Heavy, even cel outlines.
    anime: (svg) => heavier(svg, 1.45),
    // Pencil barely showing through the paint.
    watercolor: (svg) => svg.replace(/stroke-width="/g, 'stroke-opacity="0.28" stroke-width="').replace(/fill="#/g, 'fill-opacity="0.86" fill="#'),
    // An engraving: paper-pale shapes carried by their lines.
    vintage: (svg) => heavier(svg.replace(/fill="(#[0-9a-f]{6})"/gi, (_, hex) => `fill="${mix(hex, '#f3e4c1', 0.62)}"`), 1.15),
  };

  /** Give every leaf green the hue of `foliage`, keeping each shade's lightness apart. */
  function leaves(svg, foliage) {
    const [hue, sat, light] = toHsl(...channels(foliage));
    return svg.replace(/#[0-9a-f]{6}\b/gi, (hex) => {
      const [h, s, l] = toHsl(...channels(hex));
      if (h < 60 || h > 175 || s < 0.2) return hex;
      return toHex(toRgb(hue, sat, clamp(light + (l - 0.5) * 0.7, 0.08, 0.95)));
    });
  }

  /** The style by name; `storybook` is the drawings as they are. */
  function get(name = 'storybook') {
    const rule = RULES[name];
    let buffer = null;
    return {
      name: rule ? name : 'storybook',
      colour: rule ? recolour(rule) : null,
      apply(ctx) {
        if (this.colour) tintContext(ctx, this.colour);
      },
      /** A drawing's SVG in this style: its colours, then its linework. */
      restyle(svg, foliage) {
        const recoloured = this.colour ? svg.replace(/#[0-9a-f]{6}\b/gi, (hex) => this.colour(hex)) : svg;
        const green = foliage ? leaves(recoloured, foliage) : recoloured;
        return LINEWORK[name] ? LINEWORK[name](green) : green;
      },
      /** The shadow a vehicle casts: its own outline, moved by `offset` screen pixels. */
      shadow(ctx, view, paint, offset) {
        const art = layer('shadow', ctx.canvas.width, ctx.canvas.height);
        art.setTransform(ctx.getTransform());
        paint(art);
        const k = art.canvas.width / view.w;
        art.setTransform(1, 0, 0, 1, 0, 0);
        art.globalCompositeOperation = 'source-in';
        art.fillStyle = 'rgb(38 32 40)';
        art.fillRect(0, 0, art.canvas.width, art.canvas.height);
        ctx.save();
        ctx.setTransform(1, 0, 0, 1, 0, 0);
        ctx.globalAlpha = (name === 'anime' ? 0.34 : 0.28) * view.alpha;
        if (name === 'watercolor') ctx.filter = `blur(${3 * k}px)`;
        if (name === 'pixel') {
          const block = 5 * k;
          const small = layer('shadow-blocks', Math.round(art.canvas.width / block), Math.round(art.canvas.height / block));
          small.drawImage(art.canvas, 0, 0, small.canvas.width, small.canvas.height);
          ctx.imageSmoothingEnabled = false;
          ctx.drawImage(small.canvas, offset.x * k, offset.y * k, art.canvas.width, art.canvas.height);
        } else ctx.drawImage(art.canvas, offset.x * k, offset.y * k);
        ctx.restore();
      },
      vehicle(ctx, view, paint) {
        if (!VEHICLE[name]) return paint(ctx);
        const g = layer('vehicle', ctx.canvas.width, ctx.canvas.height);
        if (!g.tinted) {
          tintContext(g, this.colour);
          g.tinted = true;
        }
        g.setTransform(ctx.getTransform());
        paint(g);
        ctx.save();
        ctx.globalAlpha = view.alpha;
        VEHICLE[name](ctx, g.canvas, view);
        ctx.restore();
      },
      finish(ctx, view) {
        if (!FINISH[name]) return;
        if (name === 'pixel' && !buffer) buffer = { canvas: document.createElement('canvas'), screen: view.w };
        FINISH[name](ctx, { ...view, buffer });
      },
    };
  }

  window.TravelMapCartoonStyles = { VEHICLE_STYLES: Object.keys(VEHICLE), NAMES, get, recolour: (name) => (RULES[name] ? recolour(RULES[name]) : null) };
})();
