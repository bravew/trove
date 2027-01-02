import fs from 'node:fs';
import path from 'node:path';
import http from 'node:http';
import { SKILL_ROOT } from './env.mjs';

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.glb': 'model/gltf-binary',
  '.gltf': 'model/gltf+json',
  '.mp4': 'video/mp4',
  '.mov': 'video/quicktime',
  '.woff2': 'font/woff2',
  '.woff': 'font/woff',
  '.ttf': 'font/ttf',
  '.otf': 'font/otf',
};

export function safeResolve(baseDir, relPath) {
  let decoded;
  try {
    decoded = decodeURIComponent(String(relPath || '').split('?')[0]);
  } catch {
    return null;
  }
  const normalized = decoded.replace(/\\/g, '/').replace(/^\/+/, '');
  const absBase = path.resolve(baseDir);
  const resolved = path.resolve(absBase, normalized);
  const rel = path.relative(absBase, resolved);
  if (rel.startsWith('..') || path.isAbsolute(rel)) {
    return null;
  }
  return resolved;
}

/**
 * Start a static HTTP server serving `<projectDir>` at `/`,
 * `<SKILL_ROOT>/assets/templates/` at `/_travelmap/`, bundled models at `/_travelmap/models/`,
 * `<projectDir>/city-icons/` at
 * `/_travelmap/city-icons/`, the installed `three` package at `/_travelmap/vendor/three/`,
 * and `/_travelmap/runtime-config.json` dynamically from env + CLI overrides.
 */
export function startProjectServer(
  projectDir,
  {
    port = 0,
    offline = false,
    engineOverride = null,
    styleOverride = null,
    themeOverride = null,
    hudOverride = null,
    extraRoutes = {},
  } = {}
) {
  const absProjectDir = path.resolve(projectDir);
  const templatesDir = path.join(SKILL_ROOT, 'assets', 'templates');
  const modelsDir = path.join(SKILL_ROOT, 'assets', 'models');
  const cityIconsDir = path.join(absProjectDir, 'city-icons');
  const fontsDir = path.join(absProjectDir, 'fonts');
  // `npm ci --prefix <skill>/scripts` installs into scripts/node_modules; the other
  // candidates cover a hoisted install next to the skill.
  const threeCandidates = [
    path.join(SKILL_ROOT, 'scripts', 'node_modules', 'three'),
    path.join(SKILL_ROOT, 'node_modules', 'three'),
    path.resolve(SKILL_ROOT, '..', 'node_modules', 'three'),
  ];
  const threeDir = threeCandidates.find((dir) => fs.existsSync(dir)) || threeCandidates[0];

  const server = http.createServer((req, res) => {
    const reqUrl = new URL(req.url || '/', 'http://127.0.0.1');
    const pathname = reqUrl.pathname;

    if (extraRoutes[pathname]) {
      const { contentType, body } = extraRoutes[pathname](reqUrl);
      res.writeHead(200, { 'Content-Type': contentType, 'Cache-Control': 'no-store' });
      res.end(body);
      return;
    }

    if (pathname === '/_travelmap/runtime-config.json') {
      let routeMeta = {};
      const routePath = path.join(absProjectDir, 'route.json');
      if (fs.existsSync(routePath)) {
        try {
          routeMeta = JSON.parse(fs.readFileSync(routePath, 'utf8'));
        } catch {
          routeMeta = {};
        }
      }
      const requestedEngine = String(engineOverride || routeMeta.engine || 'auto').toLowerCase();
      const mapStyle = String(styleOverride || routeMeta.mapStyle || '3d-terrain').toLowerCase();
      const effectiveOffline =
        Boolean(offline) || requestedEngine === 'offline' || mapStyle === 'cartoon';
      const suppressGoogle = effectiveOffline || requestedEngine === 'maplibre';
      const apiKey = suppressGoogle ? '' : process.env.GOOGLE_MAPS_API_KEY || '';
      const mapId = suppressGoogle ? '' : process.env.GOOGLE_MAPS_MAP_ID || routeMeta.mapId || '';
      const hudEnabled =
        hudOverride !== null && hudOverride !== undefined
          ? Boolean(hudOverride)
          : routeMeta.hud !== false;
      const payload = {
        apiKey,
        hasApiKey: Boolean(apiKey),
        mapId,
        offline: effectiveOffline,
        engine: requestedEngine,
        apiVersion: 'beta',
        mapStyle,
        hudTheme: themeOverride || routeMeta.hudTheme || (mapStyle === 'cartoon' ? 'cartoon' : 'cinematic-dark'),
        hud: hudEnabled,
        language: routeMeta.language || 'en',
        region: routeMeta.region || '',
      };
      res.writeHead(200, {
        'Content-Type': 'application/json; charset=utf-8',
        'Cache-Control': 'no-store',
      });
      res.end(JSON.stringify(payload));
      return;
    }

    let filePath = null;
    if (pathname.startsWith('/_travelmap/vendor/three/')) {
      filePath = safeResolve(threeDir, pathname.slice('/_travelmap/vendor/three/'.length));
    } else if (pathname.startsWith('/_travelmap/models/')) {
      filePath = safeResolve(modelsDir, pathname.slice('/_travelmap/models/'.length));
    } else if (pathname.startsWith('/_travelmap/city-icons/')) {
      filePath = safeResolve(cityIconsDir, pathname.slice('/_travelmap/city-icons/'.length));
    } else if (pathname.startsWith('/_travelmap/fonts/')) {
      filePath = safeResolve(fontsDir, pathname.slice('/_travelmap/fonts/'.length));
    } else if (pathname.startsWith('/_travelmap/')) {
      filePath = safeResolve(templatesDir, pathname.slice('/_travelmap/'.length));
    } else {
      const target = pathname === '/' ? 'index.html' : pathname;
      filePath = safeResolve(absProjectDir, target);
    }

    if (!filePath || !fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end(`Not found: ${pathname}`);
      return;
    }

    const ext = path.extname(filePath).toLowerCase();
    const contentType = MIME_TYPES[ext] || 'application/octet-stream';
    const stat = fs.statSync(filePath);

    res.writeHead(200, {
      'Content-Type': contentType,
      'Content-Length': stat.size,
      'Cache-Control': 'no-store',
    });
    fs.createReadStream(filePath).pipe(res);
  });

  return new Promise((resolve, reject) => {
    server.on('error', reject);
    server.listen(port, '127.0.0.1', () => {
      const addr = server.address();
      resolve({
        server,
        port: addr.port,
        baseUrl: `http://127.0.0.1:${addr.port}`,
        close: () => new Promise((r) => server.close(r)),
      });
    });
  });
}
