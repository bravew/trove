import React from "react";
import { Composition } from "remotion";
import { FoodVideo } from "./FoodVideo";
// For dual-aspect deliverables, replace timelineData with separate timeline_16x9.json & timeline_9x16.json imports.
import timelineData from "./timeline.example.json";
import { FoodTimeline } from "./types";

const defaultTimeline = timelineData as FoodTimeline;

const calculateTimelineFrames = (timeline: FoodTimeline): number => {
  const fps = timeline.meta.fps || 30;
  let total = 0;
  timeline.clips.forEach((clip, idx) => {
    total += Math.max(1, Math.round(clip.duration * fps));
    const kind = idx === 0 ? "none" : clip.transitionIn ?? "none";
    if (kind !== "none") {
      const overlap = Math.max(
        1,
        Math.round((clip.transitionDuration ?? 0.3) * fps)
      );
      total -= overlap;
    }
  });
  return Math.max(1, total);
};

export const RemotionRoot: React.FC = () => {
  const fps = defaultTimeline.meta.fps || 30;

  return (
    <>
      <Composition
        id="FoodVideo16x9"
        component={FoodVideo}
        durationInFrames={calculateTimelineFrames(defaultTimeline)}
        fps={fps}
        width={1920}
        height={1080}
        defaultProps={{ timeline: defaultTimeline }}
        calculateMetadata={({ props }) => ({
          fps: props.timeline.meta.fps || 30,
          durationInFrames: calculateTimelineFrames(props.timeline),
        })}
      />
      <Composition
        id="FoodShort9x16"
        component={FoodVideo}
        durationInFrames={calculateTimelineFrames(defaultTimeline)}
        fps={fps}
        width={1080}
        height={1920}
        defaultProps={{ timeline: defaultTimeline }}
        calculateMetadata={({ props }) => ({
          fps: props.timeline.meta.fps || 30,
          durationInFrames: calculateTimelineFrames(props.timeline),
        })}
      />
    </>
  );
};
