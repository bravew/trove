/* Themes of the cartoon map: what a style's pins, names and cards look like.
 *
 * A theme is one set of tokens: colours, fonts and the shape of each mark. Each
 * art style has a preset, and `route.cartoon.theme` may replace any token.
 *
 * Theme colours are final. They are written as `rgb(r g b)`, a form the style's
 * canvas recolouring leaves alone, so a colour a trip asks for is the colour drawn.
 */
(function () {
  'use strict';

  const ROUND = "'Arial Rounded MT Bold', 'Chalkboard SE', 'Comic Sans MS', 'Nunito', 'PingFang SC', 'Hiragino Maru Gothic ProN', 'Microsoft YaHei', 'Noto Sans CJK SC', 'Apple SD Gothic Neo', 'Malgun Gothic', sans-serif";

  const BASE = {
    colors: {
      ink: '#4E3B2C',
      paper: '#FFF8E7',
      text: '#4E3B2C',
      subtext: '#A9653F',
      accent: '#F2664B',
      lit: '#FFE9A8',
      land: '#CFE6A9',
      landLight: '#DCEDB9',
      landDark: '#C2DD9A',
      coast: '#8DB56F',
      sea: '#9BD7E8',
      shore: '#6FB9D3',
      border: '#8E5A8C',
      desert: '#F2D8A0',
      plateau: '#E2C794',
      mountains: '#B7C49B',
      plain: '#E4E58C',
      wetland: '#A9D3A8',
      tundra: '#E6EEF0',
    },
    routes: ['#F2664B', '#3E8EDE', '#F5A623', '#8E6BD1', '#2FA676', '#E8669A'],
    fonts: { title: ROUND, label: ROUND },
    label: 'card',
    pin: 'drop',
    town: 'pill',
    caps: false,
    tracking: 0,
    borderDash: [22, 10, 4, 10],
    ornament: 'none',
  };

  /** What each art style changes. Colours not named here follow the style's own colour rule. */
  const PRESETS = {
    storybook: {},
    anime: {
      colors: { ink: '#18224F', paper: '#18224F', text: '#FFFFFF', subtext: '#9FE7FF', accent: '#FF5C7A', lit: '#FF5C7A', border: '#3B4CB8' },
      routes: ['#FF4F6E', '#2F7BFF', '#FFAA00', '#9B5CFF', '#00B894', '#FF66B3'],
      fonts: {
        title: "'Avenir Next', 'Futura', 'Hiragino Maru Gothic ProN', 'PingFang SC', sans-serif",
        label: "'Avenir Next', 'Futura', 'Hiragino Maru Gothic ProN', 'PingFang SC', sans-serif",
      },
      label: 'banner',
      pin: 'orb',
      town: 'outline',
      borderDash: [2, 14],
    },
    watercolor: {
      colors: { ink: '#6B5140', paper: '#FFFBF0', text: '#5A4334', subtext: '#A5705A', accent: '#D9725C', lit: '#F6DDB0', border: '#9C7C93' },
      routes: ['#D9725C', '#5B8DB8', '#D9A44E', '#8F79B0', '#5E9C7E', '#CC7F97'],
      fonts: {
        title: "'Noteworthy', 'Bradley Hand', 'Kaiti SC', 'STKaiti', cursive",
        label: "'Noteworthy', 'Bradley Hand', 'Kaiti SC', 'STKaiti', cursive",
      },
      label: 'wash',
      pin: 'dab',
      town: 'script',
      borderDash: [3, 12],
    },
    vintage: {
      colors: { ink: '#4A3520', paper: '#F3E4C1', text: '#3F2D1B', subtext: '#8A5A34', accent: '#A63D2A', lit: '#E8C98A', border: '#6E4A2E' },
      routes: ['#A63D2A', '#2F5D62', '#B7791F', '#6B4C7A', '#4F6F3A', '#8C4A55'],
      fonts: {
        title: "'Baskerville', 'Hoefler Text', 'Songti SC', 'STSong', serif",
        label: "'Baskerville', 'Hoefler Text', 'Songti SC', 'STSong', serif",
      },
      label: 'ribbon',
      pin: 'flag',
      town: 'serif',
      caps: true,
      tracking: 2,
      borderDash: [18, 7, 3, 7, 3, 7],
      ornament: 'atlas',
    },
    pixel: {
      colors: { ink: '#1A1C2C', paper: '#F4F4F4', text: '#1A1C2C', subtext: '#B13E53', accent: '#EF7D57', lit: '#FFCD75', border: '#5D275D' },
      routes: ['#B13E53', '#3B5DC9', '#EF7D57', '#5D275D', '#257179', '#FF77A8'],
      fonts: { title: "'Menlo', 'Courier New', monospace", label: "'Menlo', 'Courier New', monospace" },
      label: 'block',
      pin: 'block',
      town: 'block',
      caps: true,
      borderDash: [10, 10],
    },
  };

  function rgb(hex, alpha) {
    const v = /^#([0-9a-f]{6})$/i.exec(hex);
    if (!v) return hex;
    const [r, g, b] = [0, 2, 4].map((i) => parseInt(v[1].slice(i, i + 2), 16));
    return alpha === undefined ? `rgb(${r} ${g} ${b})` : `rgb(${r} ${g} ${b} / ${alpha})`;
  }

  /** `colour` at `alpha`. */
  const fade = (colour, alpha) => colour.replace(/^rgb\((\d+) (\d+) (\d+)\)$/, `rgb($1 $2 $3 / ${alpha})`);

  /** The theme of `artStyle` with the trip's own tokens on top. `tint` is the style's colour rule. */
  function resolve(artStyle = 'storybook', custom = {}, tint = null) {
    const preset = PRESETS[artStyle] || PRESETS.storybook;
    const colors = {};
    for (const [key, value] of Object.entries(BASE.colors)) {
      colors[key] = (custom.colors && custom.colors[key]) || (preset.colors && preset.colors[key]) || (tint ? tint(value) : value);
    }
    const routes = (custom.colors && custom.colors.routes) || preset.routes || BASE.routes;
    const theme = { ...BASE, ...preset, name: PRESETS[artStyle] ? artStyle : 'storybook' };
    for (const key of ['label', 'pin', 'town']) if (custom[key]) theme[key] = custom[key];
    if (custom.caps !== undefined) theme.caps = custom.caps;
    // A typed font comes first, with the style's fonts behind it for missing characters.
    theme.fonts = {};
    for (const key of ['title', 'label']) {
      const own = custom.fonts && custom.fonts[key];
      theme.fonts[key] = own ? `${own}, ${(preset.fonts || BASE.fonts)[key]}` : (preset.fonts || BASE.fonts)[key];
    }
    theme.hex = { ...colors, routes };
    theme.colors = Object.fromEntries(Object.entries(colors).map(([key, value]) => [key, rgb(value)]));
    theme.routes = routes.map((value) => rgb(value));
    theme.foliage = (custom.colors && custom.colors.foliage) || null;
    return theme;
  }

  const text = (theme, value) => (theme.caps ? String(value).toUpperCase() : String(value));

  /** Set the font for a piece of lettering, so that measuring and drawing agree. */
  function font(ctx, theme, size, weight = 700, style = '') {
    ctx.font = `${style} ${weight} ${size}px ${theme.fonts.label}`.trim();
    ctx.letterSpacing = `${theme.tracking}px`;
  }

  // ── cards ────────────────────────────────────────────────────────────────

  function rounded(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, r);
  }

  /** A rectangle with stepped corners. */
  function stepped(ctx, x, y, w, h, s = 5) {
    ctx.beginPath();
    const points = [
      [x + s * 2, y], [x + w - s * 2, y], [x + w - s * 2, y + s], [x + w - s, y + s], [x + w - s, y + s * 2], [x + w, y + s * 2],
      [x + w, y + h - s * 2], [x + w - s, y + h - s * 2], [x + w - s, y + h - s], [x + w - s * 2, y + h - s], [x + w - s * 2, y + h],
      [x + s * 2, y + h], [x + s * 2, y + h - s], [x + s, y + h - s], [x + s, y + h - s * 2], [x, y + h - s * 2],
      [x, y + s * 2], [x + s, y + s * 2], [x + s, y + s], [x + s * 2, y + s],
    ];
    points.forEach(([px, py], i) => (i ? ctx.lineTo(px, py) : ctx.moveTo(px, py)));
    ctx.closePath();
  }

  /** A soft, uneven edge, the same every frame. */
  function blot(ctx, x, y, w, h, grow) {
    ctx.beginPath();
    const n = 18;
    const at = (i) => {
      const a = (i / n) * Math.PI * 2;
      const wobble = 1 + 0.07 * Math.sin(i * 2.7 + w) + 0.05 * Math.sin(i * 4.1 + h);
      const c = Math.cos(a);
      const s = Math.sin(a);
      // Between an ellipse and a box, so long names fit.
      return [x + w / 2 + Math.sign(c) * Math.abs(c) ** 0.45 * (w / 2 + grow) * wobble, y + h / 2 + Math.sign(s) * Math.abs(s) ** 0.6 * (h / 2 + grow) * wobble];
    };
    ctx.moveTo(...at(0));
    for (let i = 1; i <= n; i += 1) {
      const [px, py] = at(i);
      const [qx, qy] = at(i - 0.5);
      ctx.quadraticCurveTo(qx + (qx - x - w / 2) * 0.03, qy + (qy - y - h / 2) * 0.05, px, py);
    }
    ctx.closePath();
  }

  const CARDS = {
    card(ctx, c, x, y, w, h) {
      rounded(ctx, x + 4, y + 7, w, h, 18);
      ctx.fillStyle = fade(c.ink, 0.18);
      ctx.fill();
      rounded(ctx, x, y, w, h, 18);
      ctx.fillStyle = c.paper;
      ctx.fill();
      ctx.strokeStyle = c.ink;
      ctx.lineWidth = 4;
      ctx.stroke();
    },
    // A slanted title banner with a bright edge, as anime episode cards have.
    banner(ctx, c, x, y, w, h) {
      const lean = Math.min(20, h * 0.28);
      const shape = (dx, dy, grow) => {
        ctx.beginPath();
        ctx.moveTo(x + lean + dx - grow, y + dy - grow);
        ctx.lineTo(x + w + lean + dx + grow, y + dy - grow);
        ctx.lineTo(x + w - lean + dx + grow, y + h + dy + grow);
        ctx.lineTo(x - lean + dx - grow, y + h + dy + grow);
        ctx.closePath();
      };
      shape(9, 8, 0);
      ctx.fillStyle = c.accent;
      ctx.fill();
      shape(0, 0, 4);
      ctx.fillStyle = 'rgb(255 255 255)';
      ctx.fill();
      shape(0, 0, 0);
      ctx.fillStyle = c.paper;
      ctx.fill();
      ctx.beginPath();
      ctx.moveTo(x + lean + 10, y + 4);
      ctx.lineTo(x + lean + 24, y + 4);
      ctx.lineTo(x - lean + 24, y + h - 4);
      ctx.lineTo(x - lean + 10, y + h - 4);
      ctx.closePath();
      ctx.fillStyle = c.accent;
      ctx.fill();
    },
    // Pigment bleeding into paper: no outline.
    wash(ctx, c, x, y, w, h) {
      for (const [grow, colour] of [[16, fade(c.accent, 0.13)], [8, fade(c.paper, 0.55)], [0, fade(c.paper, 0.95)]]) {
        blot(ctx, x, y, w, h, grow);
        ctx.fillStyle = colour;
        ctx.fill();
      }
      ctx.beginPath();
      ctx.moveTo(x + w * 0.18, y + h - 5);
      ctx.quadraticCurveTo(x + w * 0.52, y + h + 5, x + w * 0.84, y + h - 8);
      ctx.strokeStyle = fade(c.accent, 0.7);
      ctx.lineWidth = 3;
      ctx.lineCap = 'round';
      ctx.stroke();
    },
    // A printed scroll: forked tails behind and a ruled inner frame.
    ribbon(ctx, c, x, y, w, h) {
      ctx.strokeStyle = c.ink;
      ctx.lineJoin = 'miter';
      ctx.lineWidth = 2.5;
      for (const side of [-1, 1]) {
        const edge = side < 0 ? x : x + w;
        ctx.beginPath();
        ctx.moveTo(edge - side * 14, y + h * 0.3);
        ctx.lineTo(edge + side * 30, y + h * 0.3);
        ctx.lineTo(edge + side * 15, y + h * 0.66);
        ctx.lineTo(edge + side * 30, y + h + 10);
        ctx.lineTo(edge - side * 14, y + h + 10);
        ctx.closePath();
        ctx.fillStyle = c.lit;
        ctx.fill();
        ctx.stroke();
      }
      ctx.beginPath();
      ctx.rect(x, y, w, h);
      ctx.fillStyle = c.paper;
      ctx.fill();
      ctx.stroke();
      ctx.lineWidth = 1;
      ctx.strokeRect(x + 5, y + 5, w - 10, h - 10);
    },
    block(ctx, c, x, y, w, h) {
      stepped(ctx, x + 7, y + 7, w, h);
      ctx.fillStyle = c.ink;
      ctx.fill();
      stepped(ctx, x, y, w, h);
      ctx.fillStyle = c.paper;
      ctx.fill();
      ctx.strokeStyle = c.ink;
      ctx.lineWidth = 5;
      ctx.lineJoin = 'miter';
      ctx.stroke();
    },
  };

  function card(ctx, theme, x, y, w, h) {
    ctx.save();
    (CARDS[theme.label] || CARDS.card)(ctx, theme.colors, x, y, w, h);
    ctx.restore();
  }

  // ── pins ─────────────────────────────────────────────────────────────────

  function star(ctx, x, y, r, colour) {
    ctx.beginPath();
    ctx.moveTo(x, y - r);
    for (const [px, py] of [[x + r, y], [x, y + r], [x - r, y], [x, y - r]]) ctx.quadraticCurveTo(x, y, px, py);
    ctx.fillStyle = colour;
    ctx.fill();
  }

  function circle(ctx, x, y, r, fill, stroke, width) {
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    if (fill) {
      ctx.fillStyle = fill;
      ctx.fill();
    }
    if (stroke) {
      ctx.strokeStyle = stroke;
      ctx.lineWidth = width;
      ctx.stroke();
    }
  }

  const PINS = {
    drop(ctx, c, colour) {
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.bezierCurveTo(-8, -24, -31, -34, -31, -60);
      ctx.arc(0, -60, 31, Math.PI, 0);
      ctx.bezierCurveTo(31, -34, 8, -24, 0, 0);
      ctx.closePath();
      ctx.fillStyle = colour;
      ctx.fill();
      ctx.strokeStyle = c.ink;
      ctx.lineWidth = 4;
      ctx.stroke();
      circle(ctx, 0, -60, 13, c.paper, c.ink, 4);
    },
    // A glossy marble on a stem, with a sparkle that turns.
    orb(ctx, c, colour, t) {
      ctx.strokeStyle = c.ink;
      ctx.lineWidth = 7;
      ctx.lineCap = 'round';
      ctx.beginPath();
      ctx.moveTo(0, -2);
      ctx.lineTo(0, -38);
      ctx.stroke();
      circle(ctx, 0, -60, 33, 'rgb(255 255 255)', c.ink, 4);
      const gloss = ctx.createRadialGradient(-9, -70, 2, 0, -60, 27);
      gloss.addColorStop(0, 'rgb(255 255 255)');
      gloss.addColorStop(0.35, colour);
      gloss.addColorStop(1, colour);
      circle(ctx, 0, -60, 27, gloss);
      ctx.beginPath();
      ctx.ellipse(-9, -71, 11, 6, -0.6, 0, Math.PI * 2);
      ctx.fillStyle = 'rgb(255 255 255 / 0.9)';
      ctx.fill();
      circle(ctx, 11, -49, 4, 'rgb(255 255 255 / 0.8)');
      star(ctx, 30, -90, 11 + 5 * Math.sin(t * 5), 'rgb(255 255 255)');
    },
    // A dab of paint with a loose ring drawn round it twice.
    dab(ctx, c, colour) {
      circle(ctx, 0, -30, 31, fade(colour, 0.25));
      circle(ctx, -2, -31, 22, fade(colour, 0.6));
      circle(ctx, 1, -29, 16, colour);
      ctx.strokeStyle = fade(c.ink, 0.75);
      ctx.lineWidth = 2.5;
      for (const [dx, dy, r, from] of [[0, -30, 26, 0.4], [2, -29, 29, 2.2]]) {
        ctx.beginPath();
        ctx.arc(dx, dy, r, from, from + Math.PI * 1.75);
        ctx.stroke();
      }
    },
    // A surveyor's flag that stirs in the wind.
    flag(ctx, c, colour, t) {
      const wave = Math.sin(t * 5) * 5;
      circle(ctx, 0, 0, 10, c.paper, c.ink, 3);
      circle(ctx, 0, 0, 3, c.ink);
      ctx.strokeStyle = c.ink;
      ctx.lineWidth = 5;
      ctx.beginPath();
      ctx.moveTo(0, -3);
      ctx.lineTo(0, -92);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(2, -90);
      ctx.bezierCurveTo(22, -98 + wave, 34, -76 - wave, 60, -80 + wave);
      ctx.lineTo(46, -66 + wave * 0.5);
      ctx.lineTo(58, -50 + wave);
      ctx.bezierCurveTo(34, -46 - wave, 22, -66 + wave, 2, -56);
      ctx.closePath();
      ctx.fillStyle = colour;
      ctx.fill();
      ctx.lineWidth = 2.5;
      ctx.stroke();
      circle(ctx, 0, -95, 5, c.lit, c.ink, 2.5);
    },
    // A game marker on whole pixels, bouncing in two steps.
    block(ctx, c, colour, t) {
      const s = 8;
      const lift = Math.floor(t * 3) % 2 ? -s : 0;
      const rows = ['..XXXX..', '.XooooX.', 'XooPPooX', 'XooPPooX', '.XooooX.', '..XooX..', '...XX...'];
      rows.forEach((row, r) => {
        [...row].forEach((cell, col) => {
          if (cell === '.') return;
          ctx.fillStyle = cell === 'X' ? c.ink : cell === 'P' ? c.paper : colour;
          ctx.fillRect((col - 4) * s, (r - 7) * s - 12 + lift, s, s);
        });
      });
      ctx.fillStyle = fade(c.ink, 0.35);
      ctx.fillRect(-2 * s, -s, 4 * s, s);
    },
  };

  /** A pin standing on the origin. */
  function pin(ctx, theme, colour, t) {
    ctx.save();
    ctx.lineJoin = 'round';
    (PINS[theme.pin] || PINS.drop)(ctx, theme.colors, colour, t);
    ctx.restore();
  }

  // ── town names ───────────────────────────────────────────────────────────

  function halo(ctx, value, x, y, colour, width) {
    ctx.lineJoin = 'round';
    ctx.strokeStyle = colour;
    ctx.lineWidth = width;
    ctx.strokeText(value, x, y);
  }

  const TOWNS = {
    pill(ctx, c, theme, name, w, h, lit) {
      rounded(ctx, -w / 2, -h / 2, w, h, 11);
      ctx.fillStyle = lit ? c.lit : fade(c.paper, 0.92);
      ctx.fill();
      ctx.strokeStyle = c.ink;
      ctx.lineWidth = lit ? 3 : 2;
      ctx.stroke();
      ctx.fillStyle = c.text;
      ctx.fillText(name, 0, 1);
    },
    outline(ctx, c, theme, name, w, h, lit) {
      halo(ctx, name, 0, 1, lit ? c.accent : c.ink, 7);
      ctx.fillStyle = 'rgb(255 255 255)';
      ctx.fillText(name, 0, 1);
    },
    script(ctx, c, theme, name, w, h, lit) {
      halo(ctx, name, 0, 1, fade(c.paper, 0.9), 7);
      ctx.fillStyle = lit ? c.accent : c.text;
      ctx.fillText(name, 0, 1);
    },
    serif(ctx, c, theme, name, w, h, lit) {
      halo(ctx, name, 0, 1, c.paper, 5);
      ctx.fillStyle = lit ? c.accent : c.text;
      ctx.fillText(name, 0, 1);
      if (!lit) return;
      ctx.fillRect(-w / 2 + 9, h / 2 - 3, w - 18, 2);
    },
    block(ctx, c, theme, name, w, h, lit) {
      ctx.fillStyle = c.ink;
      ctx.fillRect(-w / 2 - 3, -h / 2 - 3, w + 6, h + 6);
      ctx.fillStyle = lit ? c.lit : c.paper;
      ctx.fillRect(-w / 2, -h / 2, w, h);
      ctx.fillStyle = c.text;
      ctx.fillText(name, 0, 1);
    },
  };

  /** A town's dot at (x, y). */
  function dot(ctx, theme, x, y, pop, lit) {
    const c = theme.colors;
    const fill = lit ? c.accent : 'rgb(255 255 255)';
    ctx.save();
    ctx.translate(x, y);
    ctx.scale(pop, pop);
    ctx.strokeStyle = c.ink;
    ctx.lineWidth = 2.5;
    if (theme.town === 'block') {
      ctx.fillStyle = fill;
      ctx.fillRect(-5, -5, 10, 10);
      ctx.strokeRect(-5, -5, 10, 10);
    } else if (theme.town === 'outline') {
      star(ctx, 0, 0, 11, c.ink);
      star(ctx, 0, 0, 7.5, fill);
    } else if (theme.town === 'serif') {
      circle(ctx, 0, 0, 6.5, null, c.ink, 1.5);
      circle(ctx, 0, 0, 3, lit ? c.accent : c.ink);
    } else if (theme.town === 'script') {
      circle(ctx, 0, 0, 5, fade(lit ? c.accent : c.paper, 0.9), c.ink, 1.8);
    } else {
      circle(ctx, 0, 0, 5, lit ? c.accent : c.paper, c.ink, 3);
    }
    ctx.restore();
  }

  /** A town's name centred on the origin in a box of `w` by `h`. */
  function town(ctx, theme, name, size, w, h, lit) {
    ctx.save();
    font(ctx, theme, size, 700, theme.town === 'serif' || theme.town === 'script' ? 'italic' : '');
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    (TOWNS[theme.town] || TOWNS.pill)(ctx, theme.colors, theme, text(theme, name), w, h, lit);
    ctx.restore();
  }

  // ── the whole picture ────────────────────────────────────────────────────

  function compass(ctx, c, x, y, r) {
    circle(ctx, x, y, r, fade(c.paper, 0.9), c.ink, 2);
    circle(ctx, x, y, r * 0.78, null, c.ink, 1);
    for (let i = 0; i < 8; i += 1) {
      const a = (i * Math.PI) / 4 - Math.PI / 2;
      const long = i % 2 ? r * 0.55 : r * 1.12;
      for (const side of [-1, 1]) {
        ctx.beginPath();
        ctx.moveTo(x, y);
        ctx.lineTo(x + Math.cos(a) * long, y + Math.sin(a) * long);
        ctx.lineTo(x + Math.cos(a + side * 0.5) * r * 0.22, y + Math.sin(a + side * 0.5) * r * 0.22);
        ctx.closePath();
        ctx.fillStyle = side < 0 ? c.ink : c.paper;
        ctx.fill();
        ctx.strokeStyle = c.ink;
        ctx.lineWidth = 1;
        ctx.stroke();
      }
    }
    ctx.fillStyle = c.ink;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.font = `700 20px serif`;
    ctx.fillText('N', x, y - r - 20);
  }

  /** An atlas page's compass rose and ruled margin. */
  function ornament(ctx, theme, { w, h }) {
    if (theme.ornament !== 'atlas') return;
    const c = theme.colors;
    ctx.save();
    ctx.strokeStyle = c.paper;
    ctx.lineWidth = 22;
    ctx.strokeRect(11, 11, w - 22, h - 22);
    ctx.strokeStyle = c.ink;
    ctx.lineWidth = 3;
    ctx.strokeRect(22, 22, w - 44, h - 44);
    ctx.lineWidth = 1;
    ctx.strokeRect(8, 8, w - 16, h - 16);
    compass(ctx, c, 128, h - 128, 58);
    ctx.restore();
  }

  /** Carry the theme to the title card, which is HTML. */
  function dress(stage, theme) {
    if (!stage || !stage.style) return;
    const c = theme.hex;
    stage.dataset.art = theme.name;
    stage.dataset.label = theme.label;
    stage.dataset.caps = String(theme.caps);
    const vars = {
      '--hud-bg': c.paper,
      '--hud-border': theme.label === 'banner' ? c.accent : c.ink,
      '--hud-text': c.text,
      '--hud-muted': c.subtext,
      '--hud-accent': c.accent,
      '--hud-font': theme.fonts.title,
    };
    for (const [key, value] of Object.entries(vars)) stage.style.setProperty(key, value);
  }

  window.TravelMapCartoonTheme = { PRESETS, BASE, resolve, rgb, fade, text, font, card, pin, dot, town, ornament, dress };
})();
