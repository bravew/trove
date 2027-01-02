"""Prepare browser-playable copies without touching camera originals."""

import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from roughcut import color_math, decode
from roughcut.common import Job, RoughCutError, ensure_within
from roughcut.formats import HDR_TRANSFERS, Space
from roughcut.picture import _between, load_photo


def probe(path: Path) -> tuple[dict, dict]:
    result = subprocess.run([
        'ffprobe', '-v', 'error', '-show_entries',
        'stream=codec_type,codec_name,pix_fmt,field_order,color_transfer,width,height', '-of', 'json', str(path),
    ], capture_output=True, text=True, check=True)
    streams = json.loads(result.stdout)['streams']
    video = next((s for s in streams if s['codec_type'] == 'video'), None)
    if not video:
        raise RoughCutError(f'No video stream in {path.name}')
    audio = next((s for s in streams if s['codec_type'] == 'audio'), {})
    return video, audio


def _to_rec709(src: Path, job: Job) -> tuple[str, ...]:
    """The colours Trove's own SDR film gets: HDR is tone-mapped, any other matrix converted."""
    info = decode.probe(src)
    hdr = info.get('hdr') or {}
    if hdr.get('transfer') in HDR_TRANSFERS:
        return _between(job, (), None, hdr['transfer'], Space(), src)[0]
    matrix = color_math.matrix_name(hdr.get('space'), int(info['size'][1]))
    return (f'scale=in_color_matrix={matrix}:out_color_matrix=bt709:out_range=tv',)


def _video(src: Path, dest: Path, copy: bool, interlaced: bool, size: tuple[int, int], job: Job) -> None:
    # Let ffmpeg subtract the recording start timestamp. -copyts would shift
    # camera in-points by the recorder's clock offset on MPEG-TS sources.
    video = ['-c:v', 'copy']
    if not copy:
        encoder, _ = decode.film_encoder('h264', 8, size)
        filters = ['bwdif=mode=send_frame'] if interlaced else []
        filters += [*_to_rec709(src, job), 'pad=ceil(iw/2)*2:ceil(ih/2)*2', 'format=yuv420p', Space().tags]
        video = ['-vf', ','.join(filters), *encoder]
        if '-crf' not in encoder:
            video.extend(['-b:v', '30M'])
    decode.run_ffmpeg([
        *([] if copy else decode.hwaccel_args()), '-i', str(src),
        '-map', '0:v:0', '-map', '0:a:0?', *video, '-c:a', 'aac', '-b:a', '256k',
        '-movflags', '+faststart', str(dest),
    ], 'prepare playable video')


def place_asset(src: Path, sub: str, ext: str | None, ctx: SimpleNamespace, *,
                mode: str = 'copy', rotate: int = 0, interlaced: bool = False,
                size: tuple[int, int] = (0, 0)) -> str:
    src = Path(src).resolve(strict=True)
    stat = src.stat()
    stamp = json.dumps([str(src), stat.st_size, stat.st_mtime_ns, mode, rotate])
    key = hashlib.sha256(stamp.encode()).hexdigest()[:24]
    suffix = (ext or src.suffix).lstrip('.')
    dest = ensure_within(ctx.asset_dir, ctx.asset_dir / sub / f'{key}.{suffix}')
    if not dest.is_file():
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(f'.{uuid4().hex}.{suffix}')
        try:
            if mode == 'jpeg':
                load_photo(src, rotate).convert('RGB').save(part, quality=95)
            elif mode in ('rewrap', 'transcode'):
                _video(src, part, mode == 'rewrap', interlaced, size, ctx.job)
            else:
                shutil.copyfile(src, part)
            part.replace(dest)
        finally:
            part.unlink(missing_ok=True)
    relative = ctx.rel_to_film(dest)
    if relative not in ctx.assets_written:
        ctx.assets_written.append(relative)
    return relative


def safe_reference(relative: str | Path) -> bool:
    """OpenFilm resolves src as a URL and hides dot-prefixed paths."""
    return all(not part.startswith('.') and not any(c in part for c in '#?%') for part in Path(relative).parts)


def make_playable(entry: dict, item: dict, ctx: SimpleNamespace) -> str:
    src = ctx.job.media_path(entry['path']).resolve(strict=True)
    ext = src.suffix.lower()
    if item['type'] == 'photo' or entry.get('kind') == 'photo':
        rotate = int(entry.get('rotate_fix') or 0)
        if rotate or ext not in {'.jpg', '.jpeg', '.png', '.webp'}:
            return place_asset(src, 'media', '.jpg', ctx, mode='jpeg', rotate=rotate)
    else:
        if src not in ctx.probes:
            ctx.probes[src] = probe(src)
        video, audio = ctx.probes[src]
        interlaced = video.get('field_order') in {'tt', 'bb', 'tb', 'bt'}
        eight_bit = video.get('pix_fmt') in {'yuv420p', 'yuvj420p', 'nv12'}
        codec = video.get('codec_name')
        hdr = video.get('color_transfer') in HDR_TRANSFERS
        if not interlaced and eight_bit and not hdr and (
            (ext in {'.mp4', '.m4v', '.mov'} and codec in {'h264', 'hevc'}
             and audio.get('codec_name') in {None, 'aac', 'mp3'})
            or (ext == '.webm' and codec in {'vp8', 'vp9', 'av1'}
                and audio.get('codec_name') in {None, 'opus', 'vorbis'})
        ):
            pass
        else:
            mode = 'rewrap' if codec == 'h264' and eight_bit and not interlaced and not hdr else 'transcode'
            return place_asset(src, 'media', '.mp4', ctx, mode=mode, interlaced=interlaced,
                               size=(video['width'], video['height']))
    if ctx.project_root and src.is_relative_to(ctx.project_root):
        relative = ctx.rel_to_film(src)
        if safe_reference(relative):
            return relative
    return place_asset(src, 'media', None, ctx)
