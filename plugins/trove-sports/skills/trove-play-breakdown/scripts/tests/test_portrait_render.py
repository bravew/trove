import shutil
import subprocess
import tempfile
import unittest
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import numpy as np
import yaml
from PIL import Image

from playbreak import fixture, media, mix, probe, qa, render, timeline
from playbreak.config import ConfigError, Project
from playbreak.panes import Crop
from playbreak.portrait import Event, Frame
from playbreak.schedule import schedule, timestamps


class Pair:
    def draw(self, frame: Frame, native: np.ndarray, size: tuple[int, int]) -> Image.Image:
        w, h = size
        image = Image.new('RGB', size)
        for i, zoom in enumerate((1, 1.25)):
            crop = Crop.cover(native, (w, h // 2), zoom=zoom)
            image.paste(crop.image(native), (0, i * h // 2))
        return image


def read_pane(bgr: np.ndarray, zoom: float) -> int:
    # Independent of Crop and Frame: derive cell positions from the known 9:8 box.
    h, w = bgr.shape[:2]
    result = 0
    for bit in range(10):
        x = round(w / 2 + (275 + bit * 10 - 320) * h / 360 * zoom)
        y = round(h / 2 + (259 - 180) * h / 360 * zoom)
        result = result * 2 + int(bgr[y, x].mean() > 128)
    return result


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires FFmpeg')
class PortraitRender(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        source = root / 'source.mp4'
        fixture._source(source, 'basketball', False, dict(ball=[], subjects=[], players=[]))
        specs = [dict(id='change', duration=1, time=[[0, {'frame': 0}], [0.5, 0.5], [1, 0.625]],
                      time_curve='linear'),
                 dict(id='hold', duration=0.5, freeze={'frame': 216}),
                 dict(id='cut', duration=0.5, src_start={'frame': 352})]
        (root / 'project.yaml').write_text(yaml.safe_dump(dict(source=source.name, segments=specs,
            output=dict(profile='portrait-coach', size='1080x1920'), portrait=dict(version=1, frames=60))))
        cls.project = Project(root)
        cls.source = media.probe(str(source))
        cls.segs = timeline.build(cls.project, cls.source.fps, frame_grid=30)

    def test_decoded_panes(self) -> None:
        p = self.project
        timestamps(p.source, Fraction(60000, 1001), 600)
        plan = schedule(p.portrait, self.segs, self.source)
        for size in [(720, 1280), (1080, 1920)]:
            path = render.render(p, self.segs, size=size, fps=30, encoder='libx264', hwaccel='none',
                                 plan=plan, pane=Pair(), output=p.path('build', f'{size[0]}.mp4'))
            reader = media.FrameSource(str(path))
            try:
                self.assertEqual(reader.n, 60)
                for k in range(60):
                    if k < 30:
                        ticks = min(15, k) + max(k - 15, 0) / 4
                        expected = round(ticks * 2000 / 1001)
                    elif k < 45:
                        expected = 216
                    else:
                        expected = 352 + round((k - 45) * 2000 / 1001)
                    upper, lower = np.split(reader.frame(k), 2)
                    self.assertEqual((read_pane(upper, 1), read_pane(lower, 1.25)), (expected, expected), k)
            finally:
                reader.close()

    def test_forward_reads_after_a_seek_return_the_requested_frame(self) -> None:
        # A seek lands half a frame early. With an audio track in the file, a constant-rate pipe
        # re-timed that offset and emitted the first frame twice, so frame(s) followed by
        # frame(s + k) returned frame s + k - 1.
        path = self.project.path('build', 'with-audio.mp4')
        path.parent.mkdir(exist_ok=True)
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=s=96x54:r=60000/1001',
                        '-f', 'lavfi', '-i', 'sine=r=48000', '-frames:v', '120', '-t', '2', '-c:v', 'libx264',
                        '-bf', '2', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-video_track_timescale', '60000',
                        str(path)], check=True)
        sequential = media.FrameSource(str(path))
        sequential.strict = True
        try:
            expected = [sequential.frame(i).copy() for i in range(100)]
        finally:
            sequential.close()
        failures = []
        for start in range(1, 13):
            reader = media.FrameSource(str(path))
            reader.strict = True
            try:
                for i in (start, start + 1, start + 40):
                    if not np.array_equal(reader.frame(i), expected[i]):
                        failures.append((start, i))
            finally:
                reader.close()
        self.assertEqual(failures, [])

    def test_qa_decodes_many_samples_in_batches(self) -> None:
        # A long programme samples hundreds of frames; one select expression that long fails.
        path = self.project.path('build', 'many.mp4')
        path.parent.mkdir(exist_ok=True)
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=s=64x36:r=30',
                        '-frames:v', '400', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(path)], check=True)
        wanted = list(range(3, 400, 3))
        self.assertGreater(len(wanted), qa.SELECT_BATCH * 2)
        got = qa._decode_frames(path, wanted, (64, 36), 'none')
        self.assertEqual(sorted(got), wanted)
        everything = qa._decode_frames(path, list(range(400)), (64, 36), 'none')
        for i in wanted:
            self.assertTrue(np.array_equal(got[i], everything[i]), i)

    def test_mastered_audio_keeps_every_sample(self) -> None:
        # loudnorm's latency let an output -t drop the final AAC frame (1600 samples here).
        root = self.project.path('build')
        root.mkdir(exist_ok=True)
        duration = 151 / 30
        samples = round(duration * 48000)
        video, tone, out = root / 'm.mp4', root / 'm.wav', root / 'm-final.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=s=16x16:r=30', '-frames:v', '151',
                        '-c:v', 'libx264', '-preset', 'ultrafast', str(video)], check=True)
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'sine=f=440:r=48000', '-af',
                        f'atrim=end_sample={samples}', '-ac', '2', '-c:a', 'pcm_f32le', str(tone)], check=True)
        cfg = {'target_lufs': -14.0, 'true_peak': -1.0, 'aac_headroom': 1.0}
        mix.master('ffmpeg', ['-i', str(tone)], video, out, cfg, duration)
        self.assertEqual(qa._pcm(out, 2, samples).shape, (samples, 2))

    def test_smooth_curve_keeps_panes_in_sync(self) -> None:
        p = Project(self.project.root)
        p.spec['segments'][0] = {k: v for k, v in p.spec['segments'][0].items() if k != 'time_curve'}
        segs = timeline.build(p, self.source.fps, frame_grid=30)
        self.assertEqual(segs[0].curve, 'smooth')
        plan = schedule(p.portrait, segs, self.source)
        path = render.render(p, segs, size=(720, 1280), fps=30, encoder='libx264', hwaccel='none',
                             plan=plan, pane=Pair(), output=p.path('build', 'smooth.mp4'))
        reader = media.FrameSource(str(path))
        try:
            seen = []
            for k in range(30):
                upper, lower = np.split(reader.frame(k), 2)
                seen.append(read_pane(upper, 1))
                self.assertEqual(seen[-1], read_pane(lower, 1.25), k)
            self.assertEqual(seen, sorted(seen), 'smooth time never runs backwards')
            self.assertEqual((seen[0], seen[15]), (0, 30), 'keys stay exact')
        finally:
            reader.close()

    def test_impossible_maps_and_contact_pin(self) -> None:
        p = self.project.portrait
        with self.assertRaisesRegex(ConfigError, 'budget'):
            schedule(replace(p, frames=59), self.segs, self.source)
        with self.assertRaisesRegex(ConfigError, 'overlap'):
            schedule(p, [self.segs[0], replace(self.segs[1], start=0.9)], self.source)
        with self.assertRaisesRegex(ConfigError, 'variable-rate'):
            timestamps(self.project.source, Fraction(60), 600)
        event = Event('hit', 'rally', 1, (10, 15), 13, 'hand', 'a', 'confirmed', 'in', '')
        self.assertEqual(schedule(p, self.segs, self.source, (event,))[7].source, 13)

    def test_cumulative_grid(self) -> None:
        p = Project(self.project.root)
        p.spec['segments'] = [dict(id=f's{i}', duration=0.049, freeze=0) for i in range(10)]
        segs = timeline.build(p, self.source.fps, frame_grid=30)
        self.assertEqual(round(timeline.total(segs) * 30), 15)


class PaneGeometry(unittest.TestCase):
    def test_corners_and_clipping(self) -> None:
        image = np.zeros((360, 640, 3), np.uint8)
        for s in ['720x1280', '1080x1920']:
            w, h = probe.parse_size(s, portrait=True)
            pane = (w, h // 2)
            left = Crop.cover(image, pane, (0, 0), 2)
            right = Crop.cover(image, pane, (640, 360), 2)
            self.assertEqual(left.point(0, 0), (0, 0))
            self.assertEqual(right.point(640, 360), pane)
        self.assertEqual(probe.parse_size('720p'), (1280, 720))
        with self.assertRaises(ConfigError):
            probe.parse_size('720p', portrait=True)
