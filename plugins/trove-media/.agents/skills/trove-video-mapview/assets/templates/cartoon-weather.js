/* Cartoon weather: sky tint, clouds, rain, snow, fog, lightning and a weather card.
 *
 * Every drop and flake is a function of the time alone, so a frame is the same
 * however it is reached. Near, middle and far layers differ in size and speed.
 */
(function () {
  'use strict';

  const INK = '#4E3B2C';
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const lerp = (a, b, u) => a + (b - a) * u;
  const wrap = (v, span) => ((v % span) + span) % span;
  const noise = (i, n) => {
    const x = Math.sin(i * 127.1 + n * 311.7) * 43758.5453;
    return x - Math.floor(x);
  };

  const LABELS = {
    clear: 'Sunny', partly: 'Partly cloudy', cloudy: 'Cloudy', fog: 'Foggy', drizzle: 'Drizzle',
    rain: 'Rain', storm: 'Thunderstorm', snow: 'Snow', sleet: 'Rain and snow',
  };
  const NONE = { rain: 0, snow: 0, cloud: 0, fog: 0, sun: 0, storm: 0, wind: 0 };

  /** How much of each effect a day's weather calls for. */
  function amounts(weather) {
    if (!weather) return NONE;
    const s = weather.strength;
    const table = {
      clear: { sun: 1 },
      partly: { sun: 0.6, cloud: 0.35 },
      cloudy: { cloud: 1 },
      fog: { fog: 1, cloud: 0.4 },
      drizzle: { rain: 0.25, cloud: 0.7 },
      rain: { rain: s, cloud: 0.85 },
      storm: { rain: 1, cloud: 1, storm: 1 },
      snow: { snow: s, cloud: 0.6 },
      sleet: { rain: s * 0.5, snow: s * 0.8, cloud: 0.85 },
    };
    return { ...NONE, ...table[weather.condition], wind: weather.wind || 0 };
  }

  function mix(a, b, u) {
    const out = {};
    for (const key of Object.keys(NONE)) out[key] = lerp(a[key], b[key], u);
    return out;
  }

  /** The weather over the picture: it changes from a leg's first stop to its last as the vehicle travels. */
  function at(route, state) {
    const byStop = route.cartoon?.weather?.stops || {};
    const leg = (route.legs || [])[state.legIndex];
    const from = byStop[leg ? leg.fromId : route.stops[0].id];
    const to = byStop[leg ? leg.toId : route.stops[0].id] || from;
    const u = state.phase === 'outro' ? 1 : state.phase === 'travel' ? clamp((state.legProgress - 0.25) / 0.5, 0, 1) : 0;
    return { amounts: mix(amounts(from || to), amounts(to), u), day: u < 0.5 ? from || to : to, stop: u < 0.5 ? leg?.fromId : leg?.toId };
  }

  function cloudShadows(ctx, { w, h }, t, now) {
    if (now.cloud < 0.05) return;
    for (let i = 0; i < 7; i += 1) {
      const r = 220 + noise(i, 1) * 200;
      const x = wrap(noise(i, 2) * (w + 2 * r) + t * (22 + 30 * now.wind), w + 2 * r) - r;
      const y = noise(i, 3) * h;
      const shade = ctx.createRadialGradient(x, y, 0, x, y, r);
      shade.addColorStop(0, `rgba(60,80,105,${0.17 * now.cloud})`);
      shade.addColorStop(1, 'rgba(60,80,105,0)');
      ctx.fillStyle = shade;
      ctx.fillRect(x - r, y - r, 2 * r, 2 * r);
    }
  }

  function tint(ctx, { w, h }, now) {
    const wash = (color, alpha) => {
      if (alpha < 0.005) return;
      ctx.fillStyle = `rgba(${color},${alpha})`;
      ctx.fillRect(0, 0, w, h);
    };
    wash('60,80,125', 0.13 * Math.max(now.rain, now.storm) + 0.12 * now.storm);
    wash('205,220,255', 0.12 * now.snow);
    wash('110,125,145', 0.08 * now.cloud);
    wash('255,196,90', 0.08 * now.sun);
  }

  function sun(ctx, { w }, t, strength) {
    if (strength < 0.05) return;
    const x = w - 150;
    const y = 250;
    ctx.save();
    ctx.globalAlpha = strength;
    ctx.translate(x, y);
    const glow = ctx.createRadialGradient(0, 0, 40, 0, 0, 240);
    glow.addColorStop(0, 'rgba(255,224,120,0.55)');
    glow.addColorStop(1, 'rgba(255,224,120,0)');
    ctx.fillStyle = glow;
    ctx.fillRect(-240, -240, 480, 480);
    ctx.save();
    ctx.rotate(t * 0.35);
    ctx.strokeStyle = '#FFB627';
    ctx.lineWidth = 9;
    ctx.lineCap = 'round';
    for (let i = 0; i < 12; i += 1) {
      const long = i % 2 ? 88 : 104;
      ctx.beginPath();
      ctx.moveTo(Math.cos((i * Math.PI) / 6) * 68, Math.sin((i * Math.PI) / 6) * 68);
      ctx.lineTo(Math.cos((i * Math.PI) / 6) * long, Math.sin((i * Math.PI) / 6) * long);
      ctx.stroke();
    }
    ctx.restore();
    ctx.beginPath();
    ctx.arc(0, 0, 54, 0, Math.PI * 2);
    ctx.fillStyle = '#FFD45C';
    ctx.strokeStyle = INK;
    ctx.lineWidth = 4;
    ctx.fill();
    ctx.stroke();
    // A contented face: two closed eyes and a smile.
    ctx.lineWidth = 3.5;
    for (const [cx, cy, r] of [[-18, -8, 8], [18, -8, 8], [0, 10, 18]]) {
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0.15 * Math.PI, 0.85 * Math.PI);
      ctx.stroke();
    }
    ctx.restore();
  }

  function rain(ctx, { w, h }, t, strength, wind) {
    if (strength < 0.02) return;
    ctx.lineCap = 'round';
    const slant = 0.12 + wind * 0.4;
    for (const [layer, count, length, speed, width, alpha] of [
      [1, 420, 17, 760, 1.4, 0.4],
      [2, 240, 27, 1050, 2.2, 0.6],
      [3, 90, 42, 1420, 3.4, 0.75],
    ]) {
      ctx.strokeStyle = `rgba(80,130,190,${alpha})`;
      ctx.lineWidth = width;
      ctx.beginPath();
      for (let i = 0; i < Math.round(count * strength); i += 1) {
        const y = wrap(noise(i, layer) * (h + 60) + t * speed, h + 60) - 30;
        const x = wrap(noise(i, layer + 9) * (w + 300) + t * speed * slant, w + 300) - 150;
        ctx.moveTo(x, y);
        ctx.lineTo(x - length * slant, y - length);
      }
      ctx.stroke();
    }
    // Rings where drops land.
    ctx.lineWidth = 2;
    for (let i = 0; i < Math.round(70 * strength); i += 1) {
      const life = t * 1.9 + noise(i, 21);
      const age = life - Math.floor(life);
      const turn = Math.floor(life);
      ctx.strokeStyle = `rgba(255,255,255,${0.75 * (1 - age)})`;
      ctx.beginPath();
      ctx.ellipse(noise(i + turn * 97, 22) * w, noise(i + turn * 89, 23) * h, 3 + age * 15, 1.5 + age * 6, 0, 0, Math.PI * 2);
      ctx.stroke();
    }
  }

  function snow(ctx, { w, h }, t, strength, wind) {
    if (strength < 0.02) return;
    for (const [layer, count, size, speed, alpha] of [
      [4, 260, 3, 55, 0.8],
      [5, 140, 5, 90, 0.92],
      [6, 45, 9, 140, 1],
    ]) {
      for (let i = 0; i < Math.round(count * (0.35 + 0.65 * strength)); i += 1) {
        const phase = noise(i, layer) * Math.PI * 2;
        const y = wrap(noise(i, layer + 1) * (h + 40) + t * speed * (0.8 + 0.4 * noise(i, 3)), h + 40) - 20;
        const x = wrap(noise(i, layer + 2) * (w + 100) + Math.sin(t * 1.4 + phase) * 18 + t * wind * speed * 1.6, w + 100) - 50;
        const r = size * (0.7 + 0.6 * noise(i, 4)) * 0.75;
        ctx.globalAlpha = alpha * Math.min(1, strength * 2);
        if (layer === 6) {
          // The nearest flakes show their six arms.
          ctx.strokeStyle = '#FFFFFF';
          ctx.shadowColor = 'rgba(70,100,150,0.6)';
          ctx.shadowBlur = 3;
          ctx.lineWidth = 2.6;
          ctx.beginPath();
          for (let k = 0; k < 3; k += 1) {
            const a = phase + t * 0.7 + (k * Math.PI) / 3;
            ctx.moveTo(x - Math.cos(a) * r * 1.7, y - Math.sin(a) * r * 1.7);
            ctx.lineTo(x + Math.cos(a) * r * 1.7, y + Math.sin(a) * r * 1.7);
          }
          ctx.stroke();
          ctx.shadowBlur = 0;
        } else {
          ctx.fillStyle = '#FFFFFF';
          ctx.strokeStyle = 'rgba(100,135,180,0.55)';
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.arc(x, y, r, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
        }
      }
    }
    ctx.globalAlpha = 1;
  }

  function fog(ctx, { w, h }, t, strength) {
    if (strength < 0.05) return;
    for (let i = 0; i < 14; i += 1) {
      const rx = 380 + noise(i, 31) * 320;
      const x = wrap(noise(i, 32) * (w + 2 * rx) + t * (18 + 22 * noise(i, 33)) * (i % 2 ? 1 : -1), w + 2 * rx) - rx;
      const y = (i / 13) * h;
      ctx.save();
      ctx.translate(x, y);
      ctx.scale(1, 0.24);
      const bank = ctx.createRadialGradient(0, 0, 0, 0, 0, rx);
      bank.addColorStop(0, `rgba(255,255,255,${0.62 * strength})`);
      bank.addColorStop(1, 'rgba(255,255,255,0)');
      ctx.fillStyle = bank;
      ctx.fillRect(-rx, -rx, 2 * rx, 2 * rx);
      ctx.restore();
    }
  }

  function lightning(ctx, { w, h }, t, flashes, strength) {
    if (strength < 0.5) return;
    flashes.forEach((start, n) => {
      const age = t - start;
      if (age < 0 || age > 0.45) return;
      // Two quick pulses, like a real strike.
      const light = age < 0.08 ? 1 : age < 0.16 ? 0.25 : age < 0.22 ? 0.8 : 1 - (age - 0.22) / 0.23;
      ctx.fillStyle = `rgba(255,255,240,${0.26 * light})`;
      ctx.fillRect(0, 0, w, h);
      let x = w * (0.15 + 0.7 * noise(n, 41));
      let y = 0;
      const bolt = [[x, y]];
      for (let i = 0; i < 6; i += 1) {
        x += (noise(n * 7 + i, 42) - 0.5) * 120;
        y += h * 0.07;
        bolt.push([x, y]);
      }
      ctx.globalAlpha = light;
      ctx.lineJoin = 'miter';
      for (const [color, width] of [[INK, 14], ['#FFE45C', 8], ['#FFFFFF', 2.5]]) {
        ctx.strokeStyle = color;
        ctx.lineWidth = width;
        ctx.beginPath();
        bolt.forEach(([bx, by], i) => (i ? ctx.lineTo(bx, by) : ctx.moveTo(bx, by)));
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
    });
  }

  function icon(ctx, condition) {
    const puff = (x, y, color) => {
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc(x - 12, y + 2, 11, Math.PI * 0.5, Math.PI * 1.5);
      ctx.arc(x, y - 6, 15, Math.PI, 0);
      ctx.arc(x + 13, y + 2, 11, Math.PI * 1.5, Math.PI * 0.5);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
    };
    ctx.strokeStyle = INK;
    ctx.lineWidth = 3;
    ctx.lineCap = 'round';
    if (condition === 'clear' || condition === 'partly') {
      ctx.fillStyle = '#FFD45C';
      ctx.beginPath();
      ctx.arc(condition === 'partly' ? -8 : 0, condition === 'partly' ? -8 : 0, 15, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      if (condition === 'partly') puff(5, 8, '#FFFFFF');
      else {
        for (let i = 0; i < 8; i += 1) {
          ctx.beginPath();
          ctx.moveTo(Math.cos((i * Math.PI) / 4) * 20, Math.sin((i * Math.PI) / 4) * 20);
          ctx.lineTo(Math.cos((i * Math.PI) / 4) * 27, Math.sin((i * Math.PI) / 4) * 27);
          ctx.stroke();
        }
      }
      return;
    }
    puff(0, -4, condition === 'storm' ? '#9AA6B8' : '#E8EEF3');
    const marks = (draw) => [-14, 0, 14].forEach(draw);
    if (condition === 'snow') marks((x) => { ctx.fillStyle = '#FFFFFF'; ctx.beginPath(); ctx.arc(x, 21, 4, 0, Math.PI * 2); ctx.fill(); ctx.stroke(); });
    if (condition === 'rain' || condition === 'drizzle') marks((x) => { ctx.strokeStyle = '#3E8EDE'; ctx.beginPath(); ctx.moveTo(x + 3, 16); ctx.lineTo(x - 2, 26); ctx.stroke(); });
    if (condition === 'sleet') marks((x) => { ctx.beginPath(); if (x) { ctx.strokeStyle = '#3E8EDE'; ctx.moveTo(x + 3, 16); ctx.lineTo(x - 2, 26); ctx.stroke(); } else { ctx.strokeStyle = INK; ctx.fillStyle = '#FFFFFF'; ctx.arc(0, 21, 4, 0, Math.PI * 2); ctx.fill(); ctx.stroke(); } });
    if (condition === 'storm') { ctx.fillStyle = '#FFD12E'; ctx.beginPath(); [[2, 10], [-9, 25], [-1, 24], [-5, 36], [11, 18], [2, 19], [8, 10]].forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y))); ctx.closePath(); ctx.fill(); ctx.stroke(); }
    if (condition === 'fog') [16, 24].forEach((y) => { ctx.beginPath(); ctx.moveTo(-20, y); ctx.quadraticCurveTo(0, y - 5, 20, y); ctx.stroke(); });
  }

  /** The card's two lines and the box they fill, in the top right corner. */
  function measureCard(ctx, { w, h }, route, day, stopId, font) {
    const stop = (route.stops || []).find((s) => s.id === stopId) || route.stops[0];
    const temp = day.tempC === null || day.tempC === undefined
      ? ''
      : `${Math.round(route.units === 'imperial' ? day.tempC * 1.8 + 32 : day.tempC)}°${route.units === 'imperial' ? 'F' : 'C'}  `;
    const top = `${temp}${LABELS[day.condition]}`;
    const under = [String(stop.name || '').split(',')[0], day.date].filter(Boolean).join('  ·  ');
    ctx.save();
    ctx.font = `700 32px ${font}`;
    let width = ctx.measureText(top).width;
    ctx.font = `600 22px ${font}`;
    width = Math.max(width, ctx.measureText(under).width) + 122;
    ctx.restore();
    // On a tall picture the title spans the top, so the card sits below it.
    return { x: w - width - 48, y: h > w ? 160 : 48, width, height: 92, top, under };
  }

  /** Where this frame's card will be, or null, so that pictures can keep clear of it. */
  function cardBox(ctx, view, route, state, font) {
    const now = at(route, state);
    return now.day ? measureCard(ctx, view, route, now.day, now.stop, font) : null;
  }

  /** "London · 3° · Snow" with the date. */
  function card(ctx, view, route, day, stopId, font, theme) {
    if (!day) return;
    const { x, y, width, top, under } = measureCard(ctx, view, route, day, stopId, font);
    ctx.save();
    window.TravelMapCartoonTheme.card(ctx, theme, x, y, width, 92);
    ctx.translate(x + 50, y + 44);
    icon(ctx, day.condition);
    ctx.fillStyle = theme.colors.text;
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.font = `700 32px ${font}`;
    ctx.fillText(top, 46, -14);
    ctx.font = `600 22px ${font}`;
    ctx.fillStyle = theme.colors.subtext;
    ctx.fillText(under, 46, 22);
    ctx.restore();
  }

  /** Snow on the ground pales the land. */
  function groundColor(land, now) {
    const hex = (v) => [1, 3, 5].map((i) => parseInt(v.slice(i, i + 2), 16));
    const a = hex(land);
    const b = hex('#EEF4F2');
    const u = Math.min(0.75, now.snow * 1.1);
    return `#${a.map((v, i) => Math.round(lerp(v, b[i], u)).toString(16).padStart(2, '0')).join('')}`;
  }

  /** Everything that lies over the finished map. */
  function draw(ctx, view, route, state, font, labels, theme) {
    if (!route.cartoon?.weather) return;
    const now = at(route, state);
    const t = state.t;
    ctx.save();
    cloudShadows(ctx, view, t, now.amounts);
    tint(ctx, view, now.amounts);
    fog(ctx, view, t, now.amounts.fog);
    ctx.save();
    // Nothing falls or shines across a name.
    ctx.beginPath();
    ctx.rect(0, 0, view.w, view.h);
    for (const box of labels) ctx.roundRect(box.x, box.y, box.w, box.h, 11);
    ctx.clip('evenodd');
    sun(ctx, view, t, now.amounts.sun);
    rain(ctx, view, t, now.amounts.rain, now.amounts.wind);
    snow(ctx, view, t, now.amounts.snow, now.amounts.wind);
    ctx.restore();
    lightning(ctx, view, t, route.cartoon.weather.flashes || [], now.amounts.storm);
    ctx.restore();
    card(ctx, view, route, now.day, now.stop, font, theme);
  }

  window.TravelMapCartoonWeather = { LABELS, amounts, at, cardBox, draw, groundColor };
})();
