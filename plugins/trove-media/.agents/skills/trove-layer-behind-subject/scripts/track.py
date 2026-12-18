"""Track one rigid reference contour. Never chain resampled masks across frames."""
from __future__ import annotations

import json
import tempfile
from argparse import Namespace
from collections.abc import Callable, Iterable
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np

import mask_cache as cache
from timeline import Schedule

MIN_INLIERS = 10
MAX_LOCAL = 4.0
MAX_ERROR = 2.0
GRID = 80


def reference_mask(path: Path, shape: tuple[int,int]) -> np.ndarray:
    h,w = shape
    if path.suffix.lower() == '.json':
        obj = json.loads(path.read_text())
        if not isinstance(obj,dict) or obj.get('side') not in ('inside','outside'):
            raise ValueError('polygon requires explicit occluding side: inside or outside')
        points = np.asarray(obj.get('vertices'), dtype=np.float64)
        if (points.ndim != 2 or points.shape[1] != 2 or not 3 <= len(points) <= 10000 or
                not np.isfinite(points).all() or (points < 0).any() or (points > [w,h]).any() or
                cv2.contourArea(points.astype(np.float32)) < 1):
            raise ValueError('expected a nonempty polygon in upright display pixels')
        # Supersample the trace once; subsequent frames use the original float mask.
        large = np.zeros((h*4,w*4),np.uint8)
        cv2.fillPoly(large,[np.rint(points*4).astype(np.int32)],255)
        mask = cv2.resize(large,(w,h),interpolation=cv2.INTER_AREA).astype(np.float32)/255
        if obj['side'] == 'outside':
            mask = 1 - mask
    else:
        image = cv2.imread(str(path),cv2.IMREAD_UNCHANGED)
        if image is None or image.shape != shape or image.dtype not in (np.uint8,np.uint16):
            raise ValueError('expected one 8/16-bit grayscale reference mask in upright display size')
        mask = image.astype(np.float32)/np.iinfo(image.dtype).max
    if mask.max() <= 0.5 or mask.min() > 0.5:
        raise ValueError('reference has no visible contour')
    return mask


def evidence(folder: Path, gray: np.ndarray, mask: np.ndarray) -> None:
    stretched = cv2.normalize(gray,None,0,255,cv2.NORM_MINMAX)
    outline = cv2.morphologyEx((mask>0.5).astype(np.uint8),cv2.MORPH_GRADIENT,np.ones((3,3),np.uint8))
    y,x = np.nonzero(outline)
    # Sample separated edge positions without resizing the underlying plate.
    chosen = np.argsort(x)[np.linspace(0,len(x)-1,3,dtype=int)]
    crops=[]
    for j in chosen:
        x0 = max(0,min(int(x[j])-80,gray.shape[1]-160))
        y0 = max(0,min(int(y[j])-60,gray.shape[0]-120))
        crops.append(stretched[y0:y0+120,x0:x0+160])
    if not cv2.imwrite(str(folder/'reference.png'),stretched) or not cv2.imwrite(str(folder/'edge.png'),np.hstack(crops)):
        raise RuntimeError('cannot save reference evidence')


def reject(slot: int, reason: str) -> None:
    raise RuntimeError(f'frame {slot}: scene track failed ({reason}); split at the cut or choose a textured rigid contour')


