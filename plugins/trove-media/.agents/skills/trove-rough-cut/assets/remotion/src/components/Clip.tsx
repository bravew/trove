import {Video} from '@remotion/media';
import React from 'react';
import {staticFile} from 'remotion';

// A shot from its constant-rate H.264 copy. `from` is the copy's frame shown first.
export const Clip: React.FC<{file: string; from: number}> = ({file, from}) => (
  <Video src={staticFile(file)} trimBefore={from} muted onError={() => 'fail'} style={{width: '100%', height: '100%'}} />
);
