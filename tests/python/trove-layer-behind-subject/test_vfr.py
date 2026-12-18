import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction as F
from pathlib import Path

import fixtures

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'skills/media/trove-layer-behind-subject/scripts'))
from composite import frames
from normalize import reader
from probe import probe
from timeline import schedule


def variable(path: Path) -> Path:
    # Time base 1/60; first frame at 1s, sound at 1.25s, no B-frame delay.
    cmd=['ffmpeg','-v','error','-n','-f','rawvideo','-pixel_format','yuv420p','-video_size','320x180',
         '-framerate','60','-i','pipe:0','-itsoffset','1.25','-f','lavfi','-i','sine=d=0.1',
         '-vf','setpts=60+N+4*gte(N\\,2)+3*gte(N\\,7)','-fps_mode','passthrough','-c:v','libx264',
         '-bf','0','-x264-params','colorprim=bt709:transfer=bt709:colormatrix=bt709',str(path)]
    subprocess.run(cmd,input=b''.join(fixtures.frame(i) for i in range(12)),check=True)
    return path


class Mapping(unittest.TestCase):
    def test_mapped_picture(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path=variable(Path(tmp)/'vfr.mp4')
            info=probe(path)
            self.assertIsNone(info['fps'])
            self.assertGreater(info['pts'][0],0)
            self.assertGreater(F(info['audioOffset']),0)
            with self.assertRaisesRegex(ValueError,'normalize-fps'):
                schedule(info,F(0),F('0.2'))
            self.assertEqual(list(Path(tmp).iterdir()),[path])
            clock=schedule(info,F(2,60),F(14,60),F(30))
            # Independently computed from starts 0,1,6,7,8,9,10,14,15,16,17,18.
            expected=[0,1,1,2,4,6,6,7,9,11]
            self.assertEqual([fixtures.read_id(data) for i,data in frames(path,info,clock,range(10))],expected)
            self.assertEqual(list(clock.active),[3,4,5,6,7])
            mapped=clock.manifest(info)
            self.assertEqual(mapped['dropped'],[3,5,8,10])
            self.assertEqual(mapped['repeated'],[2,6])
            self.assertLess(F(mapped['rounding']),F(1,30))
            get_rgb=reader(path,info,clock)
            calls=list(dict.fromkeys(clock.indices[i] for i in clock.active))
            self.assertEqual([i for i,_ in get_rgb(calls)],[2,4,6,7])
            with self.assertRaises(ValueError):
                list(get_rgb([1]))
            with self.assertRaises(ValueError):
                schedule(info,F(2,60),F(4,60),F(30))
