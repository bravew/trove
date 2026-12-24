import {Audio} from '@remotion/media';
import React from 'react';
import {AbsoluteFill, getRemotionEnvironment, Sequence, staticFile} from 'remotion';
import {problems} from './checks.ts';
import {Dissolve} from './components/Dissolve';
import {Title} from './components/Title';
import {manifest, timeline} from './data.ts';
import {Layer} from './Layer';
import {flatten, itemsById, reach} from './timeline.ts';
import type {Seen} from './timeline.ts';

// A render must not use prepared media that no longer matches timeline.json.
export const Stale: React.FC<{found: string[]}> = ({found}) => {
  if (!found.length) return null;
  const message = `Out of date: ${found.join('; ')}. Run npm run refresh.`;
  if (getRemotionEnvironment().isRendering) throw new Error(message);
  return (
    <div style={{position: 'absolute', top: 0, left: 0, right: 0, padding: 12, background: '#b00', color: 'white', fontSize: manifest.frame[1] / 32}}>
      {message}
    </div>
  );
};

export const Cut: React.FC = () => {
  const items = itemsById(timeline);
  const item = (id: string | null) => (id ? items.get(id)! : null);
  const seen = reach(timeline);
  const none: Seen = [0, 0];
  return (
    <AbsoluteFill style={{background: 'black'}}>
      {flatten(timeline).map((segment) => {
        const layer = (id: string | null) => (
          <Layer item={item(id)} start={segment.start} frames={segment.frames} seen={id ? seen.get(id) ?? none : none} />
        );
        return (
          <Sequence key={segment.start} from={segment.start} durationInFrames={segment.frames} name={[segment.a ?? 'gap', segment.b].filter(Boolean).join(' to ')}>
            {segment.b ? (
              <Dissolve offset={segment.start - segment.fadeStart} frames={segment.fadeFrames} from={layer(segment.a)} to={layer(segment.b)} />
            ) : (
              layer(segment.a)
            )}
            {segment.texts.map((id) => (
              <Title key={id} text={items.get(id)!.text ?? ''} frame={manifest.frame} over />
            ))}
          </Sequence>
        );
      })}
      <Audio src={staticFile(manifest.sound.file)} />
      <Stale found={problems(timeline, manifest)} />
    </AbsoluteFill>
  );
};
