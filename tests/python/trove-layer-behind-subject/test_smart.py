"""Real offline codec tests. Run this file directly to print encode timings."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from argparse import Namespace
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import fixtures

sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'skills/media/trove-layer-behind-subject/scripts'))
import audio
import composite
import smart_render as smart
from probe import inspect, probe
from timeline import Schedule, schedule


def hashes(path: Path) -> list[tuple[int, int, str]]:
    data = inspect(path, '-select_streams', 'v:0', '-show_packets', '-show_data_hash', 'sha256',
                   '-show_entries', 'packet=pts,dts,data_hash')
    return [(p['pts'], p['dts'], p['data_hash']) for p in data['packets']]


class Splice(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix='test splice ')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def prepare(self, src: Path, start: int = 2, end: int = 4) -> None:
        self.info = probe(src)
        self.clock = schedule(self.info, Fraction(start), Fraction(end))
        self.args = Namespace(input=src, encode='smart')
        folder = self.root/'composite'
        folder.mkdir()
        for i, raw in composite.frames(src, self.info, self.clock, self.clock.active):
            # Change luma well away from the ID barcode. Exercise the same native intermediates as the launcher.
            data = bytearray(raw)
            pixel = b'\x80' if self.info['depth'] == 8 else b'\x00\x02'
            row = fixtures.W * len(pixel)
            data[row*20:row*40] = pixel * (fixtures.W*20)
            (folder/f'{i:06d}.yuv').write_bytes(data)

    def prepare_from(self, src: Path) -> None:
        shutil.rmtree(self.root/'composite')
        self.prepare(src)

    def render(self, name: str, clock: Schedule | None = None) -> dict:
        run = self.root/name
        run.mkdir()
        shutil.copytree(self.root/'composite', run/'composite')
        start = time.monotonic()
        result = smart.encode_video(self.args, self.info, clock or self.clock, run)
        elapsed = time.monotonic()-start
        if __name__ == '__main__':
            print(f"{self.info['video']['codec_name']} {self.info['depth']}b {name}: {elapsed:.3f}s ({result['mode']})")
        self.assertEqual(result, json.loads((run/'encode.json').read_text()))
        self.assertTrue((run/'video.mp4').is_file())
        return result

    def check_splice(self, first: int = 60, stop: int = 150) -> None:
        report = self.render('joined')
        self.assertEqual(report['mode'], 'smart', report)
        self.assertEqual((report['first'], report['stop']), (first, stop))
        self.assertEqual(report['checks']['normalizedParameterPackets'], 0)
        self.assertEqual(report['checks']['verifiedDecodedFrames'], 240)
        before = hashes(self.args.input)
        after = hashes(self.root/'joined/video.mp4')
        self.assertEqual([p[:2] for p in before], [p[:2] for p in after])
        self.assertEqual(before[:first], after[:first])
        self.assertEqual(before[stop:], after[stop:])
        self.assertNotEqual(before[first:stop], after[first:stop])
        self.assertEqual(report['sampleEntry'], 'hvc1' if self.info['video']['codec_name']=='hevc' else 'avc1')

    def test_avc_and_corruption(self) -> None:
        self.prepare(fixtures.make(self.root/'avc.mp4'))
        self.check_splice()
        span = self.root/'joined/span.mp4'
        # A splice which silently left the source in place has perfect clocks and
        # copied packets; only comparison with the encoded span catches it.
        with self.assertRaisesRegex(ValueError, 'framemd5 mismatch'):
            smart.verify(self.args.input, self.args.input, self.info, 60, 150, span)
        # Flip one byte in the first copied SEI: picture still decodes, digest must fail.
        data = (self.root/'joined/video.mp4').read_bytes()
        self.assertIn(b'x264 - core', data)
        damaged = self.root/'changed.mp4'
        damaged.write_bytes(data.replace(b'x264 - core', b'x264 - cOre', 1))
        with self.assertRaisesRegex(ValueError, 'SHA-256 mismatch'):
            smart.verify(self.args.input, damaged, self.info, 60, 150, span)

    def test_hevc_hlg(self) -> None:
        self.prepare(fixtures.make(self.root/'hlg.mp4', hdr='arib-std-b67'))
        self.check_splice()
        self.args.encode = 'full'
        self.assertEqual(self.render('full')['mode'], 'full')
        video = probe(self.root/'full/video.mp4')['video']
        self.assertEqual(video['color_transfer'], 'arib-std-b67')
        self.assertEqual(video['codec_tag_string'], 'hvc1')

    def test_windows_delivery_uses_native_rate_and_no_apple_flags(self) -> None:
        self.prepare(fixtures.make(self.root/'avc.mp4'))
        for name in ('nvenc', 'qsv', 'amf'):
            args = composite.encoder_args(self.info, self.clock, name, False, 30)
            self.assertIn('h264_'+name, args)
            self.assertIn('30M', args)
            self.assertNotIn('-allow_sw', args)

    def test_full_encode_of_avc_delivers_hevc_unless_source_codec_is_chosen(self) -> None:
        self.prepare(fixtures.make(self.root/'avc.mp4'))
        self.args.encode = 'full'
        report = self.render('default')
        self.assertEqual((report['sampleEntry'], report['profile']), ('hvc1', 'balanced'))
        if sys.platform == 'darwin' and os.getenv('LAYER_APPLE') == '1':
            # Real VideoToolbox must keep the color description, or the job quietly encodes on the CPU.
            self.assertEqual((report['encoder'], report['fallback']), ('hevc_videotoolbox', None))
        video = probe(self.root/'default/video.mp4')['video']
        self.assertEqual((video['codec_name'], video['codec_tag_string'], video['pix_fmt']),
                         ('hevc', 'hvc1', self.info['video']['pix_fmt']))
        self.args.codec = 'source'
        self.render('source')
        self.assertEqual(probe(self.root/'source/video.mp4')['video']['codec_name'], 'h264')

    def test_h264_request_reencodes_a_hevc_source(self) -> None:
        self.prepare(fixtures.make(self.root/'hevc.mp4'))
        self.args.encode = 'full'
        self.render('hevc')
        self.prepare_from(self.root/'hevc/video.mp4')
        self.args.encode, self.args.codec = 'smart', 'h264'
        report = self.render('h264')
        self.assertEqual(report['mode'], 'full', report)
        self.assertEqual(probe(self.root/'h264/video.mp4')['video']['codec_name'], 'h264')

    def test_hardware_decode_matches_software(self) -> None:
        src = fixtures.make(self.root/'camera.mp4', hdr='arib-std-b67')
        info = probe(src)
        clock = schedule(info, Fraction(1), Fraction(2))
        fast = list(composite.frames(src, info, clock, clock.active))
        with patch.object(composite, 'DECODE', 'software'):
            self.assertEqual(composite.hardware_decode(info), [])
            self.assertEqual(fast, list(composite.frames(src, info, clock, clock.active)))
        # A decoder that fails before its first frame is retried in software.
        with patch.object(composite, 'hardware_decode', return_value=['-hwaccel', 'no-such-device']):
            self.assertEqual(fast, list(composite.frames(src, info, clock, clock.active)))

    def test_hevc_incompatible_parameters_fall_back_before_mux(self) -> None:
        self.prepare(fixtures.make(self.root/'source.mp4', hdr='arib-std-b67'))
        with patch.object(smart, '_parameters', side_effect=[b'camera', b'encoder']):
            report = self.render('fallback')
        self.assertEqual(report['mode'], 'full')
        self.assertIn('hvc1', report['reason'])
        self.assertEqual(report['sampleEntry'], 'hvc1')
        self.assertFalse((self.root/'fallback/prefix.ts').exists())
        self.assertEqual(probe(self.root/'fallback/video.mp4')['video']['codec_tag_string'], 'hvc1')

    @unittest.skipUnless(sys.platform == 'darwin' and os.getenv('LAYER_APPLE') == '1', 'opt-in AVFoundation')
    def test_apple_decodes_final_mux(self) -> None:
        self.prepare(fixtures.make(self.root/'camera.mp4', hdr='arib-std-b67'))
        self.args.audio_path = None
        for mode in ('smart', 'full'):
            self.args.encode = mode
            self.assertEqual(self.render(mode)['mode'], mode)
            run = self.root/mode
            movie = run/'delivery.mp4'
            audio.mux(self.args, self.info, self.clock, run, run/'video.mp4', movie)
            subprocess.run(['swift', str(Path(__file__).with_name('playback.swift')), str(movie), '240'], check=True)

    def test_hevc_main(self) -> None:
        self.check_hevc_main('')

    def test_hevc_explicit_left_without_wavefronts(self) -> None:
        # Force both flags instead of relying on the host's FFmpeg and NUMA defaults.
        self.check_hevc_main(':chromaloc=0:wpp=0')

    def check_hevc_main(self, extra: str) -> None:
        src = fixtures.make(self.root/'src.mp4', audio=False)
        path = self.root/'main.mp4'
        params = ('keyint=30:scenecut=0:open-gop=0:bframes=3:b-adapt=0:log-level=error:'
                  'colorprim=bt709:transfer=bt709:colormatrix=bt709' + extra)
        subprocess.run(['ffmpeg','-v','error','-i',str(src),'-c:v','libx265','-preset','fast',
                        '-x265-params',params,str(path)],check=True)
        self.prepare(path)
        self.assertEqual(self.info['video']['profile'], 'Main')
        self.check_splice()

    def test_fractional_boundary(self) -> None:
        self.prepare(fixtures.make(self.root/'ntsc.mp4', '30000/1001'))
        self.check_splice(stop=120)

    def test_eof(self) -> None:
        self.prepare(fixtures.make(self.root/'tail.mp4'), 7, 8)
        self.check_splice(210, 240)

    def test_open_gop(self) -> None:
        self.prepare(fixtures.make(self.root/'open.mp4', opened=True))
        result = self.render('open')
        self.assertEqual(result['mode'], 'full')
        self.assertIn('open', result['reason'])

    def test_unsupported(self) -> None:
        src = fixtures.make(self.root/'src.mp4', audio=False)
        path = self.root/'mpeg4.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-i', str(src), '-c:v', 'mpeg4', '-movflags', '+write_colr',
                        '-color_range', 'tv', '-color_primaries', 'bt709', '-color_trc', 'bt709',
                        '-colorspace', 'bt709', str(path)], check=True)
        self.prepare(path)
        with patch.object(smart, '_join', side_effect=AssertionError('attempted unsafe splice')):
            result = self.render('unsupported')
        self.assertEqual(result['mode'], 'full')
        self.assertIn('AVC/HEVC', result['reason'])

    def test_in_band(self) -> None:
        self.prepare(fixtures.make(self.root/'source.mp4'),0,2)
        # Force the transport-stream path; FFmpeg inserts SPS/PPS at the copied IDRs.
        with patch.object(smart, '_parameters', side_effect=[b'a', b'b']):
            result = self.render('inband')
        self.assertEqual(result['mode'], 'smart', result)
        self.assertEqual(result['sampleEntry'], 'avc3')
        self.assertGreater(result['checks']['normalizedParameterPackets'], 0)
        self.assertEqual((result['first'],result['stop']), (0,90))

    def test_normalization(self) -> None:
        self.prepare(fixtures.make(self.root/'source.mp4'))
        normalized = schedule(self.info, Fraction(2), Fraction(4), Fraction(30))
        result = self.render('normalized',normalized)
        self.assertEqual(result['mode'], 'full')
        self.assertIn('normalized', result['reason'])

    def test_failure_is_not_published(self) -> None:
        self.prepare(fixtures.make(self.root/'source.mp4'))
        with patch.object(smart, 'verify', side_effect=ValueError('PTS/DTS mismatch at packet 60')):
            result = self.render('bad')
        self.assertEqual(result['mode'], 'full')
        self.assertEqual((result['first'],result['stop']), (0,240))
        self.assertIn('PTS/DTS mismatch', result['reason'])
        self.assertNotEqual(hashes(self.root/'bad/video.mp4'),hashes(self.root/'bad/splice.mp4'))


if __name__ == '__main__':
    unittest.main()
