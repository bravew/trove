import { existsSync } from 'node:fs';
import { mapRuntimeStatus } from './runtime-fetch.mjs';
import { mapRuntimeDir } from './map-runner.mjs';
import { cacheDir, pythonProject, run, venvPython } from './uv-env.mjs';

export { exportFilm } from './export-run.mjs';
export { mapAction } from './map-run.mjs';
export { roughcut } from './roughcut-run.mjs';
export { installRuntime } from './runtime-install.mjs';

/** What is installed, without installing or writing anything. */
export async function doctor(_input, { signal } = {}) {
  const works = async (command, args) => (await run(command, args, { signal })).ok;
  const [uv, ffmpeg, ffprobe, packages] = await Promise.all([
    works('uv', ['--version']), works('ffmpeg', ['-version']), works('ffprobe', ['-version']),
    existsSync(venvPython()) ? works(venvPython(), ['-c', 'import roughcut, trove_openfilm']) : false,
  ]);
  const project = pythonProject();
  const runtime = await mapRuntimeStatus(mapRuntimeDir);
  const maps = runtime.installed && runtime.dependenciesReady;
  const ready = Boolean(uv && ffmpeg && ffprobe && packages && project);
  const line = (name, ok, fix) => `${name}: ${ok ? 'ready' : `missing (${fix})`}`;
  const install = 'run `openfilm trove-autocut install-runtime`';
  return {
    ok: true,
    lines: [
      ready ? 'Ready to build and export rough cuts.' : 'Not ready yet.',
      line('uv', uv, 'install it from https://docs.astral.sh/uv/'),
      line('ffmpeg', ffmpeg && ffprobe, 'it comes with OpenFilm; restart the app'),
      line('Trove code', project, install),
      line('Python packages', packages, install),
      line('Map tools', maps, install),
      `Downloads are kept in ${cacheDir()}`,
    ],
    data: { ready, uv, ffmpeg: ffmpeg && ffprobe, project, packages, maps, cache: cacheDir() },
  };
}
