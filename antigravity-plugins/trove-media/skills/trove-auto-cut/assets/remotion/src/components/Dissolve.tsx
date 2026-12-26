import React from 'react';
import {AbsoluteFill, useCurrentFrame} from 'remotion';

// The incoming shot over the outgoing one. `offset` is how far into the dissolve
// this sequence starts, so a dissolve that b-roll interrupts keeps its weights.
export const Dissolve: React.FC<{offset: number; frames: number; from: React.ReactNode; to: React.ReactNode}> = (props) => {
  const weight = (props.offset + useCurrentFrame() + 0.5) / props.frames;
  return (
    <AbsoluteFill>
      <AbsoluteFill>{props.from}</AbsoluteFill>
      <AbsoluteFill style={{opacity: weight}}>{props.to}</AbsoluteFill>
    </AbsoluteFill>
  );
};
