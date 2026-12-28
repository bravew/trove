import copy

import pytest

from roughcut import storyboard
from roughcut.common import RoughCutError, write_json
from roughcut.scene_edit import edit
from roughcut.timeline import main_track, validate_timeline
from test_scene_plan import reviewed


def film(tmp_path, *, song_s=60, frames=270):
    """Three 90 frame photos at 30 fps, with one song over them."""
    job, timeline, media = reviewed(tmp_path)
    media['files'] += [
        {'id': 'song', 'path': 'song.wav', 'kind': 'audio', 'duration': f'{song_s}/1'},
        {'id': 'own', 'path': 'own.wav', 'kind': 'audio', 'duration': '20/1'},
    ]
    timeline['tracks'].append({'id': 'A1', 'kind': 'audio', 'role': 'music', 'enabled': True, 'items': [
        {'id': 'mu001', 'type': 'clip', 'media': 'song', 'in': '2/1', 'at': 0, 'frames': frames}]})
    return job, timeline, media


def apply(job, timeline, media, kind, spec, frames=60):
    before = copy.deepcopy(timeline)
    new, notes = edit(job, timeline, media, kind, spec, frames)
    assert timeline == before
    validate_timeline(new, media=media)
    return new, notes


def shots(timeline):
    return [(i['id'], i['at'], i['frames']) for i in main_track(timeline)['items']]


def songs(timeline):
    return [(i['media'], i['at'], i['frames'], i['in']) for t in timeline['tracks'] if t.get('role') == 'music' for i in t['items']]


BODY = [('s0', 0, 90), ('s1', 90, 90), ('s2', 180, 90)]


def test_insert_replace_and_remove_both_ends(tmp_path):
    job, timeline, media = film(tmp_path)
    first, _ = apply(job, timeline, media, 'intro', {'title': 'Sea  days', 'theme': 'x'})
    title = main_track(first)['items'][0]
    assert (title['type'], title['text'], title['at'], title['frames']) == ('title', 'Sea days', 0, 60)
    assert title['bookend'] == {'title': 'Sea days', 'theme': 'x', 'music': 'continuous', 'kind': 'intro', 'frames': 60, 'beats': []}
    assert first['scenes'][0]['id'] == title['scene'] != 'sc001'
    assert shots(first)[1:] == [('s0', 60, 90), ('s1', 150, 90), ('s2', 240, 90)]
    assert songs(first) == [('song', 0, 330, '2/1')]

    both, _ = apply(job, first, media, 'outro', {'title': 'Home'}, 30)
    assert songs(both) == [('song', 0, 360, '2/1')]
    again, _ = apply(job, both, media, 'intro', {'title': 'Again'}, 45)
    assert main_track(again)['items'][0]['id'] == title['id']
    assert len(again['scenes']) == 3
    assert songs(again) == [('song', 0, 345, '2/1')]

    less, _ = apply(job, again, media, 'intro', None)
    none, _ = apply(job, less, media, 'outro', None)
    assert shots(none) == BODY
    assert songs(none) == songs(timeline)
    assert none['scenes'] == timeline['scenes']
    same, notes = apply(job, none, media, 'outro', None)
    assert same == none and notes == ['there is no outro to remove']


def test_a_song_timed_to_the_end_still_ends_the_film_with_scenes(tmp_path):
    job, timeline, media = film(tmp_path)
    music = next(t for t in timeline['tracks'] if t.get('role') == 'music')
    music['items'] = [
        {'id': 'mu001', 'type': 'clip', 'media': 'song', 'in': '0/1', 'at': 0, 'frames': 150},
        {'id': 'mu002', 'type': 'clip', 'media': 'own', 'in': '0/1', 'at': 150, 'frames': 120, 'ends': 'film'},
    ]
    ended, _ = apply(job, timeline, media, 'outro', {'title': 'Home'}, 60)
    assert songs(ended) == [('song', 0, 210, '0/1'), ('own', 210, 120, '0/1')]
    back, _ = apply(job, ended, media, 'outro', None)
    assert songs(back) == songs(timeline)


def test_one_end_timed_song_reaches_back_to_cover_a_new_outro(tmp_path):
    job, timeline, media = film(tmp_path)
    item = next(t for t in timeline['tracks'] if t.get('role') == 'music')['items'][0]
    item.update({'in': '50/1', 'ends': 'film'})
    longer, _ = apply(job, timeline, media, 'outro', {'title': 'Home'}, 60)
    assert songs(longer) == [('song', 0, 330, '48/1')]


def test_natural_music_stays_on_the_cut_and_keeps_beats(tmp_path):
    job, timeline, media = film(tmp_path)
    main_track(timeline)['items'][1]['beat'] = {'n': 3, 'error_frames': 0}
    first, _ = apply(job, timeline, media, 'intro', {'title': 'A', 'music': 'natural'})
    both, _ = apply(job, first, media, 'outro', {'title': 'B', 'music': 'natural'})
    assert songs(both) == [('song', 60, 270, '2/1')]
    assert main_track(both)['items'][2]['beat']['n'] == 3
    swapped, notes = apply(job, both, media, 'intro', {'title': 'A', 'music': 'continuous'})
    assert songs(swapped) == [('song', 0, 330, '2/1')]
    assert 'beat' not in main_track(swapped)['items'][2]
    assert any('no longer on their beat' in n for n in notes)


