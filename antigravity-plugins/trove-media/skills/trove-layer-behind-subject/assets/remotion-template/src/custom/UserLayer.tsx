// Fixed import slot. A job copy replaces this file only after explicit trust.
// Contract: default export receiving {frame, fps, durationInFrames, width, height, style}.
type CustomLayerProps = {
  frame: number; fps: number; durationInFrames: number; width: number; height: number;
  style: Record<string, unknown>;
};

export default function UserLayer({frame, durationInFrames, width, height}: CustomLayerProps) {
  const t = durationInFrames > 1 ? frame / (durationInFrames - 1) : 1;
  const size = Math.min(width, height) * 0.2;
  return <div style={{width, height, position: 'relative'}}>
    <div style={{
      position: 'absolute', left: width / 2 - size / 2, top: height / 2 - size / 2, width: size, height: size,
      borderRadius: size / 2, background: '#ffcc33', opacity: 0.5 + 0.5 * t, transform: `scale(${0.6 + 0.4 * t})`,
    }} />
  </div>;
}
