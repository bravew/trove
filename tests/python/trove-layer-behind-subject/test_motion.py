"""Offline Lottie and trust-boundary checks. test_layers renders these kinds in Chrome when opted in."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[3]/'skills/media/trove-layer-behind-subject'
sys.path.insert(0,str(ROOT/'scripts'))
import custom_layer

STATIC = {'a':0,'k':[0,0]}
LOTTIE = {'v':'5.7.4','fr':30,'ip':0,'op':30,'w':100,'h':100,'layers':[{
    'ddd':0,'ind':1,'ty':4,'nm':'box','sr':1,'ao':0,'ip':0,'op':30,'st':0,'bm':0,
    'ks':{'o':{'a':0,'k':100},'r':{'a':0,'k':0},'p':{'a':0,'k':[50,50,0]},'a':{'a':0,'k':[0,0,0]},'s':{'a':0,'k':[100,100,100]}},
    'shapes':[{'ty':'gr','it':[{'ty':'rc','d':1,'s':{'a':0,'k':[60,60]},'p':STATIC,'r':{'a':0,'k':0}},
                               {'ty':'fl','c':{'a':0,'k':[1,0,0,1]},'o':{'a':0,'k':100},'r':1},
                               {'ty':'tr','p':STATIC,'a':STATIC,'s':{'a':0,'k':[100,100]},'r':{'a':0,'k':0},'o':{'a':0,'k':100}}]}]}]}


class Motion(unittest.TestCase):
    def run_lottie(self, data: dict, png: bool=False) -> dict:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root/'public').mkdir()
            if png:
                (root/'img').mkdir()
                cv2.imwrite(str(root/'img/a.png'),np.zeros((4,4,4),np.uint8))
            (root/'anim.json').write_text(json.dumps(data))
            custom_layer.lottie(root/'anim.json',root/'public')
            return json.loads((root/'public/motion.json').read_text())

    def test_valid_and_assets(self) -> None:
        self.assertEqual(self.run_lottie(LOTTIE)['layers'][0]['nm'],'box')
        data = copy.deepcopy(LOTTIE)
        data['assets'] = [{'id':'img','w':4,'h':4,'u':'img/','p':'a.png','e':0}]
        data['layers'].append({'ddd':0,'ind':2,'ty':2,'refId':'img','ks':{},'ip':0,'op':30,'st':0})
        staged = self.run_lottie(data,png=True)['assets'][0]
        self.assertEqual((staged['u'],staged['p']),('','asset-0.png'))

    def test_rejects(self) -> None:
        for change in [
            lambda d: d['layers'][0]['ks']['o'].update(x='var $bm_rt = time'),
            lambda d: d.update(assets=[{'id':'i','u':'https://bad/','p':'a.png','e':0}]),
            lambda d: d.update(assets=[{'id':'i','u':'/etc/','p':'a.png','e':0}]),
            lambda d: d.update(assets=[{'id':'i','u':'../','p':'a.png','e':0}]),
            lambda d: d.update(assets=[{'id':'i','u':'','p':'data:image/png;base64,AA','e':1}]),
            lambda d: d.update(ip=5), lambda d: d.update(fr=float('nan')), lambda d: d.update(ddd=1),
            lambda d: d['layers'][0].update(ty=5),
            lambda d: d['layers'][0]['shapes'][0]['it'].pop(),
        ]:
            data = copy.deepcopy(LOTTIE)
            change(data)
            with self.subTest(data=json.dumps(data)[-80:]), self.assertRaises(ValueError):
                self.run_lottie(data)

    def test_custom_trust(self) -> None:
        template = ROOT/'assets/remotion-template/src'
        before = {p: p.read_bytes() for p in template.rglob('*') if p.is_file()}
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            good = work/'Good.tsx'
            good.write_text((ROOT/'assets/remotion-template/examples/GsapLayer.tsx').read_text())
            with self.assertRaises(ValueError):
                custom_layer.install(good,False,ROOT/'assets/remotion-template',work/'a')
            for bad in ['fetch("x")','Math.random()','Date.now()','import("./x")','setTimeout(f)','"https://x"']:
                path = work/'Bad.tsx'
                path.write_text(f'export default function L() {{ {bad}; return null; }}')
                with self.assertRaises(ValueError):
                    custom_layer.install(path,True,ROOT/'assets/remotion-template',work/'b')
            (work/'job').mkdir()
            entry = custom_layer.install(good,True,ROOT/'assets/remotion-template',work/'job')
            self.assertEqual((entry.parent/'custom/UserLayer.tsx').read_text(),good.read_text())
        self.assertEqual(before,{p: p.read_bytes() for p in template.rglob('*') if p.is_file()})
