import { expect, test } from 'bun:test';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { resolveCodec } from '../skills/media/trove-video-mapview/scripts/lib/env.mjs';

// Each standalone skill must work even when the others are not installed.
const scripts = (path: string) => readFileSync(resolve(import.meta.dir, '../skills', path), 'utf8');
test('standalone delivery rate tables and probes do not drift', () => {
  const policy = scripts('media/trove-auto-cut/scripts/roughcut/delivery_policy.py');
  for (const dir of [
    'media/trove-ffmpeg/scripts/_common', 'media/trove-cinetic-studio/scripts',
    'media/trove-voice-dub/scripts/voicedub', 'media/trove-food-video/scripts',
    'media/trove-layer-behind-subject/scripts', 'sports/trove-play-breakdown/scripts/playbreak',
  ]) expect(scripts(`${dir}/delivery_policy.py`)).toBe(policy);
  expect(scripts('media/trove-food-video/scripts/video_encoder.py')).toBe(scripts('media/trove-voice-dub/scripts/voicedub/video_encoder.py'));
});

test('map delivery follows HEVC profiles in both orientations and honors explicit formats', () => {
  for (const [profile, low, fast] of [['compact',16,24], ['balanced',22,38], ['high',32,52], ['master',50,100]] as const) {
    for (const [width,height,fps,rate] of [[3840,2160,30,low],[2160,3840,60,fast]]) {
      const result = resolveCodec(undefined, null, {hwaccel:'none',width,height,fps,profile});
      expect(result.name).toBe('hevc');
      expect(resolveCodec('h264', null, {hwaccel:'none',width,height,fps,profile}).targetMbps).toBe(profile === 'balanced' ? (fps === 30 ? 36 : 58) : rate * 1.5);
      expect(result.ffmpegArgs).toContain('hvc1');
      expect(result.ffmpegArgs).toContain(`${rate}M`);
      expect(result.ffmpegArgs).not.toContain('-crf');
    }
  }
  for (const [fps,hevc,h264] of [[30,8,11],[60,12,18]]) {
    const opts = {hwaccel:'none',width:1920,height:1080,fps};
    expect(resolveCodec('hevc', null, opts).targetMbps).toBe(hevc);
    expect(resolveCodec('h264', null, opts).targetMbps).toBe(h264);
  }
  expect(resolveCodec('h264', 17, {hwaccel:'none'}).ffmpegArgs).toContain('17');
  expect(resolveCodec('prores', null, {hwaccel:'none'}).ffmpegArgs).not.toContain('-b:v');
  expect(() => resolveCodec('hevc', null, {profile:'wrong'})).toThrow('profile');
});
