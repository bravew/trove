"""Standard-library bootstrap. Only setup may fetch or install anything."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from argparse import Namespace
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from mask_models import SAM_ARCHIVE, SAM_SHA256, WEIGHTS, sam_python, weight

if os.name=='nt':
    import msvcrt
else:
    import fcntl

SCRIPTS = Path(__file__).resolve().parent
TEMPLATE = SCRIPTS.parent/'assets'/'remotion-template'
PYTHON = 'Scripts/python.exe' if os.name=='nt' else 'bin/python'
LICENSE = 'Remotion is separately licensed: https://www.remotion.dev/license . Confirm eligibility before use.'


def sha(path: Path) -> str:
    with path.open('rb') as file:
        return hashlib.file_digest(file,'sha256').hexdigest()


def command(*args: str | Path, cwd: Path | None = None) -> str:
    result = subprocess.run(args,cwd=cwd,check=True,capture_output=True,text=True)
    return result.stdout.strip()


def tools() -> dict:
    if sys.version_info[:2]!=(3,12):
        raise RuntimeError('invoke with Python 3.12')
    versions = {'python':sys.version.split()[0]}
    for name in ('node','npm','ffmpeg','ffprobe'):
        exe=shutil.which(name)
        if not exe:
            raise RuntimeError(f'install {name} and add it to PATH; see runtime-spec.md')
        versions[name]=command(exe,'-version' if name.startswith('ff') else '--version').splitlines()[0]
    if not versions['node'].startswith('v24.'):
        raise RuntimeError('select Node 24 with npm on PATH')
    for kind,required in [('encoders',['libx264','libx265','aac','png']),('decoders',['h264','hevc','aac'])]:
        available=command('ffmpeg','-hide_banner','-'+kind)
        missing=[name for name in required if f' {name} ' not in available]
        if missing:
            raise RuntimeError(f'install FFmpeg with {kind}: {missing}')
    return versions


def check_paths(project: Path) -> None:
    if project.is_relative_to(SCRIPTS.parent):
        raise ValueError('project must be outside installation')
    for name in ('.cpu','.sam2','.vad','weights','remotion','runs','cache','.layer-runtime.json'):
        if (project/name).is_symlink():
            raise ValueError('use a private job without symlinked runtime directories')


@contextmanager
def exclusive(project: Path) -> Iterator[int]:
    """Hold a kernel advisory lock; the OS drops it when every holder exits, so crashes leave no stale lock.

    The file itself stays. Yields the descriptor so a child can inherit the lock (POSIX `pass_fds`).
    """
    check_paths(project)
    project.mkdir(mode=0o700,parents=True,exist_ok=True)
    lock = project/'.layer.lock'
    if lock.is_symlink():
        raise ValueError('use a private job without a symlinked lock')
    fd = os.open(lock,os.O_RDWR|os.O_CREAT|getattr(os,'O_NOFOLLOW',0),0o600)
    try:
        try:
            if os.name=='nt':
                msvcrt.locking(fd,msvcrt.LK_NBLCK,1)
            else:
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError('busy job: wait for its owner or use a new project') from exc
        os.ftruncate(fd,0)
        os.write(fd,str(os.getpid()).encode())
        yield fd
    finally:
        os.close(fd)


def download(folder: Path, filename: str, url: str, digest: str) -> Path:
    folder.mkdir(mode=0o700,exist_ok=True)
    path=folder/filename
    if path.is_symlink():
        raise ValueError('unexpected symlink in model cache')
    if not path.exists():
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            part=Path(tmp)/filename
            with urllib.request.urlopen(url,timeout=120) as source, part.open('xb') as out:
                shutil.copyfileobj(source,out)
            if sha(part)!=digest:
                raise RuntimeError('download digest mismatch: aborting setup')
            os.link(part,path)
    if sha(path)!=digest:
        raise RuntimeError(f'corrupt {filename}: use a clean job')
    return path


def install(project: Path, kind: str, lock: Path) -> None:
    env=project/kind
    python=env/PYTHON
    if not env.exists():
        subprocess.run(['uv','venv','--python',sys.executable,str(env)],check=True)
    if not python.is_file():
        raise RuntimeError('incomplete job environment: use a new project')
    args=['uv','pip','install','--python',str(python),'--require-hashes','-r',str(lock)]
    if kind=='.sam2' and sys.platform!='darwin':
        args+=['--extra-index-url','https://download.pytorch.org/whl/cpu']
    subprocess.run(args,check=True)


def locks(a: Namespace) -> dict[str,str]:
    names=['requirements.txt','../assets/remotion-template/package-lock.json']
    if a.backend=='sam2':
        names.append('tracking/requirements.txt')
    if a.duck_speech:
        names.append('vad/uv.lock')
    return {name:sha(SCRIPTS/name) for name in names}


def setup(a: Namespace) -> None:
    print(LICENSE,'Check THIRD_PARTY.md for runtime, model and browser terms before downloading.', file=sys.stderr,flush=True)
    if not shutil.which('uv'):
        raise RuntimeError('install uv to prepare isolated, locked Python environments')
    job=a.project
    manifest=job/'.layer-runtime.json'
    if not manifest.exists():
        if any((job/name).exists() for name in ('.cpu','.sam2','.vad','remotion')):
            raise ValueError('refusing to modify an unmanaged environment; use a fresh job')
        with manifest.open('x') as out:
            json.dump({'schemaVersion':2,'locks':{}},out)
    state=json.loads(manifest.read_text())
    required=locks(a)
    if any(state['locks'].get(k,v)!=v for k,v in required.items()):
        raise RuntimeError('dependency locks changed: use a new job')
    install(job,'.cpu',SCRIPTS/'requirements.txt')
    if a.backend in WEIGHTS:
        download(job/'weights',*WEIGHTS[a.backend])
    if a.backend=='sam2':
        install(job,'.sam2',SCRIPTS/'tracking/requirements.txt')
        archive=download(job/'weights','sam2.tar.gz',SAM_ARCHIVE,SAM_SHA256)
        subprocess.run(['uv','pip','install','--python',str(sam_python(job)),'--no-deps','--no-build-isolation','--no-index',str(archive)],
                       env=dict(os.environ,SAM2_BUILD_CUDA='0'),check=True)
    if a.duck_speech:
        subprocess.run(['uv','sync','--frozen','--no-build','--no-install-project','--project',str(SCRIPTS/'vad'),'--python',sys.executable],
                       env=dict(os.environ,UV_PROJECT_ENVIRONMENT=str(job/'.vad')),check=True)
    app=job/'remotion'
    if not app.exists():
        shutil.copytree(TEMPLATE,app)
    if sha(app/'package-lock.json')!=sha(TEMPLATE/'package-lock.json') or sha(app/'package.json')!=sha(TEMPLATE/'package.json'):
        raise RuntimeError('job template changed: use a fresh project')
    if not state.get('browser') or not (app/state['browser']).is_file():
        subprocess.run([shutil.which('npm'),'ci','--no-audit','--no-fund'],cwd=app,check=True)
        subprocess.run([shutil.which('npx'),'--no-install','remotion','browser','ensure'],cwd=app,check=True)
        path=Path(command('node','-e',"require('@remotion/renderer').ensureBrowser().then(r=>console.log(r.path))",cwd=app).splitlines()[-1])
        state.update(browser=str(path.relative_to(app)),browserSha=sha(path))
    state['locks'].update(required)
    with tempfile.TemporaryDirectory(dir=job) as tmp:
        updated=Path(tmp)/'state'
        updated.write_text(json.dumps(state))
        updated.replace(manifest)


def doctor(a: Namespace) -> dict:
    job=a.project
    check_paths(job)
    manifest=job/'.layer-runtime.json'
    if not manifest.is_file():
        raise RuntimeError('unprepared job; run --setup with the requested backend first')
    state=json.loads(manifest.read_text())
    if any(state['locks'].get(k)!=v for k,v in locks(a).items()):
        raise RuntimeError('missing or changed dependency locks; run --setup for the selected features')
    app=job/'remotion'
    browser=app/state['browser']
    if (not browser.resolve().is_relative_to(app) or not browser.is_file() or sha(browser)!=state['browserSha'] or
            sha(app/'package-lock.json')!=sha(TEMPLATE/'package-lock.json')):
        raise RuntimeError('missing or changed browser or npm lock; use a new project')
    result={'browser':command(browser,'--version'), 'backend':a.backend, 'freeBytes':shutil.disk_usage(job).free}
    libraries=['numpy','opencv-python-headless','pillow','jsonschema']
    if a.backend in WEIGHTS:
        weight(job,a.backend)
    if a.backend=='rembg':
        libraries+=['rembg','onnxruntime']
        command(job/'.cpu'/PYTHON,'-I','-B','-c',"import onnxruntime as ort; assert 'CPUExecutionProvider' in ort.get_available_providers()")
    if a.backend=='sam2':
        result['sam2']=command(sam_python(job),'-I','-B','-c','import sam2,torch,torchvision;print(torch.__version__,torchvision.__version__)')
    if a.duck_speech:
        result['vad']=json.loads(command(job/'.vad'/PYTHON,'-I','-B',SCRIPTS/'vad/detect.py','--check'))
    result['packages']=json.loads(command(job/'.cpu'/PYTHON,'-I','-B','-c',
        'import importlib.metadata as m,json,sys;print(json.dumps({k:m.version(k) for k in sys.argv[1:]}))',*libraries))
    return result
