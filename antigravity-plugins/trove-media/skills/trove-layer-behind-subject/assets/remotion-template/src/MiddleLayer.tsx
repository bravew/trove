import {loadFont} from '@remotion/fonts';
import {useEffect, useState} from 'react';
import {AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useDelayRender, useVideoConfig} from 'remotion';
import {LottieLayer} from './custom/LottieLayer';
import UserLayer from './custom/UserLayer';

export type Style = {
  font?: string; size?: number; weight?: number; fill?: string; tracking?: number;
  stroke?: string; strokeWidth?: number; shadow?: string; glow?: number;
  perspective?: number; depth?: number; exitFrames?: number;
};

type Content = {kind: 'text'; text: string} | {kind: 'image'; src: string} | {kind: 'video'; frames: string[]}
  | {kind: 'lottie'; src: string} | {kind: 'custom'};
export type Props = {
  schemaVersion: 2;
  canvas: {width: number; height: number; fpsNum: number; fpsDen: number};
  window: {startFrame: number; windowFrames: number};
  middle: Content & {
    animation: 'pop' | 'slide-up' | 'tilt' | 'rise-behind' | 'none';
    x: number; y: number; scale: number; rotation: number; style?: Style;
  };
};

const ramp = (t: number, duration: number) => interpolate(t, [0, Math.max(1, duration)], [0, 1], {
  extrapolateLeft: 'clamp', extrapolateRight: 'clamp',
});

function Title({text, style, rise}: {text: string; style: Style; rise: boolean}) {
  const frame = useCurrentFrame();
  const {fps, height, durationInFrames} = useVideoConfig();
  const {delayRender, continueRender, cancelRender} = useDelayRender();
  const [handle] = useState(() => delayRender('Load local font'));
  const {font, fill = '#ffffff', size = height * 0.14, weight = 800, depth = 0} = style;
  useEffect(() => {
    const loading = font ? loadFont({family: 'LocalTitle', url: staticFile(font), weight: String(weight)}) : Promise.resolve();
    loading.then(() => continueRender(handle)).catch(cancelRender);
  }, [font, weight, handle, continueRender, cancelRender]);
  const shadows = Array.from({length: depth}, (_, i) => `0 ${i + 1}px 0 ${style.stroke ?? '#15202f'}`);
  if (style.shadow) shadows.push(`0 ${size / 18}px ${size / 9}px ${style.shadow}`);
  if (style.glow) shadows.push(`0 0 ${style.glow}px ${fill}`);
  const chars = [...new Intl.Segmenter('en', {granularity: 'grapheme'}).segment(text)];
  const enter = Math.min(fps * 0.45, (durationInFrames - 1) / 2);
  const exit = Math.min(style.exitFrames ?? enter, (durationInFrames - 1) / 2);
  return <div style={{
    fontFamily: font ? 'LocalTitle, sans-serif' : 'sans-serif', fontSize: size, fontWeight: weight,
    lineHeight: 1.1, color: fill, letterSpacing: style.tracking, whiteSpace: 'pre',
    WebkitTextStroke: `${style.strokeWidth ?? 0}px ${style.stroke ?? '#000000'}`,
    textShadow: shadows.join(', ') || 'none', paintOrder: 'stroke fill',
  }}>
    {!rise || durationInFrames < 3 ? text : chars.map(({segment, index}, i) => {
      const delay = (i / chars.length) * 0.32;
      const up = ramp(frame - delay * enter, enter * 0.68);
      const down = exit ? ramp(durationInFrames - 1 - frame - delay * exit, exit * 0.68) : 1;
      const y = (1 - Math.min(up, down)) ** 2 * (size * 1.4 + depth);
      return <span key={index} style={{display: 'inline-block', transform: `translateY(${y}px)`}}>{segment}</span>;
    })}
  </div>;
}

export function MiddleLayer({middle}: Props) {
  const frame = useCurrentFrame();
  const {fps, width, height, durationInFrames} = useVideoConfig();
  const {animation, scale, rotation, x, y, style = {}} = middle;
  const enter = Math.min(fps * 0.4, durationInFrames - 1);
  const progress = enter ? ramp(frame, enter) : 1;
  const pop = animation === 'pop' && enter ? spring({fps, frame, config: {damping: 14, stiffness: 180}}) : 1;
  const offset = animation === 'slide-up' || (animation === 'rise-behind' && middle.kind !== 'text')
    ? height * 0.22 * (1 - progress) ** 2 : 0;
  const tilt = animation === 'tilt' ? (progress - 1) * 23 : 0;
  const exit = Math.min(style.exitFrames ?? 0, durationInFrames - 1);
  const opacity = exit && animation !== 'rise-behind' ? ramp(durationInFrames - 1 - frame, exit) : 1;
  const perspective = style.perspective ? `perspective(${style.perspective}px) rotateX(12deg)` : '';
  const content = () => {
    switch (middle.kind) {
      case 'text': return <Title text={middle.text} style={style} rise={animation === 'rise-behind'} />;
      case 'image': return <Img src={staticFile(middle.src)} style={{display: 'block'}} />;
      case 'video': {
        const src = middle.frames[frame];
        return src ? <Img src={staticFile(src)} style={{display: 'block'}} /> : null;
      }
      case 'lottie': return <LottieLayer src={middle.src} />;
      case 'custom': return <UserLayer frame={frame} fps={fps} durationInFrames={durationInFrames}
        width={width} height={height} style={style} />;
      default: {
        const unreachable: never = middle;
        throw new Error(`Unknown layer ${JSON.stringify(unreachable)}`);
      }
    }
  };
  return <AbsoluteFill style={{overflow: 'hidden'}}>
    <div style={{
      position: 'absolute', left: x, top: y + offset, width: 'max-content', opacity,
      transform: `translate(-50%, -50%) rotate(${rotation + tilt}deg) scale(${scale * pop}) ${perspective}`,
    }}>{content()}</div>
  </AbsoluteFill>;
}
