import sys
import tempfile
import unittest
from argparse import Namespace
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'skills/media/trove-layer-behind-subject/scripts'))
import extract_foreground as fg
from mask_models import WEIGHTS
from timeline import Schedule


class MatteTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name)
        self.a = Namespace(project=self.project,backend='rembg',lock_to_scene=False,point=None,box=None,erode=0,feather=0.)
        self.info = dict(sha256='content',video=dict(index=0,time_base='1/30'),pts=list(range(240)),duration='8',width=32,height=24,rotation=0)
        self.clock = Schedule(Fraction(30),60,121,tuple(range(240)),False)
        self.calls = []
        self.work = []

    def predict(self, rgb: np.ndarray) -> np.ndarray:
        self.calls.append(int(rgb[0,0,0]))
        mask = np.zeros((24,32),np.uint8)
        mask[4:20,5:26]=200
        return mask

    def job(self) -> dict:
        run = self.project/str(len(self.work))
        run.mkdir()
        self.work.append(run)
        return fg.extract(self.a,self.info,self.clock,run,list(self.clock.active),
                          lambda indices: ((i,np.full((24,32,3),i,np.uint8)) for i in indices))

    def test_cache(self) -> None:
        with patch.object(fg,'cpu',return_value=self.predict) as factory:
            r=self.job()
            self.assertEqual(r['calls'],list(range(60,121)))
            self.assertEqual(self.calls,r['calls'])
            self.a.text='new title'
            self.a.x=40
            self.a.grain=0.2
            self.assertTrue(self.job()['refinedHit'])
            self.a.erode=1
            self.assertFalse(self.job()['refinedHit'])
            self.assertEqual(factory.call_count,1)
            self.assertEqual(len(self.calls),61)
            self.assertEqual(len(list((self.work[0]/'matte').glob('*.png'))),61)
            mask=cv2.imread(str(self.work[0]/'matte/000000.png'),cv2.IMREAD_UNCHANGED)
            self.assertEqual(mask.dtype,np.uint16)
            self.assertEqual(mask[10,10],51400)
            self.info['sha256']='changed'
            self.assertFalse(self.job()['cacheHit'])
            self.info['rotation']=180
            self.assertFalse(self.job()['cacheHit'])
            self.clock=replace(self.clock,stop=65)
            self.assertEqual(self.job()['calls'],[60,61,62,63,64])
            with patch.dict(WEIGHTS,rembg=('name','url','other')):
                self.assertFalse(self.job()['cacheHit'])
            self.info['pts'][61]+=1
            self.assertFalse(self.job()['cacheHit'])

    def test_corruption_and_interruption(self) -> None:
        def interrupted(rgb: np.ndarray) -> np.ndarray:
            if self.calls:
                raise RuntimeError('interrupted')
            return self.predict(rgb)
        with patch.object(fg,'cpu',return_value=interrupted),self.assertRaisesRegex(RuntimeError,'interrupted'):
            self.job()
        self.assertEqual(list((self.project/'mask-cache/raw').iterdir()),[])
        with patch.object(fg,'cpu',return_value=self.predict):
            r=self.job()
        path=self.project/'mask-cache/raw'/r['rawKey']/'000061.png'
        path.write_bytes(b'bad')
        with self.assertRaisesRegex(RuntimeError,'corrupt'):
            self.job()

    def test_refine(self) -> None:
        mask=np.ones((25,25),np.float32)
        mask[:,12:]=0
        result=fg.refine(mask,1,1)
        self.assertGreater(result[12,11],0)
        self.assertLess(result[12,11],0.5)
        np.testing.assert_array_equal(fg.refine(mask,0,0),mask)
        with patch.object(fg,'cpu',return_value=lambda rgb:rgb),self.assertRaisesRegex(ValueError,'grayscale'):
            self.job()
        with self.assertRaisesRegex(RuntimeError,'missing'):
            fg.cpu(self.project)

    def test_absence_and_hold(self) -> None:
        self.clock=replace(self.clock,indices=(60,60,61),first=0,stop=3,normalized=True)
        with patch.object(fg,'cpu',return_value=lambda rgb:rgb[:,:,0]*0):
            r=self.job()
        self.assertEqual(r['calls'],[60,61])
        self.assertIn('all mattes empty',r['warnings'][-1])
        self.assertEqual(len(list((self.work[0]/'matte').glob('*.png'))),3)
