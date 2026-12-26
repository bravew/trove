// Rebuild the copies, photos and sound from the job's current timeline.json.
import {spawnSync} from 'node:child_process';
import {readFileSync} from 'node:fs';
import {dirname, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

const project = dirname(fileURLToPath(import.meta.url));
const settings = JSON.parse(readFileSync(resolve(project, '.roughcut.json'), 'utf8'));
// Set ROUGHCUT_SCRIPTS when the skill has moved since the export.
const scripts = process.env.ROUGHCUT_SCRIPTS || settings.scripts;
const args = ['run', '--frozen', '--project', scripts, 'roughcut', 'export', '--to', 'remotion',
  '--job', resolve(project, settings.job), '--into', project];
const result = spawnSync('uv', args, {stdio: 'inherit'});
if (result.error) console.error(`could not run uv: ${result.error.message}`);
process.exit(result.status ?? 1);
