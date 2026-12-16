import { FoodTimeline, TransitionKind } from "./types";

export const clipFrames = (duration: number, fps: number): number =>
  Math.max(1, Math.round(duration * fps));

/**
 * Frames of overlap for the transition into clip `idx`.
 * TransitionSeries throws when a transition outlasts either neighbouring clip,
 * so the overlap is clamped below both and dropped when nothing fits.
 */
export const transitionInFrames = (
  timeline: FoodTimeline,
  idx: number,
  fps: number
): { kind: TransitionKind; frames: number } => {
  const clip = timeline.clips[idx];
  const kind: TransitionKind = idx === 0 ? "none" : clip.transitionIn ?? "none";
  if (kind === "none") {
    return { kind, frames: 0 };
  }
  const requested = Math.max(
    1,
    Math.round((clip.transitionDuration ?? 0.3) * fps)
  );
  const limit =
    Math.min(
      clipFrames(clip.duration, fps),
      clipFrames(timeline.clips[idx - 1].duration, fps)
    ) - 1;
  const frames = Math.min(requested, limit);
  return frames >= 1 ? { kind, frames } : { kind: "none", frames: 0 };
};

export const calculateTimelineFrames = (timeline: FoodTimeline): number => {
  const fps = timeline.meta.fps || 30;
  const total = timeline.clips.reduce(
    (sum, clip, idx) =>
      sum +
      clipFrames(clip.duration, fps) -
      transitionInFrames(timeline, idx, fps).frames,
    0
  );
  return Math.max(1, total);
};
