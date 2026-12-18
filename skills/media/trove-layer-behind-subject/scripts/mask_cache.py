"""Publish immutable job-local entries by directory rename, after all decodes finish."""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np


def digest(path: Path) -> str:
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def key(data: dict) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def write(path: Path, mask: np.ndarray, shape: tuple[int, int]) -> None:
    if mask.shape != shape or not np.isfinite(mask).all():
        raise ValueError('expected one finite grayscale mask at display resolution')
    if mask.dtype == np.uint8:
        mask = mask.astype(np.uint16) * 257
    elif np.issubdtype(mask.dtype, np.floating):
        mask = np.rint(mask.clip(0, 1) * 65535).astype(np.uint16)
    elif mask.dtype != np.uint16:
        raise ValueError('mask must be uint8, uint16 or float')
    if not cv2.imwrite(str(path), mask):
        raise RuntimeError('cannot save matte; check disk space')


def read(path: Path) -> np.ndarray:
    mask = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if mask is None or mask.ndim != 2 or mask.dtype != np.uint16:
        raise RuntimeError('invalid grayscale 16-bit PNG in matte cache')
    return mask.astype(np.float32) / 65535


def entry(project: Path, namespace: str, token: str, expected: set[str], build: Callable[[Path], None]) -> tuple[Path, bool]:
    base = project / 'mask-cache'
    parent = base / namespace
    dest = parent / token
    if any(p.is_symlink() for p in (base, parent, dest)):
        raise RuntimeError('refusing symlinked mask cache')
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    manifest = 'hashes.json'
    if dest.exists():
        error = f'corrupt {namespace} cache {token}; start a new job or move the damaged entry aside'
        if {p.name for p in dest.iterdir() if p.is_file() and not p.is_symlink()} != expected | {manifest}:
            raise RuntimeError(error)
        try:
            hashes = json.loads((dest / manifest).read_text())
        except (ValueError, OSError) as exc:
            raise RuntimeError(error) from exc
        if not isinstance(hashes, dict) or set(hashes) != expected or any(digest(dest/name) != hashes[name] for name in expected):
            raise RuntimeError(error)
        return dest, True
    stage = Path(tempfile.mkdtemp(dir=parent))
    try:
        build(stage)
        if {p.name for p in stage.iterdir()} != expected:
            raise RuntimeError('incomplete mask cache; no entry published')
        hashes = {name: digest(stage/name) for name in sorted(expected)}
        (stage/manifest).write_text(json.dumps(hashes))
        stage.rename(dest)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return dest, False
