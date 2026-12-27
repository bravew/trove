"""Shared, dependency-free launcher and matte CLI."""
from __future__ import annotations

import argparse
import math
import re
from fractions import Fraction as F
from pathlib import Path

from delivery_policy import PROFILES, target_mbps
from timeline import Schedule, preview_points, seconds


def number(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError('expected a finite number')
    return result


def coords(value: str) -> tuple[float, ...]:
    return tuple(map(number, value.split(',')))


def local(value: str) -> Path:
    path = Path(value).expanduser()
    if not value.strip() or '://' in value or '..' in path.parts or path.is_symlink():
        raise ValueError('use a local path without traversal or symlinks')
    return path.resolve()


def rate(value: str) -> F:
    if not re.fullmatch(r'[1-9]\d*/[1-9]\d*', value):
        raise ValueError('expected positive NUM/DEN')
    return F(value)


def frame_list(value: str) -> tuple[int, ...] | str:
    return value if value == 'auto' else tuple(map(int, value.split(',')))


def parse(argv: list[str] | None = None, *, masks: bool = False) -> argparse.Namespace:
    p = argparse.ArgumentParser(allow_abbrev=False, description='Place one local layer behind a moving subject. Times are inclusive.')
    mode = p.add_mutually_exclusive_group()
    for name in ('setup', 'doctor', 'dry-run'):
        mode.add_argument('--'+name, action='store_true')
    p.add_argument('--project', type=local, required=True)
    for name in ('input', 'output', 'style', 'occluder', 'audio-path', 'bed-gain-keys'):
        p.add_argument('--'+name, type=local)
    p.add_argument('--holdout', type=local, help='extra foreground: polygon JSON or mask PNG (follows a scene track) or a folder of per-frame PNGs')
    p.add_argument('--fill-below', action='store_true', help='track only: everything under the traced roofline is foreground')
    for name in ('start-time', 'end-time', 'reference-time', 'audio-start', 'audio-trim', 'fade-in', 'fade-out'):
        p.add_argument('--'+name, type=seconds)
    p.add_argument('--normalize-fps', type=rate)
    p.add_argument('--backend', choices=['rembg', 'sam2', 'track'], default='rembg')
    p.add_argument('--point', type=coords)
    p.add_argument('--box', type=coords)
    p.add_argument('--homography', action='store_true')
    p.add_argument('--lock-to-scene', action='store_true')
    p.add_argument('--feather', type=number, default=1.)
    p.add_argument('--erode', type=int, default=0)
    content = p.add_mutually_exclusive_group()
    content.add_argument('--text')
    content.add_argument('--overlay', type=local)
    content.add_argument('--custom-layer', type=local)
    p.add_argument('--trust-custom-layer', action='store_true', help='execute reviewed TSX as arbitrary code')
    p.add_argument('--animation', choices=['pop', 'slide-up', 'tilt', 'rise-behind', 'none'])
    for name in ('shadow', 'shading', 'duck-speech'):
        p.add_argument('--'+name, action='store_true')
    for name, default in [('x', None), ('y', None), ('scale', 1.), ('rotation', 0.), ('layer-blur', None),
                          ('bloom', 0.), ('audio-volume', None)]:
        p.add_argument('--'+name, type=number, default=default)
    p.add_argument('--plate-match', choices=['auto', 'off'], default='auto')
    p.add_argument('--grain', type=lambda s: s if s == 'auto' else number(s), default='auto')
    p.add_argument('--seed', type=int, default=0)
    p.add_argument('--encode', choices=['smart', 'full'], default='smart')
    p.add_argument('--profile', choices=PROFILES, default='balanced', help='bitrate target of a full encode')
    p.add_argument('--codec', choices=['hevc', 'h264', 'source'], default='hevc',
                   help='codec of a full encode; h264 forces one for a source in another codec')
    p.add_argument('--decode', choices=['auto', 'software'], default='auto', help='auto uses the GPU decoder')
    p.add_argument('--qa-frames', type=int, choices=(3, 4, 5), default=5)
    p.add_argument('--preview-frames', type=frame_list, help="comma-separated absolute frames, or 'auto' for entrance, settle and exit")
    a = p.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    if a.project.is_relative_to(root) or (a.project.exists() and not a.project.is_dir()):
        p.error('choose a job directory outside the installation')
    if a.setup or a.doctor:
        if any(v != p.get_default(k) for k, v in vars(a).items() if k not in {'project','backend','duck_speech','setup','doctor'}):
            p.error('setup/doctor take only --project, --backend and --duck-speech')
        return a
    if not a.input or a.start_time is None or a.end_time is None or a.start_time > a.end_time:
        p.error('provide --input and ordered --start-time and --end-time')
    if not masks and not ((a.text or '').strip() or a.overlay or a.custom_layer):
        p.error('choose one nonempty --text, --overlay or --custom-layer')
    if bool(a.custom_layer) != a.trust_custom_layer:
        p.error('review the code first; --custom-layer requires --trust-custom-layer')
    if (a.point is not None) + (a.box is not None) != int(a.backend == 'sam2'):
        p.error('only sam2 requires exactly one --point or --box')
    if (a.point and len(a.point)!=2) or (a.box and (len(a.box)!=4 or a.box[0]>=a.box[2] or a.box[1]>=a.box[3])):
        p.error('expected X,Y or ordered X1,Y1,X2,Y2')
    if (a.backend == 'track') != bool(a.occluder):
        p.error('only track requires --occluder')
    if a.fill_below and a.backend != 'track':
        p.error('--fill-below applies to a traced --occluder (track backend)')
    if (a.homography or a.reference_time is not None) and not (a.lock_to_scene or a.backend == 'track'):
        p.error('reference and homography require scene tracking')
    if a.reference_time is not None and not a.start_time <= a.reference_time <= a.end_time:
        p.error('reference time must be in the effect window')
    if min(a.erode, a.feather, a.layer_blur or 0, a.bloom, 0 if a.grain=='auto' else a.grain) < 0 or a.scale <= 0:
        p.error('scale must be positive; edge and plate controls must be nonnegative')
    if not a.audio_path and (a.duck_speech or any(x is not None for x in (a.audio_volume,a.audio_start,a.audio_trim,a.fade_in,a.fade_out,a.bed_gain_keys))):
        p.error('audio controls require --audio-path')
    if a.audio_volume is None:
        a.audio_volume = 0.25
    if not 0 <= a.audio_volume <= 1:
        p.error('volume must be in [0,1]')
    for key in ('audio_start','audio_trim','fade_in','fade_out'):
        setattr(a, key, getattr(a, key) or F(0))
    a.animation = a.animation or ('pop' if a.text else 'none')
    a.output = a.output or a.project / 'final.mp4'
    if a.output.is_relative_to(root) or a.output == a.input or a.output.suffix.lower() != '.mp4' or (not masks and not a.preview_frames and a.output.exists()):
        p.error('choose a new .mp4 destination outside the installation')
    return a


def changes_codec(a: argparse.Namespace, video: dict) -> bool:
    """An H.264 request cannot be met by a smart render of another codec."""
    return getattr(a, 'codec', 'hevc') == 'h264' and video['codec_name'] != 'h264'


def delivery(a: argparse.Namespace, info: dict, clock: Schedule) -> tuple[dict, int | None]:
    """Video description and Mb/s of a full encode. Mb/s is None where the native encode is kept."""
    video = info['video']
    if info['chroma'] != '420' or info['depth'] not in (8, 10):
        return video, None
    wanted = getattr(a, 'codec', 'hevc')
    if wanted != 'source' and video['codec_name'] != wanted:
        eight, ten = ('Main', 'Main 10') if wanted == 'hevc' else ('High', 'High 10')
        video = dict(video, codec_name=wanted, profile=ten if info['depth'] == 10 else eight)
    mbps = target_mbps((video['width'], video['height']), clock.fps, getattr(a, 'profile', 'balanced'),
                       codec='hevc' if video['codec_name'] == 'hevc' else 'h264',
                       source_mbps=int(video['bit_rate']) / 1e6 if str(video.get('bit_rate')).isdigit() else None)
    return video, mbps


def validate(a: argparse.Namespace, info: dict, clock: Schedule) -> None:
    if changes_codec(a, info['video']) and (info['hdr'] or info['chroma'] != '420' or info['depth'] not in (8, 10)):
        raise ValueError('--codec h264 takes 4:2:0 sources without static HDR metadata; use hevc or source')
    if a.preview_frames == 'auto':
        a.preview_frames = tuple(preview_points(clock, a.reference_time))
    if a.preview_frames and (len(set(a.preview_frames)) != len(a.preview_frames) or not set(a.preview_frames).issubset(clock.active)):
        raise ValueError('preview frames must be distinct absolute frames inside the window')
    if any(not 0 <= n < (info['width'], info['height'])[i % 2] for i,n in enumerate(a.point or a.box or ())):
        raise ValueError('prompt outside upright display')
    if a.x is None:
        a.x = info['width']/2
    if a.y is None:
        a.y = info['height']/2
