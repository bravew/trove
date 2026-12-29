// Opening and closing scenes, shared by the capture page and React.
// A frame is a pure function of its arguments: no DOM, wall clock or mutable random numbers.
// Layers are flat and drawn in order on a black parent. User strings only ever reach `text`.

const clamp = (x, lo = 0, hi = 1) => Math.min(hi, Math.max(lo, x));
const ease = x => { const t = clamp(x); return t ** 3 * (10 + t * (6 * t - 15)); };
const lerp = (a, b, t) => a + (b - a) * t;
const num = n => Math.round(n * 1000) / 1000;
const box = (x, y, w, h) => ({x, y, w, h});
const shrink = (b, dx, dy = dx) => box(b.x + dx, b.y + dy, b.w - 2 * dx, b.h - 2 * dy);
// Repeatable "hand placed" offsets in the range -1..1.
const jitter = (i, salt = 0) => Math.sin((i + 1) * 12.9898 + salt * 4.1414);

const SERIF = "Georgia, 'Times New Roman', serif";
const SANS = "'Helvetica Neue', Arial, sans-serif";
const HEAVY = "'Arial Black', 'Helvetica Neue', Arial, sans-serif";
const MONO = "'Courier New', Courier, monospace";
const BOOK = "'Palatino Linotype', Palatino, 'Book Antiqua', Georgia, serif";

const luminance = hex => {
  const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map(c => c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4);
  return .2126 * r + .7152 * g + .0722 * b;
};
const onColor = hex => luminance(hex) > .18 ? '#111111' : '#ffffff';

// ---------------------------------------------------------------- layer primitives

const style = (b, extra) => ({position: 'absolute', boxSizing: 'border-box',
  left: num(b.x), top: num(b.y), width: num(Math.max(0, b.w)), height: num(Math.max(0, b.h)), ...extra});
const shape = (b, extra) => ({type: 'shape', style: style(b, extra)});
const fill = (b, color, extra) => shape(b, {backgroundColor: color, ...extra});
const ring = (cx, cy, r, color, weight, extra) =>
  shape(box(cx - r, cy - r, 2 * r, 2 * r), {border: `${num(weight)}px solid ${color}`, borderRadius: '50%', ...extra});
const disc = (cx, cy, r, color, extra) => fill(box(cx - r, cy - r, 2 * r, 2 * r), color, {borderRadius: '50%', ...extra});

function segment(x1, y1, x2, y2, weight, color, extra) {
  const length = Math.hypot(x2 - x1, y2 - y1);
  const angle = Math.atan2(y2 - y1, x2 - x1) * 180 / Math.PI;
  return fill(box(x1, y1 - weight / 2, length, weight), color,
    {transformOrigin: `0px ${num(weight / 2)}px`, transform: `rotate(${num(angle)}deg)`, ...extra});
}

// Rotate, move and fade several layers as one object about (cx, cy).
function group(layers, {cx, cy, rot = 0, dx = 0, dy = 0, scale = 1, alpha = 1}) {
  return layers.map(layer => {
    const s = layer.style;
    const own = s.transform ? ` ${s.transform}` : '';
    const moved = rot || dx || dy || scale !== 1;
    return {...layer, style: {...s,
      opacity: num((s.opacity ?? 1) * alpha),
      ...(moved ? {
        transformOrigin: `${num(cx - s.left)}px ${num(cy - s.top)}px`,
        transform: `translate(${num(dx)}px, ${num(dy)}px) rotate(${num(rot)}deg) scale(${num(scale)})${own}`,
      } : {}),
    }};
  });
}

// ---------------------------------------------------------------- text

// Deliberately generous advance widths: there is no DOM here, and text must never be cut.
function advance(ch, mono) {
  const code = ch.codePointAt(0);
  if (code >= 0x1f000) return 1.3;
  if (code >= 0x2e80) return 1.05;
  if (mono) return .62;
  if (ch === ' ') return .3;
  if ('MW@%'.includes(ch)) return .98;
  if ('mw'.includes(ch)) return .88;
  if ('il.,:;\'|!ı'.includes(ch)) return .33;
  if (ch >= '0' && ch <= '9') return .62;
  return ch !== ch.toLowerCase() ? .74 : .58;
}

function wrap(text, limit, measure) {
  const lines = [];
  for (const paragraph of text.split('\n')) {
    // Words stay whole; CJK may break between any two characters.
    const tokens = paragraph.match(/[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uff60]|\s+|[^\s\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uff60]+/g) || [];
    let line = '';
    for (const token of tokens) {
      if (measure((line + token).trimEnd()) <= limit) { line += token; continue; }
      if (line.trim()) lines.push(line.trimEnd());
      line = '';
      if (!token.trim()) continue;
      for (const ch of token) {
        if (line && measure(line + ch) > limit) { lines.push(line); line = ''; }
        line += ch;
      }
    }
    if (line.trim()) lines.push(line.trimEnd());
  }
  return lines;
}

// Largest size at which the text fits the box; truncated with an ellipsis only at the smallest size.
function fit(text, w, h, max, {min, lines = 2, font = SANS, weight = 400, track = 0, leading = 1.18}) {
  const mono = font === MONO;
  const wide = (font === HEAVY ? 1.18 : weight >= 600 ? 1.09 : 1) * 1.06;
  const measure = size => value => [...value].reduce((sum, ch) => sum + (advance(ch, mono) * wide + track) * size, 0);
  let size = Math.min(max, h / leading);
  const floor = Math.min(min, size);
  for (;;) {
    const rows = wrap(text, w, measure(size));
    if (rows.length <= lines && rows.length * size * leading <= h + .01) {
      // Avoid splitting a word while a smaller size can still keep it whole.
      const whole = text.split(/\s+/).every(word => /[\u2e80-\uffff]/.test(word) || measure(size)(word) <= w);
      if (whole || size <= floor) return {rows, size, leading};
    }
    if (size <= floor) {
      const count = Math.max(1, Math.min(lines, Math.floor((h + .01) / (size * leading))));
      const kept = rows.slice(0, count);
      if (rows.length > count) {
        let last = kept[count - 1];
        while (last && measure(size)(`${last}…`) > w) last = [...last].slice(0, -1).join('');
        kept[count - 1] = `${last.trimEnd()}…`;
      }
      return {rows: kept, size, leading};
    }
    size = Math.max(floor, size * .93);
  }
}

function words(c, b, value, max, options = {}) {
  const {color = '#ffffff', font = SANS, weight = 400, track = 0, align = 'center', italic = false,
    upper = false, valign = 'middle', extra} = options;
  const text = String(value ?? '').trim();
  if (!text || b.w <= 0 || b.h <= 0) return null;
  const shown = upper ? text.toLocaleUpperCase('en-US') : text;
  const {rows, size, leading} = fit(shown, b.w, b.h, max, {min: c.m * .022, ...options, font, weight, track});
  const height = rows.length * size * leading;
  const y = valign === 'top' ? b.y : valign === 'bottom' ? b.y + b.h - height : b.y + (b.h - height) / 2;
  return {type: 'text', text: rows.join('\n'), style: style(box(b.x, y, b.w, height), {
    color, fontFamily: font, fontWeight: weight, fontStyle: italic ? 'italic' : 'normal',
    fontSize: num(size), lineHeight: `${num(size * leading)}px`, letterSpacing: num(track * size),
    textAlign: align, whiteSpace: 'pre', overflow: 'hidden', ...extra,
  })};
}
const present = layers => layers.filter(Boolean);

// ---------------------------------------------------------------- media

const moving = (c, i) => i >= 0 && c.picks[i]?.kind === 'video';
const available = c => c.picks.length > 0 || c.cover;
const lead = c => c.cover ? -1 : c.kind === 'outro' ? c.picks.length - 1 : 0;

// `zoom` keeps the visible rectangle fixed: the picture grows inside it and the excess is clipped.
function media(c, b, index, {offset, zoom = 1, radius = 0, fit: objectFit = 'cover', filter, alpha = 1} = {}) {
  if (index < 0 && !c.cover || index >= c.picks.length) return null;
  const extra = {objectFit, opacity: num(alpha)};
  if (radius) extra.borderRadius = typeof radius === 'string' ? radius : num(radius);
  if (filter) extra.filter = filter;
  if (zoom > 1.0005) {
    extra.transform = `scale(${num(zoom)})`;
    extra.transformOrigin = '50% 50%';
    extra.clipPath = `inset(${num((1 - 1 / zoom) * 50)}%)`;
  }
  if (offset !== undefined && moving(c, index)) {
    const last = Math.max(0, Math.floor(c.picks[index].seconds * c.fps) - 1);
    return {type: 'video', index, offset: Math.round(clamp(offset, 0, last)), style: style(b, extra)};
  }
  return {type: 'image', index, style: style(b, extra)};
}

