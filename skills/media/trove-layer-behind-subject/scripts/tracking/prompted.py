"""Bounded SAM 2.1 stage: a fixed JPEG set, one ID, one isolated process."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from argparse import Namespace
from collections.abc import Iterable
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from mask_models import SAM_CONFIG, sam_python, weight
from timeline import Schedule


def budget(count: int, shape: tuple[int,int]) -> int:
    # Model + working buffers, then loader floats, state and output logits per frame.
    estimate = 2 * 1024**3 + count * (3 * 1024**2 * 4 + 16 * 1024**2 + 8 * shape[0] * shape[1])
    cap = 8 * 1024**3
    if hasattr(os, 'sysconf') and 'SC_PHYS_PAGES' in os.sysconf_names:
        cap = min(cap, os.sysconf('SC_PHYS_PAGES') * os.sysconf('SC_PAGE_SIZE') // 2)
    if estimate > cap:
        raise ValueError(f'SAM window estimate {estimate} bytes exceeds {cap}; shorten the interval or use a smaller source')
    return estimate


def run(a: Namespace, clock: Schedule, run_dir: Path, result: Path, shape: tuple[int,int],
        indices: list[int], images: Iterable[tuple[int,np.ndarray]], calls: list[int]) -> None:
    estimated = budget(len(indices),shape)
    if indices[0] != clock.indices[clock.first]:
        raise ValueError(f'SAM preview must include the prompted first frame {clock.first}')
    checkpoint = weight(a.project,'sam2')
    interpreter = sam_python(a.project)
    if not interpreter.is_file():
        raise RuntimeError('missing isolated predictor; run --setup --backend sam2')
    with tempfile.TemporaryDirectory(dir=run_dir) as temp:
        folder = Path(temp)
        previous = None
        for n,(src,rgb) in enumerate(images):
            small = cv2.resize(rgb,(48,32),interpolation=cv2.INTER_AREA).astype(np.float32)
            if previous is not None and np.abs(small-previous).mean() > 65:
                raise RuntimeError(f'frame {src}: possible cut; split the shot and confirm a new prompt')
            previous = small
            Image.fromarray(rgb).save(folder/f'{n:06d}.jpg',quality=97,subsampling=0)
            calls.append(src)
        job = run_dir/'prompt.json'
        job.write_text(json.dumps(dict(schemaVersion=2,indices=indices,shape=shape,point=a.point,box=a.box,estimatedBytes=estimated)))
        cmd=[str(interpreter),'-I',str(Path(__file__).with_name('predict.py')),str(job),str(folder),
             str(result),str(checkpoint),SAM_CONFIG]
        result_code = subprocess.run(cmd,check=False).returncode
        if result_code:
            raise RuntimeError('isolated SAM predictor failed; verify setup or split the shot and prompt again')
