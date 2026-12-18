// Trusted example: pass with --custom-layer examples/ThreeLayer.tsx --trust-custom-layer.
// Animation is driven only by the frame prop; useFrame() would flicker across render tabs.
import {ThreeCanvas} from '@remotion/three';
import {useState} from 'react';

type CustomLayerProps = {
  frame: number; fps: number; durationInFrames: number; width: number; height: number;
  style: Record<string, unknown>;
};

function hasWebGL(): boolean {
  const canvas = document.createElement('canvas');
  return Boolean(canvas.getContext('webgl2') ?? canvas.getContext('webgl'));
}

export default function ThreeLayer({frame, fps, width, height}: CustomLayerProps) {
  const [available] = useState(hasWebGL);
  if (!available) {
    throw new Error('WebGL unavailable in the render browser: rerun on a host with GPU or ANGLE support, or use a 2D layer');
  }
  const turn = (frame / fps) * 1.2;
  return <ThreeCanvas width={width} height={height} gl={{alpha: true, preserveDrawingBuffer: true}}
    style={{background: 'transparent'}} camera={{fov: 40, position: [0, 0, 6]}}>
    <ambientLight intensity={0.5} />
    <directionalLight position={[3, 4, 5]} intensity={1.2} />
    <mesh rotation={[turn * 0.6, turn, 0]}>
      <boxGeometry args={[1.4, 1.4, 1.4]} />
      <meshStandardMaterial color="#ff7a59" />
    </mesh>
  </ThreeCanvas>;
}
