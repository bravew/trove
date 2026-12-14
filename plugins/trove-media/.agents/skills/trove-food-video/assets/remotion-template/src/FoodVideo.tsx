import React from "react";
import {
  AbsoluteFill,
  Audio,
  OffthreadVideo,
  Sequence,
  interpolate,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { TransitionSeries, linearTiming } from "@remotion/transitions";
import { fade } from "@remotion/transitions/fade";
import { slide } from "@remotion/transitions/slide";
import { wipe } from "@remotion/transitions/wipe";
import { AnnotationPop } from "./components/AnnotationPop";
import { ChannelLogo } from "./components/ChannelLogo";
import { ChapterCard } from "./components/ChapterCard";
import { EndCard } from "./components/EndCard";
import { HeroPhotoReveal } from "./components/HeroPhotoReveal";
import { IngredientCallout } from "./components/IngredientCallout";
import { TitleCard } from "./components/TitleCard";
import { PALETTE } from "./theme";
import { CropBox, FoodTimeline, TimelineClip, TransitionKind } from "./types";

const renderStackPanel = (
  clip: TimelineClip,
  fps: number,
  width: number,
  panelH: number,
  panel: CropBox,
  panelScale: number
) => {
  const scaledW = width / panel.w;
  const scaledH = panelH / panel.h;
  const left = -panel.x * scaledW;
  const top = -panel.y * scaledH;

  return (
    <div
      style={{
        width,
        height: panelH,
        position: "relative",
        overflow: "hidden",
      }}
    >
      <div
        style={{
          position: "absolute",
          inset: 0,
          transform: `scale(${panelScale})`,
          transformOrigin: "50% 50%",
        }}
      >
        <OffthreadVideo
          src={staticFile(clip.src)}
          startFrom={Math.round(clip.startFrom * fps)}
          muted={clip.muted ?? true}
          volume={clip.volume ?? 0}
          style={{
            position: "absolute",
            width: scaledW,
            height: scaledH,
            left,
            top,
            maxWidth: "none",
            maxHeight: "none",
            objectFit: "fill",
          }}
        />
      </div>
    </div>
  );
};

const ClipLayer: React.FC<{ clip: TimelineClip; durationInFrames: number }> = ({
  clip,
  durationInFrames,
}) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();

  if (clip.heroPhoto) {
    return <HeroPhotoReveal clip={clip} durationInFrames={durationInFrames} />;
  }

  if (clip.splitStack) {
    const dividerH = clip.splitStack.dividerHeight ?? 6;
    const panelH = (height - dividerH) / 2;
    const panelScale = interpolate(
      frame,
      [0, Math.max(1, durationInFrames)],
      [1.0, clip.splitStack.zoomEnd ?? 1.04],
      { extrapolateRight: "clamp" }
    );

    return (
      <AbsoluteFill
        style={{
          display: "flex",
          flexDirection: "column",
          backgroundColor: PALETTE.espresso,
          overflow: "hidden",
        }}
      >
        {renderStackPanel(clip, fps, width, panelH, clip.splitStack.top, panelScale)}
        <div
          style={{
            width,
            height: dividerH,
            backgroundColor: clip.splitStack.dividerColor ?? PALETTE.cream,
            flexShrink: 0,
          }}
        />
        {renderStackPanel(clip, fps, width, panelH, clip.splitStack.bottom, panelScale)}
      </AbsoluteFill>
    );
  }

  const scale = clip.punchIn
    ? interpolate(frame, [0, Math.max(1, durationInFrames)], [1.0, 1.08], {
        extrapolateRight: "clamp",
      })
    : 1.0;

  const startCropX = clip.cropX ?? 50;
  const endCropX = clip.cropXEnd ?? startCropX;
  const cropX = interpolate(
    frame,
    [0, Math.max(1, durationInFrames)],
    [startCropX, endCropX],
    { extrapolateRight: "clamp" }
  );

  return (
    <AbsoluteFill style={{ backgroundColor: PALETTE.espresso, overflow: "hidden" }}>
      <OffthreadVideo
        src={staticFile(clip.src)}
        startFrom={Math.round(clip.startFrom * fps)}
        muted={clip.muted ?? true}
        volume={clip.volume ?? 0}
        style={{
          width: "100%",
          height: "100%",
          objectFit: "cover",
          objectPosition: `${cropX}% 50%`,
          transform: `scale(${scale})`,
        }}
      />
    </AbsoluteFill>
  );
};

const renderTransition = (kind: TransitionKind, frames: number) => {
  const timing = linearTiming({ durationInFrames: frames });
  if (kind === "fade") {
    return <TransitionSeries.Transition presentation={fade()} timing={timing} />;
  }
  if (kind === "slide") {
    return (
      <TransitionSeries.Transition
        presentation={slide({ direction: "from-right" })}
        timing={timing}
      />
    );
  }
  if (kind === "wipe") {
    return (
      <TransitionSeries.Transition
        presentation={wipe({ direction: "from-left" })}
        timing={timing}
      />
    );
  }
  return null;
};

