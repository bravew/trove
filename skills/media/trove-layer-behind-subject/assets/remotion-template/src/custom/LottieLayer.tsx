import {Lottie, type LottieAnimationData} from '@remotion/lottie';
import {useEffect, useState} from 'react';
import {staticFile, useCurrentFrame, useDelayRender, useVideoConfig} from 'remotion';

// The Python adapter already validated the nested graph and rewrote every asset.
function valid(data: unknown): data is LottieAnimationData {
  return typeof data === 'object' && data !== null &&
    ['fr', 'w', 'h', 'op'].every(key => typeof Reflect.get(data, key) === 'number');
}

export function LottieLayer({src}: {src: string}) {
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();
  const {delayRender, continueRender, cancelRender} = useDelayRender();
  const [handle] = useState(() => delayRender('Load staged Lottie data'));
  const [animation, setAnimation] = useState<LottieAnimationData | null>(null);
  useEffect(() => {
    fetch(staticFile(src)).then(response => response.json()).then((data: unknown) => {
      if (!valid(data)) throw new Error('Malformed staged animation');
      setAnimation(data);
      continueRender(handle);
    }).catch(cancelRender);
  }, [src, handle, continueRender, cancelRender]);
  if (!animation || frame * animation.fr >= animation.op * fps) return null;
  return <Lottie animationData={animation} loop={false} playbackRate={animation.fr / fps}
    assetsPath={staticFile(src).slice(0, -src.length)} style={{width: animation.w, height: animation.h}} />;
}
