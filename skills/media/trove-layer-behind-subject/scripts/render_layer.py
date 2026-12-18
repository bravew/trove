"""Render only the middle layer. Python controls source time and all audio."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from argparse import Namespace
from itertools import groupby
from pathlib import Path

import cv2

import custom_layer
import media
from timeline import Schedule

TEMPLATE = Path(__file__).resolve().parents[1]/'assets'/'remotion-template'


def lottie_json(path: Path) -> bool:
    with path.open('rb') as file:
        return file.read(512).removeprefix(b'\xef\xbb\xbf').lstrip().startswith(b'{')


def browser(project: Path) -> Path:
    cache = project/'remotion/node_modules/.remotion/chrome-headless-shell'
    names = ('chrome-headless-shell','chrome-headless-shell.exe')
    found = [p for p in cache.glob('*/*/*') if p.name in names and p.is_file()]
    if len(found)!=1:
        raise RuntimeError('missing or ambiguous job-local browser; rerun --setup')
    return found[0]


def sequence(root: Path, entry: Path, public: Path, run: Path, start: int, stop: int) -> None:
    dest = run/f'sequence-{start}'
    args = ['node','node_modules/@remotion/cli/remotion-cli.js','render',str(entry.relative_to(root)),
            'MiddleLayer',str(dest),'--sequence','--image-format=png',f'--frames={start}-{stop}',
            f'--props={run / "props.json"}',f'--public-dir={public}',f'--browser-executable={browser(root.parent)}',
            '--log=error','--concurrency=2']
    subprocess.run(args, cwd=root, env={**os.environ,'npm_config_offline':'true'}, check=True)
    paths = list(dest.glob('*.png'))
    files = {int(m[1]):p for p in paths if (m:=re.fullmatch(r'element-(\d+)\.png',p.name))}
    if len(files)!=len(paths) or set(files)!=set(range(start,stop+1)):
        raise RuntimeError('unexpected Remotion PNG sequence names or count; check the locked version')
    for i,path in files.items():
        path.rename(run/'layer'/f'{i:06d}.png')
    dest.rmdir()


def render(a: Namespace, info: dict, clock: Schedule, run: Path, slots: list[int]) -> list[str]:
    if not slots or len(slots)!=len(set(slots)) or not set(slots).issubset(clock.active):
        raise ValueError('invalid layer slots')
    root = a.project/'remotion'
    public = root/'public'
    if not root.is_dir() or root.is_symlink() or public.is_symlink():
        raise RuntimeError('expected an isolated job template; run --setup')
    public.mkdir(exist_ok=True)
    count = len(clock.active)
    warnings = []
    # Each run renders a fresh copy of the distributed source, never the job's setup-time copy.
    # It sits inside the job app so node_modules resolves; trusted TSX replaces UserLayer only here.
    with tempfile.TemporaryDirectory(dir=public) as work, tempfile.TemporaryDirectory(dir=root,prefix='.src-') as code:
        assets = Path(work)
        style = media.style(a.style,assets)
        if a.custom_layer:
            entry = custom_layer.install(a.custom_layer,a.trust_custom_layer,TEMPLATE,Path(code))
            warnings.append('Custom layer ran as trusted code; review its frames.')
        else:
            entry = shutil.copytree(TEMPLATE/'src',Path(code)/'src')/'index.ts'
        if a.text:
            content = dict(kind='text',text=a.text)
            if not a.text.isascii() or style.get('font'):
                warnings.append('Check glyph coverage and font fallback in the rendered title.')
        elif a.overlay:
            content = (custom_layer.lottie(a.overlay,assets) if lottie_json(a.overlay)
                       else media.stage(a.overlay,assets,clock.fps,count))
        elif a.custom_layer:
            content = dict(kind='custom')
        else:
            raise ValueError('expected text, media or trusted TSX')
        middle = dict(**content,animation=a.animation,x=a.x,y=a.y,scale=a.scale,rotation=a.rotation,style=style)
        props = dict(schemaVersion=2,canvas=dict(width=info['width'],height=info['height'],
                     fpsNum=clock.fps.numerator,fpsDen=clock.fps.denominator),
                     window=dict(startFrame=clock.first,windowFrames=count),middle=middle)
        media.validate('props',props)
        (run/'props.json').write_text(json.dumps(props,ensure_ascii=False),encoding='utf-8')
        (run/'layer').mkdir()
        local = sorted(i-clock.first for i in slots)
        # Render contiguous intervals only. Remotion receives local, not source, indices.
        for _,group in groupby(enumerate(local),lambda pair:pair[1]-pair[0]):
            indices = [idx for _,idx in group]
            sequence(root,entry,assets,run,indices[0],indices[-1])
    visible = False
    for i in local:
        image = cv2.imread(str(run/'layer'/f'{i:06d}.png'),cv2.IMREAD_UNCHANGED)
        if image is None or image.shape!=(info['height'],info['width'],4) or image.dtype.name!='uint8':
            raise RuntimeError(f'expected canvas-sized RGBA8 PNG at local frame {i}')
        alpha = image[:,:,3]
        visible |= bool(alpha.any())
        if alpha[[0,-1],:].any() or alpha[:,[0,-1]].any():
            warnings.append(f'Layer touches canvas edge at frame {clock.first+i}; check clipping.')
    if not visible:
        warnings.append('No visible layer pixels in requested frames; check placement, timing and media EOF.')
    return warnings
