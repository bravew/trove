"""Small standalone FFmpeg selector for MP4s that need a new video stream."""
import subprocess
import sys

if __package__:
    from .delivery_policy import target_mbps, vt_options
else:
    from delivery_policy import target_mbps, vt_options


def video_args(size, fps, profile, codec, ten_bit=False):
    if ten_bit and codec == 'h264':
        raise ValueError('Use HEVC for 10-bit output')
    rate = target_mbps(size, fps, profile, codec=codec)
    tag = ['-tag:v', 'hvc1'] if codec == 'hevc' else []
    tail = ['-b:v', f'{rate}M', *tag]
    vendors = ('videotoolbox',) if sys.platform == 'darwin' else ('nvenc', 'qsv', 'amf')
    for vendor in vendors:
        name = f'{codec}_{vendor}'
        speed = vt_options(name, profile)
        for opts in ([speed, []] if speed else [[]]):
            args = ['-c:v', name, '-pix_fmt', 'p010le' if ten_bit else 'nv12', *opts, *tail]
            probe = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                                    f'color=s={size[0]}x{size[1]}:r={fps}', '-frames:v', '2',
                                    *args, '-f', 'null', '-'], capture_output=True)
            if probe.returncode == 0:
                return args, rate
    encoder = 'libx265' if codec == 'hevc' else 'libx264'
    return ['-c:v', encoder, '-preset', 'medium', '-pix_fmt', 'yuv420p' + '10le' if ten_bit else 'yuv420p', *tail], rate