// A picture in the theme's own mount. `caption` is only asked for where prints never overlap.
function print(c, b, index, {frame = c.look.frame, caption = false, offset} = {}) {
  const {accent, paper} = c.look;
  const u = Math.min(b.w, b.h);
  const shadow = `0px ${num(u * .025)}px ${num(u * .07)}px rgba(0,0,0,0.34)`;
  let back = [], front = [], inner = b, radius = 0;
  if (frame === 'polaroid') {
    const p = u * .05;
    back = [fill(b, '#fbfaf5', {boxShadow: shadow})];
    inner = box(b.x + p, b.y + p, b.w - 2 * p, b.h - p - u * .18);
  } else if (frame === 'tape' || frame === 'pin') {
    const p = u * .03;
    back = [fill(b, '#fffdf7', {boxShadow: shadow})];
    inner = shrink(b, p);
    front = frame === 'tape'
      ? [fill(box(b.x + b.w * .36, b.y - u * .035, b.w * .28, u * .075), 'rgba(240,222,160,0.82)', {transform: `rotate(${index % 2 ? 4 : -3}deg)`})]
      : [disc(b.x + b.w / 2, b.y + u * .025, u * .028, accent, {boxShadow: shadow})];
  } else if (frame === 'mat' || frame === 'postcard') {
    const p = u * (frame === 'mat' ? .07 : .045);
    back = [fill(b, paper, {boxShadow: shadow})];
    inner = shrink(b, p);
    if (frame === 'mat') front = [shape(shrink(b, p * .55), {border: `${num(Math.max(1, u * .003))}px solid rgba(60,50,40,0.45)`})];
    else front = [fill(box(b.x + b.w - u * .2, b.y + p * .4, u * .13, u * .15), accent, {border: `${num(u * .012)}px dashed #fffaf0`})];
  } else if (frame === 'film') {
    back = [fill(b, '#0b0a09')];
    inner = shrink(b, u * .035, u * .13);
    for (let k = 0; k < 8; k++) {
      const x = b.x + b.w * (k + .28) / 8;
      for (const y of [b.y + u * .037, b.y + b.h - u * .093]) front.push(fill(box(x, y, b.w / 18, u * .056), '#e9dfc9', {borderRadius: num(u * .008)}));
    }
  } else if (frame === 'round') {
    radius = u * .09;
    back = [fill(b, '#ffffff', {borderRadius: num(radius), boxShadow: shadow})];
    inner = shrink(b, u * .025);
    radius *= .75;
  } else if (frame === 'blob') {
    radius = index % 2 ? '12% 7% 14% 6% / 8% 13% 7% 12%' : '7% 13% 6% 12% / 12% 7% 13% 8%';
  } else if (frame === 'gold') {
    back = [fill(b, '#c8a45c', {boxShadow: shadow}), fill(shrink(b, u * .012), '#15110d')];
    inner = shrink(b, u * .035);
  } else if (frame === 'line') {
    inner = shrink(b, u * .03);
    front = [shape(b, {border: `${num(Math.max(1.5, u * .006))}px solid ${accent}`})];
  }
  const picture = media(c, inner, index, {radius, offset});
  if (!picture) return [];
  const label = caption && index >= 0 ? String(c.picks[index]?.caption ?? '').trim() : '';
  if (label && u >= c.m * .2) {
    if (frame === 'polaroid') {
      const under = box(inner.x, inner.y + inner.h, inner.w, b.y + b.h - inner.y - inner.h);
      front.push(words(c, shrink(under, 0, under.h * .12), label, c.m * .03, {color: '#26221d', font: SERIF, italic: true, lines: 1}));
    } else {
      const strip = box(inner.x + inner.w * .06, inner.y + inner.h * .76, inner.w * .88, inner.h * .18);
      front.push(fill(strip, 'rgba(10,10,14,0.74)'), words(c, shrink(strip, strip.w * .04, strip.h * .08), label, c.m * .028, {lines: 1}));
    }
  }
  return present([...back, picture, ...front]);
}

// ---------------------------------------------------------------- arrangements of several prints

function grid(area, n, gap, cols) {
  const rows = Math.ceil(n / cols);
  const h = (area.h - gap * (rows - 1)) / rows;
  const w = (area.w - gap * (cols - 1)) / cols;
  return Array.from({length: n}, (_, i) => {
    const row = Math.floor(i / cols);
    const inRow = Math.min(cols, n - row * cols);
    const left = area.x + (area.w - inRow * w - (inRow - 1) * gap) / 2;
    return box(left + (i % cols) * (w + gap), area.y + row * (h + gap), w, h);
  });
}

function mosaic(area, n, gap, depth = 0) {
  if (n === 1) return [area];
  const first = Math.floor(n / 2);
  const share = clamp(first / n + (depth % 2 ? -.06 : .08), .3, .7);
  const across = area.w >= area.h;
  const size = (across ? area.w : area.h) - gap;
  const a = across ? box(area.x, area.y, size * share, area.h) : box(area.x, area.y, area.w, size * share);
  const b = across ? box(area.x + a.w + gap, area.y, size - a.w, area.h) : box(area.x, area.y + a.h + gap, area.w, size - a.h);
  return [...mosaic(a, first, gap, depth + 1), ...mosaic(b, n - first, gap, depth + 1)];
}

// Each layout returns boxes (with optional `r` tilt), inside `area`.
function layout(c, name, area, n) {
  const gap = c.m * .025;
  const tall = area.h > area.w;
  const cols = Math.max(1, Math.min(n, Math.round(Math.sqrt(n * area.w / area.h / 1.1)) || 1));
  const centred = (w, h) => box(area.x + (area.w - w) / 2, area.y + (area.h - h) / 2, w, h);
  if (n === 1) {
    const w = Math.min(area.w * .84, area.h * (tall ? .8 : 1.45));
    const single = centred(w, Math.min(area.h * .86, w / (tall ? .8 : 1.35)));
    return [{...single, r: ['stack', 'scatter', 'fan'].includes(name) ? -2 : 0}];
  }
  if (name === 'grid') return grid(area, n, gap, cols);
  if (name === 'gallery') return grid(shrink(area, area.w * .03, area.h * .08), n, gap * 2.6, cols);
  if (name === 'row') return grid(tall ? area : centred(area.w, area.h * .72), n, gap, tall ? 1 : n);
  if (name === 'columns') {
    const count = tall ? 2 : Math.min(n, 4);
    const w = (area.w - gap * (count - 1)) / count;
    const per = Math.ceil(n / count);
    const h = (area.h * .9 - gap * (per - 1)) / per;
    return Array.from({length: n}, (_, i) => box(area.x + (i % count) * (w + gap),
      area.y + Math.floor(i / count) * (h + gap) + (i % count % 2 ? area.h * .1 : 0), w, h));
  }
  if (name === 'wall') {
    return grid(shrink(area, area.w * .045, 0), n, gap, cols).map((b, i, all) => {
      const row = new Set(all.slice(0, i + 1).map(o => o.y)).size - 1;
      return {...b, x: b.x + (row % 2 ? 1 : -1) * area.w * .035};
    });
  }
  if (name === 'mosaic') return mosaic(area, n, gap);
  if (name === 'hero' || name === 'hero-flip') {
    const flip = name === 'hero-flip';
    const main = tall ? box(area.x, area.y + (flip ? area.h * .34 + gap : 0), area.w, area.h * .66 - gap)
      : box(area.x + (flip ? area.w * .34 + gap : 0), area.y, area.w * .66 - gap, area.h);
    const rest = tall ? box(area.x, area.y + (flip ? 0 : area.h * .66), area.w, area.h * .34)
      : box(area.x + (flip ? 0 : area.w * .66), area.y, area.w * .34, area.h);
    return [main, ...grid(rest, n - 1, gap, tall ? Math.min(3, n - 1) : n > 4 ? 2 : 1)];
  }
  if (name === 'strip') {
    const count = Math.min(n, 3);
    const band = tall ? centred(area.w * .76, area.h) : centred(area.w, Math.min(area.h * .66, area.w / count * .95));
    return grid(band, count, gap * .4, tall ? 1 : count);
  }
  if (name === 'diptych') return grid(tall ? centred(area.w * .9, area.h) : centred(area.w, area.h * .82), 2, gap * 1.6, tall ? 1 : 2);
  if (name === 'spread') {
    const pages = tall ? [box(area.x, area.y, area.w, area.h / 2 - gap), box(area.x, area.y + area.h / 2 + gap, area.w, area.h / 2 - gap)]
      : [box(area.x, area.y, area.w / 2 - gap * 2, area.h), box(area.x + area.w / 2 + gap * 2, area.y, area.w / 2 - gap * 2, area.h)];
    const left = Math.ceil(Math.min(n, 4) / 2);
    return pages.flatMap((page, side) => {
      const count = side ? Math.min(n, 4) - left : left;
      return count ? grid(shrink(page, page.w * .05, page.h * .07), count, gap, tall ? count : 1) : [];
    });
  }
  if (name === 'scatter') {
    return grid(shrink(area, area.w * .02, area.h * .03), n, gap, cols).map((b, i) => {
      const inner = shrink(b, b.w * .05, b.h * .05);
      return {...inner, x: inner.x + jitter(i) * b.w * .03, y: inner.y + jitter(i, 1) * b.h * .03, r: jitter(i, 2) * 3.5};
    });
  }
  // The remaining layouts overlap on purpose, so they never carry captions.
  const w = Math.min(area.w * .62, area.h * .66 * (tall ? .82 : 1.3));
  const h = w / (tall ? .82 : 1.3);
  if (name === 'stack') {
    return Array.from({length: n}, (_, i) => ({...centred(w, h),
      x: area.x + (area.w - w) / 2 + jitter(i) * (area.w - w) * .28,
      y: area.y + (area.h - h) / 2 + jitter(i, 3) * (area.h - h) * .28, r: jitter(i, 5) * 7}));
  }
  if (name === 'fan') {
    return Array.from({length: n}, (_, i) => {
      const t = i / (n - 1) - .5;
      return {...box(area.x + (area.w - w * .8) / 2 + t * (area.w - w * .8) * .82,
        area.y + (area.h - h * .8) / 2 + t * t * area.h * .18, w * .8, h * .8), r: t * 18};
    });
  }
  // cascade
  return Array.from({length: n}, (_, i) => {
    const t = i / (n - 1);
    return {...box(area.x + t * (area.w - w * .86), area.y + t * (area.h - h * .86), w * .86, h * .86), r: i % 2 ? 1.5 : -1.5};
  });
}
const OVERLAPPING = ['stack', 'fan', 'cascade', 'roll'];

