"""Read-only local probe. Keep ffprobe stream fields intact for downstream audits."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from fractions import Fraction as F
from pathlib import Path
from typing import BinaryIO


def inspect(path: Path, *args: str) -> dict:
    result = subprocess.run(['ffprobe', '-v', 'error', '-protocol_whitelist', 'file', *args,
                             '-of', 'json', str(path.resolve(strict=True))], capture_output=True, check=True)
    if result.stderr.strip():
        raise ValueError('decoder error: ' + result.stderr.decode(errors='replace')[:400])
    return json.loads(result.stdout)


def select(streams: list[dict], kind: str) -> dict | None:
    return max((s for s in streams if s['codec_type'] == kind and not s.get('disposition', {}).get('attached_pic')),
               key=lambda s: s.get('disposition', {}).get('default', 0), default=None)


def closed(file: BinaryIO, packet: dict, video: dict) -> bool:
    """Sync flags include CRA/open GOP. Only IDR/BLA in length-prefixed MP4 is safe."""
    if 'pos' not in packet or video['codec_name'] not in ('h264', 'hevc'):
        return False
    file.seek(int(packet['pos']))
    end = file.tell() + int(packet['size'])
    length = int(video.get('nal_length_size', 4))
    if length not in (1, 2, 4):
        return False
    while file.tell() + length < end:
        size = int.from_bytes(file.read(length), 'big')
        if not size or file.tell() + size > end:
            return False
        header = file.read(1)[0]
        if video['codec_name'] == 'hevc':
            tag = (header >> 1) & 63
            if tag < 32:
                return 16 <= tag <= 20
        elif 1 <= (header & 31) <= 5:
            return header & 31 == 5
        file.seek(size - 1, 1)
    return False


def cadence(video: dict, frames: list[dict]) -> tuple[list[int], str | None, str]:
    if not frames or any('pts' not in frame for frame in frames):
        raise ValueError('missing presentation timestamp; repair input timing')
    pts = [int(frame['pts']) for frame in frames]
    tick = F(video['time_base'])
    if tick <= 0 or any(a >= b for a, b in zip(pts, pts[1:])):
        raise ValueError('invalid or unordered frame clock')
    tail = int(frames[-1].get('duration', frames[-1].get('pkt_duration', 0)))
    declared = int(video.get('duration_ts', 0))
    span = pts[-1] - pts[0]
    if not tail and int(video.get('start_pts', pts[0])) == pts[0]:
        tail = declared - span
    if tail <= 0 or (declared and abs(declared - span - tail) > 1):
        raise ValueError('unknown or conflicting video end; repair timestamps')
    for rate in ('r_frame_rate', 'avg_frame_rate'):
        if video.get(rate, '0/0') == '0/0':
            continue
        fps = F(video[rate])
        if fps <= 0 or tick * fps >= 1:
            continue
        if (abs((span + tail) * tick - len(pts) / fps) <= tick and
                all(abs((p - pts[0]) * tick - i / fps) <= tick for i, p in enumerate(pts))):
            return pts, str(fps), str(len(pts) / fps)
    return pts, None, str((span + tail) * tick)


def native(video: dict) -> dict:
    fmt = re.fullmatch(r'yuv(j?)(420|422|444)p(10le)?', video['pix_fmt'])
    if not fmt or video.get('color_range') not in ('tv', 'pc'):
        raise ValueError('need planar 8/10-bit YUV with explicit limited or full range')
    matrix, trc = video.get('color_space'), video.get('color_transfer')
    primaries = video.get('color_primaries')
    sdr = {'bt709', 'bt470bg', 'smpte170m'}
    if not ((matrix in sdr and primaries in sdr and trc in sdr | {'iec61966-2-1'}) or
            (matrix == 'bt2020nc' and primaries == 'bt2020' and trc in ('arib-std-b67', 'smpte2084'))):
        raise ValueError('need tagged BT.601/709 SDR or BT.2020 NCL HLG/PQ; provide a supported master, do not retag')
    width, height = video['width'], video['height']
    if fmt[2] != '444' and (width % 2 or (fmt[2] == '420' and height % 2)):
        raise ValueError('odd subsampled dimensions: crop to an even size')
    sar = F(video.get('sample_aspect_ratio', '1:1').replace(':', '/'))
    if sar <= 0:
        raise ValueError('invalid pixel aspect ratio')
    width = round(width * sar)
    rotation = 0
    for side in video.get('side_data_list', []):
        if side['side_data_type'] == 'Display Matrix':
            rotation = float(side['rotation']) % 360
            if rotation % 90:
                raise ValueError('bake non-right-angle rotation into the source first')
            rows = [list(map(int, line.split(':')[1].split())) for line in side.get('displaymatrix', '').splitlines() if ':' in line]
            if rows and (rows[0][0]*rows[1][1]-rows[0][1]*rows[1][0] != 65536**2 or
                         any(abs(k) not in (0, 65536) for row in rows[:2] for k in row[:2])):
                raise ValueError('bake mirrored or scaled display matrix first')
    if rotation % 180:
        width, height = height, width
    return dict(width=width, height=height, rotation=int(rotation), depth=10 if fmt[3] else 8, chroma=fmt[2])


def probe(path: Path) -> dict:
    info = inspect(path, '-show_streams', '-show_format')
    video = select(info['streams'], 'video')
    audio = select(info['streams'], 'audio')
    if not video:
        raise ValueError('no video stream (cover art is not footage)')
    geometry = native(video)
    selected = ('-select_streams', str(video['index']))
    frames = inspect(path, *selected, '-show_frames', '-show_entries',
                     'frame=pts,duration,pkt_duration,key_frame,interlaced_frame,pict_type:frame_side_data')['frames']
    pts, fps, duration = cadence(video, frames)
    sides = video.get('side_data_list', []) + [s for f in frames for s in f.get('side_data_list', [])]
    static = []
    for side in sides:
        name = side['side_data_type'].lower()
        if any(x in name for x in ('dovi', 'dolby vision', 'dynamic', 'hdr10+', '2094')):
            raise ValueError('dynamic HDR not supported: supply a static HDR master')
        if 'mastering display' in name or 'content light' in name:
            if side not in static:
                if any(s['side_data_type'] == side['side_data_type'] for s in static):
                    raise ValueError('changing HDR metadata: split the source')
                static.append(side)
    if video.get('field_order') not in ('progressive', 'unknown', None) or any(f.get('interlaced_frame') for f in frames):
        raise ValueError('interlaced input: deinterlace before rendering')
    packets = inspect(path, *selected, '-show_packets', '-show_entries', 'packet=pts,dts,pos,size,flags')['packets']
    keys = [i for i, f in enumerate(frames) if f['key_frame']]
    with path.open('rb') as file:
        digest = hashlib.file_digest(file, 'sha256').hexdigest()
        idrs = {int(p['pts']) for p in packets if 'K' in p['flags'] and 'pts' in p and closed(file, p, video)}
    reason = None
    if not fps:
        reason = 'variable cadence; normalize for full encode'
    elif video['codec_name'] not in ('h264', 'hevc') or not video.get('extradata_size'):
        reason = 'smart render needs AVC/HEVC parameter sets'
    elif not keys or keys[0] or any(pts[i] not in idrs for i in keys):
        reason = 'open or unverifiable GOP; use full encode'
    elif len(packets) != len(pts) or any('dts' not in p for p in packets):
        reason = 'ambiguous packet order; use full encode'
    offset = None
    if audio:
        if 'start_pts' not in audio:
            raise ValueError('missing source audio start timestamp')
        offset = str(int(audio['start_pts']) * F(audio['time_base']) - pts[0] * F(video['time_base']))
    return dict(schemaVersion=2, sha256=digest, video=video, audio=audio, audioOffset=offset,
                **geometry, pts=pts, fps=fps, duration=duration, keys=keys, hdr=static,
                smartReason=reason, count=len(pts), container=info['format']['format_name'])
