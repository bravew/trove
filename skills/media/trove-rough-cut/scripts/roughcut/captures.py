"""Small contact strips at the storyboard's actual source In points."""
from __future__ import annotations

import hashlib
import json
from contextlib import closing

from PIL import Image

from . import decode, sheets
from .common import Job, RoughCutError, parse_fraction
from .picture import load_photo


def _still(job: Job, settings: dict, entry: dict, when: float) -> Image.Image:
    original = job.media_path(entry['path'], settings)
    turn = int(entry.get('rotate_fix') or 0)
    if entry['kind'] == 'photo':
        photo = load_photo(original, turn)
        photo.thumbnail(sheets.CELL)
        return photo
    source = sheets.picture_source(job, entry, settings)
    size = decode.fit(decode.display_size(decode.probe(source)), sheets.CELL[0])
    filters, _ = sheets.viewing_filters(entry, source, original, settings.get('viewing_lut'))
    with closing(decode.read_frames(source, size, filters=filters, start=when, duration=0.25)) as frames:
        _, frame = next(frames)
        return sheets.to_image(frame, turn)


def scene_strips(job: Job, number: int, shots: list[dict], media: dict) -> list[str]:
    """Hash the inputs, not the revision: moving a scene need not decode it again."""
    if not job.job_file.is_file():
        return []
    settings = job.load()
    sources = [(shot, media[shot['media']]) for shot in shots if shot.get('media') in media]
    if not sources:
        return []
    key = [[shot['id'], shot.get('in'), entry['path'], entry.get('fingerprint'), entry.get('mtime'), entry.get('rotate_fix')]
           for shot, entry in sources]
    digest = hashlib.sha256(json.dumps([number, key, settings.get('viewing_lut')], sort_keys=True).encode()).hexdigest()[:16]
    prefix = f'board-{digest}'
    cached = sorted(job.sheets_dir.glob(f'{prefix}-*.jpg'))
    if cached:
        return [f'sheets/{p.name}' for p in cached]
    strip = sheets.Strip(f'Scene {number}', 'Source pictures at the cuts')
    for shot, entry in sources:
        when = float(parse_fraction(shot.get('in', 0)))
        try:
            picture = _still(job, settings, entry, when)
        except (RoughCutError, OSError, StopIteration, ValueError):
            # A moved or offline source should not prevent saving a text edit.
            continue
        label = shot['id'] + '  ' + entry['id']
        if entry['kind'] == 'video':
            label += '  ' + sheets.clock_label(when)
        strip.cells.append((label, picture, None))
    if not strip.cells:
        return []
    pages = sheets.write_sheets([strip], job.sheets_dir, prefix, min(len(strip.cells), 4))
    return [name for name, _, _ in pages[strip.media_id]]