// ---------------------------------------------------------------- backgrounds and ornaments

const lines = (angle, step, color) => `repeating-linear-gradient(${angle}deg, ${color} 0px 1.5px, transparent 1.5px ${num(step)}px)`;

function ground(c, extra = []) {
  const {bg, bg2} = c.look;
  const images = bg2 ? [`linear-gradient(160deg, ${bg}, ${bg2})`] : [];
  return fill(c.full, bg, {backgroundImage: [...extra, ...images].join(', ') || 'none'});
}

function airmail(c, y) {
  return shape(box(c.W * .02, y, c.W * .96, c.H * .018), {backgroundImage:
    `repeating-linear-gradient(-55deg, ${c.look.accent} 0px ${num(c.m * .025)}px, transparent ${num(c.m * .025)}px ${num(c.m * .04)}px, #2f5f8f ${num(c.m * .04)}px ${num(c.m * .065)}px, transparent ${num(c.m * .065)}px ${num(c.m * .08)}px)`});
}

function sprockets(c) {
  const tall = c.H > c.W;
  const size = c.m * .026;
  return Array.from({length: 28}, (_, i) => {
    const t = (i + .3) / 14;
    const side = i < 14 ? c.m * .016 : (tall ? c.W : c.H) - c.m * .016 - size;
    const along = (t % 1) * (tall ? c.H : c.W);
    return fill(box(tall ? side : along, tall ? along : side, size, size), '#d9ccb0', {borderRadius: num(size * .2), opacity: .7});
  });
}

const frameRule = (c, inset, color, weight, extra) => shape(shrink(c.full, c.m * inset), {border: `${num(c.u * weight)}px solid ${color}`, ...extra});

// Ornaments live in the outer margin, clear of the text safe area.
const DECOR = {
  journal: c => [ground(c, [lines(0, c.m * .045, 'rgba(70,55,35,0.14)')]), fill(box(c.W * .032, 0, c.u * 3, c.H), 'rgba(170,60,45,0.5)'),
    ...Array.from({length: 14}, (_, i) => fill(box(c.W * (.04 + i * .068), c.H * .962, c.W * .038, c.u * 6), c.look.accent))],
  passport: c => [ground(c), frameRule(c, .022, '#c9a558', 4), frameRule(c, .036, '#c9a558', 1.5),
    ring(c.W * .93, c.H * .09, c.m * .075, c.look.accent, c.u * 5, {opacity: .7}),
    ring(c.W * .93, c.H * .09, c.m * .055, c.look.accent, c.u * 2, {opacity: .7}),
    shape(box(c.W * .02, c.H * .9, c.m * .2, c.m * .075), {border: `${num(c.u * 4)}px solid ${c.look.accent}`, borderRadius: num(c.u * 14), transform: 'rotate(-11deg)', opacity: .65})],
  cinema: c => [ground(c)],
  postcard: c => [ground(c), airmail(c, c.H * .014), airmail(c, c.H * .968)],
  box: c => [ground(c, [lines(92, c.m * .03, 'rgba(255,220,170,0.07)')]), frameRule(c, .02, '#8a5a34', 18),
    frameRule(c, .042, 'rgba(0,0,0,0.45)', 8), disc(c.W * .5, c.H * .975, c.m * .012, '#c8a45c')],
  film: c => [ground(c), ...sprockets(c)],
  magazine: c => [ground(c), fill(box(c.W * .07, c.H * .03, c.W * .86, c.u * 5), c.look.ink), fill(box(c.W * .07, c.H * .962, c.W * .86, c.u * 2), c.look.ink),
    fill(box(0, c.H * .045, c.W * .03, c.H * .3), c.look.accent)],
  atlas: c => [ground(c, [lines(0, c.m * .1, 'rgba(30,70,90,0.17)'), lines(90, c.m * .1, 'rgba(30,70,90,0.17)')]),
    ...[.17, .23, .29].map(r => ring(c.W * .04, c.H * .93, c.m * r, 'rgba(60,110,90,0.3)', c.u * 2)),
    ring(c.W * .93, c.H * .08, c.m * .055, c.look.ink, c.u * 2), segment(c.W * .93, c.H * .08 + c.m * .07, c.W * .93, c.H * .08 - c.m * .07, c.u * 3, c.look.accent)],
  table: c => [ground(c, [lines(3, c.m * .13, 'rgba(0,0,0,0.3)'), lines(91, c.m * .017, 'rgba(255,225,185,0.05)')])],
  letters: c => [ground(c), fill(box(0, 0, c.W * .025, c.H), c.look.accent), fill(box(c.W * .975, 0, c.W * .025, c.H), c.look.accent),
    fill(box(c.W * .06, c.H * .955, c.W * .88, c.u * 8), c.look.ink)],
  mosaic: c => [ground(c), ...Array.from({length: 10}, (_, i) => fill(box(c.W * i / 10, c.H * .975, c.W / 10, c.H * .025), i % 3 ? c.look.accent : '#f2c14e'))],
  summer: c => [ground(c), disc(c.W * .91, c.H * .09, c.m * .13, '#ffd45c'), ring(c.W * .91, c.H * .09, c.m * .17, 'rgba(255,212,92,0.55)', c.u * 6),
    ...[0, 1, 2].map(i => shape(box(-c.W * .2, c.H * (.945 + i * .02), c.W * 1.4, c.H * .2), {backgroundColor: ['#1f9aa5', '#167985', '#0f5964'][i], borderRadius: '50% 50% 0% 0%'}))],
  documentary: c => [ground(c), fill(box(c.W * .07, c.H * .045, c.W * .1, c.u * 4), c.look.accent)],
  pulse: c => [ground(c), fill(box(-c.W * .2, c.H * .93, c.W * 1.4, c.H * .12), c.look.accent, {transform: 'rotate(-3deg)'}),
    fill(box(c.W * .72, -c.H * .03, c.W * .4, c.H * .055), c.look.accent, {transform: 'rotate(5deg)'})],
  watercolour: c => [ground(c), ...[[.04, .07, .3, '#7fb7c9'], [.97, .2, .24, '#e7a58f'], [.88, .97, .34, '#9fbf94'], [.08, .9, .2, '#e8cb80']]
    .map(([x, y, r, color]) => disc(c.W * x, c.H * y, c.m * r, color, {opacity: .42, filter: `blur(${num(c.m * .035)}px)`}))],
  museum: c => [ground(c), frameRule(c, .025, 'rgba(60,50,40,0.35)', 2)],
  wallpaper: c => [ground(c, [lines(90, c.m * .06, 'rgba(255,255,255,0.05)')]), fill(box(0, c.H * .015, c.W, c.u * 3), '#c9b186')],
  album: c => [ground(c), c.H > c.W ? fill(box(c.W * .04, c.H * .5, c.W * .92, c.u * 3), 'rgba(60,35,15,0.28)')
    : shape(box(c.W * .47, 0, c.W * .06, c.H), {backgroundImage: 'linear-gradient(90deg, transparent, rgba(60,35,15,0.24), transparent)'}),
    frameRule(c, .02, '#6b3f2a', 14)],
  finish: c => [ground(c), ...Array.from({length: 9}, (_, i) => disc(c.W * (.1 + i * .1), c.H * .963, c.m * .009, c.look.accent)),
    fill(box(c.W * .1, c.H * .963 - c.u, c.W * .8, c.u * 2), c.look.accent)],
  night: c => [ground(c), ...Array.from({length: 24}, (_, i) => disc(c.W * (.5 + jitter(i) * .48), c.H * (i % 2 ? .02 + Math.abs(jitter(i, 7)) * .03 : .95 + Math.abs(jitter(i, 8)) * .03), c.u * (2 + i % 3), '#dbe6ff', {opacity: .6}))],
  numbers: c => [ground(c, [lines(90, c.W / 12, 'rgba(255,255,255,0.07)')]), fill(box(c.W * .07, c.H * .955, c.W * .2, c.u * 10), c.look.accent)],
  credits: c => [ground(c), fill(box(c.W * .025, 0, c.u * 2, c.H), '#55524c'), fill(box(c.W * .975, 0, c.u * 2, c.H), '#55524c')],
  stamp: c => [ground(c, [lines(45, c.m * .022, 'rgba(90,60,30,0.07)')]), frameRule(c, .03, c.look.ink, 2, {borderStyle: 'dashed'})],
  screen: c => [ground(c), fill(box(0, 0, c.W, c.H * .012), c.look.accent)],
};

// ---------------------------------------------------------------- themes

// titles/prints/hooks list the three variant arrangements of each theme.
const theme = (decor, colors, type, frame, cut, titles, prints, hooks, extra) =>
  ({decor, ...colors, ...type, frame, cut, titles, prints, hooks, ...extra});
const colors = (bg, ink, paper, paperInk, accent, bg2) => ({bg, ink, paper, paperInk, accent, bg2});
const type = (font, weight = 700, upper = false, track = 0, italic = false) => ({font, weight, upper, track, italic});

