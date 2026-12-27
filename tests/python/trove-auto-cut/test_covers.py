import argparse
import json
import subprocess

import numpy as np
import pytest
from PIL import Image
from roughcut import analysis, storyboard
from roughcut.common import RoughCutError, write_json
from roughcut.covers import ASPECTS, STYLES, add_cover, pick_image, run_cover
from roughcut.timeline import main_track
from test_scene_plan import reviewed


def cut(tmp_path):
    """A reviewed, applied cut with two eligible pictures, p0 and p1."""
    job, timeline, media = reviewed(tmp_path)
    review = json.loads((job.directory / 'analysis.json').read_text())
    review['bursts'] = []
    write_json(job.directory / 'analysis.json', review)
    board = storyboard.commit(job, timeline, media, None)
    return job, timeline, media, board


def cover(job, *words):
    parser = argparse.ArgumentParser()
    parser.add_argument('--job')
    add_cover(parser)
    return run_cover(parser.parse_args(['--job', str(job.directory), *words]))


def inside(box, safe):
    return box[0] >= safe[0] and box[1] >= safe[1] and box[2] <= safe[2] and box[3] <= safe[3]


def test_preview_writes_no_export(tmp_path):
    job = cut(tmp_path)[0]
    result = cover(job)
    assert result['command'] == 'cover'
    assert result['output'] == 'covers/preview/cover-landscape-cinematic.jpg'
    assert Image.open(job.directory / result['output']).size == (1280, 720)
    assert not (job.directory / 'covers' / 'cover.json').exists()
    assert not (job.directory / 'covers' / 'background-clean.png').exists()


@pytest.mark.parametrize('style', STYLES)
def test_every_style_keeps_words_safe_and_readable(tmp_path, style):
    job = cut(tmp_path)[0]
    result = cover(job, '--style', style, '--aspect', 'all', '--export', '--width', '960', '--guides',
                   '--title', 'A very long afternoon beside the quiet northern sea', '--subtitle', 'Two friends and one old boat')
    record = json.loads((job.directory / 'covers' / 'cover.json').read_text())
    for aspect, (a, b) in ASPECTS.items():
        row = record['aspects'][aspect]
        picture = Image.open(job.directory / row['file'])
        assert picture.size == tuple(row['size']) and abs(picture.width / picture.height - a / b) < 0.01
        assert Image.open(job.directory / row['clean']).size == picture.size
        assert inside(row['text'], row['safe'])
        assert row['contrast'] >= 4.5
        assert row['revision'] is not None and row['cut']
        assert len(row['sources']) == (2 if style == 'collage' else 1)
        assert f'covers/preview/guides-{aspect}-{style}.jpg' in result['files']
    assert result['output'] == 'covers/cover-landscape.jpg'
    assert record['background_aspect'] == 'landscape'
    assert Image.open(job.directory / 'covers' / 'background-clean.png').size == (960, 540)


def test_other_shapes_keep_the_film_background(tmp_path):
    job = cut(tmp_path)[0]
    cover(job, '--export', '--width', '640')
    before = (job.directory / 'covers' / 'background-clean.png').read_bytes()
    cover(job, '--export', '--width', '640', '--aspect', 'portrait', '--style', 'split', '--format', 'png')
    record = json.loads((job.directory / 'covers' / 'cover.json').read_text())
    assert set(record['aspects']) == {'landscape', 'portrait'}
    assert record['aspects']['portrait']['file'] == 'covers/cover-portrait.png'
    assert (job.directory / 'covers' / 'background-clean.png').read_bytes() == before


def test_clean_export_has_no_words(tmp_path):
    job = cut(tmp_path)[0]
    result = cover(job, '--clean', '--export', '--width', '640')
    assert result['output'] == 'covers/clean-landscape.png'
    assert not (job.directory / 'covers' / 'cover-landscape.jpg').exists()
    background = job.directory / 'covers' / 'background-clean.png'
    assert background.read_bytes() == (job.directory / 'covers' / 'clean-landscape.png').read_bytes()


def test_only_kept_pictures_of_the_applied_cut(tmp_path):
    job, _, _, board = cut(tmp_path)
    for key in ('p2', 'p3', 'nothing'):  # skipped, not in the cut, unknown
        with pytest.raises(RoughCutError, match='cannot be used'):
            cover(job, '--photo', key)
    job.storyboard_file.write_text(board.replace('Arrival', 'Departure'))
    with pytest.raises(RoughCutError):
        cover(job)


def test_catalog_compares_pictures_and_styles(tmp_path):
    job = cut(tmp_path)[0]
    result = cover(job, '--catalog')
    assert result['output'] == 'covers/catalog.jpg'
    assert result['styles'] == list(STYLES)
    assert sorted(row['media'] for row in result['candidates']) == ['p0', 'p1']
    assert Image.open(job.directory / result['output']).width > 480 * len(STYLES)
    with pytest.raises(RoughCutError, match='--catalog'):
        cover(job, '--catalog', '--export')


def test_focus_chooses_what_stays(tmp_path):
    job = cut(tmp_path)[0]
    design = Image.new('RGB', (1600, 400), 'red')
    design.paste((0, 0, 255), (800, 0, 1600, 400))
    design.save(tmp_path / 'design.png')
    seen = []
    for focus in ('0,0.5', '1,0.5'):
        cover(job, '--image', str(tmp_path / 'design.png'), '--aspect', 'square', '--focus', focus, '--export',
              '--clean', '--width', '400')
        seen.append(Image.open(job.directory / 'covers' / 'clean-square.png').getpixel((200, 100)))
    assert seen[0][0] > seen[0][2] and seen[1][2] > seen[1][0]
    with pytest.raises(RoughCutError, match='--focus'):
        cover(job, '--focus', '2,0')


