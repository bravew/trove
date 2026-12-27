"""One indexed native decode path for masks, the working picture, encoding and QA."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from argparse import Namespace
from collections.abc import Callable, Iterable, Iterator
from fractions import Fraction as F
from pathlib import Path

import cv2
import numpy as np

import track
from colorspace import blend, size, upright
from delivery_policy import vt_options
from options import delivery
from probe import probe
from timeline import Schedule

# 'software' turns hardware decoding off. The command line sets it from --decode.
DECODE = 'auto'


def hardware_decode(info: dict) -> list[str]:
    """FFmpeg input options for the GPU decoder, or none. Its frames match the software decoder's."""
    native = info.get('chroma') == '420' and info['video']['pix_fmt'] in ('yuv420p', 'yuv420p10le')
    if DECODE != 'auto' or not native:
        return []
    # FFmpeg itself falls back to software for a codec or profile the device cannot decode.
    return ['-hwaccel', 'videotoolbox' if sys.platform == 'darwin' else 'auto']


def frames(path: Path, info: dict, clock: Schedule, slots: Iterable[int]) -> Iterator[tuple[int,bytes]]:
    accel = hardware_decode(info)
    slots = list(slots)
    started = False
    try:
        for item in _decode(path, info, clock, slots, accel):
            started = True
            yield item
    except RuntimeError:
        # Frames already handed out cannot be taken back, so only a failure at the start is retried.
        if started or not accel:
            raise
        yield from _decode(path, info, clock, slots, [])


def _decode(path: Path, info: dict, clock: Schedule, slots: Iterable[int],
            accel: list[str]) -> Iterator[tuple[int,bytes]]:
    wanted = list(slots)
    if not wanted:
        return
    if wanted != sorted(set(wanted)) or wanted[0]<0 or wanted[-1]>=len(clock.indices):
        raise ValueError('invalid frame request')
    start,end = clock.indices[wanted[0]],clock.indices[wanted[-1]]
    video = info['video']
    pts = info['pts']
    filters = f'trim=start_pts={pts[start]}:end_pts={pts[end]+1},showinfo=checksum=0'
    if accel:
        filters += ',format='+video['pix_fmt']
    cmd = ['ffmpeg','-nostdin','-hide_banner','-nostats','-xerror','-copyts','-noautorotate',*accel,
           '-protocol_whitelist','file','-i',str(path),'-map',f"0:{video['index']}",'-vf',filters,
           '-fps_mode','passthrough','-pix_fmt','+'+video['pix_fmt'],'-f','rawvideo','pipe:1']
    length = size(info)
    with tempfile.TemporaryFile() as log, subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=log) as proc:
        try:
            j = 0
            for src in range(start,end+1):
                raw = proc.stdout.read(length)
                if len(raw)!=length:
                    raise RuntimeError(f'short native decode at source {src}')
                while j<len(wanted) and clock.indices[wanted[j]]==src:
                    yield wanted[j],raw
                    j+=1
            if proc.stdout.read(1) or proc.wait():
                raise RuntimeError('unexpected native frame count or decoder failure')
            log.seek(0)
            actual = [int(m[1]) for line in log if (m:=re.search(rb'showinfo.*? n:\s*\d+\s+pts:\s*(-?\d+)',line))]
            if actual!=pts[start:end+1] or j!=len(wanted):
                raise RuntimeError('decoded PTS do not match the source map')
        finally:
            if proc.poll() is None:
                proc.terminate()


def warp(rgba: np.ndarray, matrix: list) -> np.ndarray:
    transform = np.asarray(matrix,dtype=np.float64)
    if transform.shape!=(3,3) or not np.isfinite(transform).all() or abs(np.linalg.det(transform))<1e-9:
        raise ValueError('invalid scene transform')
    premult = rgba.astype(np.float32)
    premult[:,:,:3] *= premult[:,:,3:]/255
    image = cv2.warpPerspective(premult,transform,rgba.shape[:2][::-1])
    image[:,:,:3] *= 255/np.maximum(image[:,:,3:],1e-6)
    return np.rint(image).clip(0,255).astype(np.uint8)


def spill(alpha: np.ndarray, matte: np.ndarray) -> int:
    """Visible layer pixels under the top edge of a traced occluder (over river, street or lower floors)."""
    solid = matte >= 0.5
    top = np.where(solid.any(axis=0), solid.argmax(axis=0), matte.shape[0])
    below = np.arange(matte.shape[0])[:,None] > top
    return int(np.count_nonzero(below & (alpha*(1-matte) > 0.5)))