const INTRO = {
  'road-trip-journal': theme('journal', colors('#d9c49c', '#33271a', '#fbf3df', '#33271a', '#b4532a'), type(SERIF, 700, false, 0, true), 'tape', 'wipe',
    ['split-left', 'stack', 'corner'], ['scatter', 'cascade', 'hero'], ['inset', 'bleed', 'duo']),
  'passport-adventure': theme('passport', colors('#14284a', '#f4e8c8', '#f1e7cf', '#1b2a47', '#c2503c', '#0b1830'), type(MONO, 700, true, .03), 'postcard', 'iris',
    ['type', 'split-right', 'center'], ['spread', 'stack', 'grid'], ['inset', 'window', 'bleed']),
  'cinematic-destination': theme('cinema', colors('#050608', '#f5f1e8', '#101216', '#f5f1e8', '#d6a75f'), type(SANS, 300, true, .22), 'none', 'dip',
    ['bleed-center', 'lower', 'upper'], ['strip', 'diptych', 'hero'], ['letterbox', 'bleed', 'window'], {zoom: .09}),
  'living-postcards': theme('postcard', colors('#e9dcc0', '#2c3550', '#fffaf0', '#2c3550', '#bd3f32'), type(BOOK, 700, false, .02, true), 'postcard', 'wipe',
    ['matted', 'split-left', 'lower-card'], ['fan', 'scatter', 'row'], ['inset', 'duo', 'bleed']),
  'memory-box': theme('box', colors('#3a2417', '#f6e7cd', '#f3e6cc', '#3b2818', '#c8a45c', '#1f130c'), type(BOOK, 400, false, .03), 'mat', 'dip',
    ['stack-flip', 'matted', 'center'], ['stack', 'gallery', 'fan'], ['inset', 'window', 'duo']),
  'filmstrip': theme('film', colors('#14110e', '#f2e7d0', '#e9dfc9', '#17120d', '#e06b2c'), type(MONO, 700, true, .06), 'film', 'blinds',
    ['stack', 'split-right', 'lower'], ['strip', 'grid', 'row'], ['inset', 'bleed', 'duo']),
  'travel-magazine': theme('magazine', colors('#f4f1ea', '#151515', '#ffffff', '#151515', '#d7352b'), type(SERIF, 700, true, -.015), 'none', 'wipe',
    ['upper', 'split-left', 'stack-flip'], ['hero', 'columns', 'mosaic'], ['bleed', 'window', 'duo']),
  'animated-atlas': theme('atlas', colors('#cfe0d6', '#173b45', '#f5efdc', '#173b45', '#c4562f', '#e6e0c4'), type(BOOK, 700, false, .05), 'line', 'iris',
    ['corner', 'split-right', 'type'], ['cascade', 'gallery', 'hero-flip'], ['window', 'inset', 'bleed']),
  'polaroid-table': theme('table', colors('#6e4b31', '#fff6e6', '#fbfaf5', '#2b2119', '#e8a23a', '#4a301f'), type(SERIF, 700, false, 0, true), 'polaroid', 'flash',
    ['matted', 'corner', 'lower-card'], ['scatter', 'stack', 'fan'], ['inset', 'duo', 'window']),
  'destination-letters': theme('letters', colors('#f0ead9', '#1d2d5c', '#1d2d5c', '#f7f0dc', '#e85d3d'), type(HEAVY, 900, true, -.02), 'none', 'blinds',
    ['type', 'stack-flip', 'lower'], ['columns', 'row', 'mosaic'], ['window', 'bleed', 'duo']),
  'highlights-mosaic': theme('mosaic', colors('#111318', '#ffffff', '#ffffff', '#111318', '#35c2a5'), type(SANS, 700, true, .04), 'none', 'flash',
    ['center', 'panel-left', 'stack'], ['mosaic', 'grid', 'wall'], ['bleed', 'duo', 'window']),
  'summer-memories': theme('summer', colors('#ffb56b', '#3a1d2e', '#fff6e8', '#3a1d2e', '#f0506e', '#ffd9a0'), type(SANS, 800, false, 0), 'round', 'wipe',
    ['stack', 'lower-card', 'split-right'], ['wall', 'fan', 'columns'], ['inset', 'bleed', 'duo']),
  'documentary': theme('documentary', colors('#0e0f10', '#f2f2ee', '#16181a', '#f2f2ee', '#e2b93b'), type(SANS, 600, false, .005), 'none', 'dip',
    ['lower', 'panel-left', 'split-right'], ['diptych', 'hero', 'gallery'], ['bleed', 'letterbox', 'window'], {zoom: .045}),
  'adventure-pulse': theme('pulse', colors('#101014', '#ffffff', '#f4ff3d', '#101014', '#ff4d24'), type(HEAVY, 900, true, -.01, true), 'line', 'flash',
    ['panel-right', 'type', 'lower'], ['cascade', 'mosaic', 'row'], ['bleed', 'duo', 'inset'], {zoom: .12, pace: .75}),
  'watercolour-journey': theme('watercolour', colors('#f7f2e8', '#2f4550', '#fffdf8', '#2f4550', '#5f93a6'), type(BOOK, 400, false, .02, true), 'blob', 'dip',
    ['split-right', 'matted', 'stack-flip'], ['scatter', 'gallery', 'cascade'], ['window', 'inset', 'duo']),
  'hero-photograph': theme('museum', colors('#ede8df', '#262320', '#fbf8f1', '#262320', '#8a6f4d'), type(SERIF, 400, true, .14), 'mat', 'dip',
    ['matted', 'bleed-center', 'split-left'], ['gallery', 'hero-flip', 'diptych'], ['inset', 'bleed', 'letterbox'], {zoom: .035}),
};

const OUTRO = {
  'final-postcard': theme('postcard', colors('#2f4a63', '#fff6e4', '#fff8e8', '#2a3350', '#c84a38', '#1c2f44'), type(BOOK, 700, false, .01, true), 'postcard', 'wipe',
    ['lower-card', 'matted', 'split-left'], ['stack', 'row', 'fan'], ['inset', 'bleed', 'duo']),
  'journey-complete': theme('finish', colors('#10352f', '#eef7ee', '#f3f1e4', '#10352f', '#e7b84b', '#0a221f'), type(SANS, 800, true, .08), 'line', 'iris',
    ['type', 'stack-flip', 'panel-right'], ['row', 'hero-flip', 'grid'], ['window', 'bleed', 'inset']),
  'memory-wall': theme('wallpaper', colors('#4b5560', '#fbf6ea', '#fbf6ea', '#2d3138', '#e0604a', '#363e47'), type(SERIF, 700), 'pin', 'dip',
    ['center', 'stack', 'panel-left'], ['wall', 'scatter', 'mosaic'], ['inset', 'duo', 'bleed']),
  'closing-album': theme('album', colors('#e8d8b9', '#3f2a1c', '#f8efdc', '#3f2a1c', '#8c3f2b', '#d9c39b'), type(BOOK, 400, false, .03), 'mat', 'wipe',
    ['split-right', 'matted', 'type'], ['spread', 'gallery', 'diptych'], ['inset', 'window', 'duo']),
  'last-look': theme('night', colors('#070b16', '#eef2ff', '#111a30', '#eef2ff', '#8fb3ff', '#101a33'), type(SERIF, 400, false, .04), 'none', 'dip',
    ['lower', 'bleed-center', 'upper'], ['hero', 'strip', 'diptych'], ['bleed', 'letterbox', 'window'], {zoom: -.08, fade: .8}),
  'polaroid-farewell': theme('table', colors('#8a6a52', '#fff8ee', '#fdfbf4', '#33261c', '#d9534f', '#5b4030'), type(SERIF, 400, false, 0, true), 'polaroid', 'flash',
    ['corner', 'matted', 'stack'], ['fan', 'stack', 'scatter'], ['inset', 'window', 'duo']),
  'then-and-now': theme('documentary', colors('#1b1b1f', '#f5f2ea', '#f5f2ea', '#1b1b1f', '#59b8c9', '#101013'), type(SANS, 700, false, .01), 'line', 'blinds',
    ['pair', 'pair-offset', 'pair-inset'], ['diptych', 'cascade', 'hero'], ['bleed', 'duo', 'window']),
  'trip-in-numbers': theme('numbers', colors('#1f2a8a', '#ffffff', '#ffffff', '#141a57', '#ffcf40', '#111750'), type(HEAVY, 900, true, 0), 'none', 'blinds',
    ['numbers-row', 'numbers-list', 'numbers-hero'], ['mosaic', 'grid', 'columns'], ['bleed', 'duo', 'window']),
  'rolling-memories': theme('credits', colors('#121110', '#eae6dc', '#201e1b', '#eae6dc', '#b9a27a'), type(SERIF, 400, true, .1), 'mat', 'dip',
    ['split-left', 'split-right', 'stack'], ['roll', 'roll-left', 'roll-right'], ['inset', 'letterbox', 'bleed']),
  'signature-stamp': theme('stamp', colors('#e7dcc6', '#47291f', '#f4ecda', '#47291f', '#a8362a'), type(MONO, 700, true, .04), 'tape', 'iris',
    ['stamp-round', 'stamp-slab', 'stamp-corner'], ['grid', 'stack', 'row'], ['inset', 'bleed', 'duo']),
  'cinematic-fade': theme('cinema', colors('#000000', '#f3efe6', '#0b0b0c', '#f3efe6', '#9c8a6e'), type(SERIF, 400, true, .26), 'none', 'dip',
    ['bleed-center', 'type', 'lower'], ['diptych', 'strip', 'gallery'], ['letterbox', 'window', 'bleed'], {zoom: .06, fade: 1.8}),
  'creator-end-screen': theme('screen', colors('#15171d', '#ffffff', '#242833', '#ffffff', '#ff5a5f', '#0c0d11'), type(SANS, 800), 'round', 'wipe',
    ['slots-below', 'slots-side', 'slots-above'], ['row', 'grid', 'hero'], ['bleed', 'inset', 'duo']),
};

