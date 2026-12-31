import { resolve } from 'node:path';
import { jobFolder, python } from './uv-env.mjs';

export async function roughcut({ args, job, cwd }, context) {
  const where = resolve(context.cwd, cwd ?? '.');
  const inJob = job ? ['--job', jobFolder(job, { cwd: where, project: context.project })] : [];
  const { ok, lines, errors } = await python(['-m', 'roughcut.cli', ...inJob, ...args], { cwd: where, say: context.say, signal: context.signal });
  return { ok, lines: ok ? lines : [...lines, ...errors] };
}
