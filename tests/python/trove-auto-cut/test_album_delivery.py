"""Check the actual encoded motion, including fractional delivery rates."""
import json
import os
import subprocess
from fractions import Fraction

import numpy as np
import pytest
from PIL import Image

from roughcut import decode, photoclip, themes


def test_only_new_choices_use_the_album_renderer():
    assert len(themes.CURATED) == 16
    for name, design in themes.CURATED.items():
        assert len(set(design['layouts'])) == 3
        assert len(set(design['grounds'])) == len(set(design['motions'])) == 2
        assert themes.resolve(themes.selection({'theme': name}))['album']['theme'] == name
    assert 'album' not in themes.resolve({'theme': 'album'})
    saved = {'theme': 'album', 'edition': 2}
    for override in ({'scenes': ['table']}, {'motion': {'preset': 'travel'}}, {'template': 'local.html'}):
        assert 'album' not in themes.resolve(saved, override)


@pytest.mark.skipif(not photoclip.can_draw(), reason='requires Chrome and Node')
@pytest.mark.parametrize('rate', [Fraction(60), Fraction(60000, 1001)])
def test_encoded_detail_moves_each_frame(tmp_path, rate):
    size = (3840, 2160) if os.environ.get('ALBUM_UHD') and rate == 60 else (960, 540)
    frames = round(rate * Fraction(11, 2))
    settings = themes.resolve({'theme': 'editorial', 'edition': 2, 'frame': {'style': 'none'}})
    scene = photoclip._scene('album-page', settings, size, rate, frames, 0, None)
    photos = [(str(i), Image.new('RGB', size, color)) for i, color in enumerate(['#ff0000', '#0000ff'])]
    photoclip._write_scene(tmp_path, scene, photos, {}, size, settings['background'], None, None, None)
    out = tmp_path / 'album.mp4'
    photoclip._film(tmp_path / 'index.html', size, rate, frames, 0, out)
    stream = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(out)]))['streams'][0]
    assert (stream['width'], stream['height']) == size
    assert Fraction(stream['avg_frame_rate']) == rate and int(stream['nb_frames']) == frames
    # At 5.5 s the hold ends at 2.1 s. Follow the right edge over the central 0.6 s.
    edges = []
    for t, image in decode.read_frames(out, (960, 540)):
        if 2.4 <= t < 3:
            line = image[270]
            edges.append(np.flatnonzero((line[:, 0] > 180) & (line[:, 1] < 80))[-1])
    assert len(edges) in (35, 36, 37)
    assert all(-18 < delta < 0 for delta in np.diff(edges)), edges
