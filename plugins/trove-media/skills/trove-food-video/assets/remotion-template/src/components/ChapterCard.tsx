import React from "react";
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { FONTS, PALETTE, TEXT_SHADOW, getSafeZone } from "../theme";
import { ChapterSpec } from "../types";

export const ChapterCard: React.FC<{ spec: ChapterSpec }> = ({ spec }) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames, width, height } = useVideoConfig();
  const isVertical = height > width;
  const safe = getSafeZone(isVertical);

  const enter = spring({
    frame,
    fps,
    config: { damping: 20, stiffness: 160 },
  });

  const exit = interpolate(
    frame,
    [Math.max(0, durationInFrames - 8), durationInFrames],
    [1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
  );

  const translateX = interpolate(enter, [0, 1], [-48, 0]);

  return (
    <AbsoluteFill
      style={{
        pointerEvents: "none",
        justifyContent: "flex-start",
        alignItems: "flex-start",
        paddingTop: safe.top,
        paddingLeft: safe.left,
        paddingRight: safe.right,
        opacity: enter * exit,
      }}
    >
      <div
        style={{
          transform: `translateX(${translateX}px)`,
          display: "inline-flex",
          alignItems: "baseline",
          flexWrap: "wrap",
          gap: isVertical ? 22 : 28,
          maxWidth: isVertical ? 880 : 1720,
          lineHeight: 1.05,
          backgroundColor: "transparent",
          color: PALETTE.cream,
          textShadow: TEXT_SHADOW,
        }}
      >
        <span
          style={{
            fontFamily: FONTS.display,
            fontSize: isVertical ? 84 : 108,
            fontWeight: 700,
            color: PALETTE.butter,
          }}
        >
          {spec.number}
        </span>
        <span
          style={{
            fontFamily: FONTS.sans,
            fontSize: isVertical ? 64 : 84,
            fontWeight: 800,
            letterSpacing: "0.14em",
            textTransform: "uppercase",
          }}
        >
          {spec.title}
        </span>
      </div>
    </AbsoluteFill>
  );
};
