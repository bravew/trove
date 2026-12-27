// Shared by the capture page and React. No browser state, wall clock or mutable RNG.
const clamp01 = x => Math.min(1, Math.max(0, x));
const ease = x => x ** 3 * (10 + x * (6 * x - 15));
const ramp = (t, start, span) => ease(clamp01((t - start) / span));
const lerp = (a, b, t) => a + (b - a) * t;
const px = n => `${n}px`;
const fit = (ratio, x, y, w, h) => ({x, y, w: Math.min(w, h * ratio), h: Math.min(h, w / ratio)});

// Reserve the holds first. If there isn't time for every detail, feature one or assemble directly.
export function schedule(scene) {
  const {length, photos, album, motion, pace} = scene;
  const n = photos.length;
  const move = pace === 'quick' ? 1 : pace === 'calm' ? 1.4 : 1.2;
  const slot = 1.6 + move;
  const room = length - 1.5;
  const each = album.presentation === 'detail-each' && room >= n * slot;
  const feature = each ? n : ['hero-first', 'detail-each'].includes(album.presentation) && room >= slot + (n > 1 ? 0.7 : 0) ? 1 : 0;
  const hold = feature ? Math.min(2.8, (room - (n > feature ? 0.7 : 0)) / feature - move) : 0;
  const family = motion === 'calm' ? album.motions[album.variant % 2] : motion;
  return {move, hold, feature, family, start: feature * (move + hold), end: Math.max(0.01, room > 0.8 ? room : length * 0.8)};
}

export function pose(scene, plan, box, i, t) {
  const {width: W, height: H, photos} = scene;
  const {family, feature, hold, move, start, end} = plan;
  const reduced = family === 'reduced';
  const fixed = { ...box, alpha: 1, reveal: 1, light: 1, detail: null };
  if (i < feature) {
    const born = i * (move + hold);
    const u = ramp(t, born + hold, move);
    const big = fit(photos[i].w / photos[i].h, W / 2, H / 2, W * .9, H * .9);
    const alpha = i === 0 ? 1 : ramp(t, born, .28);
    const ratio = big.w / box.w;
    // Don't fly across the screen to land in a very small slot.
    if (reduced || ratio > 2.75 || Math.hypot(box.x / W - .5, box.y / H - .5) > .49) {
      return {...fixed, alpha: u, detail: {...big, alpha: alpha * (1 - u)}};
    }
    const scale = ratio ** (1 - u);
    return {...fixed, x: lerp(big.x, box.x, u), y: lerp(big.y, box.y, u), w: box.w * scale, h: box.h * scale, alpha};
  }
  const count = photos.length - feature;
  const span = Math.max(.01, end - start);
  const entry = Math.min(span, 1.1, Math.max(.65, span / count));
  const born = start + (i - feature) * (span - entry) / Math.max(1, count - 1);
  const u = ramp(t, born, entry);
  const alpha = i === 0 ? 1 : u;
  if (i === 0) return fixed;
  if (family === 'lift') return {...fixed, alpha, y: box.y + .035 * H * (1 - u)};
  if (family === 'slide') return {...fixed, alpha, x: box.x + .04 * W * (1 - u)};
  if (family === 'unveil') return {...fixed, alpha, reveal: u};
  if (family === 'illuminate') return {...fixed, alpha, light: .55 + u * .45};
  return {...fixed, alpha};
}