class Holdout:
    """Extra foreground for detail the matte misses. A polygon or mask is drawn on the reference
    frame and follows the scene track; a folder holds one upright PNG per absolute frame."""

    def __init__(self, path: Path, shape: tuple[int,int]) -> None:
        self.path, self.shape = path, shape
        self.reference = None if path.is_dir() else track.reference_mask(path,shape)

    def at(self, frame: int, transform: list | None = None) -> np.ndarray:
        if self.reference is not None:
            if transform is None:
                return self.reference
            matrix = np.asarray(transform,dtype=np.float64)
            return cv2.warpPerspective(self.reference,matrix,self.shape[::-1],flags=cv2.INTER_LINEAR)
        file = self.path/f'{frame:06d}.png'
        image = cv2.imread(str(file),cv2.IMREAD_UNCHANGED) if file.is_file() else None
        if image is None or image.shape!=self.shape or image.dtype not in (np.uint8,np.uint16):
            raise ValueError(f'missing or invalid holdout frame {frame}: expected an upright 8/16-bit grayscale PNG')
        return image.astype(np.float32)/np.iinfo(image.dtype).max


def compose(a: Namespace, info: dict, clock: Schedule, run: Path, slots: list[int], match: Callable) -> list[str]:
    scene = run/'track.json'
    transforms = json.loads(scene.read_text())['transforms'] if scene.exists() else {}
    hold = Holdout(a.holdout,(info['height'],info['width'])) if a.holdout else None
    check_spill = a.backend=='track' and not a.fill_below
    spilled = []
    out = run/'composite'
    out.mkdir()
    for i,raw in frames(a.input,info,clock,slots):
        if i not in clock.active:
            raise ValueError('compositing outside the active window')
        name = f'{i-clock.first:06d}.png'
        mask = cv2.imread(str(run/'matte'/name),cv2.IMREAD_UNCHANGED)
        image = cv2.imread(str(run/'layer'/name),cv2.IMREAD_UNCHANGED)
        if mask is None or mask.dtype!=np.uint16 or mask.ndim!=2 or image is None or image.shape!=(*mask.shape,4):
            raise ValueError(f'bad matte or transparent frame at {i}')
        matte = mask.astype(np.float32)/65535
        if hold is not None:
            matte = np.maximum(matte,hold.at(i,transforms.get(str(i))))
        rgba = cv2.cvtColor(image,cv2.COLOR_BGRA2RGBA)
        if a.lock_to_scene:
            rgba = warp(rgba,transforms[str(i)])
        if check_spill:
            alpha = rgba[:,:,3].astype(np.float32)/255
            leaked = spill(alpha,matte)
            if leaked >= max(64,0.002*np.count_nonzero(alpha>0.5)):
                spilled.append(i)
        rgba = match(rgba,upright(raw,info),matte,a,i)
        (out/f'{i:06d}.yuv').write_bytes(blend(raw,info,rgba,matte,a.shadow))
    (run/'composite.json').write_text(json.dumps(dict(schemaVersion=2,slots=slots,spill=spilled)))
    if not spilled:
        return []
    listed = ', '.join(map(str,spilled[:10]))+(' …' if len(spilled)>10 else '')
    return [f'frame {listed}: layer shows below the traced occluder; add --fill-below, raise the layer, '
            'or retrace the contour down to the frame edge']


def hdr_params(info: dict) -> list[str]:
    params = []
    for side in info['hdr']:
        if 'max_content' in side:
            params.append(f"max-cll={side['max_content']},{side['max_average']}")
        else:
            xy = ''.join(f'{key[0].upper() if key!="white_point" else "WP"}('+','.join(
                str(round(F(side[f'{key}_{axis}'])*50000)) for axis in 'xy')+')'
                for key in ('green','blue','red','white_point'))
            lum = ','.join(str(round(F(side[k+'_luminance'])*10000)) for k in ('max','min'))
            params.append(f'master-display={xy}L({lum})')
    return params


