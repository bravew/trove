import contextlib
import io
import json
import sys
import tempfile
import unittest
from fractions import Fraction as F
from pathlib import Path
from unittest.mock import patch

import fixtures

ROOT = Path(__file__).resolve().parents[3]/'skills/media/trove-layer-behind-subject'
sys.path.insert(0,str(ROOT/'scripts'))
import options
from probe import cadence, native, probe, select
from timeline import preview_points, reference, schedule, seconds

try:
    from jsonschema import Draft202012Validator
except ImportError:
    Draft202012Validator = None


def info(rate: str = '30') -> dict:
    return dict(fps=rate, pts=list(range(240)), duration=str(240/F(rate)), video={'time_base':str(1/F(rate))})


class Timing(unittest.TestCase):
    def test_grid(self) -> None:
        for fps, start, end, first, stop in [('30','2','4',60,121),('30000/1001','2','4',60,120),
            ('30000/1001','1.001','1.001',30,31),('30','7.950','8',239,240),('30','2.01','00:00:04.000',61,121)]:
            clock = schedule(info(fps),seconds(start),seconds(end))
            self.assertEqual(clock.active,range(first,stop))
        for a,b in [(-1,1),(1,0),(8,8),(8,9),(F('1.001'),F('1.002'))]:
            with self.assertRaises(ValueError):
                schedule(info(),F(a),F(b))

    def test_metadata(self) -> None:
        video = dict(time_base='1/1000', r_frame_rate='30',duration_ts=100)
        frames = [dict(pts=p,duration=33) for p in (1000,1033,1067)]
        self.assertEqual(cadence(video, frames)[1], '30')
        frames[1]['pts']=1040
        self.assertIsNone(cadence(video,frames)[1])
        with self.assertRaises(ValueError):
            cadence(video, [{}])
        art = dict(codec_type='video',disposition={'attached_pic':1,'default':1})
        real = dict(codec_type='video')
        self.assertIs(select([art,real],'video'),real)
        with self.assertRaisesRegex(ValueError,'odd'):
            native(dict(width=31,height=32,pix_fmt='yuv420p',color_range='tv',color_space='bt709',color_transfer='bt709',color_primaries='bt709'))

    def test_flags(self) -> None:
        args = ['--project','job','--input','file.mov','--start-time','0','--end-time','2','--text','Hi']
        options.parse(args)
        for extra in [['--point','0,1'],['--backend','sam2'],['--scale','nan'],['--overlay','a'],['--audio-trim','0'],['--style','../s']]:
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                options.parse(args+extra)

    def test_auto_preview_covers_entrance_settle_and_exit(self) -> None:
        clock = schedule(info(),F(2),F(6))
        points = preview_points(clock,None)
        self.assertEqual(points,sorted(set(points)))
        self.assertTrue(set(points).issubset(clock.active))
        self.assertEqual(len(points),5)
        # The settled frame is the scene-lock reference, so the preview can track from it.
        self.assertIn(reference(clock,None),points)
        locked = preview_points(clock,F(5))
        self.assertIn(reference(clock,F(5)),locked)
        self.assertEqual(reference(clock,F(5)),150)
        short = schedule(info(),F(2),F(2.04))
        self.assertEqual(preview_points(short,None),list(short.active))

    def test_skyline_flags(self) -> None:
        base = ['--project','job','--input','file.mov','--start-time','0','--end-time','2','--text','Hi']
        track = base+['--backend','track','--occluder','roofs.json']
        a = options.parse(track+['--fill-below','--holdout','mast.json','--preview-frames','auto'])
        self.assertTrue(a.fill_below)
        self.assertEqual(a.preview_frames,'auto')
        self.assertEqual(a.holdout.name,'mast.json')
        self.assertFalse(options.parse(base).fill_below)
        for extra in [['--fill-below'],['--preview-frames','auto,3']]:
            with self.subTest(extra=extra), self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                options.parse(base+extra)

    def test_real_probe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source=fixtures.make(Path(tmp)/'source.mp4','30000/1001')
            data=probe(source)
            self.assertEqual(data['keys'],list(range(0,240,30)))
            self.assertEqual(F(data['duration']),F('8.008'))
            self.assertIsNone(data['smartReason'])
            with patch('probe.inspect',side_effect=[dict(streams=[data['video'], dict(data['audio'],start_pts=24000)],format={'format_name':'mov'}),dict(frames=[dict(pts=i,duration=1001,key_frame=0) for i in data['pts']]),dict(packets=[])]):
                self.assertEqual(probe(source)['audioOffset'],'1/2')

    @unittest.skipUnless(Draft202012Validator, 'install jsonschema for schema audit')
    def test_contracts(self) -> None:
        state=dict(state='unchecked',reason=None,evidence=[],reviewer=None)
        props=dict(canvas=dict(width=1920,height=1080,fpsNum=30,fpsDen=1),window=dict(startFrame=60,windowFrames=61),middle=dict(kind='text',text='ARRIVE',animation='slide-up',x=960,y=420,scale=1,rotation=0))
        samples=dict(probe=dict(info(),width=320,height=180,sha256='a'*64,rotation=0,depth=8,chroma='420',keys=[0],smartReason=None),schedule=schedule(info(),F(2),F(4)).manifest(info()),props=props,style={},track=dict(transforms={}),matte=dict(calls=[],warnings=[],cacheHit=True),composite=dict(slots=[0],spill=[12]),encode=dict(mode='full',first=0,stop=2,reason=None),audio=dict(mode='none',offset=None,peak=None,lufs=None),report=dict(dict.fromkeys(['technical','visual','listening','hdr'],state),tracking=dict(reference=90,frames=61,worstMeanErrorPx=0.412,worstMaxLocalPx=1.9,minInliers=140,budgetPx=dict(meanError=2.0,maxLocal=4.0))))
        for name,sample in samples.items():
            schema=json.loads((ROOT/'references'/f'{name}.schema.json').read_text())
            Draft202012Validator.check_schema(schema)
            validator=Draft202012Validator(schema)
            validator.validate(dict(sample,schemaVersion=2))
            self.assertFalse(validator.is_valid(dict(sample,schemaVersion=3)))
            if name=='report':
                partial={k:v for k,v in sample['tracking'].items() if k!='budgetPx'}
                self.assertFalse(validator.is_valid(dict(sample,schemaVersion=2,tracking=partial)))
            if name=='composite':
                self.assertFalse(validator.is_valid(dict(sample,schemaVersion=2,spill=[-1])))
            if name=='props':
                for path in ('../a.png','/file.png','https://bad/a.png','C:\\a.png'):
                    self.assertFalse(validator.is_valid(dict(sample,schemaVersion=2,middle=dict(props['middle'],kind='image',src=path))))
