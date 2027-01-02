import { existsSync, lstatSync } from 'node:fs';
import { cp, mkdir, mkdtemp, readFile, rename, rm, writeFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = fileURLToPath(new URL('.', import.meta.url));
// Where OpenFilm looks (mySkillsDir): beside the default projects library. A Videos folder moved on Windows needs OPENFILM_SKILLS.
const library = process.env.OPENFILM_LIBRARY ||
  join(homedir(), process.platform === 'darwin' ? 'Movies' : 'Videos', 'OpenFilm', 'Projects');
const skills = resolve(process.env.TROVE_OPENFILM_SKILLS_DIR || process.env.OPENFILM_SKILLS || join(dirname(library), 'Skills'));
const target = join(skills, 'trove-autocut');
const marker = '.trove-plugin';
const owner = 'trove/openfilm/autocut\n';
const media = resolve(here, '../skills/media');
const excluded = new Set(['.venv', 'node_modules', '__pycache__', '.git', '.DS_Store', '.pytest_cache', '.ruff_cache']);
const copy = (src, dest) => cp(src, dest, {
  recursive: true,
  filter: path => !excluded.has(basename(path)) && !/^\.env|\.pyc$/.test(basename(path)) && !lstatSync(path).isSymbolicLink(),
});

async function assemble(folder) {
  await copy(join(here, 'autocut'), folder);
  const python = join(folder, 'python-runtime');
  for (const part of ['scripts', 'assets']) {
    await copy(join(media, 'trove-auto-cut', part), join(python, part));
    await copy(join(media, 'trove-video-mapview', part), join(folder, 'runtime', part));
  }
  // The plugin's skill sends agents to these guides.
  for (const part of ['references', 'SKILL.md']) await copy(join(media, 'trove-auto-cut', part), join(python, part));
  await copy(join(media, 'trove-video-mapview/references'), join(python, 'trove-video-mapview/references'));
  // roughcut resolves companion scripts by walking up from its own file.
  for (const [skill, part] of Object.entries({
    'trove-ffmpeg': 'scripts', 'trove-cinetic-studio': 'scripts/rhythm.py',
    'trove-broll-ingest': 'assets/luts', 'trove-video-mapview': 'scripts',
  })) {
    for (const path of [part, 'SKILL.md']) await copy(join(media, skill, path), join(python, skill, path));
  }
  await writeFile(join(folder, marker), owner);
}

const present = existsSync(target);
const ours = present && lstatSync(target).isDirectory() &&
  await readFile(join(target, marker), 'utf8').catch(() => '') === owner;
if (process.argv.includes('--installed')) process.exit(ours ? 0 : 1);
if (present && !ours) {
  throw new Error(`Not a Trove-managed installation; leaving ${target} alone.`);
}
if (process.argv.includes('--uninstall')) {
  if (present) await rm(target, { recursive: true });
} else {
  await mkdir(skills, { recursive: true });
  const work = await mkdtemp(join(skills, '.trove-install-'));
  const staged = join(work, 'new');
  const previous = join(work, 'previous');
  try {
    await assemble(staged);
    if (present) await rename(target, previous);
    try { await rename(staged, target); }
    catch (error) {
      if (present) await rename(previous, target);
      throw error;
    }
    if (present) await rm(previous, { recursive: true });
  } finally {
    if (!existsSync(previous)) await rm(work, { recursive: true });
  }
  console.log(`Installed ${target}. Enable Trove auto-cut in OpenFilm, then run openfilm trove-autocut doctor.`);
}
