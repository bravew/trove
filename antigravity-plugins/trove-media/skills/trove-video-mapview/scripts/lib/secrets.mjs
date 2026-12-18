import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';

/**
 * Google Maps keys this skill reads. The browser key loads Maps JavaScript (and its 3D
 * tiles); the optional server key is used by route.mjs for Geocoding and Routes, so the
 * browser key can carry a website restriction. Without a server key, the browser key
 * is used for both.
 */
export const SECRET_NAMES = ['GOOGLE_MAPS_API_KEY', 'GOOGLE_MAPS_SERVER_API_KEY'];

/** Service name under which keys are stored in the OS credential store. */
export const CREDENTIAL_SERVICE = 'travelmap';

const LOOKUP_TIMEOUT_MS = 5000;

/** Windows has no CLI that reads Credential Manager secrets back, so use a per-user DPAPI file. */
export function windowsSecretPath(name, env = process.env) {
  const base = env.APPDATA || path.join(os.homedir(), 'AppData', 'Roaming');
  return path.join(base, CREDENTIAL_SERVICE, `${name}.dpapi`);
}

/**
 * Read one secret from the OS credential store: macOS Keychain, Windows DPAPI
 * (current-user scope), or the Linux Secret Service. Returns '' when absent or when the
 * store is unavailable. Never throws and never logs the value.
 */
export function readFromCredentialStore(name, { platform = process.platform } = {}) {
  try {
    let res;
    if (platform === 'darwin') {
      res = spawnSync('security', ['find-generic-password', '-s', CREDENTIAL_SERVICE, '-a', name, '-w'], {
        encoding: 'utf8',
        timeout: LOOKUP_TIMEOUT_MS,
      });
    } else if (platform === 'win32') {
      const file = windowsSecretPath(name);
      if (!fs.existsSync(file)) return '';
      const script =
        '$s = Get-Content -Raw -LiteralPath $env:TRAVELMAP_SECRET_FILE | ConvertTo-SecureString; ' +
        '[Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))';
      res = spawnSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', script], {
        encoding: 'utf8',
        timeout: LOOKUP_TIMEOUT_MS,
        windowsHide: true,
        env: { ...process.env, TRAVELMAP_SECRET_FILE: file },
      });
    } else {
      res = spawnSync('secret-tool', ['lookup', 'service', CREDENTIAL_SERVICE, 'account', name], {
        encoding: 'utf8',
        timeout: LOOKUP_TIMEOUT_MS,
      });
    }
    if (res.error || res.status !== 0) return '';
    return String(res.stdout || '').trim();
  } catch {
    return '';
  }
}

/** Show only enough of a key to tell two keys apart. */
export function maskSecret(value) {
  const v = String(value || '');
  if (!v) return '';
  return v.length <= 8 ? '••••' : `••••${v.slice(-4)} (${v.length} chars)`;
}