export const themes = {intro: Object.keys(INTRO), outro: Object.keys(OUTRO)};

// ---------------------------------------------------------------- title compositions

// Stamp, rule, title and subtitle, fitted into `b` and held still once they have arrived.
function titleBlock(c, b, {color, align = 'center', valign = 'middle', scale = 1} = {}) {
  const {spec, look, m} = c;
  const stamp = String(spec.stamp ?? '').trim();
  const subtitle = String(spec.subtitle ?? '').trim();
  const stampH = stamp ? Math.min(b.h * .14, m * .06) : 0;
  const subH = subtitle ? Math.min(b.h * .24, m * .12) : 0;
  const gap = Math.min(b.h * .04, m * .02);
  const rule = Math.max(2, c.u * 4);
  const common = {color, align};
  const kicker = words(c, box(b.x, 0, b.w, stampH), stamp, m * .032, {...common, font: SANS, weight: 700, track: .16, upper: true, lines: 1, valign: 'top'});
  const sub = words(c, box(b.x, 0, b.w, subH), subtitle, m * .042, {...common, font: look.font === HEAVY ? SANS : look.font, italic: look.italic, lines: 2, valign: 'top'});
  // The title takes whatever the two short lines leave.
  const titleH = b.h - (kicker?.style.height ?? 0) - (sub?.style.height ?? 0) - rule - 3 * gap;
  const title = words(c, box(b.x, 0, b.w, titleH), spec.title, m * .12 * scale,
    {...common, font: look.font, weight: look.weight, track: look.track, italic: look.italic, upper: look.upper, lines: 4, min: m * .028, valign: 'top'});
  const parts = [kicker, title, sub];
  const used = parts.reduce((sum, p) => sum + (p ? p.style.height + gap : 0), rule);
  let y = valign === 'top' ? b.y : valign === 'bottom' ? b.y + b.h - used : b.y + (b.h - used) / 2;
  const out = [];
  const delays = [0, .1, .22];
  parts.forEach((part, i) => {
    if (part) {
      part.style.top = num(y);
      y += part.style.height + gap;
      const t = c.enter(delays[i], .55);
      out.push(...group([part], {cx: b.x + b.w / 2, cy: y, alpha: t, dy: (1 - t) * m * .022 * c.amp}));
    }
    if (i === 1 && (kicker || title || sub)) {
      const length = Math.min(b.w * .22, m * .16) * c.enter(.12, .6);
      const x = align === 'left' ? b.x : align === 'right' ? b.x + b.w - length : b.x + (b.w - length) / 2;
      out.push(fill(box(x, y, length, rule), look.accent));
      y += rule + gap;
    }
  });
  return out;
}

const camera = (c, t = c.progress) => 1 + Math.abs(c.look.zoom ?? .055) * c.amp * ((c.look.zoom ?? 0) < 0 ? 1 - t : t);

// A picture for the title composition: moving footage only where it fills the frame.
function feature(c, b, {bleed = false, index = lead(c), contain = false} = {}) {
  if (!available(c)) return [];
  if (bleed) return present([media(c, c.full, index, {zoom: camera(c), offset: c.local})]);
  if (contain) return print(c, b, index, {frame: 'mat'});
  return print(c, b, index);
}

// Text that sits over a picture gets an opaque card or a dense scrim, so contrast never depends on footage.
function card(c, b, {solid = false, align, valign, scale} = {}) {
  const {look} = c;
  const t = c.enter(0, .5);
  const backing = solid ? fill(b, look.paper, {opacity: num(.96 * t), boxShadow: `0px ${num(c.u * 10)}px ${num(c.u * 34)}px rgba(0,0,0,0.35)`})
    : fill(b, '#07080a', {opacity: num(.74 * t)});
  const inner = shrink(b, Math.max(c.m * .03, b.w * .05), Math.max(c.m * .025, b.h * .08));
  return [backing, fill(box(b.x, b.y, b.w, Math.max(3, c.u * 6)), look.accent, {opacity: num(t)}),
    ...titleBlock(c, inner, {color: solid ? look.paperInk : '#ffffff', align, valign, scale})];
}

function compose(c, name, variant) {
  const {W, H, m, look, safe} = c;
  const tall = H > W * 1.1;
  // Side-by-side columns are too narrow for a title on a square frame, so those compositions stack.
  const narrow = W < H * 1.2;
  const has = available(c);
  const back = DECOR[look.decor](c);
  const onGround = (b, options) => titleBlock(c, b, {color: look.ink, ...options});
  const align = ['left', 'center', 'right'][variant];
  if (name === 'type' || !has && !/^(numbers|stamp|slots)/.test(name)) {
    const b = shrink(safe, safe.w * (has ? .04 : .06), safe.h * .1);
    const picture = has && c.picks.length > 1 ? 1 : 0;
    if (!picture) return [...back, ...onGround(b, {align: has ? 'center' : align, scale: 1.35})];
    const strip = box(safe.x, safe.y + safe.h * .7, safe.w, safe.h * .28);
    return [...back, ...onGround(box(b.x, safe.y + safe.h * .03, b.w, safe.h * .62), {align: 'center', scale: 1.4}),
      ...grid(strip, Math.min(c.picks.length, tall ? 3 : 5), m * .02, Math.min(c.picks.length, tall ? 3 : 5))
        .flatMap((cell, i) => print(c, cell, i))];
  }
  if (name === 'lower') return [...back, ...feature(c, null, {bleed: true}),
    ...card(c, box(safe.x, H * (tall ? .63 : .6), safe.w * (tall ? 1 : .68), H * (tall ? .3 : .33)), {align: 'left'})];
  if (name === 'lower-card') return [...back, ...feature(c, null, {bleed: true}),
    ...card(c, box(W * (tall ? .09 : .18), H * (tall ? .64 : .62), W * (tall ? .82 : .64), H * (tall ? .28 : .31)), {solid: true})];
  if (name === 'upper') return [...back, ...feature(c, null, {bleed: true}),
    ...card(c, box(safe.x, safe.y, safe.w, H * (tall ? .28 : .34)), {solid: look.decor === 'magazine', align: look.decor === 'magazine' ? 'left' : 'center', scale: 1.15})];
  if (name === 'center') return [...back, ...feature(c, null, {bleed: true}),
    ...card(c, box(W * (tall ? .09 : .2), H * .3, W * (tall ? .82 : .6), H * .4), {solid: true})];
  if (name === 'bleed-center') return [...back, ...feature(c, null, {bleed: true}),
    fill(c.full, '#05060a', {opacity: num(.5 * c.enter(0, .7))}), ...titleBlock(c, shrink(safe, safe.w * .05, safe.h * .2), {color: '#ffffff', scale: 1.1})];
  if (name === 'panel-left' || name === 'panel-right') {
    const right = name === 'panel-right';
    const panel = narrow ? box(safe.x, H * .6, safe.w, H * .33) : box(right ? W * .55 : safe.x, safe.y, W * .38, safe.h);
    return [...back, ...feature(c, null, {bleed: true}), ...card(c, panel, {solid: true, align: right ? 'right' : 'left'})];
  }
  if (name === 'split-left' || name === 'split-right') {
    const right = name === 'split-right';
    const half = narrow ? box(safe.x, right ? safe.y + safe.h * .45 : safe.y, safe.w, safe.h * .55)
      : box(right ? safe.x + safe.w * .46 : safe.x, safe.y + safe.h * .04, safe.w * .54, safe.h * .92);
    const rest = narrow ? box(safe.x, right ? safe.y : safe.y + safe.h * .59, safe.w, safe.h * .41)
      : box(right ? safe.x : safe.x + safe.w * .59, safe.y + safe.h * .1, safe.w * .41, safe.h * .8);
    return [...back, ...feature(c, half), ...onGround(rest, {align: narrow ? (right ? 'right' : 'center') : 'left'})];
  }
  if (name === 'stack' || name === 'stack-flip') {
    const flip = name === 'stack-flip';
    const picture = box(safe.x, flip ? safe.y + safe.h * .38 : safe.y, safe.w, safe.h * .62);
    const text = box(safe.x, flip ? safe.y : safe.y + safe.h * .66, safe.w, safe.h * .34);
    return [...back, ...feature(c, picture), ...onGround(text)];
  }
  if (name === 'matted') {
    const w = Math.min(safe.w * .9, safe.h * .66 * (tall ? .9 : 1.5));
    const picture = box((W - w) / 2, safe.y, w, safe.h * .66);
    return [...back, ...feature(c, picture, {contain: look.decor === 'museum'}), ...onGround(box(safe.x + safe.w * .08, safe.y + safe.h * .69, safe.w * .84, safe.h * .31))];
  }
  if (name === 'corner') {
    const text = box(safe.x, safe.y, safe.w * (tall ? 1 : .55), safe.h * (tall ? .48 : .72));
    const picture = tall ? box(safe.x + safe.w * .12, safe.y + safe.h * .54, safe.w * .84, safe.h * .44)
      : box(safe.x + safe.w * .6, safe.y + safe.h * .34, safe.w * .4, safe.h * .62);
    return [...back, ...group(feature(c, picture), {cx: picture.x + picture.w / 2, cy: picture.y + picture.h / 2, rot: 2.5}),
      ...onGround(text, {align: 'left', scale: 1.15})];
  }
  return SPECIAL[name](c, back);
}

