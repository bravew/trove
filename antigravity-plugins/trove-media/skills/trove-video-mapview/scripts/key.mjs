import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { isEntryPoint, loadEnv, parseCliArgs, secretSources } from './lib/env.mjs';
import { CREDENTIAL_SERVICE, SECRET_NAMES, maskSecret, windowsSecretPath } from './lib/secrets.mjs';

const USAGE = `Usage:
  node key.mjs status [--dir PROJECT]      Show which Google Maps keys are configured (masked). Safe for agents.
  node key.mjs set [--server]               Store a key in the OS credential store (prompts, hidden input).
  node key.mjs delete [--server]            Remove a stored key.

"set" and "delete" must be run by the user in their own terminal; the key is typed
at a hidden prompt and never passes through command arguments, files, or chat.
--server targets GOOGLE_MAPS_SERVER_API_KEY (Geocoding + Routes) instead of
GOOGLE_MAPS_API_KEY (Maps JavaScript in the browser).`;

/** Warn when a project .env holding a key could be committed or read by other users. */
function envFileWarnings(envPath) {
  const warnings = [];
  if (!envPath || !fs.existsSync(envPath)) return warnings;
  const dir = path.dirname(envPath);
  const inRepo = spawnSync('git', ['-C', dir, 'rev-parse', '--is-inside-work-tree'], {
    encoding: 'utf8',
    windowsHide: true,
  });
  if (!inRepo.error && inRepo.status === 0) {
    const ignored = spawnSync('git', ['-C', dir, 'check-ignore', '-q', envPath], { windowsHide: true });
    if (ignored.status !== 0) {
      warnings.push(`${envPath} is inside a git repository and is NOT ignored. Add ".env" to .gitignore before committing.`);
    }
  }
  if (process.platform !== 'win32') {
    const mode = fs.statSync(envPath).mode & 0o077;
    if (mode) warnings.push(`${envPath} is readable by other users. Run: chmod 600 "${envPath}"`);
  }
  return warnings;
}

export function keyStatus(projectDir = process.cwd(), options = {}) {
  loadEnv(projectDir, options);
  const keys = SECRET_NAMES.map((name) => ({
    name,
    configured: Boolean(process.env[name]),
    source: secretSources[name] || null,
    masked: maskSecret(process.env[name]),
  }));
  const warnings = keys
    .filter((k) => k.source && k.source !== 'env' && k.source !== 'credential-store')
    .flatMap((k) => envFileWarnings(k.source));
  const engine = keys[0].configured ? 'google-3d available' : 'no browser key: MapLibre (online) or --offline';
  return { keys, engine, warnings: [...new Set(warnings)] };
}

function printStatus(projectDir) {
  const status = keyStatus(projectDir);
  for (const k of status.keys) {
    const where = k.source === 'credential-store' ? `OS credential store (service "${CREDENTIAL_SERVICE}")` : k.source || '';
    console.log(`${k.name}: ${k.configured ? `set ${k.masked} from ${where}` : 'not set'}`);
  }
  if (!status.keys[1].configured && status.keys[0].configured) {
    console.log('GOOGLE_MAPS_SERVER_API_KEY not set: Geocoding and Routes use GOOGLE_MAPS_API_KEY.');
  }
  console.log(`Map engine: ${status.engine}`);
  for (const w of status.warnings) console.warn(`Warning: ${w}`);
}

function requireTerminal() {
  if (process.stdin.isTTY) return true;
  console.error(
    'This command prompts for the key and must run in your own terminal, not through an agent.\n' +
      'Open a terminal and run it there; the key is typed at a hidden prompt.'
  );
  process.exitCode = 2;
  return false;
}

function setKey(name) {
  if (!requireTerminal()) return;
  console.log(`Paste the key for ${name}. Input is hidden.`);
  let res;
  if (process.platform === 'darwin') {
    // -U updates an existing item; -w as the last option makes `security` prompt without echo.
    res = spawnSync('security', ['add-generic-password', '-U', '-s', CREDENTIAL_SERVICE, '-a', name, '-w'], { stdio: 'inherit' });
  } else if (process.platform === 'win32') {
    const file = windowsSecretPath(name);
    fs.mkdirSync(path.dirname(file), { recursive: true });
    // DPAPI CurrentUser scope: only this Windows account on this machine can decrypt the file.
    const script =
      '$s = Read-Host -AsSecureString -Prompt "Key"; ' +
      'if ($s.Length -eq 0) { exit 3 }; ' +
      'ConvertFrom-SecureString $s | Set-Content -NoNewline -LiteralPath $env:TRAVELMAP_SECRET_FILE';
    res = spawnSync('powershell.exe', ['-NoProfile', '-Command', script], {
      stdio: 'inherit',
      env: { ...process.env, TRAVELMAP_SECRET_FILE: file },
    });
  } else {
    res = spawnSync(
      'secret-tool',
      ['store', `--label=${CREDENTIAL_SERVICE} ${name}`, 'service', CREDENTIAL_SERVICE, 'account', name],
      { stdio: 'inherit' }
    );
    if (res.error) {
      console.error('secret-tool not found. Install libsecret-tools, or export the key in your shell profile instead.');
    }
  }
  if (res.error || res.status !== 0) {
    console.error(`Could not store ${name}.`);
    process.exitCode = 1;
    return;
  }
  console.log(`Stored ${name}. Check with: node key.mjs status`);
}

function deleteKey(name) {
  if (!requireTerminal()) return;
  let ok;
  if (process.platform === 'darwin') {
    ok = spawnSync('security', ['delete-generic-password', '-s', CREDENTIAL_SERVICE, '-a', name], { stdio: 'ignore' }).status === 0;
  } else if (process.platform === 'win32') {
    const file = windowsSecretPath(name);
    ok = fs.existsSync(file);
    if (ok) fs.rmSync(file);
  } else {
    ok = spawnSync('secret-tool', ['clear', 'service', CREDENTIAL_SERVICE, 'account', name], { stdio: 'ignore' }).status === 0;
  }
  console.log(ok ? `Removed ${name}.` : `${name} was not stored.`);
}

if (isEntryPoint(import.meta.url)) {
  const args = parseCliArgs();
  const command = args._[0] || 'status';
  const name = args.server ? SECRET_NAMES[1] : SECRET_NAMES[0];
  if (command === 'status') printStatus(args.dir ? path.resolve(args.dir) : process.cwd());
  else if (command === 'set') setKey(name);
  else if (command === 'delete') deleteKey(name);
  else {
    console.log(USAGE);
    process.exitCode = command === 'help' || args.help ? 0 : 1;
  }
}
