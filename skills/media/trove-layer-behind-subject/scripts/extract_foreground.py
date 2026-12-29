"""Generate one grayscale holdout per selected output slot; never export subject RGB."""
from __future__ import annotations

import importlib
import json
import os
import shutil
import tempfile
import time
from argparse import Namespace
from collections.abc import Callable, Iterable, Iterator
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

import mask_cache as cache
import options
import composite
from composite import frames, upright
from mask_models import SAM_REVISION, WEIGHTS, weight
from probe import probe
from timeline import Schedule, schedule

RGBReader = Callable[[list[int]], Iterable[tuple[int, np.ndarray]]]


def cpu(project: Path) -> Callable[[np.ndarray], np.ndarray]:
    verified = weight(project, 'rembg')
    os.environ['U2NET_HOME'] = str(verified.parent)
    # rembg imports pymatting even for mask-only inference. Do not compile unused
    # matting kernels (their OpenMP runtime isn't present on a clean Apple Silicon job).
    os.environ['NUMBA_DISABLE_JIT'] = '1'
    rembg = importlib.import_module('rembg')
    session_type = importlib.import_module('rembg.sessions.birefnet_general').BiRefNetSessionGeneral
    # Never enter the library's model download branch or load an unverified nested copy.
    if session_type.resolve_existing(verified.name) != str(verified):
        raise RuntimeError('unexpected rembg cache location; rerun setup in a fresh job')
    session = rembg.new_session('birefnet-general', providers=['CPUExecutionProvider'])
    if session.inner_session.get_providers() != ['CPUExecutionProvider']:
        raise RuntimeError('expected ONNX CPU provider')

    def predict(rgb: np.ndarray) -> np.ndarray:
        return np.asarray(rembg.remove(Image.fromarray(rgb), session=session, only_mask=True))
    return predict


def refine(mask: np.ndarray, erode: int, feather: float) -> np.ndarray:
    if not 0 <= erode <= max(mask.shape) or not 0 <= feather <= max(mask.shape):
        raise ValueError('edge radius must not exceed display size')
    if erode:
        d = 2 * erode + 1
        mask = cv2.erode(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (d,d)))
    if feather:
        mask = cv2.GaussianBlur(mask, (0,0), sigmaX=feather)
    return mask.clip(0,1)


def fill_below(mask: np.ndarray) -> np.ndarray:
    """Make every pixel under the traced edge foreground, keeping the soft top edge."""
    solid = mask >= 0.5
    top = np.where(solid.any(axis=0), solid.argmax(axis=0), mask.shape[0])
    below = np.arange(mask.shape[0])[:, None] > top
    return np.maximum(mask, below.astype(mask.dtype))


TILE = 64
THIN_MIN = 48


