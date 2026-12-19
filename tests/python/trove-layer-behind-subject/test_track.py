import json
import sys
import tempfile
import unittest
from argparse import Namespace
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np

import fixtures

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'skills/media/trove-layer-behind-subject/scripts'))
import extract_foreground as fg
import mask_cache as cache
import track
from timeline import Schedule

SHAPE = (fixtures.H, fixtures.W)
POLYGON = [[100,105],[200,112],[230,150],[160,172],[90,160]]


def plate(i: int) -> np.ndarray:
    luma = np.frombuffer(fixtures.frame(i,pan=True)[:fixtures.W*fixtures.H],np.uint8).reshape(SHAPE)
    return np.repeat(luma[:,:,None],3,axis=2)


def reader(flat: set[int] = frozenset()):
    def get_rgb(indices: list[int]):
        for i in indices:
            yield i,(np.full((*SHAPE,3),128,np.uint8) if i in flat else plate(i))
    return get_rgb


class SceneTrackTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.contour = self.path/'roof.json'
        self.contour.write_text(json.dumps(dict(vertices=POLYGON,side='inside')))
        self.clock = Schedule(Fraction(30),60,91,tuple(range(240)),False)
        self.a = Namespace(occluder=self.contour,reference_time=None,homography=False,project=self.path,
                           backend='track',lock_to_scene=False,point=None,box=None,erode=0,feather=0.,fill_below=False)

    def stage(self, name: str) -> Path:
        folder = self.path/name
        folder.mkdir()
        return folder

    def test_sparse_preview_tracks_like_full_render(self) -> None:
        # A preview must step through skipped frames; otherwise it can fail or drift where the render would not.
        requested = []
        def counting(indices: list[int]):
            requested.extend(indices)
            return reader()(indices)
        full, sparse = self.stage('full'), self.stage('sparse')
        track.render(self.a,self.clock,list(self.clock.active),SHAPE,reader(),full)
        track.render(self.a,self.clock,[60,90],SHAPE,counting,sparse)
        self.assertEqual(requested,list(range(60,91)))
        self.assertEqual(sorted(p.name for p in sparse.glob('0*.png')),['000060.png','000090.png'])
        whole = json.loads((full/'track.json').read_text())['transforms']
        some = json.loads((sparse/'track.json').read_text())['transforms']
        self.assertEqual(set(some),{'60','90'})
        for i in ('60','90'):
            np.testing.assert_allclose(some[i],whole[i],atol=1e-9)

    def test_known_pan(self) -> None:
        stage = self.stage('pan')
        slots = list(self.clock.active)
        track.render(self.a,self.clock,slots,SHAPE,reader(),stage)
        result = json.loads((stage/'track.json').read_text())
        self.assertEqual(result['reference'],75)
        errors = []
        for i in slots:
            shift = (i-75)/4
            matrix = np.array(result['transforms'][str(i)])
            self.assertLess(np.abs(matrix[:2,2]-[shift,0]).max(),0.5,f'layer lock at {i}')
            truth_points = np.array(POLYGON,float)+[shift,0]
            truth = self.path/'truth.json'
            truth.write_text(json.dumps(dict(vertices=truth_points.tolist(),side='inside')))
            expected = track.reference_mask(truth,SHAPE)
            actual = cache.read(stage/f'{i:06d}.png')
            perimeter = cv2.arcLength(truth_points.astype(np.float32),True)
            errors.append(float(np.abs(actual-expected).sum()/perimeter))
        self.assertLess(np.mean(errors),0.25,errors)
        self.assertLess(max(errors),1.0,errors)
        for name in ('reference.png','edge.png'):
            self.assertIsNotNone(cv2.imread(str(stage/name),cv2.IMREAD_UNCHANGED))

    def test_failures_name_frame(self) -> None:
        for frame in (64,88):
            with self.subTest(frame=frame),self.assertRaisesRegex(RuntimeError,f'frame {frame}'):
                track.render(self.a,self.clock,list(self.clock.active),SHAPE,reader({frame}),self.stage(f'flat{frame}'))
        self.a.reference_time = Fraction(75,30)
        with self.assertRaisesRegex(RuntimeError,'frame 75'):
            track.render(self.a,self.clock,list(self.clock.active),SHAPE,reader({75}),self.stage('ref'))

    def test_reference_validation(self) -> None:
        for bad in [dict(vertices=POLYGON),dict(vertices=[[0,0],[1,1]],side='inside'),
                    dict(vertices=[[0,0],[999,0],[0,9]],side='inside'),dict(vertices=[[0,0],[1,0],[0,'x']],side='outside')]:
            self.contour.write_text(json.dumps(bad))
            with self.assertRaises(ValueError):
                track.reference_mask(self.contour,SHAPE)
        self.contour.write_text(json.dumps(dict(vertices=POLYGON,side='outside')))
        mask = track.reference_mask(self.contour,SHAPE)
        self.assertEqual((mask[0,0],mask[140,160]),(1.0,0.0))

    def test_scene_lock_excludes_moving_subject(self) -> None:
        raw = self.stage('raw')
        slots = list(range(70,81))
        for i in slots:
            mask = np.zeros(SHAPE,np.float32)
            mask[100:170,40+4*(i-70):100+4*(i-70)] = 1
            cache.write(raw/f'{i:06d}.png',mask,SHAPE)
        stage = self.stage('lock')
        track.render(self.a,self.clock,slots,SHAPE,reader(),stage,raw)
        transforms = json.loads((stage/'track.json').read_text())['transforms']
        for i in slots:
            self.assertLess(np.abs(np.array(transforms[str(i)])[:2,2]-[(i-75)/4,0]).max(),0.5)
        with self.assertRaisesRegex(ValueError,'reference frame 75'):
            track.render(self.a,self.clock,[70,71],SHAPE,reader(),self.stage('noref'),raw)

    def test_cached_through_extractor(self) -> None:
        info = dict(sha256='pan',video=dict(index=0,time_base='1/30'),pts=list(range(240)),duration='8',
                    width=fixtures.W,height=fixtures.H,rotation=0)
        slots = [72,75,78]
        runs = [self.stage('r0'),self.stage('r1')]
        first = fg.extract(self.a,info,self.clock,runs[0],slots,reader())
        second = fg.extract(self.a,info,self.clock,runs[1],slots,reader({72,75,78}))
        self.assertFalse(first['cacheHit'])
        self.assertTrue(second['cacheHit'])
        self.assertEqual(sorted(p.name for p in (runs[1]/'matte').iterdir()),['000012.png','000015.png','000018.png'])
        self.assertIn('transforms',json.loads((runs[1]/'track.json').read_text()))
        # Filling below the roofline is an edge refinement: no new tracking, a new refined entry.
        self.a.fill_below = True
        filled = fg.extract(self.a,info,self.clock,self.stage('fill'),slots,reader())
        self.assertTrue(filled['cacheHit'])
        self.assertFalse(filled['refinedHit'])
        matte = cache.read(self.path/'fill'/'matte'/'000015.png')
        self.assertEqual(matte[fixtures.H-1,150],1.0)
        self.assertEqual(matte[20,150],0.0)
        self.a.fill_below = False
        self.contour.write_text(json.dumps(dict(vertices=POLYGON[:-1],side='inside')))
        self.assertFalse(fg.extract(self.a,info,self.clock,self.stage('r2'),slots,reader())['cacheHit'])
