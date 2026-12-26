"""A film of stills, including the join across the end of the file."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from roughcut import descriptions, metadata, photofilm, picture, storyboard, transitions
from roughcut.common import Job, RoughCutError, read_json, write_json
from roughcut.timeline import validate_timeline


@pytest.mark.parametrize('style', [None, *transitions.STYLES])
@pytest.mark.parametrize('depth', [8, 10])
def test_endpoints_and_depth(style: str | None, depth: int) -> None:
    rng = np.random.default_rng(42)
    size = (160, 90)
    a, b = rng.integers(0, 1 << depth, (2, 160 * 90 * 3 // 2), dtype=np.uint8 if depth == 8 else np.uint16)
    for t, expected in [(0, a), (1, b)]:
        assert np.array_equal(transitions.blend(style, a, b, t, size), expected)
    mid = transitions.blend(style, a, b, 0.5, size, 235 << (depth - 8))
    assert mid.dtype == a.dtype and mid.shape == a.shape and mid.max() < 1 << depth
    assert not np.array_equal(mid, a) and not np.array_equal(mid, b)


def test_description_fallbacks(tmp_path: Path) -> None:
    path = tmp_path / 'still.jpg'
    image = Image.new('RGB', (256, 144))
    exif = Image.Exif()
    exif[270] = 'Pier 2025-03-04 05:06 20.123 S, 40.123 W'
    image.save(path, exif=exif)
    info = metadata.probe_photo(path)
    assert info['captured']['local'] == '2025-03-04T05:06:00'
    assert info['captured']['source'] == 'description'
    assert info['gps']['lat'] == -20.123 and info['gps']['lng'] == -40.123
    assert not descriptions.clean('format: 0; filter: 0; filterMask: null;')
    image.save(path)
    path.with_suffix('.xmp').write_text('<dc:description><rdf:Alt><rdf:li>Boats &amp; birds</rdf:li></rdf:Alt></dc:description>')
    assert metadata.probe_photo(path)['description'] == 'Boats & birds'
    path.with_name('still.jpg.supplemental-metadata.json').write_text(json.dumps({
        'photoTakenTime': {'timestamp': '1700000000'}, 'geoData': {'latitude': 0, 'longitude': 0},
        'geoDataExif': {'latitude': 22, 'longitude': 44}}))
    info = metadata.probe_photo(path)
    assert info['captured']['source'] == 'google-json' and info['gps']['lat'] == 22
    assert descriptions.written_position('91.234, 45.987') is None


def test_size_uses_upright_pixels() -> None:
    assert photofilm.film_size([(2304, 4096)] * 3 + [(640, 480)])[0] == [2160, 3840]
    assert photofilm.film_size([(6000, 4000)], 'square')[0] == [2160, 2160]
    assert storyboard._default_format([({}, {'kind': 'photo', 'rotation': 90, 'size': [5600, 3200]})])[1] == [2160, 3840]


def test_display_all_photos_loop_and_draft(tmp_path: Path) -> None:
    job = Job(tmp_path / 'job')
    write_json(job.job_file, {'schema': 1, 'media_root': str(tmp_path)})
    files = []
    for n, colour in enumerate(['red', 'red', 'green', 'white']):
        path = tmp_path / f'{n}.png'
        Image.new('RGB', (400, 224), colour).save(path)
        files.append({'id': f'm{n}', 'kind': 'photo', 'path': path.name, 'description': 'A pier', 'size': [400, 224],
                      'captured': {'local': f'2025-02-0{1 + n // 3}T08:14:0{n}'}})
    media = {'schema': 1, 'files': files[::-1]}
    write_json(job.media_file, media)
    options = dict(look='display', pace='quick', length=12, loop=True, shape=None, captions=False, replace=False)
    result = photofilm.plan(job, **options)
    assert result['photos'] == 4 and len(result['scenes']) == 2 and abs(result['seconds'] - 12) < 0.2
    with pytest.raises(RoughCutError, match='--replace'):
        photofilm.plan(job, **options)
    draft = read_json(job.directory / photofilm.DRAFT)
    shots = [item for scene in draft['scenes'] for item in scene['items']]
    assert [s['media'] for s in shots] == ['m0', 'm1', 'm2', 'm3']
    assert len({s['length'] for s in shots}) > 1
    timeline = storyboard.from_draft(draft, media, None, None)
    validate_timeline(timeline, media)
    board = storyboard.render(job, timeline, media, None)
    assert 'slide-left' in board and not storyboard.parse(board).problems
    segments = picture.flatten(timeline)
    first, last = segments[0], segments[-1]
    assert (first.a, first.b) == (last.a, last.b) and first.style == last.style == 'slide-left'
    assert first.start - first.fade_start == last.frames
    assert first.shift_a == -last.shift_b == sum(s.frames for s in segments)
    assert picture.reach(timeline)[first.b][0] == last.frames
    photofilm.plan(job, **{**options, 'captions': True, 'replace': True})
    captioned = storyboard.from_draft(read_json(job.directory / photofilm.DRAFT), media, None, None)
    assert len(captioned['tracks'][1]['items']) == 4


def test_motion_continues_during_fades() -> None:
    photo = Image.fromarray(np.random.default_rng(4).integers(0, 256, (180, 320, 3), dtype=np.uint8))
    frames = list(picture.photo_frames(photo, (160, 90), {'frames': 30, 'move': 'pan-right'}, -5, 40, seen=(5, 5)))
    assert all(not np.array_equal(a, b) for a, b in zip(frames, frames[1:]))
