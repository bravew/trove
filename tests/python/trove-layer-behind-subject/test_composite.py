import sys
import tempfile
import unittest
from fractions import Fraction as F
from pathlib import Path

import numpy as np

import fixtures

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'skills/media/trove-layer-behind-subject/scripts'))
from colorspace import blend, graphics, planes, upright
from composite import frames
from probe import probe
from timeline import schedule


class Composite(unittest.TestCase):
    def test_graphics_white(self) -> None:
        for transfer,expected in [('arib-std-b67',.75),('smpte2084',.58)]:
            patch=graphics(np.ones((4,4,3),np.float32),transfer)
            np.testing.assert_allclose(patch,expected,atol=.01)

    def test_stripe(self) -> None:
        for rate in ('30','30000/1001'):
            for hdr in (None,'arib-std-b67'):
                with self.subTest(rate=rate,hdr=hdr),tempfile.TemporaryDirectory() as d:
                    path=fixtures.make(Path(d)/'src.mp4',rate,hdr=hdr)
                    info=probe(path)
                    clock=schedule(info,F(2),F(4))
                    for i,raw in frames(path,info,clock,clock.active):
                        rgba=np.zeros((180,320,4),np.uint8)
                        rgba[35:145,90:230]=255
                        matte=np.frombuffer(fixtures.disk(i),np.uint8).reshape(180,320).astype(np.float32)/255
                        before=planes(raw,info)
                        after=planes(blend(raw,info,rgba,matte),info)
                        self.assertEqual(fixtures.read_id((before[0]>>(info['depth']-8)).astype(np.uint8).tobytes()),i)
                        outside=(rgba[:,:,3]==0)|(matte>0)
                        np.testing.assert_array_equal(before[0][outside],after[0][outside])
                        for j in (1,2):
                            np.testing.assert_array_equal(before[j][:,:44],after[j][:,:44])
                        cx=160+(i-90)*320//400
                        self.assertAlmostEqual((int(after[0][90,cx])/(4 if hdr else 1)-16)/219,.75 if hdr else 1,delta=.01)
                        self.assertEqual(before[0][90,cx+25],after[0][90,cx+25])
                    with self.assertRaises(RuntimeError):
                        list(frames(path,dict(info,pts=[p+1 for p in info['pts']]),clock,[60]))

    def test_upright(self) -> None:
        info=dict(depth=8,chroma='420',width=180,height=320,rotation=90,video=dict(width=320,height=180,color_space='bt709',color_range='tv',color_transfer='bt709'))
        rgba=np.zeros((320,180,4),np.uint8)
        rgba[20:40,60:80]=255
        out=blend(fixtures.frame(3),info,rgba,np.zeros((320,180),np.float32))
        self.assertTrue((upright(out,info)[25:35,65:75]>250).all())