def encoder_args(info: dict, clock: Schedule, hardware: str | None, smart: bool,
                 mbps: int | None = None, profile_name: str = 'balanced') -> list[str]:
    v = info['video']
    hevc = v['codec_name']=='hevc'
    codec = 'hevc' if hevc else 'h264'
    profile = {'Constrained Baseline':'baseline','Baseline':'baseline','Main':'main','High':'high',
               'Main 10':'main10','High 10':'high10','High 4:2:2':'high422','High 4:4:4 Predictive':'high444'}.get(v.get('profile'))
    args = ['-color_range',v['color_range'],'-colorspace',v['color_space'],'-color_primaries',v['color_primaries'],
            '-color_trc',v['color_transfer'],'-pix_fmt',v['pix_fmt']]
    if hevc:
        # A fresh encode has one decoder configuration; never just retag a mixed splice.
        args += ['-tag:v', 'hvc1']
    if v.get('chroma_location'):
        args += ['-chroma_sample_location',v['chroma_location']]
    if profile and v['codec_name'] in ('h264','hevc'):
        args += ['-profile:v',profile]
    if hardware:
        bitrate = f'{mbps}M' if mbps else str(max(int(v.get('bit_rate',0)),round(v['width']*v['height']*float(clock.fps)*.25)))
        encoder = codec+'_'+hardware
        if hardware == 'videotoolbox':
            extra = ['-allow_sw','0',*vt_options(encoder, profile_name)]
        else:
            args[args.index('-pix_fmt')+1] = 'p010le' if info['depth'] == 10 else 'nv12'
            extra = []
        return args + ['-c:v',encoder,'-b:v',bitrate,*extra]
    lib = 'x265' if hevc else 'x264'
    if smart and v.get('level',0)>0:
        args += ['-level:v',str(v['level']/ (30 if hevc else 10))]
    keys = info['keys']
    gop = keys[1] if len(keys)>1 else len(info['pts'])
    b = v.get('has_b_frames',0)
    params = ['open-gop=0','scenecut=0',f'keyint={gop}',f'bframes={3 if b else 0}', 'b-adapt=0',
              'colorprim='+v['color_primaries'],'transfer='+v['color_transfer'],'colormatrix='+v['color_space']]
    if b==1:
        params.append('b-pyramid=0')
    if hevc:
        params += ['log-level=error',*hdr_params(info)]
        # FFmpeg 8 can drop explicit left siting on raw input. Signal it to x265 directly.
        if info['chroma']=='420' and v.get('chroma_location')=='left':
            params.append('chromaloc=0')
        if smart and 'wpp' in info:
            params.append(f"wpp={int(info['wpp'])}")
            if info['wpp']:
                # x265 silently disables wavefronts when it cannot autodetect a NUMA pool.
                workers = min(os.cpu_count() or 1, (v['height']+63)//64)
                params.append(f'pools={workers}')
    rate = ['-b:v',f'{mbps}M'] if mbps else ['-crf','15']
    return args + ['-c:v','lib'+lib,'-preset','fast',*rate,f'-{lib}-params',':'.join(params)]


def encode(a: Namespace, info: dict, clock: Schedule, run: Path, first: int, stop: int, path: Path, *, smart: bool=False) -> dict:
    v = info['video']
    vendors = {'darwin': ['videotoolbox'], 'win32': ['nvenc', 'qsv', 'amf']}
    hardware = vendors.get(sys.platform, []) if not smart and info['chroma']=='420' and not info['hdr'] else []
    fallback = 'parameter-matched software span' if smart else 'native format or hardware unavailable'
    # A smart span matches its source. A full encode is a finished file and follows the delivery profile.
    target, mbps = (v, None) if smart else delivery(a, info, clock)
    profile_name = getattr(a, 'profile', 'balanced')
    for hw in [*hardware, None]:
        with tempfile.TemporaryDirectory(dir=run) as tmp:
            encoded = Path(tmp)/'encoded.mp4'
            args = encoder_args(dict(info,video=target),clock,hw,smart,mbps,profile_name)
            cmd = ['ffmpeg','-v','error','-nostdin','-n','-f','rawvideo','-video_size',f"{v['width']}x{v['height']}",
                   '-pixel_format',v['pix_fmt'],'-framerate',str(clock.fps),'-i','pipe:0']
            filters = ['setsar='+v['sample_aspect_ratio'].replace(':','/')] if v.get('sample_aspect_ratio') else []
            if hw:
                # Raw frames carry no color description, and newer FFmpeg lets that override the output
                # options. Without this the hardware output fails the format check below.
                filters.append(f"setparams=range={v['color_range']}:color_primaries={v['color_primaries']}"
                               f":color_trc={v['color_transfer']}:colorspace={v['color_space']}")
            if filters:
                cmd += ['-vf',','.join(filters)]
            scale = clock.fps.numerator if clock.normalized else F(v['time_base']).denominator
            cmd += args + ['-video_track_timescale',str(scale),str(encoded)]
            try:
                # Do not pipe the active window through another lossy intermediate.
                with subprocess.Popen(cmd,stdin=subprocess.PIPE) as proc:
                    for i in range(first,stop):
                        if i in clock.active:
                            data = (run/'composite'/f'{i:06d}.yuv').read_bytes()
                            if len(data)!=size(info):
                                raise ValueError(f'incomplete native frame {i}')
                            proc.stdin.write(data)
                        elif i==first or i==clock.stop:
                            end = min(stop,clock.first) if i<clock.first else stop
                            for _,raw in frames(a.input,info,clock,range(i,end)):
                                proc.stdin.write(raw)
                    proc.stdin.close()
                    if proc.wait():
                        raise RuntimeError('video encoder failed')
                if hw:
                    actual = probe(encoded)['video']
                    if any(actual.get(k)!=target.get(k) for k in ('pix_fmt','profile','color_range','color_transfer','color_space','color_primaries')):
                        raise RuntimeError('hardware changed native format')
                if info['rotation']:
                    subprocess.run(['ffmpeg','-v','error','-nostdin','-n','-display_rotation',str(info['rotation']),'-i',str(encoded),'-c','copy',str(path)],check=True)
                else:
                    encoded.rename(path)
                details = dict(encoder=args[args.index('-c:v')+1], fallback=None if hw else fallback)
                if target['codec_name'] == 'hevc':
                    details['sampleEntry'] = 'hvc1'
                if mbps:
                    details.update(profile=profile_name, videoMbps=mbps)
                return details
            except (BrokenPipeError,RuntimeError,ValueError) as exc:
                if not hw:
                    raise
                fallback = str(exc)
    raise RuntimeError('no compatible encoder')
