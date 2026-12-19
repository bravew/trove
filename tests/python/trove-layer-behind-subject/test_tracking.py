import sys
import tempfile
import unittest
from argparse import Namespace
from collections.abc import Iterator
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'skills/media/trove-layer-behind-subject/scripts'))
import extract_foreground as fg
from timeline import Schedule
from tracking import predict, prompted


class Predictor:
    def __init__(self, subject: int = 1) -> None:
        self.subject = subject

    def init_state(self, video_path: str, async_loading_frames: bool) -> list[str]:
        return sorted(p.name for p in Path(video_path).iterdir())

    def add_new_points_or_box(self, **kwargs: object) -> None:
        self.kwargs = kwargs

    def propagate_in_video(self, state: list[str]) -> Iterator[tuple]:
        for i in range(len(state)):
            yield i,[self.subject],self

    def __getitem__(self, key: tuple[int,int]) -> 'Predictor':
        return self

    def cpu(self) -> 'Predictor':
        return self

    def numpy(self) -> np.ndarray:
        return np.array([[1,-1],[0,2]],np.float32)


class PromptTest(unittest.TestCase):
    def setUp(self) -> None:
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)
        self.a=Namespace(project=self.path,point=(1,1),box=None,backend='sam2',lock_to_scene=False,feather=0,erode=0,fill_below=False)
        self.clock=Schedule(Fraction(30),3,6,tuple(range(9)),False)
        self.info=dict(width=2,height=2,rotation=0,video={'index':0,'time_base':'1/30'},sha256='abc',pts=list(range(9)),duration='3/10')

    def test_one_id(self) -> None:
        source=self.path/'images'
        source.mkdir()
        for i in (0,1):
            (source/f'{i:06d}.jpg').touch()
        data=dict(indices=[3,5],shape=[2,2],point=None,box=[0,0,1,1])
        with self.assertRaisesRegex(RuntimeError,'subject ID'):
            predict.propagate(Predictor(2),data,source,self.path)
        fake=Predictor()
        predict.propagate(fake,data,source,self.path)
        self.assertEqual(fake.kwargs['frame_idx'],0)
        self.assertEqual(fake.kwargs['box'],data['box'])
        with Image.open(self.path/'000005.png') as mask:
            np.testing.assert_array_equal(np.asarray(mask),[[65535,0],[0,65535]])

    def test_bounds(self) -> None:
        with self.assertRaisesRegex(ValueError,'shorten'):
            prompted.budget(3000,(1080,1920))
        with self.assertRaisesRegex(RuntimeError,'missing'):
            prompted.run(self.a,self.clock,self.path,self.path,(2,2),[3,4],[],[])
        with self.assertRaisesRegex(ValueError,'first frame'):
            prompted.run(self.a,self.clock,self.path,self.path,(2,2),[4],[],[])
        with patch.object(prompted,'weight',return_value=self.path),patch.object(prompted,'sam_python',return_value=Path(sys.executable)),self.assertRaisesRegex(RuntimeError,'cut'):
            prompted.run(self.a,self.clock,self.path,self.path,(2,2),[3,4],[(i,np.full((2,2,3),value,np.uint8)) for i,value in [(3,0),(4,255)]],[])

    def test_staging_and_cache(self) -> None:
        def fake(cmd: list[str],check: bool) -> Namespace:
            source=Path(cmd[4])
            self.assertEqual(sorted(p.name for p in source.iterdir()),['000000.jpg','000001.jpg'])
            for i,src in enumerate((3,5)):
                with Image.open(source/f'{i:06d}.jpg') as image:
                    self.assertEqual(image.getpixel((0,0))[0],src)
                fg.cache.write(Path(cmd[5])/f'{src:06d}.png',np.ones((2,2),np.float32),(2,2))
            return Namespace(returncode=0)
        with patch.object(prompted,'weight',return_value=self.path),patch.object(prompted,'sam_python',return_value=Path(sys.executable)),patch.object(prompted.subprocess,'run',side_effect=fake):
            for i,point in enumerate([(1,1),(1,1),(0,1)]):
                run=self.path/f'run{i}'
                run.mkdir()
                self.a.point=point
                manifest=fg.extract(self.a,self.info,self.clock,run,[3,5],lambda ids: ((i,np.full((2,2,3),i,np.uint8)) for i in ids))
                self.assertEqual(manifest['calls'],[] if i==1 else [3,5])
                self.assertEqual(list(run.rglob('*.jpg')),[])

    def test_absence_is_not_reidentified(self) -> None:
        for i in (3,4,5):
            fg.cache.write(self.path/f'{i:06d}.png',np.full((2,2),float(i!=4),np.float32),(2,2))
        self.assertIn('absent',fg.assess(self.path,[3,4],True)[0])
        with self.assertRaisesRegex(RuntimeError,'frame 5'):
            fg.assess(self.path,[3,4,5],True)
