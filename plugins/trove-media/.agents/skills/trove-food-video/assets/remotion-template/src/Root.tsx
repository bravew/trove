import React from "react";
import { Composition } from "remotion";
import { FoodVideo } from "./FoodVideo";
import timeline16x9 from "./timeline_16x9.json";
import timeline9x16 from "./timeline_9x16.json";
import { calculateTimelineFrames } from "./timing";
import { FoodTimeline } from "./types";

// Each composition reads its own timeline; overwrite these two JSON files per project.
const landscapeTimeline = timeline16x9 as FoodTimeline;
const verticalTimeline = timeline9x16 as FoodTimeline;

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="FoodVideo16x9"
        component={FoodVideo}
        durationInFrames={calculateTimelineFrames(landscapeTimeline)}
        fps={landscapeTimeline.meta.fps || 30}
        width={1920}
        height={1080}
        defaultProps={{ timeline: landscapeTimeline }}
        calculateMetadata={({ props }) => ({
          fps: props.timeline.meta.fps || 30,
          durationInFrames: calculateTimelineFrames(props.timeline),
        })}
      />
      <Composition
        id="FoodShort9x16"
        component={FoodVideo}
        durationInFrames={calculateTimelineFrames(verticalTimeline)}
        fps={verticalTimeline.meta.fps || 30}
        width={1080}
        height={1920}
        defaultProps={{ timeline: verticalTimeline }}
        calculateMetadata={({ props }) => ({
          fps: props.timeline.meta.fps || 30,
          durationInFrames: calculateTimelineFrames(props.timeline),
        })}
      />
    </>
  );
};
