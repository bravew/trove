import json
import sys
import tempfile
import unittest
from fractions import Fraction as F
from pathlib import Path

import cv2
import numpy as np

import fixtures

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'skills/media/trove-layer-behind-subject/scripts'))
from colorspace import blend, graphics, planes, upright
from composite import Holdout, frames, spill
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

    def test_spill_below_traced_roofline(self) -> None:
        # Roofs fill rows 60+ in columns 0-99 only; the sky is open above them.
        matte=np.zeros((120,160),np.float32)
        matte[60:90,:100]=1
        alpha=np.zeros_like(matte)
        alpha[20:50,10:60]=1
        self.assertEqual(spill(alpha,matte),0)
        # A letter that slides past the bottom of the trace shows over the river.
        alpha[95:110,10:60]=1
        self.assertEqual(spill(alpha,matte),15*50)
        # Columns with no traced occluder are open sky, not spill.
        alpha[:]=0
        alpha[95:110,120:150]=1
        self.assertEqual(spill(alpha,matte),0)

    def test_holdout_polygon_follows_scene_and_frames_are_exact(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            polygon=Path(d)/'mast.json'
            polygon.write_text(json.dumps(dict(vertices=[[40,10],[44,10],[44,50],[40,50]],side='inside')))
            hold=Holdout(polygon,(60,80))
            static=hold.at(3)
            self.assertEqual(static[30,42],1)
            moved=hold.at(3,[[1,0,10],[0,1,0],[0,0,1]])
            self.assertEqual((moved[30,42],moved[30,52]),(0,1))
            folder=Path(d)/'frames'
            folder.mkdir()
            mask=np.zeros((60,80),np.uint8)
            mask[5:9,5:9]=255
            cv2.imwrite(str(folder/'000007.png'),mask)
            frames_hold=Holdout(folder,(60,80))
            self.assertEqual(frames_hold.at(7)[6,6],1)
            with self.assertRaisesRegex(ValueError,'holdout frame 8'):
                frames_hold.at(8)
            cv2.imwrite(str(folder/'000009.png'),np.zeros((10,10),np.uint8))
            with self.assertRaisesRegex(ValueError,'holdout frame 9'):
                frames_hold.at(9)

    def test_upright(self) -> None:
        info=dict(depth=8,chroma='420',width=180,height=320,rotation=90,video=dict(width=320,height=180,color_space='bt709',color_range='tv',color_transfer='bt709'))
        rgba=np.zeros((320,180,4),np.uint8)
        rgba[20:40,60:80]=255
        out=blend(fixtures.frame(3),info,rgba,np.zeros((320,180),np.float32))
        self.assertTrue((upright(out,info)[25:35,65:75]>250).all())
