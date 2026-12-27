import React from 'react';
import {AbsoluteFill} from 'remotion';
import {manifest, timeline} from './data.ts';
import {Stale} from './Cut';
import {albumOf, bookendOf, isMovie, movieOf} from './checks.ts';
import {Layer} from './Layer';
import {itemsById} from './timeline.ts';
import type {Item} from './timeline.ts';

export const shotItem = (id: string): Item => {
  const items = itemsById(timeline);
  const found = id ? items.get(id) : [...items.values()].find((i) => i.media);
  if (!found) throw new Error(`timeline.json has no item ${id}`);
  return found;
};

// One item alone, for a special effect. Add the effect around <Layer>.
export const Shot: React.FC<{item: string}> = (props) => {
  const item = shotItem(props.item);
  const drawn = bookendOf(manifest, item) ?? albumOf(timeline, manifest, item) ?? (isMovie(item) ? movieOf(timeline, manifest, item, [0, item.frames]) : null);
  return (
    <AbsoluteFill>
      <Layer item={item} start={item.at} frames={item.frames} />
      <Stale found={drawn && 'problem' in drawn ? [drawn.problem] : []} />
    </AbsoluteFill>
  );
};
