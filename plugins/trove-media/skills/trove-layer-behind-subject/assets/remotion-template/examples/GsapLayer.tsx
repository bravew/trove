// Trusted example: pass with --custom-layer examples/GsapLayer.tsx --trust-custom-layer.
// The GSAP timeline is paused; Remotion seeks it from the current frame.
import {useGsapTimeline} from '@remotion/gsap';

type CustomLayerProps = {
  frame: number; fps: number; durationInFrames: number; width: number; height: number;
  style: Record<string, unknown>;
};

export default function GsapLayer({width, height}: CustomLayerProps) {
  const scope = useGsapTimeline<HTMLDivElement>(({timeline, selector}) => {
    timeline
      .from(selector('[data-bar]'), {scaleX: 0, transformOrigin: '0% 50%', duration: 0.5, ease: 'power3.out'})
      .from(selector('[data-label]'), {y: height * 0.08, opacity: 0, duration: 0.4, ease: 'power2.out'}, 0.2);
  }, {dependencies: [height]});
  return <div ref={scope} style={{width, height, position: 'relative'}}>
    <div style={{position: 'absolute', left: width * 0.3, top: height * 0.45, width: width * 0.4}}>
      <div data-bar style={{height: height * 0.012, background: '#4fd1c5'}} />
      <div data-label style={{color: '#ffffff', fontFamily: 'sans-serif', fontWeight: 700, fontSize: height * 0.06}}>
        GSAP
      </div>
    </div>
  </div>;
}
