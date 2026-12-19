import contextlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from collections.abc import Iterator
from pathlib import Path

import numpy as np

import fixtures

SKILL = Path(__file__).resolve().parents[3]/'skills/media/trove-layer-behind-subject'
LAUNCHER = SKILL/'scripts/run_sandwich.py'
sys.path.insert(0, str(SKILL/'scripts'))
import options
import runtime


def launch(*args: str, cwd: str, timeout: int = 120, launcher: Path = LAUNCHER) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, '-I', '-B', str(launcher), *args], cwd=cwd,
                          capture_output=True, text=True, timeout=timeout)


@contextlib.contextmanager
def read_only_skill() -> Iterator[Path]:
    """Yield the launcher of a copy of the skill whose files and folders are all read-only."""
    with tempfile.TemporaryDirectory(prefix='ro skill ') as tmp:
        root = Path(tmp)/'trove-layer-behind-subject'
        shutil.copytree(SKILL, root, ignore=shutil.ignore_patterns('node_modules', '__pycache__'))
        paths = sorted(root.rglob('*'), key=lambda p: len(p.parts), reverse=True) + [root]
        for path in paths:
            path.chmod(0o555 if path.is_dir() else 0o444)
        try:
            yield root/'scripts/run_sandwich.py'
        finally:
            for path in reversed(paths):
                path.chmod(0o755 if path.is_dir() else 0o644)


def md5s(path: Path) -> list[str]:
    out = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-map', '0:v:0', '-f', 'framemd5', '-'],
                         capture_output=True, text=True, check=True).stdout
    return [line.rsplit(',', 1)[1].strip() for line in out.splitlines() if line and not line.startswith('#')]


def luma(path: Path, index: int) -> np.ndarray:
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-vf', f'select=eq(n\\,{index})', '-frames:v', '1',
                          '-f', 'rawvideo', '-pix_fmt', 'gray', '-'], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).astype(np.int16).reshape(fixtures.H, fixtures.W)


