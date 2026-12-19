"""Offline test oracle. No runtime imports or downloaded media."""
import argparse
import json
import math
import subprocess
from fractions import Fraction
from pathlib import Path

W, H = 320, 180


def disk(i: int, w: int = W, h: int = H) -> bytes:
    mask = bytearray(w*h)
    cx, cy = w//2 + (i-90)*w//400, h//2
    for y in range(h):
        for radius, value in [(h//4,255), (h//12,0)]:
            sq = radius**2 - (cy-y)**2
            if sq < 0:
                continue
            dx = math.isqrt(sq)
            lo, hi = max(0,cx-dx), min(w,cx+dx+1)
            if hi > lo:
                mask[y*w+lo:y*w+hi] = bytes([value])*(hi-lo)
    return bytes(mask)


def read_id(luma: bytes, width: int = W) -> int:
    return sum((luma[width*5+10*b+5] > 125) << b for b in range(8))


def frame(i: int, pan: bool = False) -> bytes:
    if pan:
        # Every four frames the texture moves one pixel to the right.
        pos, part = divmod(i,4)
        def row(y: int) -> bytes:
            if y < H//2:
                return bytes([160])*W
            def texture(x: int) -> int:
                return 40 + ((x*9187 + y*337 + x*y*7) ^ (y*x//11)) % 140
            return bytes(((4-part)*texture(x-pos) + part*texture(x-pos-1))//4 for x in range(W))
        plane = bytearray(b''.join(row(y) for y in range(H)))
    else:
        plane = bytearray(disk(i).translate(bytes([48])+bytes([200])*255))
    for y in range(10):
        plane[y*W:y*W+80] = b''.join(bytes([225 if i>>b&1 else 25])*10 for b in range(8))
        plane[y*W+80:(y+1)*W] = b''.join(bytes([v])*60 for v in (16,80,160,235))
    chroma = bytearray([128])*(W*H//2)
    for y in range(5):
        chroma[y*W//2+70:y*W//2+100] = bytes([190])*30
    return bytes(plane+chroma)


def make(path: Path, fps: str = '30', *, hdr: str | None = None, opened: bool = False,
         pan: bool = False, audio: bool = True, count: int = 240) -> Path:
    codec = 'x265' if hdr else 'x264'
    cmd = ['ffmpeg','-v','error','-nostdin','-n','-f','rawvideo','-video_size',f'{W}x{H}',
           '-pixel_format','yuv420p','-framerate',fps,'-i','pipe:0']
    if audio:
        cmd += ['-f','lavfi','-i',f'aevalsrc=0.1*sin(2*PI*440*t)*lt(mod(t\\,1)\\,0.1):s=48000:d={float(count/Fraction(fps))}', '-c:a','aac']
    params = f'keyint=30:min-keyint=30:scenecut=0:open-gop={int(opened)}:bframes=3:b-adapt=0'
    if hdr:
        cmd += ['-tag:v', 'hvc1']
        params += f':log-level=error:pools=1:frame-threads=1:colorprim=9:transfer={18 if hdr=="arib-std-b67" else 16}:colormatrix=9'
    else:
        params += ':colorprim=bt709:transfer=bt709:colormatrix=bt709'
    cmd += ['-c:v','lib'+codec,'-preset','fast','-crf','15','-'+codec+'-params',params,
            '-pix_fmt','yuv420p10le' if hdr else 'yuv420p','-color_range','tv','-colorspace','bt2020nc' if hdr else 'bt709',
            '-color_primaries','bt2020' if hdr else 'bt709','-color_trc',hdr or 'bt709',str(path)]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
        for i in range(count):
            proc.stdin.write(frame(i,pan))
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError('fixture encode failed')
    return path


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('directory', type=Path)
    root = parser.parse_args().directory
    root.mkdir(parents=True, exist_ok=False)
    for name, fps in [('integer','30'), ('ntsc','30000/1001')]:
        make(root/f'{name}.mp4',fps)
        make(root/f'{name}-hlg.mp4',fps,hdr='arib-std-b67')
    make(root/'pq.mp4',hdr='smpte2084',audio=False)
    make(root/'open.mp4',opened=True)
    make(root/'pan.mp4',pan=True,audio=False)
    subprocess.run(['ffmpeg','-v','error','-display_rotation','90','-i',str(root/'integer.mp4'),'-c','copy',str(root/'rotated.mp4')],check=True)
    (root/'pan.json').write_text(json.dumps([[[1,0,i/4],[0,1,0]] for i in range(240)]))
    for i in range(240):
        (root/f'{i:06d}.pgm').write_bytes(f'P5\n{W} {H}\n255\n'.encode()+disk(i))
