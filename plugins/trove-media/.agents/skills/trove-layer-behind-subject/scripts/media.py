"""Stage approved media only. The browser never opens an input path."""
from __future__ import annotations

import json
import math
import re
import subprocess
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np
from jsonschema import Draft202012Validator

from probe import inspect, select

REFS = Path(__file__).resolve().parents[1] / 'references'
PNG = b'\x89PNG\r\n\x1a\n'
SVG_TAGS = {'svg', 'g', 'path', 'rect', 'circle', 'ellipse', 'line', 'polygon', 'polyline'}
SVG_ATTRS = set('viewBox width height d points transform x y x1 y1 x2 y2 rx ry cx cy r fill stroke stroke-width stroke-linecap stroke-linejoin fill-rule opacity fill-opacity stroke-opacity'.split())


def validate(name: str, data: dict) -> None:
    schema = json.loads((REFS / f'{name}.schema.json').read_text())
    error = next(Draft202012Validator(schema).iter_errors(data), None)
    if error:
        raise ValueError(f'invalid {name} at {error.json_path}: {error.validator}')
    json.dumps(data, allow_nan=False)


def read_json(path: Path) -> dict:
    if path.stat().st_size > 8_000_000:
        raise ValueError('JSON exceeds 8 MB; simplify the asset')
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict):
        raise ValueError('expected a JSON object')
    return data


def asset(root: Path, name: str) -> Path:
    if not re.fullmatch(r'[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*[.][a-zA-Z0-9]+', name):
        raise ValueError('expected a relative asset name without URLs or traversal')
    candidate = (root / name).resolve(strict=True)
    if not candidate.is_relative_to(root.resolve()) or not candidate.is_file():
        raise ValueError('asset must be a regular file under the approved root')
    return candidate


def style(path: Path | None, public: Path) -> dict:
    if not path:
        return {}
    data = read_json(path)
    validate('style',data)
    del data['schemaVersion']
    if 'font' in data:
        font = asset(path.parent, data['font'])
        with font.open('rb') as f:
            ext = {b'\x00\x01\x00\x00':'.ttf',b'OTTO':'.otf',b'wOFF':'.woff',b'wOF2':'.woff2'}.get(f.read(4))
        if not ext or font.stat().st_size > 64_000_000:
            raise ValueError('use a licensed local TTF, OTF, WOFF or WOFF2 font up to 64 MB')
        data['font'] = 'font' + ext
        (public/data['font']).write_bytes(font.read_bytes())
    return data


def static_svg(path: Path, dest: Path) -> None:
    if path.stat().st_size>4_000_000:
        raise ValueError('simplify SVG or rasterize it first')
    raw = path.read_text(encoding='utf-8-sig')
    if '<!' in raw or '<?' in raw or '\x00' in raw:
        raise ValueError('SVG declarations, entities and processing instructions are not allowed')
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError('malformed SVG') from exc
    for node in root.iter():
        node.tag = node.tag.removeprefix('{http://www.w3.org/2000/svg}')
        if node.tag not in SVG_TAGS or (node.text or '').strip() or (node.tail or '').strip():
            raise ValueError('only static SVG shapes are supported')
        for key,value in node.attrib.items():
            if key not in SVG_ATTRS or not re.fullmatch(r'[a-zA-Z0-9+., #%()\s-]+', value) or 'url' in value.lower():
                raise ValueError('unsupported or active SVG attribute')
    if root.tag!='svg':
        raise ValueError('expected an SVG document')
    root.set('xmlns','http://www.w3.org/2000/svg')
    dest.write_bytes(ET.tostring(root, encoding='utf-8'))


def png(path: Path, dest: Path) -> None:
    with path.open('rb') as f:
        header = f.read(24)
    if not header.startswith(PNG) or int.from_bytes(header[16:20],'big') * int.from_bytes(header[20:24],'big') > 40_000_000:
        raise ValueError('expected a PNG up to 40 MP')
    image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if image is None or not cv2.imwrite(str(dest),image):
        raise ValueError('could not decode PNG')


def video(path: Path, public: Path, fps: Fraction, count: int) -> list[str]:
    # No playlists or arbitrary input protocols. Always predecode to RGBA to avoid
    # platform-specific browser codec support, alpha loss and implicit audio.
    formats = ['-format_whitelist','mov,matroska,webm']
    stream = select(inspect(path,*formats,'-show_streams')['streams'],'video')
    if not stream:
        raise ValueError('overlay has no video')
    if stream.get('color_transfer') in ('arib-std-b67','smpte2084'):
        raise ValueError('provide an SDR layer; HDR overlays cannot go through the browser')
    tags = {k.lower():v for k,v in stream.get('tags',{}).items()}
    alpha = stream.get('pix_fmt','').startswith(('yuva','gbrap','rgba','bgra','argb','abgr','ya')) or tags.get('alpha_mode')=='1'
    decoder = ['-c:v','libvpx-vp9'] if alpha and stream['codec_name']=='vp9' else []
    cmd = ['ffmpeg','-v','error','-nostdin','-xerror','-n','-protocol_whitelist','file',*formats,*decoder,'-i',str(path),
           '-map',f"0:{stream['index']}",'-an','-vf',f'setpts=PTS-STARTPTS,fps={fps}:round=up,format=rgba',
           '-frames:v',str(count),'-start_number','0',str(public/'broll-%06d.png')]
    subprocess.run(cmd,check=True)
    files = sorted(public.glob('broll-*.png'))
    if not files:
        raise ValueError('empty B-roll: choose a longer clip')
    if alpha and not any(cv2.imread(str(f),cv2.IMREAD_UNCHANGED)[:,:,3].min()<255 for f in files):
        raise ValueError('expected alpha was lost or opaque throughout; supply a verified RGBA clip')
    return [f.name for f in files]


def stage(path: Path, public: Path, fps: Fraction, count: int) -> dict:
    if path.is_symlink() or not path.is_file():
        raise ValueError('select a regular local file, not a symlink')
    with path.open('rb') as f:
        prefix = f.read(512)
    if prefix.startswith(PNG):
        png(path,public/'layer.png')
        return dict(kind='image',src='layer.png')
    if prefix.removeprefix(b'\xef\xbb\xbf').lstrip().startswith(b'<'):
        static_svg(path,public/'layer.svg')
        return dict(kind='image',src='layer.svg')
    if prefix[4:8] in (b'ftyp',b'moov',b'wide',b'mdat') or prefix.startswith(b'\x1aE\xdf\xa3'):
        return dict(kind='video',frames=video(path,public,fps,count))
    raise ValueError('expected local PNG, static SVG, MP4, MOV or WebM')