// Numbers come only from what is on screen or what the user confirmed, and say so.
function statistics(c) {
  const {labels} = c;
  const photos = c.picks.filter(p => p.kind === 'photo').length;
  return [[c.stops.length, labels.stops], [photos, labels.photos], [c.picks.length - photos, labels.clips]].filter(([n]) => n > 0);
}

function stat(c, b, [value, label], i, align = 'center') {
  const t = c.enter(.3 + i * .16, .6);
  const number = box(b.x, b.y, b.w, b.h * .68);
  return group(present([
    words(c, number, String(value), b.h * .56, {color: c.look.accent, font: HEAVY, weight: 900, lines: 1, align}),
    words(c, box(b.x, b.y + b.h * .7, b.w, b.h * .28), label, c.m * .03, {color: c.look.ink, weight: 700, track: .12, upper: true, lines: 2, align}),
  ]), {cx: b.x + b.w / 2, cy: b.y + b.h / 2, alpha: t, dy: (1 - t) * c.m * .02 * c.amp});
}

// The first and last picks side by side, in the order given. `thenOnTop` draws the earlier one last.
function pair(c, a, b, thenOnTop = false) {
  if (c.picks.length < 2) return feature(c, box(a.x, a.y, b.x + b.w - a.x, b.y + b.h - a.y));
  const ends = [[0, c.labels.then, a, -1], [c.picks.length - 1, c.labels.now, b, 1]];
  if (thenOnTop) ends.reverse();
  return ends.flatMap(([index, fallback, cell, from]) => {
    const t = c.enter(from > 0 ? .35 : 0, .6);
    const tag = box(cell.x + cell.w * .08, cell.y + cell.h * .72, cell.w * .6, Math.min(cell.h * .15, c.m * .075));
    const layers = present([...print(c, cell, index), fill(tag, c.look.accent), words(c, shrink(tag, tag.w * .06, tag.h * .1),
      String(c.picks[index].caption ?? '').trim() || fallback, c.m * .03, {color: onColor(c.look.accent), weight: 700, upper: true, lines: 1})]);
    return group(layers, {cx: cell.x + cell.w / 2, cy: cell.y + cell.h / 2, alpha: t, dx: (1 - t) * c.m * .04 * c.amp * from});
  });
}

const SPECIAL = {
  'pair': (c, back) => {
    const tall = c.H > c.W * 1.1;
    const area = box(c.safe.x, c.safe.y, c.safe.w, c.safe.h * .7);
    const [a, b] = grid(area, 2, c.m * .02, tall ? 1 : 2);
    return [...back, ...pair(c, a, b), ...titleBlock(c, box(c.safe.x, c.safe.y + c.safe.h * .73, c.safe.w, c.safe.h * .27), {color: c.look.ink})];
  },
  'pair-offset': (c, back) => {
    const tall = c.H > c.W * 1.1;
    const {x, y, w, h} = c.safe;
    const top = y + h * .3;
    const a = tall ? box(x, top, w * .82, h * .33) : box(x, top, w * .47, h * .58);
    const b = tall ? box(x + w * .18, top + h * .36, w * .82, h * .33) : box(x + w * .53, top + h * .12, w * .47, h * .58);
    return [...back, ...pair(c, a, b), ...titleBlock(c, box(x, y, w, h * .27), {color: c.look.ink, align: 'left'})];
  },
  'pair-inset': (c, back) => {
    const tall = c.H > c.W * 1.1;
    const {x, y, w, h} = c.safe;
    const now = tall ? box(x, y + h * .34, w, h * .66) : box(x + w * .36, y, w * .64, h);
    const then = tall ? box(x + w * .5, y + h * .3, w * .46, h * .22) : box(x + w * .72, y + h * .04, w * .26, h * .32);
    const text = tall ? box(x, y, w, h * .28) : box(x, y, w * .32, h * .58);
    const layers = c.picks.length > 1 ? pair(c, then, now, true) : feature(c, now);
    return [...back, ...layers, ...titleBlock(c, text, {color: c.look.ink, align: 'left'})];
  },
  'numbers-row': (c, back) => {
    const stats = statistics(c);
    const tall = c.H > c.W * 1.1;
    const {x, y, w, h} = c.safe;
    const area = box(x, y + h * .46, w, h * (tall ? .5 : .4));
    const cells = stats.length ? grid(area, stats.length, c.m * .03, tall && stats.length > 2 ? 2 : stats.length) : [];
    return [...back, ...titleBlock(c, box(x, y, w, h * (stats.length ? .4 : 1)), {color: c.look.ink}), ...cells.flatMap((cell, i) => stat(c, cell, stats[i], i))];
  },
  'numbers-list': (c, back) => {
    const stats = statistics(c);
    const tall = c.H > c.W * 1.1;
    const {x, y, w, h} = c.safe;
    const text = tall ? box(x, y, w, h * (stats.length ? .4 : 1)) : box(x, y, w * (stats.length ? .54 : 1), h);
    const list = tall ? box(x, y + h * .45, w, h * .55) : box(x + w * .62, y + h * .06, w * .38, h * .88);
    const cells = stats.length ? grid(list, stats.length, c.m * .03, 1) : [];
    return [...back, ...titleBlock(c, text, {color: c.look.ink, align: 'left'}),
      ...cells.flatMap((cell, i) => [fill(box(cell.x, cell.y, cell.w * c.enter(.2 + i * .1, .7), c.u * 3), c.look.ink, {opacity: .35}), ...stat(c, cell, stats[i], i, 'left')])];
  },
  'numbers-hero': (c, back) => {
    const stats = statistics(c);
    const {x, y, w, h} = c.safe;
    const hero = box(x, y, w, h * .48);
    const cells = stats.length > 1 ? grid(box(x, y + h * .5, w, h * .19), stats.length - 1, c.m * .03, stats.length - 1) : [];
    const picture = available(c) ? [media(c, c.full, lead(c), {filter: 'brightness(0.24) saturate(0.7)'})] : [];
    return present([...back, ...picture, ...(stats.length ? stat(c, hero, stats[0], 0) : []), ...cells.flatMap((cell, i) => stat(c, cell, stats[i + 1], i + 1)),
      ...titleBlock(c, box(x, y + h * (stats.length ? .72 : 0), w, h * (stats.length ? .28 : 1)), {color: '#ffffff'})]);
  },
  'stamp-round': (c, back) => {
    const d = Math.min(c.safe.w, c.safe.h) * .98;
    const [cx, cy] = [c.W / 2, c.H / 2];
    const t = c.enter(0, .45);
    const scale = 1 + (1 - t) * .12 * c.amp;
    const rings = [ring(cx, cy, d / 2, c.look.accent, c.u * 9), ring(cx, cy, d * .46, c.look.accent, c.u * 3)];
    const text = titleBlock(c, box(cx - d * .33, cy - d * .29, d * .66, d * .58), {color: c.look.ink});
    return [...back, ...group(rings, {cx, cy, scale, alpha: t, rot: -5}), ...group(text, {cx, cy, rot: -5})];
  },
  'stamp-slab': (c, back) => {
    const {x, y, w, h} = c.safe;
    const slab = box(x + w * .04, y + h * .2, w * .92, h * .6);
    const [cx, cy] = [c.W / 2, c.H / 2];
    const t = c.enter(0, .45);
    const edge = [shape(slab, {border: `${num(c.u * 10)}px double ${c.look.accent}`, borderRadius: num(c.u * 24)})];
    const pictures = c.picks.length > 1 ? [0, c.picks.length - 1].flatMap((index, i) =>
      print(c, box(i ? x + w * .7 : x + w * .04, i ? y + h * .83 : y, w * .26, h * .17), index)) : feature(c, box(x + w * .36, y, w * .28, h * .17));
    return [...back, ...pictures, ...group(edge, {cx, cy, rot: -2.5, scale: 1 + (1 - t) * .1 * c.amp, alpha: t}),
      ...group(titleBlock(c, shrink(slab, slab.w * .08, slab.h * .1), {color: c.look.ink}), {cx, cy, rot: -2.5})];
  },
  'stamp-corner': (c, back) => {
    const narrow = c.W < c.H * 1.2;
    const {x, y, w, h} = c.safe;
    const picture = !available(c) ? [] : feature(c, narrow ? box(x, y, w, h * .42) : box(x, y, w * .56, h));
    const area = !picture.length ? shrink(c.safe, w * .04, h * .04) : narrow ? box(x, y + h * .44, w, h * .56) : box(x + w * .59, y + h * .1, w * .41, h * .8);
    const d = Math.min(area.w, area.h);
    const [cx, cy] = [area.x + area.w / 2, area.y + area.h / 2];
    const t = c.enter(0, .45);
    const rings = [ring(cx, cy, d / 2, c.look.accent, c.u * 7), ring(cx, cy, d * .455, c.look.accent, c.u * 2.5)];
    return [...back, ...picture, ...group(rings, {cx, cy, alpha: t, scale: 1 + (1 - t) * .14 * c.amp}),
      ...titleBlock(c, box(cx - d * .35, cy - d * .31, d * .7, d * .62), {color: c.look.ink})];
  },
  'slots-below': (c, back) => endScreen(c, back, 0),
  'slots-side': (c, back) => endScreen(c, back, 1),
  'slots-above': (c, back) => endScreen(c, back, 2),
};

