/**
 * `openfilm trove-autocut …`. OpenFilm names a plugin's actions by its owner (`local/trove-autocut` from ./setup,
 * another when installed from GitHub), so this finds the owner and hands the words on. The short name works either way.
 */
import { spawn, spawnSync } from 'node:child_process';
import { OPENFILM_BIN } from 'openfilm/plugin-command';

const listed = spawnSync(process.execPath, [OPENFILM_BIN, 'actions'], { encoding: 'utf8' });
const name = listed.stdout?.match(/\s(\S+\/trove-autocut)\s/)?.[1];
if (!name) {
  console.error('OpenFilm does not list the Trove auto-cut actions. Turn the plugin on under Mine in Community.');
  process.exit(1);
}
const child = spawn(process.execPath, [OPENFILM_BIN, name, ...process.argv.slice(2)], { stdio: 'inherit' });
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => child.kill(signal));
child.on('close', (code) => process.exit(code ?? 1));
