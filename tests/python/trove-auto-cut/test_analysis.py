"""From footage to evidence to a storyboard, without network access."""
from pathlib import Path

import pytest
from PIL import Image

from fixture_builder import _clip
from roughcut import analysis, cli, storyboard
from roughcut.common import Job, RoughCutError, read_json, write_json
from roughcut.timeline import timeline_length_frames


def test_overlapping_flags_do_not_hide_a_clean_tail() -> None:
    flags = [{'in': '6', 'out': '8'}, {'in': '3', 'out': '7'}, {'in': '1', 'out': '4'}]
    assert analysis.candidates(flags, 12) == [[8, 12]]


def test_mixed_review_and_storyboard(tmp_path: Path) -> None:
    job = Job(tmp_path / 'job')
    write_json(job.job_file, {'schema': 1, 'media_root': str(tmp_path)})
    _clip(tmp_path / 'v.mp4', '25', 3, audio=False)
    Image.new('RGB', (320, 180), 'orange').save(tmp_path / 'p.jpg')
    write_json(job.media_file, {'schema': 1, 'files': [
        {'id': 'v', 'path': 'v.mp4', 'kind': 'video', 'rate': '25/1', 'duration': '3/1', 'size': [320, 180]},
        {'id': 'p', 'path': 'p.jpg', 'kind': 'photo', 'size': [320, 180]}]})

    def run(*argv: str) -> dict:
        args = cli.build_parser().parse_args([*argv, '--job', str(job.directory)])
        return args.handler(args)

    assert run('analyze', '--estimate')['photos'] == 1 and not (job.directory / 'analysis.json').exists()
    assert run('analyze', '--quick')['unreviewed'] == ['v', 'p']
    full = run('analyze')
    assert len(full['sheets']) == 2 and all((job.directory / p).exists() for p in full['sheets'])
    signal = job.signals_dir / 'v.json'
    before = signal.stat().st_mtime_ns
    assert read_json(signal)['pass'] == 'full'
    run('analyze', '--quick')
    assert signal.stat().st_mtime_ns == before
    path = tmp_path / 'notes.json'
    review = {'what': 'Pier', 'kind': 'wide', 'use': [{'in': 1, 'out': 4, 'why': 'arrival'}]}
    notes = {'files': {'v': review, 'p': {'what': 'Fishing boat', 'kind': 'detail'}}, 'story': 'Coming home',
             'missing': [{'scene': 'Arrival', 'what': 'Birds', 'why': 'Reveal the coast', 'search': 'gulls', 'where': 'stock'}]}
    write_json(path, notes)
    with pytest.raises(RoughCutError, match='source range'):
        run('analyze', '--notes', str(path))
    review['use'][0]['out'] = 2
    write_json(path, notes)
    assert run('analyze', '--notes', str(path))['unreviewed'] == []
    assert 'Coming home' in (job.directory / 'analysis.md').read_text()
    draft = tmp_path / 'draft.json'
    write_json(draft, {'scenes': [{'title': 'Arrival', 'items': [{'media': 'v', 'in': '1', 'out': '2'}, {'media': 'p'}]}]})
    with pytest.raises(RoughCutError, match='nobody was asked'):
        run('storyboard', 'build', '--from', str(draft))
    asked = {'question': 'What should lead?', 'options': ['The boat', 'The people']}
    heat = {'fact': 'A hot day', 'evidence': 'web: city heat alert', 'sure': 'likely'}
    who = {'fact': 'Who is on the pier', 'evidence': 'v at 1 s, two people', 'sure': 'unknown'}
    for wrong in ({'interview': [{**asked, 'options': ['Only this']}]}, {'context': [{**heat, 'sure': 'maybe'}]}, {'context': [{'fact': 'x', 'sure': 'likely'}]}):
        write_json(path, wrong)
        with pytest.raises(RoughCutError):
            run('analyze', '--notes', str(path))
    write_json(path, {'context': [heat, who], 'interview': [asked]})
    assert run('analyze', '--notes', str(path))['to_ask'] == ['Who is on the pier', 'What should lead?']
    with pytest.raises(RoughCutError, match='nobody was asked'):
        run('storyboard', 'build', '--from', str(draft))
    write_json(path, {'interview': [{**asked, 'answer': 'The people'}]})
    run('analyze', '--notes', str(path))
    result = run('storyboard', 'build', '--from', str(draft))
    assert result['broll_ideas'] == 1 and result['unreviewed'] == []
    assert 'Still open, ask the user: Who is on the pier' in result['notes']
    board = job.storyboard_file.read_text()
    assert 'You chose: What should lead? The people.' in board
    assert '![Scene 1](sheets/board-' in board and 'gulls' in board
    assert len(list(job.sheets_dir.glob('board-*.jpg'))) == 1
    base = storyboard.parse(board)
    assert not base.problems and not storyboard.compare(base, base).requests
    assert 'gulls' in str(storyboard.compare(base, storyboard.parse(board.replace('| Ask |', '| Yes |'))).requests)
    Image.new('RGB', (320, 180), 'blue').save(tmp_path / 'p.jpg')
    with pytest.raises(RoughCutError, match='current footage'):
        run('analyze', '--notes', str(path))
    again = run('analyze')
    assert again['unreviewed'] == ['p'] and again['to_ask'] == ['Who is on the pier']
    assert analysis.answered(read_json(job.directory / 'analysis.json'))


def test_bed_longer_than_picture_does_not_extend_preview() -> None:
    tracks = [{'kind': kind, 'items': [{'at': 0, 'frames': length}]} for kind, length in [('video', 870), ('audio', 900)]]
    assert timeline_length_frames({'tracks': tracks}) == 870