// Fit balanced rows to a bounded rectangle. Transposition gives columns with the same guarantees.
function pack(ratios, area, gap, vertical = false, stagger = false) {
  if (vertical) {
    const transposed = {x: area.y, y: area.x, w: area.h, h: area.w};
    return pack(ratios.map(r => 1 / r), transposed, gap, false, stagger)
      .map(b => ({x: b.y, y: b.x, w: b.h, h: b.w}));
  }
  let best = -Infinity, result = [];
  const n = ratios.length;
  for (let count = 1; count <= n; count++) {
    const rows = Array.from({length: count}, (_, i) => ratios.slice(Math.round(i * n / count), Math.round((i + 1) * n / count)));
    const heights = rows.map(row => (area.w - gap * (row.length - 1)) / row.reduce((a,b) => a+b));
    const free = area.h - gap * (count - 1);
    if (free <= 0 || heights.some(h => h <= 0)) continue;
    // Share spare height evenly. A lone portrait must not squeeze a wide row.
    let remaining = free;
    const caps = [...heights].sort((a,b) => a-b);
    let limit = free;
    for (const [i, cap] of caps.entries()) {
      limit = remaining / (count-i);
      if (cap >= limit) break;
      remaining -= cap;
    }
    const total = heights.reduce((sum, h) => sum + Math.min(h, limit), 0);
    let top = area.y + (free - total) / 2;
    const boxes = [];
    rows.forEach((row, j) => {
      const h = Math.min(heights[j], limit);
      const extra = area.w - h * row.reduce((a,b) => a+b) - gap * (row.length - 1);
      let left = area.x + extra * (stagger ? (j % 2 ? .86 : .14) : .5);
      for (const ratio of row) {
        const w = h * ratio;
        boxes.push({x: left + w / 2, y: top + h / 2, w, h});
        left += w + gap;
      }
      top += h + gap;
    });
    const score = boxes.reduce((sum, b) => sum + Math.sqrt(b.w * b.h), 0);
    if (score > best) { best = score; result = boxes; }
  }
  return result;
}

export function arrange(scene) {
  const {width: W, height: H, album, photos} = scene;
  const layout = album.layouts[album.variant];
  const wide = W >= H;
  const ratios = photos.map(p => p.w / p.h);
  const n = photos.length;
  const edge = Math.min(W, H);
  const tight = album.mount === 'tile';
  const margin = tight ? .025 : album.mount === 'bare' ? .105 : .075;
  const x = W * margin, y = H * (album.mount === 'scope' ? .16 : margin);
  const w = W - 2*x, h = H - 2*y;
  const gap = edge * (tight ? .009 : layout === 'scatter' ? .056 : .032);
  const area = {x, y, w, h};
  if (n === 1) return [fit(ratios[0], W/2, H/2, w, h)];
  if (layout === 'rows' || layout === 'columns' || layout === 'scatter') {
    return pack(ratios, area, gap, layout === 'columns', layout === 'scatter');
  }
  const cut = (lo, hi) => wide ? {x: x+w*lo, y, w: w*(hi-lo), h} : {x, y: y+h*lo, w, h: h*(hi-lo)};
  const half = gap / (wide ? w : h) / 2;
  const group = (rs, lo, hi) => pack(rs, cut(lo, hi), gap, !wide);
  if (layout === 'triptych' && n >= 3) {
    const mid = Math.floor((n-1)/2);
    return [...group(ratios.slice(0,mid), 0, .29-half), ...group([ratios[mid]], .29+half, .71-half),
      ...group(ratios.slice(mid+1), .71+half, 1)];
  }
  const first = layout === 'lead' ? 1 : Math.ceil(n/2);
  const seam = layout === 'lead' ? (n > 5 ? .44 : .57) : layout === 'split' ? .62 : .5;
  return [...group(ratios.slice(0,first), 0, seam-half), ...group(ratios.slice(first), seam+half, 1)];
}

// Each material is a composition of scalable marks rather than a stretched background bitmap.
function paper(mount, ink, unit) {
  const lines = (deg, step, color, weight = 1) => `repeating-linear-gradient(${deg}deg,${color} 0 ${px(weight*unit)},transparent ${px(weight*unit)} ${px(step*unit)})`;
  const glow = (x,y,c) => `radial-gradient(ellipse at ${x}% ${y}%,${c},transparent 67%)`;
  const fold = 'linear-gradient(90deg,transparent 46%,#43250518 49.6%,#42260355 50%,#fff5 50.2%,transparent 54%)';
  switch (mount) {
    case 'corner': return [fold, lines(120, 5, '#54351609'), glow(50,40,'#fff7')];
    case 'mat': return [lines(0,4,'#50391813'), lines(90,5,'#fff4'), glow(40,35,'#fff5')];
    case 'gallery': return [glow(30,0,'#ffe4b942'), glow(72,0,'#ffe6c235'), 'linear-gradient(transparent 75%,#0006)'];
    case 'instant': return [lines(0,90,'#ffffff08'), glow(35,25,'#ffffff20')];
    case 'tape': return [lines(0,28,'#713e2518'),lines(90,28,'#713e2518'),glow(70,0,'#fff4')];
    case 'chart': return [lines(0,72,ink+'24'),lines(90,72,ink+'24'),`repeating-radial-gradient(ellipse at 18% 64%,transparent 0 ${px(34*unit)},${ink}20 ${px(35*unit)} ${px(36*unit)})`];
    case 'postal': return [lines(132,6,'#ffffff21'),glow(30,40,'#fff6')];
    case 'journal': return [lines(0,34,ink+'30'), `linear-gradient(90deg,transparent 6%,#ae372760 6.1%,transparent 6.25%)`];
    case 'negative': return [glow(0,0,'#9b381435'),glow(100,80,'#db56271f')];
    case 'scope': return [glow(60,70,'#41629b55')];
    case 'slide': return [glow(50,50,'#defaff64'),lines(45,8,'#fff1')];
    case 'rice': return [lines(84,7,'#ac893715'),lines(5,4,'#fff3'),glow(15,40,'#fffc')];
    case 'brass': return [lines(135,14,ink+'0b'),glow(67,25,'#dfb67218')];
    default: return [];
  }
}

