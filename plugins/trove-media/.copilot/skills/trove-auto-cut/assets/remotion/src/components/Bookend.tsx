import {Video} from '@remotion/media';
import React from 'react';
import {AbsoluteFill, Freeze, Img, staticFile} from 'remotion';
import {bookend} from '../bookend.js';
import type {BookendSpec} from '../bookend.js';
import type {Pair} from '../photo.ts';

// Only what is drawn from: a project older than these scenes keeps its own checks.ts and timeline.ts.
type Scene = {id: string; frames: number; text?: string; bookend?: BookendSpec};
type Copies = {picks: {file: string; video?: string; frames?: number}[]; cover?: string};

const BASE: React.CSSProperties = {position: 'absolute', boxSizing: 'border-box', whiteSpace: 'pre-line', fontFamily: 'Arial, sans-serif'};

// The layers bookend.js gives for one frame, in order, over black. The MP4 capture
// page draws the same list. Media comes from the export's copies, by index.
export const Bookend: React.FC<{item: Scene; copy: Copies; index: number; fps: number; frame: Pair}> = ({
  item,
  copy,
  index,
  fps,
  frame,
}) => {
  const spec = {...item.bookend!, title: item.text ?? ''};
  // A dissolve reaches outside the item, where its first or last frame stands still.
  const at = Math.min(Math.max(index, 0), item.frames - 1);
  const layers = bookend(spec, at, item.frames, fps, frame[0], frame[1]);
  return (
    <AbsoluteFill style={{background: 'black', overflow: 'hidden'}}>
      {layers.map((layer, key) => {
        const style: React.CSSProperties = {...BASE, ...layer.style};
        if (layer.type === 'text') return <div key={key} style={style}>{layer.text}</div>;
        if (layer.type === 'shape') return <div key={key} style={style} />;
        const pick = layer.index === -1 ? undefined : copy.picks[layer.index];
        const still = layer.index === -1 ? copy.cover : pick?.file;
        if (!still) throw new Error(`${item.id}: the scene has no media ${layer.index}; run npm run refresh`);
        if (layer.type === 'video' && pick?.video) {
          const {objectFit, ...rest} = style;
          const shown = Math.min(Math.max(Math.floor(layer.offset + 1e-6), 0), pick.frames! - 1);
          // Frozen at frame 0 and trimmed to the wanted frame, so the scene alone decides what is seen.
          return (
            <Freeze key={key} frame={0}>
              <Video
                src={staticFile(pick.video)}
                trimBefore={shown}
                muted
                onError={() => 'fail'}
                objectFit={(objectFit as 'contain' | 'cover' | 'fill' | undefined) ?? 'contain'}
                style={rest}
              />
            </Freeze>
          );
        }
        return <Img key={key} src={staticFile(still)} style={style} />;
      })}
    </AbsoluteFill>
  );
};