class Launcher(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix='layer job ')
        cls.root = Path(cls.tmp.name)
        cls.source = fixtures.make(cls.root/'source clip.mp4', audio=False, count=90)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_help_imports_no_optional_packages(self) -> None:
        result = subprocess.run([sys.executable, '-I', '-B', '-X', 'importtime', str(LAUNCHER), '--help'],
                                cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--start-time', result.stdout)
        imported = {line.rsplit('|', 1)[-1].strip().split('.')[0] for line in result.stderr.splitlines()}
        self.assertFalse(imported & {'numpy', 'cv2', 'rembg', 'torch', 'onnxruntime', 'PIL'})

    def test_skill_examples_parse(self) -> None:
        # Every `... --project JOB` example in SKILL.md must be accepted by the real parser.
        doc = next(p for p in (SKILL/'SKILL.md', SKILL/'SKILL.md.tmpl') if p.is_file())
        text = doc.read_text(encoding='utf-8')
        examples = [' '.join(block.replace('\\\n', ' ').split()) for block in
                    re.findall(r'^\.\.\. ((?:--setup |--doctor )?--project JOB(?:[^\n]*\\\n)*[^\n]*)', text, flags=re.M)]
        self.assertGreaterEqual(len(examples), 4)
        for example in examples:
            with self.subTest(example[:60]):
                args = [arg for arg in shlex.split(example) if arg not in ('[--backend', 'sam2]', '[--duck-speech]')]
                options.parse(args)

    @unittest.skipIf(os.name == 'nt', 'POSIX permission bits')
    def test_dry_run_from_read_only_tree(self) -> None:
        project = self.root/'dry job'
        with read_only_skill() as launcher:
            result = launch('--project', str(project), '--input', str(self.source), '--start-time', '1',
                            '--end-time', '00:00:02.000', '--text', 'ÅRRIVE ✓', '--dry-run', cwd='/',
                            launcher=launcher)
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual((summary['first'], summary['stop'], summary['frames']), (30, 61, 90))
        self.assertFalse(project.exists())

    def test_refused_destinations(self) -> None:
        base = ['--input', str(self.source), '--start-time', '1', '--end-time', '2', '--text', 'A']
        existing = self.root/'taken.mp4'
        existing.write_bytes(b'')
        for extra in (['--project', str(SKILL/'job')],
                      ['--project', str(self.root/'p'), '--output', str(SKILL/'out.mp4')],
                      ['--project', str(self.root/'p'), '--output', str(existing)],
                      ['--project', str(self.root/'p'), '--output', str(self.source)],
                      ['--project', str(self.root/'p'), '--output', str(self.root/'x.mov')]):
            with self.subTest(extra=extra):
                result = launch(*extra, *base, '--dry-run', cwd=str(self.root))
                self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse((SKILL/'job').exists())

    def test_bad_timing_fails_closed(self) -> None:
        for start, end in (('3', '4'), ('2', '1'), ('-1', '1')):
            result = launch('--project', str(self.root/'p'), '--input', str(self.source), '--start-time', start,
                            '--end-time', end, '--text', 'A', '--dry-run', cwd=str(self.root))
            self.assertEqual(result.returncode, 2, (start, end, result.stderr))

    def test_exclusive_job_and_symlinks(self) -> None:
        project = self.root/'locked'
        with runtime.exclusive(project):
            with self.assertRaisesRegex(RuntimeError, 'busy'):
                with runtime.exclusive(project):
                    pass
        with runtime.exclusive(project):  # released on exit, although the file remains
            pass
        if os.name != 'nt':
            # A holder that dies without cleanup (SIGKILL) must not leave the job locked.
            holder = subprocess.Popen([sys.executable, '-c', 'import fcntl,os,sys,time;'
                                       'fd=os.open(sys.argv[1],os.O_RDWR);fcntl.flock(fd,fcntl.LOCK_EX);'
                                       'print(1,flush=True);time.sleep(60)', str(project/'.layer.lock')],
                                      stdout=subprocess.PIPE, text=True)
            holder.stdout.readline()
            with self.assertRaisesRegex(RuntimeError, 'busy'):
                with runtime.exclusive(project):
                    pass
            holder.kill()
            holder.wait()
            holder.stdout.close()
            with runtime.exclusive(project):
                pass
        (project/'weights').symlink_to(self.root)
        with self.assertRaises(ValueError):
            runtime.check_paths(project)

    def test_unprepared_doctor(self) -> None:
        with self.assertRaisesRegex(RuntimeError, 'unprepared'):
            runtime.doctor(type('A', (), dict(project=self.root/'empty', backend='rembg', duck_speech=False))())


@unittest.skipUnless(os.environ.get('LAYER_JOB'), 'set LAYER_JOB to a prepared --setup project for the end-to-end run')
class EndToEnd(unittest.TestCase):
    """Opt-in: needs Node 24, the job-local browser and BiRefNet weights."""

    def test_cold_then_warm(self) -> None:
        job = Path(os.environ['LAYER_JOB'])
        with tempfile.TemporaryDirectory(prefix='e2e ') as tmp, read_only_skill() as launcher:
            # Masks are cached by source SHA-256; a unique container tag keeps this run cold on a reused job.
            plain, source = fixtures.make(Path(tmp)/'plain.mp4'), Path(tmp)/'walk.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-i', str(plain), '-map', '0', '-c', 'copy',
                            '-metadata', f'comment={uuid.uuid4()}', str(source)], check=True)
            outputs = []
            for name, x in (('first.mp4', 160), ('moved.mp4', 200)):
                out = Path(tmp)/name
                result = launch('--project', str(job), '--input', str(source), '--start-time', '2', '--end-time', '4',
                                '--text', 'ARRIVE', '--animation', 'slide-up', '--x', str(x), '--y', '90',
                                '--output', str(out), cwd='/', timeout=1800, launcher=launcher)
                self.assertEqual(result.returncode, 0, result.stderr)
                outputs.append(json.loads(result.stdout.splitlines()[-1]))
            # Cold run infers exactly the 61 window frames (60-120); the warm rerun reuses the cache.
            self.assertEqual((outputs[0]['inferences'], outputs[1]['inferences']), (61, 0))
            self.assertEqual(outputs[0]['mode'], 'smart')
            src, first, moved = md5s(source), md5s(Path(tmp)/'first.mp4'), md5s(Path(tmp)/'moved.mp4')
            self.assertEqual(len(first), len(src))
            # Packets outside the re-encoded GOP span (60-149, keys every 30) decode bit-identically.
            outside = [i for i in range(len(src)) if not 60 <= i < 150]
            self.assertEqual([first[i] for i in outside], [src[i] for i in outside])
            # Inside the span but outside the window, only encoder noise may differ: no title at 121.
            for i, limit in ((121, 3.0), (90, None)):
                diff = abs(luma(Path(tmp)/'first.mp4', i) - luma(source, i))
                if limit is None:
                    self.assertGreater(diff.max(), 64)
                else:
                    self.assertLess(diff.mean(), limit)
                    self.assertLess(diff.max(), 48)
            self.assertNotEqual(first[90], moved[90])

    def test_sam2_box_with_ducked_bed(self) -> None:
        job = Path(os.environ['LAYER_JOB'])
        if not (job/'.sam2').is_dir() or not (job/'.vad').is_dir():
            self.skipTest('prepare LAYER_JOB with --setup --backend sam2 --duck-speech')
        with tempfile.TemporaryDirectory(prefix='e2e sam ') as tmp:
            source = fixtures.make(Path(tmp)/'walk.mp4')
            bed, out = Path(tmp)/'bed.wav', Path(tmp)/'out.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-f', 'lavfi', '-i', 'sine=frequency=330:duration=3',
                            str(bed)], check=True)
            # At frame 60 the disk (radius 45) is centred at x=136, y=90.
            result = launch('--project', str(job), '--input', str(source), '--start-time', '2', '--end-time', '4',
                            '--backend', 'sam2', '--box', '80,34,192,146',
                            '--text', 'ARRIVE', '--animation', 'none', '--x', '160', '--y', '90', '--scale', '2',
                            '--audio-path', str(bed), '--audio-start', '1', '--audio-volume', '0.25',
                            '--fade-in', '0.3', '--fade-out', '0.6', '--duck-speech',
                            '--output', str(out), cwd='/', timeout=1800)
            self.assertEqual(result.returncode, 0, result.stderr)
            summary = json.loads(result.stdout.splitlines()[-1])
            self.assertEqual(summary['mode'], 'smart')
            run = Path(summary['report']).parents[1]
            # A rerun against the same job may reuse the cached masks; the backend and prompt are still recorded.
            model = json.loads((run/'matte.json').read_text())['model']
            self.assertEqual((model['backend'], model['box']), ('sam2', [80.0, 34.0, 192.0, 146.0]))
            sound = json.loads((run/'audio.json').read_text())
            self.assertEqual((sound['mode'], sound['duck']), ('mix', True))
            self.assertLess(sound['peak'], 0)
            src, got = md5s(source), md5s(out)
            outside = [i for i in range(len(src)) if not 60 <= i < 150]
            self.assertEqual([got[i] for i in outside], [src[i] for i in outside])
            # Frame 90: the disk ring (r 20-40 around x=160) hides the title, which shows through
            # the hole (r < 15) and beyond the disk.
            diff = abs(luma(out, 90) - luma(source, 90))
            yy, xx = np.mgrid[:diff.shape[0], :diff.shape[1]]
            radius = np.hypot(xx-160, yy-90)
            self.assertLess(diff[(radius > 20) & (radius < 40)].mean(), 6)
            self.assertGreater(diff[radius < 10].max(), 64)
            self.assertGreater(diff[radius > 50].max(), 64)
