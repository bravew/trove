"""Assemble editable tracks in OpenFilm's top-to-bottom compositing order."""

import hashlib
from collections.abc import Callable
from fractions import Fraction
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

from roughcut.common import (
    Job,
    RoughCutError,
    ensure_within,
    parse_fraction,
    parse_rate,
    round_frames,
)
from roughcut.picture import fills_frame
from roughcut.soundtrack import dialogue_items
from roughcut.subtitles import with_subtitles
from roughcut.timeline import (
    load_media,
    load_timeline,
    main_track,
    media_index,
    timeline_length_frames,
    visible_tracks,
)

from .audio import duck_camera
from .media import make_playable, place_asset
from .timing import span_ms


def _project_subtitles(job: Job, timeline: dict, media: dict) -> dict:
    projected = with_subtitles(job, timeline, media)
    if projected is timeline:
        return timeline
    # The projection numbers cues in display order. Cut instead needs an identity
    # that survives earlier insertions, corrected words and a moved/replayed shot.
    rate = parse_rate(timeline['rate'])
    shots = [item for item in dialogue_items(timeline) if item['type'] == 'clip']
    for cue in projected['tracks'][-1]['items']:
        shot = next(s for s in shots if s['at'] <= cue['at'] < s['at'] + s['frames'])
        frame = round_frames(parse_fraction(shot['in']), rate) + cue['at'] - shot['at']
        key = f"{shot['id']}\0{shot['media']}\0{frame}"
        # 33 characters, outside the namespace of timeline item ids (32 max).
        cue['id'] = 'subtitle-' + hashlib.sha256(key.encode()).hexdigest()[:24]
    return projected


def context(job: Job, project_root: Path | None) -> SimpleNamespace:
    media_doc = load_media(job.media_file)
    timeline = _project_subtitles(job, load_timeline(job.timeline_file, media_doc), media_doc)
    film_dir = project_root or job.directory / 'openfilm' / 'standalone'
    assets = ensure_within(film_dir, film_dir / ('assets/trove-autocut' if project_root else 'assets'))
    assets.mkdir(parents=True, exist_ok=True)
    if assets.is_relative_to(job.media_root().resolve()):
        marker = assets / '.trove-openfilm-output'
        if not marker.is_file():
            if any(assets.iterdir()):
                raise RoughCutError(f'Refusing to hide an existing non-empty folder from ingest: {assets}')
            marker.touch(exist_ok=False)
    ctx = SimpleNamespace(
        job=job, timeline=timeline, media_doc=media_doc, media_index=media_index(media_doc),
        rate=parse_rate(timeline['rate']), size=tuple(timeline['size']), project_root=project_root,
        notes=[], keyframe_dict={}, asset_dir=assets, assets_written=[], probes={},
        rel_to_film=lambda path: Path(path).resolve().relative_to(film_dir).as_posix(),
    )
    ctx.place_asset = lambda src_path, sub, ext=None: place_asset(src_path, sub, ext, ctx)
    ctx.make_playable = lambda entry, item: make_playable(entry, item, ctx)
    return ctx


def straight(items: list[dict], ctx: SimpleNamespace) -> list[dict]:
    clips = []
    for item in items:
        entry = ctx.media_index[item['media']]
        start = parse_fraction(item.get('in', 0))
        attrs = {'data-trove': item['id']}
        if 'scene' in item:
            attrs['data-trove-scene'] = str(item['scene'])
        at, duration = span_ms(item['at'], item['at'] + item['frames'], ctx.rate)
        clip = {
            'id': item['id'], 'src': ctx.make_playable(entry, item), 'attrs': attrs,
            'at': at / 1000,
            'time': [float(start), float(start + Fraction(duration, 1000))],
        }
        if item['type'] == 'photo':
            fill = fills_frame(tuple(entry.get('size') or ctx.size), ctx.size)
            clip['style'] = 'object-fit: cover' if fill else 'object-fit: contain; --of-fill: blur 60'
        else:
            clip['volume'] = 0 if item.get('mute') else 10 ** (float(item.get('gain', 0)) / 20)
        clips.append(clip)
    return clips


def extension(ctx: SimpleNamespace, module: str, method: str, args: tuple, fallback: Callable) -> dict | list:
    try:
        builder = getattr(import_module(f'.{module}', __package__), method)
        return builder(*args, ctx)
    except Exception as exc:
        # A missing optional builder must not hide the loss from the export report.
        ctx.notes.append(f'{module}: {exc}')
        return fallback()


