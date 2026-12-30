/* High-DPI Three.js PBR 3D Vehicle Overlay Renderer
 * Builds a procedural twin-engine widebody (royal-blue tail, altitude-scaled; a leg's modelUrl
 * .glb replaces it) + procedural articulated 7-car
 * Fuxing CR400AF high-speed train + sculpted Metallic Sapphire-Blue SUV with RoomEnvironment IBL and shadows.
 */
(function () {
  const DEG = Math.PI / 180;
  const CANVAS_SIZE_PX = 620;
  const CAM_DIST = 10.2;

  const BUNDLED_SHIP_URL = '/_travelmap/models/oasis-class-cruise-ship.glb';

  const MODEL_YAW_OFFSET_DEG = {
    plane: 90,
    train: 180,
    car: 180,
    // glTF models face +Z by convention.
    ship: 180,
  };

  // On-screen vehicle size inside the 620px / camDist=10.2 canvas (plane: longest side)
  const MODE_SCALE = {
    plane: 0.95 * 0.775,
    train: 1.0,
    car: 0.5,
    ship: 0.72,
  };

  function clamp(v, min, max) {
    return Math.max(min, Math.min(max, v));
  }

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  // Ground units of the vehicle canvas. `pitch` is the distance between two joints, `smoothing` is in pitches.
  const TRAIN = { cars: 7, pitch: 0.32, gap: 0.025, noseLen: 0.15, widthScale: 0.7, heightScale: 0.8, smoothing: 0.8 };
  const PX_PER_WORLD = CANVAS_SIZE_PX / 2 / (CAM_DIST * Math.tan(13 * DEG));
  const M_PER_DEG = 111320;

  /**
   * Lays the train on its track. Neighbouring cars share a joint, every joint is on the smoothed track and
   * exactly one pitch from the next, so cars neither overlap nor come apart in a bend.
   * `metresPerUnit` must come from the map that draws the picture. Positions are relative to the middle car,
   * with x to the right of the screen and z towards the viewer.
   */
  function layoutTrain(points, headKm, metresPerUnit, cameraHeadingDeg = 0) {
    let next = 1;
    while (next < points.length - 1 && points[next].distanceKm < headKm) next += 1;
    const a = points[next - 1];
    const b = points[next];
    const frac = clamp((headKm - a.distanceKm) / (b.distanceKm - a.distanceKm || 1), 0, 1);
    const wrapLng = (deg) => ((((deg + 180) % 360) + 360) % 360) - 180;
    const origin = { lat: lerp(a.lat, b.lat, frac), lng: a.lng + wrapLng(b.lng - a.lng) * frac };
    const cosLat = Math.max(0.15, Math.cos(origin.lat * DEG));
    const sinH = Math.sin(cameraHeadingDeg * DEG);
    const cosH = Math.cos(cameraHeadingDeg * DEG);
    const unitsPerDeg = M_PER_DEG / metresPerUnit;

    const track = points.map((p) => {
      const east = wrapLng(p.lng - origin.lng) * unitsPerDeg * cosLat;
      const north = (p.lat - origin.lat) * unitsPerDeg;
      return { s: (p.distanceKm * 1000) / metresPerUnit, x: east * cosH - north * sinH, z: -(east * sinH + north * cosH) };
    });
    const first = track[0];
    const last = track[track.length - 1];

    function onTrack(s) {
      let lo = 0;
      let hi = track.length - 1;
      while (lo + 1 < hi) {
        const mid = (lo + hi) >> 1;
        if (track[mid].s <= s) lo = mid;
        else hi = mid;
      }
      const t = clamp((s - track[lo].s) / (track[hi].s - track[lo].s || 1), 0, 1);
      return { x: lerp(track[lo].x, track[hi].x, t), z: lerp(track[lo].z, track[hi].z, t) };
    }

    function direction(from, to) {
      const length = Math.hypot(to.x - from.x, to.z - from.z) || 1;
      return { x: (to.x - from.x) / length, z: (to.z - from.z) / length };
    }
    const reach = Math.min(TRAIN.pitch * 2, last.s - first.s);
    const startDir = direction(first, onTrack(first.s + reach));
    const endDir = direction(onTrack(last.s - reach), last);

    // The track runs on straight past both ends, for the part of the train that hangs over.
    function extended(s) {
      if (s < first.s) return { x: first.x + startDir.x * (s - first.s), z: first.z + startDir.z * (s - first.s) };
      if (s > last.s) return { x: last.x + endDir.x * (s - last.s), z: last.z + endDir.z * (s - last.s) };
      return onTrack(s);
    }

    // Gaussian average along the track: map lines turn far more sharply than a train of this size can.
    function smooth(s) {
      let x = 0;
      let z = 0;
      let total = 0;
      for (let k = -12; k <= 12; k += 1) {
        const weight = Math.exp(-(k * k) / 32);
        const p = extended(s + (k * TRAIN.smoothing * TRAIN.pitch) / 4);
        x += p.x * weight;
        z += p.z * weight;
        total += weight;
      }
      return { x: x / total, z: z / total };
    }

    let s = (headKm * 1000) / metresPerUnit + TRAIN.pitch / 2;
    const joints = [smooth(s)];
    for (let i = 0; i < TRAIN.cars; i += 1) {
      const front = joints[i];
      const apart = (at) => {
        const p = smooth(at);
        return Math.hypot(p.x - front.x, p.z - front.z);
      };
      let near = s;
      let far = s - TRAIN.pitch / 8;
      while (apart(far) < TRAIN.pitch && s - far < TRAIN.pitch * 4) {
        near = far;
        far -= TRAIN.pitch / 8;
      }
      for (let step = 0; step < 20; step += 1) {
        const mid = (near + far) / 2;
        if (apart(mid) < TRAIN.pitch) near = mid;
        else far = mid;
      }
      s = far;
      joints.push(smooth(s));
    }

    const cars = joints.slice(1).map((rear, i) => ({
      x: (joints[i].x + rear.x) / 2,
      z: (joints[i].z + rear.z) / 2,
      headingDeg: (Math.atan2(joints[i].x - rear.x, rear.z - joints[i].z) / DEG + 360) % 360,
    }));
    const { x: midX, z: midZ } = cars[Math.floor(TRAIN.cars / 2)];
    const east = midX * cosH - midZ * sinH;
    const north = -midX * sinH - midZ * cosH;
    const recentre = (p) => ({ ...p, x: p.x - midX, z: p.z - midZ });
    return {
      center: { lat: origin.lat + north / unitsPerDeg, lng: wrapLng(origin.lng + east / (unitsPerDeg * cosLat)) },
      cars: cars.map(recentre),
      joints: joints.map(recentre),
    };
  }

  /** A straight train, for views with no track under it. */
  function straightTrain(headingDeg) {
    const dx = Math.sin(headingDeg * DEG) * TRAIN.pitch;
    const dz = -Math.cos(headingDeg * DEG) * TRAIN.pitch;
    const at = (n) => ({ x: dx * n, z: dz * n });
    const half = TRAIN.cars / 2;
    return {
      cars: Array.from({ length: TRAIN.cars }, (_, i) => ({ ...at(half - i - 0.5), headingDeg })),
      joints: Array.from({ length: TRAIN.cars + 1 }, (_, i) => at(half - i)),
    };
  }

  function createFuxingTexture(THREE, isHead) {
    const W = 1024;
    const H = 512;
    const canvas = document.createElement('canvas');
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext('2d');

    const yOf = (v) => (1 - v) * H;

    // Base metallic pearl silver-white body (bright & crisp against terrain)
    const bodyGrad = ctx.createLinearGradient(0, 0, 0, H);
    bodyGrad.addColorStop(0.0, '#CBD5E1');
    bodyGrad.addColorStop(0.15, '#F1F5F9');
    bodyGrad.addColorStop(0.65, '#E2E8F0');
    bodyGrad.addColorStop(0.84, '#CBD5E1');
    bodyGrad.addColorStop(1.0, '#1E293B');
    ctx.fillStyle = bodyGrad;
    ctx.fillRect(0, 0, W, H);

    // Charcoal-graphite aerodynamic roof center spine
    ctx.fillStyle = '#334155';
    ctx.fillRect(0, 0, W, yOf(0.89));

    // CR400AF iconic China Red upper shoulder ribbon (boldly visible from 34°-42° aerial camera!)
    ctx.fillStyle = '#D61F26';
    ctx.fillRect(0, yOf(0.85), W, yOf(0.71) - yOf(0.85));
    ctx.fillStyle = '#FACC15';
    ctx.fillRect(0, yOf(0.855), W, 4);

    // Dark-slate aerodynamic underbody / bogie skirt
    ctx.fillStyle = '#1E293B';
    ctx.fillRect(0, yOf(0.18), W, H - yOf(0.18));

    if (!isHead) {
      // Continuous glossy black passenger window band
      ctx.fillStyle = '#09111E';
      ctx.fillRect(0, yOf(0.66), W, yOf(0.45) - yOf(0.66));

      // Subtle window pane highlights & silver mullions
      for (let i = 0; i < 8; i += 1) {
        const wx = 86 + i * 108;
        ctx.fillStyle = '#1E293B';
        ctx.fillRect(wx, yOf(0.63), 86, yOf(0.48) - yOf(0.63));
        ctx.fillStyle = 'rgba(226, 232, 240, 0.45)';
        ctx.fillRect(wx + 94, yOf(0.65), 3, yOf(0.46) - yOf(0.65));
      }

      // Boarding doors near car ends
      for (const dx of [26, W - 70]) {
        ctx.fillStyle = '#E2E8F0';
        ctx.fillRect(dx, yOf(0.67), 44, yOf(0.20) - yOf(0.67));
        ctx.strokeStyle = '#64748B';
        ctx.lineWidth = 2;
        ctx.strokeRect(dx, yOf(0.67), 44, yOf(0.20) - yOf(0.67));
        ctx.fillStyle = '#0F172A';
        ctx.fillRect(dx + 11, yOf(0.63), 22, yOf(0.46) - yOf(0.63));
      }

      // Iconic CR400AF crimson-red waist beltline + gold trim
      ctx.fillStyle = '#C81D25';
      ctx.fillRect(0, yOf(0.41), W, yOf(0.29) - yOf(0.41));
      ctx.fillStyle = '#FACC15';
      ctx.fillRect(0, yOf(0.418), W, 4);
      ctx.fillRect(0, yOf(0.295), W, 3);
    } else {
      // Straight rear coach section (u = 0..0.52) matching middle coaches
      const splitX = W * 0.54;
      ctx.fillStyle = '#09111E';
      ctx.fillRect(0, yOf(0.66), splitX, yOf(0.45) - yOf(0.66));

      for (let i = 0; i < 4; i += 1) {
        const wx = 84 + i * 110;
        ctx.fillStyle = '#1E293B';
        ctx.fillRect(wx, yOf(0.63), 86, yOf(0.48) - yOf(0.63));
      }

      // Boarding door at rear end of cab car
      ctx.fillStyle = '#E2E8F0';
      ctx.fillRect(24, yOf(0.67), 44, yOf(0.20) - yOf(0.67));
      ctx.strokeStyle = '#64748B';
      ctx.lineWidth = 2;
      ctx.strokeRect(24, yOf(0.67), 44, yOf(0.20) - yOf(0.67));
      ctx.fillStyle = '#0F172A';
      ctx.fillRect(35, yOf(0.63), 22, yOf(0.46) - yOf(0.63));

      // Wrap-around swept-back CR400AF cockpit windshield on nose shoulder
      ctx.fillStyle = '#090F1A';
      ctx.beginPath();
      ctx.moveTo(splitX - 10, yOf(0.66));
      ctx.quadraticCurveTo(W * 0.72, yOf(0.76), W * 0.87, yOf(0.62));
      ctx.quadraticCurveTo(W * 0.80, yOf(0.47), splitX - 10, yOf(0.45));
      ctx.closePath();
      ctx.fill();

      // Glossy cockpit glass glint
      ctx.fillStyle = 'rgba(203, 213, 225, 0.35)';
      ctx.beginPath();
      ctx.moveTo(W * 0.62, yOf(0.64));
      ctx.quadraticCurveTo(W * 0.74, yOf(0.72), W * 0.82, yOf(0.62));
      ctx.lineTo(W * 0.77, yOf(0.56));
      ctx.closePath();
      ctx.fill();

      // Iconic "Red Dolphin" crimson ribbon sweeping up & forward across nose crown & cheek
      ctx.fillStyle = '#D61F26';
      ctx.fillRect(splitX, yOf(0.86), W - splitX, yOf(0.74) - yOf(0.86));
      ctx.beginPath();
      ctx.moveTo(0, yOf(0.41));
      ctx.lineTo(splitX, yOf(0.41));
      ctx.bezierCurveTo(W * 0.74, yOf(0.41), W * 0.88, yOf(0.54), W * 0.99, yOf(0.40));
      ctx.lineTo(W * 0.99, yOf(0.25));
      ctx.bezierCurveTo(W * 0.86, yOf(0.34), W * 0.72, yOf(0.29), splitX, yOf(0.29));
      ctx.lineTo(0, yOf(0.29));
      ctx.closePath();
      ctx.fill();

      // Metallic gold accent pinstripe
      ctx.strokeStyle = '#FACC15';
      ctx.lineWidth = 4;
      ctx.beginPath();
      ctx.moveTo(0, yOf(0.415));
      ctx.lineTo(splitX, yOf(0.415));
      ctx.bezierCurveTo(W * 0.74, yOf(0.415), W * 0.87, yOf(0.545), W * 0.985, yOf(0.405));
      ctx.stroke();
    }

    const tex = new THREE.CanvasTexture(canvas);
    tex.colorSpace = THREE.SRGBColorSpace;
    tex.anisotropy = 4;
    tex.needsUpdate = true;
    return tex;
  }

  function buildCR400AFHullGeometry(THREE, { bodyLen = 0.578, noseLen = 0 }) {
    // Parametric cross-section + aerodynamic lofted dolphin nose (1.7x aerial scale)
    const zBack = bodyLen * 0.5;
    const zShoulder = noseLen > 0 ? -bodyLen * 0.14 : -bodyLen * 0.5;
    const zFrontTip = noseLen > 0 ? -bodyLen * 0.5 - noseLen * 0.36 : -bodyLen * 0.5;

    const halfW0 = 0.0802;
    const roofY0 = 0.1836;
    const skirtY0 = 0.0204;
    const noseTipY = 0.0476;

    const zStations = [];
    const bodyRings = 6;
    for (let i = 0; i <= bodyRings; i += 1) {
      zStations.push({ z: lerp(zBack, zShoulder, i / bodyRings), s: 0 });
    }
    if (noseLen > 0) {
      const noseRings = 16;
      for (let i = 1; i <= noseRings; i += 1) {
        zStations.push({ z: lerp(zShoulder, zFrontTip, i / noseRings), s: i / noseRings });
      }
    }

    const segs = 24;
    const positions = [];
    const uvs = [];
    const indices = [];

    const totalLen = Math.max(0.001, zBack - zFrontTip);
    for (let r = 0; r < zStations.length; r += 1) {
      const { z, s } = zStations[r];
      const u = clamp((zBack - z) / totalLen, 0, 1);

      const hw = s <= 0 ? halfW0 : halfW0 * Math.pow(Math.max(0.02, Math.cos(s * Math.PI * 0.5)), 0.68);
      const topY = s <= 0 ? roofY0 : lerp(roofY0, noseTipY + 0.002, Math.pow(s, 1.38));
      const botY = s <= 0 ? skirtY0 : lerp(skirtY0, noseTipY - 0.002, Math.pow(s, 2.1));
      const midY = (topY + botY) * 0.5;
      const halfH = Math.max(0.0015, (topY - botY) * 0.5);

      for (let j = 0; j <= segs; j += 1) {
        const theta = (j / segs) * Math.PI * 2;
        const sinT = Math.sin(theta);
        const cosT = Math.cos(theta);
        // Superellipse exponent shapes realistic flat-walled arched-roof EMU cross-section
        const px = hw * Math.sign(sinT) * Math.pow(Math.abs(sinT), 0.72);
        const py = midY + halfH * Math.sign(cosT) * Math.pow(Math.abs(cosT), 0.78);
        positions.push(px, py, z);

        let v = clamp((py - skirtY0) / (roofY0 - skirtY0), 0, 1);
        if (cosT > 0.76) {
          v = clamp(0.86 + ((cosT - 0.76) / 0.24) * 0.14, 0.86, 1.0);
        }
        uvs.push(u, v);
      }
    }

    const rowStride = segs + 1;
    for (let r = 0; r < zStations.length - 1; r += 1) {
      for (let j = 0; j < segs; j += 1) {
        const a = r * rowStride + j;
        const b = r * rowStride + (j + 1);
        const c = (r + 1) * rowStride + j;
        const d = (r + 1) * rowStride + (j + 1);
        indices.push(a, b, c);
        indices.push(c, b, d);
      }
    }

    // Rear cap (+Z normal)
    const rearCenterIdx = positions.length / 3;
    positions.push(0, (roofY0 + skirtY0) * 0.5, zBack);
    uvs.push(0, 0.35);
    for (let j = 0; j < segs; j += 1) {
      indices.push(rearCenterIdx, j + 1, j);
    }

    // Front cap (-Z normal)
    const frontRingOffset = (zStations.length - 1) * rowStride;
    const frontCenterIdx = positions.length / 3;
    positions.push(0, noseLen > 0 ? noseTipY : (roofY0 + skirtY0) * 0.5, zFrontTip);
    uvs.push(1, 0.35);
    for (let j = 0; j < segs; j += 1) {
      indices.push(frontCenterIdx, frontRingOffset + j, frontRingOffset + j + 1);
    }

    const geom = new THREE.BufferGeometry();
    geom.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
    geom.setAttribute('uv', new THREE.Float32BufferAttribute(uvs, 2));
    geom.setIndex(indices);
    geom.computeVertexNormals();
    return geom;
  }

  function addRoofHvacPods(THREE, group, zOffsets) {
    const podMat = new THREE.MeshStandardMaterial({
      color: 0xcbd5e1,
      metalness: 0.45,
      roughness: 0.32,
    });
    const grilleMat = new THREE.MeshStandardMaterial({
      color: 0x334155,
      metalness: 0.4,
      roughness: 0.5,
    });
    for (const zPos of zOffsets) {
      const pod = new THREE.Mesh(new THREE.BoxGeometry(0.095, 0.020, 0.150), podMat);
      pod.position.set(0, 0.189, zPos);
      pod.castShadow = true;
      group.add(pod);

      const grille = new THREE.Mesh(new THREE.BoxGeometry(0.058, 0.007, 0.116), grilleMat);
      grille.position.set(0, 0.201, zPos);
      group.add(grille);
    }
  }

  function addPantograph(THREE, group, zPos) {
    const pantoGroup = new THREE.Group();
    pantoGroup.position.set(0, 0.190, zPos);

    const insMat = new THREE.MeshStandardMaterial({ color: 0xf1f5f9, roughness: 0.35, metalness: 0.1 });
    const metalMat = new THREE.MeshStandardMaterial({ color: 0x94a3b8, metalness: 0.78, roughness: 0.22 });
    const copperMat = new THREE.MeshStandardMaterial({ color: 0xd97706, metalness: 0.85, roughness: 0.25 });

    for (const dx of [-0.031, 0.031]) {
      for (const dz of [-0.037, 0.037]) {
        const ins = new THREE.Mesh(new THREE.CylinderGeometry(0.0051, 0.0068, 0.0136, 8), insMat);
        ins.position.set(dx, 0.0068, dz);
        pantoGroup.add(ins);
      }
    }

    const baseFrame = new THREE.Mesh(new THREE.BoxGeometry(0.068, 0.0068, 0.085), metalMat);
    baseFrame.position.set(0, 0.0153, 0);
    pantoGroup.add(baseFrame);

    const lowerArm = new THREE.Mesh(new THREE.BoxGeometry(0.0085, 0.0085, 0.075), metalMat);
    lowerArm.position.set(0, 0.0306, 0.0102);
    lowerArm.rotation.x = -0.35;
    pantoGroup.add(lowerArm);

    const upperArm = new THREE.Mesh(new THREE.BoxGeometry(0.0068, 0.0068, 0.075), metalMat);
    upperArm.position.set(0, 0.0476, -0.0068);
    upperArm.rotation.x = 0.28;
    pantoGroup.add(upperArm);

    const collectorBow = new THREE.Mesh(new THREE.BoxGeometry(0.099, 0.0068, 0.0153), copperMat);
    collectorBow.position.set(0, 0.0595, 0.0238);
    collectorBow.castShadow = true;
    pantoGroup.add(collectorBow);

    group.add(pantoGroup);
  }

  function buildFuxingCR400AFConsist(THREE) {
    const consistGroup = new THREE.Group();
    const bodyLen = TRAIN.pitch - TRAIN.gap;
    const { noseLen } = TRAIN;
    const shoulderZ = -bodyLen * 0.14;
    const lampZ = shoulderZ - 0.79 * (shoulderZ + bodyLen * 0.5 + noseLen * 0.36);
    const headTex = createFuxingTexture(THREE, true);
    const midTex = createFuxingTexture(THREE, false);

    const headMat = new THREE.MeshStandardMaterial({
      map: headTex,
      metalness: 0.40,
      roughness: 0.26,
      envMapIntensity: 0.92,
    });
    const midMat = new THREE.MeshStandardMaterial({
      map: midTex,
      metalness: 0.40,
      roughness: 0.26,
      envMapIntensity: 0.92,
    });

    const headGeom = buildCR400AFHullGeometry(THREE, { bodyLen, noseLen });
    const midGeom = buildCR400AFHullGeometry(THREE, { bodyLen, noseLen: 0 });
    const gangwayMat = new THREE.MeshStandardMaterial({
      color: 0x111827,
      metalness: 0.15,
      roughness: 0.78,
    });

    const headlightMat = new THREE.MeshStandardMaterial({
      color: 0xfffbeb,
      emissive: 0xfef3c7,
      emissiveIntensity: 1.4,
      roughness: 0.15,
    });
    const taillightMat = new THREE.MeshStandardMaterial({
      color: 0xff2233,
      emissive: 0xef4444,
      emissiveIntensity: 1.2,
      roughness: 0.2,
    });

    const carKinds = ['lead', 'mid', 'panto', 'mid', 'panto', 'mid', 'tail'];
    const cars = carKinds.map((kind) => {
      const carGroup = new THREE.Group();
      const shell = new THREE.Group();
      shell.scale.set(TRAIN.widthScale, TRAIN.heightScale, 1);
      if (kind === 'lead' || kind === 'tail') {
        const hull = new THREE.Mesh(headGeom, headMat);
        hull.castShadow = true;
        hull.receiveShadow = true;
        shell.add(hull);

        addRoofHvacPods(THREE, shell, [0.06]);

        const lampMat = kind === 'lead' ? headlightMat : taillightMat;
        for (const sx of [-0.034, 0.034]) {
          const lamp = new THREE.Mesh(new THREE.BoxGeometry(0.017, 0.0085, 0.022), lampMat);
          lamp.position.set(sx, 0.0612, lampZ);
          lamp.rotation.y = sx > 0 ? -0.35 : 0.35;
          shell.add(lamp);
        }

        if (kind === 'tail') {
          shell.rotation.y = Math.PI;
        }
      } else {
        const hull = new THREE.Mesh(midGeom, midMat);
        hull.castShadow = true;
        hull.receiveShadow = true;
        shell.add(hull);
        if (kind === 'panto') addPantograph(THREE, shell, 0.0);
        else addRoofHvacPods(THREE, shell, [0]);
      }
      carGroup.add(shell);
      consistGroup.add(carGroup);
      return carGroup;
    });

    // Round bellows on each shared joint: they close the gap at any bend angle.
    const gangwayGeom = new THREE.CylinderGeometry(0.05, 0.05, 0.105, 20);
    const gangways = carKinds.slice(1).map(() => {
      const gangway = new THREE.Mesh(gangwayGeom, gangwayMat);
      gangway.castShadow = true;
      gangway.receiveShadow = true;
      consistGroup.add(gangway);
      return gangway;
    });

    function updateArticulation({ cars: placed, joints }) {
      cars.forEach((car, i) => {
        car.position.set(placed[i].x, 0, placed[i].z);
        car.rotation.set(0, -placed[i].headingDeg * DEG, 0);
      });
      gangways.forEach((gangway, i) => gangway.position.set(joints[i + 1].x, 0.082, joints[i + 1].z));
    }

    return { consistGroup, updateArticulation };
  }

  function buildLoftedProfileGeometry(THREE, stations, { segs = 28, pW = 0.62, pH = 0.72, topTaper = 0.12 } = {}) {
    const positions = [];
    const uvs = [];
    const indices = [];

    const first = stations[0];
    const last = stations[stations.length - 1];
    const zSpan = Math.max(0.001, first.z - last.z);
    let minBot = Infinity;
    let maxTop = -Infinity;
    for (const st of stations) {
      minBot = Math.min(minBot, st.botY);
      maxTop = Math.max(maxTop, st.topY);
    }
    const ySpan = Math.max(0.001, maxTop - minBot);

    for (let r = 0; r < stations.length; r += 1) {
      const st = stations[r];
      const u = clamp((first.z - st.z) / zSpan, 0, 1);
      const midY = (st.topY + st.botY) * 0.5;
      const halfH = Math.max(0.001, (st.topY - st.botY) * 0.5);

      for (let j = 0; j <= segs; j += 1) {
        const theta = (j / segs) * Math.PI * 2;
        const sinT = Math.sin(theta);
        const cosT = Math.cos(theta);
        const taper = cosT > 0 ? 1 - (st.topTaper !== undefined ? st.topTaper : topTaper) * Math.pow(cosT, 1.35) : 1;
        const px = st.hw * taper * Math.sign(sinT) * Math.pow(Math.abs(sinT), st.pW || pW);
        const py = midY + halfH * Math.sign(cosT) * Math.pow(Math.abs(cosT), st.pH || pH);
        positions.push(px, py, st.z);

        let v = clamp((py - minBot) / ySpan, 0, 1);
        if (cosT > 0.45) {
          v = clamp(0.74 + ((cosT - 0.45) / 0.55) * 0.26, 0.74, 1.0);
        } else if (cosT < -0.5) {
          v = 0.05;
        }
        uvs.push(u, v);
      }
    }

    const rowStride = segs + 1;
    for (let r = 0; r < stations.length - 1; r += 1) {
      for (let j = 0; j < segs; j += 1) {
        const a = r * rowStride + j;
        const b = r * rowStride + (j + 1);
        const c = (r + 1) * rowStride + j;
        const d = (r + 1) * rowStride + (j + 1);
        indices.push(a, b, c);
        indices.push(c, b, d);
      }
    }

    const rearIdx = positions.length / 3;
    positions.push(0, (first.topY + first.botY) * 0.5, first.z);
    uvs.push(0, 0.38);
    for (let j = 0; j < segs; j += 1) indices.push(rearIdx, j + 1, j);

    const frontOffset = (stations.length - 1) * rowStride;
    const frontIdx = positions.length / 3;
    positions.push(0, (last.topY + last.botY) * 0.5, last.z);
    uvs.push(1, 0.38);
    for (let j = 0; j < segs; j += 1) indices.push(frontIdx, frontOffset + j, frontOffset + j + 1);

    const geom = new THREE.BufferGeometry();
    geom.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
    geom.setAttribute('uv', new THREE.Float32BufferAttribute(uvs, 2));
    geom.setIndex(indices);
    geom.computeVertexNormals();
    return geom;
  }

  function createSUVBodyTexture(THREE) {
    const W = 1024;
    const H = 512;
    const canvas = document.createElement('canvas');
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext('2d');
    const yOf = (v) => (1 - v) * H;

    // Rich Metallic Sapphire-Blue automotive clearcoat (ZERO white!)
    const paintGrad = ctx.createLinearGradient(0, 0, 0, H);
    paintGrad.addColorStop(0.0, '#1E40AF');
    paintGrad.addColorStop(0.14, '#3B82F6');
    paintGrad.addColorStop(0.32, '#2563EB');
    paintGrad.addColorStop(0.70, '#1D4ED8');
    paintGrad.addColorStop(0.86, '#1E293B');
    paintGrad.addColorStop(1.0, '#0F172A');
    ctx.fillStyle = paintGrad;
    ctx.fillRect(0, 0, W, H);

    // Sculpted subtle hood character lines on front deck (u = 0.66..0.95)
    ctx.strokeStyle = 'rgba(147, 197, 253, 0.42)';
    ctx.lineWidth = 3;
    for (const vLine of [0.80, 0.90]) {
      ctx.beginPath();
      ctx.moveTo(W * 0.66, yOf(vLine));
      ctx.lineTo(W * 0.93, yOf(vLine + (vLine > 0.85 ? -0.015 : 0.015)));
      ctx.stroke();
    }

    // Subtle brushed beltline accent trim along side flanks
    ctx.fillStyle = 'rgba(203, 213, 225, 0.55)';
    ctx.fillRect(W * 0.08, yOf(0.58), W * 0.82, 4);

    // Lower matte graphite rock-cladding skirt
    ctx.fillStyle = '#111827';
    ctx.fillRect(0, yOf(0.24), W, H - yOf(0.24));

    const tex = new THREE.CanvasTexture(canvas);
    tex.colorSpace = THREE.SRGBColorSpace;
    tex.anisotropy = 4;
    tex.needsUpdate = true;
    return tex;
  }

  function createSUVCabinTexture(THREE) {
    const W = 1024;
    const H = 512;
    const canvas = document.createElement('canvas');
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext('2d');
    const yOf = (v) => (1 - v) * H;

    // Base metallic Sapphire Blue body-colored pillars & roof crown
    const roofGrad = ctx.createLinearGradient(0, 0, 0, yOf(0.68));
    roofGrad.addColorStop(0.0, '#3B82F6');
    roofGrad.addColorStop(0.5, '#2563EB');
    roofGrad.addColorStop(1.0, '#1D4ED8');
    ctx.fillStyle = roofGrad;
    ctx.fillRect(0, 0, W, H);

    // Side dark automotive glass band (u = 0.08..0.84, v = 0.18..0.72)
    ctx.fillStyle = '#08101E';
    ctx.fillRect(W * 0.08, yOf(0.71), W * 0.76, yOf(0.18) - yOf(0.71));

    // Painted B-pillar and C-pillar separating front, mid, rear side windows
    ctx.fillStyle = '#1E40AF';
    ctx.fillRect(W * 0.34, yOf(0.74), W * 0.048, yOf(0.16) - yOf(0.74));
    ctx.fillRect(W * 0.59, yOf(0.74), W * 0.055, yOf(0.16) - yOf(0.74));

    // Narrow dark rear hatch window glass tucked below roof spoiler (u = 0.015..0.115), framed cleanly by wide Sapphire-Blue D-pillars on sides (v < 0.76)
    const rearGlass = ctx.createLinearGradient(0, yOf(0.92), 0, yOf(0.76));
    rearGlass.addColorStop(0, '#0F1B2E');
    rearGlass.addColorStop(1, '#08101E');
    ctx.fillStyle = rearGlass;
    ctx.fillRect(W * 0.02, yOf(0.91), W * 0.095, yOf(0.73) - yOf(0.91));

    // Prominent raked front windshield glass (u = 0.75..0.975) with crisp A-pillar borders
    const frontGlass = ctx.createLinearGradient(W * 0.75, 0, W * 0.97, 0);
    frontGlass.addColorStop(0, '#0B1628');
    frontGlass.addColorStop(0.5, '#1B3152');
    frontGlass.addColorStop(1, '#08101E');
    ctx.fillStyle = frontGlass;
    ctx.fillRect(W * 0.755, yOf(0.92), W * 0.215, yOf(0.26) - yOf(0.92));

    // Clean Metallic Sapphire-Blue solid painted roof crown over u = 0.125..0.750 (ZERO sunroof, ZERO roof box!)
    const solidRoofGrad = ctx.createLinearGradient(W * 0.125, 0, W * 0.750, yOf(0.72));
    solidRoofGrad.addColorStop(0.0, '#1D4ED8');
    solidRoofGrad.addColorStop(0.5, '#3B82F6');
    solidRoofGrad.addColorStop(1.0, '#1E40AF');
    ctx.fillStyle = solidRoofGrad;
    ctx.fillRect(W * 0.125, 0, W * 0.625, yOf(0.725));

    // Delicate roof side trim highlight
    ctx.fillStyle = 'rgba(147, 197, 253, 0.35)';
    ctx.fillRect(W * 0.13, yOf(0.735), W * 0.615, 3);

    const tex = new THREE.CanvasTexture(canvas);
    tex.colorSpace = THREE.SRGBColorSpace;
    tex.anisotropy = 4;
    tex.needsUpdate = true;
    return tex;
  }

  function buildModernTouringSUV(THREE) {
    // Sleek sculpted Metallic Sapphire-Blue SUV (~0.64 world units = half size, NO white, NO solar-panel roof box)
    // Forward = -Z, Rear = +Z, Up = +Y
    const suv = new THREE.Group();

    const bodyMat = new THREE.MeshStandardMaterial({
      map: createSUVBodyTexture(THREE),
      metalness: 0.58,
      roughness: 0.20,
      envMapIntensity: 1.0,
    });
    const cabinMat = new THREE.MeshStandardMaterial({
      map: createSUVCabinTexture(THREE),
      metalness: 0.55,
      roughness: 0.18,
      envMapIntensity: 1.0,
    });
    const solidBlueMat = new THREE.MeshStandardMaterial({
      color: 0x2563eb,
      metalness: 0.58,
      roughness: 0.20,
      envMapIntensity: 1.0,
    });
    const trimMat = new THREE.MeshStandardMaterial({
      color: 0x111827,
      metalness: 0.30,
      roughness: 0.55,
    });
    const chromeMat = new THREE.MeshStandardMaterial({
      color: 0xcbd5e1,
      metalness: 0.85,
      roughness: 0.18,
    });
    const tireMat = new THREE.MeshStandardMaterial({
      color: 0x0f172a,
      metalness: 0.1,
      roughness: 0.82,
    });
    const drlMat = new THREE.MeshStandardMaterial({
      color: 0xffffff,
      emissive: 0xfef3c7,
      emissiveIntensity: 1.35,
      roughness: 0.15,
    });
    const tailLedMat = new THREE.MeshStandardMaterial({
      color: 0xff2233,
      emissive: 0xef4444,
      emissiveIntensity: 1.2,
      roughness: 0.2,
    });

    const bodyStations = [
      { z: 0.318, hw: 0.114, topY: 0.132, botY: 0.054 },
      { z: 0.292, hw: 0.138, topY: 0.150, botY: 0.044 },
      { z: 0.210, hw: 0.146, topY: 0.156, botY: 0.040 },
      { z: 0.080, hw: 0.142, topY: 0.154, botY: 0.040 },
      { z: -0.095, hw: 0.142, topY: 0.152, botY: 0.040 },
      { z: -0.205, hw: 0.145, topY: 0.146, botY: 0.040 },
      { z: -0.275, hw: 0.134, topY: 0.136, botY: 0.044 },
      { z: -0.308, hw: 0.118, topY: 0.124, botY: 0.050 },
      { z: -0.322, hw: 0.102, topY: 0.110, botY: 0.056 },
    ];
    const lowerHull = new THREE.Mesh(
      buildLoftedProfileGeometry(THREE, bodyStations, { segs: 28, pW: 0.56, pH: 0.70, topTaper: 0.10 }),
      bodyMat
    );
    lowerHull.castShadow = true;
    lowerHull.receiveShadow = true;
    suv.add(lowerHull);

    // Classic balanced SUV greenhouse extending cleanly back to tailgate & up to sculpted hood cowl
    const cabinStations = [
      { z: 0.294, hw: 0.124, topY: 0.156, botY: 0.132, topTaper: 0.12 },
      { z: 0.265, hw: 0.121, topY: 0.198, botY: 0.138, topTaper: 0.12 },
      { z: 0.230, hw: 0.117, topY: 0.222, botY: 0.142, topTaper: 0.12 },
      { z: 0.140, hw: 0.118, topY: 0.226, botY: 0.144, topTaper: 0.12 },
      { z: 0.030, hw: 0.118, topY: 0.226, botY: 0.144, topTaper: 0.12 },
      { z: -0.045, hw: 0.116, topY: 0.220, botY: 0.142, topTaper: 0.12 },
      { z: -0.095, hw: 0.121, topY: 0.186, botY: 0.138, topTaper: 0.12 },
      { z: -0.140, hw: 0.126, topY: 0.150, botY: 0.132, topTaper: 0.10 },
    ];
    const cabinHull = new THREE.Mesh(
      buildLoftedProfileGeometry(THREE, cabinStations, { segs: 28, pW: 0.58, pH: 0.74, topTaper: 0.12 }),
      cabinMat
    );
    cabinHull.castShadow = true;
    cabinHull.receiveShadow = true;
    suv.add(cabinHull);

    // Subtle body-colored rear roof spoiler lip & tiny shark-fin antenna
    const spoiler = new THREE.Mesh(new THREE.BoxGeometry(0.194, 0.012, 0.030), solidBlueMat);
    spoiler.position.set(0, 0.219, 0.238);
    spoiler.rotation.x = 0.06;
    suv.add(spoiler);

    const sharkFin = new THREE.Mesh(new THREE.BoxGeometry(0.010, 0.014, 0.032), solidBlueMat);
    sharkFin.position.set(0, 0.229, 0.175);
    suv.add(sharkFin);

    // Dark front grille + visible warm-white swept LED DRL headlights along front upper corners
    const grille = new THREE.Mesh(new THREE.BoxGeometry(0.132, 0.034, 0.014), trimMat);
    grille.position.set(0, 0.098, -0.318);
    suv.add(grille);

    for (const sx of [-0.082, 0.082]) {
      const hLamp = new THREE.Mesh(new THREE.BoxGeometry(0.042, 0.014, 0.022), drlMat);
      hLamp.position.set(sx, 0.120, -0.298);
      hLamp.rotation.y = sx > 0 ? -0.34 : 0.34;
      suv.add(hLamp);
    }

    // Rear full-width crimson LED taillight strip
    const tailBar = new THREE.Mesh(new THREE.BoxGeometry(0.198, 0.014, 0.016), tailLedMat);
    tailBar.position.set(0, 0.128, 0.312);
    suv.add(tailBar);

    // Body-colored aerodynamic side mirrors
    for (const mx of [-0.148, 0.148]) {
      const mirror = new THREE.Mesh(new THREE.BoxGeometry(0.026, 0.015, 0.024), solidBlueMat);
      mirror.position.set(mx, 0.156, -0.105);
      mirror.rotation.y = mx > 0 ? -0.22 : 0.22;
      mirror.castShadow = true;
      suv.add(mirror);
    }

    // 4 SUV wheels + brushed alloy rims
    const wheelGeom = new THREE.CylinderGeometry(0.054, 0.054, 0.034, 18);
    wheelGeom.rotateZ(Math.PI / 2);
    const rimGeom = new THREE.CylinderGeometry(0.033, 0.033, 0.037, 14);
    rimGeom.rotateZ(Math.PI / 2);

    for (const wz of [-0.198, 0.192]) {
      for (const wx of [-0.128, 0.128]) {
        const tire = new THREE.Mesh(wheelGeom, tireMat);
        tire.position.set(wx, 0.054, wz);
        tire.castShadow = true;
        suv.add(tire);

        const rim = new THREE.Mesh(rimGeom, chromeMat);
        rim.position.set(wx, 0.054, wz);
        suv.add(rim);
      }
    }

    return suv;
  }

  function createAirlinerFuselageTexture(THREE) {
    // u runs tail (0) -> nose (1); v runs belly (0) -> crown (1). CanvasTexture flips Y,
    // so canvas row = (1 - v) * H.
    const W = 1024;
    const H = 256;
    const canvas = document.createElement('canvas');
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext('2d');
    const row = (v) => (1 - v) * H;

    ctx.fillStyle = '#f1f5f9';
    ctx.fillRect(0, 0, W, H);

    // Light grey belly
    ctx.fillStyle = '#cbd5e1';
    ctx.fillRect(0, row(0.30), W, H - row(0.30));

    // Royal-blue cheatline sweeping up into the tail
    const grad = ctx.createLinearGradient(0, 0, W, 0);
    grad.addColorStop(0, '#1d4ed8');
    grad.addColorStop(1, '#38bdf8');
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.moveTo(0, row(0.62));
    ctx.lineTo(W * 0.22, row(0.47));
    ctx.lineTo(W * 0.92, row(0.47));
    ctx.lineTo(W * 0.92, row(0.42));
    ctx.lineTo(W * 0.22, row(0.42));
    ctx.lineTo(0, row(0.50));
    ctx.closePath();
    ctx.fill();

    // Passenger window row
    ctx.fillStyle = '#1e293b';
    for (let x = W * 0.16; x < W * 0.86; x += 11) {
      ctx.fillRect(x, row(0.60), 5, 6);
    }

    // Cockpit windscreen
    ctx.fillStyle = '#0f172a';
    ctx.fillRect(W * 0.945, row(0.70), W * 0.03, 10);

    const tex = new THREE.CanvasTexture(canvas);
    tex.colorSpace = THREE.SRGBColorSpace;
    tex.anisotropy = 4;
    return tex;
  }

  // Flat planform (x = span, y = forward) extruded upward by `thickness`.
  // Rotating -90deg about X maps shape y -> world -Z (forward) and depth -> world +Y.
  function buildPlanformGeometry(THREE, points, thickness) {
    const shape = new THREE.Shape(points.map(([x, y]) => new THREE.Vector2(x, y)));
    const geom = new THREE.ExtrudeGeometry(shape, { depth: thickness, bevelEnabled: false });
    geom.rotateX(-Math.PI / 2);
    geom.translate(0, -thickness / 2, 0);
    return geom;
  }

  function buildWidebodyAirliner(THREE) {
    // Twin-engine widebody, ~6.7 units nose-to-tail and ~6.5 span (1:10 of a 67 m airliner).
    // Forward = -Z, Rear = +Z, Up = +Y, matching the SUV and train builders.
    const plane = new THREE.Group();

    const fuselageMat = new THREE.MeshStandardMaterial({
      map: createAirlinerFuselageTexture(THREE),
      metalness: 0.35,
      roughness: 0.32,
      envMapIntensity: 0.9,
    });
    const wingMat = new THREE.MeshStandardMaterial({
      color: 0xd7dee8,
      metalness: 0.5,
      roughness: 0.3,
      envMapIntensity: 0.9,
    });
    const tailMat = new THREE.MeshStandardMaterial({
      color: 0x2563eb,
      metalness: 0.42,
      roughness: 0.26,
      envMapIntensity: 0.9,
    });
    const nacelleMat = new THREE.MeshStandardMaterial({
      color: 0xe2e8f0,
      metalness: 0.6,
      roughness: 0.22,
      envMapIntensity: 0.9,
    });
    const intakeMat = new THREE.MeshStandardMaterial({
      color: 0x1e293b,
      metalness: 0.4,
      roughness: 0.5,
    });

    // Fuselage: round cross-section (pW = pH = 1) with upswept tail cone and rounded nose.
    const fuselageStations = [
      { z: 3.35, hw: 0.04, topY: 0.80, botY: 0.72 },
      { z: 3.0, hw: 0.11, topY: 0.84, botY: 0.58 },
      { z: 2.4, hw: 0.21, topY: 0.86, botY: 0.42 },
      { z: 1.6, hw: 0.29, topY: 0.87, botY: 0.29 },
      { z: 0.0, hw: 0.30, topY: 0.87, botY: 0.27 },
      { z: -2.2, hw: 0.30, topY: 0.87, botY: 0.27 },
      { z: -2.8, hw: 0.27, topY: 0.84, botY: 0.30 },
      { z: -3.15, hw: 0.18, topY: 0.75, botY: 0.35 },
      { z: -3.35, hw: 0.06, topY: 0.61, botY: 0.45 },
    ];
    const fuselage = new THREE.Mesh(
      buildLoftedProfileGeometry(THREE, fuselageStations, { segs: 32, pW: 1, pH: 1, topTaper: 0 }),
      fuselageMat
    );
    plane.add(fuselage);

    // Swept low wings with slight dihedral. Planform y is forward (= -world Z).
    const wingPlanform = [
      [0.2, 0.55],
      [3.25, -1.3],
      [3.25, -1.6],
      [0.2, -0.85],
    ];
    for (const side of [1, -1]) {
      const pts = wingPlanform.map(([x, y]) => [x * side, y]);
      const wing = new THREE.Mesh(buildPlanformGeometry(THREE, pts, 0.07), wingMat);
      wing.position.y = 0.36;
      wing.rotation.z = side * 5 * DEG;
      plane.add(wing);

      // Raked winglet
      const winglet = new THREE.Mesh(new THREE.BoxGeometry(0.03, 0.32, 0.26), tailMat);
      winglet.position.set(side * 3.24, 0.36 + 3.25 * Math.tan(5 * DEG) + 0.14, 1.48);
      winglet.rotation.z = -side * 12 * DEG;
      plane.add(winglet);

      // Engine nacelle hung forward of the leading edge
      const nacelle = new THREE.Mesh(new THREE.CylinderGeometry(0.14, 0.17, 0.78, 24), nacelleMat);
      nacelle.rotation.x = Math.PI / 2;
      nacelle.position.set(side * 1.15, 0.2, -0.22);
      plane.add(nacelle);

      const intake = new THREE.Mesh(new THREE.CircleGeometry(0.15, 24), intakeMat);
      intake.position.set(side * 1.15, 0.2, -0.612);
      intake.rotation.y = Math.PI;
      plane.add(intake);

      const pylon = new THREE.Mesh(new THREE.BoxGeometry(0.05, 0.2, 0.5), wingMat);
      pylon.position.set(side * 1.15, 0.34, -0.08);
      plane.add(pylon);
    }

    // Horizontal stabilizers
    const stabPlanform = [
      [0.05, -2.75],
      [1.2, -3.35],
      [1.2, -3.55],
      [0.05, -3.4],
    ];
    for (const side of [1, -1]) {
      const pts = stabPlanform.map(([x, y]) => [x * side, y]);
      const stab = new THREE.Mesh(buildPlanformGeometry(THREE, pts, 0.05), wingMat);
      stab.position.y = 0.74;
      stab.rotation.z = side * 6 * DEG;
      plane.add(stab);
    }

    // Vertical fin: shape x = -world Z, shape y = world Y, extruded across X.
    const finShape = new THREE.Shape([
      new THREE.Vector2(-2.05, 0.8),
      new THREE.Vector2(-3.3, 0.8),
      new THREE.Vector2(-3.38, 2.0),
      new THREE.Vector2(-2.98, 2.0),
    ]);
    const finGeom = new THREE.ExtrudeGeometry(finShape, { depth: 0.06, bevelEnabled: false });
    finGeom.rotateY(Math.PI / 2);
    finGeom.translate(-0.03, 0, 0);
    plane.add(new THREE.Mesh(finGeom, tailMat));

    return plane;
  }

  // A generic white cruise ship, bow towards -Z and waterline at y = 0. No shipping line's design or colours.
  function buildCruiseShip(THREE) {
    const paint = (color, roughness = 0.45) => new THREE.MeshStandardMaterial({ color, roughness, metalness: 0.05 });
    const white = paint(0xf8fafc);
    const navy = paint(0x1e3a5f);
    const glass = paint(0x1f6f9f, 0.2);
    const gold = paint(0xf59e0b);
    const ship = new THREE.Group();

    // A deck outline: x is half the beam, -z is the bow.
    function slab(halfBeam, bowZ, sternZ, baseY, height, material) {
      const shape = new THREE.Shape();
      shape.moveTo(-halfBeam, -sternZ);
      shape.lineTo(halfBeam, -sternZ);
      shape.lineTo(halfBeam, -bowZ - (sternZ - bowZ) * 0.28);
      shape.quadraticCurveTo(halfBeam * 0.75, -bowZ - 0.25, 0, -bowZ);
      shape.quadraticCurveTo(-halfBeam * 0.75, -bowZ - 0.25, -halfBeam, -bowZ - (sternZ - bowZ) * 0.28);
      shape.closePath();
      const geometry = new THREE.ExtrudeGeometry(shape, { depth: height, bevelEnabled: false });
      geometry.rotateX(-Math.PI / 2);
      const mesh = new THREE.Mesh(geometry, material);
      mesh.position.y = baseY;
      ship.add(mesh);
    }

    function box(width, height, depth, x, y, z, material) {
      const mesh = new THREE.Mesh(new THREE.BoxGeometry(width, height, depth), material);
      mesh.position.set(x, y, z);
      ship.add(mesh);
    }

    slab(0.5, -3.0, 2.6, 0, 0.18, navy);
    slab(0.52, -3.0, 2.6, 0.18, 0.34, white);
    for (let deck = 0; deck < 5; deck += 1) {
      const y = 0.52 + deck * 0.17;
      slab(0.46 - deck * 0.015, -2.25 + deck * 0.14, 2.35 - deck * 0.08, y, 0.07, glass);
      slab(0.5 - deck * 0.015, -2.3 + deck * 0.14, 2.4 - deck * 0.08, y + 0.07, 0.1, white);
    }
    box(0.72, 0.18, 0.42, 0, 1.46, -1.45, white);
    box(0.26, 0.02, 1.6, 0, 1.38, 0.1, glass);
    box(0.3, 0.46, 0.5, 0, 1.6, 1.35, white);
    box(0.32, 0.12, 0.52, 0, 1.78, 1.35, gold);
    return ship;
  }

  // Custom GLB models keep their own textures; only tune reflections to the scene IBL.
  function calibrateMaterial(mat) {
    if (!mat) return mat;
    if ('envMapIntensity' in mat) mat.envMapIntensity = 0.82;
    mat.needsUpdate = true;
    return mat;
  }

  async function create(container, route) {
    try {
      const THREE = await import('three');
      const { GLTFLoader } = await import('three/addons/loaders/GLTFLoader.js');
      const { RoomEnvironment } = await import('three/addons/environments/RoomEnvironment.js');

      const canvas = document.createElement('canvas');
      canvas.className = 'vehicle-3d-canvas';
      canvas.style.width = `${CANVAS_SIZE_PX}px`;
      canvas.style.height = `${CANVAS_SIZE_PX}px`;
      canvas.style.display = 'none';
      container.appendChild(canvas);

      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const renderer = new THREE.WebGLRenderer({
        canvas,
        alpha: true,
        antialias: true,
        preserveDrawingBuffer: true,
        powerPreference: 'high-performance',
      });
      renderer.setPixelRatio(dpr);
      renderer.setSize(CANVAS_SIZE_PX, CANVAS_SIZE_PX, false);
      renderer.outputColorSpace = THREE.SRGBColorSpace;
      renderer.toneMapping = THREE.ACESFilmicToneMapping;
      renderer.toneMappingExposure = 0.88;
      renderer.shadowMap.enabled = true;
      renderer.shadowMap.type = THREE.PCFSoftShadowMap;

      const scene = new THREE.Scene();
      const pmrem = new THREE.PMREMGenerator(renderer);
      const envTex = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
      scene.environment = envTex;

      const hemiLight = new THREE.HemisphereLight(0xcbd5e1, 0x1e293b, 0.72);
      scene.add(hemiLight);

      const keyLight = new THREE.DirectionalLight(0xfff2dc, 1.75);
      keyLight.position.set(8, 13, 6);
      keyLight.castShadow = true;
      keyLight.shadow.mapSize.set(1024, 1024);
      keyLight.shadow.camera.left = -3.8;
      keyLight.shadow.camera.right = 3.8;
      keyLight.shadow.camera.top = 3.8;
      keyLight.shadow.camera.bottom = -3.8;
      keyLight.shadow.camera.near = 1;
      keyLight.shadow.camera.far = 32;
      keyLight.shadow.bias = -0.0005;
      keyLight.shadow.radius = 3.5;
      scene.add(keyLight);

      const rimLight = new THREE.DirectionalLight(0x93c5fd, 0.55);
      rimLight.position.set(-5, 3, -5);
      scene.add(rimLight);

      const camera = new THREE.PerspectiveCamera(26, 1, 0.1, 100);

      const shadowCatcher = new THREE.Mesh(
        new THREE.PlaneGeometry(12, 12),
        new THREE.ShadowMaterial({ opacity: 0.42 })
      );
      shadowCatcher.rotation.x = -Math.PI / 2;
      shadowCatcher.position.y = 0.0;
      shadowCatcher.receiveShadow = true;
      scene.add(shadowCatcher);

      const vehicleGroup = new THREE.Group();
      scene.add(vehicleGroup);

      const meshPivot = new THREE.Group();
      vehicleGroup.add(meshPivot);

      const loader = new GLTFLoader();
      const loadedModels = new Map();

      // Scale a model so its longest side matches the mode's on-screen size, sit it on
      // the shadow catcher, and wrap it in a yaw correction so heading 0 faces -Z.
      function normalizeModel(mode, raw, yawOffsetDeg) {
        raw.updateMatrixWorld(true);
        const box = new THREE.Box3().setFromObject(raw);
        const size = new THREE.Vector3();
        const center = new THREE.Vector3();
        box.getSize(size);
        box.getCenter(center);

        const maxDim = Math.max(size.x, size.y, size.z) || 1;
        const targetSize = 2.2 * (MODE_SCALE[mode] || 1);
        const normScale = targetSize / maxDim;

        const normGroup = new THREE.Group();
        raw.position.set(-center.x * normScale, -box.min.y * normScale, -center.z * normScale);
        raw.scale.multiplyScalar(normScale);
        normGroup.add(raw);

        const yawWrapper = new THREE.Group();
        yawWrapper.rotation.y = (yawOffsetDeg || 0) * DEG;
        yawWrapper.add(normGroup);

        yawWrapper.traverse((obj) => {
          if (obj.isMesh) {
            obj.frustumCulled = false;
            obj.castShadow = true;
            obj.receiveShadow = true;
          }
        });
        return yawWrapper;
      }

      function prepareLoadedModel(gltf) {
        const raw = gltf.scene || gltf.scenes[0];
        raw.traverse((obj) => {
          if (obj.isMesh && obj.material) {
            const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
            mats.forEach((m) => calibrateMaterial(m));
          }
        });
        return raw;
      }

      async function loadModeModel(mode, url, yawDeg) {
        const raw = prepareLoadedModel(await loader.loadAsync(url));
        return normalizeModel(mode, raw, yawDeg ?? MODEL_YAW_OFFSET_DEG[mode]);
      }

      // Procedural airliner by default; authored facing -Z, so no yaw correction.
      loadedModels.set('plane', normalizeModel('plane', buildWidebodyAirliner(THREE), 0));

      // The bundled GLB is the default ship. The lightweight procedural ship remains
      // available when that local asset cannot be read.
      loadedModels.set('ship', normalizeModel('ship', buildCruiseShip(THREE), 0));
      try {
        const bundled = prepareLoadedModel(await loader.loadAsync(BUNDLED_SHIP_URL));
        loadedModels.set('ship', normalizeModel('ship', bundled, 0));
      } catch (err) {
        console.warn(`[TravelMapVehicle3D] Could not load ${BUNDLED_SHIP_URL}; using the procedural ship:`, err && err.message ? err.message : err);
      }

      // A leg's custom modelUrl replaces the procedural plane or ship. A failed load keeps the
      // procedural model instead of dropping every vehicle back to SVG.
      const customUrls = new Map();
      for (const leg of route.legs || []) {
        if (leg.modelUrl && leg.mode && leg.mode !== 'train' && leg.mode !== 'car') {
          customUrls.set(leg.mode, { url: leg.modelUrl, yawDeg: leg.modelYawDeg });
        }
      }
      await Promise.all(
        Array.from(customUrls.entries()).map(async ([mode, { url, yawDeg }]) => {
          try {
            loadedModels.set(mode, await loadModeModel(mode, url, yawDeg));
          } catch (err) {
            console.warn(`[TravelMapVehicle3D] Could not load ${url}; using built-in ${mode}:`, err && err.message ? err.message : err);
          }
        })
      );

      const fuxingConsist = buildFuxingCR400AFConsist(THREE);
      loadedModels.set('train', fuxingConsist.consistGroup);
      loadedModels.set('car', buildModernTouringSUV(THREE));

      let activeMode = null;

      function render({
        x = 0,
        y = 0,
        mode = 'car',
        headingDeg = 0,
        pitchDeg = 0,
        altitudeNorm = 0,
        cameraTiltDeg = 46,
        train = null,
        opacity = 1,
        animScale = 1,
        liftOffset = 0,
        visible = true,
      }) {
        const safeOpacity = clamp(opacity, 0, 1);
        const safeAnimScale = clamp(animScale, 0.2, 1.5);
        if (!visible || safeOpacity <= 0.01 || !loadedModels.has(mode)) {
          canvas.style.display = 'none';
          return;
        }

        if (activeMode !== mode) {
          while (meshPivot.children.length > 0) {
            meshPivot.remove(meshPivot.children[0]);
          }
          meshPivot.add(loadedModels.get(mode));
          activeMode = mode;
        }

        if (mode === 'train') {
          fuxingConsist.updateArticulation(train || straightTrain(headingDeg || 0));
          meshPivot.scale.setScalar(safeAnimScale);
          meshPivot.position.set(0, liftOffset || 0, 0);
          meshPivot.rotation.set(0, 0, 0);
          vehicleGroup.rotation.y = 0;
        } else {
          const safeAlt = clamp(altitudeNorm || 0, 0, 1);
          const liftY = mode === 'plane' ? safeAlt * 0.62 : 0;
          const planeScale = mode === 'plane' ? lerp(0.46, 1.0, Math.pow(safeAlt, 0.58)) : 1;

          meshPivot.scale.setScalar(planeScale * safeAnimScale);
          meshPivot.position.set(0, liftY + (liftOffset || 0), 0);
          meshPivot.rotation.set(
            mode === 'plane' ? clamp(pitchDeg || 0, -18, 18) * DEG : 0,
            0,
            0
          );
          vehicleGroup.rotation.y = -(headingDeg || 0) * DEG;
        }

        const tiltRad = clamp(cameraTiltDeg || 46, 10, 75) * DEG;
        camera.position.set(0, CAM_DIST * Math.cos(tiltRad), CAM_DIST * Math.sin(tiltRad));
        camera.lookAt(0, mode === 'train' ? 0.05 : 0.20, 0);

        canvas.style.display = 'block';
        // A train is long enough to cover the name of the station it leaves, so it runs under the names.
        canvas.style.zIndex = mode === 'train' ? '4' : '';
        canvas.style.opacity = String(safeOpacity);
        canvas.style.transform = `translate3d(${x.toFixed(2)}px, ${y.toFixed(2)}px, 0) translate(-50%, -50%)`;

        renderer.render(scene, camera);
      }

      return {
        render,
        dispose() {
          pmrem.dispose();
          envTex.dispose();
          renderer.dispose();
          canvas.remove();
        },
      };
    } catch (err) {
      console.warn('[TravelMapVehicle3D] Falling back to SVG vehicles:', err && err.message ? err.message : err);
      return null;
    }
  }

  window.TravelMapVehicle3D = { create, layoutTrain, TRAIN, PX_PER_WORLD };
})();