// h(tag, style, children, text, src) targets DOM nodes or React elements, never HTML strings.
export function albumScene(scene, seconds, h) {
  const {width: W, height: H, album, photos, background} = scene;
  const {ink, mount, grounds, ground, layouts, variant} = album;
  const unit = Math.min(W,H)/1080;
  const line = px(Math.max(.6, unit * 1.6));
  const rect = (x,y,w,d) => ({position:'absolute',left:px(x),top:px(y),width:px(w),height:px(d)});
  const panel = (style, children=[], text='') => h('div', {position:'absolute',boxSizing:'border-box',...style}, children, text);
  const image = (src,style) => h('img', {position:'absolute',display:'block',...style}, [], '', src);
  const full = rect(0,0,W,H);
  const bg = { ...full, overflow:'hidden', backgroundColor:grounds[ground], fontFamily:'Arial, sans-serif'};
  const base = [];
  const colors = background.colors || [];
  if (background.kind === 'auto') bg.backgroundImage = paper(mount, ink, unit).join(',') || 'none';
  else if (background.kind === 'blur') base.push(image(photos[0].src,{...full,objectFit:'cover',filter:`blur(${px(32*unit)}) brightness(.36)`,transform:'scale(1.15)'}));
  else if (background.src) base.push(image(background.src,{...full,objectFit:'cover'}));
  else if (colors.length > 1) bg.backgroundImage = `linear-gradient(145deg,${colors.join(',')})`;
  else if (colors.length) bg.backgroundColor = colors[0];
  const border = `${line} solid ${ink}`;
  const stripe = (x,y,w,d,color=ink) => panel({...rect(x,y,w,d),background:color});
  const ring = (x,y,size) => panel({...rect(x,y,size,size),border,borderRadius:'50%',opacity:.55});
  if (mount === 'postal') {
    for (const v of [.012,.965]) base.push(stripe(.014*W,v*H,.972*W,.023*H,`repeating-linear-gradient(-55deg,#ba443a 0 2%,transparent 2% 4%,#355f80 4% 6%,transparent 6% 8%)`));
    base.push(ring(.89*W,.05*H,.11*H));
  } else if (mount === 'scope') {
    base.push(stripe(0,0,W,.11*H,'#040407'),stripe(0,.89*H,W,.11*H,'#040407'));
  } else if (mount === 'brass' || mount === 'gallery') {
    base.push(panel({...rect(.028*W,.034*H,.944*W,.932*H),border,opacity:.48}));
    if (mount === 'brass') base.push(panel({...rect(.034*W,.044*H,.932*W,.912*H),border,opacity:.25}));
  } else if (mount === 'rice') {
    base.push(stripe(.93*W,.07*H,3*unit,.86*H,'#3c302780'),panel({...rect(.91*W,.82*H,42*unit,50*unit),background:ink,borderRadius:px(4*unit)}));
  } else if (mount === 'chart') {
    base.push(ring(.04*W,.05*H,120*unit),ring(.04*W+14*unit,.05*H+14*unit,92*unit),stripe(.04*W+59*unit,.05*H-12*unit,2*unit,144*unit));
  } else if (mount === 'folio' || mount === 'journal') {
    base.push(stripe(.05*W,.048*H,.90*W,2*unit),stripe(.05*W,.048*H,.08*W,8*unit));
  }
  if (mount === 'negative') {
    for (const y of [.02,.954]) base.push(stripe(.02*W,y*H,.96*W,.026*H,`repeating-linear-gradient(90deg,#f4e6cd 0 ${px(23*unit)},transparent ${px(23*unit)} ${px(56*unit)})`));
  }
  const title = [...(scene.place || []),scene.date].filter(Boolean).join('   /   ');
  if (title) base.push(panel({bottom:'1%',left:'50%',transform:'translateX(-50%)',maxWidth:'82%',
    color:'#fff',background:'#141518dc',padding:'.25em .9em',borderRadius:px(3*unit),fontSize:px(21*unit),
    letterSpacing:'.12em',overflow:'hidden',whiteSpace:'nowrap',textOverflow:'ellipsis'},[],title));
  const plan = schedule(scene);
  const boxes = arrange(scene);
  const details = [];
  const prints = boxes.map((slot,i) => {
    const p = pose(scene,plan,slot,i,seconds);
    const photo = photos[i];
    if (p.detail) {
      const b = p.detail;
      details.push(image(photo.src,{...rect(b.x-b.w/2,b.y-b.h/2,b.w,b.h),opacity:String(b.alpha),objectFit:'contain'}));
    }
    const frame = scene.frame === 'curated' ? mount : ({none:'bare',polaroid:'instant',gilt:'brass',print:'mat'}[scene.frame] || mount);
    const flat = ['bare','tile','scope','folio'].includes(frame);
    const pad = flat ? 0 : Math.min(unit*12,slot.w*.04,slot.h*.04);
    const edge = frame === 'instant' ? pad*2.2 : pad;
    const backing = ['brass','negative'].includes(frame) ? '#141212' : frame === 'slide' ? '#d6e4e5' : '#fffdf6';
    const tilt = layouts[variant] === 'scatter' && plan.family !== 'reduced' && i >= plan.feature ? [-2,1.5,-1,2][i%4] : 0;
    const style = {...rect(0,0,slot.w,slot.h),transformOrigin:'center',
      transform:`translate3d(${px(p.x-slot.w/2)},${px(p.y-slot.h/2)},0) scale(${p.w/slot.w}) rotate(${tilt}deg)`,
      opacity:String(p.alpha),filter:p.light < 1 ? `brightness(${p.light})` : 'none',
      clipPath:p.reveal < 1 ? `inset(-10% ${(1-p.reveal)*100}% -10% -10%)` : 'none'};
    const children = [];
    if (!flat) children.push(panel({...rect(-pad,-pad,slot.w+2*pad,slot.h+pad+edge),background:backing,
      border:['brass','gallery'].includes(frame) ? border : 'none',borderRadius:px(frame==='slide'?pad*.7:1),
      boxShadow:frame==='slide'?`0 0 ${px(36*unit)} #ccfaffaa`:`0 ${px(6*unit)} ${px(14*unit)} #160f0938`}));
    children.push(image(photo.src,{...rect(0,0,slot.w,slot.h),objectFit:'contain'}));
    if (frame === 'corner') {
      for (let k=0;k<4;k++) children.push(panel({...rect(k%2 ? slot.w-pad : -pad,k>1 ? slot.h-pad : -pad,2*pad,2*pad),background:'#584332',clipPath:'polygon(0 0,100% 0,0 100%)',transform:`rotate(${[0,90,270,180][k]}deg)`}));
    } else if (frame === 'tape') {
      children.push(panel({...rect(slot.w*.31,-pad*1.8,slot.w*.38,pad*3.5),background:'#ffefb9bf',transform:`rotate(${i%2?4:-3}deg)`}));
    } else if (frame === 'journal' || frame === 'chart' || frame === 'instant') {
      children.push(panel({left:'50%',top:px(-pad*1.4),width:px(2*pad),height:px(2*pad),borderRadius:'50%',background:ink,boxShadow:'0 2px 4px #0005'}));
    }
    if (photo.caption?.length) children.push(panel({bottom:'3%',left:'4%',maxWidth:'92%',color:'white',background:'#10121bd9',padding:'.35em .55em',fontSize:px(Math.min(28*unit,slot.w/14)),whiteSpace:'pre-line'},[],photo.caption.join('\\n')));
    return panel(style,children);
  });
  return panel(bg,[...base,...prints,...details]);
}
