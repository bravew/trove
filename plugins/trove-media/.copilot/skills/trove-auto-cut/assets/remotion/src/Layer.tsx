import React from 'react';
import {AbsoluteFill, useCurrentFrame} from 'remotion';
import {albumOf, bookendOf, isMovie, movieOf} from './checks.ts';
import type {Need} from './checks.ts';
import {Album} from './components/Album';
import {Bookend} from './components/Bookend';
import {Clip} from './components/Clip';
import {MapClip} from './components/MapClip';
import {Photo} from './components/Photo';
import {Title} from './components/Title';
import {manifest, timeline} from './data.ts';
import {fraction} from './timeline.ts';
import type {Item, Seen} from './timeline.ts';

const Missing: React.FC<{why: string}> = ({why}) => (
  <AbsoluteFill style={{background: '#400', color: 'white', justifyContent: 'center', alignItems: 'center', fontSize: manifest.frame[1] / 24}}>
    {why}. Run npm run refresh.
  </AbsoluteFill>
);

// One item on black, inside a Sequence that starts at programme frame `start`.
export const Layer: React.FC<{item: Item | null; start: number; frames: number; seen?: Seen}> = ({
  item,
  start,
  frames,
  seen = [0, 0],
}) => {
  const frame = useCurrentFrame();
  let content: React.ReactNode = null;
  const album = item ? albumOf(timeline, manifest, item) : null;
  const scene = item ? bookendOf(manifest, item) : null;
  if (item && scene) {
    content = 'problem' in scene ? (
      <Missing why={scene.problem} />
    ) : (
      <Bookend item={item} copy={scene.copy} index={start + frame - item.at} fps={fraction(timeline.rate)} frame={manifest.frame} />
    );
  } else if (item && album) {
    content = 'problem' in album ? <Missing why={album.problem} /> : <Album scene={album.scene} frame={manifest.frame} index={start + frame - item.at} />;
  } else if (item && isMovie(item)) {
    const low = start - item.at;
    const need: Need = [low, low + frames];
    const movie = movieOf(timeline, manifest, item, need);
    if ('problem' in movie) content = <Missing why={movie.problem} />;
    else {
      const Shown = item.type === 'map' ? MapClip : Clip;
      content = <Shown file={movie.file} from={movie.first + low} />;
    }
  } else if (item?.type === 'title') {
    content = <Title text={item.text ?? ''} frame={manifest.frame} over={false} />;
  } else if (item) {
    const copy = manifest.photos[item.id];
    content = copy && copy.media === item.media ? (
      <Photo file={copy.file} photo={copy.size} frame={manifest.frame} item={item} index={start + frame - item.at} seen={seen} />
    ) : (
      <Missing why={`${item.id}: there is no copy of the photo`} />
    );
  }
  return <AbsoluteFill style={{background: 'black'}}>{content}</AbsoluteFill>;
};
