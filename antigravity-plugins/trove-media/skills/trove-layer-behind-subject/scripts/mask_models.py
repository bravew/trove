"""Public pins for setup and offline doctor. No non-stdlib imports here."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

# rembg v2.0.93, upstream MD5 7a35a0141cbbc80de11d9c9a28f52697.
# SHA-256 cross-checked with the LFS pointer in Jay0515/BiRefNet and
# varvedesign/varve crates/varve-bgremove/src/model.rs (972,666,916 bytes).
# SAM 2.1 uses the upstream facebook/sam2.1-hiera-tiny LFS object, not safetensors.
WEIGHTS = {
    'rembg': (
        'birefnet-general.onnx',
        'https://github.com/danielgatis/rembg/releases/download/v0.0.0/BiRefNet-general-epoch_244.onnx',
        '58f621f00f5d756097615970a88a791584600dcf7c45b18a0a6267535a1ebd3c',
    ),
    'sam2': (
        'sam2.1_hiera_tiny.pt',
        'https://huggingface.co/facebook/sam2.1-hiera-tiny/resolve/de431c4043854a71d8101e17995dfe596bf101a5/sam2.1_hiera_tiny.pt',
        '7402e0d864fa82708a20fbd15bc84245c2f26dff0eb43a4b5b93452deb34be69',
    ),
}
SAM_REVISION = '2b90b9f5ceec907a1c18123530e92e794ad901a4'
SAM_ARCHIVE = f'https://codeload.github.com/facebookresearch/sam2/tar.gz/{SAM_REVISION}'
SAM_SHA256 = '1f2fbfad3ffa38110368abac76c6ef9df9c282a66d5c2807bc94abf4d2fb30f8'
SAM_CONFIG = 'configs/sam2.1/sam2.1_hiera_t.yaml'


def sam_python(project: Path) -> Path:
    import_path = 'Scripts/python.exe' if os.name == 'nt' else 'bin/python'
    return project / '.sam2' / import_path


def weight(project: Path, backend: str) -> Path:
    filename, _, expected = WEIGHTS[backend]
    path = project / 'weights' / filename
    if not path.is_symlink() and path.is_file() and path.resolve().is_relative_to(project.resolve()):
        with path.open('rb') as handle:
            if hashlib.file_digest(handle, 'sha256').hexdigest() == expected:
                return path
    raise RuntimeError(f'missing or corrupt {filename}; run --setup --backend {backend} with approved weights')
