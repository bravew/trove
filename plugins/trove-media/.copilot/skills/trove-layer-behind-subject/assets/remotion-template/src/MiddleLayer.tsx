import {loadFont} from '@remotion/fonts';
import {type ReactNode, useEffect, useRef, useState} from 'react';
import {AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useDelayRender, useVideoConfig} from 'remotion';
import {LottieLayer} from './custom/LottieLayer';
import UserLayer from './custom/UserLayer';

export type Badge = {
  fill?: string; edge?: string; edgeWidth?: number; glow?: number; radius?: number; padding?: number;
};

export type Style = {
  font?: string; size?: number; heightRatio?: number; weight?: number; fill?: string; tracking?: number;
  stroke?: string; strokeWidth?: number; shadow?: string; glow?: number;
  perspective?: number; turn?: number; depth?: number; exitFrames?: number;
  stagger?: number; badge?: Badge; sheen?: boolean; maxWidthRatio?: number;
};

// size and heightRatio are exclusive (style.schema.json); a ratio follows the canvas.
const fontSize = (style: Style, height: number) => style.size ?? height * (style.heightRatio ?? 0.14);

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
  const {fps, width, height, durationInFrames} = useVideoConfig();
  const {delayRender, continueRender, cancelRender} = useDelayRender();
  const [handle] = useState(() => delayRender('Load local font and fit the title'));
  const box = useRef<HTMLDivElement>(null);
  // Null until the font loads and the natural width is measured once; then fixed for every frame.
  const [fit, setFit] = useState<number | null>(null);
  const {font, fill = '#ffffff', weight = 800, depth = 0, maxWidthRatio} = style;
  const size = fontSize(style, height) * (fit ?? 1);
  useEffect(() => {
    const loading = font ? loadFont({family: 'LocalTitle', url: staticFile(font), weight: String(weight)}) : Promise.resolve();
    loading.then(() => {
      // offsetWidth is layout width: it ignores the animation transforms, so every frame agrees.
      const natural = box.current?.offsetWidth ?? 0;
      const limit = (maxWidthRatio ?? 0) * width;
      setFit(limit && natural > limit ? limit / natural : 1);
    }).catch(cancelRender);
  }, [font, weight, maxWidthRatio, width, cancelRender]);
  useEffect(() => {
    if (fit !== null) continueRender(handle);
  }, [fit, handle, continueRender]);
  const shadows = Array.from({length: depth}, (_, i) => `0 ${i + 1}px 0 ${style.stroke ?? '#15202f'}`);
  if (style.shadow) shadows.push(`0 ${size / 18}px ${size / 9}px ${style.shadow}`);
  if (style.glow) shadows.push(`0 0 ${style.glow}px ${fill}`);
  const chars = [...new Intl.Segmenter('en', {granularity: 'grapheme'}).segment(text)];
  const enter = Math.min(fps * 0.45, (durationInFrames - 1) / 2);
  const exit = Math.min(style.exitFrames ?? enter, (durationInFrames - 1) / 2);
  // Share of the entrance spent offsetting letters left to right.
  const spread = style.stagger ?? (rise ? 0.32 : 0);
  const letters = durationInFrames >= 3 && (rise || spread > 0);
  return <Plate style={style} size={size}><div ref={box} style={{
    fontFamily: font ? 'LocalTitle, sans-serif' : 'sans-serif', fontSize: size, fontWeight: weight,
    lineHeight: 1.1, color: fill, letterSpacing: (style.tracking ?? 0) * (fit ?? 1), whiteSpace: 'pre',
    WebkitTextStroke: `${style.strokeWidth ?? 0}px ${style.stroke ?? '#000000'}`,
    textShadow: shadows.join(', ') || 'none', paintOrder: 'stroke fill',
  }}>
    {!letters ? text : chars.map(({segment, index}, i) => {
      const delay = (i / chars.length) * spread;
      const up = ramp(frame - delay * enter, enter * (1 - spread));
      if (!rise) {
        // Letters arrive in turn; the container's own animation and exit fade still apply.
        return <span key={index} style={{display: 'inline-block', opacity: up,
          transform: `translateY(${(1 - up) ** 2 * size * 0.35}px)`}}>{segment}</span>;
      }
      const down = exit ? ramp(durationInFrames - 1 - frame - delay * exit, exit * (1 - spread)) : 1;
      const y = (1 - Math.min(up, down)) ** 2 * (size * 1.4 + depth);
      return <span key={index} style={{display: 'inline-block', transform: `translateY(${y}px)`}}>{segment}</span>;
    })}
  </div></Plate>;
}

function Plate({style, size, children}: {style: Style; size: number; children: ReactNode}) {
  const frame = useCurrentFrame();
  const {durationInFrames} = useVideoConfig();
  const {badge} = style;
  if (!badge) return <>{children}</>;
  const edge = badge.edge ?? '#ffffff';
  const glow = badge.glow ?? 0;
  const pad = (badge.padding ?? 0.35) * size;
  // One highlight pass across the whole window, so it keeps moving once the badge settles.
  const sweep = interpolate(frame, [0, Math.max(1, durationInFrames - 1)], [-40, 140]);
  return <div style={{
    position: 'relative', overflow: 'hidden', padding: `${pad * 0.55}px ${pad}px`,
    background: badge.fill ?? '#000000b3', border: `${badge.edgeWidth ?? 2}px solid ${edge}`,
    borderRadius: (badge.radius ?? 0.25) * size,
    boxShadow: glow ? `0 0 ${glow}px ${edge}, inset 0 0 ${glow / 2}px ${edge}` : 'none',
  }}>
    {children}
    {style.sheen ? <div style={{position: 'absolute', inset: 0, background:
      `linear-gradient(105deg, transparent ${sweep - 18}%, rgba(255,255,255,0.35) ${sweep}%, transparent ${sweep + 18}%)`}} /> : null}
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
  const turn = style.turn ?? 0;
  const perspective = style.perspective || turn
    ? `perspective(${style.perspective || 1200}px) rotateX(${style.perspective ? 12 : 0}deg) rotateY(${turn}deg)` : '';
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
