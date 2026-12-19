import contextlib
import io
import json
import math
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'skills/media/trove-layer-behind-subject/scripts'))
import sfx

RATE = 48000


def rms(channel: list[float], start: float, end: float) -> float:
    part = channel[int(start*RATE):int(end*RATE)]
    return math.sqrt(sum(v*v for v in part)/len(part))


class Effects(unittest.TestCase):
    def test_deterministic_and_seeded(self) -> None:
        cues = [sfx.cue('whoosh:0.1'),sfx.cue('impact:0.6')]
        self.assertEqual(sfx.render(cues,1.2,RATE,seed=3),sfx.render(cues,1.2,RATE,seed=3))
        self.assertNotEqual(sfx.render(cues,1.2,RATE,seed=3),sfx.render(cues,1.2,RATE,seed=4))

    def test_cue_timing_and_headroom(self) -> None:
        left,right = sfx.render([sfx.cue('impact:0.5'),sfx.cue('shimmer:0.5:0.8')],2.2,RATE)
        start = int(0.5*RATE)
        # Nothing sounds before the first cue; the hit lands within 15 ms of it.
        self.assertTrue(all(v==0 for v in left[:start]) and all(v==0 for v in right[:start]))
        onset = next(i for i,v in enumerate(left) if abs(v)>0.01)
        self.assertLessEqual(onset-start,int(0.015*RATE))
        # Never boosted past the ceiling, so the bed mix keeps true-peak headroom.
        self.assertLessEqual(max(map(abs,left+right)),sfx.CEILING+1e-9)
        # Impact and shimmer decay instead of ringing to the end.
        self.assertGreater(rms(left,0.55,0.75),8*rms(left,2.0,2.2))

    def test_whoosh_builds_then_releases(self) -> None:
        left,right = sfx.render([sfx.cue('whoosh:0.2:1:0.8')],1.4,RATE)
        windows = [rms(left,0.2+k*0.02,0.22+k*0.02) for k in range(40)]
        peak = 0.2+0.02*windows.index(max(windows))
        self.assertAlmostEqual(peak,0.2+0.75*0.8,delta=0.08)
        # It travels across the stereo field.
        self.assertNotAlmostEqual(rms(left,0.25,0.45)/rms(right,0.25,0.45),rms(left,0.75,0.95)/rms(right,0.75,0.95),delta=0.1)

    def test_rejects_bad_cues(self) -> None:
        for bad in ('boom:1','impact:-1','impact:x','whoosh:1:1.5','whoosh:1:1:0','impact'):
            with self.subTest(bad),self.assertRaises(ValueError):
                sfx.cue(bad)
        with self.assertRaisesRegex(ValueError,'duration'):
            sfx.render([sfx.cue('impact:3')],2,RATE)

    def test_cli_writes_wav_and_reports(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)/'sfx.wav'
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                sfx.main(['--out',str(out),'--duration','1','--cue','whoosh:0','--cue','impact:0.45'])
            report = json.loads(stdout.getvalue())
            with wave.open(str(out)) as f:
                self.assertEqual((f.getnchannels(),f.getsampwidth(),f.getframerate(),f.getnframes()),(2,2,RATE,RATE))
            self.assertEqual(report['output'],str(out.resolve()))
            self.assertLessEqual(report['peakDbfs'],20*math.log10(sfx.CEILING)+0.01)
            self.assertEqual([c['kind'] for c in report['cues']],['whoosh','impact'])
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                sfx.main(['--out',str(out),'--duration','1','--cue','impact:0'])


if __name__ == '__main__':
    unittest.main()
