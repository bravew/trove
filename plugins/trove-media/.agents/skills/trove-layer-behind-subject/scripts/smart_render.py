"""Verified GOP splice, adapted from trove-ffmpeg/scripts/_smartcut.py.

Keep HEVC single-configuration (hvc1) for Apple playback. Only AVC may
carry changes in-band (avc3). A successful mux alone does not prove a safe join.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from argparse import Namespace
from bisect import bisect_left, bisect_right
from fractions import Fraction
from pathlib import Path
from typing import BinaryIO

import composite
from options import changes_codec
from probe import inspect, probe
from timeline import Schedule


def _ffmpeg(*args: str) -> bytes:
    return subprocess.run(['ffmpeg', '-nostdin', '-n', '-v', 'error', '-xerror', *args],
                          capture_output=True, check=True).stdout


def _match(info: dict, actual: dict) -> None:
    fields = ('codec_name', 'profile', 'level', 'pix_fmt', 'width', 'height', 'time_base',
              'has_b_frames', 'color_range', 'color_space', 'color_primaries', 'color_transfer',
              'chroma_location')
    want, got = info['video'], actual['video']
    for key in fields:
        if want.get(key) != got.get(key):
            raise ValueError('smart encode changed ' + key)
    if want.get('sample_aspect_ratio', '1:1') != got.get('sample_aspect_ratio', '1:1'):
        raise ValueError('smart encode changed sample aspect ratio')
    if actual['rotation'] != info['rotation'] or actual['hdr'] != info['hdr']:
        raise ValueError('smart encode changed orientation or static HDR metadata')


def _packets(path: Path, index: int) -> list[dict]:
    result = inspect(path, '-select_streams', str(index), '-show_packets', '-show_data_hash', 'sha256',
                     '-show_entries', 'packet=pts,dts,data_hash,pos,size')
    packets = result.get('packets', [])
    if not packets or not all({'pts', 'dts', 'data_hash'} <= p.keys() for p in packets):
        raise ValueError('packet timestamps or hashes unavailable')
    return packets


def _payload(file: BinaryIO, packet: dict, video: dict) -> bytes:
    """Only ignore AVC SPS/PPS/AUD or HEVC VPS/SPS/PPS/AUD. Retain SEI."""
    if 'pos' not in packet:
        raise ValueError('missing packet byte offset')
    hevc = video['codec_name'] == 'hevc'
    length = int(video.get('nal_length_size', 4))
    file.seek(int(packet['pos']))
    data = file.read(int(packet['size']))
    digest = hashlib.sha256()
    start = 0
    while start < len(data):
        size = int.from_bytes(data[start:start+length], 'big')
        start += length
        if not size or start + size > len(data):
            raise ValueError('invalid NAL length in copied sample')
        tag = (data[start] >> 1) & 63 if hevc else data[start] & 31
        if tag not in ((32, 33, 34, 35) if hevc else (7, 8, 9)):
            digest.update(size.to_bytes(4, 'big'))
            digest.update(data[start:start+size])
        start += size
    return digest.digest()


def _decoded(path: Path, index: int) -> list[bytes]:
    output = _ffmpeg('-noautorotate', '-protocol_whitelist', 'file', '-i', str(path), '-map',
                     f'0:{index}', '-fps_mode', 'passthrough', '-f', 'framemd5', 'pipe:1')
    return [row.rsplit(b',', 1)[-1].strip() for row in output.splitlines() if row and not row.startswith(b'#')]


def verify(source: Path, candidate: Path, info: dict, first: int, stop: int, span: Path) -> dict:
    """Re-run on the final audio mux too. Every check is mandatory."""
    actual = probe(candidate)
    _match(info, actual)
    v, dst = info['video'], actual['video']
    original = _packets(source, v['index'])
    joined = _packets(candidate, dst['index'])
    count = len(info['pts'])
    if len(original) != count or len(joined) != count or actual['pts'] != info['pts']:
        raise ValueError('splice changed packet count or presentation timeline')
    canonical = 0
    with source.open('rb') as src, candidate.open('rb') as out:
        for i, (a, b) in enumerate(zip(original, joined, strict=True)):
            if (a['pts'], a['dts']) != (b['pts'], b['dts']):
                raise ValueError(f'PTS/DTS mismatch at packet {i}')
            # Closed GOP boundaries must also partition decode order.
            inside = info['pts'][first] <= a['pts'] <= info['pts'][stop-1]
            if inside != (first <= i < stop):
                raise ValueError(f'packet crosses GOP boundary at {i}')
            if not inside and a['data_hash'] != b['data_hash']:
                if _payload(src, a, v) != _payload(out, b, dst):
                    raise ValueError(f'copied packet SHA-256 mismatch at {i}')
                canonical += 1
    expected = _decoded(source, v['index'])
    replacement = _decoded(span, 0)
    rendered = _decoded(candidate, dst['index'])
    if len(expected) != count or len(rendered) != count or len(replacement) != stop-first:
        raise ValueError('splice decoded frame count mismatch')
    expected[first:stop] = replacement
    for i, (a, b) in enumerate(zip(expected, rendered, strict=True)):
        if a != b:
            raise ValueError(f'framemd5 mismatch at frame {i}')
    return dict(copiedPackets=count-(stop-first), normalizedParameterPackets=canonical,
                verifiedTimestamps=count, verifiedDecodedFrames=count)


def _parameters(path: Path, video: dict) -> bytes:
    codec = video['codec_name']
    types = '7-8' if codec == 'h264' else '32-34'
    result = _ffmpeg('-protocol_whitelist', 'file', '-i', str(path), '-map', f"0:{video['index']}",
                     '-c:v', 'copy', '-frames:v', '1', '-bsf:v',
                     f'{codec}_mp4toannexb,filter_units=pass_types={types}', '-f', codec, 'pipe:1')
    if not result:
        raise ValueError('cannot read codec parameter sets')
    return result


def _span_info(source: Path, info: dict) -> dict:
    """Match HEVC SPS and PPS flags that ordinary stream metadata cannot distinguish."""
    video = info['video']
    if video['codec_name'] != 'hevc':
        return info
    trace = subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-protocol_whitelist', 'file',
                            '-i', str(source), '-map', f"0:{video['index']}", '-c:v', 'copy',
                            '-frames:v', '1', '-bsf:v', 'trace_headers', '-f', 'null', '-'],
                           capture_output=True, check=True)
    span = info.copy()
    for line in trace.stderr.splitlines():
        # ffprobe reports left even when the SPS omits the default location.
        if (b'chroma_loc_info_present_flag' in line and line.endswith(b'= 0')
                and video.get('chroma_location') == 'left'):
            span['video'] = {k: x for k, x in video.items() if k != 'chroma_location'}
        if b'entropy_coding_sync_enabled_flag' in line:
            span['wpp'] = line.endswith(b'= 1')
    return span


def _join(source: Path, run: Path, info: dict, clock: Schedule, first: int, stop: int) -> str:
    v = info['video']
    hevc = v['codec_name'] == 'hevc'
    span = run/'span.mp4'
    part = probe(span)
    _match(info, part)
    # hvcC can include encoder SEI unrelated to decoding. Compare VPS/SPS/PPS,
    # not the entire extradata blob, and verify the decoded result independently.
    in_band = _parameters(source, v) != _parameters(span, part['video'])
    if hevc and in_band:
        raise ValueError('HEVC parameter sets differ; hvc1 requires a single decoder configuration')
    tag = 'hvc1' if hevc else ('avc3' if in_band else 'avc1')
    lines = []
    count = len(clock.indices)
    for name, lo, hi in [('prefix', 0, first), ('span', first, stop), ('suffix', stop, count)]:
        if lo == hi:
            continue
        path = run/(name + ('.ts' if in_band else '.mp4'))
        if name != 'span' or in_band:
            src = span if name == 'span' else source
            index = 0 if name == 'span' else v['index']
            seek = ['-ss', f'{float(lo / clock.fps):.9f}'] if name == 'suffix' else []
            _ffmpeg(*seek, '-protocol_whitelist', 'file', '-i', str(src), '-map', f'0:{index}',
                    '-map_metadata', '-1', '-map_chapters', '-1', '-c:v', 'copy', '-frames:v', str(hi-lo), str(path))
        # Safe concat paths are constants, relative to the private list, never caller text.
        lines.extend([f'file {path.name}', f'duration {float((hi-lo)/clock.fps):.9f}'])
    listing = run/'splice.ffconcat'
    listing.write_text('\n'.join(lines)+'\n', encoding='ascii')
    bsf = ['-bsf:v', 'filter_units=remove_types=' + ('35' if hevc else '9')] if in_band else []
    rotation = ['-display_rotation', str(info['rotation'])] if info['rotation'] else []
    _ffmpeg('-f', 'concat', '-auto_convert', '0', *rotation, '-i', str(listing), '-map', '0:v:0',
            '-c:v', 'copy', *bsf, '-video_track_timescale', str(Fraction(v['time_base']).denominator),
            '-tag:v', tag, '-movflags', '+faststart', str(run/'splice.mp4'))
    return tag


def encode_video(a: Namespace, info: dict, clock: Schedule, run: Path) -> dict:
    """Publish only a verified splice to the next stage. Keep failed diagnostics private."""
    video = run/'video.mp4'
    v = info['video']
    reason = info['smartReason']
    if a.encode == 'full':
        reason = 'full encode requested'
    elif changes_codec(a, v):
        reason = 'H.264 requested for a source in another codec'
    elif clock.normalized:
        reason = 'normalized cadence requires full encode'
    elif v['codec_name'] == 'hevc' and v.get('profile') not in ('Main', 'Main 10'):
        reason = 'HEVC smart render requires Main or Main 10'
    elif 'mp4' not in info['container'].split(','):
        reason = 'smart render needs length-prefixed MP4/MOV samples'
    if not reason:
        keys = info['keys']
        first = keys[bisect_right(keys, clock.first)-1]
        end = bisect_left(keys, clock.stop)
        stop = keys[end] if end < len(keys) else len(clock.indices)
        try:
            span_info = _span_info(a.input, info)
            details = composite.encode(a, span_info, clock, run, first, stop, run/'span.mp4', smart=True)
            tag = _join(a.input, run, info, clock, first, stop)
            checks = verify(a.input, run/'splice.mp4', info, first, stop, run/'span.mp4')
            (run/'splice.mp4').rename(video)
            details.update(sampleEntry=tag, checks=checks)
        except subprocess.CalledProcessError as exc:
            reason = f'smart {Path(exc.cmd[0]).name} failed (exit {exc.returncode})'
        except (ValueError, RuntimeError, BrokenPipeError) as exc:
            reason = str(exc) or 'unverifiable splice'
    if reason:
        first, stop = 0, len(clock.indices)
        details = composite.encode(a, info, clock, run, first, stop, video)
    report = dict(schemaVersion=2, mode='full' if reason else 'smart', first=first, stop=stop,
                  reason=reason, note='Selected picture only; timecode and data tracks dropped.', **details)
    (run/'encode.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report