def add_tracks(tracks: list[dict], name: str, role: str, clips: list[dict]) -> None:
    """Place overlapping overlays in independent lanes, never truncate a shot."""
    lanes = []
    for clip in sorted(clips, key=lambda c: c['at']):
        lane = next((row for row in lanes if row[0] <= clip['at'] + 1e-7), None)
        if lane is None:
            if lanes and role == 'main':
                raise RoughCutError(f"Overlapping main clip {clip['id']}; film not applied")
            lane = [0, []]
            lanes.append(lane)
        lane[0] = clip['at'] + (clip['time'][1] - clip['time'][0]) / clip.get('speed', 1)
        lane[1].append(clip)
    for index, (_, row) in enumerate(lanes):
        tracks.append({'name': name if not index else f'{name} {index+1}', 'role': role, 'clips': row})


def assemble(ctx: SimpleNamespace) -> dict:
    timeline = ctx.timeline
    main = main_track(timeline)['items']
    pictures = [item for item in main if item['type'] not in {'title', 'map'}]
    maps = [item for item in main if item['type'] == 'map']
    titles, overlays = [], []
    for track in visible_tracks(timeline):
        titles.extend(item for item in track['items'] if item['type'] == 'title')
        if track.get('role') == 'overlay':
            overlays.extend(item for item in track['items'] if item['type'] in {'broll', 'clip', 'photo'})

    def simple_picture() -> dict:
        ctx.keyframe_dict.clear()
        ctx.notes.append('Straight cuts only: no dissolves, photo moves or colour grading.')
        return {'main': straight(pictures, ctx), 'heads': []}

    # Maps go along so a dissolve after one becomes a hard cut rather than a fade from black.
    picture = extension(ctx, 'picture', 'build_main_track', (pictures + maps,), simple_picture)
    map_clips = extension(ctx, 'maps', 'build_maps', (), lambda: straight(maps, ctx)) if maps else []
    title_clips = extension(ctx, 'titles', 'build_titles', (titles,), list) if titles else []
    audio = extension(ctx, 'audio', 'build_audio', (timeline['tracks'],), dict)
    camera = duck_camera(picture['main'] + picture['heads'] + map_clips, ctx)
    overlay_clips = straight(overlays, ctx)
    for clip in overlay_clips:
        if 'volume' in clip:
            clip['volume'] = 0  # Trove's mix never plays b-roll sound
    tracks = []
    add_tracks(tracks, 'Titles', 'titles', title_clips)
    add_tracks(tracks, 'B-roll', 'overlay', overlay_clips)
    add_tracks(tracks, 'Dissolve heads', 'heads', picture['heads'])
    add_tracks(tracks, 'V1', 'main', picture['main'] + map_clips)
    add_tracks(tracks, 'Music', 'music', audio.get('music', []))
    add_tracks(tracks, 'Sound', 'sfx', audio.get('sfx', []) + camera)
    if not any(t['role'] in {'main', 'titles'} for t in tracks):
        raise RoughCutError('No playable pictures: ' + '; '.join(ctx.notes))
    loop = timeline.get('features', {}).get('loop') or None
    frames = timeline_length_frames(timeline)
    seen = set()
    for track in tracks:
        for clip in track['clips']:
            if clip['id'] in seen:
                raise RoughCutError(f"Duplicate clip id {clip['id']}; film not applied")
            seen.add(clip['id'])
        # The plan is the merge baseline, so it holds exactly what the film gets.
        track['attrs'] = {'data-autocut-revision': str(timeline['revision']), 'data-trove-role': track['role']}
    return {
        'schema': 1, 'revision': timeline['revision'], 'jobDir': str(ctx.job.directory),
        'projectRoot': str(ctx.project_root) if ctx.project_root else None,
        'size': list(ctx.size), 'fps': float(ctx.rate), 'loop': loop,
        'durationSeconds': -1 if loop else float(frames / ctx.rate), 'tracks': tracks,
        'keyframes': ctx.keyframe_dict, 'notes': ctx.notes, 'assetsWritten': ctx.assets_written,
    }


def build_plan(job: Job, project_root: Path | None = None) -> dict:
    return assemble(context(job, project_root.resolve() if project_root else None))