/** Bottom-right logo-only bug during 16:9 making steps; omitted on 9:16 where logos live on start & end cards only. */
const ChannelBug: React.FC<{ logo: string }> = ({ logo }) => {
  const frame = useCurrentFrame();
  const { durationInFrames, width, height } = useVideoConfig();
  const isVertical = height > width;

  const fadeIn = interpolate(frame, [0, 10], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const fadeOut = interpolate(
    frame,
    [Math.max(0, durationInFrames - 10), durationInFrames],
    [1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
  );

  return (
    <AbsoluteFill
      style={{ pointerEvents: "none", opacity: fadeIn * fadeOut * 0.92 }}
    >
      <div
        style={{
          position: "absolute",
          ...(isVertical ? { top: 140, left: 48 } : { bottom: 36, right: 44 }),
          display: "flex",
          alignItems: "center",
        }}
      >
        <ChannelLogo
          src={logo}
          size={isVertical ? 120 : 136}
          borderWidth={4}
        />
      </div>
    </AbsoluteFill>
  );
};

export const FoodVideo: React.FC<{ timeline: FoodTimeline }> = ({
  timeline,
}) => {
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;

  const toFrames = (sec: number) => Math.max(1, Math.round(sec * fps));

  const bugStartSec = timeline.titleCard
    ? timeline.titleCard.start + timeline.titleCard.duration
    : 1.0;
  const bugEndSec = timeline.endCard ? timeline.endCard.start : 999;
  const bugDurationSec = Math.max(0, bugEndSec - bugStartSec);

  return (
    <AbsoluteFill style={{ backgroundColor: PALETTE.espresso }}>
      {timeline.meta.masterAudio && (
        <Audio src={staticFile(timeline.meta.masterAudio)} />
      )}

      <TransitionSeries>
        {timeline.clips.map((clip, idx) => {
          const clipFrames = toFrames(clip.duration);
          const transKind: TransitionKind =
            idx === 0 ? "none" : clip.transitionIn ?? "none";
          const transFrames =
            transKind === "none"
              ? 0
              : Math.max(1, Math.round((clip.transitionDuration ?? 0.3) * fps));

          return (
            <React.Fragment key={clip.id}>
              {transKind !== "none" && renderTransition(transKind, transFrames)}
              <TransitionSeries.Sequence durationInFrames={clipFrames}>
                <ClipLayer clip={clip} durationInFrames={clipFrames} />
              </TransitionSeries.Sequence>
            </React.Fragment>
          );
        })}
      </TransitionSeries>

      {timeline.titleCard && (
        <Sequence
          from={Math.round(timeline.titleCard.start * fps)}
          durationInFrames={toFrames(timeline.titleCard.duration)}
        >
          <TitleCard
            spec={timeline.titleCard}
            channelLogo={timeline.meta.channelLogo}
            brandColor={timeline.meta.brandColor}
          />
        </Sequence>
      )}

      {!isVertical && timeline.meta.channelLogo && bugDurationSec > 0.2 && (
        <Sequence
          from={Math.round(bugStartSec * fps)}
          durationInFrames={toFrames(bugDurationSec)}
        >
          <ChannelBug logo={timeline.meta.channelLogo} />
        </Sequence>
      )}

      {timeline.chapters?.map((ch, i) => (
        <Sequence
          key={`ch-${i}`}
          from={Math.round(ch.start * fps)}
          durationInFrames={toFrames(ch.duration)}
        >
          <ChapterCard spec={ch} />
        </Sequence>
      ))}

      {timeline.ingredients?.map((ing, i) => (
        <Sequence
          key={`ing-${i}`}
          from={Math.round(ing.start * fps)}
          durationInFrames={toFrames(ing.duration)}
        >
          <IngredientCallout spec={ing} />
        </Sequence>
      ))}

      {timeline.annotations?.map((ann, i) => (
        <Sequence
          key={`ann-${i}`}
          from={Math.round(ann.start * fps)}
          durationInFrames={toFrames(ann.duration)}
        >
          <AnnotationPop spec={ann} />
        </Sequence>
      ))}

      {timeline.endCard && (
        <Sequence
          from={Math.round(timeline.endCard.start * fps)}
          durationInFrames={toFrames(timeline.endCard.duration)}
        >
          <EndCard
            spec={timeline.endCard}
            channelName={timeline.meta.channelName}
            channelLogo={timeline.meta.channelLogo}
            brandColor={timeline.meta.brandColor}
          />
        </Sequence>
      )}
    </AbsoluteFill>
  );
};
