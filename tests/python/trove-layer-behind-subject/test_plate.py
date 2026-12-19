import sys
import unittest
from argparse import Namespace
from pathlib import Path

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'skills/media/trove-layer-behind-subject/scripts'))
from plate import match, measure


class Plate(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = Namespace(seed=4,grain='auto',plate_match='auto',layer_blur=2,bloom=0,shading=False)
        self.rgb = np.rint(np.random.default_rng(1).normal(128,[5,8,13],(240,320,3))).astype(np.uint8)
        self.matte = np.zeros((240,320),np.float32)
        self.rgba = np.zeros((240,320,4),np.uint8)
        self.rgba[80:160,120:200] = [180,180,180,255]

    def render(self,i: int=10) -> np.ndarray:
        return match(self.rgba,self.rgb,self.matte,self.cfg,i)

    def test_noise(self) -> None:
        np.testing.assert_allclose(measure(self.rgb,self.rgba[:,:,3]),[5,8,13],rtol=.1)
        result=self.render()
        np.testing.assert_array_equal(result,self.render())
        self.assertFalse(np.array_equal(result,self.render(11)))
        np.testing.assert_allclose(result[90:150,130:190,:3].std(axis=(0,1)),[5,8,13],rtol=.1)
        self.cfg.plate_match='off'
        self.assertIs(self.render(),self.rgba)

    def test_premultiplied(self) -> None:
        self.cfg.grain=0
        result=self.render()
        self.assertFalse(result[:72].any())
        self.assertTrue((result[result[:,:,3]>0,:3]==180).all())
        self.matte[:,:160]=1
        self.cfg.shading=True
        self.assertLess(self.render()[120,159,0],180)
        self.rgba[80:160,120:200]=255
        self.cfg.bloom=1
        self.assertFalse(self.render()[:55].any())
