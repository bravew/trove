/* TravelMap Deterministic Virtual Clock & Establish -> Chase -> Hub Pause -> Full-Route Pull-Back Evaluator */
(function () {
  const DEG_TO_RAD = Math.PI / 180;
  const RAD_TO_DEG = 180 / Math.PI;

  function clamp(v, min, max) {
    return Math.max(min, Math.min(max, v));
  }

  function easeInOutCubic(t) {
    const x = clamp(t, 0, 1);
    return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2;
  }

  function easeOutCubic(t) {
    const x = clamp(t, 0, 1);
    return 1 - Math.pow(1 - x, 3);
  }

  function easeInCubic(t) {
    const x = clamp(t, 0, 1);
    return x * x * x;
  }

  function springValue(tSec, omega = 10.2, zeta = 0.78) {
    const t = Math.max(0, tSec);
    if (t <= 0) return 0;
    const wd = omega * Math.sqrt(Math.max(0.0001, 1 - zeta * zeta));
    const env = Math.exp(-zeta * omega * t);
    return 1 - env * (Math.cos(wd * t) + (zeta / Math.sqrt(1 - zeta * zeta)) * Math.sin(wd * t));
  }

  function computeNaturalPopIn(elapsedSec, durationSec = 0.55) {
    const t = clamp(elapsedSec, 0, durationSec);
    const s = t >= durationSec - 1e-4 ? 1 : springValue(t, 10.2, 0.78);
    return {
      scale: Number(lerp(0.14, 1.0, s).toFixed(4)),
      opacity: Number(clamp(easeOutCubic(t / 0.18), 0, 1).toFixed(4)),
      offsetY: Number(((1 - s) * 10).toFixed(2)),
    };
  }

  function computeNaturalDissolveOut(elapsedSec, durationSec = 0.55) {
    const k = easeInOutCubic(clamp(elapsedSec / Math.max(0.001, durationSec), 0, 1));
    return {
      scale: Number(lerp(1.0, 0.86, k).toFixed(4)),
      opacity: Number(clamp(1 - k, 0, 1).toFixed(4)),
      offsetY: Number((k * 8).toFixed(2)),
    };
  }

  const POP_IN_SEC = 0.55;
  const PAUSE_SEC = 1.0;
  const DISSOLVE_SEC = 0.55;
  const STEADY_POPUP = { scale: 1, opacity: 1, offsetY: 0 };

  /**
   * C2-continuous smooth cruise easing: 15% ease-in, 70% steady constant cruise, 15% ease-out.
   */
  function smoothTravelEase(t) {
    const x = clamp(t, 0, 1);
    const r = 0.15;
    const vMax = 1 / (1 - r);
    if (x < r) {
      const s = x / r;
      return vMax * r * (s * s * s - 0.5 * s * s * s * s);
    }
    if (x <= 1 - r) {
      return vMax * (x - 0.5 * r);
    }
    const s = (1 - x) / r;
    return 1 - vMax * r * (s * s * s - 0.5 * s * s * s * s);
  }

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  function unwrapPairLng(aLng, bLng) {
    let b = bLng;
    while (b - aLng > 180) b -= 360;
    while (b - aLng < -180) b += 360;
    return b;
  }

  function bearingDeg(a, b) {
    const lat1 = a.lat * DEG_TO_RAD;
    const lat2 = b.lat * DEG_TO_RAD;
    const dLng = (b.lng - a.lng) * DEG_TO_RAD;
    const y = Math.sin(dLng) * Math.cos(lat2);
    const x = Math.cos(lat1) * Math.sin(lat2) - Math.sin(lat1) * Math.cos(lat2) * Math.cos(dLng);
    return (Math.atan2(y, x) * RAD_TO_DEG + 360) % 360;
  }

  function formatStopName(name, localName, bilingual) {
    if (bilingual && localName && localName !== name) {
      return `${name} · ${localName}`;
    }
    return name || localName || '';
  }

  function sampleRawPoint(leg, u) {
    const pts = leg.points;
    if (!pts || pts.length === 0) return { lat: 0, lng: 0, altitude: 0, distanceKm: 0 };
    if (pts.length === 1) return { ...pts[0] };

    const scaled = clamp(u, 0, 1) * (pts.length - 1);
    const idx = Math.min(pts.length - 2, Math.floor(scaled));
    const frac = scaled - idx;
    const a = pts[idx];
    const b = pts[idx + 1];
    const bLng = unwrapPairLng(a.lng, b.lng);

    const lat = lerp(a.lat, b.lat, frac);
    let lng = lerp(a.lng, bLng, frac);
    lng = ((lng + 180) % 360 + 360) % 360 - 180;
    const altitude = lerp(a.altitude || 0, b.altitude || 0, frac);
    const distanceKm = lerp(a.distanceKm || 0, b.distanceKm || leg.distanceKm, frac);
    return { lat, lng, altitude, distanceKm };
  }

  function sampleGaussianPathPoint(leg, u, offsets, weights) {
    const centerPt = sampleRawPoint(leg, u);
    let sumLat = 0;
    let sumLng = 0;
    for (let i = 0; i < offsets.length; i += 1) {
      const uc = clamp(u + offsets[i], 0, 1);
      const sp = sampleRawPoint(leg, uc);
      const uLng = unwrapPairLng(centerPt.lng, sp.lng);
      sumLat += sp.lat * weights[i];
      sumLng += uLng * weights[i];
    }
    return {
      lat: sumLat,
      lng: ((sumLng + 180) % 360 + 360) % 360 - 180,
    };
  }

  function sampleOverviewCameraCenter(leg, u, pt, chaseRangeM) {
    const pts = leg.points || [];
    if (pts.length < 2) return { lat: pt.lat, lng: pt.lng };
    const startPt = pts[0];
    const endPt = pts[pts.length - 1];
    const endLngU = unwrapPairLng(startPt.lng, endPt.lng);
    const chordLat = lerp(startPt.lat, endPt.lat, u);
    const chordLng = ((lerp(startPt.lng, endLngU, u) + 180) % 360 + 360) % 360 - 180;

    const gOffsets = [-0.25, -0.20, -0.15, -0.10, -0.05, 0, 0.05, 0.10, 0.15, 0.20, 0.25];
    const gWeights = [0.03, 0.05, 0.08, 0.11, 0.14, 0.18, 0.14, 0.11, 0.08, 0.05, 0.03];
    const gauss = sampleGaussianPathPoint(leg, u, gOffsets, gWeights);
    const gaussLngU = unwrapPairLng(chordLng, gauss.lng);

    const targetLat = 0.5 * chordLat + 0.5 * gauss.lat;
    const targetLng = ((lerp(chordLng, gaussLngU, 0.5) + 180) % 360 + 360) % 360 - 180;

    const env = Math.pow(Math.sin(Math.PI * u), 0.75);
    const targetLngUnwrapped = unwrapPairLng(pt.lng, targetLng);
    let camLat = lerp(pt.lat, targetLat, env);
    let camLngU = lerp(pt.lng, targetLngUnwrapped, env);

    const metersPerLat = 111320;
    const cosLat = Math.max(0.2, Math.cos(pt.lat * DEG_TO_RAD));
    const metersPerLng = metersPerLat * cosLat;
    const dNorthM = (camLat - pt.lat) * metersPerLat;
    const dEastM = (camLngU - pt.lng) * metersPerLng;
    const maxNorthM = chaseRangeM * 0.11;
    const maxEastM = chaseRangeM * 0.18;
    const norm = Math.hypot(dEastM / maxEastM, dNorthM / maxNorthM);
    if (norm > 1) {
      camLat = pt.lat + (dNorthM / norm) / metersPerLat;
      camLngU = pt.lng + (dEastM / norm) / metersPerLng;
    }

    return {
      lat: camLat,
      lng: ((camLngU + 180) % 360 + 360) % 360 - 180,
    };
  }

  function samplePointAtDistanceKm(leg, targetDistKm) {
    const pts = leg.points || [];
    if (pts.length === 0) return { lat: 0, lng: 0, altitude: 0, distanceKm: 0 };
    if (pts.length === 1) return { ...pts[0] };

    const totalKm = Math.max(0.001, Number(pts[pts.length - 1].distanceKm || leg.distanceKm || 1));

    if (targetDistKm <= 0) {
      const p0 = pts[0];
      const p1 = pts[Math.min(pts.length - 1, 2)];
      const segD = Math.max(0.01, p1.distanceKm || totalKm * 0.02);
      const fracBack = targetDistKm / segD;
      const lng1U = unwrapPairLng(p0.lng, p1.lng);
      let lng = p0.lng + (lng1U - p0.lng) * fracBack;
      lng = ((lng + 180) % 360 + 360) % 360 - 180;
      return {
        lat: p0.lat + (p1.lat - p0.lat) * fracBack,
        lng,
        altitude: 0,
        distanceKm: targetDistKm,
      };
    }

    if (targetDistKm >= totalKm) {
      const last = pts.length - 1;
      const p0 = pts[Math.max(0, last - 2)];
      const p1 = pts[last];
      const segD = Math.max(0.01, totalKm - (p0.distanceKm || 0));
      const fracFwd = (targetDistKm - totalKm) / segD;
      const lng1U = unwrapPairLng(p0.lng, p1.lng);
      let lng = p1.lng + (lng1U - p0.lng) * fracFwd;
      lng = ((lng + 180) % 360 + 360) % 360 - 180;
      return {
        lat: p1.lat + (p1.lat - p0.lat) * fracFwd,
        lng,
        altitude: 0,
        distanceKm: targetDistKm,
      };
    }

    let lo = 0;
    let hi = pts.length - 1;
    while (lo + 1 < hi) {
      const mid = (lo + hi) >> 1;
      if ((pts[mid].distanceKm || 0) <= targetDistKm) lo = mid;
      else hi = mid;
    }
    const a = pts[lo];
    const b = pts[hi];
    const da = a.distanceKm || 0;
    const db = b.distanceKm || totalKm;
    const frac = db > da ? clamp((targetDistKm - da) / (db - da), 0, 1) : 0;
    const bLng = unwrapPairLng(a.lng, b.lng);
    let lng = lerp(a.lng, bLng, frac);
    lng = ((lng + 180) % 360 + 360) % 360 - 180;
    return {
      lat: lerp(a.lat, b.lat, frac),
      lng,
      altitude: lerp(a.altitude || 0, b.altitude || 0, frac),
      distanceKm: targetDistKm,
    };
  }

  function buildArticulatedTrainCars(leg, u, camRange, stageH = 1080) {
    const totalKm = Math.max(0.001, Number(leg.distanceKm || (leg.points[leg.points.length - 1] && leg.points[leg.points.length - 1].distanceKm) || 1));
    const pxPerMeter = (stageH / 2) / (Math.max(1000, camRange) * Math.tan(17.5 * DEG_TO_RAD));
    const pxPerWorldUnit = (620 / 2) / (10.2 * Math.tan(13 * DEG_TO_RAD));
    const metersPerWorldUnit = pxPerWorldUnit / pxPerMeter;
    const carSpacingWorld = 0.6375;
    const stepKm = (carSpacingWorld * metersPerWorldUnit) / 1000;
    const bogieHalfKm = Math.max(0.45, stepKm * 0.42);

    const headDistKm = totalKm * clamp(u, 0, 1);
    const kinds = ['lead', 'mid', 'panto', 'mid', 'tail'];
    const rawCars = [];
    const sOffsets = [-0.55, -0.28, 0, 0.28, 0.55];
    const sWeights = [0.12, 0.22, 0.32, 0.22, 0.12];
    const posBlend = Math.sin(Math.PI * clamp(u, 0, 1));

    for (let k = 0; k < kinds.length; k += 1) {
      const carDistKm = headDistKm - k * stepKm;
      const basePos = samplePointAtDistanceKm(leg, carDistKm);
      let avgLat = 0;
      let avgLngU = 0;
      let sumSin = 0;
      let sumCos = 0;
      for (let j = 0; j < sOffsets.length; j += 1) {
        const dC = carDistKm + sOffsets[j] * stepKm;
        const pC = samplePointAtDistanceKm(leg, dC);
        avgLat += pC.lat * sWeights[j];
        avgLngU += unwrapPairLng(basePos.lng, pC.lng) * sWeights[j];

        const pRear = samplePointAtDistanceKm(leg, dC - bogieHalfKm);
        const pFront = samplePointAtDistanceKm(leg, dC + bogieHalfKm);
        const bRad = bearingDeg(pRear, pFront) * DEG_TO_RAD;
        sumSin += Math.sin(bRad) * sWeights[j];
        sumCos += Math.cos(bRad) * sWeights[j];
      }
      const lat = lerp(basePos.lat, avgLat, posBlend * 0.72);
      const lng = ((lerp(basePos.lng, avgLngU, posBlend * 0.72) + 180) % 360 + 360) % 360 - 180;
      const headingDeg = (Math.atan2(sumSin, sumCos) * RAD_TO_DEG + 360) % 360;
      rawCars.push({
        index: k,
        kind: kinds[k],
        lat,
        lng,
        headingDeg,
      });
    }

    const trainCenter = { lat: rawCars[2].lat, lng: rawCars[2].lng, altitude: 0 };
    const cosMid = Math.max(0.15, Math.cos(trainCenter.lat * DEG_TO_RAD));
    const mPerLat = 111320;
    const mPerLng = mPerLat * cosMid;

    const trainCars = rawCars.map((c) => {
      let dLng = c.lng - trainCenter.lng;
      while (dLng > 180) dLng -= 360;
      while (dLng < -180) dLng += 360;
      const dEastM = dLng * mPerLng;
      const dNorthM = (c.lat - trainCenter.lat) * mPerLat;
      return {
        index: c.index,
        kind: c.kind,
        lat: c.lat,
        lng: c.lng,
        headingDeg: c.headingDeg,
        xWorld: Number((dEastM / metersPerWorldUnit).toFixed(4)),
        zWorld: Number((-dNorthM / metersPerWorldUnit).toFixed(4)),
      };
    });

    // Enforce minimum inter-car world spacing so tight railway curves never pinch or overlap coaches
    const minSepWorld = carSpacingWorld * 0.96;
    for (let i = 1; i < trainCars.length; i += 1) {
      const prev = trainCars[i - 1];
      const curr = trainCars[i];
      const dx = curr.xWorld - prev.xWorld;
      const dz = curr.zWorld - prev.zWorld;
      const dist = Math.hypot(dx, dz);
      if (dist > 1e-5 && dist < minSepWorld) {
        const push = minSepWorld / dist;
        curr.xWorld = Number((prev.xWorld + dx * push).toFixed(4));
        curr.zWorld = Number((prev.zWorld + dz * push).toFixed(4));
      }
    }
    // Re-center around car 2 so canvas origin stays centered on middle car
    const midOffX = trainCars[2].xWorld;
    const midOffZ = trainCars[2].zWorld;
    if (midOffX || midOffZ) {
      for (const car of trainCars) {
        car.xWorld = Number((car.xWorld - midOffX).toFixed(4));
        car.zWorld = Number((car.zWorld - midOffZ).toFixed(4));
      }
    }

    return { trainCenter, trainCars, pxPerWorldUnit };
  }

  function sampleLegPoint(leg, u) {
    const clampedU = clamp(u, 0, 1);
    const rawPt = sampleRawPoint(leg, clampedU);
    let pt = rawPt;

    const isGround = leg.mode === 'car' || leg.mode === 'train';
    if (isGround) {
      const smoothPos = sampleGaussianPathPoint(
        leg,
        clampedU,
        [-0.008, -0.004, 0, 0.004, 0.008],
        [0.12, 0.22, 0.32, 0.22, 0.12]
      );
      const posEnv = Math.sin(Math.PI * clampedU);
      const smoothLngU = unwrapPairLng(rawPt.lng, smoothPos.lng);
      pt = {
        ...rawPt,
        lat: lerp(rawPt.lat, smoothPos.lat, posEnv),
        lng: ((lerp(rawPt.lng, smoothLngU, posEnv) + 180) % 360 + 360) % 360 - 180,
      };
    }

    const offsets = isGround
      ? [-0.064, -0.048, -0.032, -0.016, 0, 0.016, 0.032, 0.048, 0.064]
      : [-0.028, -0.014, 0, 0.014, 0.028];
    const weights = isGround
      ? [0.04, 0.08, 0.12, 0.16, 0.20, 0.16, 0.12, 0.08, 0.04]
      : [0.1, 0.22, 0.36, 0.22, 0.1];
    const tangentStep = isGround ? 0.016 : 0.01;
    let sumSin = 0;
    let sumCos = 0;
    for (let i = 0; i < offsets.length; i += 1) {
      const uc = clamp(clampedU + offsets[i], 0, 1);
      const pA = sampleRawPoint(leg, Math.max(0, uc - tangentStep));
      const pB = sampleRawPoint(leg, Math.min(1, uc + tangentStep));
      const bRad = bearingDeg(pA, pB) * DEG_TO_RAD;
      sumSin += Math.sin(bRad) * weights[i];
      sumCos += Math.cos(bRad) * weights[i];
    }
    const heading = (Math.atan2(sumSin, sumCos) * RAD_TO_DEG + 360) % 360;

    return {
      ...pt,
      heading,
      camLat: pt.lat,
      camLng: pt.lng,
      altitudeNorm: leg.mode === 'plane' ? Math.pow(Math.sin(Math.PI * clampedU), 0.75) : 0,
    };
  }

  /** The low drive camera: `route.mjs` computed its keyframes (see `scripts/lib/chase.mjs`). */
  function chaseCameraForLeg(leg, u, pt) {
    const frames = leg.chase.frames;
    const x = u * (frames.length - 1);
    const i = Math.min(frames.length - 2, Math.floor(x));
    const [lat, lng, ground, range, tilt, heading, vehicleAlt] = frames[i].map((v, k) =>
      lerp(v, frames[i + 1][k], x - i)
    );
    return {
      center: { lat, lng: ((((lng + 180) % 360) + 360) % 360) - 180, altitude: ground },
      range,
      tilt,
      heading: ((heading % 360) + 360) % 360,
      vehicle: { ...pt, pitch: 0, altitude: vehicleAlt },
    };
  }

  function cameraForLeg(leg, u) {
    const clampedU = clamp(u, 0, 1);
    const pt = sampleLegPoint(leg, clampedU);
    if (leg.chase && leg.view !== 'globe') return chaseCameraForLeg(leg, clampedU, pt);
    const bell = Math.sin(Math.PI * clampedU);

    if (leg.view === 'globe') {
      const peak = leg.cameraHints ? leg.cameraHints.peakRangeM : 3500000;
      const endpoint = leg.cameraHints ? leg.cameraHints.endpointRangeM : 450000;
      const range = Math.exp(lerp(Math.log(endpoint), Math.log(Math.max(endpoint, peak)), Math.pow(bell, 0.85)));
      const tilt = lerp(28, 16, bell);
      return {
        center: { lat: pt.camLat, lng: pt.camLng, altitude: 0 },
        range,
        tilt,
        heading: 0,
        vehicle: {
          ...pt,
          pitch: leg.mode === 'plane' ? Math.cos(Math.PI * clampedU) * 12 : 0,
        },
      };
    }

    const chase = leg.cameraHints ? leg.cameraHints.chaseRangeM : 180000;
    const endR = leg.cameraHints ? leg.cameraHints.endpointRangeM : 110000;
    const range = Math.exp(lerp(Math.log(endR), Math.log(Math.max(endR, chase)), Math.pow(bell, 0.85)));
    const camCenter = sampleOverviewCameraCenter(leg, clampedU, pt, Math.max(endR, chase));
    const tilt = lerp(42, 34, bell);
    const vehicle = { ...pt, pitch: 0 };
    if (leg.mode === 'train') {
      const consist = buildArticulatedTrainCars(leg, clampedU, range, 1080);
      vehicle.trainCenter = consist.trainCenter;
      vehicle.trainCars = consist.trainCars;
      vehicle.trainPxPerWorld = consist.pxPerWorldUnit;
    }
    return {
      center: { lat: camCenter.lat, lng: camCenter.lng, altitude: 0 },
      range,
      tilt,
      heading: 0,
      vehicle,
    };
  }

  function buildStopVisibility(legs, upToLegIdx, fadeStopId = null, fadeOpacity = 1) {
    const revealedSet = new Set();
    const stopOpacities = {};
    for (let i = 0; i <= upToLegIdx && i < legs.length; i += 1) {
      revealedSet.add(legs[i].fromId);
      revealedSet.add(legs[i].toId);
      stopOpacities[legs[i].fromId] = 1;
      stopOpacities[legs[i].toId] = 1;
    }
    if (fadeStopId && fadeOpacity > 0.02) {
      revealedSet.add(fadeStopId);
      stopOpacities[fadeStopId] = fadeOpacity;
    }
    return {
      revealedStopIds: Array.from(revealedSet),
      stopOpacities,
    };
  }

  function stopHasIcon(route, stopId) {
    const stop = (route.stops || []).find((s) => s.id === stopId);
    return Boolean(stop && (stop.icon || stop.iconUrl));
  }

  function interpolateAngleDeg(aDeg, bDeg, u) {
    const diff = ((((bDeg - aDeg) % 360) + 540) % 360) - 180;
    return ((aDeg + diff * clamp(u, 0, 1)) % 360 + 360) % 360;
  }

  function isSameModeLayoverTransition(route, seg) {
    if (!seg || seg.type !== 'transition') return false;
    const fromLeg = (route.legs || [])[seg.fromLegIndex];
    const toLeg = (route.legs || [])[seg.toLegIndex];
    return Boolean(
      fromLeg &&
      toLeg &&
      fromLeg.mode === toLeg.mode &&
      !stopHasIcon(route, fromLeg.toId)
    );
  }

  const DEFAULT_OUTRO_POPUP_DOWN_FRAC = 0.15;

  function computeScreenDownLatOffset(cam, downFrac = DEFAULT_OUTRO_POPUP_DOWN_FRAC, fovDeg = 35) {
    const frac = clamp(Number(downFrac) || 0, -0.35, 0.35);
    if (Math.abs(frac) < 1e-4) return 0;
    const range = Math.max(1000, Number(cam && cam.range) || 150000);
    const tiltRad = clamp(Number(cam && cam.tilt) || 0, 0, 75) * DEG_TO_RAD;
    const k = 2 * frac * Math.tan((fovDeg * DEG_TO_RAD) / 2);
    const denom = Math.cos(tiltRad) + k * Math.sin(tiltRad);
    if (denom <= 1e-4) return 0;
    const northShiftM = (k * range) / denom;
    const deg = (northShiftM / 6371008.8) * RAD_TO_DEG;
    const baseLat = Number(cam && cam.center && cam.center.lat) || 0;
    return clamp(baseLat + deg, -85, 85) - baseLat;
  }

  /** Part of the way from one leg's camera to another's. */
  function blendCameras(a, b, u) {
    let lng = lerp(a.center.lng, unwrapPairLng(a.center.lng, b.center.lng), u);
    lng = ((lng + 180) % 360 + 360) % 360 - 180;
    return {
      center: {
        lat: lerp(a.center.lat, b.center.lat, u),
        lng,
        altitude: lerp(a.center.altitude || 0, b.center.altitude || 0, u),
      },
      range: Math.exp(lerp(Math.log(a.range), Math.log(b.range), u)),
      tilt: lerp(a.tilt, b.tilt, u),
      heading: interpolateAngleDeg(a.heading || 0, b.heading || 0, u),
    };
  }

  /** The camera centre moved so the picture slides down by `latOffset` degrees of ground. */
  function shiftUpScreen(cam, latOffset) {
    const h = (cam.heading || 0) * DEG_TO_RAD;
    const cos = Math.max(0.15, Math.cos(cam.center.lat * DEG_TO_RAD));
    return {
      lat: cam.center.lat + latOffset * Math.cos(h),
      lng: cam.center.lng + (latOffset * Math.sin(h)) / cos,
      altitude: cam.center.altitude || 0,
    };
  }

  /** A pin scene: the camera settles over the places while their pins drop in one after another. Nothing travels. */
  function pinSceneState(route, seg, t) {
    const pins = route.pins;
    const elapsed = Math.max(0, t - seg.start);
    const u = easeInOutCubic(elapsed / Math.max(0.001, seg.duration * 0.7));
    const from = Math.min(20000000, pins.rangeM * (route.stops.length > 1 ? 1.6 : 2.4));
    const pinPops = {};
    const stopOpacities = {};
    const revealedStopIds = [];
    for (const stop of route.stops) {
      const since = elapsed - (stop.appearAt || 0);
      if (since < 0) continue;
      revealedStopIds.push(stop.id);
      pinPops[stop.id] = computeNaturalPopIn(since, POP_IN_SEC);
      stopOpacities[stop.id] = Number(clamp((since - 0.25) / 0.3, 0, 1).toFixed(4));
    }
    return {
      t,
      phase: 'pins',
      legIndex: -1,
      legProgress: 0,
      view: pins.view,
      activeStopId: null,
      cityPopups: {},
      pinPops,
      revealedStopIds,
      stopOpacities,
      labelOpacities: {},
      hiddenLabelStopIds: [],
      hubPulse: 0,
      hideVehicle: true,
      vehicleOpacity: 0,
      vehicleScale: 1,
      vehicleLiftOffset: 0,
      completedLegIndices: [],
      finishedLegIndex: null,
      finishBadgeOpacity: 0,
      outroSummaryOpacity: 0,
      outroSummaryElapsed: 0,
      camera: {
        center: { ...pins.center, altitude: 0 },
        range: Math.exp(lerp(Math.log(from), Math.log(pins.rangeM), u)),
        tilt: pins.tilt,
        heading: 0,
      },
      vehicle: { ...pins.center, altitude: 0, heading: 0 },
      traveledKm: 0,
    };
  }

  function evaluateStateAtTime(route, tRaw) {
    const t = clamp(tRaw, 0, route.duration);
    const segments = route.segments || [];
    const legs = route.legs || [];
    let seg = segments[segments.length - 1];
    for (let i = 0; i < segments.length; i += 1) {
      const s = segments[i];
      if (t <= s.end + 1e-6 || i === segments.length - 1) {
        seg = s;
        break;
      }
    }

    if (seg.type === 'pins') return pinSceneState(route, seg, t);

    // 1. Intro: Pop origin illustration if configured -> pause -> dissolve & swap to city label (vehicle stays hidden until moving stage)
    if (seg.type === 'intro') {
      const leg = legs[0];
      const elapsed = Math.max(0, t - seg.start);
      const cam = cameraForLeg(leg, 0);
      const vis = buildStopVisibility(legs, 0);
      const hasOriginIcon = stopHasIcon(route, leg.fromId);
      const cityPopups = {};
      const labelOpacities = { ...vis.stopOpacities };
      const hiddenLabelStopIds = [];
      const hideVehicle = true;

      if (hasOriginIcon) {
        if (elapsed < POP_IN_SEC) {
          const popup = computeNaturalPopIn(elapsed, POP_IN_SEC);
          cityPopups[leg.fromId] = popup;
          if (popup.opacity >= 0.35) {
            hiddenLabelStopIds.push(leg.fromId);
            labelOpacities[leg.fromId] = 0;
          }
        } else if (elapsed < POP_IN_SEC + PAUSE_SEC) {
          cityPopups[leg.fromId] = STEADY_POPUP;
          hiddenLabelStopIds.push(leg.fromId);
          labelOpacities[leg.fromId] = 0;
        } else if (elapsed < POP_IN_SEC + PAUSE_SEC + DISSOLVE_SEC) {
          const dElapsed = elapsed - (POP_IN_SEC + PAUSE_SEC);
          const popup = computeNaturalDissolveOut(dElapsed, DISSOLVE_SEC);
          if (popup.opacity > 0.02) cityPopups[leg.fromId] = popup;
          if (dElapsed < DISSOLVE_SEC * 0.5) {
            hiddenLabelStopIds.push(leg.fromId);
            labelOpacities[leg.fromId] = 0;
          } else {
            labelOpacities[leg.fromId] = clamp((dElapsed - DISSOLVE_SEC * 0.5) / (DISSOLVE_SEC * 0.5), 0, 1);
          }
        }
      }

      return {
        t,
        phase: 'intro',
        legIndex: 0,
        legProgress: 0,
        view: leg.view,
        activeStopId: leg.fromId,
        cityPopups,
        labelOpacities,
        hiddenLabelStopIds,
        hubPulse: 0,
        hideVehicle,
        vehicleOpacity: 0,
        vehicleScale: 0.54,
        vehicleLiftOffset: 0,
        completedLegIndices: [],
        finishedLegIndex: null,
        finishBadgeOpacity: 0,
        outroSummaryOpacity: 0,
        ...vis,
        camera: { ...cam },
        vehicle: cam.vehicle,
        traveledKm: 0,
      };
    }

    // 4. Outro: Pop final illustration (0.55s) -> pause (default 1.0s) -> Dissolve & pull-back overview (vehicle & distance badge already faded out cleanly)
    if (seg.type === 'outro') {
      const lastIdx = legs.length - 1;
      const leg = legs[lastIdx];
      const elapsed = Math.max(0, t - seg.start);
      const dur = Math.max(0.001, seg.duration);
      const outroPauseSec =
        Number.isFinite(Number(route.outroPauseSec)) && Number(route.outroPauseSec) >= 0
          ? Number(route.outroPauseSec)
          : PAUSE_SEC;
      const outroPopupScale =
        Number.isFinite(Number(route.outroPopupScale)) && Number(route.outroPopupScale) > 0
          ? Number(route.outroPopupScale)
          : 1;
      const pauseEnd = POP_IN_SEC + outroPauseSec;
      const dissolveEnd = pauseEnd + DISSOLVE_SEC;
      const endCam = cameraForLeg(leg, 1);
      const vis = buildStopVisibility(legs, lastIdx);
      const completedLegIndices = legs.map((_, idx) => idx);
      const hasFinalIcon = stopHasIcon(route, leg.toId);
      const downFrac = Number.isFinite(Number(route.outroPopupDownFraction))
        ? Number(route.outroPopupDownFraction)
        : DEFAULT_OUTRO_POPUP_DOWN_FRAC;
      const latOffset = Number.isFinite(Number(route.outroPopupCameraLatOffset))
        ? Number(route.outroPopupCameraLatOffset)
        : hasFinalIcon
          ? computeScreenDownLatOffset(endCam, downFrac)
          : 0;

      if (elapsed < pauseEnd) {
        const basePopup = elapsed < POP_IN_SEC ? computeNaturalPopIn(elapsed, POP_IN_SEC) : STEADY_POPUP;
        const popup = outroPopupScale !== 1 ? { ...basePopup, sizeScale: outroPopupScale } : basePopup;
        const swapHidden = hasFinalIcon && (elapsed >= POP_IN_SEC || popup.opacity >= 0.35);
        const labelOpacities = { ...vis.stopOpacities };
        if (swapHidden) labelOpacities[leg.toId] = 0;
        const nudge = easeOutCubic(clamp(elapsed / POP_IN_SEC, 0, 1));
        return {
          t,
          phase: 'outro',
          legIndex: lastIdx,
          legProgress: 1,
          view: leg.view,
          activeStopId: leg.toId,
          cityPopups: hasFinalIcon && popup.opacity > 0.02 ? { [leg.toId]: popup } : {},
          labelOpacities,
          hiddenLabelStopIds: swapHidden ? [leg.toId] : [],
          hubPulse: 0,
          hideVehicle: true,
          vehicleOpacity: 0,
          vehicleScale: 0.54,
          vehicleLiftOffset: 0,
          completedLegIndices,
          finishedLegIndex: null,
          finishBadgeOpacity: 0,
          outroSummaryOpacity: 0,
          outroSummaryElapsed: 0,
          ...vis,
          camera: {
            ...endCam,
            center: shiftUpScreen(endCam, latOffset * nudge),
          },
          vehicle: endCam.vehicle,
          traveledKm: route.totalDistanceKm,
        };
      }

      const afterPause = elapsed - pauseEnd;
      const pullDur = Math.max(0.001, dur - pauseEnd);
      // A low camera takes longer when it has far to turn.
      const turnSec = leg.chase
        ? Math.abs((((((route.outroCamera && Number(route.outroCamera.heading)) || 0) - endCam.heading) % 360) + 540) % 360 - 180) / 50
        : 0;
      const moveDur = pullDur > 2.2 ? Math.min(pullDur, Math.max(1.85, turnSec)) : pullDur;
      const pullRaw = clamp(afterPause / moveDur, 0, 1);
      const pullU = easeInOutCubic(pullRaw);
      const startCenter = shiftUpScreen(endCam, latOffset);
      const targetCenter =
        (route.outroCamera && route.outroCamera.center) ||
        (route.bounds && route.bounds.center) ||
        endCam.center;
      const bLng = unwrapPairLng(startCenter.lng, targetCenter.lng);
      let cLng = lerp(startCenter.lng, bLng, pullU);
      cLng = ((cLng + 180) % 360 + 360) % 360 - 180;

      const fullRange =
        (route.outroCamera && Number(route.outroCamera.rangeM)) ||
        route.fullRouteRangeM ||
        endCam.range * 2.2;
      const outroView =
        route.viewPreference === 'globe' ||
        route.viewPreference === 'terrain'
          ? route.viewPreference
          : route.totalDistanceKm > (route.globeThresholdKm || 800) ||
            legs.some((l) => l.view === 'globe')
            ? 'globe'
            : leg.view;
      const targetTilt =
        route.outroCamera && Number.isFinite(Number(route.outroCamera.tilt))
          ? Number(route.outroCamera.tilt)
          : outroView === 'globe'
            ? 18
            : 34;
      const targetHeading =
        route.outroCamera && Number.isFinite(Number(route.outroCamera.heading))
          ? Number(route.outroCamera.heading)
          : 0;
      const outroSummaryElapsed = Math.max(0, afterPause - 0.45);
      const outroSummaryOpacity = route.outroSummary
        ? Number(easeOutCubic(clamp(outroSummaryElapsed / 0.45, 0, 1)).toFixed(4))
        : 0;

      const cityPopups = {};
      const labelOpacities = { ...vis.stopOpacities };
      const hiddenLabelStopIds = [];
      if (hasFinalIcon && elapsed < dissolveEnd) {
        const dissolve = computeNaturalDissolveOut(afterPause, DISSOLVE_SEC);
        if (dissolve.opacity > 0.02) {
          cityPopups[leg.toId] = outroPopupScale !== 1 ? { ...dissolve, sizeScale: outroPopupScale } : dissolve;
        }
        if (afterPause < DISSOLVE_SEC * 0.5) {
          hiddenLabelStopIds.push(leg.toId);
          labelOpacities[leg.toId] = 0;
        } else {
          labelOpacities[leg.toId] = clamp((afterPause - DISSOLVE_SEC * 0.5) / (DISSOLVE_SEC * 0.5), 0, 1);
        }
      }

      return {
        t,
        phase: 'outro',
        legIndex: lastIdx,
        legProgress: 1,
        view: pullU > 0.35 ? outroView : leg.view,
        activeStopId: leg.toId,
        cityPopups,
        labelOpacities,
        hiddenLabelStopIds,
        hubPulse: 0,
        hideVehicle: true,
        vehicleOpacity: 0,
        vehicleScale: 0.54,
        vehicleLiftOffset: 0,
        completedLegIndices,
        finishedLegIndex: null,
        finishBadgeOpacity: 0,
        outroSummaryOpacity,
        outroSummaryElapsed,
        ...vis,
        camera: {
          center: {
            lat: lerp(startCenter.lat, targetCenter.lat, pullU),
            lng: cLng,
            altitude: lerp(startCenter.altitude, 0, pullU),
          },
          range: Math.exp(lerp(Math.log(endCam.range), Math.log(Math.max(endCam.range, fullRange)), pullU)),
          tilt: lerp(endCam.tilt, targetTilt, pullU),
          heading: interpolateAngleDeg(endCam.heading || 0, targetHeading, pullU),
        },
        vehicle: endCam.vehicle,
        traveledKm: route.totalDistanceKm,
      };
    }

    // 3. Transition: Layover stop/turn (plane stays visible, 1s stop + distance done) OR icon pop/dissolve
    if (seg.type === 'transition') {
      const fromLeg = legs[seg.fromLegIndex];
      const toLeg = legs[seg.toLegIndex];
      const elapsed = Math.max(0, t - seg.start);
      const dur = Math.max(0.001, seg.duration);
      const cA = cameraForLeg(fromLeg, 1);
      const cB = cameraForLeg(toLeg, 0);
      const completedLegIndices = [];
      for (let i = 0; i <= seg.fromLegIndex; i += 1) completedLegIndices.push(i);

      if (isSameModeLayoverTransition(route, seg)) {
        const stopDur = Math.min(dur * 0.55, 1.0);
        const turnDur = Math.max(0.001, dur - stopDur);
        const inStop = elapsed < stopDur;
        const turnRaw = inStop ? 0 : clamp((elapsed - stopDur) / turnDur, 0, 1);
        const turnU = easeInOutCubic(turnRaw);
        const nextStopFade = inStop ? 0 : clamp(turnRaw / 0.70, 0, 1);
        const vis = buildStopVisibility(legs, seg.fromLegIndex, toLeg.toId, nextStopFade);
        const heading = interpolateAngleDeg(cA.vehicle.heading || 0, cB.vehicle.heading || 0, turnU);
        const badgeFadeOut = inStop ? 1 : easeInOutCubic(1 - clamp((elapsed - stopDur) / 0.35, 0, 1));

        return {
          t,
          phase: 'transition',
          legIndex: seg.fromLegIndex,
          legProgress: 1,
          view: turnU < 0.5 ? fromLeg.view : toLeg.view,
          activeStopId: fromLeg.toId,
          cityPopups: {},
          labelOpacities: { ...vis.stopOpacities },
          hiddenLabelStopIds: [],
          hubPulse: 0,
          hideVehicle: false,
          vehicleOpacity: 1,
          vehicleScale: 1,
          vehicleLiftOffset: 0,
          completedLegIndices,
          finishedLegIndex: badgeFadeOut > 0.02 ? seg.fromLegIndex : null,
          finishBadgeOpacity: badgeFadeOut,
          outroSummaryOpacity: 0,
          outroSummaryElapsed: 0,
          ...vis,
          camera: blendCameras(cA, cB, turnU),
          vehicle: {
            ...cA.vehicle,
            altitude: fromLeg.chase ? cA.vehicle.altitude : 0,
            altitudeNorm: 0,
            pitch: 0,
            heading,
          },
          traveledKm: fromLeg.endCumulativeKm,
        };
      }

      const hasArrivalIcon = stopHasIcon(route, fromLeg.toId);
      const pauseEnd = hasArrivalIcon
        ? Math.min(dur * 0.72, POP_IN_SEC + PAUSE_SEC)
        : Math.min(dur * 0.30, 0.35);

      if (elapsed < pauseEnd) {
        const vis = buildStopVisibility(legs, seg.fromLegIndex);
        const arrivalPopup = elapsed < POP_IN_SEC ? computeNaturalPopIn(elapsed, POP_IN_SEC) : STEADY_POPUP;
        const swapHidden = hasArrivalIcon && (elapsed >= POP_IN_SEC || arrivalPopup.opacity >= 0.35);
        const labelOpacities = { ...vis.stopOpacities };
        if (swapHidden) labelOpacities[fromLeg.toId] = 0;
        return {
          t,
          phase: 'transition',
          legIndex: seg.fromLegIndex,
          legProgress: 1,
          view: fromLeg.view,
          activeStopId: fromLeg.toId,
          cityPopups: hasArrivalIcon && arrivalPopup.opacity > 0.02 ? { [fromLeg.toId]: arrivalPopup } : {},
          labelOpacities,
          hiddenLabelStopIds: swapHidden ? [fromLeg.toId] : [],
          hubPulse: 0,
          hideVehicle: true,
          vehicleOpacity: 0,
          vehicleScale: 0.54,
          vehicleLiftOffset: 0,
          completedLegIndices,
          finishedLegIndex: null,
          finishBadgeOpacity: 0,
          outroSummaryOpacity: 0,
          outroSummaryElapsed: 0,
          ...vis,
          camera: { ...cA },
          vehicle: cA.vehicle,
          traveledKm: fromLeg.endCumulativeKm,
        };
      }

      const afterPause = elapsed - pauseEnd;
      const blendDur = Math.max(0.001, dur - pauseEnd);
      const blendRaw = clamp(afterPause / blendDur, 0, 1);
      const blendU = easeInOutCubic(blendRaw);
      const nextStopFade = clamp(blendRaw / 0.65, 0, 1);
      const vis = buildStopVisibility(legs, seg.fromLegIndex, toLeg.toId, nextStopFade);
      const labelOpacities = { ...vis.stopOpacities };
      const cityPopups = {};
      const hiddenLabelStopIds = [];
      const hideVehicle = true;

      if (hasArrivalIcon) {
        if (afterPause < DISSOLVE_SEC) {
          const dissolve = computeNaturalDissolveOut(afterPause, DISSOLVE_SEC);
          if (dissolve.opacity > 0.02) cityPopups[fromLeg.toId] = dissolve;
        }
        if (afterPause < DISSOLVE_SEC * 0.5) {
          hiddenLabelStopIds.push(fromLeg.toId);
          labelOpacities[fromLeg.toId] = 0;
        } else {
          labelOpacities[fromLeg.toId] = clamp((afterPause - DISSOLVE_SEC * 0.5) / (DISSOLVE_SEC * 0.5), 0, 1);
        }
      }

      return {
        t,
        phase: 'transition',
        legIndex: blendU < 0.5 ? seg.fromLegIndex : seg.toLegIndex,
        legProgress: blendU < 0.5 ? 1 : 0,
        view: blendU < 0.5 ? fromLeg.view : toLeg.view,
        activeStopId: fromLeg.toId,
        cityPopups,
        labelOpacities,
        hiddenLabelStopIds,
        hubPulse: 0,
        hideVehicle,
        vehicleOpacity: 0,
        vehicleScale: 0.54,
        vehicleLiftOffset: 0,
        completedLegIndices,
        finishedLegIndex: null,
        finishBadgeOpacity: 0,
        outroSummaryOpacity: 0,
        outroSummaryElapsed: 0,
        ...vis,
        camera: blendCameras(cA, cB, blendU),
        vehicle: blendU < 0.5 ? cA.vehicle : cB.vehicle,
        traveledKm: fromLeg.endCumulativeKm,
      };
    }

    // 2. Travel: Active leg chase — smooth vehicle show/hide & earlier distance badge during final approach
    const leg = legs[seg.legIndex];
    const segIdx = segments.indexOf(seg);
    const startsFromLayover = segIdx > 0 && isSameModeLayoverTransition(route, segments[segIdx - 1]);
    const endsAtLayover =
      segIdx >= 0 && segIdx < segments.length - 1 && isSameModeLayoverTransition(route, segments[segIdx + 1]);
    const segElapsed = Math.max(0, t - seg.start);
    const remainingSec = Math.max(0, seg.end - t);
    const rawU = clamp(segElapsed / Math.max(0.001, seg.duration), 0, 1);
    const u = smoothTravelEase(rawU);
    const cam = cameraForLeg(leg, u);
    const traveledKm = leg.startCumulativeKm + cam.vehicle.distanceKm;
    const completedLegIndices = [];
    for (let i = 0; i < seg.legIndex; i += 1) completedLegIndices.push(i);
    if (u >= 0.96) completedLegIndices.push(seg.legIndex);

    // Distance label appears earlier on final approach; keeps full opacity into layover stop, fades out before final illustration
    const showWindow = Math.min(1.90, seg.duration * 0.45);
    const fadeInDur = Math.min(0.32, showWindow * 0.22);
    const fadeOutDur = Math.min(0.32, showWindow * 0.22);
    let finishOpacity = 0;
    if (remainingSec <= showWindow) {
      if (remainingSec > showWindow - fadeInDur) {
        finishOpacity = easeOutCubic(clamp((showWindow - remainingSec) / fadeInDur, 0, 1));
      } else if (endsAtLayover || remainingSec >= fadeOutDur) {
        finishOpacity = 1;
      } else {
        finishOpacity = easeInOutCubic(clamp(remainingSec / fadeOutDur, 0, 1));
      }
    }

    // Smooth show (bloom/settle in) & hide (shrink/fade out) vehicle animation curves (kept visible at layover)
    const enterDur = Math.min(0.42, seg.duration * 0.20);
    const enterP = clamp(segElapsed / Math.max(0.001, enterDur), 0, 1);
    const enterEase = easeOutCubic(enterP);
    const enterOpacity = startsFromLayover ? 1 : enterEase;
    const enterScale = startsFromLayover ? 1 : lerp(0.58, 1.0, enterEase);
    const enterLift = startsFromLayover ? 0 : (1 - enterEase) * 0.06;

    const exitDur = Math.min(0.38, seg.duration * 0.18);
    const exitP = clamp(remainingSec / Math.max(0.001, exitDur), 0, 1);
    const exitEase = easeOutCubic(exitP);
    const exitOpacity = endsAtLayover ? 1 : easeInOutCubic(exitP);
    const exitScale = endsAtLayover ? 1 : lerp(0.54, 1.0, exitEase);
    const exitLift = endsAtLayover ? 0 : (1 - exitEase) * 0.04;

    const vehicleOpacity = Number((enterOpacity * exitOpacity).toFixed(4));
    const vehicleScale = Number((enterScale * exitScale).toFixed(4));
    const vehicleLiftOffset = leg.mode === 'plane' ? 0 : Number((enterLift + exitLift).toFixed(4));
    const vis = buildStopVisibility(legs, seg.legIndex);

    return {
      t,
      phase: 'travel',
      legIndex: seg.legIndex,
      legProgress: u,
      view: leg.view,
      activeStopId: null,
      cityPopups: {},
      labelOpacities: { ...vis.stopOpacities },
      hiddenLabelStopIds: [],
      hubPulse: 0,
      hideVehicle: vehicleOpacity <= 0.01,
      vehicleOpacity,
      vehicleScale,
      vehicleLiftOffset,
      completedLegIndices,
      finishedLegIndex: finishOpacity > 0.02 ? seg.legIndex : null,
      finishBadgeOpacity: finishOpacity,
      outroSummaryOpacity: 0,
      outroSummaryElapsed: 0,
      ...vis,
      camera: { ...cam },
      vehicle: cam.vehicle,
      traveledKm,
    };
  }

  function formatDist(km, units, lang) {
    const isImp = String(units || 'metric').toLowerCase() === 'imperial';
    const v = isImp ? km * 0.621371 : km;
    const label = isImp ? 'mi' : 'km';
    const dec = v < 25 ? 1 : 0;
    try {
      return `${new Intl.NumberFormat(lang || 'en', { maximumFractionDigits: dec, minimumFractionDigits: dec }).format(v)} ${label}`;
    } catch {
      return `${v.toFixed(dec)} ${label}`;
    }
  }

  function updateHud(stage, route, state) {
    const leg = route.legs[state.legIndex];
    if (!leg) return; // A pin scene shows its title and no route panel; see hud.css.
    const strings = route.hudStrings || {};
    const arrow = strings.arrow || '→';
    const bilingual = Boolean(route.bilingual);

    const modeDot = stage.querySelector('.mode-dot');
    const modeIcon = stage.querySelector('.mode-icon');
    const modeText = stage.querySelector('.mode-text');
    const viewTag = stage.querySelector('.view-tag');
    const legRouteEl = stage.querySelector('.leg-route');
    const distEl = stage.querySelector('.distance-readout');
    const fillEl = stage.querySelector('.progress-fill');
    const legCounterEl = stage.querySelector('.leg-counter');
    const totalEl = stage.querySelector('.total-distance');

    if (modeDot) modeDot.style.background = leg.color;
    if (modeIcon && window.TravelMapVehicles) {
      modeIcon.innerHTML = window.TravelMapVehicles.badgeIconSvg(leg.mode);
    }
    if (modeText) modeText.textContent = leg.modeLabel || leg.mode;
    if (viewTag) {
      const views = strings.views || {};
      viewTag.textContent = views[state.view] || state.view;
    }
    if (legRouteEl) {
      const fromLbl = formatStopName(leg.fromName, leg.fromLocalName, bilingual);
      const toLbl = formatStopName(leg.toName, leg.toLocalName, bilingual);
      legRouteEl.textContent = `${fromLbl} ${arrow} ${toLbl}`;
    }
    if (distEl) {
      distEl.textContent = formatDist(state.traveledKm, route.units, route.language);
    }
    const pct = route.totalDistanceKm > 0
      ? clamp((state.traveledKm / route.totalDistanceKm) * 100, 0, 100)
      : 0;
    if (fillEl) {
      fillEl.style.width = `${pct.toFixed(2)}%`;
    }
    if (legCounterEl) {
      legCounterEl.textContent = `${strings.leg || 'Leg'} ${state.legIndex + 1} / ${route.legs.length}`;
    }
    if (totalEl) {
      totalEl.textContent = `${strings.total || 'Total'}: ${formatDist(route.totalDistanceKm, route.units, route.language)}`;
    }
  }

  const FIDS_CHARSET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 ';
  const FIDS_FLIP_STEP_SEC = 0.055;
  const FIDS_FLIP_LOCK_SEC = 0.36;

  function buildSplitFlapGroup(text, { baseDelay = 0, stepDelay = 0.028, variant = '', compact = false } = {}) {
    const group = document.createElement('span');
    group.className = 'fids-flap-group';
    const str = String(text || '').toUpperCase();
    for (let i = 0; i < str.length; i += 1) {
      const ch = str[i];
      const cell = document.createElement('span');
      if (ch === ' ') {
        cell.className = 'fids-flap fids-flap--spacer';
        group.appendChild(cell);
        continue;
      }
      cell.className = `fids-flap${compact ? ' fids-flap--compact' : ''}${variant ? ` fids-flap--${variant}` : ''}`;
      cell.dataset.target = ch;
      cell.dataset.delay = (baseDelay + i * stepDelay).toFixed(3);
      cell.dataset.seed = String((i * 17 + Math.round(baseDelay * 100) + ch.charCodeAt(0)) % 37);
      const inner = document.createElement('span');
      inner.className = 'fids-flap-char';
      inner.textContent = ' ';
      cell.appendChild(inner);
      group.appendChild(cell);
    }
    return group;
  }

  async function ensureOutroSummary(stage, route) {
    if (!stage || !route || !route.outroSummary) return null;
    let existing = stage.querySelector('.outro-fids-board, .outro-summary-card');
    if (existing) return existing;

    const summary = route.outroSummary;
    const distText =
      summary.totalDistanceText || formatDist(route.totalDistanceKm, route.units, route.language);
    const durText = summary.durationText || '';
    const routeLabel = summary.routeLabel || route.title || '';

    if (summary.style === 'fids' && Array.isArray(summary.flights) && summary.flights.length > 0) {
      const board = document.createElement('div');
      board.className = 'outro-fids-board';
      if (Number.isFinite(Number(summary.scale)) && Number(summary.scale) > 0) {
        board.style.setProperty('--fids-scale', String(Number(summary.scale)));
      }

      const header = document.createElement('div');
      header.className = 'fids-header';
      if (summary.logoUrl) {
        const badge = document.createElement('div');
        badge.className = 'fids-airline-badge';
        const logoImg = document.createElement('img');
        logoImg.className = 'fids-airline-logo';
        logoImg.alt = summary.airlineName || 'Airline';
        logoImg.src = summary.logoUrl;
        badge.appendChild(logoImg);
        header.appendChild(badge);
        try {
          await new Promise((resolve) => {
            if (logoImg.complete) return resolve();
            logoImg.onload = resolve;
            logoImg.onerror = resolve;
          });
          if (typeof logoImg.decode === 'function') await logoImg.decode();
        } catch {
          // Ignore SVG decode warnings when already loaded
        }
      }

      const headerRight = document.createElement('div');
      headerRight.className = 'fids-header-right';
      const dot = document.createElement('span');
      dot.className = 'fids-live-dot';
      const titleEl = document.createElement('span');
      titleEl.className = 'fids-title';
      titleEl.textContent = summary.title || 'FLIGHT SUMMARY · DEPARTURES & ARRIVALS';
      headerRight.append(dot, titleEl);
      header.appendChild(headerRight);
      board.appendChild(header);

      const table = document.createElement('div');
      table.className = 'fids-table';

      const headRow = document.createElement('div');
      headRow.className = 'fids-head-row';
      ['FLIGHT', 'ROUTE', 'DISTANCE', 'STATUS'].forEach((col, idx) => {
        const hCell = document.createElement('div');
        if (idx >= 2) hCell.className = 'fids-head-cell--right';
        hCell.textContent = col;
        headRow.appendChild(hCell);
      });
      table.appendChild(headRow);

      summary.flights.forEach((f, idx) => {
        const rowDelay = 0.14 + idx * 0.24;
        const row = document.createElement('div');
        row.className = 'fids-row';
        row.dataset.rowDelay = rowDelay.toFixed(3);

        const flightCell = document.createElement('div');
        flightCell.appendChild(
          buildSplitFlapGroup(f.flightNo || '', {
            baseDelay: rowDelay,
            stepDelay: 0.032,
            variant: 'amber',
          })
        );

        const routeCell = document.createElement('div');
        routeCell.className = 'fids-route-cell';
        if (f.fromCode) {
          routeCell.appendChild(
            buildSplitFlapGroup(f.fromCode, {
              baseDelay: rowDelay + 0.12,
              stepDelay: 0.028,
              variant: 'sky',
              compact: true,
            })
          );
        }
        const fromCity = document.createElement('span');
        fromCity.className = 'fids-city-name';
        fromCity.textContent = f.fromCity || f.from || '';
        const arrow = document.createElement('span');
        arrow.className = 'fids-arrow';
        arrow.textContent = '→';
        routeCell.append(fromCity, arrow);
        if (f.toCode) {
          routeCell.appendChild(
            buildSplitFlapGroup(f.toCode, {
              baseDelay: rowDelay + 0.24,
              stepDelay: 0.028,
              variant: 'sky',
              compact: true,
            })
          );
        }
        const toCity = document.createElement('span');
        toCity.className = 'fids-city-name';
        toCity.textContent = f.toCity || f.to || '';
        routeCell.appendChild(toCity);

        const distCell = document.createElement('div');
        distCell.className = 'fids-dist-cell';
        distCell.appendChild(
          buildSplitFlapGroup(f.distanceText || '', {
            baseDelay: rowDelay + 0.34,
            stepDelay: 0.025,
            compact: true,
          })
        );

        const statusCell = document.createElement('div');
        statusCell.className = 'fids-status-cell';
        const statusBadge = document.createElement('span');
        const stType = String(f.statusType || f.status || 'arrived').toLowerCase() === 'transit' ? 'transit' : 'arrived';
        statusBadge.className = `fids-status fids-status--${stType}`;
        statusBadge.dataset.statusDelay = (rowDelay + 0.62).toFixed(3);
        statusBadge.textContent = f.status || 'ARRIVED';
        statusCell.appendChild(statusBadge);

        row.append(flightCell, routeCell, distCell, statusCell);
        table.appendChild(row);
      });

      board.appendChild(table);

      const footer = document.createElement('div');
      footer.className = 'fids-footer';
      const routeCodeEl = document.createElement('div');
      routeCodeEl.className = 'fids-route-code';
      routeCodeEl.textContent = routeLabel;
      footer.appendChild(routeCodeEl);

      const totals = document.createElement('div');
      totals.className = 'fids-totals';

      const distItem = document.createElement('div');
      distItem.className = 'fids-total-item';
      const distLbl = document.createElement('span');
      distLbl.className = 'fids-total-label';
      distLbl.textContent = summary.distanceLabel || 'TOTAL DISTANCE';
      distItem.append(
        distLbl,
        buildSplitFlapGroup(distText, { baseDelay: 0.56, stepDelay: 0.026 })
      );
      totals.appendChild(distItem);

      if (durText) {
        const durItem = document.createElement('div');
        durItem.className = 'fids-total-item';
        const durLbl = document.createElement('span');
        durLbl.className = 'fids-total-label';
        durLbl.textContent = summary.timeLabel || 'TOTAL TIME';
        durItem.append(
          durLbl,
          buildSplitFlapGroup(durText, { baseDelay: 0.78, stepDelay: 0.030, variant: 'amber' })
        );
        totals.appendChild(durItem);
      }

      footer.appendChild(totals);
      board.appendChild(footer);
      stage.appendChild(board);
      return board;
    }

    const card = document.createElement('div');
    card.className = 'outro-summary-card';

    if (summary.logoUrl) {
      const badge = document.createElement('div');
      badge.className = 'outro-airline-badge';
      const logoImg = document.createElement('img');
      logoImg.className = 'outro-airline-logo';
      logoImg.alt = summary.airlineName || 'Airline';
      logoImg.src = summary.logoUrl;
      badge.appendChild(logoImg);
      card.appendChild(badge);
      try {
        await new Promise((resolve) => {
          if (logoImg.complete) return resolve();
          logoImg.onload = resolve;
          logoImg.onerror = resolve;
        });
        if (typeof logoImg.decode === 'function') await logoImg.decode();
      } catch {
        // Ignore SVG decode warnings when already loaded
      }

      const div1 = document.createElement('div');
      div1.className = 'outro-summary-divider';
      card.appendChild(div1);
    }

    const distGroup = document.createElement('div');
    distGroup.className = 'outro-summary-group';
    if (routeLabel) {
      const routeEl = document.createElement('div');
      routeEl.className = 'outro-summary-route';
      routeEl.textContent = routeLabel;
      distGroup.appendChild(routeEl);
    }
    const distLabel = document.createElement('div');
    distLabel.className = 'outro-summary-label';
    distLabel.textContent = summary.distanceLabel || 'TOTAL DISTANCE';
    const distValue = document.createElement('div');
    distValue.className = 'outro-summary-value';
    distValue.textContent = distText;
    distGroup.append(distLabel, distValue);
    card.appendChild(distGroup);

    if (durText) {
      const div2 = document.createElement('div');
      div2.className = 'outro-summary-divider';
      card.appendChild(div2);

      const durGroup = document.createElement('div');
      durGroup.className = 'outro-summary-group';
      const durLabel = document.createElement('div');
      durLabel.className = 'outro-summary-label';
      durLabel.textContent = summary.timeLabel || 'TOTAL TIME';
      const durValue = document.createElement('div');
      durValue.className = 'outro-summary-value';
      durValue.textContent = durText;
      durGroup.append(durLabel, durValue);
      card.appendChild(durGroup);
    }

    stage.appendChild(card);
    return card;
  }

  function updateOutroSummary(stage, state) {
    if (!stage) return;
    const fidsBoard = stage.querySelector('.outro-fids-board');
    const card = fidsBoard || stage.querySelector('.outro-summary-card');
    if (!card) return;
    const op = state.outroSummaryOpacity || 0;
    if (op <= 0.01) {
      card.style.display = 'none';
      return;
    }
    card.style.display = 'flex';
    card.style.opacity = String(op);
    const dy = (1 - op) * 16;
    card.style.transform = `translate3d(-50%, ${dy.toFixed(2)}px, 0)`;

    if (fidsBoard) {
      const elapsed = state.outroSummaryElapsed || 0;
      const flaps = fidsBoard.querySelectorAll('.fids-flap[data-target]');
      for (const cell of flaps) {
        const inner = cell.firstElementChild;
        if (!inner) continue;
        const target = cell.dataset.target || ' ';
        const delay = Number.parseFloat(cell.dataset.delay || '0') || 0;
        const seed = Number.parseInt(cell.dataset.seed || '0', 10) || 0;
        const tLocal = elapsed - delay;
        if (tLocal <= 0) {
          inner.textContent = ' ';
          inner.style.transform = 'scaleY(1)';
        } else if (tLocal < FIDS_FLIP_LOCK_SEC) {
          const step = Math.floor(tLocal / FIDS_FLIP_STEP_SEC);
          const stepFrac = (tLocal % FIDS_FLIP_STEP_SEC) / FIDS_FLIP_STEP_SEC;
          const charIdx = (seed + step * 7) % (FIDS_CHARSET.length - 1);
          inner.textContent = FIDS_CHARSET[charIdx];
          inner.style.transform = stepFrac < 0.35 ? 'scaleY(0.82)' : 'scaleY(1)';
        } else {
          inner.textContent = target;
          inner.style.transform = 'scaleY(1)';
        }
      }

      const statuses = fidsBoard.querySelectorAll('.fids-status[data-status-delay]');
      for (const st of statuses) {
        const stDelay = Number.parseFloat(st.dataset.statusDelay || '0') || 0;
        const stOp = easeOutCubic(clamp((elapsed - stDelay) / 0.25, 0, 1));
        st.style.opacity = String(stOp);
      }
    }
  }

  window.TravelMap = {
    evaluateStateAtTime,
    init: function init() {
      const params = new URLSearchParams(window.location.search);
      const stage = document.querySelector('.stage');
      const initialT = Number.parseFloat(params.get('t') || '0') || 0;
      const offline = params.get('offline') === '1';
      const engineParam = params.get('engine') || null;
      const style = params.get('style') || null;
      const themeParam = params.get('theme') || null;
      const hudParam = params.get('hud');
      const aspectParam = params.get('aspect') || null;

      const readyPromise = (async function boot() {
        const res = await fetch('./route.json', { cache: 'no-store' });
        if (!res.ok) throw new Error(`Failed to load route.json: ${res.status}`);
        const route = await res.json();

        if (aspectParam) {
          route.aspect = aspectParam;
          route.viewportWidth = aspectParam === '9:16' ? 1080 : 1920;
          route.viewportHeight = aspectParam === '9:16' ? 1920 : 1080;
        }

        const engine = await window.TravelMapEngine.create(stage, route, { offline, style, engine: engineParam });
        const runtimeCfg = engine.config || {};

        const activeTheme = themeParam || runtimeCfg.hudTheme || route.hudTheme || 'cinematic-dark';
        const hudEnabled =
          hudParam !== null
            ? hudParam !== '0' && hudParam !== 'false'
            : runtimeCfg.hud !== undefined
              ? Boolean(runtimeCfg.hud)
              : route.hud !== false;

        window.__ROUTE__ = route;
        window.__VIDEO_DURATION__ = route.duration;
        window.__MAP_ENGINE__ = engine.engineName;
        window.__HUD_ENABLED__ = hudEnabled;

        if (stage) {
          stage.dataset.aspect = route.aspect || '16:9';
          stage.dataset.theme = activeTheme;
          stage.dataset.hud = hudEnabled ? 'true' : 'false';
          stage.dataset.scene = route.pins ? 'pins' : 'trip';
          stage.setAttribute('dir', route.rtl ? 'rtl' : 'ltr');
          stage.setAttribute('lang', route.language || 'en');
        }

        const titleEl = stage.querySelector('.trip-title');
        const subtitleEl = stage.querySelector('.trip-subtitle');
        if (titleEl) titleEl.textContent = route.title || '';
        if (subtitleEl) {
          subtitleEl.textContent = route.subtitle || '';
          subtitleEl.style.display = route.subtitle ? 'block' : 'none';
        }
        await ensureOutroSummary(stage, route);

        window.__seek = async function seek(t) {
          const state = evaluateStateAtTime(route, Number(t) || 0);
          updateHud(stage, route, state);
          updateOutroSummary(stage, state);
          await engine.renderFrame(state);
          return state;
        };

        await window.__seek(initialT);
        return true;
      })();

      window.__READY__ = readyPromise;
      return readyPromise;
    },
  };
})();