def _thin(mask: np.ndarray) -> np.ndarray:
    """Per-tile area of structures narrower than about 0.3% of the short side (masts, cables, fingers)."""
    solid = (mask >= 0.5).astype(np.uint8)
    width = 2 * max(3, round(min(mask.shape) / 360)) + 1
    opened = cv2.morphologyEx(solid, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (width, width)))
    thin = (solid - opened).astype(np.float32)
    h, w = mask.shape
    rows, cols = -(-h // TILE), -(-w // TILE)
    padded = np.zeros((rows * TILE, cols * TILE), np.float32)
    padded[:h, :w] = thin
    return padded.reshape(rows, TILE, cols, TILE).sum(axis=(1, 3))


WINDOW = 15


def _dropouts(raw: Path, indices: list[int]) -> list[int]:
    """Frames where thin detail that persists in nearby frames mostly vanishes.

    Mattes drop a mast or antenna for runs of several frames, not just one, so compare each
    frame with the median of up to WINDOW source frames either side."""
    tiles = np.stack([_thin(cache.read(raw/f'{i:06d}.png')) for i in indices])
    found = []
    for k, i in enumerate(indices):
        near = [j for j, other in enumerate(indices) if j != k and abs(other - i) <= WINDOW]
        if len(near) < 4:
            continue  # sparse preview: too few nearby frames to judge
        steady = np.median(tiles[near], axis=0)
        # Allow a tile of motion: the detail may sit in a neighbouring tile this frame.
        current = cv2.dilate(tiles[k], np.ones((3, 3), np.uint8))
        if ((steady >= THIN_MIN) & (current < 0.5 * steady)).any():
            found.append(i)
    return found


def spans(frames: list[int]) -> str:
    runs: list[list[int]] = []
    for f in frames:
        if runs and f == runs[-1][1] + 1:
            runs[-1][1] = f
        else:
            runs.append([f, f])
    return ', '.join(str(a) if a == b else f'{a}-{b}' for a, b in runs)


def assess(raw: Path, indices: list[int], prompted: bool, *, rigid: bool = False) -> list[str]:
    warnings = _assess_area(raw, indices, prompted)
    if not rigid:
        dropped = _dropouts(raw, indices)
        if dropped:
            warnings.append(f'frames {spans(dropped)}: thin detail missing from the matte (mast, antenna, cable, fingers); '
                            'review every listed frame at 100% and add --holdout or switch to sam2')
    return warnings


def checked(reader: RGBReader, indices: list[int], shape: tuple[int,int]) -> Iterator[tuple[int, np.ndarray]]:
    seen = 0
    for i,rgb in reader(indices):
        if seen >= len(indices) or i != indices[seen] or rgb.shape != (*shape,3) or rgb.dtype != np.uint8:
            raise ValueError(f'wrong source ID or upright frame at {i}')
        seen += 1
        yield i,rgb
    if seen != len(indices):
        raise ValueError('missing source frames for matte extraction')


def _assess_area(raw: Path, indices: list[int], prompted: bool) -> list[str]:
    warnings = []
    previous = None
    absent = False
    for i in indices:
        mask = cache.read(raw/f'{i:06d}.png')
        area = mask.sum(dtype=np.float64)
        if area < 1:
            warnings.append(f'frame {i}: subject absent or lost; inspect the matte')
            previous = None
            absent = True
            continue
        center = np.array([mask.sum(axis=d) @ np.arange(mask.shape[1-d]) for d in (0,1)]) / area
        if prompted and absent:
            raise RuntimeError(f'frame {i}: possible reappearance; split and confirm a new prompt')
        if previous:
            ratio = area / previous[0]
            if not 0.4 <= ratio <= 2.5 or np.linalg.norm(center-previous[1]) > max(mask.shape)*0.2:
                message = f'frame {i}: abrupt change in area or position; check for drift or a cut'
                if prompted:
                    raise RuntimeError(message + '; split and prompt again')
                warnings.append(message)
        previous = area, center
    if previous is None and all('absent' in w for w in warnings) and len(warnings)==len(indices):
        warnings.append('all mattes empty: check selection before delivery')
    return warnings


def extract(a: Namespace, info: dict, clock: Schedule, run: Path, slots: list[int], get_rgb: RGBReader) -> dict:
    start = time.monotonic()
    if not slots or slots != sorted(set(slots)) or not set(slots).issubset(clock.active):
        raise ValueError('expected increasing active matte slots')
    indices = list(dict.fromkeys(clock.indices[i] for i in slots))
    shape = info['height'], info['width']
    required = shape[0] * shape[1] * 8 * len(slots) + 65536 * len(slots)
    if shutil.disk_usage(run).free < required:
        raise RuntimeError(f'need {required} bytes for matte generation; shorten the window')
    video = info['video']
    identity = dict(source=info['sha256'],stream=video['index'],geometry=shape,rotation=info['rotation'],
                    sar=video.get('sample_aspect_ratio'), map=clock.manifest(info),slots=slots,preprocess=2)
    model = dict(backend=a.backend)
    if a.backend in WEIGHTS:
        name, _, sha = WEIGHTS[a.backend]
        model.update(name=name,sha256=sha,point=a.point,box=a.box)
        if a.backend == 'sam2':
            model.update(revision=SAM_REVISION,device='cpu',cudaExtension=False)
        else:
            model.update(provider='CPUExecutionProvider',rembg='2.0.93')
    if a.backend == 'track':
        model.update(contour=cache.digest(a.occluder),reference=str(a.reference_time),homography=a.homography,tracker=2)
    raw_key = cache.key(dict(identity, model=model))
    below = a.fill_below
    edge = dict(raw=raw_key,erode=a.erode,feather=a.feather,revision=1)
    refined_key = cache.key(dict(edge,fillBelow=True) if below else edge)
    calls: list[int] = []

    def build(stage: Path) -> None:
        if a.backend == 'rembg':
            predict = cpu(a.project)
            for i, rgb in checked(get_rgb, indices, shape):
                calls.append(i)
                cache.write(stage/f'{i:06d}.png', predict(rgb), shape)
        elif a.backend == 'sam2':
            worker = importlib.import_module('tracking.prompted')
            worker.run(a, clock, run, stage, shape, indices, checked(get_rgb, indices, shape), calls)
        elif a.backend == 'track':
            tracker = importlib.import_module('track')
            tracker.render(a, clock, slots, shape, get_rgb, stage)
        else:
            raise ValueError('unknown matte backend')

    expected = {f'{i:06d}.png' for i in indices}
    if a.backend == 'track':
        expected |= {'track.json','reference.png','edge.png'}
    raw, hit = cache.entry(a.project,'raw',raw_key,expected,build)
    warnings = assess(raw, indices, a.backend == 'sam2', rigid=a.backend == 'track')
    if a.backend == 'track':
        for name in ('track.json','reference.png','edge.png'):
            shutil.copyfile(raw/name,run/name)
    elif a.lock_to_scene:
        tracker = importlib.import_module('track')
        scene_key = cache.key(dict(raw=raw_key,reference=str(a.reference_time),homography=a.homography,tracker=2))
        scene,_ = cache.entry(a.project,'scene',scene_key,{'track.json'},
                              lambda stage: tracker.render(a,clock,slots,shape,get_rgb,stage,raw))
        shutil.copyfile(scene/'track.json',run/'track.json')

    def refine_all(stage: Path) -> None:
        for i in slots:
            source = cache.read(raw/f'{clock.indices[i]:06d}.png')
            if below:
                source = fill_below(source)
            cache.write(stage/f'{i-clock.first:06d}.png',refine(source,a.erode,a.feather),shape)

    refined, edge_hit = cache.entry(a.project,'refined',refined_key,{f'{i-clock.first:06d}.png' for i in slots},refine_all)
    shutil.copytree(refined,run/'matte',ignore=shutil.ignore_patterns('hashes.json'))
    result = dict(schemaVersion=2,calls=calls,warnings=warnings,cacheHit=hit,refinedHit=edge_hit,
                  rawKey=raw_key,refinedKey=refined_key,model=model,slots=slots,estimatedBytes=required,
                  seconds=time.monotonic()-start)
    (run/'matte.json').write_text(json.dumps(result))
    return result


def main() -> None:
    a = options.parse(masks=True)
    if a.doctor or a.setup:
        raise ValueError('use run_sandwich.py for setup and doctor')
    info = probe(a.input)
    clock = schedule(info, a.start_time, a.end_time, a.normalize_fps)
    options.validate(a,info,clock)
    composite.DECODE = a.decode
    if a.dry_run:
        print(json.dumps(clock.manifest(info)))
        return
    a.project.mkdir(mode=0o700,parents=True,exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix='mattes-',dir=a.project))
    source_clock = replace(clock,indices=tuple(range(len(info['pts']))))

    def get_rgb(indices: list[int]) -> Iterator[tuple[int,np.ndarray]]:
        for i,raw in frames(a.input,info,source_clock,indices):
            yield i,upright(raw,info)

    extract(a,info,clock,run,sorted(a.preview_frames or clock.active),get_rgb)
    print(run/'matte.json')


if __name__ == '__main__':
    main()