def test_dedicated_song_is_marked_and_removed(tmp_path):
    job, timeline, media = film(tmp_path)
    first, _ = apply(job, timeline, media, 'intro', {'title': 'A', 'music': 'dedicated', 'song': 'own'})
    both, _ = apply(job, first, media, 'outro', {'title': 'B', 'music': 'dedicated', 'song': 'own'})
    assert songs(both) == [('own', 0, 60, '0/1'), ('song', 60, 270, '2/1'), ('own', 330, 60, '0/1')]
    less, _ = apply(job, both, media, 'intro', None)
    assert songs(less) == [('song', 0, 270, '2/1'), ('own', 270, 60, '0/1')]
    none, _ = apply(job, less, media, 'outro', None)
    assert songs(none) == songs(timeline)
    assert 'transition' not in none['tracks'][-1]['items'][0]
    with pytest.raises(RoughCutError, match='twice'):
        edit(job, timeline, media, 'intro', {'title': 'A', 'music': 'dedicated', 'song': 'song'}, 60)


def test_later_cues_move_with_their_shots_and_short_song_is_reported(tmp_path):
    job, timeline, media = film(tmp_path, song_s=8, frames=180)
    track = timeline['tracks'][-1]['items']
    track.append({'id': 'mu002', 'type': 'clip', 'media': 'own', 'in': '0/1', 'at': 180, 'frames': 90,
                  'transition': {'kind': 'dissolve', 'frames': 30}})
    first, _ = apply(job, timeline, media, 'intro', {'title': 'A'})
    assert songs(first) == [('song', 0, 180, '2/1'), ('own', 240, 90, '0/1')]
    back, _ = apply(job, first, media, 'intro', None)
    assert back['tracks'][-1]['items'] == track


def test_overlays_follow_and_covered_titles_are_protected(tmp_path):
    job, timeline, media = film(tmp_path)
    over = {'id': 't001', 'type': 'title', 'text': 'Here', 'at': 100, 'frames': 30}
    timeline['tracks'].insert(1, {'id': 'titles', 'kind': 'video', 'role': 'overlay', 'enabled': True, 'items': [over]})
    timeline['markers'] = [{'at': 95, 'label': 'wave'}]
    first, _ = apply(job, timeline, media, 'intro', {'title': 'A'})
    assert main_track(first)['items'][0]['id'] == 't002'
    assert first['tracks'][1]['items'][0]['at'] == 160 and first['markers'][0]['at'] == 155
    first['tracks'][1]['items'].insert(0, {'id': 't003', 'type': 'title', 'text': 'On it', 'at': 10, 'frames': 20})
    shorter, _ = apply(job, first, media, 'intro', {'title': 'B'}, 45)
    assert [i['at'] for i in shorter['tracks'][1]['items']] == [10, 145]
    with pytest.raises(RoughCutError, match='t003'):
        edit(job, first, media, 'intro', None, 0)


def test_beats_are_local_frames_and_result_commits(tmp_path):
    job, timeline, media = film(tmp_path)
    write_json(job.music_file, {'schema': 1, 'track': 'song.wav', 'media': 'song', 'mode': 'off',
                                'beats': [{'t': f'{n}/1', 'strength': 1} for n in range(1, 30)]})
    first, _ = apply(job, timeline, media, 'intro', {'title': 'A'})
    assert main_track(first)['items'][0]['bookend']['beats'] == [0, 30]
    both, _ = apply(job, first, media, 'outro', {'title': 'B'})
    assert main_track(both)['items'][-1]['bookend']['beats'] == [0, 30]
    storyboard.commit(job, both, media, None)
    assert not storyboard.pending(job).edits
    assert main_track(storyboard.load_timeline(job.timeline_file, media=media))['items'][0]['bookend']['kind'] == 'intro'


@pytest.mark.parametrize('kind, spec, frames, match', [
    ('middle', {'title': 'A'}, 30, 'intro or an outro'),
    ('intro', {'title': ' '}, 30, 'needs a title'),
    ('intro', {'title': 'A'}, 0, 'positive'),
    ('intro', {'title': 'A', 'music': 'loud'}, 30, 'one of'),
    ('intro', {'title': 'A', 'music': 'dedicated', 'song': 'p0'}, 30, 'audio file'),
    ('intro', {'title': 'A', 'song': 'own'}, 30, 'dedicated'),
])
def test_bad_requests_are_refused(tmp_path, kind, spec, frames, match):
    job, timeline, media = film(tmp_path)
    with pytest.raises(RoughCutError, match=match):
        edit(job, timeline, media, kind, spec, frames)