// Empty targets for the platform's own end-screen elements. Nothing is drawn inside them.
function endScreen(c, back, arrangement) {
  const {x, y, w, h} = c.safe;
  const tall = c.H > c.W * 1.1;
  const slot = (sx, sy, sw) => {
    const b = box(sx, sy, sw, sw * 9 / 16);
    return [fill(b, c.look.paper, {borderRadius: num(c.u * 10)}), shape(b, {border: `${num(c.u * 3)}px solid ${c.look.ink}`, borderRadius: num(c.u * 10), opacity: .75})];
  };
  const circle = (cx, cy, r) => [disc(cx, cy, r, c.look.paper), ring(cx, cy, r, c.look.accent, c.u * 7)];
  let text, targets;
  if (tall) {
    const sw = Math.min(w * .84, h * .2 * 16 / 9);
    const textY = [y, y + h * .7, y + h * .36][arrangement];
    const tops = [[.3, .55], [.02, .25], [.02, .73]][arrangement];
    text = box(x, textY, w, h * .24);
    targets = [...slot((c.W - sw) / 2, y + h * tops[0], sw), ...slot((c.W - sw) / 2, y + h * tops[1], sw),
      ...circle(c.W / 2, y + h * [.86, .585, .665][arrangement], Math.min(c.m * .09, h * .052))];
  } else if (arrangement === 1) {
    const sw = Math.min(w * .42, h * .46 * 16 / 9);
    text = box(x, y, w * .5, h * .58);
    targets = [...slot(x + w - sw, y, sw), ...slot(x + w - sw, y + h - sw * 9 / 16, sw), ...circle(x + w * .25, y + h * .8, Math.min(c.m * .11, h * .17))];
  } else {
    const sw = Math.min(w * .36, h * .48 * 16 / 9);
    const sy = arrangement ? y : y + h - sw * 9 / 16;
    text = box(x, arrangement ? y + h * .58 : y, w, h * .42);
    targets = [...slot(x, sy, sw), ...slot(x + w - sw, sy, sw), ...circle(c.W / 2, sy + sw * 9 / 32, Math.min(c.m * .11, w * .1))];
  }
  const t = c.enter(.25, .6);
  return [...back, ...group(targets, {cx: c.W / 2, cy: c.H / 2, alpha: t}), ...titleBlock(c, text, {color: c.look.ink})];
}

// ---------------------------------------------------------------- sections

function hookScene(c) {
  const {W, H, look, safe, m} = c;
  const count = Math.max(1, c.cuts.length - 1);
  let k = 0;
  while (k < count - 1 && c.local >= c.cuts[k + 1]) k++;
  const i = c.picks.length ? k % c.picks.length : -1;
  const from = c.cuts[k] ?? 0;
  const span = Math.max(1, (c.cuts[k + 1] ?? c.length) - from);
  const offset = c.local - from;
  const t = offset / span;
  const settle = c.amp ? ease(offset / (c.fps * .4)) : 1;
  const tall = H > W * 1.1;
  const mode = look.hooks[c.variant];
  const zoom = camera(c, t);
  const draw = (b, extra) => media(c, b, i, {offset, ...extra});
  let out;
  // Captions sit inside the picture they describe.
  let on = box(safe.x + safe.w * (tall ? .04 : .18), safe.y, safe.w * (tall ? .92 : .64), safe.h);
  const within = b => box(b.x + b.w * .08, b.y + b.h * .04, b.w * .84, b.h * .82);
  if (mode === 'bleed') out = [draw(c.full, {zoom})];
  else if (mode === 'letterbox') {
    const bar = H * (tall ? .14 : .11);
    out = [draw(c.full, {zoom}), fill(box(0, 0, W, bar), '#000000'), fill(box(0, H - bar, W, bar), '#000000')];
  } else if (mode === 'window') {
    const w = safe.w * (tall ? 1 : k % 2 ? .66 : .78);
    const b = box(safe.x + (safe.w - w) * (k % 2), safe.y + safe.h * .05, w, safe.h * .9);
    on = within(b);
    out = [...DECOR[look.decor](c), draw(b, {zoom, radius: look.frame === 'round' ? m * .05 : 0}),
      fill(box(k % 2 ? safe.x : b.x + b.w + c.u * 16, b.y + b.h - c.u * 8, Math.max(0, safe.w - w - c.u * 16), c.u * 8), look.accent)];
  } else if (mode === 'duo' && c.picks.length > 1) {
    const other = (i + 1) % c.picks.length;
    const main = tall ? box(safe.x, safe.y, safe.w, safe.h * .66) : box(safe.x, safe.y, safe.w * .66, safe.h);
    const side = tall ? box(safe.x + safe.w * .14, safe.y + safe.h * .7, safe.w * .72, safe.h * .3)
      : box(safe.x + safe.w * .69, safe.y + safe.h * .24, safe.w * .31, safe.h * .52);
    on = within(main);
    out = [...DECOR[look.decor](c), draw(main, {zoom}), ...group(print(c, side, other), {cx: side.x + side.w / 2, cy: side.y + side.h / 2,
      alpha: settle, rot: k % 2 ? 1.5 : -1.5})];
  } else {
    const b = shrink(safe, safe.w * (tall ? 0 : .08), safe.h * (tall ? .08 : .01));
    // A rotated mount cannot carry its own clip, so the whole print drifts instead of zooming.
    const layers = print(c, b, i, {offset});
    on = within(b);
    out = [...DECOR[look.decor](c), ...group(layers, {cx: W / 2, cy: H / 2, rot: (k % 2 ? 1 : -1) * (look.frame === 'none' ? 0 : 1.2),
      scale: .985 + .015 * settle + .012 * t * c.amp})];
  }
  const caption = String(c.picks[i]?.caption ?? '').trim();
  if (caption) {
    const strip = box(on.x, on.y + on.h - H * .085, on.w, H * .085);
    out.push(fill(strip, '#08090c', {opacity: num(.76 * settle)}), ...group(present([words(c, shrink(strip, strip.w * .04, strip.h * .1), caption, m * .038, {lines: 2})]),
      {cx: W / 2, cy: strip.y, alpha: settle}));
  }
  return present(out);
}

function printsScene(c) {
  const {look, safe, fps, m} = c;
  const name = look.prints[c.variant];
  const back = DECOR[look.decor](c);
  if (name.startsWith('roll')) return [...back, ...roll(c, name)];
  // Rows and feature layouts turn pictures into slivers or orphans beyond a few.
  const most = {mosaic: 8, wall: 8, row: 4, hero: 5, 'hero-flip': 5}[name] ?? 6;
  const n = Math.min(c.picks.length, most);
  const boxes = layout(c, name, shrink(safe, safe.w * .015, safe.h * .02), n);
  const seconds = c.length / fps;
  const step = n > 1 ? Math.min(.32, seconds * .45 / (n - 1)) : 0;
  const caption = !OVERLAPPING.includes(name);
  return [...back, ...boxes.flatMap((b, i) => {
    const t = c.enter(i * step, Math.min(.65, seconds * .35));
    const drift = c.amp * c.progress * m * .006;
    return group(print(c, b, i, {caption}), {cx: b.x + b.w / 2, cy: b.y + b.h / 2, alpha: t,
      rot: (b.r ?? 0) + (b.r ? (1 - t) * 3 * c.amp : 0), dy: (1 - t) * m * .04 * c.amp - (b.r ? drift : 0), scale: 1 + (1 - t) * .025 * c.amp});
  })];
}

// A column of prints travelling up, like credits. Reduced motion shows one still column.
function roll(c, name) {
  const {W, H, safe, m, look} = c;
  const tall = H > W * 1.1;
  const w = tall ? safe.w * .82 : safe.w * .42;
  const x = name === 'roll-left' ? safe.x : name === 'roll-right' ? safe.x + safe.w - w : (W - w) / 2;
  const h = w * (tall ? .78 : .66);
  const gap = m * .035;
  const n = c.amp ? Math.min(c.picks.length, 8) : Math.min(c.picks.length, Math.max(1, Math.floor((safe.h + gap) / (h + gap))));
  const height = n * (h + gap) - gap;
  const travel = c.amp ? Math.max(0, height - safe.h) : 0;
  const top = height > safe.h ? safe.y - travel * ease(c.progress * 1.1 - .05) : safe.y + (safe.h - height) / 2;
  const out = Array.from({length: n}, (_, i) => box(x, top + i * (h + gap), w, h))
    .flatMap((b, i) => b.y < H && b.y + b.h > 0 ? print(c, b, i) : []);
  if (!tall && name !== 'roll') {
    const side = box(name === 'roll-left' ? safe.x + w + safe.w * .06 : safe.x, safe.y + safe.h * .3, safe.w - w - safe.w * .06, safe.h * .4);
    out.push(...present([words(c, side, c.spec.stamp || c.spec.title, m * .055, {color: look.ink, font: look.font, upper: true, track: .1, lines: 3})]));
  }
  return out;
}

