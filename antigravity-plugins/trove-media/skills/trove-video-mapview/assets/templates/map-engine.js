/* Unified 3-Tier Map Engine:
 * Tier 1: Google Maps Map3DElement (v=beta, HYBRID/SATELLITE) + optional Classic 2D Terrain
 * Tier 2: MapLibre GL JS v5 (OpenFreeMap Liberty + AWS Terrarium 3D DEM + Globe projection) when no Google API key
 * Tier 3: High-DPI Canvas2D Offline Globe + Shaded-Relief Terrain fallback (--offline or CDN failure)
 */
(function () {
  const DEG = Math.PI / 180;

  const LANDMASSES = [
    // North America
    [[-168,65],[-162,70],[-140,70],[-125,71],[-108,73],[-82,70],[-64,62],[-55,52],[-66,44],[-75,36],[-81,25],[-83,30],[-90,29],[-97,26],[-96,19],[-87,21],[-84,11],[-78,9],[-80,8],[-86,12],[-93,15],[-105,19],[-110,24],[-117,32],[-124,40],[-125,49],[-136,58],[-152,60],[-164,55],[-168,65]],
    // South America
    [[-80,10],[-74,11],[-62,10],[-50,1],[-35,-6],[-38,-14],[-41,-22],[-52,-33],[-62,-41],[-67,-54],[-73,-53],[-75,-42],[-71,-30],[-70,-18],[-78,-12],[-81,-5],[-79,2],[-80,10]],
    // Greenland
    [[-52,60],[-43,60],[-20,70],[-18,81],[-45,83],[-68,77],[-56,69],[-52,60]],
    // Europe
    [[-9,37],[-9,43],[-2,43],[-5,48],[2,51],[8,54],[10,58],[5,61],[15,69],[28,71],[42,67],[60,69],[60,55],[46,45],[36,45],[29,41],[24,38],[18,40],[14,45],[9,44],[3,42],[-5,36],[-9,37]],
    // UK & Ireland
    [[-6,50],[1,51],[1,53],[-2,58],[-6,58],[-5,54],[-6,50]],
    // Africa
    [[-17,15],[-13,28],[-6,36],[10,37],[12,33],[32,31],[43,12],[51,12],[41,-2],[40,-15],[33,-26],[20,-35],[15,-25],[12,-12],[9,4],[2,6],[-8,4],[-16,11],[-17,15]],
    // Madagascar
    [[44,-25],[47,-13],[50,-16],[47,-25],[44,-25]],
    // Asia Mainland
    [[28,41],[40,42],[48,40],[55,44],[60,55],[60,69],[78,73],[105,77],[135,71],[170,66],[178,65],[162,59],[156,51],[141,53],[136,44],[129,35],[126,38],[122,37],[120,32],[121,25],[114,22],[108,20],[109,12],[103,2],[100,14],[96,16],[90,22],[80,13],[77,8],[72,20],[66,25],[57,25],[50,29],[45,13],[35,28],[32,31],[28,41]],
    // Japan
    [[130,31],[131,34],[135,34],[137,35],[140,35],[141,38],[141,41],[145,44],[142,45],[140,42],[138,38],[135,36],[131,34],[129,33],[130,31]],
    // Taiwan
    [[120.1,22],[121,22],[122,25],[121,25.2],[120.1,23.5],[120.1,22]],
    // Maritime SE Asia
    [[95,5],[105,-5],[103,-6],[96,2],[95,5]],
    [[109,-3],[117,-3],[118,5],[114,5],[109,1],[109,-3]],
    // Australia
    [[114,-22],[122,-17],[131,-12],[136,-12],[142,-11],[146,-18],[153,-28],[150,-37],[141,-38],[136,-35],[129,-32],[115,-34],[113,-26],[114,-22]],
    // New Zealand
    [[167,-46],[173,-41],[178,-37],[174,-35],[172,-43],[167,-46]],
  ];

  function hexToRgba(hex, alpha) {
    if (!hex || !hex.startsWith('#')) return hex || `rgba(56,189,248,${alpha})`;
    const clean = hex.replace('#', '');
    const r = Number.parseInt(clean.slice(0, 2), 16);
    const g = Number.parseInt(clean.slice(2, 4), 16);
    const b = Number.parseInt(clean.slice(4, 6), 16);
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }

  function formatPinLabel(stop, bilingual) {
    const name = stop.name || stop.localName || '';
    const local = stop.localName || '';
    if (bilingual && local && local !== name) {
      return `${name} · ${local}`;
    }
    return name;
  }

  function formatBadgeDist(km, route) {
    const isImp = String(route.units || 'metric').toLowerCase() === 'imperial';
    const v = isImp ? km * 0.621371 : km;
    const unit = isImp ? 'mi' : 'km';
    const dec = v < 25 ? 1 : 0;
    try {
      return `${new Intl.NumberFormat(route.language || 'en', { maximumFractionDigits: dec, minimumFractionDigits: dec }).format(v)} ${unit}`;
    } catch {
      return `${v.toFixed(dec)} ${unit}`;
    }
  }

  // Wider than the box kept free around a stop, or every place ties and the name jumps about.
  const STOP_LABEL_GAP = 20;

  /**
   * The side of a stop its road or railway does not use, so the vehicle never drives over the name.
   * Worked out from the route alone: the name then stays on one side for the whole clip.
   */
  function stopLabelSide(stop, legs) {
    let north = 0;
    for (const leg of legs || []) {
      const points = leg.points || [];
      if (points.length < 2) continue;
      const near = Math.max(1, Math.round((points.length - 1) * 0.15));
      const ends = [];
      if (leg.fromId === stop.id) ends.push([points[0], points[near]]);
      if (leg.toId === stop.id) ends.push([points[points.length - 1], points[points.length - 1 - near]]);
      for (const [here, there] of ends) {
        const dy = there.lat - here.lat;
        const dx = (there.lng - here.lng) * Math.cos(here.lat * DEG);
        north += dy / (Math.hypot(dx, dy) || 1);
      }
    }
    return north < -0.05 ? 'above' : 'below';
  }

  function escapeXml(str) {
    return String(str || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function estimateTextWidth(text, cjkPx, latinPx) {
    let w = 0;
    for (const ch of String(text || '')) {
      w += /[\u3000-\u9fff\uf900-\ufaff]/.test(ch) ? cjkPx : latinPx;
    }
    return w;
  }

  function appendSvgTemplate(marker, svgMarkup) {
    const holder = document.createElement('div');
    holder.innerHTML = svgMarkup.trim();
    const svgEl = holder.firstElementChild;
    const tpl = document.createElement('template');
    if (svgEl) tpl.content.append(svgEl);
    marker.append(tpl);
  }

  function createDestinationMarkerSvg(stop, bilingual) {
    const borderColor = stop.color || '#FBBF24';
    const titleColor = stop.titleColor || stop.color || '#FDE047';
    const primary = stop.name || stop.localName || '';
    const secondary = bilingual && stop.localName && stop.localName !== primary ? stop.localName : '';

    const primaryW = estimateTextWidth(primary, 21, 11.5);
    const sepW = secondary ? 16 : 0;
    const secW = secondary ? estimateTextWidth(secondary, 17, 10.5) : 0;
    const leftPad = 16;
    const pillW = Math.max(88, Math.ceil(leftPad + primaryW + sepW + secW + 16));
    const pillH = 38;
    const width = pillW + 8;
    const height = pillH + 18;
    const cx = width / 2;
    const pillX = 4;
    const textStartX = pillX + leftPad;
    const textY = 26;

    return `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">
      <rect x="${pillX}" y="2" width="${pillW}" height="${pillH}" rx="19" fill="#090F1D" fill-opacity="0.58" stroke="${escapeXml(borderColor)}" stroke-opacity="0.9" stroke-width="2.2"/>
      <text x="${textStartX}" y="${textY}" font-family="PingFang SC, Microsoft YaHei, Meiryo, Noto Sans CJK SC, Segoe UI, Inter, system-ui, sans-serif" stroke="#020617" stroke-opacity="0.6" stroke-width="1.4" paint-order="stroke">
        <tspan fill="${escapeXml(titleColor)}" font-size="20" font-weight="800">${escapeXml(primary)}</tspan>${
          secondary
            ? `<tspan fill="#CBD5E1" font-size="16" font-weight="600"> · </tspan><tspan fill="#F1F5F9" font-size="16" font-weight="600">${escapeXml(secondary)}</tspan>`
            : ''
        }
      </text>
      <line x1="${cx}" y1="${2 + pillH}" x2="${cx}" y2="${height - 8}" stroke="${escapeXml(borderColor)}" stroke-width="2.5"/>
      <circle cx="${cx}" cy="${height - 6}" r="5" fill="${escapeXml(titleColor)}" stroke="#090F1D" stroke-width="2"/>
    </svg>`;
  }

  function resolveCityIconUrl(stop) {
    if (!stop) return null;
    if (stop.iconUrl) return stop.iconUrl;
    if (stop.icon) return `/_travelmap/city-icons/${encodeURIComponent(stop.icon)}.png`;
    return null;
  }

  const logoUrl = (stop) => (stop.logo ? `/_travelmap/city-icons/${encodeURIComponent(stop.logo)}.png` : null);

  /** The logos of the stops that have one. A stop whose logo does not open gets its ordinary marker back. */
  async function loadLogoImages(stops) {
    const images = await loadCityIconImages(stops, logoUrl);
    for (const stop of stops) {
      if (!stop.logo || images.has(stop.id)) continue;
      console.warn(`[map] the logo of ${stop.id} did not open; its ordinary marker is drawn`);
      stop.logo = null;
    }
    return images;
  }

  async function loadCityIconImages(stops, urlOf = resolveCityIconUrl) {
    const images = new Map();
    await Promise.all(
      (stops || []).map(
        (stop) =>
          new Promise((resolve) => {
            const url = urlOf(stop);
            if (!url) {
              resolve();
              return;
            }
            const img = new Image();
            img.decoding = 'async';
            img.onload = async () => {
              try {
                if (typeof img.decode === 'function') await img.decode();
              } catch {
                // Ignore decode warning when image already loaded
              }
              images.set(stop.id, { img, url });
              resolve();
            };
            img.onerror = () => resolve();
            img.src = url;
          })
      )
    );
    return images;
  }

  function createCityPopupComposer() {
    const BASE_W = 680;
    const BASE_H = 480;
    const DPR = 1; // Marker3DElement renders <img> bitmaps at 1 bitmap px = 1 CSS px (matching MapLibre 528x372 base)
    const BASE_MAX_W = 528;
    const BASE_MAX_H = 372;
    const canvas = document.createElement('canvas');
    canvas.width = BASE_W * DPR;
    canvas.height = BASE_H * DPR;
    const ctx = canvas.getContext('2d');
    const shadowedCache = new Map();
    const fullCache = new Map();

    function getShadowedSprite(stop, img, sizeScale, W, H, maxW, maxH) {
      const sizeScaleQ = Math.round(sizeScale * 100);
      const cacheId = `${stop.id}_${sizeScaleQ}`;
      if (shadowedCache.has(cacheId)) return shadowedCache.get(cacheId);
      const iw = img.naturalWidth || img.width || maxW;
      const ih = img.naturalHeight || img.height || maxH;
      const ratio = Math.min(maxW / iw, maxH / ih);
      const drawW = iw * ratio;
      const drawH = ih * ratio;

      const off = document.createElement('canvas');
      off.width = W * DPR;
      off.height = H * DPR;
      const octx = off.getContext('2d');
      octx.setTransform(DPR, 0, 0, DPR, 0, 0);

      const anchorX = W / 2;
      const anchorY = H - 24;
      const sShadow = Math.sqrt(sizeScale);

      // Pass 1: wide soft ambient elevation shadow
      octx.save();
      octx.shadowColor = 'rgba(2, 6, 23, 0.62)';
      octx.shadowBlur = Math.round(26 * sShadow);
      octx.shadowOffsetX = 0;
      octx.shadowOffsetY = Math.round(12 * sShadow);
      octx.drawImage(img, anchorX - drawW / 2, anchorY - drawH, drawW, drawH);
      octx.restore();

      // Pass 2: crisp directional key-light shadow matching the 3D scene sun angle
      octx.save();
      octx.shadowColor = 'rgba(2, 6, 23, 0.84)';
      octx.shadowBlur = Math.round(10 * sShadow);
      octx.shadowOffsetX = Math.round(-5 * sShadow);
      octx.shadowOffsetY = Math.round(7 * sShadow);
      octx.drawImage(img, anchorX - drawW / 2, anchorY - drawH, drawW, drawH);
      octx.restore();

      // Pass 3: crisp unshadowed foreground artwork
      octx.drawImage(img, anchorX - drawW / 2, anchorY - drawH, drawW, drawH);

      const entry = { off, drawW, drawH };
      shadowedCache.set(cacheId, entry);
      return entry;
    }

    function render(stop, img, anim) {
      const sizeScale = Math.max(0.5, Math.min(2.5, Number(anim.sizeScale || stop.popupScale || 1)));
      const sizeScaleQ = Math.round(sizeScale * 100);
      const W = Math.round(BASE_W * sizeScale);
      const H = Math.round(BASE_H * sizeScale);
      const maxW = Math.round(BASE_MAX_W * sizeScale);
      const maxH = Math.round(BASE_MAX_H * sizeScale);

      const scale = anim.scale !== undefined ? anim.scale : 1;
      const opacity = anim.opacity !== undefined ? anim.opacity : 1;
      const offsetY = anim.offsetY !== undefined ? anim.offsetY : 0;

      const sQ = Math.round(scale * 100);
      const oQ = Math.round(opacity * 100);
      const yQ = Math.round(offsetY);
      const cacheId = `${stop.id}_${sizeScaleQ}`;
      const isFull = sQ === 100 && oQ === 100 && yQ === 0;
      if (isFull && fullCache.has(cacheId)) {
        return { key: `${sizeScaleQ}_100_100_0`, dataUrl: fullCache.get(cacheId), width: W, height: H };
      }

      if (canvas.width !== W * DPR || canvas.height !== H * DPR) {
        canvas.width = W * DPR;
        canvas.height = H * DPR;
      }

      const key = `${sizeScaleQ}_${sQ}_${oQ}_${yQ}`;
      const sprite = getShadowedSprite(stop, img, sizeScale, W, H, maxW, maxH);
      ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
      ctx.clearRect(0, 0, W, H);
      ctx.save();
      ctx.globalAlpha = Math.max(0, Math.min(1, opacity));

      const pinX = W / 2;
      const pinY = H - 14;

      // Ground contact shadow ellipse anchoring the floating city illustration onto the map terrain
      const shadowRx = Math.max(24, sprite.drawW * 0.44 * Math.max(0.25, scale));
      const shadowRy = Math.max(4, 11 * sizeScale * Math.max(0.35, scale));
      ctx.save();
      ctx.translate(pinX - 3, pinY);
      ctx.scale(1, shadowRy / shadowRx);
      const grad = ctx.createRadialGradient(0, 0, 0, 0, 0, shadowRx);
      grad.addColorStop(0.0, 'rgba(2, 6, 23, 0.58)');
      grad.addColorStop(0.55, 'rgba(2, 6, 23, 0.26)');
      grad.addColorStop(1.0, 'rgba(2, 6, 23, 0)');
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(0, 0, shadowRx, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();

      // Grounded small city marker dot at exact anchor coordinate
      ctx.fillStyle = stop.titleColor || stop.color || '#FDE047';
      ctx.strokeStyle = '#090F1D';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(pinX, pinY, 4.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();

      const anchorX = W / 2;
      const anchorY = H - 24;
      ctx.translate(anchorX, anchorY + offsetY);
      ctx.scale(scale, scale);
      ctx.translate(-anchorX, -anchorY);
      ctx.drawImage(sprite.off, 0, 0, W, H);
      ctx.restore();

      const dataUrl = canvas.toDataURL('image/png');
      if (isFull) fullCache.set(cacheId, dataUrl);
      return { key, dataUrl, width: W, height: H };
    }

    return { render };
  }

  function projectLatLngToScreen(target, cam, stageW, stageH, fovDeg = 35) {
    const centerLat = cam.center.lat;
    const centerLng = cam.center.lng;
    const dLat = (target.lat - centerLat) * DEG;
    let rawDLng = target.lng - centerLng;
    while (rawDLng > 180) rawDLng -= 360;
    while (rawDLng < -180) rawDLng += 360;
    const cosMid = Math.max(0.15, Math.cos(((centerLat + target.lat) * 0.5) * DEG));
    const eastM = rawDLng * DEG * 6371008.8 * cosMid;
    const northM = dLat * 6371008.8;
    // Rotate into the camera's frame so a non-zero heading (outroCamera) projects correctly.
    const hRad = (Number(cam.heading) || 0) * DEG;
    const dx = eastM * Math.cos(hRad) - northM * Math.sin(hRad);
    const dy = eastM * Math.sin(hRad) + northM * Math.cos(hRad);
    // A place given without a height is taken to stand at the camera target's height.
    const dz = (target.altitude ?? cam.center.altitude ?? 0) - (cam.center.altitude || 0);

    const tiltRad = (cam.tilt || 0) * DEG;
    const cosT = Math.cos(tiltRad);
    const sinT = Math.sin(tiltRad);
    const xCam = dx;
    const yCam = dy * cosT + dz * sinT;
    const zCam = Math.max(100, (cam.range || 100000) + dy * sinT - dz * cosT);
    const f = (stageH / 2) / Math.tan(((fovDeg || 35) * DEG) / 2);
    return {
      x: stageW / 2 + f * (xCam / zCam),
      y: stageH / 2 - f * (yCam / zCam),
    };
  }

  /** The leg's line, with the rail leg before and after it when the train runs straight on. */
  function trainTrack(legs, index) {
    const runsOn = (a, b) => {
      if (!a || !b || a.mode !== 'train' || b.mode !== 'train') return false;
      const end = a.points[a.points.length - 1];
      const start = b.points[0];
      if (Math.hypot(end.lat - start.lat, end.lng - start.lng) > 0.02) return false;
      const bearing = (p, q) => Math.atan2((q.lng - p.lng) * Math.cos(p.lat * DEG), q.lat - p.lat);
      const before = a.points[Math.max(0, a.points.length - 4)];
      const after = b.points[Math.min(b.points.length - 1, 3)];
      return Math.cos(bearing(before, end) - bearing(start, after)) > 0;
    };
    const chain = [legs[index]];
    if (runsOn(legs[index - 1], legs[index])) chain.unshift(legs[index - 1]);
    if (runsOn(legs[index], legs[index + 1])) chain.push(legs[index + 1]);
    const points = [];
    let km = 0;
    let offsetKm = 0;
    for (const leg of chain) {
      if (leg === legs[index]) offsetKm = km;
      for (const p of leg.points.slice(points.length ? 1 : 0)) points.push({ ...p, distanceKm: km + p.distanceKm });
      km += leg.points[leg.points.length - 1].distanceKm;
    }
    return { points, offsetKm };
  }

  /** Where the train and its cars go on this map. `project` maps a place to screen pixels. */
  function placeTrain(legs, legIndex, vehicle, cam, project) {
    const three = window.TravelMapVehicle3D;
    const cosTilt = Math.max(0.25, Math.cos((cam.tilt || 42) * DEG));
    const cosLat = Math.max(0.15, Math.cos(vehicle.lat * DEG));
    const here = project({ lat: vehicle.lat, lng: vehicle.lng });
    const kmEast = project({ lat: vehicle.lat, lng: vehicle.lng + 1000 / (111320 * cosLat) });
    const pxPerMetre = Math.hypot(kmEast.x - here.x, (kmEast.y - here.y) / cosTilt) / 1000;
    const track = trainTrack(legs, legIndex);
    const layout = three.layoutTrain(
      track.points,
      track.offsetKm + vehicle.distanceKm,
      three.PX_PER_WORLD / pxPerMetre,
      cam.heading || 0
    );
    return { ...project(layout.center), cars: layout.cars, joints: layout.joints };
  }

  function createReferenceCitySvg(cityName) {
    const labelW = Math.max(48, Math.ceil(estimateTextWidth(cityName, 14, 8.5) + 18));
    const width = labelW + 12;
    const height = 28;
    const cx = width / 2;
    return `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">
      <text x="${cx}" y="14" text-anchor="middle" font-family="PingFang SC, Microsoft YaHei, Meiryo, Noto Sans CJK SC, Segoe UI, Inter, system-ui, sans-serif" font-size="13" font-weight="600" fill="rgba(226, 232, 240, 0.85)" stroke="rgba(2, 6, 23, 0.85)" stroke-width="3" paint-order="stroke">${escapeXml(cityName)}</text>
      <circle cx="${cx}" cy="23" r="3" fill="rgba(248, 250, 252, 0.88)" stroke="rgba(2, 6, 23, 0.75)" stroke-width="1.2"/>
    </svg>`;
  }

  // ── pin scenes ──
  const PIN_COLOR = '#E5484D';
  const PIN_W = 60;
  const PIN_H = 82;
  // A teardrop whose tip is the place itself.
  const PIN_PATH = 'M30 82 C24 60 2 48 2 29 A28 28 0 0 1 58 29 C58 48 36 60 30 82 Z';
  const EARTH_M = 40075016.7;
  /** Metres of ground from the top to the bottom of the picture, the same for every engine. */
  const viewHeightM = (rangeM) => 2 * Math.tan((35 * DEG) / 2) * rangeM;

  // ── logo badges ──
  const BADGE_PAD = 12;
  const BADGE_TAIL = 16;
  const BADGE_COLORS = {
    light: { fill: '#FFFFFF', stroke: 'rgba(15, 23, 42, 0.28)' },
    dark: { fill: '#0F172A', stroke: 'rgba(248, 250, 252, 0.72)' },
  };

  /** The size of a stop's badge: a plate around its logo and a tail to the place. Null without a logo. */
  function logoBadge(stop) {
    const [w, h] = stop.logoSize || [];
    if (!stop.logo || !(w > 0 && h > 0)) return null;
    // A round mark and a long name get about the same amount of picture.
    const k = Math.min(168 / w, 72 / h, Math.sqrt(6400 / (w * h)));
    const logoW = w * k;
    const logoH = h * k;
    const plateH = Math.round(Math.max(50, logoH + 2 * BADGE_PAD));
    return { w: Math.round(Math.max(56, logoW + 2 * BADGE_PAD)), h: plateH + BADGE_TAIL, plateH, logoW, logoH };
  }

  /** The badge's outline. The tip of its tail is the place: at the bottom, or at the top when `flip` is set. */
  function badgePath({ w, h, plateH }, flip) {
    const r = 14;
    const c = w / 2;
    return flip
      ? `M${c} 0 L${c + 13} ${BADGE_TAIL} H${w - r} A${r} ${r} 0 0 1 ${w} ${BADGE_TAIL + r} V${h - r} A${r} ${r} 0 0 1 ${w - r} ${h} H${r} A${r} ${r} 0 0 1 0 ${h - r} V${BADGE_TAIL + r} A${r} ${r} 0 0 1 ${r} ${BADGE_TAIL} H${c - 13} Z`
      : `M${r} 0 H${w - r} A${r} ${r} 0 0 1 ${w} ${r} V${plateH - r} A${r} ${r} 0 0 1 ${w - r} ${plateH} H${c + 13} L${c} ${h} L${c - 13} ${plateH} H${r} A${r} ${r} 0 0 1 0 ${plateH - r} V${r} A${r} ${r} 0 0 1 ${r} 0 Z`;
  }

  /** Where the logo lies on its badge. */
  function badgeLogoAt(badge, flip) {
    return {
      x: (badge.w - badge.logoW) / 2,
      y: (flip ? BADGE_TAIL : 0) + (badge.plateH - badge.logoH) / 2,
    };
  }

  function badgeSvg(stop, badge, flip) {
    const colors = BADGE_COLORS[stop.logoGround] || BADGE_COLORS.light;
    const at = badgeLogoAt(badge, flip);
    return `<svg xmlns="http://www.w3.org/2000/svg" width="${badge.w}" height="${badge.h}" viewBox="-1 -1 ${badge.w + 2} ${badge.h + 2}">
      <path d="${badgePath(badge, flip)}" fill="${colors.fill}" stroke="${colors.stroke}" stroke-width="1.5" stroke-linejoin="round"/>
      <image href="${escapeXml(logoUrl(stop))}" x="${at.x}" y="${at.y}" width="${badge.logoW}" height="${badge.logoH}" preserveAspectRatio="xMidYMid meet"/>
    </svg>`;
  }

  /** Draw a badge on a canvas whose origin is the badge's top left corner. */
  function drawBadge(ctx, stop, badge, img, flip) {
    const colors = BADGE_COLORS[stop.logoGround] || BADGE_COLORS.light;
    const outline = new Path2D(badgePath(badge, flip));
    const at = badgeLogoAt(badge, flip);
    ctx.fillStyle = colors.fill;
    ctx.fill(outline);
    ctx.strokeStyle = colors.stroke;
    ctx.lineWidth = 1.5;
    ctx.lineJoin = 'round';
    ctx.stroke(outline);
    ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(img, at.x, at.y, badge.logoW, badge.logoH);
  }

  /** The badge with the stop's name over it as one picture, for a map that takes a single marker per place. */
  function logoMarkerImage(stop, img, bilingual) {
    const badge = logoBadge(stop);
    const label = formatPinLabel(stop, bilingual);
    const font = '700 20px "PingFang SC", "Microsoft YaHei", Meiryo, "Noto Sans CJK SC", "Segoe UI", Inter, system-ui, sans-serif';
    const canvas = document.createElement('canvas');
    let ctx = canvas.getContext('2d');
    ctx.font = font;
    const pillW = label ? Math.ceil(ctx.measureText(label).width) + 32 : 0;
    const pillH = label ? 38 : 0;
    canvas.width = Math.max(badge.w, pillW) + 8;
    canvas.height = badge.h + (label ? pillH + 8 : 0) + 4;
    ctx = canvas.getContext('2d');
    if (label) {
      ctx.fillStyle = 'rgba(9, 15, 29, 0.82)';
      ctx.beginPath();
      ctx.roundRect((canvas.width - pillW) / 2, 2, pillW, pillH, pillH / 2);
      ctx.fill();
      ctx.font = font;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillStyle = '#F8FAFC';
      ctx.fillText(label, canvas.width / 2, 2 + pillH / 2 + 1);
    }
    ctx.translate((canvas.width - badge.w) / 2, canvas.height - badge.h - 1);
    drawBadge(ctx, stop, badge, img, false);
    return { dataUrl: canvas.toDataURL('image/png'), width: canvas.width, height: canvas.height };
  }

  /** The size of what stands on a place in a pin scene: its badge, or the ordinary pin. */
  const markerOf = (stop) => logoBadge(stop) || { w: PIN_W, h: PIN_H };

  function pinSpot(side, x, y, bw, bh, marker = { w: PIN_W, h: PIN_H }) {
    if (side === 'above') return { x: x - bw / 2, y: y - marker.h - 10 - bh };
    if (side === 'right') return { x: x + marker.w / 2 + 10, y: y - marker.h * 0.62 - bh / 2 };
    if (side === 'left') return { x: x - marker.w / 2 - 10 - bw, y: y - marker.h * 0.62 - bh / 2 };
    return { x: x - bw / 2, y: y + 12 };
  }

  /**
   * The side of its pin that each name goes on. Chosen once from the last view, so that a name
   * never changes sides while the camera moves. `sizeOf(stop)` gives the name's width and height.
   */
  function choosePinSides(stops, points, sizeOf, stageW, stageH) {
    const overlap = (a, b) =>
      Math.max(0, Math.min(a[2], b[2]) - Math.max(a[0], b[0])) * Math.max(0, Math.min(a[3], b[3]) - Math.max(a[1], b[1]));
    const markers = stops.map(markerOf);
    const taken = points.map((p, i) => [p.x - markers[i].w / 2, p.y - markers[i].h, p.x + markers[i].w / 2, p.y + 6]);
    const sides = new Map();
    stops.forEach((stop, i) => {
      const [bw, bh] = sizeOf(stop);
      let best = null;
      for (const side of ['below', 'right', 'left', 'above']) {
        const at = pinSpot(side, points[i].x, points[i].y, bw, bh, markers[i]);
        const spot = [at.x - 4, at.y - 4, at.x + bw + 4, at.y + bh + 4];
        const outside = spot[0] < 24 || spot[1] < 24 || spot[2] > stageW - 24 || spot[3] > stageH - 24;
        const cost = (outside ? 1e7 : 0) + taken.reduce((sum, other, n) => sum + (n === i ? 0 : overlap(spot, other)), 0);
        if (!best || cost < best.cost) best = { side, spot, cost };
        if (cost === 0) break;
      }
      sides.set(stop.id, best.side);
      taken.push(best.spot);
    });
    return sides;
  }

  /** The names' sides at the end of the scene. `project(stop, state)` returns where a stop is on screen. */
  function finalPinSides(route, project, sizeOf, stageW, stageH) {
    const last = window.TravelMap.evaluateStateAtTime(route, route.duration);
    return choosePinSides(route.stops, route.stops.map((stop) => project(stop, last)), sizeOf, stageW, stageH);
  }

  function pinSvg(stop) {
    const badge = logoBadge(stop);
    if (badge) return badgeSvg(stop, badge, false);
    const color = escapeXml(stop.color || PIN_COLOR);
    return `<svg xmlns="http://www.w3.org/2000/svg" width="${PIN_W}" height="${PIN_H}" viewBox="0 0 ${PIN_W} ${PIN_H}">
      <path d="${PIN_PATH}" fill="${color}" stroke="#FFFFFF" stroke-width="3.5" stroke-linejoin="round"/>
      <circle cx="30" cy="30" r="11" fill="#FFFFFF"/>
    </svg>`;
  }

  function waitRaf() {
    return new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  }

  function loadGoogleMapsScript({ apiKey, language, region, apiVersion = 'beta' }) {
    if (window.google && window.google.maps && window.google.maps.importLibrary) {
      return Promise.resolve();
    }
    return new Promise((resolve, reject) => {
      const cbName = '__travelMapGmapsReady';
      const timeout = setTimeout(() => reject(new Error('Google Maps script load timeout')), 12000);
      window[cbName] = () => {
        clearTimeout(timeout);
        resolve();
      };
      const params = new URLSearchParams({
        key: apiKey,
        v: apiVersion,
        libraries: 'maps3d,maps,marker',
        language: language || 'en',
        callback: cbName,
      });
      if (region) params.set('region', region);
      const script = document.createElement('script');
      script.async = true;
      script.src = `https://maps.googleapis.com/maps/api/js?${params.toString()}`;
      script.onerror = () => {
        clearTimeout(timeout);
        reject(new Error('Failed to load Google Maps JS API'));
      };
      document.head.appendChild(script);
    });
  }

  function loadMapLibreAssets() {
    if (window.maplibregl) return Promise.resolve();
    return new Promise((resolve, reject) => {
      const css = document.createElement('link');
      css.rel = 'stylesheet';
      css.href = 'https://unpkg.com/maplibre-gl@5.0.0/dist/maplibre-gl.css';
      document.head.appendChild(css);

      const script = document.createElement('script');
      script.async = true;
      script.src = 'https://unpkg.com/maplibre-gl@5.0.0/dist/maplibre-gl.js';
      const timer = setTimeout(() => reject(new Error('MapLibre CDN load timeout')), 10000);
      script.onload = () => {
        clearTimeout(timer);
        if (window.maplibregl) resolve();
        else reject(new Error('MapLibre global missing'));
      };
      script.onerror = () => {
        clearTimeout(timer);
        reject(new Error('Failed to load MapLibre GL JS'));
      };
      document.head.appendChild(script);
    });
  }

  function createGoogle3DAdapter(container, route, config) {
    const hasMapId = Boolean(config.mapId);
    const mode = config.mapStyle === 'satellite' ? 'SATELLITE' : 'HYBRID';
    let map3d = null;
    let Map3DElement = null;
    let Polyline3DElement = null;
    let Marker3DElement = null;
    let Model3DElement = null;
    const legPolylines = [];
    const shadowPolylines = [];
    const stopMarkers = new Map();
    const stopById = new Map(route.stops.map((s) => [s.id, s]));
    const popupMarkers = new Map();
    const attachedStopIds = new Set();
    const attachedPopupIds = new Set();
    const lastPopupKeys = new Map();
    let cityIconImages = new Map();
    const popupComposer = createCityPopupComposer();
    let vehicleMarker = null;
    let vehicleModel = null;
    let vehicle3d = null;
    let finishToastEl = null;
    let isMapSteady = false;
    let sawUnsteady = false;
    let lastPos = null;
    let lastPhase = null;
    let framesSinceSettle = 999;

    async function init() {
      const lib = await google.maps.importLibrary('maps3d');
      Map3DElement = lib.Map3DElement;
      Polyline3DElement = lib.Polyline3DElement;
      Marker3DElement = lib.Marker3DElement;
      Model3DElement = lib.Model3DElement;
      cityIconImages = await loadCityIconImages(route.stops);
      const logoImages = await loadLogoImages(route.stops);

      const first = route.stops[0];
      const mapOpts = {
        center: { lat: first.lat, lng: first.lng, altitude: 0 },
        range: route.pins ? route.pins.rangeM : route.legs[0].cameraHints.endpointRangeM || 90000,
        tilt: route.pins ? route.pins.tilt : route.legs[0].view === 'globe' ? 28 : 46,
        heading: 0,
        mode,
        defaultUIHidden: true,
      };
      if (hasMapId) mapOpts.mapId = config.mapId;
      map3d = new Map3DElement(mapOpts);
      map3d.style.width = '100%';
      map3d.style.height = '100%';
      map3d.style.display = 'block';

      map3d.addEventListener('gmp-steadychange', (e) => {
        isMapSteady = Boolean(e.isSteady);
        if (!isMapSteady) sawUnsteady = true;
      });

      container.innerHTML = '';
      container.appendChild(map3d);

      for (const stop of route.stops) {
        const marker = new Marker3DElement({
          position: { lat: stop.lat, lng: stop.lng, altitude: 25 },
          altitudeMode: 'RELATIVE_TO_GROUND',
          collisionBehavior: 'REQUIRED',
        });
        if (logoBadge(stop)) {
          const drawn = logoMarkerImage(stop, logoImages.get(stop.id).img, route.bilingual);
          const picture = document.createElement('img');
          picture.width = drawn.width;
          picture.height = drawn.height;
          picture.src = drawn.dataUrl;
          await picture.decode().catch(() => {});
          const tpl = document.createElement('template');
          tpl.content.append(picture);
          marker.append(tpl);
        } else {
          appendSvgTemplate(marker, createDestinationMarkerSvg(stop, route.bilingual));
        }
        stopMarkers.set(stop.id, marker);

        if (cityIconImages.has(stop.id)) {
          const popupMarker = new Marker3DElement({
            position: { lat: stop.lat, lng: stop.lng, altitude: 25 },
            altitudeMode: 'RELATIVE_TO_GROUND',
            sizePreserved: true,
            collisionBehavior: 'REQUIRED',
          });
          popupMarkers.set(stop.id, popupMarker);
        }
      }

      if (mode === 'SATELLITE' && Array.isArray(route.referenceCities)) {
        for (const city of route.referenceCities) {
          if (!Number.isFinite(city.lat) || !Number.isFinite(city.lng) || !city.name) continue;
          const overlapsStop = route.stops.some(
            (s) => Math.abs(s.lat - city.lat) < 0.08 && Math.abs(s.lng - city.lng) < 0.08
          );
          if (overlapsStop) continue;
          const refMarker = new Marker3DElement({
            position: { lat: city.lat, lng: city.lng, altitude: 10 },
            altitudeMode: 'RELATIVE_TO_GROUND',
          });
          appendSvgTemplate(refMarker, createReferenceCitySvg(city.name));
          map3d.append(refMarker);
        }
      }

      for (let i = 0; i < route.legs.length; i += 1) {
        const leg = route.legs[i];
        // On a voyage the whole course shows from the start, in white, under the part already sailed.
        const ahead = leg.voyage
          ? new Polyline3DElement({
              path: leg.points.map((p) => ({ lat: p.lat, lng: p.lng })),
              strokeColor: 'rgba(255, 255, 255, 0.65)',
              strokeWidth: 5,
              altitudeMode: 'CLAMP_TO_GROUND',
            })
          : null;
        if (ahead) map3d.append(ahead);

        const poly = new Polyline3DElement({
          path: [leg.points[0], leg.points[0]],
          strokeColor: hexToRgba(leg.color, 0.70),
          strokeWidth: leg.mode === 'plane' ? 10 : 14,
          outerColor: 'rgba(15, 23, 42, 0.22)',
          outerWidth: 0.12,
          altitudeMode: leg.mode === 'plane' ? 'ABSOLUTE' : 'CLAMP_TO_GROUND',
          extruded: false,
        });
        map3d.append(poly);
        legPolylines.push(poly);

        if (leg.mode === 'plane') {
          const shadow = new Polyline3DElement({
            path: [
              { lat: leg.points[0].lat, lng: leg.points[0].lng },
              { lat: leg.points[0].lat, lng: leg.points[0].lng },
            ],
            strokeColor: 'rgba(15, 23, 42, 0.24)',
            strokeWidth: 7,
            altitudeMode: 'CLAMP_TO_GROUND',
          });
          map3d.append(shadow);
          shadowPolylines.push(shadow);
        } else {
          shadowPolylines.push(null);
        }
      }

      vehicle3d = window.TravelMapVehicle3D && !route.pins
        ? await window.TravelMapVehicle3D.create(container, route)
        : null;

      finishToastEl = document.createElement('div');
      finishToastEl.className = 'map-finish-toast';
      container.appendChild(finishToastEl);

      if (!vehicle3d && !route.pins) {
        vehicleMarker = new Marker3DElement({
          position: { lat: route.stops[0].lat, lng: route.stops[0].lng, altitude: 40 },
          altitudeMode: 'RELATIVE_TO_GROUND',
        });
        map3d.append(vehicleMarker);
      }
    }

    async function waitForStable({ isLargeJump = false, forceSettle = false, extraRaf = false } = {}) {
      await waitRaf();
      if (forceSettle || isLargeJump) {
        const timeoutMs = isLargeJump ? 3200 : 850;
        const start = performance.now();
        while (!isMapSteady && performance.now() - start < timeoutMs) {
          await new Promise((r) => setTimeout(r, 20));
        }
        await waitRaf();
        framesSinceSettle = 0;
      } else {
        framesSinceSettle += 1;
        if (extraRaf) await waitRaf();
      }
    }

    async function renderFrame(state) {
      if (!map3d) return;
      const cam = state.camera;
      const isFirstFrame = !lastPos;
      const jumpDist = lastPos
        ? Math.hypot(cam.center.lat - lastPos.lat, cam.center.lng - lastPos.lng)
        : 999;
      const relRangeDiff = lastPos && lastPos.range
        ? Math.abs(cam.range - lastPos.range) / Math.max(1, lastPos.range)
        : 1;
      const isLargeJump = jumpDist > 2.5 || relRangeDiff > 0.35;
      const phaseChanged = state.phase !== lastPhase;
      const forceSettle =
        isFirstFrame ||
        phaseChanged ||
        // A low camera sees new tiles every frame.
        Boolean(route.legs[state.legIndex]?.chase) ||
        jumpDist > 0.35 ||
        relRangeDiff > 0.12 ||
        framesSinceSettle >= 24;

      sawUnsteady = false;
      lastPos = { lat: cam.center.lat, lng: cam.center.lng, range: cam.range };
      lastPhase = state.phase;

      map3d.center = {
        lat: cam.center.lat,
        lng: cam.center.lng,
        altitude: cam.center.altitude || 0,
      };
      map3d.range = cam.range;
      map3d.tilt = cam.tilt;
      map3d.heading = Number.isFinite(cam.heading) ? cam.heading : 0;

      const revealedSet = new Set(
        Array.isArray(state.revealedStopIds)
          ? state.revealedStopIds
          : route.stops.map((s) => s.id)
      );
      const hiddenLabelSet = new Set(
        Array.isArray(state.hiddenLabelStopIds) ? state.hiddenLabelStopIds : []
      );
      for (const stop of route.stops) {
        const marker = stopMarkers.get(stop.id);
        if (!marker) continue;
        const shouldShowLabel = revealedSet.has(stop.id) && !hiddenLabelSet.has(stop.id);
        const isAttached = attachedStopIds.has(stop.id);
        if (shouldShowLabel && !isAttached) {
          map3d.append(marker);
          attachedStopIds.add(stop.id);
        } else if (!shouldShowLabel && isAttached) {
          marker.remove();
          attachedStopIds.delete(stop.id);
        }
      }

      const v = state.vehicle;
      const hideVehicle =
        Boolean(state.hideVehicle) || (state.phase === 'outro' && state.hideVehicle !== false);
      const completedSet = new Set(
        Array.isArray(state.completedLegIndices) ? state.completedLegIndices : []
      );
      for (let i = 0; i < route.legs.length; i += 1) {
        const leg = route.legs[i];
        const poly = legPolylines[i];
        const shadow = shadowPolylines[i];
        const isCompleted =
          state.phase === 'outro' ||
          i < state.legIndex ||
          (completedSet.has(i) && i !== state.legIndex);
        const isHiddenStart =
          !isCompleted &&
          i === state.legIndex &&
          (state.legProgress <= 1e-4 || (hideVehicle && state.legProgress <= 0.005));

        let slice = [];
        let strokeAlpha = 0;
        let outerAlpha = 0;
        let shadowAlpha = 0;
        if (isCompleted) {
          slice = leg.points;
          strokeAlpha = 0.45;
          outerAlpha = 0.22;
          shadowAlpha = 0.24;
        } else if (i === state.legIndex && !isHiddenStart) {
          const idx = Math.floor(state.legProgress * (leg.points.length - 1));
          slice = leg.points.slice(0, idx + 1);
          slice.push({
            lat: v.lat,
            lng: v.lng,
            altitude: leg.mode === 'plane' ? v.altitude || 0 : 0,
          });
          strokeAlpha = 0.70;
          outerAlpha = 0.22;
          shadowAlpha = 0.24;
        } else {
          slice = [leg.points[0], leg.points[0]];
        }
        poly.strokeColor = hexToRgba(leg.color, strokeAlpha);
        poly.outerColor = `rgba(15, 23, 42, ${outerAlpha})`;
        poly.path = slice.map((p) => ({
          lat: p.lat,
          lng: p.lng,
          altitude: leg.mode === 'plane' ? p.altitude || 0 : 0,
        }));
        if (shadow) {
          shadow.strokeColor = `rgba(15, 23, 42, ${shadowAlpha})`;
          shadow.path = slice.map((p) => ({ lat: p.lat, lng: p.lng }));
        }
      }

      // Google draws an upright ship model lying down unless it is tilted 270 degrees.
      const modelOrientation = (mode, vehicle) => ({
        heading: vehicle.heading,
        tilt: (mode === 'ship' ? 270 : 0) + (vehicle.pitch || 0),
        roll: 0,
      });

      const activeLeg = route.legs[state.legIndex];
      const stageW = route.viewportWidth || container.clientWidth || 1920;
      const stageH = route.viewportHeight || container.clientHeight || 1080;

      if (route.pins) {
        // Nothing travels in a pin scene.
      } else if (vehicle3d) {
        const project = (place) => projectLatLngToScreen(place, cam, stageW, stageH, map3d.fov || 35);
        const train =
          activeLeg.mode === 'train' && state.view !== 'globe' && !hideVehicle
            ? placeTrain(route.legs, state.legIndex, v, cam, project)
            : null;
        const vScreen = train || project(v);
        vehicle3d.render({
          x: vScreen.x,
          y: vScreen.y,
          mode: activeLeg.mode,
          headingDeg: (v.heading || 0) - (cam.heading || 0),
          pitchDeg: v.pitch || 0,
          altitudeNorm: v.altitudeNorm || 0,
          cameraTiltDeg: cam.tilt || 46,
          train,
          opacity: state.vehicleOpacity !== undefined ? state.vehicleOpacity : 1,
          animScale: state.vehicleScale !== undefined ? state.vehicleScale : 1,
          liftOffset: state.vehicleLiftOffset || 0,
          visible: !hideVehicle,
        });
      } else {
        // Only a user-supplied leg.modelUrl goes to Model3DElement; otherwise the 3D marker is used.
        const modelSrc = activeLeg.modelUrl;
        const dynamicScale = Math.max(8, Math.min(25000, cam.range * 0.0022));

        if (modelSrc && Model3DElement && !hideVehicle) {
          if (!vehicleModel || vehicleModel.src !== modelSrc) {
            if (vehicleModel) vehicleModel.remove();
            vehicleModel = new Model3DElement({
              src: modelSrc,
              position: { lat: v.lat, lng: v.lng, altitude: activeLeg.mode === 'plane' ? v.altitude || 0 : 12 },
              altitudeMode: activeLeg.mode === 'plane' ? 'ABSOLUTE' : 'RELATIVE_TO_GROUND',
              orientation: modelOrientation(activeLeg.mode, v),
              scale: dynamicScale,
            });
            map3d.append(vehicleModel);
          } else {
            vehicleModel.position = { lat: v.lat, lng: v.lng, altitude: activeLeg.mode === 'plane' ? v.altitude || 0 : 12 };
            vehicleModel.orientation = modelOrientation(activeLeg.mode, v);
            vehicleModel.scale = dynamicScale;
          }
          if (vehicleMarker) vehicleMarker.position = { lat: v.lat, lng: v.lng, altitude: -500 };
        } else if (vehicleMarker) {
          vehicleMarker.position = {
            lat: v.lat,
            lng: v.lng,
            altitude: hideVehicle ? -500 : activeLeg.mode === 'plane' ? v.altitude || 0 : 30,
          };
          vehicleMarker.altitudeMode = activeLeg.mode === 'plane' ? 'ABSOLUTE' : 'RELATIVE_TO_GROUND';
        }
      }

      if (finishToastEl) {
        const finIdx = state.finishedLegIndex;
        const finOp = state.finishBadgeOpacity || 0;
        if (finIdx !== null && finIdx !== undefined && finOp > 0.02 && route.legs[finIdx]) {
          const finLeg = route.legs[finIdx];
          const toStop = stopById.get(finLeg.toId);
          const toPt = toStop
            ? projectLatLngToScreen(toStop, cam, stageW, stageH, map3d.fov || 35)
            : { x: stageW / 2, y: stageH / 2 };
          const iconHtml = window.TravelMapVehicles
            ? window.TravelMapVehicles.badgeIconSvg(finLeg.mode)
            : '';
          finishToastEl.innerHTML = `<span class="map-finish-icon">${iconHtml}</span><span>${formatBadgeDist(finLeg.distanceKm, route)}</span>`;
          finishToastEl.style.borderColor = finLeg.color;
          finishToastEl.style.display = 'inline-flex';
          finishToastEl.style.opacity = String(finOp);
          const camRange = Number(cam.range) || 150000;
          const elevBoost =
            camRange < 500000 ? Math.min(72, (180000 / Math.max(70000, camRange)) * 42) : 10;
          const tx = Math.max(95, Math.min(stageW - 95, toPt.x));
          const ty = Math.max(54, Math.min(stageH - 120, toPt.y - 68 - elevBoost - (1 - finOp) * 6));
          finishToastEl.style.transform = `translate3d(${tx.toFixed(2)}px, ${ty.toFixed(2)}px, 0) translate(-50%, -100%)`;
        } else {
          finishToastEl.style.display = 'none';
        }
      }

      const cityPopups = state.cityPopups || {};
      let popupUpdatedThisFrame = false;
      for (const stop of route.stops) {
        const popupMarker = popupMarkers.get(stop.id);
        const iconEntry = cityIconImages.get(stop.id);
        if (!popupMarker || !iconEntry) continue;
        const anim = cityPopups[stop.id];
        const isAttached = attachedPopupIds.has(stop.id);

        if (anim && anim.opacity > 0.02) {
          const rendered = popupComposer.render(stop, iconEntry.img, anim);
          if (lastPopupKeys.get(stop.id) !== rendered.key || !isAttached) {
            const imgEl = document.createElement('img');
            imgEl.width = rendered.width;
            imgEl.height = rendered.height;
            imgEl.style.width = `${rendered.width}px`;
            imgEl.style.height = `${rendered.height}px`;
            imgEl.style.display = 'block';
            imgEl.src = rendered.dataUrl;
            try {
              if (typeof imgEl.decode === 'function') await imgEl.decode();
            } catch {
              // Ignore synchronous data URL decode errors
            }
            const tpl = document.createElement('template');
            tpl.content.append(imgEl);
            popupMarker.replaceChildren(tpl);
            if (!isAttached) {
              map3d.append(popupMarker);
              attachedPopupIds.add(stop.id);
            }
            lastPopupKeys.set(stop.id, rendered.key);
            popupUpdatedThisFrame = true;
          }
        } else if (isAttached) {
          popupMarker.remove();
          attachedPopupIds.delete(stop.id);
          lastPopupKeys.delete(stop.id);
        }
      }

      await waitForStable({ isLargeJump, forceSettle, extraRaf: popupUpdatedThisFrame });
    }

    return { init, renderFrame };
  }

  function createGoogleClassicTerrainAdapter(container, route) {
    let map = null;
    const polylines = [];
    let vehicleOverlay = null;
    let settled = false;

    async function init() {
      const { Map } = await google.maps.importLibrary('maps');
      const first = route.stops[0];
      map = new Map(container, {
        center: { lat: first.lat, lng: first.lng },
        zoom: 9,
        mapTypeId: 'terrain',
        disableDefaultUI: true,
        gestureHandling: 'none',
        keyboardShortcuts: false,
      });

      map.addListener('idle', () => {
        settled = true;
      });

      for (const leg of route.legs) {
        const poly = new google.maps.Polyline({
          map,
          path: [],
          strokeColor: leg.color,
          strokeOpacity: 0.95,
          strokeWeight: 6,
          geodesic: leg.mode === 'plane',
        });
        polylines.push(poly);
      }

      vehicleOverlay = document.createElement('div');
      vehicleOverlay.className = 'classic-vehicle-pin';
      container.appendChild(vehicleOverlay);
    }

    function rangeToZoom(rangeM) {
      const z = Math.log2(40075000 / Math.max(400, rangeM)) + 1.2;
      return Math.max(3, Math.min(16, z));
    }

    async function renderFrame(state) {
      if (!map) return;
      settled = false;
      map.setCenter({ lat: state.camera.center.lat, lng: state.camera.center.lng });
      map.setZoom(rangeToZoom(state.camera.range));

      const hideClassic =
        Boolean(state.hideVehicle) || (state.phase === 'outro' && state.hideVehicle !== false);
      for (let i = 0; i < route.legs.length; i += 1) {
        const leg = route.legs[i];
        const isCompleted = state.phase === 'outro' || i < state.legIndex;
        polylines[i].setOptions({ strokeOpacity: isCompleted ? 0.48 : 0.95 });
        let slice = [];
        if (isCompleted) slice = leg.points;
        else if (
          i === state.legIndex &&
          state.legProgress > 1e-4 &&
          !(hideClassic && state.legProgress <= 0.005)
        ) {
          const idx = Math.floor(state.legProgress * (leg.points.length - 1));
          slice = leg.points.slice(0, idx + 1);
          slice.push({ lat: state.vehicle.lat, lng: state.vehicle.lng });
        }
        polylines[i].setPath(slice.map((p) => ({ lat: p.lat, lng: p.lng })));
      }

      if (vehicleOverlay && window.TravelMapVehicles) {
        const activeLeg = route.legs[state.legIndex];
        vehicleOverlay.style.display = state.phase === 'outro' ? 'none' : 'block';
        vehicleOverlay.innerHTML = window.TravelMapVehicles.svgForMode(activeLeg.mode, activeLeg.color);
        vehicleOverlay.style.transform = `translate(-50%, -50%) rotate(${state.vehicle.heading.toFixed(1)}deg)`;
      }

      const start = performance.now();
      while (!settled && performance.now() - start < 1200) {
        await new Promise((r) => setTimeout(r, 25));
      }
      await waitRaf();
    }

    return { init, renderFrame };
  }

  /**
   * Tier 2: Zero-Key Online MapLibre GL JS v5 (OpenFreeMap Liberty + AWS Terrarium 3D DEM + Globe Projection).
   */
  function createMapLibre3DAdapter(container, route, config) {
    const hasChase = (route.legs || []).some((leg) => leg.chase);
    let map = null;
    let currentProj = null;
    let vehicleOverlay = null;
    let vehicle3d = null;
    let finishToastEl = null;
    const stopLabels = [];
    let pinSides = null;
    const legDistLabels = [];
    const cityPopupEls = new Map();
    const stopMap = new Map((route.stops || []).map((s) => [s.id, s]));
    let lastRevealedKey = '';
    let lastCamPos = null;
    let settled = false;

    function placeBoxWithAvoidance(el, candidates, stageW, stageH, placedBoxes, fallbackX, fallbackY) {
      const bw = el.offsetWidth || 120;
      const bh = el.offsetHeight || 26;
      const minX = 10;
      const minY = 10;
      const maxX = stageW - 10;
      // The route panel uses the bottom edge; without it a name may sit lower instead of changing sides.
      const panelOff = el.closest('.stage')?.dataset.hud === 'false';
      const maxY = stageH - (panelOff ? 14 : 42);
      const pad = 4;

      let best = null;
      let bestOverlap = Infinity;

      for (const c of candidates) {
        const x1 = c.x;
        const y1 = c.y;
        const x2 = x1 + bw;
        const y2 = y1 + bh;
        const inBounds = x1 >= minX && y1 >= minY && x2 <= maxX && y2 <= maxY;
        let overlapArea = 0;
        for (const box of placedBoxes) {
          const ox = Math.max(0, Math.min(x2 + pad, box[2]) - Math.max(x1 - pad, box[0]));
          const oy = Math.max(0, Math.min(y2 + pad, box[3]) - Math.max(y1 - pad, box[1]));
          overlapArea += ox * oy;
        }
        if (inBounds && overlapArea === 0) {
          best = c;
          break;
        }
        const score = (inBounds ? 0 : 1e7) + overlapArea;
        if (score < bestOverlap) {
          bestOverlap = score;
          best = c;
        }
      }

      const finalX = Math.max(minX, Math.min(maxX - bw, best ? best.x : fallbackX));
      const finalY = Math.max(minY, Math.min(maxY - bh, best ? best.y : fallbackY));
      el.style.transform = `translate3d(${finalX.toFixed(2)}px, ${finalY.toFixed(2)}px, 0)`;
      placedBoxes.push([finalX, finalY, finalX + bw, finalY + bh]);
    }

    function rangeToZoom(rangeM) {
      const z = Math.log2(40075000 / Math.max(400, rangeM)) + 0.8;
      return Math.max(1.3, Math.min(15.5, z));
    }

    /** The zoom at which the picture is as high as the pin scene wants it. MapLibre's world is 512 px wide at zoom 0. */
    function pinZoom(rangeM, lat) {
      const stageH = route.viewportHeight || container.clientHeight || 1080;
      const metresPerPx = viewHeightM(rangeM) / stageH;
      return Math.max(0.5, Math.min(15.5, Math.log2((EARTH_M * Math.cos(lat * DEG)) / (512 * metresPerPx))));
    }

    async function init() {
      await loadMapLibreAssets();
      const cityIconImages = await loadCityIconImages(route.stops);
      await loadLogoImages(route.stops);
      container.innerHTML = '';
      const mapEl = document.createElement('div');
      mapEl.style.width = '100%';
      mapEl.style.height = '100%';
      container.appendChild(mapEl);

      const first = route.stops[0];
      const langBase = String(config.language || 'en').split(/[-_]/)[0];
      const styleMode = String(config.mapStyle || '3d-terrain').toLowerCase();
      const isSat = styleMode === 'satellite';
      const isDark = styleMode === 'dark' || styleMode === 'dark-3d';
      const styleUrl = isSat || isDark
        ? 'https://tiles.openfreemap.org/styles/dark'
        : 'https://tiles.openfreemap.org/styles/liberty';

      map = new window.maplibregl.Map({
        container: mapEl,
        style: styleUrl,
        center: [first.lng, first.lat],
        zoom: route.pins
          ? pinZoom(route.pins.rangeM, route.pins.center.lat)
          : rangeToZoom(route.legs[0].cameraHints.endpointRangeM || 50000),
        pitch: route.pins ? route.pins.tilt : route.legs[0].view === 'globe' ? 18 : 54,
        bearing: 0,
        ...(hasChase ? { maxPitch: 75 } : {}),
        fadeDuration: 0,
        interactive: false,
        attributionControl: false, // Video renders place OpenStreetMap/OpenFreeMap attribution in end credits or description
      });

      await new Promise((resolve, reject) => {
        const t = setTimeout(() => reject(new Error('MapLibre style load timeout')), 12000);
        map.on('style.load', () => {
          clearTimeout(t);
          resolve();
        });
        map.on('error', (e) => {
          if (!map.isStyleLoaded()) {
            clearTimeout(t);
            reject(new Error(e && e.error ? e.error.message : 'MapLibre style load failed'));
          }
        });
      });

      // Add AWS Terrarium 3D DEM terrain
      map.addSource('terrarium-dem', {
        type: 'raster-dem',
        tiles: ['https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png'],
        tileSize: 256,
        encoding: 'terrarium',
        maxzoom: 15,
      });
      // The chase camera's line of sight was computed against true heights.
      map.setTerrain({ source: 'terrarium-dem', exaggeration: hasChase ? 1 : 1.5 });

      const style = map.getStyle();
      const layers = style && Array.isArray(style.layers) ? style.layers : [];
      const setLayerVis = (id, vis) => {
        try {
          map.setLayoutProperty(id, 'visibility', vis);
        } catch {
          // Ignore layers that cannot toggle visibility
        }
      };
      // Small towns and road numbers crowd a map of a whole region, so they wait for a close view.
      const declutterLayer = (layer) => {
        const minzoom = /^label_town/.test(layer.id) ? 10.2 : /shield/.test(layer.id) ? 12 : null;
        if (minzoom === null) return;
        try {
          map.setLayerZoomRange(layer.id, minzoom, 24);
        } catch {
          // Ignore layers that a changed style no longer has
        }
      };
      const localizeLayer = (layer) => {
        if (layer.type !== 'symbol' || !layer.layout || !layer.layout['text-field']) return false;
        const rawField = JSON.stringify(layer.layout['text-field']);
        if (!rawField.includes('name')) return false;
        try {
          map.setLayoutProperty(layer.id, 'text-field', [
            'coalesce',
            ['get', `name:${langBase}`],
            ['get', 'name:latin'],
            ['get', 'name'],
          ]);
          return true;
        } catch {
          return false;
        }
      };

      if (isSat) {
        map.addSource('eox-satellite', {
          type: 'raster',
          tiles: [
            'https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2024_3857/default/GoogleMapsCompatible/{z}/{y}/{x}.jpg',
          ],
          tileSize: 256,
          maxzoom: 14,
        });

        let beforeOverlayId = null;
        for (const layer of layers) {
          if (layer.id === 'background') {
            try {
              map.setPaintProperty(layer.id, 'background-color', '#061121');
            } catch {
              // Ignore paint errors
            }
            continue;
          }
          const hideForSat =
            layer.type === 'fill' ||
            layer.type === 'fill-extrusion' ||
            layer.type === 'raster' ||
            /waterway|aeroway|road_|highway_|railway|poi|hamlet|village|suburb|neighbourhood|place_other|place_suburb|place_village|housenumber|label_other/i.test(
              layer.id
            );
          if (hideForSat) {
            setLayerVis(layer.id, 'none');
            continue;
          }
          if (!beforeOverlayId && (layer.id.startsWith('boundary') || layer.type === 'symbol')) {
            beforeOverlayId = layer.id;
          }
          if (layer.id.startsWith('boundary')) {
            try {
              map.setPaintProperty(layer.id, 'line-color', 'rgba(248, 250, 252, 0.42)');
            } catch {
              // Ignore boundary paint errors
            }
          }
          if (localizeLayer(layer)) {
            try {
              map.setPaintProperty(layer.id, 'text-color', '#F8FAFC');
              map.setPaintProperty(layer.id, 'text-halo-color', 'rgba(2, 6, 23, 0.88)');
              map.setPaintProperty(layer.id, 'text-halo-width', 1.8);
            } catch {
              // Ignore symbol paint errors
            }
          }
        }

        map.addLayer(
          {
            id: 'eox-satellite-layer',
            type: 'raster',
            source: 'eox-satellite',
            paint: {
              'raster-saturation': 0.08,
              'raster-contrast': 0.06,
            },
          },
          beforeOverlayId || undefined
        );
        map.addLayer(
          {
            id: 'terrarium-hillshade',
            type: 'hillshade',
            source: 'terrarium-dem',
            minzoom: 5,
            paint: {
              'hillshade-exaggeration': 0.25,
              'hillshade-shadow-color': 'rgba(2, 6, 23, 0.55)',
              'hillshade-highlight-color': 'rgba(255, 255, 255, 0.12)',
              'hillshade-accent-color': 'rgba(15, 23, 42, 0.30)',
            },
          },
          beforeOverlayId || undefined
        );
      } else if (isDark) {
        let beforeDarkLineId = null;
        for (const layer of layers) {
          if (
            /poi|hamlet|village|suburb|neighbourhood|place_other|place_suburb|place_village|road_minor|road_service|road_oneway|highway_path|highway_minor|housenumber|label_other/i.test(
              layer.id
            )
          ) {
            setLayerVis(layer.id, 'none');
            continue;
          }
          if (!beforeDarkLineId && (layer.type === 'line' || layer.type === 'symbol')) {
            beforeDarkLineId = layer.id;
          }
          declutterLayer(layer);
          localizeLayer(layer);
        }
        map.addLayer(
          {
            id: 'terrarium-hillshade',
            type: 'hillshade',
            source: 'terrarium-dem',
            minzoom: 4,
            paint: {
              'hillshade-exaggeration': 0.42,
              'hillshade-shadow-color': '#020617',
              'hillshade-highlight-color': '#475569',
              'hillshade-accent-color': '#0f172a',
            },
          },
          beforeDarkLineId || undefined
        );
      } else {
        // Localize vector label layers dynamically to target language and declutter minor roads/towns
        for (const layer of layers) {
          if (/poi|hamlet|village|suburb|neighbourhood|road_minor|road_service|housenumber|label_other/i.test(layer.id)) {
            setLayerVis(layer.id, 'none');
            continue;
          }
          declutterLayer(layer);
          localizeLayer(layer);
        }
      }

      map.setProjection({ type: 'globe' });
      currentProj = 'globe';

      for (let i = 0; i < route.legs.length; i += 1) {
        const leg = route.legs[i];
        const srcId = `leg-src-${i}`;
        map.addSource(srcId, {
          type: 'geojson',
          data: { type: 'Feature', geometry: { type: 'LineString', coordinates: [] } },
        });
        map.addLayer({
          id: `leg-casing-${i}`,
          type: 'line',
          source: srcId,
          layout: { 'line-cap': 'round', 'line-join': 'round' },
          paint: { 'line-color': '#0F172A', 'line-width': 14, 'line-opacity': 0.25 },
        });
        map.addLayer({
          id: `leg-line-${i}`,
          type: 'line',
          source: srcId,
          layout: { 'line-cap': 'round', 'line-join': 'round' },
          paint: { 'line-color': leg.color, 'line-width': 10, 'line-opacity': 0.70 },
        });
      }

      map.addSource('stops-src', {
        type: 'geojson',
        data: {
          type: 'FeatureCollection',
          features: [],
        },
      });
      map.addLayer({
        id: 'stops-circle',
        type: 'circle',
        source: 'stops-src',
        paint: {
          'circle-radius': 6.5,
          'circle-color': '#FFFFFF',
          'circle-stroke-color': '#0F172A',
          'circle-stroke-width': 2.5,
        },
      });

      vehicle3d = window.TravelMapVehicle3D && !route.pins
        ? await window.TravelMapVehicle3D.create(container, route)
        : null;

      vehicleOverlay = document.createElement('div');
      vehicleOverlay.className = 'classic-vehicle-pin';
      container.appendChild(vehicleOverlay);

      for (const stop of route.stops) {
        const el = document.createElement('div');
        el.className = 'map-stop-label';
        const dotColor = stop.color || '#FBBF24';
        const textColor = stop.titleColor || stop.color || '#FDE047';
        const textHtml = escapeXml(formatPinLabel(stop, route.bilingual));
        el.innerHTML = `<span style="color:${escapeXml(textColor)}">${textHtml}</span>`;
        if (stop.color) el.style.borderColor = stop.color;
        el.style.display = 'none';
        container.appendChild(el);
        const side = stopLabelSide(stop, route.legs);
        const badge = logoBadge(stop);
        let pinEl = null;
        if (route.pins || badge) {
          pinEl = document.createElement('div');
          pinEl.className = 'map-pin';
          // On a route the badge goes to the side the road does not use, with the name behind it.
          const flip = !route.pins && side === 'below';
          pinEl.innerHTML = route.pins ? pinSvg(stop) : badgeSvg(stop, badge, flip);
          if (badge) {
            pinEl.style.width = `${badge.w}px`;
            pinEl.style.height = `${badge.h}px`;
          }
          container.appendChild(pinEl);
        }
        stopLabels.push({ stop, el, pinEl, badge, side });

        const iconEntry = cityIconImages.get(stop.id);
        if (iconEntry) {
          const popupImg = document.createElement('img');
          popupImg.className = 'map-city-popup';
          popupImg.src = iconEntry.url;
          popupImg.alt = stop.name || stop.id;
          container.appendChild(popupImg);
          cityPopupEls.set(stop.id, popupImg);
        }
      }

      for (const leg of route.legs) {
        const midPt = leg.points[Math.floor((leg.points.length - 1) / 2)] || leg.points[0];
        const el = document.createElement('div');
        el.className = 'map-leg-distance';
        el.innerHTML = `<span>${formatBadgeDist(leg.distanceKm, route)}</span>`;
        container.appendChild(el);
        legDistLabels.push({ leg, midPt, el });
      }

      finishToastEl = document.createElement('div');
      finishToastEl.className = 'map-finish-toast';
      container.appendChild(finishToastEl);

      map.on('idle', () => {
        settled = true;
      });
    }

    async function renderFrame(state) {
      if (!map) return;
      settled = false;

      map.jumpTo({
        center: [state.camera.center.lng, state.camera.center.lat],
        zoom: route.pins ? pinZoom(state.camera.range, state.camera.center.lat) : rangeToZoom(state.camera.range),
        pitch: state.camera.tilt,
        bearing: Number.isFinite(state.camera.heading) ? state.camera.heading : 0,
      });

      const hideMl =
        Boolean(state.hideVehicle) || (state.phase === 'outro' && state.hideVehicle !== false);
      for (let i = 0; i < route.legs.length; i += 1) {
        const leg = route.legs[i];
        const isCompleted = state.phase === 'outro' || i < state.legIndex;
        map.setPaintProperty(`leg-line-${i}`, 'line-opacity', isCompleted ? 0.45 : 0.70);
        map.setPaintProperty(`leg-casing-${i}`, 'line-opacity', isCompleted ? 0.15 : 0.25);

        let slice = [];
        if (isCompleted) slice = leg.points;
        else if (
          i === state.legIndex &&
          state.legProgress > 1e-4 &&
          !(hideMl && state.legProgress <= 0.005)
        ) {
          const idx = Math.floor(state.legProgress * (leg.points.length - 1));
          slice = leg.points.slice(0, idx + 1);
          slice.push({ lat: state.vehicle.lat, lng: state.vehicle.lng });
        }
        const src = map.getSource(`leg-src-${i}`);
        if (src) {
          src.setData({
            type: 'Feature',
            geometry: {
              type: 'LineString',
              coordinates: slice.map((p) => [p.lng, p.lat]),
            },
          });
        }
      }

      const revealedIds = Array.isArray(state.revealedStopIds)
        ? state.revealedStopIds
        : route.stops.map((s) => s.id);
      const revealedSet = new Set(revealedIds);
      const revealedKey = revealedIds.join(',');
      if (revealedKey !== lastRevealedKey && !route.pins) {
        lastRevealedKey = revealedKey;
        const stopsSrc = map.getSource('stops-src');
        if (stopsSrc) {
          stopsSrc.setData({
            type: 'FeatureCollection',
            features: route.stops
              .filter((s) => revealedSet.has(s.id))
              .map((s) => ({
                type: 'Feature',
                properties: { label: formatPinLabel(s, route.bilingual) },
                geometry: { type: 'Point', coordinates: [s.lng, s.lat] },
              })),
          });
        }
      }

      const placedBoxes = [];
      const activeLeg = route.legs[state.legIndex];
      const hideVehicle =
        Boolean(state.hideVehicle) || (state.phase === 'outro' && state.hideVehicle !== false);

      if (vehicle3d) {
        if (vehicleOverlay) vehicleOverlay.style.display = 'none';
        if (hideVehicle) {
          vehicle3d.render({ visible: false });
        } else {
          const project = (place) => map.project([place.lng, place.lat]);
          const train =
            activeLeg.mode === 'train' && state.view !== 'globe'
              ? placeTrain(route.legs, state.legIndex, state.vehicle, state.camera, project)
              : null;
          const pt = train || project(state.vehicle);
          vehicle3d.render({
            x: pt.x,
            y: pt.y,
            mode: activeLeg.mode,
            headingDeg: (state.vehicle.heading || 0) - (state.camera.heading || 0),
            pitchDeg: state.vehicle.pitch || 0,
            altitudeNorm: state.vehicle.altitudeNorm || 0,
            cameraTiltDeg: state.camera.tilt || 46,
            train,
            opacity: state.vehicleOpacity !== undefined ? state.vehicleOpacity : 1,
            animScale: state.vehicleScale !== undefined ? state.vehicleScale : 1,
            liftOffset: state.vehicleLiftOffset || 0,
            visible: true,
          });
        }
      } else if (vehicleOverlay && window.TravelMapVehicles) {
        if (hideVehicle) {
          vehicleOverlay.style.display = 'none';
        } else {
          vehicleOverlay.style.display = 'block';
          const pt = map.project([state.vehicle.lng, state.vehicle.lat]);
          vehicleOverlay.innerHTML = window.TravelMapVehicles.svgForMode(activeLeg.mode, activeLeg.color);
          const rot = (state.vehicle.heading || 0) - (state.camera.heading || 0);
          vehicleOverlay.style.transform = `translate3d(${pt.x.toFixed(2)}px, ${pt.y.toFixed(2)}px, 0) translate(-50%, -50%) rotate(${rot.toFixed(1)}deg)`;
        }
      }

      const stageW = route.viewportWidth || container.clientWidth || 1920;
      const stageH = route.viewportHeight || container.clientHeight || 1080;
      const camPhi0 = state.camera.center.lat * DEG;
      const camLam0 = state.camera.center.lng * DEG;
      const sinPhi0 = Math.sin(camPhi0);
      const cosPhi0 = Math.cos(camPhi0);

      function isFrontHemisphere(lat, lng) {
        const phi = lat * DEG;
        const dLam = lng * DEG - camLam0;
        const cosC = sinPhi0 * Math.sin(phi) + cosPhi0 * Math.cos(phi) * Math.cos(dLam);
        return cosC >= 0.05;
      }

      if (route.pins && !pinSides) {
        const sizes = new Map();
        for (const { stop, el } of stopLabels) {
          el.style.display = 'inline-flex';
          sizes.set(stop.id, [el.offsetWidth || 120, el.offsetHeight || 26]);
        }
        pinSides = finalPinSides(
          route, (stop, last) => projectLatLngToScreen(stop, last.camera, stageW, stageH), (stop) => sizes.get(stop.id), stageW, stageH
        );
      }
      for (const { stop, pinEl } of stopLabels) {
        if (!pinEl || !route.pins) continue;
        const marker = markerOf(stop);
        const pop = (state.pinPops || {})[stop.id];
        if (!pop || pop.opacity < 0.02 || (currentProj === 'globe' && !isFrontHemisphere(stop.lat, stop.lng))) {
          pinEl.style.display = 'none';
          continue;
        }
        const pt = map.project([stop.lng, stop.lat]);
        pinEl.style.display = 'block';
        pinEl.style.opacity = String(pop.opacity);
        pinEl.style.transform = `translate3d(${(pt.x - marker.w / 2).toFixed(2)}px, ${(pt.y - marker.h - pop.offsetY * 3).toFixed(2)}px, 0) scale(${pop.scale})`;
      }

      for (const { stop } of stopLabels) {
        if (!revealedSet.has(stop.id) || route.pins) continue;
        if (currentProj === 'globe' && !isFrontHemisphere(stop.lat, stop.lng)) continue;
        const spt = map.project([stop.lng, stop.lat]);
        if (spt.x >= -20 && spt.x <= stageW + 20 && spt.y >= -20 && spt.y <= stageH + 20) {
          placedBoxes.push([spt.x - 10, spt.y - 10, spt.x + 10, spt.y + 10]);
        }
      }

      const hiddenLabelSet = new Set(
        Array.isArray(state.hiddenLabelStopIds) ? state.hiddenLabelStopIds : []
      );
      for (const { stop, el, pinEl, badge, side } of stopLabels) {
        const onRoute = badge && !route.pins;
        if (onRoute) pinEl.style.display = 'none';
        if (!revealedSet.has(stop.id) || hiddenLabelSet.has(stop.id)) {
          el.style.display = 'none';
          continue;
        }
        if (currentProj === 'globe' && !isFrontHemisphere(stop.lat, stop.lng)) {
          el.style.display = 'none';
          continue;
        }

        const pt = map.project([stop.lng, stop.lat]);
        if (pt.x < -80 || pt.x > stageW + 80 || pt.y < -40 || pt.y > stageH + 40) {
          el.style.display = 'none';
          continue;
        }

        const baseOp = state.stopOpacities && state.stopOpacities[stop.id] !== undefined
          ? state.stopOpacities[stop.id]
          : 1;
        const labelOp = state.labelOpacities && state.labelOpacities[stop.id] !== undefined
          ? state.labelOpacities[stop.id]
          : baseOp;
        if (labelOp < 0.03) {
          el.style.display = 'none';
          continue;
        }
        el.style.display = 'inline-flex';
        el.style.opacity = String(baseOp * labelOp);

        const bw = el.offsetWidth || 120;
        const bh = el.offsetHeight || 26;
        if (onRoute) {
          const top = side === 'below' ? pt.y + 8 : pt.y - badge.h - 8;
          pinEl.style.display = 'block';
          pinEl.style.opacity = String(baseOp * labelOp);
          pinEl.style.transform = `translate3d(${(pt.x - badge.w / 2).toFixed(2)}px, ${top.toFixed(2)}px, 0)`;
          placedBoxes.push([pt.x - badge.w / 2, top, pt.x + badge.w / 2, top + badge.h]);
        }
        const gap = onRoute ? badge.h + 14 : STOP_LABEL_GAP;
        const below = { x: pt.x - bw / 2, y: pt.y + gap };
        const above = { x: pt.x - bw / 2, y: pt.y - bh - gap };
        const candidates = route.pins ? [pinSpot(pinSides.get(stop.id), pt.x, pt.y, bw, bh, markerOf(stop))] : [
          ...(side === 'above' ? [above, below] : [below, above]),
          { x: pt.x + STOP_LABEL_GAP, y: pt.y - bh / 2 },
          { x: pt.x - bw - STOP_LABEL_GAP, y: pt.y - bh / 2 },
        ];
        placeBoxWithAvoidance(el, candidates, stageW, stageH, placedBoxes, candidates[0].x, candidates[0].y);
      }

      if (finishToastEl) {
        const finIdx = state.finishedLegIndex;
        const finOp = state.finishBadgeOpacity || 0;
        if (finIdx !== null && finIdx !== undefined && finOp > 0.02 && route.legs[finIdx]) {
          const finLeg = route.legs[finIdx];
          const toStop = stopMap.get(finLeg.toId);
          if (toStop && (!currentProj || currentProj !== 'globe' || isFrontHemisphere(toStop.lat, toStop.lng))) {
            const pt = map.project([toStop.lng, toStop.lat]);
            const iconHtml = window.TravelMapVehicles
              ? window.TravelMapVehicles.badgeIconSvg(finLeg.mode)
              : '';
            finishToastEl.innerHTML = `<span class="map-finish-icon">${iconHtml}</span><span>${formatBadgeDist(finLeg.distanceKm, route)}</span>`;
            finishToastEl.style.borderColor = finLeg.color;
            finishToastEl.style.display = 'inline-flex';
            finishToastEl.style.opacity = String(finOp);
            const bw = finishToastEl.offsetWidth || 110;
            const bh = finishToastEl.offsetHeight || 30;
            const candidates = [
              { x: pt.x + 18, y: pt.y - bh - 14 },
              { x: pt.x - bw - 18, y: pt.y - bh - 14 },
              { x: pt.x + 18, y: pt.y + 14 },
              { x: pt.x - bw / 2, y: pt.y - bh - 46 },
            ];
            const name = stopLabels.find((entry) => entry.stop.id === toStop.id);
            if (name && name.side === 'above') {
              // On top of the name, clear of the vehicle that arrives from below.
              const gap = name.badge ? name.badge.h + 14 : STOP_LABEL_GAP;
              candidates.unshift({ x: pt.x - bw / 2, y: pt.y - gap - (name.el.offsetHeight || 26) - 10 - bh });
            }
            placeBoxWithAvoidance(finishToastEl, candidates, stageW, stageH, placedBoxes, pt.x + 18, pt.y - bh - 14);
          } else {
            finishToastEl.style.display = 'none';
          }
        } else {
          finishToastEl.style.display = 'none';
        }
      }

      const completedSet = new Set(Array.isArray(state.completedLegIndices) ? state.completedLegIndices : []);
      for (let i = 0; i < legDistLabels.length; i += 1) {
        const { midPt, el } = legDistLabels[i];
        const hideForToast = i === state.finishedLegIndex && (state.finishBadgeOpacity || 0) > 0.02;
        if (!completedSet.has(i) || hideForToast) {
          el.style.display = 'none';
          continue;
        }
        if (currentProj === 'globe' && !isFrontHemisphere(midPt.lat, midPt.lng)) {
          el.style.display = 'none';
          continue;
        }
        const pt = map.project([midPt.lng, midPt.lat]);
        if (pt.x < 10 || pt.x > stageW - 10 || pt.y < 10 || pt.y > stageH - 42) {
          el.style.display = 'none';
          continue;
        }
        el.style.display = 'inline-flex';
        const bw = el.offsetWidth || 72;
        const bh = el.offsetHeight || 22;
        const candidates = [
          { x: pt.x - bw / 2, y: pt.y - bh / 2 },
          { x: pt.x - bw / 2, y: pt.y - bh - 10 },
          { x: pt.x - bw / 2, y: pt.y + 10 },
          { x: pt.x + 12, y: pt.y - bh / 2 },
        ];
        placeBoxWithAvoidance(el, candidates, stageW, stageH, placedBoxes, pt.x - bw / 2, pt.y - bh / 2);
      }

      const cityPopups = state.cityPopups || {};
      for (const { stop } of stopLabels) {
        const popupEl = cityPopupEls.get(stop.id);
        if (!popupEl) continue;
        const anim = cityPopups[stop.id];
        if (!anim || anim.opacity <= 0.02 || !revealedSet.has(stop.id)) {
          popupEl.style.display = 'none';
          continue;
        }
        if (currentProj === 'globe' && !isFrontHemisphere(stop.lat, stop.lng)) {
          popupEl.style.display = 'none';
          continue;
        }
        const pt = map.project([stop.lng, stop.lat]);
        if (pt.x < -120 || pt.x > stageW + 120 || pt.y < -60 || pt.y > stageH + 180) {
          popupEl.style.display = 'none';
          continue;
        }
        popupEl.style.display = 'block';
        popupEl.style.opacity = String(anim.opacity);
        const yOff = pt.y - 8 + (anim.offsetY || 0);
        const sizeScale = Math.max(0.5, Math.min(2.5, Number(anim.sizeScale || stop.popupScale || 1)));
        popupEl.style.maxWidth = `${Math.round(528 * sizeScale)}px`;
        popupEl.style.maxHeight = `${Math.round(372 * sizeScale)}px`;
        popupEl.style.filter = 'drop-shadow(0 6px 14px rgba(2, 6, 23, 0.72))';
        popupEl.style.transform = `translate3d(${pt.x.toFixed(2)}px, ${yOff.toFixed(2)}px, 0) translate(-50%, -100%) scale(${(anim.scale || 1).toFixed(3)})`;
      }

      lastCamPos = { lat: state.camera.center.lat, lng: state.camera.center.lng, range: state.camera.range };

      const start = performance.now();
      while ((!settled || !map.areTilesLoaded()) && performance.now() - start < 1400) {
        await new Promise((r) => setTimeout(r, 25));
      }
      await waitRaf();
    }

    return { init, renderFrame };
  }

  /**
   * Tier 3: High-DPI Canvas2D Offline Globe + Shaded-Relief Terrain Renderer.
   */
  function createOfflineCanvasAdapter(container, route, config) {
    const canvas = document.createElement('canvas');
    canvas.className = 'offline-map-canvas';
    const ctx = canvas.getContext('2d');
    container.innerHTML = '';
    container.appendChild(canvas);

    function resize() {
      const w = route.viewportWidth || 1920;
      const h = route.viewportHeight || 1080;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
        canvas.width = w * dpr;
        canvas.height = h * dpr;
        canvas.style.width = '100%';
        canvas.style.height = '100%';
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      return { w, h };
    }

    function projectOrtho(lat, lng, centerLat, centerLng, radiusPx, cx, cy) {
      const phi = lat * DEG;
      const lam = lng * DEG;
      const phi0 = centerLat * DEG;
      const lam0 = centerLng * DEG;
      const dLam = lam - lam0;
      const cosPhi = Math.cos(phi);
      const sinPhi = Math.sin(phi);
      const cosPhi0 = Math.cos(phi0);
      const sinPhi0 = Math.sin(phi0);
      const cosC = sinPhi0 * sinPhi + cosPhi0 * cosPhi * Math.cos(dLam);
      const x = cx + radiusPx * cosPhi * Math.sin(dLam);
      const y = cy - radiusPx * (cosPhi0 * sinPhi - sinPhi0 * cosPhi * Math.cos(dLam));
      return { x, y, visible: cosC >= -0.05, cosC };
    }

    function drawStarfield(w, h) {
      const bg = ctx.createRadialGradient(w * 0.5, h * 0.48, 40, w * 0.5, h * 0.5, Math.max(w, h) * 0.8);
      bg.addColorStop(0, '#0B1B36');
      bg.addColorStop(0.55, '#071021');
      bg.addColorStop(1, '#030711');
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, w, h);

      ctx.fillStyle = 'rgba(226, 232, 240, 0.55)';
      for (let i = 0; i < 95; i += 1) {
        const sx = ((i * 7919) % 1000) / 1000 * w;
        const sy = ((i * 6271) % 1000) / 1000 * h;
        const r = i % 3 === 0 ? 1.4 : 0.8;
        ctx.beginPath();
        ctx.arc(sx, sy, r, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    function drawStopPin(x, y, stop, state, isLight) {
      const isHubActive = state.activeStopId === stop.id && state.hubPulse > 0;
      if (isHubActive) {
        const pulseR = 10 + state.hubPulse * 18;
        ctx.strokeStyle = `rgba(56, 189, 248, ${(0.85 * (1 - state.hubPulse * 0.4)).toFixed(2)})`;
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.arc(x, y, pulseR, 0, Math.PI * 2);
        ctx.stroke();
      }

      ctx.fillStyle = '#FFFFFF';
      ctx.beginPath();
      ctx.arc(x, y, isHubActive ? 7.5 : 6, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = '#0F172A';
      ctx.lineWidth = 2.2;
      ctx.stroke();

      const badge = logoBadge(stop);
      if (badge) {
        const flip = stopLabelSide(stop, route.legs) === 'below';
        ctx.save();
        ctx.globalAlpha = state.stopOpacities && state.stopOpacities[stop.id] !== undefined ? state.stopOpacities[stop.id] : 1;
        ctx.translate(x - badge.w / 2, flip ? y + 8 : y - badge.h - 8);
        drawBadge(ctx, stop, badge, logoImages.get(stop.id).img, flip);
        ctx.restore();
      }

      const label = formatPinLabel(stop, route.bilingual);
      if (!label) return;
      ctx.font = '600 15px -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans", sans-serif';
      const tw = ctx.measureText(label).width;
      ctx.fillStyle = isLight ? 'rgba(255, 255, 255, 0.62)' : 'rgba(9, 15, 29, 0.58)';
      ctx.beginPath();
      ctx.roundRect(x + 11, y - 14, tw + 16, 28, 7);
      ctx.fill();
      ctx.fillStyle = isLight ? '#0F172A' : '#F8FAFC';
      ctx.fillText(label, x + 19, y + 5);
    }

    // Names are the only text on a map without the route panel, so they are larger there.
    const PIN_FONT = `700 ${route.hud === false ? 30 : 22}px -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans", sans-serif`;
    const pinPath = new Path2D(PIN_PATH);
    let pinSides = null;
    let logoImages = new Map();

    function pinLabelSize(stop) {
      ctx.font = PIN_FONT;
      return [ctx.measureText(formatPinLabel(stop, route.bilingual)).width + 40, route.hud === false ? 50 : 38];
    }

    /** Draw the pins that have dropped, then their names, so that no pin covers a name. */
    function drawScenePins(w, h, state, project, isLight) {
      if (!pinSides) {
        // This drawing has no perspective; the shared projection is near enough to choose sides.
        pinSides = finalPinSides(route, (stop, last) => projectLatLngToScreen(stop, last.camera, w, h), pinLabelSize, w, h);
      }
      const shown = route.stops
        .map((stop) => ({ stop, at: project(stop), pop: (state.pinPops || {})[stop.id] }))
        .filter((pin) => pin.pop && pin.at && pin.at.visible !== false)
        .sort((a, b) => a.at.y - b.at.y);
      for (const { stop, at, pop } of shown) {
        ctx.save();
        ctx.globalAlpha = pop.opacity * 0.35;
        ctx.fillStyle = '#020617';
        ctx.beginPath();
        ctx.ellipse(at.x, at.y + 2, 17 * pop.scale, 6 * pop.scale, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.globalAlpha = pop.opacity;
        ctx.translate(at.x, at.y - pop.offsetY * 3);
        ctx.scale(pop.scale, pop.scale);
        const badge = logoBadge(stop);
        if (badge) {
          ctx.translate(-badge.w / 2, -badge.h);
          drawBadge(ctx, stop, badge, logoImages.get(stop.id).img, false);
          ctx.restore();
          continue;
        }
        ctx.translate(-PIN_W / 2, -PIN_H);
        ctx.fillStyle = stop.color || PIN_COLOR;
        ctx.fill(pinPath);
        ctx.strokeStyle = '#FFFFFF';
        ctx.lineWidth = 3.5;
        ctx.lineJoin = 'round';
        ctx.stroke(pinPath);
        ctx.fillStyle = '#FFFFFF';
        ctx.beginPath();
        ctx.arc(30, 30, 11, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
      for (const { stop, at } of shown) {
        const label = formatPinLabel(stop, route.bilingual);
        const opacity = state.stopOpacities[stop.id] || 0;
        if (!label || opacity < 0.02) continue;
        const [bw, bh] = pinLabelSize(stop);
        const spot = pinSpot(pinSides.get(stop.id), at.x, at.y, bw, bh, markerOf(stop));
        const x = Math.max(16, Math.min(w - bw - 16, spot.x));
        const y = Math.max(16, Math.min(h - bh - 16, spot.y));
        ctx.save();
        ctx.globalAlpha = opacity;
        ctx.fillStyle = isLight ? 'rgba(255, 255, 255, 0.9)' : 'rgba(9, 15, 29, 0.82)';
        ctx.beginPath();
        ctx.roundRect(x, y, bw, bh, bh / 2);
        ctx.fill();
        ctx.fillStyle = isLight ? '#0F172A' : '#F8FAFC';
        ctx.textBaseline = 'middle';
        ctx.fillText(label, x + 20, y + bh / 2 + 1);
        ctx.restore();
      }
    }

    function renderGlobe(w, h, state) {
      drawStarfield(w, h);
      const cx = w * 0.5;
      const cy = h * 0.52;
      const minDim = Math.min(w, h);
      const zoomBoost = Math.max(0.72, Math.min(2.6, 5200000 / Math.max(600000, state.camera.range)));
      const radius = route.pins ? (6371008.8 * h) / viewHeightM(state.camera.range) : minDim * 0.37 * zoomBoost;
      const cLat = state.camera.center.lat;
      const cLng = state.camera.center.lng;

      const glow = ctx.createRadialGradient(cx, cy, radius * 0.9, cx, cy, radius * 1.18);
      glow.addColorStop(0, 'rgba(56, 189, 248, 0.32)');
      glow.addColorStop(1, 'rgba(56, 189, 248, 0)');
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(cx, cy, radius * 1.18, 0, Math.PI * 2);
      ctx.fill();

      ctx.save();
      ctx.beginPath();
      ctx.arc(cx, cy, radius, 0, Math.PI * 2);
      ctx.clip();

      const ocean = ctx.createRadialGradient(cx - radius * 0.28, cy - radius * 0.28, radius * 0.08, cx, cy, radius);
      ocean.addColorStop(0, '#1B4978');
      ocean.addColorStop(0.65, '#0F2B4D');
      ocean.addColorStop(1, '#07172E');
      ctx.fillStyle = ocean;
      ctx.fillRect(cx - radius, cy - radius, radius * 2, radius * 2);

      ctx.strokeStyle = 'rgba(148, 163, 184, 0.14)';
      ctx.lineWidth = 1;
      for (let lat = -60; lat <= 60; lat += 30) {
        ctx.beginPath();
        let started = false;
        for (let lng = -180; lng <= 180; lng += 5) {
          const p = projectOrtho(lat, lng, cLat, cLng, radius, cx, cy);
          if (p.visible) {
            if (!started) { ctx.moveTo(p.x, p.y); started = true; }
            else ctx.lineTo(p.x, p.y);
          } else started = false;
        }
        ctx.stroke();
      }
      for (let lng = -180; lng < 180; lng += 30) {
        ctx.beginPath();
        let started = false;
        for (let lat = -85; lat <= 85; lat += 5) {
          const p = projectOrtho(lat, lng, cLat, cLng, radius, cx, cy);
          if (p.visible) {
            if (!started) { ctx.moveTo(p.x, p.y); started = true; }
            else ctx.lineTo(p.x, p.y);
          } else started = false;
        }
        ctx.stroke();
      }

      const isSat = config.mapStyle === 'satellite';
      ctx.fillStyle = isSat ? '#284B37' : '#264438';
      ctx.strokeStyle = isSat ? '#4B7F5C' : '#3E6B55';
      ctx.lineWidth = 1.4;
      for (const poly of LANDMASSES) {
        ctx.beginPath();
        let started = false;
        for (const [lng, lat] of poly) {
          const p = projectOrtho(lat, lng, cLat, cLng, radius, cx, cy);
          if (!started) { ctx.moveTo(p.x, p.y); started = true; }
          else ctx.lineTo(p.x, p.y);
        }
        ctx.closePath();
        ctx.fill();
        ctx.stroke();
      }
      ctx.restore();

      ctx.strokeStyle = 'rgba(125, 211, 252, 0.45)';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(cx, cy, radius, 0, Math.PI * 2);
      ctx.stroke();

      const hideOffTerrain =
        Boolean(state.hideVehicle) || (state.phase === 'outro' && state.hideVehicle !== false);
      for (let i = 0; i < route.legs.length; i += 1) {
        const leg = route.legs[i];
        const isCompleted = state.phase === 'outro' || i < state.legIndex;
        let slice = [];
        if (isCompleted) slice = leg.points;
        else if (
          i === state.legIndex &&
          state.legProgress > 1e-4 &&
          !(hideOffTerrain && state.legProgress <= 0.005)
        ) {
          const idx = Math.floor(state.legProgress * (leg.points.length - 1));
          slice = leg.points.slice(0, idx + 1);
        }
        if (slice.length < 2) continue;

        if (leg.mode === 'plane') {
          ctx.strokeStyle = isCompleted ? 'rgba(2, 6, 23, 0.25)' : 'rgba(2, 6, 23, 0.5)';
          ctx.lineWidth = 3.5;
          ctx.beginPath();
          let started = false;
          for (const pt of slice) {
            const p = projectOrtho(pt.lat, pt.lng, cLat, cLng, radius, cx, cy);
            if (p.visible) {
              if (!started) { ctx.moveTo(p.x, p.y); started = true; }
              else ctx.lineTo(p.x, p.y);
            } else started = false;
          }
          ctx.stroke();
        }

        ctx.strokeStyle = isCompleted ? hexToRgba(leg.color, 0.48) : leg.color;
        ctx.lineWidth = isCompleted ? 3.5 : 4.8;
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';
        ctx.beginPath();
        let started = false;
        for (const pt of slice) {
          const altScale = 1 + (pt.altitude || 0) / 3600000;
          const p = projectOrtho(pt.lat, pt.lng, cLat, cLng, radius * altScale, cx, cy);
          if (p.visible) {
            if (!started) { ctx.moveTo(p.x, p.y); started = true; }
            else ctx.lineTo(p.x, p.y);
          } else started = false;
        }
        ctx.stroke();
      }

      if (route.pins) {
        drawScenePins(w, h, state, (stop) => projectOrtho(stop.lat, stop.lng, cLat, cLng, radius, cx, cy), false);
        return;
      }

      for (const stop of route.stops) {
        const p = projectOrtho(stop.lat, stop.lng, cLat, cLng, radius, cx, cy);
        if (!p.visible) continue;
        drawStopPin(p.x, p.y, stop, state, false);
      }

      if (state.phase !== 'outro') {
        const v = state.vehicle;
        const activeLeg = route.legs[state.legIndex];
        const vAltScale = 1 + (v.altitude || 0) / 3600000;
        const vp = projectOrtho(v.lat, v.lng, cLat, cLng, radius * vAltScale, cx, cy);
        if (vp.visible && window.TravelMapVehicles) {
          const img = window.TravelMapVehicles.getVehicleImage(activeLeg.mode, activeLeg.color);
          ctx.save();
          ctx.translate(vp.x, vp.y);
          ctx.rotate((v.heading || 0) * DEG);
          if (img.complete) ctx.drawImage(img, -24, -24, 48, 48);
          ctx.restore();
        }
      }
    }

    function renderTerrain(w, h, state) {
      const isClassic = config.mapStyle === 'classic-terrain';
      const isSat = config.mapStyle === 'satellite';
      const cx = w * 0.5;
      const cy = h * 0.52;

      const cLat = state.camera.center.lat;
      const cLng = state.camera.center.lng;
      const degHigh = (rangeM) => viewHeightM(rangeM) / 111320;
      const spanDeg = route.pins ? degHigh(state.camera.range) : Math.max(0.35, Math.min(22, state.camera.range / 52000));
      const pxPerDeg = (route.pins ? h : Math.min(w, h)) / spanDeg;
      const cosLat = Math.max(0.2, Math.cos(cLat * DEG));
      const headingRad = isClassic ? 0 : -(state.camera.heading * 0.25) * DEG;

      function projectLocal(lat, lng) {
        let dLng = lng - cLng;
        while (dLng > 180) dLng -= 360;
        while (dLng < -180) dLng += 360;
        const dx = dLng * cosLat * pxPerDeg;
        const dy = -(lat - cLat) * pxPerDeg;
        const rx = dx * Math.cos(headingRad) - dy * Math.sin(headingRad);
        const ry = dx * Math.sin(headingRad) + dy * Math.cos(headingRad);
        const tiltFactor = isClassic ? 1 : 0.84;
        return { x: cx + rx, y: cy + ry * tiltFactor };
      }

      ctx.fillStyle = isClassic ? '#A9C9E8' : isSat ? '#0F2537' : '#132A40';
      ctx.fillRect(0, 0, w, h);

      ctx.fillStyle = isClassic ? '#DDE8CF' : isSat ? '#264734' : '#1E3A2F';
      ctx.strokeStyle = isClassic ? '#9AB08A' : '#3A6B52';
      ctx.lineWidth = 2;
      for (const poly of LANDMASSES) {
        ctx.beginPath();
        poly.forEach(([lng, lat], idx) => {
          const p = projectLocal(lat, lng);
          if (idx === 0) ctx.moveTo(p.x, p.y);
          else ctx.lineTo(p.x, p.y);
        });
        ctx.closePath();
        ctx.fill();
        ctx.stroke();
      }

      // In a pin scene the relief is sized for the last view and stays put while the camera comes closer.
      const stepDeg = route.pins ? degHigh(route.pins.rangeM) / 8 : spanDeg > 4 ? 0.8 : 0.2;
      const latStart = Math.floor((cLat - spanDeg) / stepDeg) * stepDeg;
      const latEnd = cLat + spanDeg;
      const lngStart = Math.floor((cLng - spanDeg * 1.4) / stepDeg) * stepDeg;
      const lngEnd = cLng + spanDeg * 1.4;

      ctx.strokeStyle = isClassic ? 'rgba(116, 138, 102, 0.25)' : 'rgba(110, 231, 183, 0.12)';
      ctx.lineWidth = 1.2;
      for (let la = latStart; la <= latEnd; la += stepDeg) {
        for (let lo = lngStart; lo <= lngEnd; lo += stepDeg) {
          const hash = Math.abs(Math.sin(la * 12.9898 + lo * 78.233) * 43758.5453) % 1;
          if (hash < 0.68) continue;
          const p = projectLocal(la, lo);
          const r = (0.12 + hash * 0.25) * stepDeg * pxPerDeg;
          ctx.beginPath();
          ctx.ellipse(p.x, p.y, r * 1.35, r * 0.85, hash * Math.PI, 0, Math.PI * 2);
          ctx.stroke();
        }
      }

      const hideOffTerrain =
        Boolean(state.hideVehicle) || (state.phase === 'outro' && state.hideVehicle !== false);
      for (let i = 0; i < route.legs.length; i += 1) {
        const leg = route.legs[i];
        const isCompleted = state.phase === 'outro' || i < state.legIndex;
        let slice = [];
        if (isCompleted) slice = leg.points;
        else if (
          i === state.legIndex &&
          state.legProgress > 1e-4 &&
          !(hideOffTerrain && state.legProgress <= 0.005)
        ) {
          const idx = Math.floor(state.legProgress * (leg.points.length - 1));
          slice = leg.points.slice(0, idx + 1);
        }
        if (slice.length < 2) continue;

        ctx.strokeStyle = isCompleted ? 'rgba(15, 23, 42, 0.35)' : 'rgba(15, 23, 42, 0.72)';
        ctx.lineWidth = isCompleted ? 8 : 10;
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';
        ctx.beginPath();
        slice.forEach((pt, idx) => {
          const p = projectLocal(pt.lat, pt.lng);
          if (idx === 0) ctx.moveTo(p.x, p.y);
          else ctx.lineTo(p.x, p.y);
        });
        ctx.stroke();

        ctx.strokeStyle = isCompleted ? hexToRgba(leg.color, 0.48) : leg.color;
        ctx.lineWidth = isCompleted ? 4.2 : 5.5;
        ctx.beginPath();
        slice.forEach((pt, idx) => {
          const p = projectLocal(pt.lat, pt.lng);
          if (idx === 0) ctx.moveTo(p.x, p.y);
          else ctx.lineTo(p.x, p.y);
        });
        ctx.stroke();
      }

      if (route.pins) {
        drawScenePins(w, h, state, (stop) => projectLocal(stop.lat, stop.lng), isClassic);
        return;
      }

      for (const stop of route.stops) {
        const p = projectLocal(stop.lat, stop.lng);
        if (p.x < -120 || p.x > w + 120 || p.y < -120 || p.y > h + 120) continue;
        drawStopPin(p.x, p.y, stop, state, isClassic);
      }

      if (state.phase !== 'outro') {
        const v = state.vehicle;
        const activeLeg = route.legs[state.legIndex];
        const vp = projectLocal(v.lat, v.lng);
        if (window.TravelMapVehicles) {
          const img = window.TravelMapVehicles.getVehicleImage(activeLeg.mode, activeLeg.color);
          ctx.save();
          ctx.translate(vp.x, vp.y);
          const rotDeg = (v.heading || 0) - (isClassic ? 0 : state.camera.heading * 0.25);
          ctx.rotate(rotDeg * DEG);
          if (img.complete) ctx.drawImage(img, -26, -26, 52, 52);
          ctx.restore();
        }
      }
    }

    async function init() {
      logoImages = await loadLogoImages(route.stops);
      resize();
    }

    async function renderFrame(state) {
      const { w, h } = resize();
      if (state.view === 'globe') {
        renderGlobe(w, h, state);
      } else {
        renderTerrain(w, h, state);
      }
      await waitRaf();
    }

    return { init, renderFrame };
  }

  function loadLocalScript(src) {
    return new Promise((resolve, reject) => {
      const tag = document.createElement('script');
      tag.src = src;
      tag.onload = () => resolve();
      tag.onerror = () => reject(new Error(`Could not load ${src}`));
      document.head.appendChild(tag);
    });
  }

  window.TravelMapEngine = {
    stopLabelSide,
    trainTrack,
    placeTrain,
    choosePinSides,
    logoBadge,
    logoMarkerImage,
    async create(stageEl, route, overrides = {}) {
      let config = {
        hasApiKey: false,
        offline: true,
        mapStyle: route.mapStyle || '3d-terrain',
        hudTheme: route.hudTheme || 'cinematic-dark',
        hud: route.hud !== false,
        language: route.language || 'en',
        region: route.region || '',
        apiVersion: 'beta',
      };
      try {
        const res = await fetch('/_travelmap/runtime-config.json', { cache: 'no-store' });
        if (res.ok) config = await res.json();
      } catch {
        // Use defaults
      }

      if (overrides.offline) config.offline = true;
      if (overrides.style) config.mapStyle = overrides.style;
      if (overrides.engine) config.engine = String(overrides.engine).toLowerCase();

      const requestedEngine = String(config.engine || 'auto').toLowerCase();
      if (requestedEngine === 'offline') config.offline = true;
      if (requestedEngine === 'google' && (!config.hasApiKey || !config.apiKey)) {
        throw new Error('Engine "google" requested, but GOOGLE_MAPS_API_KEY is not configured.');
      }

      const globeLayer = stageEl.querySelector('.map-layer-globe');
      const terrainLayer = stageEl.querySelector('.map-layer-terrain');

      // The cartoon map is a style of its own and never contacts a map service.
      if (String(config.mapStyle).toLowerCase() === 'cartoon') {
        if (requestedEngine === 'google' || requestedEngine === 'maplibre') {
          throw new Error(`Map style "cartoon" is drawn on this computer and cannot use engine "${requestedEngine}".`);
        }
        config.offline = true;
        for (const name of ['cartoon-theme', 'cartoon-vehicles', 'cartoon-scenery', 'cartoon-geo', 'cartoon-weather', 'cartoon-styles', 'cartoon']) {
          await loadLocalScript(`/_travelmap/${name}.js`);
        }
        const cartoon = window.TravelMapCartoon.create(globeLayer, route, { landmasses: LANDMASSES });
        await cartoon.init();
        terrainLayer.style.opacity = '0';
        globeLayer.style.opacity = '1';
        return { engineName: 'offline-cartoon', config, renderFrame: (state) => cartoon.renderFrame(state) };
      }

      // Tier 1: Google Maps (Map3DElement + optional Classic 2D Terrain)
      if (requestedEngine !== 'maplibre' && !config.offline && config.hasApiKey && config.apiKey) {
        try {
          await loadGoogleMapsScript(config);
          const hasTerrainLeg = route.legs.some((l) => l.view === 'terrain');
          if (config.mapStyle === 'classic-terrain' && hasTerrainLeg) {
            const g3d = createGoogle3DAdapter(globeLayer, route, config);
            const g2d = createGoogleClassicTerrainAdapter(terrainLayer, route);
            await g3d.init();
            await g2d.init();
            return {
              engineName: 'google-hybrid-classic-terrain',
              config,
              async renderFrame(state) {
                const useClassic = state.view === 'terrain';
                terrainLayer.style.opacity = useClassic ? '1' : '0';
                globeLayer.style.opacity = useClassic ? '0' : '1';
                if (useClassic) await g2d.renderFrame(state);
                else await g3d.renderFrame(state);
              },
            };
          }

          const g3d = createGoogle3DAdapter(globeLayer, route, config);
          await g3d.init();
          terrainLayer.style.opacity = '0';
          globeLayer.style.opacity = '1';
          return {
            engineName: 'google-3d',
            config,
            async renderFrame(state) {
              await g3d.renderFrame(state);
            },
          };
        } catch (err) {
          console.warn('[TravelMap] Google Maps failed, trying MapLibre:', err.message);
        }
      }

      // Tier 2: MapLibre GL v5 (OpenFreeMap + AWS Terrarium 3D DEM) when online without Google key or explicitly requested
      if (!config.offline && requestedEngine !== 'offline') {
        try {
          const ml = createMapLibre3DAdapter(globeLayer, route, config);
          await ml.init();
          terrainLayer.style.opacity = '0';
          globeLayer.style.opacity = '1';
          return {
            engineName: 'maplibre-3d',
            config,
            async renderFrame(state) {
              await ml.renderFrame(state);
            },
          };
        } catch (err) {
          console.warn('[TravelMap] MapLibre failed, falling back to offline canvas:', err.message);
        }
      }

      // Tier 3: Offline Canvas2D Globe + Shaded-Relief Terrain
      const offlineAdapter = createOfflineCanvasAdapter(globeLayer, route, config);
      await offlineAdapter.init();
      terrainLayer.style.opacity = '0';
      globeLayer.style.opacity = '1';
      return {
        engineName: 'offline-fallback',
        config,
        async renderFrame(state) {
          await offlineAdapter.renderFrame(state);
        },
      };
    },
  };
})();
