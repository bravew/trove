// Draw a page frame by frame with an installed Chrome and write PNG pictures to stdout.
//
//   node capture.mjs plan.json
//
// plan.json: {chrome, page, width, height, scale, times: [seconds, ...]}
// The page offers window.seek(seconds) and, when it has to load something, a window.ready promise.
//
// It speaks to Chrome through a pipe (file descriptors 3 and 4), so no package has to be
// installed and no port is opened.  Chrome gets a throwaway profile and cannot resolve any host.
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const REPLY_MS = 60_000;
const plan = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'photo-clip-'));
const chrome = spawn(plan.chrome, [
  '--headless=new', '--remote-debugging-pipe', `--user-data-dir=${profile}`, '--no-first-run', '--no-default-browser-check',
  '--disable-extensions', '--disable-sync', '--disable-background-networking', '--disable-component-update', '--disable-default-apps',
  '--host-resolver-rules=MAP * ~NOTFOUND', '--allow-file-access-from-files', '--force-color-profile=srgb', '--hide-scrollbars',
  '--mute-audio', '--disable-background-timer-throttling', '--disable-renderer-backgrounding', 'about:blank',
], { stdio: ['ignore', 'ignore', 'pipe', 'pipe', 'pipe'], windowsHide: true });

let said = '';
chrome.stderr.on('data', (chunk) => { said = (said + chunk).slice(-2000); });
const waiting = new Map();
const listeners = new Map();
let failed = null;
function fail(error) {
  failed ??= error;
  for (const { reject } of waiting.values()) reject(failed);
  waiting.clear();
}
chrome.on('error', (error) => fail(new Error(`Chrome did not start: ${error.message}`)));
chrome.on('exit', (code) => fail(new Error(`Chrome stopped (${code}). ${said.trim().split('\n').at(-1) ?? ''}`)));
chrome.stdio[3].on('error', () => {});
// The reader has gone: stop, and take Chrome along.
process.stdout.on('error', () => { chrome.kill('SIGKILL'); process.exit(1); });

let parts = [];
chrome.stdio[4].on('data', (chunk) => {
  // Messages end with a zero byte.  A picture arrives in many pieces, so join them once.
  let from = 0;
  for (let end = chunk.indexOf(0); end !== -1; end = chunk.indexOf(0, from)) {
    parts.push(chunk.subarray(from, end));
    const message = JSON.parse(Buffer.concat(parts).toString('utf8'));
    parts = [];
    from = end + 1;
    if (message.id !== undefined) {
      const call = waiting.get(message.id);
      waiting.delete(message.id);
      if (message.error) call?.reject(new Error(message.error.message));
      else call?.resolve(message.result);
    } else {
      listeners.get(message.method)?.(message.params);
    }
  }
  if (from < chunk.length) parts.push(chunk.subarray(from));
});

let last = 0;
let session;
function send(method, params = {}) {
  if (failed) return Promise.reject(failed);
  const id = ++last;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => { waiting.delete(id); reject(new Error(`Chrome did not answer ${method}`)); }, REPLY_MS);
    const settle = (done) => (value) => { clearTimeout(timer); done(value); };
    waiting.set(id, { resolve: settle(resolve), reject: settle(reject) });
    chrome.stdio[3].write(`${JSON.stringify({ id, method, params, ...(session ? { sessionId: session } : {}) })}\0`);
  });
}
async function run(expression) {
  const { exceptionDetails, result } = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
  if (exceptionDetails) throw new Error(`the page failed: ${exceptionDetails.exception?.description ?? exceptionDetails.text}`);
  return result.value;
}

let status = 0;
try {
  const { targetId } = await send('Target.createTarget', { url: 'about:blank' });
  session = (await send('Target.attachToTarget', { targetId, flatten: true })).sessionId;
  await send('Page.enable');
  await send('Emulation.setDeviceMetricsOverride', { width: plan.width, height: plan.height, deviceScaleFactor: plan.scale, mobile: false });
  const loaded = new Promise((resolve) => listeners.set('Page.loadEventFired', resolve));
  const { errorText } = await send('Page.navigate', { url: pathToFileURL(plan.page).href });
  if (errorText) throw new Error(`the page did not open: ${errorText}`);
  await loaded;
  if (!(await run('typeof window.seek === "function"'))) throw new Error('the page has no window.seek(seconds) function');
  await run('Promise.resolve(window.ready).then(() => true)');
  for (const time of plan.times) {
    await run(`Promise.resolve(window.seek(${Number(time)})).then(() => new Promise((done) => requestAnimationFrame(() => done(true))))`);
    const { data } = await send('Page.captureScreenshot', { format: 'png', optimizeForSpeed: true });
    if (!process.stdout.write(Buffer.from(data, 'base64'))) await once(process.stdout, 'drain');
  }
} catch (error) {
  console.error(error.message);
  status = 1;
}
if (!failed) await send('Browser.close').catch(() => {});
if (chrome.exitCode === null && chrome.signalCode === null) {
  const timer = setTimeout(() => chrome.kill('SIGKILL'), 5000);
  await once(chrome, 'exit').catch(() => {});
  clearTimeout(timer);
}
fs.rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
process.exitCode = status;
