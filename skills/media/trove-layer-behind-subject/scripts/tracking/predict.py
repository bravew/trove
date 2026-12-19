"""Run inside the isolated SAM environment with -I. No imports from the host skill."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


def propagate(predictor: Any, data: dict, images: Path, result: Path) -> None:
    state = predictor.init_state(video_path=str(images), async_loading_frames=False)
    prompt = ({'points': [data['point']], 'labels': [1]} if data['point'] else {'box': data['box']})
    predictor.add_new_points_or_box(inference_state=state, frame_idx=0, obj_id=1, **prompt)
    seen = 0
    for n, ids, logits in predictor.propagate_in_video(state):
        if n != seen or n >= len(data['indices']) or list(ids) != [1]:
            raise RuntimeError(f'SAM returned wrong frame or subject ID at local index {seen}')
        values = logits[0,0].cpu().numpy()
        if values.shape != tuple(data['shape']) or not np.isfinite(values).all():
            raise RuntimeError(f'invalid SAM logits at local index {n}')
        mask = (values > 0).astype(np.uint16) * 65535
        Image.fromarray(mask).save(result/f"{data['indices'][n]:06d}.png")
        seen += 1
    if seen != len(data['indices']):
        raise RuntimeError('SAM ended before the last eligible frame')


if __name__ == '__main__':
    import torch
    from sam2.build_sam import build_sam2_video_predictor

    path, source, target, checkpoint, config = sys.argv[1:]
    job = json.loads(Path(path).read_text())
    with torch.inference_mode():
        model = build_sam2_video_predictor(config, checkpoint, device='cpu', apply_postprocessing=False)
        propagate(model, job, Path(source), Path(target))