def features(gray: np.ndarray, mask: np.ndarray, slot: int, background: bool) -> np.ndarray:
    occupied = (mask >= 0.5).astype(np.uint8)
    if background:
        selection = 1 - cv2.dilate(occupied,np.ones((17,17),np.uint8))
    else:
        radius = max(24,min(gray.shape)//10)
        edge = cv2.morphologyEx(occupied,cv2.MORPH_GRADIENT,np.ones((3,3),np.uint8))
        selection = cv2.dilate(edge,np.ones((2*radius+1,)*2,np.uint8))
    points = cv2.goodFeaturesToTrack(gray,1200,0.01,6,mask=selection,blockSize=5)
    if points is None or len(points)<MIN_INLIERS:
        reject(slot,'too few reference features')
    return points


def local_offsets(points: np.ndarray, delta: np.ndarray, shape: tuple[int,int]) -> np.ndarray:
    h,w = shape
    grid = np.zeros(((h+GRID-1)//GRID,(w+GRID-1)//GRID,2),np.float32)
    bins = np.floor(points / GRID).astype(int)
    for x,y in np.unique(bins,axis=0):
        nearby = np.all(bins == (x,y),axis=1)
        if nearby.sum() >= 3:
            grid[y,x] = np.median(delta[nearby],axis=0)
    return grid


def estimate(reference: np.ndarray, target: np.ndarray, points: np.ndarray, previous: np.ndarray,
             slot: int, homography: bool, exclude: np.ndarray | None = None) -> tuple[np.ndarray,np.ndarray,dict]:
    initial = cv2.perspectiveTransform(points,previous)
    tracked, forward, _ = cv2.calcOpticalFlowPyrLK(reference,target,points,initial,flags=cv2.OPTFLOW_USE_INITIAL_FLOW)
    returned, backward, _ = cv2.calcOpticalFlowPyrLK(target,reference,tracked,points.copy(),flags=cv2.OPTFLOW_USE_INITIAL_FLOW)
    valid = (forward.ravel() != 0) & (backward.ravel() != 0) & (np.linalg.norm((returned-points)[:,0],axis=1) <= 0.8)
    h,w = target.shape
    valid &= np.all((tracked[:,0]>=0)&(tracked[:,0]<[w,h]),axis=1)
    if exclude is not None:
        moving = cv2.dilate((exclude>=0.5).astype(np.uint8),np.ones((17,17),np.uint8))
        xy = tracked[valid,0].astype(int)
        valid[valid] &= moving[xy[:,1],xy[:,0]] == 0
    src,dst = points[valid,0],tracked[valid,0]
    if len(src) < MIN_INLIERS:
        reject(slot,'lost forward/backward features')
    if homography:
        matrix, inliers = cv2.findHomography(src,dst,cv2.RANSAC,5.0)
    else:
        affine, inliers = cv2.estimateAffinePartial2D(src,dst,method=cv2.RANSAC,ransacReprojThreshold=5.0)
        matrix = None if affine is None else np.vstack([affine,[0,0,1]])
    if matrix is None or not np.isfinite(matrix).all() or abs(np.linalg.det(matrix))<1e-6:
        reject(slot,'singular camera transform')
    valid = inliers.ravel().astype(bool)
    if valid.sum() < max(MIN_INLIERS,0.5*len(src),0.2*len(points)):
        reject(slot,'too few RANSAC inliers')
    predicted = cv2.perspectiveTransform(src[valid,None,:],matrix)[:,0]
    residual = dst[valid] - predicted
    offsets = local_offsets(src[valid],residual,target.shape)
    error = float(np.linalg.norm(residual,axis=1).mean())
    maximum = float(np.linalg.norm(offsets,axis=2).max())
    if error > MAX_ERROR or maximum > MAX_LOCAL:
        reject(slot,'residual exceeds pixel budget')
    return matrix, offsets, dict(inliers=int(valid.sum()),meanError=error,maxLocal=maximum)


def warp(mask: np.ndarray, matrix: np.ndarray, offsets: np.ndarray) -> np.ndarray:
    h,w = mask.shape
    inverse = np.linalg.inv(matrix)
    # Compute inverse coordinates in row strips, not multiple full-resolution grids.
    out = np.empty_like(mask)
    for y in range(0,h,256):
        yy,xx = np.mgrid[y:min(y+256,h),:w]
        coords = np.stack([xx,yy],axis=2).astype(np.float32)
        source = cv2.perspectiveTransform(coords,inverse)
        delta = cv2.remap(offsets,source/GRID-0.5,None,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
        source = cv2.perspectiveTransform(coords-delta,inverse)
        out[y:y+len(yy)] = cv2.remap(mask,source,None,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
    return out


def render(a: Namespace, clock: Schedule, slots: list[int], shape: tuple[int,int],
           get_rgb: Callable[[list[int]],Iterable[tuple[int,np.ndarray]]], stage: Path,
           foreground: Path | None = None) -> None:
    if a.reference_time is None:
        ref = (clock.first+clock.stop)//2
    else:
        ref = min(clock.active,key=lambda i:abs(Fraction(i,1)/clock.fps-a.reference_time))
    if foreground is not None and ref not in slots:
        raise ValueError(f'include reference frame {ref} in the scene-lock preview')
    ref_id = clock.indices[ref]
    mask = cache.read(foreground/f'{ref_id:06d}.png') if foreground else reference_mask(a.occluder,shape)
    # Step through every frame between the requested ones so a sparse preview tracks exactly as
    # the full render does; a 40-frame jump can exceed the LK pyramid. Only `slots` get mattes.
    walk = [i for i in clock.active if min(*slots,ref) <= i <= max(*slots,ref)]
    indices = sorted({clock.indices[i] for i in walk})
    first_slot = {clock.indices[i]:i for i in reversed(walk)}
    wanted = {clock.indices[i] for i in slots}
    pivot = indices.index(ref_id)
    matrices = {ref_id:np.eye(3)}
    stats = {}
    with tempfile.TemporaryDirectory(dir=stage) as folder:
        # Keep only reference + current luma in RAM while tracking out from the pivot.
        seen = 0
        for i,rgb in get_rgb(indices):
            if seen>=len(indices) or indices[seen]!=i or rgb.shape!=(*shape,3) or rgb.dtype!=np.uint8:
                raise ValueError(f'unexpected scene source at {i}')
            cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY).tofile(Path(folder)/str(i))
            seen += 1
        if seen != len(indices):
            raise ValueError('missing scene frame')
        reference = np.fromfile(Path(folder)/str(ref_id),np.uint8).reshape(shape)
        points = features(reference,mask,ref,foreground is not None)
        stats[ref_id] = dict(inliers=len(points),meanError=0.0,maxLocal=0.0)
        if foreground is None:
            evidence(stage,reference,mask)
            if ref_id in wanted:
                cache.write(stage/f'{ref_id:06d}.png',mask,shape)
        for direction in (indices[:pivot][::-1],indices[pivot+1:]):
            previous = matrices[ref_id]
            exclude = mask if foreground else None
            for i in direction:
                target = np.fromfile(Path(folder)/str(i),np.uint8).reshape(shape)
                if foreground and i in wanted:
                    exclude = cache.read(foreground/f'{i:06d}.png')
                # Between requested frames the nearest computed subject matte stands in for exclusion.
                matrix, offsets, stats[i] = estimate(reference,target,points,previous,first_slot[i],a.homography,exclude)
                if foreground is None and i in wanted:
                    cache.write(stage/f'{i:06d}.png',warp(mask,matrix,offsets),shape)
                matrices[i] = previous = matrix
    result = dict(schemaVersion=2,reference=ref,homography=a.homography,
                  transforms={str(i):matrices[clock.indices[i]].tolist() for i in slots},
                  statistics={str(i):stats[clock.indices[i]] for i in slots})
    (stage/'track.json').write_text(json.dumps(result,allow_nan=False))
