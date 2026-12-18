"""Lossless virtual CFR working picture: map output slots to indexed source bytes.

No fps filter, resampling of audio or intermediate movie. A held frame retains
its original source identity for inference, even across preview reruns.
"""
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

import numpy as np

from composite import frames, upright
from timeline import Schedule


def reader(path: Path, info: dict, clock: Schedule) -> Callable[[Iterable[int]],Iterator[tuple[int,np.ndarray]]]:
    first_slot: dict[int,int] = {}
    for i in clock.active:
        first_slot.setdefault(clock.indices[i],i)

    def get_rgb(indices: Iterable[int]) -> Iterator[tuple[int,np.ndarray]]:
        wanted = list(indices)
        if wanted != sorted(set(wanted)) or not first_slot.keys() >= set(wanted):
            raise ValueError('inference request outside the distinct active source map')
        for slot,raw in frames(path,info,clock,[first_slot[s] for s in wanted]):
            yield clock.indices[slot],upright(raw,info)

    return get_rgb
