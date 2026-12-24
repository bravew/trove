import React from 'react';
import {Composition} from 'remotion';
import {Cut} from './Cut';
import {manifest, timeline} from './data.ts';
import {Shot, shotItem} from './Shot';
import {fraction, programmeFrames} from './timeline.ts';

export const Root: React.FC = () => {
  const [width, height] = manifest.frame;
  const size = {width, height, fps: fraction(timeline.rate)};
  return (
    <>
      <Composition id="Cut" component={Cut} durationInFrames={Math.max(1, programmeFrames(timeline))} {...size} />
      <Composition
        id="Shot"
        component={Shot}
        durationInFrames={1}
        defaultProps={{item: ''}}
        calculateMetadata={({props}) => ({durationInFrames: programmeFrames(timeline) ? shotItem(props.item).frames : 1})}
        {...size}
      />
    </>
  );
};