def test_own_picture_needs_no_cut_and_is_checked(tmp_path):
    job = reviewed(tmp_path)[0]  # no storyboard yet
    Image.new('RGB', (800, 600), 'white').save(tmp_path / 'art.png')
    result = cover(job, '--image', str(tmp_path / 'art.png'), '--title', 'Winter', '--export', '--width', '640')
    assert 'this cover is not tied to a reviewed cut' in result['notes']
    row = json.loads((job.directory / 'covers' / 'cover.json').read_text())['aspects']['landscape']
    assert row['sources'][0]['name'] == 'art.png' and row['revision'] is None
    assert str(tmp_path) not in json.dumps(row)
    assert row['contrast'] >= 4.5  # white picture behind white words
    (tmp_path / 'art.svg').write_text('<svg/>')
    Image.new('RGB', (8, 8)).save(tmp_path / 'art.gif')
    for bad, words in (('https://example.com/a.png', 'local file'), (str(tmp_path / 'art.svg'), 'not a picture'),
                       (str(tmp_path / 'art.gif'), 'GIF'), (str(tmp_path / 'gone.png'), 'no picture')):
        with pytest.raises(RoughCutError, match=words):
            cover(job, '--image', bad, '--title', 'Winter')
    with pytest.raises(RoughCutError, match='storyboard'):
        cover(job)


def test_unfit_words_and_linked_folders_are_refused(tmp_path):
    job = cut(tmp_path)[0]
    with pytest.raises(RoughCutError, match='too long'):
        cover(job, '--title', 'sea ' * 200)
    outside = tmp_path / 'outside'
    outside.mkdir()
    (job.directory / 'covers').symlink_to(outside)
    with pytest.raises(RoughCutError, match='link'):
        cover(job, '--export')
    assert not list(outside.iterdir())


def test_pick_image_is_upright_and_keeps_shape(tmp_path):
    job, _, media, _ = cut(tmp_path)
    still = pick_image(job, media, {'media': 'p0'}, (100, 100))
    assert still.mode == 'RGB' and still.size == (178, 100)
    media['files'][0]['rotate_fix'] = 90
    assert pick_image(job, media, {'media': 'p0'}, (4000, 4000)).size == (360, 640)


def test_pick_image_reads_a_video_frame(tmp_path):
    job, _, media, _ = cut(tmp_path)
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=red:s=320x180:r=30:d=1', '-f', 'lavfi', '-i',
                    'color=blue:s=320x180:r=30:d=1', '-filter_complex', 'concat=n=2', '-pix_fmt', 'yuv420p',
                    str(tmp_path / 'clip.mp4')], check=True)
    media['files'].append({'id': 'v0', 'path': 'clip.mp4', 'kind': 'video', 'size': [320, 180], 'rotate_fix': 270})
    early = pick_image(job, media, {'media': 'v0', 'at': 0.2}, (4000, 4000))
    late = pick_image(job, media, {'media': 'v0', 'start': 1.0, 'seconds': 1.0}, (90, 90))
    assert early.size == (180, 320) and late.size == (90, 160)
    red, blue = np.asarray(early).mean((0, 1)), np.asarray(late).mean((0, 1))
    assert red[0] > 180 > red[2] and blue[2] > 180 > blue[0]


def test_video_of_the_cut_gives_a_frame_from_its_reviewed_range(tmp_path):
    job, timeline, media = reviewed(tmp_path)
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=640x360:r=30:d=3', '-pix_fmt', 'yuv420p',
                    str(tmp_path / 'clip.mp4')], check=True)
    entry = {'id': 'v0', 'path': 'clip.mp4', 'kind': 'video', 'size': [640, 360], 'duration': '3/1', 'rate': '30/1'}
    media['files'].append(entry)
    review = json.loads((job.directory / 'analysis.json').read_text())
    review['signatures']['v0'] = analysis._signature(job, entry)
    review['files']['v0'] = {'kind': 'video', 'pass': 'full', 'review': {'what': 'Waves', 'use': [{'in': '1/1', 'out': '5/2'}]}}
    write_json(job.media_file, media)
    write_json(job.directory / 'analysis.json', review)
    main_track(timeline)['items'].append(
        {'id': 'c0', 'type': 'clip', 'media': 'v0', 'in': '0/1', 'at': 270, 'frames': 90, 'scene': 'sc001'})
    storyboard.commit(job, timeline, media, None)
    cover(job, '--photo', 'v0', '--at', '2.0', '--export', '--width', '640')
    row = json.loads((job.directory / 'covers' / 'cover.json').read_text())['aspects']['landscape']
    assert row['sources'] == [{'kind': 'media', 'media': 'v0', 'shot': 'c0', 'at': 2.0, 'signature': review['signatures']['v0']}]
    with pytest.raises(RoughCutError, match='reviewed range'):
        cover(job, '--photo', 'v0', '--at', '0.2')
    cover(job, '--photo', 'v0', '--export', '--width', '640')
    row = json.loads((job.directory / 'covers' / 'cover.json').read_text())['aspects']['landscape']
    assert 1.0 <= row['sources'][0]['at'] <= 2.5