function routeScene(c) {
  const {W, H, look, safe, m, u, labels} = c;
  const tall = H > W * 1.1;
  const all = c.stops;
  const limit = 7;
  const stops = all.length <= limit ? all : Array.from({length: limit}, (_, i) => all[Math.round(i * (all.length - 1) / (limit - 1))]);
  const n = stops.length;
  const area = box(safe.x, safe.y + safe.h * .02, safe.w, safe.h * .85);
  const shown = stops.map((name, i) => {
    const t = i / (n - 1);
    const row = area.h / n;
    const y = area.y + row * (i + .5);
    if (c.variant === 2) {
      // Staircase: one row per stop.
      const x = area.x + area.w * (.04 + t * .4);
      return {name, x, y, label: box(x + m * .04, y - row * .36, area.x + area.w - x - m * .04, row * .72), align: 'left'};
    }
    if (tall || n > 5) {
      const x = area.x + area.w * (c.variant === 1 ? .1 : i % 2 ? .34 : .12);
      return {name, x, y, label: box(x + m * .045, y - row * .36, area.x + area.w - x - m * .045, row * .72), align: 'left'};
    }
    const cell = area.w / n;
    const x = area.x + cell * (i + .5);
    const high = c.variant === 1 || i % 2 === 0;
    const level = area.y + area.h * (c.variant === 1 ? .52 : high ? .4 : .62);
    const above = c.variant === 1 ? i % 2 === 0 : high;
    return {name, x, y: level, align: 'center',
      label: box(x - cell * .47, above ? level - m * .04 - area.h * .24 : level + m * .04, cell * .94, area.h * .24)};
  });
  const out = [...DECOR[look.decor](c)];
  const drawn = clamp((c.local / c.length - .08) / .62);
  const reach = c.amp ? ease(drawn) * (n - 1) : n - 1;
  for (let i = 0; i < n - 1; i++) {
    const a = shown[i], b = shown[i + 1];
    const part = clamp(reach - i);
    out.push(segment(a.x, a.y, b.x, b.y, u * 3, look.ink, {opacity: .25}));
    if (part > 0) out.push(segment(a.x, a.y, lerp(a.x, b.x, part), lerp(a.y, b.y, part), u * 8, look.accent));
  }
  shown.forEach((stop, i) => {
    const t = c.amp ? clamp(reach - i + 1) : c.enter(0, .5);
    out.push(disc(stop.x, stop.y, m * .022, look.accent, {opacity: num(.35 + .65 * t)}), disc(stop.x, stop.y, m * .009, look.ink));
    const label = words(c, stop.label, stop.name, m * .045, {color: look.ink, font: look.font === HEAVY ? SANS : look.font, weight: 700, align: stop.align, lines: 2});
    if (label) out.push(...group([label], {cx: stop.x, cy: stop.y, alpha: t}));
  });
  const count = all.length > limit ? `  ·  ${limit} / ${all.length}` : '';
  out.push(...present([words(c, box(safe.x, safe.y + safe.h * .91, safe.w, safe.h * .08), `${labels.schematic}${count}`, m * .028,
    {color: look.ink, weight: 700, track: .12, upper: true, lines: 1})]));
  return out;
}

const SCENES = {hook: hookScene, route: routeScene, prints: printsScene, title: c => compose(c, c.look.titles[c.variant], c.variant)};

// ---------------------------------------------------------------- timing

const snap = (at, beats, reach, lo, hi) => {
  let best = at, distance = reach + 1;
  for (const beat of beats) if (beat >= lo && beat <= hi && Math.abs(beat - at) < distance) { best = beat; distance = Math.abs(beat - at); }
  return Math.round(clamp(best, lo, Math.max(lo, hi)));
};

const MINIMUM = {hook: 1.2, route: 2.2, prints: 1.8, title: 2.5};
const WEIGHT = {hook: 1.15, route: .8, prints: .9, title: 1.25};

// The title is guaranteed; other sections are dropped, not squeezed, when the scene is short.
function plan(spec, frames, fps) {
  const picks = spec.picks ?? [];
  const wanted = [...new Set(spec.sections?.length ? spec.sections : ['hook', 'prints', 'title'])].filter(s => s in MINIMUM);
  if (!wanted.includes('title')) wanted.push('title');
  let names = wanted.filter(s => s === 'title'
    || s === 'hook' && (picks.length > 0 || spec.cover)
    || s === 'route' && (spec.stops?.filter(v => String(v).trim()).length ?? 0) > 1
    || s === 'prints' && picks.length > (wanted.includes('hook') ? 1 : 0));
  const seconds = frames / fps;
  for (const drop of ['route', 'prints', 'hook']) {
    if (names.reduce((sum, s) => sum + MINIMUM[s], 0) > seconds + 1e-6) names = names.filter(s => s !== drop);
  }
  const spare = Math.max(0, seconds - names.reduce((sum, s) => sum + MINIMUM[s], 0));
  const total = names.reduce((sum, s) => sum + WEIGHT[s], 0);
  const beats = spec.beats ?? [];
  const edges = [0];
  let at = 0;
  names.forEach((name, i) => {
    at += (MINIMUM[name] + spare * WEIGHT[name] / total) * fps;
    if (i === names.length - 1) return edges.push(frames);
    const lo = edges[i] + Math.ceil(MINIMUM[name] * fps);
    const hi = frames - Math.ceil(names.slice(i + 1).reduce((sum, s) => sum + MINIMUM[s], 0) * fps);
    edges.push(snap(at, beats, fps * .45, lo, Math.max(lo, hi)));
  });
  return names.map((name, i) => ({name, from: edges[i], to: edges[i + 1]}));
}

// Cut points inside the highlights, local to the section, on the beat where one is close.
function cuts(spec, section, fps, pace) {
  const length = section.to - section.from;
  const shot = {gentle: 1.7, lively: 1, reduced: 2.2}[spec.motion] ?? 1.7;
  const count = clamp(Math.floor(length / fps / (shot * pace)), 1, Math.max(1, spec.picks?.length ?? 0));
  const beats = (spec.beats ?? []).map(b => b - section.from);
  const out = [0];
  const min = Math.ceil(fps * .6);
  for (let i = 1; i < count; i++) {
    const at = i * length / count;
    const lo = out[i - 1] + min;
    const hi = length - (count - i) * min;
    if (lo <= hi) out.push(snap(at, beats, length / count * .3, lo, hi));
  }
  out.push(length);
  return out;
}

// Opaque colour covers each change of section, so no two compositions ever show through each other.
function transition(c, sections, frame) {
  const out = [];
  for (let i = 1; i < sections.length; i++) {
    const edge = sections[i].from;
    const half = Math.max(1, Math.round(Math.min(c.fps * .28, (sections[i - 1].to - sections[i - 1].from) / 8, (sections[i].to - edge) / 8)));
    const at = frame + .5 - edge;
    if (Math.abs(at) >= half) continue;
    const cover = ease(1 - Math.abs(at) / half);
    const {cut, bg, accent} = c.look;
    const {W, H} = c;
    if (!c.amp || cut === 'dip') out.push(fill(c.full, bg, {opacity: num(cover)}));
    else if (cut === 'flash') out.push(fill(c.full, '#fff8ea', {opacity: num(cover)}));
    else if (cut === 'wipe') out.push(fill(box((at < 0 ? -1 : 1) * (1 - cover) * W, 0, W, H), accent));
    else if (cut === 'blinds') for (let k = 0; k < 6; k++) out.push(fill(box(k * W / 6, 0, W / 6 * cover + (cover > .98 ? 1 : 0), H), bg));
    else {
      // iris: a disc large enough to cover the corners.
      out.push(disc(W / 2, H / 2, Math.hypot(W, H) / 2 * cover * 1.02, accent));
    }
  }
  return out;
}

const DEFAULT_LABELS = {schematic: 'Schematic route · not to scale', stops: 'Stops', photos: 'Photos featured', clips: 'Clips featured', then: 'Then', now: 'Now'};

export function bookend(spec, frame, frames, fps, width, height) {
  const table = spec.kind === 'outro' ? OUTRO : INTRO;
  if (!Object.hasOwn(table, spec.theme)) throw new Error(`Unknown ${spec.kind} theme: ${String(spec.theme)}`);
  const total = Math.max(1, Math.round(frames));
  const at = clamp(Math.floor(frame), 0, total - 1);
  const base = table[spec.theme];
  const accent = /^#[0-9a-f]{6}$/i.test(spec.accent ?? '') ? spec.accent : base.accent;
  const look = {...base, accent};
  const W = width, H = height, m = Math.min(W, H);
  const sections = plan(spec, total, fps);
  const section = sections.find(s => at < s.to) ?? sections[sections.length - 1];
  const local = at - section.from;
  const length = Math.max(1, section.to - section.from);
  const c = {
    spec, fps, W, H, m, look, local, length,
    kind: spec.kind === 'outro' ? 'outro' : 'intro',
    u: m / 1080,
    full: box(0, 0, W, H),
    safe: box(W * .07, H * .07, W * .86, H * .86),
    variant: clamp(Math.round(spec.variant || 1), 1, 3) - 1,
    amp: spec.motion === 'reduced' ? 0 : spec.motion === 'lively' ? 1.8 : 1,
    picks: spec.picks ?? [],
    cover: Boolean(spec.cover),
    stops: (spec.stops ?? []).map(s => String(s).trim()).filter(Boolean),
    labels: {...DEFAULT_LABELS, ...spec.labels},
    progress: length > 1 ? local / (length - 1) : 1,
    // Entrances are over early in every section; after that the composition holds.
    enter: (delay, duration) => {
      const scale = Math.min(1, length / fps / 2.5);
      return ease((local / fps - delay * scale) / (duration * scale));
    },
  };
  c.cuts = section.name === 'hook' ? cuts(spec, section, fps, look.pace ?? 1) : [];
  const layers = [...SCENES[section.name](c), ...transition(c, sections, at)];
  if (c.kind === 'outro' && look.fade) {
    const span = Math.min(look.fade * fps, total * .18);
    const gone = ease((at - (total - 1 - span)) / span);
    if (gone > 0) layers.push(fill(c.full, '#000000', {opacity: num(gone)}));
  }
  return layers;
}
