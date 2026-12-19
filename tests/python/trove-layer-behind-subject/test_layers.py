"""Default: offline media validation. Set LAYER_BROWSER_PROJECT to a prepared job for Chrome."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction as F
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'skills/media/trove-layer-behind-subject/scripts'))
import media
import options
import render_layer
from colorspace import blend, planes
from timeline import Schedule

from test_motion import LOTTIE

PROJECT = os.getenv('LAYER_BROWSER_PROJECT')
INFO = dict(width=320,height=180,rotation=0,depth=8,chroma='420',video=dict(width=320,height=180,color_range='tv',color_space='bt709',color_transfer='bt709'))


def rendered(args: list[str], index: int, count: int=31) -> np.ndarray:
    clock = Schedule(F(30),60,60+count,tuple(range(240)),False)
    a = options.parse(['--project',PROJECT,'--input','unused.mp4','--start-time','2','--end-time','4',*args])
    options.validate(a,INFO,clock)
    with tempfile.TemporaryDirectory() as d:
        run = Path(d).resolve()
        render_layer.render(a, INFO, clock, run, [index+60])
        return cv2.imread(str(run/'layer'/f'{index:06d}.png'),cv2.IMREAD_UNCHANGED)


class Layers(unittest.TestCase):
    def test_presets_validate(self) -> None:
        presets = sorted((Path(render_layer.TEMPLATE).parent/'styles').glob('*.json'))
        self.assertEqual([p.name for p in presets],['giant-title.json','glow-badge.json'])
        with tempfile.TemporaryDirectory() as d:
            giant = media.style(presets[0],Path(d))
            badge = media.style(presets[1],Path(d))
        # Giant type has no outline; the badge carries the 3D tilt, glow and sheen.
        self.assertEqual(giant.get('strokeWidth',0),0)
        self.assertGreaterEqual(giant['heightRatio'],0.25)
        self.assertTrue(badge['sheen'])
        self.assertGreater(badge['perspective'],0)
        self.assertIn('edge',badge['badge'])

    def test_bad_style(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'style.json'
            for data in ({'size':0},{'fill':'url(http://bad)'},{'font':'../a.ttf'},{'other':True},{'glow':float('nan')},
                         {'heightRatio':0},{'heightRatio':1.5},{'maxWidthRatio':0},{'size':90,'heightRatio':0.2},{'stagger':1},
                         {'sheen':True},{'badge':{'fill':'#000000','border':2}},{'badge':{'edge':'red'}}):
                path.write_text(json.dumps(dict(schemaVersion=2,**data)))
                with self.assertRaises(ValueError):
                    media.style(path,path.parent)

    def test_svg(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            svg = Path(d)/'raw'
            svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><rect width="32" fill="#abc"/></svg>')
            self.assertEqual(media.stage(svg,Path(d),F(30),1)['src'],'layer.svg')
            for element in ['<script/>','<rect onload="alert(0)"/>','<image href="http://bad"/>','<rect fill="url(#p)"/>','<animate/>','<style/>','<foreignObject/>','<path fill="u&#114;l(a)"/>','<!DOCTYPE svg>']:
                svg.write_text(f'<svg>{element}</svg>')
                with self.assertRaises(ValueError):
                    media.stage(svg,Path(d),F(30),1)

    def test_alpha_and_opaque_video(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            for name,encoder in [('alpha.webm',['-c:v','libvpx-vp9','-pix_fmt','yuva420p']),('alpha.mov',['-c:v','prores_ks','-profile:v','4','-pix_fmt','yuva444p10le']),('opaque.mp4',['-c:v','libx264','-pix_fmt','yuv420p'])]:
                path=root/name
                subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=red@0.5:s=64x64:r=30,format=rgba','-frames:v','3',*encoder,str(path)],check=True)
                public=root/(name+'-staged')
                public.mkdir()
                frames=media.stage(path,public,F(30),10)['frames']
                self.assertEqual(len(frames),3)
                alpha=cv2.imread(str(public/frames[0]),cv2.IMREAD_UNCHANGED)[32,32,3]
                self.assertAlmostEqual(int(alpha),128 if name.startswith('alpha') else 255,delta=3)

    @unittest.skipUnless(PROJECT,'set LAYER_BROWSER_PROJECT to a prepared job')
    def test_browser(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            png=Path(d)/'plate.png'
            cv2.imwrite(str(png),np.full((20,40,4),[24,100,228,128],np.uint8))
            image=rendered(['--overlay',str(png),'--scale','2','--rotation','90'],0,1)
            np.testing.assert_allclose(image[90,160],[24,100,228,128],atol=2)
            x,y,w,h=cv2.boundingRect(image[:,:,3])
            self.assertEqual((x,y,w,h),(140,50,40,80))
            for base in (16,235):
                raw=bytes([base])*(320*180)+bytes([128])*(320*90)
                rgba=cv2.cvtColor(image,cv2.COLOR_BGRA2RGBA)
                actual=planes(blend(raw,INFO,rgba,np.zeros((180,320),np.float32)),INFO)[0]
                self.assertAlmostEqual(int(actual[90,160]),(base+16+219*(.2126*228+.7152*100+.0722*24)/255)/2,delta=2)
            args=['--text','ARRIVE Ω','--animation','rise-behind']
            first,_,repeat=[rendered(args,i) for i in [20,0,20]]
            np.testing.assert_array_equal(first,repeat)
            mask=np.ones((180,320),np.float32)
            mask[:,135:176]=0
            plate=bytes([16])*(320*180)+bytes([128])*(320*90)
            composite=planes(blend(plate,INFO,cv2.cvtColor(first,cv2.COLOR_BGRA2RGBA),mask),INFO)[0]
            self.assertTrue((composite[mask>0]==16).all())
            self.assertGreater(composite[mask==0].max(),200)

    @unittest.skipUnless(PROJECT,'set LAYER_BROWSER_PROJECT to a prepared job')
    def test_presets_render(self) -> None:
        styles = Path(render_layer.TEMPLATE).parent/'styles'
        giant = ['--text','CITY','--style',str(styles/'giant-title.json'),'--animation','none']
        plain = rendered(['--text','CITY','--animation','none'],20)
        big = rendered(giant,20)
        # heightRatio scales with the canvas, not with a fixed pixel size.
        self.assertGreater(cv2.boundingRect(big[:,:,3])[3],1.8*cv2.boundingRect(plain[:,:,3])[3])
        # maxWidthRatio shrinks a long word to fit instead of running off the canvas.
        long = rendered(['--text','METROPOLITAN',*giant[2:]],20)
        x,_,w,_ = cv2.boundingRect((long[:,:,3]>128).astype(np.uint8))
        self.assertGreater(x,0)
        self.assertLessEqual(w,0.9*320)
        self.assertEqual(long.tobytes(),rendered(['--text','METROPOLITAN',*giant[2:]],20).tobytes())
        badge = ['--text','CITY','--style',str(styles/'glow-badge.json'),'--animation','tilt']
        early,mid,late,repeat = [rendered(badge,i) for i in (3,16,26,16)]
        np.testing.assert_array_equal(mid,repeat)
        # The plate is wider than its letters and has a soft glowing edge.
        x,y,w,h = cv2.boundingRect((mid[:,:,3]>8).astype(np.uint8))
        self.assertGreater(w,h)
        self.assertTrue(((mid[:,:,3]>0)&(mid[:,:,3]<200)).any())
        # The sheen keeps moving after the entrance settles.
        self.assertFalse(np.array_equal(mid,late))
        self.assertFalse(np.array_equal(early,mid))
        with tempfile.TemporaryDirectory() as d:
            style = Path(d)/'stagger.json'
            style.write_text(json.dumps(dict(schemaVersion=2,stagger=0.6)))
            args = ['--text','WWWWWW','--style',str(style),'--animation','slide-up']
            start,settled = rendered(args,4),rendered(args,20)
        # Staggered letters: early in the entrance the left half is further along than the right.
        x,_,w,_ = cv2.boundingRect((settled[:,:,3]>0).astype(np.uint8))
        left,right = start[:,:x+w//2,3].astype(int).sum(),start[:,x+w//2:,3].astype(int).sum()
        self.assertGreater(left,1.5*right)

    @unittest.skipUnless(PROJECT,'set LAYER_BROWSER_PROJECT to a prepared job')
    def test_motion_kinds(self) -> None:
        # Each kind must be visible and seek-stable: rendering 20 after 0 equals rendering 20 first.
        examples=Path(render_layer.TEMPLATE)/'examples'
        with tempfile.TemporaryDirectory() as d:
            lottie=Path(d)/'anim.json'
            lottie.write_text(json.dumps(LOTTIE))
            slot=Path(d)/'Slot.tsx'
            slot.write_text((Path(render_layer.TEMPLATE)/'src/custom/UserLayer.tsx').read_text())
            cases={'lottie':['--overlay',str(lottie)],'custom':['--custom-layer',str(slot),'--trust-custom-layer'],
                   'gsap':['--custom-layer',str(examples/'GsapLayer.tsx'),'--trust-custom-layer'],
                   'three':['--custom-layer',str(examples/'ThreeLayer.tsx'),'--trust-custom-layer']}
            for name,args in cases.items():
                with self.subTest(name):
                    first,start,repeat=[rendered([*args,'--animation','none'],i) for i in [20,0,20]]
                    np.testing.assert_array_equal(first,repeat)
                    self.assertTrue(first[:,:,3].any())
                    if name!='lottie':
                        self.assertFalse(np.array_equal(first,start),'motion should change between frames 0 and 20')

    @unittest.skipUnless(PROJECT,'set LAYER_BROWSER_PROJECT to a prepared job')
    def test_concurrent_renders_stay_isolated(self) -> None:
        # Two renders sharing one Remotion root must not see each other's code or assets, or touch the template.
        def tree() -> dict[str,str]:
            root=Path(render_layer.TEMPLATE)
            return {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob('*'))
                    if p.is_file() and 'node_modules' not in p.parts}
        before=tree()
        cases=[['--custom-layer',str(Path(render_layer.TEMPLATE)/'examples/GsapLayer.tsx'),'--trust-custom-layer','--animation','none'],
               ['--text','ISOLATED','--animation','none']]
        serial=[rendered(args,20) for args in cases]
        with ThreadPoolExecutor(2) as pool:
            parallel=list(pool.map(lambda args: rendered(args,20),cases))
        for alone,together in zip(serial,parallel):
            np.testing.assert_array_equal(alone,together)
        self.assertFalse(np.array_equal(*serial))
        self.assertEqual(tree(),before)
